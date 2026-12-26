//! Sacar: se juntan las capas del disco en una copia, sin tocar el original, y el tar se compone al descargarlo.
use super::paquete::{self, DISCO, Indice, PORTADA, PRACTICAS, Parte, Tramo, VARIABLES};
use super::{disco::Formato, *};
use percent_encoding::{NON_ALPHANUMERIC, utf8_percent_encode};
use std::{
    fs::File,
    io::{self, Read},
};

/// Las capas que se siguen como mucho. Una plantilla normal tiene una o dos.
const CAPAS: usize = 16;
const CAMBIADA: &str =
    "La plantilla ha cambiado o se ha eliminado mientras se preparaba. Vuelve a sacarla.";

fn permiso(c: &Contexto<'_>) -> Res<()> {
    if c.persona.rol != Rol::Admin && !docentes_sacan(c.bd)? {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Administración no permite sacar plantillas a un archivo.".into(),
        ));
    }
    Ok(())
}

fn solicitar(c: &mut Contexto<'_>) -> Res<(PathBuf, Ficha)> {
    let id = c.camino[1];
    let no = || falta("Esa plantilla no está disponible.");
    let t = c
        .bd
        .query_row(
            "SELECT nombre,dueno,volumen,estado FROM plantillas WHERE id=? AND estado NOT IN('papelera','convertida')",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get(1)?, r.get::<_, String>(2)?, r.get::<_, String>(3)?)),
        )
        .optional()?;
    let Some((nombre, dueno, volumen, estado)) = t else {
        return no();
    };
    if !plantillas::gobierna(c.bd, c.persona, id, dueno)? {
        return no();
    }
    permiso(c)?;
    if estado != "lista" {
        return conflicto("La plantilla se está guardando. Espera a que termine.".into());
    }
    let d = c.datos;
    let numero = |k: &str, serie: i64| d.get(k).map_or(Some(serie), Value::as_i64);
    let (Some(ram), Some(cpu)) = (
        numero("ram", 2048).filter(|n| paquete::RAMS.contains(n)),
        numero("cpu", 2).filter(|n| (1..=4).contains(n)),
    ) else {
        return mal("Revisa la memoria y los procesadores.");
    };
    if todas(&raiz(c.bd)?).iter().any(|x| {
        x.1.sale && x.1.plantilla == id && x.1.dueno == c.persona.id && x.1.estado != "error"
    }) {
        return conflicto("Ya tienes un archivo de esta plantilla. Descárgalo o quítalo.".into());
    }
    // La copia de las capas y el disco ya junto están a la vez.
    let ocupa = espacio::peso(c.motor, &volumen, true)?.max(0) as u64;
    let datos = raiz(c.bd)?;
    if libre(datos.parent().unwrap_or(&datos))? < ocupa.saturating_mul(2).saturating_add(RESERVA) {
        return sin_sitio();
    }
    abrir_viaje(
        c,
        Ficha {
            sale: true,
            nombre,
            plantilla: id.to_owned(),
            estado: "preparando".into(),
            practicas: d["practicas"] == true,
            ram,
            cpu,
            ..Ficha::default()
        },
    )
}

pub(crate) async fn pedir(p: Arc<PortalSolo>, q: Quien, datos: Option<Value>) -> Respuesta {
    let hecho = tokio::task::spawn_blocking(move || {
        let mut plan = None;
        let res = p
            .estado()?
            .operar(&p, &q, (Rol::Docente, false), datos, &[], |c| {
                resolver(solicitar(c).map(|(carpeta, f)| {
                    let r = Cambio::json(
                        StatusCode::ACCEPTED,
                        json!({"id":f.id}),
                        Some(format!("Saca la plantilla «{}» a un archivo", f.nombre)),
                    );
                    plan = Some((carpeta, f));
                    r
                }))
            })?;
        if let Some((carpeta, f)) = plan {
            if res.status().is_success() {
                lanzar(p, carpeta, f);
            } else {
                quitar(&carpeta);
            }
        }
        Ok::<_, Error>(res)
    })
    .await;
    match hecho {
        Ok(Ok(r)) => r,
        _ => averia(),
    }
}

fn lanzar(p: Arc<PortalSolo>, carpeta: PathBuf, mut f: Ficha) {
    let (cortar, pct) = ocupar(&carpeta);
    std::thread::spawn(move || {
        let _turno = TURNO.lock().unwrap_or_else(PoisonError::into_inner);
        if !cortar.load(Ordering::SeqCst) {
            let hecho = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                preparar(&p, &carpeta, &mut f, &cortar, &pct)
            }))
            .unwrap_or_else(|_| Err("No se ha podido leer el disco.".into()));
            match hecho {
                Ok(()) => f.estado = "listo".into(),
                Err(e) => {
                    f.estado = "error".into();
                    // `qemu-img` no dice por qué ha fallado: si el disco se ha llenado mientras, es eso.
                    let lleno = libre(&carpeta).is_ok_and(|n| n < RESERVA);
                    f.aviso = if lleno { GRANDE.into() } else { e };
                    vaciar(&carpeta);
                }
            }
            f.tocado = segundos().unwrap_or(f.tocado);
            apuntar(&carpeta, &cortar, &f);
        }
        soltar(&carpeta, &cortar);
    });
}

/// Lo que se lee de la base de una vez.
struct Origen {
    nombre: String,
    detalle: String,
    volumen: String,
    nvram: String,
    equipo: String,
    visores: String,
    portada: Option<i64>,
    practicas: Vec<Value>,
}

fn origen(bd: &Connection, f: &Ficha) -> Result<Option<Origen>, Error> {
    let x = bd
        .query_row(
            "SELECT nombre,detalle,volumen,coalesce(nvram,''),equipo,coalesce(windows,''),portada FROM plantillas WHERE id=? AND estado='lista'",
            [&f.plantilla],
            |r| {
                Ok(Origen {
                    nombre: r.get(0)?,
                    detalle: r.get(1)?,
                    volumen: r.get(2)?,
                    nvram: r.get(3)?,
                    equipo: r.get(4)?,
                    visores: r.get(5)?,
                    portada: r.get(6)?,
                    practicas: vec![],
                })
            },
        )
        .optional()?;
    let Some(mut x) = x else { return Ok(None) };
    if f.practicas {
        x.practicas = practicas::para_llevar(bd, &f.plantilla, f.dueno)?;
    }
    Ok(Some(x))
}

fn equipo_de(texto: &str) -> Result<paquete::Equipo, String> {
    let mut x = json!({"so":"","firmware":"bios","tpm":0,"disco_bus":"virtio","tarjeta_red":"virtio","video":"virtio"});
    let suyo: serde_json::Map<String, Value> = serde_json::from_str(texto).unwrap_or_default();
    for (k, v) in suyo {
        if x.get(&k).is_some() {
            x[k] = v;
        }
    }
    x["tpm"] = json!(i64::from(x["tpm"] == true || x["tpm"] == 1));
    serde_json::from_value(x).map_err(|_| "No se entiende el equipo de la plantilla.".into())
}

/// Copia un disco del almacén a la carpeta, contando. Devuelve lo que ocupa.
fn bajar(
    m: &dyn Motor,
    nombre: &str,
    en: &Path,
    sigue: &mut dyn FnMut(u64) -> bool,
) -> Result<u64, String> {
    let mal = |e: io::Error| {
        if almacenes_portal::sin_sitio(&e.to_string()) {
            GRANDE.to_owned()
        } else {
            "No se ha podido copiar el disco del almacén.".to_owned()
        }
    };
    let mut de = m
        .leer_disco(nombre)
        .map_err(|_| "El almacén no deja leer el disco.")?;
    let mut sale = File::create(en).map_err(mal)?;
    Ok(paquete::resumir(&mut de, &mut sale, sigue).map_err(mal)?.0)
}

fn parte(carpeta: &Path, nombre: &str, cortar: &AtomicBool) -> Result<Parte, String> {
    let mal = |_| "No se ha podido comprobar lo preparado.".to_owned();
    let mut f = File::open(carpeta.join(nombre)).map_err(mal)?;
    let (bytes, sha256) = paquete::resumir(&mut f, &mut io::sink(), &mut |_| {
        !cortar.load(Ordering::SeqCst)
    })
    .map_err(mal)?;
    Ok(Parte {
        nombre: nombre.into(),
        bytes,
        sha256,
    })
}

fn preparar(
    p: &PortalSolo,
    carpeta: &Path,
    f: &mut Ficha,
    cortar: &Arc<AtomicBool>,
    pct: &AtomicU8,
) -> Result<(), String> {
    let interno = |e: Error| {
        eprintln!("No se ha podido sacar una plantilla: {e}");
        if almacenes_portal::sin_sitio(&e.to_string()) {
            GRANDE.to_owned()
        } else {
            "No se ha podido preparar el archivo.".to_owned()
        }
    };
    // Mientras se lee, la limpieza no se lleva ni el disco ni los de debajo.
    let (o, motor, mut reservas) = {
        let e = p.estado().map_err(interno)?;
        let o = origen(&e.bd.0, f).map_err(interno)?.ok_or(CAMBIADA)?;
        let r = e.en_obra.reservar([o.volumen.clone(), o.nvram.clone()]);
        (o, e.motor.clone(), vec![r])
    };
    let motor = motor.al_dia().map_err(interno)?;
    let mut capas = vec![o.volumen.clone()];
    let mut ocupa = 0u64;
    let mut n = 0;
    while n < capas.len() {
        let x = motor
            .contenido(&capas[n])
            .map_err(interno)?
            .ok_or("El almacén no deja leer el disco.")?;
        ocupa = ocupa.saturating_add(x.largo.max(x.ocupado));
        if let Some(base) = x.base {
            if capas.len() >= CAPAS || capas.contains(&base) {
                return Err("El disco cuelga de demasiados discos.".into());
            }
            reservas.push(
                p.estado()
                    .map_err(interno)?
                    .en_obra
                    .reservar([base.clone()]),
            );
            capas.push(base);
        }
        n += 1;
    }
    let hay = libre(carpeta).map_err(interno)?;
    if hay < ocupa.saturating_mul(2).saturating_add(RESERVA) {
        return Err(GRANDE.into());
    }
    let mut hecho = 0;
    let mut formatos = vec![];
    {
        let _discos = p.turno_discos();
        for (i, volumen) in capas.iter().enumerate() {
            let en = carpeta.join(format!("capa{i}"));
            let largo = bajar(&motor, volumen, &en, &mut |n| {
                pct.store(
                    ((hecho + n).saturating_mul(50) / ocupa.max(1)).min(50) as u8,
                    Ordering::SeqCst,
                );
                !cortar.load(Ordering::SeqCst)
            })?;
            hecho += largo;
            let mut marca = [0; 4];
            let _ = File::open(&en).and_then(|mut f| f.read_exact(&mut marca));
            formatos.push(if &marca == b"QFI\xfb" {
                Formato::Qcow2
            } else {
                Formato::Raw
            });
        }
        if !o.nvram.is_empty() && motor.contenido(&o.nvram).ok().flatten().is_some() {
            bajar(&motor, &o.nvram, &carpeta.join(VARIABLES), &mut |_| {
                !cortar.load(Ordering::SeqCst)
            })?;
        }
    }
    // Si ha cambiado mientras se leía, lo copiado puede no ser de una pieza.
    {
        let e = p.estado().map_err(interno)?;
        let sigue = origen(&e.bd.0, f)
            .map_err(interno)?
            .is_some_and(|x| x.volumen == o.volumen);
        if !sigue {
            return Err(CAMBIADA.into());
        }
    }
    drop(reservas);
    // Cada copia apunta a la de debajo, por su nombre en esta carpeta.
    for i in 0..capas.len() - 1 {
        let (esta, debajo) = (format!("capa{i}"), format!("capa{}", i + 1));
        let args = [
            "rebase".as_ref(),
            "-u".as_ref(),
            "-f".as_ref(),
            "qcow2".as_ref(),
            "-F".as_ref(),
            formatos[i + 1].qemu().as_ref(),
            "-b".as_ref(),
            debajo.as_ref(),
            "--".as_ref(),
            esta.as_ref(),
        ];
        qemu::bien(qemu::orden(
            carpeta,
            &args,
            qemu::HOLGURA,
            cortar,
            b'\n',
            |_| (),
        )?)?;
    }
    let de = carpeta.join("capa0");
    let pide = qemu::medir(carpeta, &de, formatos[0], cortar)?;
    if libre(carpeta).map_err(interno)? < pide.saturating_add(RESERVA) {
        return Err(GRANDE.into());
    }
    let junto = carpeta.join(DISCO);
    let args = [
        "convert".as_ref(),
        "-p".as_ref(),
        "-f".as_ref(),
        formatos[0].qemu().as_ref(),
        "-O".as_ref(),
        "qcow2".as_ref(),
        "--".as_ref(),
        de.as_os_str(),
        junto.as_os_str(),
    ];
    let limite = pide.saturating_add(pide / 8).saturating_add(qemu::HOLGURA);
    qemu::bien(qemu::orden(carpeta, &args, limite, cortar, b'\r', |x| {
        let t = String::from_utf8_lossy(x);
        let x = t.trim().strip_prefix('(').and_then(|t| t.split_once('/'));
        if let Some(x) = x.and_then(|(n, _)| n.parse::<f64>().ok()) {
            pct.store(50 + (x * 0.4) as u8, Ordering::SeqCst);
        }
    })?)?;
    for i in 0..capas.len() {
        let _ = fs::remove_file(carpeta.join(format!("capa{i}")));
    }
    let tam = qemu::mirar(carpeta, &junto, Formato::Qcow2, cortar)?;
    pct.store(90, Ordering::SeqCst);

    let mut indice = Indice::nuevo(o.nombre.clone(), o.detalle.clone(), equipo_de(&o.equipo)?);
    indice.ram = f.ram;
    indice.cpu = f.cpu;
    indice.tam = tam;
    if indice.sistema.starts_with("win") {
        indice.visores = serde_json::from_str(&o.visores).unwrap_or(Value::Null);
    }
    indice.partes.push(parte(carpeta, DISCO, cortar)?);
    let portada = o.portada.is_some() && copiar_portada(p, f, &o, &carpeta.join(PORTADA))?;
    if portada {
        indice.partes.push(parte(carpeta, PORTADA, cortar)?);
    }
    if carpeta.join(VARIABLES).exists() {
        indice.partes.push(parte(carpeta, VARIABLES, cortar)?);
    }
    if !o.practicas.is_empty() {
        let d = serde_json::to_vec(&o.practicas).map_err(|e| interno(e.into()))?;
        fs::write(carpeta.join(PRACTICAS), d).map_err(|e| interno(e.into()))?;
        indice.partes.push(parte(carpeta, PRACTICAS, cortar)?);
    }
    let d = serde_json::to_vec_pretty(&indice).map_err(|e| interno(e.into()))?;
    fs::write(carpeta.join(paquete::INDICE), &d).map_err(|e| interno(e.into()))?;
    f.tam = paquete::componer(&d, vec![])
        .iter()
        .map(Tramo::largo)
        .sum::<u64>()
        + indice
            .partes
            .iter()
            .map(|x| 512 + x.bytes.next_multiple_of(512))
            .sum::<u64>();
    f.info = Some(Info {
        nombre: indice.nombre,
        detalle: indice.detalle,
        sistema: indice.sistema,
        uefi: indice.uefi,
        ram: indice.ram,
        cpu: indice.cpu,
        tam,
        ocupa: indice.partes[0].bytes,
        portada,
        practicas: o
            .practicas
            .iter()
            .filter_map(|x| x["titulo"].as_str().map(str::to_owned))
            .collect(),
    });
    Ok(())
}

/// La portada en su sitio de siempre, o la que aún espera a que la coloquen.
fn copiar_portada(p: &PortalSolo, f: &Ficha, o: &Origen, en: &Path) -> Result<bool, String> {
    let datos = &p.datos;
    let version = o.portada.unwrap_or_default();
    let carpeta = datos.join("portadas");
    let foto = carpeta
        .join(".provisionales")
        .join(format!("{}.{version}", f.plantilla));
    Ok(fs::copy(foto, en).is_ok()
        || fs::copy(carpeta.join(format!("{}.jpg", f.plantilla)), en).is_ok())
}

/// Lo que hace falta para mandarlo, con los archivos ya abiertos: si se quita entretanto, la descarga acaba igual.
struct Descarga {
    tramos: Vec<Tramo>,
    nombre: String,
    etiqueta: String,
}

fn abrir(c: &mut Contexto<'_>) -> Res<Descarga> {
    let (carpeta, f) = gobernada(c, c.camino[1])?;
    // Lleva soluciones: solo lo baja quien lo ha pedido.
    if !f.sale || f.dueno != c.persona.id || f.estado != "listo" {
        return falta("Ese archivo ya no está.");
    }
    permiso(c)?;
    let roto = |_| Error::from("Falta lo preparado.");
    let d = fs::read(carpeta.join(paquete::INDICE)).map_err(roto)?;
    let indice: Indice = serde_json::from_slice(&d).map_err(Error::from)?;
    let mut partes = vec![];
    for x in &indice.partes {
        partes.push((x, File::open(carpeta.join(&x.nombre)).map_err(roto)?));
    }
    let etiqueta = format!("\"{}\"", sesion::sha256(&String::from_utf8_lossy(&d)));
    Ok(Descarga {
        tramos: paquete::componer(&d, partes),
        nombre: f.nombre,
        etiqueta,
    })
}

pub(crate) async fn descargar(
    p: Arc<PortalSolo>,
    q: Quien,
    metodo: Method,
    cabeceras: hyper::HeaderMap,
) -> Respuesta {
    let hecho = tokio::task::spawn_blocking(move || {
        let mut sale = None;
        let res = p.operar(&q, Rol::Docente, |c| {
            resolver(abrir(c).map(|x| {
                sale = Some(x);
                Cambio::json(StatusCode::OK, json!({}), None)
            }))
        })?;
        Ok::<_, Error>((res, sale))
    })
    .await;
    let Ok(Ok((res, sale))) = hecho else {
        return averia();
    };
    match sale.filter(|_| res.status().is_success()) {
        Some(d) => mandar(d, &metodo, &cabeceras).unwrap_or_else(|_| averia()),
        None => res,
    }
}

fn mandar(d: Descarga, metodo: &Method, cabeceras: &hyper::HeaderMap) -> Result<Respuesta, Error> {
    let total: u64 = d.tramos.iter().map(Tramo::largo).sum();
    let cab = |k: &str| cabeceras.get(k)?.to_str().ok();
    let mut res = texto(StatusCode::OK, "application/octet-stream", "");
    let (mut desde, mut largo) = (0, total);
    // Si el archivo ya es otro, se manda entero.
    if let Some(s) = cab("range")
        && cab("if-range").is_none_or(|t| t == d.etiqueta)
    {
        let Some((a, n)) = crate::archivos::rango(s, total) else {
            *res.status_mut() = StatusCode::RANGE_NOT_SATISFIABLE;
            res.headers_mut()
                .insert("content-range", format!("bytes */{total}").parse()?);
            return Ok(res);
        };
        (desde, largo) = (a, n);
        *res.status_mut() = StatusCode::PARTIAL_CONTENT;
        res.headers_mut().insert(
            "content-range",
            format!("bytes {a}-{}/{total}", a + n - 1).parse()?,
        );
    }
    let nombre = utf8_percent_encode(&d.nombre, NON_ALPHANUMERIC);
    let h = res.headers_mut();
    h.insert(
        header::CONTENT_DISPOSITION,
        format!(
            "attachment; filename*=UTF-8''{nombre}{}",
            paquete::EXTENSION
        )
        .parse()?,
    );
    h.insert("etag", d.etiqueta.parse()?);
    h.insert("accept-ranges", HeaderValue::from_static("bytes"));
    h.insert("content-length", largo.into());
    crate::archivos::cabeceras(&mut res, "no-store");
    if metodo != Method::HEAD {
        let tramos = d.tramos;
        match binario::por_trozos(move |w| paquete::mandar(&tramos, desde, largo, w)) {
            Ok(c) => *res.body_mut() = c,
            Err(Fallo::Aviso(s, m)) => return Ok(error(s, &m)),
            Err(_) => return Err("No se ha podido mandar.".into()),
        }
    }
    Ok(res)
}
