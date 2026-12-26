//! Copias cifradas. Cada archivo lleva una marca, una sal propia y trozos AES-256-GCM numerados; el último va señalado, así uno
//! cortado, desordenado o cambiado no se da por bueno. La clave sale de la frase que pone quien administra y se guarda en los datos
//! del portal, nunca dentro de una copia.
use super::{Res, conflicto, formato, mal};
use ring::{aead, hmac};
use serde_json::{Map, Value, json};
use std::{
    io::{self, Read, Write},
    path::{Path, PathBuf},
};

pub(crate) const ARCHIVO: &str = "copias.claves";
const MARCA: &[u8; 8] = b"PUPCIF1\n";
const TROZO: usize = 64 << 10;
const SELLO: usize = 16;
const LARGAS: &str = "La clave de las copias tiene que tener entre 12 y 200 caracteres.";

#[derive(Clone)]
pub(crate) struct Clave {
    pub(crate) sal: [u8; 16],
    bytes: [u8; 32],
}

fn hmac(clave: &[u8], partes: &[&[u8]]) -> [u8; 32] {
    let mut c = hmac::Context::with_key(&hmac::Key::new(hmac::HMAC_SHA256, clave));
    for p in partes {
        c.update(p);
    }
    let mut s = [0; 32];
    s.copy_from_slice(c.sign().as_ref());
    s
}
fn hexa(b: &[u8]) -> String {
    base16ct::lower::encode_string(b)
}
fn de_hexa<const N: usize>(s: &str) -> Option<[u8; N]> {
    base16ct::lower::decode_vec(s).ok()?.try_into().ok()
}

impl Clave {
    pub(crate) fn derivar(frase: &str, sal: [u8; 16]) -> Res<Self> {
        if !(12..=200).contains(&frase.chars().count()) {
            return mal(LARGAS);
        }
        let mut bytes = [0; 32];
        let parametros = scrypt::Params::new(15, 8, 1)
            .map_err(|_| super::Fallo::Interno("Parámetros de clave no válidos.".into()))?;
        scrypt::scrypt(frase.as_bytes(), &sal, &parametros, &mut bytes)
            .map_err(|_| super::Fallo::Interno("No se ha podido preparar la clave.".into()))?;
        Ok(Self { sal, bytes })
    }
    pub(crate) fn nueva(frase: &str) -> Res<Self> {
        Self::derivar(frase, rand::random())
    }
    /// Para saber con cuál se cifró una copia sin decir nada de la clave.
    pub(crate) fn id(&self) -> String {
        hexa(&hmac(&self.bytes, &[b"identificador"])[..8])
    }
    /// Firma con clave del manifiesto: sin ella, cualquiera con la carpeta podría rehacer la firma sin clave.
    pub(crate) fn sello(&self, texto: &[u8]) -> String {
        hexa(&hmac(&self.bytes, &[b"manifiesto", texto]))
    }
    fn llave(&self, sal: &[u8]) -> io::Result<aead::LessSafeKey> {
        let bytes = hmac(&self.bytes, &[b"archivo", sal]);
        aead::UnboundKey::new(&aead::AES_256_GCM, &bytes)
            .map(aead::LessSafeKey::new)
            .map_err(|_| io::Error::other("No se ha podido preparar el cifrado."))
    }
}

/// Cada archivo tiene su clave, así que basta con numerar los trozos.
fn nonce(n: u64, ultimo: bool) -> aead::Nonce {
    let mut b = [0; 12];
    b[3..11].copy_from_slice(&n.to_be_bytes());
    b[11] = ultimo.into();
    aead::Nonce::assume_unique_for_key(b)
}

struct Llave {
    llave: aead::LessSafeKey,
    n: u64,
    claro: Vec<u8>,
}
/// Lo que se escribe, cifrado si hay clave. Hay que llamar a `cerrar`: sin el último trozo no se puede leer.
pub(crate) struct Cifra<W> {
    f: W,
    llave: Option<Llave>,
}
impl<W: Write> Cifra<W> {
    pub(crate) fn nuevo(mut f: W, clave: Option<&Clave>) -> io::Result<Self> {
        let llave = match clave {
            None => None,
            Some(c) => {
                let sal: [u8; 16] = rand::random();
                f.write_all(MARCA)?;
                f.write_all(&sal)?;
                Some(Llave {
                    llave: c.llave(&sal)?,
                    n: 0,
                    claro: Vec::with_capacity(2 * TROZO),
                })
            }
        };
        Ok(Self { f, llave })
    }
    fn trozo(f: &mut W, l: &mut Llave, largo: usize, ultimo: bool) -> io::Result<()> {
        let mut t: Vec<u8> = l.claro.drain(..largo).collect();
        l.llave
            .seal_in_place_append_tag(nonce(l.n, ultimo), aead::Aad::empty(), &mut t)
            .map_err(|_| io::Error::other("No se ha podido cifrar."))?;
        l.n += 1;
        f.write_all(&t)
    }
    pub(crate) fn cerrar(mut self) -> io::Result<W> {
        if let Some(mut l) = self.llave.take() {
            let largo = l.claro.len();
            Self::trozo(&mut self.f, &mut l, largo, true)?;
        }
        Ok(self.f)
    }
}
impl<W: Write> Write for Cifra<W> {
    fn write(&mut self, dato: &[u8]) -> io::Result<usize> {
        let Some(l) = &mut self.llave else {
            return self.f.write(dato);
        };
        let n = dato.len().min(TROZO);
        l.claro.extend_from_slice(&dato[..n]);
        // Se guarda siempre algo: el último trozo se marca al cerrar.
        while l.claro.len() > TROZO {
            Self::trozo(&mut self.f, l, TROZO, false)?;
        }
        Ok(n)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.f.flush()
    }
}

struct Lectura {
    llave: aead::LessSafeKey,
    n: u64,
    crudo: Vec<u8>,
    claro: Vec<u8>,
    visto: usize,
    fin: bool,
}
/// Lo contrario de `Cifra`. Cualquier cambio o corte es un error, nunca un final.
pub(crate) struct Descifra<R> {
    f: R,
    llave: Option<Lectura>,
}
fn estropeado() -> io::Error {
    io::Error::new(io::ErrorKind::InvalidData, "El cifrado no cuadra.")
}
impl<R: Read> Descifra<R> {
    pub(crate) fn nuevo(mut f: R, clave: Option<&Clave>) -> io::Result<Self> {
        let llave = match clave {
            None => None,
            Some(c) => {
                let mut cabeza = [0; 24];
                f.read_exact(&mut cabeza)?;
                if &cabeza[..8] != MARCA {
                    return Err(estropeado());
                }
                Some(Lectura {
                    llave: c.llave(&cabeza[8..])?,
                    n: 0,
                    crudo: Vec::new(),
                    claro: Vec::new(),
                    visto: 0,
                    fin: false,
                })
            }
        };
        Ok(Self { f, llave })
    }
}
impl<R: Read> Read for Descifra<R> {
    fn read(&mut self, hueco: &mut [u8]) -> io::Result<usize> {
        let Some(l) = &mut self.llave else {
            return self.f.read(hueco);
        };
        while l.visto == l.claro.len() && !l.fin {
            // Un byte de más dice si este trozo es el último.
            let falta = (TROZO + SELLO + 1 - l.crudo.len()) as u64;
            (&mut self.f).take(falta).read_to_end(&mut l.crudo)?;
            let ultimo = l.crudo.len() <= TROZO + SELLO;
            let largo = l.crudo.len().min(TROZO + SELLO);
            let mut t: Vec<u8> = l.crudo.drain(..largo).collect();
            let claro = l
                .llave
                .open_in_place(nonce(l.n, ultimo), aead::Aad::empty(), &mut t)
                .map_err(|_| estropeado())?
                .len();
            t.truncate(claro);
            (l.claro, l.visto, l.fin) = (t, 0, ultimo);
            l.n += 1;
        }
        let n = hueco.len().min(l.claro.len() - l.visto);
        hueco[..n].copy_from_slice(&l.claro[l.visto..l.visto + n]);
        l.visto += n;
        Ok(n)
    }
}

/// Las claves que ha tenido este portal. Las antiguas se guardan para poder recuperar de las copias que se hicieron con ellas.
fn leidas(datos: &Path) -> Res<Map<String, Value>> {
    let mut s = String::new();
    match formato::abrir(&datos.join(ARCHIVO)) {
        Ok(f) => f.take(1 << 20).read_to_string(&mut s)?,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(Map::new()),
        Err(e) => return Err(e.into()),
    };
    match serde_json::from_str(&s) {
        Ok(Value::Object(o)) => Ok(o),
        _ => conflicto("El archivo de claves de las copias está dañado."),
    }
}
pub(crate) fn buscar(datos: &Path, id: &str) -> Res<Option<Clave>> {
    let l = leidas(datos)?;
    let Some(x) = l.get(id) else { return Ok(None) };
    let sal = x["sal"].as_str().and_then(de_hexa);
    let bytes = x["clave"].as_str().and_then(de_hexa);
    let clave = sal
        .zip(bytes)
        .map(|(sal, bytes)| Clave { sal, bytes })
        .filter(|c| c.id() == id);
    match clave {
        Some(c) => Ok(Some(c)),
        None => conflicto("El archivo de claves de las copias está dañado."),
    }
}
pub(crate) fn guardar(datos: &Path, c: &Clave) -> Res<()> {
    let mut l = leidas(datos)?;
    l.insert(c.id(), json!({"sal":hexa(&c.sal),"clave":hexa(&c.bytes)}));
    let nuevo: PathBuf = datos.join(format!(".{ARCHIVO}.{:08x}", rand::random::<u32>()));
    let poner = || -> io::Result<()> {
        let mut f = formato::crear(&nuevo)?;
        f.write_all(Value::Object(l.clone()).to_string().as_bytes())?;
        f.sync_all()?;
        std::fs::rename(&nuevo, datos.join(ARCHIVO))
    };
    poner().inspect_err(|_| {
        let _ = std::fs::remove_file(&nuevo);
    })?;
    Ok(())
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn cifrar(c: &Clave, dato: &[u8]) -> Vec<u8> {
        let mut f = Cifra::nuevo(Vec::new(), Some(c)).unwrap();
        for t in dato.chunks(7001) {
            f.write_all(t).unwrap();
        }
        f.cerrar().unwrap()
    }
    fn leer(c: &Clave, dato: &[u8]) -> io::Result<Vec<u8>> {
        let mut s = Vec::new();
        Descifra::nuevo(dato, Some(c))?.read_to_end(&mut s)?;
        Ok(s)
    }

    #[test]
    fn va_y_vuelve_y_caza_cambios() {
        let c = Clave::derivar("una frase bastante larga", [7; 16]).unwrap();
        let otra = Clave::derivar("otra frase bastante larga", [7; 16]).unwrap();
        for largo in [0, 1, TROZO - 1, TROZO, TROZO + 1, 3 * TROZO, 3 * TROZO + 5] {
            let dato: Vec<u8> = (0..largo).map(|n| (n % 251) as u8).collect();
            let s = cifrar(&c, &dato);
            assert_eq!(leer(&c, &s).unwrap(), dato, "{largo}");
            assert!(leer(&otra, &s).is_err());
            assert!(largo < 16 || !s.windows(16).any(|w| w == &dato[..16]));
            for n in [0, 9, 30, s.len() - 1] {
                let mut mal = s.clone();
                mal[n] ^= 1;
                assert!(leer(&c, &mal).is_err(), "{largo} cambiado en {n}");
            }
            assert!(leer(&c, &s[..s.len() - 1]).is_err());
            let mut mas = s.clone();
            mas.push(0);
            assert!(leer(&c, &mas).is_err());
            // Cortado justo entre dos trozos tampoco es un final.
            if largo > TROZO {
                assert!(leer(&c, &s[..24 + TROZO + SELLO]).is_err());
            }
        }
        assert!(Clave::derivar("corta", [0; 16]).is_err());
        assert_ne!(cifrar(&c, b"igual"), cifrar(&c, b"igual"));
    }

    #[test]
    fn guarda_las_claves() {
        let d = tempfile::tempdir().unwrap();
        let (a, b) = (
            Clave::nueva("la primera frase").unwrap(),
            Clave::nueva("la segunda frase").unwrap(),
        );
        assert!(buscar(d.path(), &a.id()).unwrap().is_none());
        guardar(d.path(), &a).unwrap();
        guardar(d.path(), &b).unwrap();
        for c in [&a, &b] {
            let x = buscar(d.path(), &c.id()).unwrap().unwrap();
            assert_eq!(x.bytes, c.bytes);
        }
        use std::os::unix::fs::PermissionsExt;
        let m = std::fs::metadata(d.path().join(ARCHIVO)).unwrap();
        assert_eq!(m.permissions().mode() & 0o777, 0o600);
    }
}
