//! Configuración SAML a partir de metadatos.
use super::{
    guardar_proveedor::{self, Proveedor},
    *,
};
use std::{process::Command, time::Duration};

struct Solicitud {
    nombre: String,
    activa: bool,
    anterior: Option<Proveedor>,
    config: Value,
    xml: Value,
}

fn comprobar_acceso(
    bd: &Connection,
    activa: bool,
    anterior: Option<&Proveedor>,
) -> Result<Option<Respuesta>, Error> {
    if activa
        && sesion::ajuste(bd, "direccion")?
            .as_str()
            .is_none_or(str::is_empty)
    {
        return Ok(Some(error(
            StatusCode::CONFLICT,
            "Falta poner la dirección del portal en «Acceso».",
        )));
    }
    if !activa
        && anterior.is_some_and(|p| p.activo)
        && sesion::ajuste(bd, "solo_externos")? == true
        && bd.query_row("SELECT COUNT(*) FROM proveedores WHERE activo", [], |r| {
            r.get::<_, i64>(0)
        })? == 1
    {
        return Ok(Some(error(
            StatusCode::CONFLICT,
            "Es la única forma de entrar que queda. Activa antes la contraseña del portal.",
        )));
    }
    Ok(None)
}

fn campos(config: &mut Value, datos: &Value, anterior: &Value, ahora: f64) -> Result<(), String> {
    use reparto_externo::corto;
    for k in [
        "atributo_id",
        "atributo_usuario",
        "atributo_nombre",
        "atributo_correo",
        "atributo_grupos",
    ] {
        config[k] = json!(corto(&datos[k], "los atributos", 200, true)?);
    }
    let url = corto(
        &datos["metadatos_url"],
        "la dirección de los metadatos",
        1000,
        true,
    )?;
    if !url.is_empty() {
        http_proveedor::direccion(url, "La dirección de los metadatos")?;
    }
    config["metadatos_url"] = json!(url);
    config["firmar"] = json!(datos["firmar"] == true);
    config["salir"] = json!(datos["salir"] != false);
    config["cert"] = anterior["cert"].clone();
    config["idp"] = anterior["idp"].clone();
    config["idp_cuando"] = json!(ahora);
    Ok(())
}

fn metadatos(config: &mut Value, pegado: &Value) -> Result<(), Respuesta> {
    let url = config["metadatos_url"].as_str().unwrap_or_default();
    if !url.is_empty() {
        let xml = http_proveedor::bajar(url, config["ca"].as_str().unwrap_or_default())?;
        config["idp"] = leer_saml::leer(&xml)?;
    } else if !claves::vacio(pegado) || config["idp"].is_null() {
        config["idp"] = leer_saml::leer(pegado.as_str().unwrap_or_default())?;
    }
    if config["reglas"].as_array().is_some_and(|r| !r.is_empty()) && config["atributo_grupos"] == ""
    {
        return Err(error(
            StatusCode::BAD_REQUEST,
            "Para usar reglas, escribe en qué atributo vienen los grupos.",
        ));
    }
    Ok(())
}

fn bloque_pem(salida: &str, tipo: &str) -> Option<String> {
    let inicio = format!("-----BEGIN {tipo}-----");
    let fin = format!("-----END {tipo}-----");
    let fragmento = &salida[salida.find(&inicio)?..];
    Some(format!(
        "{}\n",
        &fragmento[..fragmento.find(&fin)? + fin.len()]
    ))
}

pub(super) fn pareja() -> Result<(String, String), Error> {
    // OneLogin usa RSA-SHA256. OpenSSL genera el par sin archivos de claves intermedios.
    let fallo = "No se pudo crear el certificado del portal para SAML.";
    let salida = Command::new("openssl")
        .args([
            "req",
            "-config",
            "/dev/null",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-sha256",
            "-subj",
            "/CN=Pupitre",
            "-days",
            "3650",
            "-addext",
            "basicConstraints=critical,CA:FALSE",
            "-addext",
            "keyUsage=critical,digitalSignature",
            "-keyout",
            "/dev/stdout",
        ])
        .output()
        .map_err(|_| fallo)?;
    if !salida.status.success() {
        return Err(fallo.into());
    }
    let salida = std::str::from_utf8(&salida.stdout).map_err(|_| fallo)?;
    Ok((
        bloque_pem(salida, "PRIVATE KEY").ok_or(fallo)?,
        bloque_pem(salida, "CERTIFICATE").ok_or(fallo)?,
    ))
}

impl PortalSolo {
    /// Los metadatos con dirección se leen otra vez cada día: el proveedor puede cambiar de certificado o retirarlo.
    pub(crate) fn vigilar_metadatos(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            while let Some(p) = portal.upgrade() {
                let hecho = tokio::task::spawn_blocking(move || p.renovar_metadatos()).await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se han podido revisar los metadatos SAML.");
                }
                tokio::time::sleep(Duration::from_secs(3600)).await;
            }
        });
    }

    fn renovar_metadatos(&self) -> Result<(), Error> {
        let viejos = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let ids = bd
                .prepare("SELECT id FROM proveedores WHERE activo=1 AND tipo='saml'")?
                .query_map([], |f| f.get(0))?
                .collect::<rusqlite::Result<Vec<String>>>()?;
            let limite = entrada::ahora()? - 86_400.;
            let mut l = Vec::new();
            for id in ids {
                l.extend(reconocer::Externo::activo(bd, &id)?.filter(|v| {
                    !claves::vacio(&v.cfg["metadatos_url"])
                        && v.cfg["idp_cuando"].as_f64().unwrap_or(0.) < limite
                }));
            }
            l
        };
        for v in viejos {
            let texto = |k: &str| v.cfg[k].as_str().unwrap_or_default();
            let leido = http_proveedor::bajar(texto("metadatos_url"), texto("ca"))
                .and_then(|xml| leer_saml::leer(&xml));
            // De certificado puede cambiar; de nombre, no.
            let Some(idp) = leido
                .ok()
                .filter(|i| i["entityId"] == v.cfg["idp"]["entityId"])
            else {
                eprintln!("Metadatos de «{}» sin renovar.", v.proveedor.nombre);
                continue;
            };
            let mut cfg = v.cfg.clone();
            cfg["idp"] = idp;
            self.estado()?.bd.a_la_vez(|bd| {
                if v.sigue(bd)? {
                    cfg["idp_cuando"] = json!(entrada::ahora()?);
                    bd.execute(
                        "UPDATE proveedores SET ajustes=? WHERE id=?",
                        params![cfg.to_string(), v.id],
                    )?;
                }
                Ok(())
            })?;
        }
        Ok(())
    }

    pub(super) fn guardar_saml(
        &self,
        huella: &str,
        id: Option<&str>,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let mut solicitud = {
            let estado = self.estado()?;
            let bd = &estado.bd.0;
            let ahora = entrada::ahora()?;
            if let Err(r) = self.autorizar(bd, huella, ahora, Rol::Admin, false, true)? {
                return Ok(r.unwrap_or_else(pendiente));
            }
            let Some(datos) = datos else {
                return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
            };
            let anterior = if let Some(id) = id {
                let Some(p) = guardar_proveedor::anterior(bd, id)? else {
                    return Ok(error(StatusCode::NOT_FOUND, "Ese proveedor no existe."));
                };
                if p.tipo != "saml" {
                    return Ok(error(
                        StatusCode::CONFLICT,
                        "El proveedor ha cambiado. Vuelve a abrir sus ajustes.",
                    ));
                }
                Some(p)
            } else {
                None
            };
            let nombre = match claves::texto(&datos, "nombre", "el nombre", 40) {
                Ok(nombre) => nombre,
                Err(m) => return Ok(error(StatusCode::BAD_REQUEST, &m)),
            };
            let activa = datos["activo"] == true;
            let anteriores = anterior
                .as_ref()
                .map(|p| serde_json::from_str(&p.ajustes))
                .transpose()?
                .unwrap_or(Value::Null);
            let entrada = &datos["ajustes"];
            let mut config = match reparto_externo::reparto(bd, entrada, &anteriores)? {
                Ok(c) => c,
                Err(r) => return Ok(r),
            };
            if let Err(m) = campos(&mut config, entrada, &anteriores, ahora) {
                return Ok(error(StatusCode::BAD_REQUEST, &m));
            }
            Solicitud {
                nombre,
                activa,
                anterior,
                config,
                xml: entrada["metadatos_xml"].clone(),
            }
        };
        let Ok(_turno) = self.preparando_saml.try_lock() else {
            return Ok(error(
                StatusCode::TOO_MANY_REQUESTS,
                "Ya se están comprobando unos metadatos SAML.",
            ));
        };
        if let Err(r) = metadatos(&mut solicitud.config, &solicitud.xml) {
            return Ok(r);
        }
        if let Some(r) = comprobar_acceso(
            &self.estado()?.bd.0,
            solicitud.activa,
            solicitud.anterior.as_ref(),
        )? {
            return Ok(r);
        }
        let clave = if claves::vacio(&solicitud.config["cert"]) {
            let (clave, cert) = pareja()?;
            solicitud.config["cert"] = json!(cert);
            Some(clave)
        } else {
            None
        };
        let mut estado = self.estado()?;
        let mut secretos_anteriores = None;
        let respuesta = estado.bd.a_la_vez(|bd| {
            let ahora = entrada::ahora()?;
            let cuenta = match self.autorizar(bd, huella, ahora, Rol::Admin, false, true)? {
                Ok((c, _)) => c,
                Err(r) => return Ok(r.unwrap_or_else(pendiente)),
            };
            if let Some(id) = id
                && guardar_proveedor::anterior(bd, id)? != solicitud.anterior
            {
                return Ok(error(StatusCode::CONFLICT, "El proveedor ha cambiado. Vuelve a abrir sus ajustes."));
            }
            if let Some(r) = comprobar_acceso(bd, solicitud.activa, solicitud.anterior.as_ref())? {
                return Ok(r);
            }
            let mapa = secretos::leer(bd)?;
            let proveedor = match id {
                Some(id) => id.to_owned(),
                None => guardar_proveedor::id_nuevo(bd, &mapa)?,
            };
            bd.execute(
                "INSERT INTO proveedores VALUES(?,'saml',?,?,?,?)
                 ON CONFLICT(id) DO UPDATE SET nombre=excluded.nombre,activo=excluded.activo,ajustes=excluded.ajustes",
                params![proveedor, solicitud.nombre, solicitud.activa, solicitud.config.to_string(), ahora],
            )?;
            let verbo = if id.is_some() { "Cambia" } else { "Añade" };
            apuntar(bd, ahora, huella, cuenta.persona.id, &format!("{verbo} la forma de entrar «{}»", solicitud.nombre))?;
            if let Some(clave) = clave {
                let mut nuevo = mapa.clone();
                nuevo.insert(format!("saml:{proveedor}"), clave);
                secretos_anteriores = Some((proveedor.clone(), mapa));
                secretos::guardar(bd, &nuevo)?;
            }
            Ok(sesion::json_respuesta(
                if id.is_some() { StatusCode::OK } else { StatusCode::CREATED },
                json!({"id":proveedor}),
            ))
        });
        if respuesta.is_err()
            && let Some((proveedor, mapa)) = secretos_anteriores
            && estado.bd.0.is_autocommit()
            && guardar_proveedor::anterior(&estado.bd.0, &proveedor)? == solicitud.anterior
        {
            secretos::guardar(&estado.bd.0, &mapa)?;
        }
        respuesta
    }
}
