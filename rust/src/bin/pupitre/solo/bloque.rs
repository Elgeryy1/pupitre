use super::*;
use personas::{cupo, mal};
use rusqlite::OptionalExtension;
use sesion::consultas::nombres;

pub(super) fn ids(d: &Value) -> Option<Vec<i64>> {
    let mut vistos = std::collections::HashSet::new();
    Some(
        d["ids"]
            .as_array()
            .filter(|l| l.len() <= 500)?
            .iter()
            .filter_map(Value::as_i64)
            .filter(|i| vistos.insert(*i))
            .collect(),
    )
}

pub(super) fn cantidad(bd: &Connection, yo: &Persona, d: &Value) -> Result<usize, Error> {
    let mut n = 0;
    let mut roles = bd.prepare("SELECT rol,categoria FROM personas WHERE id=?")?;
    for id in ids(d).unwrap_or_default() {
        let Some((rol, categoria)) = roles
            .query_row([id], |r| Ok((r.get::<_, String>(0)?, r.get(1)?)))
            .optional()?
        else {
            continue;
        };
        let otra = Persona {
            id,
            categoria,
            rol: serde_json::from_value(json!(rol))?,
        };
        if yo.manda_sobre(bd, &otra)? {
            n += 1;
        }
    }
    Ok(n)
}

pub(super) fn aplicar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let Some(ids) = ids(d) else {
        return Ok(mal("Revisa la lista."));
    };
    let que = d["accion"].as_str().unwrap_or_default();
    let v = &d["valor"];
    let valor = v.as_str().unwrap_or("None");
    let texto = match que {
        "activar" => "Activa".into(),
        "desactivar" => "Desactiva".into(),
        "grupo" => format!("Pasa al grupo «{valor}» a"),
        "anadir" => format!("Añade el grupo secundario «{valor}» a"),
        "quitar" => format!("Quita el grupo secundario «{valor}» a"),
        "sesiones" => "Cierra las sesiones de".into(),
        "claves" => "Renueva la contraseña de".into(),
        "borrar" => "Elimina, con sus escritorios,".into(),
        _ => return Ok(mal("Acción desconocida.")),
    };
    if que == "claves" && sesion::permiso(c.bd, c.huella)?.is_some() {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Las contraseñas solo se renuevan desde el portal, no con una clave de API.",
        ));
    }
    if c.persona.rol == Rol::Docente && !matches!(que, "claves" | "sesiones") {
        return Ok(Cambio::fallo(StatusCode::FORBIDDEN, "No tienes permiso."));
    }
    let bd = c.bd;
    let mut fallos = Vec::new();
    let mut claves = Vec::new();
    let mut hechos = 0;
    let mut cuentas=bd.prepare("SELECT usuario,nombre,rol,categoria,grupo,activa,clave='externa$$' FROM personas WHERE id=?")?;
    for id in ids {
        let fila = cuentas
            .query_row([id], |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, bool>(5)?,
                    r.get::<_, bool>(6)?,
                ))
            })
            .optional()?;
        let denegada =
            |nombre: &str| json!({"nombre":nombre,"error":"No puedes cambiar esta cuenta."});
        let Some((usuario, nombre, rol, categoria, g, activa, externa)) = fila else {
            fallos.push(denegada("Una cuenta"));
            continue;
        };
        let otra = Persona {
            id,
            categoria,
            rol: serde_json::from_value(json!(rol))?,
        };
        if !c.persona.manda_sobre(bd, &otra)? {
            fallos.push(denegada(if c.persona.alcanza(bd, id)? {
                &nombre
            } else {
                "Una cuenta"
            }));
            continue;
        }
        let fallo = |m: &str| json!({"nombre":nombre,"error":m});
        let cat = &otra.categoria;
        if matches!(que, "activar" | "desactivar" | "grupo")
            && bd
                .prepare("SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?")?
                .exists([id.to_string()])?
        {
            fallos.push(fallo("Esa cuenta se está eliminando."));
            continue;
        }
        match que {
            "borrar" => despedir::marcar(bd, id, c.persona.id)?,
            "claves" => {
                if externa && bd.prepare("SELECT 1 FROM identidades i JOIN proveedores v ON v.id=i.proveedor WHERE i.persona=? AND v.activo=1")?.exists([id])?{
                    fallos.push(fallo(&format!("{nombre} entra con una cuenta externa. Su contraseña se cambia donde se la dieron.")));continue
                }
                let Some(t) = c.temporales.get(claves.len()) else {
                    return Ok(personas::conflicto(
                        "Han cambiado las cuentas. Vuelve a intentarlo.",
                    ));
                };
                personas::cambiar(bd, id, &t.guardada, c.ahora, true)?;
                claves.push(json!({"nombre":nombre,"usuario":usuario,"grupo":g,"clave":t.clave}));
            }
            "sesiones" => {
                bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
            }
            _ => {
                let nuevo = if matches!(que, "activar" | "desactivar") {
                    g.clone()
                } else {
                    match editar::grupo(v, que == "grupo", &nombres(bd, cat)?) {
                        Ok(s) => s,
                        Err(m) => {
                            fallos.push(fallo(&m));
                            continue;
                        }
                    }
                };
                if matches!(que, "anadir" | "quitar") {
                    if nuevo != g {
                        bd.execute(
                            if que == "anadir" {
                                "INSERT OR IGNORE INTO secundarios VALUES(?,?)"
                            } else {
                                "DELETE FROM secundarios WHERE persona=? AND grupo=?"
                            },
                            params![id, nuevo],
                        )?;
                    }
                } else {
                    if nuevo != g
                        && let Some(m) = cupo(bd, cat, &nuevo, 1, true)?
                    {
                        fallos.push(fallo(&m));
                        continue;
                    }
                    let activa = if que == "grupo" {
                        activa
                    } else {
                        que == "activar"
                    };
                    bd.execute(
                        "UPDATE personas SET grupo=?,activa=? WHERE id=?",
                        params![nuevo, activa, id],
                    )?;
                    bd.execute(
                        "DELETE FROM secundarios WHERE persona=? AND grupo=?",
                        params![id, nuevo],
                    )?;
                    if otra.rol != Rol::Docente {
                        bd.execute("DELETE FROM docencia WHERE persona=?", [id])?;
                    }
                    if !activa {
                        bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
                    }
                }
            }
        }
        hechos += 1;
    }
    let cuentas = if hechos == 1 { "cuenta" } else { "cuentas" };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":hechos,"fallos":fallos,"claves":claves}),
        (hechos > 0).then(|| format!("{texto} {hechos} {cuentas}")),
    ))
}
