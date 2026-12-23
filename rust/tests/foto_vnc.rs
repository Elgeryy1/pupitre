use pupitre::foto_vnc::fotografiar;
use std::io::{self, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::os::unix::net::UnixStream;
use std::process::{Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

fn saludo(an: u16, al: u16) -> Vec<u8> {
    let mut b = b"RFB 003.008\n\x01\x01\0\0\0\0".to_vec();
    b.extend(an.to_be_bytes());
    b.extend(al.to_be_bytes());
    b.extend([0; 16]);
    b.extend([0, 0, 0, 3]);
    b.extend(b"abc");
    b
}

fn rec(x: u16, y: u16, w: u16, h: u16, cod: u32) -> Vec<u8> {
    let mut b = vec![0, 0, 0, 1];
    for i in [x, y, w, h] {
        b.extend(i.to_be_bytes());
    }
    b.extend(cod.to_be_bytes());
    b
}

fn capturar(datos: &[u8]) -> io::Result<(Vec<u8>, Vec<u8>)> {
    let (a, mut b) = UnixStream::pair()?;
    b.write_all(datos)?;
    b.shutdown(std::net::Shutdown::Write)?;
    let (w, h, pixeles) = fotografiar(a.into(), Duration::from_secs(2))?;
    let mut ordenes = Vec::new();
    b.read_to_end(&mut ordenes)?;
    Ok((
        [&w.to_be_bytes()[..], &h.to_be_bytes(), &pixeles].concat(),
        ordenes,
    ))
}

#[test]
fn imagen_y_ordenes() -> io::Result<()> {
    let mut b = saludo(3, 2);
    b.extend([
        2, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0, 0, 1, 42,
    ]);
    b.extend(rec(1, 0, 2, 2, 0));
    b.extend(1..=16);
    b.extend(rec(0, 0, 1, 2, 0));
    b.extend(17..=24);
    let (img, pedido) = capturar(&b)?;
    assert_eq!(
        img,
        [
            0, 3, 0, 2, 17, 18, 19, 20, 1, 2, 3, 4, 5, 6, 7, 8, 21, 22, 23, 24, 9, 10, 11, 12, 13,
            14, 15, 16
        ]
    );
    let mut p = Command::new("python3")
        .current_dir("..")
        .args([
            "-B",
            "-c",
            r#"
from vdi.foto_vnc import fotografiar
import socket,struct,sys
a,b=socket.socketpair()
b.sendall(sys.stdin.buffer.read())
w,h,pixeles=fotografiar(a.detach(),2)
sys.stdout.buffer.write(struct.pack('!HH',w,h)+pixeles+b.makefile('rb').read())
"#,
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()?;
    p.stdin
        .take()
        .ok_or(io::Error::other("Entrada"))?
        .write_all(&b)?;
    let r = p.wait_with_output()?;
    assert!(r.status.success());
    assert_eq!([img, pedido].concat(), r.stdout);
    Ok(())
}

#[test]
fn no_cuenta_dos_veces_la_misma_zona() -> io::Result<()> {
    let mut datos = saludo(3, 1);
    datos.extend(rec(0, 0, 2, 1, 0));
    datos.extend([1; 8]);
    datos.extend(rec(1, 0, 1, 1, 0));
    datos.extend([2; 4]);
    assert!(capturar(&datos).is_err());
    datos.extend(rec(2, 0, 1, 1, 0));
    datos.extend([3; 4]);
    let (foto, _) = capturar(&datos)?;
    assert_eq!(foto[4..], [1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3]);
    Ok(())
}

#[test]
fn pantalla_rota_o_rechazada() {
    for (b, motivo) in [
        (vec![0], "la pantalla se ha cerrado"),
        (
            b"RFB 003.008\n\x01\x02".to_vec(),
            "la pantalla pide contraseña",
        ),
        (
            b"RFB 003.008\n\x01\x01\0\0\0\x01".to_vec(),
            "la pantalla no deja entrar",
        ),
        (saludo(0, 1), "tamaño de pantalla no válido"),
        (saludo(65535, 65535), "tamaño de pantalla no válido"),
        (
            [saludo(1, 1), rec(1, 0, 1, 1, 0)].concat(),
            "imagen no válida",
        ),
        (
            [saludo(1, 1), rec(0, 0, 1, 1, 2)].concat(),
            "imagen no válida",
        ),
        (
            [saludo(1, 1), rec(0, 0, 1, 1, 0)].concat(),
            "la pantalla se ha cerrado",
        ),
    ] {
        assert_eq!(capturar(&b).unwrap_err().to_string(), motivo);
    }
}

#[test]
fn plazo_y_cierre() -> io::Result<()> {
    let (a, mut b) = UnixStream::pair()?;
    let e = fotografiar(a.into(), Duration::from_millis(25)).unwrap_err();
    assert!(matches!(
        e.kind(),
        io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
    ));
    assert_eq!(b.read(&mut [0])?, 0);
    Ok(())
}

#[test]
fn plazo_total_contra_goteo_lento() -> io::Result<()> {
    let escucha = TcpListener::bind("127.0.0.1:0")?;
    let dir = escucha.local_addr()?;
    let hilo = thread::spawn(move || {
        let Ok((mut s, _)) = escucha.accept() else {
            return;
        };
        for _ in 0..20 {
            if s.write_all(&[b'R']).is_err() {
                break;
            }
            thread::sleep(Duration::from_millis(60));
        }
    });
    let cliente = TcpStream::connect(dir)?;
    let inicio = Instant::now();
    let e = fotografiar(cliente.into(), Duration::from_millis(200)).unwrap_err();
    assert!(matches!(
        e.kind(),
        io::ErrorKind::WouldBlock | io::ErrorKind::TimedOut
    ));
    assert!(inicio.elapsed() < Duration::from_millis(600));
    let _ = hilo.join();
    Ok(())
}
