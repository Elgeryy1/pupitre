//! Imagen propia de un escritorio. Se vuelve a dibujar: del archivo original no queda nada.
use super::*;
use image::{
    DynamicImage, ImageDecoder, ImageFormat, ImageReader, Limits, RgbImage, imageops,
    metadata::Orientation,
};
use recursos::{Res, resolver};
use std::{io::Cursor, sync::Arc};

const MAX: usize = 5 << 20;
const FONDO: [u8; 3] = [0x10, 0x27, 0x2d];
const FALTA: &str = "Este escritorio no tiene imagen propia.";

pub(in crate::solo) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let ["equipos", id, "portada"] = camino else {
        return None;
    };
    if id.is_empty() {
        return None;
    }
    Some(match *m {
        Method::GET | Method::HEAD => Ruta::nueva(Rol::Alumno, |c| resolver(ver(c))),
        Method::DELETE => Ruta::nueva(Rol::Alumno, |c| resolver(quitar(c))),
        // El archivo no es JSON: lo atiende «recibir».
        Method::PUT => Ruta::nueva(Rol::Alumno, |_| Err("Falta la imagen.".into())),
        _ => return None,
    })
}

fn archivo(c: &Contexto<'_>, id: &str) -> std::path::PathBuf {
    c.equipos.portadas.join(format!("{id}.jpg"))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let e = aula::usar(c, c.camino[1], Uso::Ver)?;
    let Ok(foto) = std::fs::read(archivo(c, &e.id)) else {
        return recursos::falta(FALTA);
    };
    // La dirección lleva su versión.
    let mut respuesta = texto(StatusCode::OK, "image/jpeg", foto);
    archivos::cabeceras(&mut respuesta, "private, max-age=604800, immutable");
    Ok(Cambio {
        respuesta,
        registro: None,
    })
}

fn quitar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let e = editar::editable(c, Uso::Borrar)?;
    c.bd.execute("UPDATE escritorios SET portada=0 WHERE id=?", [&e.id])?;
    match std::fs::remove_file(archivo(c, &e.id)) {
        Err(f) if f.kind() != std::io::ErrorKind::NotFound => Err(Error::from(f).into()),
        _ => Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None)),
    }
}

fn guardar(c: &mut Contexto<'_>, foto: &[u8]) -> Res<Cambio> {
    use std::os::unix::fs::DirBuilderExt;
    let e = editar::editable(c, Uso::Cambiar)?; // puede haberse borrado mientras tanto
    let escribir = || {
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(&c.equipos.portadas)?;
        let nueva = c.equipos.portadas.join(format!("{}.nueva", e.id));
        std::fs::write(&nueva, foto)?;
        std::fs::rename(nueva, archivo(c, &e.id))
    };
    escribir().map_err(Error::from)?;
    c.bd.execute(
        "UPDATE escritorios SET portada=max(?,portada+1) WHERE id=?",
        params![c.ahora as i64, e.id],
    )?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

pub(in crate::solo) async fn recibir(
    p: Arc<PortalSolo>,
    r: Peticion,
    q: Quien,
) -> Result<Respuesta, Error> {
    let (portal, quien) = (p.clone(), q.clone());
    let res = tokio::task::spawn_blocking(move || {
        portal.operar(&quien, Rol::Alumno, |c| {
            resolver(
                editar::editable(c, Uso::Cambiar)
                    .map(|_| Cambio::json(StatusCode::OK, json!({}), None)),
            )
        })
    })
    .await??;
    if !res.status().is_success() {
        return Ok(res);
    }
    let grande = || {
        error(
            StatusCode::PAYLOAD_TOO_LARGE,
            "La imagen no puede pasar de 5 MB.",
        )
    };
    let largo = r.headers().get(header::CONTENT_LENGTH);
    if largo.is_some_and(|v| {
        !v.to_str()
            .is_ok_and(|s| s.parse::<usize>().is_ok_and(|n| n <= MAX))
    }) {
        return Ok(grande());
    }
    let (mut cuerpo, mut dato) = (r.into_body(), Vec::new());
    while let Some(f) = tokio::time::timeout(Duration::from_secs(60), cuerpo.frame()).await? {
        if let Ok(d) = f?.into_data() {
            dato.extend_from_slice(&d);
        }
        if dato.len() > MAX {
            return Ok(grande());
        }
    }
    let turno = p.pincel.clone().acquire_owned().await?; // dibujar gasta procesador: de una en una
    tokio::task::spawn_blocking(move || {
        let _turno = turno;
        let Some(foto) = retratar(&dato) else {
            return Ok(error(
                StatusCode::BAD_REQUEST,
                "No se puede leer esa imagen. Usa un archivo PNG o JPG normal.",
            ));
        };
        p.operar(&q, Rol::Alumno, |c| resolver(guardar(c, &foto)))
    })
    .await?
}

fn leer(dato: &[u8]) -> Option<DynamicImage> {
    let mut l = ImageReader::new(Cursor::new(dato))
        .with_guessed_format()
        .ok()?;
    if !matches!(l.format(), Some(ImageFormat::Png | ImageFormat::Jpeg)) {
        return None;
    }
    let mut limites = Limits::default();
    limites.max_alloc = Some(256 << 20);
    l.limits(limites);
    let mut l = l.into_decoder().ok()?;
    let (w, h) = l.dimensions();
    if u64::from(w) * u64::from(h) > 25_000_000 || w.min(h) < 16 {
        return None;
    }
    let giro = l.orientation().unwrap_or(Orientation::NoTransforms);
    let mut img = DynamicImage::from_decoder(l).ok()?;
    img.apply_orientation(giro);
    Some(img)
}

fn retratar(dato: &[u8]) -> Option<Vec<u8>> {
    let img = leer(dato)?.into_rgba8();
    let mut plana = RgbImage::new(img.width(), img.height());
    for (p, q) in plana.pixels_mut().zip(img.pixels()) {
        let a = u32::from(q[3]);
        for i in 0..3 {
            p[i] = ((u32::from(q[i]) * a + u32::from(FONDO[i]) * (255 - a) + 127) / 255) as u8;
        }
    }
    drop(img);
    let (w, h) = plana.dimensions();
    let (cw, ch) = if u64::from(w) * 9 > u64::from(h) * 16 {
        ((h * 16 / 9).max(1), h)
    } else {
        (w, (w * 9 / 16).max(1))
    };
    let corte = imageops::crop_imm(&plana, (w - cw) / 2, (h - ch) / 2, cw, ch).to_image();
    let foto = imageops::resize(&corte, 640, 360, imageops::FilterType::CatmullRom);
    let mut salida = Vec::new();
    jpeg_encoder::Encoder::new(&mut salida, 84)
        .encode(&foto, 640, 360, jpeg_encoder::ColorType::Rgb)
        .ok()?;
    Some(salida)
}
