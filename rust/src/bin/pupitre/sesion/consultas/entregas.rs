use super::*;
use std::collections::{BTreeSet, HashSet};

pub(crate) const DIA: f64 = 86400.0;
pub(crate) const DIAS: i64 = 90;
pub(crate) const AVISO: f64 = 7.0 * DIA;
pub(crate) const COLA: f64 = 600.0;
pub(crate) const IDOS: &str = "('papelera','desechando','borrando')";

fn texto<'a>(v: &'a Value, campo: &str) -> Result<&'a str, Error> {
    v[campo]
        .as_str()
        .ok_or_else(|| "Falta un campo de la entrega.".into())
}

pub(crate) fn dias(bd: &Connection) -> Result<i64, Error> {
    Ok(ajuste(bd, "entregas")?["dias"].as_i64().unwrap_or(DIAS))
}

pub(crate) fn publica(q: &Value) -> Value {
    json!({
        "id": q["id"],
        "titulo": q["titulo"],
        "detalle": q["detalle"],
        "tipo": q["tipo"],
        "para": q["para"],
        "creado": q["creado"],
        "limite": q["limite"],
        "tardias": q["tardias"] != 0,
        "repetir": q["repetir"] != 0,
        "recoger": q["recoger"] != 0,
    })
}

pub(crate) fn ve(bd: &Connection, p: &Persona, q: &Value) -> Result<bool, Error> {
    if p.rol == Rol::Admin {
        return Ok(true);
    }
    if !p.al_menos(Rol::Docente) {
        return Ok(false);
    }
    let valor = texto(q, "valor")?;
    if q["tipo"] == "despliegue"
        && let Some(si) = clase::gobierna(bd, p, valor)?
    {
        return Ok(si);
    }
    if q["tipo"] == "grupo" && !valor.is_empty() {
        return Ok(p.lleva_grupo(bd, valor)?);
    }
    Ok(q["autor"] == p.id || p.rol == Rol::Gestor && q["categoria"] == p.categoria)
}

pub(crate) fn gente_lista(bd: &Connection, q: &Value) -> Result<Vec<Value>, Error> {
    let valor = texto(q, "valor")?;
    if q["tipo"] != "grupo" {
        return filas(
            bd,
            &format!(
                "SELECT DISTINCT p.id,p.nombre,p.usuario,p.grupo FROM escritorios e
                JOIN personas p ON p.id=e.dueno
                WHERE e.despliegue=? AND e.estado NOT IN {IDOS} ORDER BY p.grupo,p.nombre"
            ),
            [valor],
        );
    }
    let autor = filas(
        bd,
        "SELECT id,rol,categoria FROM personas WHERE id=?",
        [q["autor"].as_i64()],
    )?
    .pop();
    let (donde, args) = match autor {
        Some(a) => serde_json::from_value::<Persona>(a)?.alcance("p"),
        None => ("0".to_owned(), vec![]),
    };
    let sql = format!(
        "SELECT p.id,p.nombre,p.usuario,p.grupo FROM personas p WHERE p.rol='alumno' AND
        (p.categoria||'/'||p.grupo=? AND p.grupo<>'' OR {} AND {donde}) ORDER BY p.nombre",
        permisos::en_grupo("?", "p")
    );
    let grupo = rusqlite::types::Value::Text(valor.to_owned());
    let valores = [grupo.clone(), grupo].into_iter().chain(args);
    filas(bd, &sql, params_from_iter(valores))
}

pub(crate) fn gente(bd: &Connection, q: &Value) -> Result<BTreeSet<i64>, Error> {
    gente_lista(bd, q)?
        .into_iter()
        .map(|x| x["id"].as_i64().ok_or_else(|| "Falta la persona.".into()))
        .collect()
}

pub(crate) fn posibles(bd: &Connection, q: &Value, persona: i64) -> Result<Vec<Value>, Error> {
    filas(
        bd,
        &format!(
            "SELECT id,nombre,estado,tpm,volumen,disco2,nvram FROM escritorios
            WHERE dueno=? AND entrega='' AND estado<>'creando' AND estado NOT IN {IDOS}
            AND (?<>'despliegue' OR despliegue=?) ORDER BY creado"
        ),
        params![persona, texto(q, "tipo")?, texto(q, "valor")?],
    )
}

fn numero(v: &Value) -> f64 {
    v.as_f64().unwrap_or_default()
}

pub(crate) fn como(x: &Value, q: &Value) -> &'static str {
    let pedida = numero(&x["solicitada"]);
    let limite = numero(&q["limite"]);
    if x["por"] == "limite" {
        if x["viva"] == 0 || numero(&x["congelada"]) - pedida <= COLA {
            "al_acabar"
        } else {
            "tras_plazo"
        }
    } else if x["corregida"] != 0 {
        "reabierta"
    } else if limite != 0.0 && pedida > limite {
        "tarde"
    } else {
        "a_tiempo"
    }
}

pub(crate) fn toca(x: &Value, q: &Value, dias: i64) -> f64 {
    numero(&x["congelada"])
        .max(numero(&q["limite"]))
        .max(numero(&q["conservar"]))
        + dias as f64 * DIA
}

pub(crate) fn fin(x: &Value, q: &Value, dias: i64, ahora: f64) -> Option<f64> {
    if !x["borrada"].is_null() && numero(&x["borrada"]) != 0.0 {
        return None;
    }
    let aviso = x["avisada"].as_f64().filter(|n| *n != 0.0).unwrap_or(ahora);
    Some(toca(x, q, dias).max(aviso + AVISO))
}

pub(crate) fn pega(q: &Value, ya: Option<&Value>, ahora: f64) -> &'static str {
    if ya.is_some_and(|y| y["reabierta"] != 0) {
        return "";
    }
    let vencida = q["limite"].as_f64().is_some_and(|l| l != 0.0 && ahora > l);
    if ya.is_some() && vencida {
        return "El plazo ha terminado y tu entrega ya está guardada.";
    }
    if ya.is_some() && q["repetir"] == 0 {
        return "Ya has entregado, y solo se puede una vez.";
    }
    if vencida && q["tardias"] == 0 {
        "El plazo ha terminado y no se admiten entregas tardías."
    } else {
        ""
    }
}

pub(crate) fn ficha(
    bd: &Connection,
    x: &Value,
    q: &Value,
    dias: i64,
    ahora: f64,
) -> Result<Value, Error> {
    let equipo: Value = serde_json::from_str(texto(x, "equipo")?)?;
    let huellas = filas(
        bd,
        "SELECT CASE key WHEN 'disco' THEN 'disco' WHEN 'disco2' THEN 'segundo disco'
        WHEN 'nvram' THEN 'arranque UEFI' END AS que,value AS huella FROM json_each(?)",
        [texto(x, "huellas")?],
    )?;
    Ok(json!({
        "id": x["id"],
        "pedida": x["pedida"],
        "persona": x["persona"],
        "nombre": x["nombre"],
        "usuario": x["usuario"],
        "grupo": x["grupo"],
        "escritorio": x["escritorio"],
        "escritorio_nombre": x["escritorio_nombre"],
        "por": x["por"],
        "solicitada": x["solicitada"],
        "congelada": x["congelada"],
        "numero": x["numero"],
        "huella": x["huella"],
        "bytes": x["bytes"],
        "comentario": x["comentario"],
        "devuelta": x["devuelta"],
        "borrada": x["borrada"],
        "forzada": x["forzada"] != 0,
        "reabierta": x["reabierta"] != 0,
        "titulo": q["titulo"],
        "limite": q["limite"],
        "como": como(x, q),
        "se_borra": fin(x, q, dias, ahora),
        "huellas": huellas,
        "tpm": equipo["tpm"].as_bool().unwrap_or_else(|| numero(&equipo["tpm"]) != 0.0),
        "plantilla": equipo["plantilla"],
        "ram": equipo["ram"],
        "cpu": equipo["cpu"],
    }))
}

pub(crate) fn resumen(bd: &Connection, p: &Persona, ahora: f64) -> Result<Value, Error> {
    let dias = dias(bd)?;
    let mut res = vec![];
    for q in filas(bd,"SELECT q.*,p.nombre autor_nombre FROM maquinas_pedidas q LEFT JOIN personas p ON p.id=q.autor
        WHERE q.tipo<>'moodle' ORDER BY q.creado DESC LIMIT 200",[])?{
        if !ve(bd,p,&q)?{continue}
        let id=texto(&q,"id")?;
        let mut personas=gente(bd,&q)?;
        let mut tarde=0;
        let mut bytes=0i64;
        let mut fines=vec![];
        let entregadas=filas(bd,"SELECT persona,por,solicitada,congelada,viva,corregida,bytes,borrada,avisada
            FROM maquinas_entregadas WHERE pedida=?",[id])?;
        for x in &entregadas{
            personas.insert(x["persona"].as_i64().ok_or("Falta la persona.")?);
            if matches!(como(x,&q),"tarde"|"tras_plazo"){tarde+=1}
            if let Some(f)=fin(x,&q,dias,ahora){
                fines.push(f);
                bytes=bytes.checked_add(x["bytes"].as_i64().ok_or("Falta el tamaño.")?).ok_or("Tamaño excesivo.")?;
            }
        }
        let curso=bd.query_row("SELECT count(*) FROM maquinas_turno WHERE pedida=? AND aviso=''",[id],|r|r.get::<_,i64>(0))?;
        let mut item = publica(&q);
        let obj = item.as_object_mut().ok_or("Resumen incorrecto.")?;
        obj.insert("autor".into(), q["autor_nombre"].clone());
        obj.insert("personas".into(), json!(personas.len()));
        obj.insert("entregadas".into(), json!(entregadas.len()));
        obj.insert("tarde".into(), json!(tarde));
        obj.insert("vivas".into(), json!(fines.len()));
        obj.insert("bytes".into(), json!(bytes));
        obj.insert("en_curso".into(), json!(curso));
        obj.insert("se_borra".into(), json!(fines.into_iter().reduce(f64::min)));
        res.push(item);
    }
    Ok(Value::Array(res))
}

pub(crate) fn mias(
    bd: &Connection,
    p: &Persona,
    visibles: &HashSet<&str>,
    ahora: f64,
) -> Result<Value, Error> {
    let dias = dias(bd)?;
    let sql = format!(
        "SELECT q.*,d.nombre de FROM maquinas_pedidas q LEFT JOIN personas d ON d.id=q.autor
         WHERE q.tipo='grupo' AND EXISTS(SELECT 1 FROM personas p WHERE p.id=?1 AND {})
            OR q.tipo='despliegue' AND q.valor IN(SELECT despliegue FROM escritorios WHERE dueno=?1)
            OR q.id IN(SELECT pedida FROM maquinas_entregadas WHERE persona=?1)
         ORDER BY q.creado DESC LIMIT 50",
        permisos::en_grupo("q.valor", "p")
    );
    let mut res = Vec::new();
    for q in filas(bd, &sql, [p.id])? {
        let qid = texto(&q, "id")?;
        let x = filas(
            bd,
            "SELECT * FROM maquinas_entregadas WHERE pedida=? AND persona=?",
            params![qid, p.id],
        )?
        .pop();
        let aviso = bd
            .query_row(
                "SELECT aviso FROM maquinas_turno WHERE pedida=? AND persona=?",
                params![qid, p.id],
                |r| r.get::<_, String>(0),
            )
            .optional()?;
        if x.is_none() && q["tipo"] == "grupo" && !gente(bd, &q)?.contains(&p.id) {
            continue;
        }
        let con: Vec<Value> = posibles(bd, &q, p.id)?
            .into_iter()
            .filter(|e| e["id"].as_str().is_some_and(|id| visibles.contains(id)))
            .map(|e| {
                json!({
                    "id": e["id"],
                    "nombre": e["nombre"],
                    "estado": e["estado"],
                    "tpm": e["tpm"] != 0,
                })
            })
            .collect();
        if con.is_empty() && x.is_none() && q["tipo"] == "despliegue" {
            continue;
        }
        let entrega = match &x {
            Some(y) => ficha(bd, y, &q, dias, ahora)?,
            None => Value::Null,
        };
        let en_curso = aviso.as_deref().is_some_and(str::is_empty);
        let pega = pega(&q, x.as_ref(), ahora);
        let mut item = publica(&q);
        let obj = item.as_object_mut().ok_or("Entrega incorrecta.")?;
        obj.insert("de".into(), q["de"].clone());
        obj.insert("entrega".into(), entrega);
        obj.insert("en_curso".into(), json!(en_curso));
        obj.insert("aviso".into(), json!(aviso.as_deref().unwrap_or("")));
        obj.insert("escritorios".into(), Value::Array(con));
        obj.insert("pega".into(), json!(pega));
        res.push(item);
    }
    let clave = |q: &Value| {
        let hecha = !q["entrega"].is_null() || q["pega"].as_str().is_some_and(|s| !s.is_empty());
        let limite = q["limite"].as_f64().filter(|n| *n != 0.0).unwrap_or(9e12);
        (hecha, limite)
    };
    res.sort_by(|a, b| {
        let (ha, la) = clave(a);
        let (hb, lb) = clave(b);
        ha.cmp(&hb).then_with(|| la.total_cmp(&lb))
    });
    Ok(Value::Array(res))
}

pub(super) fn recibo(
    bd: &Connection,
    p: &Persona,
    id: &str,
    ahora: f64,
) -> Result<Respuesta, Error> {
    let Some(x) = filas(bd, "SELECT * FROM maquinas_entregadas WHERE id=?", [id])?.pop() else {
        return Ok(inexistente(
            "Esa entrega no existe. Puede que se haya sustituido por otra más nueva.",
        ));
    };
    let q = filas(
        bd,
        "SELECT * FROM maquinas_pedidas WHERE id=?",
        [texto(&x, "pedida")?],
    )?
    .pop()
    .ok_or("Falta la entrega.")?;
    if x["persona"] != p.id && !ve(bd, p, &q)? {
        return Ok(inexistente("Esa entrega no existe."));
    }
    let dias = dias(bd)?;
    Ok(ok(ficha(bd, &x, &q, dias, ahora)?))
}
