//! La factura de mentira: lo que habrían costado los escritorios, con precios inventados para aprender.
//! Sale del registro de horas (`usos`); el disco, de cada escritorio tal como está hoy. No se mide nada nuevo.
use super::*;
use chrono::{Local, TimeZone};
use rusqlite::{OptionalExtension, params_from_iter, types::Value as Dato};
use sesion::consultas::{conservar, fechas, filas, parametros};
use std::collections::BTreeMap;

/// Milésimas de euro: por procesador y hora, por GB de memoria y hora, y por GB de disco y día.
const FABRICA: [(&str, i64); 3] = [("cpu", 20), ("ram", 5), ("disco", 2)];
const TOPE: i64 = 100_000;
/// Energía estimada: vatios por procesador y por GB de memoria mientras está encendido. No se cobra.
const VATIOS: (f64, f64) = (5.0, 0.4);
/// A partir de estas horas seguidas, el consejo cuenta lo que habría ahorrado pararlo.
const SEGUIDAS: f64 = 12.0;
const AJUSTE: &str = "precios_factura";

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["factura"]) => Some(Ruta::nueva(Rol::Alumno, ver)),
        (&Method::POST, ["factura", "precios"]) => Some(Ruta::nueva(Rol::Admin, cambiar)),
        _ => None,
    }
}

fn precios(bd: &Connection) -> Result<[i64; 3], Error> {
    let guardado: Option<String> = bd
        .query_row("SELECT valor FROM ajustes WHERE clave=?", [AJUSTE], |r| {
            r.get(0)
        })
        .optional()?;
    let d: Value = guardado
        .and_then(|v| serde_json::from_str(&v).ok())
        .unwrap_or_default();
    Ok(FABRICA.map(|(k, n)| d[k].as_i64().filter(|x| (0..=TOPE).contains(x)).unwrap_or(n)))
}

fn cambiar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let vale = d.as_object().is_some_and(|o| o.len() == FABRICA.len())
        && FABRICA
            .iter()
            .all(|(k, _)| d[*k].as_i64().is_some_and(|x| (0..=TOPE).contains(&x)));
    if !vale {
        return Ok(personas::mal("Pon los tres precios, entre 0 y 100 €."));
    }
    c.bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        params![AJUSTE, d.to_string()],
    )?;
    Ok(Cambio::bien("Cambia los precios de la factura de mentira"))
}

/// Una sola vez y hacia arriba desde la mitad.
fn redondear(n: i64, entre: i64) -> i64 {
    (n + entre / 2) / entre
}
fn centesimas_de_hora(segundos: f64) -> i64 {
    (segundos / 36.0).round() as i64
}
/// Céntimos de unas horas (en centésimas) de procesadores y de memoria (en MiB).
fn cpu_cent(horas: i64, cpu: i64, precio: i64) -> i64 {
    redondear(horas * cpu * precio, 1000)
}
fn ram_cent(horas: i64, mib: i64, precio: i64) -> i64 {
    redondear(horas * mib * precio, 1000 * 1024)
}
fn dia(t: f64) -> Result<String, Error> {
    Ok(Local
        .timestamp_opt(t as i64, 0)
        .single()
        .ok_or("Fecha no válida.")?
        .date_naive()
        .to_string())
}

#[derive(Default)]
struct Escritorio {
    titulo: String,
    /// Segundos por tamaño: procesadores y memoria con los que se encendió.
    tamanos: BTreeMap<(i64, i64), f64>,
    abierto: bool,
    /// Tramos seguidos: procesadores, memoria y segundos por encima de las horas del consejo.
    largos: Vec<(i64, i64, f64)>,
    hoy: Option<Hoy>,
}

struct Hoy {
    papelera: bool,
    servidor: bool,
    creado: f64,
    gb: i64,
    cpu: i64,
    ram: i64,
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(q) = parametros(c.uri) else {
        return Ok(personas::mal("Revisa la consulta."));
    };
    let campo = |k: &str| q.get(k).map(String::as_str).unwrap_or_default();
    let Some((desde, hasta)) = fechas(campo("desde"), campo("hasta"), 30, 370) else {
        return Ok(personas::mal("Revisa las fechas."));
    };
    let yo = c.persona.id;
    let persona = match campo("persona") {
        "" => yo,
        n if personas::identificador(n) => n.parse()?,
        _ => return Ok(personas::mal("Revisa la consulta.")),
    };
    let propia = persona == yo;
    let ausente = || {
        Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa persona no existe o no la alcanzas.",
        ))
    };
    if !propia && !c.persona.al_menos(Rol::Docente) {
        return ausente();
    }
    // Lo suyo, entero. De otra persona, las mismas filas que se ven en «Horas de uso».
    let (donde, mut args) = if propia {
        ("u.id=?".to_owned(), vec![Dato::Integer(persona)])
    } else {
        let (donde, mut args) = c.persona.alcance("u");
        args.push(Dato::Integer(persona));
        (format!("{donde} AND u.id=?"), args)
    };
    let base = format!(
        "FROM (SELECT n,persona id,escritorio,titulo,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta,abierto FROM usos) u WHERE {donde}"
    );
    let alcanzada = propia || c.persona.alcanza(c.bd, persona)?;
    let apuntado: Option<String> =
        c.bd.query_row(
            &format!("SELECT u.nombre {base} ORDER BY u.n DESC LIMIT 1"),
            params_from_iter(&args),
            |r| r.get(0),
        )
        .optional()?;
    let nombre = if alcanzada {
        c.bd.query_row("SELECT nombre FROM personas WHERE id=?", [persona], |r| {
            r.get::<_, String>(0)
        })
        .optional()?
        .or(apuntado)
    } else {
        apuntado
    };
    let Some(nombre) = nombre else {
        return ausente();
    };
    let (inicio, fin) = (desde as f64, (hasta as f64).min(c.ahora));
    let mut lista: BTreeMap<String, Escritorio> = BTreeMap::new();
    // El primer «?» es el de la lista de columnas.
    args.insert(0, Dato::Real(c.ahora));
    args.extend([Dato::Integer(desde), Dato::Real(fin)]);
    let tramos = filas(
        c.bd,
        &format!(
            "SELECT u.escritorio,u.titulo,u.cpu,u.ram,u.desde,u.abierto,CASE WHEN u.abierto=1 THEN ? ELSE u.hasta END hasta {base}
             AND CASE WHEN u.abierto=1 THEN 1 ELSE u.hasta>? END AND u.desde<? ORDER BY u.desde,u.n"
        ),
        params_from_iter(&args),
    )?;
    for x in tramos {
        let num = |k: &str| x[k].as_f64().ok_or("Falta una hora.");
        let (desde_t, hasta_t) = (num("desde")?, num("hasta")?);
        let (a, b) = (desde_t.max(inicio), hasta_t.min(fin));
        if b <= a {
            continue;
        }
        let tamano = (
            x["cpu"].as_i64().ok_or("Falta un tamaño.")?,
            x["ram"].as_i64().ok_or("Falta un tamaño.")?,
        );
        let e = lista
            .entry(
                x["escritorio"]
                    .as_str()
                    .ok_or("Falta el escritorio.")?
                    .to_owned(),
            )
            .or_default();
        x["titulo"]
            .as_str()
            .unwrap_or_default()
            .clone_into(&mut e.titulo);
        *e.tamanos.entry(tamano).or_default() += b - a;
        e.abierto |= x["abierto"] == 1;
        let exceso = b - a.max(desde_t + SEGUIDAS * 3600.0);
        if exceso > 0.0 {
            e.largos.push((tamano.0, tamano.1, exceso));
        }
    }
    // El disco y lo que hay ahora solo de quien se alcanza hoy.
    if alcanzada {
        for x in filas(
            c.bd,
            "SELECT id,nombre,estado,servidor,creado,MAX(disco,disco_gb)+disco2_gb gb,cpu,ram FROM escritorios WHERE dueno=?",
            [persona],
        )? {
            let e = lista
                .entry(x["id"].as_str().ok_or("Falta el escritorio.")?.to_owned())
                .or_default();
            x["nombre"]
                .as_str()
                .unwrap_or_default()
                .clone_into(&mut e.titulo);
            let n = |k: &str| x[k].as_i64().unwrap_or(0);
            e.hoy = Some(Hoy {
                papelera: x["estado"] == "papelera",
                servidor: n("servidor") != 0,
                creado: x["creado"].as_f64().unwrap_or(0.0),
                gb: n("gb"),
                cpu: n("cpu"),
                ram: n("ram"),
            });
        }
    }
    let existentes: std::collections::HashSet<String> = filas(c.bd, "SELECT id FROM escritorios", [])?
        .into_iter()
        .filter_map(|x| x["id"].as_str().map(str::to_owned))
        .collect();
    let [p_cpu, p_ram, p_disco] = precios(c.bd)?;
    let (mut total, mut horas_total, mut wh) = (0, 0, 0.0);
    let (mut largos, mut ahorro) = (0, 0);
    let mut marcha = vec![];
    let mut marcha_milesimas = 0.0;
    let mut escritorios = vec![];
    for (id, e) in lista {
        let (mut lineas, mut suma, mut horas_e, mut wh_e) = (vec![], 0, 0, 0.0);
        for (&(cpu, ram), &segundos) in &e.tamanos {
            let horas = centesimas_de_hora(segundos);
            let (a, b) = (cpu_cent(horas, cpu, p_cpu), ram_cent(horas, ram, p_ram));
            lineas.push(
                json!({"que":"cpu","horas":horas,"cpu":cpu,"precio":p_cpu,"centimos":a}),
            );
            lineas.push(
                json!({"que":"ram","horas":horas,"mib":ram,"precio":p_ram,"centimos":b}),
            );
            suma += a + b;
            horas_e += horas;
            wh_e += horas as f64 / 100.0 * (cpu as f64 * VATIOS.0 + ram as f64 / 1024.0 * VATIOS.1);
        }
        let mut sin_disco = None;
        match &e.hoy {
            Some(x) => {
                let segundos = fin - inicio.max(x.creado);
                if segundos > 0.0 {
                    if x.gb > 0 {
                        let dias = (segundos / 864.0).round() as i64;
                        let n = redondear(dias * x.gb * p_disco, 1000);
                        lineas.push(
                            json!({"que":"disco","dias":dias,"gb":x.gb,"precio":p_disco,"centimos":n}),
                        );
                        suma += n;
                    } else {
                        sin_disco = Some("no consta");
                    }
                }
            }
            None => {
                sin_disco = Some(if existentes.contains(&id) {
                    "ajeno"
                } else {
                    "eliminado"
                })
            }
        }
        // Un escritorio creado después del periodo y sin horas no aporta nada.
        if lineas.is_empty() && sin_disco.is_none() {
            continue;
        }
        let servidor = e.hoy.as_ref().is_some_and(|x| x.servidor);
        if !servidor {
            for &(cpu, ram, exceso) in &e.largos {
                let horas = centesimas_de_hora(exceso);
                largos += 1;
                ahorro += cpu_cent(horas, cpu, p_cpu) + ram_cent(horas, ram, p_ram);
            }
            // Encendido ahora: tiene una cuenta de horas abierta.
            if let (true, Some(x)) = (e.abierto, &e.hoy) {
                marcha.push(e.titulo.clone());
                marcha_milesimas += (x.cpu * p_cpu) as f64 + x.ram as f64 / 1024.0 * p_ram as f64;
            }
        }
        total += suma;
        horas_total += horas_e;
        wh += wh_e;
        escritorios.push(json!({
            "id":id,"titulo":e.titulo,"encendido":e.abierto,"eliminado":!existentes.contains(&id),
            "papelera":e.hoy.as_ref().is_some_and(|x| x.papelera),
            "lineas":lineas,"centimos":suma,"horas":horas_e,"wh":wh_e.round() as i64,"sin_disco":sin_disco,
        }));
    }
    escritorios.sort_by_key(|x| std::cmp::Reverse(x["centimos"].as_i64()));
    let dias = conservar(c.bd)?["uso"].as_i64().unwrap_or(365);
    let limite = c.ahora - (dias * 86400) as f64;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({
            "persona":{"id":persona,"nombre":nombre,"propia":propia},
            "desde":dia(inicio)?,"hasta":dia(hasta as f64 - 1.0)?,
            "precios":{"cpu":p_cpu,"ram":p_ram,"disco":p_disco},
            "vatios":{"cpu":VATIOS.0,"gb":VATIOS.1},
            "escritorios":escritorios,"total":total,"horas":horas_total,"wh":wh.round() as i64,
            "conservar":dias,"borrado_antes":(inicio < limite).then(|| dia(limite)).transpose()?,
            "consejo":{"encendidos":marcha,"milesimas_hora":marcha_milesimas.round() as i64,
                "seguidas":SEGUIDAS as i64,"largos":largos,"ahorro":ahorro},
        }),
        None,
    ))
}
