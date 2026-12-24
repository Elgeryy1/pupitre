//! La gráfica entera para un escritorio: un recurso más, con sus permisos y reservas, y además qué tarjeta
//! tiene cada uno. Lo que hay y lo que está libre se vuelve a mirar cada vez: aquí no se guarda nada de eso.
use super::*;
use motor::Motor;
use pupitre::tarjetas::{self, Tarjeta};
use recursos::{Fallo, Res, resolver};
use rusqlite::OptionalExtension;

pub(super) const RECURSO: &str = "tarjeta";
const EN_MARCHA: &str = "('arrancando','listo','apagando')";

pub(super) fn cedibles() -> Vec<Tarjeta> {
    let mut l = tarjetas::leer();
    l.retain(|t| t.motivo.is_none());
    l
}

/// El recurso nace cuando hay algo que ceder, y sin compartir: hasta entonces, solo administración.
pub(super) fn preparar(bd: &Connection, motor: &dyn Motor, ahora: f64) -> Result<(), Error> {
    if !cedibles().is_empty() {
        bd.execute(
            "INSERT OR IGNORE INTO recursos VALUES(?,'Gráfica entera','Una tarjeta gráfica del servidor para un solo escritorio.',0,0,1,?)",
            params![RECURSO, ahora + 2.],
        )?;
    }
    repasar(bd, motor)
}

/// Deja libres las de escritorios que ya no están en marcha, ni según la base ni según libvirt.
/// Si libvirt no contesta, no se suelta ninguna de las suyas: no saberlo no es que esté libre.
fn repasar(bd: &Connection, motor: &dyn Motor) -> Result<(), Error> {
    let paradas = bd
        .prepare(&format!(
            "SELECT g.escritorio,e.uuid FROM graficas_puestas g LEFT JOIN escritorios e ON e.id=g.escritorio
            WHERE e.estado IS NULL OR e.estado NOT IN {EN_MARCHA}"
        ))?
        .query_map([], |f| Ok((f.get(0)?, f.get(1)?)))?
        .collect::<rusqlite::Result<Vec<(String, Option<String>)>>>()?;
    if paradas.is_empty() {
        return Ok(());
    }
    let Ok(vivas) = motor.en_marcha() else {
        return Ok(());
    };
    for (id, uuid) in paradas {
        if !uuid.is_some_and(|u| vivas.contains(&u)) {
            soltar(bd, &id)?;
        }
    }
    Ok(())
}

pub(super) fn soltar(bd: &Connection, id: &str) -> Result<(), Error> {
    bd.execute("DELETE FROM graficas_puestas WHERE escritorio=?", [id])?;
    Ok(())
}

/// Las de escritorios que ya no existen.
pub(super) fn limpiar(bd: &Connection) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM graficas_puestas WHERE escritorio NOT IN(SELECT id FROM escritorios)",
        [],
    )?;
    Ok(())
}

/// Aparta una tarjeta libre para el escritorio que la necesita. Va en la transacción que lo enciende y la
/// dirección es la clave de la tabla: dos inicios no pueden quedarse la misma.
pub(super) fn asignar(
    bd: &Connection,
    motor: &dyn Motor,
    id: &str,
) -> Result<Option<String>, Error> {
    let Some(hasta) = bd
        .query_row(
            "SELECT hasta FROM usa WHERE escritorio=? AND recurso=?",
            [id, RECURSO],
            |f| f.get::<_, f64>(0),
        )
        .optional()?
    else {
        soltar(bd, id)?;
        return Ok(None);
    };
    repasar(bd, motor)?;
    soltar(bd, id)?;
    let puestas = bd
        .prepare("SELECT direccion FROM graficas_puestas")?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    let Some(t) = cedibles()
        .into_iter()
        .find(|t| !puestas.contains(&t.direccion))
    else {
        return Ok(Some(
            "No hay ninguna gráfica libre ahora mismo. Para el escritorio que la tiene e inténtalo de nuevo."
                .into(),
        ));
    };
    bd.execute(
        "INSERT INTO graficas_puestas VALUES(?,?,?)",
        params![t.direccion, id, hasta > 0.],
    )?;
    Ok(None)
}

/// Por qué el dueño no puede usarlas, aunque el escritorio las tenga marcadas.
pub(super) fn vetado(bd: &Connection, dueno: i64) -> Result<Option<String>, Error> {
    let (categoria, rol): (String, String) = bd.query_row(
        "SELECT categoria,rol FROM personas WHERE id=?",
        [dueno],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?;
    let p = Persona {
        id: dueno,
        categoria,
        rol: serde_json::from_value(json!(rol))?,
    };
    Ok(
        (p.rol != Rol::Admin && !p.accesible(bd, "recurso", RECURSO, None)?).then(|| {
            "Esta cuenta no tiene permiso para usar la gráfica. Lo decide quien administra el portal."
                .into()
        }),
    )
}

/// No queda ninguna: cuándo se libera, si se sabe. `reservada` es el primer final de una reserva en curso.
pub(super) fn ocupada(
    bd: &Connection,
    id: &str,
    t: f64,
    capacidad: i64,
    reservada: Option<f64>,
) -> Result<String, Error> {
    if capacidad == 0 {
        return Ok("El servidor no tiene ahora ninguna gráfica reservada para máquinas.".into());
    }
    let en_uso: Option<f64> = bd.query_row(
        &format!(
            "SELECT min(u.hasta) FROM usa u JOIN escritorios e ON e.id=u.escritorio
            WHERE u.recurso='tarjeta' AND u.hasta>?2 AND e.id<>?1 AND e.estado IN {EN_MARCHA}"
        ),
        params![id, t],
        |f| f.get(0),
    )?;
    Ok(match en_uso.into_iter().chain(reservada).reduce(f64::min) {
        Some(f) => format!(
            "La gráfica está ocupada. Queda libre el {}.",
            reservas::dia_hora(f)?
        ),
        None => "La gráfica la tiene un escritorio encendido sin hora de fin. Queda libre cuando se pare."
            .into(),
    })
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["graficas"]) => {
            Some(Ruta::nueva(Rol::Alumno, |c| resolver(lista(c))))
        }
        _ => None,
    }
}

/// Solo administración: a los demás se les contesta que no existe.
fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    if c.persona.rol != Rol::Admin {
        return Err(Fallo::Aviso(StatusCode::NOT_FOUND, "Eso no existe.".into()));
    }
    preparar(c.bd, &*c.motor, c.ahora)?;
    let mut res = vec![];
    for t in tarjetas::leer() {
        let de: Option<(String, String)> = c
            .bd
            .query_row(
                "SELECT e.nombre,p.nombre FROM graficas_puestas g JOIN escritorios e ON e.id=g.escritorio
                JOIN personas p ON p.id=e.dueno WHERE g.direccion=?",
                [&t.direccion],
                |f| Ok((f.get(0)?, f.get(1)?)),
            )
            .optional()?;
        res.push(
            json!({"nombre":t.nombre,"direccion":t.direccion,"van":t.van,"motivo":t.motivo,
            "escritorio":de.as_ref().map(|x| &x.0),"de":de.as_ref().map(|x| &x.1)}),
        );
    }
    Ok(Cambio::json(StatusCode::OK, json!({"tarjetas":res}), None))
}
