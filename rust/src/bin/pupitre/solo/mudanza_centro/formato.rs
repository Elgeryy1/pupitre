//! La carpeta de una mudanza: `mudanza.json` y sus discos. Todo lo que hay en ella es hostil.
//! El formato está en `docs/mudanza.md`.
use super::*;
use rustix::fs::{Mode, OFlags};
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::fs::File;
use std::io::Read;
use std::os::unix::fs::FileExt;
use std::path::{Path, PathBuf};

pub(super) const MANIFIESTO: &str = "mudanza.json";
const MAX_JSON: u64 = 16 << 20;
const MAX_HONDO: usize = 16;
pub(super) const CABEZA: usize = 1 << 16;
const AJENO: &str =
    "Su disco apunta a otro archivo. Hay que exportarlo entero, en un solo archivo.";
const ROTO: &str = "Su disco está cortado o dañado.";
/// Cada lista y cuántas cosas admite, en el orden en que se traen.
pub(super) const LISTAS: [(&str, &str, usize); 6] = [
    ("categorias", "categoria", 100),
    ("grupos", "grupo", 2000),
    ("personas", "persona", 20000),
    ("plantillas", "plantilla", 1000),
    ("redes", "red", 1000),
    ("despliegues", "despliegue", 1000),
];

/// La carpeta la elige quien administra el servidor, no la web.
pub(super) fn carpeta(datos: &Path) -> PathBuf {
    match std::env::var_os("VDI_MUDANZA") {
        Some(x) if Path::new(&x).is_absolute() => x.into(),
        _ => datos.join("mudanza"),
    }
}

pub(super) struct Cosa {
    pub tipo: &'static str,
    /// Su número en el portal de donde viene. Vacío si no trae uno válido.
    pub de: String,
    pub x: Value,
    pub repetida: bool,
}
pub(super) struct Manifiesto {
    /// Nombre del portal de origen: distingue los números de dos mudanzas distintas.
    pub origen: String,
    pub cosas: Vec<Cosa>,
    pub huella: String,
}

pub(super) fn numero(v: &Value) -> String {
    let s = match v {
        Value::String(s) => s.clone(),
        Value::Number(n) if n.is_u64() => n.to_string(),
        _ => String::new(),
    };
    if s.is_empty() || s.chars().count() > 64 || s.chars().any(char::is_control) {
        return String::new();
    }
    s
}

pub(super) fn resumen(d: &[u8]) -> String {
    base16ct::lower::encode_string(&Sha256::digest(d))
}

/// Demasiadas llaves unas dentro de otras. Se mira antes de dárselo a quien lee el JSON.
fn hondo(d: &[u8]) -> bool {
    let (mut n, mut texto, mut escapa) = (0usize, false, false);
    for &b in d {
        if texto {
            match b {
                _ if escapa => escapa = false,
                b'\\' => escapa = true,
                b'"' => texto = false,
                _ => {}
            }
            continue;
        }
        match b {
            b'"' => texto = true,
            b'{' | b'[' => {
                n += 1;
                if n > MAX_HONDO {
                    return true;
                }
            }
            b'}' | b']' => n = n.saturating_sub(1),
            _ => {}
        }
    }
    false
}

/// Un archivo de la carpeta, sin seguir enlaces ni salir de ella.
pub(super) fn abrir(carpeta: &Path, nombre: &str) -> Result<File, String> {
    let simple = !nombre.is_empty()
        && nombre.len() <= 128
        && !nombre.starts_with('.')
        && nombre
            .chars()
            .all(|c| c.is_alphanumeric() || "._- ".contains(c));
    if !simple {
        return Err("El nombre del archivo no puede llevar rutas ni signos raros.".into());
    }
    let banderas = OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC;
    let dir = File::open(carpeta).map_err(|_| "No existe la carpeta de la mudanza.")?;
    let f = rustix::fs::openat(&dir, nombre, banderas, Mode::empty())
        .map(File::from)
        .map_err(|_| format!("Falta «{nombre}» en la carpeta, o es un enlace."))?;
    if !f.metadata().is_ok_and(|m| m.is_file()) {
        return Err(format!("«{nombre}» no es un archivo."));
    }
    Ok(f)
}

pub(super) fn leer(carpeta: &Path) -> Result<Manifiesto, String> {
    let mut d = vec![];
    abrir(carpeta, MANIFIESTO)?
        .take(MAX_JSON + 1)
        .read_to_end(&mut d)
        .map_err(|_| "No se ha podido leer «mudanza.json».")?;
    if d.len() as u64 > MAX_JSON {
        return Err("«mudanza.json» es demasiado grande.".into());
    }
    if hondo(&d) {
        return Err("«mudanza.json» tiene demasiados niveles.".into());
    }
    let mut x: Value = serde_json::from_slice(&d)
        .map_err(|_| "«mudanza.json» no se entiende: está mal escrito.")?;
    if x["version"] != 1 {
        return Err("Esta versión de Pupitre solo entiende la versión 1 de «mudanza.json».".into());
    }
    let origen = claves::texto(&x, "origen", "el origen de «mudanza.json»", 60)?;
    let mut cosas = vec![];
    for (lista, tipo, max) in LISTAS {
        let l = match x[lista].take() {
            Value::Null => vec![],
            Value::Array(l) if l.len() <= max => l,
            _ => return Err(format!("Revisa «{lista}»: es una lista de hasta {max}.")),
        };
        let mut vistos = HashSet::new();
        for x in l {
            let de = numero(&x["id"]);
            let repetida = !de.is_empty() && !vistos.insert(de.clone());
            cosas.push(Cosa {
                tipo,
                de,
                x,
                repetida,
            });
        }
    }
    Ok(Manifiesto {
        origen,
        cosas,
        huella: resumen(&d),
    })
}

fn be32(b: &[u8], i: usize) -> Result<u32, String> {
    Ok(u32::from_be_bytes(campo(b, i)?))
}
fn be64(b: &[u8], i: usize) -> Result<u64, String> {
    Ok(u64::from_be_bytes(campo(b, i)?))
}
fn campo<const N: usize>(b: &[u8], i: usize) -> Result<[u8; N], String> {
    b.get(i..i + N)
        .and_then(|x| x.try_into().ok())
        .ok_or_else(|| ROTO.into())
}

/// El tamaño virtual, después de comprobar que no depende de nada de fuera.
pub(super) fn qcow2(c: &[u8]) -> Result<u64, String> {
    if !c.starts_with(b"QFI\xfb") {
        return Err("Su disco no es un qcow2.".into());
    }
    let version = be32(c, 4)?;
    let racimo = be32(c, 20)?;
    if !matches!(version, 2 | 3) || !(9..=21).contains(&racimo) {
        return Err(ROTO.into());
    }
    if be64(c, 8)? != 0 {
        return Err(AJENO.into());
    }
    if be32(c, 32)? != 0 {
        return Err("Su disco está cifrado y no se admite.".into());
    }
    let mut i = 72;
    if version == 3 {
        let pide = be64(c, 72)?;
        if pide & 4 != 0 {
            return Err(AJENO.into());
        }
        // Sucio, compresión y entradas extendidas se entienden. Lo corrupto y lo desconocido, no.
        if pide & !(1 | 8 | 16) != 0 {
            return Err(ROTO.into());
        }
        i = be32(c, 100)? as usize;
        if i < 104 {
            return Err(ROTO.into());
        }
    }
    let tope = (1usize << racimo).min(c.len());
    loop {
        if i + 8 > tope {
            return Err(ROTO.into());
        }
        let (tipo, largo) = (be32(c, i)?, be32(c, i + 4)? as usize);
        match tipo {
            0 => break,
            // El nombre de un archivo de datos aparte.
            0x4441_5441 => return Err(AJENO.into()),
            _ if largo > tope => return Err(ROTO.into()),
            _ => i += 8 + largo.div_ceil(8) * 8,
        }
    }
    be64(c, 24)
}

pub(super) struct Disco {
    pub archivo: String,
    pub bytes: u64,
    pub sha256: String,
    /// Lo que mide por dentro.
    pub virtual_: u64,
}

/// Que esté, mida lo que dice y no apunte a nada. El resumen se comprueba al copiarlo.
pub(super) fn disco(carpeta: &Path, x: &Value) -> Result<Disco, String> {
    let archivo = x["archivo"].as_str().ok_or("No dice cuál es su disco.")?;
    let bytes = x["bytes"].as_u64().filter(|n| *n > 0);
    let bytes = bytes.ok_or("No dice lo que ocupa su disco.")?;
    let sha256 = x["sha256"]
        .as_str()
        .unwrap_or_default()
        .to_ascii_lowercase();
    if sha256.len() != 64 || !sha256.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err("No trae el SHA-256 de su disco.".into());
    }
    let f = abrir(carpeta, archivo)?;
    let mide = f.metadata().map_err(|_| ROTO)?.len();
    if mide != bytes {
        return Err(format!(
            "Su disco ocupa {mide} bytes y debería ocupar {bytes}."
        ));
    }
    let mut c = vec![0; CABEZA.min(usize::try_from(mide).unwrap_or(CABEZA))];
    f.read_exact_at(&mut c, 0).map_err(|_| ROTO)?;
    Ok(Disco {
        archivo: archivo.into(),
        bytes,
        sha256,
        virtual_: qcow2(&c)?,
    })
}
