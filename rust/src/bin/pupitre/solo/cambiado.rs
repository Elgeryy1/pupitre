//! «¿Qué ha cambiado?»: un escritorio en marcha frente a la foto de su plantilla. Se le pregunta a su agente, en segundo plano
//! y sin retener la base; en el servidor no se monta ningún disco. La foto solo se toma de un escritorio de quien da clase:
//! así nadie del alumnado decide con qué se compara a los demás.
use super::*;
use comparar::{Foto, MAX_ARCHIVO};
use invitado::{Falla, Invitado, plazo};
use recursos::{Res, conflicto, falta, resolver};
use rusqlite::OptionalExtension;
use std::{
    collections::{BTreeMap, BTreeSet, HashMap, HashSet},
    io::Read,
    sync::{Arc, PoisonError, atomic::AtomicBool},
    time::Instant,
};
use tokio::sync::Semaphore;

mod comparar;

/// Lo que se guarda un resultado para no volver a preguntar.
const DURA: f64 = 600.;
/// Aunque se pida otra vez, no antes de esto.
const ENTRE_DOS: f64 = 5.;
const EN_COLA: usize = 20;
/// «Recién creado», para servir de referencia.
const RECIENTE: f64 = 7200.;
const MAX_CONTENIDOS: usize = 2 << 20;
const PARADO: &str = "El escritorio está parado. Inícialo para mirar qué ha cambiado.";
const OTRA_VEZ: &str = "Vuelve a mirar qué ha cambiado.";

const PAQUETES: &str = include_str!("cambiado/paquetes.sh");
const MANUALES: &str = include_str!("cambiado/manuales.sh");
const SERVICIOS: &str = include_str!("cambiado/servicios.sh");
const CUENTAS: &str = include_str!("cambiado/cuentas.sh");
const SISTEMA: &str = include_str!("cambiado/sistema.sh");
const PERSONALES: &str = include_str!("cambiado/personales.sh");
const HUELLAS: &str = include_str!("cambiado/huellas.sh");
const VERIFICAR: &str = include_str!("cambiado/verificar.sh");
const CONTENIDOS: &str = include_str!("cambiado/contenidos.sh");
const ARCHIVO: &str = include_str!("cambiado/archivo.sh");

#[derive(Clone)]
pub(super) struct Memoria {
    escritorios: Arc<Mutex<HashMap<String, Entrada>>>,
    /// A cuántos escritorios se pregunta a la vez en todo el servidor.
    turnos: Arc<Semaphore>,
}
impl Default for Memoria {
    fn default() -> Self {
        Self {
            escritorios: Default::default(),
            turnos: Arc::new(Semaphore::new(2)),
        }
    }
}
impl Memoria {
    fn abrir(&self) -> std::sync::MutexGuard<'_, HashMap<String, Entrada>> {
        let mut l = self
            .escritorios
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        l.retain(|_, e| e.desde.elapsed() < plazo(DURA));
        l
    }
}

struct Entrada {
    /// Si cambia la máquina, su disco o la foto, lo guardado ya no vale.
    clave: String,
    desde: Instant,
    /// Sin valor, se está mirando.
    res: Option<Result<Value, String>>,
    /// Quién más lo ha mirado, para apuntarlo una vez.
    vistos: HashSet<i64>,
    diffables: BTreeSet<String>,
    archivos: BTreeMap<String, Option<Result<Value, String>>>,
}

#[derive(Clone)]
enum Que {
    /// Con quién guarda la foto, si es lo que se pide.
    Mirar(Option<i64>),
    Archivo {
        ruta: String,
        antes: String,
    },
}
/// Lo que hay que preguntar al escritorio. Va en la respuesta.
#[derive(Clone)]
struct Encargo {
    id: String,
    uuid: String,
    clave: String,
    plantilla: String,
    version: i64,
    creado: f64,
    que: Que,
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if *m != Method::POST {
        return None;
    }
    let de = |f| Some(Ruta::nueva(Rol::Alumno, f));
    match camino {
        ["escritorios", _, "cambios"] => de(|c| resolver(mirar(c))),
        ["escritorios", _, "cambios", "archivo"] => de(|c| resolver(archivo(c))),
        ["escritorios", _, "cambios", "foto"] => {
            Some(Ruta::nueva(Rol::Docente, |c| resolver(fotografiar(c))))
        }
        _ => None,
    }
}

struct Ficha {
    id: String,
    nombre: String,
    dueno: i64,
    dueno_nombre: String,
    uuid: String,
    estado: String,
    generacion: i64,
    plantilla: String,
    plantilla_nombre: String,
    plantilla_dueno: Option<i64>,
    version: i64,
    creado: f64,
    /// De la foto: cuándo se guardó y quién.
    foto: Option<(f64, i64)>,
}
impl Ficha {
    fn clave(&self) -> String {
        let foto = self.foto.map_or(0., |f| f.0);
        format!("{}|{}|{}|{foto}", self.uuid, self.generacion, self.version)
    }
}

/// El escritorio, con los mismos permisos que para verlo.
fn ficha(c: &Contexto<'_>) -> Res<Ficha> {
    let id = c.camino[1];
    aula::puede(c, id, false)?;
    let (so, mut f) = c.bd.query_row(
        "SELECT e.so,e.nombre,e.dueno,p.nombre,e.uuid,e.estado,e.generacion,e.plantilla,t.nombre,t.dueno,e.version,e.creado
         FROM escritorios e JOIN personas p ON p.id=e.dueno JOIN plantillas t ON t.id=e.plantilla WHERE e.id=?",
        [id],
        |r| {
            let so: String = r.get(0)?;
            Ok((so, Ficha {
                id: id.into(),
                nombre: r.get(1)?,
                dueno: r.get(2)?,
                dueno_nombre: r.get(3)?,
                uuid: r.get(4)?,
                estado: r.get(5)?,
                generacion: r.get(6)?,
                plantilla: r.get(7)?,
                plantilla_nombre: r.get(8)?,
                plantilla_dueno: r.get(9)?,
                version: r.get(10)?,
                creado: r.get(11)?,
                foto: None,
            }))
        },
    )?;
    if so.starts_with("win") {
        return conflicto("De momento solo se puede mirar en escritorios Linux.".into());
    }
    if c.persona.rol == Rol::Alumno
        && c.bd
            .prepare("SELECT 1 FROM examen_puestos WHERE escritorio=? AND fase<>'hecho'")?
            .exists([id])?
    {
        return conflicto("Durante un examen no se puede mirar qué ha cambiado.".into());
    }
    f.foto =
        c.bd.query_row(
            "SELECT cuando,persona FROM foto_plantilla WHERE plantilla=? AND version=?",
            params![f.plantilla, f.version],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    Ok(f)
}

fn en_marcha(c: &Contexto<'_>, f: &Ficha) -> Result<bool, Error> {
    Ok(f.estado == "listo" && c.motor.en_marcha()?.contains(&f.uuid))
}

/// Quién puede dejar este escritorio como referencia de su plantilla.
fn referencia(c: &Contexto<'_>, f: &Ficha) -> bool {
    c.persona.rol != Rol::Alumno
        && f.dueno == c.persona.id
        && f.estado == "listo"
        && c.ahora - f.creado <= RECIENTE
        && f.foto.is_none_or(|(_, quien)| {
            quien == c.persona.id
                || f.plantilla_dueno == Some(c.persona.id)
                || c.persona.rol == Rol::Admin
        })
}

/// Apunta que mira otra persona.
fn mirado(c: &Contexto<'_>, f: &Ficha, que: &str) -> Result<(), Error> {
    if f.dueno != c.persona.id {
        anotar(
            c,
            &format!(
                "{que} en el escritorio «{}» de {}",
                f.nombre, f.dueno_nombre
            ),
        )?;
    }
    Ok(())
}

fn encargar(f: &Ficha, que: Que) -> Encargo {
    Encargo {
        id: f.id.clone(),
        uuid: f.uuid.clone(),
        clave: f.clave(),
        plantilla: f.plantilla.clone(),
        version: f.version,
        creado: f.creado,
        que,
    }
}

fn respuesta(c: &Contexto<'_>, f: &Ficha, mut v: Value, encargo: Option<Encargo>) -> Cambio {
    v["foto"] = f.foto.map_or(Value::Null, |x| json!(x.0));
    v["puede_guardar_foto"] = json!(referencia(c, f));
    v["plantilla"] = json!(f.plantilla_nombre);
    let estado = if encargo.is_some() {
        StatusCode::ACCEPTED
    } else {
        StatusCode::OK
    };
    let mut r = Cambio::json(estado, v, None);
    if let Some(e) = encargo {
        r.respuesta.extensions_mut().insert(e);
    }
    r
}

fn cola(l: &HashMap<String, Entrada>) -> Res<()> {
    let mirando = l
        .values()
        .filter(|e| e.res.is_none() || e.archivos.values().any(Option::is_none))
        .count();
    if mirando >= EN_COLA {
        return Err(recursos::Fallo::Aviso(
            StatusCode::TOO_MANY_REQUESTS,
            "Se están mirando muchos escritorios a la vez. Espera un momento.".into(),
        ));
    }
    Ok(())
}

fn mirar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let f = ficha(c)?;
    let (clave, otra) = (f.clave(), c.datos["otra"] == true);
    let memoria = c.aula.cambiado.clone();
    let mut l = memoria.abrir();
    let mut vistos = HashSet::new();
    if let Some(e) = l.get_mut(&f.id).filter(|e| e.clave == clave) {
        let repetir = match &e.res {
            None => false,
            Some(Ok(_)) => otra && e.desde.elapsed() >= plazo(ENTRE_DOS),
            Some(Err(_)) => otra,
        };
        // Lo ya mirado se enseña aunque se haya parado.
        if !repetir || !en_marcha(c, &f)? {
            if e.vistos.insert(c.persona.id) {
                mirado(c, &f, "Mira qué ha cambiado")?;
            }
            let v = match &e.res {
                None => json!({"estado":"mirando"}),
                Some(Ok(v)) => v.clone(),
                Some(Err(m)) => json!({"estado":"fallo","error":m}),
            };
            return Ok(respuesta(c, &f, v, None));
        }
        vistos = e.vistos.clone();
    }
    if !en_marcha(c, &f)? {
        return conflicto(PARADO.into());
    }
    cola(&l)?;
    if vistos.insert(c.persona.id) {
        mirado(c, &f, "Mira qué ha cambiado")?;
    }
    l.insert(f.id.clone(), nueva(clave, vistos));
    let encargo = encargar(&f, Que::Mirar(None));
    Ok(respuesta(c, &f, json!({"estado":"mirando"}), Some(encargo)))
}

fn nueva(clave: String, vistos: HashSet<i64>) -> Entrada {
    Entrada {
        clave,
        desde: Instant::now(),
        res: None,
        vistos,
        diffables: BTreeSet::new(),
        archivos: BTreeMap::new(),
    }
}

fn fotografiar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let f = ficha(c)?;
    if !en_marcha(c, &f)? {
        return conflicto(PARADO.into());
    }
    if !referencia(c, &f) {
        return conflicto(
            "La foto de la plantilla solo se toma de un escritorio tuyo creado hace menos de dos horas. Si ya hay una, la cambia quien la hizo, quien lleva la plantilla o administración.".into(),
        );
    }
    let memoria = c.aula.cambiado.clone();
    let mut l = memoria.abrir();
    if l.get(&f.id).is_some_and(|e| e.res.is_none()) {
        return conflicto("Se está mirando ese escritorio. Espera a que termine.".into());
    }
    cola(&l)?;
    l.insert(
        f.id.clone(),
        nueva(f.clave(), HashSet::from([c.persona.id])),
    );
    anotar(
        c,
        &format!(
            "Guarda la foto de la plantilla «{}» desde «{}»",
            f.plantilla_nombre, f.nombre
        ),
    )?;
    let encargo = encargar(&f, Que::Mirar(Some(c.persona.id)));
    Ok(respuesta(c, &f, json!({"estado":"mirando"}), Some(encargo)))
}

/// Las diferencias de uno de los archivos que han salido.
fn archivo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let f = ficha(c)?;
    let ruta = c.datos["ruta"].as_str().unwrap_or_default().to_owned();
    let memoria = c.aula.cambiado.clone();
    let mut l = memoria.abrir();
    let puede = l
        .get(&f.id)
        .is_some_and(|e| e.clave == f.clave() && e.diffables.contains(&ruta));
    if !puede {
        return falta(OTRA_VEZ);
    }
    let Some(e) = l.get_mut(&f.id) else {
        return falta(OTRA_VEZ);
    };
    match e.archivos.get(&ruta) {
        Some(None) => {
            return Ok(respuesta(c, &f, json!({"estado":"mirando"}), None));
        }
        Some(Some(Ok(v))) => {
            let v = v.clone();
            if e.vistos.insert(c.persona.id) {
                mirado(c, &f, "Mira qué ha cambiado")?;
            }
            return Ok(respuesta(c, &f, v, None));
        }
        // Un fallo se cuenta una vez; la siguiente se vuelve a intentar.
        Some(Some(Err(m))) => {
            let v = json!({"estado":"fallo","error":m});
            e.archivos.remove(&ruta);
            return Ok(respuesta(c, &f, v, None));
        }
        None => {}
    }
    if !en_marcha(c, &f)? {
        return conflicto(PARADO.into());
    }
    cola(&l)?;
    let antes = guardada(c.bd, &f.plantilla, f.version)?
        .and_then(|mut x| x.contenidos.remove(&ruta))
        .unwrap_or_default();
    if let Some(e) = l.get_mut(&f.id) {
        e.archivos.insert(ruta.clone(), None);
    }
    mirado(c, &f, &format!("Mira los cambios de {ruta}"))?;
    let encargo = encargar(&f, Que::Archivo { ruta, antes });
    Ok(respuesta(c, &f, json!({"estado":"mirando"}), Some(encargo)))
}

fn guardada(bd: &Connection, plantilla: &str, version: i64) -> Result<Option<Foto>, Error> {
    let datos: Option<Vec<u8>> = bd
        .query_row(
            "SELECT datos FROM foto_plantilla WHERE plantilla=? AND version=?",
            params![plantilla, version],
            |r| r.get(0),
        )
        .optional()?;
    let Some(datos) = datos else {
        return Ok(None);
    };
    let mut claro = vec![];
    zstd::stream::read::Decoder::new(&datos[..])?
        .take(32 << 20)
        .read_to_end(&mut claro)?;
    Ok(Some(serde_json::from_slice(&claro)?))
}

/// Lo que haya que preguntar se pregunta aparte: la petición ya se ha contestado.
pub(super) fn pedir(portal: &Arc<PortalSolo>, mut r: Respuesta) -> Respuesta {
    if let Some(x) = r.extensions_mut().remove::<Encargo>() {
        let portal = portal.clone();
        tokio::spawn(async move { portal.cambiado(x).await });
    }
    r
}

impl PortalSolo {
    async fn cambiado(self: Arc<Self>, x: Encargo) {
        let Ok(memoria) = self.estado().map(|e| e.aula.cambiado.clone()) else {
            return;
        };
        let turno = memoria.turnos.clone().acquire_owned().await;
        let p = self.clone();
        let y = x.clone();
        let hecho = tokio::task::spawn_blocking(move || p.preguntar_cambios(&y)).await;
        drop(turno);
        let hecho = hecho.unwrap_or_else(|_| Err("El portal ha fallado.".into()));
        let mut l = memoria.abrir();
        let Some(e) = l.get_mut(&x.id).filter(|e| e.clave == x.clave) else {
            return;
        };
        e.desde = Instant::now();
        match (&x.que, hecho) {
            (Que::Mirar(_), Ok(h)) => {
                e.clave = h.clave.unwrap_or_else(|| x.clave.clone());
                e.diffables = h.diffables;
                e.res = Some(Ok(h.dato));
            }
            (Que::Mirar(_), Err(m)) => e.res = Some(Err(m)),
            (Que::Archivo { ruta, .. }, h) => {
                e.archivos.insert(ruta.clone(), Some(h.map(|h| h.dato)));
            }
        }
    }

    /// Bloquea: habla con el escritorio sin retener la base.
    fn preguntar_cambios(&self, x: &Encargo) -> Result<Hecho, String> {
        let mal = |e: Error| {
            eprintln!("No se ha podido mirar qué ha cambiado: {e}");
            "No se ha podido mirar. Inténtalo de nuevo.".to_owned()
        };
        let canal = self.puente.agente(&x.uuid).map_err(|_| mudo())?;
        let sigue = AtomicBool::new(false);
        let mut invitado = Invitado::nuevo(canal, false, &sigue);
        let quien = match &x.que {
            Que::Archivo { ruta, antes } => {
                return diferencias(&mut invitado, ruta, antes);
            }
            Que::Mirar(quien) => *quien,
        };
        let desde = (x.creado as i64 - 5).to_string();
        let ahora = inventario(&mut invitado, &desde)?;
        let mut clave = None;
        let foto = match quien {
            Some(persona) => {
                let mut foto = ahora.clone();
                foto.contenidos = contenidos(&mut invitado)?;
                let cuando = self.guardar_foto(x, persona, &foto).map_err(mal)?;
                clave = Some(format!(
                    "{}|{cuando}",
                    x.clave.rsplit_once('|').map_or("", |c| c.0)
                ));
                Some(foto)
            }
            None => {
                let estado = self.estado().map_err(mal)?;
                guardada(&estado.bd.0, &x.plantilla, x.version).map_err(mal)?
            }
        };
        let (mut dato, diffables) = comparar::informe(foto.as_ref(), &ahora, x.creado);
        dato["estado"] = json!("hecho");
        dato["cuando"] = json!(segundos().map_err(mal)?);
        Ok(Hecho {
            dato,
            diffables,
            clave,
        })
    }

    fn guardar_foto(&self, x: &Encargo, persona: i64, foto: &Foto) -> Result<f64, Error> {
        let claro = serde_json::to_vec(foto)?;
        let datos = zstd::encode_all(&claro[..], 9)?;
        let cuando = segundos()?;
        self.estado()?.bd.a_la_vez(|bd| {
            bd.execute(
                "INSERT INTO foto_plantilla(plantilla,version,cuando,persona,datos) VALUES(?,?,?,?,?)
                 ON CONFLICT(plantilla,version) DO UPDATE SET cuando=excluded.cuando,persona=excluded.persona,datos=excluded.datos",
                params![x.plantilla, x.version, cuando, persona, datos],
            )?;
            Ok(())
        })?;
        Ok(cuando)
    }
}

struct Hecho {
    dato: Value,
    diffables: BTreeSet<String>,
    /// La nueva, si se ha guardado una foto.
    clave: Option<String>,
}

fn mudo() -> String {
    "El escritorio no responde. Comprueba que está arrancado del todo y que tiene el agente.".into()
}

/// Lo que da un guion, o nada si ese sistema no lo tiene o ha tardado demasiado.
fn preguntar(x: &mut Invitado<'_>, guion: &'static str, args: &[&str], s: f64) -> Option<Vec<u8>> {
    x.mirar(guion, args, s)
        .ok()
        .filter(|(codigo, _)| *codigo == 0)
        .map(|(_, sale)| sale)
}

fn inventario(x: &mut Invitado<'_>, desde: &str) -> Result<Foto, String> {
    // Lo primero es lo que no puede fallar: si no contesta, no se sigue esperando.
    let cuentas = match x.mirar(CUENTAS, &[], 20.) {
        Ok((0, sale)) => sale,
        Err(Falla::Mudo(_)) => return Err(mudo()),
        _ => return Err("El escritorio ha contestado algo que no se entiende.".into()),
    };
    let fin = Instant::now() + plazo(240.);
    let mut f = Foto {
        cuentas: Some(comparar::cuentas(&String::from_utf8_lossy(&cuentas))),
        ..Foto::default()
    };
    let mut cortadas = BTreeSet::new();
    let mut lista = |guion, args: &[&str], s, nombre: &str, tope: usize| {
        if Instant::now() > fin {
            return None;
        }
        let sale = preguntar(x, guion, args, s)?;
        if sale.len() >= tope {
            cortadas.insert(nombre.to_owned());
        }
        Some(sale)
    };
    let texto = |s: Vec<u8>| String::from_utf8_lossy(&s).into_owned();
    f.paquetes = lista(PAQUETES, &[], 40., "paquetes", 400_000)
        .map(|s| comparar::paquetes(&texto(s)))
        .filter(|l| !l.is_empty());
    f.manuales =
        lista(MANUALES, &[], 40., "paquetes", 100_000).map(|s| comparar::manuales(&texto(s)));
    f.servicios =
        lista(SERVICIOS, &[], 30., "servicios", 50_000).map(|s| comparar::servicios(&texto(s)));
    f.sistema = lista(SISTEMA, &[], 60., "sistema", 450_000).map(|s| comparar::archivos(&s));
    f.personales =
        lista(PERSONALES, &[desde], 60., "personales", 450_000).map(|s| comparar::archivos(&s));
    f.huellas = lista(HUELLAS, &[], 60., "huellas", 450_000).map(|s| comparar::huellas(&s));
    f.verificados = lista(VERIFICAR, &[], 100., "programas", 200_000)
        .and_then(|s| comparar::verificados(&texto(s)));
    f.cortadas = cortadas;
    Ok(f)
}

/// La configuración de la referencia, en tandas y con tope.
fn contenidos(x: &mut Invitado<'_>) -> Result<BTreeMap<String, String>, String> {
    let (mut res, mut desde, mut total) = (BTreeMap::new(), 1u32, 0);
    for _ in 0..8 {
        let sale = preguntar(x, CONTENIDOS, &[&desde.to_string()], 90.)
            .ok_or("No se ha podido leer la configuración: la foto no se ha guardado.")?;
        let mut trozos = sale.split(|b| *b == 0);
        let mut sigue = None;
        while let Some(ruta) = trozos.next() {
            let Ok(ruta) = std::str::from_utf8(ruta) else {
                trozos.next();
                continue;
            };
            if let Some(n) = ruta.strip_prefix("MAS ") {
                sigue = n.parse::<u32>().ok().filter(|n| *n > desde);
                break;
            }
            let dentro = trozos
                .next()
                .and_then(|b| std::str::from_utf8(b).ok())
                .and_then(invitado::de_base64)
                .filter(|d| d.len() <= MAX_ARCHIVO);
            let Some(dentro) = dentro else { continue };
            if !comparar::ruta_vale(ruta)
                || !ruta.starts_with("/etc/")
                || comparar::secreto(ruta)
                || comparar::ruido(ruta)
                || dentro.windows(11).any(|w| w == b"PRIVATE KEY")
            {
                continue;
            }
            total += dentro.len();
            if total > MAX_CONTENIDOS {
                return Ok(res);
            }
            res.insert(
                ruta.to_owned(),
                String::from_utf8_lossy(&dentro).into_owned(),
            );
        }
        match sigue {
            Some(n) => desde = n,
            None => break,
        }
    }
    Ok(res)
}

fn diferencias(x: &mut Invitado<'_>, ruta: &str, antes: &str) -> Result<Hecho, String> {
    if comparar::secreto(ruta) {
        return Err("Ese archivo no se enseña.".into());
    }
    let sale = match x.mirar(ARCHIVO, &[ruta], 20.) {
        Ok((0, sale)) => sale,
        Ok(_) => {
            return Err("Ya no es un archivo que se pueda leer: se ha borrado, es un enlace o no lo puede leer cualquiera.".into());
        }
        Err(_) => return Err(mudo()),
    };
    if sale.len() > MAX_ARCHIVO {
        return Err("Es demasiado grande para enseñarlo aquí.".into());
    }
    let ahora = std::str::from_utf8(&sale).map_err(|_| "No es un archivo de texto.")?;
    let lineas = comparar::diferencias(ruta, antes, ahora)?;
    Ok(Hecho {
        dato: json!({"estado":"hecho","lineas":lineas}),
        diffables: BTreeSet::new(),
        clave: None,
    })
}
