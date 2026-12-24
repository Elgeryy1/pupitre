//! Informe mensual para dirección: el resumen de un mes, sin nombres ni grupos que señalen a nadie.
//! La cuenta del uso es la de `uso.rs`. No guarda nada: sale de lo que el portal ya apunta.
use super::*;
use chrono::{Datelike, Local, Months, NaiveDate, TimeZone, Timelike};
use rusqlite::{OptionalExtension, params_from_iter};
use sesion::consultas::{conservar, parametros};
use std::collections::{BTreeMap, HashSet};

/// Menos personas que estas no se cuentan aparte: se las podría reconocer.
const MINIMO: usize = 5;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    (matches!(*m, Method::GET | Method::HEAD) && camino == ["informe"])
        .then(|| Ruta::nueva(Rol::Gestor, ver))
}

struct Tramo {
    persona: i64,
    grupo: (String, String),
    desde: f64,
    hasta: f64,
    ram: i64,
}

#[derive(Default)]
struct Grupo {
    segundos: f64,
    personas: HashSet<i64>,
}

fn medianoche(dia: NaiveDate) -> Result<i64, Error> {
    Ok(dia
        .and_hms_opt(0, 0, 0)
        .and_then(|t| Local.from_local_datetime(&t).earliest())
        .ok_or("Fecha no válida.")?
        .timestamp())
}

/// El mes pedido («2026-03») o, sin decirlo, el último completo. Nunca uno que no ha empezado.
fn mes(pedido: &str, ahora: f64) -> Option<NaiveDate> {
    let hoy = Local.timestamp_opt(ahora as i64, 0).single()?.date_naive();
    let este = hoy.with_day(1)?;
    if pedido.is_empty() {
        return este.checked_sub_months(Months::new(1));
    }
    let (a, m) = pedido.split_once('-')?;
    if a.len() != 4 || m.len() != 2 || !(a.bytes().chain(m.bytes())).all(|b| b.is_ascii_digit()) {
        return None;
    }
    let dia = NaiveDate::from_ymd_opt(a.parse().ok()?, m.parse().ok()?, 1)?;
    (dia <= este && dia.year() >= 2000).then_some(dia)
}

/// Los grupos que se pueden enseñar y el montón con el resto. El montón nunca junta menos de `MINIMO`
/// personas: si no, se averiguaría restando del total; se le suma el grupo más pequeño hasta llegar.
fn repartir(todos: BTreeMap<(String, String), Grupo>) -> Vec<Value> {
    let varias = todos.keys().map(|k| &k.0).collect::<HashSet<_>>().len() > 1;
    let (mut a_la_vista, mut resto): (Vec<_>, Vec<_>) = todos
        .into_iter()
        .partition(|(_, g)| g.personas.len() >= MINIMO);
    a_la_vista.sort_by_key(|(_, g)| (g.personas.len(), g.segundos as i64));
    let juntas = |l: &[((String, String), Grupo)]| {
        l.iter()
            .flat_map(|(_, g)| &g.personas)
            .collect::<HashSet<_>>()
            .len()
    };
    while !resto.is_empty() && juntas(&resto) < MINIMO && !a_la_vista.is_empty() {
        resto.push(a_la_vista.remove(0));
    }
    a_la_vista.sort_by(|a, b| b.1.segundos.total_cmp(&a.1.segundos));
    let mut res: Vec<Value> = a_la_vista
        .into_iter()
        .map(|((categoria, grupo), g)| {
            let grupo = if grupo.is_empty() {
                "Sin grupo".into()
            } else {
                grupo
            };
            let nombre = if varias {
                format!("{grupo} ({categoria})")
            } else {
                grupo
            };
            json!({"nombre":nombre,"segundos":g.segundos as i64,"personas":g.personas.len()})
        })
        .collect();
    if juntas(&resto) >= MINIMO {
        res.push(json!({"nombre":"Los demás grupos, juntos","segundos":resto.iter().map(|x| x.1.segundos).sum::<f64>() as i64,
            "personas":juntas(&resto),"juntos":true}));
    }
    res
}

/// Cuántos había a la vez y cuánta memoria pedían, y lo mismo por hora del día.
fn simultaneos(tramos: &[Tramo], limite: i64) -> Result<Value, Error> {
    let mut pasos = Vec::with_capacity(tramos.len() * 2);
    for t in tramos {
        pasos.extend([(t.desde, 1, t.ram), (t.hasta, -1, -t.ram)]);
    }
    // A la misma hora, una parada va antes que el siguiente arranque.
    pasos.sort_by(|a, b| a.0.total_cmp(&b.0).then(a.1.cmp(&b.1)));
    let (mut n, mut ram, mut pico, mut pico_ram, mut justo) = (0, 0, 0, 0, 0.);
    let mut horas = [(0f64, 0i64); 24]; // segundos sumados de todos los escritorios y el máximo
    let mut antes = 0.;
    for (cuando, dn, dram) in pasos {
        if n > 0 {
            if ram * 10 >= limite * 9 {
                justo += cuando - antes;
            }
            let mut a = antes;
            while a < cuando {
                let b = ((a / 900.).floor() * 900. + 900.).min(cuando);
                let h = Local
                    .timestamp_opt(a as i64, 0)
                    .single()
                    .ok_or("Fecha no válida.")?
                    .hour() as usize;
                horas[h].0 += n as f64 * (b - a);
                horas[h].1 = horas[h].1.max(n);
                a = b;
            }
        }
        antes = cuando;
        n += dn;
        ram += dram;
        pico = pico.max(n);
        pico_ram = pico_ram.max(ram);
    }
    Ok(
        json!({"pico":pico,"pico_ram":pico_ram,"segundos_justo":justo as i64,
        "horas":horas.iter().map(|(s, max)| json!({"segundos":*s as i64,"max":max})).collect::<Vec<_>>()}),
    )
}

fn tramos(c: &Contexto<'_>, desde: i64, hasta: i64, todo: bool) -> Result<Vec<Tramo>, Error> {
    let (donde, alcance) = if todo {
        ("1".into(), vec![])
    } else {
        c.persona.alcance("u")
    };
    let mut args: Vec<rusqlite::types::Value> = vec![c.ahora.into(), desde.into(), hasta.into()];
    args.extend(alcance);
    // Los parámetros van en orden: la hora para los que siguen abiertos, el mes y el alcance.
    let sql = format!(
        "SELECT u.id,u.categoria,u.grupo,u.desde,u.hasta,u.ram FROM
        (SELECT persona id,rol,categoria,grupo,ram,desde,CASE WHEN abierto=1 THEN ? ELSE hasta END hasta FROM usos) u
        WHERE u.hasta>? AND u.desde<? AND {donde}"
    );
    let mut consulta = c.bd.prepare(&sql)?;
    let filas = consulta.query_map(params_from_iter(args), |r| {
        Ok(Tramo {
            persona: r.get(0)?,
            grupo: (r.get(1)?, r.get(2)?),
            desde: r.get::<_, f64>(3)?.max(desde as f64),
            hasta: r.get::<_, f64>(4)?.min(hasta as f64),
            ram: r.get(5)?,
        })
    })?;
    Ok(filas.collect::<rusqlite::Result<_>>()?)
}

fn cuantas(tramos: &[Tramo]) -> usize {
    tramos
        .iter()
        .map(|t| t.persona)
        .collect::<HashSet<_>>()
        .len()
}

fn uno(c: &Contexto<'_>, sql: &str, args: impl rusqlite::Params) -> Result<i64, Error> {
    Ok(c.bd.query_row(sql, args, |r| r.get(0))?)
}

/// Lo que ha ido mal. Del portal solo se guarda un historial de las comprobaciones y de lo que ha vuelto a iniciar.
fn incidencias(c: &Contexto<'_>, desde: i64, hasta: i64) -> Result<Value, Error> {
    let comprobaciones = |resultado: &str| {
        uno(
            c,
            "SELECT count(*) FROM comprobaciones WHERE cuando>=? AND cuando<? AND resultado LIKE ?",
            params![desde, hasta, resultado],
        )
    };
    let mut st = c.bd.prepare(
        "SELECT clave FROM problemas WHERE bien IS NULL AND ?-desde>=espera ORDER BY nivel,desde,clave",
    )?;
    // Solo el tipo: el texto de un aviso puede nombrar escritorios o personas.
    let abiertos = st
        .query_map([c.ahora], |r| r.get::<_, String>(0))?
        .map(|clave| {
            clave.map(|k| match k.as_str() {
                "disco" | "disco_lleno" | "pausa" => "Falta sitio en el disco",
                "datos" => "Falta sitio donde se guardan las cuentas",
                "memoria" | "asignada" => "La memoria va justa",
                "temperatura" | "procesador" => "El equipo va muy cargado o caliente",
                "certificado" => "El certificado del portal caduca",
                "comprobacion" => "La comprobación diaria falla",
                "copia_fallo" | "copia_falta" | "copia_carpeta" | "copia_sitio" | "copia_nunca"
                | "copia_prueba" => "Las copias de seguridad necesitan atención",
                "error" => "Hay escritorios con un error",
                _ => "Otro aviso del servidor",
            })
        })
        .collect::<rusqlite::Result<std::collections::BTreeSet<_>>>()?;
    Ok(json!({
        "comprobaciones":comprobaciones("%")?,
        "falladas":comprobaciones("mal")?,
        "reinicios":uno(c,"SELECT count(*) FROM registro WHERE cuando>=? AND cuando<? AND quien='El portal' AND que LIKE 'Vuelve a iniciar %'",params![desde,hasta])?,
        "abiertos":abiertos,
    }))
}

/// Cómo están las copias hoy: no se guarda una lista de las de meses pasados.
fn copias(c: &Contexto<'_>) -> Result<Value, Error> {
    let u = sesion::ajuste(c.bd, "copias_ultima")?;
    let nombre = u["copia"].as_str().unwrap_or_default();
    let comprobada = sesion::ajuste(c.bd, "copias_comprobadas")?[nombre]["mal"] == 0;
    let prueba: Option<(f64, String)> = c
        .bd
        .query_row(
            "SELECT cuando,resultado FROM comprobaciones WHERE que='copia' AND resultado<>'luego' ORDER BY cuando DESC LIMIT 1",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let ok = u["ok"] == true;
    Ok(
        json!({"cuando":u["cuando"],"ok":ok,"completa":ok && u["saltados"].as_u64().unwrap_or(0) == 0,
        "comprobada":ok && comprobada,"probada":prueba.map(|(cuando, r)| json!({"cuando":cuando,"bien":r=="bien"}))}),
    )
}

/// Lo que merece decidirse, cada cosa con el dato del que sale.
fn conviene(c: &Contexto<'_>, sitio: &Value, inc: &Value, cop: &Value) -> Vec<Value> {
    let mut res = vec![];
    let mut di = |que: &str, porque: String| res.push(json!({"que":que,"porque":porque}));
    let gb = |m: i64| {
        let t = format!("{:.1}", m as f64 / 1024.);
        format!("{} GB", t.trim_end_matches(".0").replace('.', ","))
    };
    if let (Some(pico), Some(limite)) = (sitio["pico_ram"].as_i64(), sitio["limite"].as_i64())
        && pico * 10 >= limite * 9
    {
        di(
            "Repartir las clases en otras horas o ampliar la memoria del servidor.",
            format!(
                "En el momento de más uso se pidieron {} de los {} que hay para escritorios.",
                gb(pico),
                gb(limite)
            ),
        );
    }
    let vieja = cop["cuando"]
        .as_f64()
        .is_none_or(|t| c.ahora - t > 7. * 86400.);
    if vieja || cop["completa"] != true {
        di(
            "Asegurar que se hacen copias de seguridad.",
            if cop["cuando"].is_null() {
                "No hay ninguna copia hecha.".into()
            } else if cop["ok"] != true {
                "La última copia falló.".into()
            } else if vieja {
                "La última copia es de hace más de una semana.".into()
            } else {
                "A la última copia le faltan discos.".into()
            },
        );
    } else if cop["probada"]["bien"] == false {
        di(
            "Revisar las copias de seguridad.",
            "La última vez que se probó a recuperar una, no sirvió.".into(),
        );
    }
    if inc["falladas"].as_i64().unwrap_or(0) > 0
        || inc["abiertos"].as_array().is_some_and(|a| !a.is_empty())
    {
        di(
            "Pedir a quien administra el servidor que revise los avisos.",
            "Hay comprobaciones falladas este mes o avisos sin resolver hoy.".into(),
        );
    }
    res
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let q = parametros(c.uri).unwrap_or_default();
    let Some(dia) = mes(
        q.get("mes").map(String::as_str).unwrap_or_default(),
        c.ahora,
    ) else {
        return Ok(personas::mal("Revisa el mes."));
    };
    let desde = medianoche(dia)?;
    let fin = medianoche(
        dia.checked_add_months(Months::new(1))
            .ok_or("Fecha no válida.")?,
    )?;
    let hasta = fin.min(c.ahora as i64).max(desde);
    let dias = ((hasta - desde) as f64 / 86400.).ceil() as i64;

    let mut faltan = vec![];
    if fin as f64 > c.ahora {
        faltan.push("El mes no ha terminado: solo llega hasta hoy.".to_owned());
    }
    let fecha = |t: f64| {
        Local
            .timestamp_opt(t as i64, 0)
            .single()
            .map(|d| d.format("%d/%m/%Y").to_string())
            .unwrap_or_default()
    };
    let primero: Option<f64> =
        c.bd.query_row("SELECT min(desde) FROM usos", [], |r| r.get(0))?;
    match primero {
        None => faltan.push("El portal no tiene apuntado ningún uso.".into()),
        Some(t) if t >= (desde + 86400) as f64 => faltan.push(format!(
            "Los apuntes de uso empiezan el {}: de antes no hay datos.",
            fecha(t)
        )),
        _ => {}
    }
    let guarda = conservar(c.bd)?["uso"].as_i64().unwrap_or(365);
    if (desde as f64) < c.ahora - guarda as f64 * 86400. {
        faltan.push(format!(
            "Los apuntes de uso se guardan {guarda} días: parte de este mes ya se ha borrado."
        ));
    }

    let mios = tramos(c, desde, hasta, false)?;
    let personas = cuantas(&mios);
    let limite = encendido::memoria()?;
    let (uso, grupos, horas) = if personas >= MINIMO {
        let mut grupos: BTreeMap<(String, String), Grupo> = BTreeMap::new();
        let mut activos = HashSet::new();
        for t in &mios {
            let g = grupos.entry(t.grupo.clone()).or_default();
            g.segundos += t.hasta - t.desde;
            g.personas.insert(t.persona);
            activos.insert(((t.desde as i64 - desde) / 86400).min(dias - 1));
        }
        let x = simultaneos(&mios, limite)?;
        (
            json!({"segundos":mios.iter().map(|t| t.hasta - t.desde).sum::<f64>() as i64,"personas":personas,
                "arranques":mios.len(),"dias_con_uso":activos.len(),"pico":x["pico"]}),
            repartir(grupos),
            x["horas"].clone(),
        )
    } else {
        (Value::Null, vec![], Value::Null)
    };
    // La memoria es de todo el servidor, aunque quien mira solo lleve una parte. Son cifras sin nadie detrás.
    let todos = tramos(c, desde, hasta, true)?;
    let sitio = if cuantas(&todos) >= MINIMO {
        let x = simultaneos(&todos, limite)?;
        json!({"pico":x["pico"],"pico_ram":x["pico_ram"],"segundos_justo":x["segundos_justo"],"limite":limite})
    } else {
        Value::Null
    };
    let inc = incidencias(c, desde, fin)?;
    let cop = copias(c)?;
    let que = conviene(c, &sitio, &inc, &cop);
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"mes":dia.format("%Y-%m").to_string(),"este":Local.timestamp_opt(c.ahora as i64,0).single().map(|d| d.format("%Y-%m").to_string()),
            "hoy":c.ahora,"dias":dias,"faltan":faltan,"minimo":MINIMO,"ambito":if c.persona.rol == Rol::Admin {""} else {&c.persona.categoria},
            "poco":personas < MINIMO && personas > 0,"uso":uso,"grupos":grupos,"horas":horas,"sitio":sitio,"incidencias":inc,"copias":cop,"conviene":que}),
        None,
    ))
}
