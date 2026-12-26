//! Medios de instalación. Compartir permite usarlos, pero no administrarlos.
use super::*;
use pupitre::permisos;
use sesion::consultas::filas;

/// Suyo, o de alguien de su categoría si es gestor.
pub(super) fn gobierna(c: &Contexto<'_>, dueno: Option<i64>) -> Result<bool, Error> {
    let p = c.persona;
    Ok(p.rol == Rol::Admin
        || dueno == Some(p.id)
        || p.rol == Rol::Gestor && dueno.is_some() && p.alcanza(c.bd, dueno.unwrap_or_default())?)
}

pub(in crate::solo) fn propio(c: &Contexto<'_>, id: &str) -> Result<Option<Value>, Error> {
    let m = filas(
        c.bd,
        "SELECT m.id,m.nombre,m.detalle,m.tipo,m.tam,m.recibido,m.estado,m.aviso,m.dueno,m.creado,
        coalesce(nullif(p.nombre,''),'Cuenta eliminada') dueno_nombre,m.archivo,m.origen<>'' de_red
        FROM medios m LEFT JOIN personas p ON p.id=m.dueno WHERE m.id=? AND m.estado<>'borrando'",
        [id],
    )?
    .pop();
    Ok(match m {
        Some(m) if gobierna(c, m["dueno"].as_i64())? => Some(m),
        _ => None,
    })
}

pub(in crate::solo) fn gestionar(c: &mut Contexto<'_>, borrar: bool) -> Result<Cambio, Error> {
    let (id, p) = (c.camino[1], c.persona);
    let Some(m) = propio(c, id)? else {
        return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Ese medio no existe."));
    };
    let nombre = m["nombre"].as_str().ok_or("Medio sin nombre")?;
    if borrar {
        return eliminar(c, nombre);
    }
    let nota = match c.camino.get(2).copied() {
        None => return detalle(c, m),
        Some("dueno") => return traspasar(c, nombre),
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
            let cosa = quitado::Cosa {
                tipo: "medio",
                id,
                nombre,
                dueno: m["dueno"].as_i64(),
            };
            let antes = quitado::tienen(c.bd, &cosa)?;
            match permisos::compartir_en(c.bd, p, "medio", id, &c.datos["lista"]) {
                Ok(()) => {
                    let cambia = quitado::Cambia {
                        antes,
                        ..Default::default()
                    };
                    quitado::avisar(c, &cosa, cambia)?;
                    "Cambia con quién comparte el medio"
                }
                Err(permisos::Error::Problema(m, s)) => {
                    return Ok(Cambio::fallo(StatusCode::from_u16(s)?, m));
                }
                Err(permisos::Error::Base(e)) => return Err(e.into()),
            }
        }
        Some("detener") => {
            if let Some(b) = c.equipos.bajadas.get(id) {
                b.corte.cancel();
            }
            return Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None));
        }
        Some("reintentar") => {
            let puede =
                m["estado"] == "error" && m["de_red"] == 1 && !c.equipos.bajadas.contains_key(id);
            if !puede {
                return Ok(personas::conflicto(
                    "No hay ninguna descarga que reintentar.",
                ));
            }
            c.bd.execute(
                "UPDATE medios SET estado='bajando',aviso='',tocado=? WHERE id=?",
                params![c.ahora, id],
            )?;
            "Vuelve a descargar el medio"
        }
        _ => return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Acción desconocida.")),
    };
    Ok(Cambio::bien(&format!("{nota} «{nombre}»")))
}

pub(super) fn textos(d: &Value) -> Result<(String, String), String> {
    let nombre = claves::texto(d, "nombre", "el nombre del medio", 60)?;
    let detalle = claves::opcional(d, "detalle", "la descripción", 255)?;
    Ok((nombre, detalle))
}

fn traspasar(c: &Contexto<'_>, nombre: &str) -> Result<Cambio, Error> {
    let error = || mal("Elige a alguien del profesorado.");
    let Some(id) = c.datos["dueno"].as_i64() else {
        return Ok(error());
    };
    let Some((usuario,rol,categoria,grupo))=c.bd.query_row(
        "SELECT usuario,rol,categoria,grupo FROM personas WHERE id=? AND rol IN ('admin','gestor','docente')",[id],
        |r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?,r.get(2)?,r.get::<_,String>(3)?))).optional()? else {return Ok(error())};
    if !c.persona.alcanza(c.bd, id)? {
        return Ok(error());
    }
    let p = Persona {
        id,
        categoria,
        rol: serde_json::from_value(json!(rol))?,
    };
    if let Some(f) = crear::limites(c, &p, &grupo, "", 0, true, crear::Alta::Medio)? {
        return Ok(f);
    }
    c.bd.execute(
        "UPDATE medios SET dueno=?,tocado=? WHERE id=?",
        params![id, c.ahora, c.camino[1]],
    )?;
    Ok(Cambio::bien(&format!(
        "Pasa a {usuario} el medio «{nombre}»"
    )))
}

fn usos(c: &Contexto<'_>, vivos: bool) -> Result<(usize, Vec<Value>), Error> {
    let (donde, mut args) = c.persona.alcance("p");
    args.push(c.camino[1].to_owned().into());
    let filtro = if vivos {
        "AND e.estado NOT IN('apagado','error','papelera')"
    } else {
        ""
    };
    let sql=format!("SELECT e.nombre,p.nombre de,e.estado,({donde}) visible FROM escritorio_medios x
        JOIN escritorios e ON e.id=x.escritorio JOIN personas p ON p.id=e.dueno WHERE x.medio=? {filtro}");
    let mut usos = filas(c.bd, &sql, rusqlite::params_from_iter(args))?;
    let total = usos.len();
    usos.retain_mut(|u| u.as_object_mut().and_then(|o| o.remove("visible")) == Some(json!(1)));
    Ok((total, usos))
}

fn eliminar(c: &mut Contexto<'_>, nombre: &str) -> Result<Cambio, Error> {
    let id = c.camino[1];
    if c.equipos.escribiendo.contains(id) {
        return Ok(personas::conflicto(
            "Se está subiendo ahora mismo. Detén la subida antes.",
        ));
    }
    let (total, visibles) = usos(c, true)?;
    if total > 0 {
        let quien = if let Some(e) = visibles.first() {
            format!(
                "«{}», de {}",
                e["nombre"].as_str().unwrap_or_default(),
                e["de"].as_str().unwrap_or_default()
            )
        } else {
            "un escritorio de otra persona".into()
        };
        let mas = if total > 1 {
            format!(" y {} más", total - 1)
        } else {
            String::new()
        };
        return Ok(personas::conflicto(&format!(
            "Ahora mismo lo usa {quien}{mas}. Hay que pararlo antes."
        )));
    }
    let cosa = quitado::Cosa {
        tipo: "medio",
        id,
        nombre,
        dueno: c
            .bd
            .query_row("SELECT dueno FROM medios WHERE id=?", [id], |r| r.get(0))?,
    };
    let cambia = quitado::Cambia {
        antes: quitado::tienen(c.bd, &cosa)?,
        borrada: true,
        suyos: quitado::escritorios(
            c.bd,
            "SELECT e.dueno,e.nombre FROM escritorio_medios x JOIN escritorios e ON e.id=x.escritorio
             WHERE x.medio=? AND e.estado NOT IN('papelera','desechando','borrando') ORDER BY e.nombre",
            [id],
        )?,
        ..Default::default()
    };
    subida::tirar(c.bd, id)?;
    quitado::avisar(c, &cosa, cambia)?;
    if let Some(b) = c.equipos.bajadas.remove(id) {
        b.corte.cancel();
    }
    Ok(Cambio::bien(&format!("Elimina el medio «{nombre}»")))
}

fn detalle(c: &Contexto<'_>, mut m: Value) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let (total, usos) = usos(c, false)?;
    m["usos"] = json!(total);
    m["otros"] = json!(total - usos.len());
    m["usan"] = Value::Array(usos);
    m["mio"] = json!(true);
    if let Some((hecho, tam)) = c.equipos.bajadas.get(id).and_then(|b| b.progreso) {
        m["recibido"] = json!(hecho);
        m["tam"] = json!(tam);
    }
    m["de_red"] = json!(m["de_red"] == 1);
    m["compartido"] = json!(permisos::compartido_con(c.bd, "medio", id)?);
    Ok(Cambio::json(StatusCode::OK, m, None))
}
