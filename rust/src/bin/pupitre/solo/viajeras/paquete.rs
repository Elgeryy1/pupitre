//! El archivo de una plantilla: un tar corriente con `pupitre.json` primero. Lo que llega es hostil:
//! lista cerrada de partes, tamaños mirados antes de escribir y resúmenes comprobados.
use super::disco::{self, Entrada, Res};
use crate::solo::{claves, equipo};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    fs::File,
    io::{self, Read, Write},
    os::unix::fs::FileExt,
};

pub(super) const EXTENSION: &str = ".pupitre-plantilla";
const FORMATO: &str = "pupitre-plantilla";
const VERSION: u64 = 1;
pub(super) const INDICE: &str = "pupitre.json";
pub(super) const DISCO: &str = "disco.qcow2";
pub(super) const PORTADA: &str = "portada.jpg";
pub(super) const VARIABLES: &str = "variables.fd";
pub(super) const PRACTICAS: &str = "practicas.json";
const MAX_INDICE: u64 = 64 << 10;
/// El índice tiene tres niveles; las prácticas, seis.
const HONDO: usize = 16;
pub(super) const MAX_PRACTICAS: usize = 50;
pub(super) const RAMS: [i64; 7] = [1024, 1536, 2048, 3072, 4096, 6144, 8192];

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub(super) struct Parte {
    pub nombre: String,
    pub bytes: u64,
    pub sha256: String,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub(super) struct Equipo {
    pub so: String,
    pub firmware: String,
    pub tpm: i64,
    pub disco_bus: String,
    pub tarjeta_red: String,
    pub video: String,
}

#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub(super) struct Indice {
    pub formato: String,
    pub version: u64,
    pub nombre: String,
    pub detalle: String,
    pub sistema: String,
    pub equipo: Equipo,
    /// Los visores de un Windows ya preparado, o nada.
    pub visores: Value,
    pub ram: i64,
    pub cpu: i64,
    pub uefi: bool,
    /// Bytes del disco por dentro.
    pub tam: u64,
    pub partes: Vec<Parte>,
}

impl Indice {
    pub fn nuevo(nombre: String, detalle: String, equipo: Equipo) -> Self {
        Self {
            formato: FORMATO.into(),
            version: VERSION,
            nombre,
            detalle,
            sistema: equipo.so.clone(),
            uefi: equipo.firmware != "bios",
            equipo,
            visores: Value::Null,
            ram: 2048,
            cpu: 2,
            tam: 0,
            partes: vec![],
        }
    }
}

/// Lo más que puede ocupar cada parte. Lo que no está aquí no se admite.
fn tope(nombre: &str, max_disco: u64) -> Option<u64> {
    Some(match nombre {
        DISCO => max_disco
            .saturating_add(max_disco / 8)
            .saturating_add(64 << 20),
        PORTADA => 5 << 20,
        VARIABLES => 16 << 20,
        PRACTICAS => 4 << 20,
        _ => return None,
    })
}

/// Si hay demasiadas llaves unas dentro de otras. Se mira antes de dárselo a quien lee el JSON.
pub(super) fn hondo(d: &[u8]) -> bool {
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
                if n > HONDO {
                    return true;
                }
            }
            b'}' | b']' => n = n.saturating_sub(1),
            _ => {}
        }
    }
    false
}

const NO_ES: &str = "El archivo no es una plantilla de Pupitre.";
const TOCADO: &str = "El archivo no es como lo que dice llevar: se ha cortado o lo han cambiado. Vuelve a descargarlo.";

fn elegido(v: &str, de: &[&str]) -> bool {
    de.contains(&v)
}

/// Los mismos límites que si se escribiera a mano.
fn validar(x: &mut Indice) -> Res<()> {
    let d = json!({"nombre":x.nombre,"detalle":x.detalle});
    x.nombre = claves::texto(&d, "nombre", "el nombre de la plantilla", 40)?;
    x.detalle = claves::opcional(&d, "detalle", "la descripción", 140)?;
    let e = &x.equipo;
    let bien = elegido(&e.so, &["", "linux", "win10", "win11", "winserver"])
        && x.sistema == e.so
        && elegido(&e.firmware, &["bios", "uefi", "segura"])
        && x.uefi == (e.firmware != "bios")
        && matches!(e.tpm, 0 | 1)
        && elegido(&e.disco_bus, &["virtio", "sata"])
        && elegido(&e.tarjeta_red, &["virtio", "e1000e"])
        && elegido(&e.video, &["virtio", "vga", "qxl"])
        && RAMS.contains(&x.ram)
        && (1..=4).contains(&x.cpu)
        && (x.visores.is_null() || e.so.starts_with("win") && equipo::visores(&x.visores).is_ok());
    if !bien {
        return Err("El archivo describe un equipo que no se admite.".into());
    }
    Ok(())
}

pub(super) fn leer(f: &File, desde: u64, largo: u64) -> Res<Vec<u8>> {
    let mut b = vec![0; usize::try_from(largo).map_err(|_| TOCADO)?];
    f.read_exact_at(&mut b, desde).map_err(|_| TOCADO)?;
    Ok(b)
}

/// El índice ya comprobado y dónde está cada parte. No escribe nada.
pub(super) fn abrir(f: &File, max_disco: u64) -> Res<(Indice, Vec<(Parte, Entrada)>)> {
    // Lo que ni siquiera empieza como un tar no es un archivo cortado: es otra cosa.
    if !leer(f, 257, 5).is_ok_and(|m| m == b"ustar") {
        return Err(NO_ES.into());
    }
    let mut entradas = disco::tar(f).map_err(|e| {
        if e.contains("cortado") {
            "El archivo está cortado. Vuelve a descargarlo.".to_owned()
        } else {
            "El archivo no es una plantilla de Pupitre o lo han cambiado: lleva rutas, enlaces, partes repetidas o está dañado.".to_owned()
        }
    })?;
    if entradas.first().is_none_or(|e| e.nombre != INDICE) {
        return Err(NO_ES.into());
    }
    let primera = entradas.remove(0);
    if primera.largo > MAX_INDICE {
        return Err("La descripción de la plantilla es demasiado grande.".into());
    }
    let dato = leer(f, primera.desde, primera.largo)?;
    if hondo(&dato) {
        return Err(NO_ES.into());
    }
    let v: Value = serde_json::from_slice(&dato).map_err(|_| NO_ES)?;
    if v["formato"] != FORMATO {
        return Err(NO_ES.into());
    }
    // Antes que nada más: una versión nueva puede traer campos y partes que aquí no se entienden.
    if let Some(n) = v["version"].as_u64().filter(|n| *n > VERSION) {
        return Err(format!(
            "Este archivo usa la versión {n} del formato y este Pupitre entiende la {VERSION}. Actualiza Pupitre para subirlo."
        ));
    }
    let mut x: Indice = serde_json::from_value(v).map_err(|_| NO_ES)?;
    if x.version != VERSION {
        return Err(NO_ES.into());
    }
    validar(&mut x)?;
    if x.partes.len() != entradas.len() || !x.partes.iter().any(|p| p.nombre == DISCO) {
        return Err(TOCADO.into());
    }
    let mut res = vec![];
    for p in &x.partes {
        let max = tope(&p.nombre, max_disco).ok_or("El archivo lleva partes que no se esperan.")?;
        // Sin nombres repetidos: el tar ya no los admite y aquí cada uno se gasta.
        let i = entradas
            .iter()
            .position(|e| e.nombre == p.nombre)
            .ok_or(TOCADO)?;
        let e = entradas.swap_remove(i);
        if e.largo != p.bytes || p.sha256.len() != 64 {
            return Err(TOCADO.into());
        }
        if p.bytes > max {
            return Err(format!("La parte «{}» es demasiado grande.", p.nombre));
        }
        res.push((p.clone(), e));
    }
    Ok((x, res))
}

pub(super) fn hexa(h: Sha256) -> String {
    h.finalize().iter().map(|b| format!("{b:02x}")).collect()
}

/// Copia resumiendo. `sigue` recibe lo hecho y dice si no se ha cancelado.
pub(super) fn resumir(
    de: &mut dyn Read,
    en: &mut dyn Write,
    sigue: &mut dyn FnMut(u64) -> bool,
) -> io::Result<(u64, String)> {
    let (mut b, mut n, mut h) = (vec![0; 1 << 20], 0, Sha256::new());
    loop {
        let x = de.read(&mut b)?;
        if x == 0 {
            return Ok((n, hexa(h)));
        }
        h.update(&b[..x]);
        en.write_all(&b[..x])?;
        n += x as u64;
        if !sigue(n) {
            return Err(io::Error::other("Cancelado."));
        }
    }
}

/// Cabecera «ustar». Lo que no cabe en octal va en binario, como hace `tar`.
pub(super) fn cabecera(nombre: &str, largo: u64) -> Vec<u8> {
    let mut c = vec![0; 512];
    let mut pon = |i: usize, b: &[u8]| c[i..i + b.len()].copy_from_slice(b);
    pon(0, nombre.as_bytes());
    pon(100, b"0000600\0");
    pon(108, b"0000000\0");
    pon(116, b"0000000\0");
    if largo < 1 << 33 {
        pon(124, format!("{largo:011o}\0").as_bytes());
    } else {
        pon(124, &[0x80]);
        pon(128, &largo.to_be_bytes());
    }
    pon(136, b"00000000000\0");
    pon(148, b"        ");
    pon(156, b"0");
    pon(257, b"ustar\x0000");
    let suma: u64 = c.iter().map(|&x| u64::from(x)).sum();
    c[148..156].copy_from_slice(format!("{suma:06o}\0 ").as_bytes());
    c
}

/// Un trozo del archivo que se descarga. No se junta en el disco: se va componiendo al mandarlo.
pub(super) enum Tramo {
    Fijo(Vec<u8>),
    De(File, u64),
}
impl Tramo {
    pub fn largo(&self) -> u64 {
        match self {
            Self::Fijo(b) => b.len() as u64,
            Self::De(_, n) => *n,
        }
    }
}

/// El tar entero: el índice y, detrás, cada parte en el orden que dice.
pub(super) fn componer(indice: &[u8], partes: Vec<(&Parte, File)>) -> Vec<Tramo> {
    let relleno = |n: u64| vec![0; ((512 - n % 512) % 512) as usize];
    let n = indice.len() as u64;
    let mut l = vec![
        Tramo::Fijo(cabecera(INDICE, n)),
        Tramo::Fijo(indice.to_vec()),
        Tramo::Fijo(relleno(n)),
    ];
    for (p, f) in partes {
        l.push(Tramo::Fijo(cabecera(&p.nombre, p.bytes)));
        l.push(Tramo::De(f, p.bytes));
        l.push(Tramo::Fijo(relleno(p.bytes)));
    }
    l.push(Tramo::Fijo(vec![0; 1024]));
    l
}

/// Desde el byte `desde`, `cuantos` bytes.
pub(super) fn mandar(
    l: &[Tramo],
    mut desde: u64,
    mut cuantos: u64,
    en: &mut dyn Write,
) -> io::Result<()> {
    let mut b = vec![0; 1 << 16];
    for t in l {
        let n = t.largo();
        if desde >= n {
            desde -= n;
            continue;
        }
        let mut va = (n - desde).min(cuantos);
        cuantos -= va;
        match t {
            Tramo::Fijo(d) => en.write_all(&d[desde as usize..(desde + va) as usize])?,
            Tramo::De(f, _) => {
                let mut i = desde;
                while va > 0 {
                    let x = (b.len() as u64).min(va) as usize;
                    f.read_exact_at(&mut b[..x], i)?;
                    en.write_all(&b[..x])?;
                    (i, va) = (i + x as u64, va - x as u64);
                }
            }
        }
        desde = 0;
        if cuantos == 0 {
            break;
        }
    }
    Ok(())
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn json_muy_metido() {
        assert!(!hondo(br#"{"a":"[[[[[[[[[[[[[[[[[[[[\"[[","b":[{}]}"#));
        assert!(hondo(&b"[".repeat(HONDO + 1)));
    }

    #[test]
    fn cabecera_de_mas_de_ocho_gigas() {
        let mut f = tempfile::tempfile().unwrap();
        let n = 9u64 << 30;
        f.write_all(&cabecera("disco.qcow2", n)).unwrap();
        f.set_len(512 + n + 1024).unwrap();
        let l = disco::tar(&f).unwrap();
        assert_eq!((l[0].nombre.as_str(), l[0].largo), ("disco.qcow2", n));
    }

    #[test]
    fn se_manda_por_trozos() {
        let p = Parte {
            nombre: DISCO.into(),
            bytes: 700,
            sha256: String::new(),
        };
        let mut f = tempfile::tempfile().unwrap();
        f.write_all(&[7; 700]).unwrap();
        let l = componer(b"{}", vec![(&p, f)]);
        let total: u64 = l.iter().map(Tramo::largo).sum();
        assert_eq!(total % 512, 0);
        let mut entero = vec![];
        mandar(&l, 0, total, &mut entero).unwrap();
        for desde in [0, 1, 511, 513, 1025, 1536, total - 1] {
            let mut x = vec![];
            mandar(&l, desde, total - desde, &mut x).unwrap();
            assert_eq!(x, entero[desde as usize..], "{desde}");
        }
    }
}
