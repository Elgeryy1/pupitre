//! Alta de medios y subida por trozos. Lo que llega se guarda aunque se corte la conexión.
use super::*;
use recursos::{Fallo, Res, resolver, vacio};
use std::sync::Arc;
use vertido::{JUNTO, Vertido};

pub(super) const CABEZA: i64 = 40960; // con esto se reconoce un ISO
const TROZO: i64 = 64 << 20;
const RESERVA: i64 = 20 * motor::GIB;
pub(super) const SIN_SITIO: &str = "No queda sitio en el servidor para ese archivo. Borra algún medio, plantilla o escritorio y pulsa «Continuar».";

pub(in crate::solo) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::POST, ["medios"]) => Ruta::nueva(Rol::Docente, |c| resolver(nuevo(c))),
        // El archivo no es JSON: lo atiende «recibir».
        (&Method::PUT, ["medios", id, "datos"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Docente, |_| Err("Falta el archivo.".into()))
        }
        _ => return None,
    })
}

/// Qué tiene de malo el archivo. Sin cabeza solo se juzga el tamaño.
pub(super) fn reconocer(tipo: &str, cabeza: &[u8], tam: i64) -> Option<&'static str> {
    let ajenos: [&[u8]; 7] = [
        b"QFI\xfb",
        b"QED\0",
        b"KDMV",
        b"COWD",
        b"vhdxfile",
        b"conectix",
        b"# Disk Desc",
    ];
    if ajenos.iter().any(|x| cabeza.starts_with(x)) {
        // El motor leería en su cabecera de qué otro disco depende.
        return Some("Es un disco virtual, no una imagen de CD ni de disquete.");
    }
    if tipo == "disquete" {
        let tamanos = [
            163840, 184320, 327680, 368640, 737280, 1228800, 1474560, 1720320, 2949120,
        ];
        return (!tamanos.contains(&tam))
            .then_some("No es una imagen de disquete: su tamaño no corresponde a ninguno.");
    }
    let marca = cabeza.get(32769..32774);
    (tam < CABEZA || !cabeza.is_empty() && marca != Some(b"CD001") && marca != Some(b"BEA01"))
        .then_some("No es una imagen ISO de CD o DVD.")
}

/// «menos» es lo que ese mismo medio ya tenía apalabrado.
pub(super) fn cabe(bd: &Connection, m: &dyn Motor, tam: i64, menos: i64) -> Res<()> {
    let maximo = sesion::ajuste(bd, "medio_max_gb")?.as_i64().unwrap_or(12);
    if tam > maximo.saturating_mul(motor::GIB) {
        return Err(Fallo::Aviso(
            StatusCode::PAYLOAD_TOO_LARGE,
            format!("El archivo ocupa demasiado: el máximo son {maximo} GB."),
        ));
    }
    let apalabrado: i64 = bd.query_row(
        "SELECT coalesce(sum(tam-recibido),0) FROM medios WHERE estado IN('subiendo','bajando')",
        [],
        |f| f.get(0),
    )?;
    let medio = format!("{}-medio-nuevo.iso", m.prefijo());
    if m.espacio_de(&medio)?.1 - (apalabrado - menos) - tam < RESERVA {
        return Err(Fallo::Aviso(
            StatusCode::INSUFFICIENT_STORAGE,
            "No queda sitio en el servidor para ese archivo. Borra algún medio, plantilla o escritorio.".into(),
        ));
    }
    Ok(())
}

/// El medio desaparece ya. Su archivo lo quita la limpieza.
pub(in crate::solo) fn tirar(bd: &Connection, id: &str) -> Result<(), Error> {
    for sql in [
        "INSERT OR IGNORE INTO sobrantes SELECT volumen FROM medios WHERE id=?",
        "DELETE FROM compartido WHERE tipo='medio' AND objeto=?",
        "DELETE FROM medios WHERE id=?",
    ] {
        bd.execute(sql, [id])?;
    }
    Ok(())
}

fn nuevo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    let (nombre, detalle) = medios::textos(d)?;
    let Some(tipo @ ("iso" | "disquete")) = d["tipo"].as_str() else {
        return recursos::mal("Elige si es un CD o DVD, o un disquete.");
    };
    let (mut origen, mut tam) = (String::new(), 0);
    if vacio(&d["url"]) {
        tam = match &d["tam"] {
            n if n.is_u64() => n.as_i64().unwrap_or(i64::MAX),
            _ => 0,
        };
        if tam <= 0 {
            return recursos::mal("Elige un archivo que no esté vacío.");
        }
        if let Some(m) = reconocer(tipo, b"", tam) {
            return recursos::mal(m);
        }
        cabe(c.bd, &*c.motor, tam, 0)?;
    } else {
        origen = pupitre::descarga::revisar(d["url"].as_str().unwrap_or(""))
            .map_err(str::to_owned)?
            .to_string();
    }
    let grupo: String = c.bd.query_row(
        "SELECT grupo FROM personas WHERE id=?",
        [c.persona.id],
        |f| f.get(0),
    )?;
    if let Some(f) = crear::limites(c, c.persona, &grupo, "", 0, true, crear::Alta::Medio)? {
        return Err(Fallo::Hecho(f));
    }
    let id = crear::clave();
    let fin = if tipo == "iso" { "iso" } else { "img" };
    let volumen = format!("{}-medio-{id}.{fin}", c.motor.prefijo());
    let archivo: String = d["archivo"]
        .as_str()
        .unwrap_or("")
        .chars()
        .take(255)
        .collect();
    let estado = if origen.is_empty() {
        "subiendo"
    } else {
        "bajando"
    };
    c.bd.execute(
        "INSERT INTO medios(id,nombre,detalle,tipo,volumen,tam,estado,origen,archivo,dueno,creado,tocado) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?11)",
        params![id, nombre, detalle, tipo, volumen, tam, estado, origen, archivo, c.persona.id, c.ahora],
    )?;
    if origen.is_empty() && !c.motor.tarda() {
        c.motor.crudo(&volumen, tam)?;
    }
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id,"trozo":TROZO}),
        Some(format!("Añade el medio «{nombre}»")),
    ))
}

struct Trozo {
    id: String,
    volumen: String,
    desde: i64,
    largo: i64,
    tam: i64,
}

/// Comprueba el turno y lo aparta: nadie más escribe en ese medio hasta «terminar».
fn reservar(c: &mut Contexto<'_>, largo: Option<i64>) -> Res<Trozo> {
    let id = c.camino[1];
    if medios::propio(c, id)?.is_none() {
        return recursos::falta("Ese medio no existe.");
    }
    let (volumen, estado, tam, recibido): (String, String, i64, i64) = c.bd.query_row(
        "SELECT volumen,estado,tam,recibido FROM medios WHERE id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?)),
    )?;
    if estado != "subiendo" || c.equipos.escribiendo.contains(id) {
        return recursos::conflicto("Ese medio no está esperando datos.".into());
    }
    let q = sesion::consultas::parametros(c.uri).unwrap_or_default();
    let desde = q
        .get("desde")
        .filter(|s| (1..=15).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit()))
        .and_then(|s| s.parse::<i64>().ok());
    if desde != Some(recibido) {
        return Err(Fallo::Hecho(Cambio::json(
            StatusCode::CONFLICT,
            json!({"error":"La subida sigue por otro punto.","recibido":recibido}),
            None,
        )));
    }
    let Some(largo) = largo.filter(|&n| n > 0 && n <= TROZO && recibido + n <= tam) else {
        return Err(Fallo::Aviso(
            StatusCode::PAYLOAD_TOO_LARGE,
            "El trozo no tiene el tamaño esperado.".into(),
        ));
    };
    c.equipos.escribiendo.insert(id.to_owned());
    Ok(Trozo {
        id: id.to_owned(),
        volumen,
        desde: recibido,
        largo,
        tam,
    })
}

pub(in crate::solo) async fn recibir(
    p: Arc<PortalSolo>,
    r: Peticion,
    q: Quien,
) -> Result<Respuesta, Error> {
    let largo = r
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok()?.parse().ok());
    let portal = p.clone();
    let (res, trozo) = tokio::task::spawn_blocking(move || {
        let mut trozo = None;
        let res = portal.operar(&q, Rol::Docente, |c| {
            resolver(reservar(c, largo).map(|t| {
                trozo = Some(t);
                Cambio::json(StatusCode::OK, json!({}), None)
            }))
        })?;
        Ok::<_, Error>((res, trozo))
    })
    .await??;
    let Some(t) = trozo.filter(|_| res.status().is_success()) else {
        return Ok(res);
    };
    // Va aparte: si quien sube se marcha, lo que ha llegado se aprovecha igual.
    tokio::spawn(async move {
        let escrito = copiar(&p, r.into_body(), &t).await;
        tokio::task::spawn_blocking(move || terminar(&mut *p.estado()?, &t, escrito)).await?
    })
    .await?
}

/// Lo que ha entrado y, si ya se puede reconocer, el principio del archivo.
async fn copiar(p: &Arc<PortalSolo>, mut cuerpo: Incoming, t: &Trozo) -> Res<(i64, Vec<u8>)> {
    let aparte = vertido::apartar(&*p.estado()?, &t.volumen);
    // El motor real no crea el archivo hasta que llega el primer trozo: así una caída no deja ninguno sin dueño.
    let nuevo = (t.desde == 0).then_some(t.tam);
    let mut v = Vertido::abrir(p, &t.volumen, (t.desde, t.largo), nuevo, aparte).await?;
    let (mut junto, mut sigue, mut fallo) = (Vec::new(), true, None);
    let mut va = 0;
    while sigue {
        match tokio::time::timeout(Duration::from_secs(60), cuerpo.frame()).await {
            Ok(Some(Ok(f))) => {
                if let Ok(dato) = f.into_data() {
                    va += dato.len() as i64;
                    if va > t.largo {
                        return recursos::mal("Petición no válida.");
                    }
                    // Si ya no cabe, se sigue leyendo: quien sube tiene que poder recibir la explicación.
                    if fallo.is_none() {
                        junto.extend_from_slice(&dato);
                    }
                }
            }
            _ => sigue = false, // el final, un corte o demasiado silencio
        }
        if junto.len() >= JUNTO || !sigue && !junto.is_empty() {
            fallo = v.escribir(std::mem::take(&mut junto)).await.err();
        }
    }
    if let Some(e) = fallo {
        return Err(e.into());
    }
    let recibido = v.por();
    v.cerrar().await?;
    let mut cabeza = vec![];
    if t.desde < CABEZA && (CABEZA <= recibido || recibido == t.tam) {
        cabeza = vertido::leer(p, &t.volumen, 0, CABEZA.min(t.tam)).await?;
    }
    Ok((recibido, cabeza))
}

fn terminar(e: &mut Estado, t: &Trozo, escrito: Res<(i64, Vec<u8>)>) -> Result<Respuesta, Error> {
    e.equipos.escribiendo.remove(&t.id);
    let (recibido, cabeza) = match escrito {
        Ok(n) => n,
        Err(Fallo::Aviso(s, m)) => return Ok(error(s, &m)),
        // Lo ya apuntado sigue valiendo: se continúa desde ahí cuando haya sitio.
        Err(Fallo::Interno(err)) if almacenes_portal::sin_sitio(&err.to_string()) => {
            return Ok(error(StatusCode::INSUFFICIENT_STORAGE, SIN_SITIO));
        }
        Err(Fallo::Interno(err)) => return Err(err),
        Err(Fallo::Hecho(_)) => return Err("Respuesta inesperada.".into()),
    };
    let ahora = segundos()?;
    e.bd.a_la_vez(|bd| {
        let Some((tipo, tam)) = bd
            .query_row(
                "SELECT tipo,tam FROM medios WHERE id=? AND estado='subiendo'",
                [&t.id],
                |f| Ok((f.get::<_, String>(0)?, f.get::<_, i64>(1)?)),
            )
            .optional()?
        else {
            return Ok(error(StatusCode::NOT_FOUND, "Ese medio no existe."));
        };
        let listo = recibido == tam;
        // Con el principio ya se sabe si es lo que dice ser: no se dejan subir varios gigas para nada.
        if !cabeza.is_empty()
            && let Some(m) = reconocer(&tipo, &cabeza, tam)
        {
            tirar(bd, &t.id)?;
            return Ok(error(StatusCode::UNSUPPORTED_MEDIA_TYPE, m));
        }
        bd.execute(
            "UPDATE medios SET recibido=?1,tocado=?2,estado=CASE WHEN ?3 THEN 'listo' ELSE estado END,aviso='' WHERE id=?4",
            params![recibido, ahora, listo, t.id],
        )?;
        Ok(sesion::json_respuesta(
            StatusCode::OK,
            json!({"recibido":recibido,"listo":listo}),
        ))
    })
}

/// Lo que quedó a medias con el portal anterior.
pub(in crate::solo) fn retomar(bd: &Connection, m: &dyn Motor) -> Result<(), Error> {
    let borrando = bd
        .prepare("SELECT id FROM medios WHERE estado='borrando'")?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for id in borrando {
        tirar(bd, &id)?;
    }
    bd.execute("UPDATE medios SET estado='error',aviso='La descarga se interrumpió. Pulsa «Reintentar».' WHERE estado='bajando'",[])?;
    if m.tarda() {
        return Ok(());
    }
    // El motor simulado no conserva el principio del archivo: sin él no se podría reconocer.
    bd.execute(
        "UPDATE medios SET recibido=0 WHERE recibido<? AND estado IN('subiendo','error')",
        [CABEZA],
    )?;
    Ok(())
}

/// Subidas sin terminar desde hace dos días.
pub(super) fn olvidadas(bd: &Connection, q: &Equipos, ahora: f64) -> Result<(), Error> {
    let viejas = bd
        .prepare("SELECT id FROM medios WHERE estado='subiendo' AND tocado<?")?
        .query_map([ahora - 48. * 3600.], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for id in viejas.iter().filter(|i| !q.escribiendo.contains(*i)) {
        tirar(bd, id)?;
    }
    Ok(())
}
