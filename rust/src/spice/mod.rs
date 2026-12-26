//! Puente de un canal ya autorizado por el portal.
mod agente;
mod entradas;
pub use agente::{Agente, Monitor};
pub use entradas::{Control, Entradas, suelta};
use std::io;
use std::time::Duration;
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::time::timeout;

pub const PRINCIPAL: u8 = 1;
pub const ENTRADAS: u8 = 3;
pub const SONIDO: u8 = 5;
pub const MICRO: u8 = 6;
pub const USB: u8 = 9;
const CAP_MINI: u32 = 8;
const TOPE: usize = 1 << 24;
const ESPERA: Duration = Duration::from_secs(8);

pub struct Saludo {
    cabecera: [u8; 16],
    cuerpo: Vec<u8>,
}

impl Saludo {
    pub fn canal(&self) -> u8 {
        self.cuerpo[4]
    }
    async fn enviar(&self, w: &mut (impl AsyncWrite + Unpin)) -> io::Result<()> {
        w.write_all(&self.cabecera).await?;
        w.write_all(&self.cuerpo).await
    }
}

pub async fn enlace(lee: &mut (impl AsyncRead + Unpin), limite: usize) -> io::Result<Saludo> {
    let mut cabecera = [0; 16];
    lee.read_exact(&mut cabecera).await?;
    let n = numero(&cabecera, 12) as usize;
    if &cabecera[..4] != b"REDQ" || !(18..=limite).contains(&n) {
        return Err(io::Error::other("no habla SPICE"));
    }
    let mut cuerpo = vec![0; n];
    lee.read_exact(&mut cuerpo).await?;
    Ok(Saludo { cabecera, cuerpo })
}

fn numero(d: &[u8], i: usize) -> u32 {
    u32::from_le_bytes([d[i], d[i + 1], d[i + 2], d[i + 3]])
}

pub fn capacidades(d: &[u8], i: usize) -> u32 {
    if d.len().saturating_sub(i) < 12 || !(1..=8).contains(&numero(d, i)) {
        return 0;
    }
    let desde = numero(d, i + 8) as usize;
    if d.len().saturating_sub(desde) < 4 {
        return 0;
    }
    numero(d, desde)
}

pub async fn copiar(
    lee: &mut (impl AsyncRead + Unpin),
    escribe: &mut (impl AsyncWrite + Unpin),
    espera: Option<Duration>,
) -> io::Result<()> {
    let mut buf = vec![0; 65536];
    loop {
        let n = lee.read(&mut buf).await?;
        if n == 0 {
            return Ok(());
        }
        let enviar = escribe.write_all(&buf[..n]);
        if let Some(t) = espera {
            timeout(t, enviar).await??;
        } else {
            enviar.await?;
        }
    }
}

fn mensaje(tipo: u16, dato: &[u8]) -> Vec<u8> {
    let mut m = Vec::with_capacity(dato.len() + 6);
    m.extend(tipo.to_le_bytes());
    m.extend((dato.len() as u32).to_le_bytes());
    m.extend(dato);
    m
}

async fn leer(
    lee: &mut (impl AsyncRead + Unpin),
    limite: usize,
    cliente: bool,
) -> io::Result<(u16, Vec<u8>)> {
    let tipo = lee.read_u16_le().await?;
    let largo = lee.read_u32_le().await? as usize;
    if largo > limite || (cliente && (106..=108).contains(&tipo) && largo > 65536) {
        return Err(io::Error::other("mensaje SPICE desmedido"));
    }
    let mut dato = vec![0; largo];
    lee.read_exact(&mut dato).await?;
    Ok((tipo, dato))
}

async fn autenticar(
    lee: &mut (impl AsyncRead + Unpin),
    escribe: &mut (impl AsyncWrite + Unpin),
) -> io::Result<()> {
    let mut datos = [0; 132];
    lee.read_exact(&mut datos).await?;
    escribe.write_all(&datos).await
}

pub async fn unir(
    mut cliente: impl AsyncRead + AsyncWrite + Unpin,
    mut maquina: impl AsyncRead + AsyncWrite + Unpin,
    saludo: Saludo,
    control: &Control,
    agente: Option<Agente>,
) -> io::Result<()> {
    let mut permiso = control.escuchar();
    let canal = saludo.canal();
    if canal == USB && !permiso.borrow().manda {
        return Err(io::Error::other("USB bloqueado"));
    }
    saludo.enviar(&mut maquina).await?;
    let otro = timeout(Duration::from_secs(10), enlace(&mut maquina, 4096)).await??;
    otro.enviar(&mut cliente).await?;
    let mini = capacidades(&saludo.cuerpo, 6) & CAP_MINI != 0
        && capacidades(&otro.cuerpo, 166) & CAP_MINI != 0;
    let (mut cl, mut ce) = tokio::io::split(cliente);
    let (mut ml, mut me) = tokio::io::split(maquina);
    match canal {
        PRINCIPAL => {
            // Sin la cabecera corta no se entiende lo que va al agente, y pasaría sin filtrar.
            if !mini {
                return Err(io::Error::other("programa SPICE demasiado antiguo"));
            }
            if let Some(a) = agente {
                return a.unir(cl, ce, ml, me).await;
            }
        }
        ENTRADAS => {
            if !mini {
                return Err(io::Error::other("programa SPICE demasiado antiguo"));
            }
            return tokio::select! {
                r=entradas::del_cliente(cl,me,permiso,control)=>r,
                r=copiar(&mut ml,&mut ce,Some(ESPERA))=>r,
            };
        }
        _ => (),
    }
    // Al finalizar un sentido se cancelan los demás, también al retirar un USB.
    tokio::select! {
        biased;
        _=permiso.changed(), if canal==USB=>Ok(()),
        r=copiar(&mut cl,&mut me,None)=>r,
        r=copiar(&mut ml,&mut ce,Some(ESPERA))=>r,
    }
}
