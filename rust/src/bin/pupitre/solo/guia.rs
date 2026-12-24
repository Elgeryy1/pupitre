//! Guías grabadas: el docente hace la práctica en la consola del navegador y quedan los pasos con su captura.
//! El borrador solo lo ven quien lo graba y administración. Al publicarlo pasa a ser la guía de una práctica,
//! que ve a quien se le reparta. Las imágenes van en la base: entran en las copias y no quedan archivos sueltos.
//! Nunca llega lo que se teclea: el navegador solo dice de qué clase es el paso y el texto lo pone el portal.
use super::*;
use binario::{Hueco, Provisional, Subida};
use image::{DynamicImage, ImageDecoder, ImageFormat, ImageReader, Limits};
use recursos::{Fallo, Res, conflicto, falta, mal, resolver};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;
use std::io::{Cursor, Write};
use tokio::sync::Semaphore;

/// Lo que puede llegar y lo que se guarda, por imagen, en bytes. El navegador ya la reduce antes de mandarla.
const TOPE_FOTO: usize = 3 << 19;
const LADO: u32 = 2560;
const PIXELES: u64 = 2560 * 1600;
/// Pasos por guía, y lo que ocupan: una guía, las de una persona y todas. Cuentan borradores y publicadas.
const PASOS: i64 = 40;
const TOPE_GUIA: i64 = 30 << 20;
const TOPE_AUTOR: i64 = 150 << 20;
const TOPE_TOTAL: i64 = 1 << 30;
const BORRADORES: i64 = 30;
const LARGO: usize = 1000;
/// Un borrador sin tocar se elimina pasado este tiempo. Uno sin ningún paso, al día.
const DIAS: f64 = 30.;
const DIA: f64 = 86400.;
const PROVISIONALES: &str = "guias-provisionales";
const GRANDE: &str = "La captura ocupa demasiado. Baja la resolución del escritorio.";

/// Se descodifica de una en una.
static COLA: Semaphore = Semaphore::const_new(8);
static TURNO: Mutex<()> = Mutex::new(());

static NUEVO: Subida = Subida {
    autorizar: |c, largo| resolver_hueco(c, largo, puede_anadir),
    preparar,
    confirmar: anadir,
};
static CAMBIADO: Subida = Subida {
    autorizar: |c, largo| resolver_hueco(c, largo, puede_cambiar),
    preparar,
    confirmar: cambiar_imagen,
};

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if camino.contains(&"") {
        return None;
    }
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let (pone, quita, sube) = (*m == Method::POST, *m == Method::DELETE, *m == Method::PUT);
    // Lo de quien graba no vale con una clave de API ni mirando el portal como otra persona.
    let d = |f| Some(Ruta::nueva(Rol::Docente, f).en_persona());
    let a = |f| Some(Ruta::nueva(Rol::Alumno, f));
    match camino {
        ["guias"] if lee => d(|c| resolver(lista(c))),
        ["guias"] if pone => d(|c| resolver(nueva(c))),
        ["guias", _] if lee => d(|c| resolver(ver(c))),
        ["guias", _] if pone => d(|c| resolver(titular(c))),
        ["guias", _] if quita => d(|c| resolver(borrar(c))),
        ["guias", _, "orden"] if pone => d(|c| resolver(ordenar(c))),
        ["guias", _, "publicar"] if pone => d(|c| resolver(publicar(c))),
        ["guias", _, "pasos"] if sube => Some(Ruta::con_archivo(Rol::Docente, &NUEVO).en_persona()),
        ["guias", _, "pasos", _] if pone => d(|c| resolver(escribir(c))),
        ["guias", _, "pasos", _] if quita => d(|c| resolver(quitar_paso(c))),
        ["guias", _, "pasos", _, "unir"] if pone => d(|c| resolver(unir(c))),
        ["guias", _, "pasos", _, "imagen"] if lee => d(|c| resolver(imagen(c))),
        ["guias", _, "pasos", _, "imagen"] if sube => {
            Some(Ruta::con_archivo(Rol::Docente, &CAMBIADO).en_persona())
        }
        ["practicas", _, "guia"] if quita => d(|c| resolver(retirar(c))),
        ["repartos", _, "guia"] if lee => a(|c| resolver(repartida(c))),
        ["repartos", _, "guia", _] if lee => a(|c| resolver(repartida_imagen(c))),
        _ => None,
    }
}

/// Cuántos pasos tiene la guía publicada de una práctica.
pub(super) fn pasos_publicados(bd: &Connection, practica: &str) -> Result<i64, Error> {
    Ok(bd.query_row(
        "SELECT count(*) FROM guia_publicada WHERE practica=?",
        [practica],
        |r| r.get(0),
    )?)
}

/// Lo que ocupan las guías de una persona: sus borradores y las publicadas en sus prácticas.
fn de_autor(bd: &Connection, autor: i64) -> rusqlite::Result<i64> {
    bd.query_row(
        "SELECT (SELECT coalesce(sum(p.bytes),0) FROM guia_pasos p JOIN guias g ON g.id=p.guia WHERE g.autor=?1)
              + (SELECT coalesce(sum(p.bytes),0) FROM guia_publicada p JOIN practicas x ON x.id=p.practica WHERE x.autor=?1)",
        [autor],
        |r| r.get(0),
    )
}

fn ocupa_publicada(bd: &Connection, practica: &str) -> rusqlite::Result<i64> {
    bd.query_row(
        "SELECT coalesce(sum(bytes),0) FROM guia_publicada WHERE practica=?",
        [practica],
        |r| r.get(0),
    )
}

/// Que quepan `nuevos` bytes más para `autor` y en el servidor. Lo que no crece siempre cabe.
fn sitio(bd: &Connection, autor: Option<i64>, nuevos: i64) -> Res<()> {
    if nuevos <= 0 {
        return Ok(());
    }
    if let Some(a) = autor
        && de_autor(bd, a)? + nuevos > TOPE_AUTOR
    {
        return conflicto("Tus guías ocupan demasiado. Elimina las que sobren.".into());
    }
    let total: i64 = bd.query_row(
        "SELECT (SELECT coalesce(sum(bytes),0) FROM guia_pasos)+(SELECT coalesce(sum(bytes),0) FROM guia_publicada)",
        [],
        |r| r.get(0),
    )?;
    if total + nuevos > TOPE_TOTAL {
        return conflicto(
            "El servidor no tiene sitio para más guías. Avisa a administración.".into(),
        );
    }
    Ok(())
}

/// Antes de duplicar una práctica: la copia de su guía ocupa lo mismo otra vez.
pub(super) fn cabe_copia(c: &Contexto<'_>, practica: &str) -> Res<()> {
    sitio(c.bd, Some(c.persona.id), ocupa_publicada(c.bd, practica)?)
}

/// La guía acompaña a la práctica duplicada.
pub(super) fn copiar(bd: &Connection, de: &str, a: &str) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO guia_publicada SELECT ?2,orden,texto,ancho,alto,bytes,foto FROM guia_publicada WHERE practica=?1",
        [de, a],
    )?;
    Ok(())
}

/// Los borradores abandonados, con sus imágenes. Lo publicado no se toca.
pub(super) fn barrer(bd: &Connection, ahora: f64) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM guias WHERE cambiado<?1 OR cambiado<?2 AND publicada IS NULL AND NOT EXISTS(SELECT 1 FROM guia_pasos p WHERE p.guia=guias.id)",
        [ahora - DIAS * DIA, ahora - DIA],
    )?;
    Ok(())
}

/// Lo que haya quedado de una subida cortada a la mitad.
pub(super) fn olvidar_provisionales(datos: &Path) {
    let _ = std::fs::remove_dir_all(datos.join(PROVISIONALES));
}

// Permisos
struct Guia {
    id: String,
    autor: i64,
    titulo: String,
    plantilla: Option<String>,
    practica: Option<String>,
}

/// Solo quien la graba y administración. Para los demás no existe.
fn la_guia(c: &Contexto<'_>) -> Res<Guia> {
    let g =
        c.bd.query_row(
            "SELECT id,autor,titulo,plantilla,practica FROM guias WHERE id=?",
            [c.camino[1]],
            |r| {
                Ok(Guia {
                    id: r.get(0)?,
                    autor: r.get(1)?,
                    titulo: r.get(2)?,
                    plantilla: r.get(3)?,
                    practica: r.get(4)?,
                })
            },
        )
        .optional()?;
    match g {
        Some(g) if g.autor == c.persona.id || c.persona.rol == Rol::Admin => Ok(g),
        _ => falta("Esa guía no existe."),
    }
}

/// Se graba en un escritorio propio, en marcha y fuera de cualquier examen. En el de otra persona nunca,
/// aunque se le pueda ayudar allí. El nombre del escritorio y su plantilla.
fn grabable(c: &Contexto<'_>, escritorio: &str) -> Res<(String, Option<String>)> {
    let e = aula::usar(c, escritorio, aula::Uso::Abrir)?;
    if e.dueno != c.persona.id {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Solo se graba en un escritorio tuyo. En el de otra persona no se graba nada.".into(),
        ));
    }
    if c.bd
        .prepare(
            "SELECT 1 FROM examen_puestos WHERE (escritorio=?1 OR persona=?2) AND fase<>'hecho'",
        )?
        .exists(params![escritorio, c.persona.id])?
    {
        return conflicto("Durante un examen no se graba.".into());
    }
    if e.estado != "listo" {
        return conflicto("Inicia el escritorio y espera a que esté listo para grabar.".into());
    }
    Ok(c.bd.query_row(
        "SELECT nombre,plantilla FROM escritorios WHERE id=?",
        [escritorio],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?)
}

fn parametro<'a>(uri: &'a hyper::Uri, clave: &str) -> &'a str {
    uri.query()
        .into_iter()
        .flat_map(|q| q.split('&'))
        .find_map(|p| p.strip_prefix(clave)?.strip_prefix('='))
        .unwrap_or_default()
}

/// Lo que se propone. Nada de lo que se haya tecleado.
fn propuesta(como: &str) -> &'static str {
    match como {
        "clic" => "Haz clic donde señala la marca.",
        "escrito" => "Escribe lo que toque y haz clic donde señala la marca.",
        "intro" => "Pulsa Intro.",
        "escrito-intro" => "Escribe lo que toque y pulsa Intro.",
        _ => "",
    }
}

/// Saltos de línea y tabuladores sí; el resto de caracteres de control, no.
fn limpio(v: &Value, largo: usize) -> Option<String> {
    use unicode_general_category::{GeneralCategory::*, get_general_category};
    let s = v.as_str()?.trim().replace("\r\n", "\n");
    let raro = |c: char| {
        !matches!(c, '\n' | '\t') && matches!(get_general_category(c), Control | PrivateUse)
    };
    (s.chars().count() <= largo && !s.chars().any(raro)).then_some(s)
}
fn titulo(v: &Value) -> Res<String> {
    match limpio(v, 60) {
        Some(t) if !t.is_empty() && !t.contains(['\n', '\t']) => Ok(t),
        _ => mal("Pon un título de hasta 60 caracteres."),
    }
}

fn tocada(c: &Contexto<'_>, id: &str) -> Result<(), Error> {
    c.bd.execute(
        "UPDATE guias SET cambiado=? WHERE id=?",
        params![c.ahora, id],
    )?;
    Ok(())
}

fn hecho(v: Value) -> Res<Cambio> {
    Ok(Cambio::json(StatusCode::OK, v, None))
}

// El borrador
fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    barrer(c.bd, c.ahora)?;
    let admin = c.persona.rol == Rol::Admin;
    let l = filas(
        c.bd,
        "SELECT g.id,g.titulo,g.autor,q.nombre autor_nombre,g.practica,x.titulo practica_titulo,g.publicada,g.cambiado,
            (SELECT count(*) FROM guia_pasos p WHERE p.guia=g.id) pasos
         FROM guias g LEFT JOIN personas q ON q.id=g.autor LEFT JOIN practicas x ON x.id=g.practica
         WHERE g.autor=?1 OR ?2 ORDER BY g.cambiado DESC LIMIT 300",
        params![c.persona.id, admin],
    )?;
    hecho(json!({"guias":l,"dias":DIAS}))
}

fn nueva(c: &mut Contexto<'_>) -> Res<Cambio> {
    barrer(c.bd, c.ahora)?;
    let escritorio = c.datos["escritorio"].as_str().unwrap_or_default();
    let (nombre, plantilla) = grabable(c, escritorio)?;
    let hay: i64 = c.bd.query_row(
        "SELECT count(*) FROM guias WHERE autor=?",
        [c.persona.id],
        |r| r.get(0),
    )?;
    if hay >= BORRADORES {
        return conflicto("Tienes demasiados borradores. Elimina los que sobren.".into());
    }
    let id = crear::clave();
    let t = format!("Guía de {nombre}")
        .chars()
        .take(60)
        .collect::<String>();
    c.bd.execute(
        "INSERT INTO guias(id,autor,titulo,plantilla,creado,cambiado) VALUES(?1,?2,?3,?4,?5,?5)",
        params![id, c.persona.id, t, plantilla, c.ahora],
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id,"tope":PASOS}),
        Some(format!("Graba una guía en «{nombre}»")),
    ))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let g = la_guia(c)?;
    let pasos = filas(
        c.bd,
        "SELECT id,texto,ancho,alto,version FROM guia_pasos WHERE guia=? ORDER BY orden",
        [&g.id],
    )?;
    let (publicada, cambiado): (Option<f64>, f64) = c.bd.query_row(
        "SELECT publicada,cambiado FROM guias WHERE id=?",
        [&g.id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    hecho(
        json!({"id":g.id,"titulo":g.titulo,"practica":g.practica,"publicada":publicada,
        "pendiente":publicada.is_some_and(|p| cambiado > p),"pasos":pasos,"tope":PASOS,"largo":LARGO}),
    )
}

fn titular(c: &mut Contexto<'_>) -> Res<Cambio> {
    let g = la_guia(c)?;
    let t = titulo(&c.datos["titulo"])?;
    c.bd.execute(
        "UPDATE guias SET titulo=?, cambiado=? WHERE id=?",
        params![t, c.ahora, g.id],
    )?;
    hecho(json!({"ok":true}))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let g = la_guia(c)?;
    c.bd.execute("DELETE FROM guias WHERE id=?", [&g.id])?;
    Ok(Cambio::bien(&format!(
        "Elimina el borrador de la guía «{}»",
        g.titulo
    )))
}

fn ids(c: &Contexto<'_>, guia: &str) -> Result<Vec<String>, Error> {
    Ok(c.bd
        .prepare("SELECT id FROM guia_pasos WHERE guia=? ORDER BY orden")?
        .query_map([guia], |r| r.get(0))?
        .collect::<rusqlite::Result<_>>()?)
}

fn ordenar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let g = la_guia(c)?;
    let pedido = c.datos["orden"]
        .as_array()
        .map(|l| l.iter().filter_map(Value::as_str).collect::<Vec<_>>())
        .unwrap_or_default();
    let mut antes = ids(c, &g.id)?;
    let mut despues = pedido.clone();
    antes.sort_unstable();
    despues.sort_unstable();
    if antes != despues {
        return conflicto("Los pasos han cambiado. Vuelve a abrir la guía.".into());
    }
    for (n, id) in pedido.iter().enumerate() {
        c.bd.execute(
            "UPDATE guia_pasos SET orden=? WHERE id=?",
            params![n as i64 + 1, id],
        )?;
    }
    tocada(c, &g.id)?;
    hecho(json!({"ok":true}))
}

fn el_paso(c: &Contexto<'_>) -> Res<(Guia, String)> {
    let g = la_guia(c)?;
    let hay =
        c.bd.prepare("SELECT 1 FROM guia_pasos WHERE id=? AND guia=?")?
            .exists([c.camino[3], g.id.as_str()])?;
    if !hay {
        return falta("Ese paso no existe.");
    }
    Ok((g, c.camino[3].to_owned()))
}

fn escribir(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (g, paso) = el_paso(c)?;
    let Some(t) = limpio(&c.datos["texto"], LARGO) else {
        return mal("El texto de un paso admite hasta 1000 caracteres.");
    };
    c.bd.execute("UPDATE guia_pasos SET texto=? WHERE id=?", [&t, &paso])?;
    tocada(c, &g.id)?;
    hecho(json!({"ok":true}))
}

fn quitar_paso(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (g, paso) = el_paso(c)?;
    c.bd.execute("DELETE FROM guia_pasos WHERE id=?", [&paso])?;
    tocada(c, &g.id)?;
    hecho(json!({"ok":true}))
}

/// Junta el texto con el del paso siguiente y se queda con la captura de este.
fn unir(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (g, paso) = el_paso(c)?;
    let l = ids(c, &g.id)?;
    let Some(otro) = l.iter().skip_while(|x| **x != paso).nth(1) else {
        return conflicto("No hay ningún paso después.".into());
    };
    let texto = |id: &str| -> rusqlite::Result<String> {
        c.bd.query_row("SELECT texto FROM guia_pasos WHERE id=?", [id], |r| {
            r.get(0)
        })
    };
    let junto = [texto(&paso)?, texto(otro)?]
        .into_iter()
        .filter(|t| !t.is_empty())
        .collect::<Vec<_>>()
        .join("\n");
    if junto.chars().count() > LARGO {
        return conflicto("Juntos, los dos textos son demasiado largos. Acórtalos antes.".into());
    }
    c.bd.execute("UPDATE guia_pasos SET texto=? WHERE id=?", [&junto, &paso])?;
    c.bd.execute("DELETE FROM guia_pasos WHERE id=?", [otro])?;
    tocada(c, &g.id)?;
    hecho(json!({"ok":true}))
}

/// Siempre JPEG, escrito por el portal, sin caché y sin nada que se pueda ejecutar.
fn jpeg(foto: Option<Vec<u8>>) -> Res<Cambio> {
    let Some(foto) = foto else {
        return falta("Ese paso no existe.");
    };
    let mut respuesta = texto(StatusCode::OK, "image/jpeg", foto);
    crate::archivos::cabeceras(&mut respuesta, "no-store");
    Ok(Cambio {
        respuesta,
        registro: None,
    })
}

fn imagen(c: &mut Contexto<'_>) -> Res<Cambio> {
    let g = la_guia(c)?;
    jpeg(
        c.bd.query_row(
            "SELECT foto FROM guia_pasos WHERE guia=? AND id=?",
            [g.id.as_str(), c.camino[3]],
            |r| r.get(0),
        )
        .optional()?,
    )
}

// Las imágenes que llegan
fn resolver_hueco(
    c: &mut Contexto<'_>,
    largo: u64,
    puede: fn(&Contexto<'_>) -> Res<()>,
) -> Res<Hueco> {
    puede(c)?;
    if largo > TOPE_FOTO as u64 {
        return Err(Fallo::Aviso(StatusCode::PAYLOAD_TOO_LARGE, GRANDE.into()));
    }
    let base =
        c.bd.path()
            .ok_or_else(|| Error::from("La base no está en un archivo."))?;
    Ok(Hueco {
        carpeta: Path::new(base).with_file_name(PROVISIONALES),
        tope: TOPE_FOTO as u64,
        cuantos: 1,
        exceso: GRANDE,
        reserva: 100 << 20,
        lleno: "Queda poco disco en el servidor. Libera espacio e inténtalo de nuevo.",
    })
}

fn puede_anadir(c: &Contexto<'_>) -> Res<()> {
    let g = la_guia(c)?;
    // Grabar es cosa del autor: administración puede ver y corregir el borrador, no añadir por él.
    if g.autor != c.persona.id {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Solo quien empezó la guía puede seguir grabándola.".into(),
        ));
    }
    grabable(c, parametro(c.uri, "escritorio"))?;
    let hay: i64 = c.bd.query_row(
        "SELECT count(*) FROM guia_pasos WHERE guia=?",
        [&g.id],
        |r| r.get(0),
    )?;
    if hay >= PASOS {
        return conflicto(format!(
            "La guía ya tiene {PASOS} pasos. Borra o une algunos para seguir."
        ));
    }
    Ok(())
}
fn puede_cambiar(c: &Contexto<'_>) -> Res<()> {
    el_paso(c).map(|_| ())
}

/// Se descodifica y se vuelve a escribir: de lo recibido solo quedan los píxeles. `None` si no es un JPEG entero y razonable.
fn redibujar(d: &[u8]) -> Option<(Vec<u8>, u32, u32)> {
    if d.len() > TOPE_FOTO || !d.starts_with(&[0xff, 0xd8, 0xff]) {
        return None;
    }
    if !portadas::entera(d, ImageFormat::Jpeg) {
        return None;
    }
    let mut lector = ImageReader::with_format(Cursor::new(d), ImageFormat::Jpeg);
    let mut limites = Limits::default();
    limites.max_alloc = Some(PIXELES * 8);
    lector.limits(limites);
    let lector = lector.into_decoder().ok()?;
    let (w, h) = lector.dimensions();
    let cabe = (1..=LADO).contains(&w)
        && (1..=LADO).contains(&h)
        && u64::from(w) * u64::from(h) <= PIXELES;
    if !cabe {
        return None;
    }
    let foto = DynamicImage::from_decoder(lector).ok()?.into_rgb8();
    let mut res = Vec::new();
    jpeg_encoder::Encoder::new(&mut res, 85)
        .encode(&foto, w as u16, h as u16, jpeg_encoder::ColorType::Rgb)
        .ok()?;
    (res.len() <= TOPE_FOTO).then_some((res, w, h))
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
        std::panic::catch_unwind(|| redibujar(&datos)).unwrap_or(None)
    };
    let Some((foto, ancho, alto)) = foto else {
        return mal("La captura no es un JPEG válido o es demasiado grande.");
    };
    let (mut p, mut f) =
        Provisional::crear(&hueco.carpeta, format!("{ancho}x{alto}")).map_err(Error::from)?;
    f.write_all(&foto).map_err(Error::from)?;
    p.tamano = foto.len() as u64;
    Ok(vec![p])
}

/// La imagen ya limpia, que deja de estar en el disco: su sitio es la base.
fn recoger(nuevos: &[Provisional]) -> Res<(Vec<u8>, u32, u32)> {
    let p = nuevos
        .first()
        .ok_or_else(|| Error::from("Falta la captura."))?;
    let foto = std::fs::read(&p.ruta).map_err(Error::from)?;
    std::fs::remove_file(&p.ruta).map_err(Error::from)?;
    let (w, h) = p
        .nombre
        .split_once('x')
        .and_then(|(w, h)| Some((w.parse().ok()?, h.parse().ok()?)))
        .ok_or_else(|| Error::from("Faltan las medidas."))?;
    Ok((foto, w, h))
}

/// Que quepan `nuevos` bytes más en esta guía, en las de su autor y en el servidor.
fn cabe(c: &Contexto<'_>, g: &Guia, nuevos: i64) -> Res<()> {
    let guia: i64 = c.bd.query_row(
        "SELECT coalesce(sum(bytes),0) FROM guia_pasos WHERE guia=?",
        [&g.id],
        |r| r.get(0),
    )?;
    if guia + nuevos > TOPE_GUIA {
        return conflicto("Esta guía ya ocupa demasiado. Borra algún paso.".into());
    }
    sitio(c.bd, Some(g.autor), nuevos)
}

fn anadir(c: &mut Contexto<'_>, nuevos: &[Provisional]) -> Res<Cambio> {
    // Puede haber empezado un examen o cambiado el escritorio mientras llegaba.
    puede_anadir(c)?;
    let g = la_guia(c)?;
    let (foto, ancho, alto) = recoger(nuevos)?;
    cabe(c, &g, foto.len() as i64)?;
    let id = crear::clave();
    let t = propuesta(parametro(c.uri, "como"));
    c.bd.execute(
        "INSERT INTO guia_pasos(id,guia,orden,texto,ancho,alto,version,bytes,foto)
         SELECT ?1,?2,coalesce(max(orden),0)+1,?3,?4,?5,1,?6,?7 FROM guia_pasos WHERE guia=?2",
        params![id, g.id, t, ancho, alto, foto.len() as i64, foto],
    )?;
    tocada(c, &g.id)?;
    Ok(Cambio::json(StatusCode::CREATED, json!({"id":id}), None))
}

/// Para tapar algo: la captura tapada sustituye a la anterior, que no se conserva.
fn cambiar_imagen(c: &mut Contexto<'_>, nuevos: &[Provisional]) -> Res<Cambio> {
    let (g, paso) = el_paso(c)?;
    let (foto, ancho, alto) = recoger(nuevos)?;
    let antes: i64 =
        c.bd.query_row("SELECT bytes FROM guia_pasos WHERE id=?", [&paso], |r| {
            r.get(0)
        })?;
    cabe(c, &g, foto.len() as i64 - antes)?;
    c.bd.execute(
        "UPDATE guia_pasos SET ancho=?, alto=?, version=version+1, bytes=?, foto=? WHERE id=?",
        params![ancho, alto, foto.len() as i64, foto, paso],
    )?;
    tocada(c, &g.id)?;
    hecho(json!({"ok":true}))
}

// Publicar
/// Una práctica que quien lo pide puede cambiar: su título.
fn practica_suya(c: &Contexto<'_>, id: &str) -> Res<String> {
    let x: Option<(String, Option<i64>)> =
        c.bd.query_row("SELECT titulo,autor FROM practicas WHERE id=?", [id], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .optional()?;
    if let Some((t, autor)) = x {
        let suya = c.persona.rol == Rol::Admin
            || match autor {
                Some(a) => c.persona.alcanza(c.bd, a)?,
                None => false,
            };
        if suya {
            return Ok(t);
        }
    }
    falta("Esa práctica no existe.")
}

/// En una práctica nueva o en una que ya existe: su guía pasa a ser la de este borrador.
fn publicar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let g = la_guia(c)?;
    let (pasos, mudos): (i64, i64) = c.bd.query_row(
        "SELECT count(*),coalesce(sum(texto=''),0) FROM guia_pasos WHERE guia=?",
        [&g.id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if pasos == 0 {
        return conflicto("La guía no tiene ningún paso.".into());
    }
    if mudos > 0 {
        return conflicto("Escribe el texto de todos los pasos antes de publicar.".into());
    }
    // Publicar copia las capturas: cuentan otra vez, para quien sea la práctica.
    let ocupa: i64 = c.bd.query_row(
        "SELECT coalesce(sum(bytes),0) FROM guia_pasos WHERE guia=?",
        [&g.id],
        |r| r.get(0),
    )?;
    let practica = match c.datos["practica"].as_str().filter(|x| !x.is_empty()) {
        Some(p) => {
            practica_suya(c, p)?;
            let autor =
                c.bd.query_row("SELECT autor FROM practicas WHERE id=?", [p], |r| r.get(0))?;
            sitio(c.bd, autor, ocupa - ocupa_publicada(c.bd, p)?)?;
            p.to_owned()
        }
        None => {
            sitio(c.bd, Some(c.persona.id), ocupa)?;
            let id = crear::clave();
            // La plantilla del escritorio en que se grabó, si quien publica puede repartirla.
            let mut plantilla = None;
            if let Some(p) = &g.plantilla {
                let x: Option<Option<i64>> =
                    c.bd.query_row(
                        "SELECT dueno FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
                        [p],
                        |r| r.get(0),
                    )
                    .optional()?;
                if let Some(dueno) = x
                    && c.persona.accesible(c.bd, "plantilla", p, dueno)?
                {
                    plantilla = Some(p.clone());
                }
            }
            c.bd.execute(
                "INSERT INTO practicas(id,titulo,enunciado,plantilla,criterios,autor,creado,cambiado,revisar) VALUES(?1,?2,'',?3,'[]',?4,?5,?5,0)",
                params![id, g.titulo, plantilla, c.persona.id, c.ahora],
            )?;
            id
        }
    };
    c.bd.execute("DELETE FROM guia_publicada WHERE practica=?", [&practica])?;
    c.bd.execute(
        "INSERT INTO guia_publicada SELECT ?1,orden,texto,ancho,alto,bytes,foto FROM guia_pasos WHERE guia=?2",
        [&practica, &g.id],
    )?;
    c.bd.execute(
        "UPDATE guias SET practica=?1, publicada=?2, cambiado=?2 WHERE id=?3",
        params![practica, c.ahora, g.id],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"practica":practica}),
        Some(format!("Publica la guía «{}»", g.titulo)),
    ))
}

fn retirar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let t = practica_suya(c, c.camino[1])?;
    let n =
        c.bd.execute("DELETE FROM guia_publicada WHERE practica=?", [c.camino[1]])?;
    if n == 0 {
        return falta("Esa práctica no tiene guía.");
    }
    c.bd.execute(
        "UPDATE guias SET publicada=NULL WHERE practica=?",
        [c.camino[1]],
    )?;
    Ok(Cambio::bien(&format!("Retira la guía de «{t}»")))
}

// Lo repartido
fn repartida(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (titulo, practica) = practicas::de_quien(c, c.camino[1])?;
    let pasos = filas(
        c.bd,
        "SELECT orden,texto,ancho,alto,bytes FROM guia_publicada WHERE practica=? ORDER BY orden",
        [&practica],
    )?;
    hecho(json!({"titulo":titulo,"pasos":pasos}))
}

fn repartida_imagen(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (_, practica) = practicas::de_quien(c, c.camino[1])?;
    let n: i64 = c.camino[3].parse().unwrap_or(-1);
    jpeg(
        c.bd.query_row(
            "SELECT foto FROM guia_publicada WHERE practica=? AND orden=?",
            params![practica, n],
            |r| r.get(0),
        )
        .optional()?,
    )
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn foto(w: u16, h: u16) -> Vec<u8> {
        let mut res = Vec::new();
        let datos = vec![90; usize::from(w) * usize::from(h) * 3];
        jpeg_encoder::Encoder::new(&mut res, 80)
            .encode(&datos, w, h, jpeg_encoder::ColorType::Rgb)
            .unwrap();
        res
    }

    #[test]
    fn solo_entra_un_jpeg_entero_y_se_vuelve_a_escribir() {
        let (limpia, w, h) = redibujar(&foto(64, 48)).unwrap();
        assert_eq!((w, h), (64, 48));
        assert!(limpia.starts_with(&[0xff, 0xd8, 0xff]));
        // Lo que venga detrás de la imagen no se guarda.
        let mut con_cola = foto(64, 48);
        con_cola.extend_from_slice(b"<script>alert(1)</script>");
        let (limpia, ..) = redibujar(&con_cola).unwrap();
        assert!(!limpia.windows(8).any(|x| x == b"<script>"));
    }

    #[test]
    fn lo_que_no_es_un_jpeg_no_entra() {
        let entero = foto(64, 48);
        for malo in [
            b"".to_vec(),
            b"<svg onload=alert(1)>".to_vec(),
            b"\x89PNG\r\n\x1a\n0000".to_vec(),
            b"GIF89a".to_vec(),
            b"\xff\xd8\xff<html>".to_vec(),
            entero[..entero.len() / 2].to_vec(),
        ] {
            assert!(
                redibujar(&malo).is_none(),
                "{:?}",
                &malo[..malo.len().min(12)]
            );
        }
    }

    #[test]
    fn los_topes_de_tamano() {
        assert!(redibujar(&foto(2561, 2)).is_none());
        assert!(redibujar(&foto(2, 2561)).is_none());
        assert!(redibujar(&foto(2560, 1601)).is_none());
        assert!(redibujar(&foto(2560, 1600)).is_some());
        let mut enorme = foto(8, 8);
        enorme.resize(TOPE_FOTO + 1, 0);
        assert!(redibujar(&enorme).is_none());
    }

    #[test]
    fn el_texto_propuesto_no_depende_de_lo_escrito() {
        assert_eq!(
            propuesta("escrito-intro"),
            "Escribe lo que toque y pulsa Intro."
        );
        assert_eq!(propuesta("hola123"), "");
    }

    #[test]
    fn parametros() {
        let u = "/api/guias/x/pasos?escritorio=a1&como=clic"
            .parse()
            .unwrap();
        assert_eq!(parametro(&u, "escritorio"), "a1");
        assert_eq!(parametro(&u, "como"), "clic");
        assert_eq!(parametro(&u, "otro"), "");
    }
}
