//! Asistente de IA por clave de API: ficha, servidor MCP, capturas, órdenes en invitados y peticiones aprobadas en el portal.
use super::*;
use chrono::{DateTime, Local};
use recursos::{Fallo, Res, mal};
use rusqlite::{OptionalExtension, params_from_iter};
use sesion::{Llave, Permiso, consultas::filas};
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    sync::atomic::AtomicBool,
    time::Instant,
};

const PROGRAMA: &[u8] = include_bytes!("../../../../../asistente/pupitre_mcp.py");
const ESPERA: f64 = 15. * 60.;
const RECUERDO: f64 = 3600.;
const TOPE: usize = 5;
const MAX_ORDEN: usize = 4000;
const MAX_SALIDA: usize = 8000;
const MAX_SEGUNDOS: i64 = 120;
const RASTRO: f64 = 20.;
const RAMS: [i64; 7] = [1024, 1536, 2048, 3072, 4096, 6144, 8192];

const GUION: &str = r#"export LC_ALL=C.UTF-8 TERM=dumb PAGER=cat SYSTEMD_PAGER=cat DEBIAN_FRONTEND=noninteractive PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
if [ "$3" = root ]; then cd /root; export HOME=/root; set -- "$1" "$2"          # el límite va dentro de runuser: por fuera, avisa en la salida de que lo cierran
else u=$(getent passwd 1000) || exit 125; n=${u%%:*}; export HOME=$(echo "$u" | cut -d: -f6); cd "$HOME"; export USER="$n" LOGNAME="$n" XDG_RUNTIME_DIR=/run/user/1000; set -- "$1" "$2" runuser -u "$n" --; fi
s=$1 o=$2; shift 2
exec 4>&1
r=$({ { "$@" timeout -k 2 "$s" sh -c "$o" </dev/null 2>&1 3>&- 4>&-; echo $? >&3; } | { head -c 8000; tail -c 8000; } >&4; } 3>&1)
exit "$r"
"#;

/// JPEG mínimo válido de 1×1 píxel para el motor simulado cuando no hay captura guardada.
pub(super) const JPEG_SIMULADO: &[u8] = &[
    0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, b'J', b'F', b'I', b'F', 0x00, 0x01, 0x01, 0x00, 0x00, 0x01,
    0x00, 0x01, 0x00, 0x00, 0xff, 0xdb, 0x00, 0x43, 0x00, 0x03, 0x02, 0x02, 0x03, 0x02, 0x02, 0x03,
    0x03, 0x03, 0x03, 0x04, 0x03, 0x03, 0x04, 0x05, 0x08, 0x05, 0x05, 0x04, 0x04, 0x05, 0x0a, 0x07,
    0x07, 0x06, 0x08, 0x0c, 0x0a, 0x0c, 0x0c, 0x0b, 0x0a, 0x0b, 0x0b, 0x0d, 0x0e, 0x12, 0x10, 0x0d,
    0x0e, 0x11, 0x0e, 0x0b, 0x0b, 0x10, 0x16, 0x10, 0x11, 0x13, 0x14, 0x15, 0x15, 0x15, 0x0c, 0x0f,
    0x17, 0x18, 0x16, 0x14, 0x18, 0x12, 0x14, 0x15, 0x14, 0xff, 0xc0, 0x00, 0x0b, 0x08, 0x00, 0x01,
    0x00, 0x01, 0x01, 0x01, 0x11, 0x00, 0xff, 0xc4, 0x00, 0x14, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x09, 0xff, 0xc4, 0x00, 0x14,
    0x10, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0xff, 0xda, 0x00, 0x08, 0x01, 0x01, 0x00, 0x00, 0x3f, 0x00, 0x7f, 0x00, 0xff, 0xd9,
];

type Presencias = HashMap<(i64, &'static str), (String, Instant)>;
/// Quién tiene a su asistente dentro de cada escritorio. Lo enseña el aula: el aviso es el suyo.
#[derive(Clone, Default)]
pub struct Presentes {
    gente: Arc<Mutex<HashMap<String, Presencias>>>,
    pulso: Arc<tokio::sync::watch::Sender<()>>,
}
impl Presentes {
    pub(super) fn nuevos(pulso: Arc<tokio::sync::watch::Sender<()>>) -> Self {
        Self {
            gente: Default::default(),
            pulso,
        }
    }
    fn ver(&self) -> std::sync::MutexGuard<'_, HashMap<String, Presencias>> {
        self.gente
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
    pub(super) fn entra(
        &self,
        e_id: &str,
        persona_id: i64,
        nombre: String,
        modo: &'static str,
        seg: f64,
    ) {
        self.ver().entry(e_id.to_owned()).or_default().insert(
            (persona_id, modo),
            (nombre, Instant::now() + Duration::from_secs_f64(seg)),
        );
        self.pulso.send_replace(());
    }
    /// `(persona, nombre, modo)` de quienes siguen dentro.
    pub(super) fn dentro(&self, e_id: &str) -> Vec<(i64, String, &'static str)> {
        let ahora = Instant::now();
        self.ver().get(e_id).map_or_else(Vec::new, |m| {
            m.iter()
                .filter(|(_, (_, hasta))| *hasta > ahora)
                .map(|((q, modo), (nombre, _))| (*q, nombre.clone(), *modo))
                .collect()
        })
    }
}
type FichaEscritorio = (
    String,
    String,
    i64,
    String,
    String,
    String,
    i64,
    Option<f64>,
);

#[derive(Default)]
pub(super) struct Asistente {
    peticiones: BTreeMap<String, PeticionIa>,
    permitidos: Permitidos,
    presentes: Presentes,
    trabajando: HashSet<String>,
}

/// A qué escritorios de otras personas ha dejado entrar cada cual a su asistente. Son los mismos que mira el aula.
#[derive(Clone, Default)]
pub struct Permitidos(Arc<Mutex<HashMap<(i64, String), Permitido>>>);
impl Permitidos {
    fn ver(&self) -> std::sync::MutexGuard<'_, HashMap<(i64, String), Permitido>> {
        self.0
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
    pub(super) fn concede(
        &self,
        persona: i64,
        llave: i64,
        id: &str,
        dueno: i64,
        ahora: f64,
    ) -> bool {
        self.ver()
            .get(&(persona, id.to_owned()))
            .is_some_and(|x| x.llave == llave && x.dueno == dueno && x.hasta > ahora)
    }
}

#[derive(Clone)]
struct Permitido {
    llave: i64,
    dueno: i64,
    hasta: f64,
    de: String,
    nombre: String,
    clave: String,
}

#[derive(Clone)]
enum Plan {
    Varios {
        escritorios: Vec<(String, i64, i64)>,
    },
    Volver {
        escritorio: (String, i64, i64),
        punto: String,
    },
    Ordenes {
        escritorio: String,
        dueno: i64,
        minutos: i64,
    },
    Repartir {
        tarea: String,
        contenido: Value,
    },
    Clase {
        datos: Value,
    },
}

#[derive(Clone)]
struct PeticionIa {
    id: String,
    accion: String,
    titulo: String,
    consecuencia: String,
    afecta: Vec<String>,
    persona: i64,
    llave: i64,
    clave: String,
    creada: f64,
    caduca: f64,
    estado: String,
    resultado: Value,
    plan: Plan,
}

impl PeticionIa {
    fn publica(&self) -> Value {
        json!({
            "id": self.id,
            "accion": self.accion,
            "titulo": self.titulo,
            "consecuencia": self.consecuencia,
            "afecta": self.afecta,
            "clave": self.clave,
            "creada": self.creada,
            "caduca": self.caduca,
            "estado": self.estado,
            "resultado": self.resultado,
        })
    }
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["asistente"])
        | (&Method::GET | &Method::HEAD, ["asistente", "pupitre_mcp.py"])
        | (&Method::GET | &Method::HEAD, ["escritorios", _, "captura"])
        | (&Method::POST, ["ordenes", _])
        | (&Method::POST, ["asistente", "peticiones"])
        | (&Method::GET | &Method::HEAD, ["asistente", "peticiones", _])
            if camino.iter().all(|s| !s.is_empty()) =>
        {
            Ruta::nueva(Rol::Docente, |_| Err("Se atiende aparte.".into()))
        }
        (&Method::POST, ["asistente", "peticiones", n, resp])
            if !n.is_empty() && !resp.is_empty() =>
        {
            Ruta::nueva(Rol::Docente, |_| Err("Se atiende aparte.".into())).en_persona()
        }
        (&Method::DELETE, ["asistente", "permisos", e]) if !e.is_empty() => {
            Ruta::nueva(Rol::Docente, |_| Err("Se atiende aparte.".into())).en_persona()
        }
        _ => return None,
    })
}

pub(super) fn es_ruta_asistente(m: &Method, camino: &[&str]) -> bool {
    ruta(m, camino).is_some()
}

fn plural(n: usize) -> String {
    if n == 1 {
        "1 escritorio".into()
    } else {
        format!("{n} escritorios")
    }
}

fn verbo(que: &str) -> Option<&'static str> {
    Some(match que {
        "encender" => "Iniciar",
        "apagar" => "Parar",
        "forzar" => "Forzar la parada de",
        "restaurar" => "Restaurar",
        "eliminar" => "Eliminar",
        _ => return None,
    })
}

/// Como la llama `Portal.puede`.
fn accion_de(que: &str) -> &str {
    if que == "eliminar" { "borrar" } else { que }
}

fn apunte(que: &str) -> &str {
    match que {
        "encender" => "Inicia",
        "apagar" => "Para",
        "forzar" => "Fuerza la parada de",
        "restaurar" => "Restaura",
        "eliminar" => "Elimina",
        _ => que,
    }
}

fn pasa_texto(que: &str) -> &'static str {
    match que {
        "encender" => "",
        "apagar" => "Quien lo esté usando deja de verlo. Se puede perder lo que no haya guardado.",
        "forzar" => "Es como quitar la corriente: se pierde lo que no esté guardado.",
        "restaurar" => {
            "Vuelve a estar como su plantilla: todo lo que se haya hecho dentro desaparece."
        }
        _ => "",
    }
}

fn truncar_chars(s: &str, max: usize) -> String {
    s.chars().take(max).collect()
}

fn hora_local(t: f64, fmt: &str) -> String {
    DateTime::from_timestamp(t as i64, 0)
        .map(|dt| dt.with_timezone(&Local).format(fmt).to_string())
        .unwrap_or_default()
}

impl Asistente {
    pub(super) fn nuevo(permitidos: Permitidos, presentes: Presentes) -> Self {
        Self {
            permitidos,
            presentes,
            ..Default::default()
        }
    }
    pub(super) fn limpiar(&mut self, bd: &Connection, ahora: f64) -> Result<(), Error> {
        let mut borrar = Vec::new();
        for (id, x) in &mut self.peticiones {
            if x.estado == "pendiente" {
                let viva = ahora <= x.caduca
                    && bd
                        .prepare("SELECT 1 FROM claves_api WHERE id=? AND caduca>?")?
                        .exists(params![x.llave, ahora])?;
                if !viva {
                    x.estado = "caducada".into();
                }
            }
            if ahora > x.caduca + RECUERDO {
                borrar.push(id.clone());
            }
        }
        for id in borrar {
            self.peticiones.remove(&id);
        }
        self.permitidos.ver().retain(|_, x| ahora <= x.hasta);
        let mono = Instant::now();
        self.presentes
            .ver()
            .retain(|_, m| m.values().any(|(_, hasta)| *hasta >= mono));
        Ok(())
    }

    fn entra(&self, e_id: &str, persona_id: i64, nombre: String, modo: &'static str, seg: f64) {
        self.presentes.entra(e_id, persona_id, nombre, modo, seg);
    }
}

pub(super) fn estado(
    bd: &Connection,
    persona: &Persona,
    suplente: bool,
    con_llave: bool,
    asistente: &mut Asistente,
    ahora: f64,
    res: &mut Value,
) -> Result<(), Error> {
    if !persona.al_menos(Rol::Docente) || suplente || con_llave {
        return Ok(());
    }
    asistente.limpiar(bd, ahora)?;
    // En el orden en que llegaron: la página se refresca cada poco y las filas no deben saltar.
    let mut peticiones: Vec<_> = asistente
        .peticiones
        .values()
        .filter(|x| {
            x.persona == persona.id && matches!(x.estado.as_str(), "pendiente" | "haciendo")
        })
        .collect();
    peticiones.sort_by(|a, b| a.creada.total_cmp(&b.creada));
    let peticiones: Vec<Value> = peticiones.into_iter().map(PeticionIa::publica).collect();
    let permitidos = asistente.permitidos.ver();
    let mut permisos: Vec<_> = permitidos
        .iter()
        .filter(|((q, _), _)| *q == persona.id)
        .collect();
    permisos.sort_by(|((_, a), x), ((_, b), y)| x.hasta.total_cmp(&y.hasta).then(a.cmp(b)));
    let permisos: Vec<Value> = permisos
        .into_iter()
        .map(|((_, e), x)| {
            json!({
                "escritorio": e,
                "hasta": x.hasta,
                "de": x.de,
                "nombre": x.nombre,
                "clave": x.clave,
            })
        })
        .collect();
    res["peticiones_ia"] = json!(peticiones);
    res["permisos_ia"] = json!(permisos);
    Ok(())
}

pub(super) fn ficha(
    bd: &Connection,
    persona: &Persona,
    llave: Option<&Llave>,
) -> Result<Respuesta, Error> {
    let (usuario, nombre): (String, String) = bd.query_row(
        "SELECT usuario, nombre FROM personas WHERE id=?",
        [persona.id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let clave = llave.map(|k| json!({"nombre": k.nombre, "permiso": k.permiso.nombre()}));
    Ok(sesion::json_respuesta(
        StatusCode::OK,
        json!({
            "id": persona.id,
            "usuario": usuario,
            "nombre": nombre,
            "rol": persona.rol,
            "categoria": persona.categoria,
            "clave": clave,
        }),
    ))
}

pub(super) fn programa() -> Respuesta {
    let mut r = texto(
        StatusCode::OK,
        "text/x-python; charset=utf-8",
        PROGRAMA.to_vec(),
    );
    r.headers_mut().insert(
        header::CONTENT_DISPOSITION,
        HeaderValue::from_static(r#"attachment; filename="pupitre_mcp.py""#),
    );
    r.headers_mut()
        .insert(header::CONTENT_LENGTH, PROGRAMA.len().into());
    archivos::cabeceras(&mut r, "no-store");
    r
}

pub(super) fn ver_peticion(
    bd: &Connection,
    asistente: &mut Asistente,
    persona: &Persona,
    llave: Option<&Llave>,
    n: &str,
    ahora: f64,
) -> Result<Respuesta, Error> {
    asistente.limpiar(bd, ahora)?;
    let Some(x) = asistente.peticiones.get(n) else {
        return Ok(error(StatusCode::NOT_FOUND, "Esa petición no existe."));
    };
    if x.persona != persona.id || llave.is_some_and(|k| k.id != x.llave) {
        return Ok(error(StatusCode::NOT_FOUND, "Esa petición no existe."));
    }
    Ok(sesion::json_respuesta(StatusCode::OK, x.publica()))
}

/// Como `Portal.puede`, para quien da clase: alcance, despliegues ocultos o sin restaurar y exámenes.
fn alcanzar_escritorio(
    bd: &Connection,
    persona: &Persona,
    id: &str,
    accion: &str,
) -> Res<FichaEscritorio> {
    let e = escritorios::alcanzado(bd, persona, id, accion)?.map_err(Fallo::Hecho)?;
    if let Some(m) = examen::sin_cambios(bd, id, accion)? {
        return Err(Fallo::Aviso(StatusCode::CONFLICT, m));
    }
    let (uuid, so, generacion, tocado) = bd.query_row(
        "SELECT uuid, so, generacion, tocado FROM escritorios WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
    )?;
    Ok((
        id.to_owned(),
        e.nombre,
        e.dueno,
        e.estado,
        uuid,
        so,
        generacion,
        tocado,
    ))
}

/// La respuesta de algo denegado.
fn negado(f: Fallo) -> Result<Respuesta, Error> {
    match f {
        Fallo::Aviso(s, m) => Ok(error(s, &m)),
        Fallo::Hecho(c) => Ok(c.respuesta),
        Fallo::Interno(e) => Err(e),
    }
}

fn usuario_de(bd: &Connection, pid: i64) -> Result<String, Error> {
    Ok(
        bd.query_row("SELECT usuario FROM personas WHERE id=?", [pid], |r| {
            r.get(0)
        })?,
    )
}

fn nombre_de(bd: &Connection, pid: i64) -> Result<String, Error> {
    Ok(
        bd.query_row("SELECT nombre FROM personas WHERE id=?", [pid], |r| {
            r.get(0)
        })?,
    )
}

fn categoria_de(bd: &Connection, pid: i64) -> Result<String, Error> {
    Ok(
        bd.query_row("SELECT categoria FROM personas WHERE id=?", [pid], |r| {
            r.get(0)
        })?,
    )
}

pub(super) fn captura(
    bd: &Connection,
    _aula: &directo::Aula,
    asistente: &mut Asistente,
    persona: &Persona,
    (huella, llave): (&str, Option<&Llave>),
    id: &str,
    ahora: f64,
) -> Result<Respuesta, Error> {
    let (eid, _, dueno, estado, ..) = match alcanzar_escritorio(bd, persona, id, "ver") {
        Ok(e) => e,
        Err(f) => return negado(f),
    };
    if !matches!(estado.as_str(), "listo" | "arrancando") {
        return Ok(error(StatusCode::CONFLICT, "El escritorio está parado."));
    }
    let dueno_usuario = usuario_de(bd, dueno)?;
    let nota = format!("Mira la pantalla de {dueno_usuario} con una captura");
    apuntar(bd, ahora, huella, persona.id, &nota)?;
    if llave.is_some() {
        let mi_nombre = nombre_de(bd, persona.id)?;
        asistente.entra(&eid, persona.id, mi_nombre, "asistente-mira", RASTRO);
    }
    let foto = miniaturas::guardada(bd, &eid).unwrap_or_else(|| JPEG_SIMULADO.to_vec());
    let largo = foto.len();
    let mut r = texto(StatusCode::OK, "image/jpeg", foto);
    r.headers_mut().insert(header::CONTENT_LENGTH, largo.into());
    archivos::cabeceras(&mut r, "no-store");
    Ok(r)
}

fn contenido_tarea(bd: &Connection, tarea: &str) -> Result<Value, Error> {
    let t = filas(bd, "SELECT * FROM tareas WHERE id=?", [tarea])?
        .pop()
        .unwrap_or(Value::Null);
    let archivos = filas(
        bd,
        "SELECT * FROM tarea_archivos WHERE tarea=? ORDER BY ruta, archivo",
        [tarea],
    )?;
    let para = filas(
        bd,
        "SELECT * FROM tarea_para WHERE tarea=? ORDER BY nombre, escritorio",
        [tarea],
    )?;
    Ok(json!({"tarea": t, "archivos": archivos, "para": para}))
}

fn la_tarea(bd: &Connection, p: &Persona, id: &str) -> Result<Option<Value>, Error> {
    let Some(t) = filas(bd, "SELECT * FROM tareas WHERE id=?", [id])?.pop() else {
        return Ok(None);
    };
    let autor = t["autor"].as_i64().unwrap_or_default();
    let despl = t["despliegue"].as_str().unwrap_or_default();
    let puede = p.rol == Rol::Admin
        || autor == p.id
        || (p.rol == Rol::Gestor && p.alcanza(bd, autor)?)
        || (!despl.is_empty()
            && bd
                .prepare("SELECT 1 FROM codocentes WHERE despliegue=? AND persona=?")?
                .exists(params![despl, p.id])?);
    Ok(puede.then_some(t))
}

fn grupos_de_cat(bd: &Connection, cat: &str) -> Result<Vec<String>, Error> {
    let mut st = bd.prepare(
        "SELECT grupo FROM personas WHERE categoria=? AND grupo<>''
         UNION SELECT nombre FROM grupos WHERE categoria=?",
    )?;
    let res = st
        .query_map(params![cat, cat], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(res)
}

fn format_gb(ram: i64) -> String {
    let v = ram as f64 / 1024.;
    let s = if (v - v.round()).abs() < 1e-9 {
        format!("{}", v.round() as i64)
    } else {
        format!("{v}")
    };
    s.replace('.', ",")
}

/// Quién lo pide y, si llega con una clave de API, cuál.
struct Identidad {
    persona: Persona,
    llave: Option<Llave>,
}
impl Identidad {
    fn persona(&self) -> &Persona {
        &self.persona
    }
    fn llave(&self) -> Option<&Llave> {
        self.llave.as_ref()
    }
}

impl PortalSolo {
    /// Con la captura ya hecha: de quién es ese escritorio si aún se puede mirar.
    pub(super) fn sigue_viendo(
        &self,
        huella: &str,
        id: &str,
    ) -> Result<Result<i64, Respuesta>, Error> {
        let e = self.estado()?;
        let bd = &e.bd.0;
        let quien = match self.identificar_asistente(bd, huella, segundos()?, false)? {
            Ok(q) => q,
            Err(r) => return Ok(Err(r)),
        };
        match alcanzar_escritorio(bd, quien.persona(), id, "ver") {
            Ok((_, _, dueno, ..)) => Ok(Ok(dueno)),
            Err(f) => negado(f).map(Err),
        }
    }
    /// Si a la clave le llega el permiso ya lo ha mirado `con_clave`.
    fn identificar_asistente(
        &self,
        bd: &Connection,
        huella: &str,
        ahora: f64,
        personal: bool,
    ) -> Result<Result<Identidad, Respuesta>, Error> {
        Ok(
            match self.autorizar(bd, huella, ahora, Rol::Docente, false, personal)? {
                Ok((c, _)) => Ok(Identidad {
                    persona: c.persona,
                    llave: sesion::llave(bd, huella)?,
                }),
                Err(r) => Err(r.unwrap_or_else(pendiente)),
            },
        )
    }

    /// Atiende todas las rutas de `asistente` (tanto por cookie como por Bearer).
    #[allow(clippy::too_many_arguments)]
    pub(super) fn atender_asistente(
        self: &Arc<Self>,
        metodo: &Method,
        uri: &hyper::Uri,
        huella: String,
        datos: Option<Value>,
        ip: std::net::IpAddr,
        seguro: bool,
    ) -> Result<Respuesta, Error> {
        let camino = uri.path().split('/').skip(2).collect::<Vec<_>>();
        match (metodo, camino.as_slice()) {
            (&Method::GET | &Method::HEAD, ["asistente"]) => {
                let estado = self.estado()?;
                let ahora = segundos()?;
                let id = match self.identificar_asistente(&estado.bd.0, &huella, ahora, false)? {
                    Ok(i) => i,
                    Err(r) => return Ok(r),
                };
                ficha(&estado.bd.0, id.persona(), id.llave())
            }
            (&Method::GET | &Method::HEAD, ["asistente", "pupitre_mcp.py"]) => {
                let estado = self.estado()?;
                let ahora = segundos()?;
                // Mirando como otra persona no se baja; con una clave de API, sí.
                let sesion = sesion::llave(&estado.bd.0, &huella)?.is_none();
                if let Err(r) = self.identificar_asistente(&estado.bd.0, &huella, ahora, sesion)? {
                    return Ok(r);
                }
                Ok(programa())
            }
            (&Method::GET | &Method::HEAD, ["escritorios", eid, "captura"]) => {
                let mut estado = self.estado()?;
                let ahora = segundos()?;
                let Estado {
                    bd,
                    aula,
                    asistente,
                    motor,
                    ..
                } = &mut *estado;
                bd.a_la_vez(|tx| {
                    let id = match self.identificar_asistente(tx, &huella, ahora, false)? {
                        Ok(i) => i,
                        Err(r) => return Ok(r),
                    };
                    let r = captura(
                        tx,
                        aula,
                        asistente,
                        id.persona(),
                        (&huella, id.llave()),
                        eid,
                        ahora,
                    )?;
                    if r.status().is_success() && motor.tarda() {
                        // La máquina contesta después, con la base suelta.
                        return miniaturas::de_asistente(tx, eid, &huella, metodo == Method::GET);
                    }
                    Ok(r)
                })
            }
            (&Method::GET | &Method::HEAD, ["asistente", "peticiones", n]) => {
                let mut estado = self.estado()?;
                let ahora = segundos()?;
                let Estado { bd, asistente, .. } = &mut *estado;
                let id = match self.identificar_asistente(&bd.0, &huella, ahora, false)? {
                    Ok(i) => i,
                    Err(r) => return Ok(r),
                };
                ver_peticion(&bd.0, asistente, id.persona(), id.llave(), n, ahora)
            }
            (&Method::POST, ["ordenes", eid]) => self.orden_asistente(&huella, eid, datos),
            (&Method::POST, ["asistente", "peticiones"]) => self.pedir_asistente(&huella, datos),
            (&Method::POST, ["asistente", "peticiones", n, resp]) => {
                self.responder_asistente(&huella, uri, n, resp, datos, ip, seguro)
            }
            (&Method::DELETE, ["asistente", "permisos", eid]) => {
                let mut estado = self.estado()?;
                let ahora = segundos()?;
                let Estado { bd, asistente, .. } = &mut *estado;
                let id = match self.identificar_asistente(&bd.0, &huella, ahora, true)? {
                    Ok(i) => i,
                    Err(r) => return Ok(r),
                };
                asistente
                    .permitidos
                    .ver()
                    .remove(&(id.persona().id, (*eid).to_owned()));
                Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok": true})))
            }
            _ => Ok(pendiente()),
        }
    }

    fn orden_asistente(
        &self,
        huella: &str,
        eid: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        struct Preparado {
            eid: String,
            uuid: String,
            windows: bool,
            orden: String,
            segundos: i64,
            root: bool,
            persona_id: i64,
            mi_nombre: String,
        }
        let prep = {
            let mut estado = self.estado()?;
            let ahora = segundos()?;
            let Estado {
                bd,
                asistente,
                aula,
                ..
            } = &mut *estado;
            let res: Result<Preparado, Respuesta> = bd.a_la_vez(|tx| {
                let id = match self.identificar_asistente(
                    tx,
                    huella,
                    ahora,
                    false,
                )? {
                    Ok(i) => i,
                    Err(r) => return Ok(Err(r)),
                };
                let Some(d) = datos.as_ref() else {
                    return Ok(Err(error(StatusCode::BAD_REQUEST, "Petición no válida.")));
                };
                if let Err(f) = alcanzar_escritorio(tx, id.persona(), eid, "ver") {
                    return negado(f).map(Err);
                }
                let Some(orden) = d.get("orden").and_then(Value::as_str).filter(|s| {
                    !s.trim().is_empty() && s.chars().count() <= MAX_ORDEN && !s.contains('\0')
                }) else {
                    return Ok(Err(error(
                        StatusCode::BAD_REQUEST,
                        &format!("Escribe la orden, de hasta {MAX_ORDEN} caracteres."),
                    )));
                };
                let segundos = match d.get("segundos") {
                    None => 30,
                    Some(v) => match v.as_i64() {
                        Some(n @ 1..=MAX_SEGUNDOS) => n,
                        _ => {
                            return Ok(Err(error(
                                StatusCode::BAD_REQUEST,
                                &format!("Los segundos van de 1 a {MAX_SEGUNDOS}."),
                            )));
                        }
                    },
                };
                let p = id.persona();
                let (eid, nombre, dueno, est, uuid, so, ..) =
                    match alcanzar_escritorio(tx, p, eid, "orden") {
                        Ok(e) => e,
                        Err(f) => return negado(f).map(Err),
                    };
                asistente.limpiar(tx, ahora)?;
                if let Some(k) = id.llave()
                    && k.permiso == Permiso::Asistente
                    && dueno != p.id
                    && !asistente.permitidos.concede(p.id, k.id, &eid, dueno, ahora)
                {
                    return Ok(Err(sesion::json_respuesta(
                        StatusCode::FORBIDDEN,
                        json!({
                            "error": "Es el escritorio de otra persona: con esta clave solo se puede mirar y encender. Hace falta un permiso, que se da en el portal.",
                            "falta_permiso": eid,
                        }),
                    )));
                }
                if est != "listo" {
                    return Ok(Err(error(
                        StatusCode::CONFLICT,
                        "El escritorio tiene que estar en marcha.",
                    )));
                }
                if asistente.trabajando.contains(&eid) {
                    return Ok(Err(error(
                        StatusCode::CONFLICT,
                        "Ya se está ejecutando otra orden en ese escritorio.",
                    )));
                }
                if asistente.trabajando.len() >= 6 {
                    return Ok(Err(error(
                        StatusCode::TOO_MANY_REQUESTS,
                        "Se están ejecutando demasiadas órdenes a la vez. Espera un momento.",
                    )));
                }
                if let Some(m) = practicas::al_ordenar(tx, aula, &eid, ahora)? {
                    return Ok(Err(error(StatusCode::CONFLICT, m)));
                }
                let root = d.get("root") == Some(&Value::Bool(true));
                let es_win = so.starts_with("win");
                if es_win && !root {
                    return Ok(Err(error(
                        StatusCode::CONFLICT,
                        "En Windows, las órdenes solo se ejecutan como administración del equipo y con PowerShell: pide «root».",
                    )));
                }
                let compacta: String = orden
                    .split_whitespace()
                    .collect::<Vec<_>>()
                    .join(" ")
                    .chars()
                    .take(300)
                    .collect();
                let dueno_usuario = usuario_de(tx, dueno)?;
                let como = if root {
                    ", como administración del equipo"
                } else {
                    ""
                };
                let nota = format!("Ejecuta en «{nombre}» de {dueno_usuario}{como}: {compacta}");
                apuntar(tx, ahora, huella, p.id, &nota)?;
                let mi_nombre = nombre_de(tx, p.id)?;
                Ok(Ok(Preparado {
                    eid,
                    uuid,
                    windows: es_win,
                    orden: orden.to_owned(),
                    segundos,
                    root,
                    persona_id: p.id,
                    mi_nombre,
                }))
            })?;
            match res {
                Ok(p) => {
                    asistente.trabajando.insert(p.eid.clone());
                    asistente.entra(
                        &p.eid,
                        p.persona_id,
                        p.mi_nombre.clone(),
                        "asistente",
                        p.segundos as f64 + RASTRO,
                    );
                    p
                }
                Err(r) => return Ok(r),
            }
        };

        let cancelado = AtomicBool::new(false);
        let ejecucion = self.puente.agente(&prep.uuid).and_then(|canal| {
            let mut inv = invitado::Invitado::nuevo(canal, prep.windows, &cancelado);
            inv.ejecutar_orden(GUION, &prep.orden, prep.segundos, prep.root)
        });

        if let Ok(mut e) = self.estado() {
            e.asistente.trabajando.remove(&prep.eid);
            e.asistente.entra(
                &prep.eid,
                prep.persona_id,
                prep.mi_nombre,
                "asistente",
                RASTRO,
            );
        }

        let (codigo, mut sale) = match ejecucion {
            Ok(v) => v,
            Err(invitado::Falla::Mudo(_)) => {
                return Ok(error(
                    StatusCode::GATEWAY_TIMEOUT,
                    "El escritorio no ha contestado a tiempo. Puede que la orden siga en marcha: si deja algo en segundo plano, manda su salida a un archivo.",
                ));
            }
            Err(invitado::Falla::Problema(m)) => {
                return Ok(error(StatusCode::GATEWAY_TIMEOUT, &m));
            }
            Err(_) => {
                return Ok(error(
                    StatusCode::GATEWAY_TIMEOUT,
                    "El escritorio no ha contestado a tiempo. Puede que la orden siga en marcha: si deja algo en segundo plano, manda su salida a un archivo.",
                ));
            }
        };
        if codigo == 125 && sale.is_empty() {
            return Ok(error(
                StatusCode::CONFLICT,
                "Este sistema no admite órdenes sin ser root.",
            ));
        }
        let larga = sale.len() >= 2 * MAX_SALIDA;
        if larga {
            let mut cortada = Vec::with_capacity(2 * MAX_SALIDA + 32);
            cortada.extend_from_slice(&sale[..MAX_SALIDA]);
            cortada.extend_from_slice("\n[… falta un trozo …]\n".as_bytes());
            cortada.extend_from_slice(&sale[MAX_SALIDA..2 * MAX_SALIDA]);
            sale = cortada;
        }
        Ok(sesion::json_respuesta(
            StatusCode::OK,
            json!({
                "codigo": codigo,
                "salida": String::from_utf8_lossy(&sale),
                "a_medias": codigo == 124 || codigo == 137,
                "recortada": larga,
            }),
        ))
    }

    fn pedir_asistente(&self, huella: &str, datos: Option<Value>) -> Result<Respuesta, Error> {
        let mut estado = self.estado()?;
        let ahora = segundos()?;
        let Estado { bd, asistente, .. } = &mut *estado;
        let res = bd.a_la_vez(|tx| {
            let id = match self.identificar_asistente(
                tx,
                huella,
                ahora,
                false,
            )? {
                Ok(i) => i,
                Err(r) => return Ok(Err(r)),
            };
            let Some(d) = datos.as_ref() else {
                return Ok(Err(error(StatusCode::BAD_REQUEST, "Petición no válida.")));
            };
            let Some(llave) = id.llave() else {
                return Ok(Err(error(
                    StatusCode::BAD_REQUEST,
                    "Esto es para las claves de API: en el portal lo haces directamente.",
                )));
            };
            let p = id.persona();
            asistente.limpiar(tx, ahora)?;
            let pendientes = asistente
                .peticiones
                .values()
                .filter(|x| x.persona == p.id && x.estado == "pendiente")
                .count();
            if pendientes >= TOPE {
                return Ok(Err(error(
                    StatusCode::TOO_MANY_REQUESTS,
                    "Ya hay cinco peticiones sin contestar. Espera a que se contesten en el portal.",
                )));
            }
            let que = d.get("accion").and_then(Value::as_str).unwrap_or("");
            let construida = match que {
                "encender" | "apagar" | "forzar" | "restaurar" | "eliminar" => {
                    construir_varios(tx, p, que, d)
                }
                "volver" => construir_volver(tx, p, d),
                "ordenes" => construir_ordenes(tx, p, d),
                "repartir" => construir_repartir(tx, p, d),
                "clase" => construir_clase(tx, p, d),
                _ => Err(Fallo::Aviso(
                    StatusCode::BAD_REQUEST,
                    "Acción desconocida.".into(),
                )),
            };
            let (titulo, consecuencia, afecta, plan) = match construida {
                Ok(v) => v,
                Err(Fallo::Aviso(s, m)) => return Ok(Err(error(s, &m))),
                Err(Fallo::Hecho(c)) => return Ok(Err(c.respuesta)),
                Err(Fallo::Interno(e)) => return Err(e),
            };
            let pet_id = crear::clave();
            let pet = PeticionIa {
                id: pet_id.clone(),
                accion: que.to_owned(),
                titulo: titulo.clone(),
                consecuencia,
                afecta,
                persona: p.id,
                llave: llave.id,
                clave: llave.nombre.clone(),
                creada: ahora,
                caduca: ahora + ESPERA,
                estado: "pendiente".into(),
                resultado: Value::Null,
                plan,
            };
            let nota = truncar_chars(&format!("Pide permiso: {titulo}"), 400);
            apuntar(tx, ahora, huella, p.id, &nota)?;
            Ok(Ok(pet))
        })?;
        match res {
            Ok(pet) => {
                let pub_val = pet.publica();
                asistente.peticiones.insert(pet.id.clone(), pet);
                Ok(sesion::json_respuesta(StatusCode::CREATED, pub_val))
            }
            Err(r) => Ok(r),
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn responder_asistente(
        self: &Arc<Self>,
        huella: &str,
        uri: &hyper::Uri,
        n: &str,
        resp: &str,
        datos: Option<Value>,
        ip: std::net::IpAddr,
        seguro: bool,
    ) -> Result<Respuesta, Error> {
        // Primero comprobamos identidad, existencia y si hay que precalcular contraseñas para «clase».
        let (pet, persona, clave_etiq, temporales) = {
            let mut estado = self.estado()?;
            let ahora = segundos()?;
            let Estado { bd, asistente, .. } = &mut *estado;
            let res: Result<_, Respuesta> = bd.a_la_vez(|tx| {
                let id = match self.identificar_asistente(
                    tx,
                    huella,
                    ahora,
                    true,
                )? {
                    Ok(i) => i,
                    Err(r) => return Ok(Err(r)),
                };
                if datos.is_none() {
                    return Ok(Err(error(StatusCode::BAD_REQUEST, "Petición no válida.")));
                }
                asistente.limpiar(tx, ahora)?;
                let p = id.persona().clone();
                let Some(x) = asistente.peticiones.get(n) else {
                    return Ok(Err(error(StatusCode::NOT_FOUND, "Esa petición no existe.")));
                };
                if x.persona != p.id {
                    return Ok(Err(error(StatusCode::NOT_FOUND, "Esa petición no existe.")));
                }
                if !matches!(resp, "aprobar" | "rechazar") {
                    return Ok(Err(error(StatusCode::NOT_FOUND, "Acción desconocida.")));
                }
                if x.estado != "pendiente" {
                    return Ok(Err(error(
                        StatusCode::CONFLICT,
                        "Esa petición ya no espera respuesta. Si hace falta, que la vuelva a pedir.",
                    )));
                }
                if resp == "rechazar" {
                    let nota = truncar_chars(
                        &format!("Rechaza lo que pide su asistente: {}", x.titulo),
                        400,
                    );
                    apuntar(tx, ahora, huella, p.id, &nota)?;
                    return Ok(Ok((None, p, String::new(), 0usize)));
                }
                let nota = truncar_chars(
                    &format!("Aprueba lo que pide su asistente: {}", x.titulo),
                    400,
                );
                apuntar(tx, ahora, huella, p.id, &nota)?;
                let etiq: String = tx
                    .query_row(
                        "SELECT nombre||' (…'||final||')' FROM claves_api WHERE id=?",
                        [x.llave],
                        |r| r.get(0),
                    )
                    .optional()?
                    .unwrap_or_else(|| x.clave.clone());
                let n_claves = match &x.plan {
                    Plan::Clase { datos } => preparar_clase::cantidad(tx, &p, datos)?,
                    _ => 0,
                };
                Ok(Ok((Some(x.clone()), p, etiq, n_claves)))
            })?;
            match res {
                Err(r) => return Ok(r),
                Ok((None, _, _, _)) => {
                    if let Some(x) = asistente.peticiones.get_mut(n) {
                        x.estado = "rechazada".into();
                    }
                    return Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok": true})));
                }
                Ok((Some(pet), p, etiq, n_claves)) => {
                    if let Some(x) = asistente.peticiones.get_mut(n) {
                        x.estado = "haciendo".into();
                    }
                    drop(estado);
                    let temporales = match (0..n_claves)
                        .map(|_| personas::Temporal::nueva())
                        .collect::<Result<Vec<_>, _>>()
                    {
                        Ok(t) => t,
                        Err(e) => {
                            if let Some(x) = self.estado()?.asistente.peticiones.get_mut(n) {
                                x.estado = "fallida".into();
                                x.resultado = json!("Algo ha fallado en el servidor.");
                            }
                            return Err(e);
                        }
                    };
                    (pet, p, etiq, temporales)
                }
            }
        };

        let mut estado = self.estado()?;
        let ahora = segundos()?;
        let mut motor = estado.motor.clone();
        let mut aula = estado.aula.clone();
        let mut notificar_reparto = false;
        let mut revisar_bajas = false;

        let ejec = {
            let Estado {
                bd,
                equipos,
                asistente,
                moviendo,
                ..
            } = &mut *estado;
            let mut rechazo: Option<(StatusCode, String)> = None;
            let ficha_https = self.ficha_https();
            let r = bd.a_la_vez(|tx| {
                let mut c = Contexto {
                    bd: tx,
                    persona: &persona,
                    datos: &Value::Null,
                    uri,
                    camino: &[],
                    ahora,
                    huella: "",
                    ip,
                    seguro,
                    ficha_https: ficha_https.as_ref(),
                    fallo_correo: self.fallo_correo(),
                    motor: &mut motor,
                    equipos,
                    aula: &mut aula,
                    temporales: &temporales,
                    moviendo,
                };
                let hecho = match &pet.plan {
                    Plan::Varios { escritorios } => {
                        revisar_bajas =
                            matches!(pet.accion.as_str(), "eliminar" | "apagar" | "forzar");
                        haz_varios(&mut c, &pet.accion, escritorios, &clave_etiq)
                    }
                    Plan::Volver { escritorio, punto } => {
                        haz_volver(&mut c, escritorio, punto, &clave_etiq)
                    }
                    Plan::Ordenes {
                        escritorio,
                        dueno,
                        minutos,
                    } => haz_ordenes(&mut c, asistente, &pet, escritorio, *dueno, *minutos),
                    Plan::Repartir { tarea, contenido } => {
                        notificar_reparto = true;
                        haz_repartir(&mut c, tarea, contenido, pet.afecta.len(), &clave_etiq)
                    }
                    Plan::Clase { datos } => haz_clase(&mut c, datos, &clave_etiq),
                };
                match hecho {
                    Ok(v) => Ok(v),
                    Err(Fallo::Aviso(s, m)) => {
                        rechazo = Some((s, m));
                        Err("Operación denegada.".into())
                    }
                    Err(Fallo::Hecho(ch)) => {
                        let s = ch.respuesta.status();
                        let m = ch
                            .respuesta
                            .extensions()
                            .get::<MotivoCambio>()
                            .map(|x| x.0.clone())
                            .unwrap_or_else(|| "Algo ha fallado en el servidor.".into());
                        rechazo = Some((s, m));
                        Err("Operación denegada.".into())
                    }
                    Err(Fallo::Interno(e)) => Err(e),
                }
            });
            match (rechazo, r) {
                (Some((s, m)), _) => Err((s, m)),
                (None, Ok(v)) => Ok(v),
                (None, Err(_)) => Err((
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "Algo ha fallado en el servidor.".into(),
                )),
            }
        };

        match ejec {
            Ok((resultado, para_ti)) => {
                estado.motor = motor;
                estado.aula = aula;
                if let Some(x) = estado.asistente.peticiones.get_mut(n) {
                    x.estado = "hecha".into();
                    x.resultado = resultado.clone();
                }
                if revisar_bajas {
                    let Estado { bd, motor, .. } = &mut *estado;
                    let _ = bajas::retomar(bd, motor, ahora);
                }
                if notificar_reparto {
                    self.repartir.notify_one();
                }
                let mut cuerpo = json!({"ok": true, "resultado": resultado});
                if let (Some(dst), Value::Object(extra)) = (cuerpo.as_object_mut(), para_ti) {
                    for (k, v) in extra {
                        dst.insert(k, v);
                    }
                }
                Ok(sesion::json_respuesta(StatusCode::OK, cuerpo))
            }
            Err((s, m)) => {
                // Si no se ha podido guardar, tampoco queda el permiso.
                if let Plan::Ordenes { escritorio, .. } = &pet.plan {
                    let clave = (persona.id, escritorio.clone());
                    estado.asistente.permitidos.ver().remove(&clave);
                }
                if let Some(x) = estado.asistente.peticiones.get_mut(n) {
                    x.estado = "fallida".into();
                    x.resultado = json!(m);
                }
                Ok(error(s, &m))
            }
        }
    }
}

fn construir_varios(
    bd: &Connection,
    p: &Persona,
    que: &str,
    d: &Value,
) -> Res<(String, String, Vec<String>, Plan)> {
    let ids: Vec<String> = if let Some(g_val) = d.get("grupo").filter(|v| !v.is_null()) {
        let Some(grupo) = g_val.as_str() else {
            return Err(Fallo::Aviso(
                StatusCode::NOT_FOUND,
                "Ese grupo no existe.".into(),
            ));
        };
        if grupo.ends_with('/') || !p.lleva_grupo(bd, grupo)? {
            return Err(Fallo::Aviso(
                StatusCode::NOT_FOUND,
                "Ese grupo no existe.".into(),
            ));
        }
        let (donde, mut args) = p.alcance("p");
        args.insert(0, grupo.to_owned().into());
        let sql = format!(
            "SELECT e.id FROM escritorios e JOIN personas p ON p.id=e.dueno
             WHERE p.rol='alumno' AND p.categoria||'/'||p.grupo=?
               AND e.estado NOT IN('papelera','desechando') AND {donde}
             ORDER BY p.nombre, e.creado"
        );
        let mut st = bd.prepare(&sql)?;
        st.query_map(params_from_iter(args), |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?
    } else {
        let Some(arr) = d.get("escritorios").and_then(Value::as_array) else {
            return mal("No hay ningún escritorio al que hacérselo.");
        };
        if !(1..=200).contains(&arr.len()) || !arr.iter().all(Value::is_string) {
            return mal("No hay ningún escritorio al que hacérselo.");
        }
        let mut vistos = HashSet::new();
        let mut out = Vec::new();
        for x in arr {
            let s = x.as_str().unwrap_or_default().to_owned();
            if vistos.insert(s.clone()) {
                out.push(s);
            }
        }
        out
    };
    if !(1..=200).contains(&ids.len()) {
        return mal("No hay ningún escritorio al que hacérselo.");
    }
    let mut lista = Vec::new();
    for i in ids {
        lista.push(alcanzar_escritorio(bd, p, &i, accion_de(que))?);
    }
    lista.retain(|(_, _, _, est, ..)| match que {
        "encender" => !matches!(est.as_str(), "listo" | "arrancando"),
        "apagar" => !matches!(est.as_str(), "apagado" | "apagando" | "error"),
        "forzar" => !matches!(est.as_str(), "apagado" | "error"),
        _ => true,
    });
    if lista.is_empty() {
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            "No hace falta: ya están así.".into(),
        ));
    }
    let mut pasa = pasa_texto(que).to_owned();
    if que == "eliminar" {
        let mut horas = Vec::with_capacity(lista.len());
        for (_, _, dueno, ..) in &lista {
            let cat = categoria_de(bd, *dueno)?;
            horas.push(papelera::horas(bd, &cat)?);
        }
        pasa = if horas.iter().all(|&h| h > 0) {
            let min_h = horas.into_iter().min().unwrap_or(0);
            format!(
                "Pasa a la papelera con todo lo que hay dentro. Se puede recuperar durante {min_h} horas."
            )
        } else {
            "Borra para siempre todo lo que hay dentro. No se puede deshacer.".into()
        };
    } else if que == "restaurar" {
        let mut todos_conservan = true;
        for (_, _, dueno, _, _, _, _, tocado) in &lista {
            let cat = categoria_de(bd, *dueno)?;
            let h = papelera::horas(bd, &cat)?;
            if h == 0 || tocado.is_none_or(|t| t == 0.) {
                todos_conservan = false;
                break;
            }
        }
        if todos_conservan {
            pasa.push_str(" El disco de ahora se guarda un tiempo como punto de recuperación.");
        }
    }
    let mut afecta = Vec::with_capacity(lista.len());
    let mut snap = Vec::with_capacity(lista.len());
    let mut primero_nombre = String::new();
    let mut primero_quien = String::new();
    for (idx, (id, nombre, dueno, _, _, _, generacion, _)) in lista.iter().enumerate() {
        let q = nombre_de(bd, *dueno)?;
        if idx == 0 {
            primero_nombre = nombre.clone();
            primero_quien = q.clone();
        }
        afecta.push(format!("{q}: {nombre}"));
        snap.push((id.clone(), *dueno, *generacion));
    }
    let v = verbo(que).unwrap_or(que);
    let titulo = if lista.len() > 1 {
        format!("{v} {}", plural(lista.len()))
    } else {
        format!("{v} «{primero_nombre}» de {primero_quien}")
    };
    Ok((titulo, pasa, afecta, Plan::Varios { escritorios: snap }))
}

fn construir_volver(
    bd: &Connection,
    p: &Persona,
    d: &Value,
) -> Res<(String, String, Vec<String>, Plan)> {
    let eid = d.get("escritorio").and_then(Value::as_str).unwrap_or("");
    let (id, nombre, dueno, est, _, _, generacion, tocado) =
        alcanzar_escritorio(bd, p, eid, "restaurar")?;
    let pid = match d.get("punto") {
        Some(Value::String(s)) => s.clone(),
        Some(v) if !v.is_null() => v.to_string(),
        _ => String::new(),
    };
    let Some((punto_id, punto_nombre, creado)): Option<(String, String, f64)> = bd
        .query_row(
            "SELECT id, nombre, creado FROM puntos WHERE id=? AND escritorio=?",
            params![pid, id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()?
    else {
        return Err(Fallo::Aviso(
            StatusCode::NOT_FOUND,
            "Ese punto de recuperación no existe.".into(),
        ));
    };
    let quien = nombre_de(bd, dueno)?;
    let cat = categoria_de(bd, dueno)?;
    let conserva = papelera::horas(bd, &cat)? > 0 && tocado.is_some_and(|t| t != 0.);
    let cuando = hora_local(creado, "%d/%m a las %H:%M");
    let mut cons = format!("Queda como estaba el {cuando}. ");
    cons.push_str(if conserva {
        "Lo hecho después se guarda un tiempo como punto de recuperación."
    } else {
        "Lo hecho después se pierde."
    });
    if est == "listo" {
        cons.push_str(" Si está en marcha, se para y se vuelve a iniciar.");
    }
    Ok((
        format!("Devolver «{nombre}» de {quien} al punto «{punto_nombre}»"),
        cons,
        vec![format!("{quien}: {nombre}")],
        Plan::Volver {
            escritorio: (id, dueno, generacion),
            punto: punto_id,
        },
    ))
}

fn construir_ordenes(
    bd: &Connection,
    p: &Persona,
    d: &Value,
) -> Res<(String, String, Vec<String>, Plan)> {
    let eid = d.get("escritorio").and_then(Value::as_str).unwrap_or("");
    let (id, nombre, dueno, ..) = alcanzar_escritorio(bd, p, eid, "orden")?;
    let minutos = match d.get("minutos") {
        None => 30,
        Some(v) => match v.as_i64() {
            Some(m @ 5..=60) => m,
            _ => return mal("Los minutos van de 5 a 60."),
        },
    };
    let quien = nombre_de(bd, dueno)?;
    Ok((
        format!("Trabajar {minutos} minutos en «{nombre}» de {quien}"),
        "Podrá ejecutar órdenes dentro, también como administración del equipo, pararlo y guardar puntos. Puede cambiar o borrar lo que haya. Lo ve quien lo usa y cada orden queda en Actividad.".into(),
        vec![format!("{quien}: {nombre}")],
        Plan::Ordenes {
            escritorio: id,
            dueno,
            minutos,
        },
    ))
}

fn construir_repartir(
    bd: &Connection,
    p: &Persona,
    d: &Value,
) -> Res<(String, String, Vec<String>, Plan)> {
    let tid = match d.get("tarea") {
        Some(Value::String(s)) => s.clone(),
        Some(v) if !v.is_null() => v.to_string(),
        _ => String::new(),
    };
    let Some(t) = la_tarea(bd, p, &tid)? else {
        return Err(Fallo::Aviso(
            StatusCode::NOT_FOUND,
            "Esa tarea no existe.".into(),
        ));
    };
    if t["estado"] != "borrador" {
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            "Esa tarea ya está repartida.".into(),
        ));
    }
    let contenido = contenido_tarea(bd, &tid)?;
    let gente = contenido["para"].as_array().cloned().unwrap_or_default();
    let archivos = contenido["archivos"]
        .as_array()
        .cloned()
        .unwrap_or_default();
    let fs: Vec<&str> = archivos.iter().filter_map(|f| f["ruta"].as_str()).collect();
    let carpeta = t["carpeta"].as_str().unwrap_or_default();
    let titulo_t = t["titulo"].as_str().unwrap_or_default();
    let mut cons = format!("Les llega un aviso y la carpeta «{carpeta}»");
    if !fs.is_empty() {
        let primeras = fs.iter().take(8).copied().collect::<Vec<_>>().join(", ");
        cons.push_str(&format!(" con {primeras}"));
        if fs.len() > 8 {
            cons.push_str(&format!(" y {} más", fs.len() - 8));
        }
    }
    cons.push('.');
    if t["recoge"] == 1 {
        cons.push_str(" Se recogen sus entregas");
        if let Some(lim) = t["limite"].as_f64() {
            cons.push_str(&format!(
                " hasta el {}.",
                hora_local(lim, "%d/%m a las %H:%M")
            ));
        } else {
            cons.push('.');
        }
    }
    if let Some(det) = t["detalle"].as_str().filter(|s| !s.is_empty()) {
        cons.push_str(&format!(" Instrucciones: {det}"));
    }
    let afecta = gente
        .iter()
        .filter_map(|g| g["nombre"].as_str().map(str::to_owned))
        .collect();
    Ok((
        format!("Repartir la tarea «{titulo_t}» a {}", plural(gente.len())),
        cons,
        afecta,
        Plan::Repartir {
            tarea: tid,
            contenido,
        },
    ))
}

fn construir_clase(
    bd: &Connection,
    p: &Persona,
    d: &Value,
) -> Res<(String, String, Vec<String>, Plan)> {
    let raw_grupo = match d.get("grupo") {
        Some(Value::String(s)) => s.clone(),
        Some(v) if !v.is_null() => v.to_string(),
        _ => String::new(),
    };
    let (cat, grupo_crudo) = if let Some((c, resto)) = raw_grupo.split_once('/')
        && bd
            .prepare("SELECT 1 FROM categorias WHERE id=?")?
            .exists([c])?
    {
        (c.to_owned(), resto.to_owned())
    } else {
        (p.categoria.clone(), raw_grupo)
    };
    let plantilla_id = d.get("plantilla").and_then(Value::as_str).unwrap_or("");
    let t_fila: Option<(String, Option<i64>)> = bd
        .query_row(
            "SELECT nombre, dueno FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
            [plantilla_id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((plantilla_nombre, plantilla_dueno)) = t_fila else {
        return mal("Elige una plantilla disponible.");
    };
    if !p.accesible(bd, "plantilla", plantilla_id, plantilla_dueno)? {
        return mal("Elige una plantilla disponible.");
    }
    if cat != p.categoria && p.rol != Rol::Admin {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Ese grupo no es de tu categoría.".into(),
        ));
    }
    let grupo = claves::texto(&json!({"grupo": grupo_crudo}), "grupo", "el grupo", 30)
        .map_err(|m| Fallo::Aviso(StatusCode::BAD_REQUEST, m))?;
    let (Some(ram), Some(cpu), Some(red)) = (
        d.get("ram")
            .and_then(Value::as_i64)
            .filter(|r| RAMS.contains(r)),
        d.get("cpu")
            .and_then(Value::as_i64)
            .filter(|c| (1..=4).contains(c)),
        d.get("red")
            .and_then(Value::as_str)
            .filter(|s| matches!(*s, "internet" | "aislada")),
    ) else {
        return mal("Revisa la memoria, los procesadores y la red.");
    };
    if p.rol == Rol::Docente {
        let existe = grupos_de_cat(bd, &cat)?
            .into_iter()
            .any(|g| g.to_lowercase() == grupo.to_lowercase());
        if existe
            && !bd
                .prepare("SELECT 1 FROM docencia WHERE persona=? AND grupo=?")?
                .exists(params![p.id, grupo])?
        {
            return Err(Fallo::Aviso(
                StatusCode::FORBIDDEN,
                "Ese grupo ya existe y no es tuyo.".into(),
            ));
        }
    }
    let (donde, mut args) = p.alcance("p");
    args.insert(0, grupo.clone().into());
    args.insert(0, cat.clone().into());
    let sql = format!(
        "SELECT p.id, p.nombre, p.activa FROM personas p
         WHERE p.rol='alumno' AND p.categoria=? AND p.grupo=? AND {donde}
         ORDER BY p.nombre"
    );
    let mut st = bd.prepare(&sql)?;
    let ya_lista: Vec<(i64, String, bool)> = st
        .query_map(params_from_iter(args), |r| {
            Ok((r.get(0)?, r.get(1)?, r.get::<_, i64>(2)? != 0))
        })?
        .collect::<rusqlite::Result<_>>()?;
    let ya_map: HashMap<&str, (i64, bool)> = ya_lista
        .iter()
        .map(|(id, n, a)| (n.as_str(), (*id, *a)))
        .collect();

    let nombres_val = d.get("nombres");
    let nombres: Vec<String> = match nombres_val {
        None | Some(Value::Null) => ya_lista
            .iter()
            .filter(|(_, _, a)| *a)
            .map(|(_, n, _)| n.clone())
            .collect(),
        Some(Value::Array(arr)) if arr.is_empty() => ya_lista
            .iter()
            .filter(|(_, _, a)| *a)
            .map(|(_, n, _)| n.clone())
            .collect(),
        Some(Value::Array(arr)) => {
            if arr.len() > 40 {
                return mal("Entre 1 y 40 nombres.");
            }
            let mut vistos = HashSet::new();
            let mut out = Vec::new();
            for item in arr {
                let s = claves::texto(&json!({"n": item}), "n", "cada nombre", 80)
                    .map_err(|m| Fallo::Aviso(StatusCode::BAD_REQUEST, m))?;
                if vistos.insert(s.clone()) {
                    out.push(s);
                }
            }
            out
        }
        _ => return mal("Entre 1 y 40 nombres."),
    };
    if nombres.is_empty() {
        return mal("Ese grupo no tiene a nadie: escribe los nombres.");
    }
    if nombres.len() > 40 {
        return mal("El grupo pasa de 40 personas: escribe los nombres por partes.");
    }
    let mut afecta = Vec::with_capacity(nombres.len());
    let mut cuentas = 0usize;
    let mut nuevos = 0usize;
    for n in &nombres {
        let tiene = if let Some(&(pid, _)) = ya_map.get(n.as_str()) {
            bd.prepare(
                "SELECT 1 FROM escritorios
                 WHERE dueno=? AND plantilla=? AND estado NOT IN('papelera','desechando')",
            )?
            .exists(params![pid, plantilla_id])?
        } else {
            false
        };
        let existe_p = ya_map.contains_key(n.as_str());
        if !existe_p {
            cuentas += 1;
        }
        if !tiene {
            nuevos += 1;
        }
        let desc = if tiene {
            "ya lo tiene, no cambia"
        } else if existe_p {
            "escritorio nuevo"
        } else {
            "cuenta nueva y escritorio nuevo"
        };
        afecta.push(format!("{n}: {desc}"));
    }
    if nuevos == 0 {
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            "No hace falta: todo el grupo tiene ya un escritorio de esa plantilla.".into(),
        ));
    }
    let encender = d.get("encender") == Some(&Value::Bool(true));
    let gb = format_gb(ram);
    let mut cons = format!(
        "Cada uno con {gb} GB de memoria y {cpu} procesador{}, {}{}.",
        if cpu > 1 { "es" } else { "" },
        if red == "internet" {
            "con internet"
        } else {
            "sin red"
        },
        if encender { ", y se inician ahora" } else { "" },
    );
    if cuentas > 0 {
        cons.push_str(&format!(
            " Se crean {cuentas} cuentas: al aprobar verás aquí sus contraseñas. Tu asistente no las recibe."
        ));
    }
    let datos_clase = json!({
        "grupo": grupo,
        "categoria": cat,
        "nombres": nombres,
        "plantilla": plantilla_id,
        "ram": ram,
        "cpu": cpu,
        "red": red,
        "encender": encender,
    });
    Ok((
        format!(
            "Preparar «{grupo}» con «{plantilla_nombre}»: {}",
            plural(nuevos)
        ),
        cons,
        afecta,
        Plan::Clase { datos: datos_clase },
    ))
}

fn motivo_de(c: &Cambio) -> String {
    c.respuesta
        .extensions()
        .get::<MotivoCambio>()
        .map(|x| x.0.clone())
        .unwrap_or_else(|| "Operación denegada.".into())
}

fn haz_varios(
    c: &mut Contexto<'_>,
    que: &str,
    escritorios: &[(String, i64, i64)],
    clave_etiq: &str,
) -> Res<(Value, Value)> {
    let mut hechos = 0usize;
    let mut fallos = Vec::new();
    for (id, dueno_snap, gen_snap) in escritorios {
        let fila = match alcanzar_escritorio(c.bd, c.persona, id, accion_de(que)) {
            Ok(e) => Ok(e),
            Err(Fallo::Aviso(_, m)) => Err(m),
            Err(Fallo::Hecho(f)) => Err(motivo_de(&f)),
            Err(f) => return Err(f),
        };
        let (_, nombre, dueno, estado, _, _, generacion, _) = match fila {
            Ok(e) => e,
            Err(m) => {
                let quien = c
                .bd
                .query_row(
                    "SELECT p.nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
                    [id],
                    |r| r.get::<_, String>(0),
                )
                .optional()?
                .unwrap_or_else(|| id.clone());
                fallos.push(format!("{quien}: {m}"));
                continue;
            }
        };
        let quien = nombre_de(c.bd, dueno)?;
        if (dueno, generacion) != (*dueno_snap, *gen_snap) {
            fallos.push(format!(
                "{quien}: ha cambiado desde que se pidió y no se ha tocado."
            ));
            continue;
        }
        let usuario = usuario_de(c.bd, dueno)?;
        let cat = categoria_de(c.bd, dueno)?;
        let paso = match que {
            "eliminar" => {
                if let Some(f) = escritorios::ocupado(&estado) {
                    Err(motivo_de(&f))
                } else {
                    escritorios::borrar(c, id, &nombre, dueno, &cat)?;
                    Ok(())
                }
            }
            "restaurar" => {
                let camino = ["escritorios", id.as_str(), "restaurar"];
                let mut sub = Contexto {
                    camino: &camino,
                    motor: &mut *c.motor,
                    aula: &mut *c.aula,
                    equipos: &mut *c.equipos,
                    ..*c
                };
                let r = discos::gestionar(&mut sub, &estado, &nombre, &usuario)?;
                if r.respuesta.status().is_success() {
                    Ok(())
                } else {
                    Err(motivo_de(&r))
                }
            }
            _ => {
                if let Some(f) = escritorios::ocupado(&estado) {
                    Err(motivo_de(&f))
                } else {
                    let camino = ["escritorios", id.as_str(), que];
                    let mut sub = Contexto {
                        camino: &camino,
                        motor: &mut *c.motor,
                        aula: &mut *c.aula,
                        equipos: &mut *c.equipos,
                        ..*c
                    };
                    let r = escritorios::ordenar(&mut sub, que, &estado, &nombre, &usuario)?;
                    if r.respuesta.status().is_success() {
                        Ok(())
                    } else {
                        Err(motivo_de(&r))
                    }
                }
            }
        };
        match paso {
            Ok(()) => {
                hechos += 1;
                let nota = format!("{} «{nombre}» de {usuario}", apunte(que));
                apuntar_con_llave(c.bd, c.ahora, "", c.persona.id, &nota, Some(clave_etiq))?;
            }
            Err(m) => fallos.push(format!("{quien}: {m}")),
        }
    }
    if hechos == 0 {
        let resumen: String = fallos.join(" ").chars().take(300).collect();
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            format!("No se ha hecho nada. {resumen}"),
        ));
    }
    Ok((json!({"hechos": hechos, "fallos": fallos}), json!({})))
}

fn haz_volver(
    c: &mut Contexto<'_>,
    (id, dueno_snap, gen_snap): &(String, i64, i64),
    punto: &str,
    clave_etiq: &str,
) -> Res<(Value, Value)> {
    let (_, nombre, dueno, estado, _, _, generacion, _) =
        alcanzar_escritorio(c.bd, c.persona, id, "restaurar")?;
    if (dueno, generacion) != (*dueno_snap, *gen_snap) {
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            "El escritorio ha cambiado desde que se pidió. No se ha tocado.".into(),
        ));
    }
    let usuario = usuario_de(c.bd, dueno)?;
    let camino = ["discos", id.as_str(), "puntos", punto, "volver"];
    let mut sub = Contexto {
        camino: &camino,
        motor: &mut *c.motor,
        aula: &mut *c.aula,
        equipos: &mut *c.equipos,
        ..*c
    };
    let r = discos::gestionar(&mut sub, &estado, &nombre, &usuario)?;
    if !r.respuesta.status().is_success() {
        return Err(Fallo::Hecho(r));
    }
    if let Some(m) = r.registro {
        apuntar_con_llave(c.bd, c.ahora, "", c.persona.id, &m, Some(clave_etiq))?;
    }
    Ok((json!({"hechos": 1}), json!({})))
}

fn haz_ordenes(
    c: &mut Contexto<'_>,
    asistente: &mut Asistente,
    pet: &PeticionIa,
    eid: &str,
    dueno_snap: i64,
    minutos: i64,
) -> Res<(Value, Value)> {
    let (_, nombre, dueno, ..) = alcanzar_escritorio(c.bd, c.persona, eid, "orden")?;
    if dueno != dueno_snap {
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            "El escritorio ha cambiado de dueño desde que se pidió.".into(),
        ));
    }
    let hasta = c.ahora + 60. * minutos as f64;
    let de = nombre_de(c.bd, dueno)?;
    asistente.permitidos.ver().insert(
        (c.persona.id, eid.to_owned()),
        Permitido {
            llave: pet.llave,
            dueno,
            hasta,
            de,
            nombre: nombre.clone(),
            clave: pet.clave.clone(),
        },
    );
    if dueno != c.persona.id {
        let mi_nombre = nombre_de(c.bd, c.persona.id)?;
        let h = hora_local(hasta, "%H:%M");
        let texto = format!(
            "Mi asistente de IA puede trabajar en tu escritorio «{nombre}» hasta las {h}. Verás un aviso mientras lo hace."
        );
        c.bd.execute(
            "INSERT INTO mensajes(persona,de,texto,cuando) VALUES(?,?,?,?)",
            params![dueno, mi_nombre, texto, c.ahora],
        )?;
    }
    Ok((json!({"hasta": hasta}), json!({})))
}

fn haz_repartir(
    c: &mut Contexto<'_>,
    tarea: &str,
    contenido_snap: &Value,
    n_personas: usize,
    clave_etiq: &str,
) -> Res<(Value, Value)> {
    let Some(t) = la_tarea(c.bd, c.persona, tarea)? else {
        return Err(Fallo::Aviso(
            StatusCode::NOT_FOUND,
            "Esa tarea no existe.".into(),
        ));
    };
    if &contenido_tarea(c.bd, tarea)? != contenido_snap {
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            "La tarea ha cambiado desde que se pidió. No se ha repartido.".into(),
        ));
    }
    let n: i64 = c.bd.query_row(
        "SELECT COUNT(*) FROM tarea_archivos WHERE tarea=?",
        [tarea],
        |r| r.get(0),
    )?;
    if n == 0 && t["recoge"] != 1 {
        return mal("Añade algún archivo.");
    }
    c.bd.execute("UPDATE tareas SET estado='activa' WHERE id=?", [tarea])?;
    let titulo = t["titulo"].as_str().unwrap_or_default();
    let nota = format!("Reparte la tarea «{titulo}», {n} archivos");
    apuntar_con_llave(c.bd, c.ahora, "", c.persona.id, &nota, Some(clave_etiq))?;
    Ok((json!({"tarea": tarea, "personas": n_personas}), json!({})))
}

fn haz_clase(c: &mut Contexto<'_>, datos: &Value, clave_etiq: &str) -> Res<(Value, Value)> {
    let mut sub = Contexto {
        datos,
        motor: &mut *c.motor,
        aula: &mut *c.aula,
        equipos: &mut *c.equipos,
        ..*c
    };
    let r = preparar_clase::preparar(&mut sub)?;
    if !r.respuesta.status().is_success() {
        return Err(Fallo::Hecho(r));
    }
    // Leer el cuerpo JSON que devolvió preparar_clase::preparar.
    let (_, body) = r.respuesta.into_parts();
    let bytes = tokio::runtime::Handle::current()
        .block_on(http_body_util::BodyExt::collect(body))
        .map_err(|_| Fallo::Interno("Fallo leyendo respuesta de clase.".into()))?
        .to_bytes();
    let v: Value = serde_json::from_slice(&bytes).map_err(|e| Fallo::Interno(e.into()))?;
    let lista = v["personas"].as_array().cloned().unwrap_or_default();
    let fallos = v["fallos"].as_array().cloned().unwrap_or_default();
    let cuentas_nuevas = lista
        .iter()
        .filter(|p| p["clave"].as_str().is_some_and(|s| !s.is_empty()))
        .count();
    let grupo = datos["grupo"].as_str().unwrap_or_default();
    let cat = datos["categoria"].as_str().unwrap_or_default();
    let mut nota = format!("Prepara la clase «{grupo}», {} personas", lista.len());
    if !fallos.is_empty() {
        nota.push_str(&format!(" y {} fallos", fallos.len()));
    }
    apuntar_con_llave(c.bd, c.ahora, "", c.persona.id, &nota, Some(clave_etiq))?;
    Ok((
        json!({
            "grupo": format!("{cat}/{grupo}"),
            "personas": lista.len(),
            "cuentas_nuevas": cuentas_nuevas,
            "fallos": fallos,
        }),
        json!({"personas": lista, "fallos": fallos}),
    ))
}
