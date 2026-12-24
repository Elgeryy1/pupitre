//! Las tramas de una red lenta esperan aquí su hora, en su propio hilo.
use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::net::{Ipv4Addr, UdpSocket};
use std::sync::mpsc::{RecvTimeoutError, SyncSender, sync_channel};
use std::time::{Duration, Instant};

/// Las que caben esperando. Con más, se pierden: es lo que hace una red de verdad.
const TOPE: usize = 4096;

/// Cuándo sale, en qué orden llegó, a qué puerto y lo que lleva.
type Trama = (Instant, u64, u16, Vec<u8>);

pub struct Retrasadas(Option<SyncSender<Trama>>, u64);

impl Retrasadas {
    pub fn dejar(&mut self, trama: &[u8], puerto: u16, cuanto: Duration) {
        self.1 += 1;
        if let Some(cola) = &self.0 {
            let _ = cola.try_send((Instant::now() + cuanto, self.1, puerto, trama.to_vec()));
        }
    }
}

pub fn iniciar(socket: &UdpSocket) -> Retrasadas {
    let Ok(socket) = socket.try_clone() else {
        return Retrasadas(None, 0);
    };
    let (cola, entran) = sync_channel::<Trama>(TOPE);
    std::thread::spawn(move || {
        let mut esperan = BinaryHeap::<Reverse<Trama>>::new();
        loop {
            let falta = esperan.peek().map_or(Duration::from_secs(60), |x| {
                x.0.0.saturating_duration_since(Instant::now())
            });
            match entran.recv_timeout(falta) {
                Ok(t) if esperan.len() < TOPE => esperan.push(Reverse(t)),
                Ok(_) | Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return,
            }
            while esperan.peek().is_some_and(|x| x.0.0 <= Instant::now()) {
                if let Some(Reverse((_, _, puerto, trama))) = esperan.pop() {
                    let _ = socket.send_to(&trama, (Ipv4Addr::LOCALHOST, puerto));
                }
            }
        }
    });
    Retrasadas(Some(cola), 0)
}
