//! Consultas que no abren, renuevan ni cierran sesiones. Solo Python migra el esquema.
use super::*;
use hyper::{HeaderMap, Method, header};
use pupitre::permisos::{Persona, Rol};
use rusqlite::{Connection, OpenFlags, OptionalExtension, params};
use serde::{Deserialize, Serialize};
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

/// La clave de API, si llega con una. Entonces no cuenta ninguna galleta.
pub(super) fn portador(h: &HeaderMap) -> Option<&str> {
    let valor = h.get(header::AUTHORIZATION)?.as_bytes();
    let (tipo, clave) = valor.split_at_checked(7)?;
    tipo.eq_ignore_ascii_case(b"bearer ")
        .then(|| std::str::from_utf8(clave).unwrap_or_default().trim())
}

/// Lo que se guarda de quien pide: la huella de su sesión, o la de su clave de API con «api:» delante.
/// Con ella `cuenta` comprueba las dos igual en todas partes, también en las conexiones que siguen abiertas.
pub(super) fn huella(h: &HeaderMap) -> Option<String> {
    let Some(clave) = portador(h) else {
        return ficha(h).map(sha256);
    };
    let bien = clave.starts_with("pup_") && clave.chars().count() <= 100;
    Some(if bien {
        format!("{API}{}", sha256(&format!("api:{clave}")))
    } else {
        API.into()
    })
}
const API: &str = "api:";

/// Lo más que puede hacer una clave de API, contado desde lo que ya puede su dueño.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub(super) enum Permiso {
    Lectura,
    Asistente,
    Todo,
}
impl Permiso {
    pub(super) fn nombre(self) -> &'static str {
        match self {
            Self::Lectura => "lectura",
            Self::Asistente => "asistente",
            Self::Todo => "todo",
        }
    }
}

/// Una clave de API, sin su valor.
pub(super) struct Llave {
    pub(super) id: i64,
    pub(super) nombre: String,
    pub(super) permiso: Permiso,
}
/// La clave con la que llega. Nada si llega con una sesión.
pub(super) fn llave(bd: &Connection, huella: &str) -> Result<Option<Llave>, Error> {
    let Some(h) = huella.strip_prefix(API) else {
        return Ok(None);
    };
    let (id, nombre, permiso) = bd.query_row(
        "SELECT id,nombre,permiso FROM claves_api WHERE huella=?",
        [h],
        |f| Ok((f.get(0)?, f.get(1)?, f.get::<_, String>(2)?)),
    )?;
    Ok(Some(Llave {
        id,
        nombre,
        permiso: serde_json::from_value(json!(permiso))?,
    }))
}
pub(super) fn permiso(bd: &Connection, huella: &str) -> Result<Option<Permiso>, Error> {
    Ok(llave(bd, huella)?.map(|k| k.permiso))
}

/// Apunta que se acaba de usar, como mucho una vez por minuto. Con una sesión no hace nada.
pub(super) fn usada(bd: &Connection, huella: &str, ahora: f64) -> Result<(), Error> {
    if let Some(h) = huella.strip_prefix(API) {
        bd.execute(
            "UPDATE claves_api SET usada=?1 WHERE huella=?2 AND caduca>?1 AND COALESCE(usada,0)<?1-60
             AND persona IN(SELECT id FROM personas WHERE activa=1 AND rol<>'alumno')",
            params![ahora, h],
        )?;
    }
    Ok(())
}

pub(super) fn ficha(h: &HeaderMap) -> Option<&str> {
    if portador(h).is_some() {
        return None;
    }
    let marca = h
        .get("x-pupitre-sesion")
        .map(|v| v.to_str())
        .transpose()
        .ok()?
        .unwrap_or_default();
    let mut todas = fichas(h);
    if marca.is_empty() {
        todas.next_back().filter(|v| !v.is_empty())
    } else {
        todas
            .find(|valor| marca.len() == 24 && sha256(&format!("marca:{valor}")).starts_with(marca))
    }
}

/// Se miran bytes: una galleta ajena puede traer cualquiera. Una ficha ilegible cuenta como vacía y conserva su sitio.
fn fichas(h: &HeaderMap) -> impl DoubleEndedIterator<Item = &str> {
    h.get_all(header::COOKIE)
        .iter()
        .flat_map(|v| v.as_bytes().split(|&b| b == b';'))
        .filter_map(|trozo| {
            let resto = trozo.trim_ascii().strip_prefix(b"vdi_sesion")?;
            let valor = match resto.split_first() {
                None => &[],
                Some((b'=', valor)) => valor,
                // Un nombre con espacios antes del «=» no es el nuestro, como hasta ahora.
                Some(_) => return None,
            };
            let valor = std::str::from_utf8(valor).unwrap_or_default();
            Some(valor.trim_matches('"'))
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
    pub(super) llave: Option<Permiso>,
}
impl Cuenta {
    /// Lo que cambia cómo se entra en una cuenta no se hace con una clave: si se filtra, no debe bastar para quedarse con la cuenta.
    pub(super) fn solo_portal(&self, personal: bool) -> Option<Respuesta> {
        (personal && self.llave.is_some()).then(|| {
            error(
                StatusCode::FORBIDDEN,
                "Esto solo se puede hacer desde el portal, no con una clave de API.",
            )
        })
    }
}

/// A quien usa una clave no se le pide lo que solo puede resolver delante del portal, como mudar la cuenta o poner su correo.
const CON_CLAVE: &str = "SELECT p.id,p.rol,p.categoria,p.cambiar,p.clave='externa$$',0,p.condiciones,0.0,0,k.caduca,NULL,k.permiso
    FROM claves_api k JOIN personas p ON p.id=k.persona WHERE k.huella=?2 AND k.caduca>?1 AND p.activa=1
    AND p.rol IN('docente','gestor','admin') AND k.permiso IN('lectura','asistente','todo')";

/// Ver como otra persona dura lo que la sesión de administración que lo abrió: si se cierra, por ejemplo al cambiar su contraseña, se acaba.
pub(super) fn cuenta(bd: &Connection, huella: &str, ahora: f64) -> Result<Option<Cuenta>, Error> {
    let sql="SELECT p.id,p.rol,p.categoria,p.cambiar AND COALESCE(z.proveedor,'')='' AND x.huella IS NULL,
        p.clave='externa$$',x.huella IS NOT NULL,p.condiciones,p.mudar,
        p.correo='' AND COALESCE(p.correo_pedido,0)<>0 AND p.correo_luego<?1,s.caduca,z.fin,NULL
        FROM sesiones s JOIN personas p ON p.id=s.persona
        LEFT JOIN plazos z ON z.huella=s.huella LEFT JOIN suplencias x ON x.huella=s.huella
        LEFT JOIN personas a ON a.id=x.admin WHERE s.huella=?2 AND s.caduca>?1 AND p.activa=1
        AND (x.huella IS NULL OR a.activa=1 AND a.rol='admin' AND EXISTS(SELECT 1 FROM sesiones WHERE huella=x.volver))";
    let (sql, huella) = match huella.strip_prefix(API) {
        Some(h) => (CON_CLAVE, h),
        None => (sql, huella),
    };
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
                llave: match f.get::<_, Option<String>>(11)? {
                    Some(p) => Some(
                        serde_json::from_value(json!(p))
                            .map_err(|_| rusqlite::Error::InvalidQuery)?,
                    ),
                    None => None,
                },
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
        llave: None,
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

pub(super) fn bloqueo(bd: &Connection, c: &Cuenta) -> Result<Option<String>, Error> {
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
        let estado = if c.llave.is_some() {
            StatusCode::SERVICE_UNAVAILABLE
        } else {
            StatusCode::UNAUTHORIZED
        };
        return Ok(Err(error(estado, &texto)));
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
    if let Some(r) = c.solo_portal(personal) {
        return Ok(Err(Some(r)));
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
        if c.llave.is_some() {
            return Ok(Some(error(
                StatusCode::CONFLICT,
                "Una clave de API no tiene sesión que alargar.",
            )));
        }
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

#[test]
fn esquema_bearer() {
    use hyper::header::HeaderValue;
    let mut h = HeaderMap::new();
    h.insert(
        header::COOKIE,
        HeaderValue::from_static("vdi_sesion=la-mia"),
    );
    assert_eq!(huella(&h), Some(sha256("la-mia")));
    for (valor, esperada) in [
        ("Bearer ", Some("")),
        ("bEaReR  pup_prueba ", Some("pup_prueba")),
        ("Basic prueba", None),
        ("Bearer", None),
    ] {
        h.insert(header::AUTHORIZATION, HeaderValue::from_static(valor));
        assert_eq!(portador(&h), esperada);
        assert_eq!(ficha(&h).is_none(), esperada.is_some()); // con una clave, aunque no valga, la galleta no cuenta
        let mia = match esperada {
            None => sha256("la-mia"),
            Some("") => API.into(),
            Some(c) => format!("{API}{}", sha256(&format!("api:{c}"))),
        };
        assert_eq!(huella(&h), Some(mia));
    }
}

#[test]
fn una_galleta_ajena_no_anula_la_sesion() -> Result<(), Error> {
    for (galletas, esperada) in [
        ("vdi_sesion=la-mia; otra=ñ", Some("la-mia")),
        ("otra=ñ; vdi_sesion=\"la-mia\"", Some("la-mia")),
        ("ñ=1; vdi_sesion=la-mia", Some("la-mia")),
        // La nuestra, ilegible o vacía, no cede el sitio a la anterior.
        ("vdi_sesion=la-mia; vdi_sesion=ñ", Some("ñ")),
        ("vdi_sesion=la-mia; vdi_sesion", None),
        ("vdi_sesionx=la-mia", None),
    ] {
        let mut h = HeaderMap::new();
        h.insert(header::COOKIE, galletas.as_bytes().try_into()?);
        assert_eq!(ficha(&h), esperada, "{galletas}");
    }
    Ok(())
}
