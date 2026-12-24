//! Empresa de guardia: el alumnado es el informático de una empresa inventada. Le llegan incidencias a una bandeja, los
//! servicios de su máquina se vigilan desde el portal y tiene que decidir qué atiende antes. La nota la pone el docente.
//! El guion y las órdenes de las averías solo salen por las rutas de quien da clase. Quien usa el escritorio es administrador
//! en él y puede engañar al vigilante: es una práctica, no una prueba infalible.
use super::*;
use comprobaciones::revisar;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
mod ejemplos;
mod fondo;
mod guion;

const MAX_RESPUESTAS: usize = 10;

#[derive(Default, Serialize, Deserialize)]
struct Servicio {
    bien: Option<bool>,
    /// El reloj del turno la última vez que se supo cómo estaba.
    visto: Option<f64>,
    vigilado: f64,
    caido: f64,
}

#[derive(Serialize, Deserialize)]
struct Incidencia {
    entregada: f64,
    /// "", "curso" o "resuelta": lo que dice quien la atiende.
    marca: String,
    marcada: Option<f64>,
    resuelta: Option<f64>,
    comprobada: bool,
    /// La dio por resuelta y el vigilante no lo vio así.
    negada: bool,
    respuestas: Vec<(f64, String)>,
}
impl Incidencia {
    fn nueva(entregada: f64) -> Self {
        Self {
            entregada,
            marca: String::new(),
            marcada: None,
            resuelta: None,
            comprobada: false,
            negada: false,
            respuestas: vec![],
        }
    }
}

/// Lo de una persona en un turno.
#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
struct Datos {
    montado: bool,
    fallos: u32,
    aviso: String,
    /// Averías puestas en su máquina, e intentos fallidos de las demás.
    puestas: BTreeSet<String>,
    intentos: BTreeMap<String, u32>,
    servicios: BTreeMap<String, Servicio>,
    incidencias: BTreeMap<String, Incidencia>,
    nota: Option<f64>,
    comentario: String,
}

struct Puesto {
    escritorio: String,
    datos: Datos,
    mirado: f64,
}

fn puesto(bd: &Connection, turno: &str, persona: i64) -> Result<Option<Puesto>, Error> {
    let x = uno(
        bd,
        "SELECT escritorio,datos,mirado FROM guardia_puestos WHERE turno=? AND persona=?",
        params![turno, persona],
    )?;
    x.map(|x| {
        Ok(Puesto {
            escritorio: t(&x, "escritorio").to_owned(),
            datos: serde_json::from_str(t(&x, "datos"))?,
            mirado: x["mirado"].as_f64().unwrap_or(0.),
        })
    })
    .transpose()
}

fn personas_de(bd: &Connection, turno: &str) -> Result<Vec<i64>, Error> {
    Ok(bd
        .prepare("SELECT persona FROM guardia_puestos WHERE turno=? ORDER BY mirado, persona")?
        .query_map([turno], |r| r.get(0))?
        .collect::<rusqlite::Result<_>>()?)
}

fn guardar_datos(bd: &Connection, turno: &str, persona: i64, d: &Datos) -> Result<(), Error> {
    bd.execute(
        "UPDATE guardia_puestos SET datos=? WHERE turno=? AND persona=?",
        params![serde_json::to_string(d)?, turno, persona],
    )?;
    Ok(())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let (pone, quita) = (*m == Method::POST, *m == Method::DELETE);
    let d = |f| Some(Ruta::nueva(Rol::Docente, f));
    let a = |f| Some(Ruta::nueva(Rol::Alumno, f));
    match camino {
        ["guardia"] if lee => d(|c| resolver(portada(c))),
        ["guardia", "mias"] if lee => a(|c| resolver(mias(c))),
        ["guardia", "ejemplos"] if lee => d(|c| resolver(los_ejemplos(c))),
        ["guardia", "guiones"] if pone => d(|c| resolver(nuevo(c))),
        ["guardia", "guiones", _] if lee => d(|c| resolver(ver_guion(c))),
        ["guardia", "guiones", _] if pone => d(|c| resolver(cambiar(c))),
        ["guardia", "guiones", _] if quita => d(|c| resolver(borrar_guion(c))),
        ["guardia", "guiones", _, "lanzar"] if pone => d(|c| resolver(lanzar(c))),
        ["guardia", "turnos", _] if lee => d(|c| resolver(ver_turno(c))),
        ["guardia", "turnos", _] if quita => d(|c| resolver(borrar_turno(c))),
        [
            "guardia",
            "turnos",
            _,
            "pausar" | "seguir" | "terminar" | "limpiar",
        ] if pone => d(|c| resolver(mandar(c))),
        ["guardia", "turnos", _, "adelantar"] if pone => d(|c| resolver(adelantar(c))),
        ["guardia", "turnos", _, "personas", _] if lee => d(|c| resolver(ver_persona(c))),
        ["guardia", "turnos", _, "nota"] if pone => {
            d(|c| resolver(poner_nota(c))).map(Ruta::en_persona)
        }
        ["guardia", "turnos", _, "incidencias", _] if pone => a(|c| resolver(atender(c))),
        _ => None,
    }
}

/// Los guiones se ejecutan como administración en los escritorios del alumnado: los toca una persona, no un programa.
fn en_persona(c: &Contexto<'_>) -> Res<()> {
    if por_api(c) {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Los guiones de la guardia se preparan y se lanzan desde el portal, no con una clave de API.".into(),
        ));
    }
    Ok(())
}

fn preparar(bd: &Connection) -> Result<(), Error> {
    Ok(bd.execute_batch(include_str!("guardia/tablas.sql"))?)
}

fn json_ok(v: Value) -> Res<Cambio> {
    Ok(Cambio::json(StatusCode::OK, v, None))
}

// Guiones
fn el_guion(c: &Contexto<'_>) -> Res<(Value, Value)> {
    let no = "Ese guion no existe.";
    if !fondo::hay(c.bd)? {
        return falta(no);
    }
    let x = uno(
        c.bd,
        "SELECT * FROM guardia_guiones WHERE id=?",
        [c.camino[2]],
    )?;
    match x {
        Some(x) if alcanza(c, &x["autor"])? => {
            let ficha = leido(&x["ficha"])?;
            Ok((x, ficha))
        }
        _ => falta(no),
    }
}

fn nuevo(c: &mut Contexto<'_>) -> Res<Cambio> {
    en_persona(c)?;
    let ficha = guion::leer(c.datos)?;
    preparar(c.bd)?;
    let id = crear::clave();
    c.bd.execute(
        "INSERT INTO guardia_guiones(id,autor,ficha,creado,cambiado) VALUES(?1,?2,?3,?4,?4)",
        params![id, c.persona.id, ficha.to_string(), c.ahora],
    )?;
    let nota = format!("Guarda el guion de guardia «{}»", t(&ficha, "titulo"));
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id}),
        Some(nota),
    ))
}

fn ver_guion(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, mut ficha) = el_guion(c)?;
    ficha["id"] = x["id"].clone();
    json_ok(ficha)
}

fn cambiar(c: &mut Contexto<'_>) -> Res<Cambio> {
    en_persona(c)?;
    let (x, _) = el_guion(c)?;
    let ficha = guion::leer(c.datos)?;
    c.bd.execute(
        "UPDATE guardia_guiones SET ficha=?, cambiado=? WHERE id=?",
        params![ficha.to_string(), c.ahora, t(&x, "id")],
    )?;
    bien(format!(
        "Cambia el guion de guardia «{}»",
        t(&ficha, "titulo")
    ))
}

fn borrar_guion(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, ficha) = el_guion(c)?;
    c.bd.execute("DELETE FROM guardia_guiones WHERE id=?", [t(&x, "id")])?;
    bien(format!(
        "Elimina el guion de guardia «{}»",
        t(&ficha, "titulo")
    ))
}

fn los_ejemplos(_: &mut Contexto<'_>) -> Res<Cambio> {
    let l = ejemplos::todos()
        .iter()
        .map(guion::leer)
        .collect::<Res<Vec<_>>>()?;
    json_ok(json!(l))
}

// Turnos
/// El turno, si quien pregunta manda sobre esos escritorios, o lo lanzó y ya no existen.
fn el_turno(c: &Contexto<'_>) -> Res<(Value, Value)> {
    let no = "Ese turno no existe.";
    if !fondo::hay(c.bd)? {
        return falta(no);
    }
    let x = uno(
        c.bd,
        "SELECT * FROM guardia_turnos WHERE id=?",
        [c.camino[2]],
    )?;
    match x {
        Some(x) if gobernado(c, &x)? => {
            let ficha = leido(&x["ficha"])?;
            Ok((x, ficha))
        }
        _ => falta(no),
    }
}
fn gobernado(c: &Contexto<'_>, x: &Value) -> Result<bool, Error> {
    Ok(match gobierna(c.bd, c.persona, t(x, "despliegue"))? {
        Some(si) => si,
        None => alcanza(c, &x["autor"])?,
    })
}

/// Dónde se puede lanzar: los escritorios de cada despliegue que se gobierna, con la práctica repartida si la hay.
fn destinos(c: &Contexto<'_>) -> Result<Vec<Value>, Error> {
    let mut res = vec![];
    for x in filas(
        c.bd,
        "SELECT d.id despliegue, z.id pieza, d.nombre, z.nombre escritorio,
            (SELECT titulo FROM practica_repartos r WHERE r.despliegue=d.id AND r.pieza=z.id ORDER BY creado DESC LIMIT 1) practica
            FROM despliegues d JOIN despliegue_piezas z ON z.despliegue=d.id WHERE d.borrando=0 ORDER BY d.creado DESC, z.creado LIMIT 300",
        [],
    )? {
        if gobierna(c.bd, c.persona, t(&x, "despliegue"))? == Some(true) {
            res.push(x);
        }
    }
    Ok(res)
}

fn nombre_despliegue(bd: &Connection, id: &str) -> Result<Value, Error> {
    Ok(uno(bd, "SELECT nombre FROM despliegues WHERE id=?", [id])?
        .map_or(Value::Null, |d| d["nombre"].clone()))
}

fn portada(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (mut guiones, mut turnos) = (vec![], vec![]);
    if fondo::hay(c.bd)? {
        for x in filas(
            c.bd,
            "SELECT g.*, p.nombre autor_nombre FROM guardia_guiones g LEFT JOIN personas p ON p.id=g.autor ORDER BY g.cambiado DESC LIMIT 300",
            [],
        )? {
            if !alcanza(c, &x["autor"])? {
                continue;
            }
            let f = leido(&x["ficha"])?;
            let mut y = solo(&x, &["id", "autor", "autor_nombre", "cambiado"]);
            junta(
                &mut y,
                json!({"titulo":f["titulo"],"empresa":f["empresa"],"servicios":guion::lista(&f["servicios"]).len(),
                    "sucesos":guion::lista(&f["sucesos"]).len(),
                    "minutos":guion::lista(&f["sucesos"]).iter().filter_map(|s| s["minuto"].as_i64()).max()}),
            );
            guiones.push(y);
        }
        for x in filas(
            c.bd,
            "SELECT *, (SELECT COUNT(*) FROM guardia_puestos p WHERE p.turno=t.id) personas FROM guardia_turnos t ORDER BY creado DESC LIMIT 100",
            [],
        )? {
            if !gobernado(c, &x)? {
                continue;
            }
            let f = leido(&x["ficha"])?;
            let mut y = solo(
                &x,
                &["id", "estado", "minutos", "corrido", "creado", "personas"],
            );
            junta(
                &mut y,
                json!({"titulo":f["titulo"],"empresa":f["empresa"],"para":nombre_despliegue(c.bd, t(&x, "despliegue"))?}),
            );
            turnos.push(y);
        }
    }
    json_ok(json!({"guiones":guiones,"turnos":turnos,"destinos":destinos(c)?}))
}

fn lanzar(c: &mut Contexto<'_>) -> Res<Cambio> {
    en_persona(c)?;
    let (_, ficha) = el_guion(c)?;
    let d = c.datos;
    let despliegue = t(d, "despliegue");
    aula::el_despliegue(c.bd, c.persona, despliegue)?;
    let pieza = t(d, "pieza");
    if !c
        .bd
        .prepare("SELECT 1 FROM despliegue_piezas WHERE id=? AND despliegue=?")?
        .exists([pieza, despliegue])?
    {
        return mal("Elige uno de los escritorios de ese despliegue.");
    }
    let minutos = d["minutos"].as_i64();
    let Some(minutos) = minutos.filter(|m| (5..=guion::MAX_MINUTOS).contains(m)) else {
        return mal("El turno dura de 5 a 240 minutos.");
    };
    if c.bd
        .prepare("SELECT 1 FROM guardia_turnos WHERE pieza=? AND (estado<>'terminado' OR limpiar=1 AND EXISTS(SELECT 1 FROM guardia_puestos p WHERE p.turno=guardia_turnos.id AND json_extract(p.datos,'$.montado')))")?
        .exists([pieza])?
    {
        return conflicto("En esos escritorios ya hay un turno sin terminar.".into());
    }
    let id = crear::clave();
    c.bd.execute(
        "INSERT INTO guardia_turnos(id,ficha,despliegue,pieza,autor,creado,minutos,estado,corrido,ultimo,adelantos,limpiar) VALUES(?1,?2,?3,?4,?5,?6,?7,'curso',0,?6,'{}',0)",
        params![id, ficha.to_string(), despliegue, pieza, c.persona.id, c.ahora, minutos],
    )?;
    let nota = format!("Lanza la guardia «{}»", t(&ficha, "titulo"));
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id}),
        Some(nota),
    ))
}

fn mandar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, ficha) = el_turno(c)?;
    let (id, orden, estado) = (t(&x, "id"), c.camino[3], t(&x, "estado"));
    let titulo = t(&ficha, "titulo");
    let (nuevo, nota) = match (orden, estado) {
        ("pausar", "curso") => ("pausado", "Pausa"),
        ("seguir", "pausado") => ("curso", "Reanuda"),
        ("terminar", "curso" | "pausado") => ("terminado", "Termina"),
        ("limpiar", "terminado") => ("terminado", "Limpia los escritorios de"),
        _ => return conflicto("El turno no está para eso.".into()),
    };
    // Al reanudar, el reloj cuenta desde ahora: la pausa no corre.
    c.bd.execute(
        "UPDATE guardia_turnos SET estado=?, ultimo=?, limpiar=max(limpiar,?) WHERE id=?",
        params![nuevo, c.ahora, orden == "limpiar", id],
    )?;
    if orden == "limpiar" {
        c.bd.execute("UPDATE guardia_puestos SET mirado=0 WHERE turno=?", [id])?;
    }
    bien(format!("{nota} la guardia «{titulo}»"))
}

fn adelantar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, ficha) = el_turno(c)?;
    if x["estado"] != "curso" {
        return conflicto("El turno no está en marcha.".into());
    }
    let sid = t(c.datos, "suceso");
    let corrido = x["corrido"].as_f64().unwrap_or(0.);
    let mut adelantos = leido(&x["adelantos"])?;
    let Some(s) = guion::lista(&ficha["sucesos"])
        .iter()
        .find(|s| t(s, "id") == sid)
    else {
        return falta("Ese suceso no existe.");
    };
    if s["minuto"].as_f64().unwrap_or(0.) * 60. <= corrido || !adelantos[sid].is_null() {
        return conflicto("Ese suceso ya ha pasado.".into());
    }
    adelantos[sid] = json!(corrido);
    c.bd.execute(
        "UPDATE guardia_turnos SET adelantos=? WHERE id=?",
        params![adelantos.to_string(), t(&x, "id")],
    )?;
    c.bd.execute(
        "UPDATE guardia_puestos SET mirado=0 WHERE turno=?",
        [t(&x, "id")],
    )?;
    bien(format!("Adelanta «{}» en la guardia", t(s, "asunto")))
}

fn borrar_turno(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, ficha) = el_turno(c)?;
    c.bd.execute("DELETE FROM guardia_turnos WHERE id=?", [t(&x, "id")])?;
    bien(format!(
        "Elimina un turno de la guardia «{}»",
        t(&ficha, "titulo")
    ))
}

// Lo que se enseña
fn bandeja(ficha: &Value, d: &Datos) -> Vec<Value> {
    let mut l = vec![];
    for s in guion::lista(&ficha["sucesos"]) {
        let Some(i) = d.incidencias.get(t(s, "id")) else {
            continue;
        };
        let callada = t(s, "texto").is_empty();
        if callada {
            continue;
        }
        let mut y = solo(
            s,
            &["id", "de", "quien", "asunto", "texto", "prioridad", "plazo"],
        );
        junta(
            &mut y,
            json!({"entregada":i.entregada,"marca":i.marca,"resuelta":i.resuelta,"comprobada":i.comprobada,"negada":i.negada,
                "sola":!guion::lista(&s["resuelta"]).is_empty(),"respuestas":i.respuestas}),
        );
        l.push(y);
    }
    // Arriba lo que está sin resolver, y dentro de cada grupo lo último que ha llegado.
    let orden = |x: &Value| {
        (
            !x["resuelta"].is_null(),
            std::cmp::Reverse((x["entregada"].as_f64().unwrap_or(0.) * 1000.) as i64),
        )
    };
    l.sort_by_key(orden);
    l
}

fn servicios(ficha: &Value, d: &Datos) -> Vec<Value> {
    let l = guion::lista(&ficha["servicios"]).iter().map(|s| {
        let x = d.servicios.get(t(s, "id"));
        let (vigilado, caido) = x.map_or((0., 0.), |x| (x.vigilado, x.caido));
        let disponible = (vigilado > 0.).then(|| (100. * (1. - caido / vigilado)).round());
        json!({"nombre":s["nombre"],"bien":x.and_then(|x| x.bien),"vigilado":vigilado.round(),"caido":caido.round(),"disponible":disponible})
    });
    l.collect()
}

/// Qué se resolvió, en cuánto, y cómo han estado los servicios.
fn parte(ficha: &Value, d: &Datos) -> Value {
    let mut l = vec![];
    for s in guion::lista(&ficha["sucesos"]) {
        let Some(i) = d.incidencias.get(t(s, "id")) else {
            continue;
        };
        let tarda = i.resuelta.map(|r| (r - i.entregada).max(0.).round());
        let plazo = s["plazo"].as_f64().unwrap_or(0.) * 60.;
        let mut y = solo(s, &["asunto", "quien", "texto", "prioridad", "plazo"]);
        junta(
            &mut y,
            json!({"entregada":i.entregada,"resuelta":i.resuelta,"tarda":tarda,"comprobada":i.comprobada,"averia":!s["averia"].is_null(),
                "en_plazo":tarda.filter(|_| plazo > 0.).map(|t| t <= plazo),"respuestas":i.respuestas}),
        );
        l.push(y);
    }
    let resueltas = l.iter().filter(|x| !x["resuelta"].is_null()).count();
    json!({"resueltas":resueltas,"total":l.len(),"incidencias":l,"servicios":servicios(ficha, d),"nota":d.nota,"comentario":d.comentario})
}

fn mias(c: &mut Contexto<'_>) -> Res<Cambio> {
    if !fondo::hay(c.bd)? {
        return json_ok(json!([]));
    }
    let mut res = vec![];
    for x in filas(
        c.bd,
        "SELECT g.*, p.datos, p.escritorio, e.estado escritorio_estado FROM guardia_puestos p JOIN guardia_turnos g ON g.id=p.turno
            LEFT JOIN escritorios e ON e.id=p.escritorio AND e.dueno=p.persona WHERE p.persona=? ORDER BY g.creado DESC LIMIT 20",
        [c.persona.id],
    )? {
        let ficha = leido(&x["ficha"])?;
        let d: Datos = serde_json::from_str(t(&x, "datos")).map_err(Error::from)?;
        let mut y = solo(
            &x,
            &["id", "estado", "minutos", "corrido", "creado", "escritorio", "escritorio_estado"],
        );
        junta(
            &mut y,
            json!({"titulo":ficha["titulo"],"empresa":ficha["empresa"],"descripcion":ficha["descripcion"],
                "preparando":!d.montado && !t(&ficha, "montaje").is_empty() && x["estado"] != "terminado","aviso":d.aviso,
                "bandeja":bandeja(&ficha, &d),"servicios":servicios(&ficha, &d),
                "parte":(x["estado"] == "terminado").then(|| parte(&ficha, &d))}),
        );
        res.push(y);
    }
    json_ok(json!(res))
}

fn atender(c: &mut Contexto<'_>) -> Res<Cambio> {
    if c.bd
        .prepare("SELECT 1 FROM suplencias WHERE huella=?")?
        .exists([c.huella])?
    {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.".into(),
        ));
    }
    let no = "Esa incidencia no existe.";
    if !fondo::hay(c.bd)? {
        return falta(no);
    }
    let (turno, sid) = (c.camino[2], c.camino[4]);
    let x = uno(c.bd, "SELECT * FROM guardia_turnos WHERE id=?", [turno])?;
    let (Some(x), Some(mut p)) = (x, puesto(c.bd, turno, c.persona.id)?) else {
        return falta(no);
    };
    let ficha = leido(&x["ficha"])?;
    let suceso = guion::lista(&ficha["sucesos"])
        .iter()
        .find(|s| t(s, "id") == sid && !t(s, "texto").is_empty());
    let (Some(s), Some(i)) = (suceso, p.datos.incidencias.get_mut(sid)) else {
        return falta(no);
    };
    if x["estado"] != "curso" {
        return conflicto("El turno no está en marcha.".into());
    }
    let marca = match c.datos["marca"].as_str() {
        None => None,
        Some(m @ ("" | "curso" | "resuelta")) => Some(m),
        Some(_) => return mal("Marca la incidencia como nueva, en curso o resuelta."),
    };
    let respuesta = parrafo(&o_vacio(&c.datos["respuesta"]), "la respuesta", 500, true)?;
    if marca.is_none() && respuesta.is_empty() {
        return mal("Escribe una respuesta.");
    }
    let corrido = x["corrido"].as_f64().unwrap_or(0.);
    if !respuesta.is_empty() {
        if i.respuestas.len() >= MAX_RESPUESTAS {
            return conflicto("Ya has contestado muchas veces a esta incidencia.".into());
        }
        i.respuestas.push((corrido, respuesta));
    }
    if let Some(m) = marca {
        if i.resuelta.is_some() {
            return conflicto("Ya está resuelta.".into());
        }
        let sola = !guion::lista(&s["resuelta"]).is_empty();
        if m == "resuelta" && !sola && i.respuestas.is_empty() {
            return conflicto("Contesta antes de darla por resuelta.".into());
        }
        i.marca = m.to_owned();
        i.marcada = (m == "resuelta").then_some(corrido);
        i.negada = false;
        // Sin nada que comprobar, vale su palabra, y así queda dicho en el parte.
        if m == "resuelta" && !sola {
            i.resuelta = Some(corrido);
        }
    }
    guardar_datos(c.bd, turno, c.persona.id, &p.datos)?;
    // Que el vigilante pase cuanto antes.
    c.bd.execute(
        "UPDATE guardia_puestos SET mirado=0 WHERE turno=? AND persona=?",
        params![turno, c.persona.id],
    )?;
    json_ok(json!({"ok":true}))
}

fn ver_turno(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, ficha) = el_turno(c)?;
    let corrido = x["corrido"].as_f64().unwrap_or(0.);
    let adelantos = leido(&x["adelantos"])?;
    let sucesos = guion::lista(&ficha["sucesos"])
        .iter()
        .map(|s| {
            let mut y = solo(s, &["id", "minuto", "de", "quien", "asunto", "prioridad"]);
            let pasado = s["minuto"].as_f64().unwrap_or(0.) * 60. <= corrido
                || !adelantos[t(s, "id")].is_null();
            junta(
                &mut y,
                json!({"averia":!s["averia"].is_null(),"pasado":pasado}),
            );
            y
        })
        .collect::<Vec<_>>();
    let mut gente = vec![];
    for q in filas(
        c.bd,
        "SELECT p.persona, p.datos, p.escritorio, q.nombre, q.usuario, q.grupo, e.estado escritorio_estado FROM guardia_puestos p
            JOIN personas q ON q.id=p.persona LEFT JOIN escritorios e ON e.id=p.escritorio WHERE p.turno=? ORDER BY q.grupo, q.nombre",
        [t(&x, "id")],
    )? {
        let d: Datos = serde_json::from_str(t(&q, "datos")).map_err(Error::from)?;
        let mut y = solo(
            &q,
            &["persona", "nombre", "usuario", "grupo", "escritorio", "escritorio_estado"],
        );
        let resueltas = d.incidencias.values().filter(|i| i.resuelta.is_some()).count();
        junta(
            &mut y,
            json!({"montado":d.montado,"aviso":d.aviso,"servicios":servicios(&ficha, &d),"resueltas":resueltas,
                "recibidas":d.incidencias.len(),"nota":d.nota}),
        );
        gente.push(y);
    }
    let mut res = solo(
        &x,
        &["id", "estado", "minutos", "corrido", "creado", "limpiar"],
    );
    junta(
        &mut res,
        json!({"titulo":ficha["titulo"],"empresa":ficha["empresa"],"para":nombre_despliegue(c.bd, t(&x, "despliegue"))?,
            "sucesos":sucesos,"servicios":guion::lista(&ficha["servicios"]).iter().map(|s| s["nombre"].clone()).collect::<Vec<_>>(),
            "personas":gente}),
    );
    json_ok(res)
}

fn ver_persona(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, ficha) = el_turno(c)?;
    let persona = c.camino[4].parse().unwrap_or(0);
    let Some(p) = puesto(c.bd, t(&x, "id"), persona)? else {
        return falta("Esa persona no está en este turno.");
    };
    let mut y = parte(&ficha, &p.datos);
    junta(&mut y, json!({"persona":persona,"aviso":p.datos.aviso}));
    json_ok(y)
}

fn poner_nota(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, ficha) = el_turno(c)?;
    let d = c.datos;
    let persona = d["persona"].as_i64().unwrap_or(0);
    let Some(mut p) = puesto(c.bd, t(&x, "id"), persona)? else {
        return falta("Esa persona no está en este turno.");
    };
    let nota = d["nota"].as_f64();
    if !d["nota"].is_null() && !nota.is_some_and(|n| (0. ..=10.).contains(&n)) {
        return mal("La nota va de 0 a 10.");
    }
    p.datos.nota = nota;
    p.datos.comentario = parrafo(&o_vacio(&d["comentario"]), "el comentario", 2000, true)?;
    guardar_datos(c.bd, t(&x, "id"), persona, &p.datos)?;
    bien(format!("Pone nota en la guardia «{}»", t(&ficha, "titulo")))
}
