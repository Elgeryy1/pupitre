//! La copia temporal pertenece a quien revisa. Los discos entregados se conservan.
use super::*;
pub(in crate::solo) mod comprobar;
pub(in crate::solo) mod detalle;
pub(in crate::solo) mod devolver;
pub(in crate::solo) mod entregar;
pub(in crate::solo) mod peticiones;
pub(in crate::solo) mod vigilar;
use sesion::consultas::{filas, ve_entrega};

pub(super) const DISCOS: [&str; 3] = ["disco", "disco2", "nvram"];
pub(super) const MARGEN: i64 = 5 * motor::GIB;

pub(super) fn ocupado(m: &dyn Motor, v: &str) -> i64 {
    if v.is_empty() {
        return 0;
    }
    if let Ok(Some(c)) = m.contenido(v) {
        return i64::try_from(if c.ocupado > 0 { c.ocupado } else { c.largo }).unwrap_or(i64::MAX);
    }
    m.medida(v).map_or(0, |d| d.ocupado)
}

#[derive(serde::Deserialize)]
struct Equipo {
    ram: i64,
    cpu: i64,
    so: String,
    firmware: String,
    tpm: i64,
    disco_bus: String,
    tarjeta_red: String,
    video: String,
    disco2_gb: i64,
}

pub(in crate::solo) fn maquina(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[2];
    let bd = c.bd;
    let Some(x) = filas(
        bd,
        "SELECT pedida,nombre,borrada,equipo,disco,disco2 FROM maquinas_entregadas WHERE id=?",
        [id],
    )?
    .pop() else {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa entrega no existe. Puede que se haya sustituido por otra más nueva.",
        ));
    };
    let Some(q) = peticion(
        c,
        x["pedida"]
            .as_str()
            .ok_or("Falta la petición de entrega.")?,
    )?
    else {
        return Ok(oculta());
    };
    if !x["borrada"].is_null() {
        return Ok(conflicto(
            "Esta máquina ya se ha borrado. Solo queda el recibo.",
        ));
    }
    let autor = x["nombre"].as_str().ok_or("Falta el nombre.")?;
    let titulo = q["titulo"].as_str().ok_or("Falta el título.")?;
    if c.camino.len() == 3 {
        soltar(bd, id)?;
        bd.execute(
            "UPDATE maquinas_entregadas SET disco='',disco2='',nvram='',borrada=? WHERE id=?",
            params![c.ahora, id],
        )?;
        return Ok(Cambio::bien(&format!(
            "Borra la máquina entregada por {autor} en «{titulo}»"
        )));
    }
    let red = c
        .datos
        .get("red")
        .map_or("aislada", |v| v.as_str().unwrap_or_default())
        .to_owned();
    let nota = if red == "internet" {
        ", con internet"
    } else {
        ""
    };
    let n = match abrir_copia(c, id, &red)? {
        Ok(n) => n,
        Err(f) => return Ok(f),
    };
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"id":n}),
        Some(format!(
            "Abre una copia de la entrega de {autor} en «{titulo}»{nota}"
        )),
    ))
}

/// Escritorio nuevo de quien lo pide, de usar y tirar, con una copia de la entrega. Antes se comprueba si puede verla.
pub(in crate::solo) fn abrir_copia(
    c: &mut Contexto<'_>,
    id: &str,
    red: &str,
) -> Result<Result<String, Cambio>, Error> {
    let (bd, p) = (c.bd, c.persona);
    let (autor, equipo): (String, String) = bd.query_row(
        "SELECT nombre,equipo FROM maquinas_entregadas WHERE id=? AND borrada IS NULL",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let eq: Equipo = serde_json::from_str(&equipo)?;
    if !matches!(red, "internet" | "aislada")
        // La memoria es la que tenía la máquina entregada: puede ser la de una mínima.
        || !(minimas::NORMALES.contains(&eq.ram) || minimas::MINIMAS.contains(&eq.ram))
        || !(1..=4).contains(&eq.cpu)
    {
        return Ok(Err(mal("Revisa la memoria, los procesadores y la red.")));
    }
    let (disco, disco2): (String, String) = bd.query_row(
        "SELECT disco,disco2 FROM maquinas_entregadas WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if !entregar::cabe(c.motor, &disco, &disco2)? {
        return Ok(Err(Cambio::fallo(
            StatusCode::INSUFFICIENT_STORAGE,
            entregar::SIN_SITIO,
        )));
    }
    if let Some((n,r))=bd.query_row("SELECT id,red FROM escritorios WHERE entrega=? AND dueno=? AND estado NOT IN('papelera','desechando','borrando')",params![id,p.id],|r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?))).optional()?{
        return Ok(if r==red{Ok(n)}else{Err(conflicto("Ya tienes abierta una copia con otra red. Ciérrala antes."))});
    }
    if let Some(mensaje) = memoria(bd, minimas::coste(eq.ram))? {
        return Ok(Err(conflicto(mensaje)));
    }
    let (nombre, grupo): (String, String) = bd.query_row(
        "SELECT nombre,grupo FROM personas WHERE id=?",
        [p.id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if bd
        .prepare("SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?")?
        .exists([p.id.to_string()])?
    {
        return Ok(Err(conflicto(&format!(
            "La cuenta de {nombre} se está eliminando. Espera un momento."
        ))));
    }
    if let Some(f) = limites(c, p, &grupo, &nombre, 0, true, Alta::Entrega)? {
        return Ok(Err(f));
    }
    let n = clave();
    let prefijo = format!("{}-{n}", c.motor.prefijo());
    let segundo = if eq.disco2_gb > 0 {
        format!("{prefijo}-d2.qcow2")
    } else {
        String::new()
    };
    let vars = if eq.firmware == "bios" {
        String::new()
    } else {
        format!("{prefijo}-{}-vars.fd", &clave()[..8])
    };
    let titulo: String = format!("Entrega de {autor}").chars().take(40).collect();
    bd.execute("INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,entrega,temporal,apagar_inactivo,so,firmware,tpm,disco_bus,tarjeta_red,video,disco2,disco2_gb,nvram,detalle)
      VALUES(?,?,?,?,'sin-plantilla',?,?,?,?,?,'creando',?,?,1,60,?,?,?,?,?,?,?,?,?,'Copia de una entrega. Al pararla se borra; la entrega no cambia.')",
      params![n,titulo,p.id,p.id,uuid(),format!("{prefijo}-g1.qcow2"),eq.ram,eq.cpu,red,c.ahora,id,eq.so,eq.firmware,eq.tpm,eq.disco_bus,eq.tarjeta_red,eq.video,segundo,eq.disco2_gb,vars])?;
    if c.motor.tarda() {
        let (que, encender) = (central::Que::Estado, true);
        c.motor.encargar(&n, central::Encargo { que, encender });
    } else {
        copiar(bd, c.motor, &n, false)?;
        escritorios::intentar(c, &n)?;
    }
    Ok(Ok(n))
}

// La apertura se rechaza antes del alta si no hay memoria para la copia.
fn memoria(bd: &Connection, ram: i64) -> Result<Option<&'static str>, Error> {
    let maximo = std::env::var("VDI_RAM_MAX")
        .unwrap_or_else(|_| "16384".into())
        .parse::<i64>()?;
    let (usada, pendiente): (i64, i64) = bd.query_row(
        &format!(
            "SELECT coalesce(sum{c},0),coalesce(sum{c} FILTER(WHERE estado='arrancando'),0) FROM escritorios
             WHERE estado IN ('arrancando','listo','apagando','guardando','suspendiendo') AND {a}",
            c = minimas::COSTE,
            a = nodos::AQUI
        ),
        [],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if usada + ram > maximo {
        return Ok(Some(
            "No queda memoria para otro escritorio. Para alguno e inténtalo de nuevo.",
        ));
    }
    let libre = encendido::libre()?;
    Ok((libre - pendiente - ram < 3072)
        .then_some("El servidor va justo de memoria ahora mismo. Apaga algún escritorio."))
}

pub(super) fn copiar(
    bd: &Connection,
    m: &mut dyn Motor,
    id: &str,
    retomar: bool,
) -> Result<(), Error> {
    let pares=bd.query_row("SELECT x.disco,e.volumen,x.disco2,e.disco2,x.nvram,e.nvram FROM escritorios e JOIN maquinas_entregadas x ON x.id=e.entrega WHERE e.id=? AND x.borrada IS NULL AND e.estado='creando' AND e.temporal=1",
        [id],|r|Ok([(r.get::<_,String>(0)?,r.get::<_,String>(1)?),(r.get(2)?,r.get(3)?),(r.get(4)?,r.get(5)?)]))?;
    let mut referencias = bd.prepare(&format!(
        "SELECT count(*) FROM ({}) WHERE volumen=?",
        motor::REFERENCIAS
    ))?;
    for (i, (origen, destino)) in pares.iter().enumerate() {
        // El segundo disco y las variables pueden no haber nacido al entregar.
        if i > 0 && (origen.is_empty() || destino.is_empty()) {
            continue;
        }
        if !m.propio(origen)
            || !m.propio(destino)
            || !destino.starts_with(&format!("{}-{id}-", m.prefijo()))
            || referencias.query_row([destino], |r| r.get::<_, i64>(0))? != 1
        {
            return Err("Disco de entrega no disponible.".into());
        }
        if retomar {
            m.borrar_resto(destino)?
        }
        m.copiar_capa(origen, destino)?;
    }
    bd.execute(
        "UPDATE escritorios SET estado='apagado',aviso='' WHERE id=?",
        [id],
    )?;
    Ok(())
}

fn peticion(c: &Contexto<'_>, id: &str) -> Result<Option<Value>, Error> {
    let q = filas(c.bd, "SELECT * FROM maquinas_pedidas WHERE id=?", [id])?.pop();
    if let Some(q) = q
        && ve_entrega(c.bd, c.persona, &q)?
    {
        return Ok(Some(q));
    }
    Ok(None)
}

fn oculta() -> Cambio {
    Cambio::fallo(StatusCode::NOT_FOUND, "Esa entrega no existe.")
}

pub(in crate::solo) fn soltar(bd: &Connection, id: &str) -> Result<(), Error> {
    bd.execute(
        "INSERT OR IGNORE INTO sobrantes(volumen)
        SELECT disco FROM maquinas_entregadas WHERE id=?1 AND disco<>''
        UNION ALL SELECT disco2 FROM maquinas_entregadas WHERE id=?1 AND disco2<>''
        UNION ALL SELECT nvram FROM maquinas_entregadas WHERE id=?1 AND nvram<>''",
        [id],
    )?;
    Ok(())
}

pub(in crate::solo) fn quitar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let bd = c.bd;
    let Some(q) = peticion(c, id)? else {
        return Ok(oculta());
    };
    if bd
        .prepare("SELECT 1 FROM maquinas_turno WHERE pedida=? AND aviso=''")?
        .exists([id])?
    {
        return Ok(conflicto(
            "Se está guardando alguna máquina. Espera un momento.",
        ));
    }
    let vivas = bd
        .prepare("SELECT id FROM maquinas_entregadas WHERE pedida=? AND borrada IS NULL")?
        .query_map([id], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let n = vivas.len();
    if n > 0
        && sesion::consultas::parametros(c.uri)
            .is_none_or(|p| p.get("maquinas").is_none_or(|v| v != "1"))
    {
        return Ok(conflicto(&format!(
            "Se borrarían {n} máquinas entregadas. Confirma que ya no hacen falta."
        )));
    }
    for i in vivas {
        soltar(bd, &i)?
    }
    bd.execute("DELETE FROM maquinas_entregadas WHERE pedida=?", [id])?;
    bd.execute("DELETE FROM maquinas_pedidas WHERE id=?", [id])?;
    let titulo = q["titulo"].as_str().ok_or("Falta el título.")?;
    Ok(Cambio::bien(&format!(
        "Elimina la entrega «{titulo}» y sus {n} máquinas"
    )))
}

pub(in crate::solo) fn ajustes(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(dias @ 7..=1095) = c.datos["dias"].as_i64() else {
        return Ok(mal("Elige entre 7 días y 3 años."));
    };
    c.bd.execute(
        "INSERT OR REPLACE INTO ajustes(clave,valor) VALUES('entregas',?)",
        [json!({"dias":dias}).to_string()],
    )?;
    Ok(Cambio::bien(&format!(
        "Guarda las máquinas entregadas {dias} días"
    )))
}
