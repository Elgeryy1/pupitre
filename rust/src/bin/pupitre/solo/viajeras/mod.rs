//! Llevar una plantilla a otro Pupitre: se saca en un solo archivo y en otro centro se sube y queda lista.
//! Cada viaje es una carpeta con su ficha en `datos/viajeras`, fuera de las copias, y caduca solo.
mod paquete;
mod qemu;
mod sacar;
mod subir;
// El mismo de «traer un disco», copiado tal cual: al unir las dos ramas se usa el suyo.
#[allow(dead_code)]
#[path = "../traer/disco.rs"]
mod disco;

use super::*;
use binario::{crear_carpeta, libre};
use recursos::{Fallo, Res, conflicto, falta, mal, resolver};
use rusqlite::OptionalExtension;
use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    fs,
    path::PathBuf,
    sync::{
        Arc, LazyLock, Mutex, MutexGuard, PoisonError,
        atomic::{AtomicBool, AtomicU8, Ordering},
    },
};
pub(super) use sacar::{descargar, pedir};
pub(super) use subir::{guardar, recibir};

const RESERVA: u64 = 5 * motor::GIB as u64;
/// Ocupan varios gigas: no se dejan acumular. Por persona y en cada sentido.
const PENDIENTES: usize = 3;
/// Lo que dura el archivo ya preparado, y lo que se guarda una subida que nadie toca.
const CADUCA_SACADA: f64 = 24. * 3600.;
const CADUCA_SUBIDA: f64 = 48. * 3600.;
const AJUSTE: &str = "plantillas_viajeras";
const GRANDE: &str =
    "No queda sitio en el servidor para esa plantilla. Borra algún medio, plantilla o escritorio.";

#[derive(Serialize, Deserialize, Clone, Default)]
struct Ficha {
    id: String,
    /// Si sale de aquí. Si no, llega.
    sale: bool,
    dueno: i64,
    usuario: String,
    nombre: String,
    /// La plantilla que se saca, o la que se está creando.
    plantilla: String,
    tam: u64,
    /// «preparando» (al sacar), «subiendo», «comprobando», «guardando», «listo» o «error».
    estado: String,
    aviso: String,
    tocado: f64,
    /// El tamaño máximo, en GB, de un disco por dentro cuando se empezó.
    max_gb: i64,
    practicas: bool,
    ram: i64,
    cpu: i64,
    /// Lo que se enseña antes de guardar, o lo que mide el archivo que sale.
    info: Option<Info>,
}

#[derive(Serialize, Deserialize, Clone, Default)]
struct Info {
    nombre: String,
    detalle: String,
    sistema: String,
    uefi: bool,
    ram: i64,
    cpu: i64,
    /// Bytes del disco por dentro y lo que ocupará en el almacén.
    tam: u64,
    ocupa: u64,
    portada: bool,
    practicas: Vec<String>,
}

/// Lo que solo vale mientras el portal está en marcha.
#[derive(Clone, Default)]
struct Vivo {
    cortar: Arc<AtomicBool>,
    pct: Arc<AtomicU8>,
    /// Hay quien está escribiendo, comprobando, preparando o guardando.
    ocupado: bool,
}

static VIVOS: LazyLock<Mutex<HashMap<PathBuf, Vivo>>> = LazyLock::new(Mutex::default);
/// Leer y convertir discos enteros, de uno en uno.
static TURNO: Mutex<()> = Mutex::new(());
fn vivos() -> MutexGuard<'static, HashMap<PathBuf, Vivo>> {
    VIVOS.lock().unwrap_or_else(PoisonError::into_inner)
}
/// Marca la carpeta como ocupada y da con qué cortarla y contar.
fn ocupar(carpeta: &Path) -> (Arc<AtomicBool>, Arc<AtomicU8>) {
    let mut v = vivos();
    let x = v.entry(carpeta.to_owned()).or_default();
    x.ocupado = true;
    x.pct.store(0, Ordering::SeqCst);
    (x.cortar.clone(), x.pct.clone())
}
/// El trabajo ha acabado. Si entretanto se ha cancelado, ahora se quita.
fn soltar(carpeta: &Path, cortar: &AtomicBool) {
    let mut v = vivos();
    if cortar.load(Ordering::SeqCst) {
        v.remove(carpeta);
        quitar(carpeta);
    } else if let Some(x) = v.get_mut(carpeta) {
        x.ocupado = false;
    }
}

fn raiz(bd: &Connection) -> Result<PathBuf, Error> {
    let base = bd.path().ok_or("La base no está en un archivo.")?;
    Ok(Path::new(base).with_file_name("viajeras"))
}
fn leer(carpeta: &Path) -> Option<Ficha> {
    let d = fs::read(carpeta.join("ficha.json")).ok()?;
    serde_json::from_slice(&d).ok()
}
fn escribir(carpeta: &Path, f: &Ficha) -> Result<(), Error> {
    let tmp = carpeta.join("ficha.nueva");
    fs::write(&tmp, serde_json::to_vec(f)?)?;
    Ok(fs::rename(tmp, carpeta.join("ficha.json"))?)
}
/// Desde otro hilo: si entretanto se ha cancelado, ya no se escribe nada.
fn apuntar(carpeta: &Path, cortar: &AtomicBool, f: &Ficha) {
    let _turno = vivos();
    if !cortar.load(Ordering::SeqCst)
        && let Err(e) = escribir(carpeta, f)
    {
        eprintln!("No se ha podido apuntar la plantilla que viaja: {e}");
    }
}
fn quitar(carpeta: &Path) {
    let _ = fs::remove_dir_all(carpeta);
}
/// Todo menos la ficha.
fn vaciar(carpeta: &Path) {
    for x in fs::read_dir(carpeta).into_iter().flatten().flatten() {
        if x.file_name() != "ficha.json" {
            let _ = fs::remove_file(x.path());
        }
    }
}
fn todas(raiz: &Path) -> Vec<(PathBuf, Ficha)> {
    let Ok(l) = fs::read_dir(raiz) else {
        return vec![];
    };
    let mut l: Vec<_> = l
        .filter_map(|x| {
            let c = x.ok()?.path();
            let f = leer(&c)?;
            Some((c, f))
        })
        .collect();
    l.sort_by(|a, b| a.1.tocado.total_cmp(&b.1.tocado));
    l
}
fn existe(bd: &Connection, f: &Ficha) -> Result<bool, Error> {
    Ok(bd
        .prepare("SELECT 1 FROM personas WHERE id=? AND usuario=?")?
        .exists(params![f.dueno, f.usuario])?)
}

/// Fuera lo de quien ya no está y lo que ha caducado. Lo que se está haciendo se deja.
pub(super) fn barrer(bd: &Connection, ahora: f64) -> Result<(), Error> {
    for (carpeta, f) in todas(&raiz(bd)?) {
        let mut v = vivos();
        let ocupado = v.get(&carpeta).is_some_and(|x| x.ocupado);
        let dura = if f.sale { CADUCA_SACADA } else { CADUCA_SUBIDA };
        if !existe(bd, &f)? {
            if let Some(x) = v.get(&carpeta) {
                x.cortar.store(true, Ordering::SeqCst);
            }
        } else if f.tocado >= ahora - dura {
            continue;
        }
        if !ocupado {
            v.remove(&carpeta);
            quitar(&carpeta);
        }
    }
    Ok(())
}

/// Al arrancar, antes de que se limpien las plantillas que se quedaron «guardando».
pub(super) fn retomar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    let raiz = raiz(bd)?;
    let Ok(l) = fs::read_dir(&raiz) else {
        return Ok(());
    };
    for x in l {
        let carpeta = x?.path();
        let Some(mut f) = leer(&carpeta) else {
            quitar(&carpeta); // a medio crear o a medio borrar
            continue;
        };
        if f.sale && f.estado == "preparando" {
            vaciar(&carpeta);
            f.estado = "error".into();
            f.aviso = "Se interrumpió al prepararla. Vuelve a sacarla.".into();
            escribir(&carpeta, &f)?;
        } else if f.estado == "guardando" {
            let hecha = bd
                .prepare("SELECT 1 FROM plantillas WHERE id=? AND estado='lista'")?
                .exists([&f.plantilla])?;
            if hecha {
                quitar(&carpeta);
                continue;
            }
            f.estado = "listo".into();
            f.aviso = "Se interrumpió al guardar la plantilla. Vuelve a intentarlo.".into();
            f.plantilla.clear();
            escribir(&carpeta, &f)?;
        }
    }
    barrer(bd, ahora)?;
    for (carpeta, f) in todas(&raiz) {
        if f.estado == "comprobando" {
            subir::lanzar(carpeta, f); // empieza de nuevo
        }
    }
    Ok(())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let docente =
        |f: fn(&mut Contexto<'_>) -> Result<Cambio, Error>| Some(Ruta::nueva(Rol::Docente, f));
    // El archivo lo atienden «descargar» y «recibir»; lo que arranca un trabajo, «pedir» y «guardar».
    let aparte = || {
        Some(Ruta::nueva(Rol::Docente, |_| {
            Err("Falta el archivo.".into())
        }))
    };
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["viajeras"]) => docente(|c| resolver(ver(c))),
        (&Method::GET | &Method::HEAD, ["viajeras", id, "archivo"]) if !id.is_empty() => aparte(),
        (&Method::POST, ["viajeras"]) => docente(|c| resolver(subir::nueva(c))),
        (&Method::POST, ["viajeras", "ajuste"]) => Some(Ruta::nueva(Rol::Admin, |c| {
            resolver(ajustar(c))
        })),
        (&Method::DELETE, ["viajeras", id]) if !id.is_empty() => docente(|c| resolver(borrar(c))),
        (&Method::PUT, ["viajeras", id, "datos"]) if !id.is_empty() => aparte(),
        (&Method::POST, ["viajeras", id, "guardar"]) if !id.is_empty() => aparte(),
        (&Method::POST, ["plantillas", id, "sacar"]) if !id.is_empty() => aparte(),
        _ => None,
    }
}

/// Administración puede quitar al resto el permiso de sacar.
fn docentes_sacan(bd: &Connection) -> Result<bool, Error> {
    Ok(sesion::ajuste(bd, AJUSTE)?["docentes"] != false)
}

fn ajustar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let Some(si) = c.datos["docentes"].as_bool() else {
        return mal("Petición no válida.");
    };
    c.bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        params![AJUSTE, json!({"docentes":si}).to_string()],
    )?;
    Ok(Cambio::bien(if si {
        "Deja al profesorado sacar sus plantillas a un archivo"
    } else {
        "Solo administración puede sacar plantillas a un archivo"
    }))
}

/// La suya, cualquiera si administra, o la de alguien de su categoría si gestiona.
fn gobernada(c: &Contexto<'_>, id: &str) -> Res<(PathBuf, Ficha)> {
    let no = || falta("Ese archivo ya no está.");
    // Del camino solo salen rutas si tiene la forma de las claves.
    if id.len() != 12 || !id.bytes().all(|b| b.is_ascii_hexdigit()) {
        return no();
    }
    let carpeta = raiz(c.bd)?.join(id);
    let Some(f) = leer(&carpeta) else { return no() };
    let p = c.persona;
    let suya = p.rol == Rol::Admin
        || f.dueno == p.id
        || p.rol == Rol::Gestor && p.alcanza(c.bd, f.dueno)?;
    if !suya || !existe(c.bd, &f)? {
        return no();
    }
    Ok((carpeta, f))
}

fn max_gb(bd: &Connection) -> Result<i64, Error> {
    Ok(sesion::ajuste(bd, "disco_maximo")?.as_i64().unwrap_or(200))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    barrer(c.bd, c.ahora)?;
    let p = c.persona;
    let mut lista = vec![];
    for (carpeta, f) in todas(&raiz(c.bd)?) {
        let mio = f.dueno == p.id;
        if !(p.rol == Rol::Admin || mio || p.rol == Rol::Gestor && p.alcanza(c.bd, f.dueno)?) {
            continue;
        }
        let dueno: Option<String> =
            c.bd.query_row("SELECT nombre FROM personas WHERE id=?", [f.dueno], |r| {
                r.get(0)
            })
            .optional()
            .map_err(Error::from)?;
        let pct = vivos()
            .get(&carpeta)
            .map_or(0, |v| v.pct.load(Ordering::SeqCst));
        let recibido = fs::metadata(carpeta.join("origen")).map_or(0, |m| m.len());
        lista.push(json!({"id":f.id,"sale":f.sale,"nombre":f.nombre,"tam":f.tam,"recibido":recibido,"estado":f.estado,
            "aviso":f.aviso,"pct":pct,"mio":mio,"dueno_nombre":dueno,"info":f.info,
            "caduca":f.tocado + if f.sale { CADUCA_SACADA } else { CADUCA_SUBIDA }}));
    }
    let docentes = docentes_sacan(c.bd)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"viajeras":lista,"max_gb":max_gb(c.bd)?,"docentes":docentes,"puede_sacar":docentes || p.rol == Rol::Admin}),
        None,
    ))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (carpeta, f) = gobernada(c, c.camino[1])?;
    let mut v = vivos();
    let ocupado = v.get(&carpeta).is_some_and(|x| x.ocupado);
    if let Some(x) = v.get(&carpeta) {
        x.cortar.store(true, Ordering::SeqCst);
    }
    // Con un trabajo en marcha, lo ve él, deshace lo hecho y quita la carpeta.
    if !ocupado {
        v.remove(&carpeta);
        quitar(&carpeta);
    }
    Ok(Cambio::bien(&format!(
        "{} la plantilla «{}»",
        if f.sale {
            "Quita el archivo de"
        } else {
            "Deja de subir"
        },
        f.nombre
    )))
}

/// La carpeta nueva y su ficha, si quien pide no tiene ya demasiadas.
fn abrir_viaje(c: &Contexto<'_>, mut f: Ficha) -> Res<(PathBuf, Ficha)> {
    barrer(c.bd, c.ahora)?;
    let raiz = raiz(c.bd)?;
    let ya = todas(&raiz);
    if ya
        .iter()
        .filter(|x| x.1.dueno == c.persona.id && x.1.sale == f.sale)
        .count()
        >= PENDIENTES
    {
        return conflicto(format!(
            "Ya tienes {PENDIENTES} pendientes. Quita alguno antes."
        ));
    }
    f.usuario =
        c.bd.query_row(
            "SELECT usuario FROM personas WHERE id=?",
            [c.persona.id],
            |r| r.get(0),
        )
        .map_err(Error::from)?;
    f.id = crear::clave();
    f.dueno = c.persona.id;
    f.tocado = c.ahora;
    f.max_gb = max_gb(c.bd)?;
    let carpeta = raiz.join(&f.id);
    crear_carpeta(&carpeta).map_err(Error::from)?;
    escribir(&carpeta, &f)?;
    Ok((carpeta, f))
}

fn sin_sitio<T>() -> Res<T> {
    Err(Fallo::Aviso(
        StatusCode::INSUFFICIENT_STORAGE,
        GRANDE.into(),
    ))
}
