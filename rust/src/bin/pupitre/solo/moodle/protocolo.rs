//! LTI 1.3 Advantage: el protocolo con el que Moodle y otras aulas virtuales abren Pupitre. Aquí no se toca la base de datos.
use super::{claves_firma::Publica, http_proveedor::analizar, oidc_ficha, *};
use reqwest::{
    Certificate,
    blocking::Client,
    header::{AUTHORIZATION, HeaderMap, HeaderValue, LINK},
    redirect::Policy,
};
use ring::signature::{RSA_PKCS1_SHA256, RsaKeyPair};
use rsa::{
    PrivateKey, PublicKey,
    pkcs1::{DecodeRsaPrivateKey, DecodeRsaPublicKey},
    pkcs8::{DecodePrivateKey, DecodePublicKey, EncodePrivateKey, EncodePublicKey, LineEnding},
    traits::PublicKeyParts,
};
use std::{
    io::Read,
    net::{IpAddr, SocketAddr, ToSocketAddrs},
    time::Instant,
};

const CLAIM: &str = "https://purl.imsglobal.org/spec/lti/claim/";
const DL: &str = "https://purl.imsglobal.org/spec/lti-dl/claim/";
const NOTAS: &str = "https://purl.imsglobal.org/spec/lti-ags/claim/endpoint";
const LISTA: &str = "https://purl.imsglobal.org/spec/lti-nrps/claim/namesroleservice";
const VER_NOTAS: &str = "https://purl.imsglobal.org/spec/lti-ags/scope/result.readonly";
pub(super) const PONER_NOTAS: &str = "https://purl.imsglobal.org/spec/lti-ags/scope/score";
pub(super) const VER_LISTA: &str =
    "https://purl.imsglobal.org/spec/lti-nrps/scope/contextmembership.readonly";
const PAPEL: &str = "http://purl.imsglobal.org/vocab/lis/v2/membership#";
const RECURSO: &str = "LtiResourceLinkRequest";
pub(super) const ELEGIR: &str = "LtiDeepLinkingRequest";
const TOPE: usize = 1024 * 1024;
const PLAZO: Duration = Duration::from_secs(12);

/// Lo que sale mal: algo que se dice a quien lo pide, algo que puede funcionar si se repite, o una avería.
pub(super) enum Mal {
    No(u16, String),
    /// Una negativa ya escrita por otra pieza.
    Aviso(Box<Respuesta>),
    Luego(String),
    Interno(Error),
}
pub(super) type Bien<T> = Result<T, Mal>;
impl From<Error> for Mal {
    fn from(e: Error) -> Self {
        Self::Interno(e)
    }
}
impl From<rusqlite::Error> for Mal {
    fn from(e: rusqlite::Error) -> Self {
        Self::Interno(e.into())
    }
}
impl From<serde_json::Error> for Mal {
    fn from(e: serde_json::Error) -> Self {
        Self::Interno(e.into())
    }
}
impl From<recursos::Fallo> for Mal {
    fn from(e: recursos::Fallo) -> Self {
        match e {
            recursos::Fallo::Aviso(e, m) => Self::No(e.as_u16(), m),
            recursos::Fallo::Hecho(c) => Self::Aviso(Box::new(c.respuesta)),
            recursos::Fallo::Interno(e) => Self::Interno(e),
        }
    }
}
pub(super) fn no<T>(codigo: u16, m: impl Into<String>) -> Bien<T> {
    Err(Mal::No(codigo, m.into()))
}
fn luego<T>(m: impl Into<String>) -> Bien<T> {
    Err(Mal::Luego(m.into()))
}

// Direcciones
/// Este equipo, las de enlace local (metadatos de la nube) y las que no son de nadie. Las privadas sí valen: el Moodle del centro suele estar en una.
fn vedada(ip: IpAddr) -> bool {
    match ip {
        IpAddr::V4(a) => {
            a.is_loopback()
                || a.is_link_local()
                || a.is_multicast()
                || a.is_unspecified()
                || a.octets()[0] >= 240
        }
        IpAddr::V6(a) => {
            if let Some(v4) = a.to_ipv4_mapped() {
                return vedada(v4.into());
            }
            // Las reservadas por el IETF: todo lo que no es unicast global, local única ni multidifusión.
            let s = a.segments()[0];
            let suelta = (0x2000..0x4000).contains(&s) || (0xfc00..0xfe00).contains(&s);
            !suelta
        }
    }
}

/// El nodo tal como está escrito, en minúsculas y sin corchetes.
pub(super) fn nodo(url: &str) -> String {
    let resto = url.split_once("://").map_or("", |(_, r)| r);
    let sitio = resto.split(['/', '?', '#']).next().unwrap_or_default();
    let sitio = sitio.rsplit('@').next().unwrap_or_default();
    let nodo = match sitio.strip_prefix('[') {
        Some(v6) => v6.split(']').next(),
        None => sitio.split(':').next(),
    };
    nodo.unwrap_or_default().to_lowercase()
}

pub(super) fn en_casa(nodo: &str) -> bool {
    nodo == "localhost" || nodo.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback())
}

/// https, o http solo hacia este mismo equipo, y nunca a una dirección vedada.
pub(super) fn destino(url: &str, que: &str) -> Bien<()> {
    analizar(url, que).or_else(|m| no(400, m))?;
    let nodo = nodo(url);
    if nodo.parse().is_ok_and(vedada) && !en_casa(&nodo) {
        return no(400, format!("{que} no lleva a un aula virtual."));
    }
    Ok(())
}

pub(super) fn origen_de(url: &str) -> Option<String> {
    let (esquema, resto) = url.split_once("://")?;
    let esquema = esquema.to_lowercase();
    let sitio = resto.split(['/', '?', '#']).next()?;
    let sitio = sitio.rsplit('@').next()?;
    let puerto = match sitio.rsplit_once(':') {
        Some((_, p)) if !p.ends_with(']') && !p.is_empty() => p.parse::<u16>().ok()?,
        _ if esquema == "https" => 443,
        _ => 80,
    };
    Some(format!("{esquema}://{}:{puerto}", nodo(url)))
}

/// Se mira la dirección que se va a usar, no la que tenía el nombre al darlo de alta.
fn resolver(url: &Url, escrito: &str) -> Option<Vec<SocketAddr>> {
    let puerto = url.port_or_known_default()?;
    let mut l: Vec<_> = match url.host()? {
        url::Host::Domain(n) => (n, puerto).to_socket_addrs().ok()?.collect(),
        url::Host::Ipv4(a) => vec![(a, puerto).into()],
        url::Host::Ipv6(a) => vec![(a, puerto).into()],
    };
    if !en_casa(escrito) {
        l.retain(|a| !vedada(a.ip()));
    }
    (!l.is_empty()).then_some(l)
}

/// Estado, cabeceras y texto. Sin redirecciones ni intermediarios del entorno: podrían llevar la petición a otro sitio.
fn pedir(
    url: &str,
    ca: &str,
    cabeceras: &[(&'static str, String)],
    cuerpo: Option<Vec<u8>>,
) -> Bien<(u16, HeaderMap, String)> {
    destino(url, "La dirección")?;
    let escrito = nodo(url);
    let hablar = || -> Result<Bien<(u16, HeaderMap, Vec<u8>)>, Error> {
        let limite = Instant::now() + PLAZO;
        let u = Url::parse(url)?;
        let donde = resolver(&u, &escrito).ok_or("dirección no permitida")?;
        let mut cliente = Client::builder().no_proxy().redirect(Policy::none());
        if let Some(n) = u.domain() {
            cliente = cliente.resolve_to_addrs(n, &donde);
        }
        if u.scheme() == "https" && !ca.is_empty() {
            cliente = cliente.tls_built_in_root_certs(false);
            for c in Certificate::from_pem_bundle(ca.as_bytes())? {
                cliente = cliente.add_root_certificate(c);
            }
        }
        let cliente = cliente.timeout(PLAZO).build()?;
        let mut p = match cuerpo {
            Some(c) => cliente.post(u).body(c),
            None => cliente.get(u),
        };
        for (k, v) in cabeceras {
            let mut v = HeaderValue::from_str(v)?;
            v.set_sensitive(*k == AUTHORIZATION.as_str());
            p = p.header(*k, v);
        }
        let mut r = p.send()?;
        let (estado, cab) = (r.status().as_u16(), r.headers().clone());
        let (mut dato, mut trozo) = (Vec::new(), [0; 16384]);
        loop {
            let n = r.read(&mut trozo)?;
            if n == 0 {
                return Ok(Ok((estado, cab, dato)));
            }
            dato.extend_from_slice(&trozo[..n]);
            if dato.len() > TOPE {
                return Ok(luego("respuesta demasiado grande"));
            }
            if Instant::now() > limite {
                return Err("tarda demasiado".into());
            }
        }
    };
    match hablar() {
        Ok(r) => r.map(|(e, c, d)| (e, c, String::from_utf8_lossy(&d).into_owned())),
        Err(_) => {
            eprintln!("{escrito}: no se puede hablar con el aula virtual.");
            luego("no se puede hablar con el aula virtual")
        }
    }
}

/// El objeto JSON, o uno vacío.
pub(super) fn objeto(texto: &str) -> Value {
    serde_json::from_str(texto)
        .ok()
        .filter(Value::is_object)
        .unwrap_or_else(|| json!({}))
}

// Claves
fn en64(b: &[u8]) -> String {
    Base64UrlUnpadded::encode_string(b)
}

fn sin_ceros(b: &[u8]) -> &[u8] {
    let i = b.iter().position(|x| *x != 0).unwrap_or(b.len());
    &b[i..]
}

/// Lo que se copia de la página de claves de la plataforma, o una clave pública PEM. Devuelve claves públicas RSA en formato JWK.
pub(super) fn claves_pegadas(v: &Value) -> Bien<Vec<Value>> {
    let texto = v.as_str().unwrap_or_default().trim();
    if texto.contains("PRIVATE") {
        return no(
            400,
            "Eso es una clave privada. Pupitre solo necesita la pública.",
        );
    }
    let sacar = || -> Option<Vec<Value>> {
        if texto.chars().count() > 50000 {
            return None;
        }
        if !texto.starts_with('{') {
            let k = PublicKey::from_public_key_pem(texto)
                .or_else(|_| PublicKey::from_pkcs1_pem(texto).map_err(|_| ()))
                .ok()?;
            let (n, e) = (k.n_bytes(), k.e_bytes());
            let n = sin_ceros(&n);
            return Some(if bits(n) < 2048 {
                vec![]
            } else {
                vec![json!({"kty":"RSA","n":en64(n),"e":en64(sin_ceros(&e))})]
            });
        }
        let mut res = vec![];
        for x in objeto(texto)["keys"].as_array()? {
            if !x.is_object() {
                return None;
            }
            if x["kty"] != "RSA" || !(x["use"].is_null() || x["use"] == "sig") {
                continue;
            }
            let Publica::Rsa { n, e } = Publica::de_jwk(x)? else {
                return None;
            };
            if e.last()? % 2 == 0 {
                return None;
            }
            if x.get("d").is_none() && bits(&n) >= 2048 {
                let campos = ["kty", "n", "e", "kid"].into_iter();
                let l = campos.filter(|c| x[*c].is_string());
                res.push(l.map(|c| (c.to_owned(), x[c].clone())).collect());
            }
        }
        Some(res)
    };
    match sacar() {
        Some(l) if (1..=20).contains(&l.len()) => Ok(l),
        _ => no(
            400,
            "Pega el contenido de la página de claves de la plataforma, o su clave pública RSA (empieza por «-----BEGIN PUBLIC KEY-----»).",
        ),
    }
}

fn bits(n: &[u8]) -> usize {
    (n.len() * 8).saturating_sub(n.first().map_or(0, |b| b.leading_zeros() as usize))
}

/// Clave privada con la que firma Pupitre, en PEM.
pub(super) fn par() -> Result<String, Error> {
    let k = PrivateKey::new(&mut rand::rng(), 2048)?;
    Ok(k.to_pkcs8_pem(LineEnding::LF)?.to_string())
}

pub(super) struct Firma {
    par: RsaKeyPair,
    kid: String,
    pub jwk: Value,
    pub publica: String,
}
impl Firma {
    pub(super) fn nueva(pem: &str) -> Result<Self, Error> {
        let mala = |_| "La clave de Moodle guardada no es válida.";
        let k = PrivateKey::from_pkcs8_pem(pem)
            .or_else(|_| PrivateKey::from_pkcs1_pem(pem).map_err(|_| ()))
            .map_err(mala)?;
        let der = k
            .to_pkcs8_der()
            .map_err(|_| "La clave de Moodle guardada no es válida.")?;
        let par = RsaKeyPair::from_pkcs8(der.as_bytes())
            .map_err(|_| "La clave de Moodle guardada no es válida.")?;
        let publica = k.to_public_key();
        let (n, e) = (
            en64(sin_ceros(&publica.n().to_be_bytes())),
            en64(sin_ceros(&publica.e().to_be_bytes())),
        );
        let kid = sesion::sha256(&format!(r#"{{"e": "{e}", "kty": "RSA", "n": "{n}"}}"#));
        let kid = kid[..16].to_owned();
        Ok(Self {
            publica: publica.to_public_key_pem(LineEnding::LF)?,
            jwk: json!({"kty":"RSA","n":n,"e":e,"use":"sig","alg":"RS256","kid":kid}),
            kid,
            par,
        })
    }

    fn firmar(&self, mut datos: Value) -> Result<String, Error> {
        let ya = segundos()? as i64;
        datos["iat"] = json!(ya);
        datos["exp"] = json!(ya + 300);
        let cab = json!({"alg":"RS256","typ":"JWT","kid":self.kid}).to_string();
        let texto = format!(
            "{}.{}",
            en64(cab.as_bytes()),
            en64(datos.to_string().as_bytes())
        );
        let mut firma = vec![0; self.par.public().modulus_len()];
        self.par
            .sign(
                &RSA_PKCS1_SHA256,
                &ring::rand::SystemRandom::new(),
                texto.as_bytes(),
                &mut firma,
            )
            .map_err(|_| "No se ha podido firmar.")?;
        Ok(format!("{texto}.{}", en64(&firma)))
    }
}

// Lo que llega
/// «docente», «alumno» o nada. Solo cuenta el papel en el curso: los de sistema o de institución no dan nada.
fn papel(roles: &Value) -> Option<&'static str> {
    let tiene = |cual: &str| {
        roles.as_array().into_iter().flatten().any(|x| {
            x.as_str()
                .is_some_and(|x| x.strip_prefix(PAPEL).unwrap_or(x) == cual)
        })
    };
    if tiene("Instructor") {
        Some("docente")
    } else {
        tiene("Learner").then_some("alumno")
    }
}

/// Como `" ".join(v.split())` de Python.
pub(super) fn junto(v: &str) -> String {
    v.split(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c))
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}

/// Texto de una sola línea, o vacío si no lo es.
pub(super) fn linea(v: &Value, maximo: usize) -> String {
    junto(v.as_str().unwrap_or_default())
        .chars()
        .filter(|c| imprimible(*c))
        .take(maximo)
        .collect()
}

fn identificador(v: &Value) -> Option<&str> {
    v.as_str()
        .filter(|s| (1..=255).contains(&s.chars().count()) && s.chars().all(imprimible))
}

/// Un aula virtual dada de alta. Comprueba lo que firma y le pide permisos para sus servicios.
pub(super) struct Plataforma {
    /// emisor, cliente, despliegue, entrada, permisos, claves_url, claves, ca.
    pub c: Value,
    firma: Arc<Firma>,
    suyas: Vec<Option<String>>,
    claves: Mutex<(Vec<oidc_ficha::Clave>, Option<Instant>)>,
    permisos: Mutex<HashMap<String, (String, Instant)>>,
}

fn suyo<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

impl Plataforma {
    pub(super) fn nueva(c: Value, firma: Arc<Firma>) -> Self {
        let suyas = ["emisor", "entrada", "permisos"].map(|k| origen_de(texto_de(&c, k)));
        Self {
            suyas: suyas.into(),
            c,
            firma,
            claves: Default::default(),
            permisos: Default::default(),
        }
    }

    fn dato(&self, k: &str) -> &str {
        texto_de(&self.c, k)
    }

    /// Las direcciones que vienen dentro de un mensaje solo valen si son de la propia plataforma.
    fn suya<'a>(&self, url: &'a Value) -> Option<&'a str> {
        let url = url.as_str()?;
        let o = origen_de(url)?;
        let limpia = url.split_once('#').is_none_or(|(_, f)| f.is_empty());
        (destino(url, "La dirección").is_ok() && limpia && self.suyas.contains(&Some(o)))
            .then_some(url)
    }

    pub(super) fn leer_claves(&self) -> Bien<Value> {
        match pedir(self.dato("claves_url"), self.dato("ca"), &[], None) {
            Ok((200, _, t)) if !objeto(&t).as_object().is_none_or(|o| o.is_empty()) => {
                Ok(objeto(&t))
            }
            Err(Mal::Interno(e)) => Err(Mal::Interno(e)),
            Err(Mal::No(c, m)) => no(c, m),
            _ => no(502, "No se han podido leer las claves del aula virtual."),
        }
    }

    fn clave(&self, p: &mut oidc_ficha::Partes<'_>) -> Bien<Option<oidc_ficha::Clave>> {
        let pegadas = self.c["claves"].as_array().filter(|l| !l.is_empty());
        if let Some(l) = pegadas {
            let mut l = l.clone();
            l.retain(|x| x["kid"].is_null() || p.kid.as_deref().is_none_or(|kid| x["kid"] == kid));
            p.kid = None;
            return Ok(p.elegir(&oidc_ficha::claves(&json!({"keys":l}))).cloned());
        }
        {
            let g = suyo(&self.claves);
            let hay = p.elegir(&g.0).cloned();
            let reciente = g.1.is_some_and(|t| t.elapsed() <= Duration::from_secs(60));
            if hay.is_some() || (!g.0.is_empty() && reciente) {
                return Ok(hay);
            }
        }
        let l = oidc_ficha::claves(&self.leer_claves()?);
        let hay = p.elegir(&l).cloned();
        *suyo(&self.claves) = (l, Some(Instant::now()));
        Ok(hay)
    }

    /// Firma, emisor, cliente, caducidad y nonce, y lo que añade LTI: solo RS256 y ninguna otra audiencia.
    fn comprobar(&self, ficha: &str, nonce: &str) -> Bien<Value> {
        let ahora = segundos()?;
        let mirar = || -> Bien<Option<Value>> {
            let Some(mut p) = oidc_ficha::partir(ficha).filter(|p| p.algoritmo == "RS256") else {
                return Ok(None);
            };
            let Some(k) = self.clave(&mut p)? else {
                return Ok(None);
            };
            Ok(p.comprobar(&k, &self.c, nonce, None, ahora))
        };
        let cliente = &self.c["cliente"];
        match mirar()? {
            Some(d)
                if (d["aud"] == *cliente || d["aud"] == json!([cliente]))
                    && ahora - d["iat"].as_f64().unwrap_or_default() <= 600. =>
            {
                Ok(d)
            }
            _ => no(403, "La respuesta del aula virtual no es válida."),
        }
    }

    /// Un mensaje de entrada ya comprobado y reducido a lo que se usa.
    pub(super) fn entrada(&self, ficha: &str, nonce: &str) -> Bien<Value> {
        let d = self.comprobar(ficha, nonce)?;
        let c = |n: &str| &d[format!("{CLAIM}{n}")];
        let tipo = c("message_type").as_str().unwrap_or_default();
        if c("version") != "1.3.0" || ![RECURSO, ELEGIR].contains(&tipo) {
            return no(
                403,
                "El aula virtual ha enviado un mensaje que Pupitre no entiende.",
            );
        }
        if c("deployment_id") != &self.c["despliegue"] {
            return no(
                403,
                "Esta herramienta está instalada en el aula virtual con otro ID de despliegue.",
            );
        }
        let Some(rol) = papel(c("roles")) else {
            return no(
                403,
                "El aula virtual no dice si en este curso eres docente o alumno.",
            );
        };
        let Some(curso) = identificador(&c("context")["id"]) else {
            return no(403, "El aula virtual no dice desde qué curso entras.");
        };
        let titulo = |n| linea(&c("context")["title"], n);
        let mut nombre = linea(&c("context")["label"], 60);
        if nombre.is_empty() {
            nombre = titulo(60);
        }
        let mut res = json!({"tipo":tipo,"sub":d["sub"],"nombre":linea(&d["name"],60),"rol":rol,"destino":c("target_link_uri"),
            "pupitre":identificador(&c("custom")["pupitre"]),
            "curso":{"id":curso,"nombre":nombre,"titulo":titulo(120)},
            "lista":self.suya(&d[LISTA]["context_memberships_url"]),
            "moodle":c("tool_platform")["product_family_code"]=="moodle"});
        let tiene = |v: &Value, que: &str| v.as_array().is_some_and(|l| l.iter().any(|x| x == que));
        if tipo == RECURSO {
            let enlace = c("resource_link");
            let Some(id) = identificador(&enlace["id"]) else {
                return no(403, "El aula virtual no dice desde qué actividad entras.");
            };
            res["enlace"] = json!(id);
            res["titulo"] = json!(linea(&enlace["title"], 120));
            res["columna"] = json!(
                self.suya(&d[NOTAS]["lineitem"])
                    .filter(|_| tiene(&d[NOTAS]["scope"], PONER_NOTAS))
            );
            return Ok(res);
        }
        let a = &d[format!("{DL}deep_linking_settings")];
        let Some(volver) = self
            .suya(&a["deep_link_return_url"])
            .filter(|_| tiene(&a["accept_types"], "ltiResourceLink"))
        else {
            return no(
                403,
                "El aula virtual pide elegir contenido de una forma que Pupitre no admite.",
            );
        };
        res["volver"] = json!(volver);
        res["datos"] = json!(a["data"].as_str());
        res["con_nota"] = json!(a["accept_lineitem"] != false);
        Ok(res)
    }

    // Lo que sale
    /// Respuesta firmada a «elegir contenido». Sin elementos, vuelve sin cambiar nada.
    pub(super) fn elegido(&self, x: &Value, elementos: Value) -> Result<String, Error> {
        let mut d = json!({"iss":self.c["cliente"],"aud":self.c["emisor"],"nonce":azar()});
        for (k, v) in [
            ("deployment_id", self.c["despliegue"].clone()),
            ("message_type", json!("LtiDeepLinkingResponse")),
            ("version", json!("1.3.0")),
        ] {
            d[format!("{CLAIM}{k}")] = v;
        }
        d[format!("{DL}content_items")] = elementos;
        if !x["datos"].is_null() {
            d[format!("{DL}data")] = x["datos"].clone();
        }
        self.firma.firmar(d)
    }

    /// Permiso temporal para un servicio de la plataforma. Se guarda hasta poco antes de que caduque.
    pub(super) fn permiso(&self, ambito: &str) -> Bien<String> {
        if let Some((f, hasta)) = suyo(&self.permisos).get(ambito)
            && Instant::now() < *hasta
        {
            return Ok(f.clone());
        }
        let (url, cliente) = (self.dato("permisos"), self.dato("cliente"));
        let prueba = self
            .firma
            .firmar(json!({"iss":cliente,"sub":cliente,"aud":url,"jti":azar()}))?;
        let cuerpo = form_urlencoded::Serializer::new(String::new())
            .append_pair("grant_type", "client_credentials")
            .append_pair(
                "client_assertion_type",
                "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            )
            .append_pair("client_assertion", &prueba)
            .append_pair("scope", ambito)
            .finish();
        let cab = [
            ("accept", "application/json".to_owned()),
            (
                "content-type",
                "application/x-www-form-urlencoded".to_owned(),
            ),
        ];
        let (estado, _, t) = pedir(url, self.dato("ca"), &cab, Some(cuerpo.into_bytes()))?;
        if estado >= 500 || estado == 429 {
            return luego(format!("el aula virtual responde {estado}"));
        }
        let d = objeto(&t);
        let vale = |s: &&str| {
            (1..=4000).contains(&s.len()) && s.bytes().all(|b| (0x21..=0x7e).contains(&b))
        };
        let Some(ficha) = d["access_token"]
            .as_str()
            .filter(vale)
            .filter(|_| estado == 200)
        else {
            return no(
                502,
                match d["error"].as_str() {
                    Some("invalid_scope") => {
                        "El aula virtual no tiene activado ese servicio para Pupitre."
                    }
                    Some("invalid_client") => "El aula virtual no reconoce el ID de cliente.",
                    _ => {
                        "El aula virtual no acepta la firma de Pupitre. Revisa la clave pública que pusiste allí."
                    }
                },
            );
        };
        let dura = d
            .get("expires_in")
            .map_or(3600, |v| v.as_i64().unwrap_or(0));
        let dura =
            Duration::from_secs(u64::try_from(dura.min(3600).saturating_sub(60)).unwrap_or(0));
        suyo(&self.permisos).insert(ambito.to_owned(), (ficha.to_owned(), Instant::now() + dura));
        Ok(ficha.to_owned())
    }

    fn servicio(
        &self,
        url: &str,
        ambito: &str,
        tipo: &str,
        cuerpo: Option<Value>,
    ) -> Bien<(u16, HeaderMap, String)> {
        if self.suya(&json!(url)).is_none() {
            return no(502, "La dirección no es del aula virtual.");
        }
        let clase = if cuerpo.is_some() {
            "content-type"
        } else {
            "accept"
        };
        let mut otra = false;
        let r = loop {
            let cab = [
                ("authorization", format!("Bearer {}", self.permiso(ambito)?)),
                (clase, tipo.to_owned()),
            ];
            let datos = cuerpo.as_ref().map(|v| v.to_string().into_bytes());
            let r = pedir(url, self.dato("ca"), &cab, datos)?;
            if r.0 != 401 || otra {
                break r;
            }
            otra = true;
            suyo(&self.permisos).remove(ambito); // pudo anularlo antes de tiempo
        };
        if r.0 >= 500 || matches!(r.0, 401 | 408 | 429) {
            return luego(format!("el aula virtual responde {}", r.0));
        }
        Ok(r)
    }

    /// Una nota ya publicada. Repetirla no la duplica: el sello es siempre el de la publicación y la plataforma rechaza uno que no sea posterior.
    pub(super) fn poner_nota(&self, columna: &str, sub: &str, n: &Nota) -> Bien<()> {
        let cuando = chrono::DateTime::from_timestamp(n.sello, 0)
            .ok_or("Sello no válido.")
            .map_err(|e| Mal::Interno(e.into()))?
            .format("%Y-%m-%dT%H:%M:%S.000+00:00")
            .to_string();
        let mut d = json!({"userId":sub,"timestamp":cuando,"activityProgress":"Completed"});
        match n.nota {
            None => d["gradingProgress"] = json!("PendingManual"), // sin nota, la que hubiera se quita
            Some(x) => {
                d["scoreGiven"] = json!(x);
                d["scoreMaximum"] = json!(n.maximo);
                d["comment"] = json!(n.comentario);
                d["gradingProgress"] = json!("FullyGraded");
            }
        }
        let (estado, ..) = self.servicio(
            &en_ruta(columna, "scores", None),
            PONER_NOTAS,
            "application/vnd.ims.lis.v1.score+json",
            Some(d),
        )?;
        match estado {
            200 | 201 | 202 | 204 => Ok(()),
            // ¿Es la nuestra, que llegó aunque se cortara la respuesta, o hay otra más nueva?
            409 if self.ya_esta(columna, sub, n)? => Ok(()),
            409 => no(
                409,
                "El aula virtual ya tiene una nota posterior de esta persona. Publícala otra vez si quieres cambiarla.",
            ),
            404 => no(502, "La actividad ya no existe en el aula virtual."),
            403 => no(502, "El aula virtual no deja poner notas en esa actividad."),
            400 => no(
                502,
                "El aula virtual no acepta la nota. Comprueba que esa persona sigue siendo alumna del curso.",
            ),
            _ => no(
                502,
                format!("El aula virtual no acepta la nota ({estado})."),
            ),
        }
    }

    fn ya_esta(&self, columna: &str, sub: &str, n: &Nota) -> Bien<bool> {
        let (estado, _, t) = self.servicio(
            &en_ruta(columna, "results", Some(sub)),
            VER_NOTAS,
            "application/vnd.ims.lis.v2.resultcontainer+json",
            None,
        )?;
        let Ok(Value::Array(l)) = serde_json::from_str(&t) else {
            return Ok(false);
        };
        if estado != 200 || !l.iter().all(Value::is_object) {
            return Ok(false);
        }
        let Some(nota) = n.nota else {
            return Ok(l.iter().all(|x| x["resultScore"].is_null()));
        };
        let texto = |s: &str| linea(&json!(s), 5000);
        Ok(l.iter().any(|x| {
            let quien = match &x["userId"] {
                Value::String(s) => s == sub,
                Value::Number(v) => v.to_string() == sub,
                _ => false,
            };
            let maximo = x["resultMaximum"]
                .as_f64()
                .filter(|m| *m != 0.)
                .unwrap_or(1.);
            quien
                && x["resultScore"]
                    .as_f64()
                    .is_some_and(|r| (r / maximo - nota / n.maximo).abs() < 0.0005)
                && linea(&x["comment"], 5000) == texto(&n.comentario)
        }))
    }

    /// El papel de cada identificador del curso entero. Si falta un trozo, falla: con media lista se daría de baja a quien no toca.
    pub(super) fn miembros(&self, url: &str) -> Bien<HashMap<String, &'static str>> {
        let sigue = fancy_regex::Regex::new(r#"<([^>]+)>\s*;[^,]*rel="?next"?"#)
            .map_err(|e| Mal::Interno(e.into()))?;
        let (mut res, mut url) = (HashMap::new(), url.to_owned());
        for _ in 0..100 {
            let (estado, cab, t) = self.servicio(
                &url,
                VER_LISTA,
                "application/vnd.ims.lti-nrps.v2.membershipcontainer+json",
                None,
            )?;
            let d = objeto(&t);
            let Some(l) = d["members"].as_array().filter(|_| estado == 200) else {
                return no(502, "El aula virtual no deja leer la lista del curso.");
            };
            for x in l {
                if x.get("status").is_none_or(|s| s == "Active")
                    && let Some(id) = identificador(&x["user_id"])
                    && let Some(rol) = papel(&x["roles"])
                {
                    res.insert(id.to_owned(), rol);
                }
            }
            let enlaces: Vec<_> = cab
                .get_all(LINK)
                .iter()
                .filter_map(|v| v.to_str().ok())
                .collect();
            match sigue.captures(&enlaces.join(",")).ok().flatten() {
                Some(m) if m.get(1).is_some_and(|s| !s.as_str().is_empty()) => {
                    url = m.get(1).map_or(String::new(), |s| s.as_str().to_owned())
                }
                _ => return Ok(res),
            }
        }
        luego("lista demasiado larga")
    }
}

pub(super) struct Nota {
    pub nota: Option<f64>,
    pub maximo: f64,
    pub comentario: String,
    pub sello: i64,
}

/// Añade un tramo al camino sin perder lo que haya detrás de «?»: Moodle lleva ahí el número de la herramienta.
fn en_ruta(url: &str, trozo: &str, persona: Option<&str>) -> String {
    let url = url.split('#').next().unwrap_or_default();
    let (camino, consulta) = url.split_once('?').unwrap_or((url, ""));
    let mut q: Vec<String> = vec![consulta.to_owned()];
    q.extend(persona.map(|p| {
        form_urlencoded::Serializer::new(String::new())
            .append_pair("user_id", p)
            .finish()
    }));
    q.retain(|s| !s.is_empty());
    let q = q.join("&");
    let raya = if q.is_empty() { "" } else { "?" };
    format!("{}/{trozo}{raya}{q}", camino.trim_end_matches('/'))
}

pub(super) fn texto_de<'a>(v: &'a Value, k: &str) -> &'a str {
    v[k].as_str().unwrap_or_default()
}

#[test]
fn direcciones() {
    for ip in [
        "127.0.0.1",
        "169.254.169.254",
        "0.0.0.0",
        "224.0.0.1",
        "240.0.0.1",
        "::1",
        "::",
        "fe80::1",
        "ff02::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.1.1",
    ] {
        assert!(ip.parse().is_ok_and(vedada), "{ip}");
    }
    for ip in [
        "10.0.0.4",
        "192.168.1.2",
        "8.8.8.8",
        "fd00::1",
        "2a00::1",
        "::ffff:10.0.0.1",
    ] {
        assert!(!ip.parse().is_ok_and(vedada), "{ip}");
    }
    assert_eq!(
        origen_de("HTTPS://Aula.es/x?y"),
        Some("https://aula.es:443".into())
    );
    assert_eq!(origen_de("http://[::1]:80/"), Some("http://::1:80".into()));
    assert_eq!(origen_de("https://aula.es:x/"), None);
    assert_eq!(
        en_ruta("https://a/b/?t=1", "results", Some("a b")),
        "https://a/b/results?t=1&user_id=a+b"
    );
}
