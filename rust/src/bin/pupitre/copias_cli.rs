//! Órdenes de consola para copias de seguridad: `pupitre copias listar|comprobar|restaurar <ruta>`.
//! Sigue a `vdi/copias.py` (`otro_nombre`, `cambiar_base`, `restaurar`, `huella_disco`, `main`).
use crate::{
    Error,
    motor::almacen::Almacen,
    solo::copias::formato::{self, Disco, Manifiesto, Marcha},
};
use rand::Rng;
use rusqlite::{Connection, OptionalExtension};
use rustix::fs::{FlockOperation, flock};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    env,
    fs::{self, DirBuilder, OpenOptions},
    io::{self, Read, Write},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt},
    path::{Component, Path, PathBuf},
    sync::atomic::AtomicBool,
};

const GIB: u64 = 1 << 30;
const MARGEN: i64 = 5 * (1 << 30);
const TROZO: usize = 1 << 20;
const URI_KVM: &str = "qemu:///system";
const POZO_KVM: &str = "pupitre";
const CARPETA_KVM: &str = "/var/lib/libvirt/images/pupitre";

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
            almacen: Almacen::nuevo(URI_KVM, POZO_KVM, &prefijo),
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
}

/// Entrada de consola: `pupitre copias listar|comprobar|restaurar <ruta>`.
pub fn ejecutar(args: Vec<String>) -> Result<(), Error> {
    let [que, ruta_str] = args.as_slice() else {
        return Err(USO.into());
    };
    let ruta = fs::canonicalize(ruta_str).unwrap_or_else(|_| PathBuf::from(ruta_str));
    match que.as_str() {
        "listar" => listar(&ruta),
        "comprobar" => comprobar_cli(&ruta),
        "restaurar" => restaurar_cli(&ruta),
        _ => Err(USO.into()),
    }
}

fn marcha_quieto<'a>(corte: &'a AtomicBool, sigue: &'a (dyn Fn(u64) + Sync)) -> Marcha<'a> {
    Marcha { corte, sigue }
}

fn listar(carpeta: &Path) -> Result<(), Error> {
    for d in formato::todas(carpeta)? {
        let m = Manifiesto::leer(&d)?;
        let nombre = formato::nombre(&d);
        let gb = formato::tamano(&d, &m).0 as f64 / GIB as f64;
        let sin = if m.saltados.is_empty() {
            String::new()
        } else {
            format!(", {} SIN COPIAR", m.saltados.len())
        };
        println!("{nombre}  {} discos, {gb:.1} GB{sin}", m.discos.len());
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

fn comprobar_cli(copia: &Path) -> Result<(), Error> {
    let mal = comprobar_copia(copia)?;
    if !mal.is_empty() {
        return Err(format!("Dañada: {}", mal.join(", ")).into());
    }
    println!("La copia está bien.");
    Ok(())
}

fn restaurar_cli(copia: &Path) -> Result<(), Error> {
    let datos = env::var_os("VDI_DATOS")
        .filter(|p| !p.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(datos_por_defecto);
    let prefijo = env::var("VDI_PREFIJO").unwrap_or_else(|_| "vdi".into());
    let motor = AlmacenLibvirt::nuevo(prefijo);
    let m = restaurar(copia, &datos, &motor, |linea| println!("{linea}"))?;
    println!("Hecho. Ya puedes arrancar el portal.");
    for x in m.saltados {
        println!("OJO: la copia no incluye {}. {}", x.nombre, x.motivo);
    }
    Ok(())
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
    fn nuevo(mut interno: R, nueva: &str) -> Result<Self, Error> {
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

fn es_plantilla_al_restaurar(d_base: Option<&str>, v: &str, ahora: &str) -> bool {
    let propio = v.strip_prefix(ahora).is_some_and(|r| r.starts_with('-'));
    (d_base.is_none() && (v.contains("-plantilla-") || v.contains("-medio-"))) || !propio
}

/// Rehace un portal entero en una instancia vacía. La base de datos se pone al final.
pub fn restaurar(
    copia: &Path,
    datos: &Path,
    motor: &dyn AlmacenCopias,
    mut di: impl FnMut(&str),
) -> Result<Manifiesto, Error> {
    let m = Manifiesto::leer(copia)?;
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
    // Una base que no se puede leer no está vacía: no se escribe encima.
    if base.exists()
        && con_cuentas(&base).map_err(|e| {
            format!(
                "No se puede leer {} ({e}). No se ha tocado nada.",
                base.display()
            )
        })?
    {
        return Err(format!(
            "En {} ya hay un portal con cuentas. Restaura en una instancia vacía.",
            datos.display()
        )
        .into());
    }

    di("Comprobando la copia…");
    let mal = comprobar_copia(copia)?;
    if !mal.is_empty() {
        return Err(format!("La copia está dañada: {}", mal.join(", ")).into());
    }

    motor.preparar()?;
    let (antes, ahora) = (m.prefijo.as_str(), motor.prefijo());
    if a_medias.exists() {
        let texto = fs::read_to_string(&a_medias)?;
        let previos: Vec<String> = serde_json::from_str(&texto).map_err(|_| {
            format!(
                "No se entiende {}, que apunta los discos de un intento anterior. No se ha borrado nada.",
                a_medias.display()
            )
        })?;
        for v in previos {
            motor.borrar_disco(&v, true)?;
        }
    }

    let hay = motor.volumenes()?;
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
    if motor.espacio_libre()? < necesario {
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
        if hay.contains(v) {
            if huella_disco(motor, v)? != d.archivo.sha256_dentro {
                return Err(format!("El disco {v} del servidor no es el de la copia.").into());
            }
            di(&format!("[{n}/{total}] {}: ya estaba", d.nombre));
            continue;
        }
        mios.insert(0, v.clone());
        apuntar(&a_medias, &mios)?;

        let lector = formato::Lee::nuevo(copia, &d.archivo, &marcha)?;
        let nueva_base = match d.base.as_deref() {
            Some(b) => {
                let destino = &nombres[b];
                if destino != b {
                    Some(motor.ruta_disco(destino)?)
                } else {
                    None
                }
            }
            None => None,
        };
        let base_subida = d
            .base
            .as_deref()
            .and_then(|b| nombres.get(b).map(String::as_str));
        let plantilla = es_plantilla_al_restaurar(d.base.as_deref(), v, ahora);

        let mut h = Sha256::new();
        if let Some(ruta_base) = nueva_base {
            let mut flujo = Contar {
                interno: CambiarBase::nuevo(lector, &ruta_base)?,
                hasher: &mut h,
            };
            motor.subir(v, &mut flujo, base_subida, d.capacidad, plantilla)?;
        } else {
            let mut flujo = Contar {
                interno: lector,
                hasher: &mut h,
            };
            motor.subir(v, &mut flujo, base_subida, d.capacidad, plantilla)?;
        }
        if huella_disco(motor, v)? != hex_sha256(h) {
            return Err(format!("El disco {v} no ha quedado bien escrito.").into());
        }
        di(&format!("[{n}/{total}] {}", d.nombre));
    }

    let mut lector_datos = formato::Lee::nuevo(copia, &m.datos, &marcha)?;
    extraer_tar(&mut lector_datos, datos)?;

    let tmp = datos.join(".portal.db.nueva");
    let _ = fs::remove_file(&tmp);
    {
        let mut lector_bd = formato::Lee::nuevo(copia, &m.base, &marcha)?;
        let mut f = formato::crear(&tmp)?;
        io::copy(&mut lector_bd, &mut f)?;
        f.sync_all()?;
    }

    reparar_bd(&tmp, antes, ahora, &nombres)?;

    for x in ["portal.db-wal", "portal.db-shm"] {
        let _ = fs::remove_file(datos.join(x));
    }
    fs::rename(&tmp, &base)?;
    let _ = fs::remove_file(&a_medias);
    Ok(m)
}

fn con_cuentas(base: &Path) -> rusqlite::Result<bool> {
    let db = Connection::open(base)?;
    let hay = |sql: &str| -> rusqlite::Result<bool> {
        Ok(db.query_row(sql, [], |_| Ok(())).optional()?.is_some())
    };
    Ok(
        hay("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personas'")?
            && hay("SELECT 1 FROM personas LIMIT 1")?,
    )
}

/// Cambia la lista de golpe: tras un corte está la de antes o la nueva, nunca media.
fn apuntar(ruta: &Path, discos: &[String]) -> Result<(), Error> {
    let nueva = ruta.with_extension("nuevo");
    let _ = fs::remove_file(&nueva);
    let mut f = formato::crear(&nueva)?;
    f.write_all(serde_json::to_string(discos)?.as_bytes())?;
    f.sync_all()?;
    fs::rename(&nueva, ruta)?;
    if let Some(carpeta) = ruta.parent() {
        fs::File::open(carpeta)?.sync_all()?;
    }
    Ok(())
}

fn reparar_bd(
    ruta_bd: &Path,
    antes: &str,
    ahora: &str,
    nombres: &BTreeMap<String, String>,
) -> Result<(), Error> {
    let db = Connection::open(ruta_bd)?;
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
    let integridad: String = db.query_row("PRAGMA integrity_check", [], |r| r.get(0))?;
    let mut fk = db.prepare("PRAGMA foreign_key_check")?;
    let hay_fk = fk.query([])?.next()?.is_some();
    if integridad != "ok" || hay_fk {
        return Err("La base de datos de la copia no está bien.".into());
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
        let largo = pax_size.take().unwrap_or(largo_cab);

        const MAX_CABECERA_TAR: u64 = 1 << 20;
        if tipo == b'x' || tipo == b'g' {
            if largo > MAX_CABECERA_TAR {
                return Err("Cabecera extendida del archivo de datos demasiado grande.".into());
            }
            let mut datos = vec![0u8; usize::try_from(largo)?];
            lector.read_exact(&mut datos)?;
            saltar_relleno(lector, largo)?;
            if tipo == b'x' {
                parsear_pax(&datos, &mut pax_path, &mut pax_size)?;
            }
            continue;
        }
        if tipo == b'L' {
            if largo > MAX_CABECERA_TAR {
                return Err("Nombre largo del archivo de datos demasiado grande.".into());
            }
            let mut datos = vec![0u8; usize::try_from(largo)?];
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
                let _ = fs::remove_file(&ruta);
                let mut f = OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .mode(modo & 0o600)
                    .open(&ruta)?;
                let mut tomado = lector.take(largo);
                io::copy(&mut tomado, &mut f)?;
                if tomado.limit() != 0 {
                    return Err("El archivo de datos está truncado.".into());
                }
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
        if largo_reg == 0 || largo_reg > resto.len() {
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
            let mut e = Escribe::nuevo(&d, archivo.to_owned()).unwrap();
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
        assert!(comprobar_cli(&c1).is_ok());
        assert!(listar(tmp.path()).is_ok());

        // Corromper un archivo de la copia
        fs::write(c1.join("disco-0.qcow2.zst"), b"roto").unwrap();
        assert_eq!(comprobar_copia(&c1).unwrap(), vec!["disco-0.qcow2.zst"]);
        let err = comprobar_cli(&c1).unwrap_err().to_string();
        assert_eq!(err, "Dañada: disco-0.qcow2.zst");
    }

    #[test]
    fn prueba_es_plantilla_al_restaurar() {
        // Volumen ajeno (con y sin base) siempre es true
        assert!(es_plantilla_al_restaurar(
            Some("vdi-base.qcow2"),
            "ajeno.qcow2",
            "vdi"
        ));
        assert!(es_plantilla_al_restaurar(None, "ajeno.qcow2", "vdi"));
        // Prefijo parecido pero distinto
        assert!(es_plantilla_al_restaurar(
            Some("vdi-base.qcow2"),
            "vdib-abc.qcow2",
            "vdi"
        ));
        // Plantilla o medio propio sin base
        assert!(es_plantilla_al_restaurar(
            None,
            "vdi-plantilla-1.qcow2",
            "vdi"
        ));
        assert!(es_plantilla_al_restaurar(None, "vdi-medio-1.qcow2", "vdi"));
        // Plantilla o medio propio con base
        assert!(!es_plantilla_al_restaurar(
            Some("vdi-base.qcow2"),
            "vdi-plantilla-1.qcow2",
            "vdi"
        ));
        assert!(!es_plantilla_al_restaurar(
            Some("vdi-base.qcow2"),
            "vdi-medio-1.qcow2",
            "vdi"
        ));
        // Volumen propio normal sin base
        assert!(!es_plantilla_al_restaurar(None, "vdi-d1.qcow2", "vdi"));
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

    #[derive(Default)]
    struct MotorFalso {
        discos: std::sync::Mutex<BTreeMap<String, Vec<u8>>>,
        /// Si está, al subir el primer disco se guarda un enlace a lo apuntado en ese momento.
        testigo: Option<(PathBuf, PathBuf)>,
    }
    impl AlmacenCopias for MotorFalso {
        fn prefijo(&self) -> &str {
            "vdi"
        }
        fn preparar(&self) -> Result<(), Error> {
            Ok(())
        }
        fn volumenes(&self) -> Result<BTreeSet<String>, Error> {
            Ok(self.discos.lock().unwrap().keys().cloned().collect())
        }
        fn espacio_libre(&self) -> Result<i64, Error> {
            Ok(i64::MAX)
        }
        fn ruta_disco(&self, nombre: &str) -> Result<String, Error> {
            Ok(format!("/falso/{nombre}"))
        }
        fn borrar_disco(&self, nombre: &str, _: bool) -> Result<(), Error> {
            self.discos.lock().unwrap().remove(nombre);
            Ok(())
        }
        fn leer_disco(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
            let datos = self.discos.lock().unwrap()[nombre].clone();
            Ok(Box::new(io::Cursor::new(datos)))
        }
        fn subir(
            &self,
            nombre: &str,
            datos: &mut dyn Read,
            _: Option<&str>,
            _: i64,
            _: bool,
        ) -> Result<(), Error> {
            let mut todo = Vec::new();
            datos.read_to_end(&mut todo)?;
            let mut discos = self.discos.lock().unwrap();
            if discos.is_empty()
                && let Some((de, a)) = &self.testigo
            {
                fs::hard_link(de, a)?;
            }
            discos.insert(nombre.to_owned(), todo);
            Ok(())
        }
    }

    /// Una copia que se puede restaurar entera: dos escritorios y su base de datos.
    fn copia_entera(dir: &Path) -> PathBuf {
        let d = dir.join("copia-20260101-100000");
        fs::create_dir_all(&d).unwrap();
        let bd = dir.join("origen.db");
        Connection::open(&bd)
            .unwrap()
            .execute_batch(
                "CREATE TABLE personas(usuario TEXT); INSERT INTO personas VALUES('copiada');
                 CREATE TABLE sobrantes(volumen TEXT PRIMARY KEY);",
            )
            .unwrap();
        let zst = |archivo: &str, bytes: &[u8]| {
            let mut e = Escribe::nuevo(&d, archivo.to_owned()).unwrap();
            e.write_all(bytes).unwrap();
            serde_json::to_value(e.cerrar().unwrap()).unwrap()
        };
        let discos: Vec<Value> = ["vdi-d1.qcow2", "vdi-d2.qcow2"]
            .iter()
            .map(|v| {
                let mut x = zst(&format!("{v}.zst"), v.as_bytes());
                x["volumen"] = (*v).into();
                x["nombre"] = (*v).into();
                x["como"] = "escritorio".into();
                x["capacidad"] = 1024i64.into();
                x["base"] = Value::Null;
                x["sello"] = "1/1".into();
                x
            })
            .collect();
        let mut m = serde_json::json!({
            "formato": 1, "cuando": 1700000000.0, "quien": "admin", "prefijo": "vdi",
            "discos": discos, "saltados": [], "escritorios": [],
            "base": zst("base.db.zst", &fs::read(&bd).unwrap()), "datos": zst("datos.tar.zst", b""),
        });
        m["firma"] = formato::firma(&m).into();
        fs::write(d.join("manifiesto.json"), formato::volcar(&m, false)).unwrap();
        d
    }

    #[test]
    fn no_pisa_una_base_que_no_puede_leer() {
        let tmp = tempfile::tempdir().unwrap();
        let (copia, datos) = (copia_entera(tmp.path()), tmp.path().join("datos"));
        fs::create_dir(&datos).unwrap();
        let rota = vec![7u8; 4096];
        fs::write(datos.join("portal.db"), &rota).unwrap();
        let motor = MotorFalso::default();
        assert!(restaurar(&copia, &datos, &motor, |_| {}).is_err());
        assert_eq!(fs::read(datos.join("portal.db")).unwrap(), rota);
        assert!(motor.discos.lock().unwrap().is_empty());
    }

    #[test]
    fn apunta_los_discos_sin_escribir_encima() {
        let tmp = tempfile::tempdir().unwrap();
        let (copia, datos) = (copia_entera(tmp.path()), tmp.path().join("datos"));
        let testigo = tmp.path().join("testigo");
        let motor = MotorFalso {
            testigo: Some((datos.join(".restaurando.json"), testigo.clone())),
            ..Default::default()
        };
        restaurar(&copia, &datos, &motor, |_| {}).unwrap();
        // Lo apuntado antes del primer disco sigue entero: cada cambio es un archivo nuevo.
        assert_eq!(fs::read_to_string(testigo).unwrap(), r#"["vdi-d1.qcow2"]"#);
        assert!(!datos.join(".restaurando.json").exists());
    }

    #[test]
    fn no_sigue_con_lo_apuntado_a_medias() {
        let tmp = tempfile::tempdir().unwrap();
        let (copia, datos) = (copia_entera(tmp.path()), tmp.path().join("datos"));
        fs::create_dir(&datos).unwrap();
        fs::write(datos.join(".restaurando.json"), "[\"vdi-").unwrap();
        let motor = MotorFalso::default();
        let err = restaurar(&copia, &datos, &motor, |_| {}).err();
        assert!(err.is_some_and(|e| e.to_string().contains(".restaurando.json")));
        assert!(!datos.join("portal.db").exists());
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
