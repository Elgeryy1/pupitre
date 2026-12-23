//! Guarda la primera versión de una plantilla con el motor de pruebas.
use super::*;
use personas::{conflicto, mal};
use sesion::consultas::filas;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!((m, camino), (&Method::POST, ["plantillas"]))
        .then(|| Ruta::nueva(Rol::Docente, guardar))
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.datos["escritorio"].as_str().unwrap_or_default();
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Ese escritorio no existe.");
    let Some(e) = filas(
        c.bd,
        "SELECT dueno,estado,uuid,volumen,nvram,so,windows,visores,
         json_object('so',so,'firmware',firmware,'tpm',tpm,'disco_bus',disco_bus,
         'tarjeta_red',tarjeta_red,'video',video) equipo FROM escritorios WHERE id=?",
        [id],
    )?
    .pop() else {
        return Ok(oculta());
    };
    if !c
        .persona
        .alcanza(c.bd, e["dueno"].as_i64().ok_or("Falta el dueño.")?)?
    {
        return Ok(oculta());
    }
    let estado = e["estado"].as_str().ok_or("Falta el estado.")?;
    if estado == "papelera" {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Ese escritorio está en la papelera.",
        ));
    }
    if let Some(fallo) = escritorios::ocupado(estado) {
        return Ok(fallo);
    }
    if let Some(fallo) = escritorios::examen(c, id)? {
        return Ok(fallo);
    }
    let nombre = match claves::texto(c.datos, "nombre", "el nombre de la plantilla", 40) {
        Ok(s) => s,
        Err(e) => return Ok(mal(&e)),
    };
    let detalle = match claves::opcional(c.datos, "detalle", "la descripción", 140) {
        Ok(s) => s,
        Err(e) => return Ok(mal(&e)),
    };
    if estado != "listo" {
        return Ok(conflicto(
            "Enciende el escritorio antes de guardarlo como plantilla.",
        ));
    }
    let grupo: String = c.bd.query_row(
        "SELECT grupo FROM personas WHERE id=?",
        [c.persona.id],
        |r| r.get(0),
    )?;
    if let Some(fallo) = crear::limites(c, c.persona, &grupo, "", 0, true, crear::Alta::Plantilla)?
    {
        return Ok(fallo);
    }
    if espacio::lleno(c.motor)? {
        return Ok(Cambio::fallo(
            StatusCode::INSUFFICIENT_STORAGE,
            espacio::LLENO,
        ));
    }
    if sesion::permiso(c.bd, c.huella)? == Some(sesion::Permiso::Asistente)
        && let Some(fallo) = referencia_api::ajeno(c, id)?
    {
        return Ok(fallo);
    }
    let windows = e["so"].as_str().is_some_and(|s| s.starts_with("win"));
    if windows && e["windows"] != "preparado" {
        return Ok(conflicto(
            "Antes de guardarlo como plantilla hay que preparar este Windows: ábrelo y haz doble clic en «Preparar este Windows», en el CD.",
        ));
    }
    let visores = if windows {
        e["visores"].as_str().filter(|s| !s.is_empty()).unwrap_or(
            r#"{"navegador":true,"programa":true,"rdp":false,"pantallas":1,"rdp_usuario":""}"#,
        )
    } else {
        ""
    };
    if !espacio::cabe(c.motor, e["volumen"].as_str().unwrap_or_default(), true)? {
        return Ok(conflicto(espacio::NO_QUEDA));
    }
    let t = format!("{:012x}", rand::random::<u64>() >> 16);
    let prefijo = c.motor.prefijo();
    let volumen = format!("{prefijo}-plantilla-{t}.qcow2");
    let arranque = e["nvram"]
        .as_str()
        .ok_or("Faltan las variables de arranque.")?;
    let nvram = if arranque.is_empty() {
        String::new()
    } else {
        format!(
            "{prefijo}-plantilla-{t}-{:08x}-vars.fd",
            rand::random::<u32>()
        )
    };
    let uuid = e["uuid"].as_str().ok_or("Falta el UUID.")?;
    let origen = e["volumen"].as_str().ok_or("Falta el disco de origen.")?;
    let equipo = e["equipo"].as_str().ok_or("Falta el perfil del equipo.")?;

    // El portal autónomo usa una copia del motor simulado que solo conserva si confirma SQLite.
    c.motor.apagar(uuid)?;
    c.motor.copiar_disco(origen, &volumen)?;
    if !nvram.is_empty() {
        c.motor.copiar_capa(arranque, &nvram)?;
    }
    c.bd.execute(
        "INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno,equipo,nvram,windows)
         VALUES(?,?,?,?,'lista',?,?,?,?,?)",
        params![
            t,
            nombre,
            detalle,
            volumen,
            c.ahora,
            c.persona.id,
            equipo,
            nvram,
            visores
        ],
    )?;
    c.bd.execute(
        "UPDATE escritorios SET estado='apagado',aviso='',encendido=NULL WHERE id=?",
        [id],
    )?;
    cerrar_uso(c.bd, id, c.ahora)?;
    let solicitado = c.datos["nombre"].as_str().unwrap_or(&nombre);
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(format!("Guarda la plantilla «{solicitado}»")),
    ))
}

fn cerrar_uso(bd: &Connection, id: &str, ahora: f64) -> Result<(), Error> {
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![ahora, id],
    )?;
    Ok(())
}
