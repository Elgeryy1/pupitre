//! Medios de instalación. Compartir permite usarlos, pero no administrarlos.
use super::*;
use pupitre::permisos;
use sesion::consultas::filas;

pub(in crate::solo) fn gestionar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let p = c.persona;
    let oculto = || Cambio::fallo(StatusCode::NOT_FOUND, "Ese medio no existe.");
    let Some(m) = filas(
        c.bd,
        "SELECT m.id,m.nombre,m.detalle,m.tipo,m.tam,m.recibido,m.estado,m.aviso,m.dueno,m.creado,
        coalesce(nullif(p.nombre,''),'Cuenta eliminada') dueno_nombre,m.archivo,m.origen<>'' de_red
        FROM medios m LEFT JOIN personas p ON p.id=m.dueno WHERE m.id=? AND m.estado<>'borrando'",
        [id],
    )?
    .pop() else {
        return Ok(oculto());
    };
    let dueno = m["dueno"].as_i64();
    if p.rol != Rol::Admin
        && dueno != Some(p.id)
        && !(p.rol == Rol::Gestor
            && dueno.is_some()
            && p.alcanza(c.bd, dueno.unwrap_or_default())?)
    {
        return Ok(oculto());
    }
    let nota = match c.camino.get(2).copied() {
        None => return detalle(c, m),
        Some("editar") => {
            let (nombre, detalle) = match textos(c.datos) {
                Ok(v) => v,
                Err(e) => return Ok(mal(&e)),
            };
            c.bd.execute(
                "UPDATE medios SET nombre=?,detalle=?,tocado=? WHERE id=?",
                params![nombre, detalle, c.ahora, id],
            )?;
            "Cambia el medio"
        }
        Some("compartir") => {
            match permisos::compartir_en(c.bd, p, "medio", id, &c.datos["lista"]) {
                Ok(()) => "Cambia con quién comparte el medio",
                Err(permisos::Error::Problema(m, s)) => {
                    return Ok(Cambio::fallo(StatusCode::from_u16(s)?, m));
                }
                Err(permisos::Error::Base(e)) => return Err(e.into()),
            }
        }
        _ => return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Acción desconocida.")),
    };
    let nombre = m["nombre"].as_str().ok_or("Medio sin nombre")?;
    Ok(Cambio::bien(&format!("{nota} «{nombre}»")))
}

fn textos(d: &Value) -> Result<(String, String), String> {
    let nombre = claves::texto(d, "nombre", "el nombre del medio", 60)?;
    let vacio = match &d["detalle"] {
        Value::Null | Value::Bool(false) => true,
        Value::Number(n) => n.as_f64() == Some(0.),
        Value::String(s) => s.trim().is_empty(),
        Value::Array(a) => a.is_empty(),
        Value::Object(o) => o.is_empty(),
        _ => false,
    };
    let detalle = if vacio {
        String::new()
    } else {
        claves::texto(d, "detalle", "la descripción", 255)?
    };
    Ok((nombre, detalle))
}

fn detalle(c: &Contexto<'_>, mut m: Value) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let (donde, mut args) = c.persona.alcance("p");
    args.push(id.to_owned().into());
    let sql = format!(
        "SELECT e.nombre,p.nombre de,e.estado,({donde}) visible FROM escritorio_medios x
        JOIN escritorios e ON e.id=x.escritorio JOIN personas p ON p.id=e.dueno WHERE x.medio=?"
    );
    let mut usos = filas(c.bd, &sql, rusqlite::params_from_iter(args))?;
    let total = usos.len();
    m["usos"] = json!(total);
    usos.retain_mut(|u| u.as_object_mut().and_then(|o| o.remove("visible")) == Some(json!(1)));
    m["otros"] = json!(total - usos.len());
    m["usan"] = Value::Array(usos);
    m["mio"] = json!(true);
    m["de_red"] = json!(m["de_red"] == 1);
    m["compartido"] = json!(permisos::compartido_con(c.bd, "medio", id)?);
    Ok(Cambio::json(StatusCode::OK, m, None))
}
