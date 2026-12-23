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

pub(crate) fn puede(bd: &Connection, p: &Persona, x: &Value) -> Result<bool, Error> {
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

/// La clave de registro si se puede usar ahora, con su autor. Deja de valer si quien la hizo ya no podría hacerla.
pub(crate) fn vigente(bd: &Connection, clave: &str, ahora: f64) -> Result<Option<Value>, Error> {
    if clave.chars().count() >= 40 {
        return Ok(None);
    }
    let limpia = clave
        .to_uppercase()
        .chars()
        .filter(char::is_ascii_alphanumeric)
        .collect::<String>();
    let fila = filas(bd,"SELECT p.id,p.rol,p.categoria,p.usuario autor,i.id clave,i.grupo,i.categoria destino,i.rol tipo
        FROM inscripciones i JOIN personas p ON i.autor=p.id WHERE i.clave=? AND i.caduca>? AND i.usos<i.maximo AND p.activa=1",params![limpia,ahora])?.pop();
    let Some(y) = fila else { return Ok(None) };
    let autor = serde_json::from_value(y.clone())?;
    let vale = puede(
        bd,
        &autor,
        &json!({"grupo":y["grupo"],"categoria":y["destino"],"rol":y["tipo"]}),
    )?;
    Ok(vale.then_some(y))
}

pub(crate) fn hay_correo(bd: &Connection) -> Result<bool, Error> {
    let lleno = |v: &Value| v.as_str().is_some_and(|s| !s.is_empty());
    Ok(lleno(&ajuste(bd, "correo")?["servidor"]) && lleno(&ajuste(bd, "direccion")?))
}

pub(super) fn inscripciones(bd: &Connection, p: &Persona, ahora: f64) -> Result<Value, Error> {
    let mut salida = Vec::new();
    for mut x in filas(bd,"SELECT i.id,i.clave,i.categoria,i.grupo,i.rol,i.caduca,i.maximo,i.usos,i.autor,i.creado,p.nombre autor_nombre
        FROM inscripciones i JOIN personas p ON p.id=i.autor ORDER BY i.id DESC LIMIT 500",[])?{
        if !puede(bd,p,&x)?{continue}
        let vale=vigente(bd,x["clave"].as_str().ok_or("Falta la clave.")?,ahora)?.is_some();
        x["vale"]=json!(vale);
        salida.push(x);
    }
    Ok(Value::Array(salida))
}

pub(crate) fn entrada(bd: &Connection, raiz: bool) -> Result<Respuesta, Error> {
    let t = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
    let mut proveedores = filas(
        bd,
        "SELECT id,nombre,tipo FROM proveedores WHERE activo ORDER BY creado,id",
        [],
    )?;
    let local = ajuste(bd, "solo_externos")? != true;
    let formulario = local || proveedores.iter().any(|v| v["tipo"] == "ldap");
    proveedores.retain(|v| v["tipo"] != "ldap");
    let registro: bool = bd.query_row(
        "SELECT EXISTS(SELECT 1 FROM inscripciones WHERE caduca>? AND usos<maximo)",
        [t],
        |r| r.get(0),
    )?;
    let mensajes = filas(
        bd,
        "SELECT id,titulo,texto,tono,enlace FROM avisos WHERE donde='entrada' AND (desde IS NULL OR desde<=?1) AND (hasta IS NULL OR hasta>?1) ORDER BY id DESC LIMIT 50",
        [t],
    )?;
    let m = ajuste(bd, "mantenimiento")?;
    let aviso = (m["global"] == true).then(|| {
        m["texto"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or("Pupitre está en mantenimiento. Ahora solo entra administración.")
    });
    let recuperar = hay_correo(bd)?;
    Ok(ok(
        json!({"local":local,"formulario":formulario,"proveedores":proveedores,"registro":registro,
        "recuperar":recuperar,"mensajes":mensajes,"mantenimiento":aviso,"raiz":raiz}),
    ))
}
