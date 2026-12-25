//! Todo lo que le ha pasado a un escritorio. Lo apuntan unos disparadores de la conexión del portal, pase por donde pase;
//! de antes solo se enseña lo que ya estaba guardado (cuándo se creó, los ratos encendido y sus puntos).
//! No mira dentro: ni pantallas, ni teclas, ni lo que se hizo en el escritorio.
use super::{aula::Uso, recursos::Res, *};
use pupitre::permisos::Persona;
use rusqlite::{OptionalExtension, params};
use std::collections::HashMap;
use url::form_urlencoded;

const PAGINA: usize = 30;

/// Va antes del guardián, que no deja cambiar el esquema. Los disparadores son de esta conexión: no quedan en la base.
pub(crate) const PREPARAR: &str = "
INSERT INTO historia_desde SELECT (julianday('now')-2440587.5)*86400.0 WHERE NOT EXISTS(SELECT 1 FROM historia_desde);
DELETE FROM historia WHERE escritorio NOT IN(SELECT id FROM escritorios);
CREATE TEMP TRIGGER historia_creado AFTER INSERT ON main.escritorios BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,quien) VALUES(NEW.id,(julianday('now')-2440587.5)*86400.0,'creado',NEW.creador);
END;
CREATE TEMP TRIGGER historia_borrado AFTER DELETE ON main.escritorios BEGIN
    DELETE FROM historia WHERE escritorio=OLD.id;
END;
CREATE TEMP TRIGGER historia_estado AFTER UPDATE OF estado ON main.escritorios WHEN OLD.estado<>NEW.estado BEGIN
    INSERT INTO historia(escritorio,cuando,tipo) SELECT NEW.id,(julianday('now')-2440587.5)*86400.0,'encendido'
        WHERE NEW.estado IN('arrancando','listo') AND OLD.estado NOT IN('arrancando','listo','apagando','guardando','suspendiendo');
    INSERT INTO historia(escritorio,cuando,tipo) SELECT NEW.id,(julianday('now')-2440587.5)*86400.0,'parando'
        WHERE NEW.estado='apagando' AND OLD.estado IN('arrancando','listo');
    INSERT INTO historia(escritorio,cuando,tipo,texto) SELECT NEW.id,(julianday('now')-2440587.5)*86400.0,'parado',NEW.aviso
        WHERE NEW.estado='apagado' AND OLD.estado IN('arrancando','listo','apagando')
        AND coalesce((SELECT tipo FROM historia WHERE escritorio=NEW.id ORDER BY n DESC LIMIT 1),'')<>'parando';
    UPDATE historia SET tipo='parado',cuando=(julianday('now')-2440587.5)*86400.0,texto=NEW.aviso
        WHERE NEW.estado='apagado' AND OLD.estado='apagando' AND tipo='parando'
        AND n=(SELECT max(n) FROM historia WHERE escritorio=NEW.id);
    INSERT INTO historia(escritorio,cuando,tipo,texto) SELECT NEW.id,(julianday('now')-2440587.5)*86400.0,
        CASE WHEN NEW.estado='error' THEN 'error' WHEN NEW.estado='papelera' THEN 'papelera' WHEN OLD.estado='papelera' THEN 'recuperado'
            WHEN NEW.estado='restaurando' THEN 'restaurando' WHEN NEW.estado='copiando' THEN 'copiando' ELSE 'plantilla' END,
        CASE WHEN NEW.estado='error' THEN NEW.aviso ELSE '' END
        WHERE NEW.estado IN('error','papelera','restaurando','copiando','guardando') OR (OLD.estado='papelera' AND NEW.estado<>'borrando');
END;
CREATE TEMP TRIGGER historia_aviso AFTER UPDATE OF aviso ON main.escritorios
WHEN NEW.aviso<>'' AND NEW.aviso<>OLD.aviso AND NEW.estado=OLD.estado AND NEW.estado IN('apagado','error') BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,texto) SELECT NEW.id,(julianday('now')-2440587.5)*86400.0,'aviso',NEW.aviso
        WHERE NOT EXISTS(SELECT 1 FROM historia WHERE n=(SELECT max(n) FROM historia WHERE escritorio=NEW.id)
            AND (texto=NEW.aviso OR texto='' AND tipo IN('parado','error') AND cuando>(julianday('now')-2440587.5)*86400.0-10));
    UPDATE historia SET texto=NEW.aviso WHERE texto='' AND tipo IN('parado','error') AND cuando>(julianday('now')-2440587.5)*86400.0-10
        AND n=(SELECT max(n) FROM historia WHERE escritorio=NEW.id);
END;
CREATE TEMP TRIGGER historia_disco AFTER UPDATE OF generacion ON main.escritorios WHEN OLD.generacion<>NEW.generacion BEGIN
    INSERT INTO historia(escritorio,cuando,tipo) SELECT NEW.id,(julianday('now')-2440587.5)*86400.0,'disco'
        WHERE coalesce((SELECT tipo FROM historia WHERE escritorio=NEW.id AND tipo NOT IN('punto','punto_borrado') ORDER BY n DESC LIMIT 1),'')<>'restaurando';
    UPDATE historia SET tipo='disco',cuando=(julianday('now')-2440587.5)*86400.0 WHERE tipo='restaurando'
        AND n=(SELECT max(n) FROM historia WHERE escritorio=NEW.id AND tipo NOT IN('punto','punto_borrado'));
END;
CREATE TEMP TRIGGER historia_equipo AFTER UPDATE OF nombre,ram,cpu,red,disco_gb,disco2_gb ON main.escritorios
WHEN OLD.estado<>'creando' AND (OLD.nombre<>NEW.nombre OR OLD.ram<>NEW.ram OR OLD.cpu<>NEW.cpu OR OLD.red<>NEW.red
    OR OLD.disco_gb<>NEW.disco_gb OR OLD.disco2_gb<>NEW.disco2_gb) BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,texto) VALUES(NEW.id,(julianday('now')-2440587.5)*86400.0,'equipo',rtrim(
        CASE WHEN OLD.nombre<>NEW.nombre THEN 'nombre: «'||OLD.nombre||'» → «'||NEW.nombre||'» · ' ELSE '' END||
        CASE WHEN OLD.ram<>NEW.ram THEN 'memoria: '||OLD.ram||' → '||NEW.ram||' MB · ' ELSE '' END||
        CASE WHEN OLD.cpu<>NEW.cpu THEN 'procesadores: '||OLD.cpu||' → '||NEW.cpu||' · ' ELSE '' END||
        CASE WHEN OLD.red<>NEW.red THEN 'red: '||OLD.red||' → '||NEW.red||' · ' ELSE '' END||
        CASE WHEN OLD.disco_gb<>NEW.disco_gb AND OLD.disco_gb>0 THEN 'disco: '||OLD.disco_gb||' → '||NEW.disco_gb||' GB · ' ELSE '' END||
        CASE WHEN OLD.disco2_gb<>NEW.disco2_gb THEN 'segundo disco: '||OLD.disco2_gb||' → '||NEW.disco2_gb||' GB · ' ELSE '' END,' ·'));
    DELETE FROM historia WHERE texto='' AND tipo='equipo' AND escritorio=NEW.id;
END;
CREATE TEMP TRIGGER historia_dueno AFTER UPDATE OF dueno ON main.escritorios WHEN OLD.dueno<>NEW.dueno BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,de,a) VALUES(NEW.id,(julianday('now')-2440587.5)*86400.0,'dueno',OLD.dueno,NEW.dueno);
END;
CREATE TEMP TRIGGER historia_punto AFTER INSERT ON main.puntos BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,texto,quien) VALUES(NEW.escritorio,(julianday('now')-2440587.5)*86400.0,'punto',NEW.nombre,NEW.quien);
END;
CREATE TEMP TRIGGER historia_punto_borrado AFTER DELETE ON main.puntos BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,texto) SELECT OLD.escritorio,(julianday('now')-2440587.5)*86400.0,'punto_borrado',OLD.nombre
        WHERE EXISTS(SELECT 1 FROM escritorios WHERE id=OLD.escritorio);
END;
CREATE TEMP TRIGGER historia_recogida AFTER INSERT ON main.maquinas_entregadas BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,texto) SELECT NEW.escritorio,(julianday('now')-2440587.5)*86400.0,'entrega',
        coalesce((SELECT titulo FROM maquinas_pedidas WHERE id=NEW.pedida),'')
        WHERE EXISTS(SELECT 1 FROM escritorios WHERE id=NEW.escritorio);
END;
CREATE TEMP TRIGGER historia_reparto AFTER UPDATE OF reparto ON main.tarea_para WHEN NEW.reparto='hecho' AND OLD.reparto<>'hecho' BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,texto) SELECT NEW.escritorio,(julianday('now')-2440587.5)*86400.0,'reparto',
        coalesce((SELECT titulo FROM tareas WHERE id=NEW.tarea),'') WHERE EXISTS(SELECT 1 FROM escritorios WHERE id=NEW.escritorio);
END;
CREATE TEMP TRIGGER historia_entrega AFTER UPDATE OF entrega ON main.tarea_para WHEN NEW.entrega='hecho' AND OLD.entrega<>'hecho' BEGIN
    INSERT INTO historia(escritorio,cuando,tipo,texto) SELECT NEW.escritorio,(julianday('now')-2440587.5)*86400.0,'entrega',
        coalesce((SELECT titulo FROM tareas WHERE id=NEW.tarea),'') WHERE EXISTS(SELECT 1 FROM escritorios WHERE id=NEW.escritorio);
END;";

pub(super) fn marca(bd: &Connection) -> Result<i64, Error> {
    Ok(bd.query_row("SELECT coalesce(max(n),0) FROM historia", [], |f| f.get(0))?)
}

/// Lo apuntado durante una orden que queda en el registro es de quien la dio. Una parada o un fallo con motivo propio, no.
pub(super) fn firmar(bd: &Connection, desde: i64, quien: i64) -> Result<(), Error> {
    bd.execute(
        "UPDATE historia SET quien=? WHERE n>? AND quien IS NULL AND NOT (tipo IN('parado','error','aviso') AND texto<>'')",
        params![quien, desde],
    )?;
    Ok(())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["escritorios", id, "historia"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, ver))
        }
        _ => None,
    }
}

/// Qué clases de apunte entran en cada filtro.
fn clases(filtro: &str) -> Option<&'static str> {
    Some(match filtro {
        "" => "",
        "uso" => "'encendido','parando','parado'",
        "discos" => "'punto','punto_borrado','restaurando','disco','copiando'",
        "cambios" => "'creado','equipo','dueno','papelera','recuperado','plantilla'",
        "entregas" => "'reparto','entrega'",
        "errores" => "'error','aviso'",
        _ => return None,
    })
}

/// «tú», el nombre si quien mira es personal que alcanza a esa persona, o solo qué es.
fn nombrar(
    bd: &Connection,
    p: &Persona,
    id: i64,
    vistos: &mut HashMap<i64, String>,
) -> Result<String, Error> {
    if id == p.id {
        return Ok("ti".into());
    }
    if let Some(n) = vistos.get(&id) {
        return Ok(n.clone());
    }
    let fila: Option<(String, String)> = bd
        .query_row("SELECT nombre,rol FROM personas WHERE id=?", [id], |f| {
            Ok((f.get(0)?, f.get(1)?))
        })
        .optional()?;
    let n = match fila {
        Some((n, _)) if p.al_menos(Rol::Docente) && p.alcanza(bd, id)? => n,
        Some((_, r)) if r == "docente" || r == "gestor" => "un docente".into(),
        Some((_, r)) if r == "admin" => "administración".into(),
        _ => "otra persona".into(),
    };
    vistos.insert(id, n.clone());
    Ok(n)
}

fn texto(tipo: &str, dato: &str) -> String {
    let con = |a: &str, b: String| {
        if dato.is_empty() { a.to_owned() } else { b }
    };
    match tipo {
        "creado" => "Se creó.".into(),
        "encendido" => "Se inició.".into(),
        "parando" => "Se pidió pararlo.".into(),
        "parado" => con("Se paró.", format!("Se paró. {dato}")),
        "error" => con("Falló.", format!("Falló. {dato}")),
        "aviso" => dato.into(),
        "restaurando" => "Se pidió restaurarlo.".into(),
        "disco" => "Se sustituyó su disco: se restauró o se recuperó.".into(),
        "copiando" => "Se empezó a copiar su disco.".into(),
        "plantilla" => "Se empezó a guardar como plantilla.".into(),
        "papelera" => con(
            "Se mandó a la papelera.",
            format!("Se mandó a la papelera. {dato}"),
        ),
        "recuperado" => "Se recuperó de la papelera.".into(),
        "punto" => format!("Punto de recuperación «{dato}»."),
        "punto_borrado" => format!("Se borró el punto «{dato}»."),
        "equipo" => format!("Cambió {dato}."),
        "reparto" => format!("Recibió los archivos de «{dato}»."),
        "entrega" => format!("Entregado en «{dato}»."),
        _ => "Cambió.".into(),
    }
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    recursos::resolver(historia(c).map(|v| Cambio::json(StatusCode::OK, v, None)))
}

fn historia(c: &mut Contexto<'_>) -> Res<Value> {
    let id = c.camino[1];
    let e = aula::usar(c, id, Uso::Ver)?;
    let (mut filtro, mut salto) = (String::new(), 0usize);
    for (k, v) in form_urlencoded::parse(c.uri.query().unwrap_or_default().as_bytes()) {
        match k.as_ref() {
            "filtro" => filtro = v.into_owned(),
            "salto" => salto = v.parse().unwrap_or(0).min(1_000_000),
            _ => {}
        }
    }
    let Some(entran) = clases(&filtro) else {
        return recursos::falta("Ese filtro no existe.");
    };
    let p = c.persona;
    let desde: f64 =
        c.bd.query_row("SELECT min(cuando) FROM historia_desde", [], |f| f.get(0))?;
    // A un alumno, solo desde que el escritorio es suyo: lo de antes era de otra persona.
    let corte: f64 = if p.rol == Rol::Alumno && e.dueno == p.id {
        c.bd.query_row(
            "SELECT coalesce(max(cuando),0) FROM historia WHERE escritorio=? AND tipo='dueno' AND a=?",
            params![id, p.id],
            |f| f.get(0),
        )?
    } else {
        0.
    };
    let filtrar = if entran.is_empty() {
        String::new()
    } else {
        format!("AND tipo IN({entran})")
    };
    // Lo anterior a la historia sale de lo que ya se guardaba: nada se inventa. Los ratos encendido no dicen quién los empezó.
    let sql = format!(
        "SELECT cuando,tipo,texto,quien,de,a FROM (
            SELECT n,cuando,tipo,texto,quien,de,a FROM historia WHERE escritorio=?1
            UNION ALL SELECT 0,creado,'creado','',creador,NULL,NULL FROM escritorios WHERE id=?1 AND creado<?2
            UNION ALL SELECT 0,desde,'encendido','',NULL,NULL,NULL FROM usos WHERE escritorio=?1 AND desde<?2 AND (?4 OR persona=?5)
            UNION ALL SELECT 0,hasta,'parado','',NULL,NULL,NULL FROM usos WHERE escritorio=?1 AND hasta<?2 AND abierto=0 AND (?4 OR persona=?5)
            UNION ALL SELECT 0,creado,'punto',nombre,quien,NULL,NULL FROM puntos WHERE escritorio=?1 AND creado<?2
        ) WHERE cuando>=?3 {filtrar} ORDER BY cuando DESC,n DESC LIMIT {} OFFSET {salto}",
        PAGINA + 1
    );
    let filas =
        c.bd.prepare(&sql)?
            .query_map(
                params![id, desde, corte, p.al_menos(Rol::Docente), p.id],
                |f| {
                    Ok((
                        f.get::<_, f64>(0)?,
                        f.get::<_, String>(1)?,
                        f.get::<_, String>(2)?,
                        f.get::<_, Option<i64>>(3)?,
                        f.get::<_, Option<i64>>(4)?,
                        f.get::<_, Option<i64>>(5)?,
                    ))
                },
            )?
            .collect::<rusqlite::Result<Vec<_>>>()?;
    let mas = filas.len() > PAGINA;
    let (mut vistos, mut lista) = (HashMap::new(), Vec::new());
    for (cuando, tipo, dato, quien, de, a) in filas.into_iter().take(PAGINA) {
        let frase = match (tipo.as_str(), de, a) {
            ("dueno", Some(de), Some(a)) => format!(
                "Cambió de dueño: de {} a {}.",
                nombrar(c.bd, p, de, &mut vistos)?,
                nombrar(c.bd, p, a, &mut vistos)?
            ),
            _ => texto(&tipo, &dato),
        };
        let por = match quien {
            Some(q) => nombrar(c.bd, p, q, &mut vistos)?,
            None => String::new(),
        };
        lista.push(json!({"cuando":cuando,"tipo":tipo,"texto":frase,"quien":por}));
    }
    Ok(json!({"apuntes":lista,"mas":mas,"desde":desde}))
}

#[cfg(test)]
mod pruebas {
    use super::*;

    /// Lo que pasa solo, sin que nadie dé una orden: motivo, fallos y avisos.
    #[test]
    fn lo_que_pasa_solo_lleva_su_motivo_y_nadie_lo_firma() {
        let bd = Connection::open_in_memory().unwrap();
        bd.execute_batch("PRAGMA foreign_keys=OFF;").unwrap();
        bd.execute_batch(include_str!("puesta.sql")).unwrap();
        bd.execute_batch(include_str!("../escritura/propias.sql"))
            .unwrap();
        bd.execute_batch(PREPARAR).unwrap();
        bd.execute_batch(
            "INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
                VALUES('e','E',1,'p','u','v',1024,1,'aislada','apagado',1);
            UPDATE escritorios SET estado='listo' WHERE id='e';",
        )
        .unwrap();
        let antes = marca(&bd).unwrap();
        // Como el apagado automático: primero el estado y después el motivo.
        bd.execute_batch(
            "UPDATE escritorios SET estado='apagado' WHERE id='e';
            UPDATE escritorios SET aviso='Se ha parado solo.' WHERE id='e';
            UPDATE escritorios SET estado='listo',aviso='' WHERE id='e';
            UPDATE escritorios SET estado='error',aviso='No arranca.' WHERE id='e';
            UPDATE escritorios SET aviso='Otra cosa.' WHERE id='e';",
        )
        .unwrap();
        firmar(&bd, antes, 7).unwrap();
        let filas: Vec<(String, String, Option<i64>)> = bd
            .prepare("SELECT tipo,texto,quien FROM historia WHERE n>? ORDER BY n")
            .unwrap()
            .query_map([antes], |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)))
            .unwrap()
            .collect::<rusqlite::Result<_>>()
            .unwrap();
        let f = |a: &str, b: &str, c| (a.to_owned(), b.to_owned(), c);
        assert_eq!(
            filas,
            [
                f("parado", "Se ha parado solo.", None),
                f("encendido", "", Some(7)),
                f("error", "No arranca.", None),
                f("aviso", "Otra cosa.", None),
            ]
        );
    }
}
