//! Emite fichas de recuperación sin revelar qué cuentas existen.
use super::*;
use base64ct::{Base64UrlUnpadded, Encoding};
use rusqlite::OptionalExtension;
use std::net::IpAddr;

struct Aviso {
    correo: Value,
    clave: Option<String>,
    destino: String,
    texto: String,
}

impl PortalSolo {
    pub(super) fn solicitar_recuperacion(
        self: &Arc<Self>,
        datos: Option<Value>,
        ip: IpAddr,
    ) -> Result<Respuesta, Error> {
        let Some(datos) = datos else {
            return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
        };
        let cuenta = match datos.get("cuenta") {
            Some(Value::String(s)) => s.clone(),
            Some(Value::Number(n)) => n.to_string(),
            Some(Value::Bool(true)) => "True".into(),
            Some(Value::Bool(false)) => "False".into(),
            Some(Value::Null) => "None".into(),
            _ => String::new(),
        };
        let cuenta: String = cuenta
            .trim_matches(|ch: char| ch.is_whitespace() || matches!(ch, '\u{001c}'..='\u{001f}'))
            .chars()
            .take(254)
            .collect();
        {
            let mut e = self.estado()?;
            if !sesion::consultas::hay_correo(&e.bd.0)? {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Este portal no envía correos. Pide una contraseña nueva a tu docente.",
                ));
            }
            let marca = format!("ip:recuperar:{ip}");
            let espera = e.freno.espera(&[&marca]);
            if espera > 0 {
                return Ok(error(
                    StatusCode::TOO_MANY_REQUESTS,
                    &format!("Demasiados intentos. Espera {espera} segundos."),
                ));
            }
            e.freno.fallo(&[&marca]);
        }
        let Ok(plaza) = self.cola_recuperacion.clone().try_acquire_owned() else {
            return Ok(error(
                StatusCode::TOO_MANY_REQUESTS,
                "Demasiados intentos a la vez. Espera un momento.",
            ));
        };
        let portal = self.clone();
        tokio::spawn(async move {
            let Ok(turno) = portal.turno_recuperacion.clone().acquire_owned().await else {
                return;
            };
            if !matches!(
                tokio::task::spawn_blocking(move || {
                    let _permisos = (plaza, turno);
                    portal.enviar_recuperaciones(&cuenta)
                })
                .await,
                Ok(Ok(()))
            ) {
                eprintln!("No se ha podido enviar un correo de recuperación.");
            }
        });
        Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true})))
    }

    fn enviar_recuperaciones(&self, cuenta: &str) -> Result<(), Error> {
        if cuenta.is_empty() {
            return Ok(());
        }
        let cuentas = {
            let e = self.estado()?;
            e.bd.0
                .prepare(
                    "SELECT id FROM personas WHERE (usuario=?1 OR correo=?1 COLLATE NOCASE)
                 AND correo<>'' AND activa=1 AND clave<>'externa$$' ORDER BY id LIMIT 5",
                )?
                .query_map([cuenta], |r| r.get::<_, i64>(0))?
                .collect::<Result<Vec<_>, _>>()?
        };
        for id in cuentas {
            let aviso = {
                let mut e = self.estado()?;
                let Estado { bd, freno, .. } = &mut *e;
                let marca = format!("recuperar:{id}");
                if freno.espera(&[&marca]) > 0 {
                    continue;
                }
                let aviso = bd.a_la_vez(|bd| preparar(bd, id, cuenta))?;
                if aviso.is_some() {
                    freno.fallo(&[&marca]);
                }
                aviso
            };
            if let Some(aviso) = aviso {
                let resultado = correo_smtp::enviar(
                    &aviso.correo,
                    aviso.clave.as_deref(),
                    &aviso.destino,
                    "Contraseña nueva en Pupitre",
                    &aviso.texto,
                );
                self.resultado_correo(&resultado);
                resultado.map_err(|_| "No se ha podido enviar un correo de recuperación.")?;
            }
        }
        Ok(())
    }
}

fn preparar(bd: &Connection, id: i64, cuenta: &str) -> Result<Option<Aviso>, Error> {
    let fila = bd.query_row(
        "SELECT nombre,usuario,correo,rol FROM personas WHERE id=?2 AND
         (usuario=?1 OR correo=?1 COLLATE NOCASE) AND activa=1 AND correo<>'' AND clave<>'externa$$'",
        params![cuenta, id],
        |r| Ok((
            r.get::<_, String>(0)?, r.get::<_, String>(1)?,
            r.get::<_, String>(2)?, r.get::<_, String>(3)?,
        )),
    ).optional()?;
    let Some((nombre, usuario, destino, rol)) = fila else {
        return Ok(None);
    };
    if rol != "admin" && !claves::vacio(&sesion::ajuste(bd, "solo_externos")?) {
        return Ok(None);
    }
    let correo = sesion::ajuste(bd, "correo")?;
    let direccion = sesion::ajuste(bd, "direccion")?;
    let Some(base) = direccion.as_str().filter(|s| !s.is_empty()) else {
        return Ok(None);
    };
    if correo["servidor"].as_str().is_none_or(str::is_empty) {
        return Ok(None);
    }
    let clave = if correo["usuario"].as_str().is_some_and(|s| !s.is_empty()) {
        configuracion_acceso::secreto(bd, "correo")?
    } else {
        None
    };
    let ahora = entrada::ahora()?;
    let codigo = Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>());
    let huella = sesion::sha256(&format!("clave:{codigo}"));
    bd.execute(
        "DELETE FROM fichas WHERE caduca<? OR (tipo='clave' AND persona=?)",
        params![ahora, id],
    )?;
    bd.execute(
        "INSERT INTO fichas VALUES(?,'clave',?,'{}',?)",
        params![huella, id, ahora + 1800.],
    )?;
    let texto = format!(
        "Hola, {nombre}:\n\nPara poner otra contraseña a la cuenta «{usuario}», abre este enlace antes de 30 minutos. Solo sirve una vez.\n\n{base}/#recuperar/{codigo}\n\nSi no lo has pedido tú, no hagas nada: tu contraseña sigue siendo la misma."
    );
    Ok(Some(Aviso {
        correo,
        clave,
        destino,
        texto,
    }))
}
