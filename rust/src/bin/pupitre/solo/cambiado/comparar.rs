//! Lo que dice un escritorio de sí mismo, comparado con la foto de su plantilla. Todo es texto ajeno: su dueño es
//! administrador ahí dentro y puede poner lo que quiera. Se limita, se limpia y no decide ninguna ruta del servidor.
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};

/// Cuántos se enseñan de cada grupo. Del resto solo se dice cuántos son.
pub(super) const TOPE: usize = 50;
const MAX_RUTA: usize = 300;
/// Entradas que se guardan de cada lista.
const MAX_ENTRADAS: usize = 20_000;
pub(super) const MAX_ARCHIVO: usize = 32 << 10;
const MAX_LINEAS: usize = 1500;
const MAX_SALEN: usize = 300;

/// Lo que se ha podido leer. Sin valor: no se ha podido, y eso no se compara.
#[derive(Serialize, Deserialize, Default, Clone)]
pub(super) struct Foto {
    pub paquetes: Option<BTreeMap<String, String>>,
    pub manuales: Option<BTreeSet<String>>,
    pub servicios: Option<BTreeSet<String>>,
    pub cuentas: Option<BTreeMap<String, String>>,
    pub sistema: Option<BTreeMap<String, Archivo>>,
    pub personales: Option<BTreeMap<String, Archivo>>,
    pub huellas: Option<BTreeMap<String, String>>,
    pub verificados: Option<BTreeSet<String>>,
    /// Solo en la foto de una plantilla: cómo estaba cada archivo de configuración.
    #[serde(default)]
    pub contenidos: BTreeMap<String, String>,
    /// Listas que no han cabido enteras.
    #[serde(default)]
    pub cortadas: BTreeSet<String>,
}

#[derive(Serialize, Deserialize, Clone, Copy, Debug, PartialEq)]
pub(super) struct Archivo {
    /// Cuándo cambió por última vez algo suyo: copiar o instalar conserva la otra fecha, no esta.
    pub cambiado: i64,
    pub fecha: i64,
    pub bytes: u64,
}

/// Sin caracteres que descoloquen la pantalla o engañen al leerla.
pub(super) fn limpio(t: &str, tope: usize) -> String {
    t.chars()
        .take(tope)
        .map(|c| match c {
            '\t' => ' ',
            '\u{200b}'..='\u{200f}' | '\u{2028}'..='\u{202e}' | '\u{2066}'..='\u{2069}' => '?',
            c if c.is_control() => '?',
            c => c,
        })
        .collect()
}

fn palabra(t: &str, tope: usize, mas: &str) -> bool {
    !t.is_empty()
        && t.len() <= tope
        && t.bytes()
            .all(|b| b.is_ascii_alphanumeric() || mas.as_bytes().contains(&b))
}

pub(super) fn paquetes(t: &str) -> BTreeMap<String, String> {
    t.lines()
        .filter_map(|l| {
            let mut x = l.split('\t');
            let (estado, nombre, version) = (x.next()?, x.next()?, x.next()?);
            (estado.starts_with("ii") && palabra(nombre, 100, "+-."))
                .then(|| (nombre.to_owned(), limpio(version, 80)))
        })
        .take(MAX_ENTRADAS)
        .collect()
}

pub(super) fn manuales(t: &str) -> BTreeSet<String> {
    // «paquete:arquitectura» en los de otra arquitectura.
    t.lines()
        .map(|l| l.split(':').next().unwrap_or_default().trim())
        .filter(|l| palabra(l, 100, "+-."))
        .take(MAX_ENTRADAS)
        .map(str::to_owned)
        .collect()
}

pub(super) fn servicios(t: &str) -> BTreeSet<String> {
    t.lines()
        .filter_map(|l| l.split_whitespace().next())
        .filter(|u| palabra(u, 150, "@_.:-\\") && u.contains('.'))
        .take(2000)
        .map(str::to_owned)
        .collect()
}

/// «usuario:uid:intérprete».
pub(super) fn cuentas(t: &str) -> BTreeMap<String, String> {
    t.lines()
        .filter_map(|l| {
            let mut x = l.splitn(3, ':');
            let (n, uid, sh) = (x.next()?, x.next()?, x.next()?);
            let uid: u32 = uid.parse().ok()?;
            palabra(n, 40, "_-.$").then(|| {
                let entra = !sh.ends_with("nologin") && !sh.ends_with("false");
                let entra = if entra { ", puede iniciar sesión" } else { "" };
                (n.to_owned(), format!("Número {uid}{entra}"))
            })
        })
        .take(2000)
        .collect()
}

/// «cambiado fecha bytes ruta», separados por nulos. Lo último puede venir cortado: se descarta.
pub(super) fn archivos(sale: &[u8]) -> BTreeMap<String, Archivo> {
    let mut trozos = sale.split(|b| *b == 0).collect::<Vec<_>>();
    trozos.pop();
    trozos
        .into_iter()
        .filter_map(|x| {
            let x = std::str::from_utf8(x).ok()?;
            let mut y = x.splitn(4, ' ');
            let cambiado = y.next()?.split('.').next()?.parse().ok()?;
            let fecha = y.next()?.split('.').next()?.parse().ok()?;
            let bytes = y.next()?.parse().ok()?;
            let ruta = y.next()?;
            ruta_vale(ruta).then(|| {
                let a = Archivo {
                    cambiado,
                    fecha,
                    bytes,
                };
                (ruta.to_owned(), a)
            })
        })
        .take(MAX_ENTRADAS)
        .collect()
}

pub(super) fn ruta_vale(r: &str) -> bool {
    r.starts_with('/')
        && r.len() <= MAX_RUTA
        && limpio(r, MAX_RUTA) == r
        && !r.split('/').any(|x| x == "..")
}

/// «huella  ruta», separados por nulos.
pub(super) fn huellas(sale: &[u8]) -> BTreeMap<String, String> {
    let mut trozos = sale.split(|b| *b == 0).collect::<Vec<_>>();
    trozos.pop();
    trozos
        .into_iter()
        .filter_map(|x| {
            let (h, r) = std::str::from_utf8(x).ok()?.split_once("  ")?;
            let ruta = format!("/{r}");
            (h.len() == 64 && h.bytes().all(|b| b.is_ascii_hexdigit()) && ruta_vale(&ruta))
                .then(|| (ruta, h.to_owned()))
        })
        .take(MAX_ENTRADAS)
        .collect()
}

/// Lo que no coincide con su paquete, sin la configuración, que ya se compara aparte. `None`: no ha acabado.
pub(super) fn verificados(t: &str) -> Option<BTreeSet<String>> {
    let fin = t.lines().rev().find_map(|l| l.strip_prefix("FIN "))?;
    if !matches!(fin.trim(), "0" | "1") {
        return None;
    }
    Some(
        t.lines()
            .filter_map(|l| {
                let donde = l.find(" /")?;
                let (marca, ruta) = (l[..donde].trim(), &l[donde + 1..]);
                let configuracion = marca.ends_with(" c");
                let falta = marca.starts_with("missing");
                let distinto = marca.as_bytes().get(2) == Some(&b'5');
                let doc = ["/usr/share/doc/", "/usr/share/man/", "/usr/share/locale/"]
                    .iter()
                    .chain(["/usr/share/info/"].iter())
                    .any(|d| ruta.starts_with(d));
                (!configuracion && !doc && (falta || distinto) && ruta_vale(ruta)).then(|| {
                    let que = if falta { "falta" } else { "cambiado" };
                    format!("{ruta} ({que})")
                })
            })
            .take(2000)
            .collect(),
    )
}

/// Lo que cambia solo, por usar el equipo o por actualizarse: no dice nada de lo que ha hecho nadie.
pub(super) fn ruido(r: &str) -> bool {
    const CARPETAS: [&str; 12] = [
        "/.cache/",
        "/cache/",
        "/Cache/",
        "/.mozilla/",
        "/.config/",
        "/.local/",
        "/__pycache__/",
        "/node_modules/",
        "/.git/",
        "/log/",
        "/logs/",
        "/tmp/",
    ];
    const ETC: [&str; 14] = [
        "/etc/ld.so.cache",
        "/etc/mtab",
        "/etc/resolv.conf",
        "/etc/adjtime",
        "/etc/machine-id",
        "/etc/.pwd.lock",
        "/etc/.updated",
        "/etc/mailname",
        "/etc/passwd",
        "/etc/group",
        "/etc/shadow",
        "/etc/gshadow",
        "/etc/subuid",
        "/etc/subgid",
    ];
    let nombre = r.rsplit('/').next().unwrap_or_default();
    CARPETAS.iter().any(|c| r.contains(c))
        || ETC.iter().any(|x| r.strip_suffix('-').unwrap_or(r) == *x)
        || r.starts_with("/etc/ssh/ssh_host_")
        || r.starts_with("/etc/cups/subscriptions.conf")
        || r.starts_with("/etc/apparmor.d/cache")
        || nombre.ends_with('~')
        || [
            ".log",
            ".tmp",
            ".swp",
            ".swx",
            ".pid",
            ".lock",
            ".sock",
            ".pyc",
            ".dpkg-old",
            ".dpkg-new",
            ".dpkg-dist",
            ".ucf-old",
            ".ucf-dist",
            "_history",
        ]
        .iter()
        .any(|f| nombre.ends_with(f))
        || matches!(
            nombre,
            ".lesshst"
                | ".viminfo"
                | ".wget-hsts"
                | ".Xauthority"
                | ".ICEauthority"
                | ".xsession-errors"
                | ".xsession-errors.old"
                | ".sudo_as_admin_successful"
                | "recently-used.xbel"
        )
}

/// De estos no se lee ni se enseña nunca el contenido.
pub(super) fn secreto(r: &str) -> bool {
    let r = r.to_lowercase();
    let nombre = r.rsplit('/').next().unwrap_or_default();
    nombre.contains("shadow")
        || nombre.starts_with("id_") && !nombre.ends_with(".pub")
        || [
            "secret",
            "password",
            "passwd",
            "token",
            "credential",
            "cookie",
            "private",
        ]
        .iter()
        .any(|x| r.contains(x) && r != "/etc/passwd")
        || [
            ".key", "_key", ".pem", ".p12", ".pfx", ".keytab", ".jks", ".kdbx", ".env",
        ]
        .iter()
        .any(|f| nombre.ends_with(f))
        || [
            "/etc/ssl/",
            "/etc/networkmanager/system-connections/",
            "/etc/wpa_supplicant/",
            "/etc/ppp/",
            "/etc/apt/auth.conf",
            "/etc/cups/printers.conf",
        ]
        .iter()
        .any(|c| r.starts_with(c))
}

/// Una línea que parece llevar una contraseña o una clave no se enseña. «PasswordAuthentication yes» sí.
fn delicada(ruta: &str, l: &str) -> bool {
    if ruta.starts_with("/etc/pam.d/") || ruta == "/etc/nsswitch.conf" {
        return false;
    }
    let b = l.to_lowercase();
    if ["$y$", "$6$", "$5$", "$1$", "$2b$", "$apr1$", "{ssha}"]
        .iter()
        .any(|x| b.contains(x))
        || b.split_once("://")
            .is_some_and(|(_, x)| x.split('/').next().is_some_and(|x| x.contains('@')))
    {
        return true;
    }
    let claves = [
        "password",
        "passwd",
        "passphrase",
        "secret",
        "token",
        "apikey",
        "api_key",
        "psk",
    ];
    let Some(desde) = claves.iter().filter_map(|x| b.find(x)).min() else {
        return false;
    };
    let resto = &b[desde..];
    let resto = resto.trim_start_matches(|c: char| c.is_alphanumeric() || c == '_' || c == '-');
    let valor = resto.trim_matches(|c: char| c.is_whitespace() || "=:\"';,".contains(c));
    !matches!(
        valor,
        "" | "yes"
            | "no"
            | "true"
            | "false"
            | "on"
            | "off"
            | "none"
            | "0"
            | "1"
            | "prohibit-password"
    )
}

/// Las líneas que cambian, con tres de alrededor: «+», «-», « » y «…» delante.
pub(super) fn diferencias(
    ruta: &str,
    antes: &str,
    ahora: &str,
) -> Result<Vec<String>, &'static str> {
    if antes.contains('\0') || ahora.contains('\0') {
        return Err("No es un archivo de texto.");
    }
    if antes.contains("PRIVATE KEY") || ahora.contains("PRIVATE KEY") {
        return Err("Lleva una clave privada: no se enseña.");
    }
    let (a, b): (Vec<&str>, Vec<&str>) = (antes.lines().collect(), ahora.lines().collect());
    let principio = a.iter().zip(&b).take_while(|(x, y)| x == y).count();
    let final_ = a[principio..]
        .iter()
        .rev()
        .zip(b[principio..].iter().rev())
        .take_while(|(x, y)| x == y)
        .count();
    let (x, y) = (
        &a[principio..a.len() - final_],
        &b[principio..b.len() - final_],
    );
    if x.len() > MAX_LINEAS || y.len() > MAX_LINEAS {
        return Err("Han cambiado demasiadas líneas para enseñarlas aquí.");
    }
    // La subsecuencia común más larga, contada desde el final.
    let ancho = y.len() + 1;
    let mut l = vec![0u16; (x.len() + 1) * ancho];
    for i in (0..x.len()).rev() {
        for j in (0..y.len()).rev() {
            l[i * ancho + j] = if x[i] == y[j] {
                l[(i + 1) * ancho + j + 1] + 1
            } else {
                l[(i + 1) * ancho + j].max(l[i * ancho + j + 1])
            };
        }
    }
    let mut todo: Vec<(char, &str)> = a[..principio].iter().map(|s| (' ', *s)).collect();
    let (mut i, mut j) = (0, 0);
    while i < x.len() || j < y.len() {
        if i < x.len() && j < y.len() && x[i] == y[j] {
            todo.push((' ', x[i]));
            (i, j) = (i + 1, j + 1);
        } else if i < x.len() && (j == y.len() || l[(i + 1) * ancho + j] >= l[i * ancho + j + 1]) {
            todo.push(('-', x[i]));
            i += 1;
        } else {
            todo.push(('+', y[j]));
            j += 1;
        }
    }
    todo.extend(a[a.len() - final_..].iter().map(|s| (' ', *s)));
    let mut se_ven = vec![false; todo.len()];
    for (n, _) in todo.iter().enumerate().filter(|(_, x)| x.0 != ' ') {
        let hasta = (n + 4).min(todo.len());
        se_ven[n.saturating_sub(3)..hasta].fill(true);
    }
    let (mut res, mut salto) = (vec![], false);
    for ((marca, texto), se_ve) in todo.into_iter().zip(se_ven) {
        if !se_ve {
            salto = true;
            continue;
        }
        if res.len() >= MAX_SALEN {
            res.push("… y más líneas".into());
            break;
        }
        if std::mem::take(&mut salto) {
            res.push("…".into());
        }
        let texto = if delicada(ruta, texto) {
            "(línea oculta: puede llevar una contraseña)".into()
        } else {
            limpio(texto, MAX_RUTA)
        };
        res.push(format!("{marca}{texto}"));
    }
    Ok(res)
}

struct Grupo {
    id: &'static str,
    titulo: &'static str,
    items: Vec<Value>,
    cortado: bool,
}

/// El informe y los archivos de configuración de los que se pueden pedir las diferencias.
pub(super) fn informe(foto: Option<&Foto>, ahora: &Foto, creado: f64) -> (Value, BTreeSet<String>) {
    // Un margen: el reloj del escritorio y el del servidor no van a la par.
    let desde = creado as i64 - 5;
    let mut grupos: Vec<Grupo> = vec![];
    let mut falta: Vec<&str> = vec![];
    let mut diffables = BTreeSet::new();
    let cortada =
        |k: &str| ahora.cortadas.contains(k) || foto.is_some_and(|f| f.cortadas.contains(k));
    let mut pon = |id, titulo, items: Vec<Value>, cortado| {
        if !items.is_empty() {
            grupos.push(Grupo {
                id,
                titulo,
                items,
                cortado,
            });
        }
    };
    let uno = |nombre: &str, detalle: String| json!({"nombre":nombre,"detalle":detalle});

    // Programas
    let mut instalados = vec![];
    let mut quitados = 0;
    match (foto.and_then(|f| f.paquetes.as_ref()), &ahora.paquetes) {
        (Some(antes), Some(hay)) => {
            let manual = |n: &str| ahora.manuales.as_ref().is_none_or(|m| m.contains(n));
            let (mut a_proposito, mut dependencias, mut fuera, mut cambiados) =
                (vec![], vec![], vec![], vec![]);
            for (n, v) in hay {
                match antes.get(n) {
                    None if manual(n) => {
                        instalados.push(n.clone());
                        a_proposito.push(uno(n, v.clone()));
                    }
                    None => dependencias.push(uno(n, v.clone())),
                    Some(w) if w != v => cambiados.push(uno(n, format!("{w} → {v}"))),
                    Some(_) => {}
                }
            }
            for (n, v) in antes.iter().filter(|(n, _)| !hay.contains_key(*n)) {
                fuera.push(uno(n, v.clone()));
            }
            quitados = fuera.len();
            let c = cortada("paquetes");
            pon("instalados", "Programas instalados", a_proposito, c);
            pon("quitados", "Programas quitados", fuera, c);
            pon(
                "dependencias",
                "Instalados porque otros los necesitan",
                dependencias,
                c,
            );
            pon("actualizados", "Programas actualizados", cambiados, c);
        }
        _ => falta.push("los programas instalados o quitados"),
    }

    let mut arrancan = vec![];
    match (foto.and_then(|f| f.servicios.as_ref()), &ahora.servicios) {
        (Some(antes), Some(hay)) => {
            arrancan = hay.difference(antes).cloned().collect();
            let l = |x: Vec<&String>| x.into_iter().map(|n| uno(n, String::new())).collect();
            pon(
                "servicios",
                "Servicios que ahora arrancan solos",
                l(hay.difference(antes).collect()),
                cortada("servicios"),
            );
            pon(
                "sin_servicio",
                "Servicios que ya no arrancan solos",
                l(antes.difference(hay).collect()),
                cortada("servicios"),
            );
        }
        _ => falta.push("los servicios que arrancan solos"),
    }

    let mut nuevas = vec![];
    match (foto.and_then(|f| f.cuentas.as_ref()), &ahora.cuentas) {
        (Some(antes), Some(hay)) => {
            let l = |a: &BTreeMap<String, String>, b: &BTreeMap<String, String>| {
                a.iter()
                    .filter(|(n, _)| !b.contains_key(*n))
                    .map(|(n, d)| uno(n, d.clone()))
                    .collect::<Vec<_>>()
            };
            nuevas = hay
                .keys()
                .filter(|n| !antes.contains_key(*n))
                .cloned()
                .collect();
            pon("cuentas", "Cuentas nuevas", l(hay, antes), false);
            pon("sin_cuenta", "Cuentas quitadas", l(antes, hay), false);
        }
        _ => falta.push("las cuentas del equipo"),
    }

    // Archivos
    let detalle = |a: &Archivo| json!({"bytes":a.bytes,"fecha":a.fecha});
    let fila = |r: &str, a: &Archivo, diff: bool| {
        let mut x = detalle(a);
        x["nombre"] = json!(r);
        if diff {
            x["diff"] = json!(true);
        }
        x
    };
    let antes = foto.and_then(|f| f.sistema.as_ref());
    let mut config = 0;
    match &ahora.sistema {
        Some(hay) => {
            let (mut c_cambia, mut c_nueva, mut c_fuera, mut c_desde) =
                (vec![], vec![], vec![], vec![]);
            let (mut o_cambia, mut o_nuevo, mut o_fuera, mut o_desde) =
                (vec![], vec![], vec![], vec![]);
            let huella = |f: Option<&Foto>, r: &str| f?.huellas.as_ref()?.get(r).cloned();
            for (r, a) in hay.iter().filter(|(r, _)| !ruido(r)) {
                let etc = r.starts_with("/etc/");
                let copia = etc && foto.is_some_and(|f| f.contenidos.contains_key(r));
                let puede = etc && !secreto(r) && a.bytes <= MAX_ARCHIVO as u64;
                match antes {
                    Some(antes) => match antes.get(r) {
                        None => {
                            // Si su lista no cupo entera, no se sabe si ya estaba.
                            if cortada("sistema") && a.cambiado < desde {
                                continue;
                            }
                            if puede {
                                diffables.insert(r.clone());
                            }
                            if etc { &mut c_nueva } else { &mut o_nuevo }.push(fila(r, a, puede));
                        }
                        Some(v) => {
                            let distinto = match (huella(foto, r), huella(Some(ahora), r)) {
                                (Some(x), Some(y)) => x != y,
                                _ => {
                                    v.bytes != a.bytes || a.cambiado >= desde && v.fecha != a.fecha
                                }
                            };
                            if distinto {
                                let puede = puede && copia;
                                if puede {
                                    diffables.insert(r.clone());
                                }
                                if etc { &mut c_cambia } else { &mut o_cambia }
                                    .push(fila(r, a, puede));
                            }
                        }
                    },
                    None if a.cambiado >= desde => {
                        if etc { &mut c_desde } else { &mut o_desde }.push(fila(r, a, false));
                    }
                    None => {}
                }
            }
            if let Some(antes) = antes.filter(|_| !cortada("sistema")) {
                for (r, a) in antes
                    .iter()
                    .filter(|(r, _)| !ruido(r) && !hay.contains_key(*r))
                {
                    if r.starts_with("/etc/") {
                        &mut c_fuera
                    } else {
                        &mut o_fuera
                    }
                    .push(fila(r, a, false));
                }
            }
            config = c_cambia.len() + c_desde.len();
            let c = cortada("sistema");
            pon("config", "Archivos de configuración cambiados", c_cambia, c);
            pon(
                "config_nueva",
                "Archivos de configuración nuevos",
                c_nueva,
                c,
            );
            pon(
                "config_fuera",
                "Archivos de configuración borrados",
                c_fuera,
                c,
            );
            pon(
                "config_desde",
                "Configuración cambiada o creada desde que se creó el escritorio",
                c_desde,
                c,
            );
            pon(
                "otros_cambia",
                "Otros archivos del sistema cambiados",
                o_cambia,
                c,
            );
            pon(
                "otros_nuevo",
                "Otros archivos del sistema nuevos",
                o_nuevo,
                c,
            );
            pon(
                "otros_fuera",
                "Otros archivos del sistema borrados",
                o_fuera,
                c,
            );
            pon(
                "otros_desde",
                "Otros archivos del sistema cambiados o creados",
                o_desde,
                c,
            );
        }
        None => falta.push("los archivos del sistema"),
    }

    let mut suyos = 0;
    match &ahora.personales {
        Some(hay) => {
            let antes = foto.and_then(|f| f.personales.as_ref());
            let l = hay
                .iter()
                .filter(|(r, a)| {
                    !ruido(r)
                        && a.cambiado >= desde
                        && antes
                            .and_then(|x| x.get(*r))
                            .is_none_or(|v| v.bytes != a.bytes || v.fecha != a.fecha)
                })
                .map(|(r, a)| fila(r, a, false))
                .collect::<Vec<_>>();
            suyos = l.len();
            pon(
                "personales",
                "Archivos creados o cambiados en las carpetas personales",
                l,
                cortada("personales"),
            );
        }
        None => falta.push("las carpetas personales"),
    }

    let mut rotos = 0;
    match &ahora.verificados {
        Some(hay) => {
            let antes = foto.and_then(|f| f.verificados.as_ref());
            let l = hay
                .iter()
                .filter(|x| antes.is_none_or(|a| !a.contains(*x)))
                .map(|x| uno(x, String::new()))
                .collect::<Vec<_>>();
            rotos = l.len();
            let titulo = if antes.is_some() {
                "Archivos de programas que ahora faltan o no son los suyos"
            } else {
                "Archivos de programas que faltan o no son los suyos (puede venir de la plantilla)"
            };
            pon("programas", titulo, l, false);
        }
        None => falta.push("si los archivos de los programas están enteros"),
    }

    let resumen = resumen(&Cuenta {
        instalados,
        quitados,
        arrancan,
        nuevas,
        config,
        suyos,
        rotos: if foto.is_some() { rotos } else { 0 },
        algo: !grupos.is_empty(),
    });
    let grupos = grupos
        .into_iter()
        .map(|g| {
            let total = g.items.len();
            let items = g.items.into_iter().take(TOPE).collect::<Vec<_>>();
            json!({"id":g.id,"titulo":g.titulo,"total":total,"cortado":g.cortado,"items":items})
        })
        .collect::<Vec<_>>();
    // De lo que no se enseña no se piden diferencias.
    let vistas = grupos
        .iter()
        .flat_map(|g| g["items"].as_array().into_iter().flatten())
        .filter(|x| x["diff"] == true)
        .filter_map(|x| x["nombre"].as_str())
        .collect::<BTreeSet<_>>();
    diffables.retain(|r| vistas.contains(r.as_str()));
    (
        json!({"resumen":resumen,"grupos":grupos,"sin_comparar":falta}),
        diffables,
    )
}

struct Cuenta {
    instalados: Vec<String>,
    quitados: usize,
    arrancan: Vec<String>,
    nuevas: Vec<String>,
    config: usize,
    suyos: usize,
    rotos: usize,
    algo: bool,
}

fn nombres(l: &[String]) -> String {
    match l {
        [a] => a.clone(),
        [a, b] => format!("{a} y {b}"),
        [a, b, c] => format!("{a}, {b} y {c}"),
        _ => format!("{}, {} y {} más", l[0], l[1], l.len() - 2),
    }
}
fn n(cuantos: usize, uno: &str, varios: &str) -> String {
    format!("{cuantos} {}", if cuantos == 1 { uno } else { varios })
}

/// «Ha instalado nginx y ha cambiado 3 archivos de configuración.»
fn resumen(c: &Cuenta) -> String {
    let mut l = vec![];
    if !c.instalados.is_empty() {
        l.push(format!("ha instalado {}", nombres(&c.instalados)));
    }
    if c.quitados > 0 {
        l.push(format!(
            "ha quitado {}",
            n(c.quitados, "programa", "programas")
        ));
    }
    if !c.arrancan.is_empty() {
        l.push(format!("ahora arranca solo {}", nombres(&c.arrancan)));
    }
    if !c.nuevas.is_empty() {
        let que = if c.nuevas.len() == 1 {
            "ha creado la cuenta"
        } else {
            "ha creado las cuentas"
        };
        l.push(format!("{que} {}", nombres(&c.nuevas)));
    }
    if c.config > 0 {
        let que = n(c.config, "archivo", "archivos");
        l.push(format!("ha cambiado {que} de configuración"));
    }
    if c.suyos > 0 {
        let que = n(c.suyos, "archivo", "archivos");
        l.push(format!("tiene {que} en las carpetas personales"));
    }
    if c.rotos > 0 {
        l.push(format!(
            "hay {} de programas que no están como venían",
            n(c.rotos, "archivo", "archivos")
        ));
    }
    let Some(ultimo) = l.pop() else {
        return if c.algo {
            "Hay algunos cambios menores: míralos abajo.".into()
        } else {
            "No se ve ningún cambio.".into()
        };
    };
    let mut t = if l.is_empty() {
        ultimo
    } else {
        format!("{} y {ultimo}", l.join(", "))
    };
    let primera = t.remove(0).to_uppercase().to_string();
    format!("{primera}{t}.")
}

#[test]
fn se_ensena_lo_justo() {
    for r in [
        "/etc/shadow",
        "/etc/gshadow-",
        "/etc/ssh/ssh_host_rsa_key",
        "/etc/ssl/private/a.key",
        "/etc/app/token.json",
        "/etc/NetworkManager/system-connections/wifi",
    ] {
        assert!(secreto(r), "{r}");
    }
    assert!(!secreto("/etc/ssh/sshd_config") && !secreto("/etc/nginx/nginx.conf"));
    assert!(ruido("/home/a/.mozilla/x") && ruido("/var/www/a.log") && ruido("/etc/shadow-"));
    assert!(!ruido("/etc/hosts") && !ruido("/var/www/html/index.html"));
    let d = |a: &str, b: &str| diferencias("/etc/x", a, b).unwrap();
    assert_eq!(d("a\nb\nc\n", "a\nB\nc\n"), [" a", "-b", "+B", " c"]);
    assert_eq!(
        d("", "password = hola\nPasswordAuthentication yes"),
        [
            "+(línea oculta: puede llevar una contraseña)",
            "+PasswordAuthentication yes"
        ]
    );
    assert!(diferencias("/etc/x", "", "-----BEGIN PRIVATE KEY-----").is_err());
    assert_eq!(limpio("a\u{202e}b\n", 9), "a?b?");
}
