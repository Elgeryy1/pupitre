mod paquetes;
mod red;
mod retraso;
mod trafico;

use red::{Conmutador, Orden, demora};
use serde_json::json;
use socket2::SockRef;
use std::io::{self, BufRead, Write};
use std::net::{Ipv4Addr, UdpSocket};
use std::sync::{Arc, Mutex};
use std::time::Instant;

const LOCAL: Ipv4Addr = Ipv4Addr::LOCALHOST;

fn servir(socket: UdpSocket, estado: Arc<Mutex<Conmutador>>) {
    let mut datos = [0; 65535];
    let mut retrasadas = None;
    loop {
        let Ok((n, de)) = socket.recv_from(&mut datos) else {
            continue;
        };
        let Ok(mut c) = estado.lock() else { return };
        let lentas = c.lentas.clone();
        c.tratar(&datos[..n], de.port(), Instant::now(), |trama, puerto| {
            if !lentas.is_empty() {
                match demora(&lentas, de.port(), puerto, || rand::random_range(0..100)) {
                    None => return,
                    Some(d) if !d.is_zero() => {
                        return retrasadas
                            .get_or_insert_with(|| retraso::iniciar(&socket))
                            .dejar(trama, puerto, d);
                    }
                    Some(_) => {}
                }
            }
            // Si el escritorio ya está apagado, se pierde solo esta trama.
            let _ = socket.send_to(trama, (LOCAL, puerto));
        });
    }
}

// La entrada puede quedarse bloqueada para siempre. Si deja de circular tráfico,
// hay que avisar al supervisor con el código de salida, sin esperar otra orden.
fn vigilar(servicio: impl FnOnce() + std::panic::UnwindSafe) -> ! {
    let _ = std::panic::catch_unwind(servicio);
    eprintln!("Se ha parado el conmutador.");
    std::process::exit(1)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let puerto: u16 = std::env::args().nth(1).ok_or("Falta el puerto.")?.parse()?;
    let socket = UdpSocket::bind((LOCAL, puerto)).or_else(|_| UdpSocket::bind((LOCAL, 0)))?;
    let opciones = SockRef::from(&socket);
    opciones.set_recv_buffer_size(4 << 20)?;
    opciones.set_send_buffer_size(4 << 20)?;
    let mut salida = io::stdout().lock();
    writeln!(salida, "{}", json!({"puerto":socket.local_addr()?.port()}))?;
    salida.flush()?;

    let estado = Arc::new(Mutex::new(Conmutador::default()));
    let copia = Arc::clone(&estado);
    std::thread::spawn(move || vigilar(|| servir(socket, copia)));
    for linea in io::stdin().lock().lines() {
        let orden: Orden = serde_json::from_str(&linea?)?;
        let mut c = estado.lock().map_err(|_| "Se ha parado el conmutador.")?;
        if orden.redes.is_some() {
            c.poner(&orden, Instant::now())?;
        }
        let cuenta = (orden.cuenta == 1 || orden.cuenta == true).then(|| c.cuenta());
        let trafico = orden.mirar.map(|redes| c.trafico(&redes, Instant::now()));
        drop(c);
        if let Some(cuenta) = cuenta {
            writeln!(salida, "{}", json!({"cuenta":cuenta}))?;
        }
        if let Some(trafico) = trafico {
            writeln!(salida, "{}", json!({"trafico":trafico}))?;
        }
        salida.flush()?;
    }
    Ok(())
}

#[cfg(test)]
mod pruebas;
