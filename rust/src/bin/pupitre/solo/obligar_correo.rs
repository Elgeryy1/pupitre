//! Comprueba el envío antes de pedir el correo a otros tipos de cuenta.
use super::*;
use sesion::ajuste;

const ROLES: [&str; 3] = ["alumno", "docente", "gestor"];

#[derive(PartialEq)]
struct Prueba {
    persona: i64,
    destinatario: String,
    smtp: Value,
    direccion: Value,
    secreto: Option<String>,
    anterior: Value,
}

impl Prueba {
    fn leer(bd: &Connection, persona: i64) -> Result<Self, Error> {
        let destinatario = bd.query_row(
            "SELECT COALESCE(correo,'') FROM personas WHERE id=?",
            [persona],
            |r| r.get(0),
        )?;
        let mut prueba = Self {
            persona,
            destinatario,
            smtp: ajuste(bd, "correo")?,
            direccion: ajuste(bd, "direccion")?,
            secreto: None,
            anterior: ajuste(bd, "correo_obligatorio")?,
        };
        if prueba.configurada() && !prueba.destinatario.is_empty() {
            prueba.secreto = configuracion_acceso::secreto(bd, "correo")?;
        }
        Ok(prueba)
    }

    fn configurada(&self) -> bool {
        self.smtp["servidor"]
            .as_str()
            .is_some_and(|s| !s.is_empty())
            && self.direccion.as_str().is_some_and(|s| !s.is_empty())
    }
}

impl PortalSolo {
    pub(super) fn cambiar_correo_obligatorio(
        &self,
        huella: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let (roles, prueba) = {
            let mut estado = self.estado()?;
            let bd = &estado.bd.0;
            let ahora = entrada::ahora()?;
            let cuenta = match self.autorizar(bd, huella, ahora, Rol::Admin, false, true)? {
                Ok((c, _)) => c,
                Err(r) => return Ok(r.unwrap_or_else(pendiente)),
            };
            let Some(datos) = datos else {
                return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
            };
            let Some(roles) = datos["roles"].as_array().filter(|roles| {
                roles
                    .iter()
                    .all(|r| r.as_str().is_some_and(|s| ROLES.contains(&s)))
            }) else {
                return Ok(error(
                    StatusCode::BAD_REQUEST,
                    "Elige a qué tipos de cuenta se pide. A administración nunca se le exige.",
                ));
            };
            let roles = ROLES
                .into_iter()
                .filter(|rol| roles.iter().any(|r| r.as_str() == Some(*rol)))
                .collect::<Vec<_>>();
            if roles.is_empty() {
                return estado
                    .bd
                    .a_la_vez(|bd| guardar(bd, huella, cuenta.persona.id, ahora, &roles));
            }
            let prueba = Prueba::leer(bd, cuenta.persona.id)?;
            if !prueba.configurada() {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Configura antes el servidor de correo y la dirección del portal.",
                ));
            }
            if prueba.destinatario.is_empty() {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Pon antes tu correo en «Mi cuenta»: así compruebas que los enlaces llegan.",
                ));
            }
            (roles, prueba)
        };
        let Ok(_turno) = self.prueba_smtp.try_lock() else {
            return Ok(error(
                StatusCode::CONFLICT,
                "Ya se está probando el servidor de correo.",
            ));
        };
        let resultado = correo_smtp::enviar(
            &prueba.smtp,
            prueba.secreto.as_deref(),
            &prueba.destinatario,
            "Correo obligatorio en Pupitre",
            "Has activado el correo obligatorio. Si lees esto, los enlaces de confirmación llegan.",
        );
        self.resultado_correo(&resultado);
        if let Err(r) = resultado {
            return Ok(r);
        }
        self.estado()?.bd.a_la_vez(|bd| {
            let ahora = entrada::ahora()?;
            let cuenta = match self.autorizar(bd, huella, ahora, Rol::Admin, false, true)? {
                Ok((c, _)) => c,
                Err(r) => return Ok(r.unwrap_or_else(pendiente)),
            };
            if Prueba::leer(bd, cuenta.persona.id)? != prueba {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "El correo o el ajuste han cambiado durante la prueba. Vuelve a intentarlo.",
                ));
            }
            guardar(bd, huella, cuenta.persona.id, ahora, &roles)
        })
    }
}

fn guardar(
    bd: &Connection,
    huella: &str,
    persona: i64,
    ahora: f64,
    roles: &[&str],
) -> Result<Respuesta, Error> {
    let roles = serde_json::to_string(roles)?;
    bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES('correo_obligatorio',?)
         ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        [&roles],
    )?;
    bd.execute(
        "UPDATE personas SET correo_pedido=NULL,correo_luego=0
         WHERE rol NOT IN(SELECT value FROM json_each(?))",
        [&roles],
    )?;
    apuntar(
        bd,
        ahora,
        huella,
        persona,
        "Cambia a quién se pide el correo",
    )?;
    Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true})))
}
