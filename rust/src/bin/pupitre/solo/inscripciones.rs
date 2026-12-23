//! Claves para darse de alta, claves de API y claves SSH.
use super::*;
use claves::texto;
use personas::{identificador, mal};
use rusqlite::OptionalExtension;
use sesion::consultas::puede_inscribir;
mod api;
mod registro;
mod ssh;

fn vacio(v: &Value) -> bool {
    match v {
        Value::Null | Value::Bool(false) => true,
        Value::Bool(true) => false,
        Value::Number(n) => n.as_f64() == Some(0.),
        Value::String(s) => s.is_empty(),
        Value::Array(l) => l.is_empty(),
        Value::Object(o) => o.is_empty(),
    }
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    // El registro y el alta de claves de API calculan scrypt: van por PortalSolo::identificacion.
    Some(match (m, camino) {
        (&Method::POST, ["acceso", "inscripciones"]) => Ruta::nueva(Rol::Docente, nueva),
        (&Method::DELETE, ["acceso", "inscripciones", id]) if identificador(id) => {
            Ruta::nueva(Rol::Docente, borrar)
        }
        (&Method::DELETE, ["acceso", "claves", id]) if identificador(id) => {
            Ruta::nueva(Rol::Docente, api::borrar).en_persona()
        }
        (&Method::POST, ["claves-ssh"]) => Ruta::nueva(Rol::Alumno, ssh::nueva).en_persona(),
        (&Method::DELETE, ["claves-ssh", id]) if identificador(id) => {
            Ruta::nueva(Rol::Alumno, ssh::borrar).en_persona()
        }
        _ => return None,
    })
}

fn entero(d: &Value, k: &str, campo: &str, mayor: i64) -> Result<i64, String> {
    d[k].as_i64()
        .filter(|n| (1..=mayor).contains(n))
        .ok_or_else(|| format!("Revisa {campo}: entre 1 y {mayor}."))
}

/// Lo que da str(v or "") en Python con lo que puede llegar en un campo de texto.
fn escrito(v: &Value) -> String {
    match v {
        v if vacio(v) => String::new(),
        Value::String(s) => s.clone(),
        Value::Bool(_) => "True".to_owned(),
        v => v.to_string(),
    }
}

fn nueva(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (d, p) = (c.datos, c.persona);
    let cat = if vacio(&d["categoria"]) {
        Some(p.categoria.as_str())
    } else {
        d["categoria"].as_str()
    };
    let grupo = match texto(d, "grupo", "el grupo", 30) {
        Ok(g) => g,
        Err(m) => return Ok(mal(&m)),
    };
    let rol = d["rol"]
        .as_str()
        .filter(|r| matches!(*r, "alumno" | "docente"));
    let existe = |cat: &str| {
        c.bd.prepare("SELECT 1 FROM categorias WHERE id=?")?
            .exists([cat])
    };
    let (Some(cat), Some(rol)) = (cat, rol) else {
        return Ok(mal("Revisa el tipo de cuenta y la categoría."));
    };
    if !existe(cat)? {
        return Ok(mal("Revisa el tipo de cuenta y la categoría."));
    }
    let grupo = grupos::existente(&sesion::consultas::nombres(c.bd, cat)?, grupo);
    if !puede_inscribir(c.bd, p, &json!({"categoria":cat,"grupo":grupo,"rol":rol}))? {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            if p.rol == Rol::Docente {
                "Solo puedes crear claves para el alumnado de tus grupos."
            } else {
                "No puedes crear esa clave de registro."
            },
        ));
    }
    let plazos = entero(d, "dias", "los días", 365)
        .and_then(|n| Ok((n, entero(d, "maximo", "el número de usos", 1000)?)));
    let (dias, maximo) = match plazos {
        Ok(v) => v,
        Err(m) => return Ok(mal(&m)),
    };
    // Sin las letras y cifras que se confunden al copiarlas de la pizarra.
    const LETRAS: &[u8] = b"ABCDEFGHJKMNPQRSTUVWXYZ23456789";
    let clave: String = (0..8)
        .map(|_| LETRAS[rand::random_range(0..LETRAS.len())] as char)
        .collect();
    c.bd.execute("INSERT INTO inscripciones(clave,categoria,grupo,rol,caduca,maximo,autor,creado) VALUES(?,?,?,?,?,?,?,?)",
        params![clave,cat,grupo,rol,c.ahora+(dias*86400) as f64,maximo,p.id,c.ahora])?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"clave":clave}),
        Some(format!(
            "Crea una clave de registro para {grupo} ({rol}, {maximo} usos)"
        )),
    ))
}

fn borrar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id: i64 = c.camino[2].parse()?;
    let x = sesion::consultas::filas(
        c.bd,
        "SELECT categoria,grupo,rol FROM inscripciones WHERE id=?",
        [id],
    )?
    .pop();
    let Some(x) = x else {
        return Ok(oculta());
    };
    if !puede_inscribir(c.bd, c.persona, &x)? {
        return Ok(oculta());
    }
    c.bd.execute("DELETE FROM inscripciones WHERE id=?", [id])?;
    Ok(Cambio::bien(&format!(
        "Anula una clave de registro de {}",
        x["grupo"].as_str().ok_or("Falta el grupo.")?
    )))
}
fn oculta() -> Cambio {
    Cambio::fallo(StatusCode::NOT_FOUND, "Esa clave de registro no existe.")
}
