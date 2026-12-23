use super::*;
use sesion::ajuste;

pub(super) fn ruta(metodo: &Method, camino: &[&str]) -> Option<Ruta> {
    if metodo != Method::POST {
        return None;
    }
    Some(match camino {
        ["acceso", "sesion"] => Ruta::nueva(Rol::Alumno, aqui),
        ["acceso", "condiciones"] => Ruta::nueva(Rol::Alumno, aceptar).en_persona(),
        [
            "acceso",
            "ajustes",
            "sesion" | "condiciones" | "mantenimiento" | "local",
        ] => Ruta::nueva(Rol::Admin, guardar).en_persona(),
        _ => return None,
    })
}

pub(super) fn retomar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    let (_, inactiva) = entrada::plazos(bd)?;
    bd.execute("INSERT OR IGNORE INTO plazos(huella,fin) SELECT huella,caduca FROM sesiones WHERE huella NOT IN(SELECT huella FROM suplencias)",[])?;
    bd.execute(
        "UPDATE sesiones SET caduca=MIN(caduca,?) WHERE huella IN(SELECT huella FROM plazos)",
        [ahora + inactiva as f64],
    )?;
    Ok(())
}

/// Las claves de API caducadas se ven un mes más, para saber cuál hay que cambiar. Solo escribe si sobra algo.
pub(super) fn limpiar(bd: &mut Escritor, ahora: f64) -> Result<(), Error> {
    let mes = ahora - 30. * 86400.;
    if !bd
        .0
        .prepare("SELECT 1 FROM fichas WHERE caduca<? UNION ALL SELECT 1 FROM claves_api WHERE caduca<? LIMIT 1")?
        .exists([ahora, mes])?
    {
        return Ok(());
    }
    bd.a_la_vez(|bd| {
        bd.execute("DELETE FROM fichas WHERE caduca<?", [ahora])?;
        bd.execute("DELETE FROM claves_api WHERE caduca<?", [mes])?;
        Ok(())
    })
}

fn aqui(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (_, inactiva) = entrada::plazos(c.bd)?;
    c.bd.execute("UPDATE sesiones SET caduca=MIN(?1,(SELECT fin FROM plazos z WHERE z.huella=sesiones.huella))
        WHERE caduca>?2 AND huella IN(SELECT huella FROM plazos) AND huella IN(?3,(SELECT volver FROM suplencias WHERE huella=?3))",
        params![c.ahora+inactiva as f64,c.ahora,c.huella])?;
    Ok(Cambio {
        respuesta: sesion::consultar(
            c.bd,
            c.huella,
            sesion::consultas::Consulta::Sesion,
            Some(c.fallo_correo),
        )?
        .unwrap_or_else(pendiente),
        registro: None,
    })
}

fn aceptar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let actual = ajuste(c.bd, "condiciones")?;
    let Some(v) = actual["version"]
        .as_i64()
        .filter(|_| actual["activas"] == true && actual["version"] == c.datos["version"])
    else {
        return Ok(Cambio::fallo(
            StatusCode::CONFLICT,
            "Las condiciones han cambiado. Vuelve a leerlas.",
        ));
    };
    c.bd.execute(
        "UPDATE personas SET condiciones=?,condiciones_cuando=? WHERE id=?",
        params![v, c.ahora, c.persona.id],
    )?;
    Ok(Cambio::bien(&format!(
        "Acepta las condiciones de uso (versión {v})"
    )))
}

pub(super) fn parrafos(v: &Value, max: usize, vacio: bool) -> Option<String> {
    use unicode_general_category::{GeneralCategory::*, get_general_category};
    let t = v.as_str().unwrap_or("").trim().replace("\r\n", "\n");
    ((vacio || !t.is_empty())
        && t.chars().count() <= max
        && t.chars().all(|c| {
            c == ' '
                || c == '\n'
                || !matches!(
                    get_general_category(c),
                    Control
                        | Format
                        | PrivateUse
                        | Unassigned
                        | SpaceSeparator
                        | LineSeparator
                        | ParagraphSeparator
                )
        }))
    .then_some(t)
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let mal = |m| Ok(Cambio::fallo(StatusCode::BAD_REQUEST, m));
    let clave = c.camino[2];
    let (nombre, valor, mensaje) = match clave {
        "sesion" => {
            let (Some(h @ 1..=168), Some(m @ (0 | 10..=720))) =
                (d["horas"].as_u64(), d["inactiva"].as_u64())
            else {
                return mal(
                    "Una sesión dura entre 1 y 168 horas, y se cierra tras 10 a 720 minutos sin usarse o nunca.",
                );
            };
            c.bd.execute(
                "UPDATE plazos SET fin=MIN(fin,?)",
                [c.ahora + (h * 3600) as f64],
            )?;
            let tope = if m == 0 {
                1e12
            } else {
                c.ahora + (m * 60) as f64
            };
            c.bd.execute("UPDATE sesiones SET caduca=MIN(?,(SELECT fin FROM plazos z WHERE z.huella=sesiones.huella)) WHERE caduca>? AND huella IN(SELECT huella FROM plazos)",params![tope,c.ahora])?;
            (
                clave,
                json!({"horas":h,"inactiva":m}),
                "cuánto dura una sesión",
            )
        }
        "condiciones" => {
            let activas = d["activas"] == true;
            let Some(texto) = parrafos(&d["texto"], 20000, !activas) else {
                return mal("Revisa las condiciones: entre 1 y 20000 caracteres.");
            };
            let antes = ajuste(c.bd, clave)?;
            let n = antes["version"].as_i64().unwrap_or(0);
            let otra =
                texto != antes["texto"].as_str().unwrap_or("") && (d["repetir"] != false || n == 0);
            (
                clave,
                json!({"activas":activas,"texto":texto,"version":n+i64::from(otra)}),
                "las condiciones de uso",
            )
        }
        "mantenimiento" => {
            let mut cats = std::collections::BTreeSet::new();
            if let Some(v) = d.get("categorias") {
                let Some(l) = v.as_array() else {
                    return mal("Revisa las categorías.");
                };
                for x in l {
                    let Some(cat) = x.as_str() else {
                        return mal("Revisa las categorías.");
                    };
                    if cats.insert(cat)
                        && !c.bd.query_row(
                            "SELECT EXISTS(SELECT 1 FROM categorias WHERE id=?)",
                            [cat],
                            |r| r.get::<_, bool>(0),
                        )?
                    {
                        return mal("Revisa las categorías.");
                    }
                }
            }
            let Some(texto) = parrafos(&d["texto"], 300, true) else {
                return mal("Revisa el mensaje: entre 1 y 300 caracteres.");
            };
            (
                clave,
                json!({"global":d["global"]==true,"texto":texto,"categorias":cats}),
                "el modo mantenimiento",
            )
        }
        "local" => {
            let externa = d["activo"] == false;
            if externa {
                if !c.bd.query_row(
                    "SELECT EXISTS(SELECT 1 FROM proveedores WHERE activo)",
                    [],
                    |r| r.get::<_, bool>(0),
                )? {
                    return Ok(Cambio::fallo(
                        StatusCode::CONFLICT,
                        "Antes activa otra forma de entrar.",
                    ));
                }
                if !c.bd.query_row("SELECT EXISTS(SELECT 1 FROM personas WHERE rol='admin' AND activa=1 AND clave<>'externa$$')",[],|r|r.get::<_,bool>(0))? {
                    return Ok(Cambio::fallo(StatusCode::CONFLICT,"Hace falta una cuenta de administración con contraseña propia para no quedaros fuera si falla el proveedor."))
                }
            }
            (
                "solo_externos",
                json!(externa),
                "la entrada con contraseña del portal",
            )
        }
        _ => return Err("Ajuste desconocido.".into()),
    };
    c.bd.execute("INSERT INTO ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",params![nombre,valor.to_string()])?;
    Ok(Cambio::bien(&format!("Cambia {mensaje}")))
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn limpia_lo_caducado_y_no_escribe_si_no_sobra_nada() -> Result<(), Error> {
        let tmp = tempfile::tempdir()?;
        let ruta = tmp.path().join("p.db");
        let otra = Connection::open(&ruta)?;
        otra.execute_batch("PRAGMA journal_mode=WAL; CREATE TABLE fichas(huella TEXT,caduca REAL NOT NULL); CREATE TABLE claves_api(huella TEXT,caduca REAL NOT NULL);")?;
        otra.pragma_update(None, "user_version", sesion::ESQUEMA)?;
        let mut bd = Escritor(Connection::open(&ruta)?);
        bd.0.busy_timeout(std::time::Duration::ZERO)?;
        let (dia, ahora) = (86400., 100. * 86400.);
        let quedan = || -> Result<Vec<String>, Error> {
            Ok(otra
                .prepare("SELECT huella FROM fichas UNION ALL SELECT huella FROM claves_api")?
                .query_map([], |r| r.get(0))?
                .collect::<rusqlite::Result<_>>()?)
        };
        for (tabla, huella, caduca) in [
            ("fichas", "f-vale", ahora + 1.),
            ("fichas", "f-justa", ahora),
            ("claves_api", "c-vale", ahora + dia),
            ("claves_api", "c-reciente", ahora - 29. * dia),
            ("claves_api", "c-justa", ahora - 30. * dia),
        ] {
            otra.execute(
                &format!("INSERT INTO {tabla} VALUES(?,?)"),
                params![huella, caduca],
            )?;
        }
        let todas = quedan()?;
        // Con la base tomada por otro, cualquier intento de escribir fallaría.
        otra.execute_batch("BEGIN IMMEDIATE")?;
        limpiar(&mut bd, ahora)?;
        assert!(limpiar(&mut bd, ahora + 0.5).is_err());
        otra.execute_batch("COMMIT")?;
        assert_eq!(quedan()?, todas);
        for (tabla, caduca) in [("fichas", ahora - 1.), ("claves_api", ahora - 31. * dia)] {
            otra.execute(&format!("INSERT INTO {tabla} VALUES('vieja',?)"), [caduca])?;
            limpiar(&mut bd, ahora)?;
            assert_eq!(quedan()?, todas, "{tabla}");
        }
        Ok(())
    }
}
