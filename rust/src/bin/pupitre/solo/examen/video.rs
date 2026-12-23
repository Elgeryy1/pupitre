//! La grabación de la pantalla durante un examen: cuándo se graba, quién la ve, cuánto dura guardada y cuánto ocupa.
//! Los archivos van en `videos` (carpeta 0700, archivos 0600, nombres al azar) y nunca salen con su nombre:
//! quien puede verlos recibe un pase para esa vez.
use super::{
    ciclo::Clave,
    gestion::{Examen, el_examen, fecha, opcional},
    grabadora::{self, Orden},
    *,
};
use hyper::HeaderMap;
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};
use recursos::{Fallo, Res, conflicto, falta, mal};
use sesion::consultas::filas;
use std::{
    collections::{BTreeMap, HashSet},
    path::PathBuf,
    sync::MutexGuard,
};
use tokio::sync::watch;

const GIB: f64 = (1u64 << 30) as f64;
const LIBRE: f64 = 5. * GIB;
const MAX_DIAS: i64 = 90;
const MAX_TOPE: i64 = 500;
const MAX_JUNTAS: i64 = 200;
/// MB que se dejan libres: cada grabación gasta memoria, y sin ella se caen los escritorios.
const RAM_LIBRE: i64 = 1024;
/// Segundos que vale abrir una grabación.
const PASE: f64 = 4. * 3600.;
const CORTADA: &str = "Se cortó la grabación";
const DIA: f64 = 86400.;

/// `tope`, en GB entre todas; `juntas`, pantallas a la vez.
#[derive(Clone, Copy)]
pub(super) struct Ajustes {
    pub dias: i64,
    tope: i64,
    fps: i64,
    juntas: i64,
}
impl Ajustes {
    pub fn leer(bd: &Connection) -> Result<Self, Error> {
        let v = sesion::ajuste(bd, "examen_video")?;
        let n = |k: &str, normal| v[k].as_i64().unwrap_or(normal);
        Ok(Self {
            dias: n("dias", 30),
            tope: n("tope", 20),
            fps: n("fps", 1),
            juntas: n("juntas", 32),
        })
    }
    fn json(self) -> Value {
        json!({"dias":self.dias,"tope":self.tope,"fps":self.fps,"juntas":self.juntas})
    }
    /// Medido con alguien que trabaja sin parar; con pausas es bastante menos.
    fn mb_hora(self) -> f64 {
        if self.fps == 1 { 40. } else { 55. }
    }
}

pub(super) struct Activa {
    orden: watch::Sender<Orden>,
    pub fps: f64,
    pub graba: bool,
}
struct Pase {
    persona: i64,
    examen: String,
    escritorio: String,
    hasta: f64,
}
#[derive(Default)]
pub(super) struct Marcha {
    pub activas: HashMap<Clave, Activa>,
    /// Desde cuándo no se graba, y por qué.
    caidas: HashMap<Clave, (f64, String)>,
    espera: HashMap<Clave, Instant>,
    pases: HashMap<String, Pase>,
    temporales: HashSet<String>,
    vuelta: u64,
    lleno: String,
}
/// Lo que se está grabando. Es lo mismo en todas las copias del aula.
#[derive(Default)]
pub struct Videos {
    datos: PathBuf,
    puede: bool,
    marcha: Mutex<Marcha>,
    descargando: Mutex<()>,
}
impl Videos {
    pub(super) fn abrir(datos: &Path) -> Result<Self, Error> {
        use std::os::unix::fs::PermissionsExt;
        let v = Self {
            datos: datos.into(),
            puede: grabadora::disponible(),
            ..Default::default()
        };
        binario::crear_carpeta(&v.carpeta())?;
        std::fs::set_permissions(v.carpeta(), std::fs::Permissions::from_mode(0o700))?;
        Ok(v)
    }
    pub(super) fn puede(&self) -> bool {
        self.puede
    }
    pub(super) fn carpeta(&self) -> PathBuf {
        self.datos.join("videos")
    }
    pub(super) fn marcha(&self) -> Result<MutexGuard<'_, Marcha>, Error> {
        Ok(self
            .marcha
            .lock()
            .map_err(|_| "Fallo al mirar las grabaciones.")?)
    }
    fn usado(&self, bd: &Connection) -> Result<f64, Error> {
        let mut n: f64 = bd.query_row(
            "SELECT CAST(coalesce(sum(bytes),0) AS REAL) FROM examen_videos",
            [],
            |f| f.get(0),
        )?;
        let mut abiertos = bd.prepare("SELECT archivo FROM examen_videos WHERE cerrado=0")?;
        for f in abiertos.query_map([], |f| f.get::<_, String>(0))? {
            n += self
                .carpeta()
                .join(f?)
                .metadata()
                .map_or(0., |m| m.len() as f64);
        }
        Ok(n)
    }
    fn libre(&self) -> Result<f64, Error> {
        Ok(binario::libre(&self.datos)? as f64)
    }
    /// Por qué no caben esos bytes más, si no caben.
    fn sin_sitio(&self, bd: &Connection, hacen_falta: f64) -> Result<String, Error> {
        let tope = Ajustes::leer(bd)?.tope;
        Ok(if self.usado(bd)? + hacen_falta > tope as f64 * GIB {
            format!("Se ha llegado al límite de {tope} GB para grabaciones.")
        } else if self.libre()? - hacen_falta < LIBRE {
            "Queda poco disco en el servidor.".into()
        } else {
            String::new()
        })
    }
}

/// Por qué no se podrá grabar a todos, si se sabe ya.
pub(super) fn no_cabra(
    bd: &Connection,
    v: &Videos,
    minutos: i64,
    extra: &BTreeMap<i64, i64>,
    n: usize,
) -> Result<String, Error> {
    let a = Ajustes::leer(bd)?;
    if n as i64 > a.juntas {
        let cuantas = match a.juntas {
            1 => "grabará 1 persona".to_owned(),
            j => format!("grabarán {j} personas"),
        };
        return Ok(format!(
            "Solo se {cuantas} de {n}: es el límite de pantallas a la vez. Las demás harán el examen igual. Pide a quien administra el portal que lo suba."
        ));
    }
    let minutos = n as i64 * minutos + extra.values().sum::<i64>();
    let b = minutos as f64 / 60. * a.mb_hora() * 1e6;
    let por = v.sin_sitio(bd, b)?;
    Ok(if por.is_empty() {
        por
    } else {
        format!(
            "La grabación puede cortarse: necesita unos {:.1} GB. {por} Borra grabaciones antiguas o pide más sitio a quien administra el portal.",
            b / 1e9
        )
    })
}

/// La ve quien puso el examen y quien está por encima. Otro docente del mismo grupo lleva el examen, pero no ve las pantallas grabadas.
pub(super) fn ve(bd: &Connection, p: &Persona, x: &Examen) -> Result<bool, Error> {
    Ok(x.autor == Some(p.id) || p.al_menos(Rol::Gestor) && x.gobierna(bd, p)?)
}

/// Cómo va la grabación de cada escritorio, para el panel.
pub(super) fn panel(
    bd: &Connection,
    v: &Videos,
    x: &Examen,
) -> Result<HashMap<String, Value>, Error> {
    let mut res = HashMap::new();
    if !x.grabar {
        return Ok(res);
    }
    let a = Ajustes::leer(bd)?;
    let marcha = v.marcha()?;
    for u in filas(
        bd,
        "SELECT u.escritorio,u.fase,coalesce(u.visto,0)<>0 visto,u.conservar,u.conserva,e.estado,
        (SELECT max(hasta) FROM examen_videos v WHERE v.examen=u.examen AND v.escritorio=u.escritorio AND cerrado=1) hasta,
        (SELECT count(*) FROM examen_marcas m WHERE m.examen=u.examen AND m.escritorio=u.escritorio AND tipo='video' AND texto=?) cortes
        FROM examen_puestos u LEFT JOIN escritorios e ON e.id=u.escritorio WHERE u.examen=?",
        [CORTADA, &x.id],
    )? {
        let id = u["escritorio"].as_str().unwrap_or_default().to_owned();
        let k = (x.id.clone(), id.clone());
        let borra = match u["hasta"].as_f64() {
            Some(h) if u["conservar"] == "" => {
                (h / 3600.).round_ties_even() as i64 * 3600 + a.dias * 86400
            }
            _ => 0,
        };
        let mut f = json!({"hay":!u["hasta"].is_null(),"cortes":u["cortes"],"conservar":u["conservar"],"conserva":u["conserva"],"borra":borra});
        if u["fase"] == "dentro" {
            let (g, caida) = (marcha.activas.get(&k), marcha.caidas.get(&k));
            f["va"] = json!(if caida.is_some() {
                "cortada"
            } else if u["visto"] == 0 {
                "espera"
            } else if g.is_some_and(|g| g.graba) {
                "graba"
            } else if !matches!(u["estado"].as_str(), Some("listo" | "arrancando")) {
                "apagado"
            } else {
                "empieza"
            });
            if let Some((desde, por)) = caida {
                f["desde"] = json!(desde);
                f["por"] = json!(por);
            }
            if let Some(g) = g.filter(|g| g.fps < a.fps as f64) {
                f["lento"] = json!(g.fps);
            }
        }
        res.insert(id, f);
    }
    Ok(res)
}

// Las rutas
struct Pedida {
    examen: Examen,
    escritorio: String,
    nombre: String,
    fase: String,
    visto: f64,
    cerrado: f64,
    conservar: String,
    conserva: String,
}
fn pedir(c: &Contexto<'_>) -> Res<Pedida> {
    let examen = el_examen(c, c.camino[1])?;
    if !ve(c.bd, c.persona, &examen)? {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Las grabaciones solo las ve quien puso el examen o quien administra el portal.".into(),
        ));
    }
    let u = filas(
        c.bd,
        "SELECT * FROM examen_puestos WHERE examen=? AND escritorio=?",
        [&examen.id, c.camino[3]],
    )?
    .pop();
    let Some(u) = u else {
        return falta("Esa persona no está en el examen.");
    };
    let texto = |k: &str| u[k].as_str().unwrap_or_default().to_owned();
    Ok(Pedida {
        escritorio: texto("escritorio"),
        nombre: texto("nombre"),
        fase: texto("fase"),
        visto: u["visto"].as_f64().unwrap_or(0.),
        cerrado: u["cerrado"].as_f64().unwrap_or(0.),
        conservar: texto("conservar"),
        conserva: texto("conserva"),
        examen,
    })
}
struct Trozo {
    id: i64,
    archivo: String,
    desde: f64,
    hasta: f64,
    bytes: i64,
    fps: f64,
    activo: String,
}
fn trozos(c: &Contexto<'_>, u: &Pedida) -> Res<Vec<Trozo>> {
    let carpeta = c.aula.examenes.video.carpeta();
    let mut l = c
        .bd
        .prepare("SELECT id,archivo,desde,hasta,bytes,fps,activo FROM examen_videos WHERE examen=? AND escritorio=? AND cerrado=1 ORDER BY desde")
        .map_err(Error::from)?
        .query_map([&u.examen.id, &u.escritorio], |f| {
            Ok(Trozo {
                id: f.get(0)?,
                archivo: f.get(1)?,
                desde: f.get(2)?,
                hasta: f.get(3)?,
                bytes: f.get(4)?,
                fps: f.get(5)?,
                activo: f.get(6)?,
            })
        })
        .and_then(|l| l.collect::<rusqlite::Result<Vec<_>>>())
        .map_err(Error::from)?;
    l.retain(|f| carpeta.join(&f.archivo).is_file());
    if l.is_empty() {
        return falta("No hay grabación de esta persona.");
    }
    Ok(l)
}

/// La grabación de una persona: trozos, momentos con cambios y marcas. Cada vez que se pide queda en Actividad.
pub(super) fn ficha(c: &mut Contexto<'_>) -> Res<Cambio> {
    let u = pedir(c)?;
    let l = trozos(c, &u)?;
    let (primero, ultimo) = (&l[0], &l[l.len() - 1]);
    let dentro = u.fase == "dentro";
    let mut hasta = ultimo.hasta;
    if !dentro {
        let fin = if u.cerrado == 0. { c.ahora } else { u.cerrado };
        hasta = hasta.max(fin.min(c.ahora));
    }
    let visto = if u.visto == 0. {
        primero.desde
    } else {
        u.visto
    };
    let marcas = filas(
        c.bd,
        "SELECT cuando,tipo,texto FROM examen_marcas WHERE examen=? AND escritorio=? ORDER BY cuando",
        [&u.examen.id, &u.escritorio],
    )?;
    let partes = l
        .iter()
        .map(|f| {
            let activo: Value = serde_json::from_str(&f.activo)?;
            Ok(json!({"n":f.id,"desde":f.desde,"hasta":f.hasta,"fps":f.fps,"activo":activo}))
        })
        .collect::<Result<Vec<_>, Error>>()?;
    let pase = format!("{:032x}", rand::random::<u128>());
    c.aula.examenes.video.marcha()?.pases.insert(
        pase.clone(),
        Pase {
            persona: c.persona.id,
            examen: u.examen.id.clone(),
            escritorio: u.escritorio.clone(),
            hasta: c.ahora + PASE,
        },
    );
    Ok(Cambio::json(
        StatusCode::OK,
        json!({
            "pase":pase,"titulo":u.examen.titulo,"nombre":u.nombre,"desde":visto.min(primero.desde),"hasta":hasta,"en_marcha":dentro,
            "conservar":u.conservar,"conserva":u.conserva,"dias":Ajustes::leer(c.bd)?.dias,"bytes":l.iter().map(|f| f.bytes).sum::<i64>(),
            "trozos":partes,"marcas":marcas,
        }),
        Some(format!(
            "Ve la grabación de {} en el examen «{}»",
            u.nombre, u.examen.titulo
        )),
    ))
}

pub(super) fn es_pase(s: &str) -> bool {
    s.bytes()
        .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'-'))
}
pub(super) fn es_numero(s: &str) -> bool {
    s.bytes().all(|b| b.is_ascii_digit())
}

/// Lo que se envía cuando ya se ha soltado la base.
#[derive(Clone)]
enum Envio {
    Trozo(PathBuf),
    Unido {
        video: Arc<Videos>,
        /// Cada archivo y los segundos que hay hasta el siguiente.
        partes: Vec<(String, f64)>,
        nombre: String,
    },
}
fn enviar(e: Envio, registro: Option<String>) -> Cambio {
    let mut c = Cambio::json(StatusCode::OK, Value::Null, registro);
    c.respuesta.extensions_mut().insert(e);
    c
}

/// Un trozo de vídeo, con el pase que da la ficha.
pub(super) fn trozo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let video = c.aula.examenes.video.clone();
    let (examen, escritorio) = match video.marcha()?.pases.get(c.camino[2]) {
        Some(k) if k.persona == c.persona.id && k.hasta >= c.ahora => {
            (k.examen.clone(), k.escritorio.clone())
        }
        _ => return falta("Vuelve a abrir la grabación."),
    };
    if let Ok(n) = c.camino[3].parse::<i64>()
        && let Some(x) = Examen::leer(c.bd, &examen)?
        && ve(c.bd, c.persona, &x)?
        && let Some(f) = filas(
            c.bd,
            "SELECT archivo FROM examen_videos WHERE id=? AND examen=? AND escritorio=? AND cerrado=1",
            params![n, examen, escritorio],
        )?
        .pop()
    {
        let ruta = video
            .carpeta()
            .join(f["archivo"].as_str().unwrap_or_default());
        if ruta.is_file() {
            return Ok(enviar(Envio::Trozo(ruta), None));
        }
    }
    falta("Ese trozo ya no está.")
}

/// Todo en un solo vídeo. Los huecos se quedan con la última imagen.
pub(super) fn descarga(c: &mut Contexto<'_>) -> Res<Cambio> {
    let u = pedir(c)?;
    let l = trozos(c, &u)?;
    let video = c.aula.examenes.video.clone();
    let bytes: i64 = l.iter().map(|f| f.bytes).sum();
    if !video.sin_sitio(c.bd, bytes as f64)?.is_empty() {
        return conflicto("No hay sitio en el servidor para preparar la descarga.".into());
    }
    let hasta = |n: usize| l.get(n + 1).map_or(l[n].hasta, |f| f.desde);
    let partes = l
        .iter()
        .enumerate()
        .map(|(n, f)| (f.archivo.clone(), (hasta(n) - f.desde).max(0.1)))
        .collect();
    let titulo = &u.examen.titulo;
    let nombre: String = format!("{titulo} - {}", u.nombre)
        .chars()
        .filter(|c| c.is_alphanumeric() || matches!(c, '_' | ' ' | '.' | '-'))
        .collect();
    let nombre = match nombre.trim() {
        "" => "examen",
        s => s,
    };
    let nombre = nombre.to_owned();
    Ok(enviar(
        Envio::Unido {
            video,
            partes,
            nombre,
        },
        Some(format!(
            "Descarga la grabación de {} en el examen «{titulo}»",
            u.nombre
        )),
    ))
}

/// `conservar`: el motivo, vacío para dejar de conservarla. O `borrar: true`.
pub(super) fn cambiar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let u = pedir(c)?;
    let (titulo, nombre, clave) = (&u.examen.titulo, &u.nombre, [&u.examen.id, &u.escritorio]);
    let poner = |motivo: &str, quien: &str| -> Result<(), Error> {
        c.bd.execute(
            "UPDATE examen_puestos SET conservar=?,conserva=? WHERE examen=? AND escritorio=?",
            [motivo, quien, clave[0], clave[1]],
        )?;
        Ok(())
    };
    if c.datos["borrar"] == true {
        if u.fase == "dentro" {
            return conflicto("Todavía se está grabando. Espera a que acabe.".into());
        }
        // Los archivos se quitan cuando esto ya está guardado.
        c.bd.execute(
            "DELETE FROM examen_videos WHERE examen=? AND escritorio=?",
            clave,
        )
        .map_err(Error::from)?;
        poner("", "")?;
        return Ok(Cambio::bien(&format!(
            "Borra la grabación de {nombre} en el examen «{titulo}»"
        )));
    }
    let Some(motivo) = c.datos["conservar"].as_str() else {
        return mal("Falta qué hacer.");
    };
    let motivo = opcional(motivo, "el motivo", 200)?;
    if motivo.is_empty() {
        poner("", "")?;
        return Ok(Cambio::bien(&format!(
            "Deja de conservar la grabación de {nombre} en el examen «{titulo}»"
        )));
    }
    let yo: String =
        c.bd.query_row(
            "SELECT nombre FROM personas WHERE id=?",
            [c.persona.id],
            |f| f.get(0),
        )
        .map_err(Error::from)?;
    poner(&motivo, &format!("{yo}, {}", fecha(c.ahora, "%d/%m/%Y")))?;
    Ok(Cambio::bien(&format!(
        "Conserva la grabación de {nombre} en el examen «{titulo}»: {motivo}"
    )))
}

pub(super) fn ver_ajustes(c: &mut Contexto<'_>) -> Res<Cambio> {
    let v = &c.aula.examenes.video;
    let mut res = Ajustes::leer(c.bd)?.json();
    res["usado"] = json!(v.usado(c.bd)? as i64);
    res["libre"] = json!(v.libre()? as i64);
    res["max_dias"] = json!(MAX_DIAS);
    res["max_juntas"] = json!(MAX_JUNTAS);
    res["puede"] = json!(v.puede);
    Ok(Cambio::json(StatusCode::OK, res, None))
}
pub(super) fn poner_ajustes(c: &mut Contexto<'_>) -> Res<Cambio> {
    let antes = Ajustes::leer(c.bd)?.json();
    let n = |k: &str| c.datos.get(k).unwrap_or(&antes[k]).as_i64();
    let bien = |n: Option<i64>, max| n.filter(|n| (1..=max).contains(n));
    let (Some(dias), Some(tope), Some(juntas), Some(fps)) = (
        bien(n("dias"), MAX_DIAS),
        bien(n("tope"), MAX_TOPE),
        bien(n("juntas"), MAX_JUNTAS),
        bien(n("fps"), 2),
    ) else {
        return mal(&format!(
            "Revisa los datos: de 1 a {MAX_DIAS} días, de 1 a {MAX_TOPE} GB, de 1 a {MAX_JUNTAS} pantallas a la vez, y 1 o 2 imágenes por segundo."
        ));
    };
    let x = Ajustes {
        dias,
        tope,
        fps,
        juntas,
    };
    c.bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES('examen_video',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        [x.json().to_string()],
    )
    .map_err(Error::from)?;
    Ok(Cambio::bien(&format!(
        "Grabaciones de exámenes: {dias} días, {tope} GB, {juntas} pantallas a la vez, {fps} por segundo"
    )))
}

/// El alumno confirma que ha leído que se graba su pantalla. Hasta entonces ni entra ni se graba.
pub(super) fn enterado(c: &mut Contexto<'_>) -> Res<Cambio> {
    let suplente =
        c.bd.prepare("SELECT 1 FROM suplencias WHERE huella=?")
            .and_then(|mut s| s.exists([c.huella]))
            .map_err(Error::from)?;
    let suyo =
        c.bd.prepare("SELECT 1 FROM escritorios WHERE id=? AND dueno=?")
            .and_then(|mut s| s.exists(params![c.camino[2], c.persona.id]))
            .map_err(Error::from)?;
    let x =
        dentro(c.bd, c.camino[2])?.filter(|x| suyo && !suplente && x.fase == "dentro" && x.grabar);
    let Some(x) = x else {
        return falta("Ese examen no está en marcha.");
    };
    let nuevo =
        c.bd.execute(
            "UPDATE examen_puestos SET visto=? WHERE examen=? AND escritorio=? AND visto IS NULL",
            params![c.ahora, x.examen, x.escritorio],
        )
        .map_err(Error::from)?;
    if nuevo == 0 {
        return aula::hecho(None);
    }
    marcar(
        c.bd,
        &x.examen,
        &x.escritorio,
        c.ahora,
        "entra",
        "Leyó el aviso y empezó",
    )?;
    aula::hecho(Some(format!(
        "Lee que el examen «{}» graba su pantalla",
        x.titulo
    )))
}

// Enviar los vídeos
/// Lo que hay que recordar de la petición para enviar después un vídeo.
pub(in crate::solo) fn pide(r: &Peticion) -> Option<(Method, HeaderMap)> {
    let camino = r.uri().path().strip_prefix("/api/examenes/")?;
    (matches!(*r.method(), Method::GET | Method::HEAD) && camino.contains("grabacion/"))
        .then(|| (r.method().clone(), r.headers().clone()))
}
/// Cambia la respuesta por el vídeo que lleva apuntado, si lleva alguno.
pub(in crate::solo) async fn servir(
    mut r: Respuesta,
    (metodo, cabeceras): (Method, HeaderMap),
) -> Respuesta {
    let mut res = match r.extensions_mut().remove::<Envio>() {
        None => return r,
        Some(Envio::Trozo(ruta)) => {
            let enviado = match tokio::fs::File::open(ruta).await {
                Ok(f) => crate::archivos::enviar(&metodo, &cabeceras, f, "video/webm").await,
                Err(e) => Err(e.into()),
            };
            enviado.unwrap_or_else(|_| error(StatusCode::NOT_FOUND, "Ese trozo ya no está."))
        }
        Some(Envio::Unido {
            video,
            partes,
            nombre,
        }) => {
            let unido = tokio::task::spawn_blocking(move || juntar(&video, &partes)).await;
            let Ok(Ok(f)) = unido else {
                eprintln!("No se ha podido preparar la descarga de una grabación.");
                return error(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "No se ha podido preparar el vídeo. Prueba otra vez.",
                );
            };
            // Se acaba de hacer: ni trozos ni comprobaciones de caché.
            let f = tokio::fs::File::from_std(f);
            let Ok(mut res) =
                crate::archivos::enviar(&metodo, &HeaderMap::new(), f, "video/webm").await
            else {
                return averia();
            };
            const DEJA: &AsciiSet = &NON_ALPHANUMERIC
                .remove(b'_')
                .remove(b'.')
                .remove(b'-')
                .remove(b'~');
            let como = format!(
                "attachment; filename*=UTF-8''{}.webm",
                utf8_percent_encode(&nombre, DEJA)
            );
            let h = res.headers_mut();
            for k in ["etag", "last-modified", "accept-ranges"] {
                h.remove(k);
            }
            if let Ok(v) = HeaderValue::from_str(&como) {
                h.insert("content-disposition", v);
            }
            res
        }
    };
    res.headers_mut()
        .insert("cache-control", HeaderValue::from_static("no-store"));
    res
}
/// Prepara un solo vídeo, de uno en uno. El archivo ya no tiene nombre cuando se devuelve: desaparece al cerrarlo.
fn juntar(video: &Videos, partes: &[(String, f64)]) -> Result<File, Error> {
    let _turno = video
        .descargando
        .lock()
        .map_err(|_| "Fallo al preparar una descarga.")?;
    let nombre = nombre_nuevo();
    let ruta = video.carpeta().join(&nombre);
    video.marcha()?.temporales.insert(nombre.clone());
    let hecho = grabadora::reservar(&ruta)
        .map_err(Error::from)
        .and_then(|()| grabadora::unir(&video.carpeta(), partes, &ruta))
        .and_then(|()| Ok(File::open(&ruta)?));
    let _ = std::fs::remove_file(&ruta);
    video.marcha()?.temporales.remove(&nombre);
    hecho
}
fn nombre_nuevo() -> String {
    format!(
        "{:032x}{:08x}.webm",
        rand::random::<u128>(),
        rand::random::<u32>()
    )
}

// Borrar
/// Lo que ha cumplido sus días y nadie conserva, y los archivos cuyo examen o cuenta ya no está.
pub(super) fn podar(bd: &mut Escritor, video: &Videos, ahora: f64) -> Result<(), Error> {
    bd.a_la_vez(|bd| {
        bd.execute(
            "DELETE FROM examen_videos WHERE cerrado=1 AND hasta<? AND EXISTS(SELECT 1 FROM examen_puestos u
            WHERE u.examen=examen_videos.examen AND u.escritorio=examen_videos.escritorio AND u.conservar='')",
            [ahora - Ajustes::leer(bd)?.dias as f64 * DIA],
        )?;
        Ok(())
    })?;
    let tallo = |s: &str| s.split('.').next().unwrap_or_default().to_owned();
    let mut de: HashSet<String> =
        bd.0.prepare("SELECT archivo FROM examen_videos")?
            .query_map([], |f| f.get::<_, String>(0))?
            .map(|s| s.map(|s| tallo(&s)))
            .collect::<rusqlite::Result<_>>()?;
    {
        let mut marcha = video.marcha()?;
        de.extend(marcha.temporales.iter().map(|s| tallo(s)));
        marcha.pases.retain(|_, p| p.hasta > ahora);
    }
    for f in std::fs::read_dir(video.carpeta())? {
        let f = f?;
        if !de.contains(&tallo(&f.file_name().to_string_lossy()))
            && std::fs::remove_file(f.path()).is_err()
        {
            eprintln!("No se ha podido borrar una grabación. Se reintenta en la próxima limpieza.");
        }
    }
    Ok(())
}

/// Los trozos a medias se recuperan hasta donde llegaron. Si no se puede, queda el hueco.
fn rehacer(portal: &PortalSolo, id: i64) -> Result<(), Error> {
    let (video, archivo) = {
        let estado = portal.estado()?;
        let f = filas(
            &estado.bd.0,
            "SELECT archivo FROM examen_videos WHERE id=?",
            [id],
        )?
        .pop();
        let Some(f) = f else { return Ok(()) };
        (
            estado.aula.examenes.video.clone(),
            f["archivo"].as_str().unwrap_or_default().to_owned(),
        )
    };
    let ruta = video.carpeta().join(archivo);
    let hecho = grabadora::reparar(&ruta);
    let mut estado = portal.estado()?;
    estado.bd.a_la_vez(|bd| {
        match &hecho {
            Ok((dura, activo)) => bd.execute(
                "UPDATE examen_videos SET hasta=desde+?,activo=?,bytes=?,cerrado=1 WHERE id=?",
                params![
                    dura,
                    json!(activo).to_string(),
                    ruta.metadata()?.len() as i64,
                    id
                ],
            )?,
            Err(_) => bd.execute("DELETE FROM examen_videos WHERE id=?", [id])?,
        };
        Ok(())
    })?;
    if hecho.is_err() {
        let _ = std::fs::remove_file(&ruta);
    }
    Ok(())
}
/// Lo que quedó a medias al caer el portal.
pub(super) fn recuperar(portal: &PortalSolo, sueltos: Vec<i64>) {
    for id in sueltos {
        if rehacer(portal, id).is_err() {
            eprintln!("No se ha podido recuperar un trozo de una grabación.");
        }
    }
}
pub(super) fn a_medias(bd: &Connection) -> Result<Vec<i64>, Error> {
    Ok(bd
        .prepare("SELECT id FROM examen_videos WHERE cerrado=0")?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<_>>()?)
}

// Grabar
/// Apunta un trozo que empieza. La fila va antes que el archivo: así no queda ninguno sin dueño.
pub(super) fn empieza(
    portal: &PortalSolo,
    k: &Clave,
    persona: i64,
    fps: f64,
) -> Result<(i64, f64, PathBuf), Error> {
    let mut estado = portal.estado()?;
    let Estado { bd, aula, .. } = &mut *estado;
    let video = aula.examenes.video.clone();
    let (desde, nombre) = (segundos()?, nombre_nuevo());
    let ruta = video.carpeta().join(&nombre);
    let id = bd.a_la_vez(|bd| {
        bd.execute(
            "INSERT INTO examen_videos(examen,escritorio,persona,archivo,desde,hasta,fps) VALUES(?1,?2,?3,?4,?5,?5,?6)",
            params![k.0, k.1, persona, nombre, desde, fps],
        )?;
        let id = bd.last_insert_rowid();
        // Si no se puede crear, se deshace.
        grabadora::reservar(&ruta)?;
        Ok(id)
    })?;
    let vuelve = {
        let mut marcha = video.marcha()?;
        if let Some(g) = marcha.activas.get_mut(k) {
            g.graba = true;
        }
        marcha.caidas.remove(k).is_some()
    };
    if vuelve {
        bd.a_la_vez(|bd| marcar(bd, &k.0, &k.1, desde, "video", "Vuelve la grabación"))?;
    }
    Ok((id, desde, ruta))
}
/// Da por cerrado un trozo. `bien`: el programa que graba ha terminado como debía.
pub(super) fn acaba(
    portal: &PortalSolo,
    id: i64,
    ruta: &Path,
    (hasta, fps, activo): (f64, f64, &[i64]),
    bien: bool,
) -> Result<(), Error> {
    let bytes = ruta.metadata().map_or(0, |m| m.len() as i64);
    let n = portal.estado()?.bd.a_la_vez(|bd| {
        Ok(bd.execute(
            "UPDATE examen_videos SET hasta=?,bytes=?,fps=?,activo=?,cerrado=? WHERE id=?",
            params![hasta, bytes, fps, json!(activo).to_string(), bien, id],
        )?)
    })?;
    if n == 0 {
        // Se ha borrado el examen o la cuenta mientras se grababa.
        let _ = std::fs::remove_file(ruta);
    } else if !bien {
        return rehacer(portal, id);
    }
    Ok(())
}
/// Ha dejado de grabarse. Si no tocaba, queda apuntado y se vuelve a intentar.
pub(super) fn termina(portal: &PortalSolo, k: &Clave, fallo: Option<&str>) -> Result<(), Error> {
    let mut estado = portal.estado()?;
    let Estado { bd, aula, .. } = &mut *estado;
    let video = aula.examenes.video.clone();
    {
        let mut marcha = video.marcha()?;
        marcha.activas.remove(k);
        marcha
            .espera
            .insert(k.clone(), Instant::now() + Duration::from_secs(4));
    }
    let ahora = segundos()?;
    let sigue = bd
        .0
        .prepare("SELECT 1 FROM examen_puestos u JOIN escritorios e ON e.id=u.escritorio WHERE u.examen=? AND u.escritorio=? AND u.fase='dentro' AND u.fin>? AND e.estado='listo'")?
        .exists(params![k.0, k.1, ahora])?;
    match fallo {
        Some(por) if sigue => cae(bd, &video, k, por, ahora),
        _ => Ok(()),
    }
}
fn cae(bd: &mut Escritor, v: &Videos, k: &Clave, por: &str, ahora: f64) -> Result<(), Error> {
    let nueva = {
        let caidas = &mut v.marcha()?.caidas;
        let nueva = !caidas.contains_key(k);
        if nueva {
            caidas.insert(k.clone(), (ahora, por.to_owned()));
        }
        nueva
    };
    if nueva {
        bd.a_la_vez(|bd| marcar(bd, &k.0, &k.1, ahora, "video", CORTADA))?;
    }
    Ok(())
}

struct Quiere {
    persona: i64,
    fin: f64,
    estado: String,
    uuid: String,
}
/// Se graba a quien está haciendo el examen, ha leído el aviso y tiene el escritorio en marcha.
/// `ritmo`: es la vuelta de cada dos segundos, que también mira el sitio y limpia de vez en cuando.
pub(super) fn vuelta(
    portal: &Arc<PortalSolo>,
    estado: &mut Estado,
    ritmo: bool,
) -> Result<(), Error> {
    let Estado { bd, aula, .. } = estado;
    let video = aula.examenes.video.clone();
    let (ahora, a) = (segundos()?, Ajustes::leer(&bd.0)?);
    let quieren = bd
        .0
        .prepare("SELECT u.examen,u.escritorio,u.persona,u.fin,coalesce(e.estado,''),coalesce(e.uuid,'') FROM examen_puestos u JOIN examenes x ON x.id=u.examen
            LEFT JOIN escritorios e ON e.id=u.escritorio WHERE u.fase='dentro' AND x.grabar=1 AND coalesce(u.visto,0)<>0")?
        .query_map([], |f| {
            Ok((
                (f.get(0)?, f.get(1)?),
                Quiere {
                    persona: f.get(2)?,
                    fin: f.get(3)?,
                    estado: f.get(4)?,
                    uuid: f.get(5)?,
                },
            ))
        })?
        .collect::<rusqlite::Result<HashMap<Clave, Quiere>>>()?;
    let mut limpia = false;
    let mut caen: Vec<(Clave, String)> = vec![];
    let lleno = if quieren.is_empty() {
        None
    } else {
        Some(video.sin_sitio(&bd.0, 0.)?)
    };
    {
        let mut marcha = video.marcha()?;
        if ritmo {
            marcha.vuelta += 1;
            limpia = marcha.vuelta % 15 == 5;
        }
        if let Some(lleno) = lleno {
            marcha.lleno = lleno;
        }
        let Marcha {
            activas,
            caidas,
            espera,
            lleno,
            ..
        } = &mut *marcha;
        for (k, g) in activas.iter() {
            let q = quieren.get(k);
            let nueva = Orden {
                fuera: q.is_none() || !lleno.is_empty(),
                limite: q.map_or(ahora, |q| q.fin),
            };
            g.orden.send_if_modified(|o| {
                let otra = *o != nueva && !o.fuera;
                if otra {
                    *o = nueva;
                }
                otra
            });
            if q.is_some() && !lleno.is_empty() {
                caen.push((k.clone(), lleno.clone()));
            }
        }
        caidas.retain(|k, _| quieren.contains_key(k));
        espera.retain(|_, t| *t > Instant::now());
        for (k, q) in &quieren {
            if activas.contains_key(k) || espera.contains_key(k) && lleno.is_empty() {
                continue;
            }
            let por = if !matches!(q.estado.as_str(), "listo" | "arrancando") {
                // Apagado no es un fallo: se ve en el panel y queda la marca.
                caidas.remove(k);
                continue;
            } else if !lleno.is_empty() {
                lleno.clone()
            } else if !video.puede {
                "Falta ffmpeg en el servidor.".into()
            } else if activas.len() as i64 >= a.juntas {
                let cuantas = match a.juntas {
                    1 => "graba 1 pantalla".to_owned(),
                    j => format!("graban {j} pantallas"),
                };
                format!("Ya se {cuantas} a la vez, que es el límite.")
            } else if encendido::libre()? < RAM_LIBRE {
                "Queda poca memoria en el servidor.".into()
            } else {
                let (orden, recibe) = watch::channel(Orden {
                    fuera: false,
                    limite: q.fin,
                });
                let fps = a.fps as f64;
                activas.insert(
                    k.clone(),
                    Activa {
                        orden,
                        fps,
                        graba: false,
                    },
                );
                grabadora::empezar(
                    portal,
                    video.clone(),
                    k.clone(),
                    q.persona,
                    q.uuid.clone(),
                    fps,
                    recibe,
                );
                continue;
            };
            caen.push((k.clone(), por));
        }
    }
    for (k, por) in caen {
        cae(bd, &video, &k, &por, ahora)?;
    }
    if limpia {
        podar(bd, &video, ahora)?;
    }
    Ok(())
}
