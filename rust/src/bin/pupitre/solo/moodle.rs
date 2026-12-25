//! Moodle y otras aulas virtuales con LTI 1.3: entrada, elegir contenido y notas de vuelta.
//! La identidad es siempre plataforma + identificador fijo, nunca el correo ni el nombre. Nadie entra por aquí como gestión o administración.
//! Se habla con el aula virtual sin la base cogida.
use super::{
    ajustes_correo::imprimible,
    claves::vacio,
    fichas_acceso::{azar, leer_galleta, nueva, salta, usar, ver},
    mudanzas,
    reconocer::EXTERNA,
    *,
};
use base64ct::{Base64UrlUnpadded, Encoding};
use protocolo::{Bien, Firma, Mal, Plataforma, en_casa, no, nodo, texto_de};
use rusqlite::{OptionalExtension, Transaction};
use sesion::consultas::filas;
use std::collections::{BTreeSet, HashMap};
use url::{Url, form_urlencoded};

mod contenido;
mod cuentas;
mod cursos;
mod guardado;
mod notas;
pub(super) use notas::al_publicar;
mod plataformas;
mod plugin;
mod protocolo;

pub(super) use notas::estado;
pub(super) use plugin::llega;

const TARDE: &str = "Ha pasado demasiado tiempo, o esta página ya se había usado. Vuelve a abrir la actividad desde tu aula virtual.";

#[derive(Default)]
pub(super) struct Moodle {
    /// Las plataformas se conservan porque recuerdan sus claves y sus permisos.
    vivas: Mutex<HashMap<String, Arc<Plataforma>>>,
    firma: Mutex<Option<Arc<Firma>>>,
    /// Una sola cola a la vez.
    mandando: Mutex<()>,
    /// Hay una máquina entregada por guardar.
    guardar: tokio::sync::Notify,
}

#[derive(Clone, PartialEq)]
pub(super) enum Paso {
    // Las hace el navegador o el aula virtual, sin sesión.
    Entrar,
    Vuelta,
    Plugin(String),
    Fin,
    Claves,
    Hueco(String),
    AltaVer,
    Alta,
    PaseVer,
    Pase,
    // Con sesión.
    Enlazar,
    Actividades,
    Actividad(i64),
    Notas(i64),
    Reintentar(i64),
    Revisar(i64),
    Grupo(i64),
    Plataformas,
    Guardar(Option<String>),
    Borrar(String),
    Probar(String),
    Conectar(String),
    Quitar(String),
    Soltar(String, i64),
}

pub(super) fn paso(m: &Method, camino: &[&str]) -> Option<Paso> {
    let id = |s: &str| {
        percent_encoding::percent_decode_str(s)
            .decode_utf8_lossy()
            .into_owned()
    };
    let camino = match camino {
        ["lti", resto @ ..] => resto,
        ["moodle", resto @ ..] if m == Method::POST => {
            return match resto {
                ["v1", que] if !que.is_empty() => Some(Paso::Plugin(id(que))),
                ["pase"] => Some(Paso::Pase),
                ["pase", "ver"] => Some(Paso::PaseVer),
                _ => None,
            };
        }
        _ => return None,
    };
    let n = |s: &str| {
        let vale = (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
        vale.then(|| s.parse().ok()).flatten()
    };
    if camino.iter().any(|s| s.is_empty()) {
        return None;
    }
    Some(match (m.as_str(), camino) {
        ("GET" | "HEAD" | "POST", ["entrar"]) => Paso::Entrar,
        ("POST", ["vuelta"]) => Paso::Vuelta,
        ("GET" | "HEAD", ["fin"]) => Paso::Fin,
        ("GET" | "HEAD", ["claves"]) => Paso::Claves,
        ("POST", ["hueco", que]) => Paso::Hueco(id(que)),
        ("GET" | "HEAD", ["alta"]) => Paso::AltaVer,
        ("POST", ["alta"]) => Paso::Alta,
        ("POST", ["enlazar"]) => Paso::Enlazar,
        ("GET" | "HEAD", ["actividades"]) => Paso::Actividades,
        ("GET" | "HEAD", ["actividades", i]) => Paso::Actividad(n(i)?),
        ("POST", ["actividades", i, "notas"]) => Paso::Notas(n(i)?),
        ("POST", ["actividades", i, "reintentar"]) => Paso::Reintentar(n(i)?),
        ("POST", ["cursos", i, "revisar"]) => Paso::Revisar(n(i)?),
        ("POST", ["cursos", i]) => Paso::Grupo(n(i)?),
        ("GET" | "HEAD", ["plataformas"]) => Paso::Plataformas,
        ("POST", ["plataformas"]) => Paso::Guardar(None),
        ("POST", ["plataformas", p]) => Paso::Guardar(Some(id(p))),
        ("DELETE", ["plataformas", p]) => Paso::Borrar(id(p)),
        ("POST", ["plataformas", p, "probar"]) => Paso::Probar(id(p)),
        ("POST", ["plataformas", p, "plugin"]) => Paso::Conectar(id(p)),
        ("DELETE", ["plataformas", p, "plugin"]) => Paso::Quitar(id(p)),
        ("DELETE", ["plataformas", p, "cuentas", i]) => Paso::Soltar(id(p), n(i)?),
        _ => return None,
    })
}

impl Paso {
    /// Llega como formulario desde otra web, o firmado de servidor a servidor.
    fn de_fuera(&self) -> bool {
        matches!(self, Self::Entrar | Self::Vuelta | Self::Plugin(_))
    }
    fn publico(&self) -> bool {
        self.de_fuera()
            || matches!(
                self,
                Self::Fin
                    | Self::Claves
                    | Self::Hueco(_)
                    | Self::AltaVer
                    | Self::Alta
                    | Self::PaseVer
                    | Self::Pase
            )
    }
}

/// Lo que trae una petición.
struct Llega {
    post: bool,
    cuerpo: Vec<u8>,
    cabeceras: hyper::HeaderMap,
    q: Quien,
}
impl Llega {
    /// El primer campo con ese nombre, del formulario o de la dirección.
    fn campo(&self, nombre: &str) -> Option<String> {
        let datos = if self.post {
            &self.cuerpo[..]
        } else {
            self.q.uri.query().unwrap_or_default().as_bytes()
        };
        form_urlencoded::parse(datos)
            .find(|(k, _)| k == nombre)
            .map(|(_, v)| v.into_owned())
    }
    fn json(&self) -> Option<Value> {
        if !self.post {
            return Some(json!({}));
        }
        serde_json::from_slice::<Value>(&self.cuerpo)
            .ok()
            .filter(Value::is_object)
    }
    fn datos(&self) -> Bien<Value> {
        self.json()
            .map_or_else(|| no(400, "Petición no válida."), Ok)
    }
}

/// Un aula virtual dada de alta.
#[derive(Clone)]
struct Aula {
    id: String,
    nombre: String,
    emisor: String,
    cliente: String,
    ajustes: Value,
    categoria: String,
    docentes: bool,
    conexion: Option<String>,
}

fn plataforma(bd: &Connection, id: &str, activa: bool) -> Bien<Option<Aula>> {
    let fila = bd
        .query_row(
            "SELECT id,nombre,emisor,cliente,ajustes,categoria,docentes,conexion FROM lti_plataformas WHERE id=? AND (activa OR ?)",
            params![id, !activa],
            |r| {
                Ok((
                    r.get::<_, String>(4)?,
                    Aula {
                        id: r.get(0)?,
                        nombre: r.get(1)?,
                        emisor: r.get(2)?,
                        cliente: r.get(3)?,
                        ajustes: Value::Null,
                        categoria: r.get(5)?,
                        docentes: r.get(6)?,
                        conexion: r.get(7)?,
                    },
                ))
            },
        )
        .optional()?;
    let Some((ajustes, mut v)) = fila else {
        return Ok(None);
    };
    v.ajustes = serde_json::from_str(&ajustes)?;
    Ok(Some(v))
}

fn la(bd: &Connection, id: &str) -> Bien<Aula> {
    plataforma(bd, id, false)?.map_or_else(|| no(404, "Esa conexión no existe."), Ok)
}

/// La dirección del portal, sin barra final.
fn direccion(bd: &Connection) -> Bien<String> {
    match sesion::ajuste(bd, "direccion")?.as_str() {
        Some(s) if !s.is_empty() => Ok(s.to_owned()),
        _ => no(409, "Falta poner la dirección del portal en «Acceso»."),
    }
}

/// LTI exige HTTPS. Sin cifrar solo se admite este mismo equipo, para pruebas.
fn seguro(bd: &Connection) -> Bien<()> {
    let base = direccion(bd)?;
    if !base.starts_with("https://") && !en_casa(&nodo(&base)) {
        return no(
            409,
            "Moodle y Pupitre se pasan identidades por el navegador, así que Pupitre debe ir cifrado (https). Actívalo en el servidor con VDI_TLS=propio, como explica el LEEME, y cambia la dirección del portal en «Acceso».",
        );
    }
    Ok(())
}

fn estado_http(codigo: u16) -> StatusCode {
    StatusCode::from_u16(codigo).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR)
}

/// Lo que se responde con datos cuando algo no se puede hacer.
fn contestar(r: Bien<Respuesta>) -> Result<Respuesta, Error> {
    match r {
        Ok(r) => Ok(r),
        Err(Mal::No(c, m)) => Ok(error(estado_http(c), &m)),
        Err(Mal::Aviso(r)) => Ok(*r),
        Err(Mal::Luego(m)) => Err(m.into()),
        Err(Mal::Interno(e)) => Err(e),
    }
}

/// Con comillas y «&» como los escribe `html.escape`.
fn escapar(s: &str) -> String {
    s.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#x27;")
}

/// Página suelta, sin sesión. Con v, se deja ver dentro de esa plataforma y de ninguna otra web.
#[derive(Default)]
struct Pagina<'a> {
    titulo: &'a str,
    parrafo: &'a str,
    v: Option<&'a Aula>,
    ficha: Option<&'a str>,
    enlace: Option<String>,
    codigo: Option<u16>,
}
impl Pagina<'_> {
    fn hacer(self) -> Bien<Respuesta> {
        let (titulo, parrafo) = (escapar(self.titulo), escapar(self.parrafo));
        let ficha = self.ficha.map(escapar);
        let guion = ficha.as_ref().map_or(
            "",
            |_| r#"<script type="module" src="/web/partes/moodle-elegir.js"></script>"#,
        );
        let dato = ficha.map_or(String::new(), |f| format!(r#" data-ficha="{f}""#));
        let boton = self.enlace.map_or(String::new(), |u| {
            format!(
                r#"<p><a class="boton" href="{}" target="_blank" rel="noopener noreferrer">Abrir en una pestaña nueva</a></p>"#,
                escapar(&u)
            )
        });
        let html = format!(
            r#"<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{titulo} · Pupitre</title><link rel="stylesheet" href="/web/estilo.css"><link rel="stylesheet" href="/web/partes/moodle.css">{guion}</head><body><main class="suelta-lti" id="hueco"{dato}><h1>{titulo}</h1><p>{parrafo}</p>{boton}</main></body></html>"#
        );
        let mut r = texto(
            estado_http(self.codigo.unwrap_or(200)),
            "text/html; charset=utf-8",
            html.into_bytes(),
        );
        archivos::cabeceras(&mut r, "no-store");
        if let Some(v) = self.v {
            let sitio = |url: &str| {
                let (esquema, resto) = url.split_once("://").unwrap_or_default();
                let donde = resto.split(['/', '?', '#']).next().unwrap_or_default();
                format!("{}://{donde}", esquema.to_lowercase())
            };
            let de = BTreeSet::from([sitio(&v.emisor), sitio(texto_de(&v.ajustes, "entrada"))]);
            let de = de.into_iter().collect::<Vec<_>>().join(" ");
            let nombre = header::CONTENT_SECURITY_POLICY;
            let csp = r.headers().get(&nombre).and_then(|v| v.to_str().ok());
            let mut csp = csp
                .unwrap_or_default()
                .replace("frame-ancestors 'none'", &format!("frame-ancestors {de}"));
            if !dato.is_empty() {
                csp = csp.replace("form-action 'self'", &format!("form-action {de}"));
            }
            let csp = csp.parse().map_err(|_| "Dirección no válida.");
            r.headers_mut().insert(nombre, csp.map_err(Error::from)?);
            r.headers_mut().remove(header::X_FRAME_OPTIONS);
        }
        Ok(r)
    }
}

/// Lo que no deja entrar se cuenta en una página.
fn en_pagina(r: Bien<Respuesta>, v: Option<&Aula>) -> Bien<Respuesta> {
    let Err(Mal::No(codigo, m)) = r else {
        return r;
    };
    Pagina {
        titulo: "No se ha podido entrar",
        parrafo: &m,
        v,
        codigo: Some(codigo),
        ..Default::default()
    }
    .hacer()
}

impl PortalSolo {
    pub(super) async fn moodle(
        self: &Arc<Self>,
        r: Peticion,
        paso: Paso,
        ip: std::net::IpAddr,
        seguro: bool,
    ) -> Respuesta {
        let cab = r.headers();
        if cab.contains_key(header::UPGRADE) {
            return pendiente();
        }
        let post = r.method() == Method::POST;
        let con_clave = sesion::portador(cab).is_some();
        let clase = cab.get(header::CONTENT_TYPE).and_then(|v| v.to_str().ok());
        let clase = clase.unwrap_or_default().split(';').next();
        let clase = clase.unwrap_or_default().trim().to_ascii_lowercase();
        if !paso.de_fuera() {
            if !origen(&r, seguro) {
                return error(StatusCode::FORBIDDEN, "Origen no permitido.");
            }
            if post && !con_clave && clase != "application/json" {
                return error(StatusCode::UNSUPPORTED_MEDIA_TYPE, "Petición no válida.");
            }
        }
        let huella = match sesion::huella(cab) {
            Some(h) => h,
            None if paso.publico() => String::new(),
            None => return error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta."),
        };
        let mut l = Llega {
            post,
            cuerpo: Vec::new(),
            cabeceras: cab.clone(),
            q: Quien {
                uri: r.uri().clone(),
                huella,
                ip,
                seguro,
                propio: false,
            },
        };
        let formulario = matches!(paso, Paso::Entrar | Paso::Vuelta);
        if post && (!formulario || clase == "application/x-www-form-urlencoded") {
            let cuerpo = http_body_util::Limited::new(r.into_body(), 256 * 1024);
            match tokio::time::timeout(Duration::from_secs(30), cuerpo.collect()).await {
                Ok(Ok(b)) => l.cuerpo = b.to_bytes().to_vec(),
                Ok(Err(_)) => {
                    return error(
                        StatusCode::PAYLOAD_TOO_LARGE,
                        "La petición es demasiado grande.",
                    );
                }
                Err(_) => {
                    return error(
                        StatusCode::REQUEST_TIMEOUT,
                        "La petición ha tardado demasiado.",
                    );
                }
            }
        }
        // Comprobar la contraseña gasta mucho; lo demás puede esperar a la red.
        let turno = if paso == Paso::Enlazar {
            let Ok(plaza) = self.cola.clone().try_acquire_owned() else {
                return error(
                    StatusCode::TOO_MANY_REQUESTS,
                    "Demasiados intentos a la vez. Espera un momento.",
                );
            };
            (Some(plaza), self.cifrado.clone().acquire_owned().await)
        } else {
            (None, self.externos.clone().acquire_owned().await)
        };
        if turno.1.is_err() {
            return averia();
        }
        let portal = self.clone();
        let hay_envios = matches!(paso, Paso::Notas(_) | Paso::Reintentar(_));
        let hecho = tokio::task::spawn_blocking(move || {
            let _turno = turno;
            contestar(portal.atender_moodle(&paso, &l))
        })
        .await;
        match hecho {
            Ok(Ok(r)) => {
                if hay_envios && r.status().is_success() {
                    let portal = self.clone();
                    tokio::task::spawn_blocking(move || {
                        if portal.enviar_notas().is_err() {
                            eprintln!("No se han podido enviar las notas al aula virtual.");
                        }
                    });
                }
                r
            }
            Ok(Err(e)) => {
                eprintln!("Moodle: {e}");
                averia()
            }
            Err(_) => averia(),
        }
    }

    fn atender_moodle(&self, paso: &Paso, l: &Llega) -> Bien<Respuesta> {
        match paso {
            Paso::Entrar => self.lti_entrar(l),
            Paso::Vuelta => self.lti_vuelta(l),
            Paso::Plugin(que) => self.atender_plugin(l, que),
            Paso::PaseVer => self.pase_ver(l),
            Paso::Pase => self.pase_usar(l),
            Paso::Fin => self.lti_fin(l),
            Paso::Claves => {
                let jwk = self.firma_moodle(&self.estado()?.bd.0)?.jwk.clone();
                Ok(sesion::json_respuesta(
                    StatusCode::OK,
                    json!({"keys":[jwk]}),
                ))
            }
            Paso::Hueco(que) => self.lti_hueco(l, que),
            Paso::AltaVer => self.lti_alta_ver(l),
            Paso::Alta => self.lti_alta(l),
            Paso::Enlazar => self.lti_enlazar(l),
            Paso::Actividades => self.con_rol(l, (Rol::Docente, false), notas::actividades),
            Paso::Actividad(i) => {
                self.con_rol(l, (Rol::Docente, false), |c| notas::actividad(c, *i))
            }
            Paso::Notas(i) => self.con_rol(l, (Rol::Docente, false), |c| notas::poner(c, *i)),
            Paso::Reintentar(i) => {
                self.con_rol(l, (Rol::Docente, false), |c| notas::reintentar(c, *i))
            }
            Paso::Revisar(i) => self.revisar_curso(l, *i),
            Paso::Grupo(i) => self.con_rol(l, (Rol::Admin, false), |c| cursos::grupo(c, *i)),
            Paso::Plataformas => {
                self.con_rol(l, (Rol::Admin, false), |c| self.ver_plataformas(c.bd))
            }
            // Lo que se recordaba de ella ya no vale, aunque se guarde igual.
            Paso::Guardar(i) => {
                let r = self.con_rol(l, (Rol::Admin, true), |c| {
                    plataformas::guardar(c, i.as_deref())
                });
                self.olvidar_moodle(i.as_deref().unwrap_or_default());
                r
            }
            Paso::Borrar(i) => {
                let r = self.con_rol(l, (Rol::Admin, true), |c| plataformas::borrar(c, i));
                self.olvidar_moodle(i);
                r
            }
            Paso::Probar(i) => self.probar_plataforma(l, i),
            Paso::Conectar(i) => {
                self.con_rol(l, (Rol::Admin, true), |c| plataformas::conectar(c, i))
            }
            Paso::Quitar(i) => self.con_rol(l, (Rol::Admin, true), |c| plataformas::quitar(c, i)),
            Paso::Soltar(i, n) => {
                self.con_rol(l, (Rol::Admin, true), |c| plataformas::soltar(c, i, *n))
            }
        }
    }

    /// Una petición de quien ha entrado. Los secretos que haya cambiado vuelven a como estaban si no se confirma.
    fn con_rol(
        &self,
        l: &Llega,
        (rol, personal): (Rol, bool),
        f: impl FnOnce(&mut Contexto<'_>) -> Bien<Cambio>,
    ) -> Bien<Respuesta> {
        let mut e = self.estado()?;
        let mut antes = None;
        let r = e.operar(self, &l.q, (rol, personal), l.json(), &[], |c| {
            if personal && rol == Rol::Admin {
                antes = Some(secretos::leer(c.bd)?);
            }
            match f(c) {
                Ok(c) => Ok(c),
                Err(Mal::No(c, m)) => Ok(Cambio::fallo(estado_http(c), &m)),
                Err(Mal::Aviso(respuesta)) => Ok(Cambio {
                    respuesta: *respuesta,
                    registro: None,
                }),
                Err(Mal::Luego(m)) => Err(m.into()),
                Err(Mal::Interno(e)) => Err(e),
            }
        });
        if let Some(antes) = antes
            && !r.as_ref().is_ok_and(|r| r.status().is_success())
            && secretos::leer(&e.bd.0)? != antes
        {
            secretos::guardar(&e.bd.0, &antes)?;
        }
        Ok(r?)
    }

    /// Varias escrituras a la vez. Una negativa las deshace.
    fn apuntar_moodle<T>(&self, f: impl FnOnce(&Transaction<'_>) -> Bien<T>) -> Bien<T> {
        let mut mal = None;
        let r = self.estado()?.bd.a_la_vez(|t| {
            f(t).map_err(|e| {
                mal = Some(e);
                "Operación denegada.".into()
            })
        });
        match mal {
            Some(e) => Err(e),
            None => Ok(r?),
        }
    }

    /// Lo que se hace en nombre de una persona sin que sea ella quien lo pide.
    fn como<T>(
        &self,
        (ip, seguro): (std::net::IpAddr, bool),
        persona: &Persona,
        f: impl FnOnce(&mut Contexto<'_>) -> Bien<T>,
    ) -> Bien<T> {
        let mut e = self.estado()?;
        let e = &mut *e;
        let (mut motor, mut aula) = (e.motor.clone(), e.aula.clone());
        let equipos = &mut e.equipos;
        let ficha_https = self.ficha_https();
        let (uri, vacios) = (hyper::Uri::from_static("/"), json!({}));
        let mut mal = None;
        let r = e.bd.a_la_vez(|bd| {
            let mut c = Contexto {
                bd,
                persona,
                datos: &vacios,
                uri: &uri,
                camino: &[],
                ahora: segundos()?,
                huella: "",
                ip,
                seguro,
                ficha_https: ficha_https.as_ref(),
                fallo_correo: self.fallo_correo(),
                motor: &mut motor,
                equipos,
                aula: &mut aula,
                temporales: &[],
                moviendo: &[],
            };
            f(&mut c).map_err(|e| {
                mal = Some(e);
                "Operación denegada.".into()
            })
        });
        if let Some(m) = mal {
            return Err(m);
        }
        let r = r?;
        (e.motor, e.aula) = (motor, aula);
        Ok(r)
    }

    fn firma_moodle(&self, bd: &Connection) -> Bien<Arc<Firma>> {
        let mut g = self.moodle.firma.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(f) = &*g {
            return Ok(f.clone());
        }
        let mut mapa = secretos::leer(bd)?;
        let pem = match mapa.get("lti").filter(|s| !s.is_empty()) {
            Some(s) => s.clone(),
            None => {
                let s = protocolo::par()?;
                mapa.insert("lti".into(), s.clone());
                secretos::guardar(bd, &mapa)?;
                s
            }
        };
        let f = Arc::new(Firma::nueva(&pem)?);
        *g = Some(f.clone());
        Ok(f)
    }

    /// El objeto que habla con la plataforma. Si han cambiado sus ajustes, se hace otro.
    fn cliente_moodle(&self, bd: &Connection, v: &Aula) -> Bien<Arc<Plataforma>> {
        let mut cfg = v.ajustes.clone();
        cfg["emisor"] = json!(v.emisor);
        cfg["cliente"] = json!(v.cliente);
        let firma = self.firma_moodle(bd)?;
        let mut g = self.moodle.vivas.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(p) = g.get(&v.id).filter(|p| p.c == cfg) {
            return Ok(p.clone());
        }
        let p = Arc::new(Plataforma::nueva(cfg, firma));
        g.insert(v.id.clone(), p.clone());
        Ok(p)
    }

    fn olvidar_moodle(&self, id: &str) {
        let mut g = self.moodle.vivas.lock().unwrap_or_else(|e| e.into_inner());
        g.remove(id);
    }
}
