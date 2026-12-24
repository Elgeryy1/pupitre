//! Órdenes conjuntas: sobre el grupo principal del alumnado o sobre los escritorios marcados en la lista.
use super::*;
use personas::{conflicto, mal};
use rusqlite::{params_from_iter, types::Value as Dato};

const TOPE: usize = 100;

/// Los que se han parado a petición de alguien: que el repaso no los tome por caídos.
#[derive(Clone)]
pub(super) struct Parados(pub Vec<String>);

struct Escritorio {
    id: String,
    estado: String,
    titulo: String,
    nombre: String,
    usuario: String,
    categoria: String,
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!((m, camino), (&Method::POST, ["grupo"])).then(|| Ruta::nueva(Rol::Docente, aplicar))
}

fn texto_grupo(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Null => "None".into(),
        Value::Bool(true) => "True".into(),
        Value::Bool(false) => "False".into(),
        x => x.to_string(),
    }
}

fn aplicar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    // No es un valor de «orden» suelto para que un servidor que no lo conozca lo rechace sin tocar ningún grupo.
    if c.datos["accion"] == "marcados" {
        return marcados(c);
    }
    let Some(accion @ ("encender" | "apagar" | "restaurar")) = c.datos["accion"].as_str() else {
        return Ok(mal("Acción desconocida."));
    };
    let grupo = c.datos.get("grupo").map_or_else(String::new, texto_grupo);
    let categoria = c.datos["categoria"]
        .as_str()
        .map_or(Dato::Null, |s| Dato::Text(s.to_owned()));
    let (donde, alcance) = c.persona.alcance("p");
    let sql = format!(
        "SELECT e.id,e.estado,e.nombre,p.nombre,p.usuario,p.categoria
         FROM escritorios e JOIN personas p ON p.id=e.dueno
         WHERE p.grupo=?1 AND (?2 IS NULL OR p.categoria=?2) AND p.rol='alumno'
           AND e.estado NOT IN('papelera','desechando') AND {donde} ORDER BY p.nombre"
    );
    let args = [Dato::Text(grupo.clone()), categoria]
        .into_iter()
        .chain(alcance);
    let equipos =
        c.bd.prepare(&sql)?
            .query_map(params_from_iter(args), |r| {
                Ok(Escritorio {
                    id: r.get(0)?,
                    estado: r.get(1)?,
                    titulo: r.get(2)?,
                    nombre: r.get(3)?,
                    usuario: r.get(4)?,
                    categoria: r.get(5)?,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
    if let Some(primero) = equipos.first()
        && equipos.iter().any(|e| e.categoria != primero.categoria)
    {
        return Ok(conflicto(&format!(
            "Hay un grupo «{grupo}» en más de una categoría. Di en cuál: recarga la página e inténtalo de nuevo."
        )));
    }

    let mut hechos = 0;
    let mut fallos = Vec::new();
    for e in equipos {
        // Parar a la clase anula también los turnos de arranque que queden.
        if accion == "apagar" {
            tandas::dejar(c.bd, &e.id)?;
        }
        if matches!(
            (accion, e.estado.as_str()),
            ("encender", "listo" | "arrancando")
                | ("apagar", "apagado" | "apagando" | "suspendido")
        ) {
            continue;
        }
        let camino = ["escritorios", &e.id, accion];
        let mut uno = Contexto {
            camino: &camino,
            motor: &mut *c.motor,
            aula: &mut *c.aula,
            equipos: &mut *c.equipos,
            ..*c
        };
        // Reservas puede actualizar un uso antes de encontrar otro que impida el encendido.
        uno.bd.execute_batch("SAVEPOINT orden_grupo")?;
        let cambio = ordenar(&mut uno, accion, &e)?;
        if cambio.respuesta.status().is_success() {
            hechos += 1;
        } else {
            uno.bd.execute_batch("ROLLBACK TO orden_grupo")?;
            let motivo = cambio
                .respuesta
                .extensions()
                .get::<MotivoCambio>()
                .ok_or("Falta el motivo de la orden denegada.")?;
            fallos.push(format!("{}: {}", e.nombre, motivo.0));
        }
        uno.bd.execute_batch("RELEASE orden_grupo")?;
    }
    let etiqueta = c.datos.get("grupo").map_or("None", |_| &grupo);
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos": hechos, "fallos": fallos}),
        Some(format!(
            "Grupo «{etiqueta}», orden de {accion} a {hechos} escritorios"
        )),
    ))
}

fn ordenar(c: &mut Contexto<'_>, accion: &str, e: &Escritorio) -> Result<Cambio, Error> {
    if let Some(f) = escritorios::ocupado(&e.estado) {
        return Ok(f);
    }
    if e.estado == "suspendiendo" || e.estado == "suspendido" && accion == "restaurar" {
        return Ok(personas::conflicto(suspender::SUSPENDIDO));
    }
    if accion == "restaurar" {
        if let Some(f) = escritorios::examen(c, &e.id)? {
            return Ok(f);
        }
        return discos::gestionar(c, &e.estado, &e.titulo, &e.usuario);
    }
    escritorios::ordenar(c, accion, &e.estado, &e.titulo, &e.usuario)
}

/// Cada marcado pasa por la misma ruta que si se pidiera solo: los mismos permisos, cuotas y mantenimiento.
fn marcados(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(orden @ ("encender" | "apagar" | "editar" | "borrar")) = c.datos["orden"].as_str()
    else {
        return Ok(mal("Acción desconocida."));
    };
    let Some(lista) = c.datos["ids"].as_array().and_then(|l| {
        l.iter()
            .map(|v| v.as_str().filter(|s| !s.is_empty()))
            .collect::<Option<Vec<_>>>()
    }) else {
        return Ok(mal("Petición no válida."));
    };
    let mut vistos = std::collections::HashSet::new();
    let ids: Vec<&str> = lista.into_iter().filter(|id| vistos.insert(*id)).collect();
    if ids.is_empty() {
        return Ok(mal("Marca algún escritorio."));
    }
    if ids.len() > TOPE {
        return Ok(mal(&format!("Marca {TOPE} escritorios como mucho.")));
    }
    let datos: Value = ["ram", "cpu", "red"]
        .iter()
        .filter_map(|k| Some(((*k).to_owned(), c.datos.get(*k)?.clone())))
        .collect::<serde_json::Map<_, _>>()
        .into();
    if orden == "editar" && datos.as_object().is_none_or(serde_json::Map::is_empty) {
        return Ok(mal("Elige qué cambiar."));
    }

    let (mut hechos, mut fallos, mut parados) = (0, Vec::new(), Vec::new());
    for id in ids {
        let e = match escritorios::alcanzado(c.bd, c.persona, id, "ver")? {
            Ok(e) => e,
            Err(_) => {
                fallos.push("Uno de los marcados ya no existe o no lo alcanzas.".to_owned());
                continue;
            }
        };
        if matches!(
            (orden, e.estado.as_str()),
            ("encender", "listo" | "arrancando") | ("apagar", "apagado" | "apagando")
        ) {
            continue;
        }
        let (metodo, camino) = match orden {
            "editar" => (Method::POST, vec!["equipos", id]),
            "borrar" => (Method::DELETE, vec!["escritorios", id]),
            _ => (Method::POST, vec!["escritorios", id, orden]),
        };
        let ruta = super::ruta(&metodo, &camino).ok_or("Falta la ruta de un escritorio.")?;
        let quien = format!("«{}» de {}", e.nombre, e.usuario);
        if !c.persona.al_menos(ruta.rol) {
            fallos.push(format!("{quien}: No tienes permiso."));
            continue;
        }
        let mut uno = Contexto {
            camino: &camino,
            datos: &datos,
            motor: &mut *c.motor,
            aula: &mut *c.aula,
            equipos: &mut *c.equipos,
            ..*c
        };
        uno.bd.execute_batch("SAVEPOINT marcado")?;
        let resultado = (ruta.ejecutar)(&mut uno).and_then(|cambio| {
            if !cambio.respuesta.status().is_success() {
                let motivo = cambio.respuesta.extensions().get::<MotivoCambio>();
                return Ok(Err(motivo.ok_or("Falta el motivo.")?.0.clone()));
            }
            if let Some(m) = &cambio.registro {
                super::anotar(&uno, m)?;
            }
            Ok(Ok(()))
        });
        let motivo = match resultado {
            Ok(Ok(())) => None,
            Ok(Err(motivo)) => Some(motivo),
            Err(fallo) => {
                eprintln!("Escritorio {id} ({orden}, marcados): {fallo}");
                Some("No se ha podido completar.".to_owned())
            }
        };
        if let Some(motivo) = motivo {
            uno.bd.execute_batch("ROLLBACK TO marcado")?;
            fallos.push(format!("{quien}: {motivo}"));
        } else {
            hechos += 1;
            if orden == "apagar" {
                parados.push(id.to_owned());
            }
        }
        c.bd.execute_batch("RELEASE marcado")?;
    }
    let mut cambio = Cambio::json(
        StatusCode::OK,
        json!({"hechos": hechos, "fallos": fallos}),
        None,
    );
    cambio.respuesta.extensions_mut().insert(Parados(parados));
    Ok(cambio)
}
