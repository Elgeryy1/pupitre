//! Copias de seguridad: ajustes, carpeta, listado, comprobación y programación. Sigue a `vdi/copias.py`.
//! Copiar está en `hacer.rs` y recuperar en `recuperar.rs`. Nada de lo que toca una carpeta de copias retiene la base del portal.
use super::*;
use chrono::{Datelike, Local, NaiveDateTime, TimeDelta, TimeZone};
use cifrado::Clave;
use formato::{Manifiesto, Marcha};
use sesion::ajuste;
use std::{
    fmt, io,
    io::{Read, Write},
    path::PathBuf,
    sync::{
        Condvar, MutexGuard, PoisonError,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
    time::Instant,
};
pub(crate) mod cifrado;
pub(crate) mod formato;
mod hacer;
mod por_escritorio;
mod probar;
#[cfg(test)]
mod reales;
mod recuperar;
pub(in crate::solo) use recuperar::usado;
mod sitios;
mod tar;
pub(in crate::solo) use recuperar::Obra;

const GIB: u64 = 1 << 30;
const MARCA: &str = ".copias-de-pupitre";
const PLAZO: Duration = Duration::from_secs(15);
const DESCONECTADA: &str = "La carpeta de copias no está conectada. Comprueba que el NAS o el disco externo está encendido y conectado. No se ha copiado nada en el disco del servidor.";

/// `Problema` se enseña tal cual. Lo interno solo va al registro del servicio.
#[derive(Debug)]
pub(crate) enum Fallo {
    Parada,
    Problema(StatusCode, String),
    Interno(Error),
}
pub(crate) type Res<T> = Result<T, Fallo>;
impl fmt::Display for Fallo {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Parada => f.write_str("Se ha detenido antes de terminar."),
            Self::Problema(_, s) => f.write_str(s),
            Self::Interno(e) => e.fmt(f),
        }
    }
}
impl std::error::Error for Fallo {}
impl Fallo {
    fn conflicto(s: String) -> Self {
        Self::Problema(StatusCode::CONFLICT, s)
    }
    /// Lo que se le dice a quien administra.
    fn texto(&self) -> String {
        match self {
            Self::Interno(e)
                if e.downcast_ref::<io::Error>()
                    .is_some_and(|e| e.kind() == io::ErrorKind::StorageFull) =>
            {
                "No queda sitio en el disco de copias. Haz sitio en él o elige otro disco para las copias.".into()
            }
            Self::Interno(_) => "Ha fallado. El detalle está en el registro del servicio.".into(),
            otro => otro.to_string(),
        }
    }
}
// Un fallo propio puede llegar envuelto por quien leía o escribía.
impl From<io::Error> for Fallo {
    fn from(e: io::Error) -> Self {
        e.downcast::<Self>()
            .unwrap_or_else(|e| Self::Interno(e.into()))
    }
}
impl From<Error> for Fallo {
    fn from(e: Error) -> Self {
        match e.downcast::<Self>() {
            Ok(f) => *f,
            Err(e) => match e.downcast::<io::Error>() {
                Ok(e) => (*e).into(),
                Err(e) => Self::Interno(e),
            },
        }
    }
}
impl From<rusqlite::Error> for Fallo {
    fn from(e: rusqlite::Error) -> Self {
        Self::Interno(e.into())
    }
}
impl From<serde_json::Error> for Fallo {
    fn from(e: serde_json::Error) -> Self {
        Self::Interno(e.into())
    }
}
fn mal<T>(s: &str) -> Res<T> {
    Err(Fallo::Problema(StatusCode::BAD_REQUEST, s.into()))
}
fn conflicto<T>(s: &str) -> Res<T> {
    Err(Fallo::conflicto(s.into()))
}
fn ausente<T>(s: &str) -> Res<T> {
    Err(Fallo::Problema(StatusCode::NOT_FOUND, s.into()))
}
fn bien(estado: StatusCode) -> Res<Respuesta> {
    Ok(sesion::json_respuesta(estado, json!({"ok":true})))
}

/// Llamadas que pueden no volver nunca, como las de una carpeta de red desconectada. Se hacen en otro hilo y se espera un rato.
/// Mientras ese hilo siga preso no se gasta otro.
#[derive(Default)]
struct Plazo(Arc<(Mutex<Option<Instant>>, Condvar)>);
fn tomar<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}
impl Plazo {
    fn hacer<T: Send + 'static>(&self, f: impl FnOnce() -> Res<T> + Send + 'static) -> Res<T> {
        struct Preso(Arc<(Mutex<Option<Instant>>, Condvar)>);
        impl Drop for Preso {
            fn drop(&mut self) {
                *tomar(&self.0.0) = None;
                self.0.1.notify_all();
            }
        }
        let tarde = || {
            Fallo::Problema(
                StatusCode::GATEWAY_TIMEOUT,
                "La carpeta de copias no contesta. Comprueba que el NAS está encendido y conectado a la red.".into(),
            )
        };
        let mut g = tomar(&self.0.0);
        while let Some(desde) = *g {
            let queda = PLAZO.saturating_sub(desde.elapsed());
            if queda.is_zero() {
                return Err(tarde());
            }
            g = self
                .0
                .1
                .wait_timeout(g, queda)
                .unwrap_or_else(PoisonError::into_inner)
                .0;
        }
        *g = Some(Instant::now());
        drop(g);
        let preso = Preso(self.0.clone());
        let (dar, toma) = mpsc::channel();
        std::thread::Builder::new().spawn(move || {
            let _preso = preso;
            let _ = dar.send(f());
        })?;
        toma.recv_timeout(PLAZO).map_err(|e| match e {
            mpsc::RecvTimeoutError::Timeout => tarde(),
            _ => Fallo::Interno("La carpeta de copias no se ha podido mirar.".into()),
        })?
    }
}

pub(super) enum Orden {
    Ver,
    Pedir,
    Parar,
    Ajustar,
    Mirar,
    Ordenes,
    Discos,
    Comprobar(String),
    Recuperar(String),
    Borrar(String),
    PorEscritorio,
}
pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Orden> {
    let copia = |s: &str| s.to_owned();
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["copias"]) => Orden::Ver,
        (&Method::GET | &Method::HEAD, ["copias", "discos"]) => Orden::Discos,
        (&Method::GET | &Method::HEAD, ["copias", "escritorios"]) => Orden::PorEscritorio,
        (&Method::POST, ["copias"]) => Orden::Pedir,
        (&Method::POST, ["copias", "parar"]) => Orden::Parar,
        (&Method::POST, ["copias", "ajustes"]) => Orden::Ajustar,
        (&Method::POST, ["copias", "mirar"]) => Orden::Mirar,
        (&Method::POST, ["copias", "orden"]) => Orden::Ordenes,
        (&Method::POST, ["copias", c, "comprobar"]) if !c.is_empty() => Orden::Comprobar(copia(c)),
        (&Method::POST, ["copias", c, "recuperar"]) if !c.is_empty() => Orden::Recuperar(copia(c)),
        (&Method::DELETE, ["copias", c]) if !c.is_empty() => Orden::Borrar(copia(c)),
        _ => return None,
    })
}

struct Trabajo {
    que: &'static str,
    texto: String,
    hecho: u64,
    total: u64,
    desde: f64,
}
pub(super) struct Copias {
    datos: PathBuf,
    corte: AtomicBool,
    trabajo: Mutex<Option<Trabajo>>,
    ajustando: Mutex<()>,
    plazo: Plazo,
    /// Dónde están los discos de los escritorios, para saber si las copias comparten disco con ellos.
    escritorios: Vec<PathBuf>,
}
/// El turno: solo hay una tarea de copias a la vez. Se suelta sola, también si la tarea se rompe.
struct Turno(Arc<PortalSolo>);
impl Drop for Turno {
    fn drop(&mut self) {
        *tomar(&self.0.copias.trabajo) = None;
    }
}

fn hora() -> Res<f64> {
    let t = SystemTime::now().duration_since(UNIX_EPOCH);
    Ok(t.map_err(|e| Fallo::Interno(e.into()))?.as_secs_f64())
}
pub(super) fn ajustes(bd: &Connection) -> Result<Value, Error> {
    let mut aj =
        json!({"carpeta":"","activa":false,"cada":"dia","dia":0,"hora":"03:00","conservar":7});
    if let (Some(o), Value::Object(propios)) = (aj.as_object_mut(), ajuste(bd, "copias")?) {
        o.extend(propios);
    }
    Ok(aj)
}
fn ajustar(bd: &Connection, clave: &str, v: Value) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        params![clave, v.to_string()],
    )?;
    Ok(())
}
fn apuntar_fallo(bd: &Connection, texto: &str, ahora: f64) -> Result<(), Error> {
    let u = ajuste(bd, "copias_ultima")?;
    let antes = if u["ok"] == false {
        u["fallos"].as_i64().unwrap_or(0)
    } else {
        0
    };
    let v = json!({"cuando":ahora,"ok":false,"texto":texto,"fallos":antes+1});
    ajustar(bd, "copias_ultima", v)
}
fn avisar(bd: &Connection, ok: bool, texto: &str, ahora: f64) -> Result<(), Error> {
    let v = json!({"cuando":ahora,"ok":ok,"texto":texto});
    ajustar(bd, "copias_aviso", v)
}

impl Copias {
    pub(super) fn hay_trabajo(&self) -> bool {
        tomar(&self.trabajo).is_some()
    }

    /// Quita lo que dejara a medias un corte. Si la carpeta no está o no contesta, el portal arranca igual.
    pub(super) fn abrir(
        datos: &Path,
        bd: &mut Escritor,
        uri: &str,
        almacenes: impl IntoIterator<Item = PathBuf>,
    ) -> Result<Self, Error> {
        let c = Self {
            datos: datos.canonicalize()?,
            corte: AtomicBool::new(false),
            trabajo: Mutex::new(None),
            ajustando: Mutex::new(()),
            plazo: Plazo::default(),
            escritorios: sitios::escritorios(uri, almacenes),
        };
        let aj = ajustes(&bd.0)?;
        let cortada = c
            .carpeta(&aj)
            .and_then(|d| c.plazo.hacer(move || limpiar(&d)));
        if cortada.unwrap_or(false) {
            let ahora = hora()?;
            bd.a_la_vez(|t| apuntar_fallo(t, "Se cortó al cerrarse el portal.", ahora))?;
        }
        Ok(c)
    }
    pub(super) fn trabajando(&self) -> bool {
        tomar(&self.trabajo).is_some()
    }
    /// Comprueba si la carpeta propia está conectada y si cae en el mismo disco que los escritorios.
    pub(super) fn vigilar_carpeta(&self, aj: &Value) -> (bool, bool) {
        let propia = aj["carpeta"].as_str().unwrap_or_default();
        if !propia.is_empty() && self.carpeta(aj).is_err() {
            return (true, false);
        }
        if aj["activa"] == true
            && let Ok(c) = self.carpeta(aj)
            && self
                .plazo
                .hacer({
                    let l = self.escritorios.clone();
                    move || sitios::sitio(&c, &l)
                })
                .is_ok_and(|(donde, _)| donde == "mismo")
        {
            return (false, true);
        }
        (false, false)
    }
    fn por_defecto(&self) -> PathBuf {
        if let Some(c) = std::env::var_os("VDI_COPIAS").filter(|c| !c.is_empty()) {
            return c.into();
        }
        let n = formato::nombre(&self.datos);
        self.datos.with_file_name(if n == "datos" {
            "copias".into()
        } else {
            n + "-copias"
        })
    }
    /// La carpeta, solo si es la de verdad.
    fn carpeta(&self, aj: &Value) -> Res<PathBuf> {
        let propia = aj["carpeta"].as_str().unwrap_or_default();
        if propia.is_empty() {
            let c = self.por_defecto();
            if !c.is_dir() {
                formato::crear_carpeta(&c, true)?;
            }
            return Ok(c);
        }
        let (c, aj) = (PathBuf::from(propia), aj.clone());
        self.plazo.hacer(move || {
            reconocer(&c, &aj)?;
            Ok(c)
        })
    }
    /// La clave con la que se copia ahora. Si falta, no se copia: nunca se escribe sin cifrar lo que se pidió cifrado.
    fn clave_puesta(&self, aj: &Value) -> Res<Option<Clave>> {
        let Some(id) = aj["cifrado"].as_str() else {
            return Ok(None);
        };
        match cifrado::buscar(&self.datos, id)? {
            Some(c) => Ok(Some(c)),
            None => conflicto(
                "Falta la clave de cifrado de las copias. Vuelve a escribirla en los ajustes. No se ha copiado nada sin cifrar.",
            ),
        }
    }
    /// La clave de una copia, comprobando que su manifiesto es el que se escribió.
    fn clave_de(&self, m: &Manifiesto) -> Res<Option<Clave>> {
        let Some(c) = &m.cifrado else {
            return Ok(None);
        };
        let Some(clave) = cifrado::buscar(&self.datos, &c.id)? else {
            return conflicto("Esa copia está cifrada con una clave que este servidor no tiene.");
        };
        if !m.sellado_con(&clave)? {
            return conflicto("La copia está dañada: su manifiesto no coincide con la clave.");
        }
        Ok(Some(clave))
    }
    fn corta(&self) -> Res<()> {
        if self.corte.load(Ordering::SeqCst) {
            return Err(Fallo::Parada);
        }
        Ok(())
    }
    fn dormir(&self, segundos: u64) -> Res<()> {
        // Solo al compilar para desarrollo: las pruebas no esperan lo que tarda un servidor.
        let prisa =
            cfg!(test) || cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_PRISA").is_some();
        for _ in 0..segundos * 10 {
            self.corta()?;
            std::thread::sleep(Duration::from_millis(if prisa { 5 } else { 100 }));
        }
        Ok(())
    }
    fn sigue(&self, n: u64) {
        let mut hecho = 0;
        if let Some(t) = &mut *tomar(&self.trabajo) {
            t.hecho += n;
            hecho = t.hecho;
        }
        // Solo al compilar para desarrollo: las pruebas sujetan la tarea a mitad mientras preguntan por ella, sin
        // depender de lo que tarde. Con el candado ya suelto, y «Detener» la sigue cortando.
        if cfg!(debug_assertions) && hecho > 1 << 20 {
            let sujeta = self.datos.join("sujeta-copias");
            while sujeta.exists() && self.corta().is_ok() {
                std::thread::sleep(Duration::from_millis(10));
            }
        }
    }
    fn va(&self, texto: String) {
        if let Some(t) = &mut *tomar(&self.trabajo) {
            t.texto = texto;
        }
    }
    fn cuenta(&self, total: u64) {
        if let Some(t) = &mut *tomar(&self.trabajo) {
            (t.hecho, t.total) = (0, total);
        }
    }
    fn propia(&self, ruta: &str) -> Res<PathBuf> {
        let (datos, ruta) = (self.datos.clone(), PathBuf::from(ruta));
        self.plazo.hacer(move || propia(&datos, &ruta))
    }
    /// Prueba la carpeta y le pone la señal. Si ya la tiene (es la de siempre, o la de otro servidor que se está rehaciendo), se respeta.
    fn estrenar(&self, ruta: &str) -> Res<(PathBuf, String, bool)> {
        let c = self.propia(ruta)?;
        let otra = c.clone();
        let l = self.escritorios.clone();
        let x = self.plazo.hacer(move || sitios::mirar(&otra, &l))?;
        if x.donde == "memoria" {
            return mal(
                "Esa carpeta está en la memoria del servidor y se borra al apagarlo. Elige otra.",
            );
        }
        let no = || mal("El portal no puede escribir en esa carpeta. Revisa sus permisos.");
        if !x.escribe {
            return no();
        }
        let otra = c.clone();
        match self.plazo.hacer(move || poner_senal(&otra)) {
            Ok(senal) => Ok((c, senal, x.donde == "red")),
            Err(Fallo::Interno(_)) => no(),
            Err(e) => Err(e),
        }
    }
}

fn propia(datos: &Path, ruta: &Path) -> Res<PathBuf> {
    if !ruta.is_absolute() || !ruta.is_dir() {
        return mal(
            "Esa carpeta no existe en el servidor. Créala antes y escribe la ruta completa.",
        );
    }
    let c = ruta.canonicalize()?;
    // La web y el programa van en la misma carpeta.
    let programa = std::env::var_os("PUPITRE_WEB")
        .map(PathBuf::from)
        .unwrap_or_else(|| Path::new(env!("CARGO_MANIFEST_DIR")).join("../web"))
        .canonicalize()?;
    for mala in [datos, programa.parent().unwrap_or(&programa)] {
        if c.starts_with(mala) || mala.starts_with(&c) {
            return mal("Elige una carpeta aparte, que no contenga al propio portal.");
        }
    }
    Ok(c)
}
fn leer_senal(c: &Path) -> io::Result<String> {
    let mut s = Vec::new();
    formato::abrir(&c.join(MARCA))?
        .take(4096)
        .read_to_end(&mut s)?;
    Ok(String::from_utf8_lossy(&s).into_owned())
}
fn poner_senal(c: &Path) -> Res<String> {
    let clave = |s: String| {
        s.split("Señal: ").skip(1).find_map(|x| {
            let x = x.get(..32)?;
            x.bytes()
                .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
                .then(|| x.to_owned())
        })
    };
    if let Some(s) = leer_senal(c).ok().and_then(clave) {
        return Ok(s);
    }
    let senal = format!("{:032x}", rand::random::<u128>());
    let nueva = c.join(format!("{MARCA}.{}", &senal[..8]));
    let poner = || -> Res<()> {
        let mut f = formato::crear(&nueva)?;
        f.write_all(format!("Pupitre guarda aquí sus copias de seguridad. No borres este archivo.\nSeñal: {senal}\n").as_bytes())?;
        f.sync_all()?;
        Ok(std::fs::rename(&nueva, c.join(MARCA))?)
    };
    poner().inspect_err(|_| {
        let _ = std::fs::remove_file(&nueva);
    })?;
    Ok(senal)
}
/// Sin montar, la carpeta de un NAS o de un disco externo es una carpeta vacía de este disco. Por eso lleva dentro una señal,
/// y se recuerda si estaba en otro equipo.
fn reconocer(c: &Path, aj: &Value) -> Res<()> {
    let senal = aj["senal"].as_str().unwrap_or_default();
    let esta = leer_senal(c).is_ok_and(|s| s.contains(senal));
    if !esta || !recursos::vacio(&aj["red"]) && !sitios::en_red(c) {
        return conflicto(DESCONECTADA);
    }
    Ok(())
}
/// Solo las carpetas a medias con el nombre exacto de una copia. ¿Había alguna?
fn limpiar(c: &Path) -> Res<bool> {
    let mut alguna = false;
    for x in c.read_dir()? {
        let x = x?;
        let n = x.file_name();
        let copia = n
            .to_str()
            .and_then(|n| n.strip_prefix('.')?.strip_suffix(".a-medias"));
        if copia.is_some_and(formato::es_copia) && x.file_type()?.is_dir() {
            let _ = std::fs::remove_dir_all(x.path());
            alguna = true;
        }
    }
    Ok(alguna)
}
fn texto_llano(s: &str) -> bool {
    use unicode_general_category::{GeneralCategory::*, get_general_category};
    s.chars().count() <= 300
        && s.chars().all(|c| {
            c == ' '
                || !matches!(
                    get_general_category(c),
                    Control
                        | Format
                        | Surrogate
                        | PrivateUse
                        | Unassigned
                        | LineSeparator
                        | ParagraphSeparator
                        | SpaceSeparator
                )
        })
}

/// ¿Toca hacer la copia? `u` es la última y `intento`, cuándo se empezó.
pub(super) fn toca(aj: &Value, u: &Value, intento: f64, ahora: NaiveDateTime) -> bool {
    let unix = |t: NaiveDateTime| {
        // Una hora que no existe por el cambio de hora es la siguiente.
        let l = |t| Local.from_local_datetime(&t).earliest();
        l(t).or_else(|| l(t + TimeDelta::hours(1)))
            .map_or(f64::INFINITY, |t| t.timestamp_micros() as f64 / 1e6)
    };
    let hora = aj["hora"].as_str().and_then(|s| s.split_once(':'));
    let hora = hora.and_then(|(h, m)| {
        ahora
            .date()
            .and_hms_opt(h.parse().ok()?, m.parse().ok()?, 0)
    });
    let (true, Some(mut toca)) = (aj["activa"] == true, hora) else {
        return false;
    };
    let semana = aj["cada"] == "semana";
    if semana {
        let hoy = i64::from(ahora.weekday().num_days_from_monday());
        toca -= TimeDelta::days((hoy - aj["dia"].as_i64().unwrap_or(0)).rem_euclid(7));
    }
    if toca > ahora {
        toca -= TimeDelta::days(if semana { 7 } else { 1 });
    }
    // Tres intentos más, uno por hora.
    let otra_vez = u["ok"] == false
        && u["fallos"].as_i64().unwrap_or(9) < 4
        && unix(ahora) - intento.max(u["cuando"].as_f64().unwrap_or(0.)) > 3600.;
    otra_vez || unix(toca) > intento.max(aj["desde"].as_f64().unwrap_or(0.))
}

/// Un examen en marcha, una clase que ha reservado sitio o un horario que ahora tiene encendidos sus equipos.
fn hay_clase(bd: &Connection, unix: f64, ahora: NaiveDateTime) -> Result<bool, Error> {
    let hay = bd
        .prepare("SELECT 1 FROM examenes WHERE estado IN('marcha','cerrando') UNION ALL SELECT 1 FROM reservas WHERE recurso='memoria' AND sitio=1 AND inicio<=?1 AND fin>?1")?
        .exists([unix])?;
    let hoy = ahora.date().format("%Y-%m-%d").to_string();
    let festivo = ajuste(bd, "festivos")?
        .as_array()
        .is_some_and(|l| l.iter().any(|d| d.as_str() == Some(&hoy)));
    if hay || festivo {
        return Ok(hay);
    }
    let dia = ahora.weekday().num_days_from_monday().to_string();
    let reloj = ahora.format("%H:%M").to_string();
    let mut s = bd.prepare("SELECT dias,encender,apagar,saltar FROM horarios WHERE activo=1 AND encender<>'' AND apagar<>''")?;
    let mut filas = s.query([])?;
    while let Some(f) = filas.next()? {
        let [dias, encender, apagar, saltar]: [String; 4] =
            [f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?];
        let dentro = if encender <= apagar {
            encender <= reloj && reloj < apagar
        } else {
            encender <= reloj || reloj < apagar
        };
        if dentro && dias.contains(&dia) && saltar != hoy {
            return Ok(true);
        }
    }
    Ok(false)
}

impl PortalSolo {
    pub(crate) fn vigilar_copias(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(30)).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || p.copia_a_su_hora()).await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se ha podido empezar la copia de seguridad programada.");
                }
            }
        });
    }
    fn copia_a_su_hora(self: &Arc<Self>) -> Res<()> {
        if tomar(&self.copias.trabajo).is_some() {
            return Ok(());
        }
        let (aj, u, intento) = {
            let bd = &self.estado()?.bd.0;
            (
                ajustes(bd)?,
                ajuste(bd, "copias_ultima")?,
                ajuste(bd, "copias_intento")?,
            )
        };
        if !toca(
            &aj,
            &u,
            intento.as_f64().unwrap_or(0.),
            Local::now().naive_local(),
        ) {
            return Ok(());
        }
        // La programada espera a que no haya clase; en cuanto acaba, sigue tocando y se hace.
        if hay_clase(&self.estado()?.bd.0, hora()?, Local::now().naive_local())? {
            return Ok(());
        }
        let turno = self.turno("Copia de seguridad")?;
        self.apuntar(|t, ahora| ajustar(t, "copias_intento", json!(ahora)))?;
        self.empezar_copia(turno, "El portal".into())
    }

    // Tareas
    fn turno(self: &Arc<Self>, que: &'static str) -> Res<Turno> {
        let mut t = tomar(&self.copias.trabajo);
        if t.is_some() {
            return conflicto("Ya hay una tarea de copias en marcha. Espera a que termine.");
        }
        self.copias.corte.store(false, Ordering::SeqCst);
        *t = Some(Trabajo {
            que,
            texto: "Preparando…".into(),
            hecho: 0,
            total: 0,
            desde: hora()?,
        });
        Ok(Turno(self.clone()))
    }
    /// Sigue en un hilo aparte. El turno se suelta al acabar, cuando ya está apuntado cómo ha ido.
    fn lanzar(
        self: &Arc<Self>,
        turno: Turno,
        que: &'static str,
        copia: bool,
        f: impl FnOnce(&Self) -> Res<()> + Send + 'static,
    ) -> Res<()> {
        let hilo = std::thread::Builder::new().name("copias".into());
        hilo.spawn(move || {
            let p = turno.0.clone();
            let hecho = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| f(&p)))
                .unwrap_or_else(|_| Err(Fallo::Interno("La tarea se ha roto.".into())));
            let Err(e) = hecho else { return };
            if let Fallo::Interno(e) = &e {
                eprintln!("{que}: {e}");
            }
            let (texto, parada) = (e.texto(), matches!(e, Fallo::Parada));
            let apuntado = p.apuntar(|t, ahora| {
                avisar(t, false, &texto, ahora)?;
                if copia && !parada {
                    apuntar_fallo(t, &texto, ahora)?;
                }
                Ok(())
            });
            if apuntado.is_err() {
                eprintln!("{que}: no se ha podido apuntar que ha fallado.");
            }
        })?;
        Ok(())
    }
    fn apuntar<T>(
        &self,
        f: impl FnOnce(&rusqlite::Transaction<'_>, f64) -> Result<T, Error>,
    ) -> Res<T> {
        let ahora = hora()?;
        Ok(self.estado()?.bd.a_la_vez(|t| f(t, ahora))?)
    }
    /// Como `apuntar`, pero a nombre de quien lo pide. Vuelve a mirar su permiso, que ha podido cambiar mientras se miraba la carpeta.
    pub(in crate::solo) fn escribir<T>(
        &self,
        huella: &str,
        personal: bool,
        f: impl FnOnce(&rusqlite::Transaction<'_>, &Persona, f64) -> Res<(T, Option<String>)>,
    ) -> Res<T> {
        self.apuntar(|t, ahora| {
            let p = match self.autorizar(t, huella, ahora, Rol::Admin, false, personal)? {
                Ok((c, _)) => c.persona,
                Err(r) => {
                    let e = r.map_or(StatusCode::FORBIDDEN, |r| r.status());
                    return Err(Fallo::Problema(e, "No tienes permiso.".into()).into());
                }
            };
            let (res, que) = f(t, &p, ahora)?;
            if let Some(que) = que {
                super::apuntar(t, ahora, huella, p.id, &que)?;
            }
            Ok(res)
        })
    }

    // Peticiones
    pub(super) fn atender_copias(
        self: &Arc<Self>,
        o: Orden,
        huella: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let personal = matches!(o, Orden::Ajustar | Orden::Recuperar(_));
        let ahora = hora()?;
        let puede = self.autorizar(
            &self.estado()?.bd.0,
            huella,
            ahora,
            Rol::Admin,
            false,
            personal,
        )?;
        if let Err(r) = puede {
            return Ok(r.unwrap_or_else(pendiente));
        }
        let datos = || match &datos {
            Some(d) => Ok(d),
            None => mal("Petición no válida."),
        };
        let res = match o {
            Orden::Ver => self.ver_copias(),
            Orden::PorEscritorio => self.copias_por_escritorio(),
            Orden::Pedir => self.pedir_copia(huella),
            Orden::Parar => {
                self.copias.corte.store(true, Ordering::SeqCst);
                bien(StatusCode::OK)
            }
            Orden::Ajustar => datos().and_then(|d| self.ajustar_copias(huella, d)),
            Orden::Mirar => datos().and_then(|d| self.mirar_carpeta(d)),
            Orden::Ordenes => datos().and_then(sitios::ordenes).map(ver),
            Orden::Discos => sitios::externos().map(|l| ver(l.into())),
            Orden::Comprobar(c) => self.copia(&c).and_then(|d| self.pedir_comprobar(d)),
            Orden::Recuperar(c) => self
                .copia(&c)
                .and_then(|d| self.recuperar(huella, d, datos()?)),
            Orden::Borrar(c) => self.copia(&c).and_then(|d| self.borrar_copia(huella, &d)),
        };
        match res {
            Err(Fallo::Problema(c, s)) => Ok(error(c, &s)),
            r => Ok(r?),
        }
    }
    fn carpeta_de_copias(&self) -> Res<PathBuf> {
        let aj = ajustes(&self.estado()?.bd.0)?;
        self.copias.carpeta(&aj)
    }
    fn copia(&self, nombre: &str) -> Res<PathBuf> {
        if formato::es_copia(nombre) {
            let d = self.carpeta_de_copias()?.join(nombre);
            if d.symlink_metadata().is_ok_and(|m| m.is_dir()) {
                return Ok(d);
            }
        }
        ausente("Esa copia ya no existe.")
    }
    /// Si esa copia sigue en su carpeta.
    pub(super) fn hay_copia(&self, nombre: &str) -> bool {
        self.copia(nombre).is_ok()
    }
    /// Una réplica con lo que hay ahora en el almacén. Con el motor real pregunta a libvirt, ya con el estado suelto.
    fn motor_de_copias(&self) -> Res<Central> {
        let m = self.estado()?.motor.clone();
        Ok(m.al_dia()?)
    }

    fn pedir_copia(self: &Arc<Self>, huella: &str) -> Res<Respuesta> {
        let (turno, quien) = self.escribir(huella, false, |t, p, ahora| {
            let turno = self.turno("Copia de seguridad")?;
            ajustar(t, "copias_intento", json!(ahora))?;
            let quien = t.query_row("SELECT usuario FROM personas WHERE id=?", [p.id], |r| {
                r.get(0)
            })?;
            Ok(((turno, quien), Some("Pide una copia de seguridad".into())))
        })?;
        self.empezar_copia(turno, quien)?;
        bien(StatusCode::ACCEPTED)
    }
    fn empezar_copia(self: &Arc<Self>, turno: Turno, quien: String) -> Res<()> {
        self.lanzar(turno, "Copia de seguridad", true, move |p| {
            p.hacer_copia(&quien)
        })
    }

    pub(in crate::solo) fn ajustar_copias(&self, huella: &str, d: &Value) -> Res<Respuesta> {
        let dia = d["dia"].as_i64().filter(|n| (0..=6).contains(n));
        if !d["activa"].is_boolean()
            || !matches!(d["cada"].as_str(), Some("dia" | "semana"))
            || dia.is_none()
        {
            return mal("Revisa cuándo se hacen las copias.");
        }
        let hora_buena = |s: &str| {
            let (h, m) = s.split_once(':')?;
            let n = |x: &str, tope| {
                (x.len() == 2 && x.bytes().all(|b| b.is_ascii_digit()) && x < tope).then_some(())
            };
            n(h, "24").and(n(m, "60"))
        };
        if d["hora"].as_str().and_then(hora_buena).is_none() {
            return mal("Escribe la hora como 03:00.");
        }
        if !d["conservar"]
            .as_i64()
            .is_some_and(|n| (1..=60).contains(&n))
        {
            return mal("Se pueden conservar entre 1 y 60 copias.");
        }
        let ruta = d.get("carpeta").map_or(Some(""), Value::as_str);
        let Some(ruta) = ruta.filter(|s| texto_llano(s)).map(sitios::pelar) else {
            return mal("Revisa la carpeta.");
        };
        let frase = match d.get("cifrado") {
            None | Some(Value::Null) => None,
            Some(Value::Bool(false)) => Some(None),
            Some(Value::String(s)) => Some(Some(s.as_str())),
            _ => return mal("Revisa la clave de las copias."),
        };
        let _uno = tomar(&self.copias.ajustando);
        let aj = ajustes(&self.estado()?.bd.0)?;
        // Cambiar la hora con el NAS apagado no debe dar por buena la carpeta vacía que queda debajo.
        let (ruta, senal, red) = if aj["carpeta"] == ruta && d["estrenar"] != true {
            (json!(ruta), aj["senal"].clone(), aj["red"].clone())
        } else if ruta.is_empty() {
            (json!(""), Value::Null, Value::Null)
        } else {
            let (c, senal, red) = self.copias.estrenar(ruta)?;
            (json!(c.to_string_lossy()), json!(senal), json!(red))
        };
        // Se guarda antes que el ajuste: nunca puede quedar puesta una clave que no esté.
        let cifrado = match frase {
            None => None,
            Some(None) => Some(Value::Null),
            Some(Some(s)) => {
                let clave = Clave::nueva(s)?;
                cifrado::guardar(&self.copias.datos, &clave)?;
                Some(json!(clave.id()))
            }
        };
        self.escribir(huella, true, |t, _, ahora| {
            let mut aj = ajustes(t)?;
            if let Some(c) = cifrado {
                aj["cifrado"] = c;
            }
            for k in ["activa", "cada", "dia", "hora", "conservar"] {
                aj[k] = d[k].clone();
            }
            // «desde» evita que, al activarlo, se haga en el acto la copia de una hora que ya ha pasado.
            for (k, v) in [
                ("carpeta", ruta),
                ("senal", senal),
                ("red", red),
                ("desde", json!(ahora)),
            ] {
                aj[k] = v;
            }
            ajustar(t, "copias", aj)?;
            Ok((
                (),
                Some("Cambia los ajustes de las copias de seguridad".into()),
            ))
        })?;
        if let Ok(mut e) = self.estado() {
            e.cuidado.fondo.reiniciar_lentas();
        }
        bien(StatusCode::OK)
    }

    /// Prueba una carpeta para las copias: si está en otro equipo o disco, si se puede escribir y cuántas caben. No cambia nada.
    fn mirar_carpeta(&self, d: &Value) -> Res<Respuesta> {
        let ruta = d["carpeta"]
            .as_str()
            .filter(|s| texto_llano(s))
            .map(sitios::pelar);
        let Some(ruta) = ruta.filter(|s| !s.is_empty()) else {
            return mal("Escribe la carpeta.");
        };
        let c = self.copias.propia(ruta)?;
        let otra = c.clone();
        let l = self.copias.escritorios.clone();
        let x = self.copias.plazo.hacer(move || sitios::mirar(&otra, &l))?;
        let ocupa = self.ocupa_una_copia()?;
        let aj = ajustes(&self.estado()?.bd.0)?;
        Ok(ver(
            json!({"donde":x.donde,"equipo":x.equipo,"escribe":x.escribe,"libre":x.libre,"total":x.total,
            "carpeta":c.to_string_lossy(),"ocupa":ocupa,"conservar":aj["conservar"],
            "vale":x.escribe && x.donde!="memoria" && x.libre>ocupa+2*GIB}),
        ))
    }
    /// Lo que ocuparía una copia entera: como la última, o lo que ocupan ahora los discos que irían en ella.
    fn ocupa_una_copia(&self) -> Res<u64> {
        let u = ajuste(&self.estado()?.bd.0, "copias_ultima")?;
        if u["ok"] == true
            && let Some(n) = u["copia"].as_str().filter(|n| formato::es_copia(n))
            && let Ok(d) = self.carpeta_de_copias().map(|c| c.join(n))
            && let Ok(m) = Manifiesto::leer(&d)
        {
            return Ok(formato::tamano(&d, &m).0);
        }
        let m = self.motor_de_copias()?;
        let nuestro = |n: &str| (m.propio(n) || n.starts_with("base-")) && !n.contains("-medio-");
        let mut total = 0;
        for (n, _) in m.inventario()?.iter().filter(|(n, _)| nuestro(n)) {
            total += m.contenido(n)?.map_or(0, |c| c.ocupado);
        }
        Ok(total)
    }

    fn ver_copias(&self) -> Res<Respuesta> {
        // Antes que lo demás: si ya ha acabado, lo que se lea después cuenta cómo ha ido.
        let trabajo = tomar(&self.copias.trabajo).as_ref().map(|t| json!({"que":t.que,"texto":t.texto,"hecho":t.hecho,"total":t.total,"desde":t.desde}));
        let (aj, u, aviso, hechas, prefijo, ahora) = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let ahora = sesion::consultas::filas(
                bd,
                "SELECT e.id,e.estado,p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno",
                [],
            )?;
            (
                ajustes(bd)?,
                ajuste(bd, "copias_ultima")?,
                ajuste(bd, "copias_aviso")?,
                ajuste(bd, "copias_comprobadas")?,
                e.motor.prefijo().to_owned(),
                ahora,
            )
        };
        let ahora: std::collections::HashMap<_, _> = ahora
            .iter()
            .filter_map(|x| Some((x["id"].as_str()?, x)))
            .collect();
        let listar = || -> Res<Value> {
            let c = self.copias.carpeta(&aj)?;
            let (libre, _) = sitios::espacio(&c)?;
            let mut copias = Vec::new();
            for d in formato::todas(&c)? {
                let n = formato::nombre(&d);
                let mut x = json!({"id":n,"comprobada":hechas[&n]});
                match Manifiesto::leer(&d) {
                    Err(e) => x["mal"] = e.to_string().into(),
                    Ok(m) => {
                        let (total, propios) = formato::tamano(&d, &m);
                        let suyos = m
                            .escritorios
                            .iter()
                            .filter(|e| m.prefijo == prefijo && m.disco(&e.volumen).is_some());
                        let suyos = suyos
                            .map(|e| {
                                let mut v = serde_json::to_value(e)?;
                                let hoy = ahora.get(e.id.as_str());
                                v["ahora"] = hoy.map_or(Value::Null, |x| x["estado"].clone());
                                v["categoria"] =
                                    hoy.map_or(Value::Null, |x| x["categoria"].clone());
                                Ok(v)
                            })
                            .collect::<Res<Vec<_>>>()?;
                        let vivos = m.discos.iter().filter(|q| q.como == "en marcha").count();
                        let sin = m
                            .discos
                            .iter()
                            .filter(|q| q.congelado == Some(false))
                            .map(|q| &q.nombre)
                            .collect::<Vec<_>>();
                        for (k, v) in [
                            ("cifrada", json!(m.cifrado.is_some())),
                            ("cuando", json!(m.cuando)),
                            ("quien", json!(m.quien)),
                            ("bytes", json!(total)),
                            ("propios", json!(propios)),
                            ("discos", json!(m.discos.len())),
                            ("saltados", json!(m.saltados)),
                            ("vivos", json!(vivos)),
                            ("sin_congelar", json!(sin)),
                            ("escritorios", json!(suyos)),
                        ] {
                            x[k] = v;
                        }
                    }
                }
                copias.push(x);
            }
            let (donde, equipo) = sitios::sitio(&c, &self.copias.escritorios)?;
            Ok(
                json!({"copias":copias,"libre":libre,"mal":"","ruta":c.to_string_lossy(),"sitio":{"donde":donde,"equipo":equipo}}),
            )
        };
        let mut res = listar().unwrap_or_else(|e| {
            let s = match e {
                Fallo::Interno(_) => "No se puede usar la carpeta de copias.".into(),
                e => e.to_string(),
            };
            json!({"copias":[],"libre":0,"mal":s})
        });
        let cifrado = aj["cifrado"].is_string();
        let mut aj = aj;
        if let Some(o) = aj.as_object_mut() {
            o.remove("cifrado");
            o.remove("senal");
            o.remove("red");
        }
        for (k, v) in [
            ("ajustes", aj),
            ("cifrado", json!(cifrado)),
            (
                "por_defecto",
                json!(self.copias.por_defecto().to_string_lossy()),
            ),
            ("trabajo", json!(trabajo)),
            ("ultima", u),
            ("aviso", aviso),
        ] {
            res[k] = v;
        }
        Ok(ver(res))
    }

    fn pedir_comprobar(self: &Arc<Self>, d: PathBuf) -> Res<Respuesta> {
        let turno = self.turno("Comprobar copia")?;
        self.lanzar(turno, "Comprobar copia", false, move |p| {
            let c = &p.copias;
            let m = Manifiesto::leer(&d)?;
            c.va("Releyendo la copia".into());
            c.cuenta(m.archivos().map(|a| a.bytes).sum());
            let marcha = Marcha {
                corte: &c.corte,
                sigue: &|n| c.sigue(n),
            };
            let mal = formato::comprobar(&d, m.archivos(), &marcha)?.len();
            let quedan = formato::todas(d.parent().unwrap_or(&d))?
                .iter()
                .map(|d| formato::nombre(d))
                .collect::<Vec<_>>();
            p.apuntar(|t, ahora| {
                let mut hechas = ajuste(t, "copias_comprobadas")?
                    .as_object()
                    .cloned()
                    .unwrap_or_default();
                hechas.retain(|k, _| quedan.contains(k));
                hechas.insert(formato::nombre(&d), json!({"cuando":ahora,"mal":mal}));
                ajustar(t, "copias_comprobadas", hechas.into())?;
                let texto = if mal > 0 {
                    format!("La copia tiene {mal} archivos dañados. No te fíes de ella y haz otra.")
                } else {
                    "La copia está bien.".into()
                };
                avisar(t, mal == 0, &texto, ahora)
            })
        })?;
        bien(StatusCode::ACCEPTED)
    }
    fn borrar_copia(self: &Arc<Self>, huella: &str, d: &Path) -> Res<Respuesta> {
        let Ok(_turno) = self.turno("Borrar copia") else {
            return conflicto("Hay una tarea de copias en marcha. Espera a que termine.");
        };
        let fuera = formato::apartar(d)?;
        let _ = std::fs::remove_dir_all(fuera);
        let que = format!("Borra la {}", formato::nombre(d));
        self.escribir(huella, false, |_, _, _| Ok(((), Some(que))))?;
        bien(StatusCode::OK)
    }
}
fn ver(v: Value) -> Respuesta {
    sesion::json_respuesta(StatusCode::OK, v)
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn dia(d: u32, h: u32, m: u32) -> NaiveDateTime {
        let f = chrono::NaiveDate::from_ymd_opt(2027, 3, d).and_then(|x| x.and_hms_opt(h, m, 0));
        f.unwrap_or_default()
    }
    fn unix(t: NaiveDateTime) -> f64 {
        let t = Local.from_local_datetime(&t).earliest();
        t.map_or(0., |t| t.timestamp() as f64)
    }
    // Los mismos casos que test_a_su_hora y test_reintenta_la_copia_que_falla en Python.
    #[test]
    fn a_su_hora() {
        let mut aj =
            json!({"activa":false,"cada":"dia","dia":0,"hora":"03:00","desde":unix(dia(1,12,0))});
        assert!(!toca(&aj, &Value::Null, 0., dia(2, 4, 0)));
        aj["activa"] = json!(true);
        let mut intento = 0.;
        let mut prueba = |aj: &Value, d, h, m, si| {
            let t = dia(d, h, m);
            assert_eq!(toca(aj, &Value::Null, intento, t), si, "{t}");
            if si {
                intento = unix(t)
            }
        };
        for (d, h, m, si) in [
            (1, 13, 0, false),
            (2, 2, 59, false),
            (2, 3, 0, true),
            (2, 3, 1, false),
            (2, 23, 0, false),
            (3, 9, 0, true),
            (3, 10, 0, false),
        ] {
            prueba(&aj, d, h, m, si);
        }
        (aj["cada"], aj["dia"]) = (json!("semana"), json!(4)); // el 5 de marzo de 2027 es viernes
        for (d, h, si) in [
            (4, 4, false),
            (5, 2, false),
            (5, 3, true),
            (6, 3, false),
            (11, 3, false),
            (12, 3, true),
        ] {
            prueba(&aj, d, h, 0, si);
        }
        let (mut cuando, mut fallos) = (unix(dia(5, 3, 0)), 1);
        for (d, h, m, si) in [
            (5, 3, 30, false),
            (5, 4, 1, true),
            (5, 4, 30, false),
            (5, 5, 2, true),
            (5, 6, 3, true),
            (5, 9, 0, false),
        ] {
            let u = json!({"cuando":cuando,"ok":false,"fallos":fallos});
            assert_eq!(toca(&aj, &u, cuando, dia(d, h, m)), si, "{h}:{m}");
            if si {
                (cuando, fallos) = (unix(dia(d, h, m)), fallos + 1);
            }
        }
    }
    #[test]
    fn hora_de_clase() {
        let bd = Connection::open_in_memory().unwrap();
        bd.execute_batch(
            "CREATE TABLE examenes(estado TEXT); CREATE TABLE ajustes(clave TEXT, valor TEXT);
             CREATE TABLE reservas(recurso TEXT, sitio INTEGER, inicio REAL, fin REAL);
             CREATE TABLE horarios(dias TEXT, encender TEXT, apagar TEXT, activo INTEGER, saltar TEXT);",
        )
        .unwrap();
        let hay = |h, m| hay_clase(&bd, 1000., dia(1, h, m)).unwrap(); // lunes
        let si = |sql: &str, esperado: bool| {
            bd.execute_batch(sql).unwrap();
            assert_eq!(hay(9, 0), esperado, "{sql}");
        };
        si("", false);
        si(
            "INSERT INTO examenes VALUES('programado'),('acabado')",
            false,
        );
        si(
            "UPDATE examenes SET estado='marcha' WHERE estado='acabado'",
            true,
        );
        si(
            "UPDATE examenes SET estado='cerrando' WHERE estado='marcha'",
            true,
        );
        si("DELETE FROM examenes", false);
        si(
            "INSERT INTO reservas VALUES('memoria',0,0,2000),('gpu',1,0,2000),('memoria',1,0,1000),('memoria',1,1001,2000)",
            false,
        );
        si("INSERT INTO reservas VALUES('memoria',1,1000,1001)", true);
        si("DELETE FROM reservas", false);
        si(
            "INSERT INTO horarios VALUES('0','08:00','10:00',1,'')",
            true,
        );
        assert!(hay(8, 0) && hay(9, 59) && !hay(7, 59) && !hay(10, 0));
        si("UPDATE horarios SET dias='1'", false);
        si("UPDATE horarios SET dias='0', activo=0", false);
        si("UPDATE horarios SET activo=1, saltar='2027-03-01'", false);
        si("UPDATE horarios SET saltar='', apagar=''", false);
        si("UPDATE horarios SET encender='', apagar='10:00'", false);
        si("UPDATE horarios SET encender='22:00', apagar='10:00'", true);
        si(
            "INSERT INTO ajustes VALUES('festivos','[\"2027-03-01\"]')",
            false,
        );
    }
    #[test]
    fn plazo_que_no_vuelve() {
        let p = Plazo::default();
        assert!(matches!(p.hacer(|| Ok(3)), Ok(3)));
        assert!(matches!(
            p.hacer::<()>(|| conflicto("no")),
            Err(Fallo::Problema(StatusCode::CONFLICT, _))
        ));
        assert!(p.hacer(|| -> Res<()> { panic!("a propósito") }).is_err());
        assert!(matches!(p.hacer(|| Ok(4)), Ok(4)));
        *tomar(&p.0.0) = Instant::now().checked_sub(PLAZO);
        assert!(matches!(
            p.hacer(|| Ok(5)),
            Err(Fallo::Problema(StatusCode::GATEWAY_TIMEOUT, _))
        ));
    }
}

#[cfg(test)]
mod lleno {
    use super::*;

    #[test]
    fn el_disco_de_copias_lleno_dice_que_hacer() {
        let dicho = Fallo::from(io::Error::from(io::ErrorKind::StorageFull)).texto();
        assert!(dicho.starts_with("No queda sitio en el disco de copias. Haz sitio"));
    }
}
