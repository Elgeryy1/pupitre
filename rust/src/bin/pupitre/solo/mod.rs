//! El modo solo trabaja sobre una base de pruebas y no dispone de destino Python.
use super::*;
use escritura::Escritor;
use hyper::{Method, header};
use pupitre::permisos::{Persona, Rol};
use rusqlite::{Connection, params};
use serde_json::{Value, json};
use std::{
    fs::File,
    path::Path,
    sync::Mutex,
    time::{SystemTime, UNIX_EPOCH},
};
mod acceso;
mod claves;
mod entrada;
mod festivos;
mod freno;
pub mod motor;
use motor::{Motor, Simulado};

struct Estado {
    bd: Escritor,
    motor: Simulado,
    freno: freno::Freno,
    instalacion: Option<entrada::Instalacion>,
}
pub(super) struct PortalSolo {
    estado: Mutex<Estado>,
    _llave: File,
    cifrado: tokio::sync::Semaphore,
}

pub struct Contexto<'a> {
    pub bd: &'a Connection,
    pub persona: &'a Persona,
    pub datos: &'a Value,
    pub camino: &'a [&'a str],
    pub ahora: f64,
    pub huella: &'a str,
    pub motor: &'a mut dyn Motor,
}

pub struct Cambio {
    pub respuesta: Respuesta,
    pub registro: Option<String>,
}
impl Cambio {
    pub fn bien(mensaje: &str) -> Self {
        Self::json(StatusCode::OK, json!({"ok":true}), Some(mensaje.to_owned()))
    }
    pub fn json(estado: StatusCode, v: Value, registro: Option<String>) -> Self {
        Self {
            respuesta: sesion::json_respuesta(estado, v),
            registro,
        }
    }
    pub fn fallo(estado: StatusCode, mensaje: &str) -> Self {
        Self {
            respuesta: error(estado, mensaje),
            registro: None,
        }
    }
}
pub struct Ruta {
    rol: Rol,
    personal: bool,
    ejecutar: fn(&mut Contexto<'_>) -> Result<Cambio, Error>,
}
impl Ruta {
    pub fn nueva(rol: Rol, ejecutar: fn(&mut Contexto<'_>) -> Result<Cambio, Error>) -> Self {
        Self {
            rol,
            personal: false,
            ejecutar,
        }
    }
    pub fn en_persona(mut self) -> Self {
        self.personal = true;
        self
    }
}

fn ruta(metodo: &Method, camino: &[&str]) -> Option<Ruta> {
    festivos::ruta(metodo, camino).or_else(|| acceso::ruta(metodo, camino))
}
fn pendiente() -> Respuesta {
    error(
        StatusCode::NOT_IMPLEMENTED,
        "Esta función aún no está disponible en el modo solo.",
    )
}
fn origen(r: &Peticion) -> bool {
    let h = r.headers();
    let cab = |k: &str| h.get(k)?.to_str().ok();
    if matches!(cab("sec-fetch-site"), Some("same-site" | "cross-site"))
        && cab("sec-fetch-mode") != Some("navigate")
    {
        return false;
    }
    if matches!(*r.method(), Method::GET | Method::HEAD)
        && !h.contains_key(header::UPGRADE)
        && !r.uri().path().ends_with("/pantalla")
    {
        return true;
    }
    let Some(host) = cab("host") else {
        return false;
    };
    cab("origin") == Some(format!("http://{host}").as_str())
}

fn cerrar(bd: &Connection, huella: &str) -> Result<Respuesta, Error> {
    if !huella.is_empty() {
        let externa: bool = bd.query_row(
            "SELECT EXISTS(SELECT 1 FROM plazos WHERE huella=? AND salida IS NOT NULL)",
            [huella],
            |r| r.get(0),
        )?;
        if externa {
            return Ok(pendiente());
        }
        bd.execute("DELETE FROM sesiones WHERE huella=?", [huella])?;
    }
    let mut res = sesion::json_respuesta(StatusCode::OK, json!({"ok":true}));
    res.headers_mut().insert(
        header::SET_COOKIE,
        HeaderValue::from_static(
            r#"vdi_sesion=""; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path=/"#,
        ),
    );
    Ok(res)
}

fn anotar(c: &Contexto<'_>, mensaje: &str) -> Result<(), Error> {
    let n=c.bd.execute("INSERT INTO registro(cuando,quien,que,persona,rol,categoria)
        SELECT ?1,p.usuario,?2 || CASE WHEN s.huella IS NULL THEN '' ELSE ' (viendo como '||q.usuario||')' END,p.id,p.rol,p.categoria
        FROM personas q LEFT JOIN suplencias s ON s.huella=?3 JOIN personas p ON p.id=coalesce(s.admin,q.id)
        WHERE q.id=?4",params![c.ahora,mensaje,c.huella,c.persona.id])?;
    if n != 1 {
        return Err("No se pudo anotar la operación.".into());
    }
    Ok(())
}

impl PortalSolo {
    pub(super) fn abrir(base: &Path) -> Result<Self, Error> {
        use std::os::unix::fs::MetadataExt;
        let meta = base
            .symlink_metadata()
            .map_err(|_| "No se encuentra la base de pruebas portal.db.")?;
        if !meta.is_file() || meta.nlink() != 1 {
            return Err("La base debe ser un archivo de pruebas sin enlaces.".into());
        }
        let ruta = base.with_file_name(".en-uso");
        // Es el mismo flock que usa web.en_uso. Se mantiene hasta cerrar la conexión.
        let llave = File::options()
            .write(true)
            .create(true)
            .truncate(false)
            .open(ruta)?;
        llave.try_lock().map_err(
            |_| "Ya hay otro portal en marcha con estos datos. Para ese antes de iniciar este.",
        )?;
        let mut bd = Escritor::conectar(
            base,
            &[
                "ajustes",
                "registro",
                "sesiones",
                "suplencias",
                "plazos",
                "accesos",
                "personas",
            ],
            true,
        )?;
        let discos =
            bd.0.prepare("SELECT volumen FROM plantillas UNION SELECT volumen FROM escritorios")?
                .query_map([], |r| r.get(0))?
                .collect::<rusqlite::Result<Vec<String>>>()?;
        let motor = Simulado::nuevo(discos);
        bd.a_la_vez(|bd| {
            acceso::retomar(
                bd,
                SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64(),
            )
        })?;
        let instalacion = entrada::Instalacion::preparar(&bd.0, base)?;
        Ok(Self {
            cifrado: tokio::sync::Semaphore::new(2),
            estado: Mutex::new(Estado {
                bd,
                motor,
                instalacion,
                freno: Default::default(),
            }),
            _llave: llave,
        })
    }

    fn estado(&self) -> Result<std::sync::MutexGuard<'_, Estado>, Error> {
        self.estado
            .lock()
            .map_err(|_| "El portal necesita reiniciarse.".into())
    }

    pub(super) async fn atender(self: &Arc<Self>, r: Peticion, ip: std::net::IpAddr) -> Respuesta {
        let metodo = r.method().clone();
        let uri = r.uri().clone();
        let Some(api) = uri.path().strip_prefix("/api/") else {
            return match uri.path() {
                "/raiz.crt" | "/enlace" | "/moodle/entrar" | "/ver" | "/rdp" => pendiente(),
                _ => error(StatusCode::NOT_FOUND, "No se encuentra la página."),
            };
        };
        let camino = api.split('/').collect::<Vec<_>>();
        let lectura = matches!(metodo, Method::GET | Method::HEAD);
        let consulta = if lectura {
            sesion::consultas::ruta(&uri)
        } else {
            None
        };
        let cambio = ruta(&metodo, &camino);
        let publica = matches!(
            (&metodo, api),
            (&Method::GET | &Method::HEAD, "yo" | "acceso/entrada")
                | (&Method::POST, "entrar" | "configurar" | "salir")
        );
        let seguir = metodo == Method::POST && api == "acceso/sesion/seguir";
        if !publica && !seguir && consulta.is_none() && cambio.is_none()
            || r.headers().contains_key(header::UPGRADE)
            || r.headers().contains_key(header::AUTHORIZATION)
        {
            return pendiente();
        }
        if !origen(&r) {
            return error(StatusCode::FORBIDDEN, "Origen no permitido.");
        }
        if metodo == Method::POST
            && !r
                .headers()
                .get(header::CONTENT_TYPE)
                .and_then(|v| v.to_str().ok())
                .and_then(|v| v.split(';').next())
                .is_some_and(|s| s.trim().eq_ignore_ascii_case("application/json"))
        {
            return error(StatusCode::UNSUPPORTED_MEDIA_TYPE, "Petición no válida.");
        }
        let cabeceras = (publica || seguir).then(|| r.headers().clone());
        let huella = match sesion::ficha(r.headers()) {
            Some(f) => sesion::sha256(f),
            None if publica => String::new(),
            None => return error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta."),
        };
        let datos = if metodo == Method::POST && api != "salir" {
            let cuerpo = http_body_util::Limited::new(r.into_body(), 256 * 1024);
            match tokio::time::timeout(Duration::from_secs(30), cuerpo.collect()).await {
                Ok(Ok(b)) => serde_json::from_slice::<Value>(&b.to_bytes())
                    .ok()
                    .filter(Value::is_object),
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
        } else {
            Some(json!({}))
        };
        let portal = self.clone();
        let resultado = tokio::task::spawn_blocking(move || -> Result<Respuesta, Error> {
            if let Some(h) = cabeceras {
                return portal.identificacion(uri.path(), &h, &huella, datos, ip);
            }
            let mut estado = portal.estado()?;
            let previa = uri.path() == "/api/acceso/condiciones";
            if let Some(q) = consulta {
                return Ok(sesion::consultar(&estado.bd.0, &huella, q)?.unwrap_or_else(pendiente));
            }
            let Some(ruta) = cambio else {
                return Ok(pendiente());
            };
            let camino = uri.path().split('/').skip(2).collect::<Vec<_>>();
            let mut motor = estado.motor.clone();
            let mut rechazo = None;
            let resultado = estado.bd.a_la_vez(|bd| {
                let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
                let cuenta =
                    match sesion::autorizar(bd, &huella, ahora, ruta.rol, previa, ruta.personal)? {
                        Ok((c, _)) => c,
                        Err(r) => return Ok(r.unwrap_or_else(pendiente)),
                    };
                let Some(datos) = datos else {
                    return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
                };
                let mut c = Contexto {
                    bd,
                    persona: &cuenta.persona,
                    datos: &datos,
                    camino: &camino,
                    ahora,
                    huella: &huella,
                    motor: &mut motor,
                };
                let cambio = (ruta.ejecutar)(&mut c)?;
                if !cambio.respuesta.status().is_success() {
                    rechazo = Some(cambio.respuesta);
                    return Err("Operación denegada.".into());
                }
                if let Some(m) = cambio.registro {
                    anotar(&c, &m)?
                }
                Ok(cambio.respuesta)
            });
            if let Some(r) = rechazo {
                return Ok(r);
            }
            let r = resultado?;
            estado.motor = motor;
            Ok(r)
        })
        .await;
        match resultado {
            Ok(Ok(r)) => r,
            _ => error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Algo ha fallado en el servidor. Inténtalo de nuevo.",
            ),
        }
    }
}
