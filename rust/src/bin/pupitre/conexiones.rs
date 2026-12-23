//! Las conexiones con los navegadores: cuántas caben, qué pasa si algo falla al recibirlas y cómo se despiden al parar.
use super::Error;
use rustix::process::{Resource, Rlimit, getrlimit, setrlimit};
use socket2::{SockRef, TcpKeepalive};
use std::{
    collections::HashMap,
    net::{IpAddr, SocketAddr},
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::{
    net::{TcpListener, TcpStream},
    signal::unix::{SignalKind, signal},
    sync::{OwnedSemaphorePermit, Semaphore},
    time::{Instant, sleep, timeout},
};
use tokio_util::sync::CancellationToken;

/// Lo que se espera a que lleguen las cabeceras, también las de la siguiente petición.
pub(super) const CABECERA: Duration = Duration::from_secs(30);
/// Al parar, lo que se espera a lo que se está contestando. Lo mismo que Python.
pub(super) const DESPEDIDA: Duration = Duration::from_secs(5);
/// Quien no recoge nada de lo que se le envía en este tiempo se ha ido, o lo parece.
const SIN_RECOGER: Duration = Duration::from_secs(60);
const MAXIMO: usize = 8192;
/// Descriptores que se guardan para la base, los discos, las máquinas y los WebSocket: la mitad, y nunca menos de estos.
const RESERVA: usize = 64;

/// Termina cuando se pide parar.
pub(super) fn parar() -> Result<impl Future<Output = ()>, Error> {
    let (mut fin, mut tecla) = (
        signal(SignalKind::terminate())?,
        signal(SignalKind::interrupt())?,
    );
    Ok(async move {
        tokio::select! {
            _ = fin.recv() => (),
            _ = tecla.recv() => (),
        }
    })
}

/// Una sola dirección no puede quedarse con todas: la mitad es siempre para las demás.
pub(super) struct Plazas {
    libres: Arc<Semaphore>,
    total: usize,
    por_ip: Arc<Mutex<HashMap<IpAddr, usize>>>,
}
pub(super) struct Plaza {
    ip: IpAddr,
    por_ip: Arc<Mutex<HashMap<IpAddr, usize>>>,
    _libre: OwnedSemaphorePermit,
}
impl Drop for Plaza {
    fn drop(&mut self) {
        if let Ok(mut l) = self.por_ip.lock()
            && let Some(n) = l.get_mut(&self.ip)
        {
            *n -= 1;
            if *n == 0 {
                l.remove(&self.ip);
            }
        }
    }
}

impl Plazas {
    /// El sistema suele dar 1024 descriptores y deja pedir muchos más. Un centro entero no cabe en 1024.
    pub(super) fn preparar() -> Result<Self, Error> {
        let l = getrlimit(Resource::Nofile);
        let mas = Rlimit {
            current: l.maximum,
            ..l
        };
        // Si no deja, se sigue con los que haya.
        let hay = match setrlimit(Resource::Nofile, mas) {
            Ok(()) => l.maximum,
            Err(_) => l.current,
        };
        let hay = hay.map_or(usize::MAX, |n| usize::try_from(n).unwrap_or(usize::MAX));
        Ok(Self::nuevas(
            (hay / 2).min(hay.saturating_sub(RESERVA)).clamp(8, MAXIMO),
        ))
    }
    fn nuevas(total: usize) -> Self {
        Self {
            libres: Arc::new(Semaphore::new(total)),
            total,
            por_ip: Default::default(),
        }
    }
    fn coger(&self, ip: IpAddr) -> Option<Plaza> {
        let libre = self.libres.clone().try_acquire_owned().ok()?;
        let mut l = self.por_ip.lock().ok()?;
        let n = l.entry(ip).or_default();
        if *n >= self.total / 2 {
            return None;
        }
        *n += 1;
        drop(l);
        Some(Plaza {
            ip,
            por_ip: self.por_ip.clone(),
            _libre: libre,
        })
    }

    /// La siguiente conexión que quepa, o nada si hay que parar. Que falle una no afecta a las demás.
    pub(super) async fn recibir(
        &self,
        servidor: &TcpListener,
        cierre: &CancellationToken,
    ) -> Option<(TcpStream, SocketAddr, Plaza)> {
        loop {
            let llega = tokio::select! {
                biased;
                () = cierre.cancelled() => return None,
                x = servidor.accept() => x,
            };
            match llega {
                Ok((cliente, ip)) => {
                    // Sin sitio se cierra en el momento: así no se queda nadie esperando.
                    let Some(plaza) = self.coger(ip.ip().to_canonical()) else {
                        continue;
                    };
                    let s = SockRef::from(&cliente);
                    let _ = s.set_tcp_nodelay(true);
                    let _ = s.set_tcp_user_timeout(Some(SIN_RECOGER));
                    let _ = s.set_tcp_keepalive(&TcpKeepalive::new().with_time(SIN_RECOGER));
                    return Some((cliente, ip, plaza));
                }
                // Casi siempre, que no quedan descriptores. Se vuelve a probar cuando se cierre alguna.
                Err(e) => {
                    avisar(&e);
                    tokio::select! {
                        () = cierre.cancelled() => return None,
                        () = sleep(Duration::from_millis(100)) => (),
                    }
                }
            }
        }
    }

    /// Espera a que se despidan todas, con un plazo.
    pub(super) async fn vaciar(&self, plazo: Duration) {
        let todas = u32::try_from(self.total).unwrap_or(u32::MAX);
        let _ = timeout(plazo, self.libres.acquire_many(todas)).await;
    }
}

/// Como mucho una vez por minuto, para no llenar el registro.
fn avisar(e: &std::io::Error) {
    static ULTIMO: Mutex<Option<Instant>> = Mutex::new(None);
    if let Ok(mut t) = ULTIMO.lock()
        && t.is_none_or(|t| t.elapsed() > Duration::from_secs(60))
    {
        *t = Some(Instant::now());
        eprintln!("No se puede recibir a más gente ahora mismo: {e}");
    }
}

#[test]
fn reparto_de_plazas() {
    let p = Plazas::nuevas(8);
    let (a, b) = (IpAddr::from([10, 0, 0, 1]), IpAddr::from([10, 0, 0, 2]));
    let mut suyas: Vec<_> = (0..4).map(|_| p.coger(a).expect("Debe caber")).collect();
    assert!(p.coger(a).is_none()); // la otra mitad no es para ella
    let otras: Vec<_> = (0..4).map(|_| p.coger(b).expect("Debe caber")).collect();
    suyas.pop();
    assert!(p.coger(b).is_none());
    assert!(p.coger(a).is_some());
    drop((suyas, otras));
    assert!(p.por_ip.lock().expect("Debe leerse").is_empty());
    assert_eq!(p.libres.available_permits(), 8);
}
