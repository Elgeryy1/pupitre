//! El archivo de los datos del portal: `tar` POSIX por trozos, como lo escribe `tarfile` en Python.
use super::{Res, formato::Marcha};
use std::{
    ffi::OsStr,
    fs::{File, Metadata},
    io::{self, Read, Write},
    os::unix::{ffi::OsStrExt, fs::MetadataExt},
    path::Path,
};

fn octal(campo: &mut [u8], n: u64) -> bool {
    let t = format!("{n:0ancho$o}", ancho = campo.len() - 1);
    let cabe = t.len() < campo.len();
    if cabe {
        campo[..t.len()].copy_from_slice(t.as_bytes());
    }
    cabe
}
/// «largo clave=valor\n», donde el largo se cuenta a sí mismo.
fn apunte(clave: &str, valor: &[u8]) -> Vec<u8> {
    let resto = clave.len() + valor.len() + 3;
    let mut n = resto + 1;
    while n != resto + n.to_string().len() {
        n = resto + n.to_string().len();
    }
    [format!("{n} {clave}=").as_bytes(), valor, b"\n"].concat()
}
fn cabecera(s: &mut dyn Write, nombre: &[u8], m: &Metadata, tipo: u8, largo: u64) -> Res<()> {
    let mut b = [0u8; 512];
    let corto = &nombre[..nombre.len().min(100)];
    b[..corto.len()].copy_from_slice(corto);
    octal(&mut b[100..108], u64::from(m.mode() & 0o7777));
    // Al extraer no se usan los dueños. Los que no caben se dejan a cero.
    for (campo, n) in [(108, m.uid()), (116, m.gid())] {
        if !octal(&mut b[campo..campo + 8], n.into()) {
            octal(&mut b[campo..campo + 8], 0);
        }
    }
    let mut extra = Vec::new();
    if nombre.len() > 100 || !nombre.is_ascii() {
        extra.extend(apunte("path", nombre));
    }
    if !octal(&mut b[124..136], largo) {
        octal(&mut b[124..136], 0);
        extra.extend(apunte("size", largo.to_string().as_bytes()));
    }
    octal(&mut b[136..148], m.mtime().max(0) as u64);
    b[156] = tipo;
    b[257..265].copy_from_slice(b"ustar\x0000");
    if !extra.is_empty() {
        cabecera(s, b"./PaxHeaders/pupitre", m, b'x', extra.len() as u64)?;
        s.write_all(&extra)?;
        relleno(s, extra.len() as u64)?;
    }
    b[148..156].fill(b' ');
    let suma = b.iter().map(|&x| u64::from(x)).sum();
    octal(&mut b[148..155], suma);
    s.write_all(&b)?;
    Ok(())
}
fn relleno(s: &mut dyn Write, largo: u64) -> io::Result<()> {
    s.write_all(&[0; 512][..((512 - largo % 512) % 512) as usize])
}
/// Mete una ruta con todo lo que tenga dentro. Lo que se borre mientras tanto se salta. Ni enlaces ni archivos especiales.
pub(super) fn meter(s: &mut dyn Write, ruta: &Path, nombre: &OsStr, marcha: &Marcha<'_>) -> Res<()> {
    marcha.cortar()?;
    let falta = |e: &io::Error| e.kind() == io::ErrorKind::NotFound;
    let m = match ruta.symlink_metadata() {
        Err(e) if falta(&e) => return Ok(()),
        m => m?,
    };
    if m.is_dir() {
        let mut hijos = match ruta.read_dir() {
            Err(e) if falta(&e) => return Ok(()),
            l => l?.collect::<io::Result<Vec<_>>>()?,
        };
        hijos.sort_by_key(|x| x.file_name());
        cabecera(s, &[nombre.as_bytes(), b"/"].concat(), &m, b'5', 0)?;
        for x in hijos {
            let n = [nombre.as_bytes(), b"/", x.file_name().as_bytes()].concat();
            meter(s, &x.path(), OsStr::from_bytes(&n), marcha)?;
        }
    } else if m.is_file() {
        let f = match File::open(ruta) {
            Err(e) if falta(&e) => return Ok(()),
            f => f?,
        };
        let m = f.metadata()?;
        if !m.is_file() {
            return Ok(());
        }
        cabecera(s, nombre.as_bytes(), &m, b'0', m.len())?;
        let (mut f, mut b, mut queda) = (f.take(m.len()), vec![0; 1 << 16], m.len());
        while queda > 0 {
            marcha.cortar()?;
            let n = f.read(&mut b)?;
            if n == 0 {
                return Err(io::Error::from(io::ErrorKind::UnexpectedEof).into());
            }
            s.write_all(&b[..n])?;
            queda -= n as u64;
        }
        relleno(s, m.len())?;
    }
    Ok(())
}
pub(super) fn cerrar(s: &mut dyn Write) -> io::Result<()> {
    s.write_all(&[0; 1024])
}
