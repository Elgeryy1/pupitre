//! Prácticas: enunciado, plantilla y criterios que se comprueban dentro del escritorio. Un reparto se queda con una copia de los
//! criterios. La nota siempre es propuesta: la aprueba una persona, de una en una, y el alumnado solo ve la copia que se publicó.
use super::*;
use comprobaciones::{
    Modo, linea, mismo, nada, o_vacio, parrafo, por, puntuar, redondo, revisar, suma, volcar,
};
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};
use recursos::{Fallo, Res, conflicto, falta, mal, resolver};
use rusqlite::{Params, params_from_iter};
use sesion::consultas::{filas, gobierna};
use std::collections::{HashMap, HashSet};
mod atascados;
pub(super) mod comprobaciones;
mod fondo;
mod guardia;
mod guiones;
pub(super) mod huecos;
mod laboratorio;
mod maleta;
pub(super) mod repartos;
pub(super) use fondo::{Memoria, Turnos, despachar, retomar};
pub(super) use laboratorio::al_ordenar;

const FORMATO: &str = "pupitre-practica";
const VERSION: i64 = 1;
const VERSION_HUECOS: i64 = 2;
const MAX_PROPUESTAS: i64 = 20;
const EN_MARCHA: &str = "('encender','encendiendo','espera','corrigiendo')";

/// Lo que también se puede pedir con una clave de API, y después puede haber algo que corregir.
pub(super) fn es_ruta(camino: &[&str]) -> bool {
    matches!(
        camino,
        [
            "practicas" | "repartos" | "propuestas" | "laboratorio" | "maletas",
            ..
        ]
    )
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if camino.contains(&"") {
        return None;
    }
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let (pone, quita) = (*m == Method::POST, *m == Method::DELETE);
    let d = |f| Some(Ruta::nueva(Rol::Docente, f));
    match camino {
        ["laboratorio", ..] => laboratorio::ruta(m, camino),
        ["guardia", ..] => guardia::ruta(m, camino),
        ["maletas", ..] => maleta::ruta(m, camino),
        ["practicas"] if lee => d(|c| resolver(lista(c))),
        ["practicas"] if pone => d(|c| resolver(nueva(c))),
        ["practicas", "tipos"] if lee => d(|_| {
            let t = comprobaciones::tipos().clone();
            Ok(Cambio::json(StatusCode::OK, t, None))
        }),
        ["practicas", "huecos"] if lee => {
            d(|_| Ok(Cambio::json(StatusCode::OK, huecos::catalogo(), None)))
        }
        ["practicas", "importar"] if pone => d(|c| resolver(importar(c))),
        ["practicas", _] if lee => d(|c| resolver(ver(c))),
        ["practicas", _] if pone => d(|c| resolver(editar(c))),
        ["practicas", _] if quita => d(|c| resolver(borrar(c))),
        ["practicas", _, "exportar"] if lee => d(|c| resolver(exportar(c))),
        ["practicas", _, "prueba"] if lee => d(|c| resolver(prueba(c))),
        ["practicas", _, "duplicar"] if pone => d(|c| resolver(duplicar(c))),
        ["practicas", _, "revisada"] if pone => d(|c| resolver(revisada(c))).map(Ruta::en_persona),
        ["practicas", _, "probar"] if pone => d(|c| resolver(probar(c))),
        ["practicas", _, "repartir"] if pone => d(|c| resolver(repartos::repartir(c))),
        ["practicas", _, "propuestas"] if pone => d(|c| resolver(proponer_criterios(c))),
        ["propuestas", _, "aceptar"] if pone => d(|c| resolver(aceptar(c))).map(Ruta::en_persona),
        ["propuestas", _, "descartar"] if pone => d(|c| resolver(descartar(c))),
        ["repartos", "mios"] if lee => {
            Some(Ruta::nueva(Rol::Alumno, |c| resolver(repartos::mios(c))))
        }
        ["repartos", _, "comprobar"] if pone => Some(Ruta::nueva(Rol::Alumno, |c| {
            resolver(repartos::comprobar(c))
        })),
        ["repartos", _] if lee => d(|c| resolver(repartos::ver(c))),
        ["repartos", _] if quita => d(|c| resolver(repartos::borrar(c))),
        ["repartos", _, "atascados"] if lee => d(|c| resolver(atascados::ver(c))),
        ["repartos", _, "carrera"] if lee => d(|c| resolver(repartos::carrera(c))),
        ["repartos", _, "notas.csv"] if lee => d(|c| resolver(repartos::notas(c))),
        ["repartos", _, "personas", n] if lee && numero(n) => {
            d(|c| resolver(repartos::ver_persona(c)))
        }
        ["repartos", _, "corregir"] if pone => d(|c| resolver(repartos::corregir(c))),
        ["repartos", _, "parar"] if pone => d(|c| resolver(repartos::parar(c))),
        ["repartos", _, "opciones"] if pone => d(|c| resolver(repartos::cambiar_opciones(c))),
        ["repartos", _, "actualizar"] if pone => d(|c| resolver(repartos::actualizar(c))),
        ["repartos", _, "propuestas"] if pone => d(|c| resolver(repartos::proponer(c))),
        ["repartos", _, "aprobar"] if pone => {
            d(|c| resolver(repartos::aprobar(c))).map(Ruta::en_persona)
        }
        ["repartos", _, "publicar"] if pone => {
            d(|c| resolver(repartos::publicar(c))).map(Ruta::en_persona)
        }
        ["repartos", _, "retirar"] if pone => {
            d(|c| resolver(repartos::retirar(c))).map(Ruta::en_persona)
        }
        _ => None,
    }
}

/// Título y práctica de un reparto, para quien lo tiene repartido o manda en él.
pub(super) fn de_quien(c: &Contexto<'_>, reparto: &str) -> Res<(String, String)> {
    let x = match repartos::suyos(c, Some(reparto))?.into_iter().next() {
        Some(x) => x,
        None if c.persona.rol >= Rol::Docente => {
            repartos::el_reparto(c, reparto, false)?;
            uno(
                c.bd,
                "SELECT * FROM practica_repartos WHERE id=?",
                [reparto],
            )?
            .unwrap_or_default()
        }
        None => return falta("Esa práctica no existe."),
    };
    Ok((t(&x, "titulo").to_owned(), t(&x, "practica").to_owned()))
}

// Filas
fn uno(bd: &Connection, sql: &str, args: impl Params) -> Result<Option<Value>, Error> {
    Ok(filas(bd, sql, args)?.into_iter().next())
}
fn t<'a>(v: &'a Value, k: &str) -> &'a str {
    v[k].as_str().unwrap_or_default()
}
/// Una columna que guarda JSON.
fn leido(v: &Value) -> Result<Value, Error> {
    Ok(match v.as_str() {
        Some(s) => serde_json::from_str(s)?,
        None => Value::Null,
    })
}
fn varios(v: &Value) -> Result<Vec<Value>, Error> {
    Ok(match leido(v)? {
        Value::Array(l) => l,
        _ => vec![],
    })
}
/// `{k: x[k] for k in claves}`
fn solo(x: &Value, claves: &[&str]) -> Value {
    let l = claves.iter().map(|k| ((*k).to_owned(), x[*k].clone()));
    Value::Object(l.collect())
}
/// `{**a, **b}`
fn junta(a: &mut Value, b: Value) {
    if let (Some(a), Value::Object(b)) = (a.as_object_mut(), b) {
        a.extend(b);
    }
}
fn guardar(v: &[Value]) -> String {
    volcar(&json!(v), Modo::Guardar)
}
fn bien(nota: String) -> Res<Cambio> {
    Ok(Cambio::bien(&nota))
}
/// Con una clave de API nadie ha leído lo que llega.
fn por_api(c: &Contexto<'_>) -> bool {
    c.huella.starts_with("api:")
}

/// Cambia si cambia lo que se comprueba: una prueba hecha con otra orden ya no dice nada.
fn huella(x: &Value) -> String {
    sesion::sha256(&volcar(&x["comprobacion"], Modo::Firmar))[..16].to_owned()
}
fn es_orden(x: &Value) -> bool {
    x["comprobacion"]["tipo"] == "orden"
}

/// De quién es algo que se ha quedado sin despliegue, o una práctica.
fn alcanza(c: &Contexto<'_>, autor: &Value) -> Result<bool, Error> {
    Ok(c.persona.rol == Rol::Admin
        || match autor.as_i64() {
            Some(a) => c.persona.alcanza(c.bd, a)?,
            None => false,
        })
}
/// ¿La puede eliminar quien pregunta?
pub(super) fn alcanzada(c: &Contexto<'_>, id: &str) -> bool {
    la_practica(c, id).is_ok()
}
pub(super) fn repartida(c: &Contexto<'_>, id: &str) -> bool {
    repartos::el_reparto(c, id, false).is_ok()
}

/// La fila y sus criterios.
fn la_practica(c: &Contexto<'_>, id: &str) -> Res<Practica> {
    let x = uno(c.bd, "SELECT * FROM practicas WHERE id=?", [id])?;
    match x {
        Some(x) if alcanza(c, &x["autor"])? => {
            let criterios = varios(&x["criterios"])?;
            Ok((x, criterios))
        }
        _ => falta("Esa práctica no existe."),
    }
}

struct Leida {
    titulo: String,
    enunciado: String,
    plantilla: Option<String>,
    criterios: Vec<Value>,
    huecos: Vec<Value>,
}
fn leer(c: &Contexto<'_>, d: &Value, antes: Option<&Value>) -> Res<Leida> {
    let titulo = linea(&d["titulo"], "el título", 60, false)?;
    let enunciado = parrafo(&o_vacio(&d["enunciado"]), "el enunciado", 20000, true)?;
    // Quien no habla de huecos (una clave de API, un programa de antes) deja los que había.
    let huecos = match (d.get("huecos"), antes) {
        (Some(v), _) => huecos::definir(v)?,
        (None, Some(a)) => huecos::de_practica(c.bd, t(a, "id"))?,
        (None, None) => vec![],
    };
    if !huecos.is_empty() && titulo.contains("{{") {
        return mal("En el título no se pueden poner huecos.");
    }
    huecos::revisar_texto(&enunciado, &huecos, "el enunciado")?;
    let criterios = match &d["criterios"] {
        v if nada(v) => vec![],
        v => huecos::revisar_con(v, &huecos)?,
    };
    let p = &d["plantilla"];
    let plantilla = if nada(p) {
        None
    } else {
        if antes.is_none_or(|a| a["plantilla"] != *p) {
            let id = p.as_str().unwrap_or_default();
            let x = uno(
                c.bd,
                "SELECT dueno FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
                [id],
            )?;
            let suya = match x {
                Some(x) => c
                    .persona
                    .accesible(c.bd, "plantilla", id, x["dueno"].as_i64())?,
                None => false,
            };
            if !suya {
                return mal("Elige una plantilla disponible.");
            }
        }
        p.as_str().map(str::to_owned)
    };
    if despliegues::largo(&json!(criterios)) > 120000 {
        return mal("Los criterios ocupan demasiado. Acorta las órdenes.");
    }
    Ok(Leida {
        titulo,
        enunciado,
        plantilla,
        criterios,
        huecos,
    })
}
fn apuntar(c: &Contexto<'_>, x: &Leida, dudoso: bool) -> Res<String> {
    let id = crear::clave();
    c.bd.execute(
        "INSERT INTO practicas(id,titulo,enunciado,plantilla,criterios,autor,creado,cambiado,revisar) VALUES(?1,?2,?3,?4,?5,?6,?7,?7,?8)",
        params![id, x.titulo, x.enunciado, x.plantilla, guardar(&x.criterios), c.persona.id, c.ahora, dudoso && x.criterios.iter().any(es_orden)],
    )?;
    huecos::guardar_de(c.bd, &id, &x.huecos)?;
    Ok(id)
}

fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (donde, args) = c.persona.alcance("q");
    let mut l = filas(
        c.bd,
        &format!("SELECT x.id, x.titulo, x.plantilla, x.criterios, x.creado, x.cambiado, x.revisar, x.autor, q.nombre autor_nombre, t.nombre plantilla_nombre, (SELECT COUNT(*) FROM practica_propuestas s WHERE s.practica=x.id) propuestas
            FROM practicas x LEFT JOIN personas q ON q.id=x.autor LEFT JOIN plantillas t ON t.id=x.plantilla WHERE {donde} ORDER BY x.cambiado DESC LIMIT 300"),
        params_from_iter(args),
    )?;
    for x in &mut l {
        let cs = varios(&x["criterios"])?;
        if let Some(o) = x.as_object_mut() {
            o.remove("criterios");
        }
        let maximo = suma(cs.iter().map(|y| &y["puntos"]));
        junta(x, json!({"n":cs.len(),"maximo":maximo}));
        let n = huecos::de_practica(c.bd, t(x, "id"))?.len();
        if n > 0 {
            x["huecos"] = json!(n);
        }
        let guia = guia::pasos_publicados(c.bd, t(x, "id"))?;
        if guia > 0 {
            x["guia"] = json!(guia);
        }
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"practicas":l,"repartos":repartos::lista(c)?}),
        None,
    ))
}

fn nueva(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = leer(c, c.datos, None)?;
    let id = apuntar(c, &x, por_api(c))?;
    let nota = format!("Crea la práctica «{}»", x.titulo);
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id}),
        Some(nota),
    ))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, cs) = la_practica(c, c.camino[1])?;
    let claves = [
        "id",
        "titulo",
        "enunciado",
        "plantilla",
        "revisar",
        "cambiado",
    ];
    let mut res = solo(&x, &claves);
    let suyas = propuestas(c.bd, "practica=?", [t(&x, "id")])?;
    junta(
        &mut res,
        json!({"pasadas":pasadas(&x, &cs)?,"propuestas":suyas,"criterios":cs}),
    );
    let defs = huecos::de_practica(c.bd, t(&x, "id"))?;
    if !defs.is_empty() {
        res["ejemplo"] = Value::Object(huecos::ejemplo(&defs));
        res["huecos"] = json!(defs);
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn editar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (antes, viejos) = la_practica(c, c.camino[1])?;
    let x = leer(c, c.datos, Some(&antes))?;
    let visto = &c.datos["cambiado"];
    if visto.is_number() && !mismo(visto, &antes["cambiado"]) {
        return conflicto(
            "Esta práctica ha cambiado mientras la editabas. Ciérrala y vuelve a abrirla.".into(),
        );
    }
    // Con una clave de API nadie ha leído las órdenes: queda pendiente si trae alguna que no estaba.
    let ya = viejos.iter().map(huella).collect::<HashSet<_>>();
    let ordenes = || x.criterios.iter().filter(|x| es_orden(x));
    let dudoso = antes["revisar"] != 0 || por_api(c) && ordenes().any(|x| !ya.contains(&huella(x)));
    // Un borrador sin aprobar sigue sin poderse repartir aunque se le quiten las órdenes.
    let borrador = laboratorio::pendiente(c.bd, t(&antes, "id"))?;
    c.bd.execute(
        "UPDATE practicas SET titulo=?, enunciado=?, plantilla=?, criterios=?, cambiado=?, revisar=? WHERE id=?",
        params![x.titulo, x.enunciado, x.plantilla, guardar(&x.criterios), c.ahora, borrador || dudoso && ordenes().count() > 0, t(&antes, "id")],
    )?;
    // Lo que se probó con otros datos de ejemplo ya no dice nada.
    if huecos::de_practica(c.bd, t(&antes, "id"))? != x.huecos {
        c.bd.execute(
            "UPDATE practicas SET pasadas='{}' WHERE id=?",
            [t(&antes, "id")],
        )?;
        huecos::guardar_de(c.bd, t(&antes, "id"), &x.huecos)?;
    }
    bien(format!("Cambia la práctica «{}»", x.titulo))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, _) = la_practica(c, c.camino[1])?;
    c.bd.execute("DELETE FROM practicas WHERE id=?", [t(&x, "id")])?;
    bien(format!("Elimina la práctica «{}»", t(&x, "titulo")))
}

fn duplicar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, criterios) = la_practica(c, c.camino[1])?;
    laboratorio::repartible(c, t(&x, "id"))?;
    let titulo = t(&x, "titulo").chars().take(52).collect::<String>() + " (copia)";
    let copia = Leida {
        titulo,
        enunciado: t(&x, "enunciado").into(),
        plantilla: x["plantilla"].as_str().map(str::to_owned),
        criterios,
        huecos: huecos::de_practica(c.bd, t(&x, "id"))?,
    };
    guia::cabe_copia(c, t(&x, "id"))?;
    let id = apuntar(c, &copia, x["revisar"] != 0)?;
    guia::copiar(c.bd, t(&x, "id"), &id)?;
    let nota = format!("Crea la práctica «{}»", copia.titulo);
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id}),
        Some(nota),
    ))
}

fn revisada(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, _) = la_practica(c, c.camino[1])?;
    if laboratorio::pendiente(c.bd, t(&x, "id"))? {
        return conflicto("Es un borrador de tu asistente: se aprueba desde «Borradores».".into());
    }
    c.bd.execute("UPDATE practicas SET revisar=0 WHERE id=?", [t(&x, "id")])?;
    bien(format!(
        "Da por revisadas las órdenes de «{}»",
        t(&x, "titulo")
    ))
}

/// Un archivo que se descarga, con el nombre que ha puesto una persona.
fn adjunto(tipo: &'static str, texto_: String, nombre: &str, fin: &str) -> Res<Respuesta> {
    const LIBRES: &AsciiSet = &NON_ALPHANUMERIC
        .remove(b'_')
        .remove(b'.')
        .remove(b'-')
        .remove(b'~')
        .remove(b'/');
    let mut r = texto(StatusCode::OK, tipo, texto_);
    let nombre = utf8_percent_encode(nombre, LIBRES);
    let v = format!("attachment; filename*=UTF-8''{nombre}{fin}");
    r.headers_mut().insert(
        header::CONTENT_DISPOSITION,
        v.parse().map_err(|_| Error::from("Nombre no válido."))?,
    );
    crate::archivos::cabeceras(&mut r, "no-store");
    Ok(r)
}
fn nombre_de(titulo: &str, si_no: &str) -> String {
    let n = tareas::archivos::ruta_limpia(&titulo.replace('/', "-"));
    if n.is_empty() { si_no.into() } else { n }
}

fn exportar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, mut cs) = la_practica(c, c.camino[1])?;
    let de = "SELECT nombre FROM plantillas WHERE id=?";
    let plantilla = uno(c.bd, de, [x["plantilla"].as_str()])?;
    for y in &mut cs {
        if let Some(o) = y.as_object_mut() {
            o.remove("id");
        }
    }
    let mut d = json!({"formato":FORMATO,"version":VERSION,"titulo":x["titulo"],"enunciado":x["enunciado"],
        "plantilla":plantilla.map(|p| p["nombre"].clone()),"criterios":cs});
    // Con huecos es otra versión: quien no los entiende la rechaza, en vez de enseñar `{{puerto}}` al alumnado.
    let defs = huecos::de_practica(c.bd, t(&x, "id"))?;
    if !defs.is_empty() {
        d["version"] = json!(VERSION_HUECOS);
        d["huecos"] = json!(defs);
    }
    let respuesta = adjunto(
        "application/json; charset=utf-8",
        volcar(&d, Modo::Leer),
        &nombre_de(t(&x, "titulo"), "practica"),
        ".pupitre.json",
    )?;
    Ok(Cambio {
        respuesta,
        registro: None,
    })
}

fn importar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    if d["formato"] != FORMATO {
        return mal("Ese archivo no es una práctica de Pupitre.");
    }
    let v = &d["version"];
    let con_huecos = v.as_i64() == Some(VERSION_HUECOS) && !nada(&d["huecos"]);
    if v.is_u64() && !con_huecos && v.as_i64().is_none_or(|n| n > VERSION) {
        return mal(
            "Esa práctica es de una versión más nueva de Pupitre. Actualiza Pupitre para importarla.",
        );
    }
    if v.as_i64().is_none_or(|n| n < 1) {
        return mal("Ese archivo está dañado: no dice su versión.");
    }
    let nombre = t(d, "plantilla");
    let mut suya = Value::Null;
    if !nombre.is_empty() {
        for x in filas(
            c.bd,
            "SELECT id,dueno FROM plantillas WHERE nombre=? AND estado='lista' AND activa=1 ORDER BY creado DESC",
            [nombre],
        )? {
            if c.persona
                .accesible(c.bd, "plantilla", t(&x, "id"), x["dueno"].as_i64())?
            {
                suya = x["id"].clone();
                break;
            }
        }
    }
    let aviso = if nombre.is_empty() || !suya.is_null() {
        String::new()
    } else {
        let n = nombre.chars().take(60).collect::<String>();
        format!("No tienes la plantilla «{n}»: elige otra.")
    };
    let mut d = d.clone();
    d["plantilla"] = suya;
    if !con_huecos && let Some(o) = d.as_object_mut() {
        o.remove("huecos");
    }
    let x = leer(c, &d, None)?;
    let id = apuntar(c, &x, true)?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id,"aviso":aviso}),
        Some(format!("Importa la práctica «{}»", x.titulo)),
    ))
}

// Lo que viaja con una plantilla a otro Pupitre: solo lo que escribió quien enseña, nada de alumnado ni repartos.
/// Las de esa persona sobre esa plantilla.
pub(super) fn para_llevar(
    bd: &Connection,
    plantilla: &str,
    autor: i64,
) -> Result<Vec<Value>, Error> {
    let mut l = filas(
        bd,
        "SELECT titulo,enunciado,criterios FROM practicas WHERE plantilla=? AND autor=? ORDER BY creado LIMIT 50",
        params![plantilla, autor],
    )?;
    for x in &mut l {
        let mut cs = varios(&x["criterios"])?;
        for y in cs.iter_mut().filter_map(Value::as_object_mut) {
            y.remove("id");
        }
        x["criterios"] = json!(cs);
    }
    Ok(l)
}
/// Una que llega en un archivo, con las mismas reglas que si se escribiera a mano. Los identificadores, nuevos.
pub(super) fn de_fuera(x: &Value) -> Option<Value> {
    let mut criterios = match &x["criterios"] {
        Value::Array(l) => l.clone(),
        _ => return None,
    };
    for y in criterios.iter_mut().filter_map(Value::as_object_mut) {
        y.remove("id");
    }
    let titulo = linea(&x["titulo"], "el título", 60, false).ok()?;
    let enunciado = parrafo(&o_vacio(&x["enunciado"]), "el enunciado", 20000, true).ok()?;
    let criterios = revisar(&json!(criterios)).ok()?;
    (despliegues::largo(&json!(criterios)) <= 120000)
        .then(|| json!({"titulo":titulo,"enunciado":enunciado,"criterios":criterios}))
}
/// Con órdenes, queda pendiente de que alguien las lea antes de usarla.
pub(super) fn poner(
    bd: &Connection,
    x: &Value,
    plantilla: &str,
    autor: i64,
    ahora: f64,
) -> Result<(), Error> {
    let criterios = x["criterios"].as_array().cloned().unwrap_or_default();
    bd.execute(
        "INSERT INTO practicas(id,titulo,enunciado,plantilla,criterios,autor,creado,cambiado,revisar) VALUES(?1,?2,?3,?4,?5,?6,?7,?7,?8)",
        params![crear::clave(), t(x, "titulo"), t(x, "enunciado"), plantilla, guardar(&criterios), autor, ahora, criterios.iter().any(es_orden)],
    )?;
    Ok(())
}

// Probar antes de repartir: recién creado el escritorio no debería cumplirse nada; resuelto, todo
/// `{vacia|resuelta: {cuando, criterios: {id: pasa}}}`, sin lo que se probó con otra comprobación.
fn pasadas(x: &Value, criterios: &[Value]) -> Result<Value, Error> {
    let ahora = criterios
        .iter()
        .map(|y| (t(y, "id"), huella(y)))
        .collect::<HashMap<_, _>>();
    let mut res = leido(&x["pasadas"])?;
    for (_, v) in res.as_object_mut().into_iter().flatten() {
        let mut buenos = json!({});
        for (id, y) in v["criterios"].as_object().into_iter().flatten() {
            if ahora.get(id.as_str()).is_some_and(|h| y[0] == h.as_str()) {
                buenos[id] = y[1].clone();
            }
        }
        *v = json!({"cuando":v["cuando"],"criterios":buenos});
    }
    Ok(res)
}

fn probar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, criterios) = la_practica(c, c.camino[1])?;
    let id = t(c.datos, "escritorio");
    let e = fondo::Maquina::leer(c.bd, id)?;
    let Some(e) = e.filter(|e| e.dueno == Some(c.persona.id)) else {
        return falta("Elige un escritorio tuyo.");
    };
    aula::puede(c, id, false)?;
    let pasada = c
        .datos
        .get("pasada")
        .map_or(Some("resuelta"), Value::as_str);
    let Some(pasada @ ("vacia" | "resuelta")) = pasada else {
        return mal("Elige cómo está el escritorio: recién creado o resuelto.");
    };
    if criterios.is_empty() {
        return conflicto("Añade antes algún criterio.".into());
    }
    if e.estado != "listo" {
        return conflicto("Inicia ese escritorio y espera a que esté listo.".into());
    }
    let clave = (t(&x, "id").to_owned(), c.persona.id);
    let base = json!({"pasada":pasada,"escritorio":id,"cuando":c.ahora});
    let huellas = criterios.iter().map(huella).collect::<Vec<_>>();
    let defs = huecos::de_practica(c.bd, t(&x, "id"))?;
    let criterios = if defs.is_empty() {
        criterios
    } else {
        huecos::rellenar(&criterios, &huecos::ejemplo(&defs))?
    };
    let nota = format!("Prueba la práctica «{}» en «{}»", t(&x, "titulo"), e.nombre);
    if !c
        .aula
        .practicas
        .probar(clave, (base, huellas), e, criterios)
    {
        return conflicto("Ya se está probando.".into());
    }
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(nota),
    ))
}

fn prueba(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, cs) = la_practica(c, c.camino[1])?;
    let clave = (t(&x, "id").to_owned(), c.persona.id);
    let mut res = c.aula.practicas.prueba(&clave);
    junta(&mut res, json!({"pasadas":pasadas(&x, &cs)?}));
    let defs = huecos::de_practica(c.bd, t(&x, "id"))?;
    if !defs.is_empty() {
        res["datos"] = Value::Object(huecos::ejemplo(&defs));
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn sin_revisar(x: &Value) -> Res<()> {
    if x["revisar"] != 0 {
        return conflicto("Esta práctica trae órdenes que nadie ha revisado. Ábrela en el portal, léelas y confírmalo antes de usarla con la clase.".into());
    }
    Ok(())
}

// Hueco para un agente externo: propone y nunca decide. Aceptar y aprobar piden la sesión del portal: no vale una clave de API
fn propuestas(bd: &Connection, donde: &str, args: impl Params) -> Result<Vec<Value>, Error> {
    let mut l = filas(
        bd,
        &format!(
            "SELECT id, persona, de, usuario, motivo, datos, creado FROM practica_propuestas WHERE {donde} ORDER BY creado"
        ),
        args,
    )?;
    for s in &mut l {
        s["datos"] = leido(&s["datos"])?;
    }
    Ok(l)
}
fn proponer(
    c: &Contexto<'_>,
    datos: &Value,
    practica: Option<&str>,
    reparto: Option<&str>,
    persona: Option<i64>,
) -> Res<Cambio> {
    let de = linea(&c.datos["de"], "quién lo propone («de»)", 40, false)?;
    let motivo = parrafo(&o_vacio(&c.datos["motivo"]), "el motivo", 1000, true)?;
    let hay: i64 = c.bd.query_row(
        "SELECT COUNT(*) FROM practica_propuestas WHERE practica IS ? AND reparto IS ? AND persona IS ?",
        params![practica, reparto, persona],
        |r| r.get(0),
    )?;
    if hay >= MAX_PROPUESTAS {
        return conflicto("Hay demasiadas propuestas sin mirar. Acepta o descarta alguna.".into());
    }
    let id = crear::clave();
    c.bd.execute(
        "INSERT INTO practica_propuestas SELECT ?1,?2,?3,?4,?5,usuario,?6,?7,?8 FROM personas WHERE id=?9",
        params![id, practica, reparto, persona, de, motivo, volcar(datos, Modo::Guardar), c.ahora, c.persona.id],
    )?;
    Ok(Cambio::json(StatusCode::CREATED, json!({"id":id}), None))
}
fn proponer_criterios(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, _) = la_practica(c, c.camino[1])?;
    let defs = huecos::de_practica(c.bd, t(&x, "id"))?;
    let l = huecos::revisar_con(&c.datos["criterios"], &defs)?;
    if l.is_empty() {
        return mal("Propón al menos un criterio.");
    }
    proponer(c, &json!({"criterios":l}), Some(t(&x, "id")), None, None)
}

/// La fila de una práctica y sus criterios.
type Practica = (Value, Vec<Value>);
/// La propuesta y, si es de una práctica, la práctica.
fn la_propuesta(c: &Contexto<'_>) -> Res<(Value, Option<Practica>)> {
    let no = "Esa propuesta no existe.";
    let sql = "SELECT * FROM practica_propuestas WHERE id=?";
    let Some(s) = uno(c.bd, sql, [c.camino[1]])? else {
        return falta(no);
    };
    let suya = match s["practica"].as_str() {
        Some(i) => la_practica(c, i).map(Some),
        None => repartos::el_reparto(c, t(&s, "reparto"), false).map(|_| None),
    };
    match suya {
        Ok(x) => Ok((s, x)),
        Err(Fallo::Interno(e)) => Err(Fallo::Interno(e)),
        Err(_) => falta(no),
    }
}
fn aceptar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (s, x) = la_propuesta(c)?;
    let Some((x, mut criterios)) = x else {
        return conflicto(
            "Un comentario propuesto se usa al aprobar la nota de esa persona.".into(),
        );
    };
    let mut nuevos = match leido(&s["datos"])?["criterios"].take() {
        Value::Array(l) => l,
        _ => vec![],
    };
    for y in &mut nuevos {
        y["id"] = Value::Null;
    }
    let n = nuevos.len();
    let defs = huecos::de_practica(c.bd, t(&x, "id"))?;
    criterios.append(&mut nuevos);
    c.bd.execute(
        "UPDATE practicas SET criterios=?, cambiado=? WHERE id=?",
        params![
            guardar(&huecos::revisar_con(&json!(criterios), &defs)?),
            c.ahora,
            t(&x, "id")
        ],
    )?;
    c.bd.execute("DELETE FROM practica_propuestas WHERE id=?", [t(&s, "id")])?;
    bien(format!(
        "Acepta {n} criterios propuestos por «{}» en «{}»",
        t(&s, "de"),
        t(&x, "titulo")
    ))
}
fn descartar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (s, _) = la_propuesta(c)?;
    c.bd.execute("DELETE FROM practica_propuestas WHERE id=?", [t(&s, "id")])?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}
