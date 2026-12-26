//! Órdenes de consola para copias de seguridad: `pupitre copias listar|comprobar|restaurar <ruta>`.
//! Sigue a `vdi/copias.py` (`otro_nombre`, `cambiar_base`, `restaurar`, `huella_disco`, `main`).
use crate::{
    Error,
    motor::{CARPETA as CARPETA_KVM, POZO as POZO_KVM, almacen::Almacen},
    solo::{
        copias::{
            cifrado::{self, Clave},
            formato::{self, Disco, Manifiesto, Marcha},
        },
        motor::base_escrita,
    },
};
use rand::Rng;
use rusqlite::{Connection, OptionalExtension};
use rustix::fs::{FlockOperation, flock};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    env,
    fs::{self, DirBuilder, File, OpenOptions},
    io::{self, Read, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt},
    path::{Component, Path, PathBuf},
    sync::{
        Arc,
        atomic::AtomicBool,
        mpsc::{self, RecvTimeoutError, TryRecvError},
    },
    thread,
    time::{Duration, UNIX_EPOCH},
};

const GIB: u64 = 1 << 30;
const MARGEN: i64 = 5 * (1 << 30);
const TROZO: usize = 1 << 20;
const URI_KVM: &str = "qemu:///system";

const USO: &str = "\
Uso: pupitre copias listar <carpeta>
     pupitre copias comprobar <copia>
     pupitre copias restaurar <copia>
Restaurar usa VDI_DATOS y VDI_PREFIJO, igual que el portal, y necesita que esté parado y vacío.";

/// Interfaz mínima del almacén de discos que usa la restauración completa.
pub trait AlmacenCopias {
    fn prefijo(&self) -> &str;
    fn preparar(&self) -> Result<(), Error>;
    fn volumenes(&self) -> Result<BTreeSet<String>, Error>;
    fn espacio_libre(&self) -> Result<i64, Error>;
    fn ruta_disco(&self, nombre: &str) -> Result<String, Error>;
    fn borrar_disco(&self, nombre: &str, ajeno: bool) -> Result<(), Error>;
    fn leer_disco(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error>;
    /// Lo que medirá el disco que se va a subir, para reservar antes su sitio.
    fn prever(&self, _nombre: &str, _largo: u64) {}
    fn subir(
        &self,
        nombre: &str,
        datos: &mut dyn Read,
        base: Option<&str>,
        capacidad: i64,
        plantilla: bool,
    ) -> Result<(), Error>;
}

struct AlmacenLibvirt {
    almacen: Almacen,
    prefijo: String,
}
impl AlmacenLibvirt {
    fn nuevo(prefijo: String) -> Self {
        Self {
            almacen: Almacen::paciente(URI_KVM, POZO_KVM, &prefijo),
            prefijo,
        }
    }
}
impl AlmacenCopias for AlmacenLibvirt {
    fn prefijo(&self) -> &str {
        &self.prefijo
    }
    fn preparar(&self) -> Result<(), Error> {
        let c = virt::connect::Connect::open(Some(URI_KVM))?;
        let existe = c
            .list_all_storage_pools(0)?
            .into_iter()
            .any(|p| p.name().ok().as_deref() == Some(POZO_KVM));
        if !existe {
            let xml = format!(
                "<pool type='dir'><name>{POZO_KVM}</name><target><path>{CARPETA_KVM}</path></target></pool>"
            );
            let p = c.define_storage_pool_xml(&xml, 0)?;
            p.build(0)?;
            p.set_autostart(true)?;
        }
        let p = c.lookup_storage_pool_by_name(POZO_KVM)?;
        if !p.is_active()? {
            p.create(0)?;
        }
        Ok(())
    }
    fn volumenes(&self) -> Result<BTreeSet<String>, Error> {
        let vacio = BTreeSet::new();
        Ok(self.almacen.inventario(&vacio)?.into_keys().collect())
    }
    fn espacio_libre(&self) -> Result<i64, Error> {
        Ok(self.almacen.espacio()?.1)
    }
    fn ruta_disco(&self, nombre: &str) -> Result<String, Error> {
        Ok(format!("{CARPETA_KVM}/{nombre}"))
    }
    fn borrar_disco(&self, nombre: &str, ajeno: bool) -> Result<(), Error> {
        self.almacen.borrar_disco(nombre, ajeno)
    }
    fn leer_disco(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        self.almacen.leer_disco(nombre)
    }
    fn subir(
        &self,
        nombre: &str,
        datos: &mut dyn Read,
        base: Option<&str>,
        capacidad: i64,
        plantilla: bool,
    ) -> Result<(), Error> {
        self.almacen
            .subir(nombre, datos, base, Some(capacidad), plantilla)
    }
    fn prever(&self, nombre: &str, largo: u64) {
        self.almacen.prever(nombre, largo);
    }
}

/// Entrada de consola: `pupitre copias listar|comprobar|restaurar <ruta>`.
pub fn ejecutar(args: Vec<String>) -> Result<(), Error> {
    let [que, ruta_str] = args.as_slice() else {
        return Err(USO.into());
    };
    let ruta = fs::canonicalize(ruta_str).unwrap_or_else(|_| PathBuf::from(ruta_str));
    match que.as_str() {
        "listar" => listar(&ruta),
        "comprobar" => {
            let frase = env::var("VDI_CLAVE_COPIAS").ok();
            println!(
                "{}",
                comprobar_cli(&ruta, &datos_de_consola(), frase.as_deref())?
            );
            Ok(())
        }
        "restaurar" => restaurar_cli(&ruta),
        _ => Err(USO.into()),
    }
}

fn marcha_quieto<'a>(corte: &'a AtomicBool, sigue: &'a (dyn Fn(u64) + Sync)) -> Marcha<'a> {
    Marcha { corte, sigue }
}

fn listar(carpeta: &Path) -> Result<(), Error> {
    if !carpeta.is_dir() {
        return Ok(());
    }
    for d in formato::todas(carpeta)? {
        let m = Manifiesto::leer(&d)?;
        let nombre = formato::nombre(&d);
        let gb = formato::tamano(&d, &m).0 as f64 / GIB as f64;
        let cifrada = if m.cifrado.is_some() { ", cifrada" } else { "" };
        let sin = if m.saltados.is_empty() {
            String::new()
        } else {
            format!(", {} SIN COPIAR", m.saltados.len())
        };
        println!(
            "{nombre}  {} discos, {gb:.1} GB{cifrada}{sin}",
            m.discos.len()
        );
    }
    Ok(())
}

fn comprobar_copia(copia: &Path) -> Result<Vec<String>, Error> {
    let m = Manifiesto::leer(copia)?;
    let corte = AtomicBool::new(false);
    let nada = |_: u64| {};
    let marcha = marcha_quieto(&corte, &nada);
    Ok(formato::comprobar(copia, m.archivos(), &marcha)?)
}

/// Las huellas solo dicen que no se ha estropeado: quien la cambie puede rehacerlas. Lo otro lo dice el sello, con la clave.
fn comprobar_cli(copia: &Path, datos: &Path, frase: Option<&str>) -> Result<String, Error> {
    let mal = comprobar_copia(copia)?;
    if !mal.is_empty() {
        return Err(format!("Dañada: {}", mal.join(", ")).into());
    }
    let m = Manifiesto::leer(copia)?;
    if let Some(c) = &m.cifrado {
        if frase.is_none() && cifrado::buscar(datos, &c.id)?.is_none() {
            return Ok("La copia no está dañada. Está cifrada y sin su clave no se puede comprobar que nadie la haya cambiado: repite con VDI_CLAVE_COPIAS.".into());
        }
        clave_para_restaurar(&m, datos, frase)?;
    }
    Ok("La copia está bien.".into())
}

/// Para las pruebas: los discos en una carpeta, como los guarda el portal de prueba.
struct AlmacenCarpeta {
    carpeta: PathBuf,
    prefijo: String,
}
impl AlmacenCopias for AlmacenCarpeta {
    fn prefijo(&self) -> &str {
        &self.prefijo
    }
    fn preparar(&self) -> Result<(), Error> {
        Ok(fs::create_dir_all(&self.carpeta)?)
    }
    fn volumenes(&self) -> Result<BTreeSet<String>, Error> {
        let mut l = BTreeSet::new();
        for x in fs::read_dir(&self.carpeta)? {
            l.insert(x?.file_name().to_string_lossy().into_owned());
        }
        Ok(l)
    }
    fn espacio_libre(&self) -> Result<i64, Error> {
        Ok(i64::MAX)
    }
    fn ruta_disco(&self, nombre: &str) -> Result<String, Error> {
        Ok(self.carpeta.join(nombre).to_string_lossy().into_owned())
    }
    fn borrar_disco(&self, nombre: &str, _: bool) -> Result<(), Error> {
        Ok(quitar(&self.carpeta.join(nombre))?)
    }
    fn leer_disco(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        Ok(Box::new(File::open(self.carpeta.join(nombre))?))
    }
    fn subir(
        &self,
        nombre: &str,
        datos: &mut dyn Read,
        _: Option<&str>,
        _: i64,
        _: bool,
    ) -> Result<(), Error> {
        io::copy(datos, &mut File::create(self.carpeta.join(nombre))?)?;
        Ok(())
    }
}

fn restaurar_cli(copia: &Path) -> Result<(), Error> {
    let datos = datos_de_consola();
    let prefijo = env::var("VDI_PREFIJO").unwrap_or_else(|_| "vdi".into());
    let motor: Box<dyn AlmacenCopias> = match env::var_os("VDI_PRUEBA_RESTAURAR") {
        Some(c) if cfg!(debug_assertions) => Box::new(AlmacenCarpeta {
            carpeta: c.into(),
            prefijo,
        }),
        _ => Box::new(AlmacenLibvirt::nuevo(prefijo)),
    };
    let frase = frase_de_consola(copia, &datos)?;
    let _vigia = vigilar(
        || Almacen::preguntar(URI_KVM),
        || {
            eprintln!(
                "El programa que mueve los escritorios tarda en contestar. Se sigue esperando, hasta 10 minutos."
            )
        },
        [5, 15, 120].map(Duration::from_secs),
    );
    let m = restaurar(copia, &datos, motor.as_ref(), frase.as_deref(), |linea| {
        println!("{linea}")
    })?;
    println!("Hecho. Ya puedes arrancar el portal.");
    for x in m.saltados {
        println!("OJO: la copia no incluye {}. {}", x.nombre, x.motivo);
    }
    Ok(())
}

/// Mientras viva lo que devuelve, hace una pregunta cada `cada`. Si una tarda más de `paciencia`, avisa, y sigue
/// avisando cada `luego`: con la consola muda tanto rato parecería colgada.
fn vigilar(
    preguntar: impl Fn() + Send + Sync + 'static,
    avisar: impl Fn() + Send + 'static,
    [cada, paciencia, luego]: [Duration; 3],
) -> mpsc::Sender<()> {
    let (vivo, alto) = mpsc::channel::<()>();
    let preguntar = Arc::new(preguntar);
    thread::spawn(move || {
        while alto.recv_timeout(cada) == Err(RecvTimeoutError::Timeout) {
            let (contestado, respuesta) = mpsc::channel();
            let p = preguntar.clone();
            thread::spawn(move || {
                p();
                let _ = contestado.send(());
            });
            let mut espera = paciencia;
            while respuesta.recv_timeout(espera) == Err(RecvTimeoutError::Timeout) {
                if alto.try_recv() == Err(TryRecvError::Disconnected) {
                    return;
                }
                avisar();
                espera = luego;
            }
        }
    });
    vivo
}

/// La frase de una copia cifrada, si hace falta: de `VDI_CLAVE_COPIAS` o preguntándola. Con la clave ya en los datos no se pide.
fn frase_de_consola(copia: &Path, datos: &Path) -> Result<Option<String>, Error> {
    let Some(c) = Manifiesto::leer(copia)?.cifrado else {
        return Ok(None);
    };
    if let Ok(f) = env::var("VDI_CLAVE_COPIAS") {
        return Ok(Some(f));
    }
    if cifrado::buscar(datos, &c.id)?.is_some() {
        return Ok(None);
    }
    eprintln!("La copia está cifrada. Escribe su clave (se verá en pantalla) y pulsa Intro:");
    let mut f = String::new();
    io::stdin().read_line(&mut f)?;
    Ok(Some(f.trim_end_matches(['\r', '\n']).to_owned()))
}

fn clave_para_restaurar(
    m: &Manifiesto,
    datos: &Path,
    frase: Option<&str>,
) -> Result<Option<Clave>, Error> {
    let Some(c) = &m.cifrado else {
        return Ok(None);
    };
    let clave = match frase {
        Some(f) => {
            let sal = base16ct::lower::decode_vec(&c.sal)
                .ok()
                .and_then(|s| s.try_into().ok())
                .ok_or("La copia está dañada: no se entiende su cifrado.")?;
            Clave::derivar(f, sal)?
        }
        None => cifrado::buscar(datos, &c.id)?.ok_or("La copia está cifrada y falta su clave.")?,
    };
    if clave.id() != c.id {
        return Err("Esa no es la clave de esta copia.".into());
    }
    if !m.sellado_con(&clave)? {
        return Err("La copia está dañada: su manifiesto no coincide con la clave.".into());
    }
    Ok(Some(clave))
}

fn datos_de_consola() -> PathBuf {
    env::var_os("VDI_DATOS")
        .filter(|p| !p.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(datos_por_defecto)
}

fn datos_por_defecto() -> PathBuf {
    env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."))
        .join("vdi/datos")
}

/// Cambia el prefijo del nombre de un disco si empieza por `antes-`.
pub fn otro_nombre(v: &str, antes: &str, ahora: &str) -> String {
    match v.strip_prefix(antes).and_then(|r| r.strip_prefix('-')) {
        Some(resto) => format!("{ahora}-{resto}"),
        None => v.to_owned(),
    }
}

/// Reescribe la ruta de la base (backing file) en la cabecera del primer bloque qcow2.
pub fn cambiar_base_bloque(bloque: &[u8], nueva: &str) -> Result<Vec<u8>, Error> {
    const FALLO: &str = "No se puede cambiar la base de un disco de la copia.";
    if bloque.len() < 24 || &bloque[..4] != b"QFI\xfb" {
        return Err(FALLO.into());
    }
    let sitio = u64::from_be_bytes(bloque[8..16].try_into().map_err(|_| Error::from(FALLO))?);
    let largo =
        u32::from_be_bytes(bloque[16..20].try_into().map_err(|_| Error::from(FALLO))?) as usize;
    let bits = u32::from_be_bytes(bloque[20..24].try_into().map_err(|_| Error::from(FALLO))?);
    if sitio == 0 || bits >= usize::BITS - 1 {
        return Err(FALLO.into());
    }
    let texto = nueva.as_bytes();
    let nuevo_largo = u32::try_from(texto.len()).map_err(|_| Error::from(FALLO))?;
    let sitio = usize::try_from(sitio).map_err(|_| Error::from(FALLO))?;
    let max_largo = texto.len().max(largo);
    let fin = sitio
        .checked_add(max_largo)
        .ok_or_else(|| Error::from(FALLO))?;
    let cluster = 1usize.checked_shl(bits).ok_or_else(|| Error::from(FALLO))?;
    if fin > bloque.len().min(cluster) {
        return Err(FALLO.into());
    }
    if texto.len() > largo
        && bloque[sitio + largo..sitio + texto.len()]
            .iter()
            .any(|&b| b != 0)
    {
        return Err(FALLO.into());
    }
    let mut salida = bloque.to_vec();
    salida[sitio..sitio + max_largo].fill(0);
    salida[sitio..sitio + texto.len()].copy_from_slice(texto);
    salida[16..20].copy_from_slice(&nuevo_largo.to_be_bytes());
    Ok(salida)
}

/// Flujo lector que reescribe la ruta de la base en el primer bloque de un qcow2.
struct CambiarBase<R> {
    interno: R,
    cabecera: Vec<u8>,
    pos: usize,
}
impl<R: Read> CambiarBase<R> {
    fn nuevo(mut interno: R, antes: &str, nueva: &str) -> Result<Self, Error> {
        let mut buf = Vec::with_capacity(64 << 10);
        let mut trozo = [0u8; 16 << 10];
        let objetivo = 64 << 10;
        while buf.len() < objetivo {
            let n = interno.read(&mut trozo)?;
            if n == 0 {
                break;
            }
            buf.extend_from_slice(&trozo[..n]);
            if buf.len() >= 24 && &buf[..4] == b"QFI\xfb" {
                let sitio = u64::from_be_bytes(buf[8..16].try_into().unwrap_or([0; 8]));
                let largo = u32::from_be_bytes(buf[16..20].try_into().unwrap_or([0; 4])) as usize;
                let necesario = (sitio as usize).saturating_add(largo.max(nueva.len()));
                if buf.len() >= necesario && buf.len() >= 512 {
                    break;
                }
            }
        }
        if base_escrita(&buf).as_deref() != Some(antes) {
            return Err("La base del disco no es la esperada.".into());
        }
        let cabecera = cambiar_base_bloque(&buf, nueva)?;
        Ok(Self {
            interno,
            cabecera,
            pos: 0,
        })
    }
}
impl<R: Read> Read for CambiarBase<R> {
    fn read(&mut self, hueco: &mut [u8]) -> io::Result<usize> {
        if self.pos < self.cabecera.len() {
            let resto = &self.cabecera[self.pos..];
            let n = resto.len().min(hueco.len());
            hueco[..n].copy_from_slice(&resto[..n]);
            self.pos += n;
            return Ok(n);
        }
        self.interno.read(hueco)
    }
}

/// Flujo lector que calcula SHA-256 de lo que pasa por él.
struct Contar<'a, R> {
    interno: R,
    hasher: &'a mut Sha256,
}
impl<R: Read> Read for Contar<'_, R> {
    fn read(&mut self, hueco: &mut [u8]) -> io::Result<usize> {
        let n = self.interno.read(hueco)?;
        self.hasher.update(&hueco[..n]);
        Ok(n)
    }
}

fn hex_sha256(h: Sha256) -> String {
    base16ct::lower::encode_string(&h.finalize())
}

fn huella_disco(motor: &dyn AlmacenCopias, nombre: &str) -> Result<String, Error> {
    let mut lector = motor.leer_disco(nombre)?;
    let (mut h, mut b) = (Sha256::new(), vec![0u8; TROZO]);
    loop {
        let n = lector.read(&mut b)?;
        if n == 0 {
            return Ok(hex_sha256(h));
        }
        h.update(&b[..n]);
    }
}

/// Plantillas y medios sin base, y lo que no es de este portal, los tiene que poder leer cualquier máquina.
fn es_plantilla_o_ajeno(v: &str, base: Option<&str>, ahora: &str) -> bool {
    base.is_none() && (v.contains("-plantilla-") || v.contains("-medio-"))
        || !v.strip_prefix(ahora).is_some_and(|r| r.starts_with('-'))
}

fn quitar(ruta: &Path) -> io::Result<()> {
    match fs::remove_file(ruta) {
        Err(e) if e.kind() != io::ErrorKind::NotFound => Err(e),
        _ => Ok(()),
    }
}

/// Escribe de golpe: si se va la luz queda lo de antes o lo nuevo, nunca un trozo.
fn escribir(ruta: &Path, texto: &str) -> Result<(), Error> {
    let tmp = ruta.with_extension("nuevo");
    let mut f = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(&tmp)?;
    f.write_all(texto.as_bytes())?;
    f.sync_all()?;
    fs::rename(tmp, ruta)?;
    Ok(())
}

/// ¿Tiene cuentas esta base? Si no se puede leer, error: una base dañada u ocupada no es una base vacía.
fn con_cuentas(base: &Path) -> Result<bool, Error> {
    let mirar = || -> rusqlite::Result<bool> {
        let db = Connection::open(base)?;
        let tabla = db
            .query_row(
                "SELECT 1 FROM sqlite_master WHERE name='personas'",
                [],
                |_| Ok(()),
            )
            .optional()?;
        Ok(tabla.is_some()
            && db
                .query_row("SELECT 1 FROM personas LIMIT 1", [], |_| Ok(()))
                .optional()?
                .is_some())
    };
    mirar().map_err(|e| {
        format!(
            "No se puede saber si {} tiene cuentas: {e}. No se ha cambiado nada.",
            base.display()
        )
        .into()
    })
}

/// Rehace un portal entero en una instancia vacía. La base de datos se pone al final.
pub fn restaurar(
    copia: &Path,
    datos: &Path,
    motor: &dyn AlmacenCopias,
    frase: Option<&str>,
    mut di: impl FnMut(&str),
) -> Result<Manifiesto, Error> {
    let m = Manifiesto::leer(copia)?;
    // Antes de tocar nada: sin la clave buena no hay nada que restaurar.
    let clave = clave_para_restaurar(&m, datos, frase)?;
    let clave = clave.as_ref();
    DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(datos)?;
    let llave = OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(datos.join(".en-uso"))?;
    if flock(&llave, FlockOperation::NonBlockingLockExclusive).is_err() {
        return Err("El portal está en marcha con esos datos. Páralo antes.".into());
    }

    let (base, a_medias) = (datos.join("portal.db"), datos.join(".restaurando.json"));
    if base.exists() && con_cuentas(&base)? {
        return Err(format!(
            "En {} ya hay un portal con cuentas. Restaura en una instancia vacía.",
            datos.display()
        )
        .into());
    }
    let mut volumenes = BTreeSet::new();
    if m.discos
        .iter()
        .any(|d| !volumenes.insert(d.volumen.as_str()))
    {
        return Err("La copia está dañada: tiene un disco repetido.".into());
    }
    if let Some(d) = m
        .discos
        .iter()
        .find(|d| d.base.as_deref().is_some_and(|b| !volumenes.contains(b)))
    {
        return Err(format!("La copia está dañada: falta la base de {}.", d.nombre).into());
    }

    di("Comprobando la copia…");
    let mal = comprobar_copia(copia)?;
    if !mal.is_empty() {
        return Err(format!("La copia está dañada: {}", mal.join(", ")).into());
    }

    // Desde aquí se toca el almacén. Cortado donde sea, la misma orden lo termina: lo que quedara a medias se rehace.
    let seguir = |e: Error| -> Error {
        format!("{e}\nLa restauración no ha terminado. Cuando lo de arriba esté resuelto, vuelve a lanzar la misma orden: sigue sin que tengas que borrar nada.")
            .into()
    };
    motor.preparar().map_err(seguir)?;
    let (antes, ahora) = (m.prefijo.as_str(), motor.prefijo());
    if a_medias.exists() {
        let texto = fs::read_to_string(&a_medias)?;
        let previos: Vec<String> = serde_json::from_str(&texto).map_err(|_| {
            format!(
                "No se entiende {}, que dice qué discos dejó a medias el intento anterior. No se ha cambiado nada.",
                a_medias.display()
            )
        })?;
        for v in previos {
            motor.borrar_disco(&v, true).map_err(seguir)?;
        }
    }

    let hay = motor.volumenes().map_err(seguir)?;
    let nombres: BTreeMap<String, String> = m
        .discos
        .iter()
        .map(|d| (d.volumen.clone(), otro_nombre(&d.volumen, antes, ahora)))
        .collect();
    let prefijo_guion = format!("{ahora}-");
    if let Some(usado) = nombres
        .values()
        .find(|n| hay.contains(*n) && n.starts_with(&prefijo_guion))
    {
        return Err(format!(
            "El almacén ya tiene discos con esos nombres ({usado}…). Usa otro prefijo o bórralos."
        )
        .into());
    }

    let espacio_necesario: i64 = m
        .discos
        .iter()
        .filter(|d| !hay.contains(&nombres[&d.volumen]))
        .try_fold(0i64, |acc, d| {
            let largo = i64::try_from(d.archivo.largo)
                .map_err(|_| Error::from("Disco demasiado grande."))?;
            acc.checked_add(largo)
                .ok_or_else(|| Error::from("No caben los discos en el almacén."))
        })?;
    let necesario = espacio_necesario
        .checked_add(MARGEN)
        .ok_or("No caben los discos en el almacén.")?;
    if motor.espacio_libre().map_err(seguir)? < necesario {
        return Err("No caben los discos en el almacén.".into());
    }

    let mut ordenados: Vec<&Disco> = m.discos.iter().collect();
    ordenados.sort_by_key(|d| d.base.is_some());
    let total = ordenados.len();
    let corte = AtomicBool::new(false);
    let nada = |_: u64| {};
    let marcha = marcha_quieto(&corte, &nada);
    let mut mios: Vec<String> = Vec::new();

    for (idx, d) in ordenados.into_iter().enumerate() {
        let n = idx + 1;
        let v = &nombres[&d.volumen];
        // La copia puede nombrar la base donde estaba entonces, aunque no cambie de nombre: se escribe siempre la de aquí.
        let ruta_base = match d.base.as_deref() {
            Some(b) => Some((b, motor.ruta_disco(&nombres[b]).map_err(seguir)?)),
            None => None,
        };
        let leer = || -> Result<Box<dyn Read + '_>, Error> {
            let lector = formato::Lee::nuevo(copia, &d.archivo, &marcha, clave)?;
            Ok(match &ruta_base {
                Some((antes, ruta)) => Box::new(CambiarBase::nuevo(lector, antes, ruta)?),
                None => Box::new(lector),
            })
        };
        if hay.contains(v) {
            if huella_disco(motor, v).map_err(seguir)? != d.archivo.sha256_dentro {
                return Err(format!("El disco {v} del servidor no es el de la copia.").into());
            }
            di(&format!("[{n}/{total}] {}: ya estaba", d.nombre));
            continue;
        }
        mios.insert(0, v.clone());
        escribir(&a_medias, &serde_json::to_string(&mios)?)?;

        let base_subida = d
            .base
            .as_deref()
            .and_then(|b| nombres.get(b).map(String::as_str));
        let plantilla = es_plantilla_o_ajeno(v, d.base.as_deref(), ahora);

        let mut h = Sha256::new();
        let mut flujo = Contar {
            interno: leer()?,
            hasher: &mut h,
        };
        motor.prever(v, d.archivo.largo);
        motor
            .subir(v, &mut flujo, base_subida, d.capacidad, plantilla)
            .map_err(seguir)?;
        if huella_disco(motor, v).map_err(seguir)? != hex_sha256(h) {
            return Err(seguir(
                format!("El disco {v} no ha quedado bien escrito.").into(),
            ));
        }
        di(&format!("[{n}/{total}] {}", d.nombre));
    }

    let mut lector_datos = formato::Lee::nuevo(copia, &m.datos, &marcha, clave)?;
    extraer_tar(&mut lector_datos, datos).map_err(seguir)?;
    // Se han subido todos al de siempre: con dónde estaban antes apuntado, el portal no iniciaría los que estaban en otro.
    let apuntes = datos.join("almacenes.json");
    if apuntes.exists() {
        quitar(&apuntes)?;
        di(
            "Todos los discos quedan en el almacén de siempre. Si usabas otros, muévelos y elígelos otra vez en «Almacenamiento».",
        );
    }

    let tmp = datos.join(".portal.db.nueva");
    quitar(&tmp)?;
    {
        let mut lector_bd = formato::Lee::nuevo(copia, &m.base, &marcha, clave)?;
        let mut f = formato::crear(&tmp)?;
        io::copy(&mut lector_bd, &mut f)?;
        f.sync_all()?;
    }

    reparar_bd(&tmp, antes, ahora, &nombres)?;
    // En la copia va sin diario WAL, en un solo archivo, y sin él el portal no arranca.
    let bd = Connection::open(&tmp)?;
    let modo: String = bd.query_row("PRAGMA journal_mode=WAL", [], |r| r.get(0))?;
    if modo != "wal" {
        return Err("No se ha podido preparar la base de datos de la copia.".into());
    }
    bd.close().map_err(|(_, e)| e)?;

    for x in ["portal.db-wal", "portal.db-shm"] {
        quitar(&datos.join(x))?;
    }
    File::open(&tmp)?.sync_all()?;
    fs::rename(&tmp, &base)?;
    // Al arrancar se avisa a administración de quién administra en esta copia.
    File::create(datos.join(".restaurado"))?;
    quitar(&a_medias)?;
    // Para que las siguientes copias sigan cifradas sin volver a escribirla.
    if let Some(c) = clave {
        cifrado::guardar(datos, c)?;
    }
    Ok(m)
}

fn reparar_bd(
    ruta_bd: &Path,
    antes: &str,
    ahora: &str,
    nombres: &BTreeMap<String, String>,
) -> Result<(), Error> {
    let mut conexion = Connection::open(ruta_bd)?;
    // Al renombrar, un disco y quien lo usa cambian en órdenes distintas. Abajo se comprueba que todo cuadre.
    conexion.pragma_update(None, "foreign_keys", false)?;
    let db = conexion.transaction()?;
    db.execute("DELETE FROM sobrantes", [])?;
    if antes != ahora {
        let entre = |s: &str| format!("\"{}\"", s.replace('"', "\"\""));
        for (tabla, col) in columnas(&db, &[])? {
            let sql = format!(
                "UPDATE {} SET {}=?1 WHERE {}=?2",
                entre(&tabla),
                entre(&col),
                entre(&col)
            );
            let mut stmt = db.prepare(&sql)?;
            for (viejo, nuevo) in nombres {
                if viejo != nuevo {
                    stmt.execute([nuevo, viejo])?;
                }
            }
        }
        let ids: Vec<String> = {
            let mut stmt = db.prepare("SELECT id FROM escritorios")?;
            let filas = stmt.query_map([], |r| r.get::<_, String>(0))?;
            filas.collect::<Result<Vec<_>, _>>()?
        };
        let mut usadas = BTreeSet::new();
        for id in ids {
            let u = loop {
                let candidato = uuid_v4();
                let corto = candidato[..6].to_owned();
                if usadas.insert(corto) {
                    break candidato;
                }
            };
            db.execute("UPDATE escritorios SET uuid=?1 WHERE id=?2", [&u, &id])?;
        }
        db.execute(
            "DELETE FROM ajustes WHERE clave IN('copias','copias_ultima','copias_aviso','copias_intento')",
            [],
        )?;
    }
    let de = apuntados(&db, ahora, &["registro", "sobrantes"])?;
    let prefijo_guion = format!("{ahora}-");
    let mut ins = db.prepare("INSERT INTO sobrantes VALUES(?1)")?;
    for v in nombres.values() {
        if v.starts_with(&prefijo_guion) && !de.contains(v) {
            ins.execute([v])?;
        }
    }
    olvidar_nodos(&db, &nombres.values().cloned().collect())?;
    let integridad: String = db.query_row("PRAGMA integrity_check", [], |r| r.get(0))?;
    let mut fk = db.prepare("PRAGMA foreign_key_check")?;
    let hay_fk = fk.query([])?.next()?.is_some();
    drop((ins, fk));
    if integridad != "ok" || hay_fk {
        return Err("La base de datos de la copia no está bien.".into());
    }
    db.commit()?;
    Ok(())
}

/// Tras restaurar no se habla con los otros servidores hasta que administración los confirme otra vez, y no se borra nada de
/// lo que hubiera apuntado. Un escritorio de otro servidor cuyos discos (el suyo y los de sus puntos) venían todos en la
/// copia pasa al principal, que ya los tiene. Si falta alguno, sigue apuntado allí, donde están sus datos.
fn olvidar_nodos(db: &Connection, traidos: &BTreeSet<String>) -> Result<(), Error> {
    if db
        .prepare("SELECT 1 FROM sqlite_master WHERE name='nodos'")?
        .exists([])?
    {
        traer_de_nodos(db, traidos)?;
        db.execute_batch(
            "UPDATE nodos SET identidad='',clave=''; DELETE FROM nodo_borrar; DELETE FROM nodo_plantillas;
             UPDATE nodo_escritorios SET encender=0,uuid=(SELECT uuid FROM escritorios WHERE id=escritorio);",
        )?;
    }
    Ok(())
}

fn traer_de_nodos(db: &Connection, traidos: &BTreeSet<String>) -> Result<(), Error> {
    if traidos.is_empty() {
        return Ok(());
    }
    let filas = db
        .prepare(
            "SELECT n.escritorio,e.volumen FROM nodo_escritorios n JOIN escritorios e ON e.id=n.escritorio
             UNION ALL SELECT n.escritorio,p.volumen FROM nodo_escritorios n JOIN puntos p ON p.escritorio=n.escritorio",
        )?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<Vec<(String, String)>>>()?;
    let faltan: BTreeSet<&str> = filas
        .iter()
        .filter(|(_, v)| !traidos.contains(v))
        .map(|(e, _)| e.as_str())
        .collect();
    let vienen: BTreeSet<&str> = filas
        .iter()
        .map(|(e, _)| e.as_str())
        .filter(|e| !faltan.contains(e))
        .collect();
    for id in vienen {
        // La memoria guardada no va en la copia: se queda allí, y aquí arranca desde su disco.
        if db.execute("DELETE FROM suspendidos WHERE escritorio=?", [id])? > 0 {
            db.execute(
                "UPDATE escritorios SET estado=CASE WHEN estado IN('suspendido','suspendiendo') THEN 'apagado' ELSE estado END,
                 aviso='Se ha descartado lo que quedó abierto al suspender.' WHERE id=?",
                [id],
            )?;
        }
        db.execute("DELETE FROM nodo_trabajos WHERE escritorio=?", [id])?;
        db.execute("DELETE FROM nodo_escritorios WHERE escritorio=?", [id])?;
    }
    Ok(())
}

fn uuid_v4() -> String {
    let mut b = [0u8; 16];
    rand::rng().fill_bytes(&mut b);
    b[6] = (b[6] & 0x0f) | 0x40;
    b[8] = (b[8] & 0x3f) | 0x80;
    format!(
        "{:02x}{:02x}{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}-{:02x}{:02x}{:02x}{:02x}{:02x}{:02x}",
        b[0],
        b[1],
        b[2],
        b[3],
        b[4],
        b[5],
        b[6],
        b[7],
        b[8],
        b[9],
        b[10],
        b[11],
        b[12],
        b[13],
        b[14],
        b[15]
    )
}

fn columnas(db: &Connection, salvo: &[&str]) -> Result<Vec<(String, String)>, Error> {
    let entre = |s: &str| format!("\"{}\"", s.replace('"', "\"\""));
    let mut tablas_stmt = db.prepare(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'",
    )?;
    let tablas: Vec<String> = tablas_stmt
        .query_map([], |r| r.get::<_, String>(0))?
        .collect::<Result<Vec<_>, _>>()?;
    let mut res = Vec::new();
    for tabla in tablas {
        if salvo.contains(&tabla.as_str()) {
            continue;
        }
        let info = db.prepare(&format!("SELECT * FROM {} LIMIT 0", entre(&tabla)))?;
        for col in info.column_names() {
            res.push((tabla.clone(), col.to_owned()));
        }
    }
    Ok(res)
}

fn apuntados(db: &Connection, prefijo: &str, salvo: &[&str]) -> Result<BTreeSet<String>, Error> {
    let marca = format!("{prefijo}-");
    let entre = |s: &str| format!("\"{}\"", s.replace('"', "\"\""));
    let mut res = BTreeSet::new();
    for (tabla, col) in columnas(db, salvo)? {
        let sql = format!(
            "SELECT {} FROM {} WHERE typeof({})='text' AND instr({},?1)>0",
            entre(&col),
            entre(&tabla),
            entre(&col),
            entre(&col)
        );
        let mut stmt = db.prepare(&sql)?;
        let mut filas = stmt.query([&marca])?;
        while let Some(f) = filas.next()? {
            let texto = f.get_ref(0)?.as_str()?;
            for trozo in texto.split(|c: char| !c.is_alphanumeric() && !"_.-".contains(c)) {
                if let Some(i) = trozo.find(&marca) {
                    res.insert(trozo[i..].to_owned());
                }
            }
        }
    }
    Ok(res)
}

/// Extrae un tar POSIX de forma segura dentro de `destino` (sin rutas absolutas, `..`, enlaces ni archivos especiales).
fn extraer_tar(lector: &mut dyn Read, destino: &Path) -> Result<(), Error> {
    let mut cabecera = [0u8; 512];
    let mut pax_path: Option<String> = None;
    let mut pax_size: Option<u64> = None;
    let mut gnu_longname: Option<String> = None;
    // Un nombre o una cabecera no ocupan más: así una copia rara no agota la memoria.
    const TOPE: u64 = 1 << 20;
    let mal = || Error::from("Cabecera de archivo de datos no válida.");
    let raiz = fs::canonicalize(destino)?;

    loop {
        if !leer_bloque(lector, &mut cabecera)? {
            break;
        }
        if cabecera.iter().all(|&b| b == 0) {
            break;
        }
        let tipo = cabecera[156];
        let largo_cab = parsear_octal(&cabecera[124..136])?;
        let especial = matches!(tipo, b'x' | b'g' | b'L');
        let largo = if especial { None } else { pax_size.take() }.unwrap_or(largo_cab);

        if tipo == b'x' || tipo == b'g' {
            let mut datos =
                vec![0u8; usize::try_from(Some(largo).filter(|n| *n <= TOPE).ok_or_else(mal)?)?];
            lector.read_exact(&mut datos)?;
            saltar_relleno(lector, largo)?;
            if tipo == b'x' {
                parsear_pax(&datos, &mut pax_path, &mut pax_size)?;
            }
            continue;
        }
        if tipo == b'L' {
            let mut datos =
                vec![0u8; usize::try_from(Some(largo).filter(|n| *n <= TOPE).ok_or_else(mal)?)?];
            lector.read_exact(&mut datos)?;
            saltar_relleno(lector, largo)?;
            while datos.last() == Some(&0) {
                datos.pop();
            }
            gnu_longname = Some(String::from_utf8(datos)?);
            continue;
        }

        let nombre_crudo = match (pax_path.take(), gnu_longname.take()) {
            (Some(p), _) => p,
            (None, Some(l)) => l,
            (None, None) => nombre_ustar(&cabecera)?,
        };
        let relativa = ruta_segura(&nombre_crudo)?;
        if let Some(rel) = &relativa {
            sin_salir(&raiz, rel)?;
        }
        let modo = parsear_octal(&cabecera[100..108])? as u32;
        match tipo {
            b'5' => {
                if let Some(rel) = relativa {
                    let ruta = destino.join(rel);
                    DirBuilder::new()
                        .recursive(true)
                        .mode((modo & 0o700) | 0o700)
                        .create(&ruta)?;
                }
                saltar_n(lector, largo)?;
                saltar_relleno(lector, largo)?;
            }
            b'0' | 0 => {
                let rel = relativa.ok_or("El archivo de datos contiene una ruta no válida.")?;
                let ruta = destino.join(rel);
                if let Some(padre) = ruta.parent() {
                    DirBuilder::new()
                        .recursive(true)
                        .mode(0o700)
                        .create(padre)?;
                }
                quitar(&ruta)?;
                let mut f = OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .mode(0o600)
                    .open(&ruta)?;
                let mut tomado = lector.take(largo);
                io::copy(&mut tomado, &mut f)?;
                if tomado.limit() != 0 {
                    return Err("El archivo de datos está truncado.".into());
                }
                // Como el filtro «data» de Python: quien lo escribió siempre puede leerlo y cambiarlo.
                f.set_permissions(fs::Permissions::from_mode((modo & 0o700) | 0o600))?;
                let cuando = parsear_octal(&cabecera[136..148])?;
                f.set_modified(UNIX_EPOCH + Duration::from_secs(cuando))?;
                saltar_relleno(lector, largo)?;
            }
            _ => {
                return Err(
                    "El archivo de datos contiene un enlace o archivo especial no permitido."
                        .into(),
                );
            }
        }
    }
    Ok(())
}

/// Como `filter="data"`: un enlace que ya estuviera en la carpeta no puede sacar nada de ella.
fn sin_salir(raiz: &Path, rel: &Path) -> Result<(), Error> {
    let mut actual = raiz.to_path_buf();
    for parte in rel.components() {
        actual.push(parte);
        if actual.symlink_metadata().is_ok_and(|m| m.is_symlink()) {
            actual = fs::canonicalize(&actual)?;
            if !actual.starts_with(raiz) {
                return Err("El archivo de datos contiene una ruta fuera de destino.".into());
            }
        }
    }
    Ok(())
}

fn leer_bloque(lector: &mut dyn Read, buf: &mut [u8; 512]) -> io::Result<bool> {
    let mut leidos = 0;
    while leidos < 512 {
        let n = lector.read(&mut buf[leidos..])?;
        if n == 0 {
            if leidos == 0 {
                return Ok(false);
            }
            return Err(io::Error::from(io::ErrorKind::UnexpectedEof));
        }
        leidos += n;
    }
    Ok(true)
}

fn parsear_octal(campo: &[u8]) -> Result<u64, Error> {
    let s = campo
        .iter()
        .take_while(|&&b| b != 0)
        .copied()
        .collect::<Vec<_>>();
    let t = std::str::from_utf8(&s)?.trim();
    if t.is_empty() {
        return Ok(0);
    }
    u64::from_str_radix(t, 8).map_err(|_| "Cabecera de archivo de datos no válida.".into())
}

fn nombre_ustar(cabecera: &[u8; 512]) -> Result<String, Error> {
    fn hasta_nulo(s: &[u8]) -> &[u8] {
        s.split(|&b| b == 0).next().unwrap_or(&[])
    }
    let nombre = std::str::from_utf8(hasta_nulo(&cabecera[..100]))?;
    let prefijo = std::str::from_utf8(hasta_nulo(&cabecera[345..500]))?;
    if prefijo.is_empty() {
        Ok(nombre.to_owned())
    } else {
        Ok(format!("{prefijo}/{nombre}"))
    }
}

fn parsear_pax(
    datos: &[u8],
    pax_path: &mut Option<String>,
    pax_size: &mut Option<u64>,
) -> Result<(), Error> {
    let mut resto = datos;
    while !resto.is_empty() {
        let Some(esp) = resto.iter().position(|&b| b == b' ') else {
            break;
        };
        let largo_reg: usize = std::str::from_utf8(&resto[..esp])?.parse()?;
        if largo_reg <= esp + 1 || largo_reg > resto.len() {
            return Err("Cabecera PAX no válida.".into());
        }
        let reg = &resto[esp + 1..largo_reg];
        let reg = reg.strip_suffix(b"\n").unwrap_or(reg);
        if let Some(eq) = reg.iter().position(|&b| b == b'=') {
            let clave = std::str::from_utf8(&reg[..eq])?;
            let valor = std::str::from_utf8(&reg[eq + 1..])?;
            match clave {
                "path" => *pax_path = Some(valor.to_owned()),
                "size" => *pax_size = Some(valor.parse()?),
                _ => {}
            }
        }
        resto = &resto[largo_reg..];
    }
    Ok(())
}

fn ruta_segura(nombre: &str) -> Result<Option<PathBuf>, Error> {
    if nombre.contains('\0') {
        return Err("El archivo de datos contiene una ruta no válida.".into());
    }
    let limpia = nombre.trim_end_matches('/');
    if limpia.is_empty() || limpia == "." {
        return Ok(None);
    }
    let mut out = PathBuf::new();
    for c in Path::new(limpia).components() {
        match c {
            Component::CurDir => {}
            Component::Normal(seg) => out.push(seg),
            Component::ParentDir | Component::RootDir | Component::Prefix(_) => {
                return Err("El archivo de datos contiene una ruta fuera de destino.".into());
            }
        }
    }
    Ok((!out.as_os_str().is_empty()).then_some(out))
}

fn saltar_n(lector: &mut dyn Read, n: u64) -> io::Result<()> {
    let mut tomado = lector.take(n);
    io::copy(&mut tomado, &mut io::sink())?;
    Ok(())
}

fn saltar_relleno(lector: &mut dyn Read, largo: u64) -> io::Result<()> {
    let falta = (512 - (largo % 512)) % 512;
    if falta > 0 {
        saltar_n(lector, falta)?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::solo::copias::formato::{Archivo, Escribe};
    use serde_json::Value;
    use std::cell::{Cell, RefCell};
    use std::sync::atomic::{AtomicUsize, Ordering};

    fn bloque_qcow2(sitio: u64, base: &[u8], bits: u32, extra: u8) -> Vec<u8> {
        let mut b = vec![0u8; 4096];
        b[..4].copy_from_slice(b"QFI\xfb");
        b[8..16].copy_from_slice(&sitio.to_be_bytes());
        b[16..20].copy_from_slice(&(base.len() as u32).to_be_bytes());
        b[20..24].copy_from_slice(&bits.to_be_bytes());
        let s = sitio as usize;
        b[s..s + base.len()].copy_from_slice(base);
        if extra != 0 {
            b[s + base.len()] = extra;
        }
        b
    }

    fn crear_copia_prueba(
        dir: &Path,
        nombre: &str,
        contenido: &[u8],
        saltados: Vec<Value>,
    ) -> PathBuf {
        let d = dir.join(nombre);
        fs::create_dir_all(&d).unwrap();
        let escribir_zst = |archivo: &str, bytes: &[u8]| -> Archivo {
            let mut e = Escribe::nuevo(&d, archivo.to_owned(), None).unwrap();
            e.write_all(bytes).unwrap();
            e.cerrar().unwrap()
        };
        let base = escribir_zst("base.db.zst", b"sqlite");
        let datos = escribir_zst("datos.tar.zst", b"");
        let disco = escribir_zst("disco-0.qcow2.zst", contenido);
        let mut disco_json = serde_json::to_value(&disco).unwrap();
        disco_json["volumen"] = "vdi-d1.qcow2".into();
        disco_json["nombre"] = "Escritorio 1".into();
        disco_json["como"] = "escritorio".into();
        disco_json["capacidad"] = 1024i64.into();
        disco_json["base"] = Value::Null;
        disco_json["sello"] = "1/1".into();
        let mut m = serde_json::json!({
            "formato": 1,
            "cuando": 1700000000.0,
            "quien": "admin",
            "prefijo": "vdi",
            "discos": [disco_json],
            "saltados": saltados,
            "escritorios": [],
            "base": base,
            "datos": datos,
        });
        m["firma"] = formato::firma(&m).into();
        fs::write(d.join("manifiesto.json"), formato::volcar(&m, false)).unwrap();
        d
    }

    #[test]
    fn el_almacen_es_el_del_portal() {
        let py = include_str!("../../../../vdi/motor.py");
        assert!(py.contains(&format!("CARPETA = \"{CARPETA_KVM}\"")));
        assert!(py.contains(&format!("POZO, RED, FILTRO = \"{POZO_KVM}\"")));
    }

    #[test]
    fn prueba_otro_nombre() {
        assert_eq!(
            otro_nombre("vdi-abc.qcow2", "vdi", "otro"),
            "otro-abc.qcow2"
        );
        assert_eq!(
            otro_nombre("vdib-abc.qcow2", "vdi", "otro"),
            "vdib-abc.qcow2"
        );
        assert_eq!(otro_nombre("debian.qcow2", "vdi", "otro"), "debian.qcow2");
    }

    #[test]
    fn prueba_cambiar_base_valido_y_errores() {
        let orig = b"/var/lib/libvirt/images/pupitre/vdi-base.qcow2";
        let bloque = bloque_qcow2(104, orig, 16, 0);
        let nueva = "/var/lib/libvirt/images/pupitre/otro-base.qcow2";
        let res = cambiar_base_bloque(&bloque, nueva).unwrap();
        let largo = u32::from_be_bytes(res[16..20].try_into().unwrap()) as usize;
        assert_eq!(&res[104..104 + largo], nueva.as_bytes());

        // Más corta: debe rellenar con ceros
        let corta = "/tmp/a";
        let res = cambiar_base_bloque(&bloque, corta).unwrap();
        assert_eq!(&res[104..104 + corta.len()], corta.as_bytes());
        assert!(
            res[104 + corta.len()..104 + orig.len()]
                .iter()
                .all(|&b| b == 0)
        );

        // No qcow2
        assert!(cambiar_base_bloque(&vec![0u8; 4096], corta).is_err());

        // Sin espacio en el primer bloque
        let pequeño = bloque_qcow2(4090, b"abc", 16, 0);
        assert!(cambiar_base_bloque(&pequeño, "demasiado-larga").is_err());

        // Bytes no nulos tras el nombre actual
        let sucio = bloque_qcow2(104, b"abc", 16, b'X');
        assert!(cambiar_base_bloque(&sucio, "abcdef").is_err());
    }

    #[test]
    fn prueba_listar_y_comprobar() {
        let tmp = tempfile::tempdir().unwrap();
        let c1 = crear_copia_prueba(tmp.path(), "copia-20260101-100000", b"uno", vec![]);
        let c2 = crear_copia_prueba(
            tmp.path(),
            "copia-20260102-100000",
            b"dos",
            vec![serde_json::json!({"volumen": "vdi-x", "nombre": "X", "motivo": "ocupado"})],
        );
        fs::create_dir_all(tmp.path().join("no-es-copia")).unwrap();

        let encontradas = formato::todas(tmp.path()).unwrap();
        assert_eq!(encontradas, vec![c2.clone(), c1.clone()]);
        assert!(comprobar_copia(&c1).unwrap().is_empty());
        assert!(comprobar_copia(&c2).unwrap().is_empty());
        assert!(comprobar_cli(&c1, tmp.path(), None).is_ok());
        assert!(listar(tmp.path()).is_ok());

        // Corromper un archivo de la copia
        fs::write(c1.join("disco-0.qcow2.zst"), b"roto").unwrap();
        assert_eq!(comprobar_copia(&c1).unwrap(), vec!["disco-0.qcow2.zst"]);
        let err = comprobar_cli(&c1, tmp.path(), None)
            .unwrap_err()
            .to_string();
        assert_eq!(err, "Dañada: disco-0.qcow2.zst");
    }

    #[test]
    fn prueba_ruta_segura_tar() {
        assert!(ruta_segura("a/b/c").unwrap().is_some());
        assert!(ruta_segura("./a/b").unwrap().is_some());
        assert!(ruta_segura(".").unwrap().is_none());
        assert!(ruta_segura("/etc/passwd").is_err());
        assert!(ruta_segura("a/../b").is_err());
        assert!(ruta_segura("../fuera").is_err());
    }

    /// Un almacén en memoria. `corta`: cuántos discos deja subir antes de que se vaya la luz.
    struct Falso {
        prefijo: &'static str,
        discos: RefCell<BTreeMap<String, (Vec<u8>, bool)>>,
        corta: Cell<usize>,
    }
    impl Falso {
        fn nuevo(prefijo: &'static str) -> Self {
            let fabrica = ("debian.qcow2".to_owned(), (b"fabrica".to_vec(), true));
            Self {
                prefijo,
                discos: RefCell::new([fabrica].into()),
                corta: Cell::new(usize::MAX),
            }
        }
        fn nombres(&self) -> Vec<String> {
            self.discos.borrow().keys().cloned().collect()
        }
    }
    impl AlmacenCopias for Falso {
        fn prefijo(&self) -> &str {
            self.prefijo
        }
        fn preparar(&self) -> Result<(), Error> {
            Ok(())
        }
        fn volumenes(&self) -> Result<BTreeSet<String>, Error> {
            Ok(self.nombres().into_iter().collect())
        }
        fn espacio_libre(&self) -> Result<i64, Error> {
            Ok(MARGEN * 2)
        }
        fn ruta_disco(&self, nombre: &str) -> Result<String, Error> {
            Ok(format!("/p/{nombre}"))
        }
        fn borrar_disco(&self, nombre: &str, _: bool) -> Result<(), Error> {
            self.discos.borrow_mut().remove(nombre);
            Ok(())
        }
        fn leer_disco(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
            Ok(Box::new(io::Cursor::new(
                self.discos.borrow()[nombre].0.clone(),
            )))
        }
        fn subir(
            &self,
            nombre: &str,
            datos: &mut dyn Read,
            _: Option<&str>,
            _: i64,
            plantilla: bool,
        ) -> Result<(), Error> {
            let mut v = Vec::new();
            datos.read_to_end(&mut v)?;
            let quedan = self.corta.get();
            if quedan == 0 {
                v.truncate(9);
            }
            self.discos
                .borrow_mut()
                .insert(nombre.into(), (v, plantilla));
            self.corta.set(quedan.checked_sub(1).ok_or("se va la luz")?);
            Ok(())
        }
    }

    fn entrada_tar(tipo: u8, nombre: &str, modo: u32, datos: &[u8]) -> Vec<u8> {
        let mut b = vec![0u8; 512];
        b[..nombre.len()].copy_from_slice(nombre.as_bytes());
        b[100..107].copy_from_slice(format!("{modo:07o}").as_bytes());
        b[124..135].copy_from_slice(format!("{:011o}", datos.len()).as_bytes());
        b[136..147].copy_from_slice(format!("{:011o}", 1_600_000_000).as_bytes());
        b[156] = tipo;
        b.extend(datos);
        b.resize(b.len().next_multiple_of(512), 0);
        b
    }

    /// Una copia entera: plantilla propia, un escritorio encima, la de fábrica, base y datos.
    fn copia_entera(dir: &Path, base_del_hijo: &str) -> PathBuf {
        copia_desde(dir, base_del_hijo, "/p")
    }
    /// `carpeta`: la que tenía escrita el escritorio para su plantilla.
    fn copia_desde(dir: &Path, base_del_hijo: &str, carpeta: &str) -> PathBuf {
        copia_cifrada(dir, base_del_hijo, carpeta, None)
    }

    fn copia_cifrada(
        dir: &Path,
        base_del_hijo: &str,
        carpeta: &str,
        clave: Option<&Clave>,
    ) -> PathBuf {
        let bd = dir.join("origen.db");
        let _ = fs::remove_file(&bd);
        let db = Connection::open(&bd).unwrap();
        db.execute_batch(
            "CREATE TABLE personas(id TEXT); INSERT INTO personas VALUES('p1');
             CREATE TABLE discos(nombre TEXT PRIMARY KEY); INSERT INTO discos VALUES('vdi-e1.qcow2');
             CREATE TABLE escritorios(id TEXT PRIMARY KEY, uuid TEXT, disco TEXT REFERENCES discos(nombre));
             INSERT INTO escritorios VALUES('e1','viejo','vdi-e1.qcow2');
             CREATE TABLE sobrantes(disco TEXT); INSERT INTO sobrantes VALUES('vdi-resto.qcow2');
             CREATE TABLE ajustes(clave TEXT, valor TEXT); INSERT INTO ajustes VALUES('copias','{}'),('otro','1');
             CREATE TABLE registro(que TEXT);",
        )
        .unwrap();
        drop(db);
        let d = dir.join("copia-20260101-100000");
        fs::create_dir_all(&d).unwrap();
        let zst = |archivo: &str, bytes: &[u8]| {
            let mut e = Escribe::nuevo(&d, archivo.to_owned(), clave).unwrap();
            e.write_all(bytes).unwrap();
            serde_json::to_value(e.cerrar().unwrap()).unwrap()
        };
        let disco = |n: usize, volumen: &str, base: Value, bytes: &[u8]| {
            let mut j = zst(&format!("disco-{n}.qcow2.zst"), bytes);
            j["volumen"] = volumen.into();
            j["nombre"] = format!("Disco {n}").into();
            j["como"] = "escritorio".into();
            j["capacidad"] = 4096.into();
            j["base"] = base;
            j["sello"] = "1/1".into();
            j
        };
        let plantilla = "vdi-plantilla-a.qcow2";
        let mut tar = entrada_tar(b'5', "fotos", 0o755, b"");
        tar.extend(entrada_tar(b'0', "fotos/a.jpg", 0o644, b"foto"));
        tar.extend(entrada_tar(b'0', "guion.sh", 0o500, b"sh"));
        let apuntes = br#"{"admitidos":{},"usos":{"escritorios":"Grande"},"discos":{"vdi-e1.qcow2":{"almacen":"Grande"}}}"#;
        tar.extend(entrada_tar(b'0', "almacenes.json", 0o600, apuntes));
        tar.extend([0; 1024]);
        let discos = [
            disco(
                0,
                "vdi-e1.qcow2",
                base_del_hijo.into(),
                &bloque_qcow2(104, format!("{carpeta}/{plantilla}").as_bytes(), 16, 0),
            ),
            disco(1, plantilla, Value::Null, b"plantilla"),
            disco(2, "debian.qcow2", Value::Null, b"fabrica"),
        ];
        let mut m = serde_json::json!({
            "formato": 1, "cuando": 1700000000.0, "quien": "admin", "prefijo": "vdi", "discos": discos,
            "saltados": [], "escritorios": [], "base": zst("base.db.zst", &fs::read(&bd).unwrap()), "datos": zst("datos.tar.zst", &tar),
        });
        m["firma"] = formato::firma(&m).into();
        fs::write(d.join("manifiesto.json"), formato::volcar(&m, false)).unwrap();
        if let Some(c) = clave {
            // El mismo manifiesto, sellado como lo deja el portal.
            let mut m = Manifiesto::leer(&d).unwrap();
            m.sellar(c).unwrap();
            fs::remove_file(d.join("manifiesto.json")).unwrap();
            m.escribir(&d).unwrap();
        }
        d
    }

    #[test]
    fn comprobar_una_cifrada_cambiada_con_las_huellas_rehechas() {
        let tmp = tempfile::tempdir().unwrap();
        let clave = Clave::derivar("una frase de prueba", [7; 16]).unwrap();
        let d = copia_cifrada(tmp.path(), "vdi-plantilla-a.qcow2", "/x", Some(&clave));
        let mira = |frase| comprobar_cli(&d, tmp.path(), frase).map_err(|e| e.to_string());
        let sin_clave = mira(None).unwrap();
        assert!(sin_clave.contains("sin su clave"), "{sin_clave}");
        assert_eq!(
            mira(Some("una frase de prueba")).unwrap(),
            "La copia está bien."
        );
        assert!(mira(Some("otra frase distinta")).is_err());

        // Se cambia un disco y se rehacen su huella y la firma del manifiesto.
        let ruta = d.join("manifiesto.json");
        let mut m: Value = serde_json::from_slice(&fs::read(&ruta).unwrap()).unwrap();
        let archivo = d.join(m["discos"][0]["archivo"].as_str().unwrap());
        let mut bytes = fs::read(&archivo).unwrap();
        *bytes.last_mut().unwrap() ^= 1;
        fs::remove_file(&archivo).unwrap();
        fs::write(&archivo, &bytes).unwrap();
        m["discos"][0]["sha256"] = base16ct::lower::encode_string(&Sha256::digest(&bytes)).into();
        m.as_object_mut().unwrap().remove("firma");
        m["firma"] = formato::firma(&m).into();
        fs::remove_file(&ruta).unwrap();
        fs::write(&ruta, formato::volcar(&m, false)).unwrap();

        assert!(comprobar_copia(&d).unwrap().is_empty());
        assert!(mira(None).unwrap().contains("sin su clave"));
        let err = mira(Some("una frase de prueba")).unwrap_err();
        assert!(err.contains("no coincide con la clave"), "{err}");
        cifrado::guardar(tmp.path(), &clave).unwrap();
        assert!(mira(None).is_err());
    }

    fn sale(copia: &Path, datos: &Path, motor: &Falso) -> Result<(), String> {
        sale_con(copia, datos, motor, None)
    }

    fn sale_con(
        copia: &Path,
        datos: &Path,
        motor: &Falso,
        frase: Option<&str>,
    ) -> Result<(), String> {
        // Otra prueba que esté lanzando un programa hereda el cerrojo un instante.
        for _ in 0..50 {
            match restaurar(copia, datos, motor, frase, |_| {}) {
                Err(e) if e.to_string().contains("está en marcha") => {
                    std::thread::sleep(Duration::from_millis(20));
                }
                r => return r.map(drop).map_err(|e| e.to_string()),
            }
        }
        Err("El portal está en marcha".into())
    }

    #[test]
    fn avisa_si_tardan_en_contestar_y_no_si_contestan() {
        let contar = |tarda: u64| {
            let veces = Arc::new(AtomicUsize::new(0));
            let v = veces.clone();
            let vigia = vigilar(
                move || thread::sleep(Duration::from_millis(tarda)),
                move || {
                    v.fetch_add(1, Ordering::SeqCst);
                },
                [10, 100, 150].map(Duration::from_millis),
            );
            thread::sleep(Duration::from_millis(600));
            drop(vigia);
            veces.load(Ordering::SeqCst)
        };
        assert_eq!(contar(1), 0);
        let veces = contar(5_000);
        assert!((2..=5).contains(&veces), "{veces}");
    }

    #[test]
    fn restaura_con_otro_prefijo_y_tras_un_corte() {
        let tmp = tempfile::tempdir().unwrap();
        let (copia, datos) = (
            copia_entera(tmp.path(), "vdi-plantilla-a.qcow2"),
            tmp.path().join("datos"),
        );
        let motor = Falso::nuevo("otro");
        motor.corta.set(1); // la plantilla llega; el escritorio, no
        assert!(
            sale(&copia, &datos, &motor)
                .unwrap_err()
                .contains("se va la luz")
        );
        assert_eq!(
            fs::read_to_string(datos.join(".restaurando.json")).unwrap(),
            r#"["otro-e1.qcow2","otro-plantilla-a.qcow2"]"#
        );
        // Dice qué hacer, y eso basta: abajo, la misma orden sin tocar nada la termina.
        motor.corta.set(0);
        let e = sale(&copia, &datos, &motor).unwrap_err();
        assert!(e.contains("vuelve a lanzar la misma orden"), "{e}");
        assert!(!datos.join("portal.db").exists());
        motor.corta.set(usize::MAX);
        sale(&copia, &datos, &motor).unwrap();
        assert!(!datos.join(".restaurando.json").exists());
        assert_eq!(
            motor.nombres(),
            ["debian.qcow2", "otro-e1.qcow2", "otro-plantilla-a.qcow2"]
        );
        {
            let discos = motor.discos.borrow();
            assert!(
                String::from_utf8_lossy(&discos["otro-e1.qcow2"].0)
                    .contains("/p/otro-plantilla-a.qcow2")
            );
            assert!(!discos["otro-e1.qcow2"].1 && discos["otro-plantilla-a.qcow2"].1);
        }
        let db = Connection::open(datos.join("portal.db")).unwrap();
        let diario: String = db
            .query_row("PRAGMA journal_mode", [], |r| r.get(0))
            .unwrap();
        assert_eq!(diario, "wal", "sin él el portal no arranca");
        let (disco, uuid): (String, String) = db
            .query_row(
                "SELECT disco,uuid FROM escritorios JOIN discos ON nombre=disco",
                [],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .unwrap();
        assert_eq!(disco, "otro-e1.qcow2");
        assert_ne!(uuid, "viejo");
        // La plantilla no la nombra nadie en la base: se borrará sola cuando no haga falta. Las copias programadas no pasan al otro portal.
        assert_eq!(
            db.query_row("SELECT group_concat(disco) FROM sobrantes", [], |r| r
                .get::<_, String>(0))
                .unwrap(),
            "otro-plantilla-a.qcow2"
        );
        assert_eq!(
            db.query_row("SELECT group_concat(clave) FROM ajustes", [], |r| r
                .get::<_, String>(0))
                .unwrap(),
            "otro"
        );
        drop(db);
        let modo = |f: &str| fs::metadata(datos.join(f)).unwrap().permissions().mode() & 0o777;
        assert_eq!(
            (modo("portal.db"), modo("fotos/a.jpg"), modo("guion.sh")),
            (0o600, 0o600, 0o700)
        );
        // Ya tiene cuentas: no se pisa.
        let e = sale(&copia, &datos, &motor).unwrap_err();
        assert!(e.contains("ya hay un portal con cuentas"), "{e}");
    }

    #[test]
    fn restaura_con_la_base_que_estaba_en_otra_carpeta() {
        let tmp = tempfile::tempdir().unwrap();
        // La plantilla estaba en otro almacén: mismo nombre, otra ruta en la cabecera.
        let copia = copia_desde(tmp.path(), "vdi-plantilla-a.qcow2", "/antes");
        let datos = tmp.path().join("datos");
        let motor = Falso::nuevo("vdi");
        sale(&copia, &datos, &motor).unwrap();
        let hijo = motor.discos.borrow()["vdi-e1.qcow2"].0.clone();
        let texto = String::from_utf8_lossy(&hijo);
        assert!(texto.contains("/p/vdi-plantilla-a.qcow2") && !texto.contains("/antes/"));
        // Nada apunta ya a almacenes de antes: los discos están en el de siempre.
        assert!(!datos.join("almacenes.json").exists());
    }

    #[test]
    fn restaura_una_cifrada_solo_con_su_clave() {
        const FRASE: &str = "la frase de las copias";
        let tmp = tempfile::tempdir().unwrap();
        let clave = Clave::nueva(FRASE).unwrap();
        let copia = copia_cifrada(tmp.path(), "vdi-plantilla-a.qcow2", "/p", Some(&clave));
        let datos = tmp.path().join("datos");
        let motor = Falso::nuevo("vdi");
        for (frase, motivo) in [
            (None, "falta su clave"),
            (Some("corta"), "entre 12 y 200"),
            (Some("otra frase distinta"), "no es la clave"),
        ] {
            let e = sale_con(&copia, &datos, &motor, frase).unwrap_err();
            assert!(e.contains(motivo), "{e}");
            assert!(!datos.exists() && motor.nombres() == ["debian.qcow2"]);
        }
        // Un manifiesto cambiado, aunque su firma sin clave cuadre, no entra.
        let ruta = copia.join("manifiesto.json");
        let bueno = fs::read_to_string(&ruta).unwrap();
        let mut m: Value = serde_json::from_str(&bueno).unwrap();
        m["quien"] = "otro".into();
        m["firma"] = formato::firma(&m).into();
        fs::write(&ruta, formato::volcar(&m, false)).unwrap();
        let e = sale_con(&copia, &datos, &motor, Some(FRASE)).unwrap_err();
        assert!(e.contains("no coincide con la clave"), "{e}");
        fs::write(&ruta, bueno).unwrap();
        sale_con(&copia, &datos, &motor, Some(FRASE)).unwrap();
        assert_eq!(
            fs::read(datos.join("fotos/a.jpg")).unwrap(),
            b"foto".to_vec()
        );
        assert!(cifrado::buscar(&datos, &clave.id()).unwrap().is_some());
    }

    #[test]
    fn restaurar_no_pisa_lo_que_no_entiende() {
        let tmp = tempfile::tempdir().unwrap();
        let (copia, datos) = (
            copia_entera(tmp.path(), "vdi-plantilla-a.qcow2"),
            tmp.path().join("datos"),
        );
        fs::create_dir(&datos).unwrap();
        let motor = Falso::nuevo("vdi");
        let intacto = |motor: &Falso| motor.nombres() == ["debian.qcow2"];
        // Una base que no se puede leer no es una base vacía.
        fs::write(
            datos.join("portal.db"),
            b"esto no es una base de datos, pero puede ser lo unico que queda",
        )
        .unwrap();
        assert!(
            sale(&copia, &datos, &motor)
                .unwrap_err()
                .contains("No se puede saber")
        );
        assert!(
            fs::read(datos.join("portal.db"))
                .unwrap()
                .starts_with(b"esto no es")
                && intacto(&motor)
        );
        fs::remove_file(datos.join("portal.db")).unwrap();
        // El portal en marcha tiene el cerrojo.
        let llave = File::create(datos.join(".en-uso")).unwrap();
        flock(&llave, FlockOperation::LockExclusive).unwrap();
        assert!(
            sale(&copia, &datos, &motor)
                .unwrap_err()
                .contains("está en marcha")
        );
        drop(llave);
        // Lo que dejó a medias otro intento no se puede ignorar.
        fs::write(datos.join(".restaurando.json"), "[\"vdi-").unwrap();
        assert!(
            sale(&copia, &datos, &motor)
                .unwrap_err()
                .contains("No se entiende")
        );
        fs::remove_file(datos.join(".restaurando.json")).unwrap();
        // Un disco con ese nombre que ya estaba es de otro portal.
        motor
            .discos
            .borrow_mut()
            .insert("vdi-e1.qcow2".into(), (b"suyo".to_vec(), false));
        assert!(
            sale(&copia, &datos, &motor)
                .unwrap_err()
                .contains("ya tiene discos")
        );
        assert_eq!(
            motor.discos.borrow_mut().remove("vdi-e1.qcow2").unwrap().0,
            b"suyo"
        );
        // La plantilla de fábrica tiene que ser la misma.
        motor
            .discos
            .borrow_mut()
            .insert("debian.qcow2".into(), (b"otra".to_vec(), true));
        assert!(
            sale(&copia, &datos, &motor)
                .unwrap_err()
                .contains("no es el de la copia")
        );
        // Falta la base de un disco: se dice, sin caerse.
        let motor = Falso::nuevo("vdi");
        let otra = tempfile::tempdir().unwrap();
        let coja = copia_entera(otra.path(), "vdi-plantilla-perdida.qcow2");
        assert!(
            sale(&coja, &datos, &motor)
                .unwrap_err()
                .contains("falta la base")
        );
        assert!(intacto(&motor) && !datos.join("portal.db").exists());
    }

    #[test]
    fn datos_raros_en_el_tar() {
        let tmp = tempfile::tempdir().unwrap();
        let sacar = |b: Vec<u8>| extraer_tar(&mut b.as_slice(), tmp.path()).is_ok();
        assert!(sacar(entrada_tar(b'0', "bien", 0o600, b"x")));
        for registro in ["3 ", "2 a\n", "0 a=b\n", "99 path=a\n"] {
            assert!(
                !sacar(entrada_tar(b'x', "pax", 0o600, registro.as_bytes())),
                "{registro}"
            );
        }
        assert!(!sacar(entrada_tar(b'0', "../fuera", 0o600, b"x")));
        assert!(!sacar(entrada_tar(b'2', "enlace", 0o600, b"")));
        let mut enorme = entrada_tar(b'L', "largo", 0o600, b"");
        enorme[124..135].copy_from_slice(b"77777777777");
        assert!(!sacar(enorme));
        let mut corto = entrada_tar(b'0', "corto", 0o600, &[1; 600]);
        corto.truncate(700);
        assert!(!sacar(corto));
    }

    #[test]
    fn al_restaurar_viene_al_principal_lo_que_traia_la_copia() {
        let db = Connection::open_in_memory().unwrap();
        db.execute_batch(
            "CREATE TABLE nodos(id INTEGER, identidad TEXT, clave TEXT);
             CREATE TABLE nodo_borrar(nodo INTEGER, volumen TEXT);CREATE TABLE nodo_plantillas(nodo INTEGER, volumen TEXT);
             CREATE TABLE nodo_trabajos(escritorio TEXT);CREATE TABLE suspendidos(escritorio TEXT);
             CREATE TABLE nodo_escritorios(escritorio TEXT, nodo INTEGER, uuid TEXT, volumen TEXT, encender INTEGER);
             CREATE TABLE escritorios(id TEXT, uuid TEXT, volumen TEXT, estado TEXT, aviso TEXT);
             CREATE TABLE puntos(escritorio TEXT, volumen TEXT);
             INSERT INTO escritorios VALUES('entero','u1','a','suspendido',''),('sin-punto','u2','b','apagado',''),('sin-disco','u3','c','apagado','');
             INSERT INTO nodo_escritorios SELECT id,1,'n'||id,volumen,1 FROM escritorios;
             INSERT INTO puntos VALUES('entero','a1'),('sin-punto','b1');
             INSERT INTO suspendidos VALUES('entero');INSERT INTO nodo_trabajos VALUES('entero');",
        )
        .unwrap();
        let traidos = ["a", "a1", "b"].map(str::to_owned).into();
        olvidar_nodos(&db, &traidos).unwrap();
        let quedan: String = db
            .query_row(
                "SELECT group_concat(escritorio) FROM (SELECT escritorio FROM nodo_escritorios ORDER BY escritorio)",
                [],
                |f| f.get(0),
            )
            .unwrap();
        assert_eq!(quedan, "sin-disco,sin-punto");
        let entero: (String, i64) = db
            .query_row(
                "SELECT estado,(SELECT count(*) FROM suspendidos)+(SELECT count(*) FROM nodo_trabajos) FROM escritorios WHERE id='entero'",
                [],
                |f| Ok((f.get(0)?, f.get(1)?)),
            )
            .unwrap();
        assert_eq!(entero, ("apagado".into(), 0));
    }

    #[test]
    fn restaurar_pide_confirmar_otra_vez_los_nodos() {
        let db = Connection::open_in_memory().unwrap();
        olvidar_nodos(&db, &BTreeSet::new()).unwrap(); // una copia de antes de que hubiera nodos
        db.execute_batch("CREATE TABLE escritorios(id TEXT PRIMARY KEY, uuid TEXT);")
            .unwrap();
        // Solo las tablas de los nodos: las demás cuelgan de otras que aquí no están.
        let todo = include_str!("escritura/propias.sql");
        let desde = todo.find("-- Varios servidores.").unwrap();
        let hasta = todo.find("-- Fin de varios servidores.").unwrap();
        db.execute_batch(&todo[desde..hasta]).unwrap();
        db.execute_batch(
            "INSERT INTO escritorios VALUES('e','nuevo');
             INSERT INTO nodos(id,nombre,direccion,identidad,clave,creado) VALUES(1,'n','a@b','i','k',1);
             INSERT INTO nodo_escritorios(escritorio,nodo,uuid,volumen,encender) VALUES('e',1,'viejo','v',1);
             INSERT INTO nodo_borrar(nodo,volumen) VALUES(1,'x');",
        )
        .unwrap();
        olvidar_nodos(&db, &BTreeSet::new()).unwrap();
        let queda: (String, String, i64, i64) = db
            .query_row(
                "SELECT identidad,uuid,encender,(SELECT count(*) FROM nodo_borrar) FROM nodos,nodo_escritorios",
                [],
                |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?)),
            )
            .unwrap();
        assert_eq!(queda, (String::new(), "nuevo".into(), 0, 0));
    }

    #[test]
    fn un_enlace_de_la_carpeta_no_saca_archivos_fuera() {
        let tmp = tempfile::tempdir().unwrap();
        let (datos, fuera) = (tmp.path().join("datos"), tmp.path().join("fuera"));
        fs::create_dir(&datos).unwrap();
        fs::create_dir(&fuera).unwrap();
        std::os::unix::fs::symlink(&fuera, datos.join("tls")).unwrap();
        let mut tar = vec![0u8; 2048];
        tar[..9].copy_from_slice(b"tls/clave");
        tar[100..108].copy_from_slice(b"0000600\0");
        tar[124..136].copy_from_slice(b"00000000001\0");
        tar[156] = b'0';
        tar[512] = b'x';
        assert!(extraer_tar(&mut tar.as_slice(), &datos).is_err());
        assert!(!fuera.join("clave").exists());
    }
}
