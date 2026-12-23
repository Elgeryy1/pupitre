//! Identidad por clave de API, separada de las sesiones del navegador.
use super::*;
use hyper::HeaderMap;
use rusqlite::OptionalExtension;
use sesion::consultas::{explicar, filas, politica};

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub(super) enum Permiso {
    Lectura,
    Asistente,
    Todo,
}

impl Permiso {
    pub(super) fn de(texto: &str) -> Option<Self> {
        match texto {
            "lectura" => Some(Self::Lectura),
            "asistente" => Some(Self::Asistente),
            "todo" => Some(Self::Todo),
            _ => None,
        }
    }
}

pub(super) struct Portador {
    pub(super) persona: Persona,
    pub(super) permiso: Permiso,
    cambiar: i64,
    condiciones: i64,
}

impl Portador {
    pub(super) fn pendiente(&self, bd: &Connection) -> Result<bool, Error> {
        if self.persona.rol == Rol::Admin {
            return Ok(false);
        }
        let c = sesion::ajuste(bd, "condiciones")?;
        Ok(c["activas"] == true
            && self.condiciones < c["version"].as_i64().ok_or("Versión no válida.")?)
    }

    fn bloqueo(&self, bd: &Connection) -> Result<Option<String>, Error> {
        if self.persona.rol == Rol::Admin {
            return Ok(None);
        }
        sesion::mantenimiento(bd, &self.persona.categoria)
    }
}

pub(super) fn ficha(h: &HeaderMap) -> Option<&str> {
    let valor = h.get(header::AUTHORIZATION)?.to_str().ok()?;
    valor
        .get(..7)
        .is_some_and(|s| s.eq_ignore_ascii_case("bearer "))
        .then(|| valor[7..].trim())
}

pub(super) fn resolver(
    bd: &Connection,
    ficha: &str,
    ahora: f64,
) -> Result<Option<Portador>, Error> {
    if !ficha.starts_with("pup_") || ficha.chars().count() > 100 {
        return Ok(None);
    }
    let huella = sesion::sha256(&format!("api:{ficha}"));
    let Some((id, permiso, persona, rol, categoria, cambiar, condiciones)) = bd
        .query_row(
            "SELECT k.id,k.permiso,p.id,p.rol,p.categoria,p.cambiar,p.condiciones
             FROM claves_api k JOIN personas p ON p.id=k.persona
             WHERE k.huella=? AND k.caduca>? AND p.activa=1
             AND p.rol IN ('docente','gestor','admin')",
            params![huella, ahora],
            |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get(2)?,
                    r.get::<_, String>(3)?,
                    r.get(4)?,
                    r.get(5)?,
                    r.get(6)?,
                ))
            },
        )
        .optional()?
    else {
        return Ok(None);
    };
    let Some(permiso) = Permiso::de(&permiso) else {
        return Ok(None);
    };
    let persona = Persona {
        id: persona,
        rol: serde_json::from_value(json!(rol))?,
        categoria,
    };
    bd.execute(
        "UPDATE claves_api SET usada=?1 WHERE id=?2 AND COALESCE(usada,0)<?1-60",
        params![ahora, id],
    )?;
    Ok(Some(Portador {
        persona,
        permiso,
        cambiar,
        condiciones,
    }))
}

pub(super) fn autorizar(
    bd: &Connection,
    portador: Option<&Portador>,
    rol: Rol,
    minimo: Permiso,
    previa: bool,
    personal: bool,
) -> Result<Option<Respuesta>, Error> {
    let Some(k) = portador else {
        return Ok(Some(error(
            StatusCode::UNAUTHORIZED,
            "Entra con tu cuenta.",
        )));
    };
    if let Some(aviso) = k.bloqueo(bd)? {
        return Ok(Some(error(StatusCode::SERVICE_UNAVAILABLE, &aviso)));
    }
    let aviso = if k.permiso < minimo {
        "Esta clave de API no permite hacer eso. Hazlo en el portal o usa una clave con más permiso."
    } else if k.cambiar != 0 {
        "Cambia antes tu contraseña."
    } else if !previa && k.pendiente(bd)? {
        return Ok(Some(sesion::json_respuesta(
            StatusCode::FORBIDDEN,
            json!({
                "error": "Hay algo que debes aceptar en el portal antes de seguir.",
                "pendiente": "condiciones"
            }),
        )));
    } else if !k.persona.al_menos(rol) {
        "No tienes permiso."
    } else if personal {
        "Esto solo se puede hacer desde el portal, no con una clave de API."
    } else {
        return Ok(None);
    };
    Ok(Some(error(StatusCode::FORBIDDEN, aviso)))
}

pub(super) fn yo(bd: &Connection, portador: Option<&Portador>) -> Result<Respuesta, Error> {
    let configurado: bool = bd.query_row(
        "SELECT EXISTS(SELECT 1 FROM personas WHERE rol='admin')",
        [],
        |r| r.get(0),
    )?;
    let mut res = json!({"configurado":configurado,"persona":null,"pendiente":null});
    if let Some(k) = portador
        && k.bloqueo(bd)?.is_none()
    {
        let mut p = filas(
            bd,
            "SELECT id,usuario,nombre,grupo,rol,categoria,cambiar,activa,motivo_clave
             FROM personas WHERE id=?",
            [k.persona.id],
        )?
        .pop()
        .ok_or("Falta la persona.")?;
        let pol = politica(bd, &k.persona.categoria, p["rol"].as_str())?;
        let motivo = p.as_object_mut().and_then(|o| o.remove("motivo_clave"));
        p["suplente"] = Value::Null;
        p["motivo"] = match (k.cambiar != 0, motivo.as_ref().and_then(Value::as_str)) {
            (true, Some("pedida")) => json!("Te han pedido que elijas una contraseña nueva."),
            (true, Some("caducada")) => json!(format!(
                "En tu centro la contraseña se cambia cada {} días.",
                pol["dias"]
            )),
            _ => json!(""),
        };
        res["persona"] = p;
        res["politica"] = json!(explicar(&pol));
        if k.pendiente(bd)? {
            res["pendiente"] = json!("condiciones");
        }
    }
    Ok(sesion::json_respuesta(StatusCode::OK, res))
}

#[test]
fn esquema_bearer() {
    let mut h = HeaderMap::new();
    assert_eq!(ficha(&h), None);
    for (valor, esperada) in [
        ("Bearer ", Some("")),
        ("bEaReR  pup_prueba ", Some("pup_prueba")),
        ("Basic prueba", None),
        ("Bearer", None),
    ] {
        h.insert(header::AUTHORIZATION, HeaderValue::from_static(valor));
        assert_eq!(ficha(&h), esperada);
    }
}
