//! Gestión de una plantilla y de los escritorios que se eliminan con ella.
use super::*;
use personas::{conflicto, mal};
use pupitre::permisos;
use rusqlite::OptionalExtension;
use sesion::consultas::filas;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let rol = match (m, camino) {
        (&Method::DELETE, ["plantillas", id])
        | (&Method::GET | &Method::HEAD, ["plantillas", id, "detalle"])
        | (&Method::POST, ["plantillas", id, "borrar" | "editar" | "compartir"])
            if !id.is_empty() =>
        {
            Rol::Docente
        }
        (&Method::POST, ["plantillas", id, "dueno"]) if !id.is_empty() => Rol::Gestor,
        _ => return None,
    };
    Some(Ruta::nueva(rol, gestionar))
}

fn gestionar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let p = c.persona;
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa plantilla no está disponible.");
    let Some(t)=filas(c.bd,"SELECT t.id,t.nombre,t.detalle,t.activa,t.dueno,t.estado,t.volumen,p.nombre dueno_nombre,p.categoria
        FROM plantillas t LEFT JOIN personas p ON p.id=t.dueno WHERE t.id=? AND t.id<>'sin-plantilla' AND t.estado NOT IN('papelera','convertida')",[id])?.pop() else{return Ok(oculta())};
    let dueno = t["dueno"].as_i64();
    if p.rol != Rol::Admin
        && dueno != Some(p.id)
        && !(p.rol == Rol::Gestor
            && dueno.is_some()
            && p.alcanza(c.bd, dueno.unwrap_or_default())?)
    {
        return Ok(oculta());
    }
    let accion = c.camino.get(2).copied().unwrap_or("borrar");
    if accion != "detalle" && t["estado"] != "lista" {
        return Ok(conflicto(
            "La plantilla se está guardando. Espera a que termine.",
        ));
    }
    let nombre = t["nombre"].as_str().ok_or("Plantilla sin nombre")?;
    match accion {
        "editar" => editar(c, &t),
        "dueno" => traspasar(c, &t, nombre),
        "compartir" => match permisos::compartir_en(c.bd, p, "plantilla", id, &c.datos["lista"]) {
            Ok(()) => Ok(Cambio::bien(&format!(
                "Cambia con quién se comparte la plantilla «{nombre}»"
            ))),
            Err(permisos::Error::Problema(m, s)) => Ok(Cambio::fallo(StatusCode::from_u16(s)?, m)),
            Err(permisos::Error::Base(e)) => Err(e.into()),
        },
        _ => usos(c, &t, nombre, accion == "detalle"),
    }
}

fn editar(c: &Contexto<'_>, t: &Value) -> Result<Cambio, Error> {
    let d = c.datos;
    let campo =
        |k: &str, n: &str, max| claves::texto(if d.get(k).is_some() { d } else { t }, k, n, max);
    let nombre = match campo("nombre", "el nombre de la plantilla", 40) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let detalle = if d
        .get("detalle")
        .unwrap_or(&t["detalle"])
        .as_str()
        .is_some_and(|s| s.trim().is_empty())
    {
        String::new()
    } else {
        match campo("detalle", "la descripción", 140) {
            Ok(s) => s,
            Err(m) => return Ok(mal(&m)),
        }
    };
    let antes = t["activa"] == 1;
    let activa = match d.get("activa") {
        None => antes,
        Some(Value::Bool(b)) => *b,
        _ => return Ok(mal("Petición no válida.")),
    };
    c.bd.execute(
        "UPDATE plantillas SET nombre=?,detalle=?,activa=? WHERE id=?",
        params![nombre, detalle, activa, c.camino[1]],
    )?;
    let verbo = if antes == activa {
        "Cambia"
    } else if activa {
        "Muestra"
    } else {
        "Oculta"
    };
    Ok(Cambio::bien(&format!("{verbo} la plantilla «{nombre}»")))
}

fn traspasar(c: &Contexto<'_>, t: &Value, nombre: &str) -> Result<Cambio, Error> {
    let error = || mal("Elige a alguien que pueda tener plantillas.");
    let Some(id) = c.datos["dueno"].as_i64() else {
        return Ok(error());
    };
    let Some((usuario,categoria))=c.bd.query_row("SELECT usuario,categoria FROM personas WHERE id=? AND rol IN('admin','gestor','docente')",[id],|r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?))).optional()? else{return Ok(error())};
    if !c.persona.alcanza(c.bd, id)? {
        return Ok(error());
    }
    c.bd.execute(
        "UPDATE plantillas SET dueno=? WHERE id=?",
        params![id, c.camino[1]],
    )?;
    if !t["categoria"].is_null() && t["categoria"] != categoria {
        c.bd.execute(
            "DELETE FROM compartido WHERE tipo='plantilla' AND objeto=?",
            [c.camino[1]],
        )?;
    }
    Ok(Cambio::bien(&format!(
        "Pasa la plantilla «{nombre}» a {usuario}"
    )))
}

fn despliegues(c: &Contexto<'_>) -> Result<(Vec<String>, usize), Error> {
    let p = c.persona;
    let mut nombres = vec![];
    let mut otros = 0;
    let mut consulta=c.bd.prepare("SELECT d.nombre,d.dueno=?2 OR EXISTS(SELECT 1 FROM codocentes WHERE despliegue=d.id AND persona=?2),
        d.categoria=?3 AND NOT EXISTS(SELECT 1 FROM escritorios e JOIN personas q ON q.id=e.dueno WHERE e.despliegue=d.id AND q.categoria<>?3)
        FROM despliegues d WHERE borrando=0 AND EXISTS(SELECT 1 FROM despliegue_piezas WHERE despliegue=d.id AND plantilla=?1) ORDER BY d.nombre")?;
    let mut filas = consulta.query(params![c.camino[1], p.id, p.categoria])?;
    while let Some(r) = filas.next()? {
        if p.rol == Rol::Admin
            || r.get::<_, Option<bool>>(1)?.unwrap_or(false)
            || p.rol == Rol::Gestor && r.get::<_, bool>(2)?
        {
            nombres.push(r.get(0)?)
        } else {
            otros += 1
        }
    }
    Ok((nombres, otros))
}

fn usos(c: &mut Contexto<'_>, t: &Value, nombre: &str, detalle: bool) -> Result<Cambio, Error> {
    let id = c.camino[1];
    if !detalle && id == "debian13xfce" {
        return Ok(conflicto(
            "La plantilla de fábrica no se puede eliminar. Puedes ocultarla.",
        ));
    }
    let (donde, mut args) = c.persona.alcance("p");
    args.push(id.to_owned().into());
    let mut visibles = vec![];
    let (mut otros, mut tirados) = (0, 0);
    let sql=format!("SELECT e.id,e.nombre,e.dueno,e.estado,e.version,p.nombre dueno_nombre,p.grupo,p.categoria,({donde}) visible
        FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.plantilla=? ORDER BY p.grupo,p.nombre");
    for mut e in filas(c.bd, &sql, rusqlite::params_from_iter(args))? {
        if matches!(e["estado"].as_str(), Some("papelera" | "desechando")) {
            tirados += 1
        } else if e["visible"] == 1 {
            if let Some(obj) = e.as_object_mut() {
                obj.remove("visible");
                if detalle {
                    obj.remove("categoria");
                }
            }
            visibles.push(e)
        } else {
            otros += 1
        }
    }
    let (lista, ajenos) = despliegues(c)?;
    let categoria = t["categoria"].as_str().unwrap_or(&c.persona.categoria);
    if detalle {
        let iguales = c
            .bd
            .prepare("SELECT nombre FROM plantillas WHERE volumen=? AND id<>? AND estado='lista'")?
            .query_map(params![t["volumen"].as_str(), id], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?;
        return Ok(Cambio::json(
            StatusCode::OK,
            json!({"compartido":permisos::compartido_con(c.bd,"plantilla",id)?,"escritorios":visibles,
            "otros":otros,"papelera":tirados,"despliegues":lista,"despliegues_otros":ajenos,"iguales":iguales,"ocupado":0,"capacidad":0,
            "dueno_nombre":t["dueno_nombre"],"horas":papelera::horas(c.bd,categoria)?}),
            None,
        ));
    }
    if otros > 0 {
        return Ok(conflicto(&format!(
            "La usan {otros} escritorios de personas que no gestionas."
        )));
    }
    let n = visibles.len();
    let confirmado = |campo: &str, n: usize| {
        c.datos
            .get(campo)
            .map_or(n == 0, |v| v.as_u64() == Some(n as u64))
    };
    if !confirmado("arrastrar", n) {
        return Ok(conflicto(
            "Hay escritorios que usan esta plantilla. Revisa cuáles y vuelve a intentarlo.",
        ));
    }
    if ajenos > 0 {
        return Ok(conflicto(&if ajenos == 1 {
            "La necesita 1 despliegue de otra persona. Puedes ocultarla.".into()
        } else {
            format!("La necesitan {ajenos} despliegues de otras personas. Puedes ocultarla.")
        }));
    }
    if !confirmado("despliegues", lista.len()) {
        if lista.is_empty() {
            return Ok(conflicto(
                "Ya no la usa ningún despliegue. Vuelve a intentarlo.",
            ));
        }
        let sujeto = if lista.len() == 1 {
            "La usa el despliegue"
        } else {
            "La usan los despliegues"
        };
        let nombres = lista
            .iter()
            .take(5)
            .map(|s| format!("«{s}»"))
            .collect::<Vec<_>>()
            .join(", ");
        let fin = if c.datos.get("despliegues") == Some(&Value::Null) {
            "Quítala antes de ahí."
        } else {
            "Revisa cuáles y vuelve a intentarlo."
        };
        return Ok(conflicto(&format!(
            "{sujeto} {nombres}: sin ella no podrán dar más escritorios. {fin}"
        )));
    }
    for e in &visibles {
        if let Some(f) = escritorios::ocupado(e["estado"].as_str().ok_or("Falta estado")?) {
            return Ok(f);
        }
        if let Some(f) = escritorios::examen(c, e["id"].as_str().ok_or("Falta escritorio")?)? {
            return Ok(f);
        }
    }
    papelera::tirar(
        c,
        id,
        nombre,
        t["dueno"].as_i64(),
        categoria,
        papelera::Baja::Plantilla,
    )?;
    c.bd.execute("UPDATE plantillas SET estado='papelera' WHERE id=?", [id])?;
    for e in visibles {
        let i = e["id"].as_str().ok_or("Falta escritorio")?;
        papelera::tirar(
            c,
            i,
            e["nombre"].as_str().ok_or("Falta nombre")?,
            e["dueno"].as_i64(),
            e["categoria"].as_str().ok_or("Falta categoría")?,
            papelera::Baja::ConPlantilla(id),
        )?;
        escritorios::llevar(c.bd, c.motor, i, c.ahora)?;
    }
    let mas = if n == 0 {
        String::new()
    } else {
        format!(" y {n} escritorios")
    };
    Ok(Cambio::bien(&format!(
        "Elimina la plantilla «{nombre}»{mas}"
    )))
}
