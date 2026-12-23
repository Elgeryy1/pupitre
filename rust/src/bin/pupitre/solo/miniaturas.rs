//! Capturas guardadas en los datos de pruebas. El simulador no captura el escritorio vivo.
use super::*;
use rustix::fs::{Mode, OFlags, open, openat};
use std::{io::Read, os::fd::AsRawFd, os::unix::fs::MetadataExt};

const MAXIMA: u64 = 5 * 1024 * 1024;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET, ["escritorios", id, "miniatura"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, ver))
        }
        (&Method::HEAD, ["escritorios", id, "miniatura"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, cabecera))
        }
        _ => None,
    }
}

fn id_seguro(id: &str) -> bool {
    id.len() <= 128
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

pub(super) fn guardada(bd: &Connection, id: &str) -> Option<Vec<u8>> {
    let datos = Path::new(bd.path()?).parent()?;
    let directorio = OFlags::PATH | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    let raiz = open(datos, directorio, Mode::empty()).ok()?;
    let carpeta = openat(&raiz, "capturas", directorio, Mode::empty()).ok()?;
    let fd = openat(
        &carpeta,
        format!("{id}.jpg").as_str(),
        OFlags::PATH | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::empty(),
    )
    .ok()?;
    let apuntada = File::from(fd);
    let meta = apuntada.metadata().ok()?;
    if !meta.is_file() || meta.nlink() != 1 || !(1..=MAXIMA).contains(&meta.len()) {
        return None;
    }
    // O_PATH permite comprobar el tipo sin abrir un dispositivo ni esperar a una tubería.
    // La lectura abre ese mismo descriptor comprobado aunque cambie la entrada del directorio.
    let archivo = File::open(format!("/proc/self/fd/{}", apuntada.as_raw_fd())).ok()?;
    let mut foto = Vec::new();
    archivo.take(MAXIMA + 1).read_to_end(&mut foto).ok()?;
    (!foto.is_empty() && foto.len() as u64 <= MAXIMA).then_some(foto)
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    miniatura(c, true)
}

fn cabecera(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    miniatura(c, false)
}

fn miniatura(c: &Contexto<'_>, ver: bool) -> Result<Cambio, Error> {
    let id = c.camino[1];
    if !id_seguro(id) || !fichas_entradas::visible(c, id)? {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Ese escritorio no existe.",
        ));
    }
    if let Some(fallo) = escritorios::limite_examen(c, id, if ver { "ver" } else { "cambiar" })? {
        return Ok(fallo);
    }
    let estado: String =
        c.bd.query_row("SELECT estado FROM escritorios WHERE id=?", [id], |r| {
            r.get(0)
        })?;
    let mut respuesta = if estado != "listo"
        && let Some(foto) = guardada(c.bd, id)
    {
        let largo = foto.len();
        let mut r = texto(
            StatusCode::OK,
            "image/jpeg",
            if ver { foto } else { Vec::new() },
        );
        r.headers_mut().insert(header::CONTENT_LENGTH, largo.into());
        r
    } else {
        let mut r = Response::new(
            Full::new(Bytes::new())
                .map_err(|e| match e {})
                .boxed_unsync(),
        );
        *r.status_mut() = StatusCode::NO_CONTENT;
        r
    };
    archivos::cabeceras(&mut respuesta, "no-store");
    Ok(Cambio {
        respuesta,
        registro: None,
    })
}
