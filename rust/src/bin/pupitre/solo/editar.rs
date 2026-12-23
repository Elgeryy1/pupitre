use super::*;
use personas::{conflicto, cupo, mal};
use rusqlite::OptionalExtension;
use sesion::consultas::nombres;

pub(super) fn trasladar(bd: &Connection, p: &Persona, nueva: &str) -> Result<(), Error> {
    let id = p.id;
    let cat = &p.categoria;
    for tabla in ["secundarios", "docencia", "docencia_externa"] {
        bd.execute(&format!("DELETE FROM {tabla} WHERE persona=?"), [id])?;
    }
    bd.execute(
        "DELETE FROM compartido WHERE con='persona' AND valor=?",
        [id.to_string()],
    )?;
    bd.execute(
        "UPDATE reservas SET categoria=? WHERE persona=? AND ambito='escritorio'",
        params![nueva, id],
    )?;
    bd.execute("UPDATE escritorios SET despliegue=NULL,pieza=NULL WHERE dueno=? AND despliegue IN(SELECT id FROM despliegues WHERE categoria=?)",params![id,cat])?;
    bd.execute("DELETE FROM despliegue_para WHERE con IN('persona','sin') AND valor=? AND despliegue IN(SELECT id FROM despliegues WHERE categoria=?)",params![id.to_string(),cat])?;
    bd.execute("DELETE FROM codocentes WHERE persona=?", [id])?;
    if p.rol != Rol::Admin {
        bd.execute(
            "UPDATE despliegues SET dueno=NULL WHERE dueno=? AND categoria<>?",
            params![id, nueva],
        )?;
        bd.execute("UPDATE tareas SET autor=NULL WHERE autor=?", [id])?;
        for (tipo, tabla) in [("plantilla", "plantillas"), ("medio", "medios")] {
            bd.execute(&format!("DELETE FROM compartido WHERE tipo=?1 AND objeto IN(SELECT id FROM {tabla} WHERE dueno=?2)
                AND (con='categoria' AND valor=?3 OR con='grupo' AND substr(valor,1,length(?3)+1)=?3||'/'
                OR con='persona' AND valor IN(SELECT CAST(id AS TEXT) FROM personas WHERE categoria=?3))"),params![tipo,id,cat])?;
        }
        bd.execute(
            "UPDATE practica_repartos SET autor=NULL WHERE autor=?",
            [id],
        )?;
        let relevo:Option<i64>=bd.query_row("SELECT id FROM personas WHERE id<>? AND activa=1 AND (rol='admin' OR rol='gestor' AND categoria=?) ORDER BY rol='admin',id LIMIT 1",params![id,cat],|r|r.get(0)).optional()?;
        if let Some(q) = relevo {
            bd.execute(
                "UPDATE redes SET dueno=? WHERE dueno=? AND clase='grupo' AND categoria=?",
                params![q, id, cat],
            )?;
            for tabla in ["reservas", "horarios"] {
                bd.execute(&format!("UPDATE {tabla} SET persona=?1 WHERE persona=?2 AND ambito='grupo' AND substr(objeto,1,length(?3)+1)=?3||'/'"),params![q,id,cat])?;
            }
        }
    }
    let mut consulta=bd.prepare("SELECT v.id FROM lti_identidades i JOIN lti_plataformas v ON v.id=i.plataforma WHERE i.persona=? AND v.categoria<>?")?;
    let plataformas = consulta
        .query_map(params![id, nueva], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for plataforma in plataformas {
        bd.execute("DELETE FROM lti_miembros WHERE persona=? AND curso IN(SELECT id FROM lti_cursos WHERE plataforma=?)",params![id,plataforma])?;
        for tabla in ["lti_puestos", "lti_identidades"] {
            bd.execute(
                &format!("DELETE FROM {tabla} WHERE persona=? AND plataforma=?"),
                params![id, plataforma],
            )?;
        }
    }
    Ok(())
}

fn suyos(bd: &Connection, tabla: &str, id: i64) -> rusqlite::Result<Vec<String>> {
    bd.prepare(&format!(
        "SELECT grupo FROM {tabla} WHERE persona=? ORDER BY grupo"
    ))?
    .query_map([id], |r| r.get(0))?
    .collect()
}

pub(super) fn grupo(valor: &Value, vacio: bool, lista: &[String]) -> Result<String, String> {
    let v = if valor.is_null()
        || valor == false
        || valor == 0
        || valor.as_array().is_some_and(Vec::is_empty)
        || valor.as_object().is_some_and(|o| o.is_empty())
    {
        json!("")
    } else {
        valor.clone()
    };
    if vacio && v.as_str().is_some_and(|s| s.trim().is_empty()) {
        return Ok(String::new());
    }
    claves::texto(&json!({"grupo":v}), "grupo", "el grupo", 30).map(|s| grupos::existente(lista, s))
}

pub(super) fn cuenta(
    c: &Contexto<'_>,
    p: Persona,
    usuario: String,
    nombre: String,
) -> Result<Cambio, Error> {
    let bd = c.bd;
    let d = c.datos;
    let id = p.id;
    if d.as_object().is_none_or(|o| {
        o.keys().any(|k| {
            !matches!(
                k.as_str(),
                "nombre" | "rol" | "categoria" | "grupo" | "activa" | "secundarios" | "docencia"
            )
        })
    }) {
        return Ok(mal("Petición no válida."));
    }
    if bd
        .prepare("SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?")?
        .exists([id.to_string()])?
    {
        return Ok(conflicto("Esa cuenta se está eliminando."));
    }
    let (anterior, activa): (String, bool) =
        bd.query_row("SELECT grupo,activa FROM personas WHERE id=?", [id], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })?;
    let mut cambios: Vec<String> = Vec::new();
    let nuevo = if d.get("nombre").is_some() {
        match claves::texto(d, "nombre", "el nombre", 60) {
            Ok(s) => s,
            Err(m) => return Ok(mal(&m)),
        }
    } else {
        nombre.clone()
    };
    if nuevo != nombre {
        cambios.push("nombre".into())
    }
    let mut rol = p.rol;
    if let Some(v) = d.get("rol").filter(|v| *v != p.rol.nombre()) {
        let Some(r) = serde_json::from_value::<Rol>(v.clone())
            .ok()
            .filter(|r| c.persona.rol == Rol::Admin || *r < c.persona.rol)
        else {
            return Ok(Cambio::fallo(
                StatusCode::FORBIDDEN,
                "No puedes dar ese tipo de cuenta.",
            ));
        };
        if r >= Rol::Gestor && sesion::permiso(c.bd, c.huella)?.is_some() {
            return Ok(Cambio::fallo(StatusCode::FORBIDDEN, personas::SIN_MANDO));
        }
        rol = r;
        cambios.push("tipo de cuenta".into());
    }
    let mut cat = p.categoria.as_str();
    if let Some(v) = d.get("categoria").filter(|v| *v != cat) {
        if c.persona.rol != Rol::Admin {
            return Ok(Cambio::fallo(
                StatusCode::FORBIDDEN,
                "Solo administración puede cambiar a alguien de categoría.",
            ));
        }
        cat = v.as_str().unwrap_or_default();
        if let Some(f) = grupos::comprobar(c, cat)? {
            return Ok(f);
        }
        cambios.push("categoría".into());
    }
    let otra = cat != p.categoria;
    let g = if let Some(v) = d.get("grupo") {
        match grupo(v, true, &nombres(bd, cat)?) {
            Ok(s) => s,
            Err(m) => return Ok(mal(&m)),
        }
    } else if otra {
        String::new()
    } else {
        anterior.clone()
    };
    if g != anterior {
        cambios.push("grupo".into())
    }
    let activa_nueva = match d.get("activa") {
        None => activa,
        Some(Value::Bool(b)) => *b,
        _ => return Ok(mal("Revisa si la cuenta está activa.")),
    };
    if activa_nueva != activa {
        cambios.push(
            if activa_nueva {
                "activa"
            } else {
                "desactivada"
            }
            .into(),
        )
    }
    let tablas = [
        ("secundarios", "otros grupos"),
        ("docencia", "grupos que lleva"),
    ];
    let antes = [suyos(bd, "secundarios", id)?, suyos(bd, "docencia", id)?];
    if (otra || anterior != g)
        && let Some(f) = cupo(bd, cat, &g, 1, !otra)?
    {
        return Ok(conflicto(&f));
    }
    bd.execute(
        "UPDATE personas SET nombre=?,rol=?,categoria=?,grupo=?,activa=? WHERE id=?",
        params![nuevo, rol.nombre(), cat, g, activa_nueva, id],
    )?;
    if otra {
        trasladar(bd, &p, cat)?
    }
    for ((tabla, que), previos) in tablas.into_iter().zip(antes) {
        if tabla == "docencia" && rol != Rol::Docente {
            bd.execute("DELETE FROM docencia WHERE persona=?", [id])?;
        } else if let Some(v) = d.get(tabla) {
            let Some(lista) = v.as_array().filter(|l| l.len() <= 30) else {
                return Ok(mal("Revisa la lista."));
            };
            let conocidos = nombres(bd, cat)?;
            bd.execute(&format!("DELETE FROM {tabla} WHERE persona=?"), [id])?;
            for x in lista {
                let s = match grupo(x, false, &conocidos) {
                    Ok(s) => s,
                    Err(m) => return Ok(mal(&m)),
                };
                if tabla != "secundarios" || s != g {
                    bd.execute(
                        &format!("INSERT OR IGNORE INTO {tabla} VALUES(?,?)"),
                        params![id, s],
                    )?;
                }
            }
        } else if tabla == "secundarios" {
            bd.execute(
                "DELETE FROM secundarios WHERE persona=? AND grupo=?",
                params![id, g],
            )?;
        }
        let lista = suyos(bd, tabla, id)?;
        if lista != previos {
            cambios.push(format!(
                "{que} {}",
                if lista.is_empty() {
                    "ninguno".to_string()
                } else {
                    lista.join(", ")
                }
            ))
        }
    }
    if !activa_nueva {
        bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
    }
    let mut mensaje = format!("Edita la cuenta {usuario}");
    if !cambios.is_empty() {
        mensaje.push_str(": ");
        mensaje.push_str(&cambios.join(", "));
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true}),
        Some(mensaje),
    ))
}
