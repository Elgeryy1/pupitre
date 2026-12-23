//! De la captura de una pantalla a un JPEG pequeño. Su tamaño y sus píxeles los pone quien manda dentro de la máquina.
use super::Error;
use image::{ImageFormat, ImageReader, Limits, RgbImage, imageops};
use std::io::Cursor;

/// Octetos de la pantalla más grande que se admite, de 8K.
pub const TOPE: usize = 7680 * 4320 * 3;
pub const DEMASIADO: &str = "La pantalla es demasiado grande.";

fn cabe(w: u32, h: u32) -> bool {
    let puntos = u64::from(w) * u64::from(h);
    (1..=TOPE as u64 / 3).contains(&puntos)
}
/// Lo que manda libvirt: PPM con QEMU y PNG con su controlador de pruebas.
pub fn leer(b: &[u8]) -> Result<RgbImage, Error> {
    let mut l = ImageReader::new(Cursor::new(b)).with_guessed_format()?;
    if !matches!(l.format(), Some(ImageFormat::Pnm | ImageFormat::Png)) {
        return Err("La captura no es una imagen.".into());
    }
    let mut limites = Limits::default();
    limites.max_alloc = Some(TOPE as u64 * 2);
    l.limits(limites);
    let l = l.into_decoder()?;
    let (w, h) = image::ImageDecoder::dimensions(&l);
    if !cabe(w, h) {
        return Err(DEMASIADO.into());
    }
    Ok(image::DynamicImage::from_decoder(l)?.into_rgb8())
}
/// Lo que da VNC: azul, verde, rojo y uno de relleno.
pub fn de_vnc(w: u16, h: u16, b: &[u8]) -> Result<RgbImage, Error> {
    let puntos = b
        .as_chunks::<4>()
        .0
        .iter()
        .flat_map(|p| [p[2], p[1], p[0]])
        .collect();
    let foto = RgbImage::from_raw(w.into(), h.into(), puntos);
    Ok(foto
        .filter(|f| cabe(f.width(), f.height()))
        .ok_or("La captura no es una imagen.")?)
}
/// Las medidas de `thumbnail` de Pillow: cabe en un cuadrado de ese lado, no crece y conserva la forma.
fn medidas(w: u32, h: u32, lado: u32) -> (u32, u32) {
    if lado >= w && lado >= h {
        return (w, h);
    }
    let (forma, l) = (f64::from(w) / f64::from(h), f64::from(lado));
    let cerca = |x: f64, error: &dyn Fn(f64) -> f64| {
        let (a, b) = (x.floor(), x.ceil());
        (if error(b) < error(a) { b } else { a }).max(1.) as u32
    };
    if forma <= 1. {
        (cerca(l * forma, &|n| (forma - n / l).abs()), lado)
    } else {
        let error = |n: f64| if n == 0. { 0. } else { (forma - l / n).abs() };
        (lado, cerca(l / forma, &error))
    }
}
pub fn encoger(foto: &RgbImage, lado: u32) -> Result<Vec<u8>, Error> {
    let (w, h) = medidas(foto.width(), foto.height(), lado);
    let chica = imageops::resize(foto, w, h, imageops::FilterType::CatmullRom);
    let mut res = Vec::new();
    jpeg_encoder::Encoder::new(&mut res, 78).encode(
        &chica,
        w.try_into()?,
        h.try_into()?,
        jpeg_encoder::ColorType::Rgb,
    )?;
    Ok(res)
}
/// Una pantalla toda del mismo color es la de un escritorio que no ha llegado a dibujar nada.
pub fn se_ve_algo(jpg: &[u8]) -> bool {
    let Ok(foto) = image::load_from_memory_with_format(jpg, ImageFormat::Jpeg) else {
        return false;
    };
    let foto = foto.into_rgb8();
    (0..3).any(|c| {
        let canal = || foto.pixels().map(|p| p[c]);
        let (bajo, alto) = (canal().min(), canal().max());
        alto.zip(bajo).is_some_and(|(a, b)| a - b > 24)
    })
}
