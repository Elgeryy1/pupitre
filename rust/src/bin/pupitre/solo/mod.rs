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
    time::{Instant, SystemTime, UNIX_EPOCH},
};
mod acceso;
mod acceso_externo;
mod ajustes_correo;
mod ajustes_entradas;
mod almacen_paquetes;
pub(crate) mod almacenes;
mod almacenes_portal;
mod alta_plantilla;
mod arbol;
mod asistente;
mod atribuir_externo;
mod aula;
mod averias;
mod aviso_dentro;
mod avisos;
pub(crate) mod avisos_solos;
mod baja_proveedor;
mod bajas;
mod binario;
mod bloque;
mod cabe;
mod cambiado;
mod cambiar_correo;
mod captura;
mod central;
mod centro;
mod cierre;
mod claves;
mod claves_firma;
mod colas;
mod compartir_entradas;
mod config_proveedor;
mod configuracion_acceso;
pub(crate) mod copias;
mod copiloto;
mod correo_reservas;
mod correo_smtp;
mod crear;
mod cuaderno;
mod cuenta;
mod cuidado;
mod cuidado_fondo;
mod cuidar_discos;
mod cuotas;
mod despedir;
mod despliegues;
mod despliegues_borrados;
mod desuso;
mod direccion_acceso;
mod directo;
mod discos;
mod discos_segundo;
mod editar;
mod efecto;
mod encendido;
pub(crate) mod enchufes;
mod entrada;
mod entradas;
mod enviar_recuperacion;
mod equipo;
mod escritorios;
mod espacio;
mod estado_partes;
mod estado_portal;
mod examen;
mod factura;
mod faenas;
mod fichas_acceso;
mod fichas_entradas;
mod freno;
mod graficas;
mod grupos;
mod guardar_proveedor;
mod guardar_saml;
mod guia;
pub(crate) mod historia;
mod hora_punta;
// Falta enganchar el repaso al arrancar y el periódico: ver ESTADO.md.
#[allow(dead_code)]
mod historial_fondo;
mod horarios;
mod http_proveedor;
mod identidades_acceso;
mod importar;
mod informe;
mod inscripciones;
pub(crate) mod invitado;
mod ip_internet;
mod ldap_leer;
mod leer_saml;
mod limites;
mod limites_vivos;
mod lista_entradas;
mod listo;
mod manual;
mod miniaturas;
pub(crate) mod minimas;
mod moodle;
pub mod motor;
mod mudanza_centro;
pub(crate) use mudanza_centro::orden as sacar_centro;
mod mudanzas;
mod nodos;
mod nube;
mod obligar_correo;
mod obras;
mod oidc_canje;
mod oidc_descubrir;
mod oidc_ficha;
mod orden_grupo;
mod papelera;
pub(crate) mod paradas;
mod paso_a_paso;
mod permisos_alumnado;
mod personas;
mod plantillas;
mod plazos_correo;
mod portadas;
mod practicas;
mod preparar_clase;
pub(crate) mod prevision;
mod probar_proveedor;
mod puente;
pub(crate) mod puesta;
mod reconocer;
mod recuperar_clave;
mod recursos;
pub(crate) mod red_viva;
mod redes;
mod redes_centro;
mod referencia_api;
mod reparto_externo;
mod reparto_previo;
mod reservas;
mod retirar_categoria;
mod retos;
mod saml_metadatos;
mod saml_peticion;
mod saml_respuesta;
mod saml_salida;
mod secretos;
mod servidor;
mod sucesos;
mod suplencias;
mod suspender;
mod taller;
mod tandas;
mod tareas;
mod temporales;
mod timos;
mod trabajos;
mod traer;
mod uso;
mod viajeras;
mod visores;
mod windows;
mod windows_ciclo;
mod xml_firma;
use central::Central;
use equipo::apagado::Equipos;
use motor::{Motor, Simulado};

struct Estado {
    bd: Escritor,
    motor: Central,
    equipos: Equipos,
    aula: directo::Aula,
    finales: estado_partes::Finales,
    insistir: pupitre::horarios::Insistir,
    freno: freno::Freno,
    preguntando: std::collections::HashSet<i64>,
    instalacion: Option<entrada::Instalacion>,
    conmutador: enchufes::Conmutador,
    turnos: tareas::reparto::Turnos,
    windows: windows::Windows,
    cuidado: cuidado::Cuidado,
    asistente: asistente::Asistente,
    /// Discos que se están copiando o leyendo sin retener el portal.
    en_obra: discos::EnObra,
    /// Los discos que se están pasando a otro almacén.
    moviendo: Vec<String>,
    entregando: std::collections::VecDeque<crear::entregas::vigilar::Pendiente>,
}
pub(super) struct PortalSolo {
    estado: Mutex<Estado>,
    /// Para el motor real, que necesita la base al encender.
    yo: Arc<std::sync::OnceLock<std::sync::Weak<PortalSolo>>>,
    datos: std::path::PathBuf,
    _llave: File,
    tls: Option<Arc<crate::tls_externo::TlsExterno>>,
    cifrado: Arc<tokio::sync::Semaphore>,
    cola: Arc<tokio::sync::Semaphore>,
    cola_recuperacion: Arc<tokio::sync::Semaphore>,
    turno_recuperacion: Arc<tokio::sync::Semaphore>,
    prueba_smtp: Mutex<()>,
    preparando_saml: Mutex<()>,
    oidc_probados: Mutex<probar_proveedor::OidcProbados>,
    pruebas_ldap: tokio::sync::Semaphore,
    oidc_vivos: Mutex<oidc_canje::OidcVivos>,
    turno_ldap: tokio::sync::Semaphore,
    externos: Arc<tokio::sync::Semaphore>,
    ultimo_fallo_correo: std::sync::atomic::AtomicU64,
    intentos: Arc<freno::Intentos>,
    revisar: Arc<tokio::sync::Notify>,
    pincel: Arc<tokio::sync::Semaphore>,
    emisiones: Mutex<pupitre::emision::Emisiones>,
    puente: puente::Puente,
    camara: Arc<miniaturas::Camara>,
    pasos: directo::Pasos,
    copias: copias::Copias,
    repartir: Arc<tokio::sync::Notify>,
    entradas: entradas::Entradas,
    listos: listo::Listos,
    moodle: moodle::Moodle,
    practicas: practicas::Turnos,
    pruebas: hora_punta::Pruebas,
    taller: taller::Taller,
    entregar: Arc<tokio::sync::Notify>,
    discos: Mutex<()>,
    /// Cuántos aguardan ese turno: el repaso de noche se aparta por ellos.
    esperan_discos: std::sync::atomic::AtomicUsize,
    /// La última vez que se volvió a probar lo de una baja o un despliegue que se había dejado de borrar.
    rendidos: Mutex<Instant>,
    /// Las pruebas acortan la espera entre dos intentos de lo que ha fallado.
    #[cfg(test)]
    descanso: std::sync::OnceLock<Duration>,
    almacenes: Arc<almacenes::Almacenes>,
    traslado: Mutex<Option<almacenes_portal::Traslado>>,
}

/// Lo que ocupa una petición mientras se calculan contraseñas.
struct Turno {
    _plaza: tokio::sync::OwnedSemaphorePermit,
    _intento: Option<freno::Reserva>,
    cifrado: Option<tokio::sync::OwnedSemaphorePermit>,
}

impl Turno {
    /// Quien pasa a esperar a la red deja sitio a las contraseñas de los demás.
    fn soltar_cifrado(&mut self) {
        self.cifrado = None;
    }
}

/// Quién hace la petición y qué pide.
#[derive(Clone)]
struct Quien {
    uri: hyper::Uri,
    huella: String,
    ip: std::net::IpAddr,
    seguro: bool,
    /// Llega con una clave limitada, que aquí solo vale para sus escritorios.
    propio: bool,
}

fn segundos() -> Result<f64, Error> {
    Ok(SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64())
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
    equipos: &'a mut Equipos,
    pub aula: &'a mut directo::Aula,
    temporales: &'a [personas::Temporal],
    /// Los discos que se están pasando a otro almacén.
    moviendo: &'a [String],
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
    subida: Option<&'static binario::Subida>,
    ejecutar: fn(&mut Contexto<'_>) -> Result<Cambio, Error>,
}
impl Ruta {
    pub fn nueva(rol: Rol, ejecutar: fn(&mut Contexto<'_>) -> Result<Cambio, Error>) -> Self {
        Self {
            rol,
            personal: false,
            temporal: false,
            subida: None,
            ejecutar,
        }
    }
    /// Recibe un cuerpo binario en vez de JSON.
    fn con_archivo(rol: Rol, subida: &'static binario::Subida) -> Self {
        Self {
            subida: Some(subida),
            ..Self::nueva(rol, |_| Err("Falta el archivo.".into()))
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
    if matches!((metodo, camino), (&Method::POST, ["efecto"])) {
        return Some(Ruta::nueva(Rol::Alumno, efecto::ver));
    }
    almacen_paquetes::ruta(metodo, camino)
        .or_else(|| horarios::ruta(metodo, camino))
        .or_else(|| nodos::ruta(metodo, camino))
        .or_else(|| tandas::ruta(metodo, camino))
        // Antes que escritorios y despliegues, que recogen cualquier orden.
        .or_else(|| copiloto::ruta(metodo, camino))
        .or_else(|| acceso::ruta(metodo, camino))
        .or_else(|| averias::ruta(metodo, camino))
        .or_else(|| avisos::ruta(metodo, camino))
        .or_else(|| avisos_solos::ruta(metodo, camino))
        .or_else(|| timos::ruta(metodo, camino))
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
        .or_else(|| arbol::ruta(metodo, camino))
        .or_else(|| portadas::ruta(metodo, camino))
        .or_else(|| centro::ruta(metodo, camino))
        .or_else(|| equipo::ruta(metodo, camino))
        .or_else(|| cambiado::ruta(metodo, camino))
        .or_else(|| escritorios::ruta(metodo, camino))
        .or_else(|| miniaturas::ruta(metodo, camino))
        .or_else(|| cuaderno::ruta(metodo, camino))
        .or_else(|| historia::ruta(metodo, camino))
        .or_else(|| papelera::ruta(metodo, camino))
        .or_else(|| desuso::ruta(metodo, camino))
        .or_else(|| espacio::ruta(metodo, camino))
        .or_else(|| cuidar_discos::ruta(metodo, camino))
        .or_else(|| recursos::ruta(metodo, camino))
        .or_else(|| cabe::ruta(metodo, camino))
        .or_else(|| graficas::ruta(metodo, camino))
        .or_else(|| limites::ruta(metodo, camino))
        .or_else(|| redes::ruta(metodo, camino))
        .or_else(|| ip_internet::ruta(metodo, camino))
        .or_else(|| red_viva::ruta(metodo, camino))
        .or_else(|| paso_a_paso::ruta(metodo, camino))
        .or_else(|| sucesos::ruta(metodo, camino))
        .or_else(|| redes_centro::ruta(metodo, camino))
        .or_else(|| manual::ruta(metodo, camino))
        .or_else(|| aula::ruta(metodo, camino))
        .or_else(|| directo::ruta(metodo, camino))
        .or_else(|| tareas::ruta(metodo, camino))
        .or_else(|| despliegues::ruta(metodo, camino))
        .or_else(|| trabajos::ruta(metodo, camino))
        .or_else(|| reparto_previo::ruta(metodo, camino))
        .or_else(|| despliegues_borrados::ruta(metodo, camino))
        .or_else(|| servidor::ruta(metodo, camino))
        .or_else(|| prevision::ruta(metodo, camino))
        .or_else(|| visores::ruta(metodo, camino))
        .or_else(|| windows::ruta(metodo, camino))
        .or_else(|| cuidado::ruta(metodo, camino))
        .or_else(|| asistente::ruta(metodo, camino))
        .or_else(|| examen::ruta(metodo, camino))
        .or_else(|| guia::ruta(metodo, camino))
        .or_else(|| practicas::ruta(metodo, camino))
        .or_else(|| informe::ruta(metodo, camino))
        .or_else(|| cierre::ruta(metodo, camino))
        .or_else(|| factura::ruta(metodo, camino))
        .or_else(|| viajeras::ruta(metodo, camino))
        .or_else(|| traer::ruta(metodo, camino))
        .or_else(|| mudanza_centro::ruta(metodo, camino))
        .or_else(|| nube::ruta(metodo, camino))
        .or_else(|| retos::ruta(metodo, camino))
        .or_else(|| hora_punta::ruta(metodo, camino))
        .or_else(|| taller::ruta(metodo, camino))
}
fn pendiente() -> Respuesta {
    error(
        StatusCode::NOT_IMPLEMENTED,
        "Esta función aún no está disponible en el modo solo.",
    )
}
fn averia() -> Respuesta {
    error(
        StatusCode::INTERNAL_SERVER_ERROR,
        "Algo ha fallado en el servidor. Inténtalo de nuevo.",
    )
}
/// Como `averia`, guardando el motivo para quien administra.
fn averia_por(motivo: impl std::fmt::Display) -> Respuesta {
    let motivo = motivo.to_string();
    // No es un fallo del portal: se dice qué pasa y la causa queda en el registro del servicio.
    if motor::sin_motor(&motivo) {
        eprintln!("El motor no contesta: {motivo}");
        return error(
            StatusCode::SERVICE_UNAVAILABLE,
            "El programa que mueve los escritorios no contesta. Espera un momento y vuelve a intentarlo. Si sigue así, avisa a quien administra el servidor.",
        );
    }
    let mut r = averia();
    r.extensions_mut().insert(averias::Detalle(motivo));
    r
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
/// Lo que no mira los datos que le lleguen: con una clave de API es normal pedirlo sin nada.
fn sin_datos(camino: &[&str]) -> bool {
    matches!(
        camino,
        [
            "escritorios",
            _,
            "encender" | "apagar" | "forzar" | "reiniciar" | "reset" | "restaurar" | "diagnostico"
        ] | ["visores", _, "programa" | "rdp"]
            | ["equipos", _, "seguir"]
            | ["personas", _, "clave" | "sesiones" | "ver-como"]
            | ["acceso", "sesion"]
            | ["acceso", "avisos", _, "visto"]
            | ["avisos", "solos", _, "visto"]
            | ["acceso", "cuenta", "correo", "luego"]
            | ["ayuda", _, "atendida"]
            | ["manual", "bienvenida"]
            | ["examenes", "escritorio", _, "enterado"]
            | ["practicas", _, "duplicar" | "revisada"]
            | ["repartos", _, "parar" | "actualizar" | "comprobar"]
            | ["taller", _, _, "empezar" | "comprobar"]
            | ["propuestas", _, "aceptar" | "descartar"]
            | ["volver"]
            | ["windows", "controladores"]
            | ["cuidado", "avisos", "probar"]
            | ["retos", "ejemplos"]
            | [
                "retos",
                "partidas",
                _,
                "parar" | "colocar" | "normas" | "pista"
            ]
    )
}
fn origen(r: &Peticion, seguro: bool) -> bool {
    let h = r.headers();
    if sesion::portador(h).is_some() {
        return true; // no la manda el navegador por su cuenta: no hay petición cruzada que temer
    }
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
    mismo_origen(r, seguro)
}
fn mismo_origen(r: &Peticion, seguro: bool) -> bool {
    let cab = |k: &str| r.headers().get(k)?.to_str().ok();
    let Some(host) = cab("host") else {
        return false;
    };
    let esquema = if seguro { "https" } else { "http" };
    cab("origin") == Some(format!("{esquema}://{host}").as_str())
}

/// `ir`: adónde llevar el navegador para salir también del proveedor de acceso.
fn cerrar(bd: &Connection, huella: &str, ir: Option<String>) -> Result<Respuesta, Error> {
    bd.execute("DELETE FROM sesiones WHERE huella=?", [huella])?;
    let mut dato = json!({"ok":true});
    if let Some(url) = ir {
        dato["ir"] = json!(url);
    }
    let mut res = sesion::json_respuesta(StatusCode::OK, dato);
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
    apuntar_con_llave(bd, ahora, huella, persona, mensaje, None)
}
/// De la clave de API se apunta su nombre y cómo acaba, nunca la clave. `llave`: la que lo pidió, si quien lo hace ahora es una persona.
fn apuntar_con_llave(
    bd: &Connection,
    ahora: f64,
    huella: &str,
    persona: i64,
    mensaje: &str,
    llave: Option<&str>,
) -> Result<(), Error> {
    let n=bd.execute("INSERT INTO registro(cuando,quien,que,persona,rol,categoria,llave)
        SELECT ?1,p.usuario,?2 || CASE WHEN s.huella IS NULL THEN '' ELSE ' (viendo como '||q.usuario||')' END,p.id,p.rol,p.categoria,
        coalesce(?5,(SELECT nombre||' (…'||final||')' FROM claves_api WHERE huella=substr(?3,5)))
        FROM personas q LEFT JOIN suplencias s ON s.huella=?3 JOIN personas p ON p.id=coalesce(s.admin,q.id)
        WHERE q.id=?4",params![ahora,mensaje,huella,persona,llave])?;
    if n != 1 {
        return Err("No se pudo anotar la operación.".into());
    }
    Ok(())
}

impl Quien {
    fn camino(&self) -> Vec<&str> {
        self.uri.path().split('/').skip(2).collect()
    }
}

impl Estado {
    /// Toda la petición va en una transacción. Lo demás solo cambia si se confirma.
    fn operar(
        &mut self,
        portal: &PortalSolo,
        q: &Quien,
        (rol, personal): (Rol, bool),
        datos: Option<Value>,
        temporales: &[personas::Temporal],
        f: impl FnOnce(&mut Contexto<'_>) -> Result<Cambio, Error>,
    ) -> Result<Respuesta, Error> {
        let (camino, huella) = (q.camino(), q.huella.as_str());
        let previa = camino == ["acceso", "condiciones"];
        let (mut motor, mut aula) = (self.motor.clone(), self.aula.clone());
        let equipos = &mut self.equipos;
        let mut rechazo = None;
        let resultado = self.bd.a_la_vez(|bd| {
            let ahora = segundos()?;
            let cuenta = if matches!(
                camino.as_slice(),
                ["acceso", "cuenta"] | ["acceso", "cuenta", "correo", "luego"]
            ) {
                match sesion::identificar_sin_cambio(bd, huella, ahora, personal)? {
                    Ok(c) => match c.solo_portal(personal) {
                        Some(r) => return Ok(r),
                        None => c,
                    },
                    Err(r) => return Ok(r),
                }
            } else {
                match portal.autorizar(bd, huella, ahora, rol, previa, personal)? {
                    Ok((c, _)) => c,
                    Err(r) => return Ok(r.unwrap_or_else(pendiente)),
                }
            };
            let bien = datos.is_some();
            let datos = datos.unwrap_or_else(|| json!({}));
            let ficha_https = portal.ficha_https();
            if let Some(r) = motor.real_mut() {
                r.quien = cuenta.persona.id;
            }
            let mut c = Contexto {
                bd,
                persona: &cuenta.persona,
                datos: &datos,
                uri: &q.uri,
                camino: &camino,
                ahora,
                huella,
                ip: q.ip,
                seguro: q.seguro,
                ficha_https: ficha_https.as_ref(),
                fallo_correo: portal.fallo_correo(),
                motor: &mut motor,
                equipos,
                aula: &mut aula,
                temporales,
                moviendo: &self.moviendo,
            };
            let ajeno = if q.propio {
                referencia_api::ajeno(&c, camino.get(1).copied().unwrap_or_default())?
            } else {
                None
            };
            let consulta = q.uri.query().unwrap_or_default();
            let apuntado = historia::marca(c.bd)?;
            // Lo de un escritorio de otro servidor se niega antes de hacer nada.
            let ajeno = match ajeno {
                Some(x) => Some(x),
                None => nodos::negar(&c)?,
            };
            let en_nodos = c.motor.red().is_some_and(|r| r.hay());
            let antes = if en_nodos {
                nodos::incompatibles(c.bd)?
            } else {
                0
            };
            let cambio = match ajeno {
                Some(x) => x,
                None if bien => match efecto::cambiado(&c, consulta)? {
                    Some(x) => x,
                    None => f(&mut c)?,
                },
                None => return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida.")),
            };
            let cambio = if en_nodos && nodos::incompatibles(c.bd)? > antes {
                personas::conflicto(nodos::NO_EN_NODO)
            } else {
                cambio
            };
            if !cambio.respuesta.status().is_success() {
                rechazo = Some(cambio.respuesta);
                return Err("Operación denegada.".into());
            }
            if let Some(m) = cambio.registro {
                historia::firmar(c.bd, apuntado, c.persona.id)?;
                anotar(&c, &m)?
            }
            avisos_solos::firmar_operacion(&c)?;
            if let Some(r) = motor.real() {
                r.apuntar(bd)?;
            }
            Ok(cambio.respuesta)
        });
        // Lo que hay que hacer antes con la base suelta. Ver `obras.rs`.
        if let (Some(r), Some(copia)) = (self.motor.real_mut(), motor.real_mut()) {
            r.falta = copia.falta.take();
        }
        if let Some(r) = rechazo {
            return Ok(r);
        }
        // Lo que un reto abierto no deja cambiar lo corta la base: se contesta con su aviso.
        if let Err(e) = &resultado
            && let Some(m) = retos::negado(e)
        {
            return Ok(error(StatusCode::CONFLICT, &m));
        }
        let r = resultado?;
        self.motor = motor;
        self.aula = aula;
        Ok(r)
    }
}

impl PortalSolo {
    pub(super) fn tls(&self) -> Option<Arc<crate::tls_externo::TlsExterno>> {
        self.tls.clone()
    }

    /// `tls` puede cambiar la autoridad de HTTPS: se llama con los datos ya reservados.
    pub(super) fn abrir(
        base: &Path,
        tls: impl FnOnce() -> Result<Option<Arc<crate::tls_externo::TlsExterno>>, Error>,
    ) -> Result<Self, Error> {
        // Se mantiene hasta cerrar la conexión.
        let llave = puesta::reservar(base)?;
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
                "reto_ajustes",
                "retos",
                "reto_aperturas",
                "reto_maquinas",
                "reto_redes",
                "reto_jugadores",
                "reto_ajenos",
                "redes",
                "redes_centro",
                "puentes_permitidos",
                "plantilla_redes",
                "reservas",
                "horarios",
                "examenes",
                "examen_extra",
                "examen_puestos",
                "examen_intentos",
                "examen_videos",
                "examen_marcas",
                "recados",
                "recursos",
                "reglas",
                "escritorios",
                "paradas",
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
                "tarea_archivos",
                "tarea_para",
                "entregas",
                "tarjetas",
                "enchufes",
                "red_cortes",
                "sucesos",
                "usa",
                "enlaces",
                "escritorio_medios",
                "web_puertos",
                "web_compartida",
                "puntos",
                "papelera",
                "sobrantes",
                "tpm_sobrantes",
                "suspendidos",
                "suspender_inactivos",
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
                "lti_actividades",
                "lti_usados",
                "lti_notas",
                "claves_ssh",
                "bienvenidas",
                "lti_plataformas",
                "apagados",
                "apagado_reglas",
                "apagado_cambio",
                "apagado_prorrogadas",
                "desuso",
                "desuso_usos",
                "desuso_avisos",
                "desuso_protegidos",
                "claves_antes",
                "claves_api",
                "fichas",
                "mudanzas",
                "practica_alumnos",
                "practica_propuestas",
                "practica_avances",
                "guardia_guiones",
                "guardia_turnos",
                "guardia_puestos",
                "maletas",
                "maleta_alumnos",
                "timos_sesiones",
                "timos_alumnos",
                "timos_respuestas",
                "maquinas_entregadas",
                "lti_entregas",
                "muestras",
                "problemas",
                "comprobaciones",
                "trabajos",
                "averias",
                "despliegues_borrados",
                "mudanza_origen",
                "mudanza_obra",
                "mudanza_linea",
                "cuidado_discos",
                "prevision_disco",
                "cuaderno",
                "avisos_solos",
                "nube_archivos",
                "nube_maquinas",
                "nube_ritmo",
                "laboratorio",
                "practica_huecos",
                "practica_reparto_huecos",
                "practica_valores",
                "foto_plantilla",
                "pruebas_carga",
                "guias",
                "guia_pasos",
                "guia_publicada",
                "historia",
                "puntos_disco2",
                "despliegue_permisos",
                "arranques",
                "tandas",
                "tanda_puestos",
                "almacen_paquetes",
                "copiloto_despliegues",
                "correos_reservas",
                "graficas_puestas",
                "nodos",
                "nodo_escritorios",
                "nodo_plantillas",
                "nodo_borrar",
                "nodo_trabajos",
                "cuidado_plantillas",
            ],
            true,
        )?;
        let tls = tls()?;
        servidor::medir(true)?; // el uso del procesador sale de comparar con la lectura anterior
        let _ = servidor::versiones(); // se empiezan a preguntar ya, sin esperar la respuesta
        let datos = base.parent().ok_or("Falta la carpeta de datos.")?;
        let yo = Arc::default();
        let almacenes = almacenes::Almacenes::abrir(
            &std::env::var("VDI_ALMACENES").unwrap_or_default(),
            datos,
            std::path::Path::new(crate::motor::CARPETA),
        );
        let mut motor = match std::env::var("PUPITRE_LIBVIRT") {
            Ok(uri) if !uri.is_empty() => {
                faenas::abrir(&uri, &yo, &bd.0, almacenes.clone()).map_err(puesta::sin_libvirt)?
            }
            _ => Central::Simulado(
                Simulado::desde_base(&bd.0)?
                    // Los almacenes antes: las cabeceras de los discos movidos se leen en su carpeta.
                    .con_almacenes(almacenes.clone())
                    .con_discos(datos),
            ),
        };
        let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
        bd.a_la_vez(|bd| puesta::sembrar(bd, &motor, ahora))?;
        bd.a_la_vez(|bd| averias::limpiar(bd, ahora))?;
        bd.a_la_vez(|bd| graficas::preparar(bd, &motor, ahora))?;
        bd.a_la_vez(|bd| acceso::retomar(bd, ahora))?;
        bd.a_la_vez(|bd| sucesos::retomar(bd, ahora))?;
        bd.a_la_vez(|bd| tareas::retomar(bd))?;
        bd.a_la_vez(|bd| practicas::retomar(bd))?;
        bd.a_la_vez(|bd| guia::barrer(bd, ahora))?;
        guia::olvidar_provisionales(datos);
        bd.a_la_vez(|bd| crear::entregas::vigilar::retomar(bd))?;
        bd.a_la_vez(|bd| equipo::subida::retomar(bd, &motor))?;
        bd.a_la_vez(|bd| viajeras::retomar(bd, ahora))?;
        // Antes que los discos: lo que se estaba creando con un disco traído no tiene disco.
        bd.a_la_vez(|bd| traer::retomar(bd, &mut motor, ahora))?;
        bd.a_la_vez(|bd| manual::preparar(bd, ahora))?;
        bd.a_la_vez(|bd| papelera::retomar(bd, &mut motor, ahora))?;
        crear::retomar(&mut bd, &mut motor)?;
        bd.a_la_vez(|bd| plantillas::retomar(bd, &motor, ahora))?;
        // Antes de retomar nada: hay que saber qué es de cada servidor.
        let red = nodos::Red::abrir(&bd.0, datos.join("nodos"))?;
        let mut motor = central::Central::Varios(Box::new(nodos::Varios { aqui: motor, red }));
        discos::retomar(&mut bd, &mut motor, ahora)?;
        if discos::revisar(&mut bd, &mut motor, ahora).is_err() {
            eprintln!("No se han podido revisar los puntos de recuperación.");
        }
        bd.a_la_vez(|bd| temporales::revisar(bd, &motor, ahora, temporales::Paso::Arranque))?;
        bd.a_la_vez(|bd| bajas::soltar_rendidos(bd))?;
        bajas::retomar(&mut bd, &mut motor, ahora)?;
        let equipos = Equipos::abrir(&bd.0, ahora, base.with_file_name("portadas"))?;
        despliegues::seguir(&mut bd, &mut motor, ahora)?;
        portadas::retomar(&bd.0)?;
        let instalacion = entrada::Instalacion::preparar(&bd.0, base)?;
        if instalacion.is_none() {
            puesta::olvidar_codigo(base)?;
        }
        let copias = copias::Copias::abrir(
            datos,
            &mut bd,
            &std::env::var("PUPITRE_LIBVIRT").unwrap_or_default(),
            almacenes
                .nombres()
                .iter()
                .filter_map(|n| almacenes.carpeta(n)),
        )?;
        windows::preparar(&mut bd, &mut motor, datos, ahora)?;
        cuidado::preparar(&mut bd, &mut motor, datos)?;
        cuidar_discos::preparar(&mut bd, datos)?;
        let mut aula = directo::Aula::default();
        let mut conmutador = enchufes::Conmutador::nuevo(&bd.0, aula.red_viva.clone())?;
        conmutador.capturas.abrir(datos)?;
        aula.examenes = examen::preparar(&mut bd, datos, ahora)?;
        let mut cuidado = cuidado::Cuidado::default();
        cuidado.fondo.iniciar_servidores(&bd.0)?;
        let puente = puente::Puente::nuevo(&motor, datos);
        Ok(Self {
            almacenes,
            traslado: Default::default(),
            yo,
            datos: datos.to_path_buf(),
            cola_recuperacion: Arc::new(tokio::sync::Semaphore::new(32)),
            turno_recuperacion: Arc::new(tokio::sync::Semaphore::new(2)),
            prueba_smtp: Mutex::new(()),
            preparando_saml: Mutex::new(()),
            oidc_probados: Default::default(),
            pruebas_ldap: tokio::sync::Semaphore::new(4),
            oidc_vivos: Default::default(),
            turno_ldap: tokio::sync::Semaphore::new(4),
            externos: Arc::new(tokio::sync::Semaphore::new(16)),
            ultimo_fallo_correo: Default::default(),
            cifrado: Arc::new(tokio::sync::Semaphore::new(2)),
            cola: Arc::new(tokio::sync::Semaphore::new(80)),
            intentos: Default::default(),
            revisar: Default::default(),
            pincel: Arc::new(tokio::sync::Semaphore::new(1)),
            emisiones: Default::default(),
            camara: Default::default(),
            pasos: Default::default(),
            copias,
            repartir: Default::default(),
            entradas: entradas::Entradas::nuevas(&puente),
            listos: Default::default(),
            moodle: Default::default(),
            practicas: Default::default(),
            pruebas: Default::default(),
            taller: Default::default(),
            puente,
            entregar: Default::default(),
            discos: Default::default(),
            esperan_discos: Default::default(),
            rendidos: Mutex::new(Instant::now()),
            #[cfg(test)]
            descanso: Default::default(),
            estado: Mutex::new(Estado {
                asistente: asistente::Asistente::nuevo(
                    aula.permitidos.clone(),
                    aula.presentes.clone(),
                ),
                bd,
                motor,
                equipos,
                aula,
                finales: Default::default(),
                insistir: Default::default(),
                instalacion,
                conmutador,
                turnos: Default::default(),
                freno: Default::default(),
                preguntando: Default::default(),
                windows: Default::default(),
                cuidado,
                en_obra: Default::default(),
                moviendo: vec![],
                entregando: Default::default(),
            }),
            _llave: llave,
            tls,
        })
    }

    fn ficha_https(&self) -> Option<Value> {
        self.tls.as_ref().map(|tls| tls.ficha())
    }

    fn estado(&self) -> Result<enchufes::Turno<'_>, Error> {
        self.estado
            .lock()
            .map(enchufes::Turno)
            .map_err(|_| "El portal necesita reiniciarse.".into())
    }

    /// Copiar o leer discos enteros, de uno en uno.
    fn turno_discos(&self) -> std::sync::MutexGuard<'_, ()> {
        use std::sync::atomic::Ordering::SeqCst;
        self.esperan_discos.fetch_add(1, SeqCst);
        let turno = self
            .discos
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner);
        self.esperan_discos.fetch_sub(1, SeqCst);
        turno
    }
    /// El mismo turno, solo si no lo tiene nadie.
    fn turno_discos_libre(&self) -> Option<std::sync::MutexGuard<'_, ()>> {
        match self.discos.try_lock() {
            Ok(t) => Some(t),
            Err(std::sync::TryLockError::Poisoned(t)) => Some(t.into_inner()),
            Err(std::sync::TryLockError::WouldBlock) => None,
        }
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

    /// Lo primero con una clave de API: apunta que se usa y mira si le llega el permiso, antes que nada más.
    /// Si no vale, sigue como quien no tiene cuenta.
    fn con_clave(
        &self,
        metodo: &Method,
        uri: &hyper::Uri,
        huella: &str,
    ) -> Result<Result<bool, Respuesta>, Error> {
        let camino = uri.path().split('/').skip(2).collect::<Vec<_>>();
        let cuenta = self.estado()?.bd.a_la_vez(|bd| {
            let ahora = segundos()?;
            sesion::usada(bd, huella, ahora)?;
            Ok(match sesion::cuenta(bd, huella, ahora)? {
                Some(c) if sesion::bloqueo(bd, &c)?.is_none() => Some(c),
                _ => None,
            })
        })?;
        let Some(c) = cuenta else {
            return Ok(Ok(false));
        };
        let propio = referencia_api::limitar(metodo, &camino, c.llave.ok_or("Falta el permiso.")?)?;
        if let Ok(true) = propio {
            let ajeno = directo::mirando(self, huella, &c.persona, |c| {
                Ok(referencia_api::ajeno(c, camino[1])?)
            });
            // Se vuelve a mirar al hacerlo, por si cambia de manos entre medias.
            if let Some(x) = ajeno.map_err(|_| "No se ha podido mirar de quién es.")? {
                return Ok(Err(x.respuesta));
            }
        }
        Ok(propio)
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
        let video = examen::pide(&r);
        let (metodo, camino) = (r.method().to_string(), r.uri().path().to_owned());
        let huella = sesion::huella(r.headers());
        let mut res = self.contestar(r, ip, seguro, raiz).await;
        if res.status() == StatusCode::INTERNAL_SERVER_ERROR {
            res = averias::numerar(self, res, huella, metodo, camino).await;
        }
        match video {
            Some(pide) => examen::servir(res, pide).await,
            None => res,
        }
    }

    async fn contestar(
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
                "/moodle/entrar" if matches!(metodo, Method::GET | Method::HEAD) => {
                    moodle::llega(&uri).unwrap_or_else(|_| averia())
                }
                _ => error(StatusCode::NOT_FOUND, "No se encuentra la página."),
            };
        };
        let camino = api.split('/').collect::<Vec<_>>();
        let con_clave = sesion::portador(r.headers()).is_some();
        let mut propio = false;
        if con_clave && let Some(h) = sesion::huella(r.headers()) {
            let (portal, metodo, uri) = (self.clone(), metodo.clone(), uri.clone());
            let hecho =
                tokio::task::spawn_blocking(move || portal.con_clave(&metodo, &uri, &h)).await;
            match hecho {
                Ok(Ok(Ok(si))) => propio = si,
                Ok(Ok(Err(r))) => return r,
                Ok(Err(e)) => return averia_por(e),
                Err(e) => return averia_por(e),
            }
        }
        // Antes de parar, para que la tarjeta enseñe cómo se dejó.
        if let (&Method::POST, ["escritorios", id, "apagar"], Some(h)) =
            (&metodo, camino.as_slice(), sesion::huella(r.headers()))
        {
            miniaturas::antes_de_apagar(self, id, h).await;
        }
        if let Some(que) = directo::directo(&metodo, &camino) {
            return self.abrir_directo(r, que, camino[1], seguro).await;
        }
        if entradas::es_canal(&metodo, &camino) && r.headers().contains_key(header::UPGRADE) {
            return entradas::canal(self, r, camino[1], seguro).await;
        }
        let host = r.headers().get(header::HOST).and_then(|v| v.to_str().ok());
        let host = host.unwrap_or_default().to_owned();
        let lectura = matches!(metodo, Method::GET | Method::HEAD);
        if let Some(paso) = acceso_externo::paso(&metodo, &camino) {
            return self.externo(r, paso, ip, seguro).await;
        }
        if let Some(paso) = moodle::paso(&metodo, &camino) {
            return self.moodle(r, paso, ip, seguro).await;
        }
        let es_asistente = asistente::es_ruta_asistente(&metodo, &camino);
        let estado_web = lectura && api == "estado";
        let consulta = if lectura {
            sesion::consultas::ruta(&uri)
        } else {
            None
        };
        let mut cambio = ruta(&metodo, &camino);
        let visor = match (&metodo, camino.as_slice()) {
            (&Method::POST, ["visores", id, "programa"]) if !id.is_empty() => Some("programa"),
            (&Method::POST, ["visores", id, "rdp"]) if !id.is_empty() => Some("rdp"),
            _ => None,
        };
        let diagnostico = metodo == Method::POST
            && matches!(camino.as_slice(), ["escritorios", id, "diagnostico"] if !id.is_empty());
        let taller = taller::peticion(&metodo, &camino);
        let host_visor = r.headers().get(header::HOST).and_then(|h| h.to_str().ok());
        let host_visor = visor.and(host_visor).map(str::to_owned);
        if con_clave && let Some(r) = cambio.as_mut().filter(|r| r.personal) {
            // Algunas solo están vedadas a quien ve el portal como otra persona. Con una clave no pasa.
            match referencia_api::con_clave(&metodo, &camino) {
                Ok(si) => r.personal = !si,
                Err(e) => return averia_por(e),
            }
        }
        let copias = copias::ruta(&metodo, &camino);
        let capturar = captura::ruta(&metodo, &camino);
        let almacen = almacenes_portal::ruta(&metodo, &camino);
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
            (
                &Method::GET | &Method::HEAD,
                "yo" | "acceso/entrada" | "manual/entrada" | "centro" | "centro/logo"
            ) | (
                &Method::POST,
                "entrar"
                    | "configurar"
                    | "salir"
                    | "acceso/registro"
                    | "acceso/registro/mirar"
                    | "acceso/correo/confirmar"
                    | "acceso/recuperar"
                    | "acceso/recuperar/poner"
                    | "enlace/ver"
                    | "enlace/encender"
                    | "enlace/reiniciar"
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
        let vincular = match (&metodo, camino.as_slice()) {
            (&Method::POST, ["acceso", "vincular", id]) if !id.is_empty() => Some(
                percent_encoding::percent_decode_str(id)
                    .decode_utf8_lossy()
                    .into_owned(),
            ),
            _ => None,
        };
        let confirmar = mudanza
            || vincular.is_some()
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
            && !diagnostico
            && copias.is_none()
            && capturar.is_none()
            && almacen.is_none()
            || r.headers().contains_key(header::UPGRADE)
        {
            return pendiente();
        }
        if !origen(&r, seguro) {
            return error(StatusCode::FORBIDDEN, "Origen no permitido.");
        }
        // Va aparte: hay que mirar qué trozo se pide y no cabe en una respuesta normal.
        if lectura && let ["viajeras", _, "archivo"] = camino.as_slice() {
            let Some(huella) = sesion::huella(r.headers()) else {
                return error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta.");
            };
            let quien = Quien {
                uri,
                huella,
                ip,
                seguro,
                propio,
            };
            return viajeras::descargar(self.clone(), quien, metodo, r.headers().clone()).await;
        }
        if lectura && api == "manual/entrada" {
            return manual::entrada(&uri);
        }
        if lectura && matches!(api, "centro" | "centro/logo") {
            return self
                .estado()
                .and_then(|e| centro::publico(&e.bd.0, api))
                .unwrap_or_else(|_| averia());
        }
        if metodo == Method::POST
            && !con_clave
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
        let huella = match sesion::huella(r.headers()) {
            Some(h) => h,
            None if publica => String::new(),
            None => return error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta."),
        };
        if let Some(fases) = cambio.as_ref().and_then(|r| r.subida)
            && let Some(ruta) = cambio.take()
        {
            return self.recibir(r, ip, seguro, huella, ruta, fases).await;
        }
        if metodo == Method::PUT {
            let quien = Quien {
                uri,
                huella,
                ip,
                seguro,
                propio,
            };
            let hecho = if quien.uri.path().ends_with("/portada") {
                equipo::portada::recibir(self.clone(), r, quien).await
            } else if quien.uri.path() == "/api/windows/controladores" {
                self.clone().recibir_windows(r, quien).await
            } else if quien.uri.path().starts_with("/api/viajeras/") {
                viajeras::recibir(self.clone(), r, quien).await
            } else if quien.uri.path().starts_with("/api/traidos/") {
                traer::recibir(self.clone(), r, quien).await
            } else {
                equipo::subida::recibir(self.clone(), r, quien).await
            };
            return hecho.unwrap_or_else(averia_por);
        }
        let datos = if metodo == Method::POST && api != "salir" {
            let cuerpo = http_body_util::Limited::new(r.into_body(), 256 * 1024);
            match tokio::time::timeout(Duration::from_secs(30), cuerpo.collect()).await {
                Ok(Ok(b)) => {
                    let b = b.to_bytes();
                    // Aquí el cuerpo es opcional, pero si viene tiene que ser válido.
                    if b.is_empty() && api == "cuidado/comprobar" {
                        Some(json!({}))
                    } else {
                        serde_json::from_slice::<Value>(&b)
                            .ok()
                            .filter(Value::is_object)
                    }
                }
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
        // Con una clave, las de confirmar dicen que no antes de mirar los datos.
        let sobran = con_clave && confirmar || sin_datos(&camino);
        let datos = datos.or_else(|| sobran.then(|| json!({})));
        let lote =
            api == "personas/bloque" && datos.as_ref().is_some_and(|d| d["accion"] == "claves");
        let altas = api == "personas/csv" && datos.as_ref().is_some_and(|d| d["crear"] == true);
        if metodo == Method::POST && api == "ajustes/entradas" {
            let quien = Quien {
                uri,
                huella,
                ip,
                seguro,
                propio,
            };
            return entradas::ajustes(self, quien, datos).await;
        }
        if let (&Method::POST, ["plantillas", _, "sacar"] | ["viajeras", _, "guardar"]) =
            (&metodo, camino.as_slice())
        {
            let sacar = camino[0] == "plantillas";
            let quien = Quien {
                uri,
                huella,
                ip,
                seguro,
                propio,
            };
            return if sacar {
                viajeras::pedir(self.clone(), quien, datos).await
            } else {
                viajeras::guardar(self.clone(), quien, datos).await
            };
        }
        if let (&Method::POST, ["traidos", _, "crear"]) = (&metodo, camino.as_slice()) {
            let quien = Quien {
                uri,
                huella,
                ip,
                seguro,
                propio,
            };
            return traer::crear(self.clone(), quien, datos).await;
        }
        if metodo == Method::POST && matches!(api, "mudanza-centro/traer" | "mudanza-centro/seguir")
        {
            let quien = Quien {
                uri,
                huella,
                ip,
                seguro,
                propio,
            };
            return mudanza_centro::arrancar(self.clone(), quien, datos).await;
        }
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
            Some(Turno {
                _plaza: plaza,
                _intento: intento,
                cifrado: Some(permiso),
            })
        } else {
            None
        };
        let portal = self.clone();
        let resultado = tokio::task::spawn_blocking(move || -> Result<Respuesta, Error> {
            let mut turno = turno;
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
            if let Some(orden @ ("enlace/ver" | "enlace/encender" | "enlace/reiniciar")) =
                uri.path().strip_prefix("/api/")
            {
                return portal.enlace_directo(orden, datos);
            }
            if let (Some(id), Some(turno)) = (vincular, &mut turno) {
                return portal.vincular(&id, datos, &huella, turno);
            }
            if let Some(h) = cabeceras {
                return portal.identificacion(uri.path(), &h, &huella, datos, ip, (raiz, turno));
            }
            if let Some(visor) = visor {
                let quien = Quien {
                    uri,
                    huella,
                    ip,
                    seguro,
                    propio,
                };
                return portal.archivo_visor(&quien, !con_clave, visor, host_visor.as_deref());
            }
            if diagnostico {
                let quien = Quien {
                    uri,
                    huella,
                    ip,
                    seguro,
                    propio,
                };
                return portal.diagnostico(&quien);
            }
            if let Some(orden) = taller {
                let quien = Quien {
                    uri,
                    huella,
                    ip,
                    seguro,
                    propio,
                };
                return portal.atender_taller(&quien, false, orden); // habla con el escritorio sin retener la base
            }
            if let Some(o) = copias {
                return portal.atender_copias(o, &huella, datos); // usa carpetas que pueden tardar: no retiene la base
            }
            if let Some(o) = capturar {
                return portal.atender_captura(o, &huella, &uri);
            }
            if let Some(o) = almacen {
                return portal.atender_almacenes(o, &huella, datos); // mira discos: no retiene la base
            }
            if metodo == Method::POST && uri.path() == "/api/windows/controladores" {
                return portal.descargar_windows(&huella, datos);
            }
            if lectura && uri.path() == "/api/cuidado" {
                return portal.ver_cuidado(&huella);
            }
            if metodo == Method::POST && uri.path() == "/api/cuidado/avisos/probar" {
                return portal.probar_avisos_cuidado(&huella);
            }
            if metodo == Method::POST && uri.path() == "/api/cuidado/comprobar" {
                return portal.comprobar_servidor(&huella, datos);
            }
            if es_asistente {
                return portal.atender_asistente(&metodo, &uri, huella, datos, ip, seguro);
            }
            if metodo == Method::POST
                && uri.path().starts_with("/api/entregas/maquinas/")
                && uri.path().ends_with("/comprobar")
            {
                let quien = Quien {
                    uri,
                    huella,
                    ip,
                    seguro,
                    propio,
                };
                return portal.comprobar_entrega(&quien, datos);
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
                        datos.as_ref().unwrap_or(&Value::Null),
                    )?
                } else if altas {
                    importar::cantidad(bd, &cuenta.persona, datos.as_ref().unwrap_or(&Value::Null))?
                } else if lote {
                    bloque::cantidad(bd, &cuenta.persona, datos.as_ref().unwrap_or(&Value::Null))?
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
            let copiando = estado_web && portal.copias.trabajando();
            if lectura && uri.path() == "/api/redes" {
                portal.estado()?.conmutador.contar();
                std::thread::sleep(Duration::from_millis(50)); // lo que tarda en contestar
            }
            let datos = if uri.path().starts_with("/api/cierre") {
                portal.con_copia(datos)
            } else {
                datos
            };
            let mut estado = portal.estado()?;
            if estado_web {
                let (bd, partes) = estado.partes(copiando)?;
                let ahora = entrada::ahora()?;
                let mut datos =
                    match portal.autorizar(&bd, &huella, ahora, Rol::Alumno, false, false)? {
                        Ok((c, _)) => {
                            let mut datos = estado_portal::ver(
                                &bd,
                                &c.persona,
                                c.suplente,
                                c.llave.is_some(),
                                partes,
                            )?;
                            // Con la página escondida no hay nadie mirando: no se pregunta a ninguna máquina.
                            let mirando = uri.query() != Some("oculto");
                            listo::mirar(&portal, &bd, c.persona.id, mirando, &mut datos)?;
                            datos
                        }
                        Err(r) => return Ok(r.unwrap_or_else(pendiente)),
                    };
                drop(bd);
                estado
                    .conmutador
                    .avisar_capturas(&estado.bd.0, &mut datos)?;
                drop(estado); // pasarlo a texto no necesita la base
                return Ok(sesion::json_respuesta(StatusCode::OK, datos));
            }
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
            let quien = Quien {
                uri,
                huella,
                ip,
                seguro,
                propio,
            };
            let camino = quien.camino();
            if estado.motor.tarda()
                && matches!(camino.as_slice(), ["discos", _, "ampliar" | "liberar"])
            {
                drop(estado);
                return portal.operar_con_obra(&quien, &ruta, datos.as_ref());
            }
            let r = estado.operar(
                &portal,
                &quien,
                (ruta.rol, ruta.personal),
                datos,
                &temporales,
                ruta.ejecutar,
            )?;
            if r.status().is_success() && !lectura && practicas::es_ruta(&camino) {
                // Ya está guardado. Si esto falla, se repite en la siguiente vuelta.
                let _ = practicas::despachar(&mut estado);
                portal.practicas.aviso.notify_one();
            }
            if r.status().is_success()
                && metodo == Method::POST
                && matches!(camino.as_slice(), ["entregas", _, "entregar"])
            {
                // El encargo ya está guardado. Si esto falla, se repite en la siguiente vuelta.
                let _ = crear::entregas::vigilar::preparar(&mut estado);
                portal.entregar.notify_one();
            }
            if r.status().is_success()
                && matches!(camino.as_slice(), ["medios"] | ["medios", _, "reintentar"])
            {
                portal.lanzar_bajadas(&mut estado)?;
            }
            if r.status().is_success()
                && let ["tareas", id, accion] = camino.as_slice()
            {
                // Quien entrega solo pide lo suyo.
                if *accion != "entregar" {
                    estado.turnos.olvidar(id);
                }
                portal.repartir.notify_one();
            }
            // Una petición denegada también llega aquí. Si ha salido bien, la tarea existía y su identificador es de fiar.
            if r.status().is_success()
                && let ["tareas", id] = camino.as_slice()
            {
                let carpeta = tareas::archivos::carpeta(&estado.bd.0);
                drop(estado);
                if let Ok(c) = carpeta {
                    // Si algo se resiste, se vuelve a intentar en el repaso.
                    let _ = std::fs::remove_dir_all(c.join(id));
                }
                return Ok(r);
            }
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
                && metodo == Method::DELETE
                && matches!(camino.as_slice(), ["plantillas", _, "portada"])
            {
                let _ = portadas::repasar(&estado.bd.0);
            } else if r.status().is_success()
                && matches!(
                    camino.as_slice(),
                    ["personas", _, "borrar"]
                        | ["personas", "bloque"]
                        | ["escritorios", _]
                        | ["escritorios", _, "apagar" | "forzar"]
                        | ["grupo"]
                        | ["grupos", "borrar" | "vaciar"]
                        | ["despliegues", ..]
                        | ["nube", "aplicar"]
                )
            {
                if let ["escritorios", id, "apagar" | "forzar"] = camino.as_slice() {
                    estado.cuidado.fondo.apagado_manual(id);
                }
                for id in r
                    .extensions()
                    .get::<orden_grupo::Parados>()
                    .into_iter()
                    .flat_map(|p| &p.0)
                {
                    estado.cuidado.fondo.apagado_manual(id);
                }
                let Estado { bd, motor, .. } = &mut *estado;
                let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
                bajas::retomar(bd, motor, ahora)?;
                // La orden ya está guardada. Si algo falla, se repite en la siguiente vuelta.
                if metodo == Method::DELETE && camino[0] == "despliegues" {
                    let _ = despliegues::seguir(bd, motor, ahora);
                }
            }
            if !lectura
                && r.status().is_success()
                && camino[0] == "examenes"
                && let Err(e) = examen::tras_cambio(&portal, &mut estado)
            {
                eprintln!("No se ha podido aplicar todo lo de un examen: {e}");
            }
            // Ya está guardado. Si esto falla, se repite en la siguiente vuelta.
            let Estado { bd, aula, .. } = &mut *estado;
            let _ = aula.retirar_paradas(&bd.0);
            Ok(r)
        })
        .await;
        match resultado {
            Ok(Ok(r)) => {
                let r = miniaturas::pedir(self, r).await;
                let r = ip_internet::pedir(self, r).await;
                let r = cuaderno::pedir(self, r).await;
                let r = cambiado::pedir(self, r);
                let r = hora_punta::pedir(self, r).await;
                entradas::pedir(self, r, &host, seguro).await
            }
            Ok(Err(e)) => averia_por(e),
            Err(e) => averia_por(e),
        }
    }

    /// Pasos de la entrada con un proveedor de fuera. Contestan al navegador con otra dirección, no con datos.
    async fn externo(
        self: &Arc<Self>,
        r: Peticion,
        paso: acceso_externo::Paso,
        ip: std::net::IpAddr,
        seguro: bool,
    ) -> Respuesta {
        if r.headers().contains_key(header::UPGRADE) {
            return pendiente();
        }
        // La respuesta SAML es lo único que llega de otra web: la protegen la firma y la petición de un solo uso.
        let formulario = matches!(paso, acceso_externo::Paso::Respuesta(_));
        if !formulario && !origen(&r, seguro) {
            return error(StatusCode::FORBIDDEN, "Origen no permitido.");
        }
        let cabeceras = r.headers().clone();
        let mut llega = acceso_externo::Llega {
            consulta: r.uri().query().unwrap_or_default().to_owned(),
            formulario: Vec::new(),
            sesion: sesion::ficha(&cabeceras)
                .map(sesion::sha256)
                .unwrap_or_default(),
            ip: ip.to_string(),
            cabeceras,
        };
        let con_campos = llega
            .cabeceras
            .get(header::CONTENT_TYPE)
            .and_then(|v| v.to_str().ok())
            .and_then(|v| v.split(';').next())
            .is_some_and(|s| {
                s.trim()
                    .eq_ignore_ascii_case("application/x-www-form-urlencoded")
            });
        if formulario && con_campos {
            let cuerpo = http_body_util::Limited::new(r.into_body(), 256 * 1024);
            match tokio::time::timeout(Duration::from_secs(30), cuerpo.collect()).await {
                Ok(Ok(b)) => llega.formulario = b.to_bytes().to_vec(),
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
        // Con tope: un proveedor lento no debe ocupar todos los hilos.
        let Ok(turno) = self.externos.clone().acquire_owned().await else {
            return averia();
        };
        let portal = self.clone();
        let resultado = tokio::task::spawn_blocking(move || {
            let _turno = turno;
            portal.atender_externo(&paso, &llega)
        })
        .await;
        match resultado {
            Ok(Ok(r)) => r,
            Ok(Err(e)) => averia_por(e),
            Err(e) => averia_por(e),
        }
    }

    /// Una petición cuyos datos no son JSON.
    fn operar(
        &self,
        q: &Quien,
        rol: Rol,
        f: impl FnOnce(&mut Contexto<'_>) -> Result<Cambio, Error>,
    ) -> Result<Respuesta, Error> {
        self.estado()?
            .operar(self, q, (rol, false), Some(json!({})), &[], f)
    }
}
