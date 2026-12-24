//! Categorías y grupos. Toda la reasignación se registra en la misma transacción.
use super::*;
use personas::{baja, conflicto, cupo, mal};
use pupitre::csvs::llano;
use sesion::consultas::nombres;
use unicode_normalization::UnicodeNormalization;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if m != Method::POST {
        return None;
    }
    Some(match camino {
        ["categorias"] => Ruta::nueva(Rol::Admin, categoria),
        ["categorias", id] | ["categorias", id, "borrar"]
            if (1..=40).contains(&id.len())
                && id
                    .bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-') =>
        {
            if camino.len() == 3 {
                Ruta::nueva(Rol::Admin, retirar_categoria::solicitar)
            } else {
                Ruta::nueva(Rol::Admin, categoria)
            }
        }
        ["grupos"]
        | [
            "grupos",
            "docentes" | "mover" | "editar" | "borrar" | "vaciar",
        ] => Ruta::nueva(Rol::Gestor, grupo),
        _ => return None,
    })
}

/// Lo que falta cuenta como vacío, igual que en Python.
fn limpio(d: &Value, campo: &str) -> Result<String, String> {
    let v = &d[campo];
    let v = if claves::vacio(v) {
        json!("")
    } else {
        v.clone()
    };
    claves::texto(&json!({ campo: v }), campo, "el grupo", 30)
}

pub(super) fn existente(grupos: &[String], nombre: String) -> String {
    if grupos.contains(&nombre) {
        return nombre;
    }
    let plano = llano(&nombre);
    grupos
        .iter()
        .find(|g| llano(g) == plano)
        .cloned()
        .unwrap_or(nombre)
}

fn detalle(d: &Value) -> Result<String, String> {
    if d["detalle"].is_null() || d["detalle"].as_str().is_some_and(|s| s.trim().is_empty()) {
        return Ok(String::new());
    }
    claves::texto(d, "detalle", "la descripción", 255)
}

pub(super) fn comprobar(c: &Contexto<'_>, id: &str) -> Result<Option<Cambio>, Error> {
    if c.persona.rol != Rol::Admin && c.persona.categoria != id
        || !c
            .bd
            .prepare("SELECT 1 FROM categorias WHERE id=?")?
            .exists([id])?
    {
        return Ok(Some(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa categoría no existe.",
        )));
    }
    Ok(baja(c.bd, id)?.then(|| conflicto("Esa categoría se está eliminando.")))
}

pub(super) fn identificador(nombre: &str) -> String {
    let mut base = String::new();
    for c in nombre.nfkd().filter(char::is_ascii) {
        if c.is_ascii_alphanumeric() {
            base.push(c.to_ascii_lowercase())
        } else if !base.ends_with('-') {
            base.push('-')
        }
        if base.len() == 30 {
            break;
        }
    }
    let base = base.trim_matches('-');
    if base.is_empty() {
        "categoria".into()
    } else {
        base.into()
    }
}

fn categoria(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino.get(1).copied();
    if let Some(i) = id
        && let Some(f) = comprobar(c, i)?
    {
        return Ok(f);
    }
    let nombre = match claves::texto(c.datos, "nombre", "el nombre de la categoría", 50) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let plano = llano(&nombre);
    let mut consulta = c.bd.prepare("SELECT nombre FROM categorias WHERE id<>?")?;
    for fila in consulta.query_map([id.unwrap_or("")], |r| r.get::<_, String>(0))? {
        if llano(&fila?) == plano {
            return Ok(conflicto("Ya existe una categoría con ese nombre."));
        }
    }
    let detalle = match detalle(c.datos) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    if let Some(i) = id {
        c.bd.execute(
            "UPDATE categorias SET nombre=?,detalle=? WHERE id=?",
            params![nombre, detalle, i],
        )?;
        return Ok(Cambio::bien(&format!("Edita la categoría «{nombre}»")));
    }
    let base = identificador(&nombre);
    let mut id = base.clone();
    let mut n = 1;
    let mut existe = c.bd.prepare("SELECT 1 FROM categorias WHERE id=?")?;
    while existe.exists([&id])? {
        n += 1;
        id = format!("{base}-{n}")
    }
    c.bd.execute(
        "INSERT INTO categorias(id,nombre,detalle) VALUES(?,?,?)",
        params![id, nombre, detalle],
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id}),
        Some(format!("Crea la categoría «{nombre}»")),
    ))
}

fn grupo(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let cat = match &d["categoria"] {
        Value::Null => &c.persona.categoria,
        Value::String(s) if s.is_empty() => &c.persona.categoria,
        v => v.as_str().unwrap_or(""),
    };
    if let Some(f) = comprobar(c, cat)? {
        return Ok(f);
    }
    let grupos = nombres(c.bd, cat)?;
    let Some(accion) = c.camino.get(1) else {
        let nombre = match limpio(d, "nombre") {
            Ok(s) => existente(&grupos, s),
            Err(m) => return Ok(mal(&m)),
        };
        let detalle = match detalle(d) {
            Ok(s) => s,
            Err(m) => return Ok(mal(&m)),
        };
        if grupos.contains(&nombre) {
            return Ok(conflicto(&format!("El grupo «{nombre}» ya existe.")));
        }
        c.bd.execute(
            "INSERT INTO grupos VALUES(?,?,?)",
            params![cat, nombre, detalle],
        )?;
        return Ok(Cambio::json(
            StatusCode::CREATED,
            json!({"nombre":nombre}),
            Some(format!("Crea el grupo «{nombre}»")),
        ));
    };
    let Some(g) = d["nombre"]
        .as_str()
        .filter(|g| grupos.iter().any(|s| s == g))
    else {
        return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Ese grupo no existe."));
    };
    match *accion {
        "docentes" => docentes(c.bd, cat, g, d),
        "mover" => mover(c.bd, cat, g, d, &grupos),
        "editar" => editar(c.bd, cat, g, d, &grupos),
        "borrar" | "vaciar" => quitar(c, cat, g),
        _ => Err("Acción de grupo desconocida.".into()),
    }
}

fn docentes(bd: &Connection, cat: &str, g: &str, d: &Value) -> Result<Cambio, Error> {
    let Some(l) = d["personas"].as_array().filter(|l| l.len() <= 500) else {
        return Ok(mal("Revisa la lista."));
    };
    let mut ids = std::collections::BTreeSet::new();
    let mut existe =
        bd.prepare("SELECT 1 FROM personas WHERE id=? AND categoria=? AND rol='docente'")?;
    for v in l {
        if let Some(id) = v.as_i64()
            && existe.exists(params![id, cat])?
        {
            ids.insert(id);
        } else {
            return Ok(mal("Elige docentes de la misma categoría."));
        }
    }
    bd.execute("INSERT OR IGNORE INTO grupos VALUES(?,?,'')", [cat, g])?;
    bd.execute("DELETE FROM docencia WHERE grupo=? AND persona IN(SELECT id FROM personas WHERE categoria=?)",[g,cat])?;
    for id in &ids {
        bd.execute("INSERT INTO docencia VALUES(?,?)", params![id, g])?;
    }
    let n = ids.len();
    let plural = if n == 1 { "" } else { "s" };
    Ok(Cambio::bien(&format!(
        "Asigna {n} docente{plural} al grupo «{g}»"
    )))
}

fn mover(
    bd: &Connection,
    cat: &str,
    g: &str,
    d: &Value,
    grupos: &[String],
) -> Result<Cambio, Error> {
    let destino = match limpio(d, "destino") {
        Ok(s) => existente(grupos, s),
        Err(m) => return Ok(mal(&m)),
    };
    if destino == g {
        return Ok(mal("Elige otro grupo."));
    }
    let n: i64 = bd.query_row(
        "SELECT count(*) FROM personas WHERE categoria=? AND grupo=? AND rol='alumno'",
        [cat, g],
        |r| r.get(0),
    )?;
    if let Some(f) = cupo(bd, cat, &destino, n, true)? {
        return Ok(conflicto(&f));
    }
    bd.execute("INSERT OR IGNORE INTO grupos VALUES(?,?,'')", [cat, g])?;
    bd.execute("DELETE FROM secundarios WHERE grupo=? AND persona IN(SELECT id FROM personas WHERE categoria=? AND grupo=? AND rol='alumno')",[&destino,cat,g])?;
    bd.execute(
        "UPDATE personas SET grupo=? WHERE categoria=? AND grupo=? AND rol='alumno'",
        [&destino, cat, g],
    )?;
    let plural = if n == 1 { "" } else { "s" };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":n}),
        Some(format!("Mueve {n} cuenta{plural} de «{g}» a «{destino}»")),
    ))
}

fn editar(
    bd: &Connection,
    cat: &str,
    g: &str,
    d: &Value,
    grupos: &[String],
) -> Result<Cambio, Error> {
    let nuevo = match claves::texto(d, "nuevo", "el nombre del grupo", 30) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let detalle = match detalle(d) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let mut mensaje = format!("Edita el grupo «{nuevo}»");
    if nuevo != g {
        if grupos.iter().any(|x| x != g && llano(x) == llano(&nuevo)) {
            return Ok(conflicto(&format!(
                "Ya hay otro grupo «{nuevo}». Para juntarlos, mueve el alumnado de uno a otro."
            )));
        }
        renombrar(bd, cat, g, &nuevo)?;
        mensaje.push_str(&format!(" (antes «{g}»)"));
    }
    bd.execute(
        "INSERT INTO grupos VALUES(?,?,?) ON CONFLICT DO UPDATE SET detalle=excluded.detalle",
        [cat, &nuevo, &detalle],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"nombre":nuevo}),
        Some(mensaje),
    ))
}

fn renombrar(bd: &Connection, cat: &str, g: &str, nuevo: &str) -> Result<(), Error> {
    for tabla in ["personas", "usos", "accesos", "redes", "inscripciones"] {
        bd.execute(
            &format!("UPDATE {tabla} SET grupo=? WHERE categoria=? AND grupo=?"),
            [nuevo, cat, g],
        )?;
    }
    for tabla in ["docencia", "secundarios", "docencia_externa"] {
        bd.execute(&format!("UPDATE OR REPLACE {tabla} SET grupo=? WHERE grupo=? AND persona IN(SELECT id FROM personas WHERE categoria=?)"),[nuevo,g,cat])?;
    }
    for tabla in ["lti_cursos", "lti_puestos"] {
        bd.execute(&format!("UPDATE OR REPLACE {tabla} SET grupo=? WHERE grupo=? AND plataforma IN(SELECT id FROM lti_plataformas WHERE categoria=?)"),[nuevo,g,cat])?;
    }
    bd.execute(
        "UPDATE OR REPLACE grupos SET nombre=? WHERE categoria=? AND nombre=?",
        [nuevo, cat, g],
    )?;
    let antes = format!("{cat}/{g}");
    let ahora = format!("{cat}/{nuevo}");
    for sql in [
        "UPDATE OR REPLACE compartido SET valor=? WHERE con='grupo' AND valor=?",
        "UPDATE OR REPLACE cuotas SET clave=? WHERE ambito IN('grupo','limite-grupo') AND clave=?",
        "UPDATE OR REPLACE despliegue_para SET valor=? WHERE con='grupo' AND valor=?",
        "UPDATE reservas SET objeto=? WHERE ambito='grupo' AND objeto=?",
        "UPDATE horarios SET objeto=? WHERE ambito='grupo' AND objeto=?",
    ] {
        bd.execute(sql, [&ahora, &antes])?;
    }
    bd.execute("UPDATE despliegues SET clase=?1||substr(clase,length(?2)+1) WHERE substr(clase,1,length(?2)+1)=?2||'/'",[&ahora,&antes])?;
    bd.execute(
        "UPDATE examenes SET valor=?,nombre=? WHERE tipo='grupo' AND valor=?",
        [&ahora, nuevo, &antes],
    )?;
    bd.execute(
        "UPDATE maquinas_pedidas SET valor=?,para=? WHERE tipo='grupo' AND valor=?",
        [&ahora, nuevo, &antes],
    )?;
    // Las reglas que eligen la categoría por atributo sirven para varias y no se cambian.
    let mut consulta = bd.prepare("SELECT id,ajustes FROM proveedores")?;
    let lista = consulta
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let plano = llano(g);
    let corregir = |v: &mut Value| {
        if v["grupo"]
            .as_str()
            .is_some_and(|s| !s.is_empty() && llano(s) == plano)
        {
            v["grupo"] = json!(nuevo)
        }
    };
    for (id, texto) in lista {
        let mut v: Value = serde_json::from_str(&texto)?;
        let atributo = &v["categoria_atributo"];
        if v["categoria"] == cat && (atributo.is_null() || atributo == false || atributo == "") {
            corregir(&mut v);
            if let Some(reglas) = v["reglas"].as_array_mut() {
                for x in reglas {
                    corregir(x)
                }
            }
            bd.execute(
                "UPDATE proveedores SET ajustes=? WHERE id=?",
                params![v.to_string(), id],
            )?;
        }
    }
    Ok(())
}

pub(super) fn avisar(
    bd: &Connection,
    ambito: &str,
    clave: &str,
    motivo: &str,
    ahora: f64,
) -> Result<(), Error> {
    avisar_de(bd, "ambito=? AND objeto=?", [ambito, clave], motivo, ahora)
}

/// `donde` solo procede del código. Se avisa una vez por serie.
pub(super) fn avisar_de(
    bd: &Connection,
    donde: &'static str,
    args: impl rusqlite::Params,
    motivo: &str,
    ahora: f64,
) -> Result<(), Error> {
    // El instante es un número calculado aquí.
    let mut s=bd.prepare(&format!("SELECT persona,titulo,inicio,COUNT(*) OVER(PARTITION BY serie),serie FROM reservas WHERE {donde} AND fin>{ahora:?} ORDER BY inicio,id"))?;
    let mut filas = s.query(args)?;
    let mut vistas = std::collections::HashSet::new();
    while let Some(r) = filas.next()? {
        if !vistas.insert(r.get::<_, String>(4)?) {
            continue;
        }
        let persona: i64 = r.get(0)?;
        let titulo: String = r.get(1)?;
        let cuando = reservas::dia_hora(r.get(2)?)?;
        let n = r.get::<_, i64>(3)? - 1;
        let mas = if n > 0 {
            format!(" y {n} más")
        } else {
            String::new()
        };
        let texto = format!("Se ha anulado tu reserva «{titulo}» del {cuando}{mas}: {motivo}.");
        bd.execute(
            "INSERT INTO recados(persona,cuando,texto) VALUES(?,?,?)",
            params![persona, ahora, texto],
        )?;
    }
    Ok(())
}

/// Las cuentas que se eliminan con su grupo.
pub(super) const ALUMNADO: &str =
    "SELECT id FROM personas WHERE categoria=? AND grupo=? AND rol='alumno'";

fn quitar(c: &Contexto<'_>, cat: &str, g: &str) -> Result<Cambio, Error> {
    let bd = c.bd;
    let vaciar = c.camino[1] == "vaciar";
    let mut detalle = String::new();
    let mut n = 0;
    if vaciar || c.datos["cuentas"] == true {
        let ids = bd
            .prepare(ALUMNADO)?
            .query_map([cat, g], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<i64>>>()?;
        n = ids.len();
        if n > 0 {
            if c.datos["confirma"] != g {
                return Ok(mal("Escribe el nombre del grupo para confirmar."));
            }
            detalle = format!(" con {n} {}", if n == 1 { "cuenta" } else { "cuentas" });
            for id in ids {
                despedir::marcar(bd, id, c.persona.id)?;
            }
        }
    }
    if vaciar {
        bd.execute("INSERT OR IGNORE INTO grupos VALUES(?,?,'')", [cat, g])?;
        return Ok(Cambio::json(
            StatusCode::ACCEPTED,
            json!({"hechos":n}),
            Some(format!("Vacía el grupo «{g}»{detalle}")),
        ));
    }
    let clave = format!("{cat}/{g}");
    avisar(
        bd,
        "grupo",
        &clave,
        &format!("el grupo {g} se ha eliminado"),
        c.ahora,
    )?;
    for tabla in ["personas", "redes"] {
        bd.execute(
            &format!("UPDATE {tabla} SET grupo='' WHERE categoria=? AND grupo=?"),
            [cat, g],
        )?;
    }
    for tabla in ["docencia", "secundarios", "docencia_externa"] {
        bd.execute(&format!("DELETE FROM {tabla} WHERE grupo=? AND persona IN(SELECT id FROM personas WHERE categoria=?)"),[g,cat])?;
    }
    bd.execute(
        "DELETE FROM grupos WHERE categoria=? AND nombre=?",
        [cat, g],
    )?;
    bd.execute(
        "DELETE FROM inscripciones WHERE categoria=? AND grupo=?",
        [cat, g],
    )?;
    bd.execute("UPDATE lti_cursos SET grupo='' WHERE grupo=? AND plataforma IN(SELECT id FROM lti_plataformas WHERE categoria=?)",[g,cat])?;
    bd.execute("DELETE FROM lti_puestos WHERE grupo=? AND plataforma IN(SELECT id FROM lti_plataformas WHERE categoria=?)",[g,cat])?;
    for sql in [
        "DELETE FROM compartido WHERE con='grupo' AND valor=?",
        "DELETE FROM cuotas WHERE ambito IN('grupo','limite-grupo') AND clave=?",
        "DELETE FROM despliegue_para WHERE con='grupo' AND valor=?",
        "UPDATE despliegues SET clase=NULL WHERE substr(clase,1,length(?1)+1)=?1||'/'",
        "DELETE FROM reservas WHERE ambito='grupo' AND objeto=?",
        "DELETE FROM horarios WHERE ambito='grupo' AND objeto=?",
        "DELETE FROM examenes WHERE tipo='grupo' AND valor=? AND estado='programado'",
        "UPDATE maquinas_pedidas SET valor='' WHERE tipo='grupo' AND valor=?",
    ] {
        bd.execute(sql, [&clave])?;
    }
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"hechos":n}),
        Some(format!("Elimina el grupo «{g}»{detalle}")),
    ))
}
