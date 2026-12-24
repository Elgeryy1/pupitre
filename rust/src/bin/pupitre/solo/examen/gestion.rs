//! Preparar exámenes, llevarlos mientras duran y lo que ve cada cual de ellos.
use super::{
    ciclo::{Entran, cables, completar, empezar, terminar_puesto},
    video, *,
};
use aula::Ambito;
use chrono::{DateTime, Local};
use claves::vacio;
use recursos::{Fallo, Res, conflicto, falta, mal, resolver};
use rusqlite::{OptionalExtension, Row, params_from_iter, types::Value as Dato};
use sesion::consultas::filas;
use std::collections::{BTreeMap, BTreeSet};

const PERMISOS: [&str; 8] = [
    "portapapeles",
    "archivos",
    "sonido",
    "usb",
    "programa",
    "rdp",
    "enlace",
    "otros",
];
const MAX_MIN: i64 = 600;
const DIA: f64 = 86400.;

pub(super) fn fecha(t: f64, formato: &str) -> String {
    DateTime::from_timestamp(t.floor() as i64, 0)
        .map(|d| d.with_timezone(&Local).format(formato).to_string())
        .unwrap_or_default()
}
pub(super) fn hora(t: f64) -> String {
    fecha(t, "%H:%M")
}

pub(in crate::solo) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if camino.first() != Some(&"examenes") || camino.iter().any(|x| x.is_empty()) {
        return None;
    }
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let (pone, quita) = (*m == Method::POST, *m == Method::DELETE);
    use Rol::{Admin, Alumno, Docente};
    Some(match &camino[1..] {
        ["grabaciones"] if lee => Ruta::nueva(Admin, |c| resolver(video::ver_ajustes(c))),
        ["grabaciones"] if pone => Ruta::nueva(Admin, |c| resolver(video::poner_ajustes(c))),
        ["grabacion", pase, n] if lee && video::es_pase(pase) && video::es_numero(n) => {
            Ruta::nueva(Docente, |c| resolver(video::trozo(c)))
        }
        [_, "grabacion", _] if lee => Ruta::nueva(Docente, |c| resolver(video::ficha(c))),
        [_, "grabacion", _, "descarga"] if lee => {
            Ruta::nueva(Docente, |c| resolver(video::descarga(c)))
        }
        [_, "grabacion", _] if pone => Ruta::nueva(Docente, |c| resolver(video::cambiar(c))),
        ["escritorio", _, "enterado"] if pone => {
            Ruta::nueva(Alumno, |c| resolver(video::enterado(c)))
        }
        [] if lee => Ruta::nueva(Docente, |c| {
            let l = los_de(c.bd, c.persona, c.aula, 366., c.ahora)?;
            Ok(Cambio::json(StatusCode::OK, l.into(), None))
        }),
        [] if pone => Ruta::nueva(Docente, |c| resolver(nuevo(c))),
        ["hora"] if lee => Ruta::nueva(Alumno, |c| {
            Ok(Cambio::json(StatusCode::OK, json!({"ahora":c.ahora}), None))
        }),
        ["escritorio", _] if lee => Ruta::nueva(Alumno, |c| resolver(uno(c))),
        [_] if pone => Ruta::nueva(Docente, |c| resolver(editar(c))),
        [_] if quita => Ruta::nueva(Docente, |c| resolver(quitar(c))),
        [_, _] if pone => Ruta::nueva(Docente, |c| resolver(hacer(c))),
        _ => return None,
    })
}

#[derive(Clone, Default)]
pub(super) struct Examen {
    pub id: String,
    pub titulo: String,
    pub detalle: String,
    pub autor: Option<i64>,
    pub autor_nombre: String,
    pub tipo: String,
    pub valor: String,
    pub nombre: String,
    pub plantilla: String,
    pub empieza: f64,
    pub minutos: i64,
    pub permite: Value,
    pub al_acabar: String,
    pub encender: bool,
    pub grabar: bool,
    pub estado: String,
    pub aviso: String,
    nota: String,
    acabado: Option<f64>,
}
const COLUMNAS: &str = "id,titulo,detalle,autor,autor_nombre,tipo,valor,nombre,plantilla,empieza,minutos,permite,al_acabar,encender,grabar,estado,aviso,nota,acabado";
fn fila(f: &Row<'_>) -> rusqlite::Result<Examen> {
    let permite: String = f.get(11)?;
    Ok(Examen {
        id: f.get(0)?,
        titulo: f.get(1)?,
        detalle: f.get(2)?,
        autor: f.get(3)?,
        autor_nombre: f.get(4)?,
        tipo: f.get(5)?,
        valor: f.get(6)?,
        nombre: f.get(7)?,
        plantilla: f.get(8)?,
        empieza: f.get(9)?,
        minutos: f.get(10)?,
        permite: serde_json::from_str(&permite).unwrap_or_default(),
        al_acabar: f.get(12)?,
        encender: f.get(13)?,
        grabar: f.get(14)?,
        estado: f.get(15)?,
        aviso: f.get(16)?,
        nota: f.get(17)?,
        acabado: f.get(18)?,
    })
}
/// Los exámenes que cumplen la condición, que puede traer su orden.
pub(super) fn examenes(
    bd: &Connection,
    donde: &str,
    args: &[&dyn rusqlite::ToSql],
) -> Result<Vec<Examen>, Error> {
    Ok(bd
        .prepare(&format!("SELECT {COLUMNAS} FROM examenes WHERE {donde}"))?
        .query_map(args, fila)?
        .collect::<rusqlite::Result<_>>()?)
}

impl Examen {
    pub fn leer(bd: &Connection, id: &str) -> Result<Option<Self>, Error> {
        Ok(examenes(bd, "id=?", &[&id])?.pop())
    }
    fn ambito(&self) -> Ambito {
        Ambito {
            despliegue: self.tipo == "despliegue",
            valor: self.valor.clone(),
            nombre: self.nombre.clone(),
            de: self.autor.unwrap_or(0),
        }
    }
    pub fn gobierna(&self, bd: &Connection, p: &Persona) -> Result<bool, Error> {
        if p.rol == Rol::Admin {
            return Ok(true);
        }
        match self.ambito().gobierna(bd, p) {
            Ok(()) => Ok(true),
            Err(Fallo::Interno(e)) => Err(e),
            // Con el despliegue ya eliminado, sigue siendo de quien lo puso.
            Err(_) => Ok(self.autor == Some(p.id)
                && self.tipo == "despliegue"
                && !bd
                    .prepare("SELECT 1 FROM despliegues WHERE id=?")?
                    .exists([&self.valor])?),
        }
    }
    /// Los escritorios de alumnado a los que llega, por nombre de persona.
    pub fn escritorios(&self, bd: &Connection) -> Result<Vec<Equipo>, Error> {
        let autor = match self.autor {
            Some(a) => directo::persona(bd, a)?,
            None => None,
        };
        let (donde, mut args) = self.ambito().dentro(autor.as_ref());
        let plantilla = if self.plantilla.is_empty() {
            ""
        } else {
            args.push(Dato::Text(self.plantilla.clone()));
            " AND e.plantilla=?"
        };
        Ok(bd
            .prepare(&format!(
                "SELECT e.id,e.dueno,p.nombre,e.ram,e.visores FROM escritorios e JOIN personas p ON p.id=e.dueno
                WHERE p.rol='alumno' AND e.estado NOT IN('papelera','desechando','borrando') AND {donde}{plantilla} ORDER BY p.nombre,e.creado"
            ))?
            .query_map(params_from_iter(args), |f| {
                Ok(Equipo {
                    id: f.get(0)?,
                    dueno: f.get(1)?,
                    nombre: f.get(2)?,
                    ram: f.get(3)?,
                    visores: f.get(4)?,
                })
            })?
            .collect::<rusqlite::Result<_>>()?)
    }
    /// Desde cuándo y hasta cuándo ocupa a la gente.
    fn ventana(&self, bd: &Connection, extra: &BTreeMap<i64, i64>) -> Result<(f64, f64), Error> {
        let mas = extra.values().max().copied().unwrap_or(0);
        let fin: Option<f64> = bd.query_row(
            "SELECT max(fin) FROM examen_puestos WHERE examen=? AND fase='dentro'",
            [&self.id],
            |f| f.get(0),
        )?;
        let hasta = self.empieza + (60 * (self.minutos + mas)) as f64;
        Ok((self.empieza, hasta.max(fin.unwrap_or(hasta))))
    }
}
pub(super) struct Equipo {
    pub id: String,
    pub dueno: i64,
    pub nombre: String,
    ram: i64,
    visores: String,
}

pub(super) fn extras(bd: &Connection, id: &str) -> Result<BTreeMap<i64, i64>, Error> {
    Ok(bd
        .prepare("SELECT persona,minutos FROM examen_extra WHERE examen=?")?
        .query_map([id], |f| Ok((f.get(0)?, f.get(1)?)))?
        .collect::<rusqlite::Result<_>>()?)
}
fn poner_extra(bd: &Connection, id: &str, extra: &[(i64, i64)]) -> Result<(), Error> {
    bd.execute("DELETE FROM examen_extra WHERE examen=?", [id])?;
    for (persona, minutos) in extra {
        bd.execute(
            "INSERT INTO examen_extra VALUES(?,?,?)",
            params![id, persona, minutos],
        )?;
    }
    Ok(())
}

pub(super) fn el_examen(c: &Contexto<'_>, id: &str) -> Res<Examen> {
    match Examen::leer(c.bd, id)? {
        Some(x) if x.gobierna(c.bd, c.persona)? => Ok(x),
        _ => falta("Ese examen no existe."),
    }
}

// Preparar
fn entero(v: &Value, que: &str) -> Res<i64> {
    match v.as_i64().filter(|n| (1..=MAX_MIN).contains(n)) {
        Some(n) => Ok(n),
        None => mal(&format!("Revisa {que}: entre 1 y {MAX_MIN} minutos.")),
    }
}
/// Los mismos cortes de línea que reconoce Python.
fn lineas(s: &str) -> Vec<&str> {
    let mut res: Vec<&str> = s
        .split_inclusive(|c| {
            matches!(
                c,
                '\n' | '\r' | '\u{b}' | '\u{c}' | '\u{1c}'
                    ..='\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}'
            )
        })
        .collect();
    // «\r\n» es un solo corte.
    let mut i = 1;
    while i < res.len() {
        if res[i] == "\n" && res[i - 1].ends_with('\r') {
            res.remove(i);
        } else {
            i += 1;
        }
    }
    res
}
/// Un texto que puede quedarse vacío.
pub(super) fn opcional(s: &str, nombre: &str, max: usize) -> Result<String, String> {
    if s.split_whitespace().next().is_none() {
        return Ok(String::new());
    }
    claves::texto(&json!({"x":s}), "x", nombre, max)
}

struct Leido {
    examen: Examen,
    extra: Vec<(i64, i64)>,
    avisos: Vec<String>,
}
fn leer(c: &Contexto<'_>, d: &Value, empieza: &Value, este: Option<&Examen>) -> Res<Leido> {
    let amb = Ambito::leer(c.bd, c.persona, &d["ambito"])?;
    let detalle = match &d["detalle"] {
        v if vacio(v) => "",
        Value::String(s) if s.chars().count() <= 1000 => s,
        _ => return mal("Las instrucciones son demasiado largas: caben 1000 caracteres."),
    };
    let titulo = claves::texto(d, "titulo", "el título", 50)?;
    let detalle = lineas(detalle)
        .into_iter()
        .map(|l| opcional(l, "las instrucciones", 1000))
        .collect::<Result<Vec<_>, _>>()?
        .join("\n")
        .trim()
        .to_owned();
    let minutos = entero(&d["minutos"], "la duración")?;
    let (grabar, permite) = (d["grabar"] == true, &d["permite"]);
    let bien = permite.as_object().is_some_and(|x| {
        x.len() == PERMISOS.len() + 1
            && PERMISOS.iter().all(|k| permite[k].is_boolean())
            && matches!(permite["red"].as_str(), Some("todo" | "practicas" | "nada"))
    });
    if !bien {
        return mal("Revisa qué se permite.");
    }
    let deja = |k: &str| permite[k] == true;
    if deja("rdp")
        && !["portapapeles", "archivos", "sonido", "usb"]
            .into_iter()
            .all(deja)
    {
        return mal(
            "Con escritorio remoto el portal no puede impedir copiar, el sonido, los USB ni pasar archivos. Permite también esas cuatro cosas o quita el escritorio remoto.",
        );
    }
    if grabar && !c.aula.examenes.video.puede() {
        return conflicto("Para grabar la pantalla hace falta instalar el paquete ffmpeg en el servidor. Díselo a quien lo administra.".into());
    }
    if grabar && deja("rdp") {
        return mal(
            "Con escritorio remoto la pantalla que se ve no es la que se graba. Quita el escritorio remoto o la grabación.",
        );
    }
    if grabar && deja("enlace") {
        return mal(
            "Si se graba, cada persona tiene que entrar con su cuenta para leer el aviso. Quita el enlace directo o la grabación.",
        );
    }
    let plantilla = match &d["plantilla"] {
        Value::Null => Some(""),
        v => v.as_str(),
    };
    let (Some(al_acabar @ ("bloquear" | "parar")), Some(plantilla)) =
        (d["al_acabar"].as_str(), plantilla)
    else {
        return mal("Revisa qué pasa al acabar.");
    };
    let empieza = match empieza {
        Value::Null => c.ahora,
        v => match v.as_f64() {
            Some(t) if c.ahora - 60. < t && t < c.ahora + 366. * DIA => t,
            _ => return mal("Elige una hora que no haya pasado."),
        },
    };
    let mut x = Examen {
        titulo,
        detalle,
        tipo: if amb.despliegue {
            "despliegue"
        } else {
            "grupo"
        }
        .into(),
        valor: amb.valor,
        nombre: amb.nombre,
        plantilla: plantilla.into(),
        empieza,
        minutos,
        permite: permite.clone(),
        al_acabar: al_acabar.into(),
        encender: d["encender"] == true,
        grabar,
        autor: este.map_or(Some(c.persona.id), |y| y.autor.or(Some(c.persona.id))),
        ..Default::default()
    };
    let es = x.escritorios(c.bd)?;
    if es.is_empty() {
        return mal("Ahí no hay ningún escritorio de alumnado.");
    }
    let gente: BTreeMap<i64, &str> = es.iter().map(|e| (e.dueno, e.nombre.as_str())).collect();
    let mal_extra = "El tiempo extra solo se puede dar a quien va a hacer el examen.";
    let l = match &d["extra"] {
        v if vacio(v) => &[][..],
        Value::Array(l) if l.len() <= 200 => l,
        _ => return mal(mal_extra),
    };
    let mut personas = vec![];
    for f in l {
        match f["persona"].as_i64().filter(|n| gente.contains_key(n)) {
            Some(n) => personas.push(n),
            None => return mal(mal_extra),
        }
    }
    let mut extra: Vec<(i64, i64)> = vec![];
    for (n, f) in personas.into_iter().zip(l) {
        let m = entero(&f["minutos"], "el tiempo extra")?;
        match extra.iter_mut().find(|e| e.0 == n) {
            Some(e) => e.1 = m,
            None => extra.push((n, m)),
        }
    }
    let general = visores::general(c.bd)?;
    let ciegos: Vec<_> = es
        .iter()
        .filter(|e| {
            let v = visores::permitidos(&c.aula.puertas, &general, &visores::propio(&e.visores));
            !v.contains(&"navegador")
                && !["programa", "rdp"]
                    .into_iter()
                    .any(|k| deja(k) && v.contains(&k))
        })
        .collect();
    if let Some(e) = ciegos.first() {
        let mas = match ciegos.len() {
            1 => String::new(),
            n => format!(" y {} más", n - 1),
        };
        return conflicto(format!(
            "El escritorio de {}{mas} no se abre en el navegador, y no has permitido otra forma de entrar. Cámbialo en «Formas de abrirlo» o permite ese programa.",
            e.nombre
        ));
    }
    let cuanto = extra.iter().copied().collect();
    sin_choque(c.bd, &x, &cuanto, &gente, este.map_or("", |y| &y.id))?;
    x.id = este.map(|y| y.id.clone()).unwrap_or_default();
    let (ram, max): (i64, i64) = (
        es.iter().map(|e| minimas::coste(e.ram)).sum(),
        encendido::memoria()?,
    );
    let mut avisos = vec![];
    if ram > max {
        avisos.push(format!(
            "No caben todos encendidos a la vez: harían falta {:.0} GB de memoria y hay {:.0}.",
            ram as f64 / 1024.,
            max as f64 / 1024.
        ));
    }
    if grabar {
        let por = video::no_cabra(c.bd, &c.aula.examenes.video, minutos, &cuanto, es.len())?;
        if !por.is_empty() {
            avisos.push(por);
        }
        let varias = |e: &Equipo| visores::propio(&e.visores)["pantallas"].as_i64() > Some(1);
        if deja("programa") && es.iter().any(varias) {
            avisos.push("Con el programa de escritorio se pueden usar varias pantallas y solo se graba la primera.".into());
        }
    }
    Ok(Leido {
        examen: x,
        extra,
        avisos,
    })
}

/// Nadie puede estar en dos exámenes a la vez.
fn sin_choque(
    bd: &Connection,
    x: &Examen,
    extra: &BTreeMap<i64, i64>,
    gente: &BTreeMap<i64, &str>,
    este: &str,
) -> Res<()> {
    let (desde, hasta) = x.ventana(bd, extra)?;
    for y in examenes(bd, "estado IN('programado','marcha') AND id<>?", &[&este])? {
        let (a, b) = y.ventana(bd, &extras(bd, &y.id)?)?;
        if desde >= b || a >= hasta {
            continue;
        }
        let suya: BTreeSet<i64> = if y.estado == "programado" {
            y.escritorios(bd)?.iter().map(|e| e.dueno).collect()
        } else {
            bd.prepare("SELECT persona FROM examen_puestos WHERE examen=? AND fase='dentro'")?
                .query_map([&y.id], |f| f.get(0))?
                .collect::<rusqlite::Result<_>>()?
        };
        let mut ambos: Vec<_> = suya.iter().filter_map(|i| gente.get(i)).collect();
        ambos.sort();
        let Some(primero) = ambos.first() else {
            continue;
        };
        let tiene = match ambos.len() {
            1 => " ya tiene".to_owned(),
            n => format!(" y {} más ya tienen", n - 1),
        };
        return conflicto(format!(
            "{primero}{tiene} «{}», de {}, de {} a {}. Elige otra hora.",
            y.titulo,
            y.autor_nombre,
            hora(a),
            hora(b)
        ));
    }
    Ok(())
}

fn cuenta(bd: &Connection, id: i64) -> Result<(String, String), Error> {
    Ok(bd.query_row(
        "SELECT usuario,nombre FROM personas WHERE id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?)
}

fn nuevo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    let Leido {
        examen: mut x,
        extra,
        avisos,
    } = leer(c, d, &d["empieza"], None)?;
    x.id = crear::clave();
    let (usuario, nombre) = cuenta(c.bd, c.persona.id)?;
    c.bd.execute(
        "INSERT INTO examenes(id,titulo,detalle,autor,autor_nombre,tipo,valor,nombre,plantilla,empieza,minutos,permite,al_acabar,encender,grabar,creado)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        params![x.id, x.titulo, x.detalle, c.persona.id, nombre, x.tipo, x.valor, x.nombre, x.plantilla, x.empieza, x.minutos,
            x.permite.to_string(), x.al_acabar, x.encender, x.grabar, c.ahora],
    )?;
    poner_extra(c.bd, &x.id, &extra)?;
    let ya = d["empieza"].is_null();
    let cuando = if ya {
        String::new()
    } else {
        format!(", el {}", fecha(x.empieza, "%d/%m a las %H:%M"))
    };
    let mensaje = format!(
        "Prepara el examen «{}» para «{}»{cuando}",
        x.titulo, x.nombre
    );
    let res = json!({"id":x.id,"avisos":avisos});
    if !ya {
        return Ok(Cambio::json(StatusCode::CREATED, res, Some(mensaje)));
    }
    anotar(c, &mensaje)?;
    empezar(&mut Entran::de(c), &x.id, &usuario)?;
    Ok(Cambio::json(StatusCode::CREATED, res, None))
}

fn editar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = el_examen(c, c.camino[1])?;
    if x.estado != "programado" {
        return conflicto("Ya ha empezado: solo se puede dar más tiempo o terminarlo.".into());
    }
    let empieza = match &c.datos["empieza"] {
        v if vacio(v) => json!(x.empieza),
        v => v.clone(),
    };
    let Leido {
        examen: y,
        extra,
        avisos,
    } = leer(c, c.datos, &empieza, Some(&x))?;
    c.bd.execute(
        "UPDATE examenes SET titulo=?,detalle=?,tipo=?,valor=?,nombre=?,plantilla=?,empieza=?,minutos=?,permite=?,al_acabar=?,encender=?,grabar=? WHERE id=?",
        params![y.titulo, y.detalle, y.tipo, y.valor, y.nombre, y.plantilla, y.empieza, y.minutos, y.permite.to_string(),
            y.al_acabar, y.encender, y.grabar, x.id],
    )?;
    poner_extra(c.bd, &x.id, &extra)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"avisos":avisos}),
        Some(format!("Cambia el examen «{}»", y.titulo)),
    ))
}

fn quitar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = el_examen(c, c.camino[1])?;
    let hay = |sql: &str| -> Result<bool, Error> { Ok(c.bd.prepare(sql)?.exists([&x.id])?) };
    if matches!(x.estado.as_str(), "marcha" | "cerrando") {
        return conflicto("Está en marcha. Termínalo o anúlalo antes.".into());
    }
    if hay("SELECT 1 FROM examen_puestos WHERE examen=? AND bloqueado=1")? {
        return conflicto("Todavía hay escritorios bloqueados. Desbloquéalos antes.".into());
    }
    if hay("SELECT 1 FROM examen_puestos WHERE examen=? AND cortada=1")? {
        return conflicto(
            "Se está devolviendo la red a los escritorios. Espera un momento.".into(),
        );
    }
    if hay("SELECT 1 FROM examen_videos WHERE examen=?")? && !video::ve(c.bd, c.persona, &x)? {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Tiene grabaciones: solo lo puede quitar quien lo puso o quien administra el portal."
                .into(),
        ));
    }
    c.bd.execute("DELETE FROM examenes WHERE id=?", [&x.id])?;
    aula::hecho(Some(format!("Elimina el examen «{}»", x.titulo)))
}

// Mientras dura
/// Un número que llega de fuera, igual que lo compara Python.
fn numero(v: &Value) -> Option<i64> {
    match v {
        Value::Bool(b) => Some(i64::from(*b)),
        _ => v.as_i64().or_else(|| {
            v.as_f64()
                .filter(|x| x.fract() == 0. && x.abs() < 1e15)
                .map(|x| x as i64)
        }),
    }
}
struct Sitio {
    escritorio: String,
    persona: i64,
    fase: String,
}

fn hacer(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, que, bd) = (el_examen(c, c.camino[1])?, c.camino[2], c.bd);
    if !matches!(
        que,
        "empezar" | "tiempo" | "terminar" | "anular" | "desbloquear"
    ) {
        return falta("Acción desconocida.");
    }
    let mut us = bd
        .prepare("SELECT escritorio,persona,fase FROM examen_puestos WHERE examen=?")?
        .query_map([&x.id], |f| {
            Ok(Sitio {
                escritorio: f.get(0)?,
                persona: f.get(1)?,
                fase: f.get(2)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let pide = &c.datos["persona"];
    let uno = if pide.is_null() {
        None
    } else {
        let n = numero(pide);
        us.retain(|u| Some(u.persona) == n);
        let vendra = |n: i64| -> Result<bool, Error> {
            Ok(que == "tiempo"
                && x.estado == "programado"
                && x.escritorios(bd)?.iter().any(|e| e.dueno == n))
        };
        match n {
            Some(n) if !us.is_empty() || vendra(n)? => Some(n),
            _ => return falta("Esa persona no está en el examen."),
        }
    };
    let nota = match que {
        "empezar" => {
            if x.estado == "programado" {
                let es = x.escritorios(bd)?;
                let gente = es.iter().map(|e| (e.dueno, e.nombre.as_str())).collect();
                let ya = Examen {
                    empieza: c.ahora,
                    ..x.clone()
                };
                sin_choque(bd, &ya, &extras(bd, &x.id)?, &gente, &x.id)?;
            }
            let usuario = cuenta(bd, c.persona.id)?.0;
            empezar(&mut Entran::de(c), &x.id, &usuario)?;
            "lo empieza".into()
        }
        "tiempo" => mas_tiempo(c, &x, &us, uno)?,
        "terminar" => {
            if !matches!(x.estado.as_str(), "marcha" | "cerrando") {
                return conflicto("El examen no está en marcha.".into());
            }
            if uno.is_none() {
                bd.execute("UPDATE examenes SET estado='cerrando' WHERE id=?", [&x.id])?;
            }
            for u in us.iter().filter(|u| u.fase == "dentro") {
                bd.execute(
                    "UPDATE examen_puestos SET fin=? WHERE examen=? AND escritorio=?",
                    params![c.ahora, x.id, u.escritorio],
                )?;
                terminar_puesto(bd, &x.id, &u.escritorio, x.grabar, c.ahora)?;
            }
            match uno {
                Some(n) => format!("lo termina para {}", nombre(bd, n)?),
                None => "lo termina".into(),
            }
        }
        "anular" => {
            if x.estado != "marcha" {
                return conflicto("Solo se anula un examen en marcha.".into());
            }
            if bd
                .prepare("SELECT 1 FROM examen_puestos WHERE examen=? AND fase='cerrando'")?
                .exists([&x.id])?
            {
                return conflicto(
                    "Se está guardando el trabajo de alguien. Espera un momento.".into(),
                );
            }
            bd.execute(
                "UPDATE examen_puestos SET fase='hecho',bloqueado=0 WHERE examen=?",
                [&x.id],
            )?;
            bd.execute(
                "UPDATE examenes SET estado='acabado',acabado=?,aviso='Anulado: se quitaron los límites y no se guardó nada.' WHERE id=?",
                params![c.ahora, x.id],
            )?;
            "lo anula".into()
        }
        _ => {
            for u in &us {
                bd.execute(
                    "UPDATE examen_puestos SET bloqueado=0 WHERE examen=? AND escritorio=?",
                    params![x.id, u.escritorio],
                )?;
            }
            match uno {
                Some(n) => format!("desbloquea el escritorio de {}", nombre(bd, n)?),
                None => "desbloquea los escritorios".into(),
            }
        }
    };
    bd.execute(
        "UPDATE examenes SET nota=? WHERE id=?",
        params![
            format!(
                "{}, {}: {nota}.",
                hora(c.ahora),
                cuenta(bd, c.persona.id)?.1
            ),
            x.id
        ],
    )?;
    c.aula.cambio();
    aula::hecho(Some(format!("Examen «{}»: {nota}", x.titulo)))
}

/// `tenia`: los minutos que veía quien lo pide. Si otra persona los acaba de cambiar, no se suman dos veces.
fn mas_tiempo(c: &mut Contexto<'_>, x: &Examen, us: &[Sitio], uno: Option<i64>) -> Res<String> {
    let (bd, d) = (c.bd, c.datos);
    let n = entero(&d["minutos"], "los minutos")?;
    let tiene = match uno {
        None => x.minutos,
        Some(p) => extras(bd, &x.id)?.get(&p).copied().unwrap_or(0),
    };
    if !d["tenia"].is_null() && numero(&d["tenia"]) != Some(tiene) {
        return conflicto(
            "Otra persona acaba de cambiar el tiempo. Míralo y repítelo si hace falta.".into(),
        );
    }
    if tiene + n > 2 * MAX_MIN {
        return mal("Es demasiado tiempo.");
    }
    let Some(uno) = uno else {
        if !matches!(x.estado.as_str(), "programado" | "marcha") {
            return conflicto(
                "El examen ya ha terminado. Puedes dar más tiempo a personas concretas.".into(),
            );
        }
        bd.execute(
            "UPDATE examenes SET minutos=minutos+? WHERE id=?",
            params![n, x.id],
        )?;
        bd.execute(
            "UPDATE examen_puestos SET fin=fin+? WHERE examen=? AND fase='dentro'",
            params![60 * n, x.id],
        )?;
        return Ok(format!("{n} min más para todos"));
    };
    if us.iter().any(|u| u.fase == "cerrando") {
        return conflicto("Se está guardando su trabajo. Espera un momento.".into());
    }
    if bd
        .prepare("SELECT 1 FROM examen_puestos WHERE persona=? AND fase<>'hecho' AND examen<>?")?
        .exists(params![uno, x.id])?
    {
        return conflicto("Ahora está en otro examen.".into());
    }
    bd.execute(
        "INSERT INTO examen_extra VALUES(?,?,?) ON CONFLICT DO UPDATE SET minutos=minutos+excluded.minutos",
        params![x.id, uno, n],
    )?;
    for u in us {
        if u.fase == "dentro" {
            bd.execute(
                "UPDATE examen_puestos SET fin=fin+? WHERE examen=? AND escritorio=?",
                params![60 * n, x.id, u.escritorio],
            )?;
        } else if bd
            .prepare("SELECT 1 FROM escritorios WHERE id=?")?
            .exists([&u.escritorio])?
        {
            // Ya había acabado: vuelve a entrar, y al final se guarda otro punto.
            bd.execute(
                "UPDATE examen_puestos SET fin=?,fase='dentro',bloqueado=0,guardado=0,aviso='' WHERE examen=? AND escritorio=?",
                params![c.ahora + (60 * n) as f64, x.id, u.escritorio],
            )?;
            bd.execute(
                "UPDATE examenes SET estado='marcha',acabado=NULL WHERE id=?",
                [&x.id],
            )?;
        }
    }
    Ok(format!("{n} min más para {}", nombre(bd, uno)?))
}

fn nombre(bd: &Connection, id: i64) -> Result<String, Error> {
    Ok(bd
        .query_row("SELECT nombre FROM personas WHERE id=?", [id], |f| f.get(0))
        .optional()?
        .unwrap_or_else(|| "una persona".into()))
}

// Lo que ve cada cual
/// Frases cortas de lo que no se puede, para el alumnado.
fn limitado(permite: &Value) -> Vec<&'static str> {
    let mut l = vec![];
    match permite["red"].as_str() {
        Some("nada") => l.push("Sin red"),
        Some("practicas") => l.push("Sin internet"),
        _ => {}
    }
    for (k, t) in [
        ("portapapeles", "Sin copiar y pegar con tu equipo"),
        ("archivos", "Sin recibir ni entregar archivos"),
        ("sonido", "Sin sonido"),
        ("usb", "Sin USB"),
        ("otros", "Solo este escritorio"),
    ] {
        if permite[k] != true {
            l.push(t);
        }
    }
    if permite["programa"] != true && permite["rdp"] != true {
        l.push("Solo desde el navegador");
    }
    l
}

const DEL_ALUMNO: &str = "SELECT u.examen id,x.titulo,u.escritorio,u.fase,u.fin,u.bloqueado,u.guardado,x.detalle,x.al_acabar,x.permite,
    x.grabar,coalesce(u.visto,0)<>0 enterado FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE";
/// Lo suyo y nada más: ni la hora de los demás ni que a alguien se le haya dado tiempo extra.
fn del_alumno(bd: &Connection, mut x: Value) -> Result<Value, Error> {
    let permite: Value = serde_json::from_str(x["permite"].as_str().unwrap_or_default())?;
    x["limites"] = json!(limitado(&permite));
    for k in ["portapapeles", "sonido"] {
        x[k] = permite[k].clone();
    }
    for k in ["bloqueado", "guardado", "grabar", "enterado"] {
        x[k] = json!(x[k] != 0);
    }
    if x["grabar"] == true {
        x["dias"] = json!(video::Ajustes::leer(bd)?.dias);
    }
    if let Some(x) = x.as_object_mut() {
        x.remove("permite");
    }
    Ok(x)
}

fn publico(bd: &Connection, p: &Persona, aula: &directo::Aula, x: &Examen) -> Result<Value, Error> {
    let extra = extras(bd, &x.id)?;
    let quienes = extra
        .iter()
        .map(|(p, m)| Ok(json!({"persona":p,"nombre":nombre(bd, *p)?,"minutos":m})))
        .collect::<Result<Vec<_>, Error>>()?;
    let mut res = json!({
        "id":x.id,"titulo":x.titulo,"detalle":x.detalle,"autor_nombre":x.autor_nombre,"plantilla":x.plantilla,"empieza":x.empieza,
        "minutos":x.minutos,"al_acabar":x.al_acabar,"estado":x.estado,"aviso":x.aviso,"nota":x.nota,"acabado":x.acabado,
        "ambito":{"tipo":x.tipo,"valor":x.valor,"nombre":x.nombre},"encender":x.encender,"grabar":x.grabar,
        "ve_video":x.grabar && video::ve(bd, p, x)?,"permite":x.permite,"limites":limitado(&x.permite),"extra":quienes,
    });
    let memoria = &aula.examenes;
    if x.estado == "programado" {
        let es = x.escritorios(bd)?;
        let gente: BTreeSet<_> = es.iter().map(|e| e.dueno).collect();
        res["total"] = json!(gente.len());
        res["puestos"] = json!([]);
        if x.grabar {
            let por = video::no_cabra(bd, &memoria.video, x.minutos, &extra, es.len())?;
            if !por.is_empty() {
                res["aviso"] = json!(por);
            }
        }
        return Ok(res);
    }
    let mut videos = video::panel(bd, &memoria.video, x)?;
    let mut intentos: BTreeMap<i64, Vec<Value>> = BTreeMap::new();
    for f in filas(
        bd,
        "SELECT persona,que,veces,ultimo FROM examen_intentos WHERE examen=? ORDER BY ultimo DESC",
        [&x.id],
    )? {
        let que = intentado(f["que"].as_str().unwrap_or_default());
        let mut letras = que.chars();
        let que: String = letras
            .next()
            .into_iter()
            .flat_map(char::to_uppercase)
            .chain(letras)
            .collect();
        intentos
            .entry(f["persona"].as_i64().unwrap_or(0))
            .or_default()
            .push(json!({"que":que,"veces":f["veces"],"ultimo":f["ultimo"]}));
    }
    let mut gente = BTreeSet::new();
    let mut puestos = filas(
        bd,
        "SELECT u.escritorio,u.persona,u.nombre,u.fin,u.fase,u.aviso,u.entro,u.salio,u.cortes,e.estado,e.nombre equipo,u.bloqueado,u.guardado
        FROM examen_puestos u LEFT JOIN escritorios e ON e.id=u.escritorio WHERE u.examen=? ORDER BY u.nombre",
        [&x.id],
    )?;
    for u in &mut puestos {
        let persona = u["persona"].as_i64().unwrap_or(0);
        let id = u["escritorio"].as_str().unwrap_or_default().to_owned();
        gente.insert(persona);
        for k in ["bloqueado", "guardado"] {
            u[k] = json!(u[k] != 0);
        }
        u["extra"] = json!(extra.get(&persona).copied().unwrap_or(0));
        u["conectado"] = json!(aula.conectado(&id, persona)?);
        u["sin_cortar"] = json!(memoria.sin_cortar.contains(&id));
        u["intentos"] = json!(intentos.get(&persona).cloned().unwrap_or_default());
        u["video"] = videos.remove(&id).unwrap_or_default();
    }
    res["puestos"] = puestos.into();
    res["total"] = json!(gente.len());
    Ok(res)
}

fn los_de(
    bd: &Connection,
    p: &Persona,
    aula: &directo::Aula,
    dias: f64,
    ahora: f64,
) -> Result<Vec<Value>, Error> {
    let mut res = vec![];
    for x in examenes(
        bd,
        "estado<>'acabado' OR acabado>? OR EXISTS(SELECT 1 FROM examen_puestos WHERE examen=examenes.id AND bloqueado=1)
        ORDER BY estado='acabado',CASE WHEN estado='acabado' THEN -empieza ELSE empieza END LIMIT 60",
        &[&(ahora - dias * DIA)],
    )? {
        if x.gobierna(bd, p)? {
            res.push(publico(bd, p, aula, &x)?);
        }
    }
    Ok(res)
}

/// Lo que se añade a `GET /api/estado`.
pub(in crate::solo) fn estado(
    bd: &Connection,
    p: &Persona,
    aula: &directo::Aula,
    ahora: f64,
    res: &mut Value,
) -> Result<(), Error> {
    let docente = p.al_menos(Rol::Docente);
    let mut dentro = HashMap::new();
    for x in puestos(bd, "u.fase<>'hecho' OR u.bloqueado=1", &[])? {
        dentro.entry(x.escritorio.clone()).or_insert(x);
    }
    let solo = if docente { None } else { solo_este(bd, p.id)? };
    for e in res["escritorios"].as_array_mut().into_iter().flatten() {
        let x = e["id"].as_str().and_then(|id| dentro.get(id));
        if let Some(x) = x {
            e["examen"] = json!({"titulo":x.titulo,"fin":x.fin,"fase":x.fase});
        }
        if docente {
            continue;
        }
        // Por qué no se puede abrir ahora: lo enseñan la tarjeta y la consola.
        let por = match (x, &solo) {
            (Some(x), _) if x.fase != "dentro" => Some(x.acabado()),
            (Some(x), _) => x.sin_leer(),
            (None, Some(y)) => Some(y.solo_ese()),
            _ => None,
        };
        if let Some(por) = por {
            e["no_abre"] = por.into();
        }
    }
    if docente {
        res["examenes"] = los_de(bd, p, aula, 14., ahora)?.into();
        res["grabaciones"] =
            json!({"puede":aula.examenes.video.puede(),"dias":video::Ajustes::leer(bd)?.dias});
        return Ok(());
    }
    let mut suyos = filas(
        bd,
        &format!(
            "{DEL_ALUMNO} u.persona=? AND (u.fase<>'hecho' OR u.bloqueado=1 OR u.guardado=1 AND u.cerrado>?) ORDER BY u.fin"
        ),
        params![p.id, ahora - 7200.],
    )?;
    // Con uno en marcha, los de antes solo distraen.
    if suyos.iter().any(|x| x["fase"] != "hecho") {
        suyos.retain(|x| x["fase"] != "hecho");
    }
    res["examen"] = suyos
        .into_iter()
        .map(|x| del_alumno(bd, x))
        .collect::<Result<Vec<_>, _>>()?
        .into();
    let mut proximos = vec![];
    for x in examenes(
        bd,
        "estado='programado' AND empieza<? ORDER BY empieza",
        &[&(ahora + DIA)],
    )? {
        if !x.escritorios(bd)?.iter().any(|e| e.dueno == p.id) {
            continue;
        }
        let mas = extras(bd, &x.id)?.get(&p.id).copied().unwrap_or(0);
        proximos.push(json!({"id":x.id,"titulo":x.titulo,"empieza":x.empieza,"limites":limitado(&x.permite),"grabar":x.grabar,"minutos":x.minutos+mas}));
    }
    res["proximos"] = proximos.into();
    Ok(())
}

fn uno(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    if let Err(no) = escritorios::suyo(c, id, "ver")? {
        return Err(Fallo::Hecho(no));
    }
    let x = filas(
        c.bd,
        &format!("{DEL_ALUMNO} u.escritorio=? AND (u.fase<>'hecho' OR u.bloqueado=1 OR u.guardado=1 AND u.cerrado>?) ORDER BY u.fase='hecho',u.cerrado DESC LIMIT 1"),
        params![id, c.ahora - 600.],
    )?
    .pop();
    let mut res = match x {
        Some(x) => del_alumno(c.bd, x)?,
        None => json!({}),
    };
    res["ahora"] = json!(c.ahora);
    Ok(Cambio::json(StatusCode::OK, res, None))
}

/// Al pasar de examen a examen o al llegar alguien nuevo al grupo.
pub(super) fn repasar(e: &mut Entran<'_, '_>) -> Result<(), Error> {
    for x in examenes(e.bd, "estado='marcha'", &[])? {
        completar(e, &x)?;
    }
    Ok(())
}
/// Lo que hay que hacer en cuanto queda guardado un cambio en un examen.
pub(in crate::solo) fn tras_cambio(
    portal: &Arc<PortalSolo>,
    estado: &mut Estado,
) -> Result<(), Error> {
    video::vuelta(portal, estado, false)?;
    let Estado {
        bd, motor, aula, ..
    } = estado;
    let grabaciones = aula.examenes.video.clone();
    video::podar(bd, &grabaciones, segundos()?)?;
    cables(bd, motor, &mut aula.examenes)
}
