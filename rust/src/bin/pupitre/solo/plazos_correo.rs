//! Aplazamiento de correo y confirmación de fichas de un solo uso.
use super::*;
use rusqlite::OptionalExtension;

const DIA: f64 = 86_400.0;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    (m == Method::POST && camino == ["acceso", "cuenta", "correo", "luego"])
        .then(|| Ruta::nueva(Rol::Alumno, luego).en_persona())
}

fn luego(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let pedido: Option<f64> = c.bd.query_row(
        "SELECT correo_pedido FROM personas WHERE id=?",
        [c.persona.id],
        |r| r.get(0),
    )?;
    if pedido.is_some_and(|t| t != 0.0 && c.ahora > t + 7.0 * DIA) {
        return Ok(personas::conflicto(
            "Ya no se puede dejar para luego. Si no te llega el enlace, pide a tu docente que ponga tu correo.",
        ));
    }
    c.bd.execute(
        "UPDATE personas SET correo_luego=? WHERE id=?",
        params![c.ahora + DIA / 2.0, c.persona.id],
    )?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

impl PortalSolo {
    pub(super) fn confirmar_correo(
        &self,
        datos: &Value,
        ip: std::net::IpAddr,
    ) -> Result<Respuesta, Error> {
        let mut estado = self.estado()?;
        if let Some(ficha) = datos["ficha"]
            .as_str()
            .filter(|f| f.chars().take(200).count() < 200)
        {
            let huella = sesion::sha256(&format!("correo:{ficha}"));
            let ahora = entrada::ahora()?;
            if estado.bd.a_la_vez(|bd| confirmar(bd, &huella, ahora))? {
                return Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true})));
            }
        }
        // Los enlaces válidos funcionan aunque se hayan frenado intentos fallidos.
        let marca = format!("ip:ficha:{ip}");
        let espera = estado.freno.espera(&[&marca]);
        if espera > 0 {
            return Ok(error(
                StatusCode::TOO_MANY_REQUESTS,
                &format!("Demasiados intentos. Espera {espera} segundos."),
            ));
        }
        estado.freno.fallo(&[&marca]);
        Ok(error(
            StatusCode::GONE,
            "El enlace ya no vale. Vuelve a escribir tu correo en «Mi cuenta».",
        ))
    }
}

fn confirmar(bd: &Connection, huella: &str, ahora: f64) -> Result<bool, Error> {
    let Some((persona, correo)): Option<(i64, String)> = bd
        .query_row(
            "SELECT p.id,json_extract(f.datos,'$.correo') FROM fichas f
             JOIN personas p ON p.id=f.persona
             WHERE f.huella=? AND f.tipo='correo' AND f.caduca>?",
            params![huella, ahora],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?
    else {
        return Ok(false);
    };
    // Con el correo nuevo, lo enviado al de antes para recuperar la contraseña deja de valer.
    bd.execute(
        "DELETE FROM fichas WHERE huella=? OR persona=? AND tipo='clave'",
        params![huella, persona],
    )?;
    bd.execute(
        "UPDATE personas SET correo=? WHERE id=?",
        params![correo, persona],
    )?;
    bd.execute(
        "INSERT INTO registro(cuando,quien,que,persona,rol,categoria)
         SELECT ?1,usuario,'Confirma su correo',id,rol,categoria FROM personas WHERE id=?2",
        params![ahora, persona],
    )?;
    Ok(true)
}
