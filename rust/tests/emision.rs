use pupitre::emision::{Cambio, Emisiones, Espectador, Mensaje, Pantalla};
use pupitre::vnc::conectar;
use std::io::{self, Write};
use std::os::unix::net::UnixStream as Socket;
use std::process::{Command, Stdio};
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering::SeqCst},
};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use tokio::time::timeout;

const ESPERA: Duration = Duration::from_secs(3);

fn saludo(w: u16, h: u16) -> Vec<u8> {
    let mut d = b"RFB 003.008\n\x01\x01\0\0\0\0".to_vec();
    d.extend(w.to_be_bytes());
    d.extend(h.to_be_bytes());
    d.extend([0; 20]);
    d
}

fn recuadro(x: u16, y: u16, w: u16, h: u16, cod: i32) -> Vec<u8> {
    let mut b = vec![0, 0, 0, 1];
    for n in [x, y, w, h] {
        b.extend(n.to_be_bytes());
    }
    b.extend(cod.to_be_bytes());
    b
}

async fn imagen(e: &mut Espectador) -> io::Result<Arc<Vec<u8>>> {
    let Some(Mensaje::Imagen(foto)) = timeout(ESPERA, e.siguiente(|| true)).await?? else {
        panic!("Falta la imagen")
    };
    assert_eq!(foto[12..15], [255, 216, 255]);
    Ok(foto)
}

async fn listo(s: &mut UnixStream) -> io::Result<()> {
    let mut bytes = [0; 56];
    timeout(ESPERA, s.read_exact(&mut bytes)).await??;
    assert_eq!(&bytes[..14], b"RFB 003.008\n\x01\x01");
    assert_eq!((bytes[14], bytes[34], bytes[46]), (0, 2, 3));
    Ok(())
}

#[tokio::test]
async fn una_conexion_dos_personas() -> io::Result<()> {
    let mut em = Emisiones::default();
    let (a, b) = Socket::pair()?;
    let mut s = conectar(b.into())?;
    let raton = Arc::new(AtomicBool::new(false));
    let r = raton.clone();
    let mut uno = em.ver(
        "e",
        move || Ok(Some(a.into())),
        move || r.load(SeqCst).then_some((5, 8)),
    );
    let mut dos = em.ver("e", || panic!("Segunda conexión"), || None);
    s.write_all(&saludo(4, 2)).await?;
    listo(&mut s).await?;
    let inicial = [recuadro(0, 0, 4, 2, 0), [40, 90, 160, 0].repeat(8)].concat();
    s.write_all(&inicial).await?;
    let foto = imagen(&mut uno).await?;
    assert_eq!(foto[..12], [0, 4, 0, 2, 0, 0, 0, 0, 0, 4, 0, 2]);
    assert!(Arc::ptr_eq(&foto, &imagen(&mut dos).await?));
    if std::env::var_os("COMPARAR_PILLOW").is_some() {
        let mut p = Command::new("python3")
            .args(["-B", "tests/emision.py"])
            .stdin(Stdio::piped())
            .spawn()?;
        let mut entrada = p.stdin.take().ok_or(io::Error::other("Falta entrada"))?;
        entrada.write_all(&inicial)?;
        entrada.write_all(&foto)?;
        drop(entrada);
        assert!(p.wait()?.success());
    }
    raton.store(true, SeqCst);
    let Some(Mensaje::Cursor(d)) = uno.siguiente(|| true).await? else {
        panic!("Falta cursor")
    };
    assert_eq!(d, serde_json::json!({"x":5,"y":8}));
    raton.store(false, SeqCst);
    let Some(Mensaje::Cursor(d)) = uno.siguiente(|| true).await? else {
        panic!("Falta ocultar cursor")
    };
    assert_eq!(d, serde_json::json!({}));
    for x in [1, 2] {
        let mut pedido = [0; 10];
        timeout(ESPERA, s.read_exact(&mut pedido)).await??;
        assert_eq!(pedido, [3, 1, 0, 0, 0, 0, 0, 4, 0, 2]);
        s.write_all(&recuadro(x, 1, 1, 1, 0)).await?;
        s.write_all(&[0, 0, 0, 0]).await?;
        assert_eq!(
            imagen(&mut uno).await?[..12],
            [0, 4, 0, 2, 0, x as u8, 0, 1, 0, 1, 0, 1]
        );
    }
    assert_eq!(imagen(&mut dos).await?[..12], foto[..12]);
    assert!(uno.siguiente(|| false).await?.is_none());
    drop(uno);
    drop(dos);
    let mut resto = Vec::new();
    timeout(ESPERA, s.read_to_end(&mut resto)).await??;
    Ok(())
}

#[tokio::test]
async fn mensajes_y_recortes() -> io::Result<()> {
    let (a, b) = Socket::pair()?;
    let mut s = conectar(b.into())?;
    s.write_all(&saludo(4, 2)).await?;
    let mut p = Pantalla::abrir(a.into(), ESPERA).await?;
    listo(&mut s).await?;
    s.write_all(&[2, 3, 0, 0, 0, 255, 255, 255, 254, 1, 2, 0, 0, 0, 0])
        .await?;
    for _ in 0..2 {
        assert!(matches!(p.leer().await?, Cambio::Otro));
    }
    assert!(matches!(p.leer().await?, Cambio::Quieto));
    s.write_all(&recuadro(0, 0, 3, 1, -223)).await?;
    assert!(matches!(p.leer().await?, Cambio::Recuadro(_)));
    assert_eq!(p.imagen().rgb, vec![0; 9]);
    let mut varios = recuadro(2, 0, 2, 1, 0);
    varios[3] = 2;
    varios.extend([3, 2, 1, 0, 7, 8, 9, 0]);
    varios.extend(&recuadro(0, 0, 1, 1, 0)[4..]);
    varios.extend([6, 5, 4, 0]);
    s.write_all(&varios).await?;
    let Cambio::Recuadro(c) = p.leer().await? else {
        panic!("Falta el recuadro")
    };
    assert_eq!((c.x, c.y, c.fin_x, c.fin_y), (0, 0, 4, 1));
    assert_eq!(p.imagen().rgb, [4, 5, 6, 0, 0, 0, 1, 2, 3]);
    Ok(())
}

#[tokio::test]
async fn fin_si_falla_el_productor() -> io::Result<()> {
    let mut emisiones = Emisiones::default();
    let mut uno = emisiones.ver("a", || panic!("Fallo de captura"), || None);
    assert!(timeout(ESPERA, uno.siguiente(|| true)).await??.is_none());
    let mut dos = emisiones.ver("a", || Ok(None), || None);
    assert!(timeout(ESPERA, dos.siguiente(|| true)).await??.is_none());
    Ok(())
}

#[tokio::test]
async fn rechazos() -> io::Result<()> {
    for d in [
        saludo(0, 1),
        saludo(65535, 65535),
        b"RFB 003.008\n\x01\x02".to_vec(),
        b"RFB 003.008\n\x01\x01\0\0\0\x01".to_vec(),
    ] {
        let (a, b) = Socket::pair()?;
        let mut s = conectar(b.into())?;
        s.write_all(&d).await?;
        assert!(Pantalla::abrir(a.into(), ESPERA).await.is_err());
    }
    for d in [
        vec![7],
        recuadro(0, 0, 1, 1, 77),
        recuadro(0, 0, 65535, 65535, 0),
        recuadro(0, 0, 0, 0, -223),
    ] {
        let (a, b) = Socket::pair()?;
        let mut s = conectar(b.into())?;
        s.write_all(&saludo(4, 2)).await?;
        s.write_all(&d).await?;
        let mut p = Pantalla::abrir(a.into(), ESPERA).await?;
        assert!(p.leer().await.is_err());
    }
    Ok(())
}
