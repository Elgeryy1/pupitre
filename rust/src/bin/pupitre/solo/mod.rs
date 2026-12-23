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
mod ajustes_correo;
mod ajustes_entradas;
mod alta_plantilla;
mod api_lectura;
mod atribuir_externo;
mod avisos;
mod baja_proveedor;
mod bajas;
mod bloque;
mod cambiar_correo;
mod claves;
mod compartir_entradas;
mod config_proveedor;
mod configuracion_acceso;
mod correo_smtp;
mod crear;
mod cuenta;
mod cuotas;
mod despedir;
mod direccion_acceso;
mod discos;
mod editar;
mod encendido;
mod entrada;
mod enviar_recuperacion;
mod equipo;
mod escritorios;
mod estado_portal;
mod festivos;
mod fichas_entradas;
mod freno;
mod grupos;
mod guardar_proveedor;
mod guardar_saml;
mod http_proveedor;
mod identidades_acceso;
mod importar;
mod inscripciones;
mod ldap_leer;
mod leer_saml;
mod lista_entradas;
mod miniaturas;
pub mod motor;
mod mudanzas;
mod obligar_correo;
mod oidc_descubrir;
mod orden_grupo;
mod papelera;
mod personas;
mod plantillas;
mod plazos_correo;
mod preparar_clase;
mod probar_proveedor;
mod recuperar_clave;
mod referencia_api;
mod reparto_externo;
mod reservas;
mod retirar_categoria;
mod saml_metadatos;
mod saml_peticion;
mod secretos;
mod suplencias;
mod temporales;
mod uso;
use motor::{Motor, Simulado};

struct Estado {
    bd: Escritor,
    motor: Simulado,
    freno: freno::Freno,
    preguntando: std::collections::HashSet<i64>,
    instalacion: Option<entrada::Instalacion>,
}
pub(super) struct PortalSolo {
    estado: Mutex<Estado>,
    _llave: File,
    ficha_https: Option<Value>,
    cifrado: Arc<tokio::sync::Semaphore>,
    cola: Arc<tokio::sync::Semaphore>,
    cola_recuperacion: Arc<tokio::sync::Semaphore>,
    turno_recuperacion: Arc<tokio::sync::Semaphore>,
    prueba_smtp: Mutex<()>,
    preparando_saml: Mutex<()>,
    oidc_probados: Mutex<probar_proveedor::OidcProbados>,
    pruebas_ldap: tokio::sync::Semaphore,
    ultimo_fallo_correo: std::sync::atomic::AtomicU64,
    intentos: Arc<freno::Intentos>,
    revisar: Arc<tokio::sync::Notify>,
}

pub struct Contexto<'a> {
    pub bd: &'a rusqlite::Transaction<'a>,
    pub persona: &'a Persona,
    pub datos: &'a Value,
    uri: &'a hyper::Uri,
    pub camino: &'a [&'a str],
    pub ahora: f64,
    pub huella: &'a str,
    ip: std::net::IpAddr,
    seguro: bool,
    ficha_https: Option<&'a Value>,
    fallo_correo: f64,
    pub motor: &'a mut dyn Motor,
    temporales: &'a [personas::Temporal],
}

pub struct Cambio {
    pub respuesta: Respuesta,
    pub registro: Option<String>,
}
#[derive(Clone)]
struct MotivoCambio(String);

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
        let mut respuesta = error(estado, mensaje);
        respuesta
            .extensions_mut()
            .insert(MotivoCambio(mensaje.to_owned()));
        Self {
            respuesta,
            registro: None,
        }
    }
}
pub struct Ruta {
    rol: Rol,
    personal: bool,
    temporal: bool,
    ejecutar: fn(&mut Contexto<'_>) -> Result<Cambio, Error>,
}
impl Ruta {
    pub fn nueva(rol: Rol, ejecutar: fn(&mut Contexto<'_>) -> Result<Cambio, Error>) -> Self {
        Self {
            rol,
            personal: false,
            temporal: false,
            ejecutar,
        }
    }
    fn temporal(mut self) -> Self {
        self.temporal = true;
        self
    }
    pub fn en_persona(mut self) -> Self {
        self.personal = true;
        self
    }
}

fn ruta(metodo: &Method, camino: &[&str]) -> Option<Ruta> {
    if matches!(
        (metodo, camino),
        (&Method::GET | &Method::HEAD, ["acceso", "cuenta"])
    ) {
        return Some(Ruta::nueva(Rol::Alumno, cuenta::ver));
    }
    festivos::ruta(metodo, camino)
        .or_else(|| acceso::ruta(metodo, camino))
        .or_else(|| avisos::ruta(metodo, camino))
        .or_else(|| ajustes_entradas::ruta(metodo, camino))
        .or_else(|| configuracion_acceso::ruta(metodo, camino))
        .or_else(|| direccion_acceso::ruta(metodo, camino))
        .or_else(|| identidades_acceso::ruta(metodo, camino))
        .or_else(|| inscripciones::ruta(metodo, camino))
        .or_else(|| mudanzas::ruta(metodo, camino))
        .or_else(|| plazos_correo::ruta(metodo, camino))
        .or_else(|| referencia_api::ruta(metodo, camino))
        .or_else(|| fichas_entradas::ruta(metodo, camino))
        .or_else(|| lista_entradas::ruta(metodo, camino))
        .or_else(|| compartir_entradas::ruta(metodo, camino))
        .or_else(|| orden_grupo::ruta(metodo, camino))
        .or_else(|| preparar_clase::ruta(metodo, camino))
        .or_else(|| alta_plantilla::ruta(metodo, camino))
        .or_else(|| personas::ruta(metodo, camino))
        .or_else(|| grupos::ruta(metodo, camino))
        .or_else(|| plantillas::ruta(metodo, camino))
        .or_else(|| escritorios::ruta(metodo, camino))
        .or_else(|| miniaturas::ruta(metodo, camino))
        .or_else(|| papelera::ruta(metodo, camino))
}
fn pendiente() -> Respuesta {
    error(
        StatusCode::NOT_IMPLEMENTED,
        "Esta función aún no está disponible en el modo solo.",
    )
}
fn proveedor_metadatos(camino: &[&str]) -> Option<String> {
    let ["acceso", "saml", id, "metadatos"] = camino else {
        return None;
    };
    (!id.is_empty()).then(|| {
        percent_encoding::percent_decode_str(id)
            .decode_utf8_lossy()
            .into_owned()
    })
}
fn origen(r: &Peticion, seguro: bool) -> bool {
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
    let esquema = if seguro { "https" } else { "http" };
    cab("origin") == Some(format!("{esquema}://{host}").as_str())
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
    apuntar(c.bd, c.ahora, c.huella, c.persona.id, mensaje)
}

fn apuntar(
    bd: &Connection,
    ahora: f64,
    huella: &str,
    persona: i64,
    mensaje: &str,
) -> Result<(), Error> {
    let n=bd.execute("INSERT INTO registro(cuando,quien,que,persona,rol,categoria)
        SELECT ?1,p.usuario,?2 || CASE WHEN s.huella IS NULL THEN '' ELSE ' (viendo como '||q.usuario||')' END,p.id,p.rol,p.categoria
        FROM personas q LEFT JOIN suplencias s ON s.huella=?3 JOIN personas p ON p.id=coalesce(s.admin,q.id)
        WHERE q.id=?4",params![ahora,mensaje,huella,persona])?;
    if n != 1 {
        return Err("No se pudo anotar la operación.".into());
    }
    Ok(())
}

impl PortalSolo {
    pub(super) fn abrir(base: &Path, ficha_https: Option<Value>) -> Result<Self, Error> {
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
                "categorias",
                "grupos",
                "docencia",
                "secundarios",
                "docencia_externa",
                "cuotas",
                "compartido",
                "usos",
                "inscripciones",
                "proveedores",
                "lti_cursos",
                "lti_puestos",
                "lti_identidades",
                "lti_miembros",
                "practica_repartos",
                "redes",
                "reservas",
                "horarios",
                "examenes",
                "examen_extra",
                "examen_puestos",
                "examen_intentos",
                "examen_videos",
                "examen_marcas",
                "recados",
                "escritorios",
                "codocentes",
                "tareas",
                "despliegues",
                "despliegue_piezas",
                "despliegue_para",
                "maquinas_pedidas",
                "maquinas_entregadas",
                "lti_entregas",
                "maquinas_turno",
                "ayudas",
                "tarea_para",
                "tarjetas",
                "enchufes",
                "usa",
                "enlaces",
                "escritorio_medios",
                "web_puertos",
                "web_compartida",
                "puntos",
                "papelera",
                "sobrantes",
                "tpm_sobrantes",
                "bajas",
                "plantillas",
                "medios",
                "practicas",
                "despliegue_ocultos",
                "avisos",
                "avisos_vistos",
                "identidades",
                "conexiones",
                "mensajes",
                "lti_recursos",
                "lti_notas",
                "claves_ssh",
                "bienvenidas",
                "lti_plataformas",
                "apagados",
                "claves_antes",
                "claves_api",
                "fichas",
                "mudanzas",
                "practica_alumnos",
            ],
            true,
        )?;
        let mut motor = Simulado::desde_base(&bd.0)?;
        let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
        bd.a_la_vez(|bd| acceso::retomar(bd, ahora))?;
        bd.a_la_vez(|bd| alta_plantilla::retomar(bd, &motor, ahora))?;
        bd.a_la_vez(|bd| papelera::retomar(bd, &mut motor, ahora))?;
        crear::retomar(&mut bd, &mut motor)?;
        discos::retomar(&mut bd, &mut motor, ahora)?;
        if discos::revisar(&mut bd, &mut motor, ahora).is_err() {
            eprintln!("No se han podido revisar los puntos de recuperación.");
        }
        bd.a_la_vez(|bd| temporales::revisar(bd, &motor, ahora, temporales::Paso::Arranque))?;
        bajas::retomar(&mut bd, &mut motor, ahora)?;
        let instalacion = entrada::Instalacion::preparar(&bd.0, base)?;
        Ok(Self {
            cola_recuperacion: Arc::new(tokio::sync::Semaphore::new(32)),
            turno_recuperacion: Arc::new(tokio::sync::Semaphore::new(2)),
            prueba_smtp: Mutex::new(()),
            preparando_saml: Mutex::new(()),
            oidc_probados: Default::default(),
            pruebas_ldap: tokio::sync::Semaphore::new(4),
            ultimo_fallo_correo: Default::default(),
            cifrado: Arc::new(tokio::sync::Semaphore::new(2)),
            cola: Arc::new(tokio::sync::Semaphore::new(80)),
            intentos: Default::default(),
            revisar: Default::default(),
            estado: Mutex::new(Estado {
                bd,
                motor,
                instalacion,
                freno: Default::default(),
                preguntando: Default::default(),
            }),
            _llave: llave,
            ficha_https,
        })
    }

    fn estado(&self) -> Result<std::sync::MutexGuard<'_, Estado>, Error> {
        self.estado
            .lock()
            .map_err(|_| "El portal necesita reiniciarse.".into())
    }

    fn fallo_correo(&self) -> f64 {
        f64::from_bits(
            self.ultimo_fallo_correo
                .load(std::sync::atomic::Ordering::Relaxed),
        )
    }

    fn resultado_correo(&self, resultado: &Result<(), Respuesta>) {
        let fallo = if resultado.is_err() {
            entrada::ahora().unwrap_or_default()
        } else {
            0.
        };
        self.ultimo_fallo_correo
            .store(fallo.to_bits(), std::sync::atomic::Ordering::Relaxed);
    }

    fn autorizar(
        &self,
        bd: &Connection,
        huella: &str,
        ahora: f64,
        rol: Rol,
        previa: bool,
        personal: bool,
    ) -> Result<Result<(sesion::Cuenta, bool), Option<Respuesta>>, Error> {
        sesion::autorizar(
            bd,
            huella,
            ahora,
            rol,
            previa,
            personal,
            Some(self.fallo_correo()),
        )
    }

    fn probar_correo(&self, huella: &str, datos: Option<Value>) -> Result<Respuesta, Error> {
        let prueba = {
            let estado = self.estado()?;
            let bd = &estado.bd.0;
            if let Err(r) =
                self.autorizar(bd, huella, entrada::ahora()?, Rol::Admin, false, true)?
            {
                return Ok(r.unwrap_or_else(pendiente));
            }
            let Some(datos) = datos else {
                return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
            };
            match correo_smtp::preparar(bd, &datos, |bd| {
                configuracion_acceso::secreto(bd, "correo")
            })? {
                Ok(p) => p,
                Err(r) => return Ok(r),
            }
        };
        let Ok(_turno) = self.prueba_smtp.try_lock() else {
            return Ok(error(
                StatusCode::TOO_MANY_REQUESTS,
                "Ya se está probando el servidor de correo.",
            ));
        };
        let resultado = prueba.enviar();
        self.resultado_correo(&resultado);
        if let Err(r) = resultado {
            return Ok(r);
        }
        self.estado()?.bd.a_la_vez(|bd| prueba.guardar(bd))?;
        Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true})))
    }

    pub(super) async fn atender(
        self: &Arc<Self>,
        r: Peticion,
        ip: std::net::IpAddr,
        seguro: bool,
        raiz: bool,
    ) -> Respuesta {
        let metodo = r.method().clone();
        let uri = r.uri().clone();
        let Some(api) = uri.path().strip_prefix("/api/") else {
            return match uri.path() {
                "/enlace" | "/moodle/entrar" => pendiente(),
                _ => error(StatusCode::NOT_FOUND, "No se encuentra la página."),
            };
        };
        let camino = api.split('/').collect::<Vec<_>>();
        let lectura = matches!(metodo, Method::GET | Method::HEAD);
        if lectura
            && !r.headers().contains_key(header::UPGRADE)
            && let Some(ficha) = api_lectura::ficha(r.headers())
        {
            return self
                .leer_api(uri, metodo, ficha.to_owned(), ip, seguro, raiz)
                .await;
        }
        let estado_web = lectura && api == "estado";
        let consulta = if lectura {
            sesion::consultas::ruta(&uri)
        } else {
            None
        };
        let cambio = ruta(&metodo, &camino);
        let prueba_correo = metodo == Method::POST && api == "acceso/correo/probar";
        let obligar_correo = metodo == Method::POST && api == "acceso/ajustes/correo_obligatorio";
        let ajustes_correo = metodo == Method::POST && api == "acceso/ajustes/correo";
        let baja_proveedor = match (&metodo, camino.as_slice()) {
            (&Method::DELETE, ["acceso", "proveedores", id]) if !id.is_empty() => Some(
                percent_encoding::percent_decode_str(id)
                    .decode_utf8_lossy()
                    .into_owned(),
            ),
            _ => None,
        };
        let guardar_proveedor = match (&metodo, camino.as_slice()) {
            (&Method::POST, ["acceso", "proveedores"]) => Some(None),
            (&Method::POST, ["acceso", "proveedores", id]) if !id.is_empty() => Some(Some(
                percent_encoding::percent_decode_str(id)
                    .decode_utf8_lossy()
                    .into_owned(),
            )),
            _ => None,
        };
        let probar_proveedor = match (&metodo, camino.as_slice()) {
            (&Method::POST, ["acceso", "proveedores", id, "probar"]) if !id.is_empty() => Some(
                percent_encoding::percent_decode_str(id)
                    .decode_utf8_lossy()
                    .into_owned(),
            ),
            _ => None,
        };
        let metadatos = lectura.then(|| proveedor_metadatos(&camino)).flatten();
        let publica = matches!(
            (&metodo, api),
            (&Method::GET | &Method::HEAD, "yo" | "acceso/entrada")
                | (
                    &Method::POST,
                    "entrar"
                        | "configurar"
                        | "salir"
                        | "acceso/registro"
                        | "acceso/registro/mirar"
                        | "acceso/correo/confirmar"
                        | "acceso/recuperar"
                        | "acceso/recuperar/poner"
                )
        ) || metadatos.is_some();
        let mudanza = metodo == Method::POST
            && matches!(
                camino.as_slice(),
                [
                    "acceso",
                    "mudanza",
                    "salida" | "mirar" | "entrada" | "anterior"
                ]
            );
        let confirmar = mudanza
            || metodo == Method::POST
                && matches!(
                    api,
                    "acceso/sesion/seguir" | "acceso/claves" | "acceso/cuenta/correo" | "clave"
                );
        if !publica
            && !confirmar
            && !estado_web
            && !prueba_correo
            && !obligar_correo
            && !ajustes_correo
            && baja_proveedor.is_none()
            && guardar_proveedor.is_none()
            && probar_proveedor.is_none()
            && consulta.is_none()
            && cambio.is_none()
            || r.headers().contains_key(header::UPGRADE)
            || r.headers().contains_key(header::AUTHORIZATION)
        {
            return pendiente();
        }
        if !origen(&r, seguro) {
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
        let cabeceras = (publica || confirmar).then(|| r.headers().clone());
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
        let lote =
            api == "personas/bloque" && datos.as_ref().is_some_and(|d| d["accion"] == "claves");
        let altas = api == "personas/csv" && datos.as_ref().is_some_and(|d| d["crear"] == true);
        let clase = metodo == Method::POST && api == "clase";
        let cifrar = lote
            || altas
            || clase
            || confirmar
            || cambio.as_ref().is_some_and(|r| r.temporal)
            || (metodo == Method::POST
                && matches!(
                    api,
                    "entrar" | "configurar" | "acceso/registro" | "acceso/recuperar/poner"
                ));
        let turno = if cifrar {
            let ocupado = || {
                error(
                    StatusCode::TOO_MANY_REQUESTS,
                    "Demasiados intentos a la vez. Espera un momento.",
                )
            };
            let Ok(plaza) = self.cola.clone().try_acquire_owned() else {
                return ocupado();
            };
            let intento = if matches!(api, "entrar" | "acceso/registro") || mudanza {
                let mut usuario = datos.as_ref().map(entrada::usuario).unwrap_or_default();
                if mudanza {
                    usuario = format!("mudanza:{huella}");
                } else if api == "acceso/registro" {
                    usuario.insert_str(0, "registro:");
                }
                let Some(i) = self.intentos.reservar(ip, usuario) else {
                    return ocupado();
                };
                Some(i)
            } else {
                None
            };
            let Ok(permiso) = self.cifrado.clone().acquire_owned().await else {
                return ocupado();
            };
            Some((plaza, intento, permiso))
        } else {
            None
        };
        let portal = self.clone();
        let resultado = tokio::task::spawn_blocking(move || -> Result<Respuesta, Error> {
            let _turno = turno;
            if let Some(id) = metadatos {
                return saml_metadatos::ver(&portal.estado()?.bd.0, &id);
            }
            if uri.path() == "/api/acceso/recuperar" {
                return portal.solicitar_recuperacion(datos, ip);
            }
            if prueba_correo {
                return portal.probar_correo(&huella, datos);
            }
            if obligar_correo {
                return portal.cambiar_correo_obligatorio(&huella, datos);
            }
            if ajustes_correo {
                return portal.cambiar_ajustes_correo(&huella, datos);
            }
            if let Some(id) = baja_proveedor {
                return portal.borrar_proveedor(&huella, &id);
            }
            if let Some(id) = guardar_proveedor {
                return portal.guardar_proveedor(&huella, id.as_deref(), datos);
            }
            if let Some(id) = probar_proveedor {
                return portal.probar_proveedor(&huella, &id, datos);
            }
            if let Some(h) = cabeceras {
                return portal.identificacion(uri.path(), &h, &huella, datos, ip, raiz);
            }
            let cantidad = if let Some(r) = cambio
                .as_ref()
                .filter(|r| r.temporal || lote || altas || clase)
            {
                let t = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
                let estado = portal.estado()?;
                let bd = &estado.bd.0;
                let cuenta = match portal.autorizar(bd, &huella, t, r.rol, false, r.personal)? {
                    Ok((c, _)) => c,
                    Err(res) => return Ok(res.unwrap_or_else(pendiente)),
                };
                if clase {
                    preparar_clase::cantidad(
                        bd,
                        &cuenta.persona,
                        datos.as_ref().ok_or("Faltan datos.")?,
                    )?
                } else if altas {
                    importar::cantidad(bd, &cuenta.persona, datos.as_ref().ok_or("Faltan datos.")?)?
                } else if lote {
                    bloque::cantidad(bd, &cuenta.persona, datos.as_ref().ok_or("Faltan datos.")?)?
                } else {
                    1
                }
            } else {
                0
            };
            // El cálculo costoso se hace fuera del bloqueo. Se vuelven a comprobar los permisos al escribir.
            let temporales = (0..cantidad)
                .map(|_| personas::Temporal::nueva())
                .collect::<Result<Vec<_>, _>>()?;
            let mut estado = portal.estado()?;
            if estado_web {
                let bd = estado.bd.0.transaction()?;
                let ahora = entrada::ahora()?;
                return match portal.autorizar(&bd, &huella, ahora, Rol::Alumno, false, false)? {
                    Ok((c, _)) => estado_portal::ver(&bd, &c.persona),
                    Err(r) => Ok(r.unwrap_or_else(pendiente)),
                };
            }
            let previa = uri.path() == "/api/acceso/condiciones";
            if let Some(q) = consulta {
                return Ok(sesion::consultar(
                    &estado.bd.0,
                    &huella,
                    q,
                    Some(portal.fallo_correo()),
                )?
                .unwrap_or_else(pendiente));
            }
            let Some(ruta) = cambio else {
                return Ok(pendiente());
            };
            let camino = uri.path().split('/').skip(2).collect::<Vec<_>>();
            let mut motor = estado.motor.clone();
            let mut rechazo = None;
            let resultado = estado.bd.a_la_vez(|bd| {
                let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
                let cuenta = if matches!(
                    camino.as_slice(),
                    ["acceso", "cuenta"] | ["acceso", "cuenta", "correo", "luego"]
                ) {
                    match sesion::identificar_sin_cambio(bd, &huella, ahora, ruta.personal)? {
                        Ok(c) => c,
                        Err(r) => return Ok(r),
                    }
                } else {
                    match portal.autorizar(bd, &huella, ahora, ruta.rol, previa, ruta.personal)? {
                        Ok((c, _)) => c,
                        Err(r) => return Ok(r.unwrap_or_else(pendiente)),
                    }
                };
                let Some(datos) = datos else {
                    return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
                };
                let mut c = Contexto {
                    bd,
                    persona: &cuenta.persona,
                    datos: &datos,
                    uri: &uri,
                    camino: &camino,
                    ahora,
                    huella: &huella,
                    ip,
                    seguro,
                    ficha_https: portal.ficha_https.as_ref(),
                    fallo_correo: portal.fallo_correo(),
                    motor: &mut motor,
                    temporales: &temporales,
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
            if r.status().is_success()
                && matches!(
                    camino.as_slice(),
                    ["categorias", _, "borrar"]
                        | ["papelera", _]
                        | ["plantillas", _]
                        | ["plantillas", _, "borrar"]
                )
            {
                portal.revisar.notify_one();
            } else if r.status().is_success()
                && matches!(
                    camino.as_slice(),
                    ["personas", _, "borrar"]
                        | ["personas", "bloque"]
                        | ["escritorios", _]
                        | ["escritorios", _, "apagar" | "forzar"]
                        | ["grupo"]
                        | ["grupos", "borrar" | "vaciar"]
                )
            {
                let Estado { bd, motor, .. } = &mut *estado;
                bajas::retomar(
                    bd,
                    motor,
                    SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64(),
                )?;
            }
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
