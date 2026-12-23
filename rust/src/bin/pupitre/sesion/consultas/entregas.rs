use super::*;
use std::collections::BTreeSet;

fn texto<'a>(v: &'a Value, campo: &str) -> Result<&'a str, Error> {
    v[campo]
        .as_str()
        .ok_or_else(|| "Falta un campo de la entrega.".into())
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

pub(crate) fn gente(bd: &Connection, q: &Value) -> Result<BTreeSet<i64>, Error> {
    let valor = texto(q, "valor")?;
    if q["tipo"] != "grupo" {
        return Ok(bd
            .prepare(
                "SELECT p.id FROM escritorios e JOIN personas p ON p.id=e.dueno
            WHERE e.despliegue=? AND e.estado NOT IN ('papelera','desechando','borrando')",
            )?
            .query_map([valor], |r| r.get(0))?
            .collect::<rusqlite::Result<_>>()?);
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
        "SELECT p.id FROM personas p WHERE p.rol='alumno' AND
        (p.categoria||'/'||p.grupo=? AND p.grupo<>'' OR {} AND {donde})",
        permisos::en_grupo("?", "p")
    );
    let grupo = rusqlite::types::Value::Text(valor.to_owned());
    let valores = [grupo.clone(), grupo].into_iter().chain(args);
    Ok(bd
        .prepare(&sql)?
        .query_map(params_from_iter(valores), |r| r.get(0))?
        .collect::<rusqlite::Result<_>>()?)
}

fn numero(v: &Value) -> f64 {
    v.as_f64().unwrap_or_default()
}
fn como(x: &Value, q: &Value) -> &'static str {
    let pedida = numero(&x["solicitada"]);
    let limite = numero(&q["limite"]);
    if x["por"] == "limite" {
        if x["viva"] == 0 || numero(&x["congelada"]) - pedida <= 600.0 {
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

pub(crate) fn fin(x: &Value, q: &Value, dias: f64, ahora: f64) -> Option<f64> {
    if numero(&x["borrada"]) != 0.0 {
        return None;
    }
    let inicio = numero(&x["congelada"])
        .max(numero(&q["limite"]))
        .max(numero(&q["conservar"]));
    let aviso = x["avisada"].as_f64().filter(|n| *n != 0.0).unwrap_or(ahora);
    Some((inicio + dias * 86400.0).max(aviso + 7.0 * 86400.0))
}

pub(super) fn resumen(bd: &Connection, p: &Persona, ahora: f64) -> Result<Value, Error> {
    let dias = ajuste(bd, "entregas")?["dias"].as_f64().unwrap_or(90.0);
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
        res.push(json!({"id":id,"titulo":q["titulo"],"detalle":q["detalle"],"tipo":q["tipo"],"para":q["para"],
            "creado":q["creado"],"limite":q["limite"],"tardias":q["tardias"]!=0,"repetir":q["repetir"]!=0,
            "recoger":q["recoger"]!=0,"autor":q["autor_nombre"],"personas":personas.len(),"entregadas":entregadas.len(),
            "tarde":tarde,"vivas":fines.len(),"bytes":bytes,"en_curso":curso,"se_borra":fines.into_iter().reduce(f64::min)}));
    }
    Ok(Value::Array(res))
}

pub(super) fn recibo(
    bd: &Connection,
    p: &Persona,
    id: &str,
    ahora: f64,
) -> Result<Respuesta, Error> {
    let Some(mut x)=filas(bd,"SELECT id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,por,solicitada,
        congelada,numero,huella,bytes,comentario,devuelta,borrada,forzada,reabierta,viva,corregida,avisada,equipo,huellas
        FROM maquinas_entregadas WHERE id=?",[id])?.pop() else{
        return Ok(inexistente("Esa entrega no existe. Puede que se haya sustituido por otra más nueva."))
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
    let equipo: Value = serde_json::from_str(texto(&x, "equipo")?)?;
    let huellas = filas(
        bd,
        "SELECT CASE key WHEN 'disco' THEN 'disco' WHEN 'disco2' THEN 'segundo disco'
        WHEN 'nvram' THEN 'arranque UEFI' END AS que,value AS huella FROM json_each(?)",
        [texto(&x, "huellas")?],
    )?;
    let dias = ajuste(bd, "entregas")?["dias"].as_f64().unwrap_or(90.0);
    x["se_borra"] = json!(fin(&x, &q, dias, ahora));
    x["como"] = json!(como(&x, &q));
    let datos = x.as_object_mut().ok_or("Recibo incorrecto.")?;
    for k in ["viva", "corregida", "avisada", "equipo"] {
        datos.remove(k);
    }
    x["huellas"] = Value::Array(huellas);
    for k in ["forzada", "reabierta"] {
        x[k] = json!(x[k] != 0);
    }
    for k in ["titulo", "limite"] {
        x[k] = q[k].clone();
    }
    for k in ["plantilla", "ram", "cpu"] {
        x[k] = equipo[k].clone();
    }
    x["tpm"] = json!(
        equipo["tpm"]
            .as_bool()
            .unwrap_or_else(|| numero(&equipo["tpm"]) != 0.0)
    );
    Ok(ok(x))
}
