//! Configuración SMTP y sustitución de su credencial.
use super::*;
use std::{collections::BTreeMap, net::IpAddr};
use tokio_rustls::rustls::{
    RootCertStore,
    pki_types::{CertificateDer, pem::PemObject},
};
use unicode_general_category::{GeneralCategory::*, get_general_category};

const DESTINO: [&str; 4] = ["servidor", "puerto", "cifrado", "ca"];

fn imprimible(c: char) -> bool {
    c == ' '
        || !matches!(
            get_general_category(c),
            Control
                | Format
                | PrivateUse
                | Unassigned
                | SpaceSeparator
                | LineSeparator
                | ParagraphSeparator
        )
}

fn servidor(nombre: &str) -> bool {
    let nombre = nombre.trim_end_matches('.');
    nombre.parse::<IpAddr>().is_ok()
        || nombre.len() <= 250
            && nombre.split('.').all(|tramo| {
                (1..=63).contains(&tramo.len())
                    && !tramo.starts_with('-')
                    && !tramo.ends_with('-')
                    && tramo
                        .bytes()
                        .all(|c| c.is_ascii_alphanumeric() || c == b'-')
            })
}

fn autoridad_certificada(pem: &str) -> bool {
    let mut raices = RootCertStore::empty();
    pem.contains("BEGIN CERTIFICATE")
        && CertificateDer::pem_slice_iter(pem.as_bytes())
            .all(|der| der.is_ok_and(|der| raices.add(der).is_ok()))
        && !raices.is_empty()
}

fn correo(d: &Value) -> Result<Value, &'static str> {
    if claves::vacio(&d["servidor"]) {
        return Ok(json!({}));
    }
    let (cifrado, defecto) = match d["cifrado"].as_str() {
        Some("tls") => ("tls", 465),
        Some("starttls") => ("starttls", 587),
        Some("no") => ("no", 25),
        _ => return Err("Elige cómo se cifra la conexión."),
    };
    let nombre = d["servidor"].as_str().unwrap_or("").trim().to_lowercase();
    if nombre.is_empty() || nombre.chars().count() > 253 || !nombre.chars().all(imprimible) {
        return Err("Revisa el servidor.");
    }
    if !servidor(&nombre) {
        return Err("Escribe solo el nombre o la dirección del servidor, sin «ldap://» ni barras.");
    }
    let puerto = if claves::vacio(&d["puerto"]) {
        defecto
    } else {
        d["puerto"]
            .as_u64()
            .filter(|p| (1..=65_535).contains(p))
            .ok_or("Revisa el puerto: entre 1 y 65535.")?
    };
    let usuario = d["usuario"].as_str().unwrap_or("").trim();
    if usuario.chars().count() > 200 || !usuario.chars().all(imprimible) {
        return Err("Revisa el usuario.");
    }
    let remitente = identidades_acceso::correo(&d["remitente"])
        .filter(|s| !s.is_empty())
        .ok_or("Revisa la dirección de correo.")?;
    let ca = if claves::vacio(&d["ca"]) {
        ""
    } else {
        d["ca"]
            .as_str()
            .filter(|s| s.chars().take(20_001).count() <= 20_000 && autoridad_certificada(s))
            .ok_or("El certificado de la autoridad debe estar en formato PEM.")?
            .trim()
    };
    if cifrado == "no" && !usuario.is_empty() {
        return Err("Sin cifrar no se envía la contraseña del correo. Elige TLS o STARTTLS.");
    }
    Ok(
        json!({"servidor":nombre,"puerto":puerto,"cifrado":cifrado,"usuario":usuario,"remitente":remitente,"ca":ca}),
    )
}

fn clave(
    datos: &Value,
    antes: &Value,
    config: &Value,
    anterior: Option<&str>,
) -> Result<Option<String>, Respuesta> {
    if config["servidor"].is_null() {
        return Ok(None);
    }
    let campo = &datos["clave"];
    let nueva = match campo {
        Value::Null => "",
        Value::String(s) if s.chars().take(2001).count() <= 2000 && s.chars().all(imprimible) => s,
        _ => {
            return Err(error(
                StatusCode::BAD_REQUEST,
                "Revisa la contraseña o el secreto.",
            ));
        }
    };
    if !nueva.is_empty() {
        return Ok(Some(nueva.to_owned()));
    }
    if datos["quitar_clave"] == true {
        return Ok(None);
    }
    if anterior.is_some() && DESTINO.iter().any(|k| antes[k] != config[k]) {
        return Err(error(
            StatusCode::CONFLICT,
            "Has cambiado el servidor o su comprobación. Escribe otra vez la contraseña o el secreto.",
        ));
    }
    Ok(anterior.map(str::to_owned))
}

impl PortalSolo {
    pub(super) fn cambiar_ajustes_correo(
        &self,
        huella: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let mut estado = self.estado()?;
        let mut retirado = None;
        let mut publicar = None;
        let resultado = estado.bd.a_la_vez(|bd| {
            let ahora = entrada::ahora()?;
            let cuenta = match self.autorizar(bd, huella, ahora, Rol::Admin, false, true)? {
                Ok((c, _)) => c,
                Err(r) => return Ok(r.unwrap_or_else(pendiente)),
            };
            let Some(datos) = datos else {
                return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
            };
            let config = match correo(&datos) {
                Ok(c) => c,
                Err(m) => return Ok(error(StatusCode::BAD_REQUEST, m)),
            };
            let antes = sesion::ajuste(bd, "correo")?;
            let secretos_antes = secretos::leer(bd)?;
            let anterior = secretos_antes.get("correo").filter(|s| !s.is_empty());
            let nueva = match clave(&datos, &antes, &config, anterior.map(String::as_str)) {
                Ok(c) => c,
                Err(r) => return Ok(r),
            };
            bd.execute(
                "INSERT INTO ajustes(clave,valor) VALUES('correo',?)
                 ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
                [config.to_string()],
            )?;
            apuntar(
                bd,
                ahora,
                huella,
                cuenta.persona.id,
                "Cambia el envío de correo",
            )?;
            if nueva.as_ref() != secretos_antes.get("correo") {
                let mut mapa = secretos_antes.clone();
                if mapa.remove("correo").is_some() && antes != config {
                    // Si se interrumpe el cambio, ningún destino recibe la credencial del otro.
                    retirado = Some((antes, secretos_antes));
                    secretos::guardar(bd, &mapa)?;
                    if nueva.is_some() {
                        publicar = Some(con_secreto(mapa, nueva));
                    }
                } else {
                    publicar = Some(con_secreto(mapa, nueva));
                }
            }
            Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true})))
        });
        if resultado.is_ok() {
            if let Some(mapa) = publicar {
                secretos::guardar(&estado.bd.0, &mapa)?;
            }
        } else if let Some((antes, mapa)) = retirado
            && estado.bd.0.is_autocommit()
            && sesion::ajuste(&estado.bd.0, "correo")? == antes
        {
            secretos::guardar(&estado.bd.0, &mapa)?;
        }
        resultado
    }
}

fn con_secreto(
    mut mapa: BTreeMap<String, String>,
    clave: Option<String>,
) -> BTreeMap<String, String> {
    mapa.extend(clave.map(|s| ("correo".into(), s)));
    mapa
}
