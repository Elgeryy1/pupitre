//! Capturas para Wireshark de las redes de prácticas. Las escribe el conmutador; aquí se decide quién puede
//! y se sirven. Solo se guardan en memoria y en «tramas»: al reiniciar el portal no queda ninguna.
use super::*;
use rusqlite::OptionalExtension;
use serde::Serialize;
use std::{
    collections::{BTreeMap, HashMap},
    io::Read,
    path::PathBuf,
    sync::Arc,
};
mod tramas;

const SEGUNDOS: f64 = 600.;
const OCTETOS: u64 = 20 << 20;
/// En marcha: en todo el servidor y de una misma persona.
const A_LA_VEZ: usize = 4;
const A_LA_VEZ_SUYAS: usize = 2;
/// Acabadas: cuánto se guardan y cuántas como mucho.
const GUARDA: f64 = 4. * 3600.;
const DE_CADA: usize = 3;
const EN_TOTAL: usize = 12;
/// Las últimas que se enseñan en la web.
const FILAS: usize = 100;
const AJENA: &str =
    "En esta red hay máquinas de otras personas: solo la puede capturar quien la gobierna.";
const EXAMEN: &str = "Durante un examen no se puede capturar el tráfico.";

/// Tramas, perdidas, octetos y por qué ha parado, según el conmutador.
pub(super) type Contado = Arc<Mutex<HashMap<String, (u64, u64, u64, String)>>>;

/// Lo que se le manda al conmutador por cada una en marcha.
#[derive(Serialize)]
pub(super) struct Pedida {
    id: String,
    red: i64,
    archivo: String,
    hasta: f64,
    octetos: u64,
    nombres: BTreeMap<u16, String>,
}

#[derive(Clone, Serialize)]
struct Captura {
    id: String,
    #[serde(skip)]
    persona: i64,
    por: String,
    red: i64,
    red_nombre: String,
    desde: f64,
    hasta: f64,
    /// Cuándo paró. Sin ella, sigue en marcha.
    acabada: Option<f64>,
    motivo: String,
    /// La empezó quien gobierna la red: puede llevar tráfico de máquinas ajenas.
    #[serde(skip)]
    gobierno: bool,
    tramas: u64,
    perdidas: u64,
    octetos: u64,
}

#[derive(Default)]
pub(super) struct Capturas {
    carpeta: PathBuf,
    lista: Vec<Captura>,
    pub contado: Contado,
    /// Ha cambiado lo que hay que mandar al conmutador.
    pub tocada: bool,
}

#[derive(PartialEq)]
enum Permiso {
    Gobierna,
    /// Todas las máquinas conectadas son suyas.
    Suya,
    Ajena,
    Examen,
    /// Ni es suya ni la gobierna: como si no existiera.
    Nada,
}

fn en_examen(bd: &Connection, p: &Persona, red: i64) -> rusqlite::Result<bool> {
    Ok(!p.al_menos(Rol::Docente)
        && bd
            .prepare("SELECT 1 FROM examen_puestos WHERE fase<>'hecho' AND (persona=? OR escritorio IN(SELECT escritorio FROM tarjetas WHERE red=?))")?
            .exists(params![p.id, red])?)
}

fn permiso(bd: &Connection, p: &Persona, red: i64) -> rusqlite::Result<Permiso> {
    let Some(dueno) = bd
        .query_row("SELECT dueno FROM redes WHERE id=?", [red], |f| {
            f.get::<_, i64>(0)
        })
        .optional()?
    else {
        return Ok(Permiso::Nada);
    };
    // Las conectadas, encendidas o no. De cada una, si es suya o de un despliegue que lleva.
    let conectadas = bd
        .prepare("SELECT e.dueno=?2,EXISTS(SELECT 1 FROM despliegues d WHERE d.id=e.despliegue AND (d.dueno=?2 OR EXISTS(SELECT 1 FROM codocentes c WHERE c.despliegue=d.id AND c.persona=?2)))
            FROM escritorios e WHERE e.id IN(SELECT escritorio FROM enchufes WHERE red=?1)
            OR e.estado NOT IN('papelera','desechando') AND e.id IN(SELECT escritorio FROM tarjetas WHERE red=?1)")?
        .query_map(params![red, p.id], |f| Ok((f.get::<_, bool>(0)?, f.get::<_, bool>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let ajenas = conectadas.iter().filter(|x| !x.0).collect::<Vec<_>>();
    let gobierna = p.al_menos(Rol::Docente)
        && (dueno == p.id
            || p.al_menos(Rol::Gestor) && p.alcanza(bd, dueno)?
            || !ajenas.is_empty() && ajenas.iter().all(|x| x.1));
    Ok(if gobierna {
        Permiso::Gobierna
    } else if ajenas.len() == conectadas.len() {
        Permiso::Nada
    } else if !ajenas.is_empty() {
        Permiso::Ajena
    } else if en_examen(bd, p, red)? {
        Permiso::Examen
    } else {
        Permiso::Suya
    })
}

impl Capturas {
    /// La carpeta donde se escriben. Lo que hubiera es de antes de reiniciar.
    pub fn abrir(&mut self, datos: &Path) -> std::io::Result<()> {
        use std::os::unix::fs::DirBuilderExt;
        self.carpeta = datos.join("tramas");
        match std::fs::remove_dir_all(&self.carpeta) {
            Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(e),
            _ => {}
        }
        std::fs::DirBuilder::new().mode(0o700).create(&self.carpeta)
    }

    fn archivo(&self, id: &str) -> PathBuf {
        self.carpeta.join(format!("{id}.pcapng"))
    }

    fn contar(&mut self) {
        let Ok(contado) = self.contado.lock() else {
            return;
        };
        for c in &mut self.lista {
            if let Some(x) = contado.get(&c.id) {
                (c.tramas, c.perdidas, c.octetos) = (x.0, x.1, x.2);
            }
        }
    }

    /// Para las que ya no pueden seguir. Se mira antes de mandar nada al conmutador.
    pub fn revisar(&mut self, bd: &Connection, ahora: f64) {
        self.contar();
        let dicho = self.contado.lock().map(|c| c.clone()).unwrap_or_default();
        for c in self.lista.iter_mut().filter(|c| c.acabada.is_none()) {
            let tope = dicho.get(&c.id).map_or("", |x| x.3.as_str());
            let motivo = match tope {
                "tamaño" => Some("Se ha llegado al tamaño máximo."),
                "disco" => Some("No se ha podido escribir. Puede que el disco esté lleno."),
                _ if tope == "tiempo" || ahora >= c.hasta => {
                    Some("Se ha llegado al tiempo máximo.")
                }
                // Si no se puede comprobar, se para.
                _ => match sesion::por_numero(bd, c.persona, ahora, 0.)
                    .ok()
                    .flatten()
                    .and_then(|p| permiso(bd, &p, c.red).ok())
                {
                    Some(Permiso::Gobierna) => None,
                    Some(Permiso::Suya) if !c.gobierno => None,
                    Some(Permiso::Ajena) => {
                        Some("Ha entrado en la red una máquina de otra persona.")
                    }
                    Some(Permiso::Examen) => Some("Ha empezado un examen."),
                    _ => Some("Ya no puedes capturar esta red."),
                },
            };
            let Some(motivo) = motivo else { continue };
            (c.acabada, c.motivo) = (Some(ahora), motivo.into());
            self.tocada = true;
            let que = format!(
                "Para la captura de la red «{}» de {}: {motivo}",
                c.red_nombre, c.por
            );
            if let Err(e) = bd.execute(
                "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
                params![ahora, que],
            ) {
                eprintln!("No se ha podido anotar el fin de una captura: {e}");
            }
        }
    }

    pub fn alguna(&self) -> bool {
        self.lista.iter().any(|c| c.acabada.is_none())
    }

    /// Lo que debe estar capturando el conmutador.
    pub fn pedidas(&self, bd: &Connection) -> Result<Vec<Pedida>, Error> {
        let mut res = Vec::new();
        for c in self.lista.iter().filter(|c| c.acabada.is_none()) {
            // En una clase casi todos se llaman igual: entonces se dice además de quién es.
            let nombres = bd
                .prepare("SELECT n.puerto,CASE WHEN count(*) OVER (PARTITION BY e.nombre)>1 THEN e.nombre||' ('||p.nombre||')' ELSE e.nombre END
                    FROM enchufes n JOIN escritorios e ON e.id=n.escritorio JOIN personas p ON p.id=e.dueno WHERE n.red=?")?
                .query_map([c.red], |f| Ok((f.get(0)?, f.get(1)?)))?
                .collect::<rusqlite::Result<_>>()?;
            res.push(Pedida {
                id: c.id.clone(),
                red: c.red,
                archivo: self.archivo(&c.id).to_string_lossy().into_owned(),
                hasta: c.hasta,
                octetos: OCTETOS,
                nombres,
            });
        }
        Ok(res)
    }

    fn quitar(&mut self, i: usize) {
        let c = self.lista.remove(i);
        self.tocada |= c.acabada.is_none();
        if let Ok(mut x) = self.contado.lock() {
            x.remove(&c.id);
        }
        let _ = std::fs::remove_file(self.archivo(&c.id));
    }

    /// Cada pocos segundos: para lo que toque y borra lo viejo.
    pub fn repasar(&mut self, bd: &Connection, ahora: f64) {
        self.revisar(bd, ahora);
        let mut i = 0;
        while i < self.lista.len() {
            let c = &self.lista[i];
            let sin_nadie = !bd
                .prepare("SELECT 1 FROM personas WHERE id=?")
                .and_then(|mut q| q.exists([c.persona]))
                .unwrap_or(true);
            if sin_nadie || c.acabada.is_some_and(|t| ahora - t > GUARDA) {
                self.quitar(i);
            } else {
                i += 1;
            }
        }
        // Una hora de un examen puede llegar sin que cambie nada en la base.
        self.tocada |= self.lista.iter().any(|c| c.acabada.is_none());
    }

    /// El conmutador ha muerto: ninguna sigue sola en el que venga.
    pub fn cortar_todas(&mut self, ahora: f64) {
        self.contar();
        for c in self.lista.iter_mut().filter(|c| c.acabada.is_none()) {
            (c.acabada, c.motivo) = (Some(ahora), "Se ha reiniciado la red.".into());
        }
    }

    /// De cada escritorio conectado a una red que se está capturando, cuáles son.
    pub fn escritorios(&self, bd: &Connection) -> rusqlite::Result<HashMap<String, Vec<String>>> {
        let mut capturados: HashMap<String, Vec<String>> = HashMap::new();
        for c in self.lista.iter().filter(|c| c.acabada.is_none()) {
            let mut q = bd.prepare("SELECT escritorio FROM tarjetas WHERE red=?")?;
            for e in q.query_map([c.red], |f| f.get(0))? {
                capturados.entry(e?).or_default().push(c.red_nombre.clone());
            }
        }
        Ok(capturados)
    }

    /// En `GET /api/estado`, lo mismo en cada escritorio.
    pub fn avisar(&self, bd: &Connection, datos: &mut Value) -> rusqlite::Result<()> {
        let capturados = self.escritorios(bd)?;
        if capturados.is_empty() {
            return Ok(());
        }
        for e in datos["escritorios"].as_array_mut().into_iter().flatten() {
            if let Some(redes) = e["id"].as_str().and_then(|id| capturados.get(id)) {
                e["capturada"] = json!(redes);
            }
        }
        Ok(())
    }
}

#[derive(Clone)]
pub(super) enum Orden {
    Ver(i64),
    Empezar(i64),
    Parar(String),
    Borrar(String),
    Archivo(String),
    Tramas(String),
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Orden> {
    let red = |s: &str| {
        let cifras = (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
        s.parse::<i64>().ok().filter(|_| cifras)
    };
    let leer = matches!(*m, Method::GET | Method::HEAD);
    Some(match camino {
        ["redes", i, "captura"] if leer => Orden::Ver(red(i)?),
        ["redes", i, "captura"] if m == Method::POST => Orden::Empezar(red(i)?),
        ["capturas", i, "parar"] if m == Method::POST => Orden::Parar((*i).into()),
        ["capturas", i] if m == Method::DELETE => Orden::Borrar((*i).into()),
        ["capturas", i, "archivo"] if leer => Orden::Archivo((*i).into()),
        ["capturas", i, "tramas"] if leer => Orden::Tramas((*i).into()),
        _ => return None,
    })
}

fn ok(dato: Value) -> Respuesta {
    sesion::json_respuesta(StatusCode::OK, dato)
}
fn no_existe() -> Respuesta {
    error(StatusCode::NOT_FOUND, "Esa captura no existe.")
}

/// Solo letras, números y guiones, para el nombre del archivo que se descarga.
fn para_archivo(nombre: &str) -> String {
    let limpio = nombre
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '-' })
        .take(40)
        .collect::<String>();
    let trozos = limpio.split('-').filter(|t| !t.is_empty());
    let limpio = trozos.collect::<Vec<_>>().join("-");
    if limpio.is_empty() {
        "red".into()
    } else {
        limpio
    }
}

impl PortalSolo {
    pub(super) fn atender_captura(
        &self,
        o: Orden,
        huella: &str,
        uri: &hyper::Uri,
    ) -> Result<Respuesta, Error> {
        if matches!(o, Orden::Ver(_) | Orden::Parar(_)) {
            self.estado()?.conmutador.contar_capturas();
            std::thread::sleep(Duration::from_millis(50)); // lo que tarda en contestar
        }
        let ahora = segundos()?;
        let mut estado = self.estado()?;
        let Estado { bd, conmutador, .. } = &mut *estado.0;
        let persona = match self.autorizar(&bd.0, huella, ahora, Rol::Alumno, false, false)? {
            Ok((c, _)) => c.persona,
            Err(r) => return Ok(r.unwrap_or_else(pendiente)),
        };
        let bd = &bd.0;
        let en_marcha = conmutador.en_marcha();
        let capturas = &mut conmutador.capturas;
        capturas.revisar(bd, ahora);
        let anotar = |que: String| apuntar(bd, ahora, huella, persona.id, &que);
        match o {
            Orden::Ver(red) => {
                let puede = permiso(bd, &persona, red)?;
                let suyas = capturas
                    .lista
                    .iter()
                    .rev()
                    .filter(|c| c.red == red && c.persona == persona.id)
                    .collect::<Vec<_>>();
                if puede == Permiso::Nada && suyas.is_empty() {
                    return Ok(error(StatusCode::NOT_FOUND, "Esa red no existe."));
                }
                let motivo = match puede {
                    Permiso::Ajena => AJENA,
                    Permiso::Examen => EXAMEN,
                    Permiso::Nada => "Ya no tienes máquinas en esta red.",
                    _ => "",
                };
                // Quien gobierna la red ve la de otra persona y la puede parar, pero no descargar.
                let otra = capturas
                    .lista
                    .iter()
                    .find(|c| c.red == red && c.persona != persona.id && c.acabada.is_none());
                Ok(ok(json!({
                    "puede": motivo.is_empty(),
                    "motivo": motivo,
                    "ocupada": otra.is_some(),
                    "otra": otra.filter(|_| puede == Permiso::Gobierna),
                    "capturas": suyas,
                    "minutos": SEGUNDOS / 60.,
                    "megas": OCTETOS >> 20,
                })))
            }
            Orden::Empezar(red) => {
                let gobierno = match permiso(bd, &persona, red)? {
                    Permiso::Gobierna => true,
                    Permiso::Suya => false,
                    Permiso::Ajena => return Ok(error(StatusCode::FORBIDDEN, AJENA)),
                    Permiso::Examen => return Ok(error(StatusCode::FORBIDDEN, EXAMEN)),
                    Permiso::Nada => {
                        return Ok(error(StatusCode::NOT_FOUND, "Esa red no existe."));
                    }
                };
                if !en_marcha {
                    return Ok(error(
                        StatusCode::CONFLICT,
                        "Las redes de prácticas no están funcionando ahora mismo.",
                    ));
                }
                let marcha = capturas.lista.iter().filter(|c| c.acabada.is_none());
                if marcha.clone().any(|c| c.red == red) {
                    return Ok(error(
                        StatusCode::CONFLICT,
                        "Ya se está capturando esta red.",
                    ));
                }
                if marcha.clone().count() >= A_LA_VEZ
                    || marcha.filter(|c| c.persona == persona.id).count() >= A_LA_VEZ_SUYAS
                {
                    return Ok(error(
                        StatusCode::TOO_MANY_REQUESTS,
                        "Hay demasiadas capturas a la vez. Para alguna o espera a que acabe.",
                    ));
                }
                // Sitio para la nueva: fuera las acabadas más antiguas.
                let acabada = |c: &Captura| c.acabada.is_some();
                while capturas
                    .lista
                    .iter()
                    .filter(|c| c.persona == persona.id)
                    .count()
                    >= DE_CADA
                {
                    let Some(i) = capturas
                        .lista
                        .iter()
                        .position(|c| c.persona == persona.id && acabada(c))
                    else {
                        break;
                    };
                    capturas.quitar(i);
                }
                while capturas.lista.len() >= EN_TOTAL {
                    let Some(i) = capturas.lista.iter().position(acabada) else {
                        break;
                    };
                    capturas.quitar(i);
                }
                let (red_nombre, por) = bd.query_row(
                    "SELECT r.nombre,p.nombre FROM redes r, personas p WHERE r.id=? AND p.id=?",
                    params![red, persona.id],
                    |f| Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?)),
                )?;
                anotar(format!(
                    "Empieza a capturar el tráfico de la red «{red_nombre}»"
                ))?;
                let c = Captura {
                    id: format!("{:016x}", rand::random::<u64>()),
                    persona: persona.id,
                    por,
                    red,
                    red_nombre,
                    desde: ahora,
                    hasta: ahora + SEGUNDOS,
                    acabada: None,
                    motivo: String::new(),
                    gobierno,
                    tramas: 0,
                    perdidas: 0,
                    octetos: 0,
                };
                let res = json!({"ok":true,"captura":c});
                capturas.lista.push(c);
                capturas.tocada = true;
                Ok(ok(res))
            }
            Orden::Parar(id) => {
                let Some(c) = capturas.lista.iter_mut().find(|c| c.id == id) else {
                    return Ok(no_existe());
                };
                let suya = c.persona == persona.id;
                if !suya && permiso(bd, &persona, c.red)? != Permiso::Gobierna {
                    return Ok(no_existe());
                }
                if c.acabada.is_none() {
                    c.acabada = Some(ahora);
                    c.motivo = if suya {
                        "Parada."
                    } else {
                        "La ha parado quien gobierna la red."
                    }
                    .into();
                    capturas.tocada = true;
                    anotar(format!(
                        "Para la captura de la red «{}» de {}",
                        c.red_nombre, c.por
                    ))?;
                }
                Ok(ok(json!({"ok":true})))
            }
            Orden::Borrar(id) => {
                let Some(i) = capturas
                    .lista
                    .iter()
                    .position(|c| c.id == id && c.persona == persona.id)
                else {
                    return Ok(no_existe());
                };
                anotar(format!(
                    "Borra una captura de la red «{}»",
                    capturas.lista[i].red_nombre
                ))?;
                capturas.quitar(i);
                Ok(ok(json!({"ok":true})))
            }
            Orden::Archivo(ref id) | Orden::Tramas(ref id) => {
                let Some(c) = capturas
                    .lista
                    .iter()
                    .find(|c| &c.id == id && c.persona == persona.id)
                else {
                    return Ok(no_existe());
                };
                // Se vuelve a comprobar al descargar.
                if en_examen(bd, &persona, c.red)? {
                    return Ok(error(StatusCode::FORBIDDEN, EXAMEN));
                }
                if c.gobierno && permiso(bd, &persona, c.red)? != Permiso::Gobierna {
                    return Ok(error(StatusCode::FORBIDDEN, "Ya no gobiernas esa red."));
                }
                let ver = matches!(o, Orden::Tramas(_));
                if !ver {
                    anotar(format!("Descarga una captura de la red «{}»", c.red_nombre))?;
                }
                let archivo = capturas.archivo(&c.id);
                let nombre = format!(
                    "captura-{}-{}.pcapng",
                    para_archivo(&c.red_nombre),
                    c.desde as u64
                );
                drop(estado); // leer el archivo no necesita la base
                let mut datos = Vec::new();
                match File::open(archivo) {
                    Ok(f) => {
                        f.take(OCTETOS).read_to_end(&mut datos)?;
                    }
                    // Aún no le ha dado tiempo a crearlo.
                    Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
                    Err(e) => return Err(e.into()),
                }
                datos.truncate(tramas::enteros(&datos));
                if ver {
                    let filtro = uri
                        .query()
                        .and_then(|q| q.split('&').find_map(|x| x.strip_prefix("protocolo=")))
                        .unwrap_or_default();
                    let (filas, total) = tramas::ultimas(&datos, filtro, FILAS);
                    return Ok(ok(json!({"tramas":filas,"total":total})));
                }
                if datos.is_empty() {
                    return Ok(error(
                        StatusCode::CONFLICT,
                        "La captura aún no está lista. Vuelve a intentarlo.",
                    ));
                }
                let mut r = texto(StatusCode::OK, "application/x-pcapng", datos);
                r.headers_mut().insert(
                    header::CONTENT_DISPOSITION,
                    format!("attachment; filename=\"{nombre}\"").parse()?,
                );
                crate::archivos::cabeceras(&mut r, "no-store");
                Ok(r)
            }
        }
    }
}

#[cfg(test)]
mod pruebas;
