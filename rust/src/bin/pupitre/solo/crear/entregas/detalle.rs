//! Detalle de una petición de entrega y lista de su clase.
use super::*;
use sesion::consultas::entregas::{IDOS, dias, ficha, gente_lista, publica};
use std::collections::{HashMap, HashSet};

pub(in crate::solo) fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let Some(q) = peticion(c, id)? else {
        return Ok(oculta());
    };
    let bd = c.bd;
    let dias = dias(bd)?;
    let hay = filas(
        bd,
        "SELECT * FROM maquinas_entregadas WHERE pedida=? ORDER BY grupo,nombre",
        [id],
    )?;
    let mut por_persona = HashMap::with_capacity(hay.len());
    for (idx, x) in hay.iter().enumerate() {
        if let Some(pid) = x["persona"].as_i64() {
            por_persona.insert(pid, idx);
        }
    }
    let turnos: HashMap<i64, String> = bd
        .prepare("SELECT persona,aviso FROM maquinas_turno WHERE pedida=?")?
        .query_map([id], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<_>>()?;
    let mut copias = HashMap::new();
    for e in filas(
        bd,
        &format!(
            "SELECT entrega,id,estado,aviso,red FROM escritorios
             WHERE entrega<>'' AND dueno=? AND estado NOT IN {IDOS}"
        ),
        [c.persona.id],
    )? {
        if let Some(en) = e["entrega"].as_str() {
            copias.insert(
                en.to_owned(),
                json!({
                    "id": e["id"],
                    "estado": e["estado"],
                    "aviso": e["aviso"],
                    "red": e["red"],
                }),
            );
        }
    }
    let mut gente = gente_lista(bd, &q)?;
    let ahora_ids: HashSet<i64> = gente.iter().filter_map(|x| x["id"].as_i64()).collect();
    for x in &hay {
        let pid = x["persona"].as_i64().ok_or("Falta la persona.")?;
        if !ahora_ids.contains(&pid) {
            gente.push(json!({
                "id": pid,
                "nombre": x["nombre"],
                "usuario": x["usuario"],
                "grupo": x["grupo"],
            }));
        }
    }
    let mut filas_res = Vec::with_capacity(gente.len());
    for x in &gente {
        let pid = x["id"].as_i64().ok_or("Falta la persona.")?;
        let t = turnos.get(&pid);
        let entrega = if let Some(&idx) = por_persona.get(&pid) {
            let y = &hay[idx];
            let mut f = ficha(bd, y, &q, dias, c.ahora)?;
            let oc: i64 = DISCOS
                .iter()
                .map(|k| ocupado(c.motor, y[*k].as_str().unwrap_or("")))
                .sum();
            let copia = y["id"]
                .as_str()
                .and_then(|eid| copias.get(eid))
                .cloned()
                .unwrap_or(Value::Null);
            let obj = f.as_object_mut().ok_or("Ficha incorrecta.")?;
            obj.insert("ocupado".into(), json!(oc));
            obj.insert("copia".into(), copia);
            f
        } else {
            Value::Null
        };
        filas_res.push(json!({
            "persona": pid,
            "nombre": x["nombre"],
            "usuario": x["usuario"],
            "grupo": x["grupo"],
            "sigue": ahora_ids.contains(&pid),
            "entrega": entrega,
            "en_curso": t.is_some_and(String::is_empty),
            "aviso": t.map_or("", String::as_str),
        }));
    }
    let mut res = publica(&q);
    let obj = res.as_object_mut().ok_or("Detalle incorrecto.")?;
    obj.insert("personas".into(), Value::Array(filas_res));
    obj.insert("dias".into(), json!(dias));
    Ok(Cambio::json(StatusCode::OK, res, None))
}
