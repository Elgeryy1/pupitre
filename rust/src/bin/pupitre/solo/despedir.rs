//! Baja en dos fases. La desactivación queda registrada antes de retirar discos.
use super::*;
use personas::{conflicto, mal};
use rusqlite::OptionalExtension;
use sesion::consultas::{cuota_guardada, cuota_personal, uso_cuota};

/// Lo que cambia de manos al eliminar una cuenta: tabla, quién lo tiene, qué es y cómo se llama.
pub(super) const HEREDA: [(&str, &str, &str, &str); 8] = [
    ("plantillas", "dueno", "plantilla", "nombre"),
    ("medios", "dueno", "medio", "nombre"),
    ("despliegues", "dueno", "despliegue", "nombre"),
    ("tareas", "autor", "tarea", "titulo"),
    ("practicas", "autor", "practica", "titulo"),
    ("practica_repartos", "autor", "reparto", "titulo"),
    ("examenes", "autor", "examen", "titulo"),
    ("maquinas_pedidas", "autor", "recogida", "titulo"),
];

pub(super) fn marcar(bd: &Connection, id: i64, quien: i64) -> Result<(), Error> {
    bd.execute(
        "INSERT OR IGNORE INTO bajas(tipo,clave,quien) VALUES('persona',?,?)",
        params![id.to_string(), quien],
    )?;
    bd.execute("UPDATE personas SET activa=0 WHERE id=?", [id])?;
    bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
    Ok(())
}

pub(super) fn cuenta(c: &Contexto<'_>, p: Persona, usuario: String) -> Result<Cambio, Error> {
    let bd = c.bd;
    let (n,activos):(i64,i64)=bd.query_row("SELECT COUNT(*),COUNT(*) FILTER(WHERE estado NOT IN('papelera','desechando')) FROM escritorios WHERE dueno=?",[p.id],|r|Ok((r.get(0)?,r.get(1)?)))?;
    let mut mensaje = format!("Elimina la cuenta {usuario}");
    let accion = if !c.datos["destino"].is_null() {
        let invalido = || mal("Elige a quién pasan sus escritorios.");
        let Some(id) = c.datos["destino"].as_i64() else {
            return Ok(invalido());
        };
        if id == p.id
            || !c.persona.alcanza(bd, id)?
            || bd
                .prepare("SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?")?
                .exists([id.to_string()])?
        {
            return Ok(invalido());
        }
        if n > 0 {
            // Quien los da a su propia cuenta los cuenta como suyos. A otra persona no le gastan cuota.
            let propios = if id == c.persona.id { "1" } else { "0" };
            if let Some(f) = caben(bd, &p, id, propios)? {
                return Ok(f);
            }
            let examen:Option<String>=bd.query_row("SELECT x.titulo FROM examen_puestos u JOIN examenes x ON x.id=u.examen JOIN escritorios e ON e.id=u.escritorio WHERE e.dueno=? AND u.fase<>'hecho' LIMIT 1",[p.id],|r|r.get(0)).optional()?;
            if let Some(t) = examen {
                return Ok(conflicto(&format!(
                    "Este escritorio está en el examen «{t}». Se podrá cambiar cuando acabe."
                )));
            }
            trasladar(c, p.id, id)?;
        }
        "conserva"
    } else {
        if activos > 0 && c.datos["escritorios"] != true {
            return Ok(conflicto("Tiene escritorios. Elige qué hacer con ellos."));
        }
        "borra"
    };
    if n > 0 {
        mensaje.push_str(&format!(
            " y {accion} {n} {}",
            if n == 1 { "escritorio" } else { "escritorios" }
        ))
    }
    marcar(bd, p.id, c.persona.id)?;
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(mensaje),
    ))
}

/// ¿Caben los escritorios de «de», todos o ninguno, en la cuenta `id`? `propios` es la condición SQL de los que gastan su cuota.
pub(super) fn caben(
    bd: &Connection,
    de: &Persona,
    id: i64,
    propios: &'static str,
) -> Result<Option<Cambio>, Error> {
    let (rol, categoria, g, nombre): (String, String, String, String) = bd.query_row(
        "SELECT rol,categoria,grupo,nombre FROM personas WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
    )?;
    if rol == "admin" {
        return Ok(None);
    }
    let contar = |donde: &str| {
        bd.query_row(&format!("SELECT COUNT(*),COALESCE(SUM(temporal),0),COALESCE(SUM(MAX(disco,disco_gb)+disco2_gb),0) FROM escritorios WHERE dueno=? AND {donde}"),[de.id],|r|Ok((r.get::<_,i64>(0)?,r.get::<_,i64>(1)?,r.get::<_,i64>(2)?)))
    };
    let (todos, suyos) = (contar("1")?, contar(propios)?);
    let mut limites = Vec::new();
    if suyos.0 > 0 {
        let p = Persona {
            id,
            categoria: categoria.clone(),
            rol: serde_json::from_value(json!(rol))?,
        };
        let mut v = cuota_personal(bd, &p)?;
        limites.push((
            nombre,
            v["cuota"].take(),
            v["uso"].take(),
            v["aparte"] == true,
            suyos,
        ));
    }
    let antiguo: String = bd.query_row("SELECT grupo FROM personas WHERE id=?", [de.id], |r| {
        r.get(0)
    })?;
    for (ambito, clave, grupo, nombre) in [
        (
            "limite-grupo",
            format!("{categoria}/{g}"),
            Some(g.as_str()),
            format!("el grupo {g}"),
        ),
        (
            "limite-categoria",
            categoria.clone(),
            None,
            "la categoría".into(),
        ),
    ] {
        if grupo == Some("") || categoria == de.categoria && grupo.is_none_or(|x| x == antiguo) {
            continue;
        }
        let lim = cuota_guardada(bd, ambito, &clave)?;
        if lim == json!({}) {
            continue;
        }
        let aparte = lim.get("temporales").is_some();
        limites.push((
            nombre,
            lim,
            uso_cuota(bd, None, &categoria, grupo, aparte)?,
            aparte,
            todos,
        ));
    }
    for (nombre, lim, uso, aparte, (n, t, gb)) in limites {
        for (k, suma) in [
            ("escritorios", if aparte { n - t } else { n }),
            ("temporales", if aparte { t } else { 0 }),
            ("disco", gb),
        ] {
            let Some(max) = lim[k].as_i64() else { continue };
            let usados = uso[k].as_i64().ok_or("Falta el uso.")?;
            if suma == 0 || usados + suma <= max {
                continue;
            }
            if k == "disco" {
                return Ok(Some(conflicto(&format!(
                    "No cabe tanto disco: el máximo para {nombre} es de {max} GB, ya usa {usados} y se añadirían {suma}."
                ))));
            }
            let verbo = if suma == 1 { "cabe" } else { "caben" };
            let tipo = if max == 1 {
                "escritorio"
            } else {
                "escritorios"
            };
            let temporal = if k == "temporales" {
                " de usar y tirar"
            } else {
                ""
            };
            return Ok(Some(conflicto(&format!(
                "No {verbo}: el máximo para {nombre} es de {max} {tipo}{temporal} y ya tiene {usados}."
            ))));
        }
    }
    Ok(None)
}

fn trasladar(c: &Contexto<'_>, de: i64, a: i64) -> Result<(), Error> {
    let bd = c.bd;
    let ids = bd
        .prepare("SELECT id FROM escritorios WHERE dueno=?")?
        .query_map([de], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for i in ids {
        for sql in [
            "UPDATE examen_puestos SET bloqueado=0 WHERE escritorio=?",
            "UPDATE tarea_para SET reparto='sin', entrega=CASE WHEN entrega IN('pendiente','copiando') THEN '' ELSE entrega END WHERE escritorio=?",
            "DELETE FROM ayudas WHERE escritorio=? AND atendida IS NULL",
            "DELETE FROM enlaces WHERE escritorio=?",
            "DELETE FROM web_compartida WHERE escritorio=?",
            "DELETE FROM web_puertos WHERE escritorio=?",
            "DELETE FROM enchufes WHERE escritorio=?1 AND red IN(SELECT r.id FROM tarjetas t JOIN redes r ON t.red=r.id WHERE t.escritorio=?1 AND r.clase='personal')",
            "DELETE FROM tarjetas WHERE escritorio=? AND red IN(SELECT id FROM redes WHERE clase='personal')",
        ] {
            bd.execute(sql, [&i])?;
        }
        bd.execute(
            "DELETE FROM reservas WHERE ambito='escritorio' AND objeto=? AND persona=?",
            params![i, de],
        )?;
        bd.execute("UPDATE escritorios SET despliegue=NULL,pieza=NULL,dueno=?,creador=?,visto=NULL WHERE id=?",params![a,c.persona.id,i])?;
        bd.execute(
            "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
            params![c.ahora, i],
        )?;
        bd.execute("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta)
            SELECT e.id,e.nombre,p.id,p.usuario,p.nombre,p.rol,p.grupo,p.categoria,e.ram,e.cpu,?1,?1 FROM escritorios e JOIN personas p ON e.dueno=p.id
            WHERE e.id=?2 AND e.estado IN('arrancando','listo','apagando','guardando','suspendiendo')",params![c.ahora,i])?;
    }
    Ok(())
}

pub(super) fn pendientes(bd: &mut Escritor, ahora: f64) -> Result<(), Error> {
    let bajas=bd.0.prepare("SELECT b.clave,p.id,p.nombre,h.id FROM bajas b LEFT JOIN personas p ON CAST(p.id AS TEXT)=b.clave LEFT JOIN personas h ON h.id=b.quien
        WHERE b.tipo='persona' AND NOT EXISTS(SELECT 1 FROM escritorios e WHERE e.dueno=p.id)")?
        .query_map([],|r|Ok((r.get::<_,String>(0)?,r.get::<_,Option<i64>>(1)?,r.get::<_,Option<String>>(2)?,r.get::<_,Option<i64>>(3)?)))?.collect::<rusqlite::Result<Vec<_>>>()?;
    for (clave, id, nombre, heredero) in bajas {
        let res = bd.a_la_vez(|bd| {
            if let (Some(id), Some(nombre)) = (id, nombre) {
                let h = match heredero {
                    Some(h)
                        if bd
                            .prepare("SELECT 1 FROM personas WHERE id=?")?
                            .exists([h])? =>
                    {
                        Some(h)
                    }
                    _ => None,
                };
                retirar(bd, id, &nombre, h, ahora)?;
            }
            bd.execute(
                "DELETE FROM bajas WHERE tipo='persona' AND clave=?",
                [&clave],
            )?;
            Ok(())
        });
        if res.is_err() {
            bd.a_la_vez(|bd|{
                bd.execute("UPDATE bajas SET aviso='No se ha podido eliminar.' WHERE tipo='persona' AND clave=?",[&clave])?;
                Ok(())
            })?;
        }
    }
    Ok(())
}

pub(super) fn quitar_red(bd: &Connection, id: i64) -> Result<(), Error> {
    bd.execute("DELETE FROM tarjetas WHERE red=?", [id])?;
    bd.execute("DELETE FROM enchufes WHERE red=?", [id])?;
    bd.execute(
        "DELETE FROM compartido WHERE tipo='red' AND objeto=?",
        [id.to_string()],
    )?;
    bd.execute("DELETE FROM redes WHERE id=?", [id])?;
    redes_centro::olvidar(bd, id)?;
    Ok(())
}

fn retirar(
    bd: &Connection,
    id: i64,
    nombre: &str,
    h: Option<i64>,
    ahora: f64,
) -> Result<(), Error> {
    let redes = bd
        .prepare("SELECT id FROM redes WHERE dueno=? AND (clase='personal' OR ? IS NULL)")?
        .query_map(params![id, h], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    for red in redes {
        quitar_red(bd, red)?;
    }
    bd.execute(
        "DELETE FROM reservas WHERE persona=? AND (ambito='escritorio' OR ? IS NULL)",
        params![id, h],
    )?;
    if let Some(h) = h {
        for sql in [
            "UPDATE redes SET dueno=? WHERE dueno=?",
            "UPDATE reservas SET persona=? WHERE persona=?",
            "UPDATE horarios SET persona=? WHERE persona=?",
        ] {
            bd.execute(sql, [h, id])?;
        }
    } else {
        bd.execute("DELETE FROM horarios WHERE persona=?", [id])?;
    }
    // Los despliegues borrados que aún se pueden recuperar cambian de manos con los demás; no se cuentan aparte.
    bd.execute(
        "UPDATE despliegues_borrados SET dueno=? WHERE dueno=?",
        params![h, id],
    )?;
    bd.execute("DELETE FROM practica_valores WHERE persona=?", [id])?;
    for (tabla, campo, ..) in HEREDA {
        bd.execute(
            &format!("UPDATE {tabla} SET {campo}=? WHERE {campo}=?"),
            params![h, id],
        )?;
    }
    for sql in [
        "DELETE FROM recados WHERE persona=?",
        "DELETE FROM despliegue_ocultos WHERE persona=?",
        "DELETE FROM maquinas_turno WHERE persona=?",
        "DELETE FROM examen_extra WHERE persona=?",
        "DELETE FROM examen_videos WHERE persona=?",
        "DELETE FROM examen_marcas WHERE EXISTS(SELECT 1 FROM examen_puestos u WHERE u.examen=examen_marcas.examen AND u.escritorio=examen_marcas.escritorio AND u.persona=?)",
        "UPDATE escritorios SET creador=NULL WHERE creador=?",
    ] {
        bd.execute(sql, [id])?;
    }
    for sql in [
        "DELETE FROM cuotas WHERE ambito='persona' AND clave=?",
        "DELETE FROM compartido WHERE con='persona' AND valor=?",
        "DELETE FROM despliegue_para WHERE con IN('persona','sin') AND valor=?",
    ] {
        bd.execute(sql, [id.to_string()])?;
    }
    let n: i64 = bd.query_row(
        "SELECT COUNT(*) FROM maquinas_entregadas WHERE persona=? AND borrada IS NULL",
        [id],
        |r| r.get(0),
    )?;
    if n > 0 {
        bd.execute(
            "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
            params![
                ahora,
                format!(
                    "Se conservan {n} máquinas entregadas por {nombre} aunque se elimine su cuenta"
                )
            ],
        )?;
    }
    bd.execute("INSERT INTO ajustes(clave,valor) VALUES('ultima_persona',CAST((SELECT MAX(id) FROM personas) AS TEXT)) ON CONFLICT(clave) DO UPDATE SET valor=CAST(MAX(CAST(valor AS INTEGER),CAST(excluded.valor AS INTEGER)) AS TEXT)",[])?;
    bd.execute("DELETE FROM personas WHERE id=?", [id])?;
    Ok(())
}

pub(super) fn sin_escritorios(
    c: &Contexto<'_>,
    id: i64,
    usuario: &str,
    nombre: &str,
) -> Result<Cambio, Error> {
    let activos: Option<bool> = c.bd.query_row(
        "SELECT max(estado NOT IN('papelera','desechando')) FROM escritorios WHERE dueno=?",
        [id],
        |r| r.get(0),
    )?;
    if let Some(activos) = activos {
        return Ok(personas::conflicto(if activos {
            "Tiene escritorios. Elimínalos antes de borrar a la persona."
        } else {
            "Tiene escritorios en la papelera. Bórralos del todo antes de eliminar la cuenta."
        }));
    }
    retirar(c.bd, id, nombre, Some(c.persona.id), c.ahora)?;
    Ok(Cambio::bien(&format!("Elimina la cuenta {usuario}")))
}
