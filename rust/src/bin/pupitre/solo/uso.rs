use super::*;
use chrono::{Local, TimeZone};
use rusqlite::{params_from_iter, types::Value as Dato};
use sesion::consultas::{adjunto_csv, conservar, fecha_csv, fechas, filas, parametros};
use std::collections::HashSet;

fn csv(por: &str, lista: &[Value]) -> Result<Cambio, Error> {
    let mut datos = Vec::new();
    for x in lista {
        let horas = x["segundos"].as_f64().ok_or("Falta la duración.")? / 3600.;
        datos.push(vec![
            x["nombre"].as_str().map(str::to_owned),
            x["detalle"].as_str().map(str::to_owned),
            Some(format!("{horas:.2}").replace('.', ",")),
            Some(x["veces"].to_string()),
            Some(x["personas"].to_string()),
            fecha_csv(&x["ultimo"])?,
        ]);
    }
    let cab = [
        por,
        "detalle",
        "horas",
        "arranques",
        "personas",
        "ultimo_uso",
    ];
    Ok(Cambio {
        respuesta: adjunto_csv("uso", &cab, &datos)?,
        registro: None,
    })
}

pub(super) fn consultar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(q) = parametros(c.uri) else {
        return Ok(personas::mal("Revisa la consulta."));
    };
    let campo = |k: &str| q.get(k).map(String::as_str).unwrap_or_default();
    let Some((desde, hasta)) = fechas(campo("desde"), campo("hasta"), 30, 370) else {
        return Ok(personas::mal("Revisa las fechas."));
    };
    let por = q.get("por").map(String::as_str).unwrap_or("persona");
    let (clave, nombre, detalle) = match por {
        "persona" => ("u.id", "u.nombre", "u.usuario"),
        "grupo" => ("u.categoria||'/'||u.grupo", "u.grupo", "u.categoria"),
        "escritorio" => ("u.escritorio", "u.titulo", "u.nombre"),
        _ => return Ok(personas::mal("Revisa la consulta.")),
    };
    let (donde, alcance) = c.persona.alcance("u");
    let mut base = format!(
        "FROM (SELECT persona id,escritorio,titulo,usuario,nombre,rol,grupo,categoria,desde,hasta FROM usos WHERE hasta>? AND desde<?) u WHERE {donde}"
    );
    let mut args = vec![Dato::Integer(desde), Dato::Integer(hasta)];
    args.extend(alcance);
    if !campo("grupo").is_empty() {
        base.push_str(" AND u.categoria||'/'||u.grupo=?");
        args.push(campo("grupo").to_owned().into());
    }
    c.bd.execute("UPDATE usos SET hasta=? WHERE abierto=1", [c.ahora])?;
    let sql=format!("SELECT {clave} clave,MAX({nombre}) nombre,MAX({detalle}) detalle,COUNT(*) veces,COUNT(DISTINCT u.id) personas,
        SUM(MIN(u.hasta,?)-MAX(u.desde,?)) segundos,MAX(u.hasta) ultimo {base} GROUP BY 1 ORDER BY segundos DESC LIMIT 1000");
    let totales = [Dato::Integer(hasta), Dato::Integer(desde)];
    let lista = filas(c.bd, &sql, params_from_iter(totales.iter().chain(&args)))?;
    if !campo("csv").is_empty() {
        return csv(por, &lista);
    }
    // Las medianoches locales siguen el cambio de hora de cada fecha.
    let mut dia = Local
        .timestamp_opt(desde, 0)
        .single()
        .ok_or("Fecha no válida.")?
        .date_naive();
    let mut cortes = vec![desde as f64];
    let mut fechas = vec![];
    while *cortes.last().ok_or("Falta la fecha.")? < hasta as f64 {
        fechas.push(dia.to_string());
        dia = dia.succ_opt().ok_or("Fecha no válida.")?;
        let fin = dia
            .and_hms_opt(0, 0, 0)
            .and_then(|t| Local.from_local_datetime(&t).earliest())
            .ok_or("Fecha no válida.")?;
        cortes.push(fin.timestamp() as f64);
    }
    let mut dias = vec![0.; fechas.len()];
    let mut personas = HashSet::new();
    let mut pasos = Vec::new();
    let mut consulta =
        c.bd.prepare(&format!("SELECT u.id,u.desde,u.hasta {base}"))?;
    let mut tramos = consulta.query(params_from_iter(&args))?;
    while let Some(r) = tramos.next()? {
        personas.insert(r.get::<_, i64>(0)?);
        let a = r.get::<_, f64>(1)?.max(desde as f64);
        let b = r.get::<_, f64>(2)?.min(hasta as f64);
        pasos.extend([(a, 1), (b, -1)]);
        let mut i = cortes.partition_point(|t| *t <= a).saturating_sub(1);
        while i < dias.len() && cortes[i] < b {
            dias[i] += (b.min(cortes[i + 1]) - a.max(cortes[i])).max(0.);
            i += 1;
        }
    }
    // A la misma hora, una parada precede al siguiente arranque.
    pasos.sort_unstable_by(|(a, x), (b, y)| a.total_cmp(b).then(x.cmp(y)));
    let (mut pico, mut cuantos) = (0, 0);
    for (_, delta) in &pasos {
        cuantos += delta;
        pico = pico.max(cuantos)
    }
    let segundos = dias.iter().sum::<f64>().round_ties_even() as i64;
    let dias = fechas
        .into_iter()
        .zip(dias.into_iter().map(|n| n.round_ties_even() as i64))
        .collect::<Vec<_>>();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"filas":lista,"dias":dias,"segundos":segundos,"personas":personas.len(),"pico":pico,
        "arranques":pasos.len()/2,"conservar":conservar(c.bd)?}),
        None,
    ))
}
