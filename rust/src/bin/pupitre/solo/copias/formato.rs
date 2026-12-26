//! Lo que hay dentro de una copia. Es un contrato con `vdi/copias.py`: lo escrito aquí se comprueba y se recupera allí, y al revés.
use super::{
    Fallo, Res,
    cifrado::{Cifra, Clave, Descifra},
    conflicto,
};
use rustix::fs::{Advice, OFlags, fadvise};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{
    fs::{DirBuilder, File, Metadata, OpenOptions},
    io::{self, Read, Write},
    os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    sync::atomic::{AtomicBool, Ordering},
};

const TROZO: usize = 1 << 20;

/// Lo que se avisa mientras dura un trabajo, y cuándo hay que dejarlo.
pub(crate) struct Marcha<'a> {
    pub(crate) corte: &'a AtomicBool,
    pub(crate) sigue: &'a (dyn Fn(u64) + Sync),
}
impl Marcha<'_> {
    pub(super) fn cortar(&self) -> Res<()> {
        if self.corte.load(Ordering::SeqCst) {
            return Err(Fallo::Parada);
        }
        Ok(())
    }
}

fn hexadecimal(h: Sha256) -> String {
    base16ct::lower::encode_string(&h.finalize())
}
pub(crate) fn crear(ruta: &Path) -> io::Result<File> {
    OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(ruta)
}
pub(super) fn crear_carpeta(ruta: &Path, padres: bool) -> io::Result<()> {
    DirBuilder::new().recursive(padres).mode(0o700).create(ruta)
}
/// Solo archivos normales: ni enlaces ni tuberías que alguien haya dejado en una carpeta de red.
fn normal(ruta: &Path) -> io::Result<Metadata> {
    Some(ruta.symlink_metadata()?)
        .filter(Metadata::is_file)
        .ok_or_else(raro)
}
fn raro() -> io::Error {
    io::Error::other("No es un archivo normal.")
}
pub(super) fn abrir(ruta: &Path) -> io::Result<File> {
    // Sin seguir enlaces, y sin quedarse esperando a quien escriba en una tubería.
    let f = OpenOptions::new()
        .read(true)
        .custom_flags((OFlags::NOFOLLOW | OFlags::NONBLOCK).bits() as i32)
        .open(ruta)?;
    if !f.metadata()?.is_file() {
        return Err(raro());
    }
    Ok(f)
}

// JSON como el de Python
/// El mismo texto que `json.dumps(v, sort_keys=True, ensure_ascii=ascii)`: de él sale la firma.
pub(crate) fn volcar(v: &Value, ascii: bool) -> String {
    let mut s = String::new();
    escribir(v, ascii, &mut s);
    s
}
fn escribir(v: &Value, ascii: bool, s: &mut String) {
    match v {
        Value::Array(l) => {
            s.push('[');
            for (n, x) in l.iter().enumerate() {
                s.push_str(if n > 0 { ", " } else { "" });
                escribir(x, ascii, s);
            }
            s.push(']');
        }
        Value::Object(o) => {
            let mut claves = o.iter().collect::<Vec<_>>();
            claves.sort_by_key(|x| x.0);
            s.push('{');
            for (n, (k, x)) in claves.into_iter().enumerate() {
                s.push_str(if n > 0 { ", " } else { "" });
                cadena(k, ascii, s);
                s.push_str(": ");
                escribir(x, ascii, s);
            }
            s.push('}');
        }
        Value::String(t) => cadena(t, ascii, s),
        Value::Number(n) if n.is_f64() => s.push_str(&decimal(n.as_f64().unwrap_or_default())),
        otro => s.push_str(&otro.to_string()),
    }
}
fn cadena(t: &str, ascii: bool, s: &mut String) {
    s.push('"');
    for c in t.chars() {
        match c {
            '"' => s.push_str("\\\""),
            '\\' => s.push_str("\\\\"),
            '\n' => s.push_str("\\n"),
            '\r' => s.push_str("\\r"),
            '\t' => s.push_str("\\t"),
            '\u{8}' => s.push_str("\\b"),
            '\u{c}' => s.push_str("\\f"),
            c if c < ' ' || ascii && c > '~' => {
                for u in c.encode_utf16(&mut [0; 2]) {
                    s.push_str(&format!("\\u{u:04x}"));
                }
            }
            c => s.push(c),
        }
    }
    s.push('"');
}
/// `repr` de un número decimal de Python: las cifras justas, y con exponente solo si es muy grande o muy pequeño.
fn decimal(n: f64) -> String {
    let t = format!("{n:e}");
    let (cifras, exp) = t.split_once('e').unwrap_or((&t, "0"));
    let exp = exp.parse::<i32>().unwrap_or_default();
    if (-4..16).contains(&exp) {
        let t = n.to_string();
        return if t.contains('.') { t } else { t + ".0" };
    }
    let signo = if exp < 0 { '-' } else { '+' };
    format!("{cifras}e{signo}{:02}", exp.abs())
}
pub(crate) fn firma(m: &Value) -> String {
    let mut m = m.clone();
    if let Some(o) = m.as_object_mut() {
        o.remove("firma");
    }
    hexadecimal(Sha256::new_with_prefix(volcar(&m, true)))
}

// Archivos comprimidos
#[derive(Clone, Serialize, Deserialize)]
pub(crate) struct Archivo {
    pub(crate) archivo: String,
    pub(super) bytes: u64,
    pub(super) sha256: String,
    pub(crate) largo: u64,
    pub(crate) sha256_dentro: String,
}
struct Cuenta<W> {
    f: W,
    h: Sha256,
    n: u64,
}
impl<W: Write> Write for Cuenta<W> {
    fn write(&mut self, dato: &[u8]) -> io::Result<usize> {
        let n = self.f.write(dato)?;
        self.h.update(&dato[..n]);
        self.n += n as u64;
        Ok(n)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.f.flush()
    }
}
/// Comprime en un archivo nuevo y apunta la huella de lo que entra y la de lo que sale.
pub(crate) struct Escribe {
    nombre: String,
    dentro: Cuenta<zstd::stream::write::Encoder<'static, Cifra<Cuenta<File>>>>,
}
impl Escribe {
    pub(crate) fn nuevo(carpeta: &Path, nombre: String, clave: Option<&Clave>) -> io::Result<Self> {
        let cuenta = |f| Cuenta {
            f,
            h: Sha256::new(),
            n: 0,
        };
        let f = Cifra::nuevo(cuenta(crear(&carpeta.join(&nombre))?), clave)?;
        let mut z = zstd::stream::write::Encoder::new(f, 3)?;
        z.multithread(4)?;
        Ok(Self {
            nombre,
            dentro: Cuenta {
                f: z,
                h: Sha256::new(),
                n: 0,
            },
        })
    }
    pub(crate) fn cerrar(self) -> io::Result<Archivo> {
        let fuera = self.dentro.f.finish()?.cerrar()?;
        fuera.f.sync_all()?;
        // Se suelta de la memoria para que la comprobación lo lea del disco de verdad.
        let _ = fadvise(&fuera.f, 0, None, Advice::DontNeed);
        Ok(Archivo {
            archivo: self.nombre,
            bytes: fuera.n,
            sha256: hexadecimal(fuera.h),
            largo: self.dentro.n,
            sha256_dentro: hexadecimal(self.dentro.h),
        })
    }
}
impl Write for Escribe {
    fn write(&mut self, dato: &[u8]) -> io::Result<usize> {
        self.dentro.write(dato)
    }
    fn flush(&mut self) -> io::Result<()> {
        self.dentro.flush()
    }
}
/// Contenido descomprimido. El final solo llega si la huella coincide: quien lo use no debe dar nada por bueno hasta agotarlo.
pub(crate) struct Lee<'a> {
    z: zstd::stream::read::Decoder<'static, io::BufReader<Descifra<File>>>,
    ficha: &'a Archivo,
    marcha: &'a Marcha<'a>,
    h: Sha256,
    n: u64,
}
impl<'a> Lee<'a> {
    pub(crate) fn nuevo(
        carpeta: &Path,
        ficha: &'a Archivo,
        marcha: &'a Marcha<'a>,
        clave: Option<&Clave>,
    ) -> io::Result<Self> {
        let danado = || {
            io::Error::other(Fallo::conflicto(format!(
                "El archivo {} de la copia está dañado.",
                ficha.archivo
            )))
        };
        let f =
            Descifra::nuevo(abrir(&carpeta.join(&ficha.archivo))?, clave).map_err(|e| {
                match e.kind() {
                    io::ErrorKind::InvalidData | io::ErrorKind::UnexpectedEof => danado(),
                    _ => e,
                }
            })?;
        Ok(Self {
            z: zstd::stream::read::Decoder::new(f)?,
            ficha,
            marcha,
            h: Sha256::new(),
            n: 0,
        })
    }
}
impl Read for Lee<'_> {
    fn read(&mut self, hueco: &mut [u8]) -> io::Result<usize> {
        self.marcha.cortar().map_err(io::Error::other)?;
        let danado = || {
            io::Error::other(Fallo::conflicto(format!(
                "El archivo {} de la copia está dañado.",
                self.ficha.archivo
            )))
        };
        let n = self.z.read(hueco).map_err(|_| danado())?;
        self.h.update(&hueco[..n]);
        self.n += n as u64;
        // Se corta en cuanto pasa del tamaño apuntado: un archivo malicioso no debe llenar el disco.
        if self.n > self.ficha.largo
            || n == 0
                && !hueco.is_empty()
                && (self.n != self.ficha.largo
                    || hexadecimal(self.h.clone()) != self.ficha.sha256_dentro)
        {
            return Err(danado());
        }
        (self.marcha.sigue)(n as u64);
        Ok(n)
    }
}

fn huella(ruta: &Path, marcha: &Marcha<'_>) -> Res<String> {
    let (mut f, mut h, mut b) = (abrir(ruta)?, Sha256::new(), vec![0; TROZO]);
    loop {
        marcha.cortar()?;
        let n = f.read(&mut b)?;
        if n == 0 {
            return Ok(hexadecimal(h));
        }
        h.update(&b[..n]);
        (marcha.sigue)(n as u64);
    }
}
pub(super) fn sano(carpeta: &Path, ficha: &Archivo, marcha: &Marcha<'_>) -> Res<bool> {
    match huella(&carpeta.join(&ficha.archivo), marcha) {
        Ok(h) => Ok(h == ficha.sha256),
        Err(Fallo::Parada) => Err(Fallo::Parada),
        Err(_) => Ok(false),
    }
}

// Manifiesto
#[derive(Clone, Serialize, Deserialize)]
pub(crate) struct Disco {
    pub(crate) volumen: String,
    pub(crate) nombre: String,
    pub(super) como: String,
    pub(crate) capacidad: i64,
    pub(crate) base: Option<String>,
    pub(super) sello: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(super) congelado: Option<bool>,
    #[serde(flatten)]
    pub(crate) archivo: Archivo,
}
#[derive(Clone, Serialize, Deserialize)]
pub(crate) struct Saltado {
    pub(super) volumen: String,
    pub(crate) nombre: String,
    pub(crate) motivo: String,
}
#[derive(Clone, Serialize, Deserialize)]
pub(super) struct Escritorio {
    pub(super) id: String,
    pub(super) nombre: String,
    pub(super) usuario: String,
    pub(super) dueno_nombre: String,
    pub(super) estado: String,
    pub(super) volumen: String,
}
/// Con qué clave está cifrada una copia. Las cifradas son de otro formato: quien no sepa leerlas las rechaza enteras.
#[derive(Clone, Serialize, Deserialize)]
pub(crate) struct Cifrado {
    pub(crate) id: String,
    pub(crate) sal: String,
    #[serde(default)]
    sello: String,
}
#[derive(Clone, Serialize, Deserialize)]
pub(crate) struct Manifiesto {
    pub(super) formato: i64,
    pub(super) cuando: f64,
    pub(super) quien: String,
    pub(crate) prefijo: String,
    pub(crate) discos: Vec<Disco>,
    pub(crate) saltados: Vec<Saltado>,
    pub(super) escritorios: Vec<Escritorio>,
    pub(crate) base: Archivo,
    pub(crate) datos: Archivo,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub(crate) cifrado: Option<Cifrado>,
}
impl Manifiesto {
    pub(crate) fn archivos(&self) -> impl Iterator<Item = &Archivo> {
        [&self.base, &self.datos]
            .into_iter()
            .chain(self.discos.iter().map(|d| &d.archivo))
    }
    fn sello(&self, clave: &Clave) -> Res<String> {
        let mut v = serde_json::to_value(self)?;
        if let Some(o) = v["cifrado"].as_object_mut() {
            o.remove("sello");
        }
        Ok(clave.sello(volcar(&v, true).as_bytes()))
    }
    /// Se llama al final, con todo lo demás ya puesto.
    pub(crate) fn sellar(&mut self, clave: &Clave) -> Res<()> {
        self.formato = 2;
        self.cifrado = Some(Cifrado {
            id: clave.id(),
            sal: base16ct::lower::encode_string(&clave.sal),
            sello: String::new(),
        });
        let sello = self.sello(clave)?;
        if let Some(c) = &mut self.cifrado {
            c.sello = sello;
        }
        Ok(())
    }
    /// ¿Es de esta clave y nadie ha cambiado el manifiesto?
    pub(crate) fn sellado_con(&self, clave: &Clave) -> Res<bool> {
        let Some(c) = &self.cifrado else {
            return Ok(false);
        };
        Ok(c.id == clave.id() && c.sello == self.sello(clave)?)
    }
    pub(super) fn disco(&self, volumen: &str) -> Option<&Disco> {
        self.discos.iter().find(|d| d.volumen == volumen)
    }
    pub(crate) fn escribir(&self, carpeta: &Path) -> Res<()> {
        let mut v = serde_json::to_value(self)?;
        v["firma"] = firma(&v).into();
        let mut f = crear(&carpeta.join("manifiesto.json"))?;
        f.write_all(volcar(&v, false).as_bytes())?;
        f.sync_all()?;
        Ok(())
    }
    pub(crate) fn leer(carpeta: &Path) -> Res<Self> {
        Self::entender(carpeta).ok_or_else(|| {
            Fallo::conflicto(format!(
                "La copia {} está dañada: no se entiende su manifiesto.",
                nombre(carpeta)
            ))
        })
    }
    fn entender(carpeta: &Path) -> Option<Self> {
        let mut s = String::new();
        abrir(&carpeta.join("manifiesto.json"))
            .ok()?
            .take(64 << 20)
            .read_to_string(&mut s)
            .ok()?;
        let v = serde_json::from_str::<Value>(&s).ok()?;
        if v["firma"].as_str()? != firma(&v) {
            return None;
        }
        let m = serde_json::from_value::<Self>(v).ok()?;
        (m.formato == if m.cifrado.is_some() { 2 } else { 1 }
            && m.archivos().all(|a| dentro(&a.archivo))
            && m.discos.iter().all(|d| volumen(&d.volumen)))
        .then_some(m)
    }
}
pub(crate) fn nombre(ruta: &Path) -> String {
    ruta.file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .into_owned()
}
/// Un nombre suelto: la firma no es un secreto, así que un manifiesto ajeno podría señalar fuera de su carpeta.
fn dentro(archivo: &str) -> bool {
    !matches!(archivo, "" | "." | "..") && !archivo.contains(['/', '\0'])
}
pub(super) fn volumen(s: &str) -> bool {
    (2..=121).contains(&s.len())
        && s.starts_with(|c: char| c.is_ascii_lowercase() || c.is_ascii_digit())
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}
/// copia-AAAAMMDD-HHMMSS
pub(super) fn es_copia(s: &str) -> bool {
    s.strip_prefix("copia-").is_some_and(|s| {
        s.len() == 15
            && s.bytes().enumerate().all(|(i, b)| {
                if i == 8 {
                    b == b'-'
                } else {
                    b.is_ascii_digit()
                }
            })
    })
}
pub(super) fn a_medias(carpeta: &Path, copia: &str) -> PathBuf {
    carpeta.join(format!(".{copia}.a-medias"))
}
/// Las copias de una carpeta, primero la última.
pub(crate) fn todas(carpeta: &Path) -> io::Result<Vec<PathBuf>> {
    let mut l = Vec::new();
    for x in carpeta.read_dir()? {
        let x = x?;
        if x.file_name().to_str().is_some_and(es_copia) && x.file_type()?.is_dir() {
            l.push(x.path());
        }
    }
    l.sort();
    l.reverse();
    Ok(l)
}
/// (lo que hay dentro, lo que se recuperaría al borrarla): lo enlazado con otras copias no se recupera.
pub(crate) fn tamano(carpeta: &Path, m: &Manifiesto) -> (u64, u64) {
    let (mut total, mut propio) = (0, 0);
    for a in m.archivos() {
        if let Ok(x) = normal(&carpeta.join(&a.archivo)) {
            total += x.len();
            propio += if x.nlink() == 1 { x.len() } else { 0 };
        }
    }
    (total, propio)
}
/// ¿Están todos sus archivos, con su tamaño? No los relee.
pub(super) fn entera(carpeta: &Path, m: &Manifiesto) -> bool {
    m.archivos()
        .all(|a| normal(&carpeta.join(&a.archivo)).is_ok_and(|x| x.len() == a.bytes))
}
/// Relee la copia y compara huellas. Devuelve los archivos que están mal.
pub(crate) fn comprobar<'a>(
    carpeta: &Path,
    archivos: impl Iterator<Item = &'a Archivo>,
    marcha: &Marcha<'_>,
) -> Res<Vec<String>> {
    let mut mal = Vec::new();
    for a in archivos {
        if !sano(carpeta, a, marcha)? {
            mal.push(a.archivo.clone());
        }
    }
    Ok(mal)
}
/// Primero deja de llamarse copia: borrada a medias no puede parecer una buena.
pub(super) fn apartar(copia: &Path) -> Res<PathBuf> {
    let (n, padre) = (nombre(copia), copia.parent());
    let Some(padre) = padre.filter(|_| es_copia(&n)) else {
        return conflicto("Eso no es una copia.");
    };
    if !copia.symlink_metadata()?.is_dir() {
        return conflicto("Eso no es una copia.");
    }
    let fuera = a_medias(padre, &n);
    std::fs::rename(copia, &fuera)?;
    Ok(fuera)
}

#[test]
fn escribe_como_python() {
    // Lo mismo que json.dumps(…, sort_keys=True)
    let v: Value = serde_json::from_str(
        r#"{"b":[1,-2,1.0,1700000000.25,1e16,1.5e-7,0.0001,123456789012345680.0,-0.0],"a":{"ñ":"«😀»\u007f\u0001\n\"\\/","B":null},"c":true}"#,
    )
    .unwrap_or_default();
    assert_eq!(
        volcar(&v, true),
        r#"{"a": {"B": null, "\u00f1": "\u00ab\ud83d\ude00\u00bb\u007f\u0001\n\"\\/"}, "b": [1, -2, 1.0, 1700000000.25, 1e+16, 1.5e-07, 0.0001, 1.2345678901234568e+17, -0.0], "c": true}"#
    );
    assert!(es_copia("copia-20260101-000000") && !es_copia("copia-20260101-00000x"));
    for s in ["", "..", "a/b", "/etc/passwd"] {
        assert!(!dentro(s) && !volumen(s));
    }
}
