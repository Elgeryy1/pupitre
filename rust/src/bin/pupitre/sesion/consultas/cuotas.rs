use super::*;

const CAMPOS: [&str; 11] = [
    "escritorios",
    "marcha",
    "cpu",
    "ram",
    "plantillas",
    "medios",
    "despliegues",
    "disco",
    "temporales",
    "en_despliegue",
    "gente_despliegue",
];

pub(crate) fn leer(bd: &Connection, ambito: &str, clave: &str) -> Result<Value, Error> {
    let s: Option<String> = bd
        .query_row(
            "SELECT datos FROM cuotas WHERE ambito=? AND clave=?",
            [ambito, clave],
            |f| f.get(0),
        )
        .optional()?;
    Ok(match s {
        Some(s) => serde_json::from_str(&s)?,
        None if ambito == "rol" && clave == "alumno" => {
            json!({"escritorios":3,"marcha":2,"cpu":4,"ram":8192,"plantillas":0,"medios":0,"despliegues":0,"disco":200})
        }
        None => json!({}),
    })
}

// Por cada campo se conserva también de dónde vino el valor. Un máximo
// explícitamente nulo quita el límite aunque la categoría tuviera uno.
fn heredar(bd: &Connection, cadena: &[(&str, &str)]) -> Result<Value, Error> {
    let mut res = json!({});
    for k in CAMPOS {
        res[k] = json!([null, ""]);
    }
    for &(ambito, clave) in cadena {
        let datos = leer(bd, ambito, clave)?;
        for (k, v) in datos.as_object().ok_or("Cuota no válida.")? {
            res[k] = json!([v, ambito]);
        }
    }
    Ok(res)
}

fn heredada(bd: &Connection, persona: &Persona, grupo: &str) -> Result<Value, Error> {
    let nombre = format!("{}/{grupo}", persona.categoria);
    let mut cadena = vec![
        ("rol", persona.rol.nombre()),
        ("categoria", persona.categoria.as_str()),
    ];
    if !grupo.is_empty() {
        cadena.push(("grupo", &nombre));
    }
    heredar(bd, &cadena)
}

pub(crate) fn uso(
    bd: &Connection,
    persona: Option<i64>,
    categoria: &str,
    grupo: Option<&str>,
    aparte: bool,
) -> Result<Value, Error> {
    let filtro = "((?1 IS NOT NULL AND p.id=?1) OR (?1 IS NULL AND p.categoria=?2 AND (?3 IS NULL OR p.grupo=?3)))";
    let args = params![persona, categoria, grupo];
    let mut v = filas(
        bd,
        &format!(
            "SELECT COALESCE(SUM(propio AND (NOT ?4 OR NOT temporal)),0) escritorios,
        COALESCE(SUM(propio AND temporal),0) temporales,COALESCE(SUM(vivo),0) marcha,
        COALESCE(SUM(vivo*cpu),0) cpu,COALESCE(SUM(vivo*{coste}),0) ram,
        COALESCE(SUM(propio*(MAX(disco,disco_gb)+disco2_gb)),0) disco
        FROM (SELECT e.*, (?1 IS NULL OR e.creador IS e.dueno) propio,
        e.estado IN ('arrancando','listo','apagando','guardando','suspendiendo') AND e.id<>'' vivo
        FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {filtro})",
            coste = crate::solo::minimas::COSTE
        ),
        params![persona, categoria, grupo, aparte],
    )?
    .pop()
    .ok_or("Falta el uso.")?;
    // La memoria guardada de lo suspendido también es disco suyo. La tabla solo la tiene el portal autónomo.
    if bd
        .prepare("SELECT 1 FROM sqlite_master WHERE name='suspendidos'")?
        .exists([])?
    {
        let bytes: i64 = bd.query_row(
            &format!("SELECT coalesce(sum(s.bytes),0) FROM suspendidos s JOIN escritorios e ON e.id=s.escritorio JOIN personas p ON p.id=e.dueno WHERE {filtro}"),
            args,
            |f| f.get(0),
        )?;
        let gb = (bytes + (1 << 30) - 1) >> 30;
        v["disco"] = json!(v["disco"].as_i64().unwrap_or(0) + gb);
    }
    for tabla in ["plantillas", "medios", "despliegues"] {
        v[tabla] = json!(bd.query_row(
            &format!(
                "SELECT COUNT(*) FROM {tabla} t JOIN personas p ON p.id=t.dueno WHERE {filtro}"
            ),
            args,
            |f| f.get::<_, i64>(0)
        )?);
    }
    if persona.is_none() {
        v["personas"] = json!(bd.query_row(
            &format!("SELECT COUNT(*) FROM personas p WHERE {filtro}"),
            args,
            |f| f.get::<_, i64>(0)
        )?);
    }
    Ok(v)
}

pub(crate) fn mia(bd: &Connection, p: &Persona) -> Result<Value, Error> {
    let mut cuota = json!({});
    let aparte = if p.rol == Rol::Admin {
        for k in CAMPOS {
            cuota[k] = Value::Null;
        }
        true
    } else {
        let grupo: String = bd.query_row("SELECT grupo FROM personas WHERE id=?", [p.id], |f| {
            f.get(0)
        })?;
        let valores = heredada(bd, p, &grupo)?;
        for k in CAMPOS {
            cuota[k] = valores[k][0].clone();
        }
        cuota = mezclar(cuota, leer(bd, "persona", &p.id.to_string())?)?;
        valores["temporales"][1] != ""
            || leer(bd, "persona", &p.id.to_string())?
                .get("temporales")
                .is_some()
    };
    let secundarios = lista(
        bd,
        "SELECT grupo FROM secundarios WHERE persona=? ORDER BY grupo",
        [p.id],
    )?;
    Ok(
        json!({"cuota":cuota,"aparte":aparte,"uso":uso(bd,Some(p.id),&p.categoria,None,aparte)?,
        "conservar":historial::conservar(bd)?,"secundarios":secundarios}),
    )
}

pub(super) fn ver(bd: &Connection, p: &Persona, q: &Parametros) -> Result<Respuesta, Error> {
    let ambito = q.get("ambito").map(String::as_str).unwrap_or_default();
    let clave = q.get("clave").map(String::as_str).unwrap_or_default();
    if ambito == "persona" {
        let id = if clave.len() < 13 && clave.bytes().all(|n| n.is_ascii_digit()) {
            clave.parse().unwrap_or(0)
        } else {
            0i64
        };
        let Some(x) = filas(
            bd,
            "SELECT id,rol,categoria,grupo FROM personas WHERE id=?",
            [id],
        )?
        .pop() else {
            return Ok(inexistente("Esa cuenta no existe."));
        };
        let persona: Persona = serde_json::from_value(x.clone())?;
        if !p.manda_sobre(bd, &persona)? {
            return Ok(inexistente("Esa cuenta no existe."));
        }
        if persona.rol == Rol::Admin {
            return Ok(error(
                StatusCode::CONFLICT,
                "Las cuentas de administración no tienen cuota.",
            ));
        }
        let anterior = heredada(bd, &persona, x["grupo"].as_str().ok_or("Falta el grupo.")?)?;
        let cuota = leer(bd, ambito, &id.to_string())?;
        let aparte = anterior["temporales"][1] != "" || cuota.get("temporales").is_some();
        return Ok(ok(
            json!({"cuota":cuota,"heredada":anterior,"uso":uso(bd,Some(id),&persona.categoria,None,aparte)?}),
        ));
    }
    if ambito != "grupo" && p.rol != Rol::Admin {
        return Ok(error(StatusCode::FORBIDDEN, "No tienes permiso."));
    }
    if ambito == "rol" && matches!(clave, "alumno" | "docente" | "gestor") {
        return Ok(ok(
            json!({"cuota":leer(bd,ambito,clave)?,"heredada":heredar(bd,&[])?}),
        ));
    }
    let (categoria, grupo) = match ambito {
        "categoria" => (clave, None),
        "grupo" => {
            let (c, g) = clave.split_once('/').unwrap_or((clave, ""));
            (
                if c.is_empty() {
                    p.categoria.as_str()
                } else {
                    c
                },
                Some(g),
            )
        }
        _ => return Ok(error(StatusCode::BAD_REQUEST, "Revisa la cuota.")),
    };
    if (p.rol != Rol::Admin && p.categoria != categoria)
        || !bd
            .prepare("SELECT 1 FROM categorias WHERE id=?")?
            .exists([categoria])?
    {
        return Ok(inexistente("Esa categoría no existe."));
    }
    if bd
        .prepare("SELECT 1 FROM bajas WHERE tipo='categoria' AND clave=?")?
        .exists([categoria])?
    {
        return Ok(error(
            StatusCode::CONFLICT,
            "Esa categoría se está eliminando.",
        ));
    }
    let anterior = if let Some(g) = grupo {
        if !personas::nombres(bd, categoria)?.iter().any(|v| v == g) {
            return Ok(inexistente("Ese grupo no existe."));
        }
        heredar(bd, &[("categoria", categoria)])?
    } else {
        heredar(bd, &[])?
    };
    let limite = leer(bd, &format!("limite-{ambito}"), clave)?;
    let apartar = leer(
        bd,
        &format!("limite-{ambito}"),
        &grupo.map_or_else(|| categoria.to_string(), |g| format!("{categoria}/{g}")),
    )?
    .get("temporales")
    .is_some();
    Ok(ok(
        json!({"cuota":leer(bd,ambito,clave)?,"heredada":anterior,"limite":limite,"uso":uso(bd,None,categoria,grupo,apartar)?}),
    ))
}
