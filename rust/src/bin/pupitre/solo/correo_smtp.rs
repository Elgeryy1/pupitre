//! Correo saliente por SMTP. El envío se ejecuta fuera de SQLite.
use super::*;
use lettre::{
    Address, Message, SmtpTransport, Transport,
    address::Envelope,
    message::{Mailbox, header},
    transport::smtp::{
        authentication::Credentials,
        client::{Certificate, CertificateStore, Tls, TlsParameters},
    },
};
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    mpsc,
};

/// Lo que se espera a cada respuesta, y al envío entero: un servidor que contesta a gotas no agota nunca el primero.
const PLAZO: Duration = Duration::from_secs(15);
const TOTAL: Duration = Duration::from_secs(45);
/// Envíos a la vez, contando los que siguen presos de un servidor que no acaba.
const ENVIOS: usize = 16;
const CONEXION: &str = "no responde, o su certificado no es válido";

fn fallo(motivo: &str) -> Respuesta {
    error(
        StatusCode::BAD_GATEWAY,
        &format!("El servidor de correo {motivo}."),
    )
}

fn parametros(servidor: &str, ca: &str) -> Result<TlsParameters, Respuesta> {
    let mut tls = TlsParameters::builder(servidor.to_owned());
    if !ca.trim().is_empty() {
        let cert = Certificate::from_pem(ca.as_bytes()).map_err(|_| fallo(CONEXION))?;
        // Con autoridad propia solo vale esa: ninguna pública puede hacerse pasar por el servidor del centro.
        tls = tls
            .certificate_store(CertificateStore::None)
            .add_root_certificate(cert);
    }
    tls.build_rustls().map_err(|_| fallo(CONEXION))
}

fn total() -> Duration {
    #[cfg(debug_assertions)]
    if let Some(ms) = std::env::var("VDI_PRUEBA_CORREO_PLAZO")
        .ok()
        .and_then(|s| s.parse().ok())
    {
        return Duration::from_millis(ms);
    }
    TOTAL
}

/// Las que admite el portal. `lettre` es más estricto y rechazaría algunas ya guardadas, como «a..b@centro.es».
fn direccion(v: &Value) -> Option<Address> {
    let (local, dominio) = identidades_acceso::correo(v)?.split_once('@')?;
    Some(Address::new_dangerous(local, dominio))
}

/// Envía en otro hilo, para poder dejar de esperar.
fn con_plazo(transporte: SmtpTransport, correo: Message) -> Result<(), Option<u16>> {
    static EN_MARCHA: AtomicUsize = AtomicUsize::new(0);
    struct Plaza;
    impl Drop for Plaza {
        fn drop(&mut self) {
            EN_MARCHA.fetch_sub(1, Ordering::AcqRel);
        }
    }
    let ocupadas = EN_MARCHA.fetch_add(1, Ordering::AcqRel);
    let plaza = Plaza;
    if ocupadas >= ENVIOS {
        return Err(None);
    }
    let (dar, tomar) = mpsc::channel();
    std::thread::Builder::new()
        .name("correo".into())
        .spawn(move || {
            let _plaza = plaza;
            let res = transporte.send(&correo);
            let _ = dar.send(res.map(|_| ()).map_err(|e| e.status().map(u16::from)));
        })
        .map_err(|_| None)?;
    tomar.recv_timeout(total()).unwrap_or(Err(None))
}

pub(super) fn enviar(
    cfg: &Value,
    clave: Option<&str>,
    para: &str,
    asunto: &str,
    texto: &str,
) -> Result<(), Respuesta> {
    let servidor = cfg["servidor"]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or_else(|| fallo(CONEXION))?;
    let puerto = cfg["puerto"]
        .as_u64()
        .and_then(|n| u16::try_from(n).ok())
        .filter(|&n| n != 0)
        .ok_or_else(|| fallo(CONEXION))?;
    let usuario = cfg["usuario"].as_str().unwrap_or_default();
    let ca = cfg["ca"].as_str().unwrap_or_default();
    let tls = match cfg["cifrado"].as_str() {
        Some("tls") => Tls::Wrapper(parametros(servidor, ca)?),
        Some("starttls") => Tls::Required(parametros(servidor, ca)?),
        Some("no") if usuario.is_empty() => Tls::None,
        _ => return Err(fallo(CONEXION)),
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
    let remitente = direccion(&cfg["remitente"]).ok_or_else(|| fallo(CONEXION))?;
    let para = direccion(&json!(para)).ok_or_else(|| fallo(CONEXION))?;
    let sobre = Envelope::new(Some(remitente.clone()), vec![para.clone()])
        .map_err(|_| fallo(CONEXION))?;
    let id = format!("<{:032x}@{}>", rand::random::<u128>(), remitente.domain());
    let correo = Message::builder()
        .envelope(sobre)
        .from(Mailbox::new(Some("Pupitre".into()), remitente))
        .to(Mailbox::new(None, para))
        .subject(asunto)
        .message_id(Some(id))
        .raw_header(header::HeaderValue::new(
            header::HeaderName::new_from_ascii_str("Auto-Submitted"),
            "auto-generated".into(),
        ))
        .singlepart(lettre::message::SinglePart::plain(format!("{texto}\n")))
        .map_err(|_| fallo(CONEXION))?;
    con_plazo(transporte.build(), correo).map_err(|codigo| {
        let motivo = match codigo {
            Some(534 | 535) if !usuario.is_empty() => "no acepta el usuario o la contraseña",
            Some(_) => "no ha aceptado el mensaje",
            None => CONEXION,
        };
        // Ni el destino ni lo que conteste el servidor, que puede repetir la contraseña.
        eprintln!("correo por {servidor}: {motivo}");
        fallo(motivo)
    })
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
