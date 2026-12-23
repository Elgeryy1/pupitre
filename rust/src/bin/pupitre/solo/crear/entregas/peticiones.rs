//! Peticiones dirigidas a un grupo o a un despliegue.
use super::*;

pub(in crate::solo) fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let id = c.camino.get(1);
    let anterior = if let Some(i) = id {
        let Some(q) = peticion(c, i)? else {
            return Ok(oculta());
        };
        q
    } else {
        json!({"repetir":1,"recoger":0,"tardias":0})
    };
    let campo = |k: &str| if d.get(k).is_some() { d } else { &anterior };
    let titulo = match claves::texto(campo("titulo"), "titulo", "el título", 60) {
        Ok(t) => t,
        Err(e) => return Ok(mal(&e)),
    };
    let detalle = match claves::opcional(campo("detalle"), "detalle", "las instrucciones", 500) {
        Ok(t) => t,
        Err(e) => return Ok(mal(&e)),
    };
    let previo = anterior["limite"].as_f64();
    let limite = match &campo("limite")["limite"] {
        Value::Null => None,
        v => match v.as_f64() {
            Some(t) if Some(t) == previo || (c.ahora < t && t < c.ahora + 732. * 86400.) => Some(t),
            _ => return Ok(mal("La fecha límite tiene que ser futura.")),
        },
    };
    let amb = &d["ambito"];
    let tipo = amb["tipo"].as_str().unwrap_or_default();
    let valor = amb["valor"].as_str().unwrap_or_default();
    let (para, categoria) = if id.is_some() {
        (String::new(), String::new())
    } else if tipo == "despliegue" {
        if sesion::consultas::gobierna(c.bd, c.persona, valor)? != Some(true) {
            return Ok(Cambio::fallo(
                StatusCode::NOT_FOUND,
                "Ese despliegue no existe.",
            ));
        }
        let (nombre, categoria, borrando): (String, String, bool) = c.bd.query_row(
            "SELECT nombre,categoria,borrando FROM despliegues WHERE id=?",
            [valor],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )?;
        if borrando {
            return Ok(conflicto("Ese despliegue se está eliminando."));
        }
        (nombre, categoria)
    } else if tipo == "grupo"
        && !valor.ends_with('/')
        && c.persona.lleva_grupo(c.bd, valor)?
        && let Some((categoria, grupo)) = valor.split_once('/')
    {
        (grupo.to_owned(), categoria.to_owned())
    } else {
        return Ok(mal("Elige un grupo o un despliegue."));
    };
    let opcion = |k: &str| d.get(k).map_or(Some(anterior[k] == 1), Value::as_bool);
    let (Some(tardias), Some(repetir), Some(recoger)) =
        (opcion("tardias"), opcion("repetir"), opcion("recoger"))
    else {
        return Ok(mal("Petición no válida."));
    };
    if limite.is_none() && (recoger || tardias) {
        return Ok(mal("Pon una fecha límite o quita lo que depende de ella."));
    }
    if let Some(i) = id {
        let cambia = limite != previo;
        let mas = d["conservar"] == true;
        c.bd.execute("UPDATE maquinas_pedidas SET titulo=?,detalle=?,limite=?,tardias=?,repetir=?,recoger=?,
            cerrada=CASE WHEN ? THEN 0 ELSE cerrada END,conservar=CASE WHEN ? THEN ? ELSE conservar END WHERE id=?",
            params![titulo,detalle,limite,tardias,repetir,recoger,cambia,mas,c.ahora,i])?;
        if cambia {
            c.bd.execute(
                "DELETE FROM maquinas_turno WHERE pedida=? AND aviso<>''",
                [i],
            )?;
        }
        if mas {
            c.bd.execute(
                "UPDATE maquinas_entregadas SET avisada=NULL WHERE pedida=?",
                [i],
            )?;
        }
        return Ok(Cambio::bien(&format!("Cambia la entrega «{titulo}»")));
    }
    let i = clave();
    c.bd.execute("INSERT INTO maquinas_pedidas(id,titulo,detalle,autor,tipo,valor,para,categoria,creado,limite,tardias,repetir,recoger)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",params![i,titulo,detalle,c.persona.id,tipo,valor,para,categoria,c.ahora,limite,tardias,repetir,recoger])?;
    // El motor simulado solo conoce la capacidad virtual. No ocupa espacio físico.
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":i,"bytes":0,"cabe":true}),
        Some(format!("Pide a {para} que entregue su máquina: «{titulo}»")),
    ))
}
