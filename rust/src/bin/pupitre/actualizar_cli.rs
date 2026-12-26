//! Cambio de versión con vuelta atrás: `pupitre actualizar`.
//! Sigue a `vdi/actualizar.py`: argumentos, mensajes, bloqueo, `.estado.json`,
//! `historial.json`, extracción segura de `.tar.gz`/`.zip`, copia de base y vuelta atrás.
use crate::Error;
use chrono::{DateTime, Local};
use rusqlite::{Connection, OpenFlags, OptionalExtension, backup};
use rustix::{
    fs::{CWD, FlockOperation, RenameFlags, flock, renameat_with},
    process::{Pid, Signal, geteuid, kill_process_group},
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, HashSet},
    env, fmt,
    fs::{self, DirBuilder, File, OpenOptions},
    io::{self, BufRead, IsTerminal, Read, Write},
    os::unix::{
        fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, symlink},
        process::{CommandExt, ExitStatusExt},
    },
    path::{Path, PathBuf},
    process::{Command, ExitStatus, Output, Stdio},
    sync::{
        atomic::{AtomicBool, Ordering::Relaxed},
        mpsc,
    },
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

/// La versión recién puesta no funciona: hay que volver. Lo demás son errores corrientes.
#[derive(Debug)]
struct NoVa(String);
impl fmt::Display for NoVa {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}
impl std::error::Error for NoVa {}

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
    texto.match_indices("novnc-").find_map(|(i, marca)| {
        let ver = texto[i + marca.len()..].split_once(".tgz")?.0;
        (!ver.is_empty() && ver.bytes().all(|b| b.is_ascii_digit() || b == b'.'))
            .then(|| ver.to_owned())
    })
}

fn quitar(ruta: &Path) -> io::Result<()> {
    match fs::remove_file(ruta) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

fn inodo(ruta: &Path) -> Option<u64> {
    fs::symlink_metadata(ruta).ok().map(|m| m.ino())
}

pub(crate) fn solo_leer(base: &Path) -> Result<Connection, Error> {
    let db = Connection::open_with_flags(
        base,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    db.busy_timeout(Duration::from_secs(10))?;
    Ok(db)
}

/// Copia entera de un solo instante, también con el portal en marcha.
pub(crate) fn copiar_base(origen: &Path, destino: &Path) -> Result<(), Error> {
    quitar(destino)?;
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
        let fin = Instant::now() + Duration::from_secs(30);
        while b.step(-1)? != backup::StepResult::Done {
            if Instant::now() > fin {
                return Err("La base de datos del portal está ocupada.".into());
            }
            thread::sleep(Duration::from_millis(50));
        }
    }
    dest.query_row("PRAGMA journal_mode=DELETE", [], |_| Ok(()))?;
    let ok: String = dest.query_row("PRAGMA integrity_check", [], |r| r.get(0))?;
    if ok != "ok" {
        return Err("La base de datos del portal está dañada. Antes de actualizar, recupera una copia de seguridad.".into());
    }
    drop(dest);
    File::open(destino)?.sync_all()?;
    Ok(())
}

/// Deja una copia privada en su sitio de golpe: nunca queda a medio escribir.
fn poner_copia(origen: &Path, destino: &Path, tmp: &Path) -> Result<(), Error> {
    quitar(tmp)?;
    let mut f = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(tmp)?;
    io::copy(&mut File::open(origen)?, &mut f)?;
    f.sync_all()?;
    fs::rename(tmp, destino)?;
    Ok(())
}

fn ignorado(nombre: &str) -> bool {
    matches!(nombre, ".git" | "__pycache__" | "fotos" | "datos")
        || [".pyc", ".qcow2", ".iso"]
            .iter()
            .any(|x| nombre.ends_with(x))
}

/// `ajeno`: lo que da la persona. Se salta lo que no es del programa y se copia lo que hay detrás de los enlaces. Lo nuestro se copia tal cual.
fn copiar_arbol(origen: &Path, destino: &Path, ajeno: bool) -> Result<(), Error> {
    fs::create_dir_all(destino)?;
    for entrada in fs::read_dir(origen)? {
        let entrada = entrada?;
        let nombre = entrada.file_name();
        if ajeno && ignorado(&nombre.to_string_lossy()) {
            continue;
        }
        let (src, dst) = (entrada.path(), destino.join(&nombre));
        let meta = if ajeno {
            fs::metadata(&src)
        } else {
            fs::symlink_metadata(&src)
        }
        .map_err(|e| format!("No se puede leer {}: {e}", src.display()))?;
        if meta.is_symlink() {
            symlink(fs::read_link(&src)?, &dst)?;
        } else if meta.is_dir() {
            copiar_arbol(&src, &dst, ajeno)?;
        } else if meta.is_file() {
            fs::copy(&src, &dst)?;
        } else {
            return Err(format!("{} no es un archivo normal.", src.display()).into());
        }
    }
    Ok(())
}

fn mkdir_privado(ruta: &Path) -> io::Result<()> {
    DirBuilder::new().recursive(true).mode(0o700).create(ruta)
}

/// La biblioteca estándar de Python ya sabe abrir los dos formatos sin salirse de la carpeta.
const EXTRAER: &str = "\
import sys, tarfile, zipfile
origen, suelto, tope = sys.argv[1], sys.argv[2], int(sys.argv[3])
try:
    es_zip = zipfile.is_zipfile(origen)
    with zipfile.ZipFile(origen) if es_zip else tarfile.open(origen) as t:
        if sum(i.file_size if es_zip else i.size for i in (t.infolist() if es_zip else t.getmembers())) > tope:
            sys.exit(2)
        t.extractall(suelto, **({} if es_zip else {'filter': 'data'}))
except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError, ValueError, RuntimeError, NotImplementedError, __import__('zlib').error):
    sys.exit(3)
";
/// Compila sin ejecutar nada. Dice el primer archivo que no vale.
const COMPILAR: &str = "\
import pathlib, sys
d = pathlib.Path(sys.argv[1])
for f in sorted(d.rglob('*.py')):
    try:
        compile(f.read_bytes(), str(f.relative_to(d)), 'exec')
    except (SyntaxError, ValueError):
        print(f.relative_to(d)); sys.exit(3)
";

/// Desde que se para el portal, dejarlo a mitad sería dejarlo parado: ni Ctrl+C ni cerrar la terminal cortan esto ni a sus hijos.
static FIRME: AtomicBool = AtomicBool::new(false);
fn no_cortar() -> Result<(), Error> {
    use tokio::signal::unix::{SignalKind, signal};
    if !FIRME.load(Relaxed) {
        for s in [
            SignalKind::interrupt(),
            SignalKind::terminate(),
            SignalKind::hangup(),
        ] {
            drop(signal(s)?); // tokio deja puesto su manejador aunque nadie escuche
        }
        FIRME.store(true, Relaxed);
    }
    Ok(())
}

type Entorno = [(String, String)];
fn orden(prog: &str, args: &[&str], plazo: u64, entorno: &Entorno, donde: Option<&Path>) -> Output {
    let mal = |codigo: i32, texto: String| Output {
        status: ExitStatus::from_raw(codigo << 8),
        stdout: Vec::new(),
        stderr: texto.into_bytes(),
    };
    let firme = FIRME.load(Relaxed);
    let mut cmd = Command::new(prog);
    cmd.args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .envs(entorno.iter().map(|(k, v)| (k, v)));
    if firme {
        cmd.process_group(0);
    }
    if let Some(d) = donde {
        cmd.current_dir(d);
    }
    let mut hijo = match cmd.spawn() {
        Ok(h) => h,
        Err(e) => return mal(127, format!("{prog}: {e}")),
    };
    fn leer(r: Option<impl Read + Send + 'static>) -> mpsc::Receiver<Vec<u8>> {
        let (pon, coge) = mpsc::channel();
        thread::spawn(move || {
            let mut v = Vec::new();
            if let Some(mut r) = r {
                let _ = r.read_to_end(&mut v);
            }
            let _ = pon.send(v);
        });
        coge
    }
    let (sale, falla) = (leer(hijo.stdout.take()), leer(hijo.stderr.take()));
    let fin = Instant::now() + Duration::from_secs(plazo);
    let queda = || fin.saturating_duration_since(Instant::now());
    if let (Ok(stdout), Ok(stderr)) = (sale.recv_timeout(queda()), falla.recv_timeout(queda())) {
        loop {
            match hijo.try_wait() {
                Ok(Some(status)) => {
                    return Output {
                        status,
                        stdout,
                        stderr,
                    };
                }
                Ok(None) if !queda().is_zero() => thread::sleep(Duration::from_millis(10)),
                _ => break,
            }
        }
    }
    if firme && let Some(p) = Pid::from_raw(hijo.id() as i32) {
        let _ = kill_process_group(p, Signal::KILL);
    }
    let _ = hijo.kill();
    let _ = hijo.wait();
    mal(124, format!("{prog} no ha terminado en {plazo} segundos"))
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
    let s = rustix::fs::statvfs(ruta)?;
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

/// Un escritorio que estaba en marcha: uuid, número y nombre.
type Vivo = (String, String, String);

/// Lo que hay apuntado en `.en-curso.json`. Las carpetas se reconocen por su inodo, que no cambia al moverlas.
struct Marca {
    de: String,
    a: String,
    guarda: String,
    cuando: f64,
    portal: u64,
    venv: Option<u64>,
}
impl Marca {
    fn leer(ruta: &Path) -> Result<Option<Self>, Error> {
        let texto = match fs::read_to_string(ruta) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
            t => t?,
        };
        let v: Value = serde_json::from_str(&texto).unwrap_or_default();
        let t = |k: &str| v[k].as_str().map(str::to_owned);
        let m = (|| {
            Some(Self {
                de: t("de")?,
                a: t("a")?,
                guarda: t("guarda")
                    .filter(|g| !g.is_empty() && !g.starts_with('.') && !g.contains('/'))?,
                cuando: v["cuando"].as_f64()?,
                portal: v["portal"].as_u64()?,
                venv: match &v["venv"] {
                    Value::Null => None,
                    x => Some(x.as_u64()?),
                },
            })
        })();
        // Seguir como si nada borraría la única copia de la versión de antes.
        m.map(Some).ok_or_else(|| {
            format!(
                "Hay una actualización a medias y no se entiende lo que dejó apuntado en {}. No se ha tocado nada.",
                ruta.display()
            )
            .into()
        })
    }
    fn json(&self) -> Value {
        json!({"de": self.de, "a": self.a, "guarda": self.guarda, "cuando": self.cuando, "portal": self.portal, "venv": self.venv})
    }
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
    en_curso: PathBuf,
    unidad: PathBuf,
    /// Cuánto tiene que aguantar en pie para darla por buena.
    calma: f64,
    entorno: BTreeMap<String, String>,
    datos: PathBuf,
    base: PathBuf,
}

impl Cambio {
    fn nuevo(raiz: PathBuf, servicio: String, si: bool, con_gente: bool, perder: bool) -> Self {
        let versiones = raiz.join("versiones");
        let unidades = env::var_os("UNIDADES")
            .filter(|s| !s.is_empty())
            .map_or_else(|| expandir_home("~/.config/systemd/user"), PathBuf::from);
        Self {
            portal: raiz.join("portal"),
            venv: raiz.join("venv"),
            obra: versiones.join(".nueva"),
            en_curso: versiones.join(".en-curso.json"),
            unidad: unidades.join(format!("{servicio}.service")),
            calma: env::var("PUPITRE_CALMA")
                .ok()
                .and_then(|s| s.parse().ok())
                .unwrap_or(10.0),
            entorno: BTreeMap::new(),
            datos: raiz.join("datos"),
            base: raiz.join("datos/portal.db"),
            versiones,
            raiz,
            servicio,
            si,
            con_gente,
            perder,
        }
    }

    fn sc(&self, args: &[&str]) -> Output {
        orden("systemctl", &[&["--user"], args].concat(), 150, &[], None)
    }

    /// `None` si systemd no contesta: entonces no se sabe si el portal está parado.
    fn mirar_situacion(&self) -> Option<(u32, String, String)> {
        let out = self.sc(&["show", &self.servicio, "-p", "MainPID,ActiveState,SubState"]);
        let texto = String::from_utf8_lossy(&out.stdout);
        let dato = |k: &str| {
            texto
                .lines()
                .filter_map(|l| l.split_once('='))
                .find(|(x, _)| *x == k)
                .map(|(_, v)| v.to_owned())
        };
        out.status.success().then_some(())?;
        Some((
            dato("MainPID")?.parse().ok()?,
            dato("ActiveState").unwrap_or_default(),
            dato("SubState").unwrap_or_default(),
        ))
    }
    fn situacion(&self) -> Result<(u32, String, String), Error> {
        self.mirar_situacion()
            .ok_or_else(|| "No se puede preguntar a systemd cómo está el portal.".into())
    }
    fn parar(&self) -> Result<(), Error> {
        self.sc(&["stop", &self.servicio]);
        match self.mirar_situacion() {
            Some((0, ..)) => Ok(()),
            _ => Err("El portal no se ha dejado parar.".into()),
        }
    }

    /// El de verdad, si el portal está en marcha: ahí ya están los cambios hechos con «systemctl edit».
    fn leer_entorno(&mut self) -> Result<(), Error> {
        let pid = self.situacion()?.0;
        let mut mapa = BTreeMap::new();
        let mut meter = |linea: &str| {
            if let Some((k, v)) = linea.split_once('=')
                && k.len() > 4
                && k.starts_with("VDI_")
                && k.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_')
            {
                mapa.insert(k.to_owned(), v.to_owned());
            }
        };
        fs::read_to_string(self.raiz.join("portal.conf"))
            .unwrap_or_default()
            .lines()
            .for_each(&mut meter);
        if pid > 0 {
            fs::read(format!("/proc/{pid}/environ"))
                .unwrap_or_default()
                .split(|&b| b == 0)
                .for_each(|t| meter(&String::from_utf8_lossy(t)));
        }
        self.datos = mapa
            .get("VDI_DATOS")
            .filter(|s| !s.is_empty())
            .map_or_else(|| self.raiz.join("datos"), PathBuf::from);
        self.base = self.datos.join("portal.db");
        self.entorno = mapa;
        Ok(())
    }

    /// Lo que dice /api/yo.
    fn contesta(&self) -> Option<Value> {
        let valor = |k: &str, d: &str| self.entorno.get(k).map_or(d, String::as_str).to_owned();
        let (escucha, puerto) = (
            valor("VDI_ESCUCHA", "127.0.0.1"),
            valor("VDI_PUERTO", "8088"),
        );
        let host = match escucha.as_str() {
            "0.0.0.0" | "::" | "" => "127.0.0.1".into(),
            a if a.contains(':') => format!("[{a}]"),
            _ => escucha,
        };
        let cliente = reqwest::blocking::Client::builder()
            .no_proxy()
            .danger_accept_invalid_certs(true) // es este mismo equipo
            .timeout(Duration::from_secs(5))
            .build()
            .ok()?;
        ["http", "https"].iter().find_map(|x| {
            let r = cliente
                .get(format!("{x}://{host}:{puerto}/api/yo"))
                .send()
                .ok()?
                .error_for_status()
                .ok()?;
            let mut cuerpo = Vec::new();
            r.take(100_000).read_to_end(&mut cuerpo).ok()?;
            serde_json::from_slice::<Value>(&cuerpo)
                .ok()
                .filter(|v| v.get("configurado").is_some())
        })
    }

    fn estado(&self, pid: u32) -> Option<Value> {
        let val = leer_json(&self.datos.join(".estado.json"))?;
        estado_desde_valor(&val, pid, ahora()).cloned()
    }

    fn encendidos(&self) -> Result<HashSet<String>, Error> {
        let out = orden(
            "virsh",
            &["-c", "qemu:///system", "list", "--uuid"],
            30,
            &[],
            None,
        );
        if !out.status.success() {
            return Err("No se puede preguntar a libvirt qué máquinas están en marcha. Reinicia el servidor si sigue así, y vuelve a intentarlo.".into());
        }
        Ok(String::from_utf8_lossy(&out.stdout)
            .split_whitespace()
            .map(str::to_owned)
            .collect())
    }

    /// Los escritorios del portal que están encendidos.
    fn en_marcha(&self) -> Result<Vec<Vivo>, Error> {
        let vivos = self.encendidos()?;
        if !self.base.exists() {
            return Ok(Vec::new());
        }
        let db = solo_leer(&self.base)?;
        let mut q =
            db.prepare("SELECT uuid, id, nombre FROM escritorios WHERE uuid IS NOT NULL")?;
        let todos = q
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
            .collect::<Result<Vec<Vivo>, _>>()?;
        Ok(todos.into_iter().filter(|e| vivos.contains(&e.0)).collect())
    }

    fn numero(&self) -> Result<i64, Error> {
        if !self.base.exists() {
            return Ok(0);
        }
        Ok(solo_leer(&self.base)?.query_row("PRAGMA user_version", [], |r| r.get(0))?)
    }

    fn pregunta(&self, texto: &str) -> Result<(), Error> {
        if self.si {
            return Ok(());
        }
        if !io::stdin().is_terminal() {
            return Err("Hace falta confirmar. Ejecútalo en una terminal o añade --si.".into());
        }
        print!("{texto} Escribe «si» para seguir: ");
        let _ = io::stdout().flush();
        let mut linea = String::new();
        io::stdin().lock().read_line(&mut linea)?;
        if !matches!(linea.trim().to_lowercase().as_str(), "si" | "sí" | "s") {
            return Err("No se ha cambiado nada.".into());
        }
        Ok(())
    }

    fn sin_molestar(&self) -> Result<(), Error> {
        let pid = self.situacion()?.0;
        if pid == 0 {
            di("El portal está parado: no hay nadie dentro.");
            return Ok(());
        }
        let Some(texto) = aviso_sin_molestar(pid, self.estado(pid).as_ref()) else {
            di("No hay nadie usando un escritorio.");
            return Ok(());
        };
        if self.si && !self.con_gente {
            return Err(format!(
                "{texto} No se ha cambiado nada. Para seguir igualmente, añade --con-gente."
            )
            .into());
        }
        di(&texto);
        self.pregunta("¿Seguir de todos modos?")
    }

    fn vaciar_obra(&self) -> Result<(), Error> {
        let _ = fs::remove_dir_all(&self.obra);
        DirBuilder::new()
            .mode(0o700)
            .create(&self.obra)
            .map_err(|e| format!("No se puede preparar {}: {e}", self.obra.display()).into())
    }

    /// Deja la versión nueva en versiones/.nueva/portal. No toca el original.
    fn traer(&self, origen: &Path) -> Result<PathBuf, Error> {
        self.vaciar_obra()?;
        let (nueva, suelto) = (self.obra.join("portal"), self.obra.join("suelto"));
        let vale = |d: &Path| d.join("vdi/__main__.py").is_file();
        if origen.is_dir() {
            if !vale(origen) {
                return Err(
                    format!("En {} no hay una versión de Pupitre.", origen.display()).into(),
                );
            }
            copiar_arbol(origen, &nueva, true)?;
            return Ok(nueva);
        }
        if !origen.is_file() {
            return Err(format!("No existe {}.", origen.display()).into());
        }
        let nombre = origen.file_name().unwrap_or_default().to_string_lossy();
        let (de, a, tope) = (
            origen.to_string_lossy(),
            suelto.to_string_lossy(),
            MAX_ARCHIVO.to_string(),
        );
        let r = orden(
            "python3",
            &["-I", "-c", EXTRAER, &de, &a, &tope],
            600,
            &[],
            None,
        );
        match r.status.code() {
            Some(0) => {}
            Some(2) => {
                return Err(
                    "Ese archivo es demasiado grande para ser una versión de Pupitre.".into(),
                );
            }
            _ => {
                return Err(format!("No se puede abrir {nombre}: está dañado o no es un archivo .tar.gz ni .zip. No se ha cambiado nada.").into());
            }
        }
        let mut sitios = fs::read_dir(&suelto)
            .into_iter()
            .flatten()
            .map(|e| e.map(|e| e.path()))
            .collect::<Result<Vec<_>, _>>()?;
        sitios.sort();
        sitios.insert(0, suelto.clone()); // a veces todo viene dentro de otra carpeta
        let Some(d) = sitios.iter().find(|d| vale(d)) else {
            return Err(format!("En {nombre} no hay una versión de Pupitre.").into());
        };
        fs::rename(d, &nueva)?;
        let _ = fs::remove_dir_all(&suelto);
        Ok(nueva)
    }

    /// Antes de parar nada: que no sea más vieja y que esté entera.
    fn revisar(&self, nueva: &Path) -> Result<(String, String), Error> {
        let (de, _) = version_de(&self.portal);
        let (a, n) = version_de(nueva);
        di(&format!("Instalada: {de}. Nueva: {a}."));
        if a == SIN_NUMERO || n < self.numero()? || partes_de(&a) < partes_de(&de) {
            return Err(format!("La {a} es anterior a la que tienes ({de}) y no entendería tus datos. No se ha cambiado nada. Para volver a una guardada: bash actualizar.sh --volver").into());
        }
        if a == de {
            di("Es el mismo número de versión que ya tienes.");
        }
        let r = orden(
            "python3",
            &["-I", "-c", COMPILAR, &nueva.to_string_lossy()],
            300,
            &[],
            None,
        );
        if !r.status.success() {
            let cual = String::from_utf8_lossy(if r.stdout.is_empty() {
                &r.stderr
            } else {
                &r.stdout
            });
            return Err(format!(
                "La versión nueva está incompleta o dañada ({}). No se ha cambiado nada.",
                cual.trim()
                    .lines()
                    .last()
                    .unwrap_or("no se ha podido mirar")
            )
            .into());
        }
        Ok((de, a))
    }

    fn cabe(&self, nueva: &Path, con_venv: bool) -> Result<(), Error> {
        let base = fs::metadata(&self.base).map_or(0, |m| m.len());
        let falta = tamano(nueva) + 3 * base + if con_venv { 400 * MIB } else { 0 } + 200 * MIB;
        let libre = espacio_libre(&self.raiz)?;
        if libre < falta {
            return Err(format!(
                "No hay sitio: hacen falta {} MB en {} y quedan {} MB. No se ha cambiado nada.",
                falta / MIB,
                self.raiz.display(),
                libre / MIB
            )
            .into());
        }
        Ok(())
    }

    fn mismas_bibliotecas(&self, nueva: &Path) -> bool {
        self.venv.join("bin/python").exists()
            && requisitos(nueva).is_some()
            && requisitos(&self.portal) == requisitos(nueva)
    }

    /// noVNC y, si hacen falta otras bibliotecas, un entorno de Python nuevo. El que está en uso no se toca.
    fn piezas(&self, nueva: &Path) -> Result<Option<PathBuf>, Error> {
        let venv = (!self.mismas_bibliotecas(nueva)).then(|| self.obra.join("venv"));
        let visor = |d: &Path| d.join("web/novnc/core/rfb.js").is_file();
        if !visor(nueva) && visor(&self.portal) && novnc(&self.portal) == novnc(nueva) {
            copiar_arbol(
                &self.portal.join("web/novnc"),
                &nueva.join("web/novnc"),
                true,
            )?;
        }
        if venv.is_some() {
            di("Descargando las bibliotecas que pide la versión nueva…");
        }
        let r = orden(
            "bash",
            &[
                &nueva.join("instalar.sh").to_string_lossy(),
                if venv.is_some() {
                    "--preparar"
                } else {
                    "--solo-novnc"
                },
            ],
            1200,
            &[
                ("PUPITRE".into(), self.raiz.to_string_lossy().into()),
                (
                    "VENV".into(),
                    venv.as_ref().unwrap_or(&self.venv).to_string_lossy().into(),
                ),
            ],
            None,
        );
        if !r.status.success() {
            return Err(format!("No se han podido descargar las piezas de la versión nueva. ¿Tiene internet el servidor? No se ha cambiado nada.\n{}", cola(&texto_salida(&r), 12)).into());
        }
        Ok(venv)
    }

    /// La versión nueva abre una copia de la base y prepara la página principal, sin tocar libvirt ni los datos de verdad.
    fn ensayar(&self, nueva: &Path, venv: Option<&Path>) -> Result<(), Error> {
        if !self.base.exists() {
            return Ok(());
        }
        di("Ensayando con una copia de tus datos…");
        let d = self.obra.join("ensayo");
        mkdir_privado(&d)?;
        copiar_base(&self.base, &d.join("portal.db"))?;
        let mut entorno = self.entorno.clone();
        entorno.insert("VDI_DATOS".into(), d.to_string_lossy().into());
        entorno.insert("PYTHONDONTWRITEBYTECODE".into(), "1".into());
        let r = orden(
            &venv
                .unwrap_or(&self.venv)
                .join("bin/python")
                .to_string_lossy(),
            &["-m", "vdi.actualizar", "--ensayo", &d.to_string_lossy()],
            300,
            &entorno.into_iter().collect::<Vec<_>>(),
            Some(nueva),
        );
        let _ = fs::remove_dir_all(&d);
        if r.status.success() {
            return Ok(());
        }
        let (salida, detalle) = (texto_salida(&r), self.versiones.join("ultimo-fallo.txt"));
        fs::write(
            &detalle,
            format!(
                "{}. Ensayo de la {}.\n\n{salida}",
                fecha(ahora()),
                version_de(nueva).0
            ),
        )?;
        Err(format!("La versión nueva no funciona con tus datos: ha fallado el ensayo. No se ha cambiado nada y el portal sigue como estaba.\n{}\nEl resto está en {}", cola(&salida, 1), detalle.display()).into())
    }

    /// Cambia la base de datos de golpe. Los restos de la otra (-wal, -shm) se quitan antes: SQLite los aplicaría encima.
    fn poner_base(&self, copia: &Path) -> Result<(), Error> {
        let tmp = self.datos.join(".portal.db.vuelve");
        let lista = self.datos.join(".portal.db.lista");
        for x in [".portal.db.lista-wal", ".portal.db.lista-shm"] {
            quitar(&self.datos.join(x))?;
        }
        poner_copia(copia, &lista, &tmp)?;
        // La guardada va sin diario WAL y el portal de Rust no arranca sin él. Al cerrar no queda nada al lado.
        Connection::open(&lista)?.query_row("PRAGMA journal_mode=WAL", [], |_| Ok(()))?;
        for x in ["portal.db-wal", "portal.db-shm"] {
            quitar(&self.datos.join(x))?;
        }
        fs::rename(&lista, &self.base)?;
        Ok(())
    }

    /// Devuelve a su sitio lo que haya llegado a cambiar. Se puede repetir: si algo falla aquí, lo guardado y lo apuntado siguen ahí.
    fn deshacer(&self, m: &Marca) -> Result<bool, Error> {
        let guarda = self.versiones.join(&m.guarda);
        self.deshacer_en(m, &guarda).map_err(|e| {
            format!(
                "No se ha podido terminar de volver a la {}: {e} Lo de antes sigue guardado en {}. Arréglalo y repite la orden.",
                m.de,
                guarda.display()
            )
            .into()
        })
    }
    fn deshacer_en(&self, m: &Marca, guarda: &Path) -> Result<bool, Error> {
        if !guarda.join("ficha.json").is_file() {
            return Err("Falta la copia de la versión anterior.".into());
        }
        self.parar()?;
        for (sitio, nombre, ino) in [
            (&self.portal, "portal", Some(m.portal)),
            (&self.venv, "venv", m.venv),
        ] {
            if ino.is_none() || inodo(sitio) == ino {
                continue;
            }
            let vieja = [guarda.join(nombre), self.obra.join(nombre)]
                .into_iter()
                .find(|d| inodo(d) == ino)
                .ok_or_else(|| format!("No aparece la carpeta «{nombre}» de antes."))?;
            canjear(&vieja, sitio)?;
        }
        if guarda.join("servicio").exists() {
            fs::write(&self.unidad, fs::read(guarda.join("servicio"))?)?;
            self.sc(&["daemon-reload"]);
        }
        if guarda.join("portal.db").exists() {
            self.poner_base(&guarda.join("portal.db"))?;
        }
        if guarda.join("secretos.json").exists() {
            poner_copia(
                &guarda.join("secretos.json"),
                &self.datos.join("secretos.json"),
                &self.datos.join(".secretos.json.vuelve"),
            )?;
        }
        self.sc(&["start", &self.servicio]);
        let fin = Instant::now() + Duration::from_secs(60);
        let mut bien = false;
        while !bien && Instant::now() < fin {
            thread::sleep(Duration::from_millis(500));
            bien = self.contesta().is_some();
        }
        quitar(&self.en_curso)?;
        let _ = fs::remove_dir_all(&self.obra);
        if bien {
            let _ = fs::remove_dir_all(guarda);
        }
        Ok(bien)
    }

    /// ¿Lo ha parado alguien mientras se comprobaba? Entonces no es culpa de la versión.
    fn a_proposito(&self, id: &str, nombre: &str) -> Result<bool, Error> {
        let db = solo_leer(&self.base)?;
        let aviso: Option<Option<String>> = db
            .query_row("SELECT aviso FROM escritorios WHERE id=?", [id], |r| {
                r.get(0)
            })
            .optional()?;
        if aviso.is_none_or(|a| a.is_some_and(|a| !a.is_empty())) {
            return Ok(true);
        }
        Ok(db.query_row(
            "SELECT EXISTS(SELECT 1 FROM registro WHERE cuando>? AND instr(que,?))",
            (ahora() - 180.0, format!("«{nombre}»")),
            |r| r.get(0),
        )?)
    }

    /// Da `NoVa` si el portal no contesta, se cae, no está como estaba o ha perdido algún escritorio.
    fn comprobar(
        &self,
        version: &str,
        estaba: Option<&Value>,
        antes: &[Vivo],
    ) -> Result<(), Error> {
        let no_va = |t: &str| Err(NoVa(t.into()).into());
        let fin = Instant::now() + Duration::from_secs(90);
        let (mut desde, mut visto) = (None::<Instant>, 0);
        let habla = version != SIN_NUMERO; // las de antes no apuntan su estado: basta con que contesten
        let d = loop {
            thread::sleep(Duration::from_millis(500));
            // Si systemd no contesta un momento, no es que se haya caído: se vuelve a mirar hasta el plazo.
            let Some((pid, activo, sub)) = self.mirar_situacion() else {
                if Instant::now() > fin {
                    return no_va("No se puede preguntar a systemd cómo está el portal.");
                }
                continue;
            };
            if activo == "failed" || sub == "auto-restart" || (visto != 0 && pid != visto) {
                return no_va("La versión nueva se cierra sola al arrancar.");
            }
            visto = pid;
            let e = if habla {
                self.estado(pid)
            } else {
                Some(json!({"listo": true, "version": version}))
            };
            if e.as_ref().is_some_and(|e| {
                !matches!(&e["fallo"], Value::Null | Value::Bool(false)) && e["fallo"] != ""
            }) {
                return no_va(
                    "La versión nueva arranca, pero no puede enseñar su página principal.",
                );
            }
            let listo = e.is_some_and(|e| e["listo"] == true && e["version"] == version);
            if let Some(d) = listo.then(|| self.contesta()).flatten() {
                if desde
                    .get_or_insert_with(Instant::now)
                    .elapsed()
                    .as_secs_f64()
                    >= self.calma
                {
                    break d;
                }
            } else if desde.is_some() {
                return no_va("La versión nueva ha dejado de contestar.");
            } else if Instant::now() > fin {
                return no_va("La versión nueva no contesta.");
            }
        };
        if estaba.is_some_and(|x| x["configurado"] != d["configurado"]) {
            return no_va("La versión nueva no encuentra las cuentas.");
        }
        let vivos = self.encendidos()?;
        let mut perdidos = 0;
        for (u, id, nombre) in antes {
            if !vivos.contains(u) && !self.a_proposito(id, nombre)? {
                perdidos += 1;
            }
        }
        match perdidos {
            0 => {}
            1 => return no_va("Se ha parado un escritorio que estaba en marcha."),
            n => {
                return no_va(&format!(
                    "Se han parado {n} escritorios que estaban en marcha."
                ));
            }
        }
        if antes.is_empty() {
            return Ok(());
        }
        let db = solo_leer(&self.base)?;
        for (u, id, _) in antes.iter().filter(|x| vivos.contains(&x.0)) {
            let mal: bool = db.query_row(
                "SELECT EXISTS(SELECT 1 FROM escritorios WHERE id=? AND uuid=? AND estado='error')",
                [id, u],
                |r| r.get(0),
            )?;
            if mal {
                return no_va(
                    "La versión nueva no reconoce los escritorios que estaban en marcha.",
                );
            }
        }
        Ok(())
    }

    /// Copia de la base, de los secretos y del servicio, con el portal parado. Desde que se apunta la marca hay algo que deshacer.
    fn guardar(
        &self,
        guarda: &Path,
        previo: Option<&str>,
        de: &str,
        a: &str,
        con_venv: bool,
    ) -> Result<Marca, Error> {
        if self.base.exists() {
            copiar_base(&self.base, &guarda.join("portal.db"))?;
        }
        let secretos = self.datos.join("secretos.json");
        if secretos.exists() {
            poner_copia(
                &secretos,
                &guarda.join("secretos.json"),
                &guarda.join(".secretos"),
            )?;
        }
        if let Some(p) = previo {
            fs::write(guarda.join("servicio"), p)?;
        }
        escribir_json(
            &guarda.join("ficha.json"),
            &json!({"version": de, "esquema": version_de(&self.portal).1, "hasta": ahora()}),
        )?;
        let ino = |d: &Path| inodo(d).ok_or_else(|| format!("Falta {}.", d.display()));
        let m = Marca {
            de: de.into(),
            a: a.into(),
            guarda: guarda
                .file_name()
                .unwrap_or_default()
                .to_string_lossy()
                .into(),
            cuando: ahora(),
            portal: ino(&self.portal)?,
            venv: con_venv.then(|| ino(&self.venv)).transpose()?,
        };
        escribir_json(&self.en_curso, &m.json())?;
        Ok(m)
    }

    /// Pone «nueva». venv, base y unidad (texto del servicio): `None` si vale lo que hay. Devuelve si ha salido bien.
    fn cambiar(
        &self,
        nueva: &Path,
        venv: Option<&Path>,
        de: &str,
        a: &str,
        base: Option<&Path>,
        unidad: Option<&str>,
    ) -> Result<bool, Error> {
        let (antes, estaba) = (self.en_marcha()?, self.contesta());
        let activo = self.situacion()?.0 > 0;
        let previo = match fs::read_to_string(&self.unidad) {
            Err(e) if e.kind() == io::ErrorKind::NotFound => None,
            t => Some(t.map_err(|e| {
                format!(
                    "No se puede leer {}: {e}. No se ha cambiado nada.",
                    self.unidad.display()
                )
            })?),
        };
        let guarda = self.versiones.join(nombre_guarda(de));
        // Sin «recursive»: si ya hubiera una con ese nombre, no es nuestra y no se toca.
        DirBuilder::new().mode(0o700).create(&guarda)?;
        let listo = no_cortar().and_then(|()| {
            di("Parando el portal. Los escritorios siguen en marcha…");
            let parado = Instant::now();
            self.parar()
                .map_err(|e| format!("{e} No se ha cambiado nada."))?;
            Ok((
                parado,
                self.guardar(&guarda, previo.as_deref(), de, a, venv.is_some())?,
            ))
        });
        let (parado, m) = match listo {
            Ok(x) => x,
            Err(e) => {
                let _ = fs::remove_dir_all(&guarda);
                if activo {
                    self.sc(&["start", &self.servicio]);
                }
                return Err(e);
            }
        };
        // Con el portal ya parado: la base antigua, con los discos de ahora. Tal cual, sus limpiezas borrarían trabajo.
        let casada = match base {
            Some(b) if self.base.exists() => {
                let destino = self.obra.join("portal.db");
                match crate::volver::casar(b, &guarda.join("portal.db"), &destino) {
                    Ok(_) => Some(destino),
                    Err(e) => {
                        quitar(&self.en_curso)?;
                        let _ = fs::remove_dir_all(&guarda);
                        if activo {
                            self.sc(&["start", &self.servicio]);
                        }
                        return Err(format!("{e} No se ha cambiado nada.").into());
                    }
                }
            }
            x => x.map(Path::to_path_buf),
        };
        if let Err(e) = self.poner(nueva, venv, casada.as_deref(), unidad, &guarda, |c| {
            c.comprobar(a, estaba.as_ref(), &antes)
        }) {
            let (motivo, extra) = if e.is::<NoVa>() {
                (e.to_string(), String::new())
            } else {
                ("Ha fallado el cambio de versión.".into(), e.to_string())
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
                &[],
                None,
            );
            let detalle = self.versiones.join("ultimo-fallo.txt");
            let _ = fs::write(
                &detalle,
                format!(
                    "{}. De {de} a {a}. {motivo}\n{extra}\n\n{}",
                    fecha(ahora()),
                    String::from_utf8_lossy(&registro.stdout)
                ),
            );
            di(&format!("ALGO NO VA. {motivo}\nVolviendo a la {de}…"));
            let bien = self.deshacer(&m)?;
            self.historial(de, a, false, &motivo);
            if !bien {
                return Err(format!("Se ha puesto otra vez la {de} con sus datos, pero el portal no contesta. Mira: journalctl --user -u {}", self.servicio).into());
            }
            di(&format!(
                "El portal funciona otra vez con la {de} y los datos de antes. Ha estado parado {:.0} segundos.\nLos detalles del fallo están en {}",
                parado.elapsed().as_secs_f64(),
                detalle.display()
            ));
            return Ok(false);
        }
        quitar(&self.en_curso)?;
        self.historial(de, a, true, "");
        let _ = fs::remove_dir_all(&self.obra);
        for d in self.guardadas().into_iter().skip(CONSERVAR) {
            let _ = fs::remove_dir_all(d);
        }
        let sigue = match antes.len() {
            0 => String::new(),
            1 => " 1 escritorio sigue en marcha.".into(),
            n => format!(" {n} escritorios siguen en marcha."),
        };
        di(&format!(
            "Hecho: Pupitre {a}.{sigue}\nSi algo no te convence: bash {} --volver",
            self.portal.join("actualizar.sh").display()
        ));
        Ok(true)
    }

    fn poner(
        &self,
        nueva: &Path,
        venv: Option<&Path>,
        base: Option<&Path>,
        unidad: Option<&str>,
        guarda: &Path,
        comprobar: impl FnOnce(&Self) -> Result<(), Error>,
    ) -> Result<(), Error> {
        if let Some(b) = base {
            self.poner_base(b)?;
        }
        canjear(nueva, &self.portal)?;
        fs::rename(nueva, guarda.join("portal"))?;
        if let Some(v) = venv {
            canjear(v, &self.venv)?;
            fs::rename(v, guarda.join("venv"))?;
        }
        if let Some(u) = unidad {
            fs::write(&self.unidad, u)?;
            self.sc(&["daemon-reload"]);
        } else {
            let unidades = self.unidad.parent().unwrap_or(Path::new("."));
            let r = orden(
                "bash",
                &[
                    &self.portal.join("instalar.sh").to_string_lossy(),
                    "--configurar",
                ],
                120,
                &[
                    ("PUPITRE".into(), self.raiz.to_string_lossy().into()),
                    ("SERVICIO".into(), self.servicio.clone()),
                    ("UNIDADES".into(), unidades.to_string_lossy().into()),
                ],
                None,
            );
            if !r.status.success() {
                return Err(NoVa(format!(
                    "No se ha podido preparar el servicio. {}",
                    cola(&String::from_utf8_lossy(&r.stderr), 3)
                ))
                .into());
            }
        }
        di("Arrancando y comprobando…");
        self.sc(&["start", &self.servicio]);
        comprobar(self)
    }

    fn historial(&self, de: &str, a: &str, bien: bool, motivo: &str) {
        let ruta = self.versiones.join("historial.json");
        let mut h = match leer_json(&ruta) {
            Some(Value::Array(h)) => h,
            _ => Vec::new(),
        };
        h.push(json!({"cuando": ahora(), "de": de, "a": a, "bien": bien, "motivo": motivo}));
        h.drain(..h.len().saturating_sub(30));
        if let Err(e) = escribir_json(&ruta, &h.into()) {
            di(&format!("No se ha podido apuntar en el historial: {e}"));
        }
    }

    /// Las versiones guardadas, de la más reciente a la más antigua.
    fn guardadas(&self) -> Vec<PathBuf> {
        let mut dirs: Vec<PathBuf> = fs::read_dir(&self.versiones)
            .into_iter()
            .flatten()
            .flatten()
            .filter(|e| !e.file_name().to_string_lossy().starts_with('.'))
            .map(|e| e.path())
            .filter(|p| {
                leer_json(&p.join("ficha.json")).is_some()
                    && p.join("portal/vdi/__main__.py").is_file()
            })
            .collect();
        dirs.sort();
        dirs.reverse();
        dirs
    }

    /// Un corte de luz a mitad de otra actualización.
    fn terminar_lo_de_antes(&mut self) -> Result<(), Error> {
        let Some(m) = Marca::leer(&self.en_curso)? else {
            return Ok(());
        };
        let pid = self.situacion()?.0;
        let listo = pid != 0
            && self
                .estado(pid)
                .is_some_and(|e| e["listo"] == true && e["version"] == *m.a);
        if listo && inodo(&self.portal) != Some(m.portal) && self.contesta().is_some() {
            di(&format!(
                "La actualización anterior se cortó al final, pero la {} funciona. Se queda puesta.",
                m.a
            ));
            quitar(&self.en_curso)?;
            self.historial(&m.de, &m.a, true, "");
            return Ok(());
        }
        di(&format!(
            "La actualización de la {0} a la {1} se quedó a medias el {2}. Hay que volver a la {0} y a los datos de ese momento.",
            m.de,
            m.a,
            fecha(m.cuando)
        ));
        if ahora() - m.cuando > 1800.0 && !self.perder {
            // puede haber trabajo hecho desde entonces
            if self.si {
                return Err("Se perdería lo hecho en el portal desde entonces. Para aceptarlo, añade --perder-lo-nuevo.".into());
            }
            self.pregunta("Se pierde lo hecho en el portal desde entonces.")?;
        }
        no_cortar()?;
        // Tarde, y con la base de antes: casada con los discos de ahora, como al volver a mano.
        let antigua = self.versiones.join(&m.guarda).join("portal.db");
        if ahora() - m.cuando > 1800.0 && antigua.is_file() && self.base.exists() {
            self.parar()?;
            let obra = self.versiones.join(".casada.db");
            if let Err(e) = crate::volver::casar(&antigua, &self.base, &obra) {
                self.sc(&["start", &self.servicio]);
                return Err(format!("{e} No se ha cambiado nada.").into());
            }
            fs::rename(&obra, &antigua)?;
        }
        let bien = self.deshacer(&m)?;
        self.historial(&m.de, &m.a, false, "Se cortó a la mitad.");
        if !bien {
            return Err(format!("Se ha puesto otra vez la {}, pero el portal no contesta. Mira: journalctl --user -u {}", m.de, self.servicio).into());
        }
        self.leer_entorno()
    }

    fn actualizar(&self, origen: &Path) -> Result<bool, Error> {
        if fs::canonicalize(origen).ok() == Some(fs::canonicalize(&self.portal)?) {
            return Err(
                "Di dónde está la versión nueva: bash actualizar.sh <carpeta o archivo>".into(),
            );
        }
        let nueva = self.traer(origen)?;
        let (de, a) = self.revisar(&nueva)?;
        self.cabe(&nueva, !self.mismas_bibliotecas(&nueva))?;
        self.sin_molestar()?;
        self.pregunta(&format!("Se va a pasar de la {de} a la {a}. El portal estará parado unos segundos y los escritorios no se apagan."))?;
        let venv = self.piezas(&nueva)?;
        self.ensayar(&nueva, venv.as_deref())?;
        self.cambiar(&nueva, venv.as_deref(), &de, &a, None, None)
    }

    fn volver(&self) -> Result<bool, Error> {
        let g = self.guardadas();
        let Some(d) = g.first() else {
            return Err("No hay ninguna versión guardada a la que volver.".into());
        };
        let (de, _) = version_de(&self.portal);
        let f = leer_json(&d.join("ficha.json")).unwrap_or_default();
        let (Some(a), Some(esquema), Some(hasta)) = (
            f["version"].as_str(),
            f["esquema"].as_i64(),
            f["hasta"].as_f64(),
        ) else {
            return Err(format!(
                "No se entiende la ficha de {}. No se ha cambiado nada.",
                d.display()
            )
            .into());
        };
        let vieja = self.numero()? > esquema; // si entiende los datos de ahora, no hace falta perder nada
        let antigua = d.join("portal.db");
        di(&format!(
            "Instalada: {de}. Se volvería a la {a}, que estuvo puesta hasta el {}.",
            fecha(hasta)
        ));
        if vieja {
            // Se prueba ya, antes de parar nada: si no cuadra, se dice ahora.
            self.vaciar_obra()?;
            let c = crate::volver::casar(&antigua, &self.base, &self.obra.join("portal.db"))
                .map_err(|e| format!("{e} No se ha cambiado nada."))?;
            let nuevos = match c.nuevos.len() {
                0 => String::new(),
                n => format!(", también los {n} escritorios creados después"),
            };
            di(&format!(
                "OJO: la {a} no entiende los datos de ahora. Volverían las cuentas y los ajustes de ese día y se perdería lo hecho en el portal desde entonces{nuevos}. Los escritorios de antes siguen con su disco de ahora. Lo de ahora se guarda, por si te arrepientes."
            ));
            if !c.nuevos.is_empty() {
                di(&format!(
                    "Dejan de verse (páralos antes): {}.",
                    c.nuevos.join(", ")
                ));
            }
            if !c.sin_disco.is_empty() {
                di(&format!(
                    "Borrados del todo después, vuelven sin disco: {}.",
                    c.sin_disco.join(", ")
                ));
            }
            if !c.discos.is_empty() {
                di(&format!(
                    "{} discos que la {a} no conoce se quedan en el almacén de discos, sin borrarse: {}.",
                    c.discos.len(),
                    c.discos.join(", ")
                ));
            }
            if self.si && !self.perder {
                return Err("Para aceptarlo sin preguntar, añade --perder-lo-nuevo. No se ha cambiado nada.".into());
            }
        } else {
            di("Se conservan las cuentas, los escritorios y los ajustes de ahora.");
        }
        self.cabe(&d.join("portal"), false)?;
        self.sin_molestar()?;
        self.pregunta("¿Volver?")?;
        self.vaciar_obra()?;
        let nueva = self.obra.join("portal");
        copiar_arbol(&d.join("portal"), &nueva, false)?; // la guardada no se toca hasta que haya salido bien
        let venv = if self.mismas_bibliotecas(&nueva) {
            None
        } else {
            let pide = requisitos(&nueva);
            let suyo = g.iter().find(|x| {
                x.join("venv/bin/python").exists() && requisitos(&x.join("portal")) == pide
            });
            if let Some(s) = suyo {
                let v = self.obra.join("venv");
                copiar_arbol(&s.join("venv"), &v, false)?;
                Some(v)
            } else {
                self.piezas(&nueva)?
            }
        };
        let unidad = d.join("servicio");
        let unidad = unidad
            .is_file()
            .then(|| fs::read_to_string(unidad))
            .transpose()?;
        let base = vieja.then_some(antigua.as_path());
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

/// Bloquea: hay que llamarla fuera del hilo de tokio.
pub fn ejecutar(args: Vec<String>) -> Result<(), Error> {
    let (pupitre, home, servicio) = (
        env::var("PUPITRE").ok(),
        env::var("HOME").ok(),
        env::var("SERVICIO").ok(),
    );
    let op = parsear_args(
        &args,
        pupitre.as_deref(),
        home.as_deref(),
        servicio.as_deref(),
    )?;
    if let Some(carpeta) = &op.ensayo {
        let r = orden(
            "python3",
            &["-m", "vdi.actualizar", "--ensayo", carpeta],
            300,
            &[],
            None,
        );
        return if r.status.success() {
            Ok(())
        } else {
            Err(texto_salida(&r).into())
        };
    }
    if geteuid().is_root() {
        return Err("No lo ejecutes como root: usa la cuenta que instaló Pupitre.".into());
    }
    let raiz = expandir_home(&op.carpeta);
    let raiz = fs::canonicalize(&raiz).unwrap_or(raiz);
    let portal = fs::symlink_metadata(raiz.join("portal"));
    if !portal.is_ok_and(|m| m.is_dir()) || !servicio_valido(&op.servicio) {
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
        .truncate(false)
        .mode(0o600)
        .open(c.versiones.join(".cerrojo"))?;
    if flock(&llave, FlockOperation::NonBlockingLockExclusive).is_err() {
        return Err("Ya hay otra actualización en marcha.".into());
    }
    c.leer_entorno()?;
    c.terminar_lo_de_antes()?;
    let origen = match &op.origen {
        Some(o) => expandir_home(o),
        None => env::current_dir()?,
    };
    let res = if op.volver {
        c.volver()
    } else {
        c.actualizar(&origen)
    };
    if !c.en_curso.exists() {
        let _ = fs::remove_dir_all(&c.obra);
    }
    // El motivo ya se ha dicho.
    if !res? {
        std::process::exit(1);
    }
    Ok(())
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
    fn la_base_que_se_vuelve_a_poner_lleva_diario_wal() {
        let dir = tempfile::tempdir().unwrap();
        fs::create_dir(dir.path().join("datos")).unwrap();
        let (base, copia) = (dir.path().join("base.db"), dir.path().join("copia.db"));
        Connection::open(&base)
            .unwrap()
            .execute_batch("PRAGMA journal_mode=WAL; CREATE TABLE t(x); INSERT INTO t VALUES(7)")
            .unwrap();
        copiar_base(&base, &copia).unwrap(); // así se guarda la de antes: en un solo archivo

        let c = Cambio::nuevo(
            dir.path().to_path_buf(),
            "vdi-portal".into(),
            true,
            false,
            false,
        );
        c.poner_base(&copia).unwrap();
        let datos = dir.path().join("datos");
        let quedan: Vec<_> = fs::read_dir(&datos)
            .unwrap()
            .map(|e| e.unwrap().file_name())
            .collect();
        assert_eq!(quedan, ["portal.db"]);
        let db = Connection::open(datos.join("portal.db")).unwrap();
        let (diario, x): (String, i64) = (
            db.query_row("PRAGMA journal_mode", [], |r| r.get(0))
                .unwrap(),
            db.query_row("SELECT x FROM t", [], |r| r.get(0)).unwrap(),
        );
        assert_eq!((diario.as_str(), x), ("wal", 7));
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
}
