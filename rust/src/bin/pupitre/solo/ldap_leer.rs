//! Consulta el directorio con la cuenta de servicio y comprueba contraseñas identificándose como cada persona.
use super::{
    Respuesta, StatusCode, Value,
    ajustes_correo::{imprimible, servidor},
    error, json,
};
use ldap3::{
    DerefAliases, LdapConn, LdapConnSettings, ResultEntry, Scope, SearchOptions, StdStream,
    ldap_escape,
};
use std::{
    collections::BTreeMap,
    net::{Ipv6Addr, SocketAddr, TcpStream},
    sync::Arc,
    time::{Duration, Instant},
};
use tokio_rustls::rustls::{
    ClientConfig, DigitallySignedStruct, Error as ErrorTls, RootCertStore, SignatureScheme,
    client::{
        WebPkiServerVerifier,
        danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier},
    },
    pki_types::{CertificateDer, ServerName, UnixTime, pem::PemObject},
};
use uuid::Uuid;

const CONEXION: Duration = Duration::from_secs(5);
const ESPERA: Duration = Duration::from_secs(8);

fn sin_conexion() -> Respuesta {
    error(
        StatusCode::SERVICE_UNAVAILABLE,
        "No se puede consultar el directorio del centro. Inténtalo dentro de un momento.",
    )
}

fn busqueda_denegada() -> Respuesta {
    error(
        StatusCode::BAD_GATEWAY,
        "El directorio no ha aceptado la búsqueda. Revisa la base y los permisos de la cuenta de servicio.",
    )
}

fn texto<'a>(cfg: &'a Value, clave: &str) -> &'a str {
    cfg[clave].as_str().unwrap_or_default()
}

#[derive(Debug)]
struct VerificarIp {
    ip: ServerName<'static>,
    webpki: Arc<WebPkiServerVerifier>,
}

impl ServerCertVerifier for VerificarIp {
    fn verify_server_cert(
        &self,
        hoja: &CertificateDer<'_>,
        cadena: &[CertificateDer<'_>],
        _nodo: &ServerName<'_>,
        ocsp: &[u8],
        ahora: UnixTime,
    ) -> Result<ServerCertVerified, ErrorTls> {
        self.webpki
            .verify_server_cert(hoja, cadena, &self.ip, ocsp, ahora)
    }

    fn verify_tls12_signature(
        &self,
        mensaje: &[u8],
        cert: &CertificateDer<'_>,
        firma: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, ErrorTls> {
        self.webpki.verify_tls12_signature(mensaje, cert, firma)
    }

    fn verify_tls13_signature(
        &self,
        mensaje: &[u8],
        cert: &CertificateDer<'_>,
        firma: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, ErrorTls> {
        self.webpki.verify_tls13_signature(mensaje, cert, firma)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.webpki.supported_verify_schemes()
    }
}

fn tls(ca: &str, ipv6: Option<Ipv6Addr>) -> Result<ClientConfig, Respuesta> {
    let mut raices = RootCertStore::empty();
    if ca.is_empty() {
        raices.add_parsable_certificates(rustls_native_certs::load_native_certs().certs);
    } else {
        for der in CertificateDer::pem_slice_iter(ca.as_bytes()) {
            raices
                .add(der.map_err(|_| sin_conexion())?)
                .map_err(|_| sin_conexion())?;
        }
    }
    if raices.is_empty() {
        return Err(sin_conexion());
    }
    let proveedor = Arc::new(crate::tls_externo::proveedor());
    let tls = ClientConfig::builder_with_provider(proveedor.clone())
        .with_safe_default_protocol_versions()
        .map_err(|_| sin_conexion())?;
    let Some(ip) = ipv6 else {
        return Ok(tls.with_root_certificates(raices).with_no_client_auth());
    };
    let webpki = WebPkiServerVerifier::builder_with_provider(Arc::new(raices), proveedor)
        .build()
        .map_err(|_| sin_conexion())?;
    let verificador = VerificarIp {
        ip: ServerName::IpAddress(ip.into()),
        webpki,
    };
    let mut tls = tls
        .dangerous()
        .with_custom_certificate_verifier(Arc::new(verificador))
        .with_no_client_auth();
    tls.enable_sni = false;
    Ok(tls)
}

fn conectar(cfg: &Value) -> Result<LdapConn, Respuesta> {
    let nodo = texto(cfg, "servidor");
    if !servidor(nodo) {
        return Err(sin_conexion());
    }
    let cifrado = texto(cfg, "cifrado");
    let esquema = match cifrado {
        "ldaps" => "ldaps",
        "starttls" | "no" => "ldap",
        _ => return Err(sin_conexion()),
    };
    let puerto = cfg["puerto"]
        .as_u64()
        .and_then(|n| u16::try_from(n).ok())
        .filter(|&n| n != 0)
        .ok_or_else(sin_conexion)?;
    let mut ajustes = LdapConnSettings::new()
        .set_conn_timeout(CONEXION)
        .set_starttls(cifrado == "starttls");
    let mut destino = if nodo.contains(':') {
        format!("[{nodo}]")
    } else {
        nodo.to_owned()
    };
    if cifrado != "no" {
        let ipv6 = nodo.parse::<Ipv6Addr>().ok();
        if cfg["comprobar"].as_bool() == Some(false) {
            ajustes = ajustes.set_no_tls_verify(true);
        } else {
            let ca = texto(cfg, "ca");
            if !ca.is_empty() || ipv6.is_some() {
                ajustes = ajustes.set_config(Arc::new(tls(ca, ipv6)?));
            }
        }
        if let Some(ip) = ipv6 {
            // ldap3 pasa a rustls el IPv6 entre corchetes. El socket y webpki conservan la IP real.
            let inicio = Instant::now();
            let socket = TcpStream::connect_timeout(&SocketAddr::new(ip.into(), puerto), CONEXION)
                .map_err(|_| sin_conexion())?;
            ajustes = ajustes
                .set_std_stream(StdStream::Tcp(socket))
                .set_conn_timeout(CONEXION.saturating_sub(inicio.elapsed()));
            destino = "127.0.0.1".to_owned();
        }
    }
    LdapConn::with_settings(ajustes, &format!("{esquema}://{destino}:{puerto}"))
        .map_err(|_| sin_conexion())
}

fn filtro(plantilla: &str, usuario: &str, dn: Option<&str>) -> String {
    let usuario = ldap_escape(usuario);
    let dn = dn.map(ldap_escape);
    let mut resto = plantilla;
    let mut salida = String::new();
    while let Some(i) = resto.find('{') {
        salida.push_str(&resto[..i]);
        resto = &resto[i..];
        if let Some(siguiente) = resto.strip_prefix("{usuario}") {
            salida.push_str(&usuario);
            resto = siguiente;
        } else if let Some((dn, siguiente)) = dn.as_deref().zip(resto.strip_prefix("{dn}")) {
            salida.push_str(dn);
            resto = siguiente;
        } else {
            salida.push('{');
            resto = &resto[1..];
        }
    }
    salida.push_str(resto);
    salida
}

struct Entrada {
    dn: String,
    atributos: BTreeMap<String, Vec<Vec<u8>>>,
}

impl Entrada {
    fn leer(entrada: ResultEntry) -> Option<Self> {
        // Conserva juntos y en orden los valores UTF-8 y binarios del atributo.
        let mut partes = entrada.0.match_id(4)?.expect_constructed()?.into_iter();
        let dn = String::from_utf8(partes.next()?.expect_primitive()?).ok()?;
        let mut atributos = BTreeMap::new();
        for atributo in partes.next()?.expect_constructed()? {
            let mut partes = atributo.expect_constructed()?.into_iter();
            let nombre = String::from_utf8(partes.next()?.expect_primitive()?)
                .ok()?
                .to_ascii_lowercase();
            let valores = partes
                .next()?
                .expect_constructed()?
                .into_iter()
                .map(|valor| valor.expect_primitive())
                .collect::<Option<_>>()?;
            atributos.insert(nombre, valores);
        }
        Some(Self { dn, atributos })
    }

    fn valores(&self, nombre: &str) -> Vec<String> {
        let nombre = nombre.to_ascii_lowercase();
        self.atributos
            .get(&nombre)
            .into_iter()
            .flatten()
            .map(|valor| {
                if nombre == "objectguid"
                    && let Ok(id) = Uuid::from_slice_le(valor)
                {
                    return id.to_string();
                }
                std::str::from_utf8(valor)
                    .map(str::to_owned)
                    .unwrap_or_else(|_| base16ct::lower::encode_string(valor))
            })
            .collect()
    }
}

fn entradas(
    c: &mut LdapConn,
    base: &str,
    filtro: &str,
    campos: &[&str],
    tope: i32,
) -> Result<Vec<Entrada>, Respuesta> {
    let opciones = SearchOptions::new()
        .timelimit(6)
        .sizelimit(tope)
        .deref(DerefAliases::Always);
    let inicio = Instant::now();
    let mut flujo = c
        .with_timeout(ESPERA)
        .with_search_options(opciones)
        .streaming_search(base, Scope::Subtree, filtro, campos)
        .map_err(|_| sin_conexion())?;
    let mut hay = Vec::new();
    loop {
        let siguiente = flujo.next();
        if inicio.elapsed() >= ESPERA {
            let _ = flujo.result();
            return Err(sin_conexion());
        }
        match siguiente {
            Ok(Some(entrada)) if entrada.is_ref() || entrada.is_intermediate() => continue,
            Ok(Some(entrada)) if hay.len() < tope as usize => {
                let Some(entrada) = Entrada::leer(entrada) else {
                    let _ = flujo.result();
                    return Err(sin_conexion());
                };
                hay.push(entrada);
            }
            Ok(Some(_)) => {
                let _ = flujo.result();
                return Err(busqueda_denegada());
            }
            Ok(None) => break,
            Err(_) => {
                let _ = flujo.result();
                return Err(sin_conexion());
            }
        }
    }
    if !matches!(flujo.result().rc, 0 | 4) {
        return Err(busqueda_denegada());
    }
    Ok(hay)
}

fn buscar_con(
    c: &mut LdapConn,
    cfg: &Value,
    cuenta: &str,
    secreto: &str,
    usuario: &str,
) -> Result<Option<(Entrada, Vec<String>)>, Respuesta> {
    let r = c
        .with_timeout(ESPERA)
        .simple_bind(cuenta, secreto)
        .map_err(|_| sin_conexion())?;
    if r.rc != 0 {
        return Err(error(
            StatusCode::BAD_GATEWAY,
            "El directorio no acepta la cuenta de servicio.",
        ));
    }
    let [id, uid, nombre, correo, grupos, categoria, grupo] = [
        "atributo_id",
        "atributo_usuario",
        "atributo_nombre",
        "atributo_correo",
        "atributo_grupos",
        "categoria_atributo",
        "grupo_atributo",
    ]
    .map(|clave| texto(cfg, clave));
    let mut campos = Vec::new();
    for campo in [id, uid, nombre, correo, grupos, categoria, grupo] {
        if !campo.is_empty() && !campos.contains(&campo) {
            campos.push(campo);
        }
    }
    if campos.is_empty() {
        campos.push("1.1");
    }
    let hay = entradas(
        c,
        texto(cfg, "base"),
        &filtro(texto(cfg, "filtro"), usuario, None),
        &campos,
        2,
    )?;
    let Ok([persona]) = <[Entrada; 1]>::try_from(hay) else {
        return Ok(None);
    };
    if persona.dn.is_empty() {
        return Ok(None);
    }
    let mut grupos = persona.valores(grupos);
    let base_grupos = texto(cfg, "base_grupos");
    if !base_grupos.is_empty() {
        let filtro = filtro(texto(cfg, "filtro_grupos"), usuario, Some(&persona.dn));
        grupos.extend(
            entradas(c, base_grupos, &filtro, &["1.1"], 500)?
                .into_iter()
                .map(|entrada| entrada.dn),
        );
    }
    Ok(Some((persona, grupos)))
}

fn identidad(
    cfg: &Value,
    usuario: &str,
    (persona, grupos): (Entrada, Vec<String>),
) -> Result<Value, Respuesta> {
    let [id, uid, nombre, correo, categoria, grupo] = [
        "atributo_id",
        "atributo_usuario",
        "atributo_nombre",
        "atributo_correo",
        "categoria_atributo",
        "grupo_atributo",
    ]
    .map(|clave| texto(cfg, clave));
    let ident = persona.valores(id);
    let [externo] = ident.as_slice() else {
        return Err(sin_identificador(id));
    };
    if externo.is_empty() {
        return Err(sin_identificador(id));
    }
    let uno = |campo| {
        persona
            .valores(campo)
            .into_iter()
            .next()
            .unwrap_or_default()
    };
    let uid = uno(uid);
    let atributos = [categoria, grupo]
        .into_iter()
        .filter(|n| !n.is_empty())
        .map(|n| (n, persona.valores(n)))
        .collect::<BTreeMap<_, _>>();
    Ok(
        json!({"externo":externo, "usuario":if uid.is_empty() { usuario } else { &uid },
        "nombre":uno(nombre), "correo":uno(correo), "correo_fiable":true, "grupos":grupos, "atributos":atributos}),
    )
}

fn sin_identificador(id: &str) -> Respuesta {
    error(
        StatusCode::BAD_GATEWAY,
        &format!(
            "El directorio no da el identificador «{id}» de esta persona. Avisa a administración."
        ),
    )
}

fn consultar(
    cfg: &Value,
    secreto: Option<&str>,
    usuario: &str,
) -> Result<Option<(Entrada, Vec<String>)>, Respuesta> {
    if usuario.is_empty()
        || usuario.chars().take(129).count() > 128
        || !usuario.chars().all(imprimible)
    {
        return Ok(None);
    }
    let cuenta = texto(cfg, "cuenta");
    let secreto = if cuenta.is_empty() {
        ""
    } else {
        secreto.filter(|s| !s.is_empty()).ok_or_else(sin_conexion)?
    };
    let mut c = conectar(cfg)?;
    let res = buscar_con(&mut c, cfg, cuenta, secreto, usuario);
    let _ = c.with_timeout(ESPERA).unbind();
    res
}

pub(super) fn buscar(
    cfg: &Value,
    secreto: Option<&str>,
    usuario: &str,
) -> Result<Option<Value>, Respuesta> {
    consultar(cfg, secreto, usuario)?
        .map(|hay| identidad(cfg, usuario, hay))
        .transpose()
}

/// None si no existe, hay más de una o la contraseña no vale.
pub(super) fn autenticar(
    cfg: &Value,
    secreto: Option<&str>,
    usuario: &str,
    clave: &str,
) -> Result<Option<Value>, Respuesta> {
    // Con la contraseña vacía casi todos los directorios contestan «correcto» a cualquiera (RFC 4513, 5.1.2).
    if clave.is_empty() || clave.contains('\0') {
        return Ok(None);
    }
    let Some(hay) = consultar(cfg, secreto, usuario)? else {
        return Ok(None);
    };
    let mut c = conectar(cfg)?;
    let suya = c.with_timeout(ESPERA).simple_bind(&hay.0.dn, clave);
    let _ = c.with_timeout(ESPERA).unbind();
    // Solo vale un «correcto»: una remisión a otro servidor no lo es.
    if suya.map_err(|_| sin_conexion())?.rc != 0 {
        return Ok(None);
    }
    identidad(cfg, usuario, hay).map(Some)
}
