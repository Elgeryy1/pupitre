use super::*;
use pupitre::csvs::llano;
use rusqlite::OptionalExtension;
use sesion::consultas::{cuota_guardada, nombres};

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if m != Method::POST {
        return None;
    }
    Some(match camino {
        ["personas"] => Ruta::nueva(Rol::Gestor, alta).temporal(),
        ["personas", id, "clave"]
            if (1..=12).contains(&id.len()) && id.bytes().all(|x| x.is_ascii_digit()) =>
        {
            Ruta::nueva(Rol::Docente, renovar).en_persona().temporal()
        }
        ["categorias", cat, "politica"] | ["categorias", cat, "politica", _]
            if (1..=40).contains(&cat.len())
                && cat
                    .bytes()
                    .all(|x| x.is_ascii_lowercase() || x.is_ascii_digit() || x == b'-') =>
        {
            Ruta::nueva(Rol::Gestor, normas)
        }
        _ => return None,
    })
}

pub(super) struct Temporal {
    clave: String,
    guardada: String,
}

impl Temporal {
    pub fn nueva() -> Result<Self, Error> {
        fn elegir(s: &[u8]) -> char {
            s[rand::random_range(0..s.len())] as char
        }
        let mut clave = String::new();
        for n in 0..3 {
            if n > 0 {
                clave.push('-')
            }
            for _ in 0..3 {
                clave.push(elegir(b"bdfglmnprstz"));
                clave.push(elegir(b"aeiou"));
            }
        }
        clave.push_str(&rand::random_range(10..100).to_string());
        Ok(Self {
            guardada: claves::cifrar(&clave)?,
            clave,
        })
    }
}

fn mal(m: &str) -> Cambio {
    Cambio::fallo(StatusCode::BAD_REQUEST, m)
}
fn conflicto(m: &str) -> Cambio {
    Cambio::fallo(StatusCode::CONFLICT, m)
}
fn baja(bd: &Connection, cat: &str) -> rusqlite::Result<bool> {
    bd.prepare("SELECT 1 FROM bajas WHERE tipo='categoria' AND clave=?")?
        .exists([cat])
}

fn cupo(bd: &Connection, cat: &str, grupo: &str) -> Result<Option<Cambio>, Error> {
    for (ambito, clave, nombre, g) in [
        (
            "limite-grupo",
            format!("{cat}/{grupo}"),
            format!("el grupo {grupo}"),
            Some(grupo),
        ),
        (
            "limite-categoria",
            cat.to_owned(),
            "la categoría".to_owned(),
            None,
        ),
    ] {
        if g == Some("") {
            continue;
        }
        if let Some(max) = cuota_guardada(bd, ambito, &clave)?["personas"].as_i64() {
            let n: i64 = bd.query_row(
                "SELECT count(*) FROM personas WHERE categoria=?1 AND (?2 IS NULL OR grupo=?2)",
                params![cat, g],
                |r| r.get(0),
            )?;
            if n >= max {
                return Ok(Some(conflicto(&format!(
                    "No caben más cuentas: {nombre} tiene un máximo de {max}."
                ))));
            }
        }
    }
    Ok(None)
}

fn alta(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let p = c.persona;
    let Some(rol) = serde_json::from_value::<Rol>(d["rol"].clone())
        .ok()
        .filter(|r| p.rol == Rol::Admin || *r < p.rol)
    else {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "No puedes crear ese tipo de cuenta.",
        ));
    };
    let cat = if p.rol != Rol::Admin || d["categoria"].is_null() || d["categoria"] == "" {
        &p.categoria
    } else {
        d["categoria"].as_str().unwrap_or("")
    };
    if !c
        .bd
        .prepare("SELECT 1 FROM categorias WHERE id=?")?
        .exists([cat])?
    {
        return Ok(mal("Revisa el tipo de cuenta y la categoría."));
    }
    let mut grupo =
        if d["grupo"].is_null() || d["grupo"].as_str().is_some_and(|s| s.trim().is_empty()) {
            String::new()
        } else {
            match claves::texto(d, "grupo", "el grupo", 30) {
                Ok(s) => s,
                Err(m) => return Ok(mal(&m)),
            }
        };
    if !grupo.is_empty() {
        let grupos = nombres(c.bd, cat)?;
        let plano = llano(&grupo);
        if !grupos.contains(&grupo)
            && let Some(g) = grupos.into_iter().find(|g| llano(g) == plano)
        {
            grupo = g
        }
    }
    if baja(c.bd, cat)? {
        return Ok(conflicto("Esa categoría se está eliminando."));
    }
    if let Some(f) = cupo(c.bd, cat, &grupo)? {
        return Ok(f);
    }
    if let Some(v) = d.get("parar_solo")
        && !v.as_str().is_some_and(|s| {
            s.len() < 6
                && s.bytes().all(|b| b.is_ascii_digit())
                && matches!(s.parse::<u32>(), Ok(0 | 10..=10080))
        })
    {
        return Ok(mal(
            "El tiempo de apagado va de 10 minutos a 7 días. Pon 0 para no usarlo.",
        ));
    }
    let usuario = match claves::usuario(d) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let nombre = match claves::texto(d, "nombre", "el nombre", 60) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    if c.bd
        .prepare("SELECT 1 FROM personas WHERE usuario=?")?
        .exists([&usuario])?
    {
        return Ok(conflicto(&format!("Ya existe el usuario «{usuario}».")));
    }
    let t = c.temporal.ok_or("Falta la contraseña temporal.")?;
    let id = insertar(
        c.bd,
        &usuario,
        &nombre,
        Some((&grupo, rol, cat)),
        &t.guardada,
        c.ahora,
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id,"usuario":usuario,"nombre":d["nombre"],"clave":t.clave}),
        Some(format!("Crea la cuenta {usuario} ({})", rol.nombre())),
    ))
}

pub(super) fn insertar(
    bd: &Connection,
    usuario: &str,
    nombre: &str,
    alta: Option<(&str, Rol, &str)>,
    guardada: &str,
    ahora: f64,
) -> Result<i64, Error> {
    let temporal = alta.is_some();
    let (grupo, rol, cat) = alta.unwrap_or(("", Rol::Admin, "general"));
    bd.execute("INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,cambiar,creado,categoria)
        VALUES(1+MAX((SELECT COALESCE(MAX(id),0) FROM personas),
        (SELECT COALESCE(MAX(CAST(valor AS INTEGER)),0) FROM ajustes WHERE clave='ultima_persona')),?,?,?,?,?,?,?,?)",
        params![usuario,nombre,grupo,rol.nombre(),guardada,temporal,ahora,cat])?;
    Ok(bd.last_insert_rowid())
}

fn renovar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1].parse::<i64>()?;
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa cuenta no existe.");
    if id == c.persona.id {
        return Ok(conflicto("No puedes hacer esto con tu propia cuenta."));
    }
    let Some((usuario, nombre, rol, categoria, externa)) =
        c.bd.query_row(
            "SELECT usuario,nombre,rol,categoria,clave='externa$$' FROM personas WHERE id=?",
            [id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, bool>(4)?,
                ))
            },
        )
        .optional()?
    else {
        return Ok(oculta());
    };
    let otra = Persona {
        id,
        categoria,
        rol: serde_json::from_value(json!(rol))?,
    };
    if !c.persona.manda_sobre(c.bd, &otra)? {
        return Ok(oculta());
    }
    if externa && c.bd.prepare("SELECT 1 FROM identidades i JOIN proveedores v ON v.id=i.proveedor WHERE i.persona=? AND v.activo=1")?.exists([id])?{
        return Ok(conflicto(&format!("{nombre} entra con una cuenta externa. Su contraseña se cambia donde se la dieron.")))
    }
    let t = c.temporal.ok_or("Falta la contraseña temporal.")?;
    cambiar(c.bd, id, &t.guardada, c.ahora, true)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"nombre":nombre,"usuario":usuario,"clave":t.clave}),
        Some(format!("Renueva la contraseña de {usuario}")),
    ))
}

pub(super) fn cambiar(
    bd: &Connection,
    id: i64,
    clave: &str,
    t: f64,
    temporal: bool,
) -> Result<(), Error> {
    bd.execute(
        "UPDATE personas SET clave=?,cambiar=?,clave_desde=? WHERE id=?",
        params![clave, temporal, t, id],
    )?;
    bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
    Ok(())
}

fn validar(d: &mut Value) -> bool {
    if d.get("ultimas").is_none() {
        d["ultimas"] = json!(0)
    }
    if d.as_object().is_none_or(|o| o.len() != 8)
        || !d["sin_usuario"].is_boolean()
        || !matches!(d["dias"].as_u64(), Some(0 | 30..=1000))
        || !matches!(d["ultimas"].as_u64(), Some(0..=10))
    {
        return false;
    }
    let Some(largo @ 10..=64) = d["largo"].as_u64() else {
        return false;
    };
    let mut total = 0;
    for k in ["minuscula", "mayuscula", "numero", "simbolo"] {
        if let Some(b) = d[k].as_bool() {
            d[k] = json!(u8::from(b))
        }
        let Some(n @ 0..=10) = d[k].as_u64() else {
            return false;
        };
        total += n;
    }
    total <= largo
}

fn normas(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let cat = c.camino[1];
    let rol = match c.camino.get(3) {
        None => None,
        Some(s) => match serde_json::from_value::<Rol>(json!(s)) {
            Ok(r) => Some(r),
            Err(_) => {
                return Ok(Cambio::fallo(
                    StatusCode::NOT_FOUND,
                    "Ese tipo de cuenta no existe.",
                ));
            }
        },
    };
    let nombre =
        c.bd.query_row("SELECT nombre FROM categorias WHERE id=?", [cat], |r| {
            r.get::<_, String>(0)
        })
        .optional()?;
    let Some(nombre) = nombre.filter(|_| c.persona.rol == Rol::Admin || cat == c.persona.categoria)
    else {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa categoría no existe.",
        ));
    };
    if baja(c.bd, cat)? {
        return Ok(conflicto("Esa categoría se está eliminando."));
    }
    if rol.is_some_and(|r| r > c.persona.rol) {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Esas normas las pone administración.",
        ));
    }
    let mut clave = format!("politica:{cat}");
    let mut mensaje = format!("Cambia las normas de contraseña de «{nombre}»");
    let mut d = c.datos.clone();
    if let Some(r) = rol {
        clave.push_str(&format!(":{}", r.nombre()));
        mensaje.push_str(&format!(" para {}", r.nombre()));
        if let Some(o) = d.as_object_mut() {
            o.remove("propia");
        }
    }
    if rol.is_some() && c.datos["propia"] == false {
        c.bd.execute("DELETE FROM ajustes WHERE clave=?", [clave])?;
    } else {
        if !validar(&mut d) {
            return Ok(mal(
                "Revisa los datos: entre 10 y 64 caracteres, hasta 10 de cada clase sin pasar de la longitud, y una caducidad de 30 a 1000 días o ninguna.",
            ));
        }
        c.bd.execute("INSERT INTO ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",params![clave,d.to_string()])?;
    }
    c.bd.execute("DELETE FROM claves_antes WHERE NOT EXISTS(SELECT 1 FROM ajustes WHERE clave LIKE 'politica:%' AND json_extract(valor,'$.ultimas')>0)",[])?;
    Ok(Cambio::bien(&mensaje))
}
