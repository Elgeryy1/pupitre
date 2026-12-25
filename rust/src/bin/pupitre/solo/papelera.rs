//! Solo se vacían los elementos visibles que se seleccionaron en el navegador.
use super::*;
use personas::{conflicto, identificador, mal};
use rusqlite::params_from_iter;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let f = match (m, camino) {
        (&Method::GET | &Method::HEAD, ["papelera"]) => ver,
        (&Method::POST, ["papelera", "vaciar"]) => vaciar,
        (&Method::DELETE, ["papelera", id]) if identificador(id) => eliminar,
        (&Method::POST, ["papelera", id, "restaurar"]) if identificador(id) => restaurar,
        (&Method::POST, ["almacenaje", "ajustes"]) => {
            return Some(Ruta::nueva(Rol::Gestor, guardar));
        }
        _ => return None,
    };
    Some(Ruta::nueva(Rol::Alumno, f))
}

struct Pieza {
    id: i64,
    objeto: String,
    nombre: String,
    plantilla: bool,
    caduca: f64,
    ficha: Value,
}

fn visibles(c: &Contexto<'_>, una: Option<i64>) -> Result<Vec<Pieza>, Error> {
    let p = c.persona;
    let (mut donde, mut args) = p.alcance("p");
    args.push(p.id.into());
    if p.rol == Rol::Alumno {
        donde = format!("({donde}) AND x.quien=?");
    } else {
        donde = format!("({donde} OR x.quien=? AND p.categoria=?)");
        args.push(p.categoria.clone().into());
    }
    if let Some(id) = una {
        donde.push_str(" AND x.id=?");
        args.push(id.into());
    }
    let sql=format!("SELECT x.id,x.objeto,x.tipo,x.nombre,p.nombre,p.grupo,p.categoria,x.quien_nombre,x.cuando,x.caduca,
        CASE WHEN x.tipo='plantilla' THEN (SELECT count(*) FROM escritorios WHERE plantilla=x.objeto) ELSE 0 END,
        coalesce((SELECT nombre FROM plantillas WHERE id=x.lote AND estado='papelera' AND x.lote<>''),'')
        FROM papelera x LEFT JOIN personas p ON p.id=x.dueno WHERE {donde} ORDER BY x.cuando DESC,x.id DESC");
    Ok(c.bd.prepare(&sql)?.query_map(params_from_iter(args),|r|{
        let id=r.get(0)?;
        let tipo:String=r.get(2)?;
        let nombre=r.get(3)?;
        let caduca=r.get(9)?;
        let texto=|i:usize|r.get::<_,Option<String>>(i);
        let ficha=json!({"id":id,"tipo":tipo,"nombre":nombre,"dueno_nombre":texto(4)?,"grupo":texto(5)?,"categoria":texto(6)?,
            "quien_nombre":texto(7)?,"cuando":r.get::<_,f64>(8)?,"caduca":caduca,"ocupado":0,"borrando":caduca<=c.ahora,
            "arrastra":r.get::<_,i64>(10)?,"con":texto(11)?});
        Ok(Pieza{id,objeto:r.get(1)?,nombre,plantilla:tipo=="plantilla",caduca,ficha})
    })?.collect::<rusqlite::Result<_>>()?)
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let discos = c.motor.inventario()?;
    let mut suyos = [
        // El de una plantilla que comparte disco con otra no se recupera al vaciarla.
        "SELECT volumen FROM plantillas WHERE id=?1 AND volumen NOT IN(SELECT volumen FROM plantillas WHERE id<>?1)",
        "SELECT volumen FROM escritorios WHERE id=?1 UNION SELECT disco2 FROM escritorios WHERE id=?1 UNION SELECT volumen FROM puntos WHERE escritorio=?1 UNION SELECT s.volumen FROM puntos p JOIN puntos_disco2 s ON s.punto=p.id WHERE p.escritorio=?1",
    ]
    .map(|sql| c.bd.prepare(sql));
    let sueltos = cuidar_discos::sueltos(c.bd, c.motor)?;
    let mut de =
        c.bd.prepare("SELECT id FROM escritorios WHERE plantilla=?")?;
    let mut lista = vec![];
    for mut x in visibles(c, None)? {
        if x.plantilla && !sueltos.is_empty() {
            let aparte = de
                .query_map([&x.objeto], |f| f.get::<_, String>(0))?
                .filter(|i| i.as_ref().is_ok_and(|i| sueltos.contains(i)))
                .count();
            let arrastra = x.ficha["arrastra"].as_u64().unwrap_or(0);
            x.ficha["arrastra"] = json!(arrastra.saturating_sub(aparte as u64));
        }
        let consulta = suyos[usize::from(!x.plantilla)].as_mut();
        let consulta = consulta.map_err(|e| e.to_string())?;
        let mut ocupado = 0;
        for v in consulta.query_map([&x.objeto], |f| f.get::<_, Option<String>>(0))? {
            ocupado += v?
                .and_then(|v| discos.get(&v))
                .map_or(0, |d| d.medida.ocupado);
        }
        x.ficha["ocupado"] = json!(ocupado);
        lista.push(x.ficha);
    }
    Ok(Cambio::json(StatusCode::OK, Value::Array(lista), None))
}

fn pieza(c: &Contexto<'_>) -> Result<Option<Pieza>, Error> {
    Ok(visibles(c, Some(c.camino[1].parse()?))?.pop())
}
fn ausente() -> Cambio {
    Cambio::fallo(StatusCode::NOT_FOUND, "Eso ya no está en la papelera.")
}

fn restaurar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(x) = pieza(c)? else {
        return Ok(ausente());
    };
    if x.caduca <= c.ahora {
        return Ok(conflicto("Ya se está borrando."));
    }
    let bd = c.bd;
    let ids = if x.plantilla {
        let filas=bd.prepare("SELECT e.id,e.estado FROM papelera x JOIN escritorios e ON e.id=x.objeto WHERE x.tipo='escritorio' AND x.lote=?")?.query_map([&x.objeto],|r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?)))?.collect::<rusqlite::Result<Vec<_>>>()?;
        if filas.iter().any(|(_, estado)| estado != "papelera") {
            return Ok(conflicto(
                "Todavía se está parando algún escritorio. Espera unos segundos.",
            ));
        }
        bd.execute(
            "UPDATE plantillas SET estado='lista' WHERE id=?",
            [&x.objeto],
        )?;
        bd.execute("DELETE FROM papelera WHERE id=?", [x.id])?;
        filas.into_iter().map(|(id, _)| id).collect()
    } else {
        let suelto = cuidar_discos::sueltos(bd, c.motor)?.contains(&x.objeto);
        let (parado,tirada):(bool,bool)=bd.query_row("SELECT e.estado='papelera',t.estado='papelera' FROM escritorios e JOIN plantillas t ON t.id=e.plantilla WHERE e.id=?",[&x.objeto],|r|Ok((r.get(0)?,r.get(1)?)))?;
        if !parado {
            return Ok(conflicto("Todavía se está parando. Espera unos segundos."));
        }
        // Uno suelto no necesita su plantilla para volver.
        if tirada && !suelto {
            return Ok(conflicto(
                "Su plantilla también está en la papelera. Restaura antes la plantilla.",
            ));
        }
        vec![x.objeto]
    };
    for id in &ids {
        bd.execute(
            "DELETE FROM papelera WHERE tipo='escritorio' AND objeto=?",
            [id],
        )?;
        bd.execute(
            "UPDATE escritorios SET estado='apagado',encendido=NULL,aviso='' WHERE id=?",
            [id],
        )?;
        enchufes::soltar(bd, id)?;
        // Recuperarlo cuenta como usarlo: si no, volvería a avisarse enseguida.
        desuso::usado(bd, id, c.ahora)?;
        // Recupera su sitio en el despliegue, salvo que ya no exista o lo ocupe otro.
        bd.execute("UPDATE escritorios AS e SET despliegue=NULL,pieza=NULL WHERE id=? AND despliegue IS NOT NULL AND (
            NOT EXISTS(SELECT 1 FROM despliegue_piezas z JOIN despliegues d ON d.id=z.despliegue WHERE z.id=e.pieza AND d.borrando=0)
            OR EXISTS(SELECT 1 FROM despliegue_para WHERE despliegue=e.despliegue AND con='sin' AND valor=CAST(e.dueno AS TEXT))
            OR EXISTS(SELECT 1 FROM escritorios o WHERE o.dueno=e.dueno AND o.pieza=e.pieza AND o.id<>e.id AND o.estado NOT IN('papelera','desechando')))",[id])?;
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"escritorios":ids.len()}),
        Some(format!("Recupera «{}» de la papelera", x.nombre)),
    ))
}

fn condenar(c: &Contexto<'_>, x: &Pieza) -> Result<Option<String>, Error> {
    if x.plantilla {
        let (donde, mut args) = c.persona.alcance("p");
        args.insert(0, x.objeto.clone().into());
        let sueltos = cuidar_discos::sueltos(c.bd, c.motor)?;
        let ajenos = c.bd.prepare(&format!("SELECT e.id FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.plantilla=? AND NOT ({donde})"))?
            .query_map(params_from_iter(args), |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if ajenos.iter().any(|i| !sueltos.contains(i)) {
            return Ok(Some(format!(
                "«{}» arrastra escritorios de personas que no gestionas.",
                x.nombre
            )));
        }
    }
    c.bd.execute("UPDATE papelera SET caduca=0 WHERE id=?", [x.id])?;
    Ok(None)
}
fn eliminar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(x) = pieza(c)? else {
        return Ok(ausente());
    };
    if let Some(m) = condenar(c, &x)? {
        return Ok(conflicto(&m));
    }
    Ok(Cambio::bien(&format!("Borra del todo «{}»", x.nombre)))
}
fn vaciar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(ids) = c.datos["ids"].as_array().and_then(|v| {
        v.iter()
            .map(Value::as_i64)
            .collect::<Option<std::collections::BTreeSet<_>>>()
    }) else {
        return Ok(mal("Petición no válida."));
    };
    let mut n = 0;
    let mut fallos = Vec::new();
    for x in visibles(c, None)? {
        if ids.contains(&x.id) {
            if let Some(m) = condenar(c, &x)? {
                fallos.push(m)
            } else {
                n += 1
            }
        }
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"n":n,"fallos":fallos}),
        Some(format!("Vacía la papelera, {n} elementos")),
    ))
}

fn leer(bd: &Connection) -> Result<Value, Error> {
    let aj = sesion::ajuste(bd, "papelera")?;
    Ok(
        json!({"horas":aj["horas"].as_u64().unwrap_or(168),"categorias":aj["categorias"].as_object().cloned().unwrap_or_default()}),
    )
}
fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let mut aj = leer(c.bd)?;
    let d = c.datos;
    let queja = "La papelera puede guardar las cosas entre nada y un año.";
    let poner = |clave: &str, v: Value| {
        c.bd.execute(
            "INSERT OR REPLACE INTO ajustes(clave,valor) VALUES(?,?)",
            params![clave, v.to_string()],
        )
    };
    if let Some(nuevas) = d.get("categorias") {
        let Some(nuevas) = nuevas.as_object() else {
            return Ok(mal("Petición no válida."));
        };
        let cats = aj["categorias"]
            .as_object_mut()
            .ok_or("Categorías no válidas")?;
        for (k, h) in nuevas {
            if c.persona.rol != Rol::Admin && k != &c.persona.categoria
                || !c
                    .bd
                    .prepare("SELECT 1 FROM categorias WHERE id=?")?
                    .exists([k])?
            {
                return Ok(Cambio::fallo(
                    StatusCode::NOT_FOUND,
                    "Esa categoría no existe.",
                ));
            }
            if h.is_null() {
                cats.remove(k);
            } else if matches!(h.as_u64(), Some(0..=8760)) {
                cats.insert(k.clone(), h.clone());
            } else {
                return Ok(mal(queja));
            }
        }
    }
    if c.persona.rol == Rol::Admin {
        if let Some(h) = d.get("horas") {
            if !matches!(h.as_u64(), Some(0..=8760)) {
                return Ok(mal(queja));
            }
            aj["horas"] = h.clone();
        }
        if let Some(x) = d.get("puntos") {
            if !matches!(x["auto"].as_str(), Some("" | "dia" | "semana")) {
                return Ok(mal("Revisa los puntos automáticos."));
            }
            if !matches!(x["maximo"].as_u64(), Some(0..=20)) {
                return Ok(mal("Se pueden guardar entre 0 y 20 puntos por escritorio."));
            }
            poner("puntos", json!({"auto":x["auto"],"maximo":x["maximo"]}))?;
        }
        if let Some(v) = d.get("disco_maximo") {
            if !matches!(v.as_u64(), Some(20..=2048)) {
                return Ok(mal("El disco máximo va de 20 a 2048 GB."));
            }
            poner("disco_maximo", v.clone())?;
        }
    }
    poner("papelera", aj)?;
    Ok(Cambio::bien("Cambia los ajustes de almacenamiento"))
}

// Al arrancar, una caída puede haber dejado el lote apuntado antes de parar las máquinas.
pub(super) fn retomar(bd: &Connection, m: &mut dyn Motor, ahora: f64) -> Result<(), Error> {
    let ids=bd.prepare("SELECT e.id FROM escritorios e LEFT JOIN papelera x ON x.tipo='escritorio' AND x.objeto=e.id
        WHERE e.estado='desechando' OR e.estado NOT IN('papelera','borrando') AND x.lote IN(SELECT id FROM plantillas WHERE estado='papelera')")?
        .query_map([],|r|r.get(0))?.collect::<rusqlite::Result<Vec<String>>>()?;
    for id in ids {
        escritorios::llevar(bd, m, &id, ahora)?;
    }
    bd.execute("DELETE FROM papelera WHERE tipo='escritorio' AND objeto NOT IN(SELECT id FROM escritorios WHERE estado IN('papelera','desechando','borrando'))
        OR tipo='plantilla' AND objeto NOT IN(SELECT id FROM plantillas WHERE estado='papelera')",[])?;
    Ok(())
}

pub(super) fn caducar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    despliegues_borrados::caducar(bd, ahora)?;
    bd.execute("UPDATE papelera SET caduca=0 WHERE tipo='escritorio' AND caduca<>0 AND lote IN(SELECT objeto FROM papelera WHERE tipo='plantilla' AND caduca<=?)",[ahora])?;
    bd.execute("UPDATE escritorios SET estado='borrando',aviso='' WHERE estado='papelera' AND id IN(SELECT objeto FROM papelera WHERE tipo='escritorio' AND caduca<=?)",[ahora])?;
    Ok(())
}

pub(super) fn plantillas(bd: &Connection, m: &dyn Motor, ahora: f64) -> Result<(), Error> {
    let filas=bd.prepare("SELECT t.id,t.volumen,coalesce(t.nvram,'') FROM plantillas t JOIN papelera x ON x.tipo='plantilla' AND x.objeto=t.id
        WHERE t.estado='papelera' AND x.caduca<=?")?
        .query_map([ahora],|r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?,r.get::<_,String>(2)?)))?.collect::<rusqlite::Result<Vec<_>>>()?;
    if filas.is_empty() {
        return Ok(());
    }
    let sueltos = cuidar_discos::sueltos(bd, m)?;
    let mut de = bd.prepare("SELECT id FROM escritorios WHERE plantilla=?")?;
    for (id, vol, nvram) in filas {
        let suyos = de
            .query_map([&id], |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if suyos.iter().any(|i| !sueltos.contains(i)) {
            continue;
        }
        // Los soltados se quedan sin plantilla: su disco no la necesita.
        for i in &suyos {
            bd.execute(
                "UPDATE escritorios SET plantilla='sin-plantilla' WHERE id=?",
                [i],
            )?;
        }
        quitar_plantilla(bd, m, &id, &vol, &nvram)?;
    }
    Ok(())
}

/// Su disco puede servir todavía a un duplicado o a un escritorio antiguo: queda en la cola de sobrantes.
pub(super) fn quitar_plantilla(
    bd: &Connection,
    m: &dyn Motor,
    id: &str,
    vol: &str,
    nvram: &str,
) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM compartido WHERE tipo='plantilla' AND objeto=?",
        [id],
    )?;
    bd.execute("DELETE FROM plantillas WHERE id=?", [id])?;
    arbol::olvidar(bd, id)?;
    bd.execute(
        "DELETE FROM papelera WHERE tipo='plantilla' AND objeto=?",
        [id],
    )?;
    if m.propio(vol) {
        bd.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [vol])?;
    }
    soltar_nvram(bd, nvram)
}

pub(super) fn soltar_nvram(bd: &Connection, nvram: &str) -> Result<(), Error> {
    if !nvram.is_empty() {
        bd.execute("INSERT OR IGNORE INTO sobrantes SELECT ?1 WHERE NOT EXISTS(SELECT 1 FROM plantillas WHERE nvram=?1 UNION ALL SELECT 1 FROM escritorios WHERE nvram=?1)",[nvram])?;
    }
    Ok(())
}

pub(super) fn horas(bd: &Connection, categoria: &str) -> Result<u64, Error> {
    let aj = sesion::ajuste(bd, "papelera")?;
    Ok(aj["categorias"][categoria]
        .as_u64()
        .or_else(|| aj["horas"].as_u64())
        .unwrap_or(168))
}

pub(super) enum Baja<'a> {
    Escritorio,
    Plantilla,
    ConPlantilla(&'a str),
}

pub(super) fn tirar(
    c: &Contexto<'_>,
    id: &str,
    nombre: &str,
    dueno: Option<i64>,
    categoria: &str,
    baja: Baja<'_>,
) -> Result<bool, Error> {
    let h = horas(c.bd, categoria)?;
    let (tipo, lote) = match baja {
        Baja::Escritorio if h == 0 => return Ok(false),
        Baja::Escritorio => ("escritorio", ""),
        Baja::Plantilla => ("plantilla", ""),
        Baja::ConPlantilla(id) => ("escritorio", id),
    };
    let caduca = if h == 0 {
        0.
    } else {
        c.ahora + h as f64 * 3600.
    };
    c.bd.execute("INSERT OR REPLACE INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca,lote)
        SELECT ?1,?2,?3,?4,id,coalesce(nombre,'El portal'),?5,?6,?7 FROM (SELECT 1) LEFT JOIN personas ON id=?8",params![tipo,id,nombre,dueno,c.ahora,caduca,lote,c.persona.id])?;
    Ok(true)
}
