//! Suspender: la memoria se guarda en un archivo del almacén y al iniciar se sigue donde se estaba.
//! Con un escritorio suspendido su disco no se toca: cargar esa memoria sobre otro disco lo estropearía. Por eso, fuera de iniciar,
//! descartar y eliminar, todo lo demás se rechaza, y lo que aun así lo saque de «suspendido» descarta la memoria y lo dice.
use super::*;
use personas::conflicto;
use rusqlite::OptionalExtension;
use sesion::consultas::{cuota_guardada, cuota_personal, uso_cuota};
use std::collections::BTreeSet;

pub(super) const SUSPENDIDO: &str =
    "Está suspendido. Inícialo y páralo antes, o descarta lo que quedó abierto.";
pub(super) const DESCARTADO: &str = "Se ha descartado lo que quedó abierto al suspender.";
/// Lo que ocupan los aparatos además de la memoria, por arriba.
const APARATOS: i64 = 256;

/// Lo guardado de un escritorio: archivo y sello de sus discos.
pub(super) fn guardado(bd: &Connection, id: &str) -> Result<Option<(String, String)>, Error> {
    Ok(bd
        .query_row(
            "SELECT archivo,sello FROM suspendidos WHERE escritorio=?",
            [id],
            |f| Ok((f.get(0)?, f.get(1)?)),
        )
        .optional()?)
}

/// Cambia con cada escritura en su disco.
pub(super) fn sello(bd: &Connection, m: &dyn Motor, id: &str) -> Result<String, Error> {
    let volumen: String =
        bd.query_row("SELECT volumen FROM escritorios WHERE id=?", [id], |f| {
            f.get(0)
        })?;
    Ok(m.contenido(&volumen)?.map_or(String::new(), |c| c.sello))
}

/// Por qué no se puede guardar la memoria de ese escritorio, aunque esté en marcha.
pub(super) fn motivo(bd: &Connection, id: &str) -> Result<Option<String>, Error> {
    let (temporal, tpm): (bool, bool) = bd.query_row(
        "SELECT temporal,tpm FROM escritorios WHERE id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?;
    if temporal {
        return Ok(Some("Es de usar y tirar: al pararse se elimina.".into()));
    }
    if tpm {
        return Ok(Some("Tiene TPM, y su memoria no se puede guardar.".into()));
    }
    let hay = |sql: &str| -> Result<bool, Error> { Ok(bd.prepare(sql)?.exists([id])?) };
    // La que tiene puesta sigue suya aunque se le haya desmarcado en marcha.
    if hay("SELECT 1 FROM graficas_puestas WHERE escritorio=?")? {
        return Ok(Some(
            "Tiene una tarjeta gráfica cedida, y con ella no se puede guardar la memoria.".into(),
        ));
    }
    let aparato: Option<String> = bd
        .query_row(
            "SELECT r.nombre FROM usa u JOIN recursos r ON r.id=u.recurso WHERE u.escritorio=? AND r.id<>'memoria' LIMIT 1",
            [id],
            |f| f.get(0),
        )
        .optional()?;
    if let Some(a) = aparato {
        return Ok(Some(format!(
            "Usa «{a}», y con ese aparato no se puede guardar la memoria."
        )));
    }
    if hay("SELECT 1 FROM examen_puestos WHERE escritorio=? AND fase<>'hecho'")? {
        return Ok(Some("Es de un examen.".into()));
    }
    if hay("SELECT 1 FROM maquinas_turno WHERE escritorio=? AND aviso=''")? {
        return Ok(Some("Está esperando a guardarse para una entrega.".into()));
    }
    Ok(None)
}

/// Lo que puede llegar a ocupar su archivo.
fn peso(bd: &Connection, id: &str) -> Result<i64, Error> {
    let ram: i64 = bd.query_row("SELECT ram FROM escritorios WHERE id=?", [id], |f| f.get(0))?;
    Ok((ram + APARATOS) << 20)
}
fn en_gb(bytes: i64) -> i64 {
    (bytes + motor::GIB - 1) / motor::GIB
}

/// Sitio en el servidor y en la cuota de disco de su dueño, contando lo peor.
fn sitio(
    bd: &Connection,
    m: &dyn Motor,
    id: &str,
    bytes: i64,
) -> Result<Option<(StatusCode, String)>, Error> {
    let apartado: i64 = bd.query_row(
        "SELECT coalesce(sum(s.bytes),0) FROM suspendidos s JOIN escritorios e ON e.id=s.escritorio WHERE e.estado='suspendiendo'
         AND (SELECT nodo FROM nodo_escritorios WHERE escritorio=e.id) IS (SELECT nodo FROM nodo_escritorios WHERE escritorio=?)",
        [id],
        |f| f.get(0),
    )?;
    // La de un escritorio de otro servidor se guarda allí; la del resto, siempre en el almacén principal.
    let libre = match nodos::de(bd, id)? {
        Some(n) => m.red().map_or(0, |r| r.vista(n).disco_libre),
        None => m.espacio_principal()?.1,
    };
    if libre - apartado - bytes < espacio::MARGEN {
        return Ok(Some((
            StatusCode::INSUFFICIENT_STORAGE,
            "No hay sitio en el servidor para guardar su memoria.".into(),
        )));
    }
    let (dueno, rol, categoria, grupo, nombre): (i64, String, String, String, String) = bd.query_row(
        "SELECT p.id,p.rol,p.categoria,p.grupo,p.nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?, f.get(4)?)),
    )?;
    let p = Persona {
        id: dueno,
        categoria,
        rol: serde_json::from_value(json!(rol))?,
    };
    if p.rol == Rol::Admin {
        return Ok(None);
    }
    let pasa = |lim: &Value, uso: &Value| {
        lim["disco"]
            .as_i64()
            .is_some_and(|n| uso["disco"].as_i64().unwrap_or(0) + en_gb(bytes) > n)
    };
    let mia = cuota_personal(bd, &p)?;
    let mut de = pasa(&mia["cuota"], &mia["uso"]).then(|| nombre.clone());
    for (ambito, clave, g) in [
        (
            "limite-grupo",
            format!("{}/{grupo}", p.categoria),
            Some(grupo.as_str()),
        ),
        ("limite-categoria", p.categoria.clone(), None),
    ] {
        if de.is_some() || g == Some("") {
            continue;
        }
        let lim = cuota_guardada(bd, ambito, &clave)?;
        if !lim["disco"].is_null() && pasa(&lim, &uso_cuota(bd, None, &p.categoria, g, false)?) {
            de = Some(g.map_or("la categoría".into(), |g| format!("el grupo {g}")));
        }
    }
    Ok(de.map(|de| {
        (
            StatusCode::CONFLICT,
            format!(
                "No cabe en el disco de {de}: su memoria ocupa hasta {} GB.",
                en_gb(bytes)
            ),
        )
    }))
}

/// Lo que lo impide en el servidor de un escritorio que no es del principal.
fn en_su_nodo(bd: &Connection, m: &dyn Motor, id: &str) -> Result<Option<String>, Error> {
    let Some(nodo) = nodos::de(bd, id)? else {
        return Ok(None);
    };
    let v = m.red().map(|r| r.vista(nodo)).unwrap_or_default();
    Ok(if !v.conectado {
        Some(nodos::SIN_CONEXION.into())
    } else if !v.puede.contains("suspender") {
        Some(nodos::ordenes::ANTIGUO.into())
    } else {
        None
    })
}

/// Deja el escritorio suspendiéndose, o ya suspendido si el motor no tarda. Si no puede ser, dice por qué.
pub(super) fn pedir(
    bd: &Connection,
    m: &mut dyn Motor,
    id: &str,
    ahora: f64,
) -> Result<Option<(StatusCode, String)>, Error> {
    let (estado, uuid): (String, String) = bd.query_row(
        "SELECT estado,uuid FROM escritorios WHERE id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?;
    if estado != "listo" {
        return Ok(Some((
            StatusCode::CONFLICT,
            "Solo se puede suspender un escritorio en marcha.".into(),
        )));
    }
    let no = match motivo(bd, id)? {
        Some(por) => Some(por),
        None => en_su_nodo(bd, m, id)?,
    };
    if let Some(por) = no {
        return Ok(Some((StatusCode::CONFLICT, por)));
    }
    let bytes = peso(bd, id)?;
    if let Some(no) = sitio(bd, m, id, bytes)? {
        return Ok(Some(no));
    }
    // Un nombre nuevo cada vez: el de antes puede estar aún pendiente de borrarse.
    let archivo = format!("{}-{}-memoria.save", m.prefijo(), crear::clave());
    soltar(bd, id)?;
    bd.execute(
        "INSERT INTO suspendidos(escritorio,archivo,bytes,desde) VALUES(?,?,?,?)",
        params![id, archivo, bytes, ahora],
    )?;
    m.suspender(&uuid, &archivo)?;
    bd.execute(
        "UPDATE escritorios SET estado='suspendiendo',aviso='' WHERE id=?",
        [id],
    )?;
    if !m.tarda_en(&uuid) {
        let sello = sello(bd, m, id)?;
        confirmar(bd, id, &sello, bytes, ahora)?;
    }
    Ok(None)
}

/// La memoria ya está entera en su archivo.
pub(super) fn confirmar(
    bd: &Connection,
    id: &str,
    sello: &str,
    bytes: i64,
    ahora: f64,
) -> Result<(), Error> {
    bd.execute(
        "UPDATE suspendidos SET sello=?,bytes=?,desde=? WHERE escritorio=?",
        params![sello, bytes, ahora, id],
    )?;
    bd.execute(
        "UPDATE escritorios SET estado='suspendido',encendido=NULL,tocado=? WHERE id=?",
        params![ahora, id],
    )?;
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![ahora, id],
    )?;
    Ok(())
}

/// El archivo pasa a lo que sobra, que se borra aparte y aguanta una caída.
pub(super) fn soltar(bd: &Connection, id: &str) -> Result<(), Error> {
    bd.execute(
        "INSERT OR IGNORE INTO sobrantes SELECT archivo FROM suspendidos WHERE escritorio=?",
        [id],
    )?;
    bd.execute("DELETE FROM suspendidos WHERE escritorio=?", [id])?;
    Ok(())
}

/// Quien lo ha pedido tira lo que quedó abierto: el escritorio queda parado.
pub(super) fn descartar(bd: &Connection, id: &str) -> Result<(), Error> {
    soltar(bd, id)?;
    enchufes::soltar(bd, id)?;
    bd.execute(
        "UPDATE escritorios SET estado='apagado',aviso='' WHERE id=? AND estado='suspendido'",
        [id],
    )?;
    Ok(())
}

/// Lo guardado que ya no se va a usar: la memoria ya cargada, y la de lo que ha cambiado por otro camino (un examen, una entrega,
/// la papelera). `quietas` dice de un uuid si no tiene ninguna orden pendiente.
pub(super) fn repasar(
    bd: &Connection,
    vivos: &BTreeSet<String>,
    quieta: &dyn Fn(&str) -> bool,
) -> Result<(), Error> {
    let filas = bd
        .prepare("SELECT s.escritorio,coalesce(e.estado,''),coalesce(e.uuid,'') FROM suspendidos s LEFT JOIN escritorios e ON e.id=s.escritorio")?
        .query_map([], |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)))?
        .collect::<rusqlite::Result<Vec<(String, String, String)>>>()?;
    for (id, estado, uuid) in filas {
        match estado.as_str() {
            "suspendiendo" | "suspendido" => {}
            // Recuperándose. Con la máquina ya en marcha y sin órdenes pendientes, la memoria ya está cargada.
            "arrancando" if !(vivos.contains(&uuid) && quieta(&uuid)) => {}
            "arrancando" | "listo" => soltar(bd, &id)?,
            _ => {
                soltar(bd, &id)?;
                if !vivos.contains(&uuid) {
                    enchufes::soltar(bd, &id)?;
                }
                if !matches!(estado.as_str(), "" | "papelera" | "desechando" | "borrando") {
                    bd.execute(
                        "UPDATE escritorios SET aviso=trim(aviso||' '||?) WHERE id=?",
                        [DESCARTADO, &id],
                    )?;
                }
            }
        }
    }
    Ok(())
}

/// Lo que se enseña antes de suspender: cuánto puede ocupar o por qué no se puede.
pub(super) fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    if let Err(f) = escritorios::suyo(c, id, "ver")? {
        return Ok(f);
    }
    let bytes = peso(c.bd, id)?;
    let no = match motivo(c.bd, id)? {
        Some(m) => Some(m),
        None => en_su_nodo(c.bd, c.motor, id)?,
    };
    let por = match no {
        Some(m) => Some(m),
        None => sitio(c.bd, c.motor, id, bytes)?.map(|n| n.1),
    };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"motivo": por, "gb": en_gb(bytes)}),
        None,
    ))
}

/// «suspender» y «descartar», con el permiso ya mirado.
pub(super) fn ordenar(
    c: &mut Contexto<'_>,
    accion: &str,
    estado: &str,
    nombre: &str,
    usuario: &str,
) -> Result<Cambio, Error> {
    let id = c.camino[1];
    if accion == "descartar" {
        if estado != "suspendido" {
            return Ok(conflicto("No está suspendido."));
        }
        descartar(c.bd, id)?;
        return Ok(Cambio::bien(&format!(
            "Descarta lo abierto de «{nombre}» de {usuario}"
        )));
    }
    Ok(match pedir(c.bd, c.motor, id, c.ahora)? {
        Some((codigo, m)) => Cambio::fallo(codigo, &m),
        None => Cambio::bien(&format!("Suspende «{nombre}» de {usuario}")),
    })
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn con_una_grafica_cedida_no_se_suspende() -> Result<(), Error> {
        let bd = Connection::open_in_memory()?;
        bd.execute_batch(
            "CREATE TABLE escritorios(id TEXT, temporal INTEGER, tpm INTEGER);CREATE TABLE usa(escritorio TEXT, recurso TEXT);
            CREATE TABLE recursos(id TEXT, nombre TEXT);CREATE TABLE examen_puestos(escritorio TEXT, fase TEXT);
            CREATE TABLE maquinas_turno(escritorio TEXT, aviso TEXT);CREATE TABLE graficas_puestas(direccion TEXT, escritorio TEXT);
            CREATE TABLE nodo_escritorios(escritorio TEXT, nodo INTEGER);
            INSERT INTO escritorios VALUES('a',0,0),('b',0,0);INSERT INTO graficas_puestas VALUES('0000:01:00.0','b');",
        )?;
        assert_eq!(motivo(&bd, "a")?, None);
        assert!(motivo(&bd, "b")?.is_some_and(|m| m.contains("tarjeta gráfica")));
        Ok(())
    }
}
