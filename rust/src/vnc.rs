//! Conexión secundaria con la pantalla, sin pedir imágenes.
use flate2::{Compression, Decompress, FlushDecompress, write::ZlibEncoder};
use std::io::{self, Write};
use std::os::fd::OwnedFd;
use std::sync::Arc;
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{
    UnixStream,
    unix::{OwnedReadHalf, OwnedWriteHalf},
};
use tokio::sync::Mutex;
use tokio::time::timeout;

pub use crate::rfb::PORTAPAPELES;
pub const SONIDO: i32 = -259;
pub const TAMANO: i32 = -308;
pub const MAX_TEXTO: usize = 1 << 20;
pub const FREC: u32 = 48000;
pub const CANALES: u8 = 2;
const TEXTO: u32 = 1;
const CAPS: u32 = 1 << 24;
const PIDE: u32 = 1 << 25;
const HAY: u32 = 1 << 27;
const DA: u32 = 1 << 28;

#[derive(Debug, PartialEq)]
pub enum Suceso {
    Empieza,
    Para,
    Sonido(Vec<u8>),
    Timbre,
    Hay(bool),
    Piden,
    Texto(String),
}

pub struct Rfb {
    lee: OwnedReadHalf,
    pub escribe: Escritor,
}

#[derive(Clone)]
pub struct Escritor(Arc<Mutex<OwnedWriteHalf>>);

pub fn conectar(fd: OwnedFd) -> io::Result<UnixStream> {
    let socket = std::os::unix::net::UnixStream::from(fd);
    socket.set_nonblocking(true)?;
    UnixStream::from_std(socket)
}

async fn saltar(lee: &mut OwnedReadHalf, mut n: usize) -> io::Result<()> {
    let mut buf = [0; 8192];
    while n > 0 {
        let cuantos = n.min(buf.len());
        lee.read_exact(&mut buf[..cuantos]).await?;
        n -= cuantos;
    }
    Ok(())
}

impl Rfb {
    pub async fn abrir(fd: OwnedFd, extras: &[i32]) -> io::Result<Self> {
        let (lee, escribe) = conectar(fd)?.into_split();
        let mut x = Self {
            lee,
            escribe: Escritor(Arc::new(Mutex::new(escribe))),
        };
        timeout(Duration::from_secs(10), x.saludar(extras)).await??;
        Ok(x)
    }

    async fn saludar(&mut self, extras: &[i32]) -> io::Result<()> {
        let lee = &mut self.lee;
        let mut escribe = self.escribe.0.lock().await;
        saltar(lee, 12).await?;
        escribe.write_all(b"RFB 003.008\n").await?;
        let mut tipos = vec![0; lee.read_u8().await? as usize];
        lee.read_exact(&mut tipos).await?;
        if !tipos.contains(&1) {
            return Err(io::Error::other(
                "la pantalla pide una contraseña inesperada",
            ));
        }
        escribe.write_u8(1).await?;
        if lee.read_u32().await? != 0 {
            return Err(io::Error::other("la pantalla rechaza la conexión"));
        }
        escribe.write_u8(1).await?;
        saltar(lee, 20).await?;
        let n = lee.read_u32().await?;
        saltar(lee, n as usize).await?;
        let cantidad = u16::try_from(extras.len() + 1)
            .map_err(|_| io::Error::other("Demasiadas codificaciones."))?;
        let mut lista = vec![2, 0];
        lista.extend(cantidad.to_be_bytes());
        lista.extend([0; 4]);
        for c in extras {
            lista.extend(c.to_be_bytes());
        }
        escribe.write_all(&lista).await
    }

    pub async fn cerrar(&mut self) -> io::Result<()> {
        self.escribe.0.lock().await.shutdown().await
    }

    pub async fn suceso(&mut self) -> io::Result<Suceso> {
        loop {
            let lee = &mut self.lee;
            match lee.read_u8().await? {
                0 => {
                    lee.read_u8().await?;
                    for _ in 0..lee.read_u16().await? {
                        saltar(lee, 8).await?;
                        match lee.read_i32().await? {
                            TAMANO => {
                                let n = lee.read_u8().await? as usize;
                                saltar(lee, 3 + 16 * n).await?;
                            }
                            SONIDO => (),
                            c => return Err(inesperada(c)),
                        }
                    }
                }
                1 => {
                    saltar(lee, 3).await?;
                    let n = lee.read_u16().await? as usize;
                    saltar(lee, 6 * n).await?;
                }
                2 => return Ok(Suceso::Timbre),
                3 => {
                    saltar(lee, 3).await?;
                    let largo = lee.read_i32().await?;
                    let n = largo.unsigned_abs() as usize;
                    if n > 2 * MAX_TEXTO {
                        return Err(io::Error::other("portapapeles demasiado grande"));
                    }
                    if largo >= 0 || n < 4 {
                        saltar(lee, n).await?;
                        continue;
                    }
                    let banderas = lee.read_u32().await?;
                    let mut dato = vec![0; n - 4];
                    lee.read_exact(&mut dato).await?;
                    if banderas & CAPS != 0 {
                        self.escribe
                            .cortar(CAPS | PIDE | HAY | DA | TEXTO, &[0; 4])
                            .await?;
                    } else if banderas & HAY != 0 {
                        return Ok(Suceso::Hay(banderas & TEXTO != 0));
                    } else if banderas & TEXTO != 0 {
                        if banderas & PIDE != 0 {
                            return Ok(Suceso::Piden);
                        }
                        if banderas & DA != 0
                            && let Some(s) = texto(&dato)
                        {
                            return Ok(Suceso::Texto(s));
                        }
                    }
                }
                255 => {
                    let sub = lee.read_u8().await?;
                    let op = lee.read_u16().await?;
                    if sub != 1 {
                        return Err(io::Error::other("respuesta inesperada de la pantalla"));
                    }
                    if op == 2 {
                        let mut datos = vec![0; lee.read_u32().await?.min(1 << 22) as usize];
                        lee.read_exact(&mut datos).await?;
                        return Ok(Suceso::Sonido(datos));
                    }
                    return Ok(if op == 1 {
                        Suceso::Empieza
                    } else {
                        Suceso::Para
                    });
                }
                t => return Err(inesperada(t.into())),
            }
        }
    }
}

fn inesperada(c: i32) -> io::Error {
    io::Error::other(format!("respuesta inesperada de la pantalla ({c})"))
}

fn texto(dato: &[u8]) -> Option<String> {
    // Limitar al descomprimir, antes de fiarse del tamaño anunciado.
    let mut d = Vec::with_capacity(MAX_TEXTO + 8);
    Decompress::new(true)
        .decompress_vec(dato, &mut d, FlushDecompress::None)
        .ok()?;
    let Some((largo, b)) = d.split_first_chunk::<4>() else {
        return Some(String::new());
    };
    let n = (u32::from_be_bytes(*largo) as usize)
        .min(MAX_TEXTO)
        .min(b.len());
    Some(
        String::from_utf8_lossy(&b[..n])
            .trim_end_matches('\0')
            .to_owned(),
    )
}

impl Escritor {
    pub async fn oir(&mut self) -> io::Result<()> {
        let mut dato = vec![255, 1, 0, 2, 3, CANALES];
        dato.extend(FREC.to_be_bytes());
        dato.extend([255, 1, 0, 0]);
        self.0.lock().await.write_all(&dato).await
    }

    async fn cortar(&mut self, banderas: u32, datos: &[u8]) -> io::Result<()> {
        let mut m = vec![6, 0, 0, 0];
        m.extend((-(4 + datos.len() as i32)).to_be_bytes());
        m.extend(banderas.to_be_bytes());
        m.extend(datos);
        self.0.lock().await.write_all(&m).await
    }

    pub async fn ofrecer_texto(&mut self) -> io::Result<()> {
        self.cortar(HAY | TEXTO, &[]).await
    }
    pub async fn pedir_texto(&mut self) -> io::Result<()> {
        self.cortar(PIDE | TEXTO, &[]).await
    }

    pub async fn dar_texto(&mut self, texto: &str) -> io::Result<()> {
        let b = &texto.as_bytes()[..texto.floor_char_boundary(MAX_TEXTO)];
        let mut z = ZlibEncoder::new(Vec::new(), Compression::default());
        z.write_all(&(b.len() as u32).to_be_bytes())?;
        z.write_all(b)?;
        self.cortar(DA | TEXTO, &z.finish()?).await
    }

    pub async fn medir(&mut self, ancho: u16, alto: u16) -> io::Result<()> {
        let mut m = vec![251, 0];
        for v in [ancho, alto, 256, 0, 0, 0, 0, ancho, alto, 0, 0] {
            m.extend(v.to_be_bytes());
        }
        self.0.lock().await.write_all(&m).await
    }
}
