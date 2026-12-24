//! Portadas de las plantillas. La imagen que llega es hostil: se dibuja otra vez y de lo recibido no se guarda nada.
use super::*;
use binario::{Hueco, Provisional, Subida, crear_carpeta};
use image::{
    DynamicImage, ImageDecoder, ImageFormat, ImageReader, Limits,
    imageops::{self, FilterType},
};
use recursos::{Fallo, Res, conflicto, falta, mal, resolver};
use rusqlite::OptionalExtension;
use std::{
    io::{Cursor, Write},
    path::PathBuf,
};
use tokio::sync::Semaphore;

const MAX_IMAGEN: u64 = 5 << 20;
const MAX_PIXELES: u64 = 40_000_000;
/// Cabe el máximo de píxeles con cuatro canales de 16 bits.
const MEMORIA: u64 = 400 << 20;
const GRANDE: &str = "La imagen puede ocupar hasta 5 MB.";
const PROVISIONALES: &str = ".provisionales";

/// Se descodifica de una en una, y estas son las que caben entre la que está en marcha y las que esperan.
static COLA: Semaphore = Semaphore::const_new(8);
static TURNO: Mutex<()> = Mutex::new(());

static SUBIDA: Subida = Subida {
    autorizar,
    preparar,
    confirmar,
};

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if !matches!(camino, ["plantillas", id, "portada"] if !id.is_empty()) {
        return None;
    }
    Some(match *m {
        Method::GET | Method::HEAD => Ruta::nueva(Rol::Alumno, |c| resolver(ver(c))),
        Method::PUT => Ruta::con_archivo(Rol::Docente, &SUBIDA),
        Method::DELETE => Ruta::nueva(Rol::Docente, |c| resolver(quitar(c))),
        _ => return None,
    })
}

/// Aquí están también las imágenes de los escritorios.
fn carpeta(bd: &Connection) -> Result<PathBuf, Error> {
    let base = bd.path().ok_or("La base no está en un archivo.")?;
    Ok(Path::new(base).with_file_name("portadas"))
}

/// Una foto recién subida espera con su versión en el nombre, y solo vale si es la que dice la base. Así la anterior sigue en su sitio hasta que se confirma el cambio.
fn pendiente_de(raiz: &Path, id: &str, version: i64) -> PathBuf {
    raiz.join(PROVISIONALES).join(format!("{id}.{version}"))
}

/// El identificador y la versión, tal como están en la base: con lo que viene en el camino no se forma ninguna ruta.
fn mandada(c: &Contexto<'_>) -> Res<(String, Option<i64>)> {
    let t =
        c.bd.query_row(
            "SELECT id,portada,dueno,estado FROM plantillas WHERE id=? AND estado NOT IN('papelera','convertida')",
            [c.camino[1]],
            |f| Ok((f.get::<_, String>(0)?, f.get(1)?, f.get(2)?, f.get::<_, String>(3)?)),
        )
        .optional()?;
    let Some((id, version, dueno, estado)) = t else {
        return falta("Esa plantilla no está disponible.");
    };
    if !plantillas::gobierna(c.bd, c.persona, &id, dueno)? {
        return falta("Esa plantilla no está disponible.");
    }
    if estado != "lista" {
        return conflicto("La plantilla se está guardando. Espera a que termine.".into());
    }
    Ok((id, version))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let nada = || falta("No tiene portada.");
    let t =
        c.bd.query_row(
            "SELECT id,dueno,portada FROM plantillas WHERE id=? AND portada<>0",
            [c.camino[1]],
            |f| Ok((f.get::<_, String>(0)?, f.get(1)?, f.get(2)?)),
        )
        .optional()?;
    let Some((id, dueno, version)) = t else {
        return nada();
    };
    if !c.persona.accesible(c.bd, "plantilla", &id, dueno)? {
        return nada();
    }
    let raiz = carpeta(c.bd)?;
    let foto = std::fs::read(pendiente_de(&raiz, &id, version))
        .or_else(|_| std::fs::read(raiz.join(format!("{id}.jpg"))));
    let Ok(foto) = foto else { return nada() };
    let mut res = texto(StatusCode::OK, "image/jpeg", foto);
    crate::archivos::cabeceras(&mut res, "private, max-age=86400");
    Ok(Cambio {
        respuesta: res,
        registro: None,
    })
}

fn quitar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (id, _) = mandada(c)?;
    // El archivo se retira en el repaso, con la base ya confirmada.
    c.bd.execute("UPDATE plantillas SET portada=NULL WHERE id=?", [id])?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

fn autorizar(c: &mut Contexto<'_>, largo: u64) -> Res<Hueco> {
    mandada(c)?;
    if largo > MAX_IMAGEN {
        return Err(Fallo::Aviso(StatusCode::PAYLOAD_TOO_LARGE, GRANDE.into()));
    }
    Ok(Hueco {
        carpeta: carpeta(c.bd)?.join(PROVISIONALES),
        tope: MAX_IMAGEN,
        cuantos: 1,
        exceso: GRANDE,
        reserva: 100 << 20,
        lleno: "Queda poco disco en el servidor. Libera espacio e inténtalo de nuevo.",
    })
}

fn preparar(_: &hyper::Uri, hueco: &Hueco, recibido: Provisional) -> Res<Vec<Provisional>> {
    let Ok(_plaza) = COLA.try_acquire() else {
        return Err(Fallo::Aviso(
            StatusCode::TOO_MANY_REQUESTS,
            "Se están preparando muchas imágenes a la vez. Espera un momento.".into(),
        ));
    };
    let foto = {
        let _turno = TURNO.lock().unwrap_or_else(|e| e.into_inner());
        let datos = std::fs::read(&recibido.ruta).map_err(Error::from)?;
        // Un fallo de quien descodifica es una imagen mala más.
        std::panic::catch_unwind(|| dibujar(&datos)).unwrap_or(None)
    };
    let Some(foto) = foto else {
        return mal("No se puede leer la imagen. Usa PNG, JPG, WEBP o GIF.");
    };
    let (p, mut f) = Provisional::crear(&hueco.carpeta, String::new()).map_err(Error::from)?;
    f.write_all(&foto)
        .and_then(|()| f.sync_all())
        .map_err(Error::from)?;
    Ok(vec![p])
}

fn confirmar(c: &mut Contexto<'_>, nuevos: &[Provisional]) -> Res<Cambio> {
    let (id, antes) = mandada(c)?;
    // Siempre mayor que la anterior, aunque se atrase el reloj: el navegador guarda la imagen por su versión.
    let version = ((c.ahora * 1000.) as i64).max(antes.unwrap_or(0).saturating_add(1));
    c.bd.execute(
        "UPDATE plantillas SET portada=? WHERE id=?",
        params![version, id],
    )?;
    let nueva = nuevos
        .first()
        .ok_or_else(|| Error::from("Falta la foto."))?;
    std::fs::rename(&nueva.ruta, pendiente_de(&carpeta(c.bd)?, &id, version))
        .map_err(Error::from)?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

/// Los decodificadores rellenan lo que falta de un JPEG o un WEBP cortado. Pillow lo rechaza, y aquí también.
pub(super) fn entera(d: &[u8], formato: ImageFormat) -> bool {
    match formato {
        ImageFormat::WebP => d
            .get(4..8)
            .and_then(|n| n.try_into().ok())
            .is_some_and(|n| u64::from(u32::from_le_bytes(n)) + 8 <= d.len() as u64),
        ImageFormat::Jpeg => {
            // De marca en marca hasta la del final. Las miniaturas van dentro de un segmento y se saltan con él.
            let mut i = 2;
            while let Some(n) = d.get(i..).and_then(|r| r.iter().position(|&b| b == 0xff)) {
                i += n + 1;
                match d.get(i) {
                    Some(0xd9) => return true,
                    Some(0xff) => {}
                    Some(0 | 1 | 0xd0..=0xd8) => i += 1,
                    _ => match d.get(i + 1..i + 3) {
                        Some(n) => i += 1 + usize::from(u16::from_be_bytes([n[0], n[1]])),
                        None => return false,
                    },
                }
            }
            false
        }
        _ => true,
    }
}

/// Recorta el centro a 16:9 y lo dibuja a 640 x 360. Como en Python, no se gira según el EXIF y la transparencia se descarta.
pub(super) fn dibujar(d: &[u8]) -> Option<Vec<u8>> {
    let formato = image::guess_format(d).ok()?;
    use ImageFormat::{Gif, Jpeg, Png, WebP};
    if !matches!(formato, Png | Jpeg | WebP | Gif) || !entera(d, formato) {
        return None;
    }
    let mut lector = ImageReader::with_format(Cursor::new(d), formato);
    let mut limites = Limits::default();
    limites.max_alloc = Some(MEMORIA);
    lector.limits(limites);
    let lector = lector.into_decoder().ok()?;
    let (w, h) = lector.dimensions();
    if !(1..=MAX_PIXELES).contains(&(u64::from(w) * u64::from(h))) || lector.total_bytes() > MEMORIA
    {
        return None;
    }
    let imagen = DynamicImage::from_decoder(lector).ok()?;
    let ancho = w.min((h * 16 / 9).max(1));
    let alto = h.min((w * 9 / 16).max(1));
    let centro = imageops::crop_imm(&imagen, (w - ancho) / 2, (h - alto) / 2, ancho, alto);
    let foto = imageops::resize(&*centro, 640, 360, FilterType::CatmullRom);
    let mut res = Vec::new();
    jpeg_encoder::Encoder::new(&mut res, 84)
        .encode(&foto, 640, 360, jpeg_encoder::ColorType::Rgba)
        .ok()?;
    Some(res)
}

fn archivos(ruta: &Path) -> Vec<(PathBuf, String)> {
    let lista = std::fs::read_dir(ruta).into_iter().flatten().flatten();
    lista
        .filter(|x| x.file_type().is_ok_and(|t| t.is_file()))
        .filter_map(|x| Some((x.path(), x.file_name().into_string().ok()?)))
        .collect()
}

/// Solo con la base confirmada: coloca las fotos que esperan y retira las que ya no son de nadie. Lo que se resista queda para el próximo repaso.
pub(super) fn repasar(bd: &Connection) -> Result<(), Error> {
    let raiz = carpeta(bd)?;
    let mut vale = bd.prepare("SELECT 1 FROM plantillas WHERE id=? AND portada=?")?;
    for (ruta, nombre) in archivos(&raiz.join(PROVISIONALES)) {
        // Sin versión es una subida en curso.
        let Some((id, version)) = nombre.rsplit_once('.') else {
            continue;
        };
        let _ = if vale.exists(params![id, version.parse::<i64>().ok()])? {
            std::fs::rename(&ruta, raiz.join(format!("{id}.jpg")))
        } else {
            std::fs::remove_file(&ruta)
        };
    }
    let mut usada = bd.prepare(
        "SELECT 1 FROM plantillas WHERE id=?1 AND portada IS NOT NULL UNION ALL SELECT 1 FROM escritorios WHERE id=?1",
    )?;
    for (ruta, nombre) in archivos(&raiz) {
        // «.nueva» es la de un escritorio que se quedó a medio guardar.
        if nombre.ends_with(".nueva")
            || nombre
                .strip_suffix(".jpg")
                .is_some_and(|id| !usada.exists([id]).unwrap_or(true))
        {
            let _ = std::fs::remove_file(ruta);
        }
    }
    Ok(())
}

/// Al arrancar no hay subidas en curso: las que quedaron a medias se borran.
pub(super) fn retomar(bd: &Connection) -> Result<(), Error> {
    let provisionales = carpeta(bd)?.join(PROVISIONALES);
    crear_carpeta(&provisionales)?;
    for (ruta, nombre) in archivos(&provisionales) {
        if !nombre.contains('.') {
            let _ = std::fs::remove_file(ruta);
        }
    }
    repasar(bd)
}
