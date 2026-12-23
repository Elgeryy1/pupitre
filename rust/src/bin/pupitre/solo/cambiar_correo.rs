//! Cambio del correo propio con una prueba de identidad y un enlace de un solo uso.
use super::*;
use base64ct::{Base64UrlUnpadded, Encoding};

struct Identidad {
    persona: i64,
    usuario: String,
    clave: String,
    abierta: Option<f64>,
}

impl Identidad {
    fn comprobar(&self, ahora: f64, freno: &freno::Freno) -> Option<Respuesta> {
        if self.clave == "externa$$" {
            if !self
                .abierta
                .is_some_and(|a| a != 0. && (0. ..=600.).contains(&(ahora - a)))
            {
                return Some(error(
                    StatusCode::FORBIDDEN,
                    "Para confirmar que eres tú, sal, vuelve a entrar y repítelo antes de diez minutos.",
                ));
            }
            return None;
        }
        espera(freno, &self.marca())
    }

    fn marca(&self) -> String {
        format!("clave:{}", self.usuario)
    }
}

struct Aviso {
    correo: Value,
    clave: Option<String>,
    huella: String,
    texto: String,
    obligatorio: bool,
}

impl PortalSolo {
    pub(super) fn cambiar_correo(&self, datos: &Value, huella: &str) -> Result<Respuesta, Error> {
        let (identidad, nuevo) = {
            let e = self.estado()?;
            let ahora = entrada::ahora()?;
            let identidad = match identificar(&e.bd.0, huella, ahora)? {
                Ok(i) => i,
                Err(r) => return Ok(r),
            };
            let Some(nuevo) = identidades_acceso::correo(&datos["correo"]) else {
                return Ok(error(
                    StatusCode::BAD_REQUEST,
                    "Revisa la dirección de correo.",
                ));
            };
            if let Some(r) = identidad.comprobar(ahora, &e.freno) {
                return Ok(r);
            }
            (identidad, nuevo)
        };
        let marca = identidad.marca();
        let con_clave = identidad.clave != "externa$$";
        if con_clave {
            let coincide = match datos["clave"].as_str() {
                Some(c) => {
                    claves::coincide(&c.chars().take(1024).collect::<String>(), &identidad.clave)?
                }
                None => false,
            };
            if !coincide {
                self.estado()?.freno.fallo(&[&marca]);
                return Ok(error(
                    StatusCode::FORBIDDEN,
                    "La contraseña no es correcta.",
                ));
            }
        }
        let aviso = {
            let mut e = self.estado()?;
            let Estado { bd, freno, .. } = &mut *e;
            match bd.a_la_vez(|bd| {
                let ahora = entrada::ahora()?;
                let actual = match identificar(bd, huella, ahora)? {
                    Ok(i) => i,
                    Err(r) => return Ok(Err(r)),
                };
                if actual.persona != identidad.persona || actual.clave != identidad.clave || actual.usuario != identidad.usuario {
                    return Ok(Err(error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta.")));
                }
                if con_clave {
                    freno.olvidar(&marca);
                } else if let Some(r) = actual.comprobar(ahora, freno) {
                    return Ok(Err(r));
                }
                let id = actual.persona;
                if nuevo.is_empty() {
                    bd.execute("UPDATE personas SET correo='' WHERE id=?", [id])?;
                    // Lo enviado al buzón de antes deja de valer.
                    bd.execute("DELETE FROM fichas WHERE persona=? AND tipo IN ('clave','correo')", [id])?;
                    apuntar(bd, ahora, huella, id, "Quita su correo")?;
                    return Ok(Err(respuesta(false)));
                }
                let correo = sesion::ajuste(bd, "correo")?;
                let direccion = sesion::ajuste(bd, "direccion")?;
                let Some(base) = direccion.as_str().filter(|s| !s.is_empty() && correo["servidor"].as_str().is_some_and(|s| !s.is_empty())) else {
                    return Ok(Err(error(StatusCode::CONFLICT, "Este portal no envía correos. Pide a quien gestiona las cuentas que ponga tu dirección.")));
                };
                let marca_correo = format!("correo:{id}");
                if let Some(r) = espera(freno, &marca_correo) {
                    return Ok(Err(r));
                }
                let aviso = preparar(bd, &actual, nuevo, correo, base, ahora)?;
                freno.fallo(&[&marca_correo]);
                Ok(Ok(aviso))
            })? {
                Ok(aviso) => aviso,
                Err(r) => return Ok(r),
            }
        };
        let resultado = correo_smtp::enviar(
            &aviso.correo,
            aviso.clave.as_deref(),
            nuevo,
            "Confirma tu correo en Pupitre",
            &aviso.texto,
        );
        self.resultado_correo(&resultado);
        if let Err(r) = resultado {
            self.estado()?.bd.0.execute(
                "DELETE FROM fichas WHERE huella=? AND tipo='correo'",
                [&aviso.huella],
            )?;
            return Ok(if aviso.obligatorio {
                sesion::json_respuesta(
                    StatusCode::OK,
                    json!({"ok":true,"enviado":false,"fallo":true}),
                )
            } else {
                r
            });
        }
        Ok(respuesta(true))
    }
}

fn identificar(
    bd: &Connection,
    huella: &str,
    ahora: f64,
) -> Result<Result<Identidad, Respuesta>, Error> {
    let cuenta = match sesion::identificar_sin_cambio(bd, huella, ahora, true)? {
        Ok(c) => c,
        Err(r) => return Ok(Err(r)),
    };
    if let Some(r) = cuenta.solo_portal(true) {
        return Ok(Err(r));
    }
    let persona = cuenta.persona.id;
    Ok(Ok(bd.query_row(
        "SELECT usuario,clave,(SELECT abierta FROM plazos WHERE huella=?) FROM personas WHERE id=?",
        params![huella, persona],
        |r| {
            Ok(Identidad {
                persona,
                usuario: r.get(0)?,
                clave: r.get(1)?,
                abierta: r.get(2)?,
            })
        },
    )?))
}

fn espera(freno: &freno::Freno, marca: &str) -> Option<Respuesta> {
    let falta = freno.espera(&[marca]);
    (falta > 0).then(|| {
        error(
            StatusCode::TOO_MANY_REQUESTS,
            &format!("Demasiados intentos. Espera {falta} segundos."),
        )
    })
}

fn respuesta(enviado: bool) -> Respuesta {
    sesion::json_respuesta(StatusCode::OK, json!({"ok":true,"enviado":enviado}))
}

fn preparar(
    bd: &Connection,
    identidad: &Identidad,
    nuevo: &str,
    correo: Value,
    base: &str,
    ahora: f64,
) -> Result<Aviso, Error> {
    let id = identidad.persona;
    let (nombre, correo_vacio, rol): (String, bool, String) = bd.query_row(
        "SELECT nombre,correo='',rol FROM personas WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    let obligatorio = correo_vacio
        && rol != "admin"
        && sesion::ajuste(bd, "correo_obligatorio")?
            .as_array()
            .is_some_and(|roles| roles.iter().any(|r| r == &rol));
    let clave = if correo["usuario"].as_str().is_some_and(|s| !s.is_empty()) {
        configuracion_acceso::secreto(bd, "correo")?
    } else {
        None
    };
    let ficha = Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>());
    let huella = sesion::sha256(&format!("correo:{ficha}"));
    bd.execute(
        "DELETE FROM fichas WHERE caduca<? OR (tipo='correo' AND persona=?)",
        params![ahora, id],
    )?;
    bd.execute(
        "INSERT INTO fichas VALUES(?,'correo',?,?,?)",
        params![
            huella,
            id,
            json!({"correo":nuevo}).to_string(),
            ahora + 86_400.
        ],
    )?;
    let texto = format!(
        "Hola, {nombre}:\n\nAbre este enlace para usar esta dirección en la cuenta «{}». Vale 24 horas.\n\n{base}/#correo/{ficha}\n\nSi no lo has pedido tú, no hagas nada.",
        identidad.usuario
    );
    Ok(Aviso {
        correo,
        clave,
        huella,
        texto,
        obligatorio,
    })
}
