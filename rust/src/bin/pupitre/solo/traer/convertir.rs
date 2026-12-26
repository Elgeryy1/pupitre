//! La conversión a qcow2, en su hilo, de una en una y con topes de tiempo, memoria y tamaño.
use super::disco::{self, Formato, Que};
use super::*;
use std::{
    io::{BufRead, BufReader},
    process::{Child, Command, Stdio},
    time::Instant,
};

const PLAZO: u64 = 3 * 3600;
/// Memoria de sobra para `qemu-img` y poca para que una cabecera rara no se la lleve toda.
const MEMORIA: u64 = 3 << 30;
const HOLGURA: u64 = 64 << 20;

static TURNO: Mutex<()> = Mutex::new(());

pub(super) fn lanzar(carpeta: PathBuf, ficha: Ficha, pozo: u64) {
    let (cortar, pct) = {
        let mut v = vivos();
        let x = v.entry(carpeta.clone()).or_default();
        x.ocupado = true;
        x.pct.store(0, Ordering::SeqCst);
        (x.cortar.clone(), x.pct.clone())
    };
    std::thread::spawn(move || {
        let _turno = TURNO.lock().unwrap_or_else(PoisonError::into_inner);
        if !cortar.load(Ordering::SeqCst) {
            let mut f = ficha;
            let hecho = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                preparar(&carpeta, &f, pozo, &cortar, &pct)
            }))
            .unwrap_or_else(|_| Err("No se ha podido leer el disco.".into()));
            match hecho {
                Ok(info) => {
                    f.info = Some(info);
                    f.estado = "listo".into();
                }
                Err(e) => {
                    f.estado = "error".into();
                    f.aviso = e;
                    for n in ["origen", "disco", "ova.json", "salida.tmp", "salida.qcow2"] {
                        let _ = fs::remove_file(carpeta.join(n));
                    }
                }
            }
            f.tocado = segundos().unwrap_or(f.tocado);
            apuntar(&carpeta, &cortar, &f);
        }
        let mut v = vivos();
        if cortar.load(Ordering::SeqCst) {
            v.remove(&carpeta);
            quitar(&carpeta);
        } else if let Some(x) = v.get_mut(&carpeta) {
            x.ocupado = false;
        }
    });
}

fn abrir(ruta: &Path) -> disco::Res<fs::File> {
    fs::File::open(ruta).map_err(|_| "No se ha podido abrir el archivo.".into())
}

fn sitio(carpeta: &Path, pozo: u64, falta: u64) -> disco::Res<()> {
    let hay = libre(carpeta).map_err(|_| "No se ha podido mirar el sitio libre.")?;
    let falta = falta.saturating_add(RESERVA);
    if hay < falta || pozo < falta {
        return Err(GRANDE.into());
    }
    Ok(())
}

fn tope(virtual_bytes: u64, max_gb: i64) -> disco::Res<()> {
    let max = (max_gb.max(0) as u64).saturating_mul(motor::GIB as u64);
    if virtual_bytes == 0 {
        return Err("El disco dice que mide cero.".into());
    }
    if virtual_bytes > max {
        return Err(format!(
            "El disco mide {} GB por dentro y el máximo son {max_gb} GB.",
            virtual_bytes.div_ceil(motor::GIB as u64)
        ));
    }
    Ok(())
}

fn preparar(
    carpeta: &Path,
    f: &Ficha,
    pozo: u64,
    cortar: &Arc<AtomicBool>,
    pct: &AtomicU8,
) -> disco::Res<Info> {
    let (origen, sacado) = (carpeta.join("origen"), carpeta.join("disco"));
    let mut info = Info::default();
    // Si el portal se cerró después de sacar el disco del OVA, ya solo queda el disco.
    let ova = origen.exists() && matches!(disco::reconocer(&abrir(&origen)?)?, Que::Ova);
    if ova {
        let a = abrir(&origen)?;
        let (m, e) = disco::ova(&a)?;
        sitio(carpeta, u64::MAX, e.largo)?;
        let mut en = fs::File::create(&sacado).map_err(|_| "No se ha podido sacar el disco.")?;
        let total = e.largo;
        disco::extraer(&a, &e, &mut en, &mut |n| {
            pct.store(
                (n.saturating_mul(20) / total.max(1)) as u8,
                Ordering::SeqCst,
            );
            !cortar.load(Ordering::SeqCst)
        })
        .map_err(|_| "No se ha podido sacar el disco del OVA.")?;
        (info.ram, info.cpu, info.uefi, info.windows) = (m.ram, m.cpu, m.uefi, m.windows);
        fs::write(
            carpeta.join("ova.json"),
            serde_json::to_vec(&info).map_err(|e| e.to_string())?,
        )
        .map_err(|_| "No se ha podido apuntar la máquina.")?;
        fs::remove_file(&origen).map_err(|_| "No se ha podido quitar el OVA.")?;
    } else if let Ok(d) = fs::read(carpeta.join("ova.json")) {
        info = serde_json::from_slice(&d).map_err(|e| e.to_string())?;
    }
    let de = if origen.exists() { origen } else { sacado };
    let (formato, dice) = match disco::reconocer(&abrir(&de)?)? {
        Que::Disco(x, v) => (x, v),
        Que::Ova => return Err("El OVA trae otro OVA dentro.".into()),
    };
    if let Some(v) = dice {
        tope(v, f.max_gb)?;
    }
    info.formato = formato.nombre().into();
    info.virtual_bytes = mirar(carpeta, &de, formato, cortar)?;
    tope(info.virtual_bytes, f.max_gb)?;
    entero(carpeta, &de, formato, cortar)?;
    let pide = medir(carpeta, &de, formato, cortar)?;
    // El origen ya está: falta lo convertido, aquí y luego en el almacén.
    sitio(carpeta, pozo, pide)?;
    let (tmp, salida) = (carpeta.join("salida.tmp"), carpeta.join("salida.qcow2"));
    let _ = fs::remove_file(&tmp);
    // Lo que puede llegar a ocupar. Si pasa, el núcleo corta a `qemu-img`.
    let limite = pide
        .saturating_add(pide / 8)
        .min(info.virtual_bytes.saturating_add(info.virtual_bytes / 64))
        .saturating_add(HOLGURA);
    let desde = if ova { 20 } else { 0 };
    let args = [
        "convert".as_ref(),
        "-p".as_ref(),
        "-f".as_ref(),
        formato.qemu().as_ref(),
        "-O".as_ref(),
        "qcow2".as_ref(),
        "--".as_ref(),
        de.as_os_str(),
        tmp.as_os_str(),
    ];
    // El avance, «(12.34/100%)», va separado por retornos de carro.
    bien(orden(carpeta, &args, limite, cortar, b'\r', |x| {
        let t = String::from_utf8_lossy(x);
        let p = t.trim().strip_prefix('(').and_then(|t| t.split_once('/'));
        if let Some(p) = p.and_then(|(n, _)| n.parse::<f64>().ok()) {
            pct.store(
                desde + (p * f64::from(99 - desde) / 100.) as u8,
                Ordering::SeqCst,
            );
        }
    })?)
    // `qemu-img` no dice por qué ha fallado: si el disco se ha llenado mientras, es eso.
    .map_err(|e| match libre(carpeta) {
        Ok(hay) if hay < RESERVA => GRANDE.into(),
        _ => e,
    })?;
    // Lo que sale tampoco puede apuntar a nada.
    let Que::Disco(Formato::Qcow2, Some(v)) = disco::reconocer(&abrir(&tmp)?)? else {
        return Err("La conversión no ha salido bien.".into());
    };
    info.virtual_bytes = v;
    info.ocupa = fs::metadata(&tmp)
        .map_err(|_| "Falta lo convertido.")?
        .len();
    fs::rename(&tmp, &salida).map_err(|_| "No se ha podido guardar lo convertido.")?;
    let _ = fs::remove_file(de);
    Ok(info)
}

fn json_de(
    carpeta: &Path,
    args: &[&std::ffi::OsStr],
    cortar: &Arc<AtomicBool>,
) -> disco::Res<Value> {
    let mut t = Vec::new();
    bien(orden(carpeta, args, HOLGURA, cortar, b'\n', |x| {
        if t.len() < 1 << 20 {
            t.extend_from_slice(x);
        }
    })?)?;
    serde_json::from_slice(&t).map_err(|_| "No se ha podido leer el disco.".into())
}

/// `qemu-img` lee como ceros lo que falta: un disco cortado saldría «bien» y vacío. Se mira que
/// todo lo que dice tener esté dentro del archivo. En VHDX no da las posiciones.
fn entero(carpeta: &Path, de: &Path, formato: Formato, cortar: &Arc<AtomicBool>) -> disco::Res<()> {
    if matches!(formato, Formato::Raw) {
        return Ok(());
    }
    let tam = fs::metadata(de).map_err(|_| "Falta el disco.")?.len();
    let args = [
        "map".as_ref(),
        "--output=json".as_ref(),
        "-f".as_ref(),
        formato.qemu().as_ref(),
        "--".as_ref(),
        de.as_os_str(),
    ];
    let roto = || {
        "Al disco le falta un trozo o está dañado: la copia o la subida se cortó. Vuelve a sacarlo."
            .to_owned()
    };
    // Si lo cortado es el índice, lo de abajo no lo ve: se pide además que se revise. El 3 es espacio perdido.
    if matches!(formato, Formato::Qcow2 | Formato::Vmdk) {
        let args = [
            "check".as_ref(),
            "-f".as_ref(),
            formato.qemu().as_ref(),
            "--".as_ref(),
            de.as_os_str(),
        ];
        if !matches!(
            orden(carpeta, &args, HOLGURA, cortar, b'\n', |_| ())?,
            0 | 3
        ) {
            return Err(roto());
        }
    }
    let mut cortado = false;
    // Un trozo por línea: el total puede ser enorme.
    let fin = orden(carpeta, &args, HOLGURA, cortar, b'\n', |x| {
        let x = String::from_utf8_lossy(x);
        let x = x
            .trim()
            .trim_start_matches('[')
            .trim_end_matches([',', ']']);
        if let Ok(e) = serde_json::from_str::<Value>(x)
            && e["data"] == true
            && let (Some(a), Some(n)) = (e["offset"].as_u64(), e["length"].as_u64())
        {
            cortado |= a.saturating_add(n) > tam;
        }
    })?;
    bien(fin)?;
    if cortado {
        return Err(roto());
    }
    Ok(())
}

/// Segunda opinión de `qemu-img`, con el formato ya decidido: que no dependa de nada y lo que mide.
fn mirar(carpeta: &Path, de: &Path, formato: Formato, cortar: &Arc<AtomicBool>) -> disco::Res<u64> {
    let args = [
        "info".as_ref(),
        "--output=json".as_ref(),
        "-f".as_ref(),
        formato.qemu().as_ref(),
        "--".as_ref(),
        de.as_os_str(),
    ];
    let x = json_de(carpeta, &args, cortar)?;
    let ajeno = ["backing-filename", "full-backing-filename"]
        .iter()
        .any(|k| x.get(k).is_some())
        || x["format-specific"]["data"].get("data-file").is_some()
        || x["format-specific"]["data"]["extents"]
            .as_array()
            .is_some_and(|l| l.iter().any(|e| e["filename"].as_str() != de.to_str()));
    if ajeno || x["format"] != formato.qemu() {
        return Err("El disco apunta a otro archivo o no es lo que parece.".into());
    }
    x["virtual-size"]
        .as_u64()
        .ok_or_else(|| "No se sabe lo que mide el disco.".into())
}

fn medir(carpeta: &Path, de: &Path, formato: Formato, cortar: &Arc<AtomicBool>) -> disco::Res<u64> {
    let args = [
        "measure".as_ref(),
        "--output=json".as_ref(),
        "-f".as_ref(),
        formato.qemu().as_ref(),
        "-O".as_ref(),
        "qcow2".as_ref(),
        "--".as_ref(),
        de.as_os_str(),
    ];
    json_de(carpeta, &args, cortar)?["required"]
        .as_u64()
        .ok_or_else(|| "No se sabe lo que ocupará el disco.".into())
}

fn programa() -> std::ffi::OsString {
    // Solo al compilar para desarrollo: las pruebas ponen uno lento o que falla.
    #[cfg(debug_assertions)]
    if let Some(x) = std::env::var_os("VDI_PRUEBA_QEMU_IMG") {
        return x;
    }
    "qemu-img".into()
}

fn plazo() -> Duration {
    #[cfg(debug_assertions)]
    if let Some(n) = std::env::var("VDI_PRUEBA_TRAER_SEGUNDOS")
        .ok()
        .and_then(|s| s.parse().ok())
    {
        return Duration::from_secs(n);
    }
    Duration::from_secs(PLAZO)
}

fn parar(mut h: Child) {
    let _ = h.kill();
    let _ = h.wait();
}

/// `qemu-img` sin intérprete de órdenes, sin entorno, con prioridad baja y con topes del núcleo.
const ILEGIBLE: &str = "No se ha podido leer el disco: está dañado, cortado o no es lo que parece.";

fn bien(fin: i32) -> disco::Res<()> {
    if fin == 0 {
        Ok(())
    } else {
        Err(ILEGIBLE.into())
    }
}

/// Lo que dice se entrega a `oye` a trozos, partido por `corte`. Devuelve cómo ha acabado.
fn orden(
    carpeta: &Path,
    args: &[&std::ffi::OsStr],
    tam: u64,
    cortar: &Arc<AtomicBool>,
    corte: u8,
    mut oye: impl FnMut(&[u8]),
) -> disco::Res<i32> {
    let mal =
        || "No se ha podido convertir: falta «qemu-img» o «prlimit» en el servidor.".to_owned();
    let mut h = Command::new("prlimit")
        .arg(format!("--as={MEMORIA}"))
        .arg(format!("--fsize={tam}"))
        .args(["--core=0", "--nofile=64", "--"])
        .args(["nice", "-n", "19", "ionice", "-c", "2", "-n", "7"])
        .arg(programa())
        .args(args)
        .current_dir(carpeta)
        .env_clear()
        .env("PATH", "/usr/local/bin:/usr/bin:/bin")
        .env("LC_ALL", "C")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| mal())?;
    let salida = h.stdout.take().ok_or_else(mal)?;
    let (envia, recibe) = std::sync::mpsc::channel();
    std::thread::spawn(move || {
        let mut r = BufReader::new(salida);
        let mut b = vec![];
        while r.read_until(corte, &mut b).is_ok_and(|n| n > 0) {
            if envia.send(std::mem::take(&mut b)).is_err() {
                break;
            }
        }
    });
    let (inicio, plazo) = (Instant::now(), plazo());
    let mut fin = None;
    loop {
        match recibe.recv_timeout(Duration::from_millis(100)) {
            // Sin volver arriba: aunque no pare de escribir, hay que mirar si se cancela o se pasa de tiempo.
            Ok(x) => oye(&x),
            Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
            Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                std::thread::sleep(Duration::from_millis(20));
                if fin.is_some() {
                    break;
                }
            }
        }
        if cortar.load(Ordering::SeqCst) {
            parar(h);
            return Err("Cancelado.".into());
        }
        if inicio.elapsed() > plazo {
            parar(h);
            return Err("La conversión ha tardado demasiado y se ha detenido.".into());
        }
        if fin.is_none() {
            fin = h.try_wait().map_err(|_| mal())?;
        }
    }
    // Sin código es que lo ha matado el núcleo al pasarse de un tope.
    fin.and_then(|x| x.code()).ok_or_else(|| ILEGIBLE.into())
}
