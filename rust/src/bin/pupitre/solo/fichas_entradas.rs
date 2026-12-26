//! Cómo se entra en un escritorio sin abrir su pantalla, y las peticiones que abren una entrada.
use super::*;
use aula::{Uso, usar};
use entradas::{
    Pide,
    permisos::{self, Modo, permite},
};
use recursos::{Res, resolver};
use rusqlite::{OptionalExtension, params_from_iter, types::Value as Dato};
use sesion::consultas::gobierna;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["entradas", "companeros"]) => {
            Some(Ruta::nueva(Rol::Alumno, companeros))
        }
        (&Method::GET | &Method::HEAD, ["entradas", id]) if !id.is_empty() && *id != "clase" => {
            Some(Ruta::nueva(Rol::Alumno, ficha))
        }
        (&Method::GET, ["entradas", id, "puertos"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, puertos))
        }
        (&Method::HEAD, ["entradas", id, "puertos"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, puertos_head))
        }
        (&Method::POST, ["entradas", id, "web"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, web).en_persona())
        }
        (&Method::POST, ["entradas", id, "rdp"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, rdp).en_persona())
        }
        // Si es un WebSocket no llega aquí: lo atiende `entradas::canal`.
        (&Method::GET, ["entradas", id, "rdp"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, |c| canal_sin_ws(c, Uso::Ver)).en_persona())
        }
        (&Method::HEAD, ["entradas", id, "rdp"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, |c| canal_sin_ws(c, Uso::Cambiar)).en_persona())
        }
        _ => None,
    }
}

pub(super) fn alcance(c: &Contexto<'_>) -> (String, Vec<Dato>) {
    alcance_persona(c.persona)
}

pub(super) fn alcance_persona(p: &Persona) -> (String, Vec<Dato>) {
    let (mut donde, mut args) = p.alcance("p");
    if p.rol == Rol::Docente {
        donde = format!("({donde} OR e.despliegue IN (
            SELECT id FROM despliegues WHERE dueno=? UNION SELECT despliegue FROM codocentes WHERE persona=?
        ))");
        args.extend([Dato::Integer(p.id), Dato::Integer(p.id)]);
    }
    (donde, args)
}

pub(super) fn visible(c: &Contexto<'_>, id: &str) -> Result<bool, Error> {
    let p = c.persona;
    let (donde, mut args) = alcance(c);
    args.insert(0, Dato::Text(id.to_owned()));
    let Some((dueno, despliegue)) =
        c.bd.query_row(
            &format!(
                "SELECT e.dueno,e.despliegue FROM escritorios e JOIN personas p ON p.id=e.dueno
                 WHERE e.id=? AND e.estado<>'papelera' AND {donde}"
            ),
            params_from_iter(args),
            |r| Ok((r.get::<_, i64>(0)?, r.get::<_, Option<String>>(1)?)),
        )
        .optional()?
    else {
        return Ok(false);
    };
    if dueno == p.id
        && let Some(d) = despliegue.as_deref().filter(|d| !d.is_empty())
        && gobierna(c.bd, p, d)? == Some(false)
    {
        return Ok(!c.bd.prepare(
            "SELECT 1 FROM escritorios e WHERE e.id=?1 AND (
                EXISTS(SELECT 1 FROM despliegues d WHERE d.id=e.despliegue AND d.visible=0)
                OR EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno)
            )",
        )?.exists([id])?);
    }
    Ok(true)
}

/// Un problema de las entradas, como respuesta que deshace la petición.
fn negar<T>(r: Result<T, entradas::Problema>) -> Result<Result<T, Cambio>, Error> {
    Ok(r.map_err(|p| Cambio {
        respuesta: p.responder(),
        registro: None,
    }))
}

fn ficha(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    resolver(ver_ficha(c))
}
fn ver_ficha(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (id, p) = (c.camino[1], c.persona);
    let mio = match usar(c, id, Uso::Ver) {
        Ok(_) => true,
        // También la puede ver su clase, si su docente lo permite.
        Err(e) if !permisos::compartida(c.bd, p, id, None)? || !permite(c.bd, p, Modo::Web)? => {
            return Err(e);
        }
        Err(_) => false,
    };
    let e = permisos::maquina(c.bd, id)?.ok_or_else(|| Error::from("Falta el escritorio."))?;
    let (compartida, suplente, claves) = c.bd.query_row(
        "SELECT (SELECT puerto FROM web_compartida WHERE escritorio=?1),
         EXISTS(SELECT 1 FROM suplencias WHERE huella=?2),(SELECT count(*) FROM claves_ssh WHERE persona=?3)",
        params![id, c.huella, p.id],
        |r| {
            Ok((
                r.get::<_, Option<i64>>(0)?,
                r.get::<_, bool>(1)?,
                r.get::<_, i64>(2)?,
            ))
        },
    )?;
    let fuera = nodos::de(c.bd, id)?.is_some();
    let mut res = json!({
        "nombre": e.nombre, "persona": e.persona, "propio": e.dueno == p.id && !suplente,
        "estado": e.estado, "web": !fuera && permite(c.bd, p, Modo::Web)?, "compartida": compartida
    });
    if mio && !fuera && permite(c.bd, p, Modo::Ssh)? {
        use lista_entradas::sencillo;
        let nombres =
            c.bd.prepare("SELECT nombre FROM escritorios WHERE dueno=? AND estado<>'papelera'")?
                .query_map([e.dueno], |f| f.get::<_, String>(0))?
                .collect::<Result<Vec<_>, _>>()?;
        let corto = sencillo(&e.nombre);
        let iguales = nombres.iter().filter(|n| sencillo(n) == corto).count();
        let nombre = if corto.is_empty() || iguales != 1 {
            e.id
        } else if e.dueno == p.id {
            corto
        } else {
            format!("{}.{corto}", e.usuario)
        };
        res["ssh"] = json!({"puerto": entradas::config().ssh, "huella": entradas::huella(), "claves": claves, "nombre": nombre});
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn puertos(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    resolver(puertos_de(c, Uso::Ver))
}
fn puertos_head(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    resolver(puertos_de(c, Uso::Cambiar))
}
fn puertos_de(c: &Contexto<'_>, uso: Uso) -> Res<Cambio> {
    usar(c, c.camino[1], uso)?;
    let m =
        permisos::maquina(c.bd, c.camino[1])?.ok_or_else(|| Error::from("Falta el escritorio."))?;
    Ok(match negar(permisos::exigir(c, &m, Modo::Web, true))? {
        Ok(()) => Pide::Puertos(Box::new(m)).cambio(),
        Err(no) => no,
    })
}

fn companeros(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let l = permisos::companeros(c.bd, c.persona)?;
    Ok(Cambio::json(StatusCode::OK, json!(l), None))
}

/// Billete de un solo uso para ver la web de un escritorio.
fn web(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let puerto = c.datos["puerto"].as_u64().and_then(|n| n.try_into().ok());
    let Some(puerto) = puerto.filter(|n| *n != 0) else {
        return Ok(personas::mal("El puerto es un número entre 1 y 65535."));
    };
    Ok(
        match negar(permisos::que_vea(c, c.camino[1], puerto, true))? {
            Ok(m) => Pide::Web {
                maquina: Box::new(m),
                puerto,
                huella: c.huella.to_owned(),
            }
            .cambio(),
            Err(no) => no,
        },
    )
}

fn para_rdp(c: &mut Contexto<'_>, uso: Uso) -> Res<Result<permisos::Maquina, Cambio>> {
    usar(c, c.camino[1], uso)?;
    if let Err(no) = negar(entradas::instalado())? {
        return Ok(Err(no));
    }
    let m =
        permisos::maquina(c.bd, c.camino[1])?.ok_or_else(|| Error::from("Falta el escritorio."))?;
    Ok(negar(permisos::exigir_rdp(c, &m, true))?.map(|()| m))
}
/// ¿Se puede abrir con escritorio remoto en el navegador?
fn rdp(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let hecho = para_rdp(c, Uso::Abrir);
    let huella = c.huella.to_owned();
    resolver(hecho.map(|r| {
        match r {
            Ok(m) => Pide::Rdp {
                maquina: Box::new(m),
                huella,
            }
            .cambio(),
            Err(no) => no,
        }
    }))
}
fn canal_sin_ws(c: &mut Contexto<'_>, uso: Uso) -> Result<Cambio, Error> {
    resolver(para_rdp(c, uso).map(|r| match r {
        Ok(_) => personas::mal("Petición no válida."),
        Err(no) => no,
    }))
}
