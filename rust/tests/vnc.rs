use pupitre::vnc::{MAX_TEXTO, PORTAPAPELES, Rfb, SONIDO, Suceso, TAMANO, conectar};
use std::io;
use std::os::unix::net::UnixStream as Socket;
use std::process::Command;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use tokio::time::timeout;

async fn abrir() -> io::Result<(Rfb, UnixStream)> {
    let (a, b) = Socket::pair()?;
    let mut s = conectar(b.into())?;
    s.write_all(b"RFB 003.008\n\x02\x02\x01").await?;
    s.write_all(&[0; 28]).await?;
    let x = Rfb::abrir(a.into(), &[SONIDO, TAMANO, PORTAPAPELES]).await?;
    Ok((x, s))
}

#[tokio::test]
async fn saludo_y_ordenes() -> io::Result<()> {
    let (mut x, mut s) = abrir().await?;
    x.escribe.oir().await?;
    x.escribe.medir(1440, 900).await?;
    x.escribe.ofrecer_texto().await?;
    x.escribe.pedir_texto().await?;
    x.escribe.dar_texto("hola ñ €").await?;
    x.cerrar().await?;
    let mut bytes = Vec::new();
    s.read_to_end(&mut bytes).await?;
    let python = Command::new("python3")
        .current_dir("..")
        .args([
            "-B",
            "-c",
            r#"
from vdi import vnc
import asyncio,sys
class Salida:
    def write(self,b): sys.stdout.buffer.write(b)
    async def drain(self): pass
async def comparar():
    lee=asyncio.StreamReader()
    lee.feed_data(b"RFB 003.008\n\2\2\1"+bytes(28))
    x=vnc.Rfb(lee,Salida())
    await x._saludar([vnc.SONIDO,vnc.TAMANO,vnc.PORTAPAPELES])
    x.oir()
    x.medir(1440,900)
    x.ofrecer_texto()
    x.pedir_texto()
    x.dar_texto("hola ñ €")
asyncio.run(comparar())
"#,
        ])
        .output()?;
    assert!(python.status.success());
    assert_eq!(bytes, python.stdout);
    Ok(())
}

#[tokio::test]
async fn denegado() -> io::Result<()> {
    for (saludo, motivo) in [
        (
            b"\x01\x02".as_slice(),
            "la pantalla pide una contraseña inesperada",
        ),
        (b"\x01\x01\0\0\0\x01", "la pantalla rechaza la conexión"),
    ] {
        let (a, b) = Socket::pair()?;
        let mut s = conectar(b.into())?;
        s.write_all(&[0; 12]).await?;
        s.write_all(saludo).await?;
        let Err(e) = Rfb::abrir(a.into(), &[]).await else {
            panic!("Conexión indebida")
        };
        assert_eq!(e.to_string(), motivo);
    }
    Ok(())
}

async fn siguiente(x: &mut Rfb) -> io::Result<Suceso> {
    timeout(Duration::from_secs(3), x.suceso()).await?
}

#[tokio::test]
async fn mensajes() -> io::Result<()> {
    let (mut x, mut s) = abrir().await?;
    s.write_all(&[0, 0, 0, 2]).await?;
    for c in [SONIDO, TAMANO] {
        s.write_all(&[0; 8]).await?;
        s.write_i32(c).await?;
    }
    s.write_u8(1).await?;
    s.write_all(&[0; 19]).await?;
    s.write_all(&[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 2])
        .await?;
    s.write_all(&[255, 1, 0, 1, 255, 1, 0, 2, 0, 0, 0, 2, 19, 20, 255, 1, 0, 0])
        .await?;
    for esperado in [
        Suceso::Timbre,
        Suceso::Empieza,
        Suceso::Sonido(vec![19, 20]),
        Suceso::Para,
    ] {
        assert_eq!(siguiente(&mut x).await?, esperado);
    }
    for (banderas, esperado) in [
        (0x08000001, Suceso::Hay(true)),
        (0x08000000, Suceso::Hay(false)),
        (0x02000001, Suceso::Piden),
    ] {
        s.write_all(&[3, 0, 0, 0]).await?;
        s.write_i32(-4).await?;
        s.write_u32(banderas).await?;
        assert_eq!(siguiente(&mut x).await?, esperado);
    }
    Ok(())
}

#[tokio::test]
async fn texto_con_tope() -> io::Result<()> {
    let (mut x, mut s) = abrir().await?;
    let datos = Command::new("python3")
        .args([
            "-B",
            "-c",
            r#"
import struct,sys,zlib
for b,n in [(b'basura',None),('ñ€\0'.encode(),6),(b'ab',99),(b'a'*50_000_000,50_000_000)]:
    z=b if n is None else zlib.compress(struct.pack('>I',n)+b)
    sys.stdout.buffer.write(struct.pack('>BxxxiI',3,-4-len(z),0x10000001)+z)
"#,
        ])
        .output()?;
    assert!(datos.status.success());
    s.write_all(&datos.stdout).await?;
    for texto in ["ñ€".to_owned(), "ab".to_owned(), "a".repeat(MAX_TEXTO)] {
        assert_eq!(siguiente(&mut x).await?, Suceso::Texto(texto));
    }
    s.write_all(&[3, 0, 0, 0, 128, 0, 0, 0]).await?;
    assert_eq!(
        siguiente(&mut x).await.unwrap_err().to_string(),
        "portapapeles demasiado grande"
    );
    Ok(())
}

#[tokio::test]
async fn datos_rotos() -> io::Result<()> {
    for bytes in [
        &[255, 9, 0, 0][..],
        &[7],
        &[0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1],
        &[255, 1, 0, 2, 0, 0, 0, 9, 1],
    ] {
        let (mut x, mut s) = abrir().await?;
        s.write_all(bytes).await?;
        s.shutdown().await?;
        assert!(siguiente(&mut x).await.is_err());
    }
    Ok(())
}

#[tokio::test]
async fn saludo_truncado_y_largo() -> io::Result<()> {
    let tipos_truncados = [&[0; 12][..], b"\x02\x01"].concat();
    let nombre_truncado = [
        &[0; 12][..],
        b"\x01\x01",
        &[0; 4],
        &[0; 20],
        &5u32.to_be_bytes(),
        b"ab",
    ]
    .concat();
    let largo_excesivo = [
        &[0; 12][..],
        b"\x01\x01",
        &[0; 4],
        &[0; 20],
        &u32::MAX.to_be_bytes(),
    ]
    .concat();
    for bytes in [
        b"RFB 00".as_slice(),
        tipos_truncados.as_slice(),
        nombre_truncado.as_slice(),
        largo_excesivo.as_slice(),
    ] {
        let (a, b) = Socket::pair()?;
        let mut s = conectar(b.into())?;
        s.write_all(bytes).await?;
        s.shutdown().await?;
        assert!(Rfb::abrir(a.into(), &[]).await.is_err());
    }
    Ok(())
}

#[tokio::test]
async fn portapapeles_excesivo_y_truncado() -> io::Result<()> {
    let grande_pos = (2 * MAX_TEXTO + 1) as i32;
    let grande_neg = -grande_pos;
    for largo in [grande_pos, grande_neg] {
        let (mut x, mut s) = abrir().await?;
        s.write_all(&[3, 0, 0, 0]).await?;
        s.write_i32(largo).await?;
        s.shutdown().await?;
        assert_eq!(
            siguiente(&mut x).await.unwrap_err().to_string(),
            "portapapeles demasiado grande"
        );
    }
    let truncado_neg = [
        &[3, 0, 0, 0][..],
        &(-10i32).to_be_bytes(),
        &0x10000001u32.to_be_bytes(),
        &[1, 2],
    ]
    .concat();
    for bytes in [&[3, 0, 0, 0, 0, 0][..], truncado_neg.as_slice()] {
        let (mut x, mut s) = abrir().await?;
        s.write_all(bytes).await?;
        s.shutdown().await?;
        assert!(siguiente(&mut x).await.is_err());
    }
    Ok(())
}
