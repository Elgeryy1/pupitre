//! Una vez al día, con el servidor tranquilo, se hace lo que hará la primera clase:
//! crear un escritorio, encenderlo, ver que contesta y que da imagen, y borrarlo.
//!
//! No es de nadie: no sale en ninguna lista, ni en las cuotas ni en el uso. Tampoco quita sitio:
//! solo empieza si sobra memoria, y si alguien la necesita mientras tanto se retira.
//! Una vez por semana, además, recupera un escritorio de la última copia de seguridad,
//! para saber que sirve. Sigue fielmente a `vdi/autocomprobacion.py`.

#![allow(dead_code)]

use super::copias::formato::{Disco, Lee, Manifiesto, Marcha, todas};
use rusqlite::{Connection, params, types::ValueRef};
use serde_json::{Map, Value, json};
use std::{
    collections::{BTreeMap, HashMap},
    fs::File,
    io::{self, Read, Write},
    os::fd::AsFd,
    path::{Path, PathBuf},
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};

/// Memoria que ocupa el escritorio de prueba (MiB).
pub(crate) const RAM: i64 = 1024;
/// Memoria que debe quedar libre además, para que quepa otro escritorio (MiB).
pub(crate) const HOLGURA: i64 = 2048;
/// Plazo máximo esperando a que conteste el escritorio de prueba (segundos).
pub(crate) const PLAZO_SEGS: u64 = 180;
/// Intervalo entre sondeos mientras se espera al escritorio (segundos).
pub(crate) const PASO_SEGS: u64 = 2;
/// Margen libre exigido al recuperar un disco de copia (bytes).
pub(crate) const MARGEN_COPIA: i64 = 5 * (1 << 30);
/// Plazo máximo esperando a que la pantalla muestre imagen (segundos).
pub(crate) const PLAZO_IMAGEN_SEGS: u64 = 30;
/// Disco mínimo libre para lanzar la comprobación (bytes).
const DISCO_MINIMO: i64 = 8 * (1 << 30);
/// Plazo máximo leyendo el saludo RFB del servidor de pantalla.
const PLAZO_SALUDO: Duration = Duration::from_secs(5);
/// Diferencia mínima entre el valor más alto y el más bajo de un canal RGB para contar como imagen.
const UMBRAL_IMAGEN: u8 = 24;

pub(crate) const FALLOS: &[(&str, &str)] = &[
    ("disco", "no se ha podido crear el disco de un escritorio."),
    ("encender", "un escritorio de prueba no ha podido arrancar."),
    (
        "listo",
        "un escritorio de prueba ha arrancado, pero no contesta.",
    ),
    (
        "imagen",
        "un escritorio de prueba ha arrancado, pero no da imagen.",
    ),
    (
        "borrar",
        "el escritorio de prueba funcionó, pero no se ha podido borrar.",
    ),
];

pub(crate) const DE_COPIA: &[(&str, &str)] = &[
    (
        "traer",
        "un disco no se ha podido recuperar. Haz otra copia.",
    ),
    ("encender", "el escritorio recuperado no ha podido arrancar."),
    ("listo", "el escritorio recuperado arranca, pero no contesta."),
    (
        "imagen",
        "el escritorio recuperado arranca, pero no da imagen.",
    ),
    (
        "borrar",
        "el escritorio recuperado funcionó, pero no se ha podido borrar.",
    ),
];

const HEREDA: &[&str] = &["so", "firmware", "tpm", "disco_bus", "tarjeta_red", "video"];

/// Busca el mensaje exacto en `FALLOS` o `DE_COPIA`.
pub(crate) fn texto_fallo<'a>(tabla: &'a [(&'a str, &'a str)], clave: &str) -> &'a str {
    tabla
        .iter()
        .find(|(k, _)| *k == clave)
        .map_or("no se ha podido terminar la comprobación.", |(_, v)| *v)
}

/// Pone la primera letra en mayúscula, conservando el resto.
pub(crate) fn mayuscula_inicial(texto: &str) -> String {
    let mut chars = texto.chars();
    match chars.next() {
        Some(c) => c.to_uppercase().collect::<String>() + chars.as_str(),
        None => String::new(),
    }
}

/// Comprueba si la cabecera recibida corresponde a un servidor de pantalla RFB.
pub(crate) fn saludo_bytes(datos: &[u8]) -> bool {
    datos.starts_with(b"RFB ")
}

/// ¿Hay un servidor de pantalla al otro lado del descriptor?
pub(crate) fn saludo(fd: &impl AsFd) -> bool {
    let Ok(clon) = fd.as_fd().try_clone_to_owned() else {
        return false;
    };
    let mut s = std::net::TcpStream::from(clon);
    if s.set_nonblocking(false).is_err() || s.set_read_timeout(Some(PLAZO_SALUDO)).is_err() {
        return false;
    }
    let mut buf = [0u8; 12];
    match s.read(&mut buf) {
        Ok(n) => saludo_bytes(&buf[..n]),
        Err(_) => false,
    }
}

/// Una pantalla toda del mismo color no cuenta: es lo que se ve cuando el escritorio
/// no ha llegado a dibujar nada.
pub(crate) fn hay_imagen(jpg: &[u8]) -> bool {
    if jpg.is_empty() {
        return false;
    }
    let Ok(img) = image::load_from_memory(jpg) else {
        return false;
    };
    let rgb = img.to_rgb8();
    let mut min = [u8::MAX; 3];
    let mut max = [u8::MIN; 3];
    let mut alguno = false;
    for p in rgb.pixels() {
        alguno = true;
        for c in 0..3 {
            min[c] = min[c].min(p[c]);
            max[c] = max[c].max(p[c]);
        }
        if (0..3).any(|c| max[c].saturating_sub(min[c]) > UMBRAL_IMAGEN) {
            return true;
        }
    }
    alguno && (0..3).any(|c| max[c].saturating_sub(min[c]) > UMBRAL_IMAGEN)
}

/// Por qué no conviene empezar ahora una comprobación, o `None` si hay sitio.
pub(crate) fn pega(
    ram_en_uso: i64,
    ram_max: i64,
    sobra: i64,
    disco_libre: i64,
    ocupados: bool,
) -> Option<&'static str> {
    if ram_en_uso + RAM + if ram_en_uso > 0 { HOLGURA } else { 0 } > ram_max
        || sobra < RAM + HOLGURA
    {
        return Some("No había memoria de sobra.");
    }
    if disco_libre < DISCO_MINIMO {
        return Some("Queda muy poco disco.");
    }
    if ocupados {
        return Some("Se estaban preparando otros escritorios.");
    }
    None
}

/// Una vez por semana. Si la última salió mal, todos los días hasta que salga bien.
pub(crate) fn toca_copia(
    activa_copia: bool,
    hay_almacenaje: bool,
    hay_ultima_copia: bool,
    ultima: Option<(f64, &str)>,
    ahora: f64,
) -> bool {
    if !activa_copia || !hay_almacenaje || !hay_ultima_copia {
        return false;
    }
    match ultima {
        None => true,
        Some((cuando, resultado)) => {
            let dias = if resultado == "mal" { 0.8 } else { 6.8 };
            ahora - cuando > dias * 86400.0
        }
    }
}

/// Guarda el resultado de una comprobación. De los aplazamientos solo interesa el último.
pub(crate) fn apuntar(
    bd: &Connection,
    ahora: f64,
    resultado: &str,
    texto: &str,
    segundos: f64,
    quien: &str,
    que: &str,
) -> rusqlite::Result<()> {
    bd.execute(
        "DELETE FROM comprobaciones WHERE resultado='luego' AND que=? OR cuando<?",
        params![que, ahora - 90.0 * 86400.0],
    )?;
    bd.execute(
        "INSERT INTO comprobaciones VALUES(?,?,?,?,?,?)",
        params![ahora, resultado, texto, segundos, quien, que],
    )?;
    Ok(())
}

/// Escritorio o plantilla de una copia apto para probarse en una máquina Linux BIOS sin TPM.
#[derive(Clone, Debug)]
pub(crate) struct Candidato {
    pub(crate) id: String,
    pub(crate) disco: Disco,
    pub(crate) base: Option<Disco>,
    pub(crate) equipo: Value,
    pub(crate) largo: u64,
}

fn equipo_de_serie() -> Map<String, Value> {
    let mut m = Map::new();
    m.insert("so".into(), json!(""));
    m.insert("firmware".into(), json!("bios"));
    m.insert("tpm".into(), json!(0));
    m.insert("disco_bus".into(), json!("virtio"));
    m.insert("tarjeta_red".into(), json!("virtio"));
    m.insert("video".into(), json!("virtio"));
    m.insert("arranque".into(), json!("disco"));
    m
}

fn es_falso_tpm(v: &Value) -> bool {
    match v {
        Value::Null | Value::Bool(false) => true,
        Value::Number(n) => n.as_i64() == Some(0) || n.as_f64() == Some(0.0),
        Value::String(s) => s.is_empty() || s == "0",
        _ => false,
    }
}

/// Los que arrancan sin nada más que su disco: sin Windows ni UEFI, que necesitan más memoria
/// y otros archivos. Tampoco admite cadenas de bases de más de un nivel.
pub(crate) fn probables(filas: &[Value], discos: &BTreeMap<String, Disco>) -> Vec<Candidato> {
    let mut res = Vec::new();
    for x in filas {
        let Some(volumen) = x.get("volumen").and_then(Value::as_str) else {
            continue;
        };
        let Some(q) = discos.get(volumen) else {
            continue;
        };
        let mut equipo = equipo_de_serie();
        if let Some(obj) = x.as_object() {
            for &k in HEREDA {
                if let Some(v) = obj.get(k) {
                    equipo.insert(k.to_owned(), v.clone());
                }
            }
        }
        let firmware_bios = matches!(equipo.get("firmware").and_then(Value::as_str), Some("bios"));
        let tpm_ok = equipo.get("tpm").is_none_or(es_falso_tpm);
        let so_linux = matches!(equipo.get("so").and_then(Value::as_str), Some("" | "linux"));

        let base_nombre = q.base.as_deref().filter(|s| !s.is_empty());
        let (base_ok, base_disco) = match base_nombre {
            None => (true, None),
            Some(nombre) => match discos.get(nombre) {
                Some(b) if b.base.as_deref().is_none_or(str::is_empty) => (true, Some(b.clone())),
                _ => (false, None),
            },
        };

        if firmware_bios && tpm_ok && so_linux && base_ok {
            let largo = q.archivo.largo + base_disco.as_ref().map_or(0, |b| b.archivo.largo);
            let id = x
                .get("id")
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_owned();
            res.push(Candidato {
                id,
                disco: q.clone(),
                base: base_disco,
                equipo: Value::Object(equipo),
                largo,
            });
        }
    }
    res
}

/// Ordena candidatos: primero lo que nunca se ha probado, luego lo que hace más que no se prueba,
/// y a igualdad lo que menos ocupa.
pub(crate) fn ordenar_candidatos(
    mut candidatos: Vec<Candidato>,
    probadas: &[String],
) -> Vec<Candidato> {
    let mut hechas: HashMap<&str, i64> = HashMap::with_capacity(probadas.len());
    for (n, id) in probadas.iter().enumerate() {
        hechas.insert(id.as_str(), n as i64);
    }
    candidatos.sort_by_key(|x| {
        (
            -hechas.get(x.id.as_str()).copied().unwrap_or(1_000_000),
            x.largo,
        )
    });
    candidatos
}

/// Error al elegir la última copia para probar.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum FalloCopia {
    /// Aún no hay copia o no se puede leer la carpeta ahora mismo.
    Problema(String),
    /// La copia existe pero está dañada (manifiesto, compresión o base SQLite).
    Danada(String),
}

struct QuitarFoto(PathBuf);
impl Drop for QuitarFoto {
    fn drop(&mut self) {
        let _ = std::fs::remove_file(&self.0);
    }
}

fn valor_sql(v: ValueRef<'_>) -> Value {
    match v {
        ValueRef::Null => Value::Null,
        ValueRef::Integer(i) => json!(i),
        ValueRef::Real(f) => json!(f),
        ValueRef::Text(t) => Value::String(String::from_utf8_lossy(t).into_owned()),
        ValueRef::Blob(_) => Value::Null,
    }
}

fn leer_filas(bd: &Connection, sql: &str) -> rusqlite::Result<Vec<Value>> {
    let mut st = bd.prepare(sql)?;
    let nombres: Vec<String> = st.column_names().into_iter().map(str::to_owned).collect();
    let filas = st.query_map([], |fila| {
        let mut obj = Map::with_capacity(nombres.len());
        for (i, nombre) in nombres.iter().enumerate() {
            obj.insert(nombre.clone(), valor_sql(fila.get_ref(i)?));
        }
        Ok(Value::Object(obj))
    })?;
    filas.collect()
}

/// La última copia y qué se puede probar de ella: primero lo que hace más que no se prueba,
/// y de eso lo que menos ocupa.
pub(crate) fn elegir_de_copia(
    carpeta_copias: &Path,
    datos: &Path,
    probadas: &[String],
) -> Result<(PathBuf, Vec<Candidato>), FalloCopia> {
    let lista = todas(carpeta_copias)
        .map_err(|_| FalloCopia::Problema("No se ha podido leer la última copia de seguridad.".into()))?;
    let Some(de) = lista.into_iter().next() else {
        return Err(FalloCopia::Problema(
            "Todavía no hay ninguna copia de seguridad.".into(),
        ));
    };
    let danada = || {
        FalloCopia::Danada(
            "La última copia está dañada: no se pueden leer sus cuentas. Haz otra.".into(),
        )
    };
    let m = Manifiesto::leer(&de).map_err(|_| danada())?;
    let foto = datos.join(format!(
        ".prueba-{}.db",
        uuid::Builder::from_random_bytes(rand::random())
            .into_uuid()
            .simple()
    ));
    let _quitar = QuitarFoto(foto.clone());

    let corte = AtomicBool::new(false);
    let sigue = |_: u64| {};
    let marcha = Marcha {
        corte: &corte,
        sigue: &sigue,
    };
    let mut lector = Lee::nuevo(&de, &m.base, &marcha).map_err(|_| {
        FalloCopia::Problema("No se ha podido leer la última copia de seguridad.".into())
    })?;
    let mut salida = File::create(&foto).map_err(|_| {
        FalloCopia::Problema("No se ha podido leer la última copia de seguridad.".into())
    })?;
    io::copy(&mut lector, &mut salida).map_err(|_| danada())?;
    salida.flush().map_err(|_| {
        FalloCopia::Problema("No se ha podido leer la última copia de seguridad.".into())
    })?;
    drop(salida);

    let db = Connection::open(&foto).map_err(|_| danada())?;
    let filas = leer_filas(&db, "SELECT * FROM escritorios").map_err(|_| danada())?;
    let plantillas_crudas = leer_filas(&db, "SELECT * FROM plantillas").map_err(|_| danada())?;
    let mut bases = Vec::with_capacity(plantillas_crudas.len());
    for p in plantillas_crudas {
        let mut obj = p
            .get("equipo")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .map(|s| serde_json::from_str::<Map<String, Value>>(s).map_err(|_| danada()))
            .transpose()?
            .unwrap_or_default();
        if let Some(id) = p.get("id") {
            obj.insert("id".into(), id.clone());
        }
        if let Some(vol) = p.get("volumen") {
            obj.insert("volumen".into(), vol.clone());
        }
        bases.push(Value::Object(obj));
    }

    let discos: BTreeMap<String, Disco> = m
        .discos
        .into_iter()
        .map(|d| (d.volumen.clone(), d))
        .collect();
    let res = probables(&filas, &discos);
    let elegibles = if res.is_empty() {
        probables(&bases, &discos)
    } else {
        res
    };
    Ok((de, ordenar_candidatos(elegibles, probadas)))
}

/// Operaciones sobre el motor de máquinas necesarias para la autocomprobación.
pub(crate) trait MotorPrueba {
    fn disco_desde(&mut self, base: &str, volumen: &str) -> Result<(), String>;
    fn subir_desde_archivo(
        &mut self,
        volumen: &str,
        origen: &Path,
        capacidad: i64,
        es_base: bool,
    ) -> Result<(), String>;
    fn ruta_disco(&self, volumen: &str) -> PathBuf;
    fn espacio_libre(&self) -> Result<i64, String>;
    fn encender(&mut self, equipo: &Value) -> Result<(), String>;
    fn listo(&self, uuid: &str) -> bool;
    fn da_imagen(&self, uuid: &str) -> bool;
    fn forzar(&mut self, uuid: &str) -> Result<(), String>;
    fn borrar_disco(&mut self, volumen: &str) -> Result<(), String>;
    fn existe_disco(&self, volumen: &str) -> bool;
}

/// Resultado de ejecutar un intento de escritorio de prueba.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum ResultadoPrueba {
    Bien,
    Cede,
    Fallo(&'static str),
}

fn guardar_ajuste(bd: &Connection, clave: &str, valor: &Value) -> rusqlite::Result<()> {
    bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES(?,?)
         ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        params![clave, valor.to_string()],
    )?;
    Ok(())
}

/// Para la máquina de prueba y borra sus volúmenes. Devuelve `true` si no queda ninguno.
pub(crate) fn quitar(
    bd: &Connection,
    motor: &mut dyn MotorPrueba,
    identidad: &str,
    volumenes: &[String],
) -> bool {
    let bien = (|| -> Result<bool, String> {
        if !identidad.is_empty() {
            motor.forzar(identidad)?;
        }
        for v in volumenes {
            // El disco antes que su base.
            motor.borrar_disco(v)?;
        }
        Ok(!volumenes.iter().any(|v| motor.existe_disco(v)))
    })()
    .unwrap_or(false);
    if bien {
        for v in volumenes {
            let _ = bd.execute("DELETE FROM sobrantes WHERE volumen=?", [v]);
        }
        let _ = bd.execute("DELETE FROM ajustes WHERE clave='comprobacion_marcha'", []);
    }
    bien
}

/// Al arrancar: retira archivos temporales `.prueba-*.db` y cualquier máquina que dejara a medias
/// una caída del portal.
pub(crate) fn limpiar_marcha(
    bd: &Connection,
    motor: &mut dyn MotorPrueba,
    datos: &Path,
) -> Result<(), String> {
    if let Ok(entradas) = std::fs::read_dir(datos) {
        for e in entradas.flatten() {
            if let Some(n) = e.file_name().to_str()
                && n.starts_with(".prueba-")
                && n.ends_with(".db")
            {
                let _ = std::fs::remove_file(e.path());
            }
        }
    }
    let crudo: Option<String> = bd
        .query_row(
            "SELECT valor FROM ajustes WHERE clave='comprobacion_marcha'",
            [],
            |r| r.get(0),
        )
        .ok();
    let Some(crudo) = crudo else {
        return Ok(());
    };
    let Ok(v) = serde_json::from_str::<Value>(&crudo) else {
        return Ok(());
    };
    if !v.is_object() {
        return Ok(());
    }
    let uuid = v.get("uuid").and_then(Value::as_str).unwrap_or_default();
    let volumenes: Vec<String> = v
        .get("volumenes")
        .and_then(Value::as_array)
        .map(|l| {
            l.iter()
                .filter_map(|x| x.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default();
    quitar(bd, motor, uuid, &volumenes);
    Ok(())
}

fn esperar_hasta(
    plazo: Duration,
    paso: Duration,
    ceder: &AtomicBool,
    mut condicion: impl FnMut() -> bool,
) -> Result<(), bool> {
    let fin = Instant::now() + plazo;
    loop {
        if ceder.load(Ordering::SeqCst) {
            return Err(true);
        }
        if condicion() {
            return Ok(());
        }
        if Instant::now() > fin {
            return Err(false);
        }
        if !paso.is_zero() {
            std::thread::sleep(paso);
        }
    }
}

/// Crea, enciende, comprueba respuesta e imagen y borra un escritorio de prueba.
/// `poner` deja listos los discos. Devuelve el paso que falló, `Cede` o `Bien`.
#[allow(clippy::too_many_arguments)]
pub(crate) fn probar_escritorio(
    bd: &Connection,
    motor: &mut dyn MotorPrueba,
    prefijo: &str,
    paso_inicial: &'static str,
    con_base: bool,
    extra: &Value,
    ceder: &AtomicBool,
    plazo_listo: Duration,
    plazo_imagen: Duration,
    paso: Duration,
    poner: impl FnOnce(&mut dyn MotorPrueba, &Value, &str) -> Result<(), String>,
) -> ResultadoPrueba {
    let id = format!("prueba-{:08x}", rand::random::<u32>());
    let uuid = uuid::Builder::from_random_bytes(rand::random())
        .into_uuid()
        .to_string();
    let volumen = format!("{prefijo}-{id}-g1.qcow2");
    let base = format!("{prefijo}-{id}-g0.qcow2");
    let volumenes = if con_base {
        vec![volumen.clone(), base.clone()]
    } else {
        vec![volumen.clone()]
    };

    let mut equipo = equipo_de_serie();
    equipo.insert("red".into(), json!("internet"));
    equipo.insert("plantilla".into(), json!(""));
    if let Some(obj) = extra.as_object() {
        for (k, v) in obj {
            equipo.insert(k.clone(), v.clone());
        }
    }
    equipo.insert("id".into(), json!(id));
    equipo.insert("uuid".into(), json!(uuid));
    equipo.insert("nombre".into(), json!("Comprobación"));
    equipo.insert("ram".into(), json!(RAM));
    equipo.insert("cpu".into(), json!(1));
    equipo.insert("generacion".into(), json!(1));
    equipo.insert("volumen".into(), json!(volumen));
    equipo.insert("dueno".into(), json!(0));
    equipo.insert("estado".into(), json!("arrancando"));
    let equipo = Value::Object(equipo);

    // Apuntado antes de crearlo: si el portal se cae, al volver se para la máquina y se borran los discos.
    let _ = guardar_ajuste(
        bd,
        "comprobacion_marcha",
        &json!({"uuid": uuid, "volumenes": volumenes}),
    );
    for v in &volumenes {
        let _ = bd.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [v]);
    }

    let mut fallo: Option<&'static str> = None;
    let mut cedido = false;

    if poner(motor, &equipo, &base).is_err() {
        fallo = Some(paso_inicial);
    } else if ceder.load(Ordering::SeqCst) {
        cedido = true;
    } else if motor.encender(&equipo).is_err() {
        fallo = Some("encender");
    } else {
        match esperar_hasta(plazo_listo, paso, ceder, || motor.listo(&uuid)) {
            Ok(()) => match esperar_hasta(plazo_imagen, paso, ceder, || motor.da_imagen(&uuid)) {
                Ok(()) => {}
                Err(true) => cedido = true,
                Err(false) => fallo = Some("imagen"),
            },
            Err(true) => cedido = true,
            Err(false) => fallo = Some("listo"),
        }
    }

    let quitado = quitar(bd, motor, &uuid, &volumenes);
    if cedido {
        ResultadoPrueba::Cede
    } else if let Some(p) = fallo {
        ResultadoPrueba::Fallo(p)
    } else if !quitado {
        ResultadoPrueba::Fallo("borrar")
    } else {
        ResultadoPrueba::Bien
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::solo::copias::formato::Archivo;
    use image::{ImageFormat, Rgb, RgbImage};
    use std::{
        collections::HashSet,
        io::Cursor,
        sync::atomic::AtomicUsize,
    };

    fn jpg_de_imagen(img: &RgbImage) -> Vec<u8> {
        let mut buf = Vec::new();
        img.write_to(&mut Cursor::new(&mut buf), ImageFormat::Jpeg)
            .expect("codificar JPEG");
        buf
    }

    fn disco_falso(volumen: &str, base: Option<&str>, largo: u64) -> Disco {
        Disco {
            volumen: volumen.into(),
            nombre: volumen.into(),
            como: "qcow2".into(),
            capacidad: 10 << 30,
            base: base.map(str::to_owned),
            sello: None,
            congelado: None,
            archivo: Archivo {
                archivo: format!("{volumen}.zst"),
                bytes: largo / 2,
                sha256: "0".repeat(64),
                largo,
                sha256_dentro: "1".repeat(64),
            },
        }
    }

    fn bd_prueba() -> Connection {
        let bd = Connection::open_in_memory().expect("abrir sqlite");
        bd.execute_batch(
            "CREATE TABLE ajustes(clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
             CREATE TABLE sobrantes(volumen TEXT PRIMARY KEY);
             CREATE TABLE comprobaciones(
                 cuando REAL PRIMARY KEY,
                 resultado TEXT NOT NULL CHECK(resultado IN('bien','mal','luego')),
                 texto TEXT NOT NULL,
                 segundos REAL NOT NULL,
                 quien TEXT NOT NULL,
                 que TEXT NOT NULL DEFAULT 'escritorio'
             );",
        )
        .expect("esquema");
        bd
    }

    struct MotorFalso {
        discos: HashSet<String>,
        encendidos: HashSet<String>,
        listo_ok: bool,
        imagen_ok: bool,
        fallo_borrar: bool,
        ceder_en_listo: Option<(usize, &'static AtomicBool)>,
        llamadas_listo: AtomicUsize,
    }

    impl MotorFalso {
        fn nuevo() -> Self {
            Self {
                discos: HashSet::new(),
                encendidos: HashSet::new(),
                listo_ok: true,
                imagen_ok: true,
                fallo_borrar: false,
                ceder_en_listo: None,
                llamadas_listo: AtomicUsize::new(0),
            }
        }
    }

    impl MotorPrueba for MotorFalso {
        fn disco_desde(&mut self, _base: &str, volumen: &str) -> Result<(), String> {
            self.discos.insert(volumen.to_owned());
            Ok(())
        }
        fn subir_desde_archivo(
            &mut self,
            volumen: &str,
            _origen: &Path,
            _capacidad: i64,
            _es_base: bool,
        ) -> Result<(), String> {
            self.discos.insert(volumen.to_owned());
            Ok(())
        }
        fn ruta_disco(&self, volumen: &str) -> PathBuf {
            PathBuf::from(format!("/discos/{volumen}"))
        }
        fn espacio_libre(&self) -> Result<i64, String> {
            Ok(50 * (1 << 30))
        }
        fn encender(&mut self, equipo: &Value) -> Result<(), String> {
            let uuid = equipo["uuid"].as_str().unwrap_or_default().to_owned();
            self.encendidos.insert(uuid);
            Ok(())
        }
        fn listo(&self, _uuid: &str) -> bool {
            let n = self.llamadas_listo.fetch_add(1, Ordering::SeqCst);
            if let Some((cuando, bandera)) = self.ceder_en_listo
                && n >= cuando
            {
                bandera.store(true, Ordering::SeqCst);
            }
            self.listo_ok
        }
        fn da_imagen(&self, _uuid: &str) -> bool {
            self.imagen_ok
        }
        fn forzar(&mut self, uuid: &str) -> Result<(), String> {
            self.encendidos.remove(uuid);
            Ok(())
        }
        fn borrar_disco(&mut self, volumen: &str) -> Result<(), String> {
            if self.fallo_borrar {
                return Err("no se pudo borrar".into());
            }
            self.discos.remove(volumen);
            Ok(())
        }
        fn existe_disco(&self, volumen: &str) -> bool {
            self.discos.contains(volumen)
        }
    }

    #[test]
    fn saludo_bytes_comprueba_cabecera_rfb() {
        assert!(saludo_bytes(b"RFB 003.008\n"));
        assert!(saludo_bytes(b"RFB "));
        assert!(!saludo_bytes(b"RFB"));
        assert!(!saludo_bytes(b""));
        assert!(!saludo_bytes(b"HTTP/1.1 200 OK"));
    }

    #[test]
    fn hay_imagen_detecta_uniforme_contraste_y_basura() {
        let plana = RgbImage::from_pixel(16, 16, Rgb([100, 100, 100]));
        assert!(!hay_imagen(&jpg_de_imagen(&plana)));

        let mut contraste = RgbImage::from_pixel(16, 16, Rgb([100, 100, 100]));
        for x in 8..16 {
            for y in 0..16 {
                contraste.put_pixel(x, y, Rgb([100, 100, 180]));
            }
        }
        assert!(hay_imagen(&jpg_de_imagen(&contraste)));

        assert!(!hay_imagen(b""));
        assert!(!hay_imagen(b"esto no es un jpeg"));
    }

    #[test]
    fn pega_valida_memoria_disco_y_ocupados() {
        let ok_disco = 10 * (1 << 30);
        let poco_disco = 7 * (1 << 30);
        assert_eq!(
            pega(14000, 16384, 4096, ok_disco, false),
            Some("No había memoria de sobra.")
        );
        assert_eq!(
            pega(0, 16384, 2000, ok_disco, false),
            Some("No había memoria de sobra.")
        );
        assert_eq!(
            pega(1024, 16384, 4096, poco_disco, false),
            Some("Queda muy poco disco.")
        );
        assert_eq!(
            pega(1024, 16384, 4096, ok_disco, true),
            Some("Se estaban preparando otros escritorios.")
        );
        assert_eq!(pega(1024, 16384, 4096, ok_disco, false), None);
    }

    #[test]
    fn toca_copia_respeta_apagado_frecuencia_y_fallos() {
        let ahora = 10_000_000.0;
        let dia = 86400.0;
        assert!(!toca_copia(false, true, true, None, ahora));
        assert!(!toca_copia(true, false, true, None, ahora));
        assert!(!toca_copia(true, true, false, None, ahora));
        assert!(toca_copia(true, true, true, None, ahora));
        assert!(!toca_copia(true, true, true, Some((ahora - dia, "bien")), ahora));
        assert!(toca_copia(
            true,
            true,
            true,
            Some((ahora - 7.0 * dia, "bien")),
            ahora
        ));
        assert!(toca_copia(true, true, true, Some((ahora - dia, "mal")), ahora));
    }

    #[test]
    fn probables_filtra_y_ordenar_prioriza() {
        let mut discos = BTreeMap::new();
        discos.insert("base-linux.qcow2".into(), disco_falso("base-linux.qcow2", None, 100));
        discos.insert(
            "esc-linux.qcow2".into(),
            disco_falso("esc-linux.qcow2", Some("base-linux.qcow2"), 50),
        );
        discos.insert("esc-suelto.qcow2".into(), disco_falso("esc-suelto.qcow2", None, 80));
        discos.insert("esc-nuevo.qcow2".into(), disco_falso("esc-nuevo.qcow2", None, 120));
        discos.insert("esc-win.qcow2".into(), disco_falso("esc-win.qcow2", None, 60));
        discos.insert("esc-uefi.qcow2".into(), disco_falso("esc-uefi.qcow2", None, 60));
        discos.insert("esc-tpm.qcow2".into(), disco_falso("esc-tpm.qcow2", None, 60));
        discos.insert(
            "esc-nieto.qcow2".into(),
            disco_falso("esc-nieto.qcow2", Some("esc-linux.qcow2"), 20),
        );

        let filas = vec![
            json!({"id": "linux", "volumen": "esc-linux.qcow2", "so": "linux", "firmware": "bios", "tpm": 0}),
            json!({"id": "suelto", "volumen": "esc-suelto.qcow2", "so": "", "firmware": "bios", "tpm": false}),
            json!({"id": "nuevo", "volumen": "esc-nuevo.qcow2", "so": "linux", "firmware": "bios", "tpm": 0}),
            json!({"id": "win", "volumen": "esc-win.qcow2", "so": "win11", "firmware": "bios", "tpm": 0}),
            json!({"id": "uefi", "volumen": "esc-uefi.qcow2", "so": "linux", "firmware": "uefi", "tpm": 0}),
            json!({"id": "fw-vacio", "volumen": "esc-suelto.qcow2", "so": "linux", "firmware": "", "tpm": 0}),
            json!({"id": "fw-null", "volumen": "esc-suelto.qcow2", "so": "linux", "firmware": null, "tpm": 0}),
            json!({"id": "so-null", "volumen": "esc-suelto.qcow2", "so": null, "firmware": "bios", "tpm": 0}),
            json!({"id": "tpm", "volumen": "esc-tpm.qcow2", "so": "linux", "firmware": "bios", "tpm": 1}),
            json!({"id": "nieto", "volumen": "esc-nieto.qcow2", "so": "linux", "firmware": "bios", "tpm": 0}),
        ];

        let res = probables(&filas, &discos);
        let ids: Vec<&str> = res.iter().map(|c| c.id.as_str()).collect();
        assert_eq!(ids, vec!["linux", "suelto", "nuevo"]);
        assert_eq!(res[0].largo, 150);

        // `linux` probado más recientemente (índice 0), `suelto` antes (índice 1), `nuevo` nunca.
        let ordenados = ordenar_candidatos(res, &["linux".into(), "suelto".into()]);
        let ids_ord: Vec<&str> = ordenados.iter().map(|c| c.id.as_str()).collect();
        assert_eq!(ids_ord, vec!["nuevo", "suelto", "linux"]);
    }

    #[test]
    fn probar_escritorio_cubre_exito_fallo_cede_borrar_y_limpiar() {
        let bd = bd_prueba();
        let ceder = AtomicBool::new(false);
        let mut motor = MotorFalso::nuevo();
        let r = probar_escritorio(
            &bd,
            &mut motor,
            "vdi",
            "disco",
            false,
            &json!({}),
            &ceder,
            Duration::from_millis(20),
            Duration::from_millis(20),
            Duration::ZERO,
            |m, e, _| m.disco_desde("base", e["volumen"].as_str().unwrap_or_default()),
        );
        assert_eq!(r, ResultadoPrueba::Bien);
        assert!(motor.discos.is_empty());
        assert!(motor.encendidos.is_empty());

        // Fallo en listo
        motor.listo_ok = false;
        let r = probar_escritorio(
            &bd,
            &mut motor,
            "vdi",
            "disco",
            false,
            &json!({}),
            &ceder,
            Duration::from_millis(5),
            Duration::from_millis(5),
            Duration::ZERO,
            |m, e, _| m.disco_desde("base", e["volumen"].as_str().unwrap_or_default()),
        );
        assert_eq!(r, ResultadoPrueba::Fallo("listo"));
        assert!(motor.discos.is_empty());

        // Ceder en medio
        static CEDER_BANDERA: AtomicBool = AtomicBool::new(false);
        CEDER_BANDERA.store(false, Ordering::SeqCst);
        motor.listo_ok = false;
        motor.ceder_en_listo = Some((0, &CEDER_BANDERA));
        let r = probar_escritorio(
            &bd,
            &mut motor,
            "vdi",
            "disco",
            false,
            &json!({}),
            &CEDER_BANDERA,
            Duration::from_millis(50),
            Duration::from_millis(5),
            Duration::ZERO,
            |m, e, _| m.disco_desde("base", e["volumen"].as_str().unwrap_or_default()),
        );
        assert_eq!(r, ResultadoPrueba::Cede);
        assert!(motor.discos.is_empty());

        // Fallo al borrar
        motor.ceder_en_listo = None;
        motor.listo_ok = true;
        motor.fallo_borrar = true;
        let r = probar_escritorio(
            &bd,
            &mut motor,
            "vdi",
            "disco",
            false,
            &json!({}),
            &ceder,
            Duration::from_millis(5),
            Duration::from_millis(5),
            Duration::ZERO,
            |m, e, _| m.disco_desde("base", e["volumen"].as_str().unwrap_or_default()),
        );
        assert_eq!(r, ResultadoPrueba::Fallo("borrar"));
        assert!(!motor.discos.is_empty());

        // limpiar_marcha retira restos en disco, sobrantes, ajuste y archivos .prueba-*.db
        let dir = tempfile::tempdir().expect("tempdir");
        let foto = dir.path().join(".prueba-vieja.db");
        std::fs::write(&foto, b"resto").expect("escribir");
        motor.fallo_borrar = false;
        limpiar_marcha(&bd, &mut motor, dir.path()).expect("limpiar");
        assert!(!foto.exists());
        assert!(motor.discos.is_empty());
        let quedan_sobrantes: i64 = bd
            .query_row("SELECT COUNT(*) FROM sobrantes", [], |r| r.get(0))
            .expect("contar sobrantes");
        assert_eq!(quedan_sobrantes, 0);
        let queda_ajuste: i64 = bd
            .query_row(
                "SELECT COUNT(*) FROM ajustes WHERE clave='comprobacion_marcha'",
                [],
                |r| r.get(0),
            )
            .expect("contar ajuste");
        assert_eq!(queda_ajuste, 0);
    }
}
