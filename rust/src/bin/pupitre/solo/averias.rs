//! Los errores propios del portal llevan un número corto. Con él, quien administra ve qué pasó.
//! Solo se guarda la ruta sin nombres y el motivo que da el propio portal: nunca lo que llevaba la petición.
use super::*;
use http_body_util::BodyExt;
use rusqlite::{OptionalExtension, Transaction};

/// Topes: ni a base de provocar errores se llena la base.
const POR_PERSONA: i64 = 20;
const TOPE: i64 = 500;
const DIAS: f64 = 14.;
const SEGUNDOS_DIA: f64 = 86400.;

/// Lo que ha fallado por dentro, colgado de la respuesta. No llega a quien la recibe.
#[derive(Clone)]
pub(super) struct Detalle(pub(super) String);

pub(super) fn ruta(metodo: &Method, camino: &[&str]) -> Option<Ruta> {
    match (metodo, camino) {
        (&Method::GET, ["averias", n]) if !n.is_empty() => Some(Ruta::nueva(Rol::Admin, ver)),
        _ => None,
    }
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let hallado = c
        .bd
        .query_row(
            "SELECT a.numero,a.cuando,COALESCE(p.usuario,''),a.metodo,a.camino,a.detalle
             FROM averias a LEFT JOIN personas p ON p.id=a.persona WHERE a.numero=? AND a.cuando>?",
            params![c.camino[1], c.ahora - DIAS * SEGUNDOS_DIA],
            |f| {
                Ok(json!({"numero":f.get::<_,String>(0)?,"cuando":f.get::<_,f64>(1)?,
                    "usuario":f.get::<_,String>(2)?,"metodo":f.get::<_,String>(3)?,
                    "camino":f.get::<_,String>(4)?,"detalle":f.get::<_,String>(5)?,"dias":DIAS as i64}))
            },
        )
        .optional()?;
    Ok(match hallado {
        Some(x) => Cambio::json(StatusCode::OK, x, None),
        None => Cambio::fallo(StatusCode::NOT_FOUND, "No hay ningún error con ese número."),
    })
}

pub(super) fn limpiar(bd: &Transaction<'_>, ahora: f64) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM averias WHERE cuando<=?",
        [ahora - DIAS * SEGUNDOS_DIA],
    )?;
    Ok(())
}

/// La ruta sin identificadores ni nombres: solo quedan las palabras fijas.
fn sin_nombres(camino: &str) -> String {
    let trozo = |t: &str| {
        let fijo = t.len() <= 24
            && t.bytes()
                .all(|b| b.is_ascii_lowercase() || matches!(b, b'-' | b'_' | b'.'));
        if fijo { t } else { "…" }.to_owned()
    };
    let l = camino.split('/').take(8).map(trozo).collect::<Vec<_>>();
    l.join("/")
}

/// Sin lo que venga entre comillas, que puede ser un dato de alguien, y en una sola línea corta.
fn limpio(detalle: &str) -> String {
    let mut salida = String::new();
    let mut dentro = false;
    for c in detalle.chars() {
        if c == '"' {
            dentro = !dentro;
            salida.push(c);
            if dentro {
                salida.push('…');
            }
        } else if !dentro {
            salida.push(if c.is_control() { ' ' } else { c });
        }
    }
    salida.chars().take(300).collect()
}

struct Fallo<'a> {
    persona: Option<i64>,
    metodo: &'a str,
    camino: &'a str,
    detalle: &'a str,
}

/// El mismo fallo repetido en diez minutos conserva su número y no ocupa otra fila.
fn guardar(bd: &Transaction<'_>, f: &Fallo<'_>, ahora: f64) -> Result<String, Error> {
    let ya = bd
        .query_row(
            "SELECT numero FROM averias WHERE persona IS ? AND metodo=? AND camino=? AND detalle=? AND cuando>?",
            params![f.persona, f.metodo, f.camino, f.detalle, ahora - 600.],
            |r| r.get::<_, String>(0),
        )
        .optional()?;
    if let Some(numero) = ya {
        return Ok(numero);
    }
    limpiar(bd, ahora)?;
    let mut numero = String::new();
    for _ in 0..5 {
        numero = nuevo_numero();
        let puesto = bd.execute(
            "INSERT OR IGNORE INTO averias(numero,cuando,persona,metodo,camino,detalle) VALUES(?,?,?,?,?,?)",
            params![numero, ahora, f.persona, f.metodo, f.camino, f.detalle],
        )?;
        if puesto == 1 {
            break;
        }
    }
    // Primero el tope de cada cual, para que quien falla mucho solo pierda lo suyo.
    bd.execute(
        "DELETE FROM averias WHERE rowid IN (SELECT rowid FROM averias WHERE persona IS ?
         ORDER BY cuando DESC,rowid DESC LIMIT -1 OFFSET ?)",
        params![f.persona, POR_PERSONA],
    )?;
    bd.execute(
        "DELETE FROM averias WHERE rowid IN (SELECT rowid FROM averias ORDER BY cuando DESC,rowid DESC LIMIT -1 OFFSET ?)",
        [TOPE],
    )?;
    Ok(numero)
}

fn nuevo_numero() -> String {
    format!("{:06}", rand::random_range(0..1_000_000))
}

fn apuntar(
    portal: &PortalSolo,
    huella: &str,
    metodo: &str,
    camino: &str,
    detalle: &str,
) -> Option<String> {
    let mut estado = portal.estado().ok()?;
    estado
        .bd
        .a_la_vez(|bd| {
            let ahora = entrada::ahora()?;
            let persona = sesion::cuenta(bd, huella, ahora)?.map(|c| c.persona.id);
            let fallo = Fallo {
                persona,
                metodo,
                camino,
                detalle,
            };
            guardar(bd, &fallo, ahora)
        })
        .ok()
}

/// Pone el número a un error propio. Si no se puede guardar (la base es lo que falla), queda en el diario.
pub(super) async fn numerar(
    portal: &Arc<PortalSolo>,
    res: Respuesta,
    huella: Option<String>,
    metodo: String,
    camino: String,
) -> Respuesta {
    let detalle = res.extensions().get::<Detalle>().map(|d| limpio(&d.0));
    let detalle = detalle.unwrap_or_else(|| "Sin más detalle.".into());
    let mensaje = match res.into_body().collect().await {
        Ok(b) => serde_json::from_slice::<Value>(&b.to_bytes()).ok(),
        Err(_) => None,
    };
    let mensaje = mensaje
        .and_then(|v| v["error"].as_str().map(str::to_owned))
        .unwrap_or_else(|| "Algo ha fallado en el servidor. Inténtalo de nuevo.".into());
    let camino = sin_nombres(&camino);
    let portal = portal.clone();
    let hecho = tokio::task::spawn_blocking(move || {
        let huella = huella.unwrap_or_default();
        let guardado = apuntar(&portal, &huella, &metodo, &camino, &detalle);
        let numero = guardado.unwrap_or_else(nuevo_numero);
        eprintln!("Error {numero}: {metodo} {camino}: {detalle}");
        numero
    })
    .await;
    let Ok(numero) = hecho else {
        return error(StatusCode::INTERNAL_SERVER_ERROR, &mensaje);
    };
    error(
        StatusCode::INTERNAL_SERVER_ERROR,
        &format!("{mensaje} Número para pedir ayuda: {numero}."),
    )
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn sin_datos_de_nadie() {
        assert_eq!(
            sin_nombres("/api/personas/12/borrar"),
            "/api/personas/…/borrar"
        );
        assert_eq!(sin_nombres("/api/entradas/Ana%20P"), "/api/entradas/…");
        assert_eq!(
            limpio("invalid type: string \"secreta\",\nexpected u32"),
            "invalid type: string \"…\", expected u32"
        );
        assert_eq!(limpio(&"a".repeat(900)).len(), 300);
    }

    #[test]
    fn con_topes_y_caducidad() -> Result<(), Error> {
        let mut bd = Connection::open_in_memory()?;
        bd.execute_batch("CREATE TABLE personas(id INTEGER PRIMARY KEY, usuario TEXT)")?;
        // Solo su tabla: el resto de propias.sql pone disparadores sobre tablas que aquí no hay.
        let propias = include_str!("../escritura/propias.sql");
        let desde = propias
            .find("CREATE TABLE IF NOT EXISTS averias(")
            .ok_or("Falta la tabla de averías.")?;
        bd.execute_batch(
            propias[desde..]
                .split_inclusive(';')
                .next()
                .unwrap_or_default(),
        )?;
        let t = bd.transaction()?;
        let filas = |q: &str| t.query_row(q, [], |r| r.get::<_, i64>(0));
        let pon = |persona, camino: &str, ahora| {
            guardar(
                &t,
                &Fallo {
                    persona,
                    metodo: "GET",
                    camino,
                    detalle: "x",
                },
                ahora,
            )
        };
        let uno = pon(None, "/a", 1000.)?;
        assert_eq!(uno.len(), 6);
        assert_eq!(pon(None, "/a", 1100.)?, uno);
        for i in 0..100 {
            pon(None, &format!("/{i}"), 1200. + f64::from(i))?;
        }
        assert_eq!(filas("SELECT COUNT(*) FROM averias")?, POR_PERSONA);
        for p in 1..=40 {
            t.execute("INSERT INTO personas VALUES(?,'x')", [p])?;
            for i in 0..25 {
                pon(Some(p), &format!("/{i}"), 2000. + f64::from(i))?;
            }
        }
        assert_eq!(filas("SELECT COUNT(*) FROM averias")?, TOPE);
        limpiar(&t, 3000. + DIAS * SEGUNDOS_DIA)?;
        assert_eq!(filas("SELECT COUNT(*) FROM averias")?, 0);
        Ok(())
    }
}
