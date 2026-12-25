//! Arranque de la clase por tandas y unos minutos antes, para un horario o una reserva de grupo que lo pidan.
//! No planifica nada por su cuenta: lo mueve el mismo turno que los horarios, y lo apuntado sobrevive a un reinicio.
use super::*;
use chrono::Local;
use horarios::Reloj;
use pupitre::horarios::{Horario, Orden, ventana};
use rusqlite::OptionalExtension;
use sesion::consultas::horarios_de;

/// Cuánto después de su hora se deja de intentar, como los horarios.
const TARDE: f64 = 1800.;
/// Desde cuánto antes de la hora no se le para nada a la clase que empieza.
const ANTES: f64 = 900.;

/// Cuántos se están iniciando a la vez como mucho, según los procesadores del servidor.
fn a_la_vez() -> i64 {
    std::env::var("VDI_TANDA")
        .ok()
        .and_then(|v| v.parse().ok())
        .filter(|n| (1..=50).contains(n))
        .unwrap_or_else(|| {
            let n = std::thread::available_parallelism().map_or(4, |n| n.get() as i64);
            (n / 4).clamp(2, 8)
        })
}

/// Los minutos que vienen en la petición: nada, si no se dice; `Some(None)`, para quitarlo.
pub(super) fn minutos(d: &Value) -> Result<Option<Option<i64>>, ()> {
    match d.get("antes") {
        None => Ok(None),
        Some(Value::Null) => Ok(Some(None)),
        Some(v) => match v.as_i64() {
            Some(n @ (0 | 5 | 10 | 15)) => Ok(Some(Some(n))),
            _ => Err(()),
        },
    }
}

pub(super) fn pedir(
    bd: &Connection,
    origen: &str,
    de: i64,
    minutos: Option<i64>,
) -> rusqlite::Result<()> {
    match minutos {
        Some(n) => bd.execute(
            "INSERT OR REPLACE INTO arranques VALUES(?,?,?)",
            params![origen, de, n],
        ),
        None => bd.execute(
            "DELETE FROM arranques WHERE origen=? AND de=?",
            params![origen, de],
        ),
    }?;
    Ok(())
}

pub(super) fn pedido(bd: &Connection, origen: &str, de: i64) -> rusqlite::Result<Option<i64>> {
    bd.query_row(
        "SELECT minutos FROM arranques WHERE origen=? AND de=?",
        params![origen, de],
        |f| f.get(0),
    )
    .optional()
}

struct Tanda {
    id: i64,
    origen: String,
    de: i64,
    hora: f64,
    creado: f64,
}

fn abiertas(bd: &Connection) -> rusqlite::Result<Vec<Tanda>> {
    bd.prepare("SELECT id,origen,de,hora,creado FROM tandas WHERE cerrada=0 ORDER BY hora,id")?
        .query_map([], |f| {
            Ok(Tanda {
                id: f.get(0)?,
                origen: f.get(1)?,
                de: f.get(2)?,
                hora: f.get(3)?,
                creado: f.get(4)?,
            })
        })?
        .collect()
}

/// (grupo, quien la hizo, inicio, memoria reservada) de una reserva de memoria para un grupo.
type Reserva = (String, i64, f64, i64, String);
fn reserva(bd: &Connection, id: i64) -> rusqlite::Result<Option<Reserva>> {
    bd.query_row(
        "SELECT objeto,persona,inicio,unidades,titulo FROM reservas WHERE id=? AND recurso='memoria' AND ambito='grupo'",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?, f.get(4)?)),
    )
    .optional()
}

/// Como un horario de ese grupo, para alcanzar los mismos escritorios con las mismas reglas.
fn del_grupo(objeto: String, persona: i64) -> Horario {
    Horario {
        id: 0,
        nombre: String::new(),
        persona,
        ambito: "grupo".into(),
        objeto,
        dias: String::new(),
        encender: String::new(),
        apagar: String::new(),
        activo: true,
        saltar: String::new(),
        hecho_encender: String::new(),
        hecho_apagar: String::new(),
        resultado: String::new(),
    }
}

fn horario(bd: &Connection, id: i64) -> Result<Option<Horario>, Error> {
    Ok(horarios_de(bd)
        .activos()
        .map_err(|_| "No se han podido leer los horarios.")?
        .into_iter()
        .find(|x| x.id == id))
}

/// Apunta un arranque con sus escritorios. Los que ya están en marcha cuentan como hechos.
fn crear(
    bd: &Connection,
    (origen, de, hora): (&str, i64, f64),
    de_quien: &Horario,
    ahora: f64,
) -> Result<(), Error> {
    let ya = bd
        .prepare("SELECT 1 FROM tandas WHERE origen=? AND de=? AND hora=?")?
        .exists(params![origen, de, hora])?;
    if ya {
        return Ok(());
    }
    let lista = horarios_de(bd)
        .escritorios(de_quien)
        .map_err(|_| "No se han podido leer los escritorios.")?;
    if lista.is_empty() {
        return Ok(());
    }
    bd.execute(
        "INSERT INTO tandas(origen,de,hora,creado) VALUES(?,?,?,?)",
        params![origen, de, hora, ahora],
    )?;
    let tanda = bd.last_insert_rowid();
    for e in lista {
        let vivo = matches!(e.estado.as_str(), "listo" | "arrancando");
        bd.execute(
            "INSERT INTO tanda_puestos(tanda,escritorio,hecho) VALUES(?,?,?)",
            params![tanda, e.id, i64::from(vivo)],
        )?;
    }
    Ok(())
}

/// Los arranques cuya ventana se abre. Un horario con tandas se da por iniciado: no lo arranca además todo de golpe.
fn abrir(bd: &Connection, ahora: f64) -> Result<(), Error> {
    let h = horarios_de(bd);
    let fallo = |_| "No se han podido leer los horarios.";
    for x in h.activos().map_err(fallo)? {
        let Some(m) = pedido(bd, "horario", x.id)? else {
            continue;
        };
        let Some((dia, t)) = ventana(ahora as i64, &x.encender, m) else {
            continue;
        };
        if !h.toca(&x, dia).map_err(fallo)? {
            continue;
        }
        let fecha = dia.to_string();
        if x.hecho_encender != fecha {
            crear(bd, ("horario", x.id, t as f64), &x, ahora)?;
        }
        let hay = bd
            .prepare("SELECT 1 FROM tandas WHERE origen='horario' AND de=? AND hora=?")?
            .exists(params![x.id, t as f64])?;
        if hay {
            bd.execute(
                "UPDATE horarios SET hecho_encender=? WHERE id=?",
                params![fecha, x.id],
            )?;
        }
    }
    let pendientes = bd
        .prepare(
            "SELECT r.id FROM arranques a JOIN reservas r ON r.id=a.de WHERE a.origen='reserva'
            AND r.inicio-a.minutos*60<=?1 AND r.inicio+?2>?1 AND r.fin>?1",
        )?
        .query_map(params![ahora, TARDE], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    for id in pendientes {
        let Some((objeto, persona, inicio, ..)) = reserva(bd, id)? else {
            continue;
        };
        let x = del_grupo(objeto, persona);
        if h.pausa(&x).map_err(fallo)?.is_empty() {
            crear(bd, ("reserva", id, inicio), &x, ahora)?;
        }
    }
    Ok(())
}

/// Sigue valiendo lo que la pidió: no lo han borrado, desactivado, saltado ni cambiado de hora.
fn vigente(bd: &Connection, x: &Tanda) -> Result<bool, Error> {
    if pedido(bd, &x.origen, x.de)?.is_none() {
        return Ok(false);
    }
    if x.origen == "reserva" {
        return Ok(reserva(bd, x.de)?.is_some_and(|r| r.2 == x.hora));
    }
    let Some(h) = horario(bd, x.de)? else {
        return Ok(false);
    };
    let Some((dia, hora)) = ventana(x.hora as i64, &h.encender, 0) else {
        return Ok(false);
    };
    Ok(hora as f64 == x.hora
        && horarios_de(bd)
            .toca(&h, dia)
            .map_err(|_| "No se han podido leer los horarios.")?)
}

fn apartar(bd: &Connection, tanda: i64, motivo: &str) -> rusqlite::Result<()> {
    bd.execute(
        "UPDATE tanda_puestos SET hecho=2,motivo=? WHERE tanda=? AND hecho=0",
        params![motivo, tanda],
    )?;
    Ok(())
}

/// Un turno: abre lo que toca, inicia los siguientes y cierra lo terminado.
pub(super) fn pasar(s: &mut Reloj<'_>, hoy: chrono::NaiveDateTime) -> Result<(), Error> {
    let (bd, ahora) = (s.bd, s.ahora);
    abrir(bd, ahora)?;
    // Lo que se está iniciando, sea de quien sea, ocupa hueco: quien pulsa «Iniciar» no espera cola.
    let mut hueco: i64 = a_la_vez()
        - bd.query_row(
            "SELECT count(*) FROM escritorios WHERE estado='arrancando'",
            [],
            |f| f.get::<_, i64>(0),
        )?;
    for x in abiertas(bd)? {
        if !vigente(bd, &x)? {
            apartar(bd, x.id, "Ya no toca iniciarlo.")?;
        } else {
            iniciar(s, &x, &mut hueco)?;
        }
        cerrar(bd, &x, hoy)?;
    }
    bd.execute("DELETE FROM tandas WHERE hora<?", [ahora - 86400.])?;
    Ok(())
}

/// Si lo que ya ha iniciado la tanda deja sitio en su reserva para ese. La reserva es de la memoria del principal:
/// lo de otro servidor ni la gasta ni se frena por ella.
pub(super) fn cabe_en_reserva(
    bd: &Connection,
    tanda: i64,
    id: &str,
    ram: i64,
    tope: i64,
) -> Result<bool, Error> {
    if nodos::de(bd, id)?.is_some() {
        return Ok(true);
    }
    let gastado: i64 = bd.query_row(
        "SELECT coalesce(sum(e.ram),0) FROM tanda_puestos t JOIN escritorios e ON e.id=t.escritorio
        WHERE t.tanda=? AND t.hecho=1 AND e.estado IN('listo','arrancando','apagando','guardando','suspendiendo')
        AND e.id NOT IN (SELECT escritorio FROM nodo_escritorios)",
        [tanda],
        |f| f.get(0),
    )?;
    Ok(gastado + ram <= tope)
}

fn iniciar(s: &mut Reloj<'_>, x: &Tanda, hueco: &mut i64) -> Result<(), Error> {
    let (bd, ahora) = (s.bd, s.ahora);
    let tope = if x.origen == "reserva" {
        reserva(bd, x.de)?.map(|r| r.3)
    } else {
        None
    };
    let puestos = bd
        .prepare(
            "SELECT t.escritorio,t.motivo,e.estado,e.tocado,e.ram FROM tanda_puestos t
            JOIN escritorios e ON e.id=t.escritorio JOIN personas p ON p.id=e.dueno
            WHERE t.tanda=? AND t.hecho=0 ORDER BY p.nombre,e.creado",
        )?
        .query_map([x.id], |f| {
            Ok((
                f.get::<_, String>(0)?,
                f.get::<_, String>(1)?,
                f.get::<_, String>(2)?,
                f.get::<_, Option<f64>>(3)?,
                f.get::<_, i64>(4)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let poner = |id: &str, hecho: i64, motivo: &str| {
        bd.execute(
            "UPDATE tanda_puestos SET hecho=?,motivo=? WHERE tanda=? AND escritorio=?",
            params![hecho, motivo, x.id, id],
        )
    };
    for (id, motivo, estado, tocado, ram) in puestos {
        if matches!(estado.as_str(), "listo" | "arrancando") {
            poner(&id, 1, "")?;
        } else if tocado.is_some_and(|t| t > x.creado) {
            poner(&id, 2, "Lo han parado.")?;
        } else if matches!(estado.as_str(), "papelera" | "desechando" | "borrando") {
            poner(&id, 2, "Se está eliminando.")?;
        } else if ahora >= x.hora + TARDE {
            let motivo = if motivo.is_empty() {
                "No ha dado tiempo."
            } else {
                &motivo
            };
            poner(&id, 2, motivo)?;
        } else if let Some(m) = s.examen(&id) {
            poner(&id, 2, &m)?;
        } else if let Some(m) = encendido::entregandose(bd, &id)? {
            poner(&id, 2, &m)?;
        } else if matches!(
            estado.as_str(),
            "creando" | "restaurando" | "guardando" | "copiando" | "apagando"
        ) || *hueco <= 0
        {
            // En el turno siguiente.
        } else {
            if let Some(tope) = tope
                && !cabe_en_reserva(bd, x.id, &id, ram, tope)?
            {
                poner(&id, 0, "No cabe más en la memoria reservada.")?;
                continue;
            }
            bd.execute_batch("SAVEPOINT tanda")?;
            let r = s.hacer(&id, Orden::Encender);
            if !matches!(r, Ok(None)) {
                bd.execute_batch("ROLLBACK TO tanda")?;
            }
            bd.execute_batch("RELEASE tanda")?;
            match r {
                Ok(None) => {
                    poner(&id, 1, "")?;
                    *hueco -= 1;
                }
                // Puede que más tarde sí: se queda esperando.
                Ok(Some(m)) => {
                    poner(&id, 0, &m)?;
                }
                Err(e) => {
                    eprintln!("No se ha podido iniciar el escritorio {id} en su tanda: {e}");
                    poner(&id, 2, "No se ha podido iniciar.")?;
                }
            }
        }
    }
    Ok(())
}

fn cuenta(bd: &Connection, tanda: i64) -> rusqlite::Result<(i64, i64, i64, String)> {
    bd.query_row(
        "SELECT count(*),count(*) FILTER(WHERE t.hecho=1),count(*) FILTER(WHERE t.hecho=0),
        coalesce((SELECT q.nombre||': '||m.motivo FROM tanda_puestos m JOIN escritorios d ON d.id=m.escritorio JOIN personas q ON q.id=d.dueno
            WHERE m.tanda=?1 AND m.motivo<>'' ORDER BY m.hecho,q.nombre LIMIT 1),'')
        FROM tanda_puestos t JOIN escritorios e ON e.id=t.escritorio WHERE t.tanda=?1",
        [tanda],
        |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?)),
    )
}

/// Cuando no queda nadie esperando, lo que ha pasado queda en el horario y en la actividad.
fn cerrar(bd: &Connection, x: &Tanda, hoy: chrono::NaiveDateTime) -> Result<(), Error> {
    let (total, hechos, esperan, motivo) = cuenta(bd, x.id)?;
    if esperan > 0 {
        return Ok(());
    }
    bd.execute("UPDATE tandas SET cerrada=1 WHERE id=?", [x.id])?;
    let mut texto = format!(
        "{}: {hechos} de {total} iniciados por tandas",
        hoy.format("%-d/%-m %H:%M")
    );
    if hechos < total && !motivo.is_empty() {
        texto = format!("{texto}. {motivo}");
    }
    if x.origen == "horario" {
        bd.execute(
            "UPDATE horarios SET resultado=? WHERE id=?",
            params![texto, x.de],
        )?;
    }
    let linea: String = format!("«{}», {texto}", nombre(bd, x)?)
        .chars()
        .take(400)
        .collect();
    bd.execute(
        "INSERT INTO registro(cuando,quien,que) VALUES(?,'horario',?)",
        params![segundos()?, linea],
    )?;
    Ok(())
}

fn nombre(bd: &Connection, x: &Tanda) -> rusqlite::Result<String> {
    let sql = if x.origen == "horario" {
        "SELECT nombre FROM horarios WHERE id=?"
    } else {
        "SELECT titulo FROM reservas WHERE id=?"
    };
    Ok(bd
        .query_row(sql, [x.de], |f| f.get(0))
        .optional()?
        .unwrap_or_else(|| "Clase".into()))
}

/// Los horarios que inician por tandas: el turno normal no los inicia además de golpe.
pub(super) fn aparte(bd: &Connection) -> rusqlite::Result<std::collections::BTreeSet<i64>> {
    bd.prepare("SELECT de FROM arranques WHERE origen='horario'")?
        .query_map([], |f| f.get(0))?
        .collect()
}

/// Alguien ha parado ese escritorio: lo que le quedara por arrancar, ya no.
pub(super) fn dejar(bd: &Connection, escritorio: &str) -> rusqlite::Result<()> {
    bd.execute(
        "UPDATE tanda_puestos SET hecho=2,motivo='Lo han parado.' WHERE escritorio=? AND hecho=0",
        [escritorio],
    )?;
    Ok(())
}

/// Los de una clase que empieza ya: no se les para por el horario o la reserva de la anterior.
pub(super) fn protegidos(bd: &Connection, ahora: f64) -> rusqlite::Result<Vec<String>> {
    bd.prepare(
        "SELECT p.escritorio FROM tanda_puestos p JOIN tandas t ON t.id=p.tanda
        WHERE t.parada=0 AND t.hora>?1-60 AND t.hora<=?1+?2 AND p.hecho<>2",
    )?
    .query_map(params![ahora, ANTES], |f| f.get(0))?
    .collect()
}

/// Si esa persona manda en lo que pidió el arranque.
fn gobierna(bd: &Connection, p: &Persona, x: &Tanda) -> Result<bool, Error> {
    Ok(if x.origen == "horario" {
        horarios_de(bd).ver(p, x.de).is_ok()
    } else {
        recursos::gobierna_reserva(bd, p, x.de)?
    })
}

/// «18 de 30», para quien lo puede parar.
pub(super) fn estado(bd: &Connection, p: &Persona, res: &mut Value) -> Result<(), Error> {
    if !p.al_menos(Rol::Docente) {
        return Ok(());
    }
    let recientes = bd
        .prepare(
            "SELECT id,origen,de,hora,creado,parada FROM tandas WHERE cerrada=0 OR hora>unixepoch('subsec')-300 ORDER BY hora,id",
        )?
        .query_map([], |f| {
            Ok((
                Tanda {
                    id: f.get(0)?,
                    origen: f.get(1)?,
                    de: f.get(2)?,
                    hora: f.get(3)?,
                    creado: f.get(4)?,
                },
                f.get::<_, bool>(5)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut l = vec![];
    for (x, parada) in recientes {
        if !gobierna(bd, p, &x)? {
            continue;
        }
        let (total, hechos, esperan, motivo) = cuenta(bd, x.id)?;
        l.push(
            json!({"id":x.id,"nombre":nombre(bd, &x)?,"hora":x.hora,"total":total,"hechos":hechos,
            "esperan":esperan,"motivo":motivo,"parada":parada}),
        );
    }
    // Solo cuando hay algo: sin tandas, la página es la de siempre.
    if !l.is_empty() {
        res["tandas"] = l.into();
    }
    Ok(())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!((m, camino), (&Method::POST, ["tandas", n, "parar"]) if !n.is_empty() && n.len() <= 12 && n.bytes().all(|b| b.is_ascii_digit()))
        .then(|| Ruta::nueva(Rol::Docente, parar))
}

fn parar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id: i64 = c.camino[1].parse()?;
    let x = abiertas(c.bd)?.into_iter().find(|x| x.id == id);
    let x = match x {
        Some(x) if gobierna(c.bd, c.persona, &x)? => x,
        _ => {
            return Ok(Cambio::fallo(
                StatusCode::NOT_FOUND,
                "Ese arranque ya ha terminado o no existe.",
            ));
        }
    };
    let quedaban = cuenta(c.bd, id)?.2;
    apartar(c.bd, id, "Se ha parado el arranque.")?;
    c.bd.execute("UPDATE tandas SET parada=1 WHERE id=?", [id])?;
    cerrar(c.bd, &x, Local::now().naive_local())?;
    let nombre = nombre(c.bd, &x)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"quedaban":quedaban}),
        Some(format!("Para el arranque por tandas de «{nombre}»")),
    ))
}

#[cfg(test)]
#[path = "tandas_hora.rs"]
mod cambio_de_hora;
