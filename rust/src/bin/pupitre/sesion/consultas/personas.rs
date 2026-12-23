use super::*;
use pupitre::csvs::llano;
use std::collections::BTreeMap;

const ROLES: [&str; 4] = ["alumno", "docente", "gestor", "admin"];

pub(crate) fn cuentas(bd: &Connection, p: &Persona) -> Result<Value, Error> {
    let (donde, args) = p.alcance("p");
    let mut personas=filas(bd,&format!("SELECT p.id,p.usuario,p.nombre,p.grupo,p.rol,p.cambiar,p.categoria,p.activa,p.creado,p.motivo_clave,
        (SELECT COUNT(*) FROM escritorios WHERE dueno=p.id AND estado NOT IN('papelera','desechando')) escritorios,
        (SELECT COUNT(*) FROM escritorios WHERE dueno=p.id AND estado IN('papelera','desechando')) papelera,
        (SELECT COUNT(*) FROM sesiones WHERE persona=p.id AND caduca>unixepoch()) sesiones,
        (SELECT MAX(desde) FROM accesos WHERE persona=p.id AND suplente IS NULL) entrada,
        b.clave IS NOT NULL baja,COALESCE(b.aviso,'') baja_aviso
        FROM personas p LEFT JOIN bajas b ON b.tipo='persona' AND b.clave=CAST(p.id AS TEXT)
        WHERE {donde} ORDER BY p.categoria,p.grupo,p.nombre"),params_from_iter(args))?;
    for tabla in ["secundarios", "docencia"] {
        let mut grupos = BTreeMap::<i64, Vec<String>>::new();
        let mut s = bd.prepare(&format!("SELECT persona,grupo FROM {tabla} ORDER BY grupo"))?;
        let mut filas = s.query([])?;
        while let Some(r) = filas.next()? {
            grupos.entry(r.get(0)?).or_default().push(r.get(1)?);
        }
        for x in &mut personas {
            let id = x["id"].as_i64().ok_or("Falta la persona.")?;
            x[tabla] = json!(grupos.remove(&id).unwrap_or_default());
        }
    }
    for x in &mut personas {
        // La consulta ya ha aplicado alcance a cada fila.
        let rol: Rol = serde_json::from_value(x["rol"].clone())?;
        x["mando"] = json!(x["id"] != p.id && (p.rol == Rol::Admin || p.rol > rol));
    }
    Ok(Value::Array(personas))
}

pub(super) fn otra(
    bd: &Connection,
    p: &Persona,
    id: i64,
    borrar: bool,
) -> Result<Respuesta, Error> {
    if p.id == id {
        return Ok(error(
            StatusCode::CONFLICT,
            "No puedes hacer esto con tu propia cuenta.",
        ));
    }
    let mut datos = filas(
        bd,
        "SELECT id,rol,categoria,correo,clave<>'externa$$' con_clave FROM personas WHERE id=?",
        [id],
    )?;
    let Some(x) = datos.pop() else {
        return Ok(inexistente("Esa cuenta no existe."));
    };
    if !p.manda_sobre(bd, &serde_json::from_value(x.clone())?)? {
        return Ok(inexistente("Esa cuenta no existe."));
    }
    if !borrar {
        let proveedores = filas(
            bd,
            "SELECT id,nombre,tipo FROM proveedores ORDER BY creado,id",
            [],
        )?;
        let vinculadas = filas(
            bd,
            "SELECT i.proveedor,v.nombre,i.externo,i.cuando,i.visto FROM identidades i JOIN proveedores v ON v.id=i.proveedor WHERE i.persona=? ORDER BY v.nombre",
            [id],
        )?;
        return Ok(ok(
            json!({"correo":x["correo"],"con_clave":x["con_clave"]==1,"proveedores":proveedores,"vinculadas":vinculadas}),
        ));
    }
    let (n,t):(i64,i64)=bd.query_row("SELECT COUNT(*),COALESCE(SUM(estado IN('papelera','desechando')),0) FROM escritorios WHERE dueno=?",[id],|r|Ok((r.get(0)?,r.get(1)?)))?;
    let mut pasan = json!({});
    for (tabla, filtro) in [
        ("plantillas", ""),
        ("despliegues", " AND borrando=0"),
        ("medios", ""),
        ("redes", " AND clase='grupo'"),
    ] {
        pasan[tabla] = json!(lista(
            bd,
            &format!(
                "SELECT nombre FROM {tabla} WHERE dueno=?{filtro} ORDER BY nombre COLLATE NOCASE"
            ),
            [id]
        )?);
    }
    pasan["prácticas"] = json!(lista(
        bd,
        "SELECT titulo FROM practicas WHERE autor=? ORDER BY titulo COLLATE NOCASE",
        [id]
    )?);
    Ok(ok(json!({"escritorios":n-t,"papelera":t,"pasan":pasan})))
}

pub(crate) fn nombres(bd: &Connection, c: &str) -> Result<Vec<String>, Error> {
    Ok(lista(bd,"SELECT nombre FROM grupos WHERE categoria=?1 UNION SELECT grupo FROM personas WHERE categoria=?1 AND grupo<>''
        UNION SELECT grupo FROM docencia WHERE persona IN (SELECT id FROM personas WHERE categoria=?1)
        UNION SELECT grupo FROM secundarios WHERE persona IN (SELECT id FROM personas WHERE categoria=?1) ORDER BY 1",[c])?)
}

pub(super) fn grupos(bd: &Connection, p: &Persona) -> Result<Value, Error> {
    let mut salida = Vec::new();
    for x in filas(
        bd,
        "SELECT id,nombre FROM categorias WHERE ? OR id=? ORDER BY nombre",
        params![p.rol == Rol::Admin, p.categoria],
    )? {
        let c = x["id"].as_str().ok_or("Falta la categoría.")?;
        let todos = nombres(bd, c)?;
        let mut repetidos = BTreeMap::<String, Vec<&String>>::new();
        for g in &todos {
            repetidos.entry(llano(g)).or_default().push(g);
        }
        let mut docentes = BTreeMap::<String, Vec<Value>>::new();
        for mut d in filas(
            bd,
            "SELECT d.grupo,p.id,p.nombre FROM docencia d JOIN personas p ON p.id=d.persona WHERE p.categoria=? AND p.rol='docente' ORDER BY p.nombre",
            [c],
        )? {
            let grupo = d["grupo"].as_str().ok_or("Falta el grupo.")?.to_owned();
            d.as_object_mut()
                .ok_or("Falta el docente.")?
                .remove("grupo");
            docentes.entry(grupo).or_default().push(d);
        }
        let mut cuentas = BTreeMap::new();
        for y in filas(bd,"SELECT p.grupo,SUM(p.rol='alumno') alumnado,COUNT(*) personas,
                SUM((SELECT COUNT(*) FROM escritorios WHERE dueno=p.id AND estado NOT IN('papelera','desechando'))) escritorios FROM personas p WHERE p.categoria=? GROUP BY 1",[c])?{
            cuentas.insert(y["grupo"].as_str().ok_or("Falta el grupo.")?.to_owned(),y);
        }
        let mut sec=bd.prepare("SELECT grupo,COUNT(*) FROM secundarios WHERE persona IN(SELECT id FROM personas WHERE categoria=?) GROUP BY 1")?;
        let sec = sec
            .query_map([c], |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?)))?
            .collect::<rusqlite::Result<BTreeMap<_, _>>>()?;
        for g in &todos {
            let detalle: String = bd
                .query_row(
                    "SELECT detalle FROM grupos WHERE categoria=? AND nombre=?",
                    [c, g],
                    |r| r.get(0),
                )
                .optional()?
                .unwrap_or_default();
            let repetido: Vec<_> = repetidos
                .get(&llano(g))
                .into_iter()
                .flatten()
                .copied()
                .filter(|o| *o != g)
                .collect();
            let mut ficha = json!({"categoria":c,"categoria_nombre":x["nombre"],"nombre":g,"detalle":detalle,"docentes":docentes.remove(g).unwrap_or_default(),
                "secundarios":sec.get(g).copied().unwrap_or_default(),"repetido":repetido});
            for k in ["alumnado", "personas", "escritorios"] {
                ficha[k] = cuentas.get(g).map(|v| v[k].clone()).unwrap_or(json!(0));
            }
            salida.push(ficha);
        }
    }
    Ok(Value::Array(salida))
}

fn propia(x: &Value) -> bool {
    x.as_object().is_some_and(|o| !o.is_empty())
}

pub(crate) fn politica(bd: &Connection, c: &str, rol: Option<&str>) -> Result<Value, Error> {
    let mut x = json!({"largo":10,"minuscula":0,"mayuscula":0,"numero":0,"simbolo":0,"sin_usuario":true,"dias":0,"ultimas":0});
    let mut ajustes = ajuste(bd, &format!("politica:{c}"))?;
    if let Some(rol) = rol {
        let dato = ajuste(bd, &format!("politica:{c}:{rol}"))?;
        x["propia"] = json!(propia(&dato));
        if propia(&dato) {
            ajustes = dato
        }
    }
    for k in [
        "largo",
        "minuscula",
        "mayuscula",
        "numero",
        "simbolo",
        "dias",
        "ultimas",
    ] {
        if let Some(n) = ajustes.get(k) {
            x[k] = json!(
                n.as_i64()
                    .or_else(|| n.as_bool().map(i64::from))
                    .ok_or("Revisa las normas.")?
            );
        }
    }
    if let Some(v) = ajustes.get("sin_usuario") {
        x["sin_usuario"] = json!(v == true || v.as_i64().is_some_and(|n| n != 0));
    }
    Ok(x)
}

pub(crate) fn explicar(x: &Value) -> String {
    let mut texto = format!("Al menos {} caracteres", x["largo"]);
    let mut clases = Vec::new();
    for (k, uno, varios) in [
        ("minuscula", "una minúscula", "minúsculas"),
        ("mayuscula", "una mayúscula", "mayúsculas"),
        ("numero", "un número", "números"),
        ("simbolo", "un símbolo", "símbolos"),
    ] {
        if x[k] != 0 {
            clases.push(if x[k] == 1 {
                uno.to_owned()
            } else {
                format!("{} {varios}", x[k])
            });
        }
    }
    if let Some(ultima) = clases.pop() {
        texto.push_str(", con ");
        if !clases.is_empty() {
            texto.push_str(&clases.join(", "));
            texto.push_str(" y ");
        }
        texto.push_str(&ultima);
    }
    texto.push('.');
    if x["sin_usuario"] == true {
        texto.push_str(" No puede contener tu usuario.");
    }
    if x["ultimas"] == 1 {
        texto.push_str(" No puede ser la que ya tienes.");
    } else if x["ultimas"] != 0 {
        texto.push_str(&format!(
            " No puede ser ninguna de las {} últimas.",
            x["ultimas"]
        ));
    }
    if x["dias"] != 0 {
        texto.push_str(&format!(" Se cambia cada {} días.", x["dias"]));
    }
    texto
}

pub(super) fn categorias(bd: &Connection, p: &Persona) -> Result<Value, Error> {
    let mut lista=filas(bd,"SELECT c.id,c.nombre,c.detalle,(SELECT COUNT(*) FROM personas WHERE categoria=c.id) personas,
        (SELECT COUNT(*) FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.categoria=c.id AND e.estado NOT IN('papelera','desechando')) escritorios,
        EXISTS(SELECT 1 FROM bajas WHERE tipo='categoria' AND clave=c.id) baja FROM categorias c WHERE ? OR c.id=? ORDER BY c.nombre",params![p.rol==Rol::Admin,p.categoria])?;
    for x in &mut lista {
        let c = x["id"].as_str().ok_or("Falta la categoría.")?.to_owned();
        x["grupos"] = json!(nombres(bd, &c)?.len());
        x["politica"] = json!(explicar(&politica(bd, &c, None)?));
        let mut roles = Vec::new();
        for rol in ROLES {
            if propia(&ajuste(bd, &format!("politica:{c}:{rol}"))?) {
                roles.push(rol);
            }
        }
        x["politica_propia"] = json!(roles);
    }
    Ok(Value::Array(lista))
}

pub(super) fn categoria(
    bd: &Connection,
    p: &Persona,
    c: &str,
    consulta: &Consulta,
) -> Result<Respuesta, Error> {
    if (p.rol != Rol::Admin && p.categoria != c)
        || !bd
            .prepare("SELECT 1 FROM categorias WHERE id=?")?
            .exists([c])?
    {
        return Ok(inexistente("Esa categoría no existe."));
    }
    if bd
        .prepare("SELECT 1 FROM bajas WHERE tipo='categoria' AND clave=?")?
        .exists([c])?
    {
        return Ok(error(
            StatusCode::CONFLICT,
            "Esa categoría se está eliminando.",
        ));
    }
    if let Politica(_, rol) = consulta {
        if rol.as_deref().is_some_and(|r| !ROLES.contains(&r)) {
            return Ok(inexistente("Ese tipo de cuenta no existe."));
        }
        return Ok(ok(politica(bd, c, rol.as_deref())?));
    }
    Ok(ok(arrastre(bd, c)?))
}
pub(crate) fn arrastre(bd: &Connection, c: &str) -> Result<Value, Error> {
    let mut x = json!({"grupos":nombres(bd,c)?.len()});
    for (k, origen) in [
        ("personas", "personas p"),
        (
            "escritorios",
            "escritorios t JOIN personas p ON p.id=t.dueno",
        ),
        ("plantillas", "plantillas t JOIN personas p ON p.id=t.dueno"),
        ("medios", "medios t JOIN personas p ON p.id=t.dueno"),
        (
            "despliegues",
            "despliegues t JOIN personas p ON p.id=t.dueno",
        ),
    ] {
        x[k] = json!(bd.query_row(
            &format!("SELECT COUNT(*) FROM {origen} WHERE p.categoria=? AND p.rol<>'admin'"),
            [c],
            |r| r.get::<_, i64>(0)
        )?);
    }
    x["administradores"] = json!(bd.query_row(
        "SELECT COUNT(*) FROM personas WHERE categoria=? AND rol='admin'",
        [c],
        |r| r.get::<_, i64>(0)
    )?);
    Ok(x)
}

pub(crate) fn yo(
    bd: &Connection,
    h: &HeaderMap,
    fallo_correo: Option<f64>,
) -> Result<Option<Respuesta>, Error> {
    let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
    let configurado: bool = bd.query_row(
        "SELECT EXISTS(SELECT 1 FROM personas WHERE rol='admin')",
        [],
        |r| r.get(0),
    )?;
    let mut res = json!({"configurado":configurado,"persona":null,"pendiente":null});
    let marca = |f: &str| json!(&sha256(&format!("marca:{f}"))[..24]);
    let con_clave = portador(h).is_some();
    if let Some(huella) = huella(h).filter(|_| con_clave || ficha(h) != Some(""))
        && let Some(c) = cuenta(bd, &huella, ahora)?
    {
        if bloqueo(bd, &c)?.is_some() {
            return Ok(Some(ok(res)));
        }
        if !c.suplente && c.persona.rol != Rol::Admin {
            let Some(falta) = pendiente(bd, &c, ahora, fallo_correo)? else {
                return Ok(None);
            };
            if !falta.is_empty() {
                res["pendiente"] = json!(falta)
            }
        }
        let mut p=filas(bd,"SELECT p.id,p.usuario,p.nombre,p.grupo,p.rol,p.categoria,p.activa,p.motivo_clave,a.usuario suplente
            FROM personas p LEFT JOIN suplencias x ON x.huella=? LEFT JOIN personas a ON a.id=x.admin WHERE p.id=?",
            params![huella,c.persona.id])?.pop().ok_or("Falta la persona.")?;
        let pol = politica(bd, &c.persona.categoria, p["rol"].as_str())?;
        let motivo = p.as_object_mut().and_then(|o| o.remove("motivo_clave"));
        p["cambiar"] = json!(i64::from(c.cambiar));
        p["motivo"] = match (c.cambiar, motivo.as_ref().and_then(Value::as_str)) {
            (true, Some("pedida")) => json!("Te han pedido que elijas una contraseña nueva."),
            (true, Some("caducada")) => json!(format!(
                "En tu centro la contraseña se cambia cada {} días.",
                pol["dias"]
            )),
            _ => json!(""),
        };
        res["persona"] = p;
        res["politica"] = json!(explicar(&pol));
        if let Some(f) = ficha(h) {
            res["marca"] = marca(f);
        }
    } else if !con_clave && h.get("x-pupitre-sesion").is_some_and(|v| !v.is_empty()) {
        for otra in fichas(h).rev().filter(|v| !v.is_empty()) {
            if let Some(c) = cuenta(bd, &sha256(otra), ahora)? {
                let (nombre, usuario): (String, String) = bd.query_row(
                    "SELECT nombre,usuario FROM personas WHERE id=?",
                    [c.persona.id],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )?;
                res["otra"] = json!({"nombre":nombre,"usuario":usuario,"marca":marca(otra)});
                break;
            }
        }
    }
    Ok(Some(ok(res)))
}
