use super::*;
use personas::{conflicto, mal};
use rusqlite::OptionalExtension;

fn maximo(k: &str, conjunto: bool) -> Option<u64> {
    Some(match k {
        "escritorios" | "marcha" | "plantillas" | "medios" | "despliegues" | "temporales" => 1000,
        "en_despliegue" | "gente_despliegue" if !conjunto => 1000,
        "personas" if conjunto => 10000,
        "ram" => 4 << 20,
        "cpu" => 4000,
        "disco" => 200000,
        _ => return None,
    })
}

pub(super) fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let ambito = d["ambito"].as_str().unwrap_or_default();
    let mut clave = match &d["clave"] {
        Value::String(s) => s.clone(),
        Value::Number(n) => n.to_string(),
        _ => String::new(),
    };
    let invalida = || mal("Revisa la cuota.");
    let de = match ambito {
        "persona" => {
            let id = if clave.len() < 13 && clave.bytes().all(|n| n.is_ascii_digit()) {
                clave.parse().unwrap_or(0)
            } else {
                0i64
            };
            let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa cuenta no existe.");
            let Some((usuario, rol, categoria)) =
                c.bd.query_row(
                    "SELECT usuario,rol,categoria FROM personas WHERE id=?",
                    [id],
                    |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get(2)?)),
                )
                .optional()?
            else {
                return Ok(oculta());
            };
            let otra = Persona {
                id,
                categoria,
                rol: serde_json::from_value(json!(rol))?,
            };
            if !c.persona.manda_sobre(c.bd, &otra)? {
                return Ok(oculta());
            }
            if otra.rol == Rol::Admin {
                return Ok(conflicto("Las cuentas de administración no tienen cuota."));
            }
            clave = id.to_string();
            usuario
        }
        "grupo" => {
            let (cat, g) = clave.split_once('/').unwrap_or((&clave, ""));
            let cat = if cat.is_empty() {
                &c.persona.categoria
            } else {
                cat
            };
            if let Some(f) = grupos::comprobar(c, cat)? {
                return Ok(f);
            }
            if !sesion::consultas::nombres(c.bd, cat)?
                .iter()
                .any(|s| s == g)
            {
                return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Ese grupo no existe."));
            }
            format!("«{g}»")
        }
        _ if c.persona.rol != Rol::Admin => {
            return Ok(Cambio::fallo(StatusCode::FORBIDDEN, "No tienes permiso."));
        }
        "categoria" => {
            if let Some(f) = grupos::comprobar(c, &clave)? {
                return Ok(f);
            }
            format!("la categoría {clave}")
        }
        "rol" if matches!(clave.as_str(), "docente" | "gestor" | "alumno") => {
            format!("todo el tipo {clave}")
        }
        _ => return Ok(invalida()),
    };
    if d.get("limite").is_some() && !matches!(ambito, "categoria" | "grupo") {
        return Ok(invalida());
    }
    for (tipo, valor) in [
        (ambito.to_owned(), Some(&d["cuota"])),
        (format!("limite-{ambito}"), d.get("limite")),
    ] {
        let Some(valor) = valor else { continue };
        let Some(campos) = valor.as_object() else {
            return Ok(invalida());
        };
        let conjunto = tipo != ambito;
        if campos.keys().any(|k| maximo(k, conjunto).is_none()) {
            return Ok(invalida());
        }
        for (k, v) in campos {
            if !v.is_null()
                && !v
                    .as_u64()
                    .is_some_and(|n| maximo(k, conjunto).is_some_and(|tope| n <= tope))
            {
                return Ok(mal("Cada máximo debe ser un número entero, sin pasarse."));
            }
        }
        if campos.is_empty() && tipo != "rol" {
            c.bd.execute(
                "DELETE FROM cuotas WHERE ambito=? AND clave=?",
                params![tipo, clave],
            )?;
        } else {
            c.bd.execute("INSERT INTO cuotas VALUES(?,?,?) ON CONFLICT(ambito,clave) DO UPDATE SET datos=excluded.datos",params![tipo,clave,valor.to_string()])?;
        }
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true}),
        Some(format!("Cambia la cuota de {de}")),
    ))
}
