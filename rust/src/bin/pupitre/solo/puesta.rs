//! Lo que Python deja hecho la primera vez: `Almacen`, `web.montar`, `Reservas.sembrar` y los avisos de `instalar.sh`.
//! Todo se puede repetir: lo que ya está no se toca.
use super::{motor::Motor, *};
use rusqlite::OptionalExtension;
use std::{
    fmt,
    os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt},
};

/// Tablas, índices, disparadores y filas de una base recién creada por Python. `tests/puesta_solo.py` comprueba que es la misma.
const TABLAS: &str = include_str!("puesta.sql");
pub(crate) const MARCA: i64 = 0x5055_5054;
const FABRICA: &str = "debian13xfce";
const BASE: &str = "base-debian13-xfce-2.qcow2"; // la 2 trae sonido
const BASES_DE_ANTES: [&str; 1] = ["base-debian13-xfce-1.qcow2"];
const VACIA: &str = ".portal.db.vacia";

/// El portal no debe ponerse en marcha así. El texto dice qué hacer. Con el código 78 el servicio no lo reintenta y con el 75 sí.
#[derive(Debug)]
pub(crate) struct NoArranca(pub u8, pub String);
impl fmt::Display for NoArranca {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.1)
    }
}
impl std::error::Error for NoArranca {}
pub(crate) fn no_arranca(codigo: u8, texto: impl Into<String>) -> Error {
    NoArranca(codigo, texto.into()).into()
}
pub(crate) fn codigo(e: &Error) -> u8 {
    e.downcast_ref::<NoArranca>().map_or(1, |e| e.0)
}

fn con_libvirt() -> bool {
    std::env::var_os("PUPITRE_LIBVIRT").is_some_and(|v| !v.is_empty())
}

/// Lo que va con el programa. Se mira antes de crear nada. Sin lo que solo quita una función, se avisa y se sigue.
pub(crate) fn programa(web: &Path) -> Result<(), Error> {
    let ayuda = web.join("../ayuda/es");
    if !ayuda.is_dir() {
        return Err(no_arranca(
            78,
            format!(
                "No se encuentra la ayuda de Pupitre. La carpeta «ayuda» va junto a la de la web: {}",
                ayuda.display()
            ),
        ));
    }
    if !con_libvirt() {
        return Ok(());
    }
    for (archivo, que) in [
        ("novnc/core/rfb.js", "la pantalla en el navegador"),
        (
            "ironrdp/iron-remote-desktop-rdp.js",
            "el escritorio remoto en el navegador",
        ),
    ] {
        if !web.join(archivo).is_file() {
            eprintln!("Falta web/{archivo}. Sin él no funciona {que}.");
        }
    }
    if !std::env::current_exe()?
        .with_file_name("conmutador")
        .is_file()
    {
        eprintln!(
            "Falta el programa «conmutador» junto a «pupitre». Sin él no funcionan las redes de prácticas."
        );
    }
    let hay = |archivo: &str, nombre: &str| {
        std::fs::read_to_string(archivo)
            .is_ok_and(|t| t.lines().any(|l| l.split(':').next() == Some(nombre)))
    };
    if !hay("/etc/passwd", "libvirt-qemu") || !hay("/etc/group", "kvm") {
        eprintln!(
            "Faltan la cuenta «libvirt-qemu» o el grupo «kvm». Instala libvirt y QEMU: sin ellos no arrancan los escritorios."
        );
    }
    Ok(())
}

pub(super) fn sin_libvirt(e: Error) -> Error {
    format!(
        "No se ha podido preparar libvirt: {e}. Comprueba que está en marcha y que esta cuenta puede usarlo (grupo «libvirt»)."
    )
    .into()
}

/// Reserva los datos para este portal y crea la base si es la primera vez. Es el mismo bloqueo que usa `web.en_uso`.
pub(super) fn reservar(base: &Path) -> Result<File, Error> {
    let datos = base.parent().ok_or("Falta la carpeta de datos.")?;
    std::fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(datos)
        .map_err(|e| {
            let datos = datos.display();
            format!("No se puede crear la carpeta de datos {datos}: {e}")
        })?;
    let llave = File::options()
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .open(base.with_file_name(".en-uso"))
        .map_err(|e| format!("No se puede escribir en {}: {e}", datos.display()))?;
    llave.try_lock().map_err(|_| {
        // Puede ser el de antes, que está terminando de cerrarse.
        no_arranca(
            75,
            "Ya hay otro portal en marcha con estos datos. Para ese antes de iniciar este.",
        )
    })?;
    match base.symlink_metadata() {
        Ok(m) if m.is_file() && m.nlink() == 1 => {}
        Ok(_) => return Err("La base debe ser un archivo de pruebas sin enlaces.".into()),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => estrenar(base, datos)?,
        Err(e) => return Err(e.into()),
    }
    Ok(llave)
}

/// Lo que solo está si aquí ya hubo un portal. Con una base vacía se limpiarían como sobrantes las portadas, las entregas y los vídeos.
fn resto(datos: &Path) -> Result<Option<&'static str>, Error> {
    for n in [
        "portal.db-wal",
        "portal.db-journal",
        ".restaurando.json",
        "secretos.json",
        "clave-ssh",
        "viajeras",
        "portadas",
        "tareas",
        "videos",
        "traidos",
        "windows",
    ] {
        let ruta = datos.join(n);
        let hay = match ruta.symlink_metadata() {
            Ok(m) if m.is_dir() => ruta.read_dir()?.next().is_some(),
            Ok(_) => true,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => false,
            Err(e) => return Err(e.into()),
        };
        if hay {
            return Ok(Some(n));
        }
    }
    Ok(None)
}

/// La base se prepara aparte: o está entera o no está.
fn estrenar(base: &Path, datos: &Path) -> Result<(), Error> {
    if let Some(n) = resto(datos)? {
        return Err(no_arranca(
            78,
            format!(
                "Falta portal.db en {}, pero hay datos de un portal anterior ({n}). No se ha tocado nada. Recupera portal.db de una copia, o elige una carpeta vacía para empezar de cero.",
                datos.display()
            ),
        ));
    }
    let nueva = base.with_file_name(VACIA);
    for cola in ["", "-journal", "-wal", "-shm"] {
        match std::fs::remove_file(base.with_file_name(format!("{VACIA}{cola}"))) {
            Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(e.into()),
            _ => {}
        }
    }
    File::options()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&nueva)?;
    let bd = Connection::open(&nueva)?;
    bd.execute_batch(&format!(
        "PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON; BEGIN; {TABLAS}
         PRAGMA application_id={MARCA}; PRAGMA user_version={}; COMMIT;",
        sesion::ESQUEMA
    ))?;
    bd.close().map_err(|(_, e)| e)?;
    File::open(&nueva)?.sync_all()?;
    std::fs::rename(&nueva, base)?;
    File::open(datos)?.sync_all()?;
    eprintln!("Se ha creado una base nueva en {}.", base.display());
    Ok(())
}

fn falta(bd: &Connection, clave: &str) -> Result<bool, Error> {
    Ok(match sesion::ajuste(bd, clave)? {
        Value::Null | Value::Bool(false) => true,
        Value::Number(n) => n.as_f64() == Some(0.),
        Value::String(s) => s.is_empty(),
        Value::Array(l) => l.is_empty(),
        Value::Object(o) => o.is_empty(),
        Value::Bool(true) => false,
    })
}
fn puesto(bd: &Connection, clave: &str) -> Result<(), Error> {
    bd.execute("INSERT INTO ajustes(clave,valor) VALUES(?,'true') ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", [clave])?;
    Ok(())
}

/// La plantilla de fábrica y lo que cada parte pone la primera vez.
pub(super) fn sembrar(bd: &Connection, motor: &dyn Motor, ahora: f64) -> Result<(), Error> {
    let antes: Option<String> = bd
        .query_row(
            "SELECT volumen FROM plantillas WHERE id=?",
            [FABRICA],
            |f| f.get(0),
        )
        .optional()?;
    match antes {
        // Como cualquier versión nueva: cada escritorio sigue con la suya hasta que se restaure, y la vieja se borra cuando no la use nadie.
        Some(v) if BASES_DE_ANTES.contains(&v.as_str()) && motor.existe_disco(BASE)? => {
            bd.execute(
                "UPDATE plantillas SET volumen=?,version=version+1 WHERE id=?",
                [BASE, FABRICA],
            )?;
            bd.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [v])?;
        }
        None if motor.existe_disco(BASE)? => {
            bd.execute("INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado) VALUES(?,'Debian 13 de clase','Escritorio en español con Firefox, LibreOffice, Geany y Python.',?,'lista',?)",
                params![FABRICA, BASE, ahora])?;
        }
        None if con_libvirt() => eprintln!(
            "No está la plantilla de fábrica ({BASE}). Cuando la copies en el almacén, reinicia el portal."
        ),
        _ => {}
    }
    // La mínima es optativa: se apunta la primera vez que su disco está. Si luego se elimina, no vuelve.
    if !minimas::es(bd, minimas::FABRICA)? && motor.existe_disco(minimas::BASE)? {
        bd.execute("INSERT OR IGNORE INTO plantillas(id,nombre,detalle,volumen,estado,creado) VALUES(?,'Debian 13 mínima','Consola de texto para redes y servicios, sin escritorio gráfico. Desde 256 MB.',?,'lista',?)",
            params![minimas::FABRICA, minimas::BASE, ahora])?;
        for rol in ["docente", "gestor"] {
            bd.execute(
                "INSERT OR IGNORE INTO compartido VALUES('plantilla',?,'rol',?)",
                [minimas::FABRICA, rol],
            )?;
        }
        minimas::marcar(bd, minimas::FABRICA)?;
    }
    // Es de todo el profesorado mientras nadie decida otra cosa.
    if falta(bd, "fabrica_compartida")? {
        for rol in ["docente", "gestor"] {
            bd.execute(
                "INSERT OR IGNORE INTO compartido VALUES('plantilla',?,'rol',?)",
                [FABRICA, rol],
            )?;
        }
        puesto(bd, "fabrica_compartida")?;
    }
    if falta(bd, "reservas_sembradas")? {
        bd.execute("INSERT OR IGNORE INTO recursos VALUES('memoria','Memoria del servidor','Aparta sitio para que una clase entera pueda encender.',0,0,1,?)", [ahora])?;
        // Apagado de fábrica: abre la gráfica del servidor a las máquinas, y eso lo decide quien administra.
        bd.execute("INSERT OR IGNORE INTO recursos VALUES('grafica','Aceleración 3D','Dibuja en 3D con la gráfica del servidor. Solo para Linux.',4,1,0,?)", [ahora + 1.])?;
        for rol in ["docente", "gestor"] {
            for r in ["memoria", "grafica"] {
                bd.execute(
                    "INSERT OR IGNORE INTO compartido VALUES('recurso',?,'rol',?)",
                    [r, rol],
                )?;
            }
        }
        for (rol, nombre, prioridad, antelacion, duracion, maximo) in [
            ("alumno", "Alumnado", 10, 30, 120, 2),
            ("docente", "Profesorado", 50, 0, 480, 60),
            ("gestor", "Gestión", 80, 0, 1440, 0),
            ("admin", "Administración", 100, 0, 0, 0),
        ] {
            bd.execute(
                "INSERT INTO reglas(nombre,prioridad,antelacion,duracion,maximo) VALUES(?,?,?,?,?)",
                params![nombre, prioridad, antelacion, duracion, maximo],
            )?;
            bd.execute(
                "INSERT INTO compartido VALUES('regla',?,'rol',?)",
                params![bd.last_insert_rowid().to_string(), rol],
            )?;
        }
        puesto(bd, "reservas_sembradas")?;
    }
    Ok(())
}

/// Con la cuenta de administración ya creada, el código no sirve. Queda si el portal cayó justo entonces.
pub(super) fn olvidar_codigo(base: &Path) -> Result<(), Error> {
    match std::fs::remove_file(base.with_file_name("codigo-instalacion")) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => Err(e.into()),
        _ => Ok(()),
    }
}
