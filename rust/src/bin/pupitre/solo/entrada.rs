//! Entrada por contraseña local. El cálculo costoso se hace sin retener SQLite.
use super::*;
use base16ct::lower::encode_string;
use base64ct::{Base64UrlUnpadded, Encoding};
use ring::hmac;
use rusqlite::OptionalExtension;
use sesion::ajuste;
use std::{
    io::Write,
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::PathBuf,
};
use subtle::ConstantTimeEq;

pub(super) struct Instalacion {
    ruta: PathBuf,
    codigo: String,
}

fn configurado(bd: &Connection) -> Result<bool, Error> {
    Ok(bd.query_row(
        "SELECT EXISTS(SELECT 1 FROM personas WHERE rol='admin')",
        [],
        |r| r.get(0),
    )?)
}

impl Instalacion {
    pub fn preparar(bd: &Connection, base: &Path) -> Result<Option<Self>, Error> {
        if configurado(bd)? {
            return Ok(None);
        }
        let ruta = base.with_file_name("codigo-instalacion");
        let codigo = match File::options()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&ruta)
        {
            Ok(mut f) => {
                let codigo = (0..4)
                    .map(|_| format!("{:04}", rand::random_range(0..10000)))
                    .collect::<Vec<_>>()
                    .join("-");
                writeln!(f, "{codigo}")?;
                f.sync_all()?;
                codigo
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {
                let m = ruta.symlink_metadata()?;
                if !m.is_file() || m.nlink() != 1 || m.mode() & 0o077 != 0 || m.len() > 32 {
                    return Err("Revisa el código de instalación.".into());
                }
                std::fs::read_to_string(&ruta)?.trim().to_owned()
            }
            Err(e) => return Err(e.into()),
        };
        let codigo = codigo.replace('-', "");
        if codigo.len() != 16 || !codigo.bytes().all(|b| b.is_ascii_digit()) {
            return Err("Código de instalación no válido.".into());
        }
        Ok(Some(Self { ruta, codigo }))
    }
}

fn ya_configurado() -> Respuesta {
    error(StatusCode::CONFLICT, "El portal ya está configurado.")
}
fn incorrecta() -> Respuesta {
    error(
        StatusCode::UNAUTHORIZED,
        "Usuario o contraseña incorrectos.",
    )
}
pub(super) fn ahora() -> Result<f64, Error> {
    Ok(SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64())
}

impl PortalSolo {
    pub(super) fn configurar(
        &self,
        d: &Value,
        anterior: &str,
        ip: &str,
    ) -> Result<Respuesta, Error> {
        {
            let mut e = self.estado()?;
            let Some(inst) = &e.instalacion else {
                return Ok(ya_configurado());
            };
            if e.freno.espera(&["configurar"]) > 0 {
                return Ok(error(
                    StatusCode::TOO_MANY_REQUESTS,
                    "Demasiados intentos. Espera un momento.",
                ));
            }
            let recibido = d["codigo"]
                .as_str()
                .unwrap_or("")
                .bytes()
                .filter(u8::is_ascii_digit)
                .collect::<Vec<_>>();
            if !bool::from(inst.codigo.as_bytes().ct_eq(&recibido)) {
                e.freno.fallo(&["configurar"]);
                return Ok(error(
                    StatusCode::FORBIDDEN,
                    "El código de instalación no es correcto.",
                ));
            }
        }
        let clave = d["clave"].as_str().unwrap_or("");
        if !(10..=200).contains(&clave.chars().count()) {
            return Ok(error(
                StatusCode::BAD_REQUEST,
                "La contraseña debe tener al menos 10 caracteres.",
            ));
        }
        let u = match claves::usuario(d) {
            Ok(u) => u,
            Err(m) => return Ok(error(StatusCode::BAD_REQUEST, &m)),
        };
        let nombre = match claves::texto(d, "nombre", "el nombre", 60) {
            Ok(x) => x,
            Err(m) => return Ok(error(StatusCode::BAD_REQUEST, &m)),
        };
        let guardada = claves::cifrar(clave)?;
        let mut e = self.estado()?;
        let res = e.bd.a_la_vez(|bd| {
            if configurado(bd)? {
                return Ok(ya_configurado());
            }
            if bd.query_row(
                "SELECT EXISTS(SELECT 1 FROM personas WHERE usuario=?)",
                [&u],
                |r| r.get::<_, bool>(0),
            )? {
                return Ok(error(
                    StatusCode::CONFLICT,
                    &format!("Ya existe el usuario «{u}»."),
                ));
            }
            let t = ahora()?;
            let id = personas::insertar(bd, &u, &nombre, None, &guardada, t)?;
            abrir(bd, id, anterior, ip, t, Motivo::Configurar)
        })?;
        if res.status().is_success()
            && let Some(inst) = e.instalacion.take()
            && std::fs::remove_file(inst.ruta).is_err()
        {
            eprintln!("El código de instalación ya no sirve, pero no se pudo quitar el archivo.");
        }
        Ok(res)
    }

    pub(super) fn entrar(
        &self,
        d: &Value,
        anterior: &str,
        ip: &str,
        galleta: &str,
        turno: &mut Option<Turno>,
    ) -> Result<Respuesta, Error> {
        let u = usuario(d);
        let clave = d["clave"]
            .as_str()
            .filter(|s| s.chars().count() <= 1024)
            .unwrap_or("");
        let (local, total, red, suyos) = (
            format!("u:{u}@{ip}"),
            format!("t:{u}"),
            format!("ip:{ip}"),
            format!("de:{u}@{ip}"),
        );
        let claves = [local.as_str(), total.as_str(), red.as_str()];
        let (guardada, equipo) = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let equipo = equipo(bd, galleta)?;
            let mut falta = e.freno.espera(&claves);
            if falta > 0
                && let Some((id, k)) = &equipo
            {
                let suyo = bd.query_row(
                    "SELECT EXISTS(SELECT 1 FROM personas WHERE id=? AND usuario=?)",
                    params![id, u],
                    |r| r.get::<_, bool>(0),
                )?;
                falta = e.freno.espera(&[k]);
                if !suyo {
                    falta = falta.max(e.freno.espera(&claves[..2]))
                }
            }
            if falta > 0 {
                return Ok(error(
                    StatusCode::TOO_MANY_REQUESTS,
                    &format!("Demasiados intentos. Espera {falta} segundos."),
                ));
            }
            let guardada = bd
                .query_row("SELECT clave FROM personas WHERE usuario=?", [&u], |r| {
                    r.get::<_, String>(0)
                })
                .optional()?
                .unwrap_or_default();
            (guardada, equipo)
        };
        let valida = claves::coincide(clave, &guardada)?;
        let mut e = self.estado()?;
        let bd = &e.bd.0;
        // La cuenta puede haber cambiado mientras se calculaba scrypt.
        let persona = bd
            .query_row(
                "SELECT id,activa,rol,categoria FROM personas WHERE usuario=? AND clave=?",
                params![u, guardada],
                |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, bool>(1)?,
                        r.get::<_, String>(2)?,
                        r.get::<_, String>(3)?,
                    ))
                },
            )
            .optional()?;
        let externos = ajuste(bd, "solo_externos")? == true;
        // Con la contraseña bien, o el directorio caído, también cuenta, pero no frena a toda el aula.
        let mia = [&local, &total];
        let suya = equipo.as_ref().map(|(_, k)| k);
        let (id, rol, cat) = match persona.filter(|_| valida) {
            Some((_, false, ..)) => {
                e.freno.fallo(&marcas(&mia, suya));
                return Ok(desactivada());
            }
            Some((id, _, rol, cat)) if !externos || rol == "admin" => (id, rol, cat),
            _ => {
                drop(e);
                if let Some(t) = turno {
                    t.soltar_cifrado(); // lo que falta es esperar al directorio
                }
                let hay = self.identificar_ldap(&u, clave)?;
                let mut e = self.estado()?;
                let (v, ident) = match hay {
                    Ok(Some(x)) => x,
                    Ok(None) => {
                        e.freno
                            .fallo(&marcas(&[&local, &total, &red, &suyos], suya));
                        return Ok(incorrecta());
                    }
                    Err(r) => {
                        e.freno.fallo(&marcas(&mia, suya));
                        return Ok(r);
                    }
                };
                // Lo apuntado al negar la entrada se conserva: todo sale por Ok.
                let (acierto, res) =
                    e.bd.a_la_vez(|bd| con_directorio(bd, &v, &ident, anterior, ip))?;
                if acierto {
                    e.freno.acierto(&claves[..2], &suyos, &red);
                } else {
                    e.freno.fallo(&marcas(&mia, suya));
                }
                return Ok(res);
            }
        };
        e.freno.acierto(&claves[..2], &suyos, &red);
        e.bd.a_la_vez(|bd|{
            if rol!="admin" && let Some(m)=sesion::mantenimiento(bd,&cat)? {
                return Ok(error(StatusCode::SERVICE_UNAVAILABLE,&m));
            }
            let dias=sesion::consultas::politica(bd,&cat,Some(&rol))?["dias"].as_i64().unwrap_or_default();
            let t=ahora()?;
            bd.execute("UPDATE personas SET cambiar=1,motivo_clave=CASE WHEN motivo_clave='pedida' THEN 'pedida' ELSE 'caducada' END
                WHERE id=? AND cambiar=0 AND (motivo_clave='pedida' OR (? > 0 AND COALESCE(NULLIF(clave_desde,0),creado) < ?))",params![id,dias,t-dias as f64*86400.])?;
            abrir(bd,id,anterior,ip,t,Motivo::Entrar)
        })
    }
}

fn marcas<'a>(l: &[&'a String], equipo: Option<&'a String>) -> Vec<&'a str> {
    l.iter()
        .copied()
        .chain(equipo)
        .map(String::as_str)
        .collect()
}

fn desactivada() -> Respuesta {
    error(
        StatusCode::UNAUTHORIZED,
        "Tu cuenta está desactivada. Pregunta a tu docente o a quien gestiona las cuentas.",
    )
}

/// Alguien a quien ha reconocido un directorio. Dice también si cuenta como acierto.
fn con_directorio(
    bd: &Connection,
    v: &reconocer::Externo,
    ident: &Value,
    anterior: &str,
    ip: &str,
) -> Result<(bool, Respuesta), Error> {
    if !v.sigue(bd)? {
        return Ok((
            false,
            error(
                StatusCode::SERVICE_UNAVAILABLE,
                "No se puede consultar el directorio del centro. Inténtalo dentro de un momento.",
            ),
        ));
    }
    let t = ahora()?;
    let cuenta = match reconocer::reconocer(bd, v, ident, t)? {
        Ok(Some(c)) if !c.activa => return Ok((false, desactivada())),
        Ok(Some(c)) => c,
        Ok(None) => {
            return Ok((
                false,
                error(
                    StatusCode::FORBIDDEN,
                    "Tu contraseña es correcta, pero aún no tienes cuenta aquí. Pídela a administración.",
                ),
            ));
        }
        Err(r) => return Ok((false, r)),
    };
    if let Some(m) = cuenta.bloqueo(bd)? {
        return Ok((true, error(StatusCode::SERVICE_UNAVAILABLE, &m)));
    }
    let motivo = Motivo::Directorio(v.id.clone());
    Ok((true, abrir(bd, cuenta.persona.id, anterior, ip, t, motivo)?))
}

fn firma(sello: &str, id: i64) -> String {
    let llave = hmac::Key::new(hmac::HMAC_SHA256, sello.as_bytes());
    let firma = hmac::sign(&llave, id.to_string().as_bytes());
    format!("{id}.{}", encode_string(firma.as_ref()))
}

fn equipo(bd: &Connection, v: &str) -> Result<Option<(i64, String)>, Error> {
    if let Some((n, _)) = v.split_once('.')
        && n.len() < 13
        && let Ok(id) = n.parse::<i64>()
        && let Some(s) = ajuste(bd, "sello_equipos")?
            .as_str()
            .filter(|s| !s.is_empty())
        && bool::from(v.as_bytes().ct_eq(firma(s, id).as_bytes()))
    {
        return Ok(Some((id, format!("eq:{id}"))));
    }
    Ok(None)
}

pub(super) fn plazos(bd: &Connection) -> Result<(u64, u64), Error> {
    let s = ajuste(bd, "sesion")?;
    let horas = s["horas"].as_u64().unwrap_or(12);
    let minutos = s["inactiva"].as_u64().unwrap_or(120);
    if !(1..=168).contains(&horas) || minutos > 720 {
        return Err("Revisa los plazos de sesión.".into());
    }
    Ok((
        horas * 3600,
        if minutos == 0 {
            horas * 3600
        } else {
            minutos * 60
        },
    ))
}

pub(super) enum Motivo {
    Configurar,
    Entrar,
    /// Con un directorio, que además queda como proveedor de la sesión.
    Directorio(String),
    /// Con otra web. En `salida`, lo que hace falta para cerrar allí la misma sesión.
    Web {
        proveedor: String,
        nombre: String,
        salida: Option<String>,
    },
    Clave,
    Registro(String),
    /// Desde un aula virtual. Quien llama cambia la respuesta por la dirección a la que va.
    Aula {
        proveedor: String,
        mensaje: String,
    },
}

/// En la Actividad, a nombre de esa persona.
pub(super) fn apuntar(bd: &Connection, id: i64, t: f64, mensaje: &str) -> Result<(), Error> {
    bd.execute("INSERT INTO registro(cuando,quien,que,persona,rol,categoria) SELECT ?,usuario,?,id,rol,categoria FROM personas WHERE id=?",params![t,mensaje,id])?;
    Ok(())
}

pub(super) fn abrir(
    bd: &Connection,
    id: i64,
    anterior: &str,
    ip: &str,
    t: f64,
    motivo: Motivo,
) -> Result<Respuesta, Error> {
    let (duracion, inactiva) = plazos(bd)?;
    let ficha = Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>());
    let h = sesion::sha256(&ficha);
    let marca = sesion::sha256(&format!("marca:{ficha}"));
    let mensaje = match &motivo {
        Motivo::Configurar => "Configura el portal",
        Motivo::Entrar | Motivo::Directorio(_) => "Entra",
        Motivo::Web { nombre, .. } => &format!("Entra con {nombre}"),
        Motivo::Clave => "Cambia su contraseña",
        Motivo::Registro(m) | Motivo::Aula { mensaje: m, .. } => m,
    };
    let (proveedor, salida) = match &motivo {
        Motivo::Directorio(p) | Motivo::Aula { proveedor: p, .. } => (Some(p), None),
        Motivo::Web {
            proveedor, salida, ..
        } => (Some(proveedor), salida.as_ref()),
        _ => (None, None),
    };
    apuntar(bd, id, t, mensaje)?;
    bd.execute(
        "DELETE FROM sesiones WHERE huella=? OR caduca<?",
        params![anterior, t],
    )?;
    bd.execute(
        "INSERT INTO sesiones(huella,persona,caduca) VALUES(?,?,?)",
        params![h, id, t + duracion.min(inactiva) as f64],
    )?;
    bd.execute(
        "INSERT INTO plazos(huella,fin,abierta,proveedor,salida) VALUES(?,?,?,?,?)",
        params![h, t + duracion as f64, t, proveedor, salida],
    )?;
    bd.execute(
        "UPDATE accesos SET direccion=? WHERE huella=?",
        params![ip, h],
    )?;
    if sesion::consultas::hay_correo(bd)? {
        bd.execute(
            "UPDATE personas SET correo_pedido=?1 WHERE id=?2 AND correo='' AND rol<>'admin'
             AND coalesce(correo_pedido,0)=0 AND rol IN (SELECT value FROM json_each(?3))",
            params![t, id, ajuste(bd, "correo_obligatorio")?.to_string()],
        )?;
    }
    let mut res = if matches!(motivo, Motivo::Web { .. }) {
        fichas_acceso::salta("/")?
    } else {
        sesion::json_respuesta(StatusCode::OK, json!({"ok":true,"marca":&marca[..24]}))
    };
    galleta(&mut res, &ficha, duracion)?;
    if matches!(motivo, Motivo::Entrar | Motivo::Directorio(_)) {
        let sello = match ajuste(bd, "sello_equipos")?
            .as_str()
            .filter(|s| !s.is_empty())
        {
            Some(s) => s.to_owned(),
            None => {
                let s = encode_string(&rand::random::<[u8; 32]>());
                bd.execute(
                    "INSERT OR REPLACE INTO ajustes(clave,valor) VALUES('sello_equipos',?)",
                    [json!(s).to_string()],
                )?;
                s
            }
        };
        res.headers_mut().append(
            header::SET_COOKIE,
            format!(
                "vdi_equipo={}; HttpOnly; Max-Age=15552000; Path=/api/entrar; SameSite=Strict",
                firma(&sello, id)
            )
            .parse()?,
        );
    }
    Ok(res)
}

impl PortalSolo {
    pub(super) fn seguir(&self, d: &Value, huella: &str, ficha: &str) -> Result<Respuesta, Error> {
        let (marca, guardada) = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let c = match self.autorizar(bd, huella, ahora()?, Rol::Alumno, false, true)? {
                Ok((c, _)) => c,
                Err(r) => return Ok(r.unwrap_or_else(pendiente)),
            };
            let (usuario,guardada,renovable):(String,String,bool)=bd.query_row(
                "SELECT usuario,clave,EXISTS(SELECT 1 FROM plazos WHERE huella=? AND fin<>0) FROM personas WHERE id=?",
                params![huella,c.persona.id],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?)))?;
            if !renovable || guardada == "externa$$" {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Tu cuenta entra desde otra web. Cuando acabe la sesión, vuelve a entrar.",
                ));
            }
            let marca = format!("clave:{usuario}");
            let falta = e.freno.espera(&[&marca]);
            if falta > 0 {
                return Ok(error(
                    StatusCode::TOO_MANY_REQUESTS,
                    &format!("Demasiados intentos. Espera {falta} segundos."),
                ));
            }
            (marca, guardada)
        };
        let clave = d["clave"]
            .as_str()
            .unwrap_or("")
            .chars()
            .take(1024)
            .collect::<String>();
        let valida = claves::coincide(&clave, &guardada)?;
        let mut e = self.estado()?;
        if !valida {
            e.freno.fallo(&[&marca]);
            return Ok(error(
                StatusCode::FORBIDDEN,
                "La contraseña no es correcta.",
            ));
        }
        e.freno.olvidar(&marca);
        e.bd.a_la_vez(|bd|{
            let t=ahora()?;
            let c=match self.autorizar(bd,huella,t,Rol::Alumno,false,true)?{
                Ok((c,_))=>c,
                Err(r)=>return Ok(r.unwrap_or_else(pendiente))
            };
            let (duracion,inactiva)=plazos(bd)?;
            let n=bd.execute("UPDATE plazos SET fin=? WHERE huella=? AND EXISTS(SELECT 1 FROM personas WHERE id=? AND clave=?)",
                params![t+duracion as f64,huella,c.persona.id,guardada])?;
            if n!=1 {return Ok(error(StatusCode::UNAUTHORIZED,"Entra con tu cuenta."))}
            bd.execute("UPDATE sesiones SET caduca=? WHERE huella=?",params![t+duracion.min(inactiva) as f64,huella])?;
            let mut res=sesion::consultar(bd,huella,sesion::consultas::Consulta::Sesion,Some(self.fallo_correo()))?.ok_or("Sesión no disponible.")?;
            galleta(&mut res,ficha,duracion)?;
            Ok(res)
        })
    }
}

pub(super) fn galleta(res: &mut Respuesta, ficha: &str, duracion: u64) -> Result<(), Error> {
    res.headers_mut().append(
        header::SET_COOKIE,
        format!("vdi_sesion={ficha}; HttpOnly; Max-Age={duracion}; Path=/; SameSite=Strict")
            .parse()?,
    );
    Ok(())
}

impl PortalSolo {
    pub(super) fn identificacion(
        &self,
        ruta: &str,
        h: &hyper::HeaderMap,
        huella: &str,
        datos: Option<Value>,
        ip: std::net::IpAddr,
        (raiz, mut turno): (bool, Option<Turno>),
    ) -> Result<Respuesta, Error> {
        match ruta {
            "/api/acceso/entrada" => return sesion::consultas::entrada(&self.estado()?.bd.0, raiz),
            "/api/yo" => {
                return Ok(sesion::consultas::yo(
                    &self.estado()?.bd.0,
                    h,
                    Some(self.fallo_correo()),
                )?
                .unwrap_or_else(pendiente));
            }
            r if r.starts_with("/api/acceso/mudanza/") => {
                return self.mudar(&r[20..], datos, huella, &ip.to_string(), &mut turno);
            }
            "/api/salir" => {
                return self.estado()?.bd.a_la_vez(|bd| {
                    let ir = self.salida_de(bd, huella).unwrap_or_else(|_| {
                        eprintln!("No se ha podido preparar la salida del proveedor de acceso.");
                        None
                    });
                    cerrar(bd, huella, ir)
                });
            }
            _ => {}
        }
        if let Some(que @ ("salida" | "mirar" | "entrada" | "anterior")) =
            ruta.strip_prefix("/api/acceso/mudanza/")
        {
            return self.mudar(que, datos, huella, &ip.to_string(), &mut turno);
        }
        let Some(d) = datos else {
            return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
        };
        match ruta {
            "/api/clave" => self.cambiar_clave(&d, huella, &ip.to_string()),
            "/api/entrar" => {
                let equipo = h
                    .get_all(header::COOKIE)
                    .iter()
                    .filter_map(|v| v.to_str().ok())
                    .flat_map(|s| s.split(';'))
                    .filter_map(|v| v.trim().strip_prefix("vdi_equipo="))
                    .next_back()
                    .unwrap_or("");
                self.entrar(&d, huella, &ip.to_string(), equipo, &mut turno)
            }
            "/api/configurar" => self.configurar(&d, huella, &ip.to_string()),
            "/api/acceso/claves" => self.clave_api(&d, huella),
            "/api/acceso/registro/mirar" => self.mirar_registro(&d, h, &ip.to_string()),
            "/api/acceso/registro" => self.registrar(&d, h, huella, &ip.to_string()),
            "/api/acceso/correo/confirmar" => self.confirmar_correo(&d, ip),
            "/api/acceso/cuenta/correo" => self.cambiar_correo(&d, huella),
            "/api/acceso/recuperar/poner" => self.recuperar_poner(&d, ip),
            "/api/acceso/sesion/seguir" => {
                self.seguir(&d, huella, sesion::ficha(h).unwrap_or_default())
            }
            _ => Ok(pendiente()),
        }
    }
}

pub(super) fn usuario(d: &Value) -> String {
    d["usuario"]
        .as_str()
        .unwrap_or("")
        .trim()
        .to_lowercase()
        .chars()
        .take(64)
        .collect::<String>()
}
