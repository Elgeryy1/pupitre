//! Entrar en un escritorio sin abrir su pantalla: por SSH, viendo la web que sirve o con escritorio remoto en el navegador.
//! Lo que llega de un escritorio es hostil: nada suyo pasa al navegador ni al portal sin filtrar.
//! Nunca se habla con una máquina con la base cogida: se comprueba, se suelta, se habla con plazo y se vuelve a comprobar.
use super::*;
use permisos::Maquina;
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    path::PathBuf,
    sync::{
        OnceLock, Weak,
        atomic::{AtomicBool, AtomicU64, AtomicUsize, Ordering::SeqCst},
    },
    time::Instant,
};
use tokio::{
    net::TcpListener,
    sync::{Notify, Semaphore},
};
use tokio_util::sync::CancellationToken;

mod cleanpath;
mod estancia;
mod galletas;
mod paginas;
mod paso;
pub(super) mod permisos;
mod proxy;
mod rdp;
mod servicio;
mod sondas;
mod ssh;
mod vigia;
mod webs;
mod ws;
pub(super) use rdp::{canal, es_canal, instalado};
pub(super) use servicio::ajustes;
pub(super) use sondas::{Pide, dentro, pedir, responde_rdp};
pub(super) use ssh::huella;
pub(super) use vigia::cambio;

const FALLO: &str = "Algo ha fallado en el servidor. Inténtalo de nuevo.";

/// Lo que dice el servicio del portal. No cambia mientras está en marcha.
pub(super) struct Config {
    donde: String,
    pub ssh: u16,
    pub web: Vec<u16>,
    pub nombre: String,
    pub rdp: bool,
}

/// «8200-8279», o nada si no es un rango razonable.
fn rango(texto: &str) -> Vec<u16> {
    let numero = |s: &str| {
        ((4..=5).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit()))
            .then(|| s.parse::<u16>().ok())
            .flatten()
    };
    let Some((a, b)) = texto.trim().split_once('-') else {
        return vec![];
    };
    match (numero(a), numero(b)) {
        (Some(a), Some(b)) if a >= 1024 && a <= b && b - a < 1000 => (a..=b).collect(),
        _ => vec![],
    }
}

pub(super) fn config() -> &'static Config {
    static CONFIG: OnceLock<Config> = OnceLock::new();
    CONFIG.get_or_init(|| {
        let v = |k: &str| env::var(k).unwrap_or_default().trim().to_owned();
        let donde = v("VDI_ESCUCHA");
        Config {
            donde: if donde.is_empty() {
                "127.0.0.1".into()
            } else {
                donde
            },
            ssh: v("VDI_PUERTO_SSH").parse().unwrap_or(0),
            web: rango(&v("VDI_PUERTOS_WEB")),
            nombre: v("VDI_WEB_NOMBRE"),
            rdp: v("VDI_PUERTO_RDP").parse::<u16>().is_ok_and(|n| n != 0),
        }
    })
}

/// Un motivo para no seguir, con el texto que verá la persona.
pub(super) struct Problema {
    pub texto: String,
    codigo: StatusCode,
    /// Una negativa ya escrita por otra pieza, con sus campos.
    escrita: Option<Box<Respuesta>>,
}
type Res<T> = Result<T, Problema>;

impl Problema {
    fn nuevo(codigo: u16, texto: impl Into<String>) -> Self {
        Self {
            texto: texto.into(),
            codigo: StatusCode::from_u16(codigo).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR),
            escrita: None,
        }
    }
    fn escrita(r: Respuesta) -> Self {
        Self {
            escrita: Some(Box::new(r)),
            ..Self::nuevo(403, "Se ha retirado el permiso.")
        }
    }
    pub fn responder(self) -> Respuesta {
        match self.escrita {
            Some(r) => *r,
            None => error(self.codigo, &self.texto),
        }
    }
}
fn no<T>(codigo: u16, texto: impl Into<String>) -> Res<T> {
    Err(Problema::nuevo(codigo, texto))
}
impl From<Error> for Problema {
    fn from(e: Error) -> Self {
        eprintln!("entradas: {e}");
        Self::nuevo(500, FALLO)
    }
}
impl From<rusqlite::Error> for Problema {
    fn from(e: rusqlite::Error) -> Self {
        Error::from(e).into()
    }
}
impl From<tokio::task::JoinError> for Problema {
    fn from(e: tokio::task::JoinError) -> Self {
        Error::from(e).into()
    }
}
impl From<pupitre::tunel::Problema> for Problema {
    fn from(p: pupitre::tunel::Problema) -> Self {
        Self::nuevo(p.1, p.0)
    }
}
impl From<recursos::Fallo> for Problema {
    fn from(f: recursos::Fallo) -> Self {
        use recursos::Fallo::*;
        match f {
            Aviso(codigo, texto) => Self::nuevo(codigo.as_u16(), texto),
            Hecho(c) => {
                let texto = c.respuesta.extensions().get::<MotivoCambio>();
                let texto = texto.map_or(FALLO.into(), |m| m.0.clone());
                Self::nuevo(c.respuesta.status().as_u16(), texto)
            }
            Interno(e) => e.into(),
        }
    }
}

/// Lo que hay abierto ahora mismo.
pub(super) struct Entradas {
    tuneles: pupitre::tunel::Tuneles<paso::Camino>,
    camino: Arc<paso::Camino>,
    puerta: Mutex<Option<Arc<ssh::Puerta>>>,
    webs: Mutex<Option<Arc<webs::Webs>>>,
    billetes: Mutex<HashMap<String, rdp::Billete>>,
    vivas: Mutex<Vec<Weak<permisos::Viva>>>,
    /// Solo un cambio de ajustes a la vez.
    turno: tokio::sync::Mutex<()>,
    /// Preguntas a la vez a las máquinas: una que no contesta no puede gastar los hilos del portal.
    preguntas: Semaphore,
    /// Las de cada escritorio, para que uno que no contesta no gaste el sitio de los demás.
    preguntando: Mutex<HashMap<String, usize>>,
}

fn coger<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(std::sync::PoisonError::into_inner)
}
/// Una ficha que no se puede adivinar.
fn ficha() -> Result<String, Error> {
    use base64ct::{Base64UrlUnpadded, Encoding};
    let mut d = [0u8; 32];
    ring::rand::SecureRandom::fill(&ring::rand::SystemRandom::new(), &mut d)
        .map_err(|_| "No hay números al azar.")?;
    Ok(Base64UrlUnpadded::encode_string(&d))
}

impl Entradas {
    pub(super) fn nuevas(puente: &puente::Puente) -> Self {
        let camino = Arc::new(paso::Camino(puente.clone()));
        Self {
            tuneles: pupitre::tunel::Tuneles::nuevos(camino.clone()),
            camino,
            puerta: Default::default(),
            webs: Default::default(),
            billetes: Default::default(),
            vivas: Default::default(),
            turno: Default::default(),
            preguntas: Semaphore::new(12),
            preguntando: Default::default(),
        }
    }
    fn apuntar(&self, v: &Arc<permisos::Viva>) {
        let mut l = coger(&self.vivas);
        l.retain(|x| x.strong_count() > 0);
        l.push(Arc::downgrade(v));
    }
}

#[test]
fn rangos() {
    assert_eq!(rango("8200-8279").len(), 80);
    for mal in [
        "",
        "80-90",
        "8279-8200",
        "8200",
        "1024-65535",
        "8200-8279;ls",
        "8200-+8279",
        "65000-70000",
    ] {
        assert!(rango(mal).is_empty(), "{mal}");
    }
}
