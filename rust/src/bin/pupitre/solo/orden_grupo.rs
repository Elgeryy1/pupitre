//! Órdenes conjuntas sobre el grupo principal del alumnado.
use super::*;
use personas::{conflicto, mal};
use rusqlite::{params_from_iter, types::Value as Dato};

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
