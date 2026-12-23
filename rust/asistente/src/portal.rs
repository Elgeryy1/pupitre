//! Hablar con el portal, y limpiar lo que viene de él.
use crate::Fallo;
use reqwest::{Method, blocking::Client, redirect};
use serde_json::{Value, json};
use std::{
    io::Read,
    net::{IpAddr, ToSocketAddrs},
    sync::{Mutex, OnceLock},
    time::{Duration, Instant},
};
use unicode_general_category::{GeneralCategory as C, get_general_category};

/// Lo que contesta el portal: JSON, o los bytes de una imagen.
pub enum Dato {
    Json(Value),
    Bytes(Vec<u8>),
}

/// Una variable de entorno. En Windows, si el programa que nos abre no la pasa, la de la cuenta:
/// así la clave no hace falta escribirla en ninguna configuración.
pub fn variable(nombre: &str) -> String {
    let v = std::env::var(nombre).unwrap_or_default().trim().to_string();
    #[cfg(windows)]
    if v.is_empty() || v.starts_with("${") {
        return winreg::RegKey::predef(winreg::enums::HKEY_CURRENT_USER)
            .open_subkey("Environment")
            .and_then(|k| k.get_value::<String, _>(nombre))
            .map(|v| v.trim().to_string())
            .unwrap_or_default();
    }
    v
}

/// ¿Es de este equipo o de una red privada? Por una dirección pública la clave no viaja sin cifrar.
fn privada(d: IpAddr) -> bool {
    match d {
        IpAddr::V4(d) => {
            let [a, b, ..] = d.octets();
            d.is_loopback()
                || d.is_private()
                || d.is_link_local()
                || (a == 100 && (64..128).contains(&b))
        }
        IpAddr::V6(d) => match d.to_ipv4_mapped() {
            Some(v4) => privada(IpAddr::V4(v4)),
            None => d.is_loopback() || d.is_unique_local() || d.is_unicast_link_local(),
        },
    }
}

pub struct Portal {
    pub url: String,
    clave: String,
    abre: OnceLock<Client>,
    visto: Mutex<Option<(Instant, Value)>>,
}

const SIN_CONEXION: &str =
    "No hay conexión con el portal. Comprueba que está en marcha y que este equipo está en su red.";

impl Portal {
    pub fn new() -> Self {
        Portal {
            url: variable("PUPITRE_URL").trim_end_matches('/').to_string(),
            clave: variable("PUPITRE_CLAVE"),
            abre: OnceLock::new(),
            visto: Mutex::new(None),
        }
    }

    fn abrir(&self) -> Result<&Client, Fallo> {
        if let Some(c) = self.abre.get() {
            return Ok(c);
        }
        const MAL: &str = "Falta la dirección del portal, o no es válida: revisa la variable PUPITRE_URL. Tiene esta forma: http://pupitre.local:8088";
        let x = url::Url::parse(&self.url).map_err(|_| MAL)?;
        // Solo «http(s)://equipo:puerto»: ni usuario, ni ruta, ni consulta.
        let resto = self.url.split_once("://").map_or("", |p| p.1);
        if !matches!(x.scheme(), "http" | "https")
            || x.port() == Some(0)
            || resto.is_empty()
            || resto.contains(['/', '\\', '?', '#', '@'])
            || resto.contains(char::is_whitespace)
        {
            return Err(MAL.into());
        }
        let bien = self.clave.strip_prefix("pup_").is_some_and(|c| {
            (20..=90).contains(&c.len())
                && c.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
        });
        if !bien {
            return Err("Falta la clave de API, o no es una clave de Pupitre: revisa la variable PUPITRE_CLAVE. Se crea en el portal, en «API». No la escribas en la conversación.".into());
        }
        if x.scheme() == "http" {
            const PERDIDO: &str =
                "No se encuentra el portal: revisa PUPITRE_URL y que este equipo esté en su red.";
            let nombre = x.host_str().ok_or(MAL)?.trim_matches(['[', ']']);
            let dirs: Vec<_> = (nombre, 0)
                .to_socket_addrs()
                .map_err(|_| PERDIDO)?
                .collect();
            if dirs.is_empty() {
                return Err(PERDIDO.into());
            }
            if !dirs.iter().all(|d| privada(d.ip())) {
                return Err("Esa dirección es pública y va sin cifrar: cualquiera por el camino vería la clave. Usa https.".into());
            }
        }
        // Ni redirecciones (la clave no se va detrás) ni proxy.
        let mut c = Client::builder()
            .redirect(redirect::Policy::none())
            .no_proxy();
        let ca = variable("PUPITRE_CA");
        if !ca.is_empty() {
            const CA: &str = "No se puede leer el certificado de PUPITRE_CA.";
            let pem = std::fs::read(ca).map_err(|_| CA)?;
            let raices = reqwest::Certificate::from_pem_bundle(&pem).map_err(|_| CA)?;
            if raices.is_empty() {
                return Err(CA.into());
            }
            // Como en Python: con autoridad propia, solo se confía en ella.
            c = c.tls_built_in_root_certs(false);
            for r in raices {
                c = c.add_root_certificate(r);
            }
        }
        let c = c
            .build()
            .map_err(|_| "No se puede preparar la conexión segura con el portal.")?;
        Ok(self.abre.get_or_init(|| c))
    }

    /// `cuerpo` es el JSON de un POST; `crudo`, los bytes de un archivo.
    pub fn pide_con(
        &self,
        metodo: Method,
        ruta: &str,
        cuerpo: Option<Value>,
        crudo: Option<Vec<u8>>,
        espera: u64,
    ) -> Result<Dato, Fallo> {
        let mut p = self
            .abrir()?
            .request(metodo.clone(), format!("{}/api/{ruta}", self.url))
            .timeout(Duration::from_secs(espera))
            .bearer_auth(&self.clave)
            .header("user-agent", "pupitre-mcp");
        if let Some(b) = crudo {
            p = p.header("content-type", "application/octet-stream").body(b);
        } else if metodo == Method::POST {
            let j = cuerpo.unwrap_or_else(|| json!({}));
            p = p
                .header("content-type", "application/json")
                .body(j.to_string());
        }
        let r = p.send().map_err(|e| {
            if format!("{e:?}").contains("InvalidCertificate") {
                "El certificado del portal no es de confianza en este equipo. Descarga /raiz.crt del portal y pon su ruta en PUPITRE_CA."
            } else {
                SIN_CONEXION
            }
        })?;
        let estado = r.status();
        let es_json = r
            .headers()
            .get("content-type")
            .and_then(|v| v.to_str().ok())
            .is_some_and(|v| {
                v.split(';')
                    .next()
                    .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
            });
        let tope = if estado.is_success() { 20 << 20 } else { 65536 };
        let mut x = Vec::new();
        r.take(tope).read_to_end(&mut x).map_err(|_| SIN_CONEXION)?;
        if estado.is_success() {
            return if es_json {
                Ok(Dato::Json(
                    serde_json::from_slice(&x).map_err(|_| SIN_CONEXION)?,
                ))
            } else {
                Ok(Dato::Bytes(x))
            };
        }
        let d: Value = serde_json::from_slice(&x).unwrap_or_default();
        if estado.as_u16() == 401 {
            return Err("El portal no acepta la clave: puede haber caducado o estar anulada. Crea otra en «API».".into());
        }
        if d["falta_permiso"].as_bool() == Some(true) {
            return Err("Es el escritorio de otra persona. Usa «pedir_accion» con accion «trabajar_en_escritorio» y espera a que se apruebe en el portal.".into());
        }
        let que = d["error"].as_str().filter(|t| !t.is_empty());
        let que = que.map_or_else(|| format!("error {}", estado.as_u16()), str::to_string);
        Err(format!("Pupitre dice: {}", self.limpio(&que, 400)).into())
    }

    fn json(&self, d: Dato) -> Result<Value, Fallo> {
        match d {
            Dato::Json(v) => Ok(v),
            Dato::Bytes(_) => {
                Err("El portal no ha contestado lo que se esperaba: revisa PUPITRE_URL.".into())
            }
        }
    }

    pub fn get(&self, ruta: &str) -> Result<Value, Fallo> {
        self.json(self.pide_con(Method::GET, ruta, None, None, 30)?)
    }

    pub fn post(&self, ruta: &str, cuerpo: Value) -> Result<Value, Fallo> {
        self.json(self.pide_con(Method::POST, ruta, Some(cuerpo), None, 30)?)
    }

    /// El estado del portal, que se reaprovecha un segundo.
    pub fn estado(&self) -> Result<Value, Fallo> {
        let mut visto = self.visto.lock().unwrap_or_else(|e| e.into_inner());
        if let Some((cuando, d)) = &*visto
            && cuando.elapsed() <= Duration::from_secs(1)
        {
            return Ok(d.clone());
        }
        let d = self.get("estado")?;
        *visto = Some((Instant::now(), d.clone()));
        Ok(d)
    }

    pub fn olvidar_estado(&self) {
        *self.visto.lock().unwrap_or_else(|e| e.into_inner()) = None;
    }

    /// Sin caracteres de control ni invisibles (sirven para esconder texto), recortado y sin la clave.
    pub fn limpio(&self, t: &str, largo: usize) -> String {
        let mut t: String = t
            .chars()
            .filter(|&c| {
                c == '\n'
                    || c == '\t'
                    || !matches!(
                        get_general_category(c),
                        C::Control
                            | C::Format
                            | C::Surrogate
                            | C::PrivateUse
                            | C::Unassigned
                            | C::LineSeparator
                            | C::ParagraphSeparator
                    )
            })
            .collect();
        if !self.clave.is_empty() {
            t = t.replace(&self.clave, "•••");
        }
        match t.char_indices().nth(largo) {
            Some((i, _)) => format!("{}…", &t[..i]),
            None => t,
        }
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn redes_privadas() {
        for d in [
            "127.0.0.1",
            "10.1.2.3",
            "172.20.0.1",
            "192.168.1.9",
            "100.64.0.1",
            "169.254.1.1",
            "::1",
            "fd00::1",
            "fe80::1",
            "::ffff:192.168.0.1",
        ] {
            assert!(privada(d.parse().unwrap()), "{d}");
        }
        for d in [
            "8.8.8.8",
            "100.128.0.1",
            "172.32.0.1",
            "2001:4860::1",
            "::ffff:8.8.8.8",
            "0.0.0.0",
        ] {
            assert!(!privada(d.parse().unwrap()), "{d}");
        }
    }
}
