//! Las galletas de una web hostil. Las HttpOnly se quedan aquí, no en el navegador; las que se parecen a las del portal no existen.
use super::*;
use hyper::HeaderMap;

const POR_RESPUESTA: usize = 60;
const TOPE: usize = 200;
const LARGO: usize = 4500;

fn propia(nombre: &str) -> bool {
    let n = nombre.to_ascii_lowercase();
    ["vdi_", "pupitre", "__host-", "__secure-"]
        .iter()
        .any(|x| n.starts_with(x))
}
fn imprimible(s: &str) -> bool {
    s.bytes().all(|b| matches!(b, b' '..=b'~') && b != b';')
}
fn nombre_vale(n: &str) -> bool {
    !n.is_empty()
        && n.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~:".contains(&b))
}

/// `[(nombre, valor)]` de lo que trae el navegador.
pub(super) fn vienen(h: &HeaderMap) -> Vec<(String, String)> {
    h.get_all(header::COOKIE)
        .iter()
        .filter_map(|c| c.to_str().ok())
        .flat_map(|c| c.split(';'))
        .filter_map(|x| x.trim().split_once('='))
        .map(|(n, v)| (n.to_owned(), v.to_owned()))
        .collect()
}

struct Galleta {
    nombre: String,
    valor: String,
    ruta: String,
    segura: bool,
    vence: Option<SystemTime>,
}
pub(super) struct Tarro {
    suyas: Vec<Galleta>,
    /// Las que podría leer su propio JavaScript: esas viven en el navegador.
    a_la_vista: HashSet<String>,
    pub usada: Instant,
    /// Peticiones en marcha con ellas. Volver a entrar con otro billete no pone la cuenta a cero.
    pub activas: usize,
}
impl Default for Tarro {
    fn default() -> Self {
        Self {
            suyas: vec![],
            a_la_vista: HashSet::new(),
            usada: Instant::now(),
            activas: 0,
        }
    }
}

fn fecha(s: &str) -> Option<SystemTime> {
    let puede = |b: u8| b.is_ascii_alphanumeric() || b" ,:-".contains(&b);
    if s.len() > 40 || !s.bytes().all(puede) {
        return None;
    }
    httpdate::parse_http_date(s)
        .or_else(|_| httpdate::parse_http_date(&s.replace('-', " ")))
        .ok()
}

/// ¿Vale esa galleta para esta página? Como en un navegador, «/a» vale para «/a/b» y no para «/ab».
fn alcanza(ruta: &str, pagina: &str) -> bool {
    pagina
        .strip_prefix(ruta)
        .is_some_and(|r| r.is_empty() || ruta.ends_with('/') || r.starts_with('/'))
}

impl Tarro {
    /// Apunta las que pone la web y devuelve las que deben llegar al navegador.
    pub fn guardar(&mut self, pagina: &str, h: &HeaderMap) -> Vec<HeaderValue> {
        let mut res = vec![];
        for c in h.get_all(header::SET_COOKIE).iter().take(POR_RESPUESTA) {
            if let Some(sale) = c.to_str().ok().and_then(|c| self.una(pagina, c))
                && let Ok(v) = sale.parse()
            {
                res.push(v);
            }
        }
        res
    }

    fn lleno(&self) -> bool {
        self.suyas.len() + self.a_la_vista.len() >= TOPE
    }
    fn una(&mut self, pagina: &str, texto: &str) -> Option<String> {
        if texto.len() > LARGO {
            return None;
        }
        let mut partes = texto.split(';');
        let (nombre, valor) = partes.next()?.split_once('=')?;
        let (nombre, valor) = (nombre.trim(), valor.trim());
        if !nombre_vale(nombre) || propia(nombre) || !imprimible(valor) {
            return None;
        }
        let (mut solo_http, mut segura) = (false, false);
        let (mut ruta, mut dura, mut caduca) = ("", None, None);
        for x in partes {
            let (k, v) = x.split_once('=').unwrap_or((x, ""));
            let v = v.trim();
            match k.trim().to_ascii_lowercase().as_str() {
                "httponly" => solo_http = true,
                "secure" => segura = true,
                "path" if v.starts_with('/') && imprimible(v) => ruta = v,
                "max-age" => dura = v.parse::<i64>().ok(),
                "expires" => caduca = fecha(v).map(|t| (v, t)),
                _ => (),
            }
        }
        let ya = |g: &Galleta| g.nombre == nombre;
        let ahora = SystemTime::now();
        self.suyas.retain(|g| g.vence.is_none_or(|t| t > ahora));
        if !solo_http {
            self.suyas.retain(|g| !ya(g));
            if !self.a_la_vista.contains(nombre) && self.lleno() {
                return None;
            }
            self.a_la_vista.insert(nombre.to_owned());
            let mut sale = format!("{nombre}={valor}");
            if let Some((v, _)) = caduca {
                sale += &format!("; expires={v}");
            }
            if let Some(n) = dura {
                sale += &format!("; Max-Age={n}");
            }
            if !ruta.is_empty() {
                sale += &format!("; Path={ruta}");
            }
            return Some(sale + "; SameSite=Lax");
        }
        self.a_la_vista.remove(nombre);
        if ruta.is_empty() {
            // La carpeta de la página que la pone.
            ruta = match pagina.rfind('/') {
                Some(n) if n > 0 => &pagina[..n],
                _ => "/",
            };
        }
        self.suyas.retain(|g| !ya(g) || g.ruta != ruta);
        let vence = match dura {
            Some(n) if n <= 0 => return None,
            Some(n) => ahora.checked_add(Duration::from_secs(n.unsigned_abs())),
            None => caduca.map(|x| x.1),
        };
        // La misma galleta en otra carpeta es otra: también cuenta.
        if vence.is_none_or(|t| t > ahora) && !self.lleno() {
            self.suyas.push(Galleta {
                nombre: nombre.to_owned(),
                valor: valor.to_owned(),
                ruta: ruta.to_owned(),
                segura,
                vence,
            });
        }
        None
    }

    /// La cabecera hacia la máquina. Con «todas», este servidor solo sirve esta web: no hay galletas de otros que proteger.
    pub fn para(&self, pagina: &str, vienen: &[(String, String)], todas: bool) -> Option<String> {
        let ahora = SystemTime::now();
        let mut van: Vec<(&str, &str, usize)> = vec![];
        for g in &self.suyas {
            // Hasta la máquina se va por http: una galleta «Secure» no llegaría.
            if g.segura || g.vence.is_some_and(|t| t <= ahora) || !alcanza(&g.ruta, pagina) {
                continue;
            }
            match van.iter_mut().find(|x| x.0 == g.nombre) {
                Some(x) if x.2 <= g.ruta.len() => *x = (&g.nombre, &g.valor, g.ruta.len()),
                Some(_) => (),
                None => van.push((&g.nombre, &g.valor, g.ruta.len())),
            }
        }
        for (n, v) in vienen {
            if !propia(n)
                && !van.iter().any(|x| x.0 == n)
                && !self.suyas.iter().any(|g| g.nombre == *n)
                && (todas || self.a_la_vista.contains(n))
            {
                van.push((n, v, 0));
            }
        }
        let l: Vec<_> = van.iter().map(|(n, v, _)| format!("{n}={v}")).collect();
        (!l.is_empty()).then(|| l.join("; "))
    }
}

#[test]
fn lo_que_pone_la_web() {
    let cab = |l: &[&str]| {
        let mut h = HeaderMap::new();
        for x in l {
            h.append(
                header::SET_COOKIE,
                HeaderValue::from_bytes(x.as_bytes()).unwrap(),
            );
        }
        h
    };
    let pon = |t: &mut Tarro, l: &[&str]| t.guardar("/", &cab(l));
    let mut t = Tarro::default();
    let salen = pon(
        &mut t,
        &[
            "s=secreta; HttpOnly",
            "tema=claro; Domain=sitio.example; Secure; SameSite=None",
            "vdi_sesion=x; Path=/api",
            "VDI_alta=x",
            "pupitre_web_8200=x",
            "__Host-a=1",
            "mala",
            "ñ=1",
            "=x",
        ],
    );
    assert_eq!(salen, ["tema=claro; SameSite=Lax"]);
    let v: Vec<_> = [
        ("tema", "oscuro"),
        ("s", "cambiada"),
        ("vdi_sesion", "del portal"),
        ("pupitre_web_8200", "billete"),
        ("de_otro", "programa"),
    ]
    .map(|(a, b)| (a.to_owned(), b.to_owned()))
    .into();
    assert_eq!(t.para("/", &v, false).unwrap(), "s=secreta; tema=oscuro");
    let todas = t.para("/", &v, true).unwrap();
    assert_eq!(todas, "s=secreta; tema=oscuro; de_otro=programa");
    // Caducan, se borran y respetan su carpeta.
    pon(&mut t, &["s=; HttpOnly; Max-Age=0; Path=/"]);
    pon(
        &mut t,
        &[
            "a=1; HttpOnly; Path=/dentro",
            "a=2; HttpOnly; Path=/",
            "b=1; HttpOnly; Secure",
            "c=1; HttpOnly; Expires=Thu, 01-Jan-1970 00:00:00 GMT",
        ],
    );
    assert_eq!(t.para("/dentro/x", &[], false).unwrap(), "a=1");
    assert_eq!(t.para("/dentros", &[], false).unwrap(), "a=2");
    let salen = pon(
        &mut t,
        &["f=1; Expires=Thu, 01-Jan-1970 00:00:00 GMT; Max-Age=5; Path=/a; Comment=x"],
    );
    assert_eq!(
        salen,
        ["f=1; expires=Thu, 01-Jan-1970 00:00:00 GMT; Max-Age=5; Path=/a; SameSite=Lax"]
    );
    assert!(pon(&mut t, &[&format!("g={}", "x".repeat(LARGO))]).is_empty());
    for n in 0..500 {
        pon(&mut t, &[&format!("n{n}=1; HttpOnly")]);
    }
    assert!(t.suyas.len() + t.a_la_vista.len() <= TOPE);
}

#[test]
fn el_mismo_nombre_en_muchas_carpetas() {
    let mut t = Tarro::default();
    let pon = |t: &mut Tarro, x: String| {
        let mut h = HeaderMap::new();
        h.append(header::SET_COOKIE, x.parse().unwrap());
        t.guardar("/", &h)
    };
    for n in 0..1000 {
        pon(&mut t, format!("a=1; HttpOnly; Path=/{n}"));
    }
    assert_eq!(t.suyas.len(), TOPE);
    // Lleno, se cambia lo que ya está, y lo caducado deja su sitio.
    pon(&mut t, "a=2; HttpOnly; Path=/7".into());
    assert_eq!(t.para("/7", &[], false).unwrap(), "a=2");
    assert!(pon(&mut t, "b=1".into()).is_empty());
    t.suyas[0].vence = Some(SystemTime::UNIX_EPOCH);
    assert_eq!(pon(&mut t, "b=1".into()), ["b=1; SameSite=Lax"]);
}
