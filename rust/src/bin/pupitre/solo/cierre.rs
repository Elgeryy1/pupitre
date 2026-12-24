//! Cierre de curso, paso a paso. Lo elegido y lo que queda por hacer se guarda en los ajustes, y cada tanda va en una
//! transacción junto con su apunte: una caída no repite nada y se puede seguir otro día. Aquí no se borra nada para
//! siempre: los escritorios van a la papelera y las cuentas se desactivan, con las mismas funciones de siempre.
use super::*;
use pupitre::permisos::en_grupo;
use rusqlite::OptionalExtension;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// Escritorios y cuentas por petición: entre tanda y tanda el portal atiende a los demás.
const TANDA: usize = 20;
/// Hasta cuándo una copia, o el permiso para seguir sin ella, se considera reciente.
const RECIENTE: f64 = 86400.;
const IDOS: &str = "('papelera','desechando','borrando')";

#[derive(Serialize, Deserialize)]
struct Grupo {
    clave: String,
    /// «baja», «pasa» o «queda».
    que: String,
    #[serde(default)]
    nuevo: String,
    #[serde(default)]
    escritorios: bool,
}
#[derive(Serialize, Deserialize)]
struct Plan {
    grupos: Vec<Grupo>,
    despliegues: bool,
}
#[derive(Serialize, Deserialize, Clone, PartialEq)]
enum Paso {
    Despliegue(String),
    Escritorio(String),
    Cuenta(i64),
}
#[derive(Serialize, Deserialize, PartialEq)]
struct Salto {
    que: String,
    nombre: String,
    motivo: String,
}
#[derive(Serialize, Deserialize, Default)]
struct Cuenta {
    despliegues: usize,
    escritorios: usize,
    bajas: usize,
    pasan: usize,
    bytes: i64,
}
#[derive(Serialize, Deserialize)]
struct Marcha {
    empezado: f64,
    /// Cuándo se confirmó seguir sin una copia buena.
    sin_copia: Option<f64>,
    /// Quiénes estaban en cada grupo al empezar, con la posición del grupo en el plan.
    gente: Vec<(i64, usize)>,
    cola: Vec<Paso>,
    total: usize,
    hecho: Cuenta,
    saltados: Vec<Salto>,
    fin: Option<f64>,
}
#[derive(Serialize, Deserialize)]
struct Cierre {
    plan: Plan,
    marcha: Option<Marcha>,
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let f: fn(&mut Contexto<'_>) -> Result<Cambio, Error> = match (m, camino) {
        (&Method::GET | &Method::HEAD, ["cierre"]) => {
            return Some(Ruta::nueva(Rol::Admin, ver));
        }
        (&Method::POST, ["cierre"]) => elegir,
        (&Method::POST, ["cierre", "empezar"]) => empezar,
        (&Method::POST, ["cierre", "seguir"]) => seguir,
        (&Method::POST, ["cierre", "descartar"]) => descartar,
        _ => return None,
    };
    Some(Ruta::nueva(Rol::Admin, f).en_persona())
}

fn leer(bd: &Connection) -> Result<Option<Cierre>, Error> {
    Ok(serde_json::from_value(sesion::ajuste(bd, "cierre")?).ok())
}
fn guardar(bd: &Connection, x: &Cierre) -> Result<(), Error> {
    bd.execute(
        "INSERT OR REPLACE INTO ajustes(clave,valor) VALUES('cierre',?)",
        [serde_json::to_string(x)?],
    )?;
    Ok(())
}

/// La última copia vale si es reciente, está entera, comprobada y sigue en su carpeta (lo mira `con_copia`).
fn copia(c: &Contexto<'_>) -> Result<Value, Error> {
    let u = sesion::ajuste(c.bd, "copias_ultima")?;
    let nombre = u["copia"].as_str().unwrap_or_default();
    let mirada = sesion::ajuste(c.bd, "copias_comprobadas")?[nombre]["mal"].as_i64();
    let motivo = if u["cuando"].as_f64().is_none() {
        "No hay ninguna copia de seguridad."
    } else if u["ok"] != true {
        "La última copia falló."
    } else if u["saltados"].as_u64().unwrap_or(0) > 0 {
        "A la última copia le faltan discos."
    } else if c.datos["_copia"].as_str() != Some(nombre) {
        "La última copia ya no está en su carpeta, o la carpeta no está conectada."
    } else if c.ahora - u["cuando"].as_f64().unwrap_or(0.) > RECIENTE {
        "La última copia es de hace más de un día."
    } else {
        match mirada {
            None => "La última copia está sin comprobar.",
            Some(0) => "",
            Some(_) => "La comprobación de la última copia encontró archivos dañados.",
        }
    };
    Ok(
        json!({"nombre":nombre,"cuando":u["cuando"],"buena":motivo.is_empty(),"motivo":motivo,"existe":c.datos["_copia"]==nombre && !nombre.is_empty()}),
    )
}

// Lo que no se toca, y por qué.

/// Por qué no se toca nada de esa persona.
fn pega_persona(
    c: &Contexto<'_>,
    id: i64,
    plan: &Plan,
    g: &Grupo,
) -> Result<Option<String>, Error> {
    let bd = c.bd;
    let Some((rol, donde)) = bd
        .query_row(
            "SELECT rol,categoria||'/'||grupo FROM personas WHERE id=?",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )
        .optional()?
    else {
        return Ok(Some("La cuenta ya no existe.".into()));
    };
    let fijo = if id == c.persona.id {
        "Eres tú."
    } else if rol == "admin" {
        "Es una cuenta de administración."
    } else if rol != "alumno" {
        "No es una cuenta de alumnado."
    } else if donde != g.clave {
        "Ha cambiado de grupo."
    } else if bd
        .prepare("SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?")?
        .exists([id.to_string()])?
    {
        "La cuenta ya se está eliminando."
    } else {
        ""
    };
    if !fijo.is_empty() {
        return Ok(Some(fijo.into()));
    }
    let titulo = |sql: &str, con: &[&dyn rusqlite::ToSql]| -> Result<Option<String>, Error> {
        Ok(bd.query_row(sql, con, |r| r.get(0)).optional()?)
    };
    let examen = format!(
        "SELECT x.titulo FROM examenes x JOIN personas p ON p.id=?1 WHERE x.estado IN('programado','marcha','cerrando')
         AND (x.tipo='grupo' AND {} OR x.tipo='despliegue' AND x.valor IN(SELECT despliegue FROM escritorios WHERE dueno=p.id))
         UNION ALL SELECT x.titulo FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.persona=?1 AND u.fase<>'hecho' LIMIT 1",
        en_grupo("x.valor", "p")
    );
    if let Some(t) = titulo(&examen, &[&id])? {
        return Ok(Some(format!("Tiene el examen «{t}» sin terminar.")));
    }
    let tarea = "SELECT t.titulo FROM tarea_para x JOIN tareas t ON t.id=x.tarea WHERE x.persona=?
        AND (x.entrega IN('pendiente','copiando') OR x.reparto='copiando' OR t.estado='activa' AND t.recoge=1 AND t.cerrada=0) LIMIT 1";
    if let Some(t) = titulo(tarea, &[&id])? {
        return Ok(Some(format!("La entrega de la tarea «{t}» sigue abierta.")));
    }
    let turno = "SELECT q.titulo FROM maquinas_turno x JOIN maquinas_pedidas q ON q.id=x.pedida WHERE x.persona=? AND x.aviso='' LIMIT 1";
    if let Some(t) = titulo(turno, &[&id])? {
        return Ok(Some(format!("Se está recogiendo su entrega «{t}».")));
    }
    let abiertas = sesion::consultas::filas(
        bd,
        "SELECT * FROM maquinas_pedidas WHERE cerrada=0 AND (limite IS NULL OR limite>?1)
         AND id NOT IN(SELECT pedida FROM maquinas_entregadas WHERE persona=?2)",
        params![c.ahora, id],
    )?;
    for q in abiertas {
        if sesion::consultas::entregas::gente(bd, &q)?.contains(&id) {
            let t = q["titulo"].as_str().unwrap_or_default();
            return Ok(Some(format!(
                "Aún no ha hecho la entrega «{t}», que sigue abierta."
            )));
        }
    }
    let practica =
        "SELECT r.titulo FROM practica_alumnos a JOIN practica_repartos r ON r.id=a.reparto
        WHERE a.persona=? AND a.estado IN('espera','encendiendo','corrigiendo') LIMIT 1";
    if let Some(t) = titulo(practica, &[&id])? {
        return Ok(Some(format!("Se está corrigiendo su práctica «{t}».")));
    }
    if g.que == "baja" {
        let otros = bd
            .prepare("SELECT p.categoria||'/'||s.grupo,s.grupo FROM secundarios s JOIN personas p ON p.id=s.persona WHERE p.id=?")?
            .query_map([id], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if let Some((_, nombre)) = otros
            .iter()
            .find(|(k, _)| !plan.grupos.iter().any(|x| x.clave == *k && x.que == "baja"))
        {
            return Ok(Some(format!(
                "También está en el grupo {nombre}, que no se da de baja."
            )));
        }
    }
    Ok(None)
}

/// Por qué no va a la papelera ese escritorio.
fn pega_escritorio(
    c: &Contexto<'_>,
    id: &str,
    estado: &str,
    categoria: &str,
) -> Result<Option<String>, Error> {
    let bd = c.bd;
    if escritorios::ocupado(estado).is_some() {
        return Ok(Some("Está a medias de otra operación.".into()));
    }
    if let Some(t) = bd
        .query_row(
            "SELECT x.titulo FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.escritorio=? AND (u.fase<>'hecho' OR u.bloqueado=1) LIMIT 1",
            [id],
            |r| r.get::<_, String>(0),
        )
        .optional()?
    {
        return Ok(Some(format!("Está retenido por el examen «{t}».")));
    }
    if bd
        .prepare("SELECT 1 FROM escritorios WHERE id=?1 AND entrega<>''
            UNION ALL SELECT 1 FROM maquinas_turno WHERE escritorio=?1 AND aviso=''
            UNION ALL SELECT 1 FROM tarea_para WHERE escritorio=?1 AND (entrega IN('pendiente','copiando') OR reparto='copiando')")?
        .exists([id])?
    {
        return Ok(Some("Se está recogiendo o repartiendo algo en él.".into()));
    }
    Ok((papelera::horas(bd, categoria)? == 0).then(|| {
        "En su categoría no se guarda nada en la papelera: borrarlo sería para siempre.".into()
    }))
}

struct Equipo {
    id: String,
    nombre: String,
    dueno: i64,
    categoria: String,
    estado: String,
    despliegue: Option<String>,
}
/// Los que aún no se han tirado y cumplen la condición.
fn equipos(
    bd: &Connection,
    donde: &str,
    valor: &dyn rusqlite::ToSql,
) -> Result<Vec<Equipo>, Error> {
    let sql = format!(
        "SELECT e.id,e.nombre,e.dueno,p.categoria,e.estado,e.despliegue FROM escritorios e JOIN personas p ON p.id=e.dueno
         WHERE e.estado NOT IN {IDOS} AND {donde} ORDER BY p.nombre,e.nombre"
    );
    Ok(bd
        .prepare(&sql)?
        .query_map([valor], |r| {
            Ok(Equipo {
                id: r.get(0)?,
                nombre: r.get(1)?,
                dueno: r.get(2)?,
                categoria: r.get(3)?,
                estado: r.get(4)?,
                despliegue: r.get(5)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?)
}

/// Las cuentas de las que se pueden mandar cosas a la papelera: se cierran con escritorios y nada las frena.
fn cerradas(c: &Contexto<'_>, plan: &Plan, gente: &[(i64, usize)]) -> Result<BTreeSet<i64>, Error> {
    let mut res = BTreeSet::new();
    for &(id, n) in gente {
        let g = &plan.grupos[n];
        if g.escritorios && pega_persona(c, id, plan, g)?.is_none() {
            res.insert(id);
        }
    }
    Ok(res)
}

/// Un despliegue solo se elimina si todo lo que arrastra es de lo que se está cerrando.
fn pega_despliegue(
    c: &Contexto<'_>,
    id: &str,
    plan: &Plan,
    cerradas: &BTreeSet<i64>,
) -> Result<Option<String>, Error> {
    let bd = c.bd;
    let para = bd
        .prepare("SELECT con,valor FROM despliegue_para WHERE despliegue=? AND con<>'sin'")?
        .query_map([id], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (con, valor) in para {
        let dentro = if con == "grupo" {
            plan.grupos
                .iter()
                .any(|g| g.clave == valor && g.escritorios)
        } else {
            valor.parse().is_ok_and(|n| cerradas.contains(&n))
        };
        if !dentro {
            return Ok(Some("También es para quien no se cierra.".into()));
        }
    }
    for e in equipos(bd, "e.despliegue=?", &id)? {
        if !cerradas.contains(&e.dueno) {
            return Ok(Some(
                "Tiene escritorios de cuentas que no se cierran.".into(),
            ));
        }
        if let Some(m) = pega_escritorio(c, &e.id, &e.estado, &e.categoria)? {
            return Ok(Some(format!("«{}»: {m}", e.nombre)));
        }
    }
    let en_uso = bd
        .prepare("SELECT 1 FROM examenes WHERE tipo='despliegue' AND valor=?1 AND estado IN('programado','marcha','cerrando')
            UNION ALL SELECT 1 FROM tareas WHERE despliegue=?1 AND estado='activa' AND recoge=1 AND cerrada=0
            UNION ALL SELECT 1 FROM maquinas_pedidas WHERE tipo='despliegue' AND valor=?1 AND cerrada=0 AND (limite IS NULL OR limite>?2)")?
        .exists(params![id, c.ahora])?;
    Ok(en_uso.then(|| "Tiene un examen o una entrega sin terminar.".into()))
}

/// Lo que se haría ahora mismo.
struct Analisis {
    pasos: Vec<Paso>,
    saltados: Vec<Salto>,
    bajas: usize,
    pasan: usize,
    ya_de_baja: usize,
    despliegues: usize,
    equipos: Vec<Equipo>,
}

fn miembros(bd: &Connection, plan: &Plan) -> Result<Vec<(i64, usize)>, Error> {
    let mut res = Vec::new();
    let mut s =
        bd.prepare("SELECT id FROM personas WHERE categoria||'/'||grupo=? ORDER BY nombre")?;
    for (n, g) in plan.grupos.iter().enumerate() {
        for id in s.query_map([&g.clave], |r| r.get(0))? {
            res.push((id?, n));
        }
    }
    Ok(res)
}

fn analizar(c: &Contexto<'_>, plan: &Plan, gente: &[(i64, usize)]) -> Result<Analisis, Error> {
    let bd = c.bd;
    let mut a = Analisis {
        pasos: vec![],
        saltados: vec![],
        bajas: 0,
        pasan: 0,
        ya_de_baja: 0,
        despliegues: 0,
        equipos: vec![],
    };
    let cerradas = cerradas(c, plan, gente)?;
    let mut tirados = BTreeSet::new();
    if plan.despliegues {
        let lista = bd
            .prepare("SELECT id,nombre FROM despliegues WHERE borrando=0 ORDER BY nombre")?
            .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for (id, nombre) in lista {
            let toca = bd
                .prepare("SELECT con,valor FROM despliegue_para WHERE despliegue=? AND con<>'sin'")?
                .query_map([&id], |r| {
                    Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?
                .iter()
                .any(|(con, v)| {
                    if con == "grupo" {
                        plan.grupos.iter().any(|g| g.clave == *v && g.escritorios)
                    } else {
                        v.parse().is_ok_and(|n| cerradas.contains(&n))
                    }
                });
            if !toca {
                continue;
            }
            match pega_despliegue(c, &id, plan, &cerradas)? {
                Some(motivo) => a.saltados.push(Salto {
                    que: "Despliegue".into(),
                    nombre,
                    motivo,
                }),
                None => {
                    a.despliegues += 1;
                    a.equipos.extend(equipos(bd, "e.despliegue=?", &id)?);
                    a.pasos.push(Paso::Despliegue(id.clone()));
                    tirados.insert(id);
                }
            }
        }
    }
    let mut sueltos = vec![];
    let mut cuentas = vec![];
    for &(id, n) in gente {
        let g = &plan.grupos[n];
        let (nombre, activa): (String, bool) = bd
            .query_row("SELECT nombre,activa FROM personas WHERE id=?", [id], |r| {
                Ok((r.get(0)?, r.get(1)?))
            })
            .optional()?
            .unwrap_or_else(|| ("Una cuenta".into(), false));
        if let Some(motivo) = pega_persona(c, id, plan, g)? {
            a.saltados.push(Salto {
                que: "Cuenta".into(),
                nombre,
                motivo,
            });
            continue;
        }
        if g.escritorios {
            for e in equipos(bd, "e.dueno=?", &id)? {
                if e.despliegue.as_ref().is_some_and(|d| tirados.contains(d)) {
                    continue;
                }
                match pega_escritorio(c, &e.id, &e.estado, &e.categoria)? {
                    Some(motivo) => a.saltados.push(Salto {
                        que: "Escritorio".into(),
                        nombre: format!("{} de {nombre}", e.nombre),
                        motivo,
                    }),
                    None => {
                        sueltos.push(Paso::Escritorio(e.id.clone()));
                        a.equipos.push(e);
                    }
                }
            }
        }
        match g.que.as_str() {
            "baja" if !activa => a.ya_de_baja += 1,
            "baja" => {
                a.bajas += 1;
                cuentas.push(Paso::Cuenta(id));
            }
            "pasa" => {
                a.pasan += 1;
                cuentas.push(Paso::Cuenta(id));
            }
            _ => {}
        }
    }
    // Las cuentas, al final: mientras queden cosas suyas por tirar siguen como estaban.
    a.pasos.extend(sueltos);
    a.pasos.extend(cuentas);
    Ok(a)
}

/// Lo que ocupan en disco: se libera cuando vence la papelera.
fn ocupan(c: &Contexto<'_>, l: &[Equipo]) -> Result<i64, Error> {
    let discos = c.motor.inventario()?;
    let mut s = c.bd.prepare(
        "SELECT volumen FROM escritorios WHERE id=?1 UNION SELECT disco2 FROM escritorios WHERE id=?1 UNION SELECT volumen FROM puntos WHERE escritorio=?1",
    )?;
    let mut n = 0;
    for e in l {
        for v in s.query_map([&e.id], |r| r.get::<_, Option<String>>(0))? {
            n += v?
                .and_then(|v| discos.get(&v))
                .map_or(0, |d| d.medida.ocupado);
        }
    }
    Ok(n)
}

fn vista(c: &Contexto<'_>) -> Result<Value, Error> {
    let bd = c.bd;
    let grupos = sesion::consultas::filas(
        bd,
        &format!(
            "SELECT p.categoria||'/'||p.grupo clave,p.grupo,c.nombre categoria,count(*) cuentas,sum(p.activa) activas,
             sum((SELECT count(*) FROM escritorios e WHERE e.dueno=p.id AND e.estado NOT IN {IDOS})) escritorios
             FROM personas p JOIN categorias c ON c.id=p.categoria WHERE p.rol='alumno' AND p.grupo<>''
             GROUP BY p.categoria,p.grupo ORDER BY c.nombre,p.grupo"
        ),
        [],
    )?;
    let guardado = leer(bd)?;
    let mut res =
        json!({"grupos":grupos,"copia":copia(c)?,"plan":null,"previa":null,"marcha":null});
    let Some(x) = guardado else { return Ok(res) };
    res["plan"] = serde_json::to_value(&x.plan)?;
    if let Some(m) = &x.marcha {
        res["marcha"] = json!({"empezado":m.empezado,"total":m.total,"quedan":m.cola.len(),"hecho":m.hecho,"saltados":m.saltados,
            "fin":m.fin,"sin_copia":m.sin_copia.is_some_and(|t| c.ahora - t < RECIENTE)});
    } else {
        let gente = miembros(bd, &x.plan)?;
        let a = analizar(c, &x.plan, &gente)?;
        let horas = a
            .equipos
            .iter()
            .map(|e| papelera::horas(bd, &e.categoria))
            .collect::<Result<Vec<_>, _>>()?;
        res["previa"] = json!({"bajas":a.bajas,"pasan":a.pasan,"ya_de_baja":a.ya_de_baja,"despliegues":a.despliegues,
            "escritorios":a.equipos.len(),"encendidos":a.equipos.iter().filter(|e| !matches!(e.estado.as_str(),"apagado"|"error")).count(),
            "bytes":ocupan(c,&a.equipos)?,"horas_min":horas.iter().min(),"horas_max":horas.iter().max(),"saltados":a.saltados,"pasos":a.pasos.len()});
    }
    Ok(res)
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    Ok(Cambio::json(StatusCode::OK, vista(c)?, None))
}
fn hecho(c: &Contexto<'_>, nota: Option<String>) -> Result<Cambio, Error> {
    Ok(Cambio::json(StatusCode::OK, vista(c)?, nota))
}
fn mal(m: &str) -> Result<Cambio, Error> {
    Ok(Cambio::fallo(StatusCode::BAD_REQUEST, m))
}
fn conflicto(m: &str) -> Result<Cambio, Error> {
    Ok(Cambio::fallo(StatusCode::CONFLICT, m))
}
fn empezado(x: &Option<Cierre>) -> bool {
    x.as_ref()
        .and_then(|x| x.marcha.as_ref())
        .is_some_and(|m| m.fin.is_none())
}

fn elegir(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if empezado(&leer(c.bd)?) {
        return conflicto("Hay un cierre empezado: termínalo o déjalo antes de elegir otra vez.");
    }
    let Some(lista) = c.datos["grupos"]
        .as_array()
        .filter(|l| (1..=200).contains(&l.len()))
    else {
        return mal("Elige al menos un grupo.");
    };
    let mut grupos: Vec<Grupo> = vec![];
    for x in lista {
        let Ok(mut g) = serde_json::from_value::<Grupo>(x.clone()) else {
            return mal("Revisa los grupos.");
        };
        let existe = c
            .bd
            .prepare("SELECT 1 FROM personas WHERE rol='alumno' AND grupo<>'' AND categoria||'/'||grupo=?")?
            .exists([&g.clave])?;
        if !existe
            || grupos.iter().any(|y| y.clave == g.clave)
            || !matches!(g.que.as_str(), "baja" | "pasa" | "queda")
        {
            return mal("Revisa los grupos.");
        }
        if g.que == "pasa" {
            g.nuevo = match claves::texto(x, "nuevo", "el grupo nuevo", 30) {
                Ok(t) => t,
                Err(e) => return mal(&e),
            };
            if g.clave.split_once('/').is_some_and(|(_, n)| n == g.nuevo) {
                return mal("El grupo nuevo tiene que ser distinto del actual.");
            }
        } else {
            g.nuevo.clear();
        }
        if g.que != "queda" || g.escritorios {
            grupos.push(g);
        }
    }
    if grupos.is_empty() {
        return mal("Con lo elegido no hay nada que hacer.");
    }
    let plan = Plan {
        grupos,
        despliegues: c.datos["despliegues"] == true,
    };
    guardar(c.bd, &Cierre { plan, marcha: None })?;
    hecho(c, Some("Prepara el cierre de curso".into()))
}

/// Sin una copia buena y reciente hace falta decirlo expresamente.
fn permiso(c: &Contexto<'_>, antes: Option<f64>) -> Result<Result<Option<f64>, Cambio>, Error> {
    if copia(c)?["buena"] == true {
        return Ok(Ok(None));
    }
    if c.datos["sin_copia"] == true {
        return Ok(Ok(Some(c.ahora)));
    }
    if antes.is_some_and(|t| c.ahora - t < RECIENTE) {
        return Ok(Ok(antes));
    }
    Ok(Err(Cambio::fallo(
        StatusCode::CONFLICT,
        "No hay una copia de seguridad buena y reciente. Haz una y compruébala, o confirma que quieres seguir sin ella.",
    )))
}

fn empezar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(mut x) = leer(c.bd)? else {
        return conflicto("Primero elige qué se cierra.");
    };
    if x.marcha.is_some() {
        return conflicto("Ese cierre ya está empezado.");
    }
    let sin_copia = match permiso(c, None)? {
        Ok(t) => t,
        Err(f) => return Ok(f),
    };
    let gente = miembros(c.bd, &x.plan)?;
    let a = analizar(c, &x.plan, &gente)?;
    if a.pasos.is_empty() {
        return conflicto("Con lo elegido no hay nada que hacer.");
    }
    x.marcha = Some(Marcha {
        empezado: c.ahora,
        sin_copia,
        gente,
        total: a.pasos.len(),
        cola: a.pasos,
        hecho: Cuenta::default(),
        saltados: a.saltados,
        fin: None,
    });
    guardar(c.bd, &x)?;
    let nota = if sin_copia.is_some() {
        "Empieza el cierre de curso sin una copia de seguridad buena y reciente"
    } else {
        "Empieza el cierre de curso"
    };
    hecho(c, Some(nota.into()))
}

/// Una tanda.
fn seguir(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(mut x) = leer(c.bd)? else {
        return conflicto("No hay ningún cierre empezado.");
    };
    let Some(mut m) = x.marcha.take().filter(|m| m.fin.is_none()) else {
        return conflicto("No hay ningún cierre empezado.");
    };
    m.sin_copia = match permiso(c, m.sin_copia)? {
        Ok(t) => t,
        Err(f) => return Ok(f),
    };
    let tanda: Vec<Paso> = m.cola.drain(..m.cola.len().min(TANDA)).collect();
    let mut ahora = Cuenta::default();
    let de: BTreeMap<i64, usize> = m.gente.iter().copied().collect();
    for paso in tanda {
        // Si uno falla, se deshace solo el suyo.
        c.bd.execute_batch("SAVEPOINT paso")?;
        match dar(c, &x.plan, &m.gente, &de, &paso, &mut ahora) {
            Ok(salto) => {
                c.bd.execute_batch("RELEASE paso")?;
                if let Some(s) = salto
                    && !m.saltados.contains(&s)
                {
                    m.saltados.push(s);
                }
            }
            Err(e) => {
                eprintln!("Cierre de curso: {e}");
                c.bd.execute_batch("ROLLBACK TO paso; RELEASE paso")?;
                m.saltados.push(Salto {
                    que: "Paso".into(),
                    nombre: "Uno de los pasos".into(),
                    motivo: "No se ha podido hacer. Al terminar, repite el cierre con ese grupo."
                        .into(),
                });
            }
        }
    }
    let h = &mut m.hecho;
    h.despliegues += ahora.despliegues;
    h.escritorios += ahora.escritorios;
    h.bajas += ahora.bajas;
    h.pasan += ahora.pasan;
    h.bytes += ahora.bytes;
    if m.cola.is_empty() {
        m.fin = Some(c.ahora);
    }
    x.marcha = Some(m);
    guardar(c.bd, &x)?;
    let mut nota = vec![];
    for (n, que) in [
        (ahora.despliegues, "despliegues eliminados"),
        (ahora.escritorios, "escritorios a la papelera"),
        (ahora.bajas, "cuentas de baja"),
        (ahora.pasan, "cuentas cambiadas de grupo"),
    ] {
        if n > 0 {
            nota.push(format!("{n} {que}"));
        }
    }
    let nota = (!nota.is_empty()).then(|| format!("Cierre de curso: {}", nota.join(", ")));
    hecho(c, nota)
}

/// Lo que otra parte del portal no deja hacer, con su motivo.
fn o_por_que<T>(x: recursos::Res<T>) -> Result<Result<T, String>, Error> {
    match x {
        Ok(v) => Ok(Ok(v)),
        Err(recursos::Fallo::Aviso(_, m)) => Ok(Err(m)),
        Err(recursos::Fallo::Hecho(_)) => Ok(Err("El portal no lo permite ahora.".into())),
        Err(recursos::Fallo::Interno(e)) => Err(e),
    }
}

/// Un paso. Vuelve a mirarlo todo: entre una tanda y otra han podido cambiar las cosas.
fn dar(
    c: &mut Contexto<'_>,
    plan: &Plan,
    gente: &[(i64, usize)],
    de: &BTreeMap<i64, usize>,
    paso: &Paso,
    cuenta: &mut Cuenta,
) -> Result<Option<Salto>, Error> {
    let salto = |que: &str, nombre: String, motivo: String| {
        Ok(Some(Salto {
            que: que.into(),
            nombre,
            motivo,
        }))
    };
    match paso {
        Paso::Despliegue(id) => {
            let Some(nombre) =
                c.bd.query_row(
                    "SELECT nombre FROM despliegues WHERE id=? AND borrando=0",
                    [id],
                    |r| r.get::<_, String>(0),
                )
                .optional()?
            else {
                return Ok(None);
            };
            let cerradas = cerradas(c, plan, gente)?;
            if let Some(m) = pega_despliegue(c, id, plan, &cerradas)? {
                return salto("Despliegue", nombre, m);
            }
            let suyos = equipos(c.bd, "e.despliegue=?", id)?;
            let bytes = ocupan(c, &suyos)?;
            let camino = ["despliegues", id.as_str()];
            if let Err(m) = o_por_que(despliegues::borrar(&mut despliegues::con(
                c,
                &Value::Null,
                &camino,
            )))? {
                return salto("Despliegue", nombre, m);
            }
            cuenta.despliegues += 1;
            cuenta.escritorios += suyos.len();
            cuenta.bytes += bytes;
        }
        Paso::Escritorio(id) => {
            // Si ya no está, o se lo lleva su despliegue, no queda nada que hacer.
            let Some(e) = equipos(c.bd, "e.id=?", id)?.pop() else {
                return Ok(None);
            };
            if let Some(d) = &e.despliegue
                && c.bd
                    .prepare("SELECT 1 FROM despliegues WHERE id=? AND borrando=1")?
                    .exists([d])?
            {
                return Ok(None);
            }
            let Some(&n) = de.get(&e.dueno) else {
                return salto("Escritorio", e.nombre, "Ha cambiado de dueño.".into());
            };
            let motivo = match pega_persona(c, e.dueno, plan, &plan.grupos[n])? {
                Some(m) => Some(m),
                None => pega_escritorio(c, &e.id, &e.estado, &e.categoria)?,
            };
            if let Some(m) = motivo {
                return salto("Escritorio", e.nombre, m);
            }
            let bytes = ocupan(c, std::slice::from_ref(&e))?;
            escritorios::borrar(c, &e.id, &e.nombre, e.dueno, &e.categoria)?;
            cuenta.escritorios += 1;
            cuenta.bytes += bytes;
        }
        Paso::Cuenta(id) => {
            let Some(&n) = de.get(id) else {
                return Ok(None);
            };
            let g = &plan.grupos[n];
            let Some((nombre, activa)) =
                c.bd.query_row("SELECT nombre,activa FROM personas WHERE id=?", [id], |r| {
                    Ok((r.get::<_, String>(0)?, r.get::<_, bool>(1)?))
                })
                .optional()?
            else {
                return Ok(None);
            };
            if let Some(m) = pega_persona(c, *id, plan, g)? {
                return salto("Cuenta", nombre, m);
            }
            if g.que == "baja" && !activa {
                return Ok(None);
            }
            let orden = if g.que == "baja" {
                json!({"ids":[id],"accion":"desactivar"})
            } else {
                json!({"ids":[id],"accion":"grupo","valor":g.nuevo})
            };
            let r = bloque::aplicar(&mut despliegues::con(c, &orden, &[]))?;
            let r = match o_por_que(despliegues::pasa(r))? {
                Ok(r) => r,
                Err(m) => return salto("Cuenta", nombre, m),
            };
            if let Some(m) = r["fallos"][0]["error"].as_str() {
                return salto("Cuenta", nombre, m.into());
            }
            if g.que == "baja" {
                cuenta.bajas += 1;
            } else {
                cuenta.pasan += 1;
            }
        }
    }
    Ok(None)
}

fn descartar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let a_medias = empezado(&leer(c.bd)?);
    c.bd.execute("DELETE FROM ajustes WHERE clave='cierre'", [])?;
    hecho(
        c,
        a_medias.then(|| "Deja a medias el cierre de curso".into()),
    )
}

impl PortalSolo {
    /// Mira, con la base suelta, si la última copia sigue en su carpeta. Lo que mande el navegador ahí no cuenta.
    pub(super) fn con_copia(&self, datos: Option<Value>) -> Option<Value> {
        let mut d = datos?;
        let nombre = self
            .estado()
            .ok()
            .and_then(|e| sesion::ajuste(&e.bd.0, "copias_ultima").ok())
            .and_then(|u| u["copia"].as_str().map(str::to_owned))
            .filter(|n| self.hay_copia(n));
        d["_copia"] = json!(nombre);
        Some(d)
    }
}
