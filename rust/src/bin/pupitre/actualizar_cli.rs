//! Cambio de versión con vuelta atrás: `pupitre actualizar`.
//! Sigue a `vdi/actualizar.py`: argumentos, mensajes, bloqueo, `.estado.json`,
//! `historial.json`, extracción segura de `.tar.gz`/`.zip`, copia de base y vuelta atrás.
use crate::Error;
use chrono::{DateTime, Local};
use flate2::read::GzDecoder;
use rusqlite::{Connection, OpenFlags, OptionalExtension, backup};
use rustix::fs::{CWD, FlockOperation, RenameFlags, flock, renameat_with};
use serde_json::{Value, json};
use std::{
    collections::HashSet,
    env,
    fs::{self, DirBuilder, File, OpenOptions},
    io::{self, BufRead, IsTerminal, Read, Write},
    os::unix::{
        fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt, symlink},
        process::CommandExt,
    },
    path::{Component, Path, PathBuf},
    process::{Command, Output, Stdio},
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

const AYUDA: &str = "\
Uso: bash actualizar.sh [<carpeta o archivo .tar.gz / .zip>]   pone esa versión (sin nada, la de esta carpeta)
     bash actualizar.sh --volver                               vuelve a la guardada más reciente
     bash actualizar.sh --lista                                qué hay instalado y guardado
Opciones:
  --si                 no preguntar (se niega si hay alguien usando un escritorio)
  --con-gente          con --si, seguir aunque haya alguien usando un escritorio
  --perder-lo-nuevo    con --si y --volver, aceptar que se pierda lo hecho desde entonces si hace falta la base antigua
  --carpeta <ruta>     dónde está instalado (normalmente ~/vdi)
  --servicio <nombre>  servicio de systemd (normalmente vdi-portal)";

const CONSERVAR: usize = 3;
const MIB: u64 = 1024 * 1024;
const SIN_NUMERO: &str = "sin número";
const MAX_ARCHIVO: u64 = 1024 * MIB;

struct Alto(String);
struct NoVa(String);

enum FalloCambio {
    NoVa(String),
    Otro(String),
}

#[derive(Debug, Clone, PartialEq, Eq)]
struct Opciones {
    carpeta: String,
    servicio: String,
    si: bool,
    con_gente: bool,
    perder: bool,
    volver: bool,
    lista: bool,
    origen: Option<String>,
    ensayo: Option<String>,
}

fn di(msg: &str) {
    let mut out = io::stdout().lock();
    let _ = writeln!(out, "{msg}");
    let _ = out.flush();
}

fn ahora() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

fn fecha(t: f64) -> String {
    let secs = t.floor() as i64;
    let nanos = ((t - t.floor()) * 1e9).clamp(0.0, 999_999_999.0) as u32;
    DateTime::from_timestamp(secs, nanos)
        .map(|dt| {
            dt.with_timezone(&Local)
                .format("%d/%m/%Y a las %H:%M")
                .to_string()
        })
        .unwrap_or_else(|| "01/01/1970 a las 00:00".to_string())
}

fn sello_carpeta() -> String {
    Local::now().format("%Y%m%d-%H%M%S").to_string()
}

fn cola(t: &str, n: usize) -> String {
    let lineas: Vec<&str> = t.trim().lines().collect();
    let inicio = lineas.len().saturating_sub(n);
    lineas[inicio..]
        .iter()
        .map(|l| {
            let recorte: String = l.chars().take(300).collect();
            format!("    {recorte}")
        })
        .collect::<Vec<_>>()
        .join("\n")
}

fn es_root() -> bool {
    let Ok(texto) = fs::read_to_string("/proc/self/status") else {
        return false;
    };
    for linea in texto.lines() {
        if let Some(resto) = linea.strip_prefix("Uid:") {
            if let Some(euid) = resto.split_whitespace().nth(1) {
                return euid == "0";
            }
        }
    }
    false
}

fn expandir_home(ruta: &str) -> PathBuf {
    if let Some(resto) = ruta.strip_prefix("~/") {
        if let Some(home) = env::var_os("HOME") {
            return PathBuf::from(home).join(resto);
        }
    } else if ruta == "~"
        && let Some(home) = env::var_os("HOME")
    {
        return PathBuf::from(home);
    }
    PathBuf::from(ruta)
}

fn servicio_valido(nombre: &str) -> bool {
    (1..=60).contains(&nombre.len())
        && nombre
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'@' | b'-'))
}

fn parsear_args(
    args: &[String],
    pupitre_env: Option<&str>,
    home_env: Option<&str>,
    servicio_env: Option<&str>,
) -> Result<Opciones, String> {
    let carpeta_def = pupitre_env
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .unwrap_or_else(|| {
            home_env
                .map(|h| Path::new(h).join("vdi").to_string_lossy().into_owned())
                .unwrap_or_else(|| "vdi".to_string())
        });
    let servicio_def = servicio_env
        .filter(|s| !s.is_empty())
        .unwrap_or("vdi-portal")
        .to_string();

    let mut op = Opciones {
        carpeta: carpeta_def,
        servicio: servicio_def,
        si: false,
        con_gente: false,
        perder: false,
        volver: false,
        lista: false,
        origen: None,
        ensayo: None,
    };

    let mut i = 0;
    while i < args.len() {
        let k = args[i].as_str();
        match k {
            "--ensayo" if i + 1 < args.len() => {
                op.ensayo = Some(args[i + 1].clone());
                return Ok(op);
            }
            "--carpeta" if i + 1 < args.len() => {
                op.carpeta = args[i + 1].clone();
                i += 2;
            }
            "--servicio" if i + 1 < args.len() => {
                op.servicio = args[i + 1].clone();
                i += 2;
            }
            "--si" => {
                op.si = true;
                i += 1;
            }
            "--con-gente" => {
                op.con_gente = true;
                i += 1;
            }
            "--perder-lo-nuevo" => {
                op.perder = true;
                i += 1;
            }
            "--volver" => {
                op.volver = true;
                i += 1;
            }
            "--lista" => {
                op.lista = true;
                i += 1;
            }
            "--ayuda" | "-h" => return Err(AYUDA.to_string()),
            _ if k.starts_with('-') || op.origen.is_some() => return Err(AYUDA.to_string()),
            _ => {
                op.origen = Some(k.to_string());
                i += 1;
            }
        }
    }
    Ok(op)
}

fn escribir_json(ruta: &Path, dato: &Value) -> Result<(), Error> {
    let nombre_nuevo = format!(
        "{}.nuevo",
        ruta.file_name()
            .and_then(|n| n.to_str())
            .ok_or("Ruta no válida.")?
    );
    let tmp = ruta.with_file_name(nombre_nuevo);
    let contenido = serde_json::to_string_pretty(dato)?;
    let mut f = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&tmp)?;
    f.write_all(contenido.as_bytes())?;
    f.flush()?;
    f.sync_all()?;
    drop(f);
    fs::rename(&tmp, ruta)?;
    Ok(())
}

fn leer_json(ruta: &Path) -> Option<Value> {
    let texto = fs::read_to_string(ruta).ok()?;
    serde_json::from_str(&texto).ok()
}

fn canjear(a: &Path, b: &Path) -> Result<(), Error> {
    renameat_with(CWD, a, CWD, b, RenameFlags::EXCHANGE)
        .map_err(|_| format!("no se han podido cambiar {} y {}", a.display(), b.display()).into())
}

fn version_de(carpeta: &Path) -> (String, i64) {
    let Ok(texto) = fs::read_to_string(carpeta.join("vdi/version.py")) else {
        return (SIN_NUMERO.to_string(), 2);
    };
    let mut version = None;
    let mut esquema = None;
    for linea in texto.lines() {
        if version.is_none()
            && let Some(resto) = linea.strip_prefix("VERSION = \"")
            && let Some((v, _)) = resto.split_once('"')
            && (1..=30).contains(&v.len())
            && v.bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'+' | b'-'))
        {
            version = Some(v.to_string());
        }
        if esquema.is_none()
            && let Some(resto) = linea.strip_prefix("ESQUEMA = ")
        {
            let digitos: String = resto.chars().take_while(|c| c.is_ascii_digit()).collect();
            if !digitos.is_empty()
                && let Ok(n) = digitos.parse::<i64>()
            {
                esquema = Some(n);
            }
        }
    }
    match (version, esquema) {
        (Some(v), Some(n)) => (v, n),
        _ => (SIN_NUMERO.to_string(), 2),
    }
}

fn partes_de(v: &str) -> Vec<u64> {
    if v == SIN_NUMERO {
        return vec![0];
    }
    let mut res = Vec::new();
    let mut actual = String::new();
    for c in v.chars() {
        if c.is_ascii_digit() {
            actual.push(c);
        } else if !actual.is_empty() {
            if let Ok(n) = actual.parse::<u64>() {
                res.push(n);
            }
            actual.clear();
        }
    }
    if !actual.is_empty()
        && let Ok(n) = actual.parse::<u64>()
    {
        res.push(n);
    }
    res
}

fn tamano(dir: &Path) -> u64 {
    let mut total = 0u64;
    let Ok(entradas) = fs::read_dir(dir) else {
        return 0;
    };
    for e in entradas.flatten() {
        let p = e.path();
        let Ok(m) = fs::symlink_metadata(&p) else {
            continue;
        };
        if m.is_dir() {
            total = total.saturating_add(tamano(&p));
        } else {
            total = total.saturating_add(m.len());
        }
    }
    total
}

fn requisitos(dir: &Path) -> Option<Vec<String>> {
    let texto = fs::read_to_string(dir.join("requisitos.txt")).ok()?;
    let mut lista: Vec<String> = texto
        .lines()
        .map(|l| l.split('#').next().unwrap_or("").trim().to_string())
        .filter(|l| !l.is_empty())
        .collect();
    lista.sort();
    Some(lista)
}

fn novnc(dir: &Path) -> Option<String> {
    let texto = fs::read_to_string(dir.join("instalar.sh")).ok()?;
    let pos = texto.find("novnc-")?;
    let resto = &texto[pos + 6..];
    let fin = resto.find(".tgz")?;
    let ver = &resto[..fin];
    if !ver.is_empty() && ver.bytes().all(|b| b.is_ascii_digit() || b == b'.') {
        Some(ver.to_string())
    } else {
        None
    }
}

fn solo_leer(base: &Path) -> Result<Connection, Error> {
    Ok(Connection::open_with_flags(
        base,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?)
}

fn copiar_base(origen: &Path, destino: &Path) -> Result<(), Error> {
    let _ = fs::remove_file(destino);
    drop(
        OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(destino)?,
    );
    let orig = solo_leer(origen)?;
    let mut dest = Connection::open(destino)?;
    {
        let b = backup::Backup::new(&orig, &mut dest)?;
        b.run_to_completion(100, Duration::from_millis(5), None)?;
    }
    dest.execute_batch("PRAGMA journal_mode=DELETE;")?;
    let ok: String = dest.query_row("PRAGMA integrity_check", [], |r| r.get(0))?;
    if ok != "ok" {
        return Err(
            "La base de datos del portal está dañada. Antes de actualizar, recupera una copia de seguridad."
                .into(),
        );
    }
    drop(dest);
    File::open(destino)?.sync_all()?;
    Ok(())
}

fn ignorado(nombre: &str) -> bool {
    matches!(nombre, ".git" | "__pycache__" | "fotos" | "datos")
        || nombre.ends_with(".pyc")
        || nombre.ends_with(".qcow2")
        || nombre.ends_with(".iso")
}

fn copiar_arbol(origen: &Path, destino: &Path, filtrar: bool) -> Result<(), Error> {
    fs::create_dir_all(destino)?;
    for entrada in fs::read_dir(origen)? {
        let entrada = entrada?;
        let nombre = entrada.file_name();
        let nombre_str = nombre.to_string_lossy();
        if filtrar && ignorado(&nombre_str) {
            continue;
        }
        let src = entrada.path();
        let dst = destino.join(&nombre);
        let meta = fs::symlink_metadata(&src)?;
        if meta.file_type().is_symlink() {
            let objetivo = fs::read_link(&src)?;
            symlink(objetivo, &dst)?;
        } else if meta.is_dir() {
            copiar_arbol(&src, &dst, filtrar)?;
        } else if meta.is_file() {
            fs::copy(&src, &dst)?;
        }
    }
    Ok(())
}

fn mkdir_privado(ruta: &Path) -> Result<(), Error> {
    DirBuilder::new().recursive(true).mode(0o700).create(ruta)?;
    Ok(())
}

fn ruta_relativa_segura(texto: &str) -> Option<PathBuf> {
    if texto.is_empty() || texto.contains('\0') || texto.contains('\\') {
        return None;
    }
    let ruta = Path::new(texto);
    if ruta.is_absolute() {
        return None;
    }
    let mut limpia = PathBuf::new();
    for comp in ruta.components() {
        match comp {
            Component::CurDir => {}
            Component::Normal(c) => limpia.push(c),
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => return None,
        }
    }
    Some(limpia)
}

fn sin_enlaces_en_ruta(raiz_canon: &Path, rel: &Path) -> bool {
    let mut actual = raiz_canon.to_path_buf();
    for comp in rel.components() {
        if let Component::Normal(c) = comp {
            actual.push(c);
            if let Ok(meta) = fs::symlink_metadata(&actual)
                && meta.file_type().is_symlink()
            {
                return false;
            }
        }
    }
    true
}

fn destino_enlace_seguro(raiz_canon: &Path, ruta_archivo: &Path, objetivo: &str) -> bool {
    if objetivo.is_empty() || objetivo.contains('\0') || Path::new(objetivo).is_absolute() {
        return false;
    }
    let Some(padre) = ruta_archivo.parent() else {
        return false;
    };
    let mut actual = padre.to_path_buf();
    for comp in Path::new(objetivo).components() {
        match comp {
            Component::CurDir => {}
            Component::Normal(c) => {
                actual.push(c);
                if !actual.starts_with(raiz_canon) {
                    return false;
                }
                if let Ok(meta) = fs::symlink_metadata(&actual)
                    && meta.file_type().is_symlink()
                {
                    return false;
                }
            }
            Component::ParentDir => {
                if !actual.pop() || !actual.starts_with(raiz_canon) {
                    return false;
                }
            }
            Component::RootDir | Component::Prefix(_) => return false,
        }
    }
    actual.starts_with(raiz_canon)
}

#[derive(Default)]
struct Pax {
    path: Option<String>,
    linkpath: Option<String>,
    size: Option<u64>,
}

fn leer_pax(datos: &[u8]) -> Option<Pax> {
    let mut pax = Pax::default();
    let mut pos = 0;
    while pos < datos.len() {
        let resto = &datos[pos..];
        let sep = resto.iter().position(|&b| b == b' ')?;
        let len_str = std::str::from_utf8(&resto[..sep]).ok()?;
        let len: usize = len_str.parse().ok()?;
        if len <= sep + 2 || len > resto.len() {
            return None;
        }
        let registro = &resto[sep + 1..len];
        if !registro.ends_with(b"\n") {
            return None;
        }
        let par = &registro[..registro.len() - 1];
        if let Some(eq) = par.iter().position(|&b| b == b'=') {
            let clave = &par[..eq];
            let valor = &par[eq + 1..];
            match clave {
                b"path" => pax.path = Some(String::from_utf8(valor.to_vec()).ok()?),
                b"linkpath" => pax.linkpath = Some(String::from_utf8(valor.to_vec()).ok()?),
                b"size" => {
                    let s = std::str::from_utf8(valor).ok()?;
                    pax.size = Some(s.parse::<u64>().ok()?);
                }
                _ => {}
            }
        }
        pos += len;
    }
    Some(pax)
}

fn leer_octal(campo: &[u8]) -> u64 {
    let s = campo
        .iter()
        .take_while(|&&b| b != 0)
        .copied()
        .collect::<Vec<_>>();
    let texto = String::from_utf8_lossy(&s);
    let limpio = texto.trim();
    if limpio.is_empty() {
        0
    } else {
        u64::from_str_radix(limpio, 8).unwrap_or(0)
    }
}

fn leer_cstr(campo: &[u8]) -> String {
    let fin = campo.iter().position(|&b| b == 0).unwrap_or(campo.len());
    String::from_utf8_lossy(&campo[..fin]).into_owned()
}

fn extraer_tar_gz(origen: &Path, destino: &Path) -> Result<(), Alto> {
    fs::create_dir_all(destino).map_err(|_| err_archivo(origen))?;
    let raiz = fs::canonicalize(destino).map_err(|_| err_archivo(origen))?;
    let archivo = File::open(origen).map_err(|_| err_archivo(origen))?;
    let mut lector = GzDecoder::new(archivo);
    let mut total = 0u64;
    let mut cabecera = [0u8; 512];
    let mut nombre_largo: Option<String> = None;
    let mut enlace_largo: Option<String> = None;
    let mut pax: Option<Pax> = None;

    loop {
        // Solo un final limpio acaba el archivo: una descarga cortada da error al descomprimir.
        let leidos = lector
            .read(&mut cabecera)
            .map_err(|_| err_archivo(origen))?;
        if leidos == 0 {
            break;
        }
        lector
            .read_exact(&mut cabecera[leidos..])
            .map_err(|_| err_archivo(origen))?;
        if cabecera.iter().all(|&b| b == 0) {
            break;
        }
        let tam = leer_octal(&cabecera[124..136]);
        let tipo = cabecera[156];
        let relleno = (512 - (tam % 512)) % 512;

        if tipo == b'g' {
            let saltar = tam
                .checked_add(relleno)
                .ok_or_else(|| err_archivo(origen))?;
            io::copy(&mut (&mut lector).take(saltar), &mut io::sink())
                .map_err(|_| err_archivo(origen))?;
            continue;
        }
        if tipo == b'x' {
            if tam > 1024 * 1024 {
                return Err(err_archivo(origen));
            }
            let mut buf = vec![0u8; tam as usize];
            lector
                .read_exact(&mut buf)
                .map_err(|_| err_archivo(origen))?;
            if relleno > 0 {
                io::copy(&mut (&mut lector).take(relleno), &mut io::sink())
                    .map_err(|_| err_archivo(origen))?;
            }
            let parsed = leer_pax(&buf).ok_or_else(|| err_archivo(origen))?;
            pax = Some(parsed);
            continue;
        }

        if tipo == b'L' || tipo == b'K' {
            if tam > 1024 * 1024 {
                return Err(err_archivo(origen));
            }
            let mut buf = vec![0u8; tam as usize];
            lector
                .read_exact(&mut buf)
                .map_err(|_| err_archivo(origen))?;
            if relleno > 0 {
                io::copy(&mut (&mut lector).take(relleno), &mut io::sink())
                    .map_err(|_| err_archivo(origen))?;
            }
            let s = leer_cstr(&buf);
            if tipo == b'L' {
                nombre_largo = Some(s);
            } else {
                enlace_largo = Some(s);
            }
            continue;
        }

        let pax_actual = pax.take().unwrap_or_default();
        let tam = pax_actual.size.unwrap_or(tam);
        let relleno = (512 - (tam % 512)) % 512;
        let largo_n = nombre_largo.take();
        let largo_e = enlace_largo.take();
        let nombre_crudo = pax_actual.path.or(largo_n).unwrap_or_else(|| {
            let base = leer_cstr(&cabecera[0..100]);
            let prefijo = leer_cstr(&cabecera[345..500]);
            if prefijo.is_empty() {
                base
            } else {
                format!("{prefijo}/{base}")
            }
        });
        let enlace_crudo = pax_actual
            .linkpath
            .or(largo_e)
            .unwrap_or_else(|| leer_cstr(&cabecera[157..257]));

        let Some(rel) = ruta_relativa_segura(&nombre_crudo) else {
            return Err(err_archivo(origen));
        };
        total = total.saturating_add(tam);
        if total > MAX_ARCHIVO {
            return Err(Alto(
                "Ese archivo es demasiado grande para ser una versión de Pupitre.".into(),
            ));
        }

        let err_enlace = || {
            Alto("El archivo contiene un enlace simbólico inseguro. No se ha cambiado nada.".into())
        };
        let dest = raiz.join(&rel);
        match tipo {
            b'5' => {
                if !sin_enlaces_en_ruta(&raiz, &rel) {
                    return Err(err_enlace());
                }
                fs::create_dir_all(&dest).map_err(|_| err_archivo(origen))?;
            }
            b'0' | 0 => {
                if !sin_enlaces_en_ruta(&raiz, &rel) {
                    return Err(err_enlace());
                }
                if let Some(padre) = dest.parent() {
                    fs::create_dir_all(padre).map_err(|_| err_archivo(origen))?;
                }
                let mut f = File::create(&dest).map_err(|_| err_archivo(origen))?;
                let mut contenido = (&mut lector).take(tam);
                io::copy(&mut contenido, &mut f).map_err(|_| err_archivo(origen))?;
                if contenido.limit() != 0 {
                    return Err(err_archivo(origen));
                }
                // Como `filter="data"`: solo escribe quien instala, y siempre puede.
                let mut modo = (leer_octal(&cabecera[100..108]) as u32) & 0o755 | 0o600;
                if modo & 0o100 == 0 {
                    modo &= !0o111;
                }
                fs::set_permissions(&dest, fs::Permissions::from_mode(modo))
                    .map_err(|_| err_archivo(origen))?;
            }
            b'2' => {
                if let Some(rel_padre) = rel.parent()
                    && !sin_enlaces_en_ruta(&raiz, rel_padre)
                {
                    return Err(err_enlace());
                }
                if !destino_enlace_seguro(&raiz, &dest, &enlace_crudo) {
                    return Err(err_enlace());
                }
                if let Some(padre) = dest.parent() {
                    fs::create_dir_all(padre).map_err(|_| err_archivo(origen))?;
                }
                let _ = fs::remove_file(&dest);
                symlink(&enlace_crudo, &dest).map_err(|_| err_archivo(origen))?;
            }
            _ => {
                // Rechaza enlaces duros, dispositivos y FIFOs.
                return Err(err_archivo(origen));
            }
        }
        if relleno > 0 {
            io::copy(&mut (&mut lector).take(relleno), &mut io::sink())
                .map_err(|_| err_archivo(origen))?;
        }
    }
    Ok(())
}

fn es_zip(origen: &Path) -> bool {
    let Ok(mut f) = File::open(origen) else {
        return false;
    };
    let mut firma = [0u8; 4];
    f.read_exact(&mut firma).is_ok()
        && matches!(&firma, b"PK\x03\x04" | b"PK\x05\x06" | b"PK\x07\x08")
}

fn extraer_zip(origen: &Path, destino: &Path) -> Result<(), Alto> {
    fs::create_dir_all(destino).map_err(|_| err_archivo(origen))?;
    const SCRIPT: &str = "\
import os, pathlib, sys, zipfile
orig, dest = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]).resolve()
max_bytes = int(sys.argv[3])
with zipfile.ZipFile(orig) as z:
    infos = z.infolist()
    if sum(i.file_size for i in infos) > max_bytes:
        sys.exit(2)
    for i in infos:
        n = i.filename
        if '\\x00' in n or '\\\\' in n or n.startswith('/'):
            sys.exit(3)
        parts = pathlib.PurePosixPath(n).parts
        if '..' in parts:
            sys.exit(3)
        modo = (i.external_attr >> 16) & 0o170000
        if modo == 0o120000:
            sys.exit(3)
        objetivo = (dest / n).resolve()
        if objetivo != dest and dest not in objetivo.parents:
            sys.exit(3)
    z.extractall(dest)
";
    let status = Command::new("python3")
        .args(["-I", "-c", SCRIPT])
        .arg(origen)
        .arg(destino)
        .arg(MAX_ARCHIVO.to_string())
        .stdin(Stdio::null())
        .output()
        .map_err(|_| err_archivo(origen))?;
    match status.status.code() {
        Some(0) => Ok(()),
        Some(2) => Err(Alto(
            "Ese archivo es demasiado grande para ser una versión de Pupitre.".into(),
        )),
        _ => Err(err_archivo(origen)),
    }
}

fn err_archivo(origen: &Path) -> Alto {
    let nombre = origen
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or("archivo");
    Alto(format!(
        "No se puede abrir {nombre}: está dañado o no es un archivo .tar.gz ni .zip. No se ha cambiado nada."
    ))
}

fn orden(
    prog: &str,
    args: &[&str],
    plazo: u64,
    entorno: Option<&[(String, String)]>,
    donde: Option<&Path>,
) -> Output {
    orden_con_duracion(
        prog,
        args,
        Duration::from_secs(plazo),
        plazo,
        entorno,
        donde,
    )
}

fn orden_con_duracion(
    prog: &str,
    args: &[&str],
    limite: Duration,
    plazo_texto: u64,
    entorno: Option<&[(String, String)]>,
    donde: Option<&Path>,
) -> Output {
    let mut cmd = Command::new(prog);
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if let Some(e) = entorno {
        cmd.envs(e.iter().map(|(k, v)| (k.as_str(), v.as_str())));
    }
    if let Some(d) = donde {
        cmd.current_dir(d);
    }
    let mut child = match cmd.spawn() {
        Ok(c) => c,
        Err(e) => {
            return Output {
                status: exit_status_codigo(127),
                stdout: Vec::new(),
                stderr: e.to_string().into_bytes(),
            };
        }
    };
    let stdout_pipe = child.stdout.take();
    let stderr_pipe = child.stderr.take();
    let h_out = thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut r) = stdout_pipe {
            let _ = r.read_to_end(&mut buf);
        }
        buf
    });
    let h_err = thread::spawn(move || {
        let mut buf = Vec::new();
        if let Some(mut r) = stderr_pipe {
            let _ = r.read_to_end(&mut buf);
        }
        buf
    });
    let fin = Instant::now() + limite;
    let status = loop {
        match child.try_wait() {
            Ok(Some(st)) => break st,
            Ok(None) => {
                if Instant::now() >= fin {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Output {
                        status: exit_status_codigo(124),
                        stdout: Vec::new(),
                        stderr: format!("{prog} no ha terminado en {plazo_texto} segundos")
                            .into_bytes(),
                    };
                }
                thread::sleep(Duration::from_millis(20));
            }
            Err(e) => {
                let _ = child.kill();
                let _ = child.wait();
                return Output {
                    status: exit_status_codigo(127),
                    stdout: Vec::new(),
                    stderr: e.to_string().into_bytes(),
                };
            }
        }
    };
    let stdout = h_out.join().unwrap_or_default();
    let stderr = h_err.join().unwrap_or_default();
    Output {
        status,
        stdout,
        stderr,
    }
}

fn exit_status_codigo(codigo: i32) -> std::process::ExitStatus {
    use std::os::unix::process::ExitStatusExt;
    std::process::ExitStatus::from_raw((codigo & 0xff) << 8)
}

fn texto_salida(out: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    )
}

fn estado_desde_valor(e: &Value, pid: u32, ahora_s: f64) -> Option<&Value> {
    let obj = e.as_object()?;
    let e_pid = obj.get("pid").and_then(Value::as_u64)?;
    let cuando = obj.get("cuando").and_then(Value::as_f64)?;
    if e_pid == pid as u64 && ahora_s - cuando < 45.0 {
        Some(e)
    } else {
        None
    }
}

fn aviso_sin_molestar(pid: u32, estado: Option<&Value>) -> Option<String> {
    if pid == 0 {
        return None;
    }
    let Some(e) = estado else {
        return Some(
            "La versión instalada no dice si hay alguien usando un escritorio. Si lo hay, verá un corte de unos segundos."
                .to_string(),
        );
    };
    let trabajos = e.get("trabajos").and_then(Value::as_u64).unwrap_or(0);
    if trabajos > 0 {
        let palabra = if trabajos == 1 { "tarea" } else { "tareas" };
        return Some(format!(
            "El portal tiene {trabajos} {palabra} a medias (crear, copiar o guardar algo). Es mejor esperar unos minutos."
        ));
    }
    let pantallas = e.get("pantallas").and_then(Value::as_u64).unwrap_or(0);
    if pantallas > 0 {
        let palabra = if pantallas == 1 {
            "pantalla abierta"
        } else {
            "pantallas abiertas"
        };
        return Some(format!(
            "Hay {pantallas} {palabra}. Los escritorios seguirán en marcha, pero quien esté mirando verá un corte de unos segundos."
        ));
    }
    None
}

fn espacio_libre(ruta: &Path) -> Result<u64, Error> {
    let s = rustix::fs::statvfs(ruta).map_err(|e| {
        format!(
            "No se puede comprobar el espacio libre en {}: {e}",
            ruta.display()
        )
    })?;
    Ok(s.f_bavail.saturating_mul(s.f_frsize))
}

fn nombre_guarda(version: &str) -> String {
    let mut limpio = String::new();
    let mut guion = false;
    for c in version.chars() {
        if c.is_ascii_alphanumeric() || c == '.' {
            limpio.push(c);
            guion = false;
        } else if !guion {
            limpio.push('-');
            guion = true;
        }
    }
    format!("{}-{limpio}", sello_carpeta())
}

struct Cambio {
    raiz: PathBuf,
    servicio: String,
    si: bool,
    con_gente: bool,
    perder: bool,
    portal: PathBuf,
    venv: PathBuf,
    versiones: PathBuf,
    obra: PathBuf,
    unidad: PathBuf,
    calma: f64,
    entorno: Vec<(String, String)>,
    datos: PathBuf,
    base: PathBuf,
}

impl Cambio {
    fn nuevo(raiz: PathBuf, servicio: String, si: bool, con_gente: bool, perder: bool) -> Self {
        let portal = raiz.join("portal");
        let venv = raiz.join("venv");
        let versiones = raiz.join("versiones");
        let obra = versiones.join(".nueva");
        let unidades = env::var_os("UNIDADES")
            .filter(|s| !s.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| expandir_home("~/.config/systemd/user"));
        let unidad = unidades.join(format!("{servicio}.service"));
        let calma = env::var("PUPITRE_CALMA")
            .ok()
            .and_then(|s| s.parse::<f64>().ok())
            .unwrap_or(10.0);
        let datos = raiz.join("datos");
        let base = datos.join("portal.db");
        let mut c = Self {
            raiz,
            servicio,
            si,
            con_gente,
            perder,
            portal,
            venv,
            versiones,
            obra,
            unidad,
            calma,
            entorno: Vec::new(),
            datos,
            base,
        };
        c.leer_entorno();
        c
    }

    fn sc(&self, args: &[&str]) -> Output {
        let mut full = Vec::with_capacity(args.len() + 1);
        full.push("--user");
        full.extend_from_slice(args);
        orden("systemctl", &full, 150, None, None)
    }

    fn situacion(&self) -> (u32, String, String) {
        let out = self.sc(&["show", &self.servicio, "-p", "MainPID,ActiveState,SubState"]);
        let texto = String::from_utf8_lossy(&out.stdout);
        let mut pid = 0u32;
        let mut active = String::new();
        let mut sub = String::new();
        for linea in texto.lines() {
            if let Some((k, v)) = linea.split_once('=') {
                match k {
                    "MainPID" => pid = v.parse().unwrap_or(0),
                    "ActiveState" => active = v.to_string(),
                    "SubState" => sub = v.to_string(),
                    _ => {}
                }
            }
        }
        (pid, active, sub)
    }

    fn leer_entorno(&mut self) {
        let pid = self.situacion().0;
        let mut mapa = std::collections::BTreeMap::<String, String>::new();
        if let Ok(texto) = fs::read_to_string(self.raiz.join("portal.conf")) {
            for linea in texto.lines() {
                if let Some((k, v)) = linea.split_once('=')
                    && k.starts_with("VDI_")
                    && k.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
                {
                    mapa.insert(k.to_string(), v.to_string());
                }
            }
        }
        if pid > 0
            && let Ok(bytes) = fs::read(format!("/proc/{pid}/environ"))
        {
            for trozo in bytes.split(|&b| b == 0) {
                let s = String::from_utf8_lossy(trozo);
                if let Some((k, v)) = s.split_once('=')
                    && k.starts_with("VDI_")
                    && k.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
                {
                    mapa.insert(k.to_string(), v.to_string());
                }
            }
        }
        self.datos = mapa
            .get("VDI_DATOS")
            .filter(|s| !s.is_empty())
            .map(PathBuf::from)
            .unwrap_or_else(|| self.raiz.join("datos"));
        self.base = self.datos.join("portal.db");
        self.entorno = mapa.into_iter().collect();
    }

    fn valor_entorno(&self, clave: &str) -> Option<&str> {
        self.entorno
            .iter()
            .find(|(k, _)| k == clave)
            .map(|(_, v)| v.as_str())
    }

    fn contesta(&self) -> Option<Value> {
        // El cliente bloqueante de reqwest no puede vivir en el hilo de tokio desde el que se llama.
        thread::scope(|s| s.spawn(|| self.preguntar_al_portal()).join().ok().flatten())
    }

    fn preguntar_al_portal(&self) -> Option<Value> {
        let escucha = self.valor_entorno("VDI_ESCUCHA").unwrap_or("127.0.0.1");
        let puerto = self.valor_entorno("VDI_PUERTO").unwrap_or("8088");
        let host = if matches!(escucha, "0.0.0.0" | "::" | "") {
            "127.0.0.1".to_string()
        } else if escucha.contains(':') {
            format!("[{escucha}]")
        } else {
            escucha.to_string()
        };
        let cliente = reqwest::blocking::Client::builder()
            .no_proxy()
            .danger_accept_invalid_certs(true)
            .timeout(Duration::from_secs(5))
            .build()
            .ok()?;
        for esquema in ["http", "https"] {
            let url = format!("{esquema}://{host}:{puerto}/api/yo");
            if let Ok(resp) = cliente.get(&url).send()
                && let Ok(cuerpo) = resp.text()
                && cuerpo.len() <= 100_000
                && let Ok(val) = serde_json::from_str::<Value>(&cuerpo)
                && val
                    .as_object()
                    .is_some_and(|o| o.contains_key("configurado"))
            {
                return Some(val);
            }
        }
        None
    }

    fn estado(&self, pid: u32) -> Option<Value> {
        let val = leer_json(&self.datos.join(".estado.json"))?;
        estado_desde_valor(&val, pid, ahora()).cloned()
    }

    fn encendidos(&self) -> Result<HashSet<String>, Alto> {
        let out = orden(
            "virsh",
            &["-c", "qemu:///system", "list", "--uuid"],
            30,
            None,
            None,
        );
        if !out.status.success() {
            return Err(Alto(
                "No se puede preguntar a libvirt qué máquinas están en marcha. Reinicia el servidor si sigue así, y vuelve a intentarlo."
                    .into(),
            ));
        }
        Ok(String::from_utf8_lossy(&out.stdout)
            .split_whitespace()
            .map(str::to_string)
            .collect())
    }

    /// (uuid, id, nombre) de los escritorios del portal que están encendidos.
    fn en_marcha(&self) -> Result<Vec<(String, String, String)>, Alto> {
        let vivos = self.encendidos()?;
        if !self.base.exists() {
            return Ok(Vec::new());
        }
        let leer = || -> Result<Vec<(String, String, String)>, Error> {
            let db = solo_leer(&self.base)?;
            let mut stmt = db.prepare("SELECT uuid, id, nombre FROM escritorios")?;
            let filas = stmt.query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?;
            Ok(filas.collect::<rusqlite::Result<_>>()?)
        };
        let mut res = leer().map_err(|e| {
            Alto(format!(
                "No se puede leer la base de datos del portal ({e}). No se ha cambiado nada."
            ))
        })?;
        res.retain(|x| vivos.contains(&x.0));
        Ok(res)
    }

    fn numero(&self) -> i64 {
        if !self.base.exists() {
            return 0;
        }
        solo_leer(&self.base)
            .ok()
            .and_then(|db| db.query_row("PRAGMA user_version", [], |r| r.get(0)).ok())
            .unwrap_or(0)
    }

    fn pregunta(&self, texto: &str) -> Result<(), Alto> {
        if self.si {
            return Ok(());
        }
        if !io::stdin().is_terminal() {
            return Err(Alto(
                "Hace falta confirmar. Ejecútalo en una terminal o añade --si.".into(),
            ));
        }
        print!("{texto} Escribe «si» para seguir: ");
        let _ = io::stdout().flush();
        let mut linea = String::new();
        if io::stdin().lock().read_line(&mut linea).is_err() {
            return Err(Alto("No se ha cambiado nada.".into()));
        }
        let r = linea.trim().to_lowercase();
        if !matches!(r.as_str(), "si" | "sí" | "s") {
            return Err(Alto("No se ha cambiado nada.".into()));
        }
        Ok(())
    }

    fn sin_molestar(&self) -> Result<(), Alto> {
        let pid = self.situacion().0;
        if pid == 0 {
            di("El portal está parado: no hay nadie dentro.");
            return Ok(());
        }
        let e = self.estado(pid);
        let Some(texto) = aviso_sin_molestar(pid, e.as_ref()) else {
            di("No hay nadie usando un escritorio.");
            return Ok(());
        };
        if self.si && !self.con_gente {
            return Err(Alto(format!(
                "{texto} No se ha cambiado nada. Para seguir igualmente, añade --con-gente."
            )));
        }
        di(&texto);
        self.pregunta("¿Seguir de todos modos?")
    }

    fn traer(&self, origen: &Path) -> Result<PathBuf, Alto> {
        let _ = fs::remove_dir_all(&self.obra);
        mkdir_privado(&self.obra).map_err(|e| Alto(e.to_string()))?;
        let nueva = self.obra.join("portal");
        let suelto = self.obra.join("suelto");

        if origen.is_dir() {
            if !origen.join("vdi/__main__.py").is_file() {
                return Err(Alto(format!(
                    "En {} no hay una versión de Pupitre.",
                    origen.display()
                )));
            }
            copiar_arbol(origen, &nueva, true).map_err(|e| Alto(e.to_string()))?;
            return Ok(nueva);
        }
        if !origen.is_file() {
            return Err(Alto(format!("No existe {}.", origen.display())));
        }
        if es_zip(origen) {
            extraer_zip(origen, &suelto)?;
        } else {
            extraer_tar_gz(origen, &suelto)?;
        }
        let mut candidatos = vec![suelto.clone()];
        if let Ok(entradas) = fs::read_dir(&suelto) {
            let mut dirs: Vec<PathBuf> = entradas
                .flatten()
                .map(|e| e.path())
                .filter(|p| p.is_dir())
                .collect();
            dirs.sort();
            candidatos.extend(dirs);
        }
        for d in candidatos {
            if d.join("vdi/__main__.py").is_file() {
                fs::rename(&d, &nueva).map_err(|e| Alto(e.to_string()))?;
                let _ = fs::remove_dir_all(&suelto);
                return Ok(nueva);
            }
        }
        let nombre = origen
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("archivo");
        Err(Alto(format!("En {nombre} no hay una versión de Pupitre.")))
    }

    fn revisar(&self, nueva: &Path) -> Result<(String, String), Alto> {
        let (de, _) = version_de(&self.portal);
        let (a, n) = version_de(nueva);
        di(&format!("Instalada: {de}. Nueva: {a}."));
        if a == SIN_NUMERO || n < self.numero() || partes_de(&a) < partes_de(&de) {
            return Err(Alto(format!(
                "La {a} es anterior a la que tienes ({de}) y no entendería tus datos. No se ha cambiado nada. Para volver a una guardada: bash actualizar.sh --volver"
            )));
        }
        if a == de {
            di("Es el mismo número de versión que ya tienes.");
        }
        const VALIDAR_PY: &str = "\
import pathlib, sys
raiz = pathlib.Path(sys.argv[1])
for f in sorted(raiz.rglob('*.py')):
    try:
        compile(f.read_bytes(), str(f.relative_to(raiz)), 'exec')
    except (SyntaxError, ValueError, OSError):
        print(f.relative_to(raiz), file=sys.stderr)
        sys.exit(1)
";
        let r = orden(
            "python3",
            // -I: nada de la carpeta actual ni de PYTHON* se cuela como módulo.
            &["-I", "-c", VALIDAR_PY, &nueva.to_string_lossy()],
            120,
            None,
            None,
        );
        if !r.status.success() {
            let err = String::from_utf8_lossy(&r.stderr);
            let detalle = err.trim();
            let detalle = if detalle.is_empty() {
                texto_salida(&r)
            } else {
                detalle.to_string()
            };
            return Err(Alto(format!(
                "La versión nueva está incompleta o dañada ({}). No se ha cambiado nada.",
                detalle.trim()
            )));
        }
        Ok((de, a))
    }

    fn cabe(&self, nueva: &Path, con_venv: bool) -> Result<(), Alto> {
        let base_tam = fs::metadata(&self.base).map(|m| m.len()).unwrap_or(0);
        let falta = tamano(nueva) + 3 * base_tam + if con_venv { 400 * MIB } else { 0 } + 200 * MIB;
        let libre = espacio_libre(&self.raiz).map_err(|e| Alto(e.to_string()))?;
        if libre < falta {
            return Err(Alto(format!(
                "No hay sitio: hacen falta {} MB en {} y quedan {} MB. No se ha cambiado nada.",
                falta / MIB,
                self.raiz.display(),
                libre / MIB
            )));
        }
        Ok(())
    }

    fn mismas_bibliotecas(&self, nueva: &Path) -> bool {
        self.venv.join("bin/python").exists()
            && requisitos(nueva).is_some()
            && requisitos(&self.portal) == requisitos(nueva)
    }

    fn piezas(&self, nueva: &Path) -> Result<Option<PathBuf>, Alto> {
        let venv = if self.mismas_bibliotecas(nueva) {
            None
        } else {
            Some(self.obra.join("venv"))
        };
        if !nueva.join("web/novnc/core/rfb.js").is_file()
            && self.portal.join("web/novnc/core/rfb.js").is_file()
            && novnc(&self.portal) == novnc(nueva)
        {
            let _ = copiar_arbol(
                &self.portal.join("web/novnc"),
                &nueva.join("web/novnc"),
                false,
            );
        }
        if venv.is_some() {
            di("Descargando las bibliotecas que pide la versión nueva…");
        }
        let modo = if venv.is_some() {
            "--preparar"
        } else {
            "--solo-novnc"
        };
        let mut entorno_hijo: Vec<(String, String)> = env::vars().collect();
        entorno_hijo.push(("PUPITRE".into(), self.raiz.to_string_lossy().into_owned()));
        entorno_hijo.push((
            "VENV".into(),
            venv.as_deref()
                .unwrap_or(&self.venv)
                .to_string_lossy()
                .into_owned(),
        ));
        let script = nueva.join("instalar.sh");
        let r = orden(
            "bash",
            &[&script.to_string_lossy(), modo],
            1200,
            Some(&entorno_hijo),
            None,
        );
        if !r.status.success() {
            return Err(Alto(format!(
                "No se han podido descargar las piezas de la versión nueva. ¿Tiene internet el servidor? No se ha cambiado nada.\n{}",
                cola(&texto_salida(&r), 12)
            )));
        }
        Ok(venv)
    }

    fn ensayar(&self, nueva: &Path, venv: Option<&Path>) -> Result<(), Alto> {
        if !self.base.exists() {
            return Ok(());
        }
        di("Ensayando con una copia de tus datos…");
        let d = self.obra.join("ensayo");
        mkdir_privado(&d).map_err(|e| Alto(e.to_string()))?;
        copiar_base(&self.base, &d.join("portal.db")).map_err(|e| Alto(e.to_string()))?;
        let py = venv.unwrap_or(&self.venv).join("bin/python");
        let mut entorno_hijo: Vec<(String, String)> = env::vars().collect();
        entorno_hijo.extend(self.entorno.clone());
        entorno_hijo.push(("VDI_DATOS".into(), d.to_string_lossy().into_owned()));
        entorno_hijo.push(("PYTHONDONTWRITEBYTECODE".into(), "1".into()));
        let r = orden(
            &py.to_string_lossy(),
            &["-m", "vdi.actualizar", "--ensayo", &d.to_string_lossy()],
            300,
            Some(&entorno_hijo),
            Some(nueva),
        );
        let _ = fs::remove_dir_all(&d);
        if !r.status.success() {
            let salida = texto_salida(&r);
            let _ = fs::write(
                self.versiones.join("ultimo-fallo.txt"),
                format!(
                    "{}. Ensayo de la {}.\n\n{salida}",
                    fecha(ahora()),
                    version_de(nueva).0
                ),
            );
            return Err(Alto(format!(
                "La versión nueva no funciona con tus datos: ha fallado el ensayo. No se ha cambiado nada y el portal sigue como estaba.\n{}\nEl resto está en {}",
                cola(&salida, 1),
                self.versiones.join("ultimo-fallo.txt").display()
            )));
        }
        Ok(())
    }

    fn poner_base(&self, copia: &Path) -> Result<(), Error> {
        let tmp = self.datos.join(".portal.db.vuelve");
        let _ = fs::remove_file(&tmp);
        fs::copy(copia, &tmp)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(&tmp, fs::Permissions::from_mode(0o600))?;
        }
        File::open(&tmp)?.sync_all()?;
        for sufijo in ["portal.db-wal", "portal.db-shm"] {
            // Si se quedara, SQLite lo aplicaría encima de la base que se pone.
            match fs::remove_file(self.datos.join(sufijo)) {
                Err(e) if e.kind() != io::ErrorKind::NotFound => return Err(e.into()),
                _ => {}
            }
        }
        fs::rename(&tmp, &self.base)?;
        Ok(())
    }

    /// Deja cada cosa como estaba. Al primer fallo se detiene, y se puede repetir.
    fn reponer(&self, guarda: &Path, m: &Value) -> Result<(), Error> {
        for (sitio, nombre) in [(&self.portal, "portal"), (&self.venv, "venv")] {
            let Some(ino) = m.get(nombre).and_then(Value::as_u64) else {
                continue;
            };
            let es = |d: &Path| fs::symlink_metadata(d).is_ok_and(|s| s.ino() == ino);
            if es(sitio) {
                continue;
            }
            let antes = [guarda.join(nombre), self.obra.join(nombre)]
                .into_iter()
                .find(|d| es(d))
                .ok_or_else(|| format!("no está la carpeta de antes de {}", sitio.display()))?;
            canjear(&antes, sitio)?;
        }
        let servicio = guarda.join("servicio");
        if servicio.try_exists()? {
            fs::write(&self.unidad, fs::read(&servicio)?)?;
            self.sc(&["daemon-reload"]);
        }
        if guarda.join("portal.db").try_exists()? {
            self.poner_base(&guarda.join("portal.db"))?;
        }
        if guarda.join("secretos.json").try_exists()? {
            fs::copy(
                guarda.join("secretos.json"),
                self.datos.join("secretos.json"),
            )?;
        }
        Ok(())
    }

    /// Vuelve a lo de antes. `Ok(false)`: está puesto, pero el portal no contesta.
    fn deshacer(&self, m: &Value) -> Result<bool, Alto> {
        let guarda = m
            .get("guarda")
            .and_then(Value::as_str)
            .map(|n| self.versiones.join(n))
            .ok_or_else(|| Alto("No se entiende .en-curso.json. No se ha borrado nada.".into()))?;
        self.sc(&["stop", &self.servicio]);
        self.reponer(&guarda, m).map_err(|e| {
            Alto(format!(
                "No se ha podido volver a la versión anterior: {e}. El portal se queda parado y no se ha borrado nada; lo de antes está en {}. Arregla la causa y repite la orden.",
                guarda.display()
            ))
        })?;
        self.sc(&["start", &self.servicio]);
        let fin = Instant::now() + Duration::from_secs(60);
        let mut bien = false;
        while !bien && Instant::now() < fin {
            thread::sleep(Duration::from_millis(500));
            bien = self.contesta().is_some();
        }
        let _ = fs::remove_file(self.versiones.join(".en-curso.json"));
        let _ = fs::remove_dir_all(&self.obra);
        if bien {
            let _ = fs::remove_dir_all(&guarda);
        }
        Ok(bien)
    }

    /// Que no falte ni haya quedado en error ninguno de los que estaban en marcha.
    fn escritorios_en_pie(
        &self,
        vivos: &HashSet<String>,
        antes: &[(String, String, String)],
    ) -> Result<(), NoVa> {
        if antes.is_empty() {
            return Ok(());
        }
        let mirar = || -> Result<(usize, bool), Error> {
            let db = solo_leer(&self.base)?;
            let (mut perdidos, mut en_error) = (0, false);
            for (uuid, id, nombre) in antes {
                if vivos.contains(uuid) {
                    let sql = "SELECT 1 FROM escritorios WHERE id=? AND estado='error'";
                    en_error |= db.query_row(sql, [id], |_| Ok(())).optional()?.is_some();
                } else if !a_proposito(&db, id, nombre)? {
                    perdidos += 1;
                }
            }
            Ok((perdidos, en_error))
        };
        let (perdidos, en_error) = mirar().map_err(|e| {
            NoVa(format!(
                "La versión nueva no deja leer la base de datos ({e})."
            ))
        })?;
        if perdidos == 1 {
            return Err(NoVa(
                "Se ha parado un escritorio que estaba en marcha.".into(),
            ));
        }
        if perdidos > 1 {
            return Err(NoVa(format!(
                "Se han parado {perdidos} escritorios que estaban en marcha."
            )));
        }
        if en_error {
            return Err(NoVa(
                "La versión nueva no reconoce los escritorios que estaban en marcha.".into(),
            ));
        }
        Ok(())
    }

    fn comprobar(
        &self,
        version: &str,
        estaba: Option<&Value>,
        antes: &[(String, String, String)],
    ) -> Result<(), NoVa> {
        let fin = Instant::now() + Duration::from_secs(90);
        let mut desde: Option<Instant> = None;
        let mut visto = 0u32;
        let habla = version != SIN_NUMERO;
        let d: Value;
        loop {
            thread::sleep(Duration::from_millis(500));
            let (pid, activo, sub) = self.situacion();
            if activo == "failed" || sub == "auto-restart" || (visto != 0 && pid != visto) {
                return Err(NoVa("La versión nueva se cierra sola al arrancar.".into()));
            }
            if pid != 0 {
                visto = pid;
            }
            let e = if habla {
                self.estado(pid)
            } else {
                Some(json!({"listo": true, "version": version}))
            };
            if e.as_ref()
                .and_then(|v| v.get("fallo"))
                .is_some_and(|f| !f.is_null() && f != &Value::Bool(false) && f != "")
            {
                return Err(NoVa(
                    "La versión nueva arranca, pero no puede enseñar su página principal.".into(),
                ));
            }
            let listo = e.as_ref().is_some_and(|v| {
                v.get("listo").and_then(Value::as_bool).unwrap_or(false)
                    && v.get("version").and_then(Value::as_str) == Some(version)
            });
            let resp = if listo { self.contesta() } else { None };
            if let Some(val) = resp {
                let inicio = *desde.get_or_insert_with(Instant::now);
                if inicio.elapsed().as_secs_f64() >= self.calma {
                    d = val;
                    break;
                }
            } else if desde.is_some() {
                return Err(NoVa("La versión nueva ha dejado de contestar.".into()));
            } else if Instant::now() > fin {
                return Err(NoVa("La versión nueva no contesta.".into()));
            }
        }
        if let Some(prev) = estaba
            && d.get("configurado") != prev.get("configurado")
        {
            return Err(NoVa("La versión nueva no encuentra las cuentas.".into()));
        }
        let vivos = self.encendidos().map_err(|e| NoVa(e.0))?;
        self.escritorios_en_pie(&vivos, antes)
    }

    fn cambiar(
        &self,
        nueva: &Path,
        venv: Option<&Path>,
        de: &str,
        a: &str,
        base: Option<&Path>,
        unidad: Option<&str>,
    ) -> Result<bool, Alto> {
        let antes = self.en_marcha()?;
        let estaba = self.contesta();
        let activo = self.situacion().0 > 0;
        let previo = fs::read_to_string(&self.unidad).ok();
        let guarda = self.versiones.join(nombre_guarda(de));

        di("Parando el portal. Los escritorios siguen en marcha…");
        let parado = Instant::now();
        self.sc(&["stop", &self.servicio]);

        let m = (|| -> Result<Value, Error> {
            if self.situacion().0 != 0 {
                return Err("El portal no se ha dejado parar. No se ha cambiado nada.".into());
            }
            mkdir_privado(&guarda)?;
            if self.base.exists() {
                copiar_base(&self.base, &guarda.join("portal.db"))?;
            }
            if self.datos.join("secretos.json").exists() {
                fs::copy(
                    self.datos.join("secretos.json"),
                    guarda.join("secretos.json"),
                )?;
            }
            if let Some(p) = &previo {
                fs::write(guarda.join("servicio"), p)?;
            }
            escribir_json(
                &guarda.join("ficha.json"),
                &json!({
                    "version": de,
                    "esquema": version_de(&self.portal).1,
                    "hasta": ahora()
                }),
            )?;
            let m = json!({
                "de": de,
                "a": a,
                "guarda": guarda.file_name().and_then(|n| n.to_str()).unwrap_or(""),
                "cuando": ahora(),
                "portal": fs::symlink_metadata(&self.portal)?.ino(),
                "venv": if venv.is_some() {
                    Some(fs::symlink_metadata(&self.venv)?.ino())
                } else {
                    None
                }
            });
            escribir_json(&self.versiones.join(".en-curso.json"), &m)?;
            Ok(m)
        })();

        let m = match m {
            Ok(m) => m,
            Err(e) => {
                let _ = fs::remove_dir_all(&guarda);
                if activo {
                    self.sc(&["start", &self.servicio]);
                }
                return Err(Alto(e.to_string()));
            }
        };

        let resultado = (|| -> Result<(), FalloCambio> {
            if let Some(b) = base {
                self.poner_base(b)
                    .map_err(|e| FalloCambio::Otro(e.to_string()))?;
            }
            canjear(nueva, &self.portal).map_err(|e| FalloCambio::Otro(e.to_string()))?;
            fs::rename(nueva, guarda.join("portal"))
                .map_err(|e| FalloCambio::Otro(e.to_string()))?;
            if let Some(v) = venv {
                canjear(v, &self.venv).map_err(|e| FalloCambio::Otro(e.to_string()))?;
                fs::rename(v, guarda.join("venv")).map_err(|e| FalloCambio::Otro(e.to_string()))?;
            }
            if let Some(u) = unidad {
                fs::write(&self.unidad, u).map_err(|e| FalloCambio::Otro(e.to_string()))?;
                self.sc(&["daemon-reload"]);
            } else {
                let mut entorno_hijo: Vec<(String, String)> = env::vars().collect();
                entorno_hijo.push(("PUPITRE".into(), self.raiz.to_string_lossy().into_owned()));
                entorno_hijo.push(("SERVICIO".into(), self.servicio.clone()));
                entorno_hijo.push((
                    "UNIDADES".into(),
                    self.unidad
                        .parent()
                        .unwrap_or(Path::new("."))
                        .to_string_lossy()
                        .into_owned(),
                ));
                let script = self.portal.join("instalar.sh");
                let r = orden(
                    "bash",
                    &[&script.to_string_lossy(), "--configurar"],
                    120,
                    Some(&entorno_hijo),
                    None,
                );
                if !r.status.success() {
                    return Err(FalloCambio::NoVa(format!(
                        "No se ha podido preparar el servicio. {}",
                        cola(&String::from_utf8_lossy(&r.stderr), 3)
                    )));
                }
            }
            di("Arrancando y comprobando…");
            self.sc(&["start", &self.servicio]);
            self.comprobar(a, estaba.as_ref(), &antes)
                .map_err(|e| FalloCambio::NoVa(e.0))?;
            Ok(())
        })();

        if let Err(err) = resultado {
            let (motivo, extra) = match err {
                FalloCambio::NoVa(s) => (s, String::new()),
                FalloCambio::Otro(s) => ("Ha fallado el cambio de versión.".to_string(), s),
            };
            let registro = orden(
                "journalctl",
                &[
                    "--user",
                    "-u",
                    &self.servicio,
                    "-n",
                    "60",
                    "--no-pager",
                    "-o",
                    "cat",
                ],
                30,
                None,
                None,
            );
            let _ = fs::write(
                self.versiones.join("ultimo-fallo.txt"),
                format!(
                    "{}. De {de} a {a}. {motivo}\n{extra}\n\n{}",
                    fecha(ahora()),
                    String::from_utf8_lossy(&registro.stdout)
                ),
            );
            di(&format!("ALGO NO VA. {motivo}\nVolviendo a la {de}…"));
            let bien = self.deshacer(&m);
            self.historial(de, a, false, &motivo);
            if !bien? {
                return Err(Alto(format!(
                    "Se ha puesto otra vez la {de} con sus datos, pero el portal no contesta. Mira: journalctl --user -u {}",
                    self.servicio
                )));
            }
            di(&format!(
                "El portal funciona otra vez con la {de} y los datos de antes. Ha estado parado {:.0} segundos.\nLos detalles del fallo están en {}",
                parado.elapsed().as_secs_f64(),
                self.versiones.join("ultimo-fallo.txt").display()
            ));
            return Ok(false);
        }

        let _ = fs::remove_file(self.versiones.join(".en-curso.json"));
        self.historial(de, a, true, "");
        let _ = fs::remove_dir_all(&self.obra);
        for d in self.guardadas().into_iter().skip(CONSERVAR) {
            let _ = fs::remove_dir_all(d);
        }
        let sigue = if !antes.is_empty() {
            format!(
                " {} {} en marcha.",
                antes.len(),
                if antes.len() == 1 {
                    "escritorio sigue"
                } else {
                    "escritorios siguen"
                }
            )
        } else {
            String::new()
        };
        di(&format!(
            "Hecho: Pupitre {a}.{sigue}\nSi algo no te convence: bash {} --volver",
            self.portal.join("actualizar.sh").display()
        ));
        Ok(true)
    }

    fn historial(&self, de: &str, a: &str, bien: bool, motivo: &str) {
        let ruta = self.versiones.join("historial.json");
        let mut h = match leer_json(&ruta) {
            Some(Value::Array(arr)) => arr,
            _ => Vec::new(),
        };
        h.push(json!({
            "cuando": ahora(),
            "de": de,
            "a": a,
            "bien": bien,
            "motivo": motivo
        }));
        if h.len() > 30 {
            let inicio = h.len() - 30;
            h.drain(0..inicio);
        }
        let _ = escribir_json(&ruta, &Value::Array(h));
    }

    fn guardadas(&self) -> Vec<PathBuf> {
        let Ok(entradas) = fs::read_dir(&self.versiones) else {
            return Vec::new();
        };
        let mut dirs: Vec<PathBuf> = entradas
            .flatten()
            .filter_map(|e| {
                let nombre = e.file_name();
                let n = nombre.to_string_lossy();
                if n.starts_with('.') {
                    return None;
                }
                let p = e.path();
                if leer_json(&p.join("ficha.json")).is_some()
                    && p.join("portal/vdi/__main__.py").is_file()
                {
                    Some(p)
                } else {
                    None
                }
            })
            .collect();
        dirs.sort();
        dirs.reverse();
        dirs
    }

    fn terminar_lo_de_antes(&mut self) -> Result<(), Alto> {
        let Some(m) = leer_json(&self.versiones.join(".en-curso.json")) else {
            return Ok(());
        };
        let de = m.get("de").and_then(Value::as_str).unwrap_or(SIN_NUMERO);
        let a = m.get("a").and_then(Value::as_str).unwrap_or(SIN_NUMERO);
        let cuando = m.get("cuando").and_then(Value::as_f64).unwrap_or(0.0);
        let portal_ino = m.get("portal").and_then(Value::as_u64);

        let pid = self.situacion().0;
        let e = if pid != 0 { self.estado(pid) } else { None };
        let listo = e.as_ref().is_some_and(|v| {
            v.get("listo").and_then(Value::as_bool).unwrap_or(false)
                && v.get("version").and_then(Value::as_str) == Some(a)
        });
        let otro_inodo = fs::symlink_metadata(&self.portal).map(|s| s.ino()).ok() != portal_ino;
        if listo && otro_inodo && self.contesta().is_some() {
            di(&format!(
                "La actualización anterior se cortó al final, pero la {a} funciona. Se queda puesta."
            ));
            let _ = fs::remove_file(self.versiones.join(".en-curso.json"));
            self.historial(de, a, true, "");
            return Ok(());
        }
        di(&format!(
            "La actualización de la {de} a la {a} se quedó a medias el {}. Hay que volver a la {de} y a los datos de ese momento.",
            fecha(cuando)
        ));
        if ahora() - cuando > 1800.0 && !self.perder {
            if self.si {
                return Err(Alto(
                    "Se perdería lo hecho en el portal desde entonces. Para aceptarlo, añade --perder-lo-nuevo."
                        .into(),
                ));
            }
            self.pregunta("Se pierde lo hecho en el portal desde entonces.")?;
        }
        let bien = self.deshacer(&m)?;
        self.historial(de, a, false, "Se cortó a la mitad.");
        if !bien {
            return Err(Alto(format!(
                "Se ha puesto otra vez la {de}, pero el portal no contesta. Mira: journalctl --user -u {}",
                self.servicio
            )));
        }
        self.leer_entorno();
        Ok(())
    }

    fn actualizar(&self, origen: &Path) -> Result<bool, Alto> {
        let orig_res = fs::canonicalize(origen).unwrap_or_else(|_| origen.to_path_buf());
        let port_res = fs::canonicalize(&self.portal).unwrap_or_else(|_| self.portal.clone());
        if orig_res == port_res {
            return Err(Alto(
                "Di dónde está la versión nueva: bash actualizar.sh <carpeta o archivo>".into(),
            ));
        }
        let nueva = self.traer(origen)?;
        let (de, a) = self.revisar(&nueva)?;
        self.cabe(&nueva, !self.mismas_bibliotecas(&nueva))?;
        self.sin_molestar()?;
        self.pregunta(&format!(
            "Se va a pasar de la {de} a la {a}. El portal estará parado unos segundos y los escritorios no se apagan."
        ))?;
        let venv = self.piezas(&nueva)?;
        self.ensayar(&nueva, venv.as_deref())?;
        self.cambiar(&nueva, venv.as_deref(), &de, &a, None, None)
    }

    fn volver(&self) -> Result<bool, Alto> {
        let g = self.guardadas();
        let Some(d) = g.first() else {
            return Err(Alto(
                "No hay ninguna versión guardada a la que volver.".into(),
            ));
        };
        let (de, _) = version_de(&self.portal);
        let f = leer_json(&d.join("ficha.json")).unwrap_or_else(|| json!({}));
        let a = f
            .get("version")
            .and_then(Value::as_str)
            .unwrap_or(SIN_NUMERO);
        let esquema = f.get("esquema").and_then(Value::as_i64).unwrap_or(0);
        let hasta = f.get("hasta").and_then(Value::as_f64).unwrap_or(0.0);
        let vieja = self.numero() > esquema;
        di(&format!(
            "Instalada: {de}. Se volvería a la {a}, que estuvo puesta hasta el {}.",
            fecha(hasta)
        ));
        if vieja {
            let nuevos = contar_escritorios_nuevos(&self.base, &d.join("portal.db"));
            let extra = if nuevos > 0 {
                format!(", también los {nuevos} escritorios creados después")
            } else {
                String::new()
            };
            di(&format!(
                "OJO: la {a} no entiende los datos de ahora. Volverían las cuentas, los escritorios y los ajustes de ese día y se perdería lo hecho en el portal desde entonces{extra}. Lo de ahora se guarda, por si te arrepientes. Los archivos de dentro de los escritorios no cambian."
            ));
            if self.si && !self.perder {
                return Err(Alto(
                    "Para aceptarlo sin preguntar, añade --perder-lo-nuevo. No se ha cambiado nada."
                        .into(),
                ));
            }
        } else {
            di("Se conservan las cuentas, los escritorios y los ajustes de ahora.");
        }
        self.cabe(&d.join("portal"), false)?;
        self.sin_molestar()?;
        self.pregunta("¿Volver?")?;
        let _ = fs::remove_dir_all(&self.obra);
        mkdir_privado(&self.obra).map_err(|e| Alto(e.to_string()))?;
        let nueva = self.obra.join("portal");
        copiar_arbol(&d.join("portal"), &nueva, false).map_err(|e| Alto(e.to_string()))?;
        let venv = if self.mismas_bibliotecas(&nueva) {
            None
        } else {
            let req_nueva = requisitos(&nueva);
            let suyo = g.iter().find(|x| {
                x.join("venv/bin/python").exists() && requisitos(&x.join("portal")) == req_nueva
            });
            if let Some(s) = suyo {
                let v = self.obra.join("venv");
                copiar_arbol(&s.join("venv"), &v, false).map_err(|e| Alto(e.to_string()))?;
                Some(v)
            } else {
                self.piezas(&nueva)?
            }
        };
        let unidad = fs::read_to_string(d.join("servicio")).ok();
        let base_antigua = d.join("portal.db");
        let base = if vieja {
            Some(base_antigua.as_path())
        } else {
            None
        };
        let ok = self.cambiar(&nueva, venv.as_deref(), &de, a, base, unidad.as_deref())?;
        if ok {
            let _ = fs::remove_dir_all(d);
        }
        Ok(ok)
    }

    fn formatear_lista(&self) -> Vec<String> {
        let mut lineas = Vec::new();
        lineas.push(format!("Instalada: {}", version_de(&self.portal).0));
        for d in self.guardadas() {
            if let Some(f) = leer_json(&d.join("ficha.json")) {
                let v = f
                    .get("version")
                    .and_then(Value::as_str)
                    .unwrap_or(SIN_NUMERO);
                let h = f.get("hasta").and_then(Value::as_f64).unwrap_or(0.0);
                lineas.push(format!("Guardada:  {v}, puesta hasta el {}", fecha(h)));
            }
        }
        if let Some(Value::Array(hist)) = leer_json(&self.versiones.join("historial.json")) {
            let inicio = hist.len().saturating_sub(5);
            for h in &hist[inicio..] {
                let cuando = h.get("cuando").and_then(Value::as_f64).unwrap_or(0.0);
                let de = h.get("de").and_then(Value::as_str).unwrap_or(SIN_NUMERO);
                let a = h.get("a").and_then(Value::as_str).unwrap_or(SIN_NUMERO);
                let bien = h.get("bien").and_then(Value::as_bool).unwrap_or(false);
                let motivo = h.get("motivo").and_then(Value::as_str).unwrap_or("");
                let cola = if bien {
                    "bien.".to_string()
                } else {
                    format!("se volvió atrás. {motivo}")
                };
                lineas.push(format!("{}: de la {de} a la {a}, {cola}", fecha(cuando)));
            }
        }
        lineas
    }

    fn lista(&self) {
        for l in self.formatear_lista() {
            di(&l);
        }
    }
}

/// ¿Lo ha parado alguien mientras se comprobaba? Entonces no es culpa de la versión.
fn a_proposito(db: &Connection, id: &str, nombre: &str) -> rusqlite::Result<bool> {
    let aviso = db
        .query_row("SELECT aviso FROM escritorios WHERE id=?", [id], |r| {
            r.get::<_, Option<String>>(0)
        })
        .optional()?;
    if aviso.is_none_or(|a| a.is_some_and(|a| !a.is_empty())) {
        return Ok(true);
    }
    let sql = "SELECT 1 FROM registro WHERE cuando>? AND instr(que,?) LIMIT 1";
    let datos = rusqlite::params![ahora() - 180.0, format!("«{nombre}»")];
    Ok(db.query_row(sql, datos, |_| Ok(())).optional()?.is_some())
}

fn contar_escritorios_nuevos(actual: &Path, antigua: &Path) -> usize {
    let ids = |ruta: &Path| -> HashSet<String> {
        let Ok(db) = solo_leer(ruta) else {
            return HashSet::new();
        };
        let Ok(mut stmt) = db.prepare("SELECT id FROM escritorios") else {
            return HashSet::new();
        };
        let mut set = HashSet::new();
        if let Ok(filas) = stmt.query_map([], |r| r.get::<_, String>(0)) {
            for id in filas.flatten() {
                set.insert(id);
            }
        }
        set
    };
    ids(actual).difference(&ids(antigua)).count()
}

/// Python pone `umask 077` a todo el cambio. Sin otra dependencia, aquí se vuelve a arrancar desde `sh`.
fn con_umask_privado(args: &[String]) -> Result<(), Error> {
    let estado = fs::read_to_string("/proc/self/status")?;
    let abierto = estado
        .lines()
        .any(|l| l.strip_prefix("Umask:").is_some_and(|v| v.trim() != "0077"));
    if !abierto {
        return Ok(());
    }
    Err(Command::new("/bin/sh")
        .args(["-c", "umask 077; exec \"$0\" actualizar \"$@\""])
        .arg(env::current_exe()?)
        .args(args)
        .exec()
        .into())
}

pub fn ejecutar(args: Vec<String>) -> Result<(), Error> {
    con_umask_privado(&args)?;
    let pupitre_env = env::var("PUPITRE").ok();
    let home_env = env::var("HOME").ok();
    let servicio_env = env::var("SERVICIO").ok();
    let op = parsear_args(
        &args,
        pupitre_env.as_deref(),
        home_env.as_deref(),
        servicio_env.as_deref(),
    )
    .map_err(|e| -> Error { e.into() })?;

    if let Some(carpeta) = &op.ensayo {
        let r = orden(
            "python3",
            &["-m", "vdi.actualizar", "--ensayo", carpeta],
            300,
            None,
            None,
        );
        if !r.status.success() {
            return Err(texto_salida(&r).into());
        }
        return Ok(());
    }

    if es_root() {
        return Err("No lo ejecutes como root: usa la cuenta que instaló Pupitre.".into());
    }
    let raiz_cruda = expandir_home(&op.carpeta);
    let raiz = fs::canonicalize(&raiz_cruda).unwrap_or(raiz_cruda);
    let portal = raiz.join("portal");
    let es_enlace = fs::symlink_metadata(&portal)
        .map(|m| m.file_type().is_symlink())
        .unwrap_or(false);
    if !portal.is_dir() || es_enlace || !servicio_valido(&op.servicio) {
        return Err(format!(
            "En {} no hay un Pupitre instalado. Para la primera vez, usa instalar.sh.",
            raiz.display()
        )
        .into());
    }

    let mut c = Cambio::nuevo(raiz, op.servicio, op.si, op.con_gente, op.perder);
    if op.lista {
        c.lista();
        return Ok(());
    }

    mkdir_privado(&c.versiones)?;
    let llave = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(c.versiones.join(".cerrojo"))?;
    if flock(&llave, FlockOperation::NonBlockingLockExclusive).is_err() {
        return Err("Ya hay otra actualización en marcha.".into());
    }

    c.terminar_lo_de_antes()
        .map_err(|e| -> Error { e.0.into() })?;
    let origen = op
        .origen
        .as_deref()
        .map(expandir_home)
        .unwrap_or_else(|| env::current_dir().unwrap_or_else(|_| PathBuf::from(".")));

    let res = if op.volver {
        c.volver()
    } else {
        c.actualizar(&origen)
    };
    if !c.versiones.join(".en-curso.json").exists() {
        let _ = fs::remove_dir_all(&c.obra);
    }
    match res {
        Ok(true) => Ok(()),
        Ok(false) => std::process::exit(1),
        Err(e) => Err(e.0.into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parsea_opciones_y_errores() {
        let args = vec!["--lista".into()];
        let op = parsear_args(&args, Some("/srv/pupitre"), Some("/home/u"), None).unwrap();
        assert!(op.lista);
        assert_eq!(op.carpeta, "/srv/pupitre");
        assert_eq!(op.servicio, "vdi-portal");

        let args = vec![
            "--volver".into(),
            "--si".into(),
            "--con-gente".into(),
            "--perder-lo-nuevo".into(),
            "--carpeta".into(),
            "/opt/vdi".into(),
            "--servicio".into(),
            "mi-portal".into(),
        ];
        let op = parsear_args(&args, None, Some("/home/u"), None).unwrap();
        assert!(op.volver && op.si && op.con_gente && op.perder);
        assert_eq!(op.carpeta, "/opt/vdi");
        assert_eq!(op.servicio, "mi-portal");
        assert!(op.origen.is_none());

        let args = vec!["paquete.tar.gz".into()];
        let op = parsear_args(&args, None, Some("/home/u"), Some("otro")).unwrap();
        assert_eq!(op.origen.as_deref(), Some("paquete.tar.gz"));
        assert_eq!(op.servicio, "otro");

        for mal in [
            vec!["--ayuda".into()],
            vec!["-h".into()],
            vec!["--desconocida".into()],
            vec!["uno".into(), "dos".into()],
            vec!["--carpeta".into()],
            vec!["--servicio".into()],
        ] {
            assert_eq!(
                parsear_args(&mal, None, Some("/home/u"), None),
                Err(AYUDA.to_string())
            );
        }
    }

    #[test]
    fn version_es_y_partes() {
        let dir = tempfile::tempdir().unwrap();
        assert_eq!(version_de(dir.path()), (SIN_NUMERO.to_string(), 2));
        fs::create_dir_all(dir.path().join("vdi")).unwrap();
        fs::write(
            dir.path().join("vdi/version.py"),
            "VERSION = \"1.2.3\"\nESQUEMA = 14\nFECHA = \"2026\"\n",
        )
        .unwrap();
        assert_eq!(version_de(dir.path()), ("1.2.3".to_string(), 14));
        assert_eq!(partes_de("1.2.3"), vec![1, 2, 3]);
        assert_eq!(partes_de(SIN_NUMERO), vec![0]);
        assert!(partes_de("1.10.0") > partes_de("1.2.9"));
    }

    #[test]
    fn leer_y_escribir_json_atomico() {
        let dir = tempfile::tempdir().unwrap();
        let ruta = dir.path().join("historial.json");
        assert!(leer_json(&ruta).is_none());
        let dato = json!([{"cuando": 1700000000.0, "de": "1.0.0", "a": "1.1.0", "bien": true, "motivo": ""}]);
        escribir_json(&ruta, &dato).unwrap();
        assert!(!dir.path().join("historial.json.nuevo").exists());
        assert_eq!(leer_json(&ruta).unwrap(), dato);
    }

    #[test]
    fn estado_y_avisos_sin_molestar() {
        let ahora = 1000.0;
        let vacio = json!({"pid": 42, "cuando": 990.0, "trabajos": 0, "pantallas": 0});
        assert!(estado_desde_valor(&vacio, 42, ahora).is_some());
        assert!(estado_desde_valor(&vacio, 99, ahora).is_none());
        assert!(estado_desde_valor(&vacio, 42, 1050.0).is_none());
        assert!(aviso_sin_molestar(0, None).is_none());
        assert!(
            aviso_sin_molestar(42, None)
                .unwrap()
                .contains("no dice si hay alguien")
        );
        assert!(aviso_sin_molestar(42, Some(&vacio)).is_none());

        let con_trabajo = json!({"pid": 42, "cuando": 990.0, "trabajos": 1, "pantallas": 2});
        assert!(
            aviso_sin_molestar(42, Some(&con_trabajo))
                .unwrap()
                .contains("1 tarea")
        );
        let con_pantalla = json!({"pid": 42, "cuando": 990.0, "trabajos": 0, "pantallas": 2});
        assert!(
            aviso_sin_molestar(42, Some(&con_pantalla))
                .unwrap()
                .contains("2 pantallas abiertas")
        );
    }

    #[test]
    fn rutas_seguras_en_archivos() {
        assert!(ruta_relativa_segura("a/b/c.py").is_some());
        assert!(ruta_relativa_segura("/etc/passwd").is_none());
        assert!(ruta_relativa_segura("../fuera").is_none());
        assert!(ruta_relativa_segura("a/../../fuera").is_none());
        assert!(ruta_relativa_segura("a\\b").is_none());
        let raiz = Path::new("/tmp/destino");
        assert!(destino_enlace_seguro(
            raiz,
            Path::new("/tmp/destino/a/b"),
            "../c"
        ));
        assert!(!destino_enlace_seguro(
            raiz,
            Path::new("/tmp/destino/a/b"),
            "../../fuera"
        ));
        assert!(!destino_enlace_seguro(
            raiz,
            Path::new("/tmp/destino/a/b"),
            "/etc/passwd"
        ));
    }

    fn escribir_tar_gz(ruta: &Path, entradas: &[(&str, u8, &str, &[u8])]) {
        use flate2::{Compression, write::GzEncoder};
        let f = File::create(ruta).unwrap();
        let mut gz = GzEncoder::new(f, Compression::default());
        for (nombre, tipo, enlace, datos) in entradas {
            let mut cab = [0u8; 512];
            let nb = nombre.as_bytes();
            cab[..nb.len()].copy_from_slice(nb);
            let tam = format!("{:011o}\0", datos.len());
            cab[124..136].copy_from_slice(tam.as_bytes());
            cab[156] = *tipo;
            let eb = enlace.as_bytes();
            cab[157..157 + eb.len()].copy_from_slice(eb);
            cab[257..263].copy_from_slice(b"ustar\0");
            gz.write_all(&cab).unwrap();
            if !datos.is_empty() {
                gz.write_all(datos).unwrap();
                let relleno = (512 - (datos.len() % 512)) % 512;
                if relleno > 0 {
                    gz.write_all(&vec![0u8; relleno]).unwrap();
                }
            }
        }
        gz.write_all(&[0u8; 1024]).unwrap();
        gz.finish().unwrap();
    }

    #[test]
    fn rechaza_cadena_de_symlinks_y_archivo_bajo_symlink() {
        let dir = tempfile::tempdir().unwrap();
        let tar1 = dir.path().join("cadena.tar.gz");
        let dest1 = dir.path().join("dest1");
        escribir_tar_gz(
            &tar1,
            &[
                ("a/b/sub", b'2', "../..", b""),
                ("a/b/sub2", b'2', "sub/..", b""),
            ],
        );
        assert!(extraer_tar_gz(&tar1, &dest1).is_err());

        let tar2 = dir.path().join("archivo_symlink.tar.gz");
        let dest2 = dir.path().join("dest2");
        escribir_tar_gz(
            &tar2,
            &[
                ("a/b/sub", b'2', "../..", b""),
                ("a/b/sub/fuera", b'0', "", b"malo"),
            ],
        );
        assert!(extraer_tar_gz(&tar2, &dest2).is_err());
        assert!(!dest2.join("fuera").exists());
    }

    #[test]
    fn lista_con_guardada_e_historial() {
        let dir = tempfile::tempdir().unwrap();
        let portal = dir.path().join("portal");
        let versiones = dir.path().join("versiones");
        let guardada = versiones.join("20260101-100000-1.0.0");
        fs::create_dir_all(portal.join("vdi")).unwrap();
        fs::write(
            portal.join("vdi/version.py"),
            "VERSION = \"1.1.0\"\nESQUEMA = 10\n",
        )
        .unwrap();
        fs::create_dir_all(guardada.join("portal/vdi")).unwrap();
        fs::write(guardada.join("portal/vdi/__main__.py"), "").unwrap();
        escribir_json(
            &guardada.join("ficha.json"),
            &json!({"version": "1.0.0", "esquema": 9, "hasta": 1700000000.0}),
        )
        .unwrap();
        escribir_json(
            &versiones.join("historial.json"),
            &json!([
                {"cuando": 1700000000.0, "de": "1.0.0", "a": "1.1.0", "bien": true, "motivo": ""},
                {"cuando": 1700001000.0, "de": "1.1.0", "a": "1.2.0", "bien": false, "motivo": "No arranca."}
            ]),
        )
        .unwrap();

        let c = Cambio::nuevo(
            dir.path().to_path_buf(),
            "vdi-portal".into(),
            true,
            false,
            false,
        );
        let lineas = c.formatear_lista();
        assert_eq!(lineas[0], "Instalada: 1.1.0");
        assert!(lineas[1].starts_with("Guardada:  1.0.0, puesta hasta el "));
        assert!(lineas[2].ends_with(": de la 1.0.0 a la 1.1.0, bien."));
        assert!(lineas[3].ends_with(": de la 1.1.0 a la 1.2.0, se volvió atrás. No arranca."));
    }

    #[test]
    fn orden_agota_plazo_y_mata_proceso() {
        let out = orden_con_duracion("sleep", &["5"], Duration::from_millis(200), 1, None, None);
        assert_eq!(out.status.code(), Some(124));
        assert_eq!(
            String::from_utf8_lossy(&out.stderr),
            "sleep no ha terminado en 1 segundos"
        );
    }

    /// Un `.tar.gz` de archivos sueltos. Sin `fin` queda como una descarga cortada.
    fn tar_gz(ruta: &Path, entradas: &[(&str, u32, &[u8])], fin: bool) {
        use flate2::{Compression, write::GzEncoder};
        let mut gz = GzEncoder::new(Vec::new(), Compression::default());
        for (nombre, modo, datos) in entradas {
            let mut cab = [0u8; 512];
            cab[..nombre.len()].copy_from_slice(nombre.as_bytes());
            cab[100..108].copy_from_slice(format!("{modo:07o}\0").as_bytes());
            cab[124..136].copy_from_slice(format!("{:011o}\0", datos.len()).as_bytes());
            cab[156] = b'0';
            gz.write_all(&cab).unwrap();
            gz.write_all(datos).unwrap();
            gz.write_all(&vec![0; (512 - datos.len() % 512) % 512])
                .unwrap();
        }
        if fin {
            gz.write_all(&[0u8; 1024]).unwrap();
        }
        let mut bytes = gz.finish().unwrap();
        if !fin {
            bytes.truncate(bytes.len() - 8);
        }
        fs::write(ruta, bytes).unwrap();
    }

    #[test]
    fn rechaza_tar_gz_cortado() {
        let dir = tempfile::tempdir().unwrap();
        let tar = dir.path().join("v.tar.gz");
        let entradas: [(&str, u32, &[u8]); 1] = [("vdi/__main__.py", 0o644, b"pass\n")];
        tar_gz(&tar, &entradas, true);
        assert!(extraer_tar_gz(&tar, &dir.path().join("bien")).is_ok());
        tar_gz(&tar, &entradas, false);
        assert!(extraer_tar_gz(&tar, &dir.path().join("mal")).is_err());
    }

    #[test]
    fn rechaza_tar_con_un_archivo_a_medias() {
        use flate2::{Compression, write::GzEncoder};
        let dir = tempfile::tempdir().unwrap();
        let tar = dir.path().join("v.tar.gz");
        // El gzip está entero; dentro, el tar se acaba antes que el archivo que anuncia.
        let mut cab = [0u8; 512];
        cab[..4].copy_from_slice(b"a.py");
        cab[124..136].copy_from_slice(b"00000001000\0");
        cab[156] = b'0';
        let mut gz = GzEncoder::new(File::create(&tar).unwrap(), Compression::default());
        gz.write_all(&cab).unwrap();
        gz.write_all(b"solo esto").unwrap();
        gz.finish().unwrap();
        assert!(extraer_tar_gz(&tar, &dir.path().join("d")).is_err());
    }

    #[test]
    fn el_archivo_no_elige_permisos_de_escritura_para_otros() {
        let dir = tempfile::tempdir().unwrap();
        let tar = dir.path().join("v.tar.gz");
        tar_gz(
            &tar,
            &[("abierto.py", 0o666, b"x"), ("guion.sh", 0o4777, b"x")],
            true,
        );
        let destino = dir.path().join("d");
        assert!(extraer_tar_gz(&tar, &destino).is_ok());
        let modo = |n: &str| fs::metadata(destino.join(n)).unwrap().mode() & 0o7777;
        assert_eq!(modo("abierto.py"), 0o644);
        assert_eq!(modo("guion.sh"), 0o755);
    }
}
