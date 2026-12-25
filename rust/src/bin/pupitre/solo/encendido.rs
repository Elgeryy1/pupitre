//! Límites del servidor y del dueño. Quien pulsa el botón puede ser otra persona.
use super::*;
use std::sync::atomic::{AtomicI64, Ordering};

use rusqlite::OptionalExtension;
use sesion::consultas::{cuota_guardada, cuota_personal, uso_cuota};

pub(super) fn gb(mib: i64) -> String {
    format!(
        "{} GB",
        format!("{:.1}", mib as f64 / 1024.)
            .trim_end_matches(".0")
            .replace('.', ",")
    )
}

fn cuota(nombre: &str, lim: &Value, uso: &Value, cpu: i64, ram: i64) -> Option<String> {
    for (campo, gasto) in [("marcha", 1), ("cpu", cpu), ("ram", ram)] {
        let Some(max) = lim[campo].as_i64() else {
            continue;
        };
        if uso[campo].as_i64().unwrap_or_default() + gasto <= max {
            continue;
        }
        let mensaje = match campo {
            "marcha" => format!(
                "{max} {} en marcha a la vez. Para alguno e inténtalo de nuevo.",
                if max == 1 {
                    "escritorio"
                } else {
                    "escritorios"
                }
            ),
            "cpu" => format!(
                "{max} {} en marcha. Para algún escritorio e inténtalo de nuevo.",
                if max == 1 {
                    "procesador"
                } else {
                    "procesadores"
                }
            ),
            _ => format!(
                "{} de memoria en marcha. Para algún escritorio e inténtalo de nuevo.",
                gb(max)
            ),
        };
        return Some(format!("El máximo para {nombre} es de {mensaje}"));
    }
    None
}

/// MiB de la comprobación del servidor, que se retira en cuanto alguien los necesita.
pub(super) static PRESTADA: AtomicI64 = AtomicI64::new(0);
/// Memoria disponible en el servidor, en MiB.
pub(super) fn libre() -> Result<i64, Error> {
    // Solo al compilar para desarrollo: el resultado de las pruebas no puede depender de lo que haya abierto en el equipo.
    #[cfg(debug_assertions)]
    if let Ok(n) = std::env::var("VDI_PRUEBA_MEMORIA") {
        return Ok(n.parse()?);
    }
    let s = std::fs::read_to_string("/proc/meminfo")?;
    let kib = s
        .lines()
        .find_map(|l| l.strip_prefix("MemAvailable:"))
        .and_then(|l| l.split_whitespace().next())
        .ok_or("Falta la memoria disponible.")?;
    Ok(kib.parse::<i64>()? / 1024)
}

/// Por qué no se inicia nada de esa cuenta mientras dura el mantenimiento.
pub(super) fn mantenimiento(bd: &Connection, dueno: i64) -> Result<Option<String>, Error> {
    let m = sesion::ajuste(bd, "mantenimiento")?;
    if m["global"] == true {
        return Ok(Some(
            "Pupitre está en mantenimiento: ahora no se pueden iniciar escritorios.".into(),
        ));
    }
    let (rol, categoria): (String, String) = bd.query_row(
        "SELECT rol,categoria FROM personas WHERE id=?",
        [dueno],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let parada = m["categorias"]
        .as_array()
        .is_some_and(|l| l.iter().any(|c| *c == *categoria));
    Ok((rol != "admin" && parada).then(|| {
        "Su categoría está en mantenimiento: ahora no se pueden iniciar sus escritorios.".into()
    }))
}

/// MiB que se reparten entre todos los escritorios.
pub(super) fn memoria() -> Result<i64, Error> {
    Ok(std::env::var("VDI_RAM_MAX")
        .unwrap_or_else(|_| "16384".into())
        .parse()?)
}

pub(super) fn permitir(c: &Contexto<'_>, id: &str) -> Result<Option<String>, Error> {
    let bd = c.bd;
    let (p,nombre,grupo,activa,cpu,ram)=bd.query_row("SELECT p.id,p.categoria,p.rol,p.nombre,p.grupo,p.activa,e.cpu,e.ram FROM personas p JOIN escritorios e ON e.dueno=p.id WHERE e.id=?",[id],|r|{
        Ok(((r.get::<_,i64>(0)?,r.get::<_,String>(1)?,r.get::<_,String>(2)?),r.get::<_,String>(3)?,r.get::<_,String>(4)?,r.get::<_,bool>(5)?,r.get::<_,i64>(6)?,r.get::<_,i64>(7)?))
    })?;
    let p = Persona {
        id: p.0,
        categoria: p.1,
        rol: serde_json::from_value(json!(p.2))?,
    };
    let max = memoria()?;
    let ram = minimas::coste(ram);
    // La memoria se cuenta en el servidor donde está.
    let nodo = nodos::de(bd, id)?;
    let (usada,pendiente):(i64,i64)=bd.query_row(&format!("SELECT coalesce(sum{c},0),coalesce(sum{c} FILTER(WHERE e.estado='arrancando'),0) FROM escritorios e LEFT JOIN nodo_escritorios n ON n.escritorio=e.id WHERE e.estado IN ('arrancando','listo','apagando','guardando','suspendiendo') AND n.nodo IS ?", c = minimas::COSTE),[nodo],|r|Ok((r.get(0)?,r.get(1)?)))?;
    if let Some(n) = nodo {
        if let Some(m) = nodos::permitir(c, id, n, ram, usada, pendiente)? {
            return Ok(Some(m));
        }
    } else if usada + ram > max {
        return Ok(Some(String::from(
            "No queda memoria para otro escritorio. Para alguno e inténtalo de nuevo.",
        )));
    }
    if nodo.is_none() && libre()? + PRESTADA.load(Ordering::SeqCst) - pendiente - ram < 3072 {
        return Ok(Some(String::from(
            "El servidor va justo de memoria ahora mismo. Apaga algún escritorio.",
        )));
    }
    if !activa {
        return Ok(Some(format!(
            "La cuenta de {nombre} está desactivada. Actívala para iniciar sus escritorios."
        )));
    }
    if p.rol != Rol::Admin {
        let mia = cuota_personal(bd, &p)?;
        if let Some(f) = cuota(&nombre, &mia["cuota"], &mia["uso"], cpu, ram) {
            return Ok(Some(f));
        }
        for (ambito, clave, g, nombre) in [
            (
                "limite-grupo",
                format!("{}/{grupo}", p.categoria),
                Some(grupo.as_str()),
                format!("el grupo {grupo}"),
            ),
            (
                "limite-categoria",
                p.categoria.clone(),
                None,
                "la categoría".into(),
            ),
        ] {
            if g == Some("") {
                continue;
            }
            let lim = cuota_guardada(bd, ambito, &clave)?;
            if ["marcha", "cpu", "ram"].iter().all(|k| lim[*k].is_null()) {
                continue;
            }
            if let Some(f) = cuota(
                &nombre,
                &lim,
                &uso_cuota(bd, None, &p.categoria, g, false)?,
                cpu,
                ram,
            ) {
                return Ok(Some(f));
            }
        }
    }
    // El sitio de los almacenes es del principal: el disco de un nodo no está en ninguno.
    let suyo: String = bd.query_row("SELECT volumen FROM escritorios WHERE id=?", [id], |r| {
        r.get(0)
    })?;
    if nodo.is_none() && espacio::lleno_en(c.motor, &suyo)? {
        return Ok(Some(espacio::LLENO.into()));
    }
    if let Some(f) = reservas::permitir(c, id, p.id, ram, max)? {
        return Ok(Some(f));
    }
    crear::entregas::vigilar::vencer(bd, c.ahora)?;
    if let Some(m) = entregandose(bd, id)? {
        return Ok(Some(m));
    }
    if bd
        .prepare("SELECT 1 FROM examen_puestos WHERE escritorio=? AND fase='cerrando'")?
        .exists([id])?
    {
        return Ok(Some(String::from(
            "El examen ha terminado y se está guardando. Espera un momento.",
        )));
    }
    Ok(None)
}

/// Por qué no se enciende uno que espera a guardarse para una entrega. Puede seguir en marcha: se para cuando le toca.
pub(super) fn entregandose(bd: &Connection, id: &str) -> Result<Option<String>, Error> {
    let titulo = bd
        .query_row(
            "SELECT q.titulo FROM maquinas_turno t JOIN maquinas_pedidas q ON q.id=t.pedida WHERE t.escritorio=? AND t.aviso=''",
            [id],
            |r| r.get::<_, String>(0),
        )
        .optional()?;
    Ok(titulo.map(|t| {
        format!("Se está guardando para la entrega «{t}». Podrás iniciarlo en un momento.")
    }))
}

/// El código con el que se niega.
pub(super) fn codigo(motivo: &str) -> StatusCode {
    if motivo == espacio::LLENO {
        StatusCode::INSUFFICIENT_STORAGE
    } else {
        StatusCode::CONFLICT
    }
}
pub(super) fn iniciar(c: &mut Contexto<'_>, id: &str) -> Result<Option<String>, Error> {
    if let Some(m) = permitir(c, id)? {
        return Ok(Some(m));
    }
    let (uuid, volumen, estado): (String, String, String) = c.bd.query_row(
        "SELECT uuid,volumen,estado FROM escritorios WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    // Se está ampliando.
    if c.motor.ocupado(&volumen) {
        return Ok(Some(escritorios::OCUPADO.into()));
    }
    let segundo: String = c.bd.query_row(
        "SELECT coalesce(disco2,'') FROM escritorios WHERE id=?",
        [id],
        |r| r.get(0),
    )?;
    if let Some(m) = c
        .motor
        .averia(&volumen)
        .or_else(|| c.motor.averia(&segundo))
    {
        return Ok(Some(m));
    }
    if let Some(m) = retos::al_iniciar(c, id)? {
        return Ok(Some(m));
    }
    let memoria = match estado.as_str() {
        "suspendiendo" => return Ok(Some(escritorios::OCUPADO.into())),
        "suspendido" => suspender::guardado(c.bd, id)?,
        _ => None,
    };
    // Lo suspendido conserva sus puertos: van escritos en la memoria guardada.
    if let Some((archivo, sello)) = &memoria {
        c.motor.reanudar(&uuid, &volumen, archivo, sello)?;
    } else {
        if let Some(m) = enchufes::reservar(c.bd, id)? {
            return Ok(Some(m));
        }
        if let Some(m) = graficas::asignar(c.bd, c.motor, id)? {
            enchufes::soltar(c.bd, id)?;
            return Ok(Some(m));
        }
        if let Err(e) = c.motor.encender(&uuid, &volumen) {
            enchufes::soltar(c.bd, id)?; // un horario sigue con los demás y confirma
            graficas::soltar(c.bd, id)?;
            return Err(e);
        }
    }
    let estado = if c.motor.tarda_en(&uuid) {
        "arrancando"
    } else {
        "listo"
    };
    c.bd.execute(
        "UPDATE escritorios SET estado=?3,aviso='',encendido=?1,tocado=?1,prorroga=0 WHERE id=?2",
        params![c.ahora, id, estado],
    )?;
    abrir_uso(c.bd, id, c.ahora)?;
    if memoria.is_some() && !c.motor.tarda_en(&uuid) {
        suspender::soltar(c.bd, id)?;
    }
    Ok(None)
}
/// Empieza a contar horas, si no se estaban contando ya.
pub(super) fn abrir_uso(bd: &Connection, id: &str, ahora: f64) -> Result<(), Error> {
    bd.execute("INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta)
                    SELECT e.id,e.nombre,p.id,p.usuario,p.nombre,p.rol,p.grupo,p.categoria,e.ram,e.cpu,?1,?1
                    FROM escritorios e JOIN personas p ON e.dueno=p.id WHERE e.id=?2 AND NOT EXISTS(SELECT 1 FROM usos WHERE escritorio=?2 AND abierto=1)",params![ahora,id])?;
    Ok(())
}
pub(super) fn intentar(c: &mut Contexto<'_>, id: &str) -> Result<(), Error> {
    if let Some(m) = iniciar(c, id)? {
        c.bd.execute("UPDATE escritorios SET aviso=? WHERE id=?", params![m, id])?;
    }
    Ok(())
}
