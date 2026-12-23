//! Cambia el logotipo de un OVMF_CODE ya compilado, sin tocar nada más. Traduce `vdi/firmware.py`, que explica la estructura y sus
//! referencias. Lo que se comprueba puede haberse quedado a medias o ser de otro: no se da por buena ninguna posición.
use super::Error;
use lzma_rust2::{EncodeMode, LzmaOptions, LzmaReader, LzmaWriter, MfType};
use std::io::{Read, Write};

type Res<T> = Result<T, Error>;
// GUID tal como se guardan: los tres primeros campos, con los bytes al revés.
const LOGO: [u8; 16] = *b"\xee\x20\x4d\xf7\xe7\x37\xfc\x48\x97\xf7\x9b\x10\x47\x74\x9c\x69";
const LZMA: [u8; 16] = *b"\x98\x58\x4e\xee\x14\x39\x59\x42\x9d\x6e\xdc\x7b\xd7\x94\x03\xcf";
const RELLENO: u8 = 0xf0;
const VOLUMEN: u8 = 0x0b;
const CONTROLADOR: u8 = 0x07;
/// Ninguno de Ubuntu se acerca. Es lo que se llega a reservar.
const TOPE: usize = 64 << 20;

fn exige(vale: bool, que: &str) -> Res<()> {
    if vale { Ok(()) } else { Err(que.into()) }
}
fn corte(d: &[u8], o: usize, largo: usize) -> Res<&[u8]> {
    let fin = o.checked_add(largo).ok_or("Firmware dañado.")?;
    Ok(d.get(o..fin).ok_or("Firmware dañado.")?)
}
/// Número de `k` bytes, con el menor delante.
fn n(d: &[u8], o: usize, k: usize) -> Res<usize> {
    let valor = corte(d, o, k)?.iter().rev();
    Ok(valor.fold(0, |v, &b| v << 8 | usize::from(b)))
}
fn hasta(d: &[u8], o: usize, fin: usize) -> Res<&[u8]> {
    corte(d, o, fin.checked_sub(o).ok_or("Firmware dañado.")?)
}
fn tres(v: usize) -> [u8; 3] {
    [v as u8, (v >> 8) as u8, (v >> 16) as u8]
}

struct Archivo {
    p: usize,
    tam: usize,
    tipo: u8,
    guid: [u8; 16],
}
/// Los archivos de un volumen, dónde empieza el hueco libre y dónde acaba.
fn archivos(d: &[u8], o: usize) -> Res<(Vec<Archivo>, usize, usize)> {
    exige(
        corte(d, o, 56)?[40..44] == *b"_FVH",
        "No hay volumen de firmware donde debía.",
    )?;
    let (tam, cab, ext) = (n(d, o + 32, 8)?, n(d, o + 48, 2)?, n(d, o + 52, 2)?);
    let suma = corte(d, o, cab / 2 * 2)?.chunks(2);
    let suma = suma.fold(0u16, |s, b| {
        s.wrapping_add(u16::from_le_bytes([b[0], b[1]]))
    });
    exige(suma == 0 && tam <= d.len() - o, "Volumen dañado.")?;
    let (mut p, fin, mut res) = (o + cab, o + tam, vec![]);
    if ext > 0 {
        p = o + (ext + n(d, o + ext + 16, 4)?).next_multiple_of(8);
    }
    while p + 24 <= fin && corte(d, p, 24)? != [0xff; 24] {
        let (cabeza, tam) = (corte(d, p, 24)?, n(d, p + 20, 3)?);
        exige(
            cabeza[19] & 1 == 0 && 24 <= tam && tam <= fin - p,
            "Archivo de firmware con un tamaño raro.",
        )?;
        res.push(Archivo {
            p,
            tam,
            tipo: cabeza[18],
            guid: cabeza[..16].try_into()?,
        });
        p = o + (p + tam - o).next_multiple_of(8);
    }
    exige(
        hasta(d, p, fin)?.iter().all(|b| *b == 0xff),
        "El hueco del final no está vacío.",
    )?;
    Ok((res, p, fin))
}
struct Seccion {
    o: usize,
    tam: usize,
    tipo: u8,
    cab: usize,
}
fn secciones(d: &[u8], mut o: usize, fin: usize) -> Res<Vec<Seccion>> {
    let mut res = vec![];
    while o + 4 <= fin {
        let (mut tam, mut cab) = (n(d, o, 3)?, 4);
        if tam == 0xff_ffff {
            (tam, cab) = (n(d, o + 4, 4)?, 8);
        }
        exige(cab <= tam && tam <= fin - o, "Sección con un tamaño raro.")?;
        let tipo = corte(d, o, 4)?[3];
        res.push(Seccion { o, tam, tipo, cab });
        o = (o + tam).next_multiple_of(4);
    }
    Ok(res)
}
/// Cabecera de un archivo para otro tamaño. La suma del contenido es fija.
fn cabecera(cab: &[u8], tam: usize) -> Res<[u8; 24]> {
    let mut c: [u8; 24] = cab.try_into()?;
    exige(
        c[19] & 0x40 == 0 && c[17] == 0xaa,
        "Archivo con suma de contenido.",
    )?;
    exige(tam < 0xff_ffff, "Archivo demasiado grande.")?;
    c[20..23].copy_from_slice(&tres(tam));
    c[16] = 0;
    let suma = c[..23].iter().fold(0u8, |s, b| s.wrapping_add(*b));
    c[16] = suma.wrapping_sub(c[17]).wrapping_neg(); // no cuenta ni el estado ni la del contenido
    Ok(c)
}

/// Ancho, alto y píxeles BGR de arriba abajo.
type Imagen = (usize, usize, Vec<u8>);
/// Solo BMP de 24 bits sin comprimir.
fn bmp(b: &[u8]) -> Res<Imagen> {
    exige(
        b.starts_with(b"BM") && b.len() > 54,
        "El logotipo no es un BMP.",
    )?;
    let lado = |o| Ok::<_, Error>(n(b, o, 4)? as u32 as i32);
    let (datos, ancho, alto) = (n(b, 10, 4)?, lado(18)?, lado(22)?);
    exige(
        n(b, 28, 2)? == 24
            && n(b, 30, 4)? == 0
            && (1..=640).contains(&ancho)
            && (1..=480).contains(&alto.unsigned_abs()),
        "El logotipo debe ser un BMP de 24 bits de 640×480 como mucho.",
    )?;
    let (ancho, filas) = (ancho as usize, alto.unsigned_abs() as usize);
    let paso = (ancho * 3).next_multiple_of(4);
    let mut puntos = Vec::with_capacity(ancho * 3 * filas);
    for i in 0..filas {
        let i = if alto < 0 { i } else { filas - 1 - i };
        puntos.extend_from_slice(corte(b, datos + i * paso, ancho * 3)?);
    }
    Ok((ancho, filas, puntos))
}

/// Dónde está la imagen dentro de LogoDxe, que lleva un único recurso.
struct Paquetes {
    c: usize,
    /// Cabeceras de `.rsrc` y `.reloc`.
    rsrc: usize,
    reloc: usize,
    r: usize,
    hoja: usize,
    lista: usize,
    largo: usize,
}
fn paquetes(pe: &[u8]) -> Res<Paquetes> {
    let c = n(pe, 0x3c, 4)?;
    exige(
        pe.starts_with(b"MZ") && corte(pe, c, 4)? == b"PE\0\0" && n(pe, c + 24, 2)? == 0x20b,
        "LogoDxe no es un PE32+.",
    )?;
    let (cuantas, t) = (n(pe, c + 6, 2)?, c + 24 + n(pe, c + 20, 2)?);
    exige(cuantas >= 2, "LogoDxe tiene otras secciones.")?;
    let (rsrc, reloc) = (t + 40 * (cuantas - 2), t + 40 * (cuantas - 1));
    exige(
        corte(pe, rsrc, 8)? == b".rsrc\0\0\0" && corte(pe, reloc, 8)? == b".reloc\0\0",
        "LogoDxe tiene otras secciones.",
    )?;
    let (rva, r) = (n(pe, rsrc + 12, 4)?, n(pe, rsrc + 20, 4)?);
    // Un directorio y una entrada por cada uno de los tres niveles, y una hoja con la dirección y el largo.
    let mut o = 0;
    for _ in 0..3 {
        exige(
            n(pe, r + o + 12, 2)? + n(pe, r + o + 14, 2)? == 1,
            "LogoDxe lleva más de un recurso.",
        )?;
        o = n(pe, r + o + 20, 4)? & 0x7fff_ffff;
    }
    let lista = (r + n(pe, r + o, 4)?).checked_sub(rva);
    Ok(Paquetes {
        c,
        rsrc,
        reloc,
        r,
        hoja: r + o,
        lista: lista.ok_or("Firmware dañado.")?,
        largo: n(pe, r + o + 4, 4)?,
    })
}
/// LogoDxe con otra imagen: crece `.rsrc` y se corre `.reloc`, que solo habla de `.text` y `.data`.
fn ejecutable(pe: &[u8], (ancho, alto, puntos): &Imagen) -> Res<Vec<u8>> {
    let u4 = |v: usize| (v as u32).to_le_bytes();
    let x = paquetes(pe)?;
    exige(
        n(pe, x.lista + 16, 4)? == x.largo && corte(pe, x.lista, 24)?[23] == 0x06,
        "LogoDxe no lleva un paquete de imágenes.",
    )?;
    let mut paquete = [u4((12 + puntos.len() + 6) | 0x06 << 24), u4(12), u4(0)].concat();
    paquete.push(0x16); // una imagen de 24 bits
    paquete.extend((*ancho as u16).to_le_bytes());
    paquete.extend((*alto as u16).to_le_bytes());
    paquete.extend(puntos);
    paquete.push(0);
    let mut nuevo = corte(pe, x.lista, 16)?.to_vec();
    nuevo.extend(u4(20 + paquete.len() + 4));
    nuevo.extend(paquete);
    nuevo.extend(u4(4 | 0xdf << 24)); // el paquete final
    let ajuste = n(pe, x.c + 24 + 32, 4)?.max(n(pe, x.c + 24 + 36, 4)?);
    exige((1..=1 << 16).contains(&ajuste), "Firmware dañado.")?;
    let mut rsrc = hasta(pe, x.r, x.lista)?.to_vec();
    let largo = x.hoja - x.r + 4;
    rsrc.get_mut(largo..largo + 4)
        .ok_or("Firmware dañado.")?
        .copy_from_slice(&u4(nuevo.len()));
    rsrc.extend(nuevo);
    rsrc.resize(rsrc.len().next_multiple_of(ajuste), 0);
    let antes = n(pe, x.rsrc + 16, 4)?;
    let (dl, rl) = (n(pe, x.reloc + 16, 4)?, n(pe, x.reloc + 20, 4)?);
    exige(
        rl == x.r + antes && rl + dl == pe.len(),
        "LogoDxe no acaba en .reloc.",
    )?;
    let mut sal = [&pe[..x.r], &rsrc, &pe[rl..]].concat();
    let mas = (rsrc.len() as u32).wrapping_sub(antes as u32);
    let o = x.c + 24;
    // Tamaños de .rsrc, posiciones de .reloc, los dos totales y los directorios 2 y 5.
    for o in [
        x.rsrc + 8,
        x.rsrc + 16,
        x.reloc + 12,
        x.reloc + 20,
        o + 8,
        o + 56,
        o + 112 + 8 * 2 + 4,
        o + 112 + 8 * 5,
    ] {
        let v = (n(&sal, o, 4)? as u32).wrapping_add(mas);
        sal[o..o + 4].copy_from_slice(&v.to_le_bytes());
    }
    Ok(sal)
}

/// El único archivo del primer volumen, que va comprimido, y su contenido.
struct Abierto {
    x: Vec<u8>,
    p: usize,
    seccion: usize,
    dato: usize,
    fin: usize,
}
fn abrir(fd: &[u8]) -> Res<Abierto> {
    let (l, _, fin) = archivos(fd, 0)?;
    let [a] = l.as_slice() else {
        return Err("El firmware no empieza por un único volumen comprimido.".into());
    };
    exige(
        a.tipo == VOLUMEN,
        "El firmware no empieza por un único volumen comprimido.",
    )?;
    let sec = secciones(fd, a.p + 24, a.p + a.tam)?;
    let [s] = sec.as_slice() else {
        return Err("Falta la sección comprimida.".into());
    };
    exige(s.tipo == 0x02, "Falta la sección comprimida.")?;
    exige(
        s.cab == 4 && corte(fd, s.o + 4, 16)? == LZMA,
        "El firmware no está comprimido con LZMA.",
    )?;
    let dato = n(fd, s.o + 20, 2)?;
    exige(dato >= 24, "Firmware dañado.")?;
    let z = hasta(fd, s.o + dato, s.o + s.tam)?;
    let largo = n(z, 5, 8)?;
    exige(largo <= TOPE, "El firmware es demasiado grande.")?;
    let mut x = Vec::new();
    LzmaReader::new_mem_limit(z, (TOPE >> 10) as u32 * 2, None)?
        .take(TOPE as u64)
        .read_to_end(&mut x)?;
    exige(x.len() == largo, "El bloque LZMA está incompleto.")?;
    Ok(Abierto {
        x,
        p: a.p,
        seccion: s.o,
        dato,
        fin,
    })
}
/// LogoDxe dentro de lo descomprimido: dónde está, cuánto ocupa, y el hueco libre y el final de su volumen.
fn buscar(x: &[u8]) -> Res<(usize, usize, usize, usize)> {
    for s in secciones(x, 0, x.len())?.iter().filter(|s| s.tipo == 0x17) {
        let (l, libre, fin) = archivos(x, s.o + s.cab)?;
        let suyo = |a: &&Archivo| a.guid == LOGO && a.tipo == CONTROLADOR;
        if let Some(a) = l.iter().find(suyo) {
            return Ok((a.p, a.tam, libre, fin));
        }
    }
    Err("El firmware no lleva LogoDxe.".into())
}
/// El logotipo que lleva puesto, si es de 24 bits.
fn logo(x: &[u8]) -> Res<Imagen> {
    let (p, t, ..) = buscar(x)?;
    let sec = secciones(x, p + 24, p + t)?;
    let s = sec.iter().find(|s| s.tipo == 0x10);
    let s = s.ok_or("LogoDxe no lleva un programa.")?;
    let pe = corte(x, s.o + s.cab, s.tam - s.cab)?;
    let lista = paquetes(pe)?.lista;
    let b = lista + 20 + n(pe, lista + 24, 4)?;
    exige(n(pe, b, 1)? == 0x16, "El logotipo no es de 24 bits.")?;
    let (ancho, alto) = (n(pe, b + 1, 2)?, n(pe, b + 3, 2)?);
    Ok((ancho, alto, corte(pe, b + 5, ancho * alto * 3)?.to_vec()))
}

/// El mismo firmware con el logotipo de ese BMP. Comprueba el resultado antes de darlo por bueno. Tarda unos segundos.
pub fn con_logo(fd: &[u8], imagen: &[u8]) -> Res<Vec<u8>> {
    let foto = bmp(imagen)?;
    let a = abrir(fd)?;
    let (p, t, libre, fin) = buscar(&a.x)?;
    let mut cuerpo = Vec::new();
    for s in secciones(&a.x, p + 24, p + t)? {
        cuerpo.resize(cuerpo.len().next_multiple_of(4), 0);
        if s.tipo == 0x10 {
            let pe = ejecutable(corte(&a.x, s.o + s.cab, s.tam - s.cab)?, &foto)?;
            cuerpo.extend(tres(4 + pe.len()));
            cuerpo.push(0x10);
            cuerpo.extend(pe);
        } else {
            cuerpo.extend(corte(&a.x, s.o, s.tam)?);
        }
    }
    let mut archivo = cabecera(corte(&a.x, p, 24)?, 24 + cuerpo.len())?.to_vec();
    archivo.extend(cuerpo);
    exige(
        archivo.len() + 8 <= fin - libre,
        "El logotipo no cabe en el firmware.",
    )?;
    // El antiguo pasa a ser relleno y el nuevo va al hueco del final: ningún otro archivo se mueve de sitio.
    let mut y = a.x.clone();
    let mut vacio = [0xff; 24];
    vacio[16..].copy_from_slice(corte(&a.x, p + 16, 8)?);
    vacio[18] = RELLENO;
    y[p..p + t].fill(0xff);
    y[p..p + 24].copy_from_slice(&cabecera(&vacio, t)?);
    y[libre..libre + archivo.len()].copy_from_slice(&archivo);
    // Mismas propiedades LZMA. La cabecera lleva el tamaño real, que es lo que lee el descompresor de edk2.
    let props = corte(fd, a.seccion + a.dato, 5)?;
    let (lc, dic) = (u32::from(props[0]), n(props, 1, 4)? as u32);
    let como = LzmaOptions::new(
        dic,
        lc % 9,
        lc / 9 % 5,
        lc / 45,
        EncodeMode::Normal,
        LzmaOptions::NICE_LEN_MAX,
        MfType::Bt4,
        0,
    );
    let mut w = LzmaWriter::new_use_header(Vec::new(), &como, Some(y.len() as u64))?;
    w.write_all(&y)?;
    let z = w.finish()?;
    exige(z.starts_with(props), "Propiedades LZMA distintas.")?;
    let mut sec = tres(a.dato + z.len()).to_vec();
    sec.push(0x02);
    sec.extend(corte(fd, a.seccion + 4, a.dato - 4)?);
    sec.extend(z);
    let mut res = fd[..a.p].to_vec();
    res.extend(cabecera(corte(fd, a.p, 24)?, 24 + sec.len())?);
    res.extend(sec);
    exige(res.len() <= a.fin, "El firmware no cabe comprimido.")?;
    res.resize(a.fin, 0xff);
    res.extend(&fd[a.fin..]);
    comprobar(fd, &res, imagen)?;
    Ok(res)
}
/// `res` es `fd` con ese logotipo y nada más: fuera de él, los mismos archivos en el mismo sitio.
pub fn comprobar(fd: &[u8], res: &[u8], imagen: &[u8]) -> Res<()> {
    let mal = "No es el firmware esperado.";
    exige(res.len() == fd.len(), mal)?;
    let (a, b) = (abrir(fd)?, abrir(res)?);
    let ((p, t, libre, _), x, w) = (buscar(&a.x)?, &a.x, &b.x);
    exige(
        res[..a.p] == fd[..a.p]
            && res[a.fin..] == fd[a.fin..]
            && w.len() == x.len()
            && w[..p] == x[..p]
            && w[p + t..libre] == x[p + t..libre]
            && w[p + 18] == RELLENO
            && logo(w)? == bmp(imagen)?,
        mal,
    )
}

#[test]
fn nada_roto_hace_caer_el_portal() -> Res<()> {
    // Un volumen vacío pero correcto, y sus variantes con cada byte cambiado.
    let mut fd = vec![0xff; 4096];
    fd[..56].fill(0);
    fd[32..40].copy_from_slice(&4096u64.to_le_bytes());
    fd[40..44].copy_from_slice(b"_FVH");
    fd[48..50].copy_from_slice(&56u16.to_le_bytes());
    let suma = fd[..56].chunks(2);
    let suma = suma.fold(0u16, |s, b| {
        s.wrapping_add(u16::from_le_bytes([b[0], b[1]]))
    });
    fd[50..52].copy_from_slice(&suma.wrapping_neg().to_le_bytes());
    assert_eq!(archivos(&fd, 0)?.1, 56);
    let imagen = std::fs::read("../vdi/arranque.bmp")?;
    assert!(bmp(&imagen).is_ok());
    for i in 0..80 {
        for v in [0, 1, 0x7f, 0xff] {
            let mut x = fd.clone();
            x[i] = v;
            assert!(comprobar(&x, &x, &imagen).is_err() && con_logo(&x, &imagen).is_err());
        }
    }
    for l in [0, 1, 40, 55, 56, 4095] {
        assert!(comprobar(&fd[..l], &fd[..l], &imagen).is_err());
    }
    for l in [0, 2, 54, 55, 4000] {
        assert!(bmp(&imagen[..l]).is_err());
    }
    Ok(())
}
