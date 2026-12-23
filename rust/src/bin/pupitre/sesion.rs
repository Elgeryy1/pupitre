//! Consultas que no abren, renuevan ni cierran sesiones. Solo Python migra el esquema.
use super::*;
use hyper::{HeaderMap, Method, header};
use pupitre::permisos::{Persona, Rol};
use rusqlite::{Connection, OpenFlags, OptionalExtension, params};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

pub(super) const ESQUEMA: i64 = 5;

pub(super) mod consultas;
use consultas::Consulta;

pub(super) fn sha256(texto: &str) -> String {
    use std::fmt::Write;
    let mut res = String::with_capacity(64);
    for b in Sha256::digest(texto.as_bytes()) {
        let _ = write!(res, "{b:02x}");
    }
    res
}

pub(super) fn ficha(h: &HeaderMap) -> Option<&str> {
    let marca = h
        .get("x-pupitre-sesion")
        .map(|v| v.to_str())
        .transpose()
        .ok()?
        .unwrap_or_default();
    if h.get_all(header::COOKIE)
        .iter()
        .any(|v| v.to_str().is_err())
    {
        return None;
    }
    let mut todas = fichas(h);
    if marca.is_empty() {
        todas.next_back().filter(|v| !v.is_empty())
    } else {
        todas
            .find(|valor| marca.len() == 24 && sha256(&format!("marca:{valor}")).starts_with(marca))
    }
}

fn fichas(h: &HeaderMap) -> impl DoubleEndedIterator<Item = &str> {
    h.get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|cab| cab.split(';'))
        .filter_map(|trozo| {
            let trozo = trozo.trim();
            let (nombre, valor) = trozo.split_once('=').unwrap_or((trozo, ""));
            (nombre == "vdi_sesion").then(|| valor.trim_matches('"'))
        })
}

pub async fn atender(r: &Peticion, base: &Path) -> Option<Respuesta> {
    if !matches!(*r.method(), Method::GET | Method::HEAD)
        || r.headers().contains_key(header::UPGRADE)
        || r.headers().contains_key(header::AUTHORIZATION)
    {
        return None;
    }
    let consulta = consultas::ruta(r.uri())?;
    if r.method() == Method::HEAD && matches!(consulta, Consulta::Almacenaje) {
        // Esta parte de Python registra GET sin añadir HEAD.
        return None;
    }
    let cab = |k: &str| r.headers().get(k)?.to_str().ok();
    if matches!(cab("sec-fetch-site"), Some("same-site" | "cross-site"))
        && cab("sec-fetch-mode") != Some("navigate")
    {
        return Some(error(StatusCode::FORBIDDEN, "Origen no permitido."));
    }
    let Some(f) = ficha(r.headers()) else {
        return Some(error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta."));
    };
    let huella = sha256(f);
    let ruta = base.to_owned();
    // Ante una migración, un bloqueo o una decisión que depende de memoria, decide Python.
    tokio::task::spawn_blocking(move || leer(&ruta, &huella, consulta))
        .await
        .ok()?
        .ok()?
}

pub(super) fn ajuste(bd: &Connection, clave: &str) -> Result<Value, Error> {
    let s: Option<String> = bd
        .query_row("SELECT valor FROM ajustes WHERE clave=?", [clave], |f| {
            f.get(0)
        })
        .optional()?;
    Ok(match s {
        Some(v) => serde_json::from_str(&v)?,
        None => Value::Null,
    })
}
pub(super) fn json_respuesta(estado: StatusCode, dato: Value) -> Respuesta {
    let mut r = texto(estado, "application/json; charset=utf-8", dato.to_string());
    archivos::cabeceras(&mut r, "no-store");
    r
}

pub(super) struct Cuenta {
    pub(super) persona: Persona,
    cambiar: bool,
    externa: bool,
    pub(super) suplente: bool,
    condiciones: i64,
    mudar: f64,
    comprobar_correo: bool,
    caduca: f64,
    fin: Option<f64>,
}

fn cuenta(bd: &Connection, huella: &str, ahora: f64) -> Result<Option<Cuenta>, Error> {
    let sql="SELECT p.id,p.rol,p.categoria,p.cambiar AND COALESCE(z.proveedor,'')='' AND x.huella IS NULL,
        p.clave='externa$$',x.huella IS NOT NULL,p.condiciones,p.mudar,
        p.correo='' AND COALESCE(p.correo_pedido,0)<>0 AND p.correo_luego<?1,s.caduca,z.fin
        FROM sesiones s JOIN personas p ON p.id=s.persona
        LEFT JOIN plazos z ON z.huella=s.huella LEFT JOIN suplencias x ON x.huella=s.huella
        LEFT JOIN personas a ON a.id=x.admin WHERE s.huella=?2 AND s.caduca>?1 AND p.activa=1
        AND (x.huella IS NULL OR a.activa=1 AND a.rol='admin')";
    Ok(bd
        .query_row(sql, params![ahora, huella], |f| {
            let rol = match f.get::<_, String>(1)?.as_str() {
                "alumno" => Rol::Alumno,
                "docente" => Rol::Docente,
                "gestor" => Rol::Gestor,
                "admin" => Rol::Admin,
                _ => return Err(rusqlite::Error::InvalidQuery),
            };
            Ok(Cuenta {
                persona: Persona {
                    id: f.get(0)?,
                    rol,
                    categoria: f.get(2)?,
                },
                cambiar: f.get(3)?,
                externa: f.get(4)?,
                suplente: f.get(5)?,
                condiciones: f.get(6)?,
                mudar: f.get(7)?,
                comprobar_correo: f.get(8)?,
                caduca: f.get(9)?,
                fin: f.get(10)?,
            })
        })
        .optional()?)
}

/// La persona, si ahora mismo puede usar el portal. Para lo que no depende de una sesión.
pub(super) fn por_numero(
    bd: &Connection,
    id: i64,
    ahora: f64,
    fallo_correo: f64,
) -> Result<Option<Persona>, Error> {
    let sql = "SELECT p.rol,p.categoria,p.condiciones,p.mudar,p.correo='' AND COALESCE(p.correo_pedido,0)<>0 AND p.correo_luego<?1
        FROM personas p WHERE p.id=?2 AND p.activa=1 AND p.cambiar=0";
    let Some((rol, categoria, condiciones, mudar, comprobar_correo)) = bd
        .query_row(sql, params![ahora, id], |f| {
            Ok((
                f.get::<_, String>(0)?,
                f.get(1)?,
                f.get(2)?,
                f.get(3)?,
                f.get(4)?,
            ))
        })
        .optional()?
    else {
        return Ok(None);
    };
    let c = Cuenta {
        persona: Persona {
            id,
            rol: serde_json::from_value(json!(rol))?,
            categoria,
        },
        cambiar: false,
        externa: false,
        suplente: false,
        condiciones,
        mudar,
        comprobar_correo,
        caduca: 0.,
        fin: None,
    };
    let puede = bloqueo(bd, &c)?.is_none()
        && (c.persona.rol == Rol::Admin
            || pendiente(bd, &c, ahora, Some(fallo_correo))? == Some(""));
    Ok(puede.then_some(c.persona))
}

fn leer(ruta: &Path, huella: &str, consulta: Consulta) -> Result<Option<Respuesta>, Error> {
    let mut conexion = Connection::open_with_flags(ruta, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    conexion.busy_timeout(Duration::from_millis(150))?;
    let bd = conexion.transaction()?;
    if bd.query_row("PRAGMA user_version", [], |f| f.get::<_, i64>(0))? != ESQUEMA {
        return Ok(None);
    }
    consultar(&bd, huella, consulta, None)
}

fn bloqueo(bd: &Connection, c: &Cuenta) -> Result<Option<String>, Error> {
    let p = &c.persona;
    if c.suplente || p.rol == Rol::Admin {
        return Ok(None);
    }
    mantenimiento(bd, &p.categoria)
}

pub(super) fn mantenimiento(bd: &Connection, categoria: &str) -> Result<Option<String>, Error> {
    let m = ajuste(bd, "mantenimiento")?;
    if m["global"] == true
        || m["categorias"]
            .as_array()
            .is_some_and(|l| l.iter().any(|g| g == categoria))
    {
        let texto = m["texto"]
            .as_str()
            .filter(|s| !s.is_empty())
            .unwrap_or("Pupitre está en mantenimiento. Vuelve a intentarlo más tarde.");
        return Ok(Some(texto.to_owned()));
    }
    Ok(None)
}

fn pendiente(
    bd: &Connection,
    c: &Cuenta,
    ahora: f64,
    fallo_correo: Option<f64>,
) -> Result<Option<&'static str>, Error> {
    let condiciones = ajuste(bd, "condiciones")?;
    let pendiente = if condiciones["activas"] == true
        && c.condiciones < condiciones["version"].as_i64().ok_or("Versión no válida")?
    {
        "condiciones"
    } else if c.mudar > 0. && c.mudar < ahora {
        "mudanza"
    } else if c.comprobar_correo
        && consultas::hay_correo(bd)?
        && ajuste(bd, "correo_obligatorio")?
            .as_array()
            .is_some_and(|roles| roles.contains(&json!(c.persona.rol)))
    {
        let Some(fallo_correo) = fallo_correo else {
            // En modo delante, Python lleva la cuenta de los envíos.
            return Ok(None);
        };
        if ahora - fallo_correo > 3600. {
            "correo"
        } else {
            ""
        }
    } else {
        ""
    };
    Ok(Some(pendiente))
}

pub(super) fn identificar(
    bd: &Connection,
    huella: &str,
    ahora: f64,
    personal: bool,
) -> Result<Result<Cuenta, Respuesta>, Error> {
    let Some(c) = cuenta(bd, huella, ahora)? else {
        return Ok(Err(error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta.")));
    };
    if let Some(texto) = bloqueo(bd, &c)? {
        return Ok(Err(error(StatusCode::UNAUTHORIZED, &texto)));
    }
    if personal && c.suplente {
        return Ok(Err(error(
            StatusCode::FORBIDDEN,
            "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
        )));
    }
    Ok(Ok(c))
}

pub(super) fn identificar_sin_cambio(
    bd: &Connection,
    huella: &str,
    ahora: f64,
    personal: bool,
) -> Result<Result<Cuenta, Respuesta>, Error> {
    let c = match identificar(bd, huella, ahora, personal)? {
        Ok(c) => c,
        Err(r) => return Ok(Err(r)),
    };
    if c.cambiar {
        return Ok(Err(error(
            StatusCode::FORBIDDEN,
            "Cambia antes tu contraseña.",
        )));
    }
    Ok(Ok(c))
}

pub(super) fn autorizar(
    bd: &Connection,
    huella: &str,
    ahora: f64,
    rol: Rol,
    previa: bool,
    personal: bool,
    fallo_correo: Option<f64>,
) -> Result<Result<(Cuenta, bool), Option<Respuesta>>, Error> {
    let c = match identificar_sin_cambio(bd, huella, ahora, personal)? {
        Ok(c) => c,
        Err(r) => return Ok(Err(Some(r))),
    };
    let p = &c.persona;
    let revisar = !c.suplente && p.rol != Rol::Admin;
    let mut falta = false;
    if revisar || previa && p.rol != Rol::Admin {
        let Some(pendiente) = pendiente(bd, &c, ahora, fallo_correo)? else {
            return Ok(Err(None));
        };
        falta = !pendiente.is_empty();
        if falta && !previa {
            return Ok(Err(Some(json_respuesta(
                StatusCode::FORBIDDEN,
                json!({"error":"Hay algo que debes aceptar en el portal antes de seguir.","pendiente":pendiente}),
            ))));
        }
    }
    if !p.al_menos(rol) {
        return Ok(Err(Some(error(
            StatusCode::FORBIDDEN,
            "No tienes permiso.",
        ))));
    }
    Ok(Ok((c, falta)))
}

pub(super) fn consultar(
    bd: &Connection,
    huella: &str,
    consulta: Consulta,
    fallo_correo: Option<f64>,
) -> Result<Option<Respuesta>, Error> {
    let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
    let (c, falta) = match autorizar(
        bd,
        huella,
        ahora,
        consulta.rol(),
        matches!(consulta, Consulta::Condiciones),
        false,
        fallo_correo,
    )? {
        Ok(v) => v,
        Err(r) => return Ok(r),
    };
    if matches!(consulta, Consulta::Sesion) {
        let minutos = ajuste(bd, "sesion")?["inactiva"].as_u64().unwrap_or(120);
        let fin = c.fin.filter(|&t| t != 0.);
        let dato = json!({"quedan":(c.caduca-ahora) as u64,"fin":(fin.unwrap_or(c.caduca)-ahora) as u64,
            "inactiva":if fin.is_some(){minutos.saturating_mul(60)}else{0},"renovable":fin.is_some() && !c.externa});
        return Ok(Some(json_respuesta(StatusCode::OK, dato)));
    }
    consultar_persona(bd, &c.persona, falta, ahora, consulta).map(Some)
}

pub(super) fn consultar_persona(
    bd: &Connection,
    p: &Persona,
    falta: bool,
    ahora: f64,
    consulta: Consulta,
) -> Result<Respuesta, Error> {
    let dato = match consulta {
        Consulta::Condiciones => {
            let x = ajuste(bd, "condiciones")?;
            let texto = if x["activas"] == true {
                x["texto"].as_str().ok_or("Falta el texto.")?
            } else {
                ""
            };
            json!({"texto":texto,"version":x["version"].as_i64().unwrap_or_default(),"pendiente":falta})
        }
        otra => return consultas::responder(bd, p, otra, ahora),
    };
    Ok(json_respuesta(StatusCode::OK, dato))
}
