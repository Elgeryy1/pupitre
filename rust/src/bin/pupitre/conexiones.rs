//! Las conexiones con los navegadores: cuántas caben, qué pasa si algo falla al recibirlas y cómo se despiden al parar.
use super::Error;
use rustix::process::{Resource, Rlimit, getrlimit, setrlimit};
use std::{net::SocketAddr, sync::Arc, sync::Mutex, time::Duration};
use tokio::{
    net::{TcpListener, TcpStream},
    signal::unix::{SignalKind, signal},
    sync::{OwnedSemaphorePermit, Semaphore},
    time::{Instant, sleep, timeout},
};
use tokio_util::sync::CancellationToken;

/// Al parar, lo que se espera a lo que se está contestando.
pub(super) const DESPEDIDA: Duration = Duration::from_secs(5);
const MAXIMO: usize = 8192;
/// Descriptores que se guardan para la base, los discos, las máquinas y los WebSocket: la mitad, y nunca menos de estos.
const RESERVA: usize = 64;
/// Con menos plazas que estas un centro entero no cabe, y conviene que se sepa: las que sobran se cierran sin decir nada.
const POCAS: usize = 1024;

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

/// Las conexiones que caben a la vez, entre todos. No hay tope por dirección: un centro entero
/// puede salir por una sola, o llegar a través de un proxy.
pub(super) struct Plazas {
    libres: Arc<Semaphore>,
    total: usize,
}

impl Plazas {
    /// El sistema suele dar 1024 descriptores y deja pedir muchos más. Un centro entero no cabe en 1024.
    pub(super) fn preparar() -> Self {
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
        let total = (hay / 2).min(hay.saturating_sub(RESERVA)).clamp(8, MAXIMO);
        if let Some(texto) = tope_bajo(hay, total) {
            eprintln!("{texto}");
        }
        Self::nuevas(total)
    }
    fn nuevas(total: usize) -> Self {
        Self {
            libres: Arc::new(Semaphore::new(total)),
            total,
        }
    }

    /// La siguiente conexión que quepa, o nada si hay que parar. Que falle una no afecta a las demás.
    pub(super) async fn recibir(
        &self,
        servidor: &TcpListener,
        cierre: &CancellationToken,
    ) -> Option<(TcpStream, SocketAddr, OwnedSemaphorePermit)> {
        loop {
            let llega = tokio::select! {
                biased;
                () = cierre.cancelled() => return None,
                x = servidor.accept() => x,
            };
            match llega {
                Ok((cliente, ip)) => {
                    // Sin sitio se cierra en el momento: así no se queda nadie esperando.
                    let Ok(plaza) = self.libres.clone().try_acquire_owned() else {
                        continue;
                    };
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

fn tope_bajo(hay: usize, total: usize) -> Option<String> {
    (total < POCAS).then(|| {
        format!(
            "Aviso: el sistema solo deja abrir {hay} archivos, así que caben {total} conexiones a la vez y las demás se cierran. Sube el límite del servicio (LimitNOFILE en systemd, ulimits en Docker)."
        )
    })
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

#[cfg(test)]
mod pruebas {
    use super::*;
    use tokio::io::AsyncReadExt;

    #[test]
    fn avisa_si_caben_pocas() {
        assert!(tope_bajo(1024, 512).is_some_and(|t| t.contains("1024") && t.contains("512")));
        assert!(tope_bajo(524_288, 8192).is_none());
    }

    #[tokio::test]
    async fn tope_entre_todos() -> Result<(), Error> {
        let plazas = Plazas::nuevas(2);
        let servidor = TcpListener::bind("127.0.0.1:0").await?;
        let donde = servidor.local_addr()?;
        let cierre = CancellationToken::new();
        let mut fuera = Vec::new();
        let mut dentro = Vec::new();
        for _ in 0..2 {
            fuera.push(TcpStream::connect(donde).await?);
            dentro.push(
                plazas
                    .recibir(&servidor, &cierre)
                    .await
                    .ok_or("Debe caber")?,
            );
        }
        // La tercera se cierra sin esperar, y al irse una vuelve a haber sitio.
        let mut sobra = TcpStream::connect(donde).await?;
        let mut leido = [0];
        tokio::select! {
            _ = plazas.recibir(&servidor, &cierre) => return Err("No debía caber".into()),
            n = sobra.read(&mut leido) => assert_eq!(n?, 0),
        }
        dentro.pop();
        fuera.push(TcpStream::connect(donde).await?);
        assert!(plazas.recibir(&servidor, &cierre).await.is_some());
        cierre.cancel();
        assert!(plazas.recibir(&servidor, &cierre).await.is_none());
        Ok(())
    }
}
