use pupitre::spice::*;
use pupitre::vnc::{self, Rfb};
use std::io;
use std::process::Command;
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering::SeqCst},
};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt, DuplexStream, duplex};
use tokio::time::timeout;

fn m(t: u16, d: &[u8]) -> Vec<u8> {
    [&t.to_le_bytes()[..], &(d.len() as u32).to_le_bytes(), d].concat()
}

fn saludo(canal: u8, i: usize) -> Vec<u8> {
    let mut b = vec![0; 16 + i + 16];
    b[..4].copy_from_slice(b"REDQ");
    b[12] = (i + 16) as u8;
    b[20] = canal;
    b[16 + i] = 1;
    b[16 + i + 8] = (i + 12) as u8;
    b[16 + i + 12] = 8;
    b
}

async fn recibir(s: &mut DuplexStream, esperado: &[u8]) -> io::Result<()> {
    let mut d = vec![0; esperado.len()];
    timeout(Duration::from_secs(2), s.read_exact(&mut d)).await??;
    assert_eq!(d, esperado);
    Ok(())
}

#[test]
fn teclado_y_raton() -> io::Result<()> {
    let mut x = Entradas::nuevas(true);
    assert_eq!((suelta(30), suelta(0x4de0)), (158, 0xcde0));
    for (t, k) in [(101, 29u32), (101, 0x4de0), (101, 30), (102, 158)] {
        let d = k.to_le_bytes().to_vec();
        assert_eq!(x.pasar(t, d.clone())?, Some(d));
    }
    x.pasar(113, vec![1, 1, 0])?;
    assert_eq!(
        x.mandar(false),
        [
            m(102, &157u32.to_le_bytes()),
            m(102, &0xcde0u32.to_le_bytes()),
            m(114, &[1, 0, 0])
        ]
        .concat()
    );
    for t in [101, 102, 103, 104, 113, 114] {
        assert!(x.pasar(t, vec![1; 4])?.is_none());
    }
    for t in [111, 112] {
        let mut d = vec![1; 11];
        let r = x.pasar(t, d.clone())?;
        d[8..10].fill(0);
        assert_eq!(r, Some(d));
    }
    assert!(x.pasar(101, vec![1]).is_err());
    assert_eq!(x.pasar(3, vec![1])?, Some(vec![1]));
    x.mandar(true);
    for i in 0..100u32 {
        x.pasar(101, i.to_le_bytes().to_vec())?;
    }
    assert_eq!(x.mandar(false).len(), 640);
    Ok(())
}

#[tokio::test]
async fn canal_de_entradas_y_usb() -> io::Result<()> {
    for canal in [ENTRADAS, USB] {
        let control = Arc::new(Control::nuevo(true));
        let c = control.clone();
        let (mut cliente, cl) = duplex(8192);
        let (mut equipo, eq) = duplex(8192);
        let saludo1 = saludo(canal, 6);
        let saludo2 = saludo(canal, 166);
        let s = enlace(&mut saludo1.as_slice(), 4096).await?;
        let tarea = tokio::spawn(async move { unir(cl, eq, s, &c, None).await });
        equipo.write_all(&saludo2).await?;
        recibir(&mut equipo, &saludo1).await?;
        recibir(&mut cliente, &saludo2).await?;
        if canal == ENTRADAS {
            let inicio = [vec![0; 132], m(101, &[29, 0, 0, 0])].concat();
            cliente.write_all(&inicio).await?;
            recibir(&mut equipo, &inicio).await?;
            cliente.write_u8(101).await?;
            control.mandar(false);
            recibir(&mut equipo, &m(102, &[157, 0, 0, 0])).await?;
            cliente.write_all(&m(101, &[30, 0, 0, 0])[1..]).await?;
            cliente.write_all(&m(3, b"latido")).await?;
            recibir(&mut equipo, &m(3, b"latido")).await?;
            equipo.shutdown().await?;
        } else {
            cliente.write_all(b"datos").await?;
            recibir(&mut equipo, b"datos").await?;
            control.mandar(false);
        }
        timeout(Duration::from_secs(2), tarea).await???;
        assert_eq!(equipo.read(&mut [0]).await?, 0);
    }
    Ok(())
}

/// Sin la cabecera corta no se puede leer lo que va al agente: el portapapeles y los archivos pasarían sin mirar.
#[tokio::test]
async fn el_canal_principal_no_se_une_a_ciegas() -> io::Result<()> {
    let mut antiguo = saludo(PRINCIPAL, 6);
    antiguo[16 + 6 + 12] = 0;
    let (a, _cliente) = duplex(2048);
    let (b, mut maquina) = duplex(2048);
    maquina.write_all(&saludo(PRINCIPAL, 166)).await?;
    let s = enlace(&mut antiguo.as_slice(), 4096).await?;
    let control = Control::nuevo(true);
    let r = timeout(Duration::from_secs(2), unir(a, b, s, &control, None))
        .await
        .expect("el canal se ha unido sin filtrar");
    assert_eq!(
        r.unwrap_err().to_string(),
        "programa SPICE demasiado antiguo"
    );
    Ok(())
}

#[tokio::test]
async fn limites() -> io::Result<()> {
    assert_eq!(capacidades(&[], usize::MAX), 0);
    for n in [0u32, 17, 4097, u32::MAX] {
        let mut b = saludo(1, 6);
        b[12..16].copy_from_slice(&n.to_le_bytes());
        assert!(enlace(&mut b.as_slice(), 4096).await.is_err());
    }
    let mut otro = saludo(3, 166);
    otro[16 + 166] = 0;
    let (a, _cliente) = duplex(2048);
    let (b, mut maquina) = duplex(2048);
    maquina.write_all(&otro).await?;
    let s = enlace(&mut saludo(3, 6).as_slice(), 4096).await?;
    let r = unir(a, b, s, &Control::nuevo(true), None).await;
    assert_eq!(
        r.unwrap_err().to_string(),
        "programa SPICE demasiado antiguo"
    );
    let (mut a, _lento) = duplex(1);
    assert!(
        copiar(&mut &[1u8; 20][..], &mut a, Some(Duration::from_millis(10)))
            .await
            .is_err()
    );
    Ok(())
}

fn agente(tipo: u32, d: &[u8]) -> Vec<u8> {
    [
        &1u32.to_le_bytes()[..],
        &tipo.to_le_bytes(),
        &[0; 8],
        &(d.len() as u32).to_le_bytes(),
        d,
    ]
    .concat()
}

#[tokio::test]
async fn canal_principal() -> io::Result<()> {
    let (a, b) = std::os::unix::net::UnixStream::pair()?;
    let mut v = vnc::conectar(b.into())?;
    v.write_all(b"RFB 003.008\n\x01\x01").await?;
    v.write_all(&[0; 28]).await?;
    let rfb = Rfb::abrir(a.into(), &[]).await?;
    v.read_exact(&mut [0; 22]).await?;
    let comparte = Arc::new(AtomicBool::new(true));
    let permiso = comparte.clone();
    let agente_vnc = Agente {
        abrir: Box::pin(async move { Ok(rfb) }),
        al_medir: None,
        comparte: Box::new(move || permiso.load(SeqCst)),
    };
    let (mut cliente, cl) = duplex(8192);
    let (mut equipo, eq) = duplex(8192);
    let s = enlace(&mut saludo(1, 6).as_slice(), 4096).await?;
    let tarea =
        tokio::spawn(async move { unir(cl, eq, s, &Control::nuevo(true), Some(agente_vnc)).await });
    equipo.write_all(&saludo(1, 166)).await?;
    recibir(&mut equipo, &saludo(1, 6)).await?;
    recibir(&mut cliente, &saludo(1, 166)).await?;
    cliente.write_all(&[0; 132]).await?;
    recibir(&mut equipo, &[0; 132]).await?;
    equipo.write_all(&[0; 4]).await?;
    recibir(&mut cliente, &[0; 4]).await?;
    equipo.write_all(&m(103, &[0; 32])).await?;
    let mut init = [0; 32];
    init[16] = 1;
    init[20] = 10;
    recibir(&mut cliente, &m(103, &init)).await?;
    cliente.write_all(&m(106, &[])).await?;
    recibir(
        &mut cliente,
        &m(109, &agente(6, &[1, 0, 0, 0, 230, 33, 0, 0])),
    )
    .await?;
    let hay = [3, 0, 0, 0, 255, 255, 255, 252, 8, 0, 0, 1];
    v.write_all(&hay).await?;
    recibir(&mut cliente, &m(109, &agente(7, &[0, 0, 0, 0, 1, 0, 0, 0]))).await?;
    let cuerpo = [&[0, 0, 0, 0, 1, 0, 0, 0][..], "hola ñ".as_bytes()].concat();
    let monitores = [1u32, 0, 900, 1441, 32, 0, 0]
        .into_iter()
        .flat_map(u32::to_le_bytes)
        .collect::<Vec<_>>();
    for b in [agente(4, &cuerpo), agente(2, &monitores)].concat() {
        cliente.write_all(&m(107, &[b])).await?;
        recibir(&mut cliente, &m(110, &[1, 0, 0, 0])).await?;
    }
    recibir(&mut cliente, &m(109, &agente(3, &[2, 0, 0, 0, 1, 0, 0, 0]))).await?;
    let mut datos = vec![0; 8];
    timeout(Duration::from_secs(2), v.read_exact(&mut datos)).await??;
    assert_eq!(datos[0], 6);
    let n = i32::from_be_bytes(datos[4..].try_into().unwrap()).unsigned_abs() as usize;
    datos.resize(8 + n + 24, 0);
    timeout(Duration::from_secs(2), v.read_exact(&mut datos[8..])).await??;
    let py=Command::new("python3").current_dir("..").args(["-B","-c",r#"
from vdi import spice,vnc
import struct,sys
class W:
    def write(self,b): sys.stdout.buffer.write(b)
class C:
    def write(self,b): pass
a=spice.Agente(None)
a.ce=C()
a.x=vnc.Rfb(None,W())
for t,b in [(4,struct.pack('<II',0,1)+'hola ñ'.encode()),(2,struct.pack('<7I',1,0,900,1441,32,0,0))]:
    for x in struct.pack('<IIQI',1,t,0,len(b))+b: a._recibir(bytes([x]))
"#]).output()?;
    assert!(py.status.success());
    assert_eq!(datos, py.stdout);
    comparte.store(false, SeqCst);
    cliente.write_all(&m(107, &agente(4, &cuerpo))).await?;
    recibir(&mut cliente, &m(110, &[1, 0, 0, 0])).await?;
    cliente.write_all(&m(107, &agente(2, &monitores))).await?;
    recibir(&mut cliente, &m(110, &[1, 0, 0, 0])).await?;
    recibir(&mut cliente, &m(109, &agente(3, &[2, 0, 0, 0, 1, 0, 0, 0]))).await?;
    assert_eq!(v.read_u8().await?, 251);
    cliente.write_all(&[107, 0, 1, 0, 1, 0]).await?;
    let error = timeout(Duration::from_secs(2), tarea).await??.unwrap_err();
    assert_eq!(error.to_string(), "mensaje SPICE desmedido");
    Ok(())
}

#[tokio::test]
async fn vnc_rota_no_corta_el_principal() -> io::Result<()> {
    let (a, b) = std::os::unix::net::UnixStream::pair()?;
    let sordo = b.try_clone()?;
    let mut v = vnc::conectar(b.into())?;
    v.write_all(b"RFB 003.008\n\x01\x01").await?;
    v.write_all(&[0; 28]).await?;
    let rfb = Rfb::abrir(a.into(), &[]).await?;
    let agente_vnc = Agente {
        abrir: Box::pin(async move { Ok(rfb) }),
        al_medir: None,
        comparte: Box::new(|| true),
    };
    let (mut cliente, cl) = duplex(8192);
    let (mut equipo, eq) = duplex(8192);
    let s = enlace(&mut saludo(1, 6).as_slice(), 4096).await?;
    let tarea =
        tokio::spawn(async move { unir(cl, eq, s, &Control::nuevo(true), Some(agente_vnc)).await });
    equipo.write_all(&saludo(1, 166)).await?;
    recibir(&mut equipo, &saludo(1, 6)).await?;
    recibir(&mut cliente, &saludo(1, 166)).await?;
    cliente.write_all(&[0; 132]).await?;
    recibir(&mut equipo, &[0; 132]).await?;
    cliente.write_all(&m(106, &[])).await?;
    recibir(
        &mut cliente,
        &m(109, &agente(6, &[1, 0, 0, 0, 230, 33, 0, 0])),
    )
    .await?;
    // La pantalla deja de leer pero sigue abierta: solo falla lo que se le escribe.
    sordo.shutdown(std::net::Shutdown::Read)?;
    let monitores = [1u32, 0, 900, 1440, 32, 0, 0]
        .into_iter()
        .flat_map(u32::to_le_bytes)
        .collect::<Vec<_>>();
    cliente.write_all(&m(107, &agente(2, &monitores))).await?;
    tokio::time::sleep(Duration::from_millis(200)).await;
    if tarea.is_finished() {
        panic!("cortado: {:?}", tarea.await);
    }
    recibir(&mut cliente, &m(110, &[1, 0, 0, 0])).await?;
    recibir(&mut cliente, &m(109, &agente(3, &[2, 0, 0, 0, 1, 0, 0, 0]))).await?;
    cliente.write_all(&m(3, b"latido")).await?;
    recibir(&mut equipo, &m(3, b"latido")).await?;
    assert!(!tarea.is_finished());
    Ok(())
}
