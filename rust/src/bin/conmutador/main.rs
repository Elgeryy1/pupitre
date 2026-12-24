mod captura;
mod explica;
mod paquetes;
mod paso;
mod red;
mod trafico;

use red::{Conmutador, Orden};
use serde_json::json;
use socket2::SockRef;
use std::io::{self, BufRead, Write};
use std::net::{Ipv4Addr, UdpSocket};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const LOCAL: Ipv4Addr = Ipv4Addr::LOCALHOST;

fn mandar(socket: &UdpSocket) -> impl FnMut(&[u8], u16) {
    |trama, puerto| {
        // Si el escritorio ya está apagado, se pierde solo esta trama.
        let _ = socket.send_to(trama, (LOCAL, puerto));
    }
}

fn servir(socket: UdpSocket, estado: Arc<Mutex<Conmutador>>) {
    let mut datos = [0; 65535];
    loop {
        // También sin tráfico hay que volver, por los topes de tiempo del paso a paso.
        let llegada = socket.recv_from(&mut datos);
        let Ok(mut c) = estado.lock() else { return };
        if let Ok((n, de)) = llegada {
            c.tratar(&datos[..n], de.port(), Instant::now(), mandar(&socket));
        }
        c.vencer(Instant::now(), mandar(&socket));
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

    socket.set_read_timeout(Some(Duration::from_millis(250)))?;
    let envios = socket.try_clone()?;
    let estado = Arc::new(Mutex::new(Conmutador::default()));
    let copia = Arc::clone(&estado);
    std::thread::spawn(move || vigilar(|| servir(socket, copia)));
    for linea in io::stdin().lock().lines() {
        let mut orden: Orden = serde_json::from_str(&linea?)?;
        let mut c = estado.lock().map_err(|_| "Se ha parado el conmutador.")?;
        if orden.redes.is_some() {
            c.poner(&mut orden, Instant::now())?;
        }
        let cuenta = (orden.cuenta == 1 || orden.cuenta == true).then(|| c.cuenta());
        let trafico = orden.mirar.map(|redes| c.trafico(&redes, Instant::now()));
        let paso = orden
            .paso
            .map(|p| (p.red, c.paso(&p, Instant::now(), mandar(&envios))));
        let grabado = orden.grabado.then(|| json!({"grabado":c.grabado()}));
        drop(c);
        if let Some((red, paso)) = paso {
            writeln!(salida, "{}", json!({"paso":{red.to_string():paso}}))?;
        }
        if let Some(cuenta) = cuenta {
            writeln!(salida, "{}", json!({"cuenta":cuenta}))?;
        }
        if let Some(trafico) = trafico {
            writeln!(salida, "{}", json!({"trafico":trafico}))?;
        }
        if let Some(grabado) = grabado {
            writeln!(salida, "{grabado}")?;
        }
        salida.flush()?;
    }
    Ok(())
}

#[cfg(test)]
mod pruebas;
