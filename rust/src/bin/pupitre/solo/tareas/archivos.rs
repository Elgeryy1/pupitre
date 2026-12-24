//! Los archivos de las tareas: lo que sube el docente y las entregas en un ZIP. Todo lo que llega es hostil.
use super::*;
use binario::{Hueco, Provisional, Subida, crear_carpeta, por_trozos};
use chrono::{Datelike, Local, TimeZone, Timelike};
use flate2::{Compression, Crc, Decompress, FlushDecompress, Status, write};
use lzma_rust2::LzmaReader;
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, percent_decode_str, utf8_percent_encode};
use std::{
    io::{self, Read, Write},
    os::unix::fs::FileExt,
    path::PathBuf,
};

const MAX_ARCHIVO: u64 = 500 << 20; // por archivo y por tarea
const MAX_REPARTIR: usize = 1000;
pub(super) const RESERVA: u64 = 5 << 30;
const PASA: &str = "Entre todos los archivos no se puede pasar de 500 MB.";
const DANADO: &str = "No se ha podido abrir el zip. Comprueba que no está dañado.";

pub(super) const SUBIDA: Subida = Subida {
    autorizar,
    preparar,
    confirmar,
};

/// Donde se guarda todo, con una carpeta por tarea.
pub(in super::super) fn carpeta(bd: &Connection) -> Result<PathBuf, Error> {
    let base = bd.path().ok_or("La base no está en un archivo.")?;
    Ok(Path::new(base).with_file_name("tareas"))
}

fn demasiado<T>(m: String) -> Res<T> {
    Err(recursos::Fallo::Aviso(StatusCode::PAYLOAD_TOO_LARGE, m))
}

fn parametro(uri: &hyper::Uri, clave: &str) -> String {
    let texto = |s: &str| {
        let s = s.replace('+', " ");
        percent_decode_str(&s).decode_utf8_lossy().into_owned()
    };
    uri.query()
        .unwrap_or_default()
        .split('&')
        .map(|x| x.split_once('=').unwrap_or((x, "")))
        .find(|(k, _)| texto(k) == clave)
        .map(|(_, v)| texto(v))
        .unwrap_or_default()
}

/// Ruta relativa que vale en Linux, Windows y dentro de un zip. Vacía si no queda nada.
pub(in super::super) fn ruta_limpia(ruta: &str) -> String {
    let trozos = ruta.split(['/', '\\']).map(limpio);
    let trozos = trozos.filter(|t| !t.is_empty()).collect::<Vec<_>>();
    trozos[trozos.len().saturating_sub(8)..].join("/")
}

fn nombre(uri: &hyper::Uri) -> String {
    let n = parametro(uri, "nombre");
    ruta_limpia(&n.chars().take(1000).collect::<String>())
}

// Subida
struct Guardados {
    n: usize,
    bytes: u64,
    usados: HashSet<String>,
}
fn guardados(c: &Contexto<'_>, tarea: &str) -> Res<Guardados> {
    let mut g = Guardados {
        n: 0,
        bytes: 0,
        usados: HashSet::new(),
    };
    let mut sql =
        c.bd.prepare("SELECT ruta,tamano FROM tarea_archivos WHERE tarea=?")?;
    let mut filas = sql.query([tarea])?;
    while let Some(f) = filas.next()? {
        g.n += 1;
        g.bytes += u64::try_from(f.get::<_, i64>(1)?).map_err(Error::from)?;
        g.usados.insert(f.get::<_, String>(0)?.to_lowercase());
    }
    Ok(g)
}

fn autorizar(c: &mut Contexto<'_>, largo: u64) -> Res<Hueco> {
    let t = la_tarea(c)?;
    if !t.borrador {
        return conflicto(
            "Esta tarea ya se ha repartido. Crea otra para enviar más archivos.".into(),
        );
    }
    if nombre(c.uri).is_empty() {
        return mal("Revisa el nombre del archivo.");
    }
    let ya = guardados(c, &t.id)?;
    if ya.n >= MAX_REPARTIR {
        return demasiado(format!("El máximo es {MAX_REPARTIR} archivos por tarea."));
    }
    let tope = MAX_ARCHIVO.saturating_sub(ya.bytes);
    if largo > tope {
        return demasiado(PASA.into());
    }
    Ok(Hueco {
        carpeta: carpeta(c.bd)?.join(&t.id).join("archivos"),
        tope,
        cuantos: MAX_REPARTIR - ya.n,
        exceso: PASA,
        reserva: RESERVA,
        lleno: "Queda poco disco en el servidor. Elimina tareas antiguas e inténtalo de nuevo.",
    })
}

fn preparar(uri: &hyper::Uri, hueco: &Hueco, mut x: Provisional) -> Res<Vec<Provisional>> {
    x.nombre = nombre(uri);
    if parametro(uri, "abrir") == "1" && x.nombre.to_lowercase().ends_with(".zip") {
        return descomprimir(&x.ruta, hueco);
    }
    Ok(vec![x])
}

fn confirmar(c: &mut Contexto<'_>, nuevos: &[Provisional]) -> Res<Cambio> {
    let borrador =
        c.bd.query_row(
            "SELECT estado='borrador' FROM tareas WHERE id=?",
            [c.camino[1]],
            |f| f.get(0),
        )
        .optional()?;
    if borrador != Some(true) {
        return conflicto("Esta tarea ya se ha repartido.".into());
    }
    let t = la_tarea(c)?;
    // Puede haber terminado antes otra subida a la misma tarea.
    let mut ya = guardados(c, &t.id)?;
    let bytes = nuevos.iter().map(|x| x.tamano).sum::<u64>();
    if ya.n + nuevos.len() > MAX_REPARTIR {
        return demasiado(format!("El máximo es {MAX_REPARTIR} archivos por tarea."));
    }
    if ya.bytes + bytes > MAX_ARCHIVO {
        return demasiado(PASA.into());
    }
    for x in nuevos {
        let ruta = sin_repetir(x.nombre.clone(), &ya.usados);
        c.bd.execute(
            "INSERT INTO tarea_archivos(tarea,archivo,ruta,tamano) VALUES(?,?,?,?)",
            params![t.id, x.archivo(), ruta, x.tamano as i64],
        )?;
        ya.usados.insert(ruta.to_lowercase());
    }
    let res = json!({"archivos":nuevos.len(),"bytes":bytes});
    Ok(Cambio::json(StatusCode::CREATED, res, None))
}

// Lectura de ZIP. Acepta y rechaza lo mismo que zipfile de Python: guardado, deflate, bzip2, LZMA y Zstandard.
struct Roto;
impl From<io::Error> for Roto {
    fn from(_: io::Error) -> Self {
        Self
    }
}
impl From<flate2::DecompressError> for Roto {
    fn from(_: flate2::DecompressError) -> Self {
        Self
    }
}
type Zip<T> = Result<T, Roto>;

/// Más índice que este no lo llenan mil archivos y sus carpetas.
const MAX_INDICE: i128 = 32 << 20;
const CP437: &str = "ÇüéâäàåçêëèïîìÄÅÉæÆôöòûùÿÖÜ¢£¥₧ƒáíóúñÑªº¿⌐¬½¼¡«»░▒▓│┤╡╢╖╕╣║╗╝╜╛┐└┴┬├─┼╞╟╚╔╩╦╠═╬╧╨╤╥╙╘╒╓╫╪┘┌█▄▌▐▀αßΓπΣσµτΦΘΩδ∞φε∩≡±≥≤⌠⌡÷≈°∙·√ⁿ²■\u{a0}";

struct Ficha {
    nombre: String,
    en_indice: String,
    marcas: u64,
    metodo: u64,
    crc: u64,
    comprimido: u64,
    tamano: u64,
    atributos: u64,
    sitio: i128,
    fin: i128,
}

fn num(d: &[u8], desde: usize, n: usize) -> u64 {
    let trozo = &d[desde..desde + n];
    trozo.iter().rev().fold(0, |x, b| x << 8 | u64::from(*b))
}

/// Hasta `n` octetos: menos si el archivo se acaba.
fn leer(f: &File, desde: i128, n: usize) -> Zip<Vec<u8>> {
    let mut res = vec![0; n];
    let (mut hay, desde) = (0, u64::try_from(desde).map_err(|_| Roto)?);
    while hay < n {
        match f.read_at(&mut res[hay..], desde + hay as u64)? {
            0 => break,
            k => hay += k,
        }
    }
    res.truncate(hay);
    Ok(res)
}
fn justo(f: &File, desde: i128, n: usize) -> Zip<Vec<u8>> {
    Some(leer(f, desde, n)?)
        .filter(|d| d.len() == n)
        .ok_or(Roto)
}

fn descodificar(b: &[u8], utf8: bool) -> Zip<String> {
    if utf8 {
        return String::from_utf8(b.to_vec()).map_err(|_| Roto);
    }
    let alto = |b: u8| CP437.chars().nth(usize::from(b) - 128);
    let letra = |b: &u8| {
        if b.is_ascii() {
            Some(*b as char)
        } else {
            alto(*b)
        }
    };
    b.iter().map(letra).collect::<Option<_>>().ok_or(Roto)
}
fn hasta_nulo(s: &str) -> String {
    s.split('\0').next().unwrap_or_default().to_owned()
}

/// Dónde empieza el índice, cuánto ocupa y cuánto hay delante del zip.
fn indice(f: &File) -> Zip<(i128, i128, i128)> {
    let largo = i128::from(f.metadata()?.len());
    let mut fin = largo - 22;
    let mut d = justo(f, fin, 22)?;
    if !d.starts_with(b"PK\x05\x06") || !d.ends_with(b"\0\0") {
        // Lleva un comentario al final.
        let desde = (largo - 22 - 65535).max(0);
        let cola = leer(f, desde, 65535 + 22)?;
        let n = cola.windows(4).rposition(|x| x == b"PK\x05\x06");
        let n = n.ok_or(Roto)?;
        d = cola.get(n..n + 22).ok_or(Roto)?.to_vec();
        fin = desde + n as i128;
    }
    let (mut ocupa, mut donde) = (num(&d, 12, 4), num(&d, 16, 4));
    let l = if fin < 20 {
        vec![]
    } else {
        justo(f, fin - 20, 20)?
    };
    if l.starts_with(b"PK\x06\x07") {
        let (sitio, dice) = (fin - 76, i128::from(num(&l, 8, 8)));
        if num(&l, 4, 4) != 0 || num(&l, 16, 4) > 1 || dice > sitio {
            return Err(Roto);
        }
        let (mut d, mut extra) = (justo(f, dice, 56)?, sitio - dice);
        if !d.starts_with(b"PK\x06\x06") {
            (d, extra) = (justo(f, sitio, 56)?, 0);
        }
        (ocupa, donde) = (num(&d, 40, 8), num(&d, 48, 8));
        if !d.starts_with(b"PK\x06\x06")
            || i128::from(donde) + i128::from(ocupa) != dice
            || i128::from(num(&d, 4, 8)) + 12 != 56 + extra
        {
            return Err(Roto);
        }
        fin = sitio - extra;
    }
    let ocupa = i128::from(ocupa);
    if ocupa > MAX_INDICE || ocupa > fin {
        return Err(Roto);
    }
    Ok((fin - ocupa, ocupa, fin - ocupa - i128::from(donde)))
}

fn extras(x: &mut Ficha, mut e: &[u8], crc: u32) -> Zip<()> {
    while e.len() >= 4 {
        let n = num(e, 2, 2) as usize + 4;
        let mut d = e.get(4..n).ok_or(Roto)?;
        match num(e, 0, 2) {
            1 => {
                let mut largo = || {
                    let (a, b) = d.split_at_checked(8).ok_or(Roto)?;
                    d = b;
                    Ok::<_, Roto>(num(a, 0, 8))
                };
                if matches!(x.tamano, u64::MAX | 0xffff_ffff) {
                    x.tamano = largo()?;
                }
                if x.comprimido == 0xffff_ffff {
                    x.comprimido = largo()?;
                }
                if x.sitio == 0xffff_ffff {
                    x.sitio = largo()?.into();
                }
            }
            0x7075 => {
                let (a, b) = d.split_at_checked(5).ok_or(Roto)?;
                if a[0] == 1 && num(a, 1, 4) == u64::from(crc) && !b.is_empty() {
                    x.nombre = hasta_nulo(&descodificar(b, true)?);
                }
            }
            _ => {}
        }
        e = &e[n..];
    }
    Ok(())
}

fn fichas(f: &File) -> Zip<Vec<Ficha>> {
    let (inicio, ocupa, delante) = indice(f)?;
    let d = justo(f, inicio, ocupa as usize)?;
    let (mut res, mut i) = (Vec::new(), 0);
    while i < d.len() {
        let c = d.get(i..i + 46).ok_or(Roto)?;
        if !c.starts_with(b"PK\x01\x02") || c[6] > 63 {
            return Err(Roto);
        }
        // Si algo se sale del índice, se lee lo que haya, y ahí se acaba.
        let mut p = i + 46;
        let mut toma = |n: u64| {
            let desde = p.min(d.len());
            p += n as usize;
            &d[desde..p.min(d.len())]
        };
        let nombre = toma(num(c, 28, 2));
        let (extra, _) = (toma(num(c, 30, 2)), toma(num(c, 32, 2)));
        i = p;
        let marcas = num(c, 8, 2);
        let en_indice = descodificar(nombre, marcas & 0x800 != 0)?;
        let mut crc = Crc::new();
        crc.update(nombre);
        let mut x = Ficha {
            nombre: hasta_nulo(&en_indice),
            en_indice,
            marcas,
            metodo: num(c, 10, 2),
            crc: num(c, 16, 4),
            comprimido: num(c, 20, 4),
            tamano: num(c, 24, 4),
            atributos: num(c, 38, 4),
            sitio: num(c, 42, 4).into(),
            fin: inicio,
        };
        extras(&mut x, extra, crc.sum())?;
        x.sitio += delante;
        res.push(x);
    }
    let mut orden = (0..res.len()).collect::<Vec<_>>();
    orden.sort_by_key(|&i| res[i].sitio);
    for par in orden.windows(2) {
        res[par[0]].fin = res[par[1]].sitio;
    }
    Ok(res)
}

/// Los octetos comprimidos de una entrada, tal como están en el zip.
struct Comprimido<'a> {
    f: &'a File,
    sitio: u64,
    queda: u64,
}
impl Read for Comprimido<'_> {
    fn read(&mut self, d: &mut [u8]) -> io::Result<usize> {
        let n = d
            .len()
            .min(usize::try_from(self.queda).unwrap_or(usize::MAX));
        let k = self.f.read_at(&mut d[..n], self.sitio)?;
        if k == 0 && n > 0 {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        self.sitio += k as u64;
        self.queda -= k as u64;
        Ok(k)
    }
}

/// Memoria máxima de LZMA, en KiB. El diccionario de un zip normal ocupa 8 MiB.
const MAX_LZMA: u32 = 128 << 10;

type Otro<'a> = Box<dyn Read + Send + 'a>;

/// Bzip2, LZMA y Zstandard descomprimen solos a partir de lo que hay en el zip.
fn otro<'a>(f: &'a File, x: &Ficha, sitio: i128) -> Zip<Option<Otro<'a>>> {
    let mut datos = Comprimido {
        f,
        sitio: u64::try_from(sitio).map_err(|_| Roto)?,
        queda: x.comprimido,
    };
    Ok(match x.metodo {
        0 | 8 => None,
        12 => Some(Box::new(bzip2::read::BzDecoder::new(datos))),
        14 => {
            // Versión, largo de las propiedades y propiedades: un byte y el diccionario.
            let mut cabeza = [0; 4];
            datos.read_exact(&mut cabeza)?;
            let mut props = vec![0; usize::from(u16::from_le_bytes([cabeza[2], cabeza[3]]))];
            datos.read_exact(&mut props)?;
            let [modo, a, b, c, d]: [u8; 5] = props.try_into().map_err(|_| Roto)?;
            // Un diccionario mayor que lo que sale no sirve de nada.
            let diccionario = u64::from(u32::from_le_bytes([a, b, c, d]))
                .min(x.tamano.max(4096))
                .min(u64::from(u32::MAX)) as u32;
            let tamano = if x.marcas & 2 != 0 {
                u64::MAX
            } else {
                x.tamano
            };
            let mut inicio = vec![modo];
            inicio.extend(diccionario.to_le_bytes());
            inicio.extend(tamano.to_le_bytes());
            let flujo = io::Cursor::new(inicio).chain(datos);
            Some(Box::new(LzmaReader::new_mem_limit(flujo, MAX_LZMA, None)?))
        }
        93 => Some(Box::new(zstd::stream::read::Decoder::new(datos)?)),
        _ => return Err(Roto),
    })
}

struct Lector<'a> {
    f: &'a File,
    sitio: i128,
    comprimido: u64,
    queda: u64,
    inflar: Option<Decompress>,
    otro: Option<Otro<'a>>,
    cola: Vec<u8>,
    crc: Crc,
    esperado: u64,
    fin: bool,
    sobra: Vec<u8>,
}
impl<'a> Lector<'a> {
    fn nuevo(f: &'a File, x: &Ficha) -> Zip<Self> {
        let c = justo(f, x.sitio, 30)?;
        let (nombre, extra) = (num(&c, 26, 2), num(&c, 28, 2));
        let sitio = x.sitio + 30 + i128::from(nombre + extra);
        let suyo = descodificar(
            &leer(f, x.sitio + 30, nombre as usize)?,
            num(&c, 6, 2) & 0x800 != 0,
        )?;
        // Las entradas pueden repetir el mismo sitio, pero no pisar a la siguiente.
        let pisa = sitio + i128::from(x.comprimido) > x.fin && x.fin != x.sitio;
        if !c.starts_with(b"PK\x03\x04") || x.marcas & 0x60 != 0 || suyo != x.en_indice || pisa {
            return Err(Roto);
        }
        Ok(Self {
            f,
            sitio,
            comprimido: x.comprimido,
            queda: x.tamano,
            inflar: (x.metodo == 8).then(|| Decompress::new(false)),
            otro: otro(f, x, sitio)?,
            cola: vec![],
            crc: Crc::new(),
            esperado: x.crc,
            fin: false,
            sobra: vec![],
        })
    }

    fn mas(&mut self, n: usize) -> Zip<Vec<u8>> {
        let n = self.comprimido.min(n.max(4096) as u64);
        let d = leer(self.f, self.sitio, n as usize)?;
        if n > 0 && d.is_empty() {
            return Err(Roto);
        }
        self.sitio += d.len() as i128;
        self.comprimido -= d.len() as u64;
        Ok(d)
    }

    /// Un paso de lectura, con el tamaño y la suma de control que dice el zip.
    fn paso(&mut self, n: usize) -> Zip<()> {
        let mut d = std::mem::take(&mut self.cola);
        if self.otro.is_none() && n > d.len() {
            d.extend(self.mas(n - d.len())?);
        }
        if let Some(z) = &mut self.otro {
            d = vec![0; n.max(4096)];
            let k = z.read(&mut d)?;
            d.truncate(k);
            self.fin = k == 0;
        } else if let Some(z) = &mut self.inflar {
            let mut sale = vec![0; n.max(4096)];
            let (lee, da) = (z.total_in(), z.total_out());
            let estado = z.decompress(&d, &mut sale, FlushDecompress::Sync)?;
            sale.truncate((z.total_out() - da) as usize);
            self.cola = d.split_off((z.total_in() - lee) as usize);
            self.fin = estado == Status::StreamEnd || self.comprimido == 0 && self.cola.is_empty();
            // Puede quedar algo por salir aunque ya se haya leído todo.
            let mut acabado = estado == Status::StreamEnd;
            let tope = usize::try_from(self.queda)
                .unwrap_or(usize::MAX)
                .min(n.max(4096));
            while self.fin && !acabado && sale.len() < tope {
                let (mut resto, da) = ([0; 4096], z.total_out());
                let cabe = (tope - sale.len()).min(resto.len());
                let estado = z.decompress(&[], &mut resto[..cabe], FlushDecompress::Sync)?;
                let k = (z.total_out() - da) as usize;
                sale.extend(&resto[..k]);
                acabado = k == 0 || estado == Status::StreamEnd;
            }
            if !acabado {
                self.fin = false;
            }
            d = sale;
        } else {
            self.fin = self.comprimido == 0;
        }
        d.truncate(usize::try_from(self.queda).unwrap_or(usize::MAX));
        self.queda -= d.len() as u64;
        self.fin |= self.queda == 0;
        self.crc.update(&d);
        if self.fin && u64::from(self.crc.sum()) != self.esperado {
            return Err(Roto);
        }
        self.sobra.extend(d);
        Ok(())
    }

    /// Vacío cuando se acaba.
    fn trozo(&mut self) -> Zip<Vec<u8>> {
        const N: usize = 1 << 20;
        while self.sobra.len() < N && !self.fin {
            self.paso(N - self.sobra.len())?;
        }
        let resto = self.sobra.split_off(self.sobra.len().min(N));
        Ok(std::mem::replace(&mut self.sobra, resto))
    }
}

/// Abre el zip de un docente en archivos sueltos. Los que ya se hayan escrito se borran solos si algo falla.
fn descomprimir(origen: &Path, hueco: &Hueco) -> Res<Vec<Provisional>> {
    let roto = |_| recursos::Fallo::from(DANADO.to_owned());
    let f = File::open(origen).map_err(|_| DANADO.to_owned())?;
    let mut fijos = fichas(&f).map_err(roto)?;
    fijos.retain(|x| {
        !x.nombre.ends_with('/')
            && matches!(x.atributos >> 16 & 0o170000, 0 | 0o100000)
            && !x.nombre.starts_with("__MACOSX/")
    });
    if fijos.len() > hueco.cuantos {
        return demasiado(format!(
            "El zip tiene {} archivos y el máximo es {MAX_REPARTIR}.",
            fijos.len()
        ));
    }
    let (mut res, mut cabe) = (vec![], hueco.tope);
    for x in fijos {
        if x.marcas & 1 != 0 {
            return mal("El zip tiene contraseña. Súbelo sin ella.");
        }
        let ruta = ruta_limpia(&x.nombre);
        if ruta.is_empty() {
            continue;
        }
        let mut lector = Lector::nuevo(&f, &x).map_err(roto)?;
        let (mut p, mut s) =
            Provisional::crear(&hueco.carpeta, ruta).map_err(|_| DANADO.to_owned())?;
        loop {
            // El tamaño que declara el zip puede mentir.
            let d = lector.trozo().map_err(roto)?;
            if d.is_empty() {
                break;
            }
            let n = d.len() as u64;
            if n > cabe {
                return demasiado("Descomprimido pasa de 500 MB.".into());
            }
            cabe -= n;
            p.tamano += n;
            s.write_all(&d).map_err(|_| DANADO.to_owned())?;
        }
        res.push(p);
    }
    Ok(res)
}

// Descarga
enum Origen {
    Datos(Vec<u8>),
    Archivo(PathBuf),
}
struct Entrada {
    ruta: String,
    origen: Origen,
    cuando: f64,
}

struct Contador<'a> {
    w: &'a mut dyn Write,
    n: u64,
}
impl Write for Contador<'_> {
    fn write(&mut self, b: &[u8]) -> io::Result<usize> {
        let n = self.w.write(b)?;
        self.n += n as u64;
        Ok(n)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.w.flush()
    }
}

/// Números en el orden de los octetos del zip: (valor, cuántos ocupa).
fn poner(v: &mut Vec<u8>, campos: &[(u64, usize)]) {
    for (n, k) in campos {
        v.extend(&n.to_le_bytes()[..*k]);
    }
}

/// Zip sobre la marcha, con los tamaños detrás de cada archivo. Los mismos campos que escribe zipfile de Python.
fn empaquetar(w: &mut dyn Write, entradas: Vec<Entrada>) -> io::Result<()> {
    const LIMITE: u64 = (1 << 31) - 1;
    const LLENO: u64 = 0xffff_ffff;
    let (mut w, mut indice, n) = (Contador { w, n: 0 }, vec![], entradas.len() as u64);
    for e in entradas {
        let t = Local
            .timestamp_opt(e.cuando.max(315619200.).floor() as i64, 0)
            .earliest()
            .ok_or(io::ErrorKind::InvalidData)?;
        let dia = u64::from((t.year() - 1980) as u32) << 9 | u64::from(t.month() << 5 | t.day());
        let hora = u64::from(t.hour() << 11 | t.minute() << 5 | (t.second() / 2));
        let (nombre, sitio) = (e.ruta.as_bytes(), w.n);
        // 8: tamaños detrás. 0x800: nombre en UTF-8.
        let marcas = if e.ruta.is_ascii() { 8 } else { 0x808 };
        let comun = [(marcas, 2), (8, 2), (hora, 2), (dia, 2)];
        let mut cab = b"PK\x03\x04".to_vec();
        poner(&mut cab, &[(45, 2)]);
        poner(&mut cab, &comun);
        poner(&mut cab, &[(0, 4), (LLENO, 4), (LLENO, 4)]);
        poner(&mut cab, &[(nombre.len() as u64, 2), (20, 2)]);
        cab.extend(nombre);
        poner(&mut cab, &[(1, 2), (16, 2), (0, 8), (0, 8)]);
        w.write_all(&cab)?;

        let mut lee: Box<dyn Read> = match e.origen {
            Origen::Datos(d) => Box::new(io::Cursor::new(d)),
            Origen::Archivo(r) => Box::new(File::open(r)?),
        };
        let antes = w.n;
        let mut z = write::DeflateEncoder::new(&mut w, Compression::new(1));
        let (mut crc, mut tamano, mut d) = (Crc::new(), 0, vec![0; 1 << 16]);
        loop {
            let k = lee.read(&mut d)?;
            if k == 0 {
                break;
            }
            crc.update(&d[..k]);
            tamano += k as u64;
            z.write_all(&d[..k])?;
        }
        z.finish()?;
        let (crc, comprimido) = (u64::from(crc.sum()), w.n - antes);
        let mut pie = b"PK\x07\x08".to_vec();
        poner(&mut pie, &[(crc, 4), (comprimido, 8), (tamano, 8)]);
        w.write_all(&pie)?;

        let mut extra = vec![];
        let grande = tamano > LIMITE || comprimido > LIMITE;
        if grande {
            poner(&mut extra, &[(tamano, 8), (comprimido, 8)]);
        }
        if sitio > LIMITE {
            poner(&mut extra, &[(sitio, 8)]);
        }
        let corto = |n, largo| if largo { LLENO } else { n };
        indice.extend(b"PK\x01\x02");
        poner(&mut indice, &[(45, 1), (3, 1), (45, 2)]);
        poner(&mut indice, &comun);
        poner(&mut indice, &[(crc, 4), (corto(comprimido, grande), 4)]);
        poner(&mut indice, &[(corto(tamano, grande), 4)]);
        let ocupa = if extra.is_empty() { 0 } else { extra.len() + 4 };
        poner(&mut indice, &[(nombre.len() as u64, 2), (ocupa as u64, 2)]);
        poner(&mut indice, &[(0, 2), (0, 2), (0, 2), (0o644 << 16, 4)]);
        poner(&mut indice, &[(corto(sitio, sitio > LIMITE), 4)]);
        indice.extend(nombre);
        if !extra.is_empty() {
            poner(&mut indice, &[(1, 2), (extra.len() as u64, 2)]);
            indice.extend(extra);
        }
    }
    let (inicio, ocupa) = (w.n, indice.len() as u64);
    let fin = inicio + ocupa;
    let mut pie = vec![];
    if n > 0xffff || inicio > LIMITE || ocupa > LIMITE {
        pie.extend(b"PK\x06\x06");
        poner(&mut pie, &[(44, 8), (45, 2), (45, 2), (0, 4), (0, 4)]);
        poner(&mut pie, &[(n, 8), (n, 8), (ocupa, 8), (inicio, 8)]);
        pie.extend(b"PK\x06\x07");
        poner(&mut pie, &[(0, 4), (fin, 8), (1, 4)]);
    }
    let cuantos = n.min(0xffff);
    pie.extend(b"PK\x05\x06");
    poner(&mut pie, &[(0, 2), (0, 2), (cuantos, 2), (cuantos, 2)]);
    poner(&mut pie, &[(ocupa.min(LLENO), 4), (inicio.min(LLENO), 4)]);
    poner(&mut pie, &[(0, 2)]);
    w.write_all(&indice)?;
    w.write_all(&pie)
}

/// Una hoja de cálculo ejecutaría lo que empiece por estos signos.
fn celda(x: &str) -> String {
    let signo = x.starts_with(['=', '+', '-', '@', '\t', '\r']);
    format!("{}{x}", if signo { "'" } else { "" })
}
fn renglon(campos: [String; 6]) -> String {
    let campo = |x: String| {
        if x.contains([';', '"', '\r', '\n']) {
            format!("\"{}\"", x.replace('"', "\"\""))
        } else {
            x
        }
    };
    campos.map(campo).join(";") + "\r\n"
}

/// Cómo cuenta una entrega frente al plazo. Es `como` de vdi/tareas.py.
fn como(cuando: f64, pedida: Option<f64>, encendido: f64, por: &str, limite: Option<f64>) -> &str {
    // La hora en que se pidió vale si se leyó enseguida y sin apagar entre medias.
    let fiel = pedida.filter(|p| *p != 0. && cuando - p <= 300. && encendido <= *p);
    match (por, limite.filter(|l| *l != 0.)) {
        ("limite", _) if fiel.is_some() => "Recogida al acabar el plazo",
        ("limite", _) => "Recogida después del plazo",
        (_, l) if l.is_none_or(|l| fiel.unwrap_or(cuando) <= l) => "Sí",
        ("alumno", _) => "Fuera de plazo",
        _ => "Recogida después del plazo",
    }
}

/// Las entregas en ZIP, con una carpeta por persona. En la dirección, escritorio para una sola.
pub(super) fn descargar(c: &mut Contexto<'_>, con_cuerpo: bool) -> Res<Cambio> {
    const LIBRES: &AsciiSet = &NON_ALPHANUMERIC
        .remove(b'_')
        .remove(b'.')
        .remove(b'-')
        .remove(b'~')
        .remove(b'/');
    let t = la_tarea(c)?;
    let solo = parametro(c.uri, "escritorio");
    let nombre: String =
        c.bd.query_row("SELECT carpeta FROM tareas WHERE id=?", [&t.id], |f| {
            f.get(0)
        })?;
    let raiz = format!("{nombre} {}", Local::now().format("%Y-%m-%d"));
    let base = carpeta(c.bd)?.join(&t.id).join("entregas");
    let mut tabla = "\u{feff}Nombre;Usuario;Grupo;Entrega;Fecha;Archivos\r\n".to_owned();
    let (mut usados, mut entradas) = (HashSet::new(), vec![]);
    let mut sql = c.bd.prepare("SELECT escritorio,nombre,usuario,grupo,n,coalesce(lote,''),coalesce(entrega_cuando,0),entrega_pedida,coalesce(entrega_encendido,0),coalesce(entrega_por,'')
        FROM tarea_para WHERE tarea=? ORDER BY grupo,nombre")?;
    let mut archivos = c.bd.prepare(
        "SELECT archivo,ruta FROM entregas WHERE tarea=? AND escritorio=? ORDER BY ruta",
    )?;
    let mut filas = sql.query([&t.id])?;
    while let Some(f) = filas.next()? {
        let texto = |i: usize| f.get::<_, String>(i);
        let (escritorio, nombre, usuario, lote) = (texto(0)?, texto(1)?, texto(2)?, texto(5)?);
        if !solo.is_empty() && escritorio != solo {
            continue;
        }
        let (cuando, n): (f64, i64) = (f.get(6)?, f.get(4)?);
        let (estado, fecha) = if lote.is_empty() {
            ("No".to_owned(), String::new())
        } else {
            let fecha = Local.timestamp_opt(cuando.floor() as i64, 0).earliest();
            let fecha = fecha.ok_or_else(|| Error::from("Fecha no válida."))?;
            (
                como(cuando, f.get(7)?, f.get(8)?, &texto(9)?, t.limite).to_owned(),
                fecha.format("%d/%m/%Y %H:%M").to_string(),
            )
        };
        tabla += &renglon([
            celda(&nombre),
            celda(&usuario),
            celda(&texto(3)?),
            estado,
            fecha,
            n.to_string(),
        ]);
        if lote.is_empty() {
            continue;
        }
        let suya = ruta_limpia(&format!("{nombre} ({usuario})").replace('/', "-"));
        let suya = sin_repetir(suya, &usados);
        usados.insert(suya.to_lowercase());
        let mut suyos = archivos.query([&t.id, &escritorio])?;
        while let Some(x) = suyos.next()? {
            entradas.push(Entrada {
                ruta: format!("{raiz}/{suya}/{}", x.get::<_, String>(1)?),
                origen: Origen::Archivo(base.join(&lote).join(x.get::<_, String>(0)?)),
                cuando,
            });
        }
    }
    if entradas.is_empty() {
        return conflicto("Aún no hay entregas que descargar.".into());
    }
    let resumen = Entrada {
        ruta: format!("{raiz}/Resumen.csv"),
        origen: Origen::Datos(tabla.into_bytes()),
        cuando: c.ahora,
    };
    entradas.insert(0, resumen);
    let mut res = texto(StatusCode::OK, "application/zip", "");
    let adjunto = format!(
        "attachment; filename*=UTF-8''{}.zip",
        utf8_percent_encode(&raiz, LIBRES)
    );
    res.headers_mut().insert(
        header::CONTENT_DISPOSITION,
        adjunto
            .parse()
            .map_err(|_| Error::from("Nombre no válido."))?,
    );
    crate::archivos::cabeceras(&mut res, "no-store");
    if con_cuerpo {
        *res.body_mut() = por_trozos(move |w| empaquetar(w, entradas))?;
    }
    Ok(Cambio {
        respuesta: res,
        registro: Some(format!("Descarga las entregas de «{}»", t.titulo)),
    })
}

// Limpieza
/// Lo que hay en una carpeta, sin seguir enlaces.
fn dentro(ruta: &Path) -> Vec<(PathBuf, String, bool)> {
    let lista = std::fs::read_dir(ruta).into_iter().flatten().flatten();
    lista
        .filter_map(|x| {
            let nombre = x.file_name().into_string().ok()?;
            Some((x.path(), nombre, x.file_type().ok()?.is_dir()))
        })
        .collect()
}

/// Las carpetas de tareas que ya no están.
pub(super) fn sueltas(bd: &Connection) -> Result<(), Error> {
    let mut hay = bd.prepare("SELECT 1 FROM tareas WHERE id=?")?;
    for (ruta, id, es_carpeta) in dentro(&carpeta(bd)?) {
        if es_carpeta && !hay.exists([id])? {
            let _ = std::fs::remove_dir_all(ruta);
        }
    }
    Ok(())
}

/// Al arrancar, los restos de una caída: tareas borradas, entregas a medio copiar y subidas sin terminar.
pub(super) fn retomar(bd: &Connection) -> Result<(), Error> {
    let raiz = carpeta(bd)?;
    crear_carpeta(&raiz)?;
    sueltas(bd)?;
    let mut lotes = bd.prepare("SELECT 1 FROM tarea_para WHERE lote=?")?;
    let mut archivos = bd.prepare("SELECT 1 FROM tarea_archivos WHERE tarea=? AND archivo=?")?;
    for (ruta, id, _) in dentro(&raiz).into_iter().filter(|x| x.2) {
        for (lote, nombre, es_carpeta) in dentro(&ruta.join("entregas")) {
            if es_carpeta && !lotes.exists([nombre])? {
                let _ = std::fs::remove_dir_all(lote);
            }
        }
        for (archivo, nombre, es_carpeta) in dentro(&ruta.join("archivos")) {
            if !es_carpeta && !archivos.exists([&id, &nombre])? {
                let _ = std::fs::remove_file(archivo);
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    struct ArchivoTemp(PathBuf);
    impl ArchivoTemp {
        fn con(datos: &[u8]) -> (Self, File) {
            static N: AtomicU64 = AtomicU64::new(0);
            let ruta = std::env::temp_dir().join(format!(
                "pupitre_archivos_test_{}_{}",
                std::process::id(),
                N.fetch_add(1, Ordering::Relaxed)
            ));
            let mut f = File::options()
                .read(true)
                .write(true)
                .create_new(true)
                .open(&ruta)
                .expect("crear archivo temporal");
            f.write_all(datos).expect("escribir archivo temporal");
            (Self(ruta), f)
        }
    }
    impl Drop for ArchivoTemp {
        fn drop(&mut self) {
            let _ = std::fs::remove_file(&self.0);
        }
    }

    fn comprimir(datos: &[u8]) -> (Vec<u8>, u32) {
        let mut crc = Crc::new();
        crc.update(datos);
        let mut z = write::DeflateEncoder::new(Vec::new(), Compression::default());
        z.write_all(datos).expect("comprimir datos");
        (z.finish().expect("cerrar deflate"), crc.sum())
    }

    fn crear_lector<'a>(
        f: &'a File,
        comprimido: &'a [u8],
        queda: u64,
        esperado: u32,
    ) -> Lector<'a> {
        Lector {
            f,
            sitio: 0,
            comprimido: comprimido.len() as u64,
            queda,
            inflar: Some(Decompress::new(false)),
            otro: None,
            cola: vec![],
            crc: Crc::new(),
            esperado: u64::from(esperado),
            fin: false,
            sobra: vec![],
        }
    }

    #[test]
    fn lector_paso_acota_descompresion_final() {
        const TOTAL_CERO: usize = 64 * 1024;
        const QUEDA: u64 = 5000;
        const PASO: usize = 4096;

        let original = vec![0u8; TOTAL_CERO];
        let (comprimido, _) = comprimir(&original);
        let mut crc_prefijo = Crc::new();
        crc_prefijo.update(&original[..QUEDA as usize]);

        let (_tmp, f) = ArchivoTemp::con(&comprimido);
        let mut lector = crear_lector(&f, &comprimido, QUEDA, crc_prefijo.sum());

        let mut pasos = 0;
        while !lector.fin {
            let antes = lector.sobra.len();
            let tope = usize::try_from(lector.queda)
                .unwrap_or(usize::MAX)
                .min(PASO);
            assert!(lector.paso(PASO).is_ok(), "paso válido");
            let anadido = lector.sobra.len() - antes;
            assert!(anadido <= tope, "añadió {anadido} > tope {tope}");
            assert!(lector.sobra.len() as u64 <= QUEDA);
            pasos += 1;
            assert!(pasos <= 10, "demasiados pasos");
        }
        assert_eq!(lector.sobra.len() as u64, QUEDA);
        assert_eq!(lector.queda, 0);
        assert!(lector.fin);
    }

    #[test]
    fn lector_paso_no_corta_flujo_legitimo() {
        const TAMANO: usize = 20 * 1024;
        const PASO: usize = 4096;

        let original: Vec<u8> = (0..TAMANO).map(|i| ((i * 31 + 7) % 251) as u8).collect();
        let (comprimido, crc) = comprimir(&original);

        let (_tmp, f) = ArchivoTemp::con(&comprimido);
        let mut lector = crear_lector(&f, &comprimido, original.len() as u64, crc);

        let mut pasos = 0;
        while !lector.fin {
            let antes = lector.sobra.len();
            assert!(lector.paso(PASO).is_ok(), "paso válido");
            assert!(lector.sobra.len() - antes <= PASO);
            pasos += 1;
            assert!(pasos < 100, "demasiados pasos");
        }
        assert!(pasos > 1, "se esperaban varios pasos");
        assert_eq!(lector.sobra, original);
        assert_eq!(lector.queda, 0);
        assert!(lector.fin);
    }
}
