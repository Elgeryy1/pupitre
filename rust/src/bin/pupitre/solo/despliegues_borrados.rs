//! Un despliegue borrado se puede recuperar entero mientras dure la papelera.
//! Sus escritorios van a la papelera como siempre, con su disco y su cuota. Aquí solo se guarda lo que entonces se borra
//! al momento (a quién iba, qué tenía cada persona, codocentes y horarios) y se vuelve a poner con los mismos números:
//! así las tareas, las prácticas y los enlaces del aula virtual vuelven a encontrarlo. Todo cabe en una transacción.
use super::*;
use chrono::{Local, NaiveTime};
use personas::conflicto;
use pupitre::permisos::grupos_de;
use recursos::{Fallo, Res, resolver};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;
use std::collections::BTreeSet;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["despliegues-borrados"]) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(ver(c)))
        }
        (&Method::POST, ["despliegues-borrados", i, "recuperar"]) if !i.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(recuperar(c)))
        }
        (&Method::DELETE, ["despliegues-borrados", i]) if !i.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(tirar_del_todo(c)))
        }
        _ => return None,
    })
}

/// Justo antes de eliminarlo. Sin papelera en ninguna de sus categorías no se guarda nada.
pub(super) fn guardar(c: &Contexto<'_>, id: &str) -> Result<(), Error> {
    let bd = c.bd;
    let Some(d) = filas(bd, "SELECT * FROM despliegues WHERE id=?", [id])?.pop() else {
        return Ok(());
    };
    let escritorios = filas(
        bd,
        "SELECT e.id,e.dueno,e.pieza,e.nombre,p.nombre persona,p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno
        WHERE e.despliegue=? AND e.estado NOT IN('papelera','borrando','desechando') ORDER BY p.nombre,e.creado",
        [id],
    )?;
    let categoria = d["categoria"].as_str().unwrap_or_default();
    let mut horas = papelera::horas(bd, categoria)?;
    for e in &escritorios {
        horas = horas.max(papelera::horas(
            bd,
            e["categoria"].as_str().unwrap_or_default(),
        )?);
    }
    if horas == 0 {
        return Ok(());
    }
    let de = |sql: &str| filas(bd, sql, [id]);
    let datos = json!({
        "despliegue": d,
        "piezas": de("SELECT * FROM despliegue_piezas WHERE despliegue=? ORDER BY creado")?,
        "para": de("SELECT con,valor FROM despliegue_para WHERE despliegue=?")?,
        "codocentes": de("SELECT persona FROM codocentes WHERE despliegue=?")?,
        "ocultos": de("SELECT o.pieza,o.persona FROM despliegue_ocultos o JOIN despliegue_piezas z ON z.id=o.pieza WHERE z.despliegue=?")?,
        "horarios": de("SELECT * FROM horarios WHERE ambito='despliegue' AND objeto=?")?,
        "reservas": filas(bd,
            "SELECT count(*) n FROM reservas WHERE ambito='escritorio' AND fin>?2 AND objeto IN(SELECT id FROM escritorios WHERE despliegue=?1)",
            params![id, c.ahora])?[0]["n"],
        "redes": de("SELECT DISTINCT r.id,r.nombre FROM tarjetas t JOIN redes r ON r.id=t.red JOIN escritorios e ON e.id=t.escritorio WHERE e.despliegue=?")?,
        "recursos": de("SELECT DISTINCT r.id,r.nombre FROM usa u JOIN recursos r ON r.id=u.recurso JOIN escritorios e ON e.id=u.escritorio WHERE e.despliegue=?")?,
        "escritorios": escritorios,
    });
    bd.execute(
        "INSERT OR REPLACE INTO despliegues_borrados(id,nombre,dueno,categoria,quien,cuando,caduca,datos)
        VALUES(?1,?2,?3,?4,coalesce((SELECT nombre FROM personas WHERE id=?5),'El portal'),?6,?7,?8)",
        params![
            id,
            d["nombre"].as_str(),
            d["dueno"].as_i64(),
            categoria,
            c.persona.id,
            c.ahora,
            c.ahora + horas as f64 * 3600.,
            datos.to_string()
        ],
    )?;
    Ok(())
}

pub(super) fn caducar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    bd.execute("DELETE FROM despliegues_borrados WHERE caduca<=?", [ahora])?;
    Ok(())
}

struct Borrado {
    id: String,
    nombre: String,
    dueno: Option<i64>,
    categoria: String,
    quien: String,
    cuando: f64,
    caduca: f64,
    datos: Value,
}

fn lista(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
/// Un grupo existe si está dado de alta o queda alguien en él.
const HAY_GRUPO: &str = "SELECT 1 WHERE EXISTS(SELECT 1 FROM grupos WHERE categoria||'/'||nombre=?1)
    OR EXISTS(SELECT 1 FROM personas WHERE categoria||'/'||grupo=?1)
    OR EXISTS(SELECT 1 FROM secundarios s JOIN personas p ON p.id=s.persona WHERE p.categoria||'/'||s.grupo=?1)";

fn texto(v: &Value) -> &str {
    v.as_str().unwrap_or_default()
}
fn hay(bd: &Connection, sql: &str, args: impl rusqlite::Params) -> Result<bool, Error> {
    Ok(bd.prepare(sql)?.exists(args)?)
}

/// Si esa cuenta ya existía al eliminarlo. El número de una baja se puede volver a dar a otra persona.
fn estaba(bd: &Connection, persona: i64, cuando: f64) -> Result<bool, Error> {
    hay(
        bd,
        "SELECT 1 FROM personas WHERE id=? AND creado<=?",
        params![persona, cuando],
    )
}

/// Lo que se puede ver y recuperar: lo mismo que se podía eliminar. Los codocentes no.
fn puede(c: &Contexto<'_>, x: &Borrado) -> Result<bool, Error> {
    let p = c.persona;
    if p.rol == Rol::Admin {
        return Ok(true);
    }
    if p.rol != Rol::Alumno && x.dueno == Some(p.id) && estaba(c.bd, p.id, x.cuando)? {
        return Ok(true);
    }
    if p.rol != Rol::Gestor || x.categoria != p.categoria {
        return Ok(false);
    }
    for e in lista(&x.datos["escritorios"]) {
        if hay(
            c.bd,
            "SELECT 1 FROM personas WHERE id=? AND categoria<>?",
            params![e["dueno"].as_i64(), p.categoria],
        )? {
            return Ok(false);
        }
    }
    Ok(true)
}

fn guardados(c: &Contexto<'_>, uno: Option<&str>) -> Result<Vec<Borrado>, Error> {
    let filas =
        c.bd.prepare(
            "SELECT id,nombre,dueno,categoria,quien,cuando,caduca,datos FROM despliegues_borrados
            WHERE caduca>?1 AND (?2 IS NULL OR id=?2) ORDER BY cuando DESC",
        )?
        .query_map(params![c.ahora, uno], |r| {
            Ok((
                Borrado {
                    id: r.get(0)?,
                    nombre: r.get(1)?,
                    dueno: r.get(2)?,
                    categoria: r.get(3)?,
                    quien: r.get(4)?,
                    cuando: r.get(5)?,
                    caduca: r.get(6)?,
                    datos: Value::Null,
                },
                r.get::<_, String>(7)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut res = vec![];
    for (mut x, datos) in filas {
        x.datos = serde_json::from_str(&datos)?;
        if puede(c, &x)? {
            res.push(x);
        }
    }
    Ok(res)
}

/// Qué pasa si se recupera ahora. Es lo que se enseña antes de confirmar y lo que después se hace.
struct Plan {
    nombre: String,
    dueno: i64,
    categoria: String,
    /// Escritorios que salen de la papelera, o que ya habían salido, y vuelven a su sitio.
    vuelven: Vec<(String, String, Value)>,
    /// Siguen en la papelera, pero apuntados a su sitio: al recuperarlos sueltos, vuelven a él.
    esperan: Vec<(String, String)>,
    no: Vec<Value>,
    avisos: Vec<String>,
    bloqueo: Option<String>,
    /// Sus filas de la papelera.
    papelera: Vec<i64>,
}

fn plan(c: &mut Contexto<'_>, x: &Borrado) -> Result<Plan, Error> {
    let (bd, d) = (c.bd, &x.datos);
    let mut avisos = vec![];
    let dueno = x.dueno.filter(|i| {
        hay(
            bd,
            "SELECT 1 FROM personas WHERE id=? AND rol<>'alumno' AND creado<=?",
            params![i, x.cuando],
        )
        .unwrap_or(false)
    });
    if dueno.is_none() {
        avisos.push("Quien lo llevaba ya no puede llevarlo: pasará a ser tuyo.".into());
    }
    let dueno = dueno.unwrap_or(c.persona.id);
    let categoria = if hay(bd, "SELECT 1 FROM categorias WHERE id=?", [&x.categoria])? {
        x.categoria.clone()
    } else {
        avisos.push("Su categoría ya no existe: quedará en la tuya.".into());
        c.persona.categoria.clone()
    };

    let mut nombre = x.nombre.clone();
    for n in 1.. {
        if !hay(
            bd,
            "SELECT 1 FROM despliegues WHERE nombre=? AND id<>? AND (dueno=? OR categoria=?)",
            params![nombre, x.id, dueno, categoria],
        )? {
            break;
        }
        let base: String = x.nombre.chars().take(34).collect();
        nombre = match n {
            1 => format!("{base} (recuperado)"),
            _ => format!("{base} (recuperado {n})"),
        };
    }
    if nombre != x.nombre {
        avisos.push(format!(
            "Ya hay otro despliegue «{}»: volverá como «{nombre}».",
            x.nombre
        ));
    }

    let mut grupos = BTreeSet::new();
    let mut sueltas = BTreeSet::new();
    for q in lista(&d["para"]) {
        let (con, valor) = (texto(&q["con"]), texto(&q["valor"]));
        match con {
            "grupo" => {
                if hay(bd, HAY_GRUPO, [valor])? {
                    grupos.insert(valor.to_owned());
                } else {
                    avisos.push(format!(
                        "El grupo {} ya no existe: dejará de ir dirigido a él.",
                        valor.rsplit('/').next().unwrap_or(valor)
                    ));
                }
            }
            "persona" => {
                sueltas.insert(valor.parse::<i64>().unwrap_or(0));
            }
            _ => {}
        }
    }

    for z in lista(&d["piezas"]) {
        if !hay(
            bd,
            "SELECT 1 FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
            [texto(&z["plantilla"])],
        )? {
            avisos.push(format!(
                "La plantilla de «{}» está oculta o eliminada: no podrá dar escritorios nuevos.",
                texto(&z["nombre"])
            ));
        }
    }

    let (mut vuelven, mut esperan, mut no, mut papelera) = (vec![], vec![], vec![], vec![]);
    let mut bloqueo = hay(bd, "SELECT 1 FROM despliegues WHERE id=?", [&x.id])?
        .then(|| "Todavía se está eliminando. Espera unos segundos.".to_owned());
    for e in lista(&d["escritorios"]) {
        let (id, pieza) = (texto(&e["id"]), texto(&e["pieza"]));
        let quien = e["dueno"].as_i64().unwrap_or(0);
        let ficha = |extra: &str, v: String| json!({"persona":e["persona"],"escritorio":e["nombre"],extra:v});
        let fila = bd
            .query_row(
                "SELECT e.estado,e.dueno,e.despliegue IS NOT NULL,t.estado='papelera',x.id,x.caduca FROM escritorios e
                JOIN plantillas t ON t.id=e.plantilla LEFT JOIN papelera x ON x.tipo='escritorio' AND x.objeto=e.id WHERE e.id=?",
                [id],
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, i64>(1)?,
                        r.get::<_, bool>(2)?,
                        r.get::<_, bool>(3)?,
                        r.get::<_, Option<i64>>(4)?,
                        r.get::<_, Option<f64>>(5)?,
                    ))
                },
            )
            .optional()?;
        let Some((estado, ahora_de, desplegado, sin_plantilla, fila, caduca)) = fila else {
            no.push(ficha("motivo", "Ya se borró del todo.".into()));
            continue;
        };
        if ahora_de != quien {
            no.push(ficha(
                "motivo",
                "Ahora es de otra persona y se queda como está.".into(),
            ));
            continue;
        }
        let tirado = estado == "papelera";
        match estado.as_str() {
            "desechando" => {
                bloqueo =
                    Some("Todavía se está parando algún escritorio. Espera unos segundos.".into())
            }
            "borrando" => no.push(ficha("motivo", "Se está borrando del todo.".into())),
            "papelera" if caduca.is_none_or(|t| t <= c.ahora) => {
                no.push(ficha("motivo", "Se está borrando del todo.".into()))
            }
            "papelera" if sin_plantilla => {
                esperan.push((id.to_owned(), pieza.to_owned()));
                papelera.extend(fila);
                no.push(ficha(
                    "motivo",
                    "Su plantilla está en la papelera: sigue ahí. Recupera la plantilla y después este escritorio."
                        .into(),
                ));
            }
            _ if !tirado && desplegado => no.push(ficha(
                "motivo",
                "Ahora está en otro despliegue y se queda en él.".into(),
            )),
            _ => {
                if tirado {
                    papelera.extend(fila);
                }
                let mut aviso = vec![];
                if !tirado {
                    aviso.push("Ya se había recuperado suelto.");
                }
                if !hay(
                    bd,
                    "SELECT 1 FROM personas WHERE id=? AND activa=1",
                    [quien],
                )? {
                    aviso.push("Su cuenta está desactivada.");
                }
                if !sueltas.contains(&quien) && grupos_de(bd, quien)?.is_disjoint(&grupos) {
                    aviso.push("Ya no está entre quienes lo reciben, pero conserva su escritorio.");
                }
                vuelven.push((
                    id.to_owned(),
                    pieza.to_owned(),
                    ficha("aviso", aviso.join(" ")),
                ));
            }
        }
    }

    // Los topes son los de quien lo lleva, como al crearlo. Administración no tiene.
    if c.persona.rol != Rol::Admin && bloqueo.is_none() {
        let (rol, categoria_suya): (String, String) = bd.query_row(
            "SELECT rol,categoria FROM personas WHERE id=?",
            [dueno],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        let suya = Persona {
            id: dueno,
            rol: if rol == "admin" {
                Rol::Admin
            } else {
                Rol::Docente
            },
            categoria: categoria_suya,
        };
        let personas = lista(&d["escritorios"])
            .iter()
            .filter_map(|e| e["dueno"].as_i64())
            .collect::<BTreeSet<_>>();
        bloqueo = topes(c, &suya, vuelven.len() as i64, personas.len() as i64)?;
    }
    // Borrar una red de prácticas quita sus tarjetas, también a lo que espera en la papelera.
    for r in lista(&d["redes"]) {
        if !bd
            .prepare("SELECT 1 FROM redes WHERE id=?")?
            .exists([r["id"].as_i64()])?
        {
            avisos.push(format!(
                "La red «{}» ya no existe: los escritorios vuelven sin ella.",
                r["nombre"].as_str().unwrap_or_default()
            ));
        }
    }
    // Lo mismo con un recurso reservable que se haya eliminado.
    for r in lista(&d["recursos"]) {
        if !hay(bd, "SELECT 1 FROM recursos WHERE id=?", [texto(&r["id"])])? {
            avisos.push(format!(
                "El recurso «{}» ya no existe: los escritorios vuelven sin él.",
                texto(&r["nombre"])
            ));
        }
    }
    let vencidos: i64 = bd.query_row(
        "SELECT (SELECT count(*) FROM tareas WHERE despliegue=?1 AND estado='activa' AND recoge=1 AND cerrada=0 AND limite<=?2)
            +(SELECT count(*) FROM maquinas_pedidas WHERE tipo='despliegue' AND valor=?1 AND recoger=1 AND cerrada=0 AND limite<=?2)",
        params![x.id, c.ahora],
        |r| r.get(0),
    )?;
    if vencidos > 0 {
        avisos.push(
            "Venció algún plazo de entrega mientras estaba eliminado: se recogerá al recuperarlo."
                .into(),
        );
    }
    if !lista(&d["horarios"]).is_empty() {
        avisos.push("Sus horarios vuelven como estaban.".into());
    }
    if d["reservas"].as_i64().unwrap_or(0) > 0 {
        avisos.push("Las reservas que tenían sus escritorios se anularon y no vuelven.".into());
    }
    Ok(Plan {
        nombre,
        dueno,
        categoria,
        vuelven,
        esperan,
        no,
        avisos,
        bloqueo,
        papelera,
    })
}

/// El motivo por el que esa persona no puede tener otro despliegue así.
fn topes(
    c: &mut Contexto<'_>,
    suya: &Persona,
    escritorios: i64,
    personas: i64,
) -> Result<Option<String>, Error> {
    let mut aqui = despliegues::con(c, &Value::Null, &[]);
    aqui.persona = suya;
    let r = despliegues::cupo(&aqui).and_then(|()| {
        crear::reparto(&aqui, escritorios, personas)?
            .map_or(Ok(()), |f| despliegues::pasa(f).map(|_| ()))
    });
    // La negativa puede venir ya escrita: se lee su motivo.
    let r = match r {
        Err(Fallo::Hecho(f)) => despliegues::pasa(f).map(|_| ()),
        r => r,
    };
    match r {
        Err(Fallo::Aviso(_, m)) => Ok(Some(m)),
        Err(Fallo::Interno(e)) => Err(e),
        _ => Ok(None),
    }
}

fn ficha(x: &Borrado, p: &Plan) -> Value {
    let mut v = json!({"id":x.id,"nombre":x.nombre,"quien_nombre":x.quien,"cuando":x.cuando,"caduca":x.caduca,
        "vuelven":p.vuelven.iter().map(|q| q.2.clone()).collect::<Vec<_>>(),"no_vuelven":p.no,"avisos":p.avisos,"bloqueo":p.bloqueo,"papelera":p.papelera});
    // Si cambia algo de lo que se ha enseñado, hay que volver a mirarlo.
    let visto = json!([p.nombre, v["vuelven"], v["no_vuelven"], v["avisos"]]);
    v["huella"] = json!(sesion::sha256(&visto.to_string()));
    v
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut res = vec![];
    for x in guardados(c, None)? {
        res.push(ficha(&x, &plan(c, &x)?));
    }
    Ok(Cambio::json(StatusCode::OK, Value::Array(res), None))
}

fn ausente() -> Cambio {
    Cambio::fallo(StatusCode::NOT_FOUND, "Ese despliegue no existe.")
}

fn recuperar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[1];
    let Some(x) = guardados(c, Some(id))?.pop() else {
        // Repetirlo no hace nada, tampoco si se perdió la primera respuesta.
        let ya = sesion::consultas::gobierna_como(c.bd, c.persona, id, true)? == Some(true)
            && !hay(
                c.bd,
                "SELECT 1 FROM despliegues WHERE id=? AND borrando=1",
                [id],
            )?
            && !hay(c.bd, "SELECT 1 FROM despliegues_borrados WHERE id=?", [id])?;
        return Ok(if ya {
            Cambio::json(StatusCode::OK, json!({"ok":true,"ya":true}), None)
        } else {
            ausente()
        });
    };
    let p = plan(c, &x)?;
    if let Some(m) = &p.bloqueo {
        return Ok(conflicto(m));
    }
    if c.datos["visto"] != ficha(&x, &p)["huella"] {
        return Ok(conflicto(
            "Ha cambiado lo que se puede recuperar. Vuelve a mirarlo.",
        ));
    }
    poner(c, &x, &p)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"escritorios":p.vuelven.len()}),
        Some(format!(
            "Recupera el despliegue «{}» con {}",
            p.nombre,
            despliegues::plural(p.vuelven.len())
        )),
    ))
}

fn poner(c: &mut Contexto<'_>, x: &Borrado, p: &Plan) -> Result<(), Error> {
    let (bd, d, antes) = (c.bd, &x.datos, &x.datos["despliegue"]);
    // El de una clase preparada desde «Clase» es único: si ya hay otro, este vuelve como uno corriente.
    bd.execute(
        "INSERT INTO despliegues(id,nombre,detalle,dueno,categoria,visible,restaurable,creado,clase)
        VALUES(?1,?2,?3,?4,?5,?6,?7,?8,CASE WHEN EXISTS(SELECT 1 FROM despliegues WHERE clase=?9 AND dueno=?4) THEN NULL ELSE ?9 END)",
        params![
            x.id,
            p.nombre,
            texto(&antes["detalle"]),
            p.dueno,
            p.categoria,
            antes["visible"].as_i64(),
            antes["restaurable"].as_i64(),
            antes["creado"].as_f64(),
            antes["clase"].as_str()
        ],
    )?;
    for z in lista(&d["piezas"]) {
        bd.execute(
            "INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,datos,creado) VALUES(?,?,?,?,?,?,?,?,?)",
            params![
                texto(&z["id"]),
                x.id,
                texto(&z["nombre"]),
                texto(&z["plantilla"]),
                z["ram"].as_i64(),
                z["cpu"].as_i64(),
                texto(&z["red"]),
                texto(&z["datos"]),
                z["creado"].as_f64()
            ],
        )?;
    }
    for q in lista(&d["para"]) {
        let (con, valor) = (texto(&q["con"]), texto(&q["valor"]));
        let sigue = if con == "grupo" {
            hay(bd, HAY_GRUPO, [valor])?
        } else {
            hay(
                bd,
                "SELECT 1 FROM personas WHERE CAST(id AS TEXT)=? AND creado<=?",
                params![valor, x.cuando],
            )?
        };
        if sigue {
            bd.execute(
                "INSERT OR IGNORE INTO despliegue_para VALUES(?,?,?)",
                [x.id.as_str(), con, valor],
            )?;
        }
    }
    for q in lista(&d["codocentes"]) {
        bd.execute(
            "INSERT OR IGNORE INTO codocentes SELECT ?1,id FROM personas WHERE id=?2 AND id<>?3 AND rol<>'alumno' AND creado<=?4",
            params![x.id, q["persona"].as_i64(), p.dueno, x.cuando],
        )?;
    }
    for q in lista(&d["ocultos"]) {
        bd.execute(
            "INSERT OR IGNORE INTO despliegue_ocultos SELECT ?1,id FROM personas WHERE id=?2 AND creado<=?3",
            params![texto(&q["pieza"]), q["persona"].as_i64(), x.cuando],
        )?;
    }
    // Se apuntan como ya hechos a su última hora: recuperar no enciende ni para nada de golpe.
    let hoy = Local::now().naive_local();
    let hecho = |h: &str| {
        NaiveTime::parse_from_str(h, "%H:%M").map_or_else(
            |_| String::new(),
            |t| {
                let dia = hoy.date();
                let dia = if hoy.time() >= t {
                    dia
                } else {
                    dia.pred_opt().unwrap_or(dia)
                };
                dia.to_string()
            },
        )
    };
    // Los de antes pueden seguir ahí: se limpian solos, pero no al momento.
    bd.execute(
        "DELETE FROM horarios WHERE ambito='despliegue' AND objeto=?",
        [&x.id],
    )?;
    for h in lista(&d["horarios"]) {
        let (encender, apagar) = (texto(&h["encender"]), texto(&h["apagar"]));
        bd.execute(
            "INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,apagar,activo,hecho_encender,hecho_apagar,creado)
            VALUES(?1,coalesce((SELECT id FROM personas WHERE id=?2 AND creado<=?12),?3),'despliegue',?4,?5,?6,?7,?8,?9,?10,?11)",
            params![
                texto(&h["nombre"]),
                h["persona"].as_i64(),
                p.dueno,
                x.id,
                texto(&h["dias"]),
                encender,
                apagar,
                h["activo"].as_i64(),
                hecho(encender),
                hecho(apagar),
                h["creado"].as_f64(),
                x.cuando
            ],
        )?;
    }
    for (id, pieza) in &p.esperan {
        bd.execute(
            "UPDATE escritorios SET despliegue=?,pieza=? WHERE id=?",
            [&x.id, pieza, id],
        )?;
    }
    for (id, pieza, _) in &p.vuelven {
        bd.execute(
            "UPDATE escritorios SET despliegue=?,pieza=? WHERE id=?",
            [&x.id, pieza, id],
        )?;
        if bd.execute(
            "UPDATE escritorios SET estado='apagado',encendido=NULL,aviso='' WHERE id=? AND estado='papelera'",
            [id],
        )? == 1
        {
            bd.execute(
                "DELETE FROM papelera WHERE tipo='escritorio' AND objeto=?",
                [id],
            )?;
            enchufes::soltar(bd, id)?;
            // Recuperarlo cuenta como usarlo: si no, se avisaría enseguida.
            desuso::usado(bd, id, c.ahora)?;
        }
        // Lo que se quedó a medio corregir al irse el escritorio ya no es un error.
        bd.execute(
            "UPDATE practica_alumnos SET estado=iif(resultados IS NULL,'','hecha'),aviso='' WHERE escritorio=? AND estado='error' AND aviso='Su escritorio ya no está.'",
            [id],
        )?;
    }
    bd.execute("DELETE FROM despliegues_borrados WHERE id=?", [&x.id])?;
    Ok(())
}

/// «Borrar del todo»: también los escritorios suyos que sigan en la papelera.
fn tirar_del_todo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let Some(x) = guardados(c, Some(c.camino[1]))?.pop() else {
        return Ok(ausente());
    };
    let p = plan(c, &x)?;
    if hay(c.bd, "SELECT 1 FROM despliegues WHERE id=?", [&x.id])? {
        return Ok(conflicto(
            "Todavía se está eliminando. Espera unos segundos.",
        ));
    }
    for fila in &p.papelera {
        c.bd.execute("UPDATE papelera SET caduca=0 WHERE id=?", [fila])?;
    }
    c.bd.execute("DELETE FROM despliegues_borrados WHERE id=?", [&x.id])?;
    Ok(Cambio::bien(&format!(
        "Borra del todo el despliegue «{}»",
        x.nombre
    )))
}
