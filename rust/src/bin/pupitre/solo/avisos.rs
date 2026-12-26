//! Avisos en la página de entrada y dentro del portal.
use super::*;
use rusqlite::OptionalExtension;
use std::collections::BTreeSet;
use unicode_general_category::{GeneralCategory::*, get_general_category};
use unicode_normalization::UnicodeNormalization;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let ["acceso", "avisos", resto @ ..] = camino else {
        return None;
    };
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    Some(match (m, resto) {
        (&Method::POST, []) => Ruta::nueva(Rol::Docente, guardar),
        (&Method::POST, [i]) if numero(i) => Ruta::nueva(Rol::Docente, guardar),
        (&Method::DELETE, [i]) if numero(i) => Ruta::nueva(Rol::Docente, borrar),
        (&Method::POST, [i, "visto"]) if numero(i) => Ruta::nueva(Rol::Alumno, visto).en_persona(),
        _ => return None,
    })
}

/// El aviso de la ruta, si lo puede gestionar: su número y su título.
fn suyo(c: &Contexto<'_>) -> Result<Option<(i64, String)>, Error> {
    let fila =
        c.bd.query_row(
            "SELECT id,titulo,donde,autor FROM avisos WHERE id=?",
            [c.camino[2].parse::<i64>()?],
            |f| {
                Ok((
                    (f.get(0)?, f.get(1)?),
                    f.get::<_, String>(2)?,
                    f.get::<_, Option<i64>>(3)?,
                ))
            },
        )
        .optional()?;
    let Some((aviso, donde, autor)) = fila else {
        return Ok(None);
    };
    let p = c.persona;
    let vale = p.rol == Rol::Admin
        || donde == "portal"
            && match autor {
                Some(a) => a == p.id || p.rol == Rol::Gestor && p.alcanza(c.bd, a)?,
                None => false,
            };
    Ok(vale.then_some(aviso))
}

fn no_existe() -> Result<Cambio, Error> {
    Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Ese aviso no existe."))
}

/// A quién va dirigido. `None` si no puede escribir a alguno.
fn destinos(c: &Contexto<'_>, l: &[Value]) -> Result<Option<BTreeSet<(String, String)>>, Error> {
    let p = c.persona;
    let mut res = BTreeSet::new();
    for x in l {
        let con = x["con"].as_str().unwrap_or_default();
        let valor = match x.get("valor") {
            None => String::new(),
            Some(Value::String(s)) => s.clone(),
            Some(Value::Number(n)) => n.to_string(),
            Some(_) => return Ok(None),
        };
        let (cat, grupo) = valor.split_once('/').unwrap_or((&valor, ""));
        let vale = match (p.rol, con) {
            (_, "grupo") if grupo.is_empty() => false,
            (Rol::Admin, "todos") => valor.is_empty(),
            (Rol::Admin, "rol") => {
                matches!(valor.as_str(), "alumno" | "docente" | "gestor" | "admin")
            }
            (Rol::Admin, "categoria" | "grupo") => {
                c.bd.prepare("SELECT 1 FROM categorias WHERE id=?")?
                    .exists([cat])?
            }
            (Rol::Gestor, "categoria") => valor == p.categoria,
            (Rol::Gestor, "grupo") => cat == p.categoria,
            (Rol::Docente, "grupo") => p.lleva_grupo(c.bd, &valor)?,
            _ => false,
        };
        if !vale {
            return Ok(None);
        }
        res.insert((con.to_owned(), valor));
    }
    Ok(Some(res))
}

/// Dirección web completa. Rechaza lo mismo que `urlsplit` de Python.
fn direccion(s: &str) -> bool {
    if s.chars().count() > 500
        || s.chars().any(|c| {
            c == ' '
                || matches!(
                    get_general_category(c),
                    Control
                        | Format
                        | PrivateUse
                        | Unassigned
                        | SpaceSeparator
                        | LineSeparator
                        | ParagraphSeparator
                )
        })
    {
        return false;
    }
    let Some((esquema, resto)) = s.split_once("://") else {
        return false;
    };
    if !matches!(esquema.to_ascii_lowercase().as_str(), "http" | "https") {
        return false;
    }
    let sitio = resto.split(['/', '?', '#']).next().unwrap_or_default();
    if !sitio.is_ascii() {
        let antes = sitio.replace(['@', ':'], "");
        let normal = antes.nfkc().collect::<String>();
        if normal != antes && normal.contains(['/', '?', '#', '@', ':']) {
            return false;
        }
    }
    let equipo = sitio.rsplit('@').next().unwrap_or_default();
    if !sitio.contains(['[', ']']) {
        return !equipo.split(':').next().unwrap_or_default().is_empty();
    }
    // Entre corchetes solo vale una IPv6, con su zona si la lleva.
    let Some((dentro, puerto)) = equipo.strip_prefix('[').and_then(|x| x.split_once(']')) else {
        return false;
    };
    let (ip, zona) = dentro
        .split_once('%')
        .map_or((dentro, None), |(i, z)| (i, Some(z)));
    (puerto.is_empty() || puerto.starts_with(':'))
        && ip.parse::<std::net::Ipv6Addr>().is_ok()
        && zona.is_none_or(|z| !z.is_empty() && !z.contains('%'))
}

fn fecha(v: &Value, campo: &str) -> Result<Option<f64>, String> {
    if v.is_null() || v == "" {
        return Ok(None);
    }
    match v.as_f64().filter(|n| *n > 0. && *n < 1e11) {
        Some(n) => Ok(Some(n)),
        None => Err(format!("Revisa {campo}.")),
    }
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let mal = |m: &str| Ok(Cambio::fallo(StatusCode::BAD_REQUEST, m));
    let viejo = if c.camino.len() > 2 {
        let Some(x) = suyo(c)? else {
            return no_existe();
        };
        Some(x.0)
    } else {
        None
    };
    let donde = match d.get("donde") {
        None => "portal",
        Some(v) if v == "portal" => "portal",
        Some(v) if v == "entrada" && c.persona.rol == Rol::Admin => "entrada",
        _ => {
            return Ok(Cambio::fallo(
                StatusCode::FORBIDDEN,
                "No puedes poner avisos ahí.",
            ));
        }
    };
    let enlace = match &d["enlace"] {
        v if claves::vacio(v) => "",
        Value::String(s) if direccion(s) => s,
        _ => return mal("El enlace debe empezar por https://"),
    };
    let (desde, hasta) = match fecha(&d["desde"], "la fecha de inicio")
        .and_then(|a| Ok((a, fecha(&d["hasta"], "la fecha de fin")?)))
    {
        Ok(x) => x,
        Err(m) => return mal(&m),
    };
    if let (Some(a), Some(b)) = (desde, hasta)
        && b <= a
    {
        return mal("El aviso acaba antes de empezar. Revisa las fechas.");
    }
    let Some(tono) = d["tono"]
        .as_str()
        .filter(|t| matches!(*t, "info" | "ojo" | "mal"))
    else {
        return mal("Elige el tipo de aviso.");
    };
    let para = if donde == "portal" {
        let Some(l) = d["destinos"]
            .as_array()
            .filter(|l| (1..=100).contains(&l.len()))
        else {
            return mal("Elige a quién va dirigido el aviso.");
        };
        let Some(l) = destinos(c, l)? else {
            return Ok(Cambio::fallo(
                StatusCode::FORBIDDEN,
                "No puedes enviar avisos a ese destino.",
            ));
        };
        l
    } else {
        BTreeSet::new()
    };
    let titulo = match claves::texto(d, "titulo", "el título", 80) {
        Ok(t) => t,
        Err(m) => return mal(&m),
    };
    let Some(texto) = acceso::parrafos(&d["texto"], 1000, true) else {
        return mal("Revisa el texto: entre 1 y 1000 caracteres.");
    };
    let id = if let Some(id) = viejo {
        c.bd.execute(
            "UPDATE avisos SET donde=?,titulo=?,texto=?,tono=?,enlace=?,desde=?,hasta=? WHERE id=?",
            params![donde, titulo, texto, tono, enlace, desde, hasta, id],
        )?;
        c.bd.execute("DELETE FROM avisos_vistos WHERE aviso=?", [id])?;
        id
    } else {
        c.bd.execute("INSERT INTO avisos(donde,titulo,texto,tono,enlace,desde,hasta,autor,creado) VALUES(?,?,?,?,?,?,?,?,?)",
            params![donde,titulo,texto,tono,enlace,desde,hasta,c.persona.id,c.ahora])?;
        c.bd.last_insert_rowid()
    };
    olvidar(c.bd, id)?;
    for (con, valor) in para {
        c.bd.execute(
            "INSERT INTO compartido VALUES('aviso',?,?,?)",
            params![id.to_string(), con, valor],
        )?;
    }
    let (estado, que) = if viejo.is_some() {
        (StatusCode::OK, "Cambia")
    } else {
        (StatusCode::CREATED, "Publica")
    };
    Ok(Cambio::json(
        estado,
        json!({"id":id}),
        Some(format!("{que} el aviso «{titulo}»")),
    ))
}

fn olvidar(bd: &Connection, id: i64) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM compartido WHERE tipo='aviso' AND objeto=?",
        [id.to_string()],
    )?;
    Ok(())
}

fn borrar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some((id, titulo)) = suyo(c)? else {
        return no_existe();
    };
    c.bd.execute("DELETE FROM avisos WHERE id=?", [id])?;
    olvidar(c.bd, id)?;
    Ok(Cambio::bien(&format!("Elimina el aviso «{titulo}»")))
}

/// Los avisos que tiene por leer. Primero se acota la lista de avisos vigentes.
pub(super) fn pendientes(bd: &Connection, p: &Persona, ahora: f64) -> Result<Vec<Value>, Error> {
    let grupo = pupitre::permisos::en_grupo("c.valor", "p");
    // Administración también recibe solo lo que va dirigido a ella. Un aviso para el rol admin no le llega, igual que en Python.
    let rol = if p.rol == Rol::Admin {
        "-"
    } else {
        p.rol.nombre()
    };
    sesion::consultas::filas(
        bd,
        &format!(
            "WITH vigentes AS (
                SELECT id,titulo,texto,tono,enlace FROM avisos
                WHERE donde='portal' AND (desde IS NULL OR desde<=?1) AND (hasta IS NULL OR hasta>?1)
                ORDER BY id DESC LIMIT 50
            )
            SELECT a.id,a.titulo,a.texto,a.tono,a.enlace FROM vigentes a
            WHERE NOT EXISTS(SELECT 1 FROM avisos_vistos v WHERE v.aviso=a.id AND v.persona=?4)
              AND EXISTS(SELECT 1 FROM compartido c WHERE c.tipo='aviso' AND c.objeto=CAST(a.id AS TEXT)
                AND (c.con='todos' OR c.con='rol' AND c.valor=?2 OR c.con='categoria' AND c.valor=?3
                     OR c.con='grupo' AND EXISTS(SELECT 1 FROM personas p WHERE p.id=?4 AND {grupo})
                     OR c.con='persona' AND c.valor=CAST(?4 AS TEXT)))
            ORDER BY a.id DESC"
        ),
        params![ahora, rol, p.categoria, p.id],
    )
}

fn visto(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[2].parse::<i64>()?;
    if pendientes(c.bd, c.persona, c.ahora)?
        .iter()
        .any(|a| a["id"] == id)
    {
        c.bd.execute(
            "INSERT OR IGNORE INTO avisos_vistos VALUES(?,?)",
            [id, c.persona.id],
        )?;
    }
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}
