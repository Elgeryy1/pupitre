//! Captura BGRX cuando el motor no puede leer la imagen de la gráfica.
use crate::emision::FORMATO;
use std::io::{self, Read, Write};
use std::os::{fd::OwnedFd, unix::net::UnixStream};
use std::time::Duration;

struct Pantalla(UnixStream);

impl Pantalla {
    fn leer(&mut self, destino: &mut [u8]) -> io::Result<()> {
        for trozo in destino.chunks_mut(1 << 20) {
            self.0.read_exact(trozo).map_err(|e| {
                if e.kind() == io::ErrorKind::UnexpectedEof {
                    io::Error::other("la pantalla se ha cerrado")
                } else {
                    e
                }
            })?;
        }
        Ok(())
    }

    fn saltar(&mut self, mut n: usize) -> io::Result<()> {
        let mut b = [0; 8192];
        while n != 0 {
            let k = n.min(b.len());
            self.leer(&mut b[..k])?;
            n -= k;
        }
        Ok(())
    }

    fn byte(&mut self) -> io::Result<u8> {
        let mut b = [0; 1];
        self.leer(&mut b)?;
        Ok(b[0])
    }
    fn corto(&mut self) -> io::Result<u16> {
        let mut b = [0; 2];
        self.leer(&mut b)?;
        Ok(u16::from_be_bytes(b))
    }
    fn largo(&mut self) -> io::Result<u32> {
        let mut b = [0; 4];
        self.leer(&mut b)?;
        Ok(u32::from_be_bytes(b))
    }
}

pub fn fotografiar(fd: OwnedFd, espera: Duration) -> io::Result<(u16, u16, Vec<u8>)> {
    let mut s = Pantalla(UnixStream::from(fd));
    s.0.set_nonblocking(false)?;
    s.0.set_read_timeout(Some(espera))?;
    s.0.set_write_timeout(Some(espera))?;
    s.saltar(12)?;
    s.0.write_all(b"RFB 003.008\n")?;
    let mut tipos = vec![0; s.byte()? as usize];
    s.leer(&mut tipos)?;
    if !tipos.contains(&1) {
        return Err(io::Error::other("la pantalla pide contraseña"));
    }
    s.0.write_all(&[1])?;
    if s.largo()? != 0 {
        return Err(io::Error::other("la pantalla no deja entrar"));
    }
    s.0.write_all(&[1])?;
    let (an, al) = (s.corto()?, s.corto()?);
    s.saltar(16)?;
    let nombre = s.largo()?;
    s.saltar(nombre as usize)?;
    let mut faltan = an as usize * al as usize;
    if !(1..=7680 * 4320).contains(&faltan) {
        return Err(io::Error::other("tamaño de pantalla no válido"));
    }
    let mut pedido = FORMATO.to_vec();
    pedido.extend([2, 0, 0, 1, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0]);
    pedido.extend(an.to_be_bytes());
    pedido.extend(al.to_be_bytes());
    s.0.write_all(&pedido)?;
    let mut lienzo = vec![0; 4 * faltan];
    while faltan > 0 {
        match s.byte()? {
            1 => {
                s.saltar(3)?;
                let n = s.corto()?;
                s.saltar(6 * n as usize)?;
            }
            3 => {
                s.saltar(3)?;
                let n = s.largo()?;
                s.saltar(n as usize)?;
            }
            0 => {
                s.saltar(1)?;
                for _ in 0..s.corto()? {
                    let x = s.corto()? as usize;
                    let y = s.corto()? as usize;
                    let w = s.corto()? as usize;
                    let h = s.corto()? as usize;
                    if s.largo()? != 0 || x + w > an as usize || y + h > al as usize {
                        return Err(io::Error::other("imagen no válida"));
                    }
                    for fila in y..y + h {
                        let i = 4 * (fila * an as usize + x);
                        s.leer(&mut lienzo[i..i + 4 * w])?;
                    }
                    // Igual que en Python, se cuenta el área incluso si hay solapamiento.
                    faltan = faltan.saturating_sub(w * h);
                }
            }
            _ => (),
        }
    }
    Ok((an, al, lienzo))
}
