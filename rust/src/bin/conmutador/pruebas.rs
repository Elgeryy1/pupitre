use super::*;
use std::process::{Command, Stdio};
use std::thread;
use std::time::Duration;

#[test]
fn caida_con_entrada_abierta() -> io::Result<()> {
    if let Ok(caso) = std::env::var("PRUEBA_CAIDA_UDP") {
        let socket = UdpSocket::bind((LOCAL, 0))?;
        let estado = Arc::new(Mutex::new(Conmutador::default()));
        if caso == "cerrojo" {
            let _ = std::panic::catch_unwind(|| {
                let _guardia = estado.lock().unwrap();
                panic!("Fallo al cambiar la configuración");
            });
            assert!(estado.is_poisoned());
            socket.send_to(&[0; 14], socket.local_addr()?)?;
        }
        let _salida = io::stdout().lock();
        thread::spawn(move || {
            vigilar(|| {
                if caso == "panico" {
                    panic!("Fallo al servir una trama");
                }
                servir(socket, estado)
            })
        });
        let _ = io::stdin().read_line(&mut String::new())?;
        panic!("Se ha cerrado la entrada antes de detectar la caída");
    }

    for caso in ["cerrojo", "panico"] {
        let mut hijo = Command::new(std::env::current_exe()?)
            .args(["--exact", "pruebas::caida_con_entrada_abierta"])
            .env("PRUEBA_CAIDA_UDP", caso)
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .spawn()?;
        let inicio = Instant::now();
        loop {
            if let Some(salida) = hijo.try_wait()? {
                assert_eq!(salida.code(), Some(1), "{caso}");
                break;
            }
            if inicio.elapsed() > Duration::from_secs(4) {
                hijo.kill()?;
                hijo.wait()?;
                panic!("El proceso sigue vivo tras {caso}");
            }
            thread::sleep(Duration::from_millis(10));
        }
    }
    Ok(())
}
