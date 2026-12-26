//! Traer un disco ya hecho, por ejemplo de VirtualBox: se sube, se convierte a qcow2 y sale un escritorio propio.
//! No toca la base: cada uno es una carpeta con su ficha en `datos/traidos`, y su disco no llega al almacén hasta que se crea.
mod convertir;
pub(super) mod disco;

use super::*;
use binario::{crear_carpeta, libre};
use faenas::Reserva;
use recursos::{Fallo, Res, conflicto, falta, mal, resolver};
use rusqlite::OptionalExtension;
use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    fs,
    io::{self, Read},
    path::PathBuf,
    sync::{
        Arc, LazyLock, Mutex, MutexGuard, PoisonError,
        atomic::{AtomicBool, AtomicU8, Ordering},
    },
};
use tokio::io::{AsyncSeekExt, AsyncWriteExt};

const TROZO: u64 = 64 << 20;
const RESERVA: u64 = 5 * motor::GIB as u64;
/// Cada uno ocupa varios gigas: no se dejan acumular.
const PENDIENTES: usize = 3;
const CADUCAN: f64 = 48. * 3600.;
const GRANDE: &str =
    "No queda sitio en el servidor para ese disco. Borra algún medio, plantilla o escritorio.";

#[derive(Serialize, Deserialize, Clone, Default)]
struct Ficha {
    id: String,
    dueno: i64,
    usuario: String,
    archivo: String,
    tam: u64,
    /// «subiendo», «preparando», «listo», «copiando» o «error».
    estado: String,
    aviso: String,
    tocado: f64,
    /// El tamaño máximo, en GB, del disco por dentro cuando se subió.
    max_gb: i64,
    info: Option<Info>,
    /// El escritorio que se está creando con él.
    escritorio: String,
}

#[derive(Serialize, Deserialize, Clone, Default)]
struct Info {
    formato: String,
    /// Bytes del disco por dentro y lo que ocupa ya convertido.
    virtual_bytes: u64,
    ocupa: u64,
    ram: Option<i64>,
    cpu: Option<i64>,
    uefi: Option<bool>,
    windows: Option<bool>,
}

/// Lo que solo vale mientras el portal está en marcha.
#[derive(Clone, Default)]
struct Vivo {
    cortar: Arc<AtomicBool>,
    pct: Arc<AtomicU8>,
    /// Hay quien está escribiendo un trozo, convirtiendo o copiando.
    ocupado: bool,
}

static VIVOS: LazyLock<Mutex<HashMap<PathBuf, Vivo>>> = LazyLock::new(Mutex::default);
fn vivos() -> MutexGuard<'static, HashMap<PathBuf, Vivo>> {
    VIVOS.lock().unwrap_or_else(PoisonError::into_inner)
}

fn raiz(bd: &Connection) -> Result<PathBuf, Error> {
    let base = bd.path().ok_or("La base no está en un archivo.")?;
    Ok(Path::new(base).with_file_name("traidos"))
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
        eprintln!("No se ha podido apuntar el disco traído: {e}");
    }
}
fn quitar(carpeta: &Path) {
    let _ = fs::remove_dir_all(carpeta);
}
fn tam_de(carpeta: &Path) -> u64 {
    fs::metadata(carpeta.join("origen")).map_or(0, |m| m.len())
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

/// Fuera lo de quien ya no está y lo que nadie ha tocado en dos días.
fn barrer(bd: &Connection, raiz: &Path, ahora: f64) -> Result<(), Error> {
    for (carpeta, f) in todas(raiz) {
        let mut v = vivos();
        let ocupado = v.get(&carpeta).is_some_and(|x| x.ocupado);
        let fuera = !existe(bd, &f)?;
        if f.estado != "copiando" && (fuera || !ocupado && f.tocado < ahora - CADUCAN) {
            if let Some(x) = v.remove(&carpeta) {
                x.cortar.store(true, Ordering::SeqCst);
            }
            quitar(&carpeta);
        }
    }
    Ok(())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let docente =
        |f: fn(&mut Contexto<'_>) -> Result<Cambio, Error>| Some(Ruta::nueva(Rol::Docente, f));
    // El archivo lo atiende «recibir» y crear, «crear».
    let aparte = || {
        Some(Ruta::nueva(Rol::Docente, |_| {
            Err("Falta el archivo.".into())
        }))
    };
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["traidos"]) => docente(|c| resolver(ver(c))),
        (&Method::POST, ["traidos"]) => docente(|c| resolver(nuevo(c))),
        (&Method::DELETE, ["traidos", id]) if !id.is_empty() => docente(|c| resolver(borrar(c))),
        (&Method::PUT, ["traidos", id, "datos"]) if !id.is_empty() => aparte(),
        (&Method::POST, ["traidos", id, "crear"]) if !id.is_empty() => aparte(),
        _ => None,
    }
}

/// La suya, o la de alguien de su categoría si es gestor.
fn gobernada(c: &Contexto<'_>) -> Res<(PathBuf, Ficha)> {
    let id = c.camino[1];
    let no = || falta("Ese disco no existe.");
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
    let raiz = raiz(c.bd)?;
    barrer(c.bd, &raiz, c.ahora)?;
    let p = c.persona;
    let mut lista = vec![];
    for (carpeta, f) in todas(&raiz) {
        let suya = f.dueno == p.id;
        if !(p.rol == Rol::Admin || suya || p.rol == Rol::Gestor && p.alcanza(c.bd, f.dueno)?) {
            continue;
        }
        let nombre: Option<String> =
            c.bd.query_row("SELECT nombre FROM personas WHERE id=?", [f.dueno], |r| {
                r.get(0)
            })
            .optional()
            .map_err(Error::from)?;
        let pct = vivos()
            .get(&carpeta)
            .map_or(0, |v| v.pct.load(Ordering::SeqCst));
        lista.push(json!({"id":f.id,"archivo":f.archivo,"tam":f.tam,"recibido":tam_de(&carpeta),"estado":f.estado,
            "aviso":f.aviso,"pct":pct,"mio":suya,"dueno_nombre":nombre,"info":f.info,"escritorio":f.escritorio}));
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"traidos":lista,"max_gb":max_gb(c.bd)?}),
        None,
    ))
}

fn nuevo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    let archivo: String = d["archivo"]
        .as_str()
        .unwrap_or("")
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or("")
        .chars()
        .filter(|x| !x.is_control())
        .take(255)
        .collect();
    let archivo = archivo.trim();
    if archivo.is_empty() {
        return mal("Elige un archivo.");
    }
    let tam = d["tam"].as_u64().unwrap_or(0);
    if tam == 0 {
        return mal("Elige un archivo que no esté vacío.");
    }
    let max = max_gb(c.bd)?;
    if tam
        > (max.max(0) as u64)
            .saturating_add(1)
            .saturating_mul(motor::GIB as u64)
    {
        return Err(Fallo::Aviso(
            StatusCode::PAYLOAD_TOO_LARGE,
            format!("El archivo ocupa demasiado: el máximo son {max} GB."),
        ));
    }
    let (usuario, grupo): (String, String) =
        c.bd.query_row(
            "SELECT usuario,grupo FROM personas WHERE id=?",
            [c.persona.id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .map_err(Error::from)?;
    // Lo que se sube acaba siendo un medio grande y un escritorio: quien no puede crearlos, tampoco esto.
    for alta in [crear::Alta::Medio, crear::Alta::Escritorio] {
        if let Some(f) = crear::limites(c, c.persona, &grupo, "", 0, true, alta)? {
            return Err(Fallo::Hecho(f));
        }
    }
    let raiz = raiz(c.bd)?;
    barrer(c.bd, &raiz, c.ahora)?;
    let ya = todas(&raiz);
    if ya.iter().filter(|x| x.1.dueno == c.persona.id).count() >= PENDIENTES {
        return conflicto(format!(
            "Ya tienes {PENDIENTES} discos pendientes. Crea o quita alguno antes."
        ));
    }
    crear_carpeta(&raiz).map_err(Error::from)?;
    let apalabrado: u64 = ya
        .iter()
        .filter(|x| x.1.estado == "subiendo")
        .map(|x| x.1.tam.saturating_sub(tam_de(&x.0)))
        .sum();
    // El origen y lo convertido están a la vez.
    let hace_falta = tam.saturating_mul(2).saturating_add(RESERVA);
    let pozo = c.motor.espacio()?.1.max(0) as u64;
    if libre(&raiz)?.saturating_sub(apalabrado) < hace_falta || pozo < tam.saturating_add(RESERVA) {
        return Err(Fallo::Aviso(
            StatusCode::INSUFFICIENT_STORAGE,
            GRANDE.into(),
        ));
    }
    let id = crear::clave();
    let carpeta = raiz.join(&id);
    crear_carpeta(&carpeta).map_err(Error::from)?;
    let f = Ficha {
        id: id.clone(),
        dueno: c.persona.id,
        usuario,
        archivo: archivo.to_owned(),
        tam,
        estado: "subiendo".into(),
        tocado: c.ahora,
        max_gb: max,
        ..Ficha::default()
    };
    escribir(&carpeta, &f)?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id,"trozo":TROZO}),
        Some(format!("Empieza a traer el disco «{archivo}»")),
    ))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (carpeta, f) = gobernada(c)?;
    let mut v = vivos();
    if let Some(x) = v.get(&carpeta) {
        x.cortar.store(true, Ordering::SeqCst);
    }
    // Al copiar, quien copia lo ve, deshace lo hecho y quita la carpeta.
    if f.estado != "copiando" || v.get(&carpeta).is_none_or(|x| !x.ocupado) {
        v.remove(&carpeta);
        quitar(&carpeta);
    }
    Ok(Cambio::bien(&format!(
        "Quita el disco traído «{}»",
        f.archivo
    )))
}

struct Trozo {
    carpeta: PathBuf,
    ficha: Ficha,
    desde: u64,
    largo: u64,
    pozo: u64,
    cortar: Arc<AtomicBool>,
}

/// Comprueba el turno y lo aparta: nadie más escribe en él hasta «terminar».
fn reservar(c: &mut Contexto<'_>, largo: Option<u64>) -> Res<Trozo> {
    let (carpeta, ficha) = gobernada(c)?;
    if ficha.dueno != c.persona.id {
        return falta("Ese disco no existe.");
    }
    let mut v = vivos();
    let vivo = v.entry(carpeta.clone()).or_default();
    if ficha.estado != "subiendo" || vivo.ocupado {
        return conflicto("Ese disco no está esperando datos.".into());
    }
    let recibido = tam_de(&carpeta);
    let desde = sesion::consultas::parametros(c.uri)
        .unwrap_or_default()
        .get("desde")
        .and_then(|s| s.parse::<u64>().ok());
    if desde != Some(recibido) {
        return Err(Fallo::Hecho(Cambio::json(
            StatusCode::CONFLICT,
            json!({"error":"La subida sigue por otro punto.","recibido":recibido}),
            None,
        )));
    }
    let Some(largo) = largo.filter(|&n| n > 0 && n <= TROZO && recibido + n <= ficha.tam) else {
        return Err(Fallo::Aviso(
            StatusCode::PAYLOAD_TOO_LARGE,
            "El trozo no tiene el tamaño esperado.".into(),
        ));
    };
    if libre(&carpeta)? < RESERVA.saturating_add(largo) {
        return Err(Fallo::Aviso(
            StatusCode::INSUFFICIENT_STORAGE,
            GRANDE.into(),
        ));
    }
    vivo.ocupado = true;
    let cortar = vivo.cortar.clone();
    Ok(Trozo {
        carpeta,
        ficha,
        desde: recibido,
        largo,
        pozo: c.motor.espacio()?.1.max(0) as u64,
        cortar,
    })
}

pub(super) async fn recibir(p: Arc<PortalSolo>, r: Peticion, q: Quien) -> Result<Respuesta, Error> {
    let largo = r
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok()?.parse().ok());
    let portal = p.clone();
    let (res, trozo) = tokio::task::spawn_blocking(move || {
        let mut trozo = None;
        let res = portal.operar(&q, Rol::Docente, |c| {
            resolver(reservar(c, largo).map(|t| {
                trozo = Some(t);
                Cambio::json(StatusCode::OK, json!({}), None)
            }))
        })?;
        Ok::<_, Error>((res, trozo))
    })
    .await??;
    let Some(t) = trozo else {
        return Ok(res);
    };
    if !res.status().is_success() {
        if let Some(x) = vivos().get_mut(&t.carpeta) {
            x.ocupado = false;
        }
        return Ok(res);
    }
    // Va aparte: si quien sube se marcha, lo que ha llegado se aprovecha igual.
    tokio::spawn(async move {
        let escrito = copiar(r.into_body(), &t).await;
        terminar(t, escrito)
    })
    .await?
}

async fn copiar(mut cuerpo: Incoming, t: &Trozo) -> Result<(), Error> {
    let mut f = tokio::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .mode(0o600)
        .open(t.carpeta.join("origen"))
        .await?;
    if f.metadata().await?.len() != t.desde {
        f.set_len(t.desde).await?;
    }
    f.seek(io::SeekFrom::Start(t.desde)).await?;
    let (mut va, mut fallo) = (0, None);
    while !t.cortar.load(Ordering::SeqCst) {
        let Ok(Some(Ok(x))) = tokio::time::timeout(Duration::from_secs(60), cuerpo.frame()).await
        else {
            break; // el final, un corte o demasiado silencio
        };
        if let Ok(dato) = x.into_data() {
            va += dato.len() as u64;
            if va > t.largo {
                return Err("Petición no válida.".into());
            }
            // Si no cabe, se sigue leyendo: quien sube tiene que poder recibir la explicación.
            if fallo.is_none() {
                fallo = f.write_all(&dato).await.err();
            }
        }
    }
    if let Some(e) = fallo.map_or(f.flush().await.err(), Some) {
        // Lo que haya llegado de este trozo se suelta: no quita sitio y se vuelve a mandar.
        let _ = f.set_len(t.desde).await;
        return Err(e.into());
    }
    Ok(())
}

fn terminar(mut t: Trozo, escrito: Result<(), Error>) -> Result<Respuesta, Error> {
    let mut v = vivos();
    if let Some(x) = v.get_mut(&t.carpeta) {
        x.ocupado = false;
    }
    if t.cortar.load(Ordering::SeqCst) {
        return Ok(error(StatusCode::NOT_FOUND, "Ese disco no existe."));
    }
    if let Err(e) = &escrito
        && almacenes_portal::sin_sitio(&e.to_string())
    {
        return Ok(error(StatusCode::INSUFFICIENT_STORAGE, GRANDE));
    }
    escrito?;
    let recibido = tam_de(&t.carpeta);
    let listo = recibido == t.ficha.tam;
    t.ficha.tocado = segundos()?;
    if listo {
        t.ficha.estado = "preparando".into();
    }
    escribir(&t.carpeta, &t.ficha)?;
    drop(v);
    if listo {
        convertir::lanzar(t.carpeta, t.ficha, t.pozo);
    }
    Ok(sesion::json_respuesta(
        StatusCode::OK,
        json!({"recibido":recibido,"listo":listo}),
    ))
}

struct Plan {
    carpeta: PathBuf,
    ficha: Ficha,
    volumen: String,
    capacidad: i64,
    cortar: Arc<AtomicBool>,
    pct: Arc<AtomicU8>,
    /// Que las faenas y la vigilancia no lo toquen mientras está «copiando».
    reserva: Vec<Reserva>,
}

/// El escritorio aparece ya, «copiando», con los límites de siempre. El disco se le pone después.
fn pedir(c: &mut Contexto<'_>, real: Option<&central::Real>) -> Res<(Cambio, Plan)> {
    let (carpeta, mut f) = gobernada(c)?;
    if f.dueno != c.persona.id {
        return conflicto("Solo puede crearlo quien lo ha subido.".into());
    }
    let Some(info) = f.info.clone().filter(|_| f.estado == "listo") else {
        return conflicto("Ese disco no está listo.".into());
    };
    let max = max_gb(c.bd)?;
    let gb = info.virtual_bytes.div_ceil(motor::GIB as u64).max(1);
    let gb = i64::try_from(gb).unwrap_or(i64::MAX);
    if gb > max {
        return conflicto(format!(
            "El disco mide {gb} GB por dentro y el máximo son {max} GB."
        ));
    }
    if (c.motor.espacio()?.1.max(0) as u64) < info.ocupa.saturating_add(RESERVA) {
        return Err(Fallo::Aviso(
            StatusCode::INSUFFICIENT_STORAGE,
            GRANDE.into(),
        ));
    }
    let id = crear::clave();
    let cambio = crear::nuevo_con(c, c.persona.id, "sin-plantilla", Some((&id, gb)))?;
    if !cambio.respuesta.status().is_success() {
        return Err(Fallo::Hecho(cambio));
    }
    let uuid: String =
        c.bd.query_row("SELECT uuid FROM escritorios WHERE id=?", [&id], |r| {
            r.get(0)
        })
        .map_err(Error::from)?;
    let volumen = format!("{}-{id}-g1.qcow2", c.motor.prefijo());
    let capacidad = i64::try_from(info.virtual_bytes).map_err(Error::from)?;
    let mut v = vivos();
    let vivo = v.entry(carpeta.clone()).or_default();
    if vivo.ocupado {
        return conflicto("Ese disco no está listo.".into());
    }
    let (cortar, pct) = (vivo.cortar.clone(), vivo.pct.clone());
    drop(v);
    f.estado = "copiando".into();
    f.aviso.clear();
    f.escritorio = id;
    f.tocado = c.ahora;
    let plan = Plan {
        carpeta,
        ficha: f,
        volumen,
        capacidad,
        cortar,
        pct,
        reserva: real.map(|r| Reserva::nueva(r, &uuid)).into_iter().collect(),
    };
    Ok((cambio, plan))
}

pub(super) async fn crear(p: Arc<PortalSolo>, q: Quien, datos: Option<Value>) -> Respuesta {
    let hecho = tokio::task::spawn_blocking(move || {
        let mut plan = None;
        let real = p.real().ok();
        let res = p
            .estado()?
            .operar(&p, &q, (Rol::Docente, false), datos, &[], |c| {
                resolver(pedir(c, real.as_ref()).map(|(cambio, x)| {
                    plan = Some(x);
                    cambio
                }))
            })?;
        if let Some(plan) = plan.filter(|_| res.status().is_success()) {
            vivos().entry(plan.carpeta.clone()).or_default().ocupado = true;
            escribir(&plan.carpeta, &plan.ficha)?;
            std::thread::spawn(move || copiar_al_almacen(&p, plan));
        }
        Ok::<_, Error>(res)
    })
    .await;
    match hecho {
        Ok(Ok(r)) => r,
        _ => averia(),
    }
}

/// Lee contando y se corta si se cancela.
struct Contado {
    f: fs::File,
    hecho: u64,
    total: u64,
    cortar: Arc<AtomicBool>,
    pct: Arc<AtomicU8>,
}
impl Read for Contado {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        if self.cortar.load(Ordering::SeqCst) {
            return Err(io::Error::other("Cancelado."));
        }
        let n = self.f.read(b)?;
        self.hecho += n as u64;
        let pct = self.hecho.saturating_mul(100) / self.total.max(1);
        self.pct.store(pct.min(99) as u8, Ordering::SeqCst);
        Ok(n)
    }
}

fn meter(p: &PortalSolo, plan: &mut Plan) -> Result<(), Error> {
    let salida = plan.carpeta.join("salida.qcow2");
    let f = fs::File::open(salida)?;
    let total = f.metadata()?.len();
    let mut datos = Contado {
        f,
        hecho: 0,
        total,
        cortar: plan.cortar.clone(),
        pct: plan.pct.clone(),
    };
    let _turno = p.turno_discos();
    let mut obra = copias::Obra::nueva(p);
    obra.meter(&plan.volumen, plan.capacidad, &mut datos, total)
        .map_err(|e| e.to_string())?;
    let id = &plan.ficha.escritorio;
    obra.terminar_soltando(&mut plan.reserva, |t, _| {
        let n = t.execute(
            "UPDATE escritorios SET estado='apagado',aviso='',volumen=? WHERE id=? AND estado='copiando'",
            params![plan.volumen, id],
        )?;
        if n != 1 || plan.cortar.load(Ordering::SeqCst) {
            return Err("El escritorio ya no está esperando el disco.".into());
        }
        Ok(())
    })
    .map_err(|e| e.to_string())?;
    Ok(())
}

/// Lo que quedó sin disco se elimina como cualquier escritorio.
fn deshacer(bd: &Connection, m: &mut dyn Motor, id: &str, ahora: f64) -> Result<(), Error> {
    let volumen = format!("{}-{id}-g1.qcow2", m.prefijo());
    let n = bd.execute(
        "UPDATE escritorios SET estado='borrando',volumen=? WHERE id=? AND estado='copiando'",
        params![volumen, id],
    )?;
    if n == 1 {
        bajas::eliminar(bd, m, id, ahora)?;
    }
    Ok(())
}

fn copiar_al_almacen(p: &PortalSolo, mut plan: Plan) {
    let hecho = meter(p, &mut plan);
    let mut f = plan.ficha.clone();
    if let Err(e) = &hecho {
        eprintln!("No se ha podido crear el escritorio de un disco traído: {e}");
        let id = &f.escritorio;
        let deshecho = if p.real().is_ok() {
            p.obrar(Duration::ZERO, |t, m| deshacer(t, m, id, segundos()?))
        } else {
            p.estado().and_then(|mut e| {
                let Estado { bd, motor, .. } = &mut *e;
                let (mut m, ahora) = (motor.clone(), segundos()?);
                bd.a_la_vez(|t| deshacer(t, &mut m, id, ahora))?;
                *motor = m;
                Ok(())
            })
        };
        if let Err(e) = deshecho {
            eprintln!("Y el escritorio se ha quedado sin disco: {e}");
        }
        f.estado = "listo".into();
        f.aviso = if almacenes_portal::sin_sitio(&e.to_string()) {
            "No queda sitio en el servidor para ese escritorio. Borra puntos o vacía la papelera y vuelve a crearlo."
        } else {
            "No se ha podido crear el escritorio. Vuelve a intentarlo."
        }
        .into();
        f.escritorio.clear();
    }
    let mut v = vivos();
    if let Some(x) = v.get_mut(&plan.carpeta) {
        x.ocupado = false;
    }
    if hecho.is_ok() || plan.cortar.load(Ordering::SeqCst) {
        v.remove(&plan.carpeta);
        quitar(&plan.carpeta);
    } else if let Err(e) = escribir(&plan.carpeta, &f) {
        eprintln!("No se ha podido apuntar el disco traído: {e}");
    }
}

/// Al arrancar. Antes de que nadie más mire los escritorios «copiando».
pub(super) fn retomar(bd: &Connection, m: &mut dyn Motor, ahora: f64) -> Result<(), Error> {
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
        if f.estado == "copiando" {
            if let Err(e) = deshacer(bd, m, &f.escritorio, ahora) {
                eprintln!("No se ha podido quitar un escritorio sin disco: {e}");
            }
            f.estado = "listo".into();
            f.aviso = "Se interrumpió al crear el escritorio. Vuelve a intentarlo.".into();
            f.escritorio.clear();
            escribir(&carpeta, &f)?;
        }
    }
    barrer(bd, &raiz, ahora)?;
    let pozo = m.espacio()?.1.max(0) as u64;
    for (carpeta, f) in todas(&raiz) {
        if f.estado == "preparando" {
            convertir::lanzar(carpeta, f, pozo); // empieza de nuevo
        }
    }
    Ok(())
}
