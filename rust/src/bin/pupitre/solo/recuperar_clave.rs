//! Pone una contraseña con una ficha de recuperación ya emitida.
use super::*;
use rusqlite::OptionalExtension;
use sesion::consultas::{explicar, politica};

const CADUCADA: &str = "El enlace ya no vale. Pide otro.";

#[derive(PartialEq)]
struct Cuenta {
    id: i64,
    usuario: String,
    activa: bool,
    clave: String,
    normas: Value,
    anteriores: Vec<String>,
}

fn cuenta(bd: &Connection, ficha: &str, ahora: f64) -> Result<Option<Cuenta>, Error> {
    let fila = bd
        .query_row(
            "SELECT p.id,p.usuario,p.activa,p.clave,p.categoria,p.rol FROM fichas f
         JOIN personas p ON p.id=f.persona
         WHERE f.huella=? AND f.tipo='clave' AND f.caduca>?",
            params![ficha, ahora],
            |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, bool>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, String>(5)?,
                ))
            },
        )
        .optional()?;
    let Some((id, usuario, activa, clave, categoria, rol)) = fila else {
        return Ok(None);
    };
    let normas = politica(bd, &categoria, Some(&rol))?;
    let ultimas = normas["ultimas"]
        .as_i64()
        .filter(|n| (0..=10).contains(n))
        .ok_or("Historial de contraseñas no válido.")?;
    let mut anteriores = Vec::new();
    if ultimas > 0 {
        anteriores.push(clave.clone());
        anteriores.extend(
            bd.prepare("SELECT clave FROM claves_antes WHERE persona=? ORDER BY n DESC LIMIT ?")?
                .query_map(params![id, ultimas - 1], |r| r.get::<_, String>(0))?
                .collect::<Result<Vec<_>, _>>()?,
        );
    }
    Ok(Some(Cuenta {
        id,
        usuario,
        activa,
        clave,
        normas,
        anteriores,
    }))
}

fn enlace_malo(freno: &mut freno::Freno, ip: std::net::IpAddr) -> Respuesta {
    let marca = format!("ip:ficha:{ip}");
    let espera = freno.espera(&[&marca]);
    if espera > 0 {
        return error(
            StatusCode::TOO_MANY_REQUESTS,
            &format!("Demasiados intentos. Espera {espera} segundos."),
        );
    }
    freno.fallo(&[&marca]);
    error(StatusCode::GONE, CADUCADA)
}

impl PortalSolo {
    pub(super) fn recuperar_poner(
        &self,
        d: &Value,
        ip: std::net::IpAddr,
    ) -> Result<Respuesta, Error> {
        let Some(ficha) = d["ficha"]
            .as_str()
            .filter(|f| f.chars().take(200).count() < 200)
        else {
            return Ok(enlace_malo(&mut self.estado()?.freno, ip));
        };
        let ficha = sesion::sha256(&format!("clave:{ficha}"));
        let anterior = {
            let mut e = self.estado()?;
            let Some(p) = cuenta(&e.bd.0, &ficha, entrada::ahora()?)? else {
                return Ok(enlace_malo(&mut e.freno, ip));
            };
            p
        };
        let mal = |m| Ok(error(StatusCode::BAD_REQUEST, m));
        let nueva = d["nueva"].as_str().unwrap_or_default();
        if !(10..=200).contains(&nueva.chars().count()) {
            return mal("La contraseña debe tener al menos 10 caracteres.");
        }
        if !claves::cumple(&anterior.normas, &anterior.usuario, nueva) {
            return mal(&format!(
                "Esa contraseña no vale. {}",
                explicar(&anterior.normas)
            ));
        }
        for clave in &anterior.anteriores {
            if clave != "externa$$" && claves::coincide(nueva, clave)? {
                return mal("Esa contraseña ya la has usado. Elige una distinta.");
            }
        }
        // El cálculo de scrypt no retiene el bloqueo de la base.
        let nueva = if anterior.activa && anterior.clave != "externa$$" {
            Some(claves::cifrar(nueva)?)
        } else {
            None
        };
        self.estado()?.bd.a_la_vez(|bd| {
            let ahora = entrada::ahora()?;
            if cuenta(bd, &ficha, ahora)?.as_ref() != Some(&anterior) {
                return Ok(error(StatusCode::GONE, CADUCADA));
            }
            bd.execute("DELETE FROM fichas WHERE huella=?", [&ficha])?;
            let Some(nueva) = nueva else {
                return Ok(error(StatusCode::GONE, CADUCADA));
            };
            personas::cambiar(bd, anterior.id, &nueva, ahora, false)?;
            // La actualización de la clave revoca las claves API y fichas con el disparador del esquema.
            entrada::apuntar(bd, anterior.id, ahora, "Recupera su contraseña por correo")?;
            Ok(sesion::json_respuesta(
                StatusCode::OK,
                json!({"usuario":anterior.usuario}),
            ))
        })
    }
}
