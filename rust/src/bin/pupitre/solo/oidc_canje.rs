//! Ida y vuelta con un proveedor OpenID Connect. Habla con la red: nunca con la base cogida.
use super::{
    guardar_proveedor::Proveedor,
    oidc_ficha::{self, Clave, GOOGLE, mala, partir},
    *,
};
use base64ct::{Base64, Base64UrlUnpadded, Encoding};
use sha2::{Digest, Sha256};
use std::{collections::HashMap, time::Instant};
use url::{Url, form_urlencoded};

/// Configuración y claves públicas que se guardan un rato. Si cambian los ajustes del proveedor, no sirven.
#[derive(Default)]
pub(super) struct OidcVivos(HashMap<String, Vivo>);
#[derive(Clone)]
struct Vivo {
    proveedor: Proveedor,
    conf: Value,
    visto: Instant,
    claves: Vec<Clave>,
    mirado: Option<Instant>,
}

/// Lo que se sacó en la ida y hace falta a la vuelta.
pub(super) struct Canje<'a> {
    pub codigo: &'a str,
    pub vuelta: &'a str,
    pub nonce: &'a str,
    pub verificador: &'a str,
    pub secreto: Option<&'a str>,
}

fn rara() -> Respuesta {
    error(
        StatusCode::BAD_GATEWAY,
        "El proveedor de acceso no ha respondido como se esperaba.",
    )
}

fn objeto(cfg: &Value, url: &Value, envio: &http_proveedor::Envio) -> Result<Value, Respuesta> {
    let cuerpo = http_proveedor::pedir(
        url.as_str().ok_or_else(rara)?,
        cfg["ca"].as_str().unwrap_or_default(),
        envio,
    )?;
    serde_json::from_str::<Value>(&cuerpo)
        .ok()
        .filter(Value::is_object)
        .ok_or_else(rara)
}

impl PortalSolo {
    fn oidc_vivos(&self) -> std::sync::MutexGuard<'_, OidcVivos> {
        // Solo guarda copias enteras: tras un fallo en otro hilo sigue valiendo.
        self.oidc_vivos
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    fn configuracion_oidc(
        &self,
        id: &str,
        proveedor: &Proveedor,
        cfg: &Value,
    ) -> Result<Vivo, Respuesta> {
        if let Some(v) = self.oidc_vivos().0.get(id)
            && v.proveedor == *proveedor
            && v.visto.elapsed() < Duration::from_secs(3600)
        {
            return Ok(v.clone());
        }
        let vivo = Vivo {
            proveedor: proveedor.clone(),
            conf: oidc_descubrir::descubrir(cfg)?,
            visto: Instant::now(),
            claves: Vec::new(),
            mirado: None,
        };
        let mut vivos = self.oidc_vivos();
        vivos
            .0
            .retain(|_, v| v.visto.elapsed() < Duration::from_secs(3600));
        vivos.0.insert(id.to_owned(), vivo.clone());
        Ok(vivo)
    }

    /// Dirección del proveedor a la que va el navegador.
    pub(super) fn ida_oidc(
        &self,
        id: &str,
        proveedor: &Proveedor,
        cfg: &Value,
        vuelta: &str,
        (estado, nonce, verificador): (&str, &str, &str),
    ) -> Result<String, Respuesta> {
        let conf = self.configuracion_oidc(id, proveedor, cfg)?.conf;
        let texto = |k: &str| cfg[k].as_str().unwrap_or_default();
        let mut q = form_urlencoded::Serializer::new(String::new());
        q.append_pair("response_type", "code")
            .append_pair("client_id", texto("cliente"))
            .append_pair("redirect_uri", vuelta)
            .append_pair("scope", texto("ambitos"))
            .append_pair("state", estado)
            .append_pair("nonce", nonce)
            .append_pair(
                "code_challenge",
                &Base64UrlUnpadded::encode_string(&Sha256::digest(verificador)),
            )
            .append_pair("code_challenge_method", "S256");
        if texto("emisor") == GOOGLE {
            q.append_pair("prompt", "select_account");
            if let [uno] = oidc_ficha::textos(&cfg["dominios"]).as_slice() {
                q.append_pair("hd", uno);
            }
        }
        let url = conf["authorization_endpoint"].as_str().ok_or_else(rara)?;
        let union = if url.contains('?') { '&' } else { '?' };
        Url::parse(&format!("{url}{union}{}", q.finish()))
            .map(String::from)
            .map_err(|_| rara())
    }

    fn clave_oidc(
        &self,
        id: &str,
        vivo: &Vivo,
        cfg: &Value,
        partes: &oidc_ficha::Partes<'_>,
    ) -> Result<Clave, Respuesta> {
        if let Some(k) = partes.elegir(&vivo.claves) {
            return Ok(k.clone());
        }
        let no = || {
            error(
                StatusCode::FORBIDDEN,
                "No se ha podido comprobar la firma del proveedor de acceso.",
            )
        };
        // El proveedor puede haber cambiado de clave. Como mucho se vuelve a mirar una vez por minuto.
        if !vivo.claves.is_empty()
            && vivo
                .mirado
                .is_some_and(|t| t.elapsed() <= Duration::from_secs(60))
        {
            return Err(no());
        }
        let claves = oidc_ficha::claves(&objeto(cfg, &vivo.conf["jwks_uri"], &Default::default())?);
        if let Some(v) = self.oidc_vivos().0.get_mut(id)
            && v.proveedor == vivo.proveedor
        {
            v.claves.clone_from(&claves);
            v.mirado = Some(Instant::now());
        }
        partes.elegir(&claves).cloned().ok_or_else(no)
    }

    /// Cambia el código por el id_token, lo comprueba entero y devuelve la identidad.
    pub(super) fn canjear_oidc(
        &self,
        id: &str,
        proveedor: &Proveedor,
        cfg: &Value,
        c: &Canje<'_>,
    ) -> Result<Value, Respuesta> {
        let vivo = self.configuracion_oidc(id, proveedor, cfg)?;
        let conf = &vivo.conf;
        let cliente = cfg["cliente"].as_str().unwrap_or_default();
        let mut q = form_urlencoded::Serializer::new(String::new());
        q.append_pair("grant_type", "authorization_code")
            .append_pair("code", c.codigo)
            .append_pair("redirect_uri", c.vuelta)
            .append_pair("code_verifier", c.verificador)
            .append_pair("client_id", cliente);
        let modos = &conf["token_endpoint_auth_methods_supported"];
        let basica = claves::vacio(modos)
            || modos
                .as_array()
                .is_some_and(|l| l.iter().any(|m| m == "client_secret_basic"));
        let mut autorizacion = None;
        if let Some(secreto) = c.secreto {
            if basica {
                let [a, b] = [cliente, secreto]
                    .map(|s| form_urlencoded::byte_serialize(s.as_bytes()).collect::<String>());
                autorizacion = Some(format!(
                    "Basic {}",
                    Base64::encode_string(format!("{a}:{b}").as_bytes())
                ));
            } else {
                q.append_pair("client_secret", secreto);
            }
        }
        let res = objeto(
            cfg,
            &conf["token_endpoint"],
            &http_proveedor::Envio {
                formulario: Some(q.finish()),
                autorizacion,
            },
        )?;
        let acceso = res["access_token"].as_str();
        let partes = partir(res["id_token"].as_str().unwrap_or_default()).ok_or_else(mala)?;
        let clave = self.clave_oidc(id, &vivo, cfg, &partes)?;
        let ahora = segundos().map_err(|_| mala())?;
        let mut datos = partes
            .comprobar(&clave, cfg, c.nonce, acceso, ahora)
            .ok_or_else(mala)?;
        if let Some(acceso) = acceso
            && !claves::vacio(&conf["userinfo_endpoint"])
            && oidc_ficha::falta(cfg, &datos)
        {
            let mas = objeto(
                cfg,
                &conf["userinfo_endpoint"],
                &http_proveedor::Envio {
                    formulario: None,
                    autorizacion: Some(format!("Bearer {acceso}")),
                },
            )?;
            if mas["sub"] != datos["sub"] {
                return Err(error(
                    StatusCode::FORBIDDEN,
                    "El proveedor de acceso ha dado datos de otra persona.",
                ));
            }
            // Manda lo firmado.
            if let (Value::Object(datos), Value::Object(mas)) = (&mut datos, mas) {
                for (k, v) in mas {
                    datos.entry(k).or_insert(v);
                }
            }
        }
        Ok(oidc_ficha::identidad(cfg, &datos))
    }
}
