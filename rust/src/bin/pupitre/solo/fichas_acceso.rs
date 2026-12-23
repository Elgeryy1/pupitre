//! Fichas de un solo uso y galletas de la entrada con un proveedor externo. En la base solo queda la huella de la ficha.
use super::*;
use base64ct::{Base64UrlUnpadded, Encoding};
use rusqlite::OptionalExtension;

pub(super) const IDA: &str = "vdi_ida";
pub(super) const ALTA: &str = "vdi_alta";
const CAMINO: &str = "/api/acceso";

pub(super) fn azar() -> String {
    Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>())
}

pub(super) fn nueva(
    bd: &Connection,
    tipo: &str,
    datos: &Value,
    dura: f64,
    persona: Option<i64>,
    ficha: &str,
) -> Result<(), Error> {
    let t = segundos()?;
    bd.execute("DELETE FROM fichas WHERE caduca<?", [t])?;
    if persona.is_none() {
        // Las piden desconocidos: con tope para que no llenen el disco.
        bd.execute(
            "DELETE FROM fichas WHERE tipo=?1 AND huella IN
             (SELECT huella FROM fichas WHERE tipo=?1 ORDER BY caduca DESC LIMIT -1 OFFSET 3000)",
            [tipo],
        )?;
    }
    bd.execute(
        "INSERT INTO fichas VALUES(?,?,?,?,?)",
        params![
            sesion::sha256(&format!("{tipo}:{ficha}")),
            tipo,
            persona,
            datos.to_string(),
            t + dura
        ],
    )?;
    Ok(())
}

/// La devuelve y la borra en la misma transacción: no se puede gastar dos veces.
pub(super) fn usar(
    bd: &Connection,
    tipo: &str,
    ficha: &str,
) -> Result<Option<(Option<i64>, Value)>, Error> {
    if ficha.chars().count() >= 200 {
        return Ok(None);
    }
    let huella = sesion::sha256(&format!("{tipo}:{ficha}"));
    let fila = bd
        .query_row(
            "SELECT persona,datos FROM fichas WHERE huella=? AND tipo=? AND caduca>?",
            params![huella, tipo, segundos()?],
            |r| Ok((r.get(0)?, r.get::<_, String>(1)?)),
        )
        .optional()?;
    let Some((persona, datos)) = fila else {
        return Ok(None);
    };
    bd.execute("DELETE FROM fichas WHERE huella=?", [huella])?;
    Ok(Some((persona, serde_json::from_str(&datos)?)))
}

/// Sus datos, sin gastarla.
pub(super) fn ver(bd: &Connection, tipo: &str, ficha: &str) -> Result<Option<Value>, Error> {
    if ficha.chars().count() >= 200 {
        return Ok(None);
    }
    let datos = bd
        .query_row(
            "SELECT datos FROM fichas WHERE huella=? AND tipo=? AND caduca>?",
            params![
                sesion::sha256(&format!("{tipo}:{ficha}")),
                tipo,
                segundos()?
            ],
            |r| r.get::<_, String>(0),
        )
        .optional()?;
    Ok(datos.map(|d| serde_json::from_str(&d)).transpose()?)
}

pub(super) fn leer_galleta<'a>(h: &'a hyper::HeaderMap, nombre: &str) -> &'a str {
    h.get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|s| s.split(';'))
        .filter_map(|v| v.trim().split_once('='))
        .rfind(|(k, _)| *k == nombre)
        .map_or("", |(_, v)| v.trim_matches('"'))
}

/// «Lax» y no «Strict»: tiene que volver con el navegador desde la página del proveedor.
pub(super) fn poner_galleta(
    r: &mut Respuesta,
    nombre: &str,
    valor: &str,
    dura: u32,
) -> Result<(), Error> {
    r.headers_mut().append(
        header::SET_COOKIE,
        format!("{nombre}={valor}; HttpOnly; Max-Age={dura}; Path={CAMINO}; SameSite=Lax")
            .parse()?,
    );
    Ok(())
}

pub(super) fn quitar_galleta(r: &mut Respuesta, nombre: &str) -> Result<(), Error> {
    r.headers_mut().append(
        header::SET_COOKIE,
        format!(r#"{nombre}=""; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path={CAMINO}"#)
            .parse()?,
    );
    Ok(())
}

/// A una ruta fija del portal o a la dirección guardada de un proveedor, nunca a una que llegue en la petición.
pub(super) fn salta(donde: &str) -> Result<Respuesta, Error> {
    let mut r = texto(StatusCode::SEE_OTHER, "text/plain", Vec::new());
    r.headers_mut().remove(header::CONTENT_TYPE);
    archivos::cabeceras(&mut r, "no-store");
    r.headers_mut().insert(header::LOCATION, donde.parse()?);
    Ok(r)
}

#[test]
fn fichas_de_un_solo_uso() -> Result<(), Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch("CREATE TABLE fichas(huella TEXT PRIMARY KEY,tipo TEXT,persona INTEGER,datos TEXT,caduca REAL)")?;
    let datos = json!({"prov":"a"});
    nueva(&bd, "ida", &datos, 60., Some(3), "una")?;
    let guardada: String = bd.query_row("SELECT huella FROM fichas", [], |f| f.get(0))?;
    assert_ne!(guardada, "una");
    assert!(usar(&bd, "llegada", "una")?.is_none() && usar(&bd, "ida", "otra")?.is_none());
    assert_eq!(usar(&bd, "ida", "una")?, Some((Some(3), datos.clone())));
    assert!(usar(&bd, "ida", "una")?.is_none());
    nueva(&bd, "ida", &datos, -1., None, "pasada")?;
    assert!(usar(&bd, "ida", "pasada")?.is_none());
    Ok(())
}
