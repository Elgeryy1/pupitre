//! Nube de clase: las máquinas que se describen en un archivo. Cada una se crea, se cambia y se elimina por la misma ruta
//! que a mano, así que valen los mismos permisos, cuotas, mantenimiento y papelera. Solo toca lo que creó el archivo.
use super::*;
use formato::Bloque;
use personas::{conflicto, mal};
use std::collections::{BTreeMap, HashSet};
mod formato;

/// Máquinas de la nube que puede tener una persona entre todos sus archivos, y archivos que guarda.
const POR_PERSONA: i64 = 20;
const ARCHIVOS: i64 = 8;
/// Entre una aplicación y la siguiente, y cuántas en una hora.
const PAUSA: f64 = 5.;
const POR_HORA: i64 = 30;
/// Estados en los que todavía se está haciendo algo con una máquina.
const HACIENDO: [&str; 7] = [
    "creando",
    "restaurando",
    "borrando",
    "desechando",
    "apagando",
    "guardando",
    "copiando",
];

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["nube"]) => Ruta::nueva(Rol::Alumno, ver),
        (&Method::POST, ["nube", "plan"]) => Ruta::nueva(Rol::Alumno, planear),
        (&Method::POST, ["nube", "guardar"]) => Ruta::nueva(Rol::Alumno, guardar),
        (&Method::POST, ["nube", "aplicar"]) => Ruta::nueva(Rol::Alumno, aplicar),
        (&Method::POST, ["nube", "permiso"]) => Ruta::nueva(Rol::Docente, permiso),
        (&Method::DELETE, ["nube", id]) if sesion::consultas::codigo(id) => {
            Ruta::nueva(Rol::Alumno, olvidar)
        }
        _ => return None,
    })
}

struct Plantilla {
    id: String,
    nombre: String,
}

/// Las que esta persona puede pedir por código. El alumnado, solo las que su docente haya dejado y además tenga compartidas.
fn plantillas(c: &Contexto<'_>) -> Result<Vec<Plantilla>, Error> {
    let todas = c
        .bd
        .prepare("SELECT id,nombre,dueno FROM plantillas WHERE estado='lista' AND activa=1 AND id<>'sin-plantilla' ORDER BY nombre,creado")?
        .query_map([], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, Option<i64>>(2)?))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut res = vec![];
    for (id, nombre, dueno) in todas {
        if c.persona.accesible(c.bd, "plantilla", &id, dueno)?
            && (c.persona.rol >= Rol::Docente || c.persona.accesible(c.bd, "nube", &id, None)?)
        {
            res.push(Plantilla { id, nombre });
        }
    }
    Ok(res)
}

fn puede(c: &Contexto<'_>) -> Result<bool, Error> {
    Ok(c.persona.rol >= Rol::Docente || !plantillas(c)?.is_empty())
}

fn apagada() -> Cambio {
    Cambio::fallo(
        StatusCode::FORBIDDEN,
        "Tu docente no ha activado la nube de clase para ti.",
    )
}

/// Un escritorio que creó un archivo y que sigue siendo de quien lo escribió.
#[derive(Clone)]
struct Maquina {
    id: String,
    bloque: String,
    numero: i64,
    nombre: String,
    plantilla: String,
    ram: i64,
    cpu: i64,
    red: String,
    estado: String,
    aviso: String,
}

/// Solo las suyas: ni repartidas, ni de una entrega, ni pasadas a otra cuenta, ni las que están en la papelera.
fn maquinas(c: &Contexto<'_>, archivo: i64) -> Result<Vec<Maquina>, Error> {
    Ok(c.bd
        .prepare(
            "SELECT e.id,m.bloque,m.numero,e.nombre,e.plantilla,e.ram,e.cpu,e.red,e.estado,e.aviso
             FROM nube_maquinas m JOIN escritorios e ON e.id=m.escritorio JOIN nube_archivos a ON a.id=m.archivo
             WHERE m.archivo=?1 AND a.persona=?2 AND e.dueno=?2 AND e.creador=?2 AND coalesce(e.despliegue,'')=''
               AND e.entrega='' AND e.estado<>'papelera' ORDER BY m.bloque,m.numero,e.creado,e.id",
        )?
        .query_map(params![archivo, c.persona.id], |r| {
            Ok(Maquina {
                id: r.get(0)?,
                bloque: r.get(1)?,
                numero: r.get(2)?,
                nombre: r.get(3)?,
                plantilla: r.get(4)?,
                ram: r.get(5)?,
                cpu: r.get(6)?,
                red: r.get(7)?,
                estado: r.get(8)?,
                aviso: r.get(9)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?)
}

/// El archivo de la petición, si es suyo. `None`: todavía no se ha guardado.
fn archivo(c: &Contexto<'_>) -> Result<Result<Option<i64>, Cambio>, Error> {
    let no = || Cambio::fallo(StatusCode::NOT_FOUND, "Ese archivo no existe.");
    let v = &c.datos["archivo"];
    if v.is_null() {
        return Ok(Ok(None));
    }
    let Some(id) = v.as_i64() else {
        return Ok(Err(no()));
    };
    let suyo =
        c.bd.prepare("SELECT 1 FROM nube_archivos WHERE id=? AND persona=?")?
            .exists([id, c.persona.id])?;
    Ok(if suyo { Ok(Some(id)) } else { Err(no()) })
}

fn texto_de(c: &Contexto<'_>) -> Result<String, Cambio> {
    match c.datos["texto"].as_str() {
        Some(t) if t.len() <= formato::BYTES => Ok(t.replace("\r\n", "\n")),
        _ => Err(mal("Falta el texto del archivo o es demasiado grande.")),
    }
}

#[derive(Clone, Copy, PartialEq)]
enum Que {
    Eliminar,
    Rehacer,
    Cambiar,
    Crear,
    Igual,
}

impl Que {
    fn nombre(self) -> &'static str {
        match self {
            Self::Eliminar => "eliminar",
            Self::Rehacer => "rehacer",
            Self::Cambiar => "cambiar",
            Self::Crear => "crear",
            Self::Igual => "igual",
        }
    }
}

struct Accion {
    que: Que,
    bloque: String,
    numero: i64,
    nombre: String,
    /// El escritorio que ya hay.
    hay: Option<Maquina>,
    /// Lo que debe quedar: plantilla, memoria, procesadores y red.
    quiere: Option<(String, i64, i64, &'static str)>,
    detalle: String,
    /// Por qué no se puede hacer ahora. Lo que tiene motivo no se toca.
    motivo: Option<String>,
}

impl Accion {
    fn hace(&self) -> bool {
        self.que != Que::Igual && self.motivo.is_none()
    }
    fn json(&self) -> Value {
        json!({"que":self.que.nombre(),"nombre":self.nombre,"bloque":self.bloque,"numero":self.numero,
            "id":self.hay.as_ref().map(|m| &m.id),"detalle":self.detalle,"motivo":self.motivo})
    }
}

struct Plan {
    acciones: Vec<Accion>,
    huella: String,
    /// Horas que se quedan en la papelera las que se eliminan. Cero: se borran para siempre.
    horas: u64,
}

impl Plan {
    fn json(&self) -> Value {
        json!({"acciones":self.acciones.iter().map(Accion::json).collect::<Vec<_>>(),"huella":self.huella,"papelera":self.horas})
    }
}

fn gb(mib: i64) -> String {
    format!("{} GB", (mib as f64 / 1024.).to_string().replace('.', ","))
}

fn red_dicha(r: &str) -> &'static str {
    if r == "internet" {
        "con internet"
    } else {
        "sin red"
    }
}

fn resumen(nombre: &str, ram: i64, cpu: i64, red: &str) -> String {
    format!("{nombre} · {} · {cpu} CPU · {}", gb(ram), red_dicha(red))
}

/// Un bloque con su plantilla resuelta: código y nombre.
type Entendido = (Bloque, String, String);

/// Los bloques del texto, o los errores con su línea.
fn entender(
    c: &Contexto<'_>,
    texto: &str,
) -> Result<Result<Vec<Entendido>, Vec<formato::Fallo>>, Error> {
    let bloques = match formato::leer(texto) {
        Ok(b) => b,
        Err(f) => return Ok(Err(f)),
    };
    let hay = plantillas(c)?;
    let (mut res, mut fallos) = (vec![], vec![]);
    for b in bloques {
        let (dicha, linea) = &b.plantilla;
        let mut casan: Vec<&Plantilla> = hay.iter().filter(|p| p.id == *dicha).collect();
        if casan.is_empty() {
            let llana = dicha.to_lowercase();
            casan = hay
                .iter()
                .filter(|p| {
                    p.nombre
                        .split_whitespace()
                        .collect::<Vec<_>>()
                        .join(" ")
                        .to_lowercase()
                        == llana
                })
                .collect();
        }
        match casan.as_slice() {
            [p] => {
                let (id, nombre) = (p.id.clone(), p.nombre.clone());
                res.push((b, id, nombre));
            }
            [] => fallos.push(formato::Fallo {
                linea: *linea,
                texto: format!(
                    "No tienes ninguna plantilla «{dicha}». {}",
                    if hay.is_empty() {
                        "Ahora no hay ninguna que puedas usar.".to_owned()
                    } else {
                        format!(
                            "Puedes usar: {}.",
                            hay.iter()
                                .map(|p| p.nombre.as_str())
                                .collect::<Vec<_>>()
                                .join(", ")
                        )
                    }
                ),
            }),
            varias => fallos.push(formato::Fallo {
                linea: *linea,
                texto: format!(
                    "Hay varias plantillas «{dicha}». Pon su código: {}.",
                    varias
                        .iter()
                        .map(|p| p.id.as_str())
                        .collect::<Vec<_>>()
                        .join(" o ")
                ),
            }),
        }
    }
    Ok(if fallos.is_empty() {
        Ok(res)
    } else {
        Err(fallos)
    })
}

/// Compara lo escrito con lo que hay. No cambia nada.
fn planear_de(
    c: &Contexto<'_>,
    archivo: Option<i64>,
    texto: &str,
    bloques: &[Entendido],
) -> Result<Plan, Error> {
    let mut ya: BTreeMap<(String, i64), Maquina> = BTreeMap::new();
    let mut sobran = vec![];
    for m in match archivo {
        Some(a) => maquinas(c, a)?,
        None => vec![],
    } {
        match ya.entry((m.bloque.clone(), m.numero)) {
            std::collections::btree_map::Entry::Vacant(v) => {
                v.insert(m);
            }
            // Una recuperada de la papelera cuando su hueco ya tiene otra.
            std::collections::btree_map::Entry::Occupied(_) => sobran.push(m),
        }
    }

    let mut acciones = vec![];
    for (b, plantilla, nombre_plantilla) in bloques {
        for numero in 1..=b.cuantas {
            let clave = (b.nombre.to_lowercase(), numero);
            let nombre = b.nombre_de(numero);
            let mut a = Accion {
                que: Que::Crear,
                bloque: clave.0.clone(),
                numero,
                nombre: nombre.clone(),
                hay: ya.remove(&clave),
                quiere: Some((plantilla.clone(), b.ram, b.cpu, b.red)),
                detalle: resumen(nombre_plantilla, b.ram, b.cpu, b.red),
                motivo: None,
            };
            if let Some(m) = &a.hay {
                let quieta = matches!(m.estado.as_str(), "apagado" | "error");
                let mut cambios = vec![];
                if m.ram != b.ram {
                    cambios.push(format!("memoria de {} a {}", gb(m.ram), gb(b.ram)));
                }
                if m.cpu != b.cpu {
                    cambios.push(format!("procesadores de {} a {}", m.cpu, b.cpu));
                }
                if m.red != b.red {
                    cambios.push(format!("de {} a {}", red_dicha(&m.red), red_dicha(b.red)));
                }
                let fisico = !cambios.is_empty();
                if m.nombre != nombre {
                    cambios.insert(0, format!("pasa de llamarse «{}» a «{nombre}»", m.nombre));
                }
                let hacer = if m.plantilla != *plantilla {
                    a.detalle = format!(
                        "Cambia de plantilla a {nombre_plantilla}: se elimina y se crea de nuevo, y se pierde lo que tiene dentro"
                    );
                    Que::Rehacer
                } else if cambios.is_empty() {
                    Que::Igual
                } else {
                    a.detalle = cambios.join(", ");
                    Que::Cambiar
                };
                a.que = hacer;
                if HACIENDO.contains(&m.estado.as_str()) && hacer != Que::Igual {
                    a.motivo = Some(escritorios::OCUPADO.to_owned());
                } else if !quieta && (hacer == Que::Rehacer || hacer == Que::Cambiar && fisico) {
                    a.motivo = Some("Está en marcha: párala y vuelve a mirar el plan.".to_owned());
                }
            }
            acciones.push(a);
        }
    }
    for m in ya.into_values().chain(sobran) {
        acciones.push(Accion {
            que: Que::Eliminar,
            bloque: m.bloque.clone(),
            numero: m.numero,
            nombre: m.nombre.clone(),
            detalle: "Ya no está en el archivo".to_owned(),
            motivo: HACIENDO
                .contains(&m.estado.as_str())
                .then(|| escritorios::OCUPADO.to_owned()),
            hay: Some(m),
            quiere: None,
        });
    }
    acciones.sort_by_key(|a| a.que as u8);
    // Las que están en un examen no se tocan.
    for a in &mut acciones {
        if let Some(m) = &a.hay
            && a.que != Que::Igual
            && a.motivo.is_none()
        {
            let que = if a.que == Que::Cambiar {
                "cambiar"
            } else {
                "borrar"
            };
            if let Some(aviso) = examen::al_usar(c, &m.id, que)? {
                a.motivo = Some(aviso);
            }
        }
    }
    let horas = papelera::horas(c.bd, &c.persona.categoria)?;
    caber(c, archivo, &mut acciones)?;
    let firmado = json!([
        texto,
        horas,
        acciones
            .iter()
            .map(|a| json!([a.json(), a.quiere.as_ref().map(|q| (&q.0, q.1, q.2, q.3))]))
            .collect::<Vec<_>>()
    ]);
    Ok(Plan {
        huella: sesion::sha256(&firmado.to_string()),
        acciones,
        horas,
    })
}

/// Marca las que no caben: por las cuotas de siempre, por el tope de la nube o porque el servidor está lleno o de examen.
fn caber(c: &Contexto<'_>, archivo: Option<i64>, acciones: &mut [Accion]) -> Result<(), Error> {
    if !acciones
        .iter()
        .any(|a| matches!(a.que, Que::Crear | Que::Rehacer))
    {
        return Ok(());
    }
    let todas = match espacio::lleno(c.motor)? {
        true => Some(espacio::LLENO.to_owned()),
        false => examen::antes_de_crear(c)?,
    };
    // Las de otros archivos cuentan para el tope de la persona.
    let otras: i64 = c.bd.query_row(
        "SELECT count(*) FROM nube_maquinas m JOIN nube_archivos a ON a.id=m.archivo JOIN escritorios e ON e.id=m.escritorio
         WHERE a.persona=?1 AND e.dueno=?1 AND e.estado<>'papelera' AND a.id<>?2",
        params![c.persona.id, archivo.unwrap_or(-1)],
        |r| r.get(0),
    )?;
    let grupo: String = c.bd.query_row(
        "SELECT grupo FROM personas WHERE id=?",
        [c.persona.id],
        |r| r.get(0),
    )?;
    let topes = match c.persona.rol {
        Rol::Admin => vec![],
        _ => crear::topes(c, c.persona, &grupo, true)?,
    };
    let mut siguen = acciones
        .iter()
        .filter(|a| a.hay.is_some() && a.que != Que::Eliminar)
        .count() as i64;
    // Lo que se elimina todavía ocupa su sitio mientras se aplica: para rehacer una hace falta uno libre.
    let mut nuevos = 0;
    for a in acciones.iter_mut() {
        if !matches!(a.que, Que::Crear | Que::Rehacer) || a.motivo.is_some() {
            continue;
        }
        if let Some(m) = &todas {
            a.motivo = Some(m.clone());
            continue;
        }
        let crea = a.que == Que::Crear;
        if crea && otras + siguen >= POR_PERSONA {
            a.motivo = Some(format!(
                "No cabe: la nube de clase deja {POR_PERSONA} máquinas por persona entre todos sus archivos."
            ));
            continue;
        }
        for (quien, lim, uso, _) in &topes {
            let mut uso = uso.clone();
            uso["escritorios"] = json!(uso["escritorios"].as_i64().unwrap_or_default() + nuevos);
            let k = ("escritorios", "escritorio", "escritorios");
            if let Some(f) = crear::agotado(c, c.persona, (quien.as_deref(), lim, &uso), k)? {
                a.motivo = f.respuesta.extensions().get::<MotivoCambio>().map(|m| match crea {
                    true => format!("No cabe. {}", m.0),
                    false => format!("Para rehacerla hace falta sitio para una más: quítala del archivo, aplica y vuelve a ponerla. {}", m.0),
                });
                break;
            }
        }
        if a.motivo.is_none() {
            nuevos += 1;
            siguen += i64::from(crea);
        }
    }
    Ok(())
}

fn errores(f: Vec<formato::Fallo>) -> Cambio {
    let primero = f.first().map_or_else(String::new, |f| match f.linea {
        0 => f.texto.clone(),
        n => format!("Línea {n}: {}", f.texto),
    });
    let lista: Vec<Value> = f
        .iter()
        .map(|f| json!({"linea":f.linea,"texto":f.texto}))
        .collect();
    Cambio::json(
        StatusCode::BAD_REQUEST,
        json!({"error":primero,"errores":lista}),
        None,
    )
}

fn planear(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if !puede(c)? {
        return Ok(apagada());
    }
    let archivo = match archivo(c)? {
        Ok(a) => a,
        Err(f) => return Ok(f),
    };
    let texto = match texto_de(c) {
        Ok(t) => t,
        Err(f) => return Ok(f),
    };
    Ok(match entender(c, &texto)? {
        Err(f) => errores(f),
        Ok(b) => Cambio::json(
            StatusCode::OK,
            planear_de(c, archivo, &texto, &b)?.json(),
            None,
        ),
    })
}

/// Guarda el texto. Devuelve el número del archivo.
fn escribir(
    c: &Contexto<'_>,
    archivo: Option<i64>,
    texto: &str,
) -> Result<Result<i64, Cambio>, Error> {
    let nombre = match claves::texto(c.datos, "nombre", "el nombre del archivo", 40) {
        Ok(n) => n,
        Err(m) => return Ok(Err(mal(&m))),
    };
    if let Some(id) = archivo {
        c.bd.execute(
            "UPDATE nube_archivos SET nombre=?,texto=?,tocado=? WHERE id=?",
            params![nombre, texto, c.ahora, id],
        )?;
        return Ok(Ok(id));
    }
    let n: i64 = c.bd.query_row(
        "SELECT count(*) FROM nube_archivos WHERE persona=?",
        [c.persona.id],
        |r| r.get(0),
    )?;
    if n >= ARCHIVOS {
        return Ok(Err(conflicto(&format!(
            "Ya tienes {ARCHIVOS} archivos. Quita alguno antes."
        ))));
    }
    c.bd.execute(
        "INSERT INTO nube_archivos(persona,nombre,texto,creado,tocado) VALUES(?,?,?,?,?)",
        params![c.persona.id, nombre, texto, c.ahora, c.ahora],
    )?;
    Ok(Ok(c.bd.last_insert_rowid()))
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if !puede(c)? {
        return Ok(apagada());
    }
    let archivo = match archivo(c)? {
        Ok(a) => a,
        Err(f) => return Ok(f),
    };
    let texto = match texto_de(c) {
        Ok(t) => t,
        Err(f) => return Ok(f),
    };
    Ok(match escribir(c, archivo, &texto)? {
        Ok(id) => Cambio::json(StatusCode::OK, json!({"archivo":id}), None),
        Err(f) => f,
    })
}

/// Lo mismo que si se pidiera a mano: esa ruta, con sus permisos, y apuntado en el registro.
fn pedir(
    c: &mut Contexto<'_>,
    metodo: Method,
    camino: &[&str],
    datos: &Value,
) -> Result<Result<(), String>, Error> {
    let ruta = super::ruta(&metodo, camino).ok_or("Falta la ruta de un escritorio.")?;
    if !c.persona.al_menos(ruta.rol) {
        return Ok(Err("No tienes permiso.".to_owned()));
    }
    let mut uno = Contexto {
        camino,
        datos,
        motor: &mut *c.motor,
        aula: &mut *c.aula,
        equipos: &mut *c.equipos,
        ..*c
    };
    let cambio = (ruta.ejecutar)(&mut uno)?;
    if !cambio.respuesta.status().is_success() {
        let motivo = cambio.respuesta.extensions().get::<MotivoCambio>();
        return Ok(Err(
            motivo.map_or_else(|| "No se ha podido.".to_owned(), |m| m.0.clone())
        ));
    }
    if let Some(m) = &cambio.registro {
        super::anotar(&uno, m)?;
    }
    Ok(Ok(()))
}

fn crear_una(c: &mut Contexto<'_>, archivo: i64, a: &Accion) -> Result<Result<(), String>, Error> {
    let (plantilla, ram, cpu, red) = a.quiere.as_ref().ok_or("Falta lo que crear.")?;
    let datos = json!({"nombre":a.nombre,"plantilla":plantilla,"ram":ram,"cpu":cpu,"red":red});
    if let Err(m) = pedir(c, Method::POST, &["escritorios"], &datos)? {
        return Ok(Err(m));
    }
    // La que se acaba de meter: se hace todo en la misma transacción.
    let id: String = c.bd.query_row(
        "SELECT id FROM escritorios WHERE dueno=?1 AND creador=?1 AND nombre=?2 ORDER BY rowid DESC LIMIT 1",
        params![c.persona.id, a.nombre],
        |r| r.get(0),
    )?;
    c.bd.execute(
        "INSERT OR REPLACE INTO nube_maquinas(escritorio,archivo,bloque,numero) VALUES(?,?,?,?)",
        params![id, archivo, a.bloque, a.numero],
    )?;
    Ok(Ok(()))
}

fn hacer(c: &mut Contexto<'_>, archivo: i64, a: &Accion) -> Result<Result<(), String>, Error> {
    let id = a.hay.as_ref().map(|m| m.id.as_str()).unwrap_or_default();
    Ok(match a.que {
        Que::Eliminar => pedir(c, Method::DELETE, &["escritorios", id], &json!({}))?,
        Que::Cambiar => {
            let (_, ram, cpu, red) = a.quiere.as_ref().ok_or("Falta lo que cambiar.")?;
            pedir(
                c,
                Method::POST,
                &["equipos", id],
                &json!({"nombre":a.nombre,"ram":ram,"cpu":cpu,"red":red}),
            )?
        }
        Que::Rehacer => match pedir(c, Method::DELETE, &["escritorios", id], &json!({}))? {
            Ok(()) => crear_una(c, archivo, a)?,
            x => x,
        },
        Que::Crear => crear_una(c, archivo, a)?,
        Que::Igual => Ok(()),
    })
}

fn aplicar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if !puede(c)? {
        return Ok(apagada());
    }
    let ya = match archivo(c)? {
        Ok(a) => a,
        Err(f) => return Ok(f),
    };
    let texto = match texto_de(c) {
        Ok(t) => t,
        Err(f) => return Ok(f),
    };
    let bloques = match entender(c, &texto)? {
        Ok(b) => b,
        Err(f) => return Ok(errores(f)),
    };
    let plan = planear_de(c, ya, &texto, &bloques)?;
    let distinto = |mensaje: &str| {
        Cambio::json(
            StatusCode::CONFLICT,
            json!({"error":mensaje,"plan":plan.json()}),
            None,
        )
    };
    let nada = !plan.acciones.iter().any(Accion::hace);
    if !nada {
        if c.datos["huella"] != plan.huella.as_str() {
            return Ok(distinto(
                "Ha cambiado algo desde que miraste el plan. Revísalo y vuelve a aplicar.",
            ));
        }
        if c.datos["confirmo"] != true
            && plan
                .acciones
                .iter()
                .any(|a| a.hace() && matches!(a.que, Que::Eliminar | Que::Rehacer))
        {
            return Ok(distinto("Este plan elimina máquinas. Confírmalo."));
        }
        // Una aplicación a la vez: la anterior tiene que haber acabado, y no seguidas.
        let marcas = vec!["?"; HACIENDO.len()].join(",");
        let pendiente = c
            .bd
            .prepare(&format!(
                "SELECT 1 FROM nube_maquinas m JOIN nube_archivos a ON a.id=m.archivo JOIN escritorios e ON e.id=m.escritorio
                 WHERE a.persona={} AND e.dueno=a.persona AND e.estado IN({marcas})",
                c.persona.id
            ))?
            .exists(rusqlite::params_from_iter(HACIENDO))?;
        if pendiente {
            return Ok(conflicto(
                "Todavía se está haciendo algo con tus máquinas. Espera a que termine.",
            ));
        }
        let (ultima, hora): (Option<f64>, i64) = c.bd.query_row(
            "SELECT max(cuando),count(*) FROM nube_ritmo WHERE persona=? AND cuando>?",
            params![c.persona.id, c.ahora - 3600.],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        if ultima.is_some_and(|t| c.ahora - t < PAUSA) || hora >= POR_HORA {
            return Ok(Cambio::fallo(
                StatusCode::TOO_MANY_REQUESTS,
                "Vas demasiado deprisa. Espera un momento antes de volver a aplicar.",
            ));
        }
        c.bd.execute("DELETE FROM nube_ritmo WHERE cuando<=?", [c.ahora - 3600.])?;
        c.bd.execute(
            "INSERT INTO nube_ritmo VALUES(?,?)",
            params![c.persona.id, c.ahora],
        )?;
    }
    let id = match escribir(c, ya, &texto)? {
        Ok(id) => id,
        Err(f) => return Ok(f),
    };
    let (mut hechos, mut fallos) = (vec![], vec![]);
    for a in &plan.acciones {
        if a.que == Que::Igual {
            continue;
        }
        let falla = |m: String| format!("«{}» ({}): {m}", a.nombre, a.que.nombre());
        if let Some(m) = &a.motivo {
            fallos.push(falla(m.clone()));
            continue;
        }
        c.bd.execute_batch("SAVEPOINT nube")?;
        let res = match hacer(c, id, a) {
            Ok(r) => r,
            Err(e) => {
                eprintln!("Nube de clase, «{}» ({}): {e}", a.nombre, a.que.nombre());
                Err("No se ha podido completar.".to_owned())
            }
        };
        match res {
            Ok(()) => hechos.push(format!("{} «{}»", a.que.nombre(), a.nombre)),
            Err(m) => {
                c.bd.execute_batch("ROLLBACK TO nube")?;
                fallos.push(falla(m));
            }
        }
        c.bd.execute_batch("RELEASE nube")?;
    }
    let bloques_hay = entender(c, &texto)?.unwrap_or_default();
    let despues = planear_de(c, Some(id), &texto, &bloques_hay)?;
    let registro = (!hechos.is_empty()).then(|| {
        format!(
            "Aplica un archivo de la nube de clase: {} cambios",
            hechos.len()
        )
    });
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"archivo":id,"hechos":hechos,"fallos":fallos,"plan":despues.json()}),
        registro,
    ))
}

/// Las máquinas se quedan como escritorios corrientes: solo se olvida el archivo.
fn olvidar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id: i64 = c.camino[1].parse()?;
    let n = c.bd.execute(
        "DELETE FROM nube_archivos WHERE id=? AND persona=?",
        [id, c.persona.id],
    )?;
    Ok(if n == 1 {
        Cambio::json(StatusCode::OK, json!({"ok":true}), None)
    } else {
        Cambio::fallo(StatusCode::NOT_FOUND, "Ese archivo no existe.")
    })
}

/// Plantillas que un docente puede dejar usar a sus grupos.
fn que_reparte(c: &Contexto<'_>) -> Result<Vec<(String, String)>, Error> {
    let todas = c
        .bd
        .prepare("SELECT id,nombre,dueno FROM plantillas WHERE estado='lista' AND activa=1 AND id<>'sin-plantilla' ORDER BY nombre,creado")?
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, Option<i64>>(2)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut res = vec![];
    for (id, nombre, dueno) in todas {
        if c.persona.accesible(c.bd, "plantilla", &id, dueno)? {
            res.push((id, nombre));
        }
    }
    Ok(res)
}

fn permisos_de(c: &Contexto<'_>) -> Result<Value, Error> {
    let lista = que_reparte(c)?;
    let mut grupos = vec![];
    for g in c.persona.grupos_que_lleva(c.bd)? {
        let mut plantillas_de = vec![];
        for (id, nombre) in &lista {
            let marcada = c
                .bd
                .prepare("SELECT 1 FROM compartido WHERE tipo='nube' AND objeto=? AND con='grupo' AND valor=?")?
                .exists([id, &g.clave])?;
            let tiene = c
                .bd
                .prepare(
                    "SELECT 1 FROM compartido WHERE tipo='plantilla' AND objeto=?1 AND (con='todos' OR con='rol' AND valor='alumno'
                       OR con='categoria' AND valor=?2 OR con='grupo' AND valor=?3)",
                )?
                .exists([id.as_str(), g.categoria.as_str(), g.clave.as_str()])?;
            plantillas_de
                .push(json!({"id":id,"nombre":nombre,"marcada":marcada,"compartida":tiene}));
        }
        grupos.push(json!({"clave":g.clave,"nombre":g.nombre,"categoria":g.categoria,"plantillas":plantillas_de}));
    }
    Ok(json!(grupos))
}

fn permiso(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let grupo = c.datos["grupo"].as_str().unwrap_or_default();
    if !c.persona.lleva_grupo(c.bd, grupo)? {
        return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Ese grupo no existe."));
    }
    let Some(marcadas) = c.datos["plantillas"]
        .as_array()
        .and_then(|l| l.iter().map(Value::as_str).collect::<Option<HashSet<_>>>())
    else {
        return Ok(mal("Petición no válida."));
    };
    let lista = que_reparte(c)?;
    if marcadas
        .iter()
        .any(|m| !lista.iter().any(|(id, _)| id == m))
    {
        return Ok(mal("Elige plantillas disponibles."));
    }
    // Lo que puso otra persona con plantillas que esta no ve se queda como estaba.
    for (id, _) in &lista {
        c.bd.execute(
            "DELETE FROM compartido WHERE tipo='nube' AND objeto=? AND con='grupo' AND valor=?",
            [id.as_str(), grupo],
        )?;
        if marcadas.contains(id.as_str()) {
            c.bd.execute(
                "INSERT INTO compartido VALUES('nube',?,'grupo',?)",
                [id.as_str(), grupo],
            )?;
        }
    }
    Ok(Cambio::bien(&format!(
        "Cambia las plantillas de la nube de clase del grupo {grupo}: {}",
        marcadas.len()
    )))
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let archivos = c
        .bd
        .prepare("SELECT id,nombre,texto FROM nube_archivos WHERE persona=? ORDER BY creado,id")?
        .query_map([c.persona.id], |r| {
            Ok((
                r.get::<_, i64>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut lista = vec![];
    for (id, nombre, texto) in archivos {
        let suyas: Vec<Value> = maquinas(c, id)?
            .iter()
            .map(|m| json!({"id":m.id,"nombre":m.nombre,"estado":m.estado,"aviso":m.aviso}))
            .collect();
        lista.push(json!({"id":id,"nombre":nombre,"texto":texto,"maquinas":suyas}));
    }
    let mut res = json!({
        "puede": puede(c)?,
        "plantillas": plantillas(c)?.iter().map(|p| json!({"id":p.id,"nombre":p.nombre})).collect::<Vec<_>>(),
        "topes": {"archivo": formato::POR_ARCHIVO, "persona": POR_PERSONA},
        "archivos": lista,
    });
    if c.persona.rol >= Rol::Docente {
        res["grupos"] = permisos_de(c)?;
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}
