//! `qemu-img` sobre copias de discos. El disco lo escribe el alumno: su cabecera se mira antes, la capa de debajo se la decimos
//! nosotros (nunca se sigue la ruta que lleve dentro), el formato va a mano y cada orden tiene tope de tiempo y de memoria.
use super::Error;
use serde_json::{Value, json};
use std::{
    fs::File,
    io::{Read, Seek, SeekFrom, Write},
    path::{Path, PathBuf},
    process::{Command, Stdio},
    thread,
    time::{Duration, Instant},
};

const MEMORIA: u64 = 4 << 30;
/// Lo que se lee de la salida: es texto ajeno y con un disco roto puede no acabar nunca.
const TOPE_SALIDA: u64 = 64 << 10;

/// Por qué se ha dejado una orden sin acabar.
#[derive(Debug)]
pub(super) struct Dejado(pub &'static str);
impl std::fmt::Display for Dejado {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(self.0)
    }
}
impl std::error::Error for Dejado {}

/// Se llama a menudo mientras algo tarda. Un error lo deja.
pub(super) type Seguir<'a> = dyn FnMut() -> Result<(), Error> + 'a;

pub(super) fn disponible() -> bool {
    static HAY: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *HAY.get_or_init(|| {
        Command::new("qemu-img")
            .arg("--version")
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .is_ok_and(|s| s.success())
    })
}

/// Lo que dice la cabecera de un qcow2.
pub(super) struct Cabecera {
    /// La ruta de la capa de debajo, tal como está escrita.
    pub base: Option<String>,
    pub virtual_: u64,
}
pub(super) enum Mala {
    /// No se entiende: está dañado.
    Rota,
    /// Pide leer otra cosa o usa algo que no se toca.
    Rara,
}
pub(super) fn cabecera(ruta: &Path) -> Result<Result<Cabecera, Mala>, Error> {
    let mut b = Vec::new();
    File::open(ruta)?.take(1 << 16).read_to_end(&mut b)?;
    Ok(leer_cabecera(&b))
}
fn leer_cabecera(b: &[u8]) -> Result<Cabecera, Mala> {
    let numero = |desde: usize, largo: usize| {
        b.get(desde..desde + largo)
            .map(|x| x.iter().fold(0u64, |n, &x| n << 8 | u64::from(x)))
            .ok_or(Mala::Rota)
    };
    if !b.starts_with(b"QFI\xfb") || !matches!(numero(4, 4)?, 2 | 3) {
        return Err(Mala::Rota);
    }
    // Cifrado, o datos guardados en otro archivo (bit 2 de lo incompatible).
    if numero(32, 4)? != 0 || numero(4, 4)? == 3 && numero(72, 8)? & 4 != 0 {
        return Err(Mala::Rara);
    }
    let (sitio, largo) = (numero(8, 8)?, numero(16, 4)?);
    let base = if sitio == 0 {
        None
    } else {
        let (sitio, largo) = (
            usize::try_from(sitio).map_err(|_| Mala::Rota)?,
            usize::try_from(largo).map_err(|_| Mala::Rota)?,
        );
        let ruta = sitio
            .checked_add(largo)
            .filter(|_| largo < 1024)
            .and_then(|fin| b.get(sitio..fin))
            .and_then(|x| std::str::from_utf8(x).ok())
            .ok_or(Mala::Rota)?;
        Some(ruta.to_owned())
    };
    Ok(Cabecera {
        base,
        virtual_: numero(24, 8)?,
    })
}

/// El disco y sus capas, de arriba abajo, con archivos nuestros. Sin nada debajo del último.
pub(super) fn cadena(capas: &[PathBuf]) -> String {
    let mut x = Value::Null;
    for ruta in capas.iter().rev() {
        x = json!({"driver":"qcow2","file":{"driver":"file","filename":ruta},"backing":x});
    }
    format!("json:{x}")
}

/// Ejecuta `qemu-img` con poca prioridad. Devuelve su código y lo primero que ha escrito.
fn correr(
    carpeta: &Path,
    args: &[&str],
    tope: Duration,
    seguir: &mut Seguir<'_>,
) -> Result<(i32, Vec<u8>), Error> {
    correr_hasta(carpeta, args, TOPE_SALIDA, tope, seguir)
}
fn correr_hasta(
    carpeta: &Path,
    args: &[&str],
    largo: u64,
    tope: Duration,
    seguir: &mut Seguir<'_>,
) -> Result<(i32, Vec<u8>), Error> {
    let salida = carpeta.join("salida");
    let mut hijo = Command::new("prlimit")
        .arg(format!("--as={MEMORIA}"))
        .args([
            "--core=0", "--", "nice", "-n", "19", "ionice", "-c", "3", "qemu-img",
        ])
        .args(args)
        .current_dir(carpeta)
        .env_clear()
        .env("PATH", std::env::var_os("PATH").unwrap_or_default())
        .env("LC_ALL", "C")
        .stdin(Stdio::null())
        .stdout(File::create(&salida)?)
        .stderr(Stdio::null())
        .spawn()?;
    let fin = Instant::now() + tope;
    let codigo = loop {
        match hijo.try_wait() {
            Ok(Some(s)) => break s.code(),
            Ok(None) => {}
            Err(e) => {
                let _ = hijo.kill();
                let _ = hijo.wait();
                return Err(e.into());
            }
        }
        let parar = seguir()
            .err()
            .or_else(|| (Instant::now() > fin).then(|| Dejado("Ha tardado demasiado.").into()));
        if let Some(e) = parar {
            let _ = hijo.kill();
            let _ = hijo.wait();
            return Err(e);
        }
        thread::sleep(Duration::from_millis(100));
    };
    let mut texto = Vec::new();
    File::open(salida)?.take(largo).read_to_end(&mut texto)?;
    Ok((codigo.ok_or("qemu-img se ha cortado.")?, texto))
}

#[derive(Debug, PartialEq, Clone, Copy)]
pub(super) enum Estado {
    Bien,
    /// Sitio que no usa nadie. No es grave.
    Sitio,
    Danado,
    /// No se ha podido saber.
    NoSe,
}
impl Estado {
    pub fn clave(self) -> &'static str {
        match self {
            Self::Bien => "bien",
            Self::Sitio => "sitio",
            Self::Danado => "danado",
            Self::NoSe => "nose",
        }
    }
}

/// Comprobación de solo lectura de la capa de arriba.
pub(super) fn comprobar(
    carpeta: &Path,
    disco: &Path,
    tope: Duration,
    seguir: &mut Seguir<'_>,
) -> Result<Estado, Error> {
    let solo = cadena(std::slice::from_ref(&disco.to_path_buf()));
    let (codigo, texto) = correr(carpeta, &["check", "--output=json", &solo], tope, seguir)?;
    let x: Value = serde_json::from_slice(&texto).unwrap_or(Value::Null);
    let hay = |k: &str| x[k].as_u64().is_some_and(|n| n > 0);
    Ok(match codigo {
        _ if hay("corruptions") => Estado::Danado,
        _ if hay("check-errors") => Estado::NoSe,
        0 => Estado::Bien,
        2 => Estado::Danado,
        3 => Estado::Sitio,
        _ => Estado::NoSe,
    })
}

/// Bytes de esa capa que no son ceros: lo que seguirá ocupando al compactar. `None` si no se puede saber.
pub(super) fn datos(
    carpeta: &Path,
    disco: &Path,
    tope: Duration,
    seguir: &mut Seguir<'_>,
) -> Result<Option<u64>, Error> {
    let solo = cadena(std::slice::from_ref(&disco.to_path_buf()));
    let args = ["map", "--output=json", &solo];
    // Un disco muy troceado da una lista larga; si no cabe entera, no se entiende y no se sabe.
    let (codigo, texto) = correr_hasta(carpeta, &args, 32 << 20, tope, seguir)?;
    let x: Option<Vec<Value>> = serde_json::from_slice(&texto).ok();
    let Some(tramos) = x.filter(|_| codigo == 0) else {
        return Ok(None);
    };
    let mut f = File::open(disco)?;
    let (mut b, mut total) = (vec![0; 1 << 16], 0u64);
    for t in tramos
        .iter()
        .filter(|t| t["data"] == true && t["zero"] == false)
    {
        let Some(largo) = t["length"].as_u64() else {
            return Ok(None);
        };
        // Lo comprimido no dice dónde está: se cuenta entero.
        let Some(sitio) = t["offset"].as_u64() else {
            total = total.saturating_add(largo);
            continue;
        };
        f.seek(SeekFrom::Start(sitio))?;
        let mut queda = largo;
        while queda > 0 {
            seguir()?;
            let n = queda.min(b.len() as u64) as usize;
            if f.read_exact(&mut b[..n]).is_err() {
                return Ok(None);
            }
            if b[..n].iter().any(|x| *x != 0) {
                total = total.saturating_add(n as u64);
            }
            queda -= n as u64;
        }
    }
    Ok(Some(total))
}

/// Lo que ocuparía un disco suelto con todo lo que hoy ve la máquina: los bloques escritos de toda la cadena, no su tamaño.
pub(super) fn medir(
    carpeta: &Path,
    capas: &[PathBuf],
    tope: Duration,
    seguir: &mut Seguir<'_>,
) -> Result<Option<u64>, Error> {
    let origen = cadena(capas);
    let args = ["measure", "--output=json", "-O", "qcow2", &origen];
    let (codigo, texto) = correr(carpeta, &args, tope, seguir)?;
    let x: Value = serde_json::from_slice(&texto).unwrap_or(Value::Null);
    Ok(x["required"].as_u64().filter(|_| codigo == 0))
}

/// Repara esa copia. Solo vale si después sale limpia.
pub(super) fn reparar(
    carpeta: &Path,
    disco: &Path,
    tope: Duration,
    seguir: &mut Seguir<'_>,
) -> Result<bool, Error> {
    let solo = cadena(std::slice::from_ref(&disco.to_path_buf()));
    correr(carpeta, &["check", "-q", "-r", "all", &solo], tope, seguir)?;
    Ok(comprobar(carpeta, disco, tope, seguir)? == Estado::Bien)
}

/// Lo mismo en un archivo nuevo, conservando la capa de la que cuelga: `capas` es el disco y lo de debajo. El nuevo queda
/// apuntando a `escrita`, la ruta que llevaba el original; con `suelto` lleva dentro lo de debajo y no apunta a nada.
/// `Ok(false)`: no ha quedado bien o no es igual.
pub(super) fn compactar(
    carpeta: &Path,
    capas: &[PathBuf],
    nuevo: &Path,
    escrita: Option<&str>,
    suelto: bool,
    tope: Duration,
    seguir: &mut Seguir<'_>,
) -> Result<bool, Error> {
    let origen = cadena(capas);
    let texto = |p: &Path| p.to_str().map(str::to_owned).ok_or("Ruta no válida.");
    let destino = texto(nuevo)?;
    let debajo = capas.get(1).filter(|_| !suelto);
    let debajo = debajo.map(|p| texto(p)).transpose()?;
    let mut args = vec!["convert", "-q", "-O", "qcow2"];
    if let Some(d) = &debajo {
        args.extend(["-B", d, "-F", "qcow2"]);
    }
    args.extend([origen.as_str(), &destino]);
    if correr(carpeta, &args, tope, seguir)?.0 != 0 {
        return Ok(false);
    }
    if comprobar(carpeta, nuevo, tope, seguir)? != Estado::Bien {
        return Ok(false);
    }
    // Se compara todo lo que vería la máquina, con las mismas capas debajo.
    let mut del_nuevo = capas.to_vec();
    *del_nuevo.first_mut().ok_or("Falta el disco.")? = nuevo.into();
    if suelto {
        del_nuevo.truncate(1);
    }
    let del_nuevo = cadena(&del_nuevo);
    if correr(
        carpeta,
        &["compare", "-q", &origen, &del_nuevo],
        tope,
        seguir,
    )?
    .0 != 0
    {
        return Ok(false);
    }
    if let Some(ruta) = escrita {
        let args = ["rebase", "-q", "-u", "-F", "qcow2", "-b", ruta, &destino];
        if correr(carpeta, &args, tope, seguir)?.0 != 0 {
            return Ok(false);
        }
    }
    let quedo = cabecera(nuevo)?.ok();
    let antes = capas.first().map(|p| cabecera(p)).transpose()?;
    Ok(quedo.is_some_and(|q| {
        q.base.as_deref() == escrita
            && antes.and_then(Result::ok).map(|a| a.virtual_) == Some(q.virtual_)
    }))
}

/// Guarda lo que llegue dejando huecos donde hay ceros, para no llenar el disco de nada.
pub(super) fn guardar(
    datos: &mut dyn Read,
    destino: &Path,
    seguir: &mut Seguir<'_>,
) -> Result<(), Error> {
    let mut f = File::create_new(destino)?;
    let (mut b, mut total) = (vec![0; 1 << 20], 0u64);
    loop {
        seguir()?;
        let n = datos.read(&mut b)?;
        if n == 0 {
            break;
        }
        total += n as u64;
        if b[..n].iter().all(|x| *x == 0) {
            f.seek(SeekFrom::Current(n.try_into()?))?;
        } else {
            f.write_all(&b[..n])?;
        }
    }
    f.set_len(total)?;
    Ok(())
}

#[cfg(test)]
#[path = "pruebas_qemu.rs"]
mod pruebas;
