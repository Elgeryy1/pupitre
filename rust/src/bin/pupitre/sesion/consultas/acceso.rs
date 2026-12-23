use super::*;

pub(super) fn avisos(bd: &Connection, p: &Persona) -> Result<Value, Error> {
    let mut salida = Vec::new();
    for mut x in filas(
        bd,
        "SELECT a.id,a.donde,a.titulo,a.texto,a.tono,a.enlace,a.desde,a.hasta,a.autor,a.creado,p.nombre autor_nombre FROM avisos a LEFT JOIN personas p ON p.id=a.autor ORDER BY a.id DESC LIMIT 300",
        [],
    )? {
        if p.rol != Rol::Admin {
            let Some(autor) = x["autor"].as_i64() else {
                continue;
            };
            if x["donde"] != "portal"
                || (autor != p.id && !(p.rol == Rol::Gestor && p.alcanza(bd, autor)?))
            {
                continue;
            }
        }
        x["destinos"] = json!(permisos::compartido_con(bd, "aviso", &x["id"].to_string())?);
        salida.push(x);
    }
    Ok(Value::Array(salida))
}

fn puede(bd: &Connection, p: &Persona, x: &Value) -> Result<bool, Error> {
    let rol: Rol = serde_json::from_value(x["rol"].clone())?;
    if p.rol == Rol::Admin {
        return Ok(true);
    }
    if x["categoria"] != p.categoria || p.rol <= rol {
        return Ok(false);
    }
    Ok(p.rol == Rol::Gestor
        || p.rol == Rol::Docente
            && bd
                .prepare("SELECT 1 FROM docencia WHERE persona=? AND grupo=?")?
                .exists(params![p.id, x["grupo"].as_str().ok_or("Falta el grupo.")?])?)
}

pub(super) fn inscripciones(bd: &Connection, p: &Persona, ahora: f64) -> Result<Value, Error> {
    let mut salida = Vec::new();
    for mut x in filas(bd,"SELECT i.id,i.clave,i.categoria,i.grupo,i.rol,i.caduca,i.maximo,i.usos,i.autor,i.creado,p.nombre autor_nombre
        FROM inscripciones i JOIN personas p ON p.id=i.autor ORDER BY i.id DESC LIMIT 500",[])?{
        if !puede(bd,p,&x)?{continue}
        let clave=x["clave"].as_str().ok_or("Falta la clave.")?;
        let limpia=if clave.chars().count()<40{clave.to_uppercase().chars().filter(|v|v.is_ascii_alphanumeric()).collect::<String>()}else{String::new()};
        let mut filas=filas(bd,"SELECT p.id,p.rol,p.categoria,i.grupo,i.categoria destino,i.rol tipo
            FROM inscripciones i JOIN personas p ON i.autor=p.id WHERE i.clave=? AND i.caduca>? AND i.usos<i.maximo AND p.activa=1",params![limpia,ahora])?;
        let vale=if let Some(y)=filas.pop(){
            let autor=serde_json::from_value(y.clone())?;
            puede(bd,&autor,&json!({"grupo":y["grupo"],"categoria":y["destino"],"rol":y["tipo"]}))?
        }else{false};
        x["vale"]=json!(vale);
        salida.push(x);
    }
    Ok(Value::Array(salida))
}
