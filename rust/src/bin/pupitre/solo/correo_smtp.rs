//! Correo saliente por SMTP. El envío se ejecuta fuera de SQLite.
use super::*;
use lettre::{
    Address, Message, SmtpTransport, Transport,
    message::{Mailbox, header},
    transport::smtp::{
        authentication::Credentials,
        client::{Certificate, CertificateStore, Tls, TlsParameters},
    },
};

const PLAZO: Duration = Duration::from_secs(15);
const CONEXION: &str = "no responde, o su certificado no es válido";

fn texto_fallo(motivo: &str) -> String {
    format!("El servidor de correo {motivo}.")
}

fn parametros(servidor: &str, ca: &str) -> Result<TlsParameters, String> {
    let mut tls = TlsParameters::builder(servidor.to_owned());
    if !ca.trim().is_empty() {
        let cert = Certificate::from_pem(ca.as_bytes()).map_err(|_| texto_fallo(CONEXION))?;
        // Como en Python: con autoridad propia no valen además las del sistema.
        tls = tls
            .certificate_store(CertificateStore::None)
            .add_root_certificate(cert);
    }
    tls.build_rustls().map_err(|_| texto_fallo(CONEXION))
}

pub(super) fn enviar_motivo(
    cfg: &Value,
    clave: Option<&str>,
    para: &str,
    asunto: &str,
    texto: &str,
) -> Result<(), String> {
    let servidor = cfg["servidor"]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or_else(|| texto_fallo(CONEXION))?;
    let puerto = cfg["puerto"]
        .as_u64()
        .and_then(|n| u16::try_from(n).ok())
        .filter(|&n| n != 0)
        .ok_or_else(|| texto_fallo(CONEXION))?;
    let usuario = cfg["usuario"].as_str().unwrap_or_default();
    let ca = cfg["ca"].as_str().unwrap_or_default();
    let tls = match cfg["cifrado"].as_str() {
        Some("tls") => Tls::Wrapper(parametros(servidor, ca)?),
        Some("starttls") => Tls::Required(parametros(servidor, ca)?),
        Some("no") if usuario.is_empty() => Tls::None,
        _ => return Err(texto_fallo(CONEXION)),
    };
    let mut transporte = SmtpTransport::builder_dangerous(servidor)
        .tls(tls)
        .port(puerto)
        .timeout(Some(PLAZO));
    if !usuario.is_empty() {
        transporte = transporte.credentials(Credentials::new(
            usuario.to_owned(),
            clave.unwrap_or_default().to_owned(),
        ));
    }
    let remitente: Address = cfg["remitente"]
        .as_str()
        .unwrap_or_default()
        .parse()
        .map_err(|_| texto_fallo(CONEXION))?;
    let para: Address = para.parse().map_err(|_| texto_fallo(CONEXION))?;
    let id = format!("<{:032x}@{}>", rand::random::<u128>(), remitente.domain());
    let correo = Message::builder()
        .from(Mailbox::new(Some("Pupitre".into()), remitente))
        .to(Mailbox::new(None, para))
        .subject(asunto)
        .message_id(Some(id))
        .raw_header(header::HeaderValue::new(
            header::HeaderName::new_from_ascii_str("Auto-Submitted"),
            "auto-generated".into(),
        ))
        .singlepart(lettre::message::SinglePart::plain(format!("{texto}\n")))
        .map_err(|_| texto_fallo(CONEXION))?;
    transporte.build().send(&correo).map_err(|e| {
        let motivo = match e.status().map(u16::from) {
            Some(534 | 535) if !usuario.is_empty() => "no acepta el usuario o la contraseña",
            Some(_) => "no ha aceptado el mensaje",
            None => CONEXION,
        };
        texto_fallo(motivo)
    })?;
    Ok(())
}

pub(super) fn enviar(
    cfg: &Value,
    clave: Option<&str>,
    para: &str,
    asunto: &str,
    texto: &str,
) -> Result<(), Respuesta> {
    enviar_motivo(cfg, clave, para, asunto, texto).map_err(|m| error(StatusCode::BAD_GATEWAY, &m))
}

pub(super) struct Prueba {
    ajuste: Value,
    destino: String,
    clave: Option<String>,
}

pub(super) fn preparar(
    bd: &Connection,
    datos: &Value,
    secreto: impl FnOnce(&Connection) -> Result<Option<String>, Error>,
) -> Result<Result<Prueba, Respuesta>, Error> {
    let Some(destino) = identidades_acceso::correo(&datos["para"]).filter(|s| !s.is_empty()) else {
        return Ok(Err(error(
            StatusCode::BAD_REQUEST,
            "Revisa la dirección de correo.",
        )));
    };
    let ajuste = sesion::ajuste(bd, "correo")?;
    if ajuste["servidor"].as_str().is_none_or(str::is_empty) {
        return Ok(Err(error(
            StatusCode::CONFLICT,
            "Configura antes el servidor de correo.",
        )));
    }
    let clave = if ajuste["usuario"].as_str().is_some_and(|s| !s.is_empty()) {
        secreto(bd)?
    } else {
        None
    };
    Ok(Ok(Prueba {
        ajuste,
        destino: destino.to_owned(),
        clave,
    }))
}

impl Prueba {
    pub(super) fn enviar(&self) -> Result<(), Respuesta> {
        enviar(
            &self.ajuste,
            self.clave.as_deref(),
            &self.destino,
            "Prueba de Pupitre",
            "Si lees esto, el portal ya puede enviar correos.",
        )
    }

    pub(super) fn guardar(&self, bd: &Connection) -> Result<(), Error> {
        if self.ajuste == sesion::ajuste(bd, "correo")? {
            bd.execute(
                "INSERT INTO ajustes(clave,valor) VALUES('correo_probado',?)
                 ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
                [self.ajuste.to_string()],
            )?;
        }
        Ok(())
    }
}

#[cfg(test)]
#[test]
fn omite_la_marca_cuando_cambia_el_correo() -> Result<(), Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch("CREATE TABLE ajustes(clave TEXT PRIMARY KEY, valor TEXT NOT NULL)")?;
    let prueba = Prueba {
        ajuste: json!({"servidor":"relay-antes.example.test"}),
        destino: "destino@example.test".into(),
        clave: None,
    };
    bd.execute(
        "INSERT INTO ajustes VALUES('correo',?)",
        [json!({"servidor":"relay-despues.example.test"}).to_string()],
    )?;
    prueba.guardar(&bd)?;
    assert!(sesion::ajuste(&bd, "correo_probado")?.is_null());
    bd.execute(
        "UPDATE ajustes SET valor=? WHERE clave='correo'",
        [prueba.ajuste.to_string()],
    )?;
    prueba.guardar(&bd)?;
    assert_eq!(sesion::ajuste(&bd, "correo_probado")?, prueba.ajuste);
    Ok(())
}
