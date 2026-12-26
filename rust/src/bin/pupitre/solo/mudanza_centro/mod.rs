//! Traer un centro entero desde otro portal de escritorios: ensayo, mudanza en segundo plano,
//! pausa, informe y deshacer. Solo administración.
mod formato;
mod pasos;
mod sacar;
use super::*;
use pasos::{Marcha, Paso, Pedido, Plan, Salida};
use recursos::{Res, conflicto, mal, resolver};
use rusqlite::OptionalExtension;
pub(crate) use sacar::orden;
use sesion::consultas::{adjunto_csv, filas};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::io::{self, Read};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU8, Ordering};
use std::sync::{LazyLock, MutexGuard};
use std::time::Instant;

const SEGUIR: u8 = 0;
const PAUSAR: u8 = 1;
const CANCELAR: u8 = 2;
/// Cuántas líneas se enseñan en la web. El informe descargable las lleva todas.
const VISIBLES: usize = 3000;

/// La mudanza que está en marcha.
#[derive(Default)]
struct Vivo {
    orden: AtomicU8,
    pct: AtomicU8,
}
static VIVOS: LazyLock<Mutex<HashMap<PathBuf, Arc<Vivo>>>> = LazyLock::new(Default::default);
fn vivos() -> MutexGuard<'static, HashMap<PathBuf, Arc<Vivo>>> {
    VIVOS
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let admin =
        |f: fn(&mut Contexto<'_>) -> Result<Cambio, Error>| Some(Ruta::nueva(Rol::Admin, f));
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["mudanza-centro"]) => admin(|c| resolver(ver(c))),
        (&Method::GET | &Method::HEAD, ["mudanza-centro", "informe"]) => {
            admin(|c| resolver(informe(c)))
        }
        (&Method::POST, ["mudanza-centro", "ensayo"]) => admin(|c| resolver(ensayo(c))),
        (&Method::POST, ["mudanza-centro", "parar"]) => admin(|c| resolver(parar(c))),
        (&Method::POST, ["mudanza-centro", "deshacer"]) => admin(|c| resolver(deshacer(c))),
        // Arrancan un trabajo en segundo plano: los atiende «arrancar».
        (&Method::POST, ["mudanza-centro", "traer" | "seguir"]) => {
            admin(|_| Err("No se puede empezar así.".into()))
        }
        _ => None,
    }
}

struct Obrando {
    estado: String,
    pedido: String,
    huella: String,
    hecho: i64,
    total: i64,
    actual: String,
    aviso: String,
}

fn obra(bd: &Connection) -> Result<Option<Obrando>, Error> {
    Ok(bd
        .query_row(
            "SELECT estado,pedido,huella,hecho,total,actual,aviso FROM mudanza_obra WHERE id=1",
            [],
            |r| {
                Ok(Obrando {
                    estado: r.get(0)?,
                    pedido: r.get(1)?,
                    huella: r.get(2)?,
                    hecho: r.get(3)?,
                    total: r.get(4)?,
                    actual: r.get(5)?,
                    aviso: r.get(6)?,
                })
            },
        )
        .optional()?)
}

/// La carpeta de datos, que es donde cuelgan las portadas.
fn su_datos(c: &Contexto<'_>) -> PathBuf {
    c.equipos
        .portadas
        .parent()
        .map(PathBuf::from)
        .unwrap_or_default()
}
fn su_carpeta(c: &Contexto<'_>) -> PathBuf {
    formato::carpeta(&su_datos(c))
}

fn resumen_de(lineas: &[Value]) -> Value {
    let mut n = json!({"nuevo":0,"ya":0,"emparejado":0,"conflicto":0,"no":0,"revisar":0});
    for l in lineas {
        let que = l["que"].as_str().unwrap_or("no");
        n[que] = json!(n[que].as_i64().unwrap_or(0) + 1);
        if l["avisos"].as_array().is_some_and(|a| !a.is_empty()) {
            n["revisar"] = json!(n["revisar"].as_i64().unwrap_or(0) + 1);
        }
    }
    n
}

fn lineas(bd: &Connection) -> Result<Vec<Value>, Error> {
    let l = bd
        .prepare("SELECT datos FROM mudanza_linea ORDER BY n")?
        .query_map([], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    l.iter()
        .map(|x| serde_json::from_str(x).map_err(Error::from))
        .collect()
}

/// Lo que hay que mirar primero: lo que choca, lo que no viene y lo que hay que revisar.
fn primero_lo_raro(l: &mut [Value]) {
    l.sort_by_key(|x| match x["que"].as_str() {
        Some("conflicto") => 0,
        Some("no") => 1,
        _ if x["avisos"].as_array().is_some_and(|a| !a.is_empty()) => 2,
        _ => 3,
    });
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let carpeta = su_carpeta(c);
    let vivo = vivos().get(&su_datos(c)).cloned();
    let mut l = lineas(c.bd)?;
    let resumen = resumen_de(&l);
    primero_lo_raro(&mut l);
    l.truncate(VISIBLES);
    let obrando = obra(c.bd)?.map(|o| {
        let estado = match (&vivo, o.estado.as_str()) {
            (None, "trayendo") => "interrumpida",
            (_, x) => x,
        };
        json!({"estado":estado,"hecho":o.hecho,"total":o.total,"actual":o.actual,"aviso":o.aviso,
            "disco":vivo.as_ref().map_or(0, |v| v.pct.load(Ordering::SeqCst))})
    });
    let traido: i64 = c.bd.query_row(
        "SELECT COUNT(*) FROM mudanza_origen WHERE creado=1",
        [],
        |r| r.get(0),
    )?;
    let proveedores = filas(
        c.bd,
        "SELECT id,nombre FROM proveedores WHERE activo=1 ORDER BY nombre",
        [],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"carpeta":carpeta.to_string_lossy(),"archivo":carpeta.join(formato::MANIFIESTO).is_file(),
            "obra":obrando,"resumen":resumen,"lineas":l,"traido":traido,"proveedores":proveedores}),
        None,
    ))
}

fn pedido_de(d: &Value) -> Res<Pedido> {
    pasos::pedido(d).or_else(mal)
}

/// El proveedor elegido tiene que estar en marcha.
fn comprobar_proveedor(bd: &Connection, d: &Value) -> Res<()> {
    let id = d["proveedor"].as_str().unwrap_or_default();
    if !id.is_empty()
        && !bd
            .prepare("SELECT 1 FROM proveedores WHERE id=? AND activo=1")?
            .exists([id])?
    {
        return mal("Ese acceso del centro no está en marcha.");
    }
    Ok(())
}

fn huella_de(m: &formato::Manifiesto, p: &Pedido) -> String {
    formato::resumen(format!("{}{}", m.huella, p.texto()).as_bytes())
}

fn ensayo(c: &mut Contexto<'_>) -> Res<Cambio> {
    comprobar_proveedor(c.bd, c.datos)?;
    let p = pedido_de(c.datos)?;
    let carpeta = su_carpeta(c);
    let m = formato::leer(&carpeta).or_else(conflicto)?;
    let mut t = Marcha {
        m: &m,
        p: &p,
        carpeta: &carpeta,
        apartado: 0,
    };
    let mut res = vec![];
    c.bd.execute_batch("SAVEPOINT ensayo")?;
    for (n, paso) in pasos::pasos(&m, &p).into_iter().enumerate() {
        match pasos::tratar(c, &mut t, paso)? {
            Salida::Nada => {}
            Salida::Linea(l) => res.push(l.json()),
            Salida::Disco(plan) => {
                let volumen = format!("ensayo-{n}");
                pasos::apuntar_plantilla(c.bd, c.persona, &m.origen, &plan, &volumen, c.ahora)?;
                res.push(plan.linea.json());
            }
        }
    }
    c.bd.execute_batch("ROLLBACK TO ensayo; RELEASE ensayo")?;
    let resumen = resumen_de(&res);
    let total = res.len();
    primero_lo_raro(&mut res);
    res.truncate(VISIBLES);
    let libre = espacio::libre_para_plantillas(c.motor)?;
    let elegibles = |tipo: &str| {
        m.cosas
            .iter()
            .filter(|x| x.tipo == tipo && !x.de.is_empty() && !x.repetida && x.x["rol"] != "alumno")
            .map(|x| {
                let n = x.x["nombre"].as_str().unwrap_or_default();
                json!({"de":x.de,"nombre":n.chars().take(80).collect::<String>()})
            })
            .collect::<Vec<_>>()
    };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"huella":huella_de(&m, &p),"origen":m.origen,"resumen":resumen,"lineas":res,"total":total,
            "bytes":t.apartado,"libre":libre,"grupos":elegibles("grupo"),"docentes":elegibles("persona")}),
        Some("Ensaya una mudanza desde otro portal".into()),
    ))
}

/// Deja apuntada la mudanza que va a empezar o a seguir.
fn preparar(c: &mut Contexto<'_>) -> Res<Cambio> {
    if vivos().contains_key(&su_datos(c)) {
        return conflicto("Ya hay una mudanza en marcha.".into());
    }
    let seguir = c.camino[1] == "seguir";
    let antes = obra(c.bd)?;
    let carpeta = su_carpeta(c);
    let m = formato::leer(&carpeta).or_else(conflicto)?;
    if seguir {
        let Some(o) = antes.filter(|o| o.estado != "acabada" && o.estado != "deshecha") else {
            return conflicto("No hay ninguna mudanza a medias.".into());
        };
        if o.huella != m.huella {
            return conflicto("La carpeta ha cambiado. Ensaya otra vez y empieza de nuevo.".into());
        }
        c.bd.execute(
            "UPDATE mudanza_obra SET estado='trayendo',aviso='',quien=? WHERE id=1",
            [c.persona.id],
        )?;
    } else {
        comprobar_proveedor(c.bd, c.datos)?;
        let p = pedido_de(c.datos)?;
        if c.datos["huella"] != huella_de(&m, &p) {
            return conflicto(
                "Antes hay que ensayar: la carpeta o lo elegido han cambiado.".into(),
            );
        }
        let total = pasos::pasos(&m, &p).len() as i64;
        c.bd.execute("DELETE FROM mudanza_linea", [])?;
        c.bd.execute(
            "INSERT OR REPLACE INTO mudanza_obra(id,estado,pedido,huella,hecho,total,actual,aviso,quien) VALUES(1,'trayendo',?,?,0,?,'','',?)",
            params![c.datos.to_string(), m.huella, total, c.persona.id],
        )?;
    }
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(format!(
            "{} a traer un centro desde «{}»",
            if seguir { "Vuelve" } else { "Empieza" },
            m.origen
        )),
    ))
}

pub(crate) async fn arrancar(p: Arc<PortalSolo>, q: Quien, datos: Option<Value>) -> Respuesta {
    let hecho = tokio::task::spawn_blocking(move || {
        let mut quien = None;
        let res = p
            .estado()?
            .operar(&p, &q, (Rol::Admin, false), datos, &[], |c| {
                quien = Some(c.persona.id);
                resolver(preparar(c))
            });
        if let Some(quien) = quien
            && res.as_ref().is_ok_and(|r| r.status().is_success())
        {
            let vivo = Arc::<Vivo>::default();
            if vivos().insert(p.datos.clone(), vivo.clone()).is_none() {
                let huella = q.huella.clone();
                std::thread::spawn(move || trabajar(p, &huella, quien, &vivo));
            }
        }
        res
    })
    .await;
    match hecho {
        Ok(Ok(r)) => r,
        _ => averia(),
    }
}

fn parar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let orden = match c.datos["accion"].as_str() {
        Some("pausar") => PAUSAR,
        Some("cancelar") => CANCELAR,
        _ => return mal("Elige si pausar o cancelar."),
    };
    let estado = if orden == PAUSAR {
        "pausada"
    } else {
        "cancelada"
    };
    if let Some(v) = vivos().get(&su_datos(c)) {
        v.orden.store(orden, Ordering::SeqCst);
    } else if orden == CANCELAR {
        c.bd.execute(
            "UPDATE mudanza_obra SET estado=? WHERE id=1 AND estado IN('pausada','trayendo','fallo')",
            [estado],
        )?;
    } else {
        return conflicto("No hay ninguna mudanza en marcha.".into());
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true}),
        Some(format!("Deja la mudanza {estado}")),
    ))
}

/// Una transacción como las de una petición de quien pidió la mudanza.
fn obrar<T>(
    p: &PortalSolo,
    huella: &str,
    quien: i64,
    f: impl FnOnce(&mut Contexto<'_>) -> Result<T, Error>,
) -> Result<T, Error> {
    let mut e = p.estado()?;
    let Estado {
        bd,
        motor,
        equipos,
        aula,
        ..
    } = &mut *e;
    // Aquí no se cambia nada del motor: los discos los pone «Obra».
    let (mut motor, mut aula) = (motor.clone(), aula.clone());
    let uri: hyper::Uri = "/api/mudanza-centro".parse()?;
    bd.a_la_vez(|bd| {
        let categoria = bd.query_row(
            "SELECT categoria FROM personas WHERE id=? AND activa=1 AND rol='admin'",
            [quien],
            |r| r.get(0),
        )?;
        let persona = Persona {
            id: quien,
            categoria,
            rol: Rol::Admin,
        };
        let datos = json!({});
        let mut c = Contexto {
            bd,
            persona: &persona,
            datos: &datos,
            uri: &uri,
            camino: &["mudanza-centro"],
            ahora: segundos()?,
            huella,
            ip: std::net::Ipv4Addr::LOCALHOST.into(),
            seguro: false,
            ficha_https: None,
            fallo_correo: 0.,
            motor: &mut motor,
            equipos,
            aula: &mut aula,
            temporales: &[],
            moviendo: &[],
        };
        f(&mut c)
    })
}

fn anotar_linea(c: &Contexto<'_>, l: &pasos::Linea, hecho: usize) -> Result<(), Error> {
    c.bd.execute(
        "INSERT INTO mudanza_linea(datos) VALUES(?)",
        [l.json().to_string()],
    )?;
    if matches!(l.que, "nuevo" | "emparejado") {
        anotar(c, &format!("Mudanza: {} «{}», {}", l.tipo, l.nombre, l.que))?;
    }
    contar(c.bd, hecho, &l.nombre)
}
fn contar(bd: &Connection, hecho: usize, actual: &str) -> Result<(), Error> {
    bd.execute(
        "UPDATE mudanza_obra SET hecho=?,actual=? WHERE id=1",
        params![hecho as i64, actual],
    )?;
    Ok(())
}

/// Lee contando, sin pasar del tope, y se corta si se pausa o se cancela.
struct Lectura<'a> {
    f: std::fs::File,
    vivo: &'a Vivo,
    total: u64,
    leido: u64,
    tope: u64,
    desde: Instant,
    suma: Sha256,
    cabeza: Vec<u8>,
}
impl Read for Lectura<'_> {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        let parado = || self.vivo.orden.load(Ordering::SeqCst) != SEGUIR;
        if parado() {
            return Err(io::Error::other("Parada."));
        }
        // Nunca más de lo comprobado, aunque el archivo crezca mientras.
        let n = b
            .len()
            .min(1 << 20)
            .min(usize::try_from(self.total - self.leido).unwrap_or(0));
        let n = self.f.read(&mut b[..n])?;
        self.suma.update(&b[..n]);
        let falta = formato::CABEZA.saturating_sub(self.cabeza.len()).min(n);
        self.cabeza.extend_from_slice(&b[..falta]);
        self.leido += n as u64;
        self.vivo.pct.store(
            (self.leido.saturating_mul(100) / self.total.max(1)).min(99) as u8,
            Ordering::SeqCst,
        );
        if self.tope > 0 {
            let toca = self.leido as f64 / (self.tope as f64 * 1048576.);
            while toca > self.desde.elapsed().as_secs_f64() && !parado() {
                std::thread::sleep(Duration::from_millis(50));
            }
        }
        Ok(n)
    }
}

/// Copia el disco y apunta la plantilla. Si algo falla no queda ni lo uno ni lo otro.
fn copiar(
    p: &PortalSolo,
    vivo: &Vivo,
    tope: u64,
    (huella, quien): (&str, i64),
    origen: &str,
    plan: &Plan,
    hecho: usize,
) -> Result<(), String> {
    let carpeta = formato::carpeta(&p.datos);
    let _turno = p.turno_discos();
    let volumen = {
        let e = p.estado().map_err(|e| e.to_string())?;
        format!("{}-plantilla-{}.qcow2", e.motor.prefijo(), crear::clave())
    };
    let d = &plan.disco;
    let mut datos = Lectura {
        f: formato::abrir(&carpeta, &d.archivo)?,
        vivo,
        total: d.bytes,
        leido: 0,
        tope,
        desde: Instant::now(),
        suma: Sha256::new(),
        cabeza: vec![],
    };
    vivo.pct.store(0, Ordering::SeqCst);
    let fallo = "No se ha podido copiar su disco.";
    let capacidad = i64::try_from(d.virtual_).map_err(|_| fallo)?;
    let mut nueva = copias::Obra::nueva(p);
    nueva
        .meter(&volumen, capacidad, &mut datos, d.bytes)
        .map_err(|e| {
            eprintln!("Disco de una mudanza sin copiar: {e}");
            fallo
        })?;
    let suma = base16ct::lower::encode_string(&datos.suma.finalize());
    if datos.leido != d.bytes || suma != d.sha256 {
        return Err(
            "Su disco no coincide con el SHA-256: está estropeado o lo han cambiado.".into(),
        );
    }
    // Lo que se ha copiado, no lo que había al mirarlo.
    formato::qcow2(&datos.cabeza)?;
    let mensaje = format!("Mudanza: plantilla «{}», nuevo", plan.linea.nombre);
    nueva
        .terminar(|t, ahora| {
            let categoria = t.query_row(
                "SELECT categoria FROM personas WHERE id=? AND rol='admin'",
                [quien],
                |r| r.get(0),
            )?;
            let admin = Persona {
                id: quien,
                categoria,
                rol: Rol::Admin,
            };
            pasos::apuntar_plantilla(t, &admin, origen, plan, &volumen, ahora)?;
            // Ya es de alguien: fuera de la cola de borrado.
            t.execute("DELETE FROM sobrantes WHERE volumen=?", [&volumen])?;
            t.execute(
                "INSERT INTO mudanza_linea(datos) VALUES(?)",
                [plan.linea.json().to_string()],
            )?;
            apuntar(t, ahora, huella, quien, &mensaje)?;
            contar(t, hecho, &plan.linea.nombre)
        })
        .map_err(|_| "No se ha podido guardar la plantilla.".to_owned())
}

/// Desde donde se quedó hasta el final, o hasta que se pare.
fn avanzar(p: &PortalSolo, huella: &str, quien: i64, vivo: &Vivo) -> Result<(), Error> {
    let o = {
        let e = p.estado()?;
        obra(&e.bd.0)?.ok_or("Falta la mudanza.")?
    };
    let pedido: Value = serde_json::from_str(&o.pedido)?;
    let pedido = pasos::pedido(&pedido)?;
    let carpeta = formato::carpeta(&p.datos);
    let m = formato::leer(&carpeta)?;
    if m.huella != o.huella {
        return Err("La carpeta ha cambiado. Ensaya otra vez y empieza de nuevo.".into());
    }
    let lista: Vec<Paso> = pasos::pasos(&m, &pedido);
    let mut apartado = 0;
    for (n, paso) in lista.into_iter().enumerate().skip(o.hecho as usize) {
        if vivo.orden.load(Ordering::SeqCst) != SEGUIR {
            return Ok(());
        }
        let salida = obrar(p, huella, quien, |c| {
            let mut t = Marcha {
                m: &m,
                p: &pedido,
                carpeta: &carpeta,
                apartado,
            };
            let salida = pasos::tratar(c, &mut t, paso)?;
            apartado = 0;
            match &salida {
                Salida::Nada => contar(c.bd, n + 1, "")?,
                Salida::Linea(l) => anotar_linea(c, l, n + 1)?,
                Salida::Disco(plan) => contar(c.bd, n, &plan.linea.nombre)?,
            }
            Ok(salida)
        })?;
        let Salida::Disco(plan) = salida else {
            continue;
        };
        if let Err(motivo) = copiar(
            p,
            vivo,
            pedido.tope,
            (huella, quien),
            &m.origen,
            &plan,
            n + 1,
        ) {
            if vivo.orden.load(Ordering::SeqCst) != SEGUIR {
                return Ok(());
            }
            let mut l = plan.linea;
            (l.que, l.motivo) = ("no", motivo);
            obrar(p, huella, quien, |c| anotar_linea(c, &l, n + 1))?;
        }
    }
    Ok(())
}

fn trabajar(p: Arc<PortalSolo>, huella: &str, quien: i64, vivo: &Vivo) {
    let hecho = avanzar(&p, huella, quien, vivo);
    let (estado, aviso) = match (&hecho, vivo.orden.load(Ordering::SeqCst)) {
        (_, PAUSAR) => ("pausada", String::new()),
        (_, CANCELAR) => ("cancelada", String::new()),
        (Ok(()), _) => ("acabada", String::new()),
        (Err(e), _) => ("fallo", e.to_string()),
    };
    let apuntado = p.estado().and_then(|mut e| {
        e.bd.a_la_vez(|t| {
            t.execute(
                "UPDATE mudanza_obra SET estado=?,aviso=?,actual='' WHERE id=1",
                [estado, &aviso],
            )?;
            Ok(())
        })
    });
    if let Err(e) = apuntado {
        eprintln!("No se ha podido apuntar cómo ha acabado la mudanza: {e}");
    }
    vivos().remove(&p.datos);
}

fn informe(c: &mut Contexto<'_>) -> Res<Cambio> {
    let datos = lineas(c.bd)?
        .iter()
        .map(|l| {
            let mut motivo = vec![l["motivo"].as_str().unwrap_or_default()];
            motivo.extend(
                l["avisos"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .filter_map(Value::as_str),
            );
            motivo.retain(|x| !x.is_empty());
            let campo = |k: &str| l[k].as_str().map(str::to_owned);
            vec![
                campo("tipo"),
                campo("nombre"),
                campo("que"),
                Some(motivo.join(" ")),
            ]
        })
        .collect::<Vec<_>>();
    Ok(Cambio {
        respuesta: adjunto_csv(
            "mudanza",
            &["tipo", "nombre", "resultado", "motivo"],
            &datos,
        )?,
        registro: Some("Descarga el informe de una mudanza".into()),
    })
}

/// Lo que impide quitar algo traído, o nada si nadie lo ha usado.
fn en_uso(bd: &Connection, tipo: &str, id: &str) -> Result<Option<&'static str>, Error> {
    let usos: &[(&str, &str)] = match tipo {
        "despliegue" => &[(
            "SELECT 1 FROM escritorios WHERE despliegue=?",
            "ya se ha repartido",
        )],
        "red" => &[(
            "SELECT 1 FROM tarjetas WHERE CAST(red AS TEXT)=?",
            "hay escritorios conectados",
        )],
        "plantilla" => &[
            (
                "SELECT 1 FROM escritorios WHERE plantilla=?",
                "hay escritorios creados con ella",
            ),
            (
                "SELECT 1 FROM despliegue_piezas WHERE plantilla=?",
                "está en un despliegue",
            ),
            (
                "SELECT 1 FROM practicas WHERE plantilla=?",
                "está en una práctica",
            ),
            (
                "SELECT 1 FROM plantillas WHERE id=? AND version>1",
                "se ha modificado después",
            ),
        ],
        "persona" => &[
            (
                "SELECT 1 FROM accesos WHERE CAST(persona AS TEXT)=?",
                "ya ha entrado",
            ),
            (
                "SELECT 1 FROM sesiones WHERE CAST(persona AS TEXT)=?",
                "tiene la sesión abierta",
            ),
            (
                "SELECT 1 FROM escritorios WHERE CAST(dueno AS TEXT)=?",
                "tiene escritorios",
            ),
            (
                "SELECT 1 FROM plantillas WHERE CAST(dueno AS TEXT)=?",
                "tiene plantillas",
            ),
            (
                "SELECT 1 FROM despliegues WHERE CAST(dueno AS TEXT)=?",
                "tiene despliegues",
            ),
            (
                "SELECT 1 FROM redes WHERE clase='grupo' AND CAST(dueno AS TEXT)=?",
                "tiene redes",
            ),
            (
                "SELECT 1 FROM medios WHERE CAST(dueno AS TEXT)=?",
                "ha subido medios",
            ),
        ],
        "grupo" => &[
            (
                "SELECT 1 FROM personas p WHERE p.categoria||'/'||p.grupo=?1 AND NOT EXISTS(SELECT 1 FROM bajas b WHERE b.tipo='persona' AND b.clave=CAST(p.id AS TEXT))",
                "tiene gente",
            ),
            (
                "SELECT 1 FROM secundarios s JOIN personas p ON p.id=s.persona WHERE p.categoria||'/'||s.grupo=?",
                "tiene gente",
            ),
            (
                "SELECT 1 FROM redes WHERE categoria||'/'||grupo=?",
                "tiene redes",
            ),
            (
                "SELECT 1 FROM despliegue_para WHERE con='grupo' AND valor=?",
                "tiene despliegues",
            ),
        ],
        "categoria" => &[
            (
                "SELECT 1 FROM personas WHERE categoria=?",
                "todavía tiene cuentas",
            ),
            (
                "SELECT 1 FROM grupos WHERE categoria=?",
                "todavía tiene grupos",
            ),
        ],
        _ => &[],
    };
    for (sql, motivo) in usos {
        if bd.prepare(sql)?.exists([id])? {
            return Ok(Some(motivo));
        }
    }
    Ok(None)
}

fn quitar(c: &mut Contexto<'_>, tipo: &str, id: &str) -> Result<(), Error> {
    let bd = c.bd;
    match tipo {
        "despliegue" => {
            bd.execute("DELETE FROM despliegue_para WHERE despliegue=?", [id])?;
            bd.execute("DELETE FROM despliegues WHERE id=?", [id])?;
        }
        "red" => despedir::quitar_red(bd, id.parse()?)?,
        "plantilla" => {
            let (volumen, nvram): (String, String) = bd.query_row(
                "SELECT volumen,nvram FROM plantillas WHERE id=?",
                [id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            papelera::quitar_plantilla(bd, c.motor, id, &volumen, &nvram)?;
        }
        "persona" => despedir::marcar(bd, id.parse()?, c.persona.id)?,
        "grupo" => {
            bd.execute(
                "DELETE FROM docencia WHERE persona IN(SELECT id FROM personas WHERE categoria||'/'||docencia.grupo=?)",
                [id],
            )?;
            bd.execute("DELETE FROM grupos WHERE categoria||'/'||nombre=?", [id])?;
        }
        _ => {
            bd.execute("DELETE FROM categorias WHERE id=?", [id])?;
        }
    }
    Ok(())
}

fn deshacer(c: &mut Contexto<'_>) -> Res<Cambio> {
    if vivos().contains_key(&su_datos(c)) {
        return conflicto("Pausa o cancela la mudanza antes de deshacerla.".into());
    }
    if c.datos["confirma"] != true {
        return mal("Confirma que quieres deshacer lo traído.");
    }
    let (mut quitado, mut quedan) = (0, vec![]);
    // Al revés de como vino.
    for tipo in [
        "despliegue",
        "red",
        "plantilla",
        "persona",
        "grupo",
        "categoria",
    ] {
        let lista = c
            .bd
            .prepare("SELECT origen,de,objeto FROM mudanza_origen WHERE tipo=? AND creado=1 ORDER BY cuando DESC")?
            .query_map([tipo], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                ))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for (origen, de, objeto) in lista {
            if pasos::existe(c.bd, tipo, &objeto)? {
                if let Some(motivo) = en_uso(c.bd, tipo, &objeto)? {
                    quedan.push(json!({"tipo":tipo,"nombre":nombre_de(c.bd, tipo, &objeto)?,"motivo":motivo}));
                    continue;
                }
                quitar(c, tipo, &objeto)?;
                quitado += 1;
            }
            c.bd.execute(
                "DELETE FROM mudanza_origen WHERE origen=? AND tipo=? AND de=?",
                [&origen, tipo, &de],
            )?;
        }
    }
    if quedan.is_empty() {
        // Lo emparejado o lo que ya estaba no se toca: solo se olvida.
        c.bd.execute("DELETE FROM mudanza_origen", [])?;
    }
    c.bd.execute("UPDATE mudanza_obra SET estado='deshecha' WHERE id=1", [])?;
    c.bd.execute("DELETE FROM mudanza_linea", [])?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"quitado":quitado,"quedan":quedan}),
        Some(format!(
            "Deshace una mudanza: quita {quitado} y quedan {}",
            quedan.len()
        )),
    ))
}

fn nombre_de(bd: &Connection, tipo: &str, id: &str) -> Result<String, Error> {
    let sql = match tipo {
        "persona" => "SELECT usuario FROM personas WHERE CAST(id AS TEXT)=?",
        "plantilla" => "SELECT nombre FROM plantillas WHERE id=?",
        "despliegue" => "SELECT nombre FROM despliegues WHERE id=?",
        "red" => "SELECT nombre FROM redes WHERE CAST(id AS TEXT)=?",
        "categoria" => "SELECT nombre FROM categorias WHERE id=?",
        _ => return Ok(id.into()),
    };
    Ok(bd.query_row(sql, [id], |r| r.get(0))?)
}
