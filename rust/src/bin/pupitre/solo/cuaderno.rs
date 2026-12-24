//! El cuaderno de cada persona: capturas de su escritorio con hora y nota, y la memoria que se monta con ellas.
//! Solo se captura cuando ella lo pide y solo lo ve ella: ni el profesorado, ni la administración, ni quien entra como ella.
//! Las imágenes van dentro de la base: entran en las copias y se van con la cuenta sin dejar archivos sueltos.
use super::*;
use base64ct::{Base64, Encoding};
use chrono::{Local, TimeZone};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;

/// Pruebas por cuaderno y por persona, y lo que ocupan: por captura, por persona y entre todas.
const POR_CUADERNO: i64 = 40;
const POR_PERSONA: i64 = 100;
const TOPE_FOTO: usize = 2 << 20;
const TOPE_PERSONA: i64 = 30 << 20;
const TOPE_TOTAL: i64 = 1 << 30;
const LARGO_NOTA: usize = 2000;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    type Accion = fn(&mut Contexto<'_>) -> Result<Cambio, Error>;
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let pone = *m == Method::POST;
    let quita = *m == Method::DELETE;
    let f: Accion = match camino {
        ["cuaderno"] if lee => lista,
        ["cuaderno", _] if lee => ver,
        ["cuaderno", _] if pone => guardar,
        ["cuaderno", _] if quita => borrar_todo,
        ["cuaderno", _, "memoria"] if lee => memoria,
        ["cuaderno", _, _, "imagen"] if lee => imagen,
        ["cuaderno", _, _] if pone => anotar_prueba,
        ["cuaderno", _, _] if quita => borrar,
        ["cuaderno", _, _, "mover"] if pone => mover,
        _ => return None,
    };
    Some(Ruta::nueva(Rol::Alumno, f).en_persona())
}

fn no(estado: StatusCode, mensaje: &str) -> Result<Cambio, Error> {
    Ok(Cambio::fallo(estado, mensaje))
}
fn hecho(v: Value) -> Result<Cambio, Error> {
    Ok(Cambio::json(StatusCode::OK, v, None))
}
fn falta() -> Result<Cambio, Error> {
    no(StatusCode::NOT_FOUND, "Esa prueba no está en tu cuaderno.")
}

/// Durante un examen no se abre ni se toca.
fn en_examen(c: &Contexto<'_>) -> Result<Option<Cambio>, Error> {
    Ok(examen::sin_cuaderno(c.bd, c.persona.id, None)?
        .map(|m| Cambio::fallo(StatusCode::CONFLICT, &m)))
}

/// Saltos de línea y tabuladores sí; el resto de caracteres de control, no.
fn nota(d: &Value) -> Result<String, String> {
    use unicode_general_category::{GeneralCategory::*, get_general_category};
    let s = match &d["nota"] {
        Value::Null => "",
        Value::String(s) => s.trim(),
        _ => return Err("Revisa la nota.".into()),
    };
    let s = s.replace("\r\n", "\n");
    let raro = |c: char| {
        !matches!(c, '\n' | '\t') && matches!(get_general_category(c), Control | PrivateUse)
    };
    if s.chars().count() > LARGO_NOTA || s.chars().any(raro) {
        return Err(format!("La nota admite hasta {LARGO_NOTA} caracteres."));
    }
    Ok(s)
}

/// Por qué no cabe otra prueba. Al llegar al tope se avisa: nunca se borra nada solo.
fn lleno(
    bd: &Connection,
    persona: i64,
    escritorio: &str,
    nueva: i64,
) -> Result<Option<String>, Error> {
    let (aqui, suyas, ocupa): (i64, i64, i64) = bd.query_row(
        "SELECT coalesce(sum(escritorio=?2),0),count(*),coalesce(sum(bytes),0) FROM cuaderno WHERE persona=?1",
        params![persona, escritorio],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    let total: i64 = bd.query_row("SELECT coalesce(sum(bytes),0) FROM cuaderno", [], |r| {
        r.get(0)
    })?;
    Ok(if aqui >= POR_CUADERNO {
        Some(format!(
            "Este cuaderno ya tiene {POR_CUADERNO} pruebas. Borra las que sobren para guardar más."
        ))
    } else if suyas >= POR_PERSONA || ocupa.saturating_add(nueva) > TOPE_PERSONA {
        Some("Tus cuadernos están llenos. Borra pruebas que sobren para guardar más.".into())
    } else if total.saturating_add(nueva) > TOPE_TOTAL {
        Some("El servidor no tiene sitio para más pruebas. Avisa a tu docente.".into())
    } else {
        None
    })
}

/// El escritorio, solo si es de quien lo pide y lo sigue viendo.
fn propio(c: &Contexto<'_>, id: &str) -> Result<Option<(String, String, String, i64)>, Error> {
    if !fichas_entradas::visible(c, id)? {
        return Ok(None);
    }
    Ok(c.bd
        .query_row(
            "SELECT nombre,estado,uuid,generacion FROM escritorios WHERE id=? AND dueno=?",
            params![id, c.persona.id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
        )
        .optional()?)
}

struct Nueva<'a> {
    persona: i64,
    escritorio: &'a str,
    nombre: &'a str,
    nota: &'a str,
    ahora: f64,
}
fn insertar(bd: &Connection, n: Nueva<'_>, foto: &[u8]) -> Result<Cambio, Error> {
    if foto.len() > TOPE_FOTO {
        return no(
            StatusCode::PAYLOAD_TOO_LARGE,
            "La captura ocupa demasiado. Baja la resolución del escritorio.",
        );
    }
    let bytes = foto.len() as i64;
    if let Some(m) = lleno(bd, n.persona, n.escritorio, bytes)? {
        return no(StatusCode::CONFLICT, &m);
    }
    let id = format!("{:032x}", rand::random::<u128>());
    bd.execute(
        "INSERT INTO cuaderno(id,persona,escritorio,nombre,cuando,orden,nota,bytes,foto)
         SELECT ?1,?2,?3,?4,?5,coalesce(max(orden),0)+1,?6,?7,?8 FROM cuaderno WHERE persona=?2 AND escritorio=?3",
        params![id, n.persona, n.escritorio, n.nombre, n.ahora, n.nota, bytes, foto],
    )?;
    hecho(json!({"id":id,"cuando":n.ahora}))
}

/// Falta pedir la pantalla a la máquina, ya con la base suelta. Va en la respuesta.
#[derive(Clone)]
struct Pendiente {
    persona: i64,
    huella: String,
    escritorio: String,
    nombre: String,
    uuid: String,
    generacion: i64,
    nota: String,
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let Some((nombre, estado, uuid, generacion)) = propio(c, id)? else {
        return no(StatusCode::NOT_FOUND, "Ese escritorio no existe.");
    };
    if let Some(m) = examen::sin_cuaderno(c.bd, c.persona.id, Some(id))? {
        return no(StatusCode::CONFLICT, &m);
    }
    let nota = match nota(c.datos) {
        Ok(n) => n,
        Err(m) => return no(StatusCode::BAD_REQUEST, &m),
    };
    if estado != "listo" {
        return no(
            StatusCode::CONFLICT,
            "El escritorio está parado o ocupado. Inícialo para guardar una prueba.",
        );
    }
    if let Some(m) = lleno(c.bd, c.persona.id, id, 0)? {
        return no(StatusCode::CONFLICT, &m);
    }
    if c.motor.tarda() {
        let mut respuesta = sesion::json_respuesta(StatusCode::OK, json!({}));
        respuesta.extensions_mut().insert(Pendiente {
            persona: c.persona.id,
            huella: c.huella.into(),
            escritorio: id.into(),
            nombre,
            uuid,
            generacion,
            nota,
        });
        return Ok(Cambio {
            respuesta,
            registro: None,
        });
    }
    // El motor simulado no tiene pantallas: vale la guardada o una de muestra.
    let foto = miniaturas::guardada(c.bd, id).unwrap_or_else(|| asistente::JPEG_SIMULADO.to_vec());
    let n = Nueva {
        persona: c.persona.id,
        escritorio: id,
        nombre: &nombre,
        nota: &nota,
        ahora: c.ahora,
    };
    insertar(c.bd, n, &foto)
}

/// Hace la captura que haya quedado pedida y, si todo sigue igual, la guarda.
pub(super) async fn pedir(portal: &Arc<PortalSolo>, mut r: Respuesta) -> Respuesta {
    let Some(p) = r.extensions_mut().remove::<Pendiente>() else {
        return r;
    };
    let foto = miniaturas::grande(portal, &p.uuid, p.generacion).await;
    let Some(foto) = foto else {
        return error(
            StatusCode::CONFLICT,
            "No hay imagen de la pantalla ahora mismo. Inténtalo de nuevo en unos segundos.",
        );
    };
    let portal = portal.clone();
    let hecho = tokio::task::spawn_blocking(move || de_vuelta(&portal, &p, &foto));
    match hecho.await {
        Ok(Ok(r)) => r,
        _ => averia(),
    }
}

/// Mientras se hacía la foto puede haber empezado un examen, cerrado la sesión o cambiado el escritorio.
fn de_vuelta(portal: &PortalSolo, p: &Pendiente, foto: &[u8]) -> Result<Respuesta, Error> {
    let mut e = portal.estado()?;
    e.bd.a_la_vez(|bd| {
        let ahora = segundos()?;
        let cuenta = match portal.autorizar(bd, &p.huella, ahora, Rol::Alumno, false, true)? {
            Ok((c, _)) => c,
            Err(r) => return Ok(r.unwrap_or_else(pendiente)),
        };
        if let Some(m) = examen::sin_cuaderno(bd, p.persona, Some(&p.escritorio))? {
            return Ok(error(StatusCode::CONFLICT, &m));
        }
        let igual = "SELECT 1 FROM escritorios WHERE id=? AND dueno=? AND uuid=? AND generacion=? AND estado='listo'";
        if cuenta.persona.id != p.persona
            || !bd
                .prepare(igual)?
                .exists(params![p.escritorio, p.persona, p.uuid, p.generacion])?
        {
            return Ok(error(
                StatusCode::CONFLICT,
                "El escritorio ha cambiado mientras se guardaba. Vuelve a probar.",
            ));
        }
        let n = Nueva {
            persona: p.persona,
            escritorio: &p.escritorio,
            nombre: &p.nombre,
            nota: &p.nota,
            ahora,
        };
        Ok(insertar(bd, n, foto)?.respuesta)
    })
}

fn lista(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(r) = en_examen(c)? {
        return Ok(r);
    }
    let cuadernos = filas(
        c.bd,
        "SELECT escritorio,
            (SELECT nombre FROM cuaderno u WHERE u.persona=x.persona AND u.escritorio=x.escritorio ORDER BY cuando DESC LIMIT 1) nombre,
            count(*) pruebas,max(cuando) ultima,
            EXISTS(SELECT 1 FROM escritorios e WHERE e.id=x.escritorio AND e.estado<>'papelera') existe
         FROM cuaderno x WHERE persona=? GROUP BY escritorio ORDER BY ultima DESC",
        [c.persona.id],
    )?;
    let ocupa: i64 = c.bd.query_row(
        "SELECT coalesce(sum(bytes),0) FROM cuaderno WHERE persona=?",
        [c.persona.id],
        |r| r.get(0),
    )?;
    hecho(json!({"cuadernos":cuadernos,"bytes":ocupa,"tope_bytes":TOPE_PERSONA,"tope":POR_PERSONA}))
}

fn pruebas(c: &Contexto<'_>) -> Result<Vec<(String, String, f64, String)>, Error> {
    Ok(c.bd
        .prepare("SELECT id,nombre,cuando,nota FROM cuaderno WHERE persona=? AND escritorio=? ORDER BY orden")?
        .query_map(params![c.persona.id, c.camino[1]], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
        })?
        .collect::<rusqlite::Result<_>>()?)
}

/// El nombre es el que tenía en la última prueba.
fn titulo(l: &[(String, String, f64, String)]) -> Option<&str> {
    l.iter()
        .max_by(|a, b| a.2.total_cmp(&b.2))
        .map(|x| x.1.as_str())
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(r) = en_examen(c)? {
        return Ok(r);
    }
    let l = pruebas(c)?;
    let suyo = propio(c, c.camino[1])?;
    let nombre = suyo.as_ref().map(|x| x.0.as_str()).or_else(|| titulo(&l));
    let lista = l
        .iter()
        .map(|(id, _, cuando, nota)| json!({"id":id,"cuando":cuando,"nota":nota}))
        .collect::<Vec<_>>();
    hecho(
        json!({"nombre":nombre,"pruebas":lista,"propio":suyo.is_some(),"tope":POR_CUADERNO,"largo":LARGO_NOTA}),
    )
}

fn archivo(tipo: &'static str, cuerpo: Vec<u8>) -> Respuesta {
    let mut r = texto(StatusCode::OK, tipo, cuerpo);
    archivos::cabeceras(&mut r, "no-store");
    r
}

fn imagen(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(r) = en_examen(c)? {
        return Ok(r);
    }
    let foto: Option<Vec<u8>> =
        c.bd.query_row(
            "SELECT foto FROM cuaderno WHERE persona=? AND escritorio=? AND id=?",
            params![c.persona.id, c.camino[1], c.camino[2]],
            |r| r.get(0),
        )
        .optional()?;
    match foto {
        Some(f) => Ok(Cambio {
            respuesta: archivo("image/jpeg", f),
            registro: None,
        }),
        None => falta(),
    }
}

fn anotar_prueba(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(r) = en_examen(c)? {
        return Ok(r);
    }
    let nota = match nota(c.datos) {
        Ok(n) => n,
        Err(m) => return no(StatusCode::BAD_REQUEST, &m),
    };
    let n = c.bd.execute(
        "UPDATE cuaderno SET nota=? WHERE persona=? AND escritorio=? AND id=?",
        params![nota, c.persona.id, c.camino[1], c.camino[2]],
    )?;
    if n == 0 {
        return falta();
    }
    hecho(json!({"ok":true}))
}

/// Cambia el sitio con la de antes o la de después.
fn mover(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(r) = en_examen(c)? {
        return Ok(r);
    }
    let hacia = match c.datos["hacia"].as_str() {
        Some("antes") => -1,
        Some("despues") => 1,
        _ => return no(StatusCode::BAD_REQUEST, "Di hacia dónde moverla."),
    };
    let mut l = pruebas(c)?.into_iter().map(|x| x.0).collect::<Vec<_>>();
    let Some(i) = l.iter().position(|x| x == c.camino[2]) else {
        return falta();
    };
    let Some(j) = i.checked_add_signed(hacia).filter(|j| *j < l.len()) else {
        return hecho(json!({"ok":true}));
    };
    l.swap(i, j);
    for (orden, id) in l.iter().enumerate() {
        c.bd.execute(
            "UPDATE cuaderno SET orden=? WHERE id=?",
            params![orden as i64 + 1, id],
        )?;
    }
    hecho(json!({"ok":true}))
}

fn borrar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(r) = en_examen(c)? {
        return Ok(r);
    }
    let n = c.bd.execute(
        "DELETE FROM cuaderno WHERE persona=? AND escritorio=? AND id=?",
        params![c.persona.id, c.camino[1], c.camino[2]],
    )?;
    if n == 0 {
        return falta();
    }
    hecho(json!({"ok":true}))
}

fn borrar_todo(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(r) = en_examen(c)? {
        return Ok(r);
    }
    let n = c.bd.execute(
        "DELETE FROM cuaderno WHERE persona=? AND escritorio=?",
        params![c.persona.id, c.camino[1]],
    )?;
    hecho(json!({"borradas":n}))
}

fn escapar(t: &str) -> String {
    t.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
        .replace('\'', "&#39;")
}
fn fecha(t: f64) -> String {
    Local
        .timestamp_opt(t as i64, 0)
        .single()
        .map(|d| d.format("%d/%m/%Y %H:%M:%S").to_string())
        .unwrap_or_default()
}

const ESTILO: &str = "body{font:16px/1.5 system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;color:#111;background:#fff}\
h1{margin:0}section{margin-top:2rem;break-inside:avoid}h2{font-size:1.1rem;margin:0 0 .5rem}\
img{display:block;max-width:100%;height:auto;border:1px solid #999}p.nota{white-space:pre-wrap;overflow-wrap:anywhere}\
@media print{body{margin:0;max-width:none}img{max-height:21cm}}";

/// Un solo archivo con las imágenes dentro y sin nada de fuera.
fn memoria(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(r) = en_examen(c)? {
        return Ok(r);
    }
    let l = pruebas(c)?;
    let Some(nombre) = titulo(&l) else {
        return no(StatusCode::NOT_FOUND, "Este cuaderno está vacío.");
    };
    let persona: String = c.bd.query_row(
        "SELECT nombre FROM personas WHERE id=?",
        [c.persona.id],
        |r| r.get(0),
    )?;
    let (nombre, persona) = (escapar(nombre), escapar(&persona));
    let mut html = format!(
        "<!doctype html>\n<html lang=\"es\"><head><meta charset=\"utf-8\">\
<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\
<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">\
<title>Memoria de {nombre}</title><style>{ESTILO}</style></head><body>\n\
<header><h1>Memoria de {nombre}</h1><p>{persona} · {}</p></header>\n",
        fecha(c.ahora)
    );
    for (n, (id, _, cuando, nota)) in l.iter().enumerate() {
        let foto: Vec<u8> =
            c.bd.query_row("SELECT foto FROM cuaderno WHERE id=?", [id], |r| r.get(0))?;
        let (n, cuando, nota) = (n + 1, fecha(*cuando), escapar(nota));
        html.push_str(&format!(
            "<section><h2>Prueba {n} · {cuando}</h2>\
<img alt=\"Captura de la prueba {n}\" src=\"data:image/jpeg;base64,{}\">\
<p class=\"nota\">{nota}</p></section>\n",
            Base64::encode_string(&foto)
        ));
    }
    html.push_str("</body></html>\n");
    let mut respuesta = archivo("text/html; charset=utf-8", html.into_bytes());
    respuesta.headers_mut().insert(
        header::CONTENT_DISPOSITION,
        HeaderValue::from_static("attachment; filename=\"memoria.html\""),
    );
    Ok(Cambio {
        respuesta,
        registro: None,
    })
}
