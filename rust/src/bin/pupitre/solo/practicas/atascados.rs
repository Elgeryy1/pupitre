//! «Atascados en este paso»: a quién conviene acercarse. Solo mira lo que ya dicen las comprobaciones: no comprueba
//! nada por su cuenta, no puntúa y no lo ve el alumnado.
use super::repartos::{el_reparto, personas};
use super::*;

/// Lo que se sabe tras una comprobación. El reloj solo vuelve a cero al cambiar de criterio o al tener hecho uno más:
/// lo que no se ha podido comprobar no cuenta.
pub(super) fn apuntar(
    bd: &Connection,
    k: &fondo::Clave,
    resultados: &[Value],
    ahora: f64,
) -> Result<(), Error> {
    let sabe: Vec<_> = resultados
        .iter()
        .filter(|r| r["pasa"].is_boolean())
        .collect();
    let sql = "SELECT criterios FROM practica_repartos WHERE id=?";
    let Some(x) = uno(bd, sql, [&k.0])? else {
        return Ok(());
    };
    if sabe.is_empty() {
        return Ok(());
    }
    let sql = "SELECT * FROM practica_avances WHERE reparto=? AND persona=?";
    let antes = uno(bd, sql, params![k.0, k.1])?;
    let mut hechos = match &antes {
        Some(a) => leido(&a["hechos"])?,
        None => json!({}),
    };
    let cuantos = |h: &Value| {
        h.as_object()
            .map_or(0, |o| o.values().filter(|v| **v == true).count())
    };
    let llevaba = cuantos(&hechos);
    for r in sabe {
        hechos[t(r, "id")] = r["pasa"].clone();
    }
    let criterios = varios(&x["criterios"])?;
    // El primero que se ha visto sin hacer. Los que no se han comprobado nunca no se sabe cómo están.
    let criterio = criterios
        .iter()
        .map(|c| t(c, "id"))
        .find(|id| hechos[*id] == false)
        .unwrap_or("");
    let desde = antes
        .as_ref()
        .filter(|a| t(a, "criterio") == criterio && cuantos(&hechos) <= llevaba)
        .and_then(|a| a["desde"].as_f64())
        .unwrap_or(ahora);
    bd.execute(
        "INSERT INTO practica_avances(reparto,persona,criterio,hechos,desde,visto) VALUES(?,?,?,?,?,?)
         ON CONFLICT(reparto,persona) DO UPDATE SET criterio=excluded.criterio, hechos=excluded.hechos, desde=excluded.desde, visto=excluded.visto",
        params![k.0, k.1, criterio, volcar(&hechos, Modo::Guardar), desde, ahora],
    )?;
    Ok(())
}

pub(super) fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    let ayuda: HashSet<_> = filas(
        c.bd,
        "SELECT persona FROM ayudas WHERE atendida IS NULL",
        [],
    )?
    .iter()
    .filter_map(|f| f["persona"].as_i64())
    .collect();
    let avances: HashMap<_, _> = filas(
        c.bd,
        "SELECT * FROM practica_avances WHERE reparto=?",
        [r.id()],
    )?
    .into_iter()
    .map(|f| (f["persona"].as_i64(), f))
    .collect();
    let minutos = |desde: f64| ((c.ahora - desde).max(0.) / 60.) as i64;
    let (mut atascados, mut parados, mut sin_comprobar, mut terminados) =
        (vec![], vec![], vec![], 0);
    for p in personas(c.bd, &r.x)? {
        let a = avances.get(&p["persona"].as_i64());
        let ayuda = p["persona"].as_i64().is_some_and(|i| ayuda.contains(&i));
        let mut y = solo(&p, &["persona", "nombre", "grupo"]);
        junta(
            &mut y,
            json!({"escritorio":p["maquina"],"ayuda":ayuda,"punto":null}),
        );
        if let Some(a) = a {
            let n = r
                .criterios
                .iter()
                .position(|x| t(x, "id") == t(a, "criterio"));
            if let Some(n) = n {
                y["punto"] = json!({"n":n + 1,"texto":r.criterios[n]["texto"]});
                y["lleva"] = json!(minutos(a["desde"].as_f64().unwrap_or(c.ahora)));
            }
            y["visto"] = json!(minutos(a["visto"].as_f64().unwrap_or(c.ahora)));
        }
        if a.is_some() && y["punto"].is_null() {
            // Sin nada pendiente de lo comprobado. Si pide ayuda, que no se pierda.
            terminados += 1;
            if ayuda {
                sin_comprobar.push(y);
            }
        } else if p["maquina_estado"] != "listo" {
            parados.push(y);
        } else if a.is_some() {
            atascados.push(y);
        } else {
            sin_comprobar.push(y);
        }
    }
    atascados.sort_by_key(|x| -x["lleva"].as_i64().unwrap_or(0));
    let res = json!({"titulo":r.x["titulo"],"atascados":atascados,"parados":parados,
        "sin_comprobar":sin_comprobar,"terminados":terminados});
    Ok(Cambio::json(StatusCode::OK, res, None))
}
