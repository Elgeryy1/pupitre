//! Qué cabeceras pasan hacia la máquina y cuáles vuelven. Lo que no se conoce, si puede afectar al navegador entero, no pasa.
use super::*;
use hyper::{HeaderMap, ext::ReasonPhrase, header::HeaderName};

const SALTO: [&str; 9] = [
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
];
const NO_IDA: [&str; 12] = [
    "host",
    "cookie",
    "origin",
    "referer",
    "forwarded",
    "x-forwarded-for",
    "x-forwarded-host",
    "x-forwarded-proto",
    "x-real-ip",
    "x-pupitre-sesion",
    "expect",
    "accept-encoding",
];
const NO_VUELTA: [&str; 32] = [
    "set-cookie",
    "location",
    "refresh",
    "clear-site-data",
    "strict-transport-security",
    "public-key-pins",
    "public-key-pins-report-only",
    "alt-svc",
    "service-worker-allowed",
    "nel",
    "report-to",
    "reporting-endpoints",
    "timing-allow-origin",
    "cache-control",
    "referrer-policy",
    "permissions-policy",
    "cross-origin-opener-policy",
    "cross-origin-embedder-policy",
    "cross-origin-resource-policy",
    "origin-agent-cluster",
    "www-authenticate",
    "server",
    "date",
    "content-security-policy-report-only",
    "document-policy",
    "speculation-rules",
    "x-dns-prefetch-control",
    "accept-ch",
    "critical-ch",
    "use-as-dictionary",
    "activate-storage-access",
    "set-login",
];
const MUDAS: &str = "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), hid=(), bluetooth=(), midi=(), display-capture=(), publickey-credentials-get=(), identity-credentials-get=(), otp-credentials=(), local-network-access=()";
/// Una sola cabecera más larga que esto no es de una web normal.
const LARGA: usize = 16384;

pub(super) fn cab<'a>(h: &'a HeaderMap, k: &str) -> Option<&'a str> {
    h.get(k)?.to_str().ok()
}
/// Las que una cabecera Connection declara propias de ese tramo.
fn del_tramo(h: &HeaderMap) -> HashSet<String> {
    h.get_all(header::CONNECTION)
        .iter()
        .flat_map(|v| {
            String::from_utf8_lossy(v.as_bytes())
                .split(',')
                .map(|x| x.trim().to_ascii_lowercase())
                .collect::<Vec<_>>()
        })
        .collect()
}
fn pasan(h: &HeaderMap, no: &[&str], prefijos: &[&str]) -> HeaderMap {
    let tramo = del_tramo(h);
    let vale = |k: &HeaderName| {
        let k = k.as_str();
        !tramo.contains(k)
            && !SALTO.contains(&k)
            && !no.contains(&k)
            && !prefijos.iter().any(|p| k.starts_with(p))
    };
    let mut res = HeaderMap::new();
    for (k, v) in h.iter().filter(|(k, _)| vale(k)) {
        res.append(k.clone(), v.clone());
    }
    res
}

/// La dirección de la web dentro de su escritorio, tal como la escribiría su navegador.
pub(super) fn dentro_de(puerto: u16) -> String {
    match puerto {
        80 => "localhost".into(),
        n => format!("localhost:{n}"),
    }
}

/// Las cabeceras hacia la máquina. La sesión del portal y sus claves no están entre ellas.
pub(super) fn ida(h: &HeaderMap, puerto: u16, galletas: Option<String>) -> HeaderMap {
    let mut c = pasan(h, &NO_IDA, &["sec-websocket", "cf-", "x-forwarded-"]);
    let clave = c.get(header::AUTHORIZATION).is_some_and(|v| {
        let v = v.as_bytes().trim_ascii();
        // «Bearer», los espacios que sean y una clave de API del portal.
        v.get(..6)
            .is_some_and(|b| b.eq_ignore_ascii_case(b"bearer"))
            && v[6..]
                .trim_ascii()
                .to_ascii_lowercase()
                .starts_with(b"pup_")
    });
    if clave {
        c.remove(header::AUTHORIZATION);
    }
    let gzip = cab(h, "accept-encoding").is_some_and(|v| v.contains("gzip"));
    let admite = if gzip { "gzip, deflate" } else { "identity" };
    c.insert(header::ACCEPT_ENCODING, HeaderValue::from_static(admite));
    let sitio = dentro_de(puerto);
    let mut poner = |k: HeaderName, v: String| {
        if let Ok(v) = v.parse::<HeaderValue>() {
            c.insert(k, v);
        }
    };
    if h.contains_key(header::ORIGIN) {
        poner(header::ORIGIN, format!("http://{sitio}"));
    }
    if let (Some(viene), Some(host)) = (cab(h, "referer"), cab(h, "host"))
        && let Some((_, resto)) = viene.split_once("://")
        && let Some(camino) = resto.strip_prefix(host)
    {
        let camino = camino.split('#').next().unwrap_or_default();
        if camino.is_empty() || camino.starts_with(['/', '?']) {
            let barra = if camino.starts_with('/') { "" } else { "/" };
            poner(header::REFERER, format!("http://{sitio}{barra}{camino}"));
        }
    }
    if let Some(g) = galletas {
        poner(header::COOKIE, g);
    }
    poner(header::HOST, sitio);
    c
}

/// Lo que se añade a la política que traiga la web; valen las dos a la vez. «https://*» es solo el puerto 443: bibliotecas de
/// fuera, no otros puertos de aquí.
fn politica(origen: &str) -> String {
    let ws = origen.replacen("http", "ws", 1);
    format!(
        "default-src 'self' https://* data: blob: 'unsafe-inline' 'unsafe-eval'; connect-src 'self' {ws} https://* wss://* data: blob:; object-src 'none'; base-uri 'self'; form-action 'self' https://*; frame-ancestors 'self'; worker-src 'self' blob:"
    )
}

pub(super) fn no_se_entiende() -> Problema {
    Problema::nuevo(502, "La web ha contestado algo que no se entiende.")
}

/// Una cabecera puede llevar varios retos seguidos: «Basic realm="x", Negotiate» son dos.
fn retos(t: &str) -> Vec<&str> {
    let (mut dentro, mut escapa) = (false, false);
    let trozos = t.split(|c| {
        match c {
            _ if escapa => escapa = false,
            '\\' if dentro => escapa = true,
            '"' => dentro = !dentro,
            ',' => return !dentro,
            _ => (),
        }
        false
    });
    let (mut res, mut desde, mut n) = (vec![], 0, 0);
    for x in trozos {
        // «nombre=valor» es del reto de antes. Lo demás empieza otro.
        let nombre = x.trim_start();
        let nombre = nombre.trim_start_matches(|c: char| !" \t=".contains(c));
        if n > 0 && !nombre.trim_start().starts_with('=') {
            res.push(&t[desde..n - 1]);
            desde = n;
        }
        n += x.len() + 1;
    }
    res.push(&t[desde..]);
    res.into_iter().map(str::trim).collect()
}

/// Las cabeceras hacia el navegador. Ni la redirección ni las galletas van aquí.
pub(super) fn vuelta(h: &HeaderMap, origen: &str) -> Res<HeaderMap> {
    if h.iter()
        .any(|(k, v)| k.as_str().len() + v.as_bytes().len() > LARGA)
    {
        return Err(no_se_entiende());
    }
    let mut c = pasan(
        h,
        &NO_VUELTA,
        &["access-control-", "sec-", "sourcemap-report"],
    );
    // Nada de NTLM ni Kerberos: un navegador de un dominio los contesta solo.
    for reto in h.get_all(header::WWW_AUTHENTICATE) {
        for r in retos(reto.to_str().unwrap_or_default()) {
            let clase = r.split([' ', '\t']).next().unwrap_or_default();
            if ["basic", "digest", "bearer"].contains(&clase.to_ascii_lowercase().as_str())
                && let Ok(v) = r.parse()
            {
                c.append(header::WWW_AUTHENTICATE, v);
            }
        }
    }
    let csp = politica(origen).parse().map_err(|_| no_se_entiende())?;
    c.append(header::CONTENT_SECURITY_POLICY, csp);
    for (k, v) in [
        ("cache-control", "no-store"),
        ("referrer-policy", "same-origin"),
        ("permissions-policy", MUDAS),
        ("cross-origin-opener-policy", "same-origin"),
        ("cross-origin-resource-policy", "same-origin"),
    ] {
        c.insert(k, HeaderValue::from_static(v));
    }
    if !c.contains_key(header::CONTENT_TYPE) {
        c.insert(
            header::CONTENT_TYPE,
            HeaderValue::from_static("application/octet-stream"),
        );
    }
    Ok(c)
}

/// La frase que acompaña al código, si se puede escribir.
pub(super) fn frase(r: Option<&ReasonPhrase>) -> Option<ReasonPhrase> {
    let limpia = |b: &&u8| matches!(**b, b' '..=b'~');
    let b: Vec<u8> = r?
        .as_bytes()
        .iter()
        .filter(limpia)
        .take(80)
        .copied()
        .collect();
    ReasonPhrase::try_from(b).ok()
}

struct Partes<'a> {
    esquema: String,
    /// Usuario, servidor y puerto, si los hay.
    sitio: &'a str,
    ruta: &'a str,
    consulta: &'a str,
    ancla: &'a str,
    servidor: String,
    puerto: Option<u16>,
}
/// Como `urllib.parse.urlsplit`. Nada si no se puede leer.
fn partir(t: &str) -> Option<Partes<'_>> {
    let (mut esquema, mut resto) = (String::new(), t);
    if let Some((a, b)) = t.split_once(':')
        && a.starts_with(|c: char| c.is_ascii_alphabetic())
        && a.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"+-.".contains(&b))
    {
        (esquema, resto) = (a.to_ascii_lowercase(), b);
    }
    let mut sitio = "";
    if let Some(r) = resto.strip_prefix("//") {
        let n = r.find(['/', '?', '#']).unwrap_or(r.len());
        (sitio, resto) = r.split_at(n);
    }
    if sitio.contains('[') != sitio.contains(']') {
        return None;
    }
    let (resto, ancla) = resto.split_once('#').unwrap_or((resto, ""));
    let (ruta, consulta) = resto.split_once('?').unwrap_or((resto, ""));
    let casa = sitio.rsplit_once('@').map_or(sitio, |x| x.1);
    let (servidor, puerto) = if let Some(x) = casa.strip_prefix('[') {
        let (s, p) = x.split_once(']')?;
        s.parse::<std::net::Ipv6Addr>().ok()?;
        (
            s,
            if p.is_empty() {
                ""
            } else {
                p.strip_prefix(':')?
            },
        )
    } else {
        casa.split_once(':').unwrap_or((casa, ""))
    };
    let puerto = if puerto.is_empty() {
        None
    } else if puerto.bytes().all(|b| b.is_ascii_digit()) {
        Some(puerto.parse().ok()?)
    } else {
        return None;
    };
    Some(Partes {
        esquema,
        sitio,
        ruta,
        consulta,
        ancla,
        servidor: servidor.to_ascii_lowercase(),
        puerto,
    })
}

#[derive(Debug, PartialEq)]
pub(super) enum Destino {
    /// Una ruta de esta misma web.
    Cerca(String),
    /// Una dirección de fuera.
    Lejos(String),
}
/// Se lee como la leería un navegador: «/\sitio» también es otro servidor.
pub(super) fn destino(lugar: &str, dentro: u16) -> Destino {
    let t: String = lugar
        .chars()
        .filter(|c| !matches!(c, '\0'..=' ' | '\x7f'))
        .map(|c| if c == '\\' { '/' } else { c })
        .collect();
    let Some(x) = partir(&t) else {
        return Destino::Cerca("/".into());
    };
    if x.esquema.is_empty() && x.sitio.is_empty() && !t.starts_with("//") {
        return Destino::Cerca(t);
    }
    let dicho = x.puerto.filter(|n| *n != 0);
    let puerto = dicho.unwrap_or(if x.esquema == "https" { 443 } else { 80 });
    if matches!(x.esquema.as_str(), "http" | "")
        && matches!(x.servidor.as_str(), "localhost" | "127.0.0.1" | "::1")
        && (puerto == dentro || x.esquema.is_empty() && dicho.is_none())
    {
        let con = |c: &str, v: &str| {
            if v.is_empty() {
                String::new()
            } else {
                format!("{c}{v}")
            }
        };
        return Destino::Cerca(format!(
            "/{}{}{}",
            x.ruta.trim_start_matches('/'),
            con("?", x.consulta),
            con("#", x.ancla)
        ));
    }
    Destino::Lejos(t)
}

#[test]
fn retos_juntos() {
    for (t, l) in [
        (r#"Basic realm="x""#, &[r#"Basic realm="x""#][..]),
        (
            r#"Basic realm="a, NTLM", Negotiate"#,
            &[r#"Basic realm="a, NTLM""#, "Negotiate"],
        ),
        (
            r#"Digest realm="a\", b", qop = "auth",nonce=1, NTLM TlRM, Bearer"#,
            &[
                r#"Digest realm="a\", b", qop = "auth",nonce=1"#,
                "NTLM TlRM",
                "Bearer",
            ],
        ),
        ("Basic ñ, NTLM", &["Basic ñ", "NTLM"]),
        ("", &[""]),
    ] {
        assert_eq!(retos(t), l, "{t}");
    }
}

#[test]
fn a_donde_lleva() {
    for (x, y) in [
        ("/a?b=1#c", "/a?b=1#c"),
        ("a/b", "a/b"),
        ("?x", "?x"),
        ("http://localhost:8000/a", "/a"),
        ("http://127.0.0.1:8000//sitio.example/a", "/sitio.example/a"),
        ("http://localhost:8000", "/"),
        ("http://[::1]:8000/a", "/a"),
        ("//localhost/a?b", "/a?b"),
        ("http://localhost:99999/", "/"),
        ("http://[mal/", "/"),
    ] {
        assert_eq!(destino(x, 8000), Destino::Cerca(y.into()), "{x}");
    }
    for x in [
        "//sitio.example",
        "/\\sitio.example",
        "\\\\sitio.example",
        "/\t/sitio.example",
        " //sitio.example",
        "http://localhost/",
        "http://localhost:22/",
        "https://localhost:8000/",
        "http://localhost:8000@sitio.example/",
        "http://10.77.0.1/",
        "javascript:alert(1)",
        "data:text/html,x",
        "http:sitio.example",
        "http:///sitio.example",
        "https://españa.example/ñ",
        "//ñ",
    ] {
        assert!(matches!(destino(x, 8000), Destino::Lejos(_)), "{x}");
    }
}

#[test]
fn cabeceras_de_ida() {
    let mut h = HeaderMap::new();
    for (k, v) in [
        ("host", "portal:8201"),
        ("cookie", "vdi_sesion=x"),
        ("origin", "http://portal:8201"),
        ("referer", "http://portal:8201/a?b=1#c"),
        ("connection", "keep-alive, X-Mia"),
        ("x-mia", "1"),
        ("x-forwarded-otra", "1"),
        ("x-pupitre-sesion", "marca"),
        ("authorization", "bEARER   pup_secreta"),
        ("x-pasa", "si"),
    ] {
        h.append(k, HeaderValue::from_static(v));
    }
    let c = ida(&h, 8000, Some("a=1".into()));
    let mut l: Vec<_> = c
        .iter()
        .map(|(k, v)| format!("{k}: {}", v.to_str().unwrap()))
        .collect();
    l.sort();
    assert_eq!(
        l,
        [
            "accept-encoding: identity",
            "cookie: a=1",
            "host: localhost:8000",
            "origin: http://localhost:8000",
            "referer: http://localhost:8000/a?b=1",
            "x-pasa: si",
        ]
    );
    // «portal:82010» no es este sitio.
    h.insert("referer", HeaderValue::from_static("http://portal:82010/a"));
    assert!(!ida(&h, 8000, None).contains_key("referer"));
}
