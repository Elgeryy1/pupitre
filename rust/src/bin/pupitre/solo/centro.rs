//! Nombre y logotipo del centro. Van en `ajustes`, y así entran en las copias de seguridad.
//! Se ven sin haber entrado: esas dos respuestas no llevan nada más.
use super::*;
use base64ct::{Base64, Encoding};
use image::{DynamicImage, ImageDecoder, ImageFormat, ImageReader, Limits};
use std::io::Cursor;

/// En base64 cabe en el tope de una petición.
const MAX_LOGO: usize = 150 * 1024;
const MAX_LADO: u32 = 2000;
/// Lo que se guarda: el doble de lo que se llega a ver.
const ANCHO: u32 = 480;
const ALTO: u32 = 160;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::POST, ["centro"]) => Some(Ruta::nueva(Rol::Admin, guardar)),
        _ => None,
    }
}

/// `camino` es «centro» o «centro/logo».
pub(super) fn publico(bd: &Connection, camino: &str) -> Result<Respuesta, Error> {
    let centro = sesion::ajuste(bd, "centro")?;
    if camino == "centro" {
        let nombre = centro["nombre"].as_str().unwrap_or_default();
        let logo = centro["logo"].as_str().and(centro["version"].as_i64());
        return Ok(sesion::json_respuesta(
            StatusCode::OK,
            json!({"nombre": nombre, "logo": logo}),
        ));
    }
    let Some(logo) = centro["logo"].as_str() else {
        return Ok(error(StatusCode::NOT_FOUND, "No hay logotipo."));
    };
    let png = Base64::decode_vec(logo).map_err(|_| "El logotipo guardado no está bien.")?;
    let mut res = texto(StatusCode::OK, "image/png", png);
    // La página pide cada versión con su número.
    crate::archivos::cabeceras(&mut res, "private, max-age=86400");
    Ok(res)
}

/// La imagen que llega es hostil: se dibuja otra vez y de lo recibido no se guarda nada.
fn dibujar(d: &[u8]) -> Option<Vec<u8>> {
    use ImageFormat::{Jpeg, Png, WebP};
    let formato = image::guess_format(d).ok()?;
    if !matches!(formato, Png | Jpeg | WebP) || !portadas::entera(d, formato) {
        return None;
    }
    let mut lector = ImageReader::with_format(Cursor::new(d), formato);
    let mut limites = Limits::default();
    limites.max_alloc = Some(64 << 20);
    lector.limits(limites);
    let lector = lector.into_decoder().ok()?;
    let (w, h) = lector.dimensions();
    if !(1..=MAX_LADO).contains(&w) || !(1..=MAX_LADO).contains(&h) {
        return None;
    }
    let mut imagen = DynamicImage::from_decoder(lector).ok()?;
    if w > ANCHO || h > ALTO {
        imagen = imagen.thumbnail(ANCHO, ALTO);
    }
    let mut png = Vec::new();
    DynamicImage::from(imagen.to_rgba8())
        .write_to(&mut Cursor::new(&mut png), Png)
        .ok()?;
    Some(png)
}

/// Sin «logo» se queda el que había, y con null se quita. Sin nombre ni logotipo vuelve el de siempre.
fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let antes = sesion::ajuste(c.bd, "centro")?;
    let nombre = if c.datos["nombre"] == "" {
        String::new()
    } else {
        match claves::texto(c.datos, "nombre", "el nombre del centro", 60) {
            Ok(n) => n,
            Err(m) => return Ok(personas::mal(&m)),
        }
    };
    let (logo, version) = match c.datos.get("logo") {
        None => (antes["logo"].clone(), antes["version"].clone()),
        Some(Value::Null) => (Value::Null, Value::Null),
        Some(v) => {
            let png = v
                .as_str()
                .and_then(|s| Base64::decode_vec(s).ok())
                .filter(|d| d.len() <= MAX_LOGO)
                // Un fallo de quien descodifica es una imagen mala más.
                .and_then(|d| std::panic::catch_unwind(|| dibujar(&d)).unwrap_or(None));
            let Some(png) = png else {
                return Ok(personas::mal(
                    "El logotipo tiene que ser PNG, JPG o WEBP, de hasta 150 KB y 2000 píxeles de lado.",
                ));
            };
            // Siempre mayor que la anterior, aunque se atrase el reloj.
            let version = ((c.ahora * 1000.) as i64)
                .max(antes["version"].as_i64().unwrap_or(0).saturating_add(1));
            (json!(Base64::encode_string(&png)), json!(version))
        }
    };
    let hecho = if nombre.is_empty() {
        if !logo.is_null() {
            return Ok(personas::mal(
                "Escribe el nombre del centro: es lo que se lee en lugar del logotipo.",
            ));
        }
        c.bd.execute("DELETE FROM ajustes WHERE clave='centro'", [])?;
        "Quita el nombre y el logotipo del centro".into()
    } else {
        c.bd.execute(
            "INSERT INTO ajustes(clave,valor) VALUES('centro',?1)
             ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
            [json!({"nombre": nombre, "logo": logo, "version": version}).to_string()],
        )?;
        let con = if logo.is_null() { "sin" } else { "con" };
        format!("Pone el nombre del centro, {con} logotipo: {nombre}")
    };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true}),
        Some(hecho),
    ))
}
