//! Qué es un archivo que llega de fuera y si se puede convertir sin peligro. Todo lo que hay dentro es hostil.
//! El formato lo decide el contenido, con una lista cerrada, y nada que apunte a otro archivo pasa de aquí.
use std::{
    collections::HashSet,
    fs::File,
    io::{self, Read},
    os::unix::fs::FileExt,
};
use xmltree::{Element, XMLNode};

pub(in crate::solo) const MAX_DISCOS: usize = 32;
const MAX_OVF: u64 = 1 << 20;
const CABEZA: usize = 1 << 16;

pub(in crate::solo) type Res<T> = Result<T, String>;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(in crate::solo) enum Formato {
    Qcow2,
    Vdi,
    Vmdk,
    Vhd,
    Vhdx,
    Raw,
}
impl Formato {
    /// Como lo llama `qemu-img`. Siempre se le dice: nunca adivina.
    pub fn qemu(self) -> &'static str {
        match self {
            Self::Qcow2 => "qcow2",
            Self::Vdi => "vdi",
            Self::Vmdk => "vmdk",
            Self::Vhd => "vpc",
            Self::Vhdx => "vhdx",
            Self::Raw => "raw",
        }
    }
    pub fn nombre(self) -> &'static str {
        match self {
            Self::Qcow2 => "QCOW2",
            Self::Vdi => "VDI (VirtualBox)",
            Self::Vmdk => "VMDK",
            Self::Vhd => "VHD",
            Self::Vhdx => "VHDX",
            Self::Raw => "imagen sin formato",
        }
    }
}

pub(in crate::solo) enum Que {
    /// Con el tamaño que dice que tiene por dentro, si lo lleva a la vista.
    Disco(Formato, Option<u64>),
    Ova,
}

const AJENO: &str = "Apunta a otro archivo, así que no se admite. Exporta la máquina como un solo disco completo, sin instantáneas.";
const ROTO: &str = "El disco está cortado o dañado.";

fn leer(f: &File, desde: u64, largo: usize) -> Res<Vec<u8>> {
    let mut b = vec![0; largo];
    let mut n = 0;
    while n < largo {
        match f.read_at(&mut b[n..], desde + n as u64) {
            Ok(0) => break,
            Ok(x) => n += x,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(_) => return Err(ROTO.into()),
        }
    }
    b.truncate(n);
    Ok(b)
}
fn be32(b: &[u8], i: usize) -> Res<u32> {
    Ok(u32::from_be_bytes(campo(b, i)?))
}
fn be64(b: &[u8], i: usize) -> Res<u64> {
    Ok(u64::from_be_bytes(campo(b, i)?))
}
fn le32(b: &[u8], i: usize) -> Res<u32> {
    Ok(u32::from_le_bytes(campo(b, i)?))
}
fn le64(b: &[u8], i: usize) -> Res<u64> {
    Ok(u64::from_le_bytes(campo(b, i)?))
}
fn campo<const N: usize>(b: &[u8], i: usize) -> Res<[u8; N]> {
    b.get(i..i + N)
        .and_then(|x| x.try_into().ok())
        .ok_or_else(|| ROTO.into())
}
fn contiene(b: &[u8], x: &[u8]) -> bool {
    b.windows(x.len()).any(|v| v == x)
}

pub(in crate::solo) fn reconocer(f: &File) -> Res<Que> {
    let largo = f.metadata().map_err(|_| ROTO)?.len();
    if largo < 512 {
        return Err("El archivo es demasiado pequeño para ser un disco.".into());
    }
    let c = leer(f, 0, CABEZA)?;
    let fin = leer(f, largo - 512, 512)?;
    let disco = |x, v| Ok(Que::Disco(x, v));
    if c.get(257..262) == Some(b"ustar") {
        return Ok(Que::Ova);
    }
    if c.starts_with(b"QFI\xfb") {
        return disco(Formato::Qcow2, Some(qcow2(&c)?));
    }
    if c.starts_with(b"KDMV") {
        return disco(Formato::Vmdk, Some(vmdk(f, largo, &c)?));
    }
    if c.starts_with(b"COWD") || c.starts_with(b"# Disk Desc") {
        return Err("Es un VMDK repartido en varios archivos o de un formato antiguo. Expórtalo como OVA o como un solo archivo VMDK.".into());
    }
    if c.get(64..68) == Some(&0xbeda_107f_u32.to_le_bytes()) {
        return disco(Formato::Vdi, Some(vdi(&c)?));
    }
    if c.starts_with(b"vhdxfile") {
        return disco(Formato::Vhdx, None);
    }
    // El VHD fijo empieza como un disco sin formato: lo que lo delata está al final.
    let pie = fin
        .starts_with(b"conectix")
        .then_some(&fin)
        .or_else(|| c.starts_with(b"conectix").then_some(&c));
    if let Some(p) = pie {
        if c.starts_with(b"conectix") {
            vhd(&c)?;
        }
        return disco(Formato::Vhd, Some(vhd(p)?));
    }
    let comprimidos: [&[u8]; 5] = [
        b"\x1f\x8b",
        b"PK\x03\x04",
        b"7z\xbc\xaf",
        b"BZh",
        b"\xfd7zXZ",
    ];
    if comprimidos.iter().any(|x| c.starts_with(x)) {
        return Err("El archivo está comprimido. Descomprímelo y sube el disco.".into());
    }
    if c.starts_with(b"QED\0") || c.starts_with(b"LUKS\xba\xbe") || c.starts_with(b"WithoutFree") {
        return Err("Ese formato de disco no se admite.".into());
    }
    if c.get(32769..32774) == Some(b"CD001") {
        return Err("Es la imagen de un CD o DVD, no un disco. Súbela en «Medios».".into());
    }
    if c.get(510..512) == Some(&[0x55, 0xaa]) || c.get(512..520) == Some(b"EFI PART") {
        return disco(Formato::Raw, Some(largo));
    }
    Err("No reconozco este archivo como un disco. Se admiten VDI, VMDK, VHD, VHDX, QCOW2, RAW y OVA.".into())
}

/// El tamaño virtual, después de comprobar que no depende de nada de fuera.
fn qcow2(c: &[u8]) -> Res<u64> {
    let version = be32(c, 4)?;
    let racimo = be32(c, 20)?;
    if !matches!(version, 2 | 3) || !(9..=21).contains(&racimo) {
        return Err(ROTO.into());
    }
    if be64(c, 8)? != 0 {
        return Err(AJENO.into());
    }
    if be32(c, 32)? != 0 {
        return Err("El disco está cifrado y no se admite.".into());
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

fn vmdk(f: &File, largo: u64, c: &[u8]) -> Res<u64> {
    let capacidad = vmdk_cabecera(f, largo, c)?;
    // En los comprimidos por trozos, la cabecera que manda está al final.
    if le64(c, 56)? == u64::MAX {
        let pie = leer(f, largo.checked_sub(1024).ok_or(ROTO)?, 512)?;
        if !pie.starts_with(b"KDMV") || vmdk_cabecera(f, largo, &pie)? != capacidad {
            return Err(ROTO.into());
        }
    }
    Ok(capacidad)
}

fn vmdk_cabecera(f: &File, largo: u64, c: &[u8]) -> Res<u64> {
    let capacidad = le64(c, 12)?;
    let sitio = le64(c, 28)?;
    // Sin capacidad, `qemu-img` leería el descriptor y abriría los archivos que nombre.
    if capacidad == 0 {
        return Err(AJENO.into());
    }
    let desde = sitio.saturating_mul(512).max(512);
    if desde > largo {
        return Err(ROTO.into());
    }
    // `qemu-img` busca siempre en el 512 de qué disco depende; otros programas, donde dice la cabecera. Se miran los dos.
    for desde in [512, desde] {
        let texto = leer(f, desde, CABEZA)?.to_ascii_lowercase();
        let padre = contiene(&texto, b"parentfilenamehint")
            || texto
                .windows(10)
                .enumerate()
                .any(|(i, v)| v == b"parentcid=" && texto.get(i + 10..i + 18) != Some(b"ffffffff"));
        if padre {
            return Err(AJENO.into());
        }
    }
    capacidad.checked_mul(512).ok_or_else(|| ROTO.into())
}

fn vdi(c: &[u8]) -> Res<u64> {
    if le32(c, 68)? != 0x0001_0001 {
        return Err("Ese VDI es de una versión que no se admite.".into());
    }
    if !matches!(le32(c, 76)?, 1 | 2) {
        return Err("Es una instantánea de VirtualBox, no un disco completo. Clona la máquina con «Clonación completa» y sube ese disco.".into());
    }
    le64(c, 368)
}

fn vhd(p: &[u8]) -> Res<u64> {
    match be32(p, 60)? {
        2 | 3 => be64(p, 48),
        4 => Err(AJENO.into()),
        _ => Err(ROTO.into()),
    }
}

/// Un archivo dentro de un OVA.
#[derive(Debug)]
pub(in crate::solo) struct Entrada {
    pub nombre: String,
    pub desde: u64,
    pub largo: u64,
}

fn numero(b: &[u8]) -> Res<u64> {
    // Los que no caben en octal van en binario, con el primer bit puesto.
    if b.first().is_some_and(|x| x & 0x80 != 0) {
        if b.len() <= 8 || b[0] != 0x80 || b[1..b.len() - 8].iter().any(|&x| x != 0) {
            return Err(ROTO.into());
        }
        return be64(b, b.len() - 8);
    }
    let t: Vec<u8> = b.iter().copied().filter(|&x| x != 0 && x != b' ').collect();
    let t = std::str::from_utf8(&t).map_err(|_| ROTO)?;
    u64::from_str_radix(if t.is_empty() { "0" } else { t }, 8).map_err(|_| ROTO.into())
}

/// Qué hay dentro. Solo archivos corrientes, sin carpetas, enlaces, nombres repetidos ni extensiones que cambien lo que dicen.
pub(in crate::solo) fn tar(f: &File) -> Res<Vec<Entrada>> {
    let total = f.metadata().map_err(|_| ROTO)?.len();
    let (mut res, mut vistos, mut i) = (vec![], HashSet::new(), 0u64);
    loop {
        let c = leer(f, i, 512)?;
        if c.len() < 512 {
            return Err("El OVA está cortado.".into());
        }
        if c.iter().all(|&x| x == 0) {
            break;
        }
        let suma: u64 = c
            .iter()
            .enumerate()
            .map(|(n, &x)| u64::from(if (148..156).contains(&n) { b' ' } else { x }))
            .sum();
        if suma != numero(&c[148..156])? {
            return Err("El OVA está dañado.".into());
        }
        if !matches!(c[156], b'0' | 0) {
            return Err(
                "El OVA lleva enlaces, carpetas u otras cosas que no son archivos. No se admite."
                    .into(),
            );
        }
        let trozo = |r: std::ops::Range<usize>| {
            let b = &c[r];
            let fin = b.iter().position(|&x| x == 0).unwrap_or(b.len());
            std::str::from_utf8(&b[..fin]).map_err(|_| "El OVA lleva nombres raros.".to_owned())
        };
        let mut nombre = trozo(0..100)?.to_owned();
        if &c[257..263] == b"ustar\0" && !trozo(345..500)?.is_empty() {
            nombre = format!("{}/{nombre}", trozo(345..500)?);
        }
        let mala = nombre.is_empty()
            || matches!(nombre.as_str(), "." | "..")
            || nombre
                .chars()
                .any(|x| x == '/' || x == '\\' || x.is_control());
        if mala {
            return Err("El OVA lleva rutas que no se admiten.".into());
        }
        if !vistos.insert(nombre.to_lowercase()) || res.len() >= MAX_DISCOS {
            return Err("El OVA lleva archivos repetidos o demasiados archivos.".into());
        }
        let largo = numero(&c[124..136])?;
        let desde = i + 512;
        if desde.checked_add(largo).is_none_or(|fin| fin > total) {
            return Err("El OVA está cortado.".into());
        }
        i = desde + largo.div_ceil(512) * 512;
        res.push(Entrada {
            nombre,
            desde,
            largo,
        });
    }
    Ok(res)
}

/// Lo que se entiende de la descripción de una máquina exportada. Lo que no se entienda, se queda sin poner.
#[derive(Default, Debug, PartialEq)]
pub(in crate::solo) struct Maquina {
    pub disco: String,
    pub ram: Option<i64>,
    pub cpu: Option<i64>,
    pub uefi: Option<bool>,
    pub windows: Option<bool>,
}

fn todos<'a>(e: &'a Element, nombre: &str, en: &mut Vec<&'a Element>) {
    for h in e.children.iter().filter_map(XMLNode::as_element) {
        if h.name == nombre {
            en.push(h);
        }
        todos(h, nombre, en);
    }
}
fn buscar<'a>(e: &'a Element, nombre: &str) -> Vec<&'a Element> {
    let mut l = vec![];
    todos(e, nombre, &mut l);
    l
}
fn texto(e: &Element, nombre: &str) -> String {
    e.get_child(nombre)
        .and_then(Element::get_text)
        .map(|t| t.trim().to_owned())
        .unwrap_or_default()
}

/// Memoria en MiB a partir de la cantidad y su unidad («byte * 2^20», «MegaBytes», «GB»…).
fn mib(cantidad: &str, unidad: &str) -> Option<i64> {
    let n: i64 = cantidad.parse().ok().filter(|n| *n > 0)?;
    let u = unidad.to_ascii_lowercase().replace(' ', "");
    let potencia = match u.as_str() {
        "byte*2^20" | "megabytes" | "mb" | "mib" => 20,
        "byte*2^30" | "gigabytes" | "gb" | "gib" => 30,
        "byte*2^10" | "kilobytes" | "kb" | "kib" => 10,
        _ => return None,
    };
    n.checked_mul(1 << potencia).map(|b| b >> 20)
}

/// Un OVF de verdad no llega a la docena.
const MAX_HONDO: usize = 64;
/// Si hay demasiadas etiquetas unas dentro de otras. Quien lee el XML se llama a sí mismo por cada una,
/// y al acabarse la pila se cae el portal entero: hay que mirarlo antes.
fn hondo(t: &str) -> bool {
    let (mut resto, mut n) = (t, 0usize);
    while let Some(i) = resto.find('<') {
        resto = &resto[i..];
        let fin = [("<!--", "-->"), ("<![CDATA[", "]]>"), ("<?", "?>")]
            .iter()
            .find(|x| resto.starts_with(x.0));
        if let Some((abre, cierra)) = fin {
            let Some(j) = resto[abre.len()..].find(cierra) else {
                return false; // sin cerrar: el lector lo rechaza ahí mismo
            };
            resto = &resto[abre.len() + j + cierra.len()..];
            continue;
        }
        let mut comilla = None;
        let Some(j) = resto.find(|c| match comilla {
            Some(x) => {
                if c == x {
                    comilla = None;
                }
                false
            }
            None if matches!(c, '"' | '\'') => {
                comilla = Some(c);
                false
            }
            None => c == '>',
        }) else {
            return false;
        };
        let etiqueta = &resto[..j];
        if etiqueta.starts_with("</") {
            n = n.saturating_sub(1);
        } else if !etiqueta.ends_with('/') {
            n += 1;
            if n > MAX_HONDO {
                return true;
            }
        }
        resto = &resto[j + 1..];
    }
    false
}

pub(in crate::solo) fn ovf(dato: &[u8]) -> Res<Maquina> {
    let mal = || "No se entiende la descripción de la máquina (OVF).".to_owned();
    let t = std::str::from_utf8(dato).map_err(|_| mal())?;
    // Sin entidades no hay archivos de fuera ni textos que se multipliquen.
    let bajo = t.to_ascii_lowercase();
    if bajo.contains("<!doctype") || bajo.contains("<!entity") {
        return Err("La descripción de la máquina define entidades. No se admite.".into());
    }
    if hondo(t) {
        return Err(mal());
    }
    let x = Element::parse(t.trim_start_matches('\u{feff}').as_bytes()).map_err(|_| mal())?;
    if x.name != "Envelope" || buscar(&x, "VirtualSystem").len() != 1 {
        return Err("El OVA tiene que traer exactamente una máquina.".into());
    }
    let discos = buscar(&x, "Disk");
    let discos: Vec<_> = discos
        .iter()
        .filter(|d| d.attributes.contains_key("fileRef"))
        .collect();
    if discos.len() != 1 {
        return Err(format!(
            "La máquina trae {} discos. De momento solo se pueden traer máquinas de un disco: quítale los demás antes de exportarla.",
            discos.len()
        ));
    }
    let archivo = discos[0].attributes.get("fileRef").ok_or_else(mal)?;
    let mut m = Maquina {
        disco: buscar(&x, "File")
            .iter()
            .find(|f| f.attributes.get("id") == Some(archivo))
            .and_then(|f| f.attributes.get("href"))
            .ok_or_else(mal)?
            .clone(),
        ..Maquina::default()
    };
    for item in buscar(&x, "Item") {
        let cantidad = texto(item, "VirtualQuantity");
        match texto(item, "ResourceType").as_str() {
            "3" => m.cpu = cantidad.parse().ok().filter(|n| *n > 0),
            "4" => m.ram = mib(&cantidad, &texto(item, "AllocationUnits")),
            _ => {}
        }
    }
    // VirtualBox lo apunta en su propio apartado; VMware, en una opción suelta.
    let firmware = buscar(&x, "Firmware")
        .iter()
        .find_map(|f| f.attributes.get("type").cloned());
    let de_vmware = buscar(&x, "Config")
        .into_iter()
        .chain(buscar(&x, "ExtraConfig"))
        .find(|c| c.attributes.get("key").is_some_and(|k| k == "firmware"))
        .and_then(|c| c.attributes.get("value").cloned());
    if let Some(f) = firmware.or(de_vmware) {
        m.uefi = Some(f.to_ascii_lowercase().starts_with("efi"));
    } else if !buscar(&x, "Machine").is_empty() {
        m.uefi = Some(false); // en VirtualBox, si no dice nada es BIOS
    }
    let tipo = buscar(&x, "Machine")
        .iter()
        .find_map(|m| m.attributes.get("OSType").cloned())
        .or_else(|| {
            buscar(&x, "OperatingSystemSection").first().map(|s| {
                format!(
                    "{} {}",
                    texto(s, "Description"),
                    s.attributes.get("osType").cloned().unwrap_or_default()
                )
            })
        })
        .unwrap_or_default()
        .to_ascii_lowercase();
    if !tipo.trim().is_empty() {
        m.windows = Some(tipo.contains("win"));
    }
    Ok(m)
}

/// El OVA entero: su descripción y dónde está el disco que dice.
pub(in crate::solo) fn ova(f: &File) -> Res<(Maquina, Entrada)> {
    let mut entradas = tar(f)?;
    let ovfs: Vec<_> = entradas
        .iter()
        .filter(|e| e.nombre.to_ascii_lowercase().ends_with(".ovf"))
        .collect();
    let [o] = ovfs.as_slice() else {
        return Err("El OVA tiene que traer una descripción .ovf, y solo una.".into());
    };
    if o.largo > MAX_OVF {
        return Err("La descripción de la máquina es demasiado grande.".into());
    }
    let m = ovf(&leer(f, o.desde, o.largo as usize)?)?;
    let n = entradas
        .iter()
        .position(|e| e.nombre == m.disco)
        .ok_or("El disco que dice el OVA no está dentro.")?;
    Ok((m, entradas.swap_remove(n)))
}

/// Saca esa parte del OVA a su propio archivo.
pub(in crate::solo) fn extraer(
    f: &File,
    e: &Entrada,
    en: &mut File,
    sigue: &mut dyn FnMut(u64) -> bool,
) -> io::Result<()> {
    use std::io::{Seek, SeekFrom, Write};
    let mut f = f;
    f.seek(SeekFrom::Start(e.desde))?;
    let mut de = f.take(e.largo);
    let (mut b, mut hecho) = (vec![0; 1 << 20], 0);
    loop {
        let n = de.read(&mut b)?;
        if n == 0 {
            break;
        }
        en.write_all(&b[..n])?;
        hecho += n as u64;
        if !sigue(hecho) {
            return Err(io::ErrorKind::Interrupted.into());
        }
    }
    if hecho != e.largo {
        return Err(io::ErrorKind::UnexpectedEof.into());
    }
    en.sync_all()
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use std::io::Write;

    fn archivo(d: &[u8]) -> File {
        let mut f = tempfile::tempfile().unwrap();
        f.write_all(d).unwrap();
        f
    }
    fn error(d: &[u8]) -> String {
        match reconocer(&archivo(d)) {
            Err(e) => e,
            Ok(_) => String::new(),
        }
    }
    fn disco(d: &[u8]) -> Option<(Formato, Option<u64>)> {
        match reconocer(&archivo(d)) {
            Ok(Que::Disco(f, v)) => Some((f, v)),
            _ => None,
        }
    }

    fn cabeza_qcow2(virtual_: u64, base: u64, pide: u64) -> Vec<u8> {
        let mut b = vec![0; 4096];
        b[..4].copy_from_slice(b"QFI\xfb");
        b[4..8].copy_from_slice(&3u32.to_be_bytes());
        b[8..16].copy_from_slice(&base.to_be_bytes());
        b[20..24].copy_from_slice(&16u32.to_be_bytes());
        b[24..32].copy_from_slice(&virtual_.to_be_bytes());
        b[72..80].copy_from_slice(&pide.to_be_bytes());
        b[100..104].copy_from_slice(&104u32.to_be_bytes());
        b
    }

    #[test]
    fn qcow2_que_apunta_fuera() {
        assert_eq!(
            disco(&cabeza_qcow2(1 << 30, 0, 0)),
            Some((Formato::Qcow2, Some(1 << 30)))
        );
        assert_eq!(error(&cabeza_qcow2(1 << 30, 200, 0)), AJENO);
        assert_eq!(error(&cabeza_qcow2(1 << 30, 0, 4)), AJENO);
        let mut extension = cabeza_qcow2(1 << 30, 0, 0);
        extension[104..108].copy_from_slice(&0x4441_5441u32.to_be_bytes());
        assert_eq!(error(&extension), AJENO);
        let mut cifrado = cabeza_qcow2(1 << 30, 0, 0);
        cifrado[35] = 2;
        assert!(error(&cifrado).contains("cifrado"));
        assert_eq!(error(&cabeza_qcow2(1 << 30, 0, 0)[..60].repeat(10)), ROTO);
        // El tamaño inmenso se lee tal cual: el tope lo pone quien convierte.
        assert_eq!(
            disco(&cabeza_qcow2(500 << 40, 0, 0)).unwrap().1,
            Some(500 << 40)
        );
    }

    fn cabeza_vmdk(capacidad: u64, descriptor: &str) -> Vec<u8> {
        let mut b = vec![0; 16384];
        b[..4].copy_from_slice(b"KDMV");
        b[12..20].copy_from_slice(&capacidad.to_le_bytes());
        b[28..36].copy_from_slice(&1u64.to_le_bytes());
        b[512..512 + descriptor.len()].copy_from_slice(descriptor.as_bytes());
        b
    }

    #[test]
    fn vmdk_con_padre_o_sin_capacidad() {
        let bueno =
            "# Disk DescriptorFile\nCID=1\nparentCID=ffffffff\ncreateType=\"monolithicSparse\"";
        assert_eq!(
            disco(&cabeza_vmdk(2048, bueno)),
            Some((Formato::Vmdk, Some(1 << 20)))
        );
        assert_eq!(error(&cabeza_vmdk(0, bueno)), AJENO);
        // `qemu-img` lee el descriptor en el 512 diga lo que diga la cabecera.
        let mut movido = cabeza_vmdk(2048, "parentFileNameHint=\"/etc/shadow\"");
        movido[28..36].copy_from_slice(&24u64.to_le_bytes());
        assert_eq!(error(&movido), AJENO);
        assert_eq!(error(&cabeza_vmdk(2048, "parentCID=12345678\n")), AJENO);
        assert_eq!(
            error(&cabeza_vmdk(2048, "parentFileNameHint=\"/etc/shadow\"")),
            AJENO
        );
        assert!(
            error(
                b"# Disk DescriptorFile\nRW 1 FLAT \"/etc/passwd\" 0\n"
                    .repeat(20)
                    .as_slice()
            )
            .contains("VMDK")
        );
    }

    #[test]
    fn crudo_vhd_vdi_y_lo_demas() {
        let mut mbr = vec![0; 2048];
        mbr[510] = 0x55;
        mbr[511] = 0xaa;
        assert_eq!(disco(&mbr), Some((Formato::Raw, Some(2048))));
        let mut fijo = mbr.clone();
        let mut pie = vec![0; 512];
        pie[..8].copy_from_slice(b"conectix");
        pie[48..56].copy_from_slice(&4096u64.to_be_bytes());
        pie[63] = 2;
        fijo.extend_from_slice(&pie);
        assert_eq!(disco(&fijo), Some((Formato::Vhd, Some(4096))));
        fijo[2048 + 63] = 4;
        assert_eq!(error(&fijo), AJENO);
        let mut v = vec![0; 1024];
        v[64..68].copy_from_slice(&0xbeda_107f_u32.to_le_bytes());
        v[68..72].copy_from_slice(&0x0001_0001u32.to_le_bytes());
        v[76] = 1;
        v[368..376].copy_from_slice(&77u64.to_le_bytes());
        assert_eq!(disco(&v), Some((Formato::Vdi, Some(77))));
        v[76] = 4;
        assert!(error(&v).contains("instantánea"));
        let mut iso = vec![0; 40000];
        iso[32769..32774].copy_from_slice(b"CD001");
        iso[510] = 0x55;
        iso[511] = 0xaa;
        assert!(error(&iso).contains("Medios"));
        assert!(error(&[0; 4096]).contains("No reconozco"));
        assert!(error(b"PK\x03\x04".repeat(200).as_slice()).contains("comprimido"));
    }

    fn entrada(nombre: &str, dato: &[u8], tipo: u8) -> Vec<u8> {
        let mut c = vec![0; 512];
        c[..nombre.len()].copy_from_slice(nombre.as_bytes());
        c[100..107].copy_from_slice(b"0000644");
        c[124..135].copy_from_slice(format!("{:011o}", dato.len()).as_bytes());
        c[156] = tipo;
        c[257..265].copy_from_slice(b"ustar\x0000");
        c[148..156].fill(b' ');
        let suma: u64 = c.iter().map(|&x| u64::from(x)).sum();
        c[148..156].copy_from_slice(format!("{suma:06o}\0 ").as_bytes());
        c.extend_from_slice(dato);
        c.resize(c.len().div_ceil(512) * 512, 0);
        c
    }
    fn ova_de(partes: &[Vec<u8>]) -> Vec<u8> {
        let mut r = partes.concat();
        r.extend_from_slice(&[0; 1024]);
        r
    }

    #[test]
    fn tar_hostil() {
        let mal = |d: Vec<u8>| tar(&archivo(&d)).err().unwrap_or_default();
        assert_eq!(
            tar(&archivo(&ova_de(&[entrada("a.ovf", b"x", b'0')])))
                .unwrap()
                .len(),
            1
        );
        for nombre in ["../a", "/etc/passwd", "a/b", ".."] {
            assert!(
                mal(ova_de(&[entrada(nombre, b"x", b'0')])).contains("rutas"),
                "{nombre}"
            );
        }
        for tipo in *b"125xgL" {
            assert!(
                mal(ova_de(&[entrada("a", b"", tipo)])).contains("enlaces"),
                "{tipo}"
            );
        }
        assert!(
            mal(ova_de(&[
                entrada("a", b"1", b'0'),
                entrada("A", b"2", b'0')
            ]))
            .contains("repetidos")
        );
        let mut corto = entrada("a", &[1; 2000], b'0');
        corto.truncate(1024);
        assert!(mal(corto).contains("cortado"));
        // Un resumen en binario no cabe en su campo de ocho: antes tumbaba el hilo.
        let mut binario = entrada("a", b"1", b'0');
        binario[148] = 0x80;
        assert!(mal(binario).contains("cortado"));
        let muchos: Vec<_> = (0..40)
            .map(|n| entrada(&format!("f{n}"), b"", b'0'))
            .collect();
        assert!(mal(ova_de(&muchos)).contains("demasiados"));
    }

    const OVF: &str = r#"<?xml version="1.0"?>
<Envelope xmlns="http://schemas.dmtf.org/ovf/envelope/1" xmlns:ovf="http://schemas.dmtf.org/ovf/envelope/1" xmlns:rasd="r" xmlns:vbox="v">
<References><File ovf:id="file1" ovf:href="disco.vmdk"/><File ovf:id="file2" ovf:href="cd.iso"/></References>
<DiskSection><Disk ovf:diskId="vmdisk1" ovf:fileRef="file1" ovf:capacity="100"/></DiskSection>
<VirtualSystem ovf:id="m"><VirtualHardwareSection>
<Item><rasd:ResourceType>3</rasd:ResourceType><rasd:VirtualQuantity>2</rasd:VirtualQuantity></Item>
<Item><rasd:AllocationUnits>byte * 2^20</rasd:AllocationUnits><rasd:ResourceType>4</rasd:ResourceType><rasd:VirtualQuantity>2048</rasd:VirtualQuantity></Item>
</VirtualHardwareSection>
<vbox:Machine OSType="Windows10_64"><Hardware><Firmware type="EFI"/></Hardware></vbox:Machine>
</VirtualSystem></Envelope>"#;

    #[test]
    fn etiquetas_muy_metidas() {
        assert!(!hondo(OVF));
        assert!(!hondo(
            "<a b='>/>'><!-- <a><a> --><![CDATA[<a><a>]]><?x <a> ?><c/></a>"
        ));
        assert!(hondo(&"<a>".repeat(MAX_HONDO + 1)));
        // Lo que parece un cierre y no lo es no descuenta.
        assert!(hondo(&"<a x='</a>'><!--</a>-->".repeat(MAX_HONDO + 1)));
        let n = 100_000;
        let d = "<a>".repeat(n) + &"</a>".repeat(n);
        assert!(ovf(d.as_bytes()).is_err());
    }

    #[test]
    fn descripcion_de_la_maquina() {
        let m = ovf(OVF.as_bytes()).unwrap();
        assert_eq!(
            m,
            Maquina {
                disco: "disco.vmdk".into(),
                ram: Some(2048),
                cpu: Some(2),
                uefi: Some(true),
                windows: Some(true)
            }
        );
        let entidad = OVF.replace("<?xml version=\"1.0\"?>", "<?xml version=\"1.0\"?><!DOCTYPE Envelope [<!ENTITY a SYSTEM \"file:///etc/passwd\">]>");
        assert!(ovf(entidad.as_bytes()).unwrap_err().contains("entidades"));
        let utf16: Vec<u8> = [0xff, 0xfe]
            .into_iter()
            .chain(OVF.encode_utf16().flat_map(u16::to_le_bytes))
            .collect();
        assert!(ovf(&utf16).is_err());
        let dos = OVF.replace(
            "<DiskSection>",
            "<DiskSection><Disk ovf:fileRef=\"file2\"/>",
        );
        assert!(ovf(dos.as_bytes()).unwrap_err().contains("2 discos"));
        let completo = ova_de(&[
            entrada("m.ovf", OVF.as_bytes(), b'0'),
            entrada("disco.vmdk", b"KDMVdatos", b'0'),
        ]);
        let (_, e) = ova(&archivo(&completo)).unwrap();
        assert_eq!((e.nombre.as_str(), e.largo), ("disco.vmdk", 9));
        let sin = ova_de(&[entrada("m.ovf", OVF.as_bytes(), b'0')]);
        assert!(ova(&archivo(&sin)).unwrap_err().contains("no está dentro"));
    }
}
