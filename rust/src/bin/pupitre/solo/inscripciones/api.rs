//! Claves de API. La clave entera solo sale en la respuesta que la crea: en la base queda su huella.
use super::*;
use base64ct::{Base64UrlUnpadded, Encoding};

impl PortalSolo {
    pub(in super::super) fn clave_api(&self, d: &Value, huella: &str) -> Result<Respuesta, Error> {
        let autorizar = |bd: &Connection, t| -> Result<Result<i64, Respuesta>, Error> {
            Ok(
                match sesion::autorizar(bd, huella, t, Rol::Docente, false, true)? {
                    Ok((c, _)) => Ok(c.persona.id),
                    Err(r) => Err(r.unwrap_or_else(pendiente)),
                },
            )
        };
        let no = |m: &str| Ok(error(StatusCode::BAD_REQUEST, m));
        let (nombre, dias, permiso, guardada, marca) = {
            let e = self.estado()?;
            let (bd, t) = (&e.bd.0, entrada::ahora()?);
            let id = match autorizar(bd, t)? {
                Ok(id) => id,
                Err(r) => return Ok(r),
            };
            let datos = texto(d, "nombre", "el nombre", 40)
                .and_then(|n| Ok((n, entero(d, "dias", "los días", 365)?)));
            let (nombre, dias) = match datos {
                Ok(v) => v,
                Err(m) => return no(&m),
            };
            let permiso = match d.get("permiso") {
                None => "lectura", // si no se dice, lo mínimo
                Some(v) => match v.as_str() {
                    Some(s @ ("lectura" | "asistente" | "todo")) => s,
                    _ => return no("Elige qué puede hacer la clave."),
                },
            };
            let (usuario, guardada, abierta): (String, String, Option<f64>) = bd.query_row(
                "SELECT usuario,clave,(SELECT abierta FROM plazos WHERE huella=?) FROM personas WHERE id=?",
                params![huella, id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )?;
            let marca = format!("clave:{usuario}");
            if guardada == "externa$$" {
                // Sin contraseña propia, vale haber entrado hace menos de diez minutos.
                if !abierta.is_some_and(|a| a != 0. && (0. ..=600.).contains(&(t - a))) {
                    return Ok(error(
                        StatusCode::FORBIDDEN,
                        "Para confirmar que eres tú, sal, vuelve a entrar y repítelo antes de diez minutos.",
                    ));
                }
            } else {
                let falta = e.freno.espera(&[&marca]);
                if falta > 0 {
                    return Ok(error(
                        StatusCode::TOO_MANY_REQUESTS,
                        &format!("Demasiados intentos. Espera {falta} segundos."),
                    ));
                }
            }
            (nombre, dias, permiso, guardada, marca)
        };
        let con_clave = guardada != "externa$$";
        let valida = !con_clave
            || match d["clave"].as_str() {
                Some(s) => claves::coincide(&s.chars().take(1024).collect::<String>(), &guardada)?,
                None => false,
            };
        let mut e = self.estado()?;
        if !valida {
            e.freno.fallo(&[&marca]);
            return Ok(error(
                StatusCode::FORBIDDEN,
                "La contraseña no es correcta.",
            ));
        }
        if con_clave {
            e.freno.olvidar(&marca);
        }
        e.bd.a_la_vez(|bd| {
            let t = entrada::ahora()?;
            let id = match autorizar(bd, t)? {
                Ok(id) => id,
                Err(r) => return Ok(r),
            };
            let (igual, ya): (bool, i64) = bd.query_row(
                "SELECT clave=?,(SELECT count(*) FROM claves_api WHERE persona=p.id AND caduca>?) FROM personas p WHERE id=?",
                params![guardada, t, id],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )?;
            if !igual {
                return Ok(error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta."));
            }
            if ya >= 10 {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Ya tienes diez claves. Anula alguna antes.",
                ));
            }
            let ficha = format!(
                "pup_{}",
                Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>())
            );
            let fin = &ficha[ficha.len() - 4..];
            bd.execute("INSERT INTO claves_api(huella,nombre,final,permiso,persona,creado,caduca) VALUES(?,?,?,?,?,?,?)",
                params![sesion::sha256(&format!("api:{ficha}")),nombre,fin,permiso,id,t,t+(dias*86400) as f64])?;
            entrada::apuntar(
                bd,
                id,
                t,
                &format!("Crea la clave de API «{nombre}» (…{fin}), permiso «{permiso}»"),
            )?;
            Ok(sesion::json_respuesta(
                StatusCode::CREATED,
                json!({"clave":ficha}),
            ))
        })
    }
}

pub(super) fn borrar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id: i64 = c.camino[2].parse()?;
    let nombre: Option<String> =
        c.bd.query_row(
            "DELETE FROM claves_api WHERE id=? AND persona=? RETURNING nombre",
            params![id, c.persona.id],
            |r| r.get(0),
        )
        .optional()?;
    Ok(match nombre {
        Some(n) => Cambio::bien(&format!("Anula la clave de API «{n}»")),
        None => Cambio::fallo(StatusCode::NOT_FOUND, "Esa clave no existe."),
    })
}
