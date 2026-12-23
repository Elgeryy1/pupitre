use super::*;
use base64ct::{Base64UrlUnpadded, Encoding};
use personas::conflicto;
use rusqlite::OptionalExtension;

fn abrir(c: &Contexto<'_>, id: i64, fin: f64, suplente: bool) -> Result<(String, Cambio), Error> {
    let ficha = Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>());
    let h = sesion::sha256(&ficha);
    let marca = sesion::sha256(&format!("marca:{ficha}"));
    let caduca = if suplente {
        fin
    } else {
        fin.min(c.ahora + entrada::plazos(c.bd)?.1 as f64)
    };
    c.bd.execute(
        "INSERT INTO sesiones(huella,persona,caduca) VALUES(?,?,?)",
        params![h, id, caduca],
    )?;
    if !suplente {
        c.bd.execute(
            "INSERT INTO plazos(huella,fin) VALUES(?,?)",
            params![h, fin],
        )?;
    }
    c.bd.execute(
        "UPDATE accesos SET direccion=? WHERE huella=?",
        params![c.ip.to_string(), h],
    )?;
    let mut cambio = Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"marca":&marca[..24]}),
        None,
    );
    entrada::galleta(&mut cambio.respuesta, &ficha, (fin - c.ahora) as u64)?;
    Ok((h, cambio))
}

pub(super) fn ver(c: &Contexto<'_>, otra: Persona, usuario: String) -> Result<Cambio, Error> {
    if otra.rol == Rol::Admin {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "No se puede ver el portal como otra cuenta de administración.",
        ));
    }
    if !c
        .bd
        .query_row("SELECT activa FROM personas WHERE id=?", [otra.id], |r| {
            r.get::<_, bool>(0)
        })?
    {
        return Ok(conflicto("Esa cuenta está desactivada."));
    }
    let (h, mut cambio) = abrir(c, otra.id, c.ahora + 3600., true)?;
    c.bd.execute(
        "INSERT INTO suplencias VALUES(?,?,?)",
        params![h, c.persona.id, c.huella],
    )?;
    c.bd.execute(
        "UPDATE accesos SET suplente=(SELECT usuario FROM personas WHERE id=?) WHERE huella=?",
        params![c.persona.id, h],
    )?;
    cambio.registro = Some(format!("Ve el portal como {usuario}"));
    Ok(cambio)
}

pub(super) fn volver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some((id,fin))=c.bd.query_row("SELECT x.admin,CASE WHEN s.caduca IS NOT NULL AND a.activa=1 AND a.rol='admin' THEN coalesce(z.fin,s.caduca) END
        FROM suplencias x JOIN personas a ON a.id=x.admin LEFT JOIN sesiones s ON s.huella=x.volver AND s.persona=x.admin AND s.caduca>?
        LEFT JOIN plazos z ON z.huella=s.huella WHERE x.huella=?",params![c.ahora,c.huella],|r|Ok((r.get::<_,i64>(0)?,r.get::<_,Option<f64>>(1)?))).optional()? else{
        return Ok(conflicto("No estás viendo el portal como otra persona."))
    };
    c.bd.execute("INSERT INTO registro(cuando,quien,que,persona,rol,categoria)
        SELECT ?,a.usuario,'Deja de ver el portal como '||p.usuario,a.id,a.rol,a.categoria FROM personas a JOIN personas p ON p.id=? WHERE a.id=?",params![c.ahora,c.persona.id,id])?;
    // El disparador cierra también la sesión original. Nunca se reutiliza su ficha.
    let salida = cerrar(c.bd, c.huella, None)?;
    match fin.filter(|t| *t > c.ahora) {
        Some(fin) => Ok(abrir(c, id, fin, false)?.1),
        None => Ok(Cambio {
            respuesta: salida,
            registro: None,
        }),
    }
}
