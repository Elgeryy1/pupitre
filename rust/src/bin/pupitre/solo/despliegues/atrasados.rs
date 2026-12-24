//! «Pasar a la versión nueva»: solo los escritorios que van con una versión vieja de su plantilla.
//! Es restaurarlos uno a uno, así que un corte a mitad se retoma como cualquier restauración.
use super::*;

struct Atrasado {
    id: String,
    persona: i64,
    nombre: String,
    escritorio: String,
    version: i64,
    nueva: i64,
    /// Cuándo se usó por última vez desde que se preparó. 0: nunca.
    tocado: f64,
    /// Horas que dura lo que se quita como punto de recuperación. 0: se borra.
    horas: u64,
    /// Ya tiene dos puntos como el que se va a hacer: se va el más antiguo.
    suelta: bool,
    salta: Option<String>,
}

fn mirar(c: &Contexto<'_>, x: &Despliegue) -> Res<Vec<Atrasado>> {
    let filas = c
        .bd
        .prepare(&format!(
            "SELECT e.id,e.estado,p.id,p.nombre,e.nombre,e.version,t.version,
                CAST(coalesce(e.tocado,0) AS REAL),p.categoria,
                (SELECT count(*) FROM puntos WHERE escritorio=e.id AND tipo='red')
            FROM escritorios e JOIN personas p ON p.id=e.dueno JOIN plantillas t ON t.id=e.plantilla
            WHERE e.despliegue=? AND e.estado NOT IN{QUIETO} AND t.estado='lista' AND e.version<t.version
                AND coalesce(e.edita,'')='' ORDER BY p.nombre,e.creado"
        ))?
        .query_map([&x.id], |r| {
            let a = Atrasado {
                id: r.get(0)?,
                persona: r.get(2)?,
                nombre: r.get(3)?,
                escritorio: r.get(4)?,
                version: r.get(5)?,
                nueva: r.get(6)?,
                tocado: r.get(7)?,
                horas: 0,
                suelta: false,
                salta: None,
            };
            Ok((a, r.get(1)?, r.get(8)?, r.get(9)?))
        })?
        .collect::<rusqlite::Result<Vec<(Atrasado, String, String, i64)>>>()?;
    let mut res = vec![];
    for (mut a, estado, categoria, redes) in filas {
        a.horas = papelera::horas(c.bd, &categoria)?;
        a.suelta = a.tocado != 0. && a.horas > 0 && redes >= 2;
        a.salta = match libre(c, &a.id) {
            Err(Fallo::Aviso(_, m)) => Some(m),
            Err(e) => return Err(e),
            Ok(()) if !matches!(estado.as_str(), "apagado" | "error") => {
                Some("Está encendido. Páralo antes.".into())
            }
            Ok(()) => encendido::entregandose(c.bd, &a.id)?
                .map(|_| "Se está guardando para una entrega.".into()),
        };
        res.push(a);
    }
    Ok(res)
}

pub(super) fn atrasados(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let lista = mirar(c, x)?;
    if c.datos["ver"] == true {
        let l = lista
            .iter()
            .map(|a| {
                json!({"id":a.id,"persona":a.persona,"nombre":a.nombre,"escritorio":a.escritorio,
                    "version":a.version,"nueva":a.nueva,"tocado":a.tocado,"horas":a.horas,
                    "suelta":a.suelta,"salta":a.salta})
            })
            .collect::<Vec<_>>();
        return Ok((None, json!({"atrasados":l})));
    }
    // Solo los que se han visto, y tal como se vieron.
    let Some(vistos) = c.datos["escritorios"].as_array() else {
        return mal("Mira antes qué se va a perder.");
    };
    let vistos = vistos
        .iter()
        .filter_map(|v| Some((v["id"].as_str()?, v["tocado"].as_f64()?)))
        .collect::<BTreeMap<_, _>>();
    let (mut hechos, mut fallos) = (0, vec![]);
    for a in lista {
        let Some(tocado) = vistos.get(a.id.as_str()) else {
            continue;
        };
        let motivo = a.salta.or_else(|| {
            ((a.tocado - tocado).abs() > 0.001)
                .then(|| "Se ha usado mientras lo mirabas. Vuelve a mirarlo.".into())
        });
        let r = match motivo {
            Some(m) => no(StatusCode::CONFLICT, &m),
            None => restaurar(c, &a.id),
        };
        match r {
            Ok(()) => hechos += 1,
            Err(Fallo::Aviso(_, m)) => fallos.push(format!("{}: {m}", a.nombre)),
            Err(e) => return Err(e),
        }
    }
    Ok((
        (hechos > 0).then(|| format!("pasa {} a la versión nueva", plural(hechos))),
        json!({"hechos":hechos,"fallos":fallos}),
    ))
}
