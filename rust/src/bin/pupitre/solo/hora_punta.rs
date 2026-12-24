//! «Hora punta»: visitas de mentira a la web de un escritorio, para ver qué aguanta. No sirve para molestar a nadie:
//! el destino nunca se escribe (es un puerto de una lista, en un escritorio propio y encendido, al que se llega por el mismo paso
//! que las entradas), se comprueba antes de empezar y sin parar mientras dura, y los topes van en el código. Ver `hora_punta/carga.rs`.
use super::*;
use aula::{Uso, usar};
use carga::{Cuenta, Plan};
use entradas::permisos::{self, Maquina};
use recursos::{Res, resolver};
use sesion::consultas::filas;
use std::{collections::HashMap, sync::PoisonError};
use tokio::{
    task::JoinSet,
    time::{Duration, Instant, sleep},
};
use tokio_util::sync::CancellationToken;

mod carga;

const EN_EL_SERVIDOR: usize = 2;
const DESCANSO: f64 = 30.;
const GUARDADAS: i64 = 10;
/// Cada cuánto se vuelve a mirar que se puede seguir.
const TANDA: Duration = Duration::from_millis(250);
// Con el servidor así, se baja el ritmo; más, se corta. La memoria libre, en MiB.
const CARGADO: (f64, i64) = (85., 1024);
const AHOGADO: (f64, i64) = (95., 512);
const NIVELES: [(&str, &str, Plan); 3] = [
    (
        "tranquilo",
        "Un rato tranquilo",
        Plan {
            visitas: 5,
            por_segundo: 20,
            segundos: 20,
        },
    ),
    (
        "clase",
        "Entra la clase",
        Plan {
            visitas: 30,
            por_segundo: 120,
            segundos: 40,
        },
    ),
    (
        "punta",
        "Hora punta",
        Plan {
            visitas: carga::MAX_VISITAS,
            por_segundo: carga::MAX_POR_SEGUNDO,
            segundos: carga::MAX_SEGUNDOS,
        },
    ),
];

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let pone = *m == Method::POST;
    let alumno = |f| Some(Ruta::nueva(Rol::Alumno, f));
    match camino {
        ["hora-punta"] if lee => Some(Ruta::nueva(Rol::Docente, clase)),
        ["hora-punta", "topes"] if pone => Some(Ruta::nueva(Rol::Admin, cambiar_topes)),
        ["hora-punta", "topes"] if lee => Some(Ruta::nueva(Rol::Admin, |c| {
            Ok(Cambio::json(StatusCode::OK, topes(c.bd)?, None))
        })),
        ["hora-punta", id] if !id.is_empty() && lee => alumno(|c| resolver(ver(c))),
        ["hora-punta", id] if !id.is_empty() && pone => alumno(|c| resolver(lanzar(c))),
        ["hora-punta", id, "parar"] if !id.is_empty() && pone => alumno(|c| resolver(parar(c))),
        _ => None,
    }
}

/// Lo de fábrica, o lo que administración haya bajado.
fn topes(bd: &Connection) -> Result<Value, Error> {
    let x = sesion::ajuste(bd, "hora_punta")?;
    let entre = |k: &str, a: u32, b: u32| {
        x[k].as_u64()
            .map_or(b, |n| n.clamp(a.into(), b.into()) as u32)
    };
    Ok(json!({
        "visitas": entre("visitas", 1, carga::MAX_VISITAS),
        "por_segundo": entre("por_segundo", 1, carga::MAX_POR_SEGUNDO),
        "segundos": entre("segundos", carga::MIN_SEGUNDOS, carga::MAX_SEGUNDOS),
    }))
}
fn recortado(p: Plan, t: &Value) -> Plan {
    let de = |k: &str, n: u32| t[k].as_u64().map_or(n, |x| n.min(x as u32));
    Plan {
        visitas: de("visitas", p.visitas),
        por_segundo: de("por_segundo", p.por_segundo),
        segundos: de("segundos", p.segundos),
    }
}
fn cambiar_topes(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let mut nuevo = serde_json::Map::new();
    for (k, a, b) in [
        ("visitas", 1, carga::MAX_VISITAS),
        ("por_segundo", 1, carga::MAX_POR_SEGUNDO),
        ("segundos", carga::MIN_SEGUNDOS, carga::MAX_SEGUNDOS),
    ] {
        let Some(n) = c.datos[k]
            .as_u64()
            .filter(|n| (u64::from(a)..=u64::from(b)).contains(n))
        else {
            return Ok(Cambio::fallo(
                StatusCode::BAD_REQUEST,
                &format!(
                    "Los topes solo se pueden bajar: visitas de 1 a {}, por segundo de 1 a {} y segundos de {} a {}.",
                    carga::MAX_VISITAS,
                    carga::MAX_POR_SEGUNDO,
                    carga::MIN_SEGUNDOS,
                    carga::MAX_SEGUNDOS
                ),
            ));
        };
        nuevo.insert(k.into(), n.into());
    }
    c.bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES('hora_punta',?1) ON CONFLICT(clave) DO UPDATE SET valor=?1",
        [Value::Object(nuevo).to_string()],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        topes(c.bd)?,
        Some("Cambia los topes de «Hora punta»".into()),
    ))
}

/// El escritorio y por qué no se puede probar ahora, si no se puede.
fn mirar(c: &Contexto<'_>, id: &str, uso: Uso) -> Res<(Maquina, Option<String>)> {
    usar(c, id, uso)?;
    let m = permisos::maquina(c.bd, id)?.ok_or_else(|| Error::from("Falta el escritorio."))?;
    let no = examen::sin_carga(c.bd, id, &[m.dueno, c.persona.id])?.or_else(|| {
        (m.estado != "listo")
            .then(|| "El escritorio está parado. Inícialo antes de probar su web.".into())
    });
    Ok((m, no))
}

/// Lo que se deja dicho para hacerlo ya sin la base cogida.
#[derive(Clone)]
enum Pide {
    Ver(String, Value),
    Parar(String),
    Lanzar(Box<Pedida>),
}
#[derive(Clone)]
struct Pedida {
    maquina: Maquina,
    quien: i64,
    huella: String,
    nivel: &'static str,
    plan: Plan,
    puerto: u16,
    ruta: String,
}
fn pide(p: Pide) -> Cambio {
    let mut c = Cambio::json(StatusCode::OK, Value::Null, None);
    c.respuesta.extensions_mut().insert(p);
    c
}

/// Las últimas, de quien es ahora el escritorio: si cambia de manos, no se ven las de antes.
fn anteriores(bd: &Connection, id: &str, dueno: i64) -> Result<Vec<Value>, Error> {
    filas(
        bd,
        "SELECT datos FROM pruebas_carga WHERE escritorio=? AND dueno=? ORDER BY id DESC LIMIT 10",
        params![id, dueno],
    )?
    .iter()
    .map(|x| Ok(serde_json::from_str(x["datos"].as_str().unwrap_or("null"))?))
    .collect()
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[1];
    let (m, no) = mirar(c, id, Uso::Ver)?;
    let t = topes(c.bd)?;
    let niveles = NIVELES
        .iter()
        .map(|(n, nombre, p)| {
            let p = recortado(*p, &t);
            json!({"id":n,"nombre":nombre,"visitas":p.visitas,"por_segundo":p.por_segundo,"segundos":p.segundos})
        })
        .collect::<Vec<_>>();
    let dato = json!({"nombre":m.nombre,"persona":m.persona,"propio":m.dueno==c.persona.id,"motivo":no,
        "puertos":carga::PUERTOS,"niveles":niveles,"pruebas":anteriores(c.bd, id, m.dueno)?});
    Ok(pide(Pide::Ver(id.to_owned(), dato)))
}

fn lanzar(c: &mut Contexto<'_>) -> Res<Cambio> {
    // Nada más que esto: ni direcciones, ni cabeceras, ni otra forma de pedir.
    let sobra = c.datos.as_object().is_none_or(|o| {
        o.keys()
            .any(|k| !matches!(k.as_str(), "nivel" | "puerto" | "ruta"))
    });
    let nivel = NIVELES.iter().find(|x| c.datos["nivel"] == x.0);
    let puerto = c.datos["puerto"]
        .as_u64()
        .and_then(|n| u16::try_from(n).ok())
        .filter(|n| carga::PUERTOS.contains(n));
    let ruta = match &c.datos["ruta"] {
        Value::Null => Some("/"),
        v => v.as_str(),
    }
    .filter(|r| carga::ruta_valida(r));
    let (false, Some((nivel, _, plan)), Some(puerto), Some(ruta)) = (sobra, nivel, puerto, ruta)
    else {
        return Ok(personas::mal(
            "Elige la prueba, un puerto de la lista y una ruta corta que empiece por «/».",
        ));
    };
    let (m, no) = mirar(c, c.camino[1], Uso::Cambiar)?;
    if let Some(no) = no {
        return Ok(Cambio::fallo(StatusCode::CONFLICT, &no));
    }
    Ok(pide(Pide::Lanzar(Box::new(Pedida {
        quien: c.persona.id,
        huella: c.huella.to_owned(),
        nivel,
        plan: recortado(*plan, &topes(c.bd)?),
        puerto,
        ruta: ruta.to_owned(),
        maquina: m,
    }))))
}

fn parar(c: &mut Contexto<'_>) -> Res<Cambio> {
    usar(c, c.camino[1], Uso::Ver)?;
    Ok(pide(Pide::Parar(c.camino[1].to_owned())))
}

/// La última prueba de cada escritorio de su alumnado.
fn clase(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (donde, args) = c.persona.alcance("p");
    let l = filas(
        c.bd,
        &format!(
            "SELECT e.id,e.nombre,p.nombre persona,p.grupo,x.datos FROM pruebas_carga x
             JOIN escritorios e ON e.id=x.escritorio AND e.dueno=x.dueno JOIN personas p ON p.id=e.dueno
             WHERE x.id=(SELECT max(id) FROM pruebas_carga WHERE escritorio=x.escritorio AND dueno=x.dueno)
             AND e.estado<>'papelera' AND {donde} ORDER BY p.grupo,p.nombre,e.nombre"
        ),
        rusqlite::params_from_iter(args),
    )?;
    let l = l
        .into_iter()
        .map(|mut x| {
            let d: Value = serde_json::from_str(x["datos"].as_str().unwrap_or("null"))?;
            x["datos"] = Value::Null;
            for k in [
                "cuando",
                "nivel",
                "nombre_nivel",
                "puerto",
                "aguanta",
                "resumen",
            ] {
                x[k] = d[k].clone();
            }
            Ok(x)
        })
        .collect::<Result<Vec<_>, Error>>()?;
    Ok(Cambio::json(StatusCode::OK, json!(l), None))
}

// Lo que está en marcha
struct Viva {
    quien: i64,
    nivel: &'static str,
    puerto: u16,
    corte: CancellationToken,
    cuenta: Arc<Mutex<Cuenta>>,
    aviso: Mutex<Option<&'static str>>,
}
#[derive(Default)]
struct Dentro {
    vivas: HashMap<String, Arc<Viva>>,
    /// Hasta cuándo no puede volver a empezar cada persona y cada escritorio.
    descanso: HashMap<String, std::time::Instant>,
}
#[derive(Default)]
pub(super) struct Pruebas(Mutex<Dentro>);
impl Pruebas {
    fn dentro(&self) -> std::sync::MutexGuard<'_, Dentro> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

/// El sitio de una prueba. Al soltarlo queda libre y, si ha llegado a empezar, empieza el descanso.
struct Sitio {
    portal: Arc<PortalSolo>,
    id: String,
    quien: i64,
    empezada: bool,
}
impl Drop for Sitio {
    fn drop(&mut self) {
        let mut d = self.portal.pruebas.dentro();
        d.vivas.remove(&self.id);
        if self.empezada {
            let fin = std::time::Instant::now() + invitado::plazo(DESCANSO);
            d.descanso.insert(format!("p{}", self.quien), fin);
            d.descanso.insert(format!("e{}", self.id), fin);
        }
    }
}

fn coger_sitio(portal: &Arc<PortalSolo>, p: &Pedida) -> Result<(Sitio, Arc<Viva>), &'static str> {
    let mut d = portal.pruebas.dentro();
    let ahora = std::time::Instant::now();
    d.descanso.retain(|_, fin| *fin > ahora);
    let id = &p.maquina.id;
    if d.vivas.contains_key(id) {
        return Err("Ya se está probando la web de este escritorio.");
    }
    if d.vivas.values().any(|v| v.quien == p.quien) {
        return Err("Ya tienes una prueba en marcha. Espera a que termine o párala.");
    }
    if d.vivas.len() >= EN_EL_SERVIDOR {
        return Err(
            "El servidor ya está haciendo todas las pruebas que puede a la vez. Espera un minuto.",
        );
    }
    if d.descanso.contains_key(&format!("p{}", p.quien))
        || d.descanso.contains_key(&format!("e{id}"))
    {
        return Err("Deja descansar un momento antes de la siguiente prueba.");
    }
    let viva = Arc::new(Viva {
        quien: p.quien,
        nivel: p.nivel,
        puerto: p.puerto,
        corte: CancellationToken::new(),
        cuenta: Default::default(),
        aviso: Default::default(),
    });
    d.vivas.insert(id.clone(), viva.clone());
    let sitio = Sitio {
        portal: portal.clone(),
        id: id.clone(),
        quien: p.quien,
        empezada: false,
    };
    Ok((sitio, viva))
}

/// El procesador y la memoria libre del servidor. Con el motor simulado vale lo que digan los datos de la copia.
fn servidor_ahora(portal: &PortalSolo, reloj: &mut servidor::Reloj) -> Option<(f64, i64)> {
    if portal.puente.real().is_none()
        && let Some(x) = std::fs::read(portal.datos.join("uso/servidor"))
            .ok()
            .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
    {
        return Some((x["cpu"].as_f64()?, x["libre"].as_i64()?));
    }
    reloj.leer()
}

/// Si sigue siendo la misma máquina, encendida, de la misma persona, y quien la pidió puede seguir usándola.
fn sigue(portal: &PortalSolo, p: &Pedida) -> Option<&'static str> {
    let mira = || -> Result<Option<&'static str>, entradas::Problema> {
        let mut estado = portal.estado()?;
        permisos::con(&mut estado, |bd, aula, _, ahora| {
            let Some(persona) = permisos::de_numero(portal, bd, p.quien, ahora)? else {
                return Ok(Some("permiso"));
            };
            let Some(m) = permisos::maquina(bd, &p.maquina.id)? else {
                return Ok(Some("escritorio"));
            };
            if !m.misma(&p.maquina) || m.estado != "listo" {
                return Ok(Some("escritorio"));
            }
            if examen::sin_carga(bd, &m.id, &[m.dueno, p.quien])?.is_some() {
                return Ok(Some("examen"));
            }
            let puede = permisos::contexto(portal, bd, aula, &persona, &p.huella, ahora, |c| {
                Ok(usar(c, &m.id, Uso::Cambiar).is_ok())
            })?;
            Ok((!puede).then_some("permiso"))
        })
    };
    // Si no se sabe, se corta.
    mira().unwrap_or(Some("permiso"))
}

fn porque(fin: &str) -> Option<&'static str> {
    Some(match fin {
        "parada" => "La prueba se paró antes de terminar.",
        "servidor" => "La prueba se cortó sola porque el servidor iba demasiado cargado.",
        "escritorio" => {
            "La prueba se cortó porque el escritorio se apagó, se reinició o cambió de dueño."
        }
        "examen" => "La prueba se cortó porque empezó un examen.",
        "permiso" => "La prueba se cortó porque quien la lanzó ya no puede usar este escritorio.",
        _ => return None,
    })
}
const BAJADA: &str =
    "El servidor iba cargado y se ha bajado el ritmo: estos resultados no sirven para comparar.";

/// Hace las visitas y guarda el resultado. Al soltar `visitantes` se cortan todas al momento.
async fn correr(
    mut sitio: Sitio,
    viva: Arc<Viva>,
    p: Pedida,
    destino: carga::Destino,
    _paso: pupitre::tunel::Paso,
) {
    let portal = sitio.portal.clone();
    let plan = p.plan;
    let mut visitantes = JoinSet::new();
    let mut vivos: Vec<tokio::task::AbortHandle> = vec![];
    let (cuantas, mira) = tokio::sync::watch::channel(0);
    let turno = Arc::new(Mutex::new(Instant::now()));
    let cada = Duration::from_secs_f64(1. / f64::from(plan.por_segundo));
    let inicio = Instant::now();
    let (mut t, mut techo, mut ahogado, mut cargado) = (0u32, plan.visitas, 0, false);
    let mut reloj = servidor::Reloj::default();
    let mut antes: Option<(u64, Instant)> = None;
    servidor_ahora(&portal, &mut reloj);
    let fin = loop {
        let pasado = inicio.elapsed().as_secs_f64();
        let n = plan.a_la_vez(pasado).min(techo);
        let _ = cuantas.send(n);
        while vivos.len() < n as usize {
            vivos.push(visitantes.spawn(carga::visitante(
                vivos.len(),
                destino.clone(),
                viva.cuenta.clone(),
                turno.clone(),
                cada,
                mira.clone(),
            )));
        }
        while vivos.len() > n as usize {
            if let Some(x) = vivos.pop() {
                x.abort();
            }
        }
        tokio::select! {
            () = viva.corte.cancelled() => break "parada",
            () = sleep(TANDA) => {}
        }
        let (portal2, p2) = (portal.clone(), p.clone());
        match tokio::task::spawn_blocking(move || sigue(&portal2, &p2)).await {
            Ok(None) => {}
            Ok(Some(por)) => break por,
            Err(_) => break "permiso",
        }
        if carga::coger(&viva.cuenta).sin_paso {
            break "escritorio";
        }
        let pasado = inicio.elapsed().as_secs_f64();
        let terminado = pasado >= f64::from(plan.segundos);
        if pasado < f64::from(t + 1) && !terminado {
            continue;
        }
        // Una vez por segundo: cómo va el escritorio y cómo va el servidor.
        let (puente, uuid) = (portal.puente.clone(), p.maquina.uuid.clone());
        let Ok(uso) = tokio::task::spawn_blocking(move || puente.consumo(&uuid)).await else {
            break "escritorio";
        };
        let Some(uso) = uso else { break "escritorio" };
        let cpu = uso.cpu.or_else(|| {
            let (ns, cpus) = uso.tiempo?;
            let ahora = Instant::now();
            let (viejo, cuando) = antes.replace((ns, ahora))?;
            let gastado = ns.saturating_sub(viejo) as f64 / 1e9;
            Some(
                (100. * gastado
                    / ahora.duration_since(cuando).as_secs_f64()
                    / f64::from(cpus.max(1)))
                .clamp(0., 100.),
            )
        });
        carga::coger(&viva.cuenta).segundo(t, n, cpu, uso.ram);
        t += 1;
        if let Some((cpu, libre)) = servidor_ahora(&portal, &mut reloj) {
            ahogado = if cpu > AHOGADO.0 || libre < AHOGADO.1 {
                ahogado + 1
            } else {
                0
            };
            if ahogado >= 3 || libre < AHOGADO.1 {
                break "servidor";
            }
            if (cpu > CARGADO.0 || libre < CARGADO.1) && n > 1 {
                techo = (n / 2).max(1);
                cargado = true;
                *viva.aviso.lock().unwrap_or_else(PoisonError::into_inner) = Some(BAJADA);
            }
        }
        if terminado {
            break "completa";
        }
    };
    visitantes.abort_all();
    while visitantes.join_next().await.is_some() {}
    sitio.empezada = true;
    let p2 = p.clone();
    let guardado =
        tokio::task::spawn_blocking(move || guardar(&portal, &viva, &p2, fin, cargado)).await;
    match guardado {
        Ok(Ok(())) => {}
        e => eprintln!("hora punta: no se ha podido guardar el resultado: {e:?}"),
    }
}

/// Qué ha cambiado respecto a la última prueba igual que valga para comparar.
fn comparar(antes: &[Value], nueva: &Value) -> Option<String> {
    let vale = |x: &Value| x["fin"] == "completa" && x["cargado"] == false;
    let igual = |x: &&Value| {
        vale(x)
            && ["nivel", "puerto", "ruta", "visitas", "segundos"]
                .iter()
                .all(|k| x[*k] == nueva[*k])
    };
    if !vale(nueva) {
        return None;
    }
    let viejo = antes.iter().find(igual)?;
    let (a, b) = (viejo["aguanta"].as_u64()?, nueva["aguanta"].as_u64()?);
    let tope = nueva["visitas"].as_u64()?;
    Some(if a == b {
        return (a < tope).then(|| format!("Igual que la vez anterior: {a} visitas a la vez."));
    } else if b < a {
        format!("Ahora aguanta menos: {b} visitas a la vez; antes, {a}.")
    } else {
        let mas = if b == tope { "al menos " } else { "" };
        let veces = if a > 0 && b >= 2 * a {
            format!(" ({mas}{} veces más)", b / a)
        } else {
            String::new()
        };
        format!("Ahora aguanta {mas}{b} visitas a la vez; antes, {a}{veces}.")
    })
}

fn guardar(
    portal: &PortalSolo,
    viva: &Viva,
    p: &Pedida,
    fin: &'static str,
    cargado: bool,
) -> Result<(), Error> {
    let cargado = cargado || fin == "servidor";
    let (mut datos, aguanta) = {
        let mut c = carga::coger(&viva.cuenta);
        if fin == "completa" {
            c.sin_acabar();
        }
        let (aguanta, frase) = c.resumen(p.puerto, cargado);
        let aviso = porque(fin).or_else(|| cargado.then_some(BAJADA));
        let nombre = NIVELES.iter().find(|x| x.0 == p.nivel).map(|x| x.1);
        let d = json!({"nivel":p.nivel,"nombre_nivel":nombre,"puerto":p.puerto,"ruta":p.ruta,"visitas":p.plan.visitas,
            "por_segundo":p.plan.por_segundo,"segundos":p.plan.segundos,"fin":fin,"cargado":cargado,"aviso":aviso,
            "resumen":frase,"totales":c.totales(),"serie":c.serie});
        (d, aguanta)
    };
    // De una prueba a medias no se dice que aguanta las que llegó a probar.
    datos["aguanta"] = json!(aguanta);
    let mut estado = portal.estado()?;
    estado.bd.a_la_vez(|bd| {
        let ahora = segundos()?;
        datos["cuando"] = json!(ahora);
        datos["comparacion"] = json!(comparar(&anteriores(bd, &p.maquina.id, p.maquina.dueno)?, &datos));
        bd.execute(
            "INSERT INTO pruebas_carga(escritorio,dueno,cuando,datos) SELECT ?,id,?,? FROM personas WHERE id=?",
            params![p.maquina.id, ahora, datos.to_string(), p.maquina.dueno],
        )?;
        bd.execute(
            "DELETE FROM pruebas_carga WHERE escritorio=?1 AND id NOT IN(SELECT id FROM pruebas_carga WHERE escritorio=?1 ORDER BY id DESC LIMIT ?2)
             OR escritorio NOT IN(SELECT id FROM escritorios)",
            params![p.maquina.id, GUARDADAS],
        )?;
        Ok(())
    })
}

/// Las entradas por SSH y web están desactivadas en todo el portal.
fn sin_entrada(portal: &PortalSolo) -> Result<bool, Error> {
    let x = sesion::ajuste(&portal.estado()?.bd.0, "entradas")?;
    Ok(x["ssh"] != true && x["web"] != true)
}

async fn empezar(portal: &Arc<PortalSolo>, p: Pedida) -> Result<(), Respuesta> {
    let no = |c: StatusCode, t: &str| Err(error(c, t));
    let (sitio, viva) = match coger_sitio(portal, &p) {
        Ok(x) => x,
        Err(t) => return no(StatusCode::TOO_MANY_REQUESTS, t),
    };
    let mut reloj = servidor::Reloj::default();
    if portal.puente.real().is_some() {
        reloj.leer();
        sleep(Duration::from_millis(200)).await;
    }
    if servidor_ahora(portal, &mut reloj)
        .is_some_and(|(cpu, libre)| cpu > CARGADO.0 || libre < CARGADO.1)
    {
        return no(
            StatusCode::SERVICE_UNAVAILABLE,
            "El servidor va muy cargado ahora. Prueba dentro de un rato.",
        );
    }
    // El destino lo pone el servidor: un puerto de 127.0.0.1 que lleva a ese puerto de esa máquina.
    let paso = match portal.puente.paso(&p.maquina.uuid, p.puerto).await {
        Ok(x) => x,
        Err(e) => {
            // La tarjeta por la que se entra solo se pone al arrancar con esto activado: reiniciar sin más no arregla nada.
            let texto = if sin_entrada(portal).unwrap_or(false) {
                "Para usar «Hora punta», administración tiene que activar «Ver las webs de los escritorios» en «SSH y webs». Después, para el escritorio y vuelve a iniciarlo."
            } else {
                e.0
            };
            return no(StatusCode::CONFLICT, texto);
        }
    };
    let Ok(destino) = carga::Destino::nuevo(paso.puerto(), p.puerto, p.ruta.clone()) else {
        return Err(averia());
    };
    let (portal2, p2) = (portal.clone(), p.clone());
    let apuntado = tokio::task::spawn_blocking(move || -> Result<bool, Error> {
        if sigue(&portal2, &p2).is_some() {
            return Ok(false);
        }
        let m = &p2.maquina;
        let mut estado = portal2.estado()?;
        estado.bd.a_la_vez(|bd| {
            let texto = format!(
                "Lanza una prueba «Hora punta» al puerto {} de «{}» de {}",
                p2.puerto, m.nombre, m.usuario
            );
            apuntar(bd, segundos()?, &p2.huella, p2.quien, &texto)
        })?;
        Ok(true)
    })
    .await;
    match apuntado {
        Ok(Ok(true)) => {
            tokio::spawn(correr(sitio, viva, p, destino, paso));
            Ok(())
        }
        Ok(Ok(false)) => no(
            StatusCode::CONFLICT,
            "El escritorio ha cambiado. Vuelve a mirarlo.",
        ),
        _ => Err(averia()),
    }
}

pub(super) async fn pedir(portal: &Arc<PortalSolo>, mut r: Respuesta) -> Respuesta {
    let Some(que) = r.extensions_mut().remove::<Pide>() else {
        return r;
    };
    let dato = match que {
        Pide::Ver(id, mut dato) => {
            let viva = portal.pruebas.dentro().vivas.get(&id).cloned();
            dato["en_curso"] = viva.map_or(Value::Null, |v| {
                let c = carga::coger(&v.cuenta);
                let aviso = *v.aviso.lock().unwrap_or_else(PoisonError::into_inner);
                json!({"nivel":v.nivel,"puerto":v.puerto,"serie":c.serie,"totales":c.totales(),"aviso":aviso})
            });
            dato
        }
        Pide::Parar(id) => {
            let viva = portal.pruebas.dentro().vivas.get(&id).cloned();
            if let Some(v) = &viva {
                v.corte.cancel();
            }
            json!({"ok":true,"habia":viva.is_some()})
        }
        Pide::Lanzar(p) => match empezar(portal, *p).await {
            Ok(()) => json!({"ok":true}),
            Err(r) => return r,
        },
    };
    sesion::json_respuesta(StatusCode::OK, dato)
}
