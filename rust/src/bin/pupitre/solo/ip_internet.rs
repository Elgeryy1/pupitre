//! La dirección de un escritorio en la red con internet. La dice su agente, así que no es de fiar. Se pregunta al abrir
//! sus redes, con la base suelta: nunca en cada refresco.
use super::*;
use recursos::{Res, resolver};
use rusqlite::OptionalExtension;
use std::{net::Ipv4Addr, time::Instant};
use tokio::sync::Semaphore;

/// La de la red con internet de cada servidor (`motor/maquinas.rs`). Solo llega a ella el propio servidor.
const RED: [u8; 3] = [10, 77, 0];
const PLAZO: Duration = Duration::from_secs(4);
/// Un agente que no contesta ocupa un hilo: unos pocos a la vez.
static TURNO: Semaphore = Semaphore::const_new(4);

/// Falta preguntar a la máquina. Va en la respuesta.
#[derive(Clone)]
struct Pedida {
    id: String,
    uuid: String,
    huella: String,
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET, ["recursos", "escritorio", id, "ip"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, |c| resolver(mirar(c))))
        }
        _ => None,
    }
}

/// El identificador de su máquina, si está en marcha y en esa red. Quien no ve el escritorio no pasa de aquí.
fn maquina(c: &Contexto<'_>, id: &str) -> Res<Option<String>> {
    redes::alcanzado(c, id)?;
    if let Some(no) = escritorios::limite_examen(c, id, "ver")? {
        return Err(recursos::Fallo::Hecho(no));
    }
    let sql = "SELECT uuid FROM escritorios WHERE id=? AND estado='listo' AND red='internet'";
    Ok(c.bd.query_row(sql, [id], |f| f.get(0)).optional()?)
}

fn dicho(ip: Vec<String>) -> Cambio {
    Cambio::json(StatusCode::OK, json!({"ip":ip}), None)
}

fn mirar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    let uuid = maquina(c, id)?;
    let mut r = dicho(vec![]);
    if let Some(uuid) = uuid {
        r.respuesta.extensions_mut().insert(Pedida {
            id: id.into(),
            uuid,
            huella: c.huella.into(),
        });
    }
    Ok(r)
}

/// Lo que valga de lo que ha contestado: unas pocas direcciones de esa red y nada más.
fn direcciones(r: &[u8]) -> Vec<String> {
    let mut l = vec![];
    if r.len() > 256 << 10 {
        return l;
    }
    let Ok(x) = serde_json::from_slice::<Value>(r) else {
        return l;
    };
    let tarjetas = x["return"].as_array().into_iter().flatten().take(64);
    for d in tarjetas.flat_map(|t| t["ip-addresses"].as_array().into_iter().flatten().take(64)) {
        let Some(Ok(ip)) = d["ip-address"].as_str().map(str::parse::<Ipv4Addr>) else {
            continue;
        };
        // Ni la de la red, ni la del servidor, ni la de todos.
        let [a, b, c, n] = ip.octets();
        let ip = ip.to_string();
        if [a, b, c] == RED && (2..255).contains(&n) && !l.contains(&ip) && l.len() < 4 {
            l.push(ip);
        }
    }
    l
}

fn preguntar(portal: &PortalSolo, uuid: &str) -> Vec<String> {
    let orden = r#"{"execute":"guest-network-get-interfaces"}"#;
    let r = portal
        .puente
        .agente(uuid)
        .and_then(|mut canal| canal.pedir(orden, Instant::now() + PLAZO, &|| true));
    r.map(|r| direcciones(&r)).unwrap_or_default()
}

/// Pregunta lo que haya quedado pedido. Después se vuelve a mirar si se puede enseñar.
pub(super) async fn pedir(portal: &Arc<PortalSolo>, mut r: Respuesta) -> Respuesta {
    let Some(p) = r.extensions_mut().remove::<Pedida>() else {
        return r;
    };
    let Ok(turno) = TURNO.try_acquire() else {
        return r;
    };
    let portal = portal.clone();
    let hecho = tokio::task::spawn_blocking(move || -> Result<Respuesta, Error> {
        let ip = preguntar(&portal, &p.uuid);
        let cuenta = {
            let e = portal.estado()?;
            match portal.autorizar(&e.bd.0, &p.huella, segundos()?, Rol::Alumno, false, false)? {
                Ok((c, _)) => c,
                Err(r) => return Ok(r.unwrap_or_else(pendiente)),
            }
        };
        let r = directo::mirando(&portal, &p.huella, &cuenta.persona, |c| {
            let sigue = maquina(c, &p.id)?.as_ref() == Some(&p.uuid);
            Ok(dicho(if sigue { ip } else { vec![] }).respuesta)
        });
        match r {
            Ok(r) => Ok(r),
            Err(recursos::Fallo::Interno(e)) => Err(e),
            Err(recursos::Fallo::Aviso(s, m)) => Ok(error(s, &m)),
            Err(recursos::Fallo::Hecho(c)) => Ok(c.respuesta),
        }
    })
    .await;
    drop(turno);
    match hecho {
        Ok(Ok(r)) => r,
        _ => averia(),
    }
}
