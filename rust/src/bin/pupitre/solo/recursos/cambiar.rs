//! Cambiar una reserva sin anularla: una sola operación, y si algo no cabe se queda como estaba.
use super::*;
use chrono::{Local, TimeZone, Timelike};

const IGUAL: &str = " La reserva sigue como estaba.";

/// La reserva de la ruta, solo si quien pregunta la puede gestionar.
fn suya(c: &Contexto<'_>) -> Res<(Reserva, String)> {
    let n = c.camino[1].parse::<i64>().unwrap_or(-1);
    let x =
        c.bd.query_row(&format!("{CAMPOS} WHERE id=?"), [n], leer)
            .optional()?;
    match x {
        Some(x) if gobierna(c.bd, c.persona, &x)? => {
            let recurso =
                c.bd.query_row("SELECT recurso FROM reservas WHERE id=?", [n], |r| r.get(0))?;
            Ok((x, recurso))
        }
        _ => falta("Esa reserva no existe."),
    }
}

/// Lo que el calendario no dice y hace falta para cambiarla.
pub(super) fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, recurso) = suya(c)?;
    let ambito = if x.objeto.starts_with(reservas::DESPLIEGUE) {
        "despliegue"
    } else if x.grupo {
        "grupo"
    } else {
        "escritorio"
    };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"recurso":recurso,"ambito":ambito,"unidades":x.unidades}),
        None,
    ))
}

pub(super) fn cambiar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, recurso) = suya(c)?;
    match mover(c, x, &recurso) {
        Err(Fallo::Aviso(s, m)) if s != StatusCode::NOT_FOUND => Err(Fallo::Aviso(s, m + IGUAL)),
        r => r,
    }
}

/// El día y la hora de reloj de un instante, al minuto, que es como se escriben.
fn de_reloj(t: f64) -> Res<NaiveDateTime> {
    Local
        .timestamp_opt(t.floor() as i64, 0)
        .single()
        .and_then(|d| d.naive_local().with_second(0))
        .map_or_else(|| mal("Revisa el día y las horas."), Ok)
}

struct Nueva {
    antes: Reserva,
    inicio: f64,
    fin: f64,
    unidades: i64,
}

fn mover(c: &mut Contexto<'_>, x: Reserva, recurso: &str) -> Res<Cambio> {
    let (bd, p, d, ahora) = (c.bd, c.persona, c.datos, c.ahora);
    let r = buscar(bd, recurso, Some(p))?;
    if !r.activo {
        return conflicto("Ese recurso está desactivado.".into());
    }
    if x.fin <= ahora {
        return conflicto("Esa reserva ya ha terminado.".into());
    }
    // Quien la cambia dice lo que veía: así no se pisa lo que otra persona acaba de hacer.
    let visto = &d["visto"];
    let distinta = |k: &str, v: f64| visto[k].as_f64().is_some_and(|n| (n - v).abs() > 1.);
    if distinta("inicio", x.inicio) || distinta("fin", x.fin) {
        return conflicto("Alguien la ha cambiado mientras tanto. Mira cómo está ahora.".into());
    }
    let titulo = if vacio(&d["titulo"]) {
        x.titulo.clone()
    } else {
        claves::texto(d, "titulo", "el título", 60)?
    };
    let de_despliegue = x.objeto.strip_prefix(reservas::DESPLIEGUE);
    let unidades = if let Some(id) = de_despliegue {
        Some(gasto_despliegue(bd, &r, id)?)
    } else if x.grupo && !d["puestos"].is_null() {
        let puestos = entero(&d["puestos"], "el número de escritorios", 1, 500)?;
        let cada = if r.id == "memoria" {
            entero(&d["ram"], "la memoria", 256, 65536)?
        } else {
            1
        };
        Some(puestos * cada)
    } else {
        None
    };
    if x.grupo && de_despliegue.is_none() && x.persona == p.id && !p.lleva_grupo(bd, &x.objeto)? {
        return conflicto("Ya no llevas ese grupo.".into());
    }
    if let Some(id) = de_despliegue
        && x.persona == p.id
        && gobierna_como(bd, p, id, false)? != Some(true)
    {
        return conflicto("Ya no llevas ese despliegue.".into());
    }
    let i = momento(&d["fecha"], &d["desde"])?;
    let mut f = momento(&d["fecha"], &d["hasta"])?;
    if f <= i {
        f = f
            .checked_add_days(Days::new(1))
            .ok_or_else(|| "Revisa el día y las horas.".to_owned())?;
    }
    let salto = i.date() - de_reloj(x.inicio)?.date();
    let filas = if d["serie"] == true {
        bd.prepare(&format!(
            "{CAMPOS} WHERE serie=? AND fin>? AND inicio>=? ORDER BY inicio,id"
        ))?
        .query_map(params![x.serie, ahora, x.inicio], leer)?
        .collect::<rusqlite::Result<Vec<_>>>()?
    } else {
        vec![x]
    };
    let ids: HashSet<i64> = filas.iter().map(|y| y.id).collect();
    let regla = regla(bd, p)?;
    let norma = |k: &str| regla[k].as_i64().unwrap_or_default();
    let tope = Some(norma("duracion")).filter(|n| *n > 0).unwrap_or(10080);
    let cap = r.capacidad()?;
    let (mut nuevas, mut quitar, mut vistas) = (vec![], vec![], HashSet::new());
    for y in filas {
        let (era_i, era_f) = (de_reloj(y.inicio)?, de_reloj(y.fin)?);
        let ni = (era_i.date() + salto).and_time(i.time());
        let nf = ni + (f - i);
        // Si la hora de reloj no cambia, el instante tampoco: hay horas que se repiten.
        let a = if ni == era_i { y.inicio } else { instante(ni)? };
        let b = if nf == era_f { y.fin } else { instante(nf)? };
        let u = unidades.unwrap_or(y.unidades);
        if a == y.inicio && b == y.fin && u == y.unidades {
            nuevas.push(Nueva {
                inicio: a,
                fin: b,
                unidades: u,
                antes: y,
            });
            continue;
        }
        if y.inicio <= ahora {
            if a != y.inicio {
                return conflicto("Ya ha empezado: solo se puede cambiar cuándo termina.".into());
            }
            if b <= ahora {
                return mal("Esa hora de fin ya ha pasado. Para terminarla ahora, anúlala.");
            }
        } else if a != y.inicio {
            let espera = (a - ahora) / 60.;
            if espera < -5. {
                return mal("Esa hora ya ha pasado.");
            }
            let antelacion = norma("antelacion");
            if antelacion > 0 && espera < antelacion as f64 {
                return mal(&format!(
                    "Hay que reservar con {} de antelación.",
                    duracion(antelacion)
                ));
            }
            if espera > 366. * 1440. {
                return mal("Como mucho se reserva con un año de antelación.");
            }
        }
        // Acortar una que ya era más larga que el tope de quien la toca se permite.
        let minutos = (nf - ni).num_minutes();
        if minutos < 5 || minutos > tope && minutos > (era_f - era_i).num_minutes() {
            return mal(&format!(
                "Una reserva dura entre 5 minutos y {}.",
                duracion(tope)
            ));
        }
        if (a != y.inicio || b != y.fin) && b - a < 300. && minutos >= 5 {
            return mal(&format!(
                "El {} se adelanta la hora y ese rato no existe. Elige otras horas.",
                ni.format("%d/%m")
            ));
        }
        if u > cap {
            return conflicto(format!(
                "Pides {} y el servidor tiene {}.",
                cuanto(&r.id, u),
                cuanto(&r.id, cap)
            ));
        }
        let cuando = reservas::dia_hora(a)?;
        let ambito = if y.grupo { "grupo" } else { "escritorio" };
        let pisa = bd
            .prepare("SELECT id FROM reservas WHERE recurso=? AND ambito=? AND objeto=? AND fin>? AND inicio<?")?
            .query_map(params![r.id, ambito, y.objeto, a, b], |f| f.get::<_, i64>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?
            .into_iter()
            .any(|n| !ids.contains(&n));
        if pisa {
            return conflicto(format!("Ya hay una reserva para eso el {cuando}."));
        }
        // Lo ya pasado de una en curso no cuenta.
        let desde = a.max(ahora);
        let mut ocupado = ocupacion(bd, &r.id, desde, b)?;
        ocupado.retain(|o| !ids.contains(&o.id));
        let lleno = pico(&ocupado, desde);
        let Some(fuera) = apartar(ocupado, desde, u, cap, y.prioridad, ahora) else {
            return conflicto(format!(
                "No cabe el {cuando}: hay {} con reserva, de {}.",
                cuanto(&r.id, lleno),
                cuanto(&r.id, cap)
            ));
        };
        quitar.extend(fuera.into_iter().filter(|o| vistas.insert(o.id)));
        nuevas.push(Nueva {
            inicio: a,
            fin: b,
            unidades: u,
            antes: y,
        });
    }
    if !quitar.is_empty() && d["sustituir"] != true {
        return sustituye(bd, p, &quitar);
    }
    desalojar(bd, &quitar, ahora)?;
    let movidas: Vec<&Nueva> = nuevas
        .iter()
        .filter(|n| n.inicio != n.antes.inicio || n.fin != n.antes.fin)
        .collect();
    for n in &nuevas {
        bd.execute(
            "UPDATE reservas SET inicio=?,fin=?,unidades=?,titulo=? WHERE id=?",
            params![n.inicio, n.fin, n.unidades, titulo, n.antes.id],
        )?;
    }
    let cambiada = movidas.first().copied().or_else(|| {
        nuevas
            .iter()
            .find(|n| n.unidades != n.antes.unidades || titulo != n.antes.titulo)
    });
    let Some(n) = cambiada else {
        return Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None));
    };
    let ahora_es = rato(n.inicio, n.fin)?;
    if n.antes.persona != p.id {
        let mas = match movidas.len() {
            0 | 1 => String::new(),
            k => format!(" Cambian {k} semanas."),
        };
        let texto = if movidas.is_empty() {
            format!("Han cambiado tu reserva «{titulo}» del {ahora_es}.")
        } else {
            format!(
                "Han movido tu reserva «{titulo}»: ahora es el {ahora_es}; antes, el {}.{mas}",
                rato(n.antes.inicio, n.antes.fin)?
            )
        };
        recado(bd, n.antes.persona, ahora, &texto)?;
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"titulo":titulo,"cuando":ahora_es}),
        Some(format!("Cambia la reserva «{titulo}»: {ahora_es}")),
    ))
}

fn rato(inicio: f64, fin: f64) -> Res<String> {
    Ok(format!(
        "{} hasta las {}",
        reservas::dia_hora(inicio)?,
        de_reloj(fin)?.format("%H:%M")
    ))
}
