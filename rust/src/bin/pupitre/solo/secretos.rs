//! Archivo privado de credenciales, compatible con el portal de Python.
use super::{Connection, Error, Respuesta, StatusCode, Value, ajustes_correo::imprimible, error};
use rustix::{
    fd::OwnedFd,
    fs::{AtFlags, Mode, OFlags, fchmod, fsync, open, openat, renameat, unlinkat},
    io::Errno,
};
use std::{
    collections::BTreeMap,
    fs::File,
    io::{Read, Write},
    os::unix::fs::MetadataExt,
    path::Path,
};

const ARCHIVO: &str = "secretos.json";
const MAXIMO: usize = 1024 * 1024;
const LECTURA: &str = "No se puede leer el archivo de credenciales.";
const ESCRITURA: &str = "No se puede guardar el archivo de credenciales.";
const FLAGS: OFlags = OFlags::CLOEXEC.union(OFlags::NOFOLLOW);

pub(super) fn peticion(
    datos: &Value,
    campo: &str,
    anterior: Option<&str>,
    cambia_destino: bool,
) -> Result<Option<String>, Respuesta> {
    let nueva = match &datos[campo] {
        Value::Null => "",
        Value::String(s) if s.chars().take(2001).count() <= 2000 && s.chars().all(imprimible) => s,
        _ => {
            return Err(error(
                StatusCode::BAD_REQUEST,
                "Revisa la contraseña o el secreto.",
            ));
        }
    };
    if !nueva.is_empty() {
        return Ok(Some(nueva.to_owned()));
    }
    if datos[format!("quitar_{campo}")] == true {
        return Ok(None);
    }
    if anterior.is_some() && cambia_destino {
        return Err(error(
            StatusCode::CONFLICT,
            "Has cambiado el servidor o su comprobación. Escribe otra vez la contraseña o el secreto.",
        ));
    }
    Ok(anterior.map(str::to_owned))
}

fn directorio(bd: &Connection, fallo: &'static str) -> Result<OwnedFd, Error> {
    let carpeta = bd
        .path()
        .map(Path::new)
        .and_then(Path::parent)
        .ok_or(fallo)?;
    Ok(open(
        carpeta,
        FLAGS | OFlags::RDONLY | OFlags::DIRECTORY,
        Mode::empty(),
    )
    .map_err(|_| fallo)?)
}

fn existente(dir: &OwnedFd, fallo: &'static str) -> Result<Option<File>, Error> {
    let archivo = match openat(
        dir,
        ARCHIVO,
        FLAGS | OFlags::RDONLY | OFlags::NONBLOCK,
        Mode::empty(),
    ) {
        Err(Errno::NOENT) => return Ok(None),
        Err(_) => return Err(fallo.into()),
        Ok(fd) => File::from(fd),
    };
    let meta = archivo.metadata().map_err(|_| fallo)?;
    if !meta.is_file()
        || meta.nlink() != 1
        || meta.mode() & 0o077 != 0
        || meta.len() > MAXIMO as u64
    {
        return Err(fallo.into());
    }
    Ok(Some(archivo))
}

pub(super) fn leer(bd: &Connection) -> Result<BTreeMap<String, String>, Error> {
    let dir = directorio(bd, LECTURA)?;
    let Some(archivo) = existente(&dir, LECTURA)? else {
        return Ok(BTreeMap::new());
    };
    let mut bytes = Vec::new();
    archivo
        .take(MAXIMO as u64 + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| LECTURA)?;
    if bytes.len() > MAXIMO {
        return Err(LECTURA.into());
    }
    Ok(serde_json::from_slice(&bytes).map_err(|_| LECTURA)?)
}

pub(super) fn guardar(bd: &Connection, secretos: &BTreeMap<String, String>) -> Result<(), Error> {
    let bytes = serde_json::to_vec(secretos).map_err(|_| ESCRITURA)?;
    if bytes.len() > MAXIMO {
        return Err(ESCRITURA.into());
    }
    let dir = directorio(bd, ESCRITURA)?;
    let nombre = format!(".secretos-{:032x}.tmp", rand::random::<u128>());
    let modo = Mode::RUSR | Mode::WUSR;
    let fd = openat(
        &dir,
        nombre.as_str(),
        FLAGS | OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL,
        modo,
    )
    .map_err(|_| ESCRITURA)?;
    let mut archivo = File::from(fd);
    let sustituir = (|| -> Result<(), Error> {
        fchmod(&archivo, modo).map_err(|_| ESCRITURA)?;
        archivo.write_all(&bytes).map_err(|_| ESCRITURA)?;
        archivo.sync_all().map_err(|_| ESCRITURA)?;
        existente(&dir, ESCRITURA)?;
        renameat(&dir, nombre.as_str(), &dir, ARCHIVO).map_err(|_| ESCRITURA)?;
        Ok(())
    })();
    if sustituir.is_err() {
        let _ = unlinkat(&dir, nombre.as_str(), AtFlags::empty());
    }
    sustituir?;
    fsync(&dir).map_err(|_| ESCRITURA)?;
    Ok(())
}
