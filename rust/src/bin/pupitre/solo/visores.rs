//! Con qué se puede abrir cada escritorio, y los enlaces directos: se entra sin cuenta, como su dueño.
use super::*;
use base64ct::{Base64UrlUnpadded, Encoding};
use directo::{Aula, persona};
use escritorios::{Ficha, ordenar, suyo};
use recursos::{Fallo, Res, conflicto, mal, resolver};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;
use std::sync::atomic::{AtomicU16, Ordering};

pub(super) const VISORES: [&str; 3] = ["navegador", "programa", "rdp"];

/// Los puertos de los programas de escritorio. A cero, no se escucha.
pub struct Puertas {
    programa: AtomicU16,
    rdp: AtomicU16,
}
impl Default for Puertas {
    fn default() -> Self {
        let puerto = |k| {
            let n = env::var(k).ok().and_then(|s| s.trim().parse().ok());
            AtomicU16::new(n.unwrap_or(0))
        };
        Self {
            programa: puerto("VDI_PUERTO_SPICE"),
            rdp: puerto("VDI_PUERTO_RDP"),
        }
    }
}
impl Puertas {
    pub fn puerto(&self, visor: &str) -> u16 {
        match visor {
            "programa" => &self.programa,
            _ => &self.rdp,
        }
        .load(Ordering::Relaxed)
    }
    /// No se ha podido escuchar en él.
    pub fn quitar(&self, visor: &str) {
        match visor {
            "programa" => &self.programa,
            _ => &self.rdp,
        }
        .store(0, Ordering::Relaxed);
    }
}

/// Lo que permite administración en todo el portal.
pub(super) fn general(bd: &Connection) -> Result<Value, Error> {
    let mut g = json!({"navegador":true,"programa":true,"rdp":true,"sonido":true,"usb":true,"enlaces":true,"rdp_certificado":2});
    if let Value::Object(suyo) = sesion::ajuste(bd, "visores")? {
        for (k, v) in suyo {
            g[k] = v;
        }
    }
    Ok(g)
}

pub(super) fn propio(texto: &str) -> Value {
    let mut x =
        json!({"navegador":true,"programa":true,"rdp":false,"pantallas":1,"rdp_usuario":""});
    if let Ok(Value::Object(suyo)) = serde_json::from_str(texto) {
        for (k, v) in suyo {
            x[k] = v;
        }
    }
    x
}

pub(super) fn permitidos(p: &Puertas, general: &Value, propio: &Value) -> Vec<&'static str> {
    VISORES
        .into_iter()
        .filter(|v| {
            general[v] == true && propio[v] == true && (*v == "navegador" || p.puerto(v) != 0)
        })
        .collect()
}

pub(super) fn guardado(bd: &Connection, id: &str) -> Result<Value, Error> {
    let texto: String = bd.query_row("SELECT visores FROM escritorios WHERE id=?", [id], |f| {
        f.get(0)
    })?;
    Ok(propio(&texto))
}

/// Los permitidos que además se pueden usar ahora mismo.
pub(super) fn abre(bd: &Connection, aula: &Aula, id: &str) -> Result<Vec<&'static str>, Error> {
    let sin = examen::sin(bd, id)?;
    let mut l = permitidos(&aula.puertas, &general(bd)?, &guardado(bd, id)?);
    l.retain(|v| sin.tiene(v));
    Ok(l)
}

/// Lo que ve cada cual en la página principal.
pub(super) fn estado(bd: &Connection, aula: &Aula, res: &mut Value) -> Result<(), Error> {
    let mut g = general(bd)?;
    let limites = examen::todos(bd)?;
    let suyos: std::collections::HashMap<String, (String, Option<Value>)> = filas(
        bd,
        "SELECT e.id,e.visores,n.escritorio IS NOT NULL hay,n.caduca FROM escritorios e
        LEFT JOIN enlaces n ON n.escritorio=e.id AND (n.caduca IS NULL OR n.caduca>unixepoch('subsec'))
        WHERE e.visores<>'' OR n.escritorio IS NOT NULL",
        [],
    )?
    .into_iter()
    .filter_map(|f| {
        let enlace = (f["hay"] == 1).then(|| json!({"caduca":f["caduca"]}));
        Some((
            f["id"].as_str()?.to_owned(),
            (f["visores"].as_str()?.to_owned(), enlace),
        ))
    })
    .collect();
    for e in res["escritorios"]
        .as_array_mut()
        .ok_or("Faltan los escritorios.")?
    {
        let id = e["id"].as_str().ok_or("Falta el escritorio.")?.to_owned();
        let (texto, enlace) = suyos.get(&id).map_or(("", None), |x| (&x.0, x.1.as_ref()));
        let mut l = permitidos(&aula.puertas, &g, &propio(texto));
        l.retain(|v| limites.get(&id).is_none_or(|x| x.tiene(v)));
        // En otro servidor, los programas de escritorio no llegan: no se anuncian.
        l.retain(|v| e["limitado"] != true || *v == "navegador");
        e["visores"] = json!(l);
        if g["enlaces"] == true
            && let Some(x) = enlace
        {
            e["enlace"] = x.clone();
        }
    }
    g["puede_programa"] = (aula.puertas.puerto("programa") != 0).into();
    g["puede_rdp"] = (aula.puertas.puerto("rdp") != 0).into();
    res["visores"] = g;
    Ok(())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["visores", id]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(ver(c)))
        }
        (&Method::POST, ["visores", id]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(guardar(c)))
        }
        (&Method::POST, ["visores", id, "enlace"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(enlazar(c))).en_persona()
        }
        (&Method::POST, ["visores", id, "programa" | "rdp"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |_| Err("Se atiende aparte.".into())).en_persona()
        }
        (&Method::DELETE, ["visores", id, "enlace"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(desenlazar(c)))
        }
        (&Method::POST, ["ajustes", "visores"]) => {
            Ruta::nueva(Rol::Admin, |c| resolver(ajustes(c)))
        }
        _ => return None,
    })
}

/// Quien da la clase puede mirar siempre; el límite es para quien usa el escritorio.
pub(super) fn antes_de_ver(c: &Contexto<'_>, id: &str, e: &Ficha, visor: &str) -> Res<()> {
    let vale = c.persona.id != e.dueno
        || permitidos(&c.aula.puertas, &general(c.bd)?, &guardado(c.bd, id)?).contains(&visor);
    if vale {
        return Ok(());
    }
    prohibido("Este escritorio no se abre en el navegador. Usa otro visor.")
}

pub(super) fn el_suyo(c: &Contexto<'_>, id: &str, accion: &str) -> Res<Ficha> {
    suyo(c, id, accion)?.map_err(Fallo::Hecho)
}

pub(super) fn prohibido<T>(texto: &str) -> Res<T> {
    Err(Fallo::Aviso(StatusCode::FORBIDDEN, texto.into()))
}

fn puede_cambiar(c: &Contexto<'_>, e: &Ficha) -> bool {
    c.persona.rol != Rol::Alumno || e.creador == Some(c.persona.id)
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[1];
    let e = el_suyo(c, id, "ver")?;
    let g = general(c.bd)?;
    let mut res = guardado(c.bd, id)?;
    let enlace = if g["enlaces"] == true {
        filas(
            c.bd,
            "SELECT creado,caduca FROM enlaces WHERE escritorio=? AND (caduca IS NULL OR caduca>?)",
            params![id, c.ahora],
        )?
        .pop()
    } else {
        None
    };
    res["permitidos"] = json!(permitidos(&c.aula.puertas, &g, &res));
    res["enlace"] = enlace.unwrap_or_default();
    res["puede_cambiar"] = puede_cambiar(c, &e).into();
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn guardar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[1];
    let e = el_suyo(c, id, "cambiar")?;
    let x = match equipo::visores(c.datos) {
        Ok(x) => x,
        Err(m) => return mal(m),
    };
    if !puede_cambiar(c, &e) {
        return prohibido("Los visores de este escritorio los elige tu docente.");
    }
    let reinicia =
        matches!(e.estado.as_str(), "listo" | "arrancando") && guardado(c.bd, id)? != propio(&x);
    c.bd.execute(
        "UPDATE escritorios SET visores=? WHERE id=?",
        params![x, id],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"reiniciar":reinicia}),
        Some(format!(
            "Cambia los visores de «{}» de {}",
            e.nombre, e.usuario
        )),
    ))
}

fn ajustes(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut g = general(c.bd)?;
    for (k, v) in c.datos.as_object().into_iter().flatten() {
        let vale = match k.as_str() {
            "rdp_certificado" => matches!(v.as_i64(), Some(0..=2)),
            "navegador" | "programa" | "rdp" | "sonido" | "usb" | "enlaces" => v.is_boolean(),
            _ => false,
        };
        if !vale {
            return mal("Revisa los ajustes.");
        }
        g[k] = v.clone();
    }
    if VISORES.iter().all(|v| g[v] != true) {
        return mal("Deja al menos una forma de abrir los escritorios.");
    }
    c.bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES('visores',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        [g.to_string()],
    )?;
    Ok(Cambio::bien("Cambia los visores permitidos"))
}

fn enlazar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[1];
    let e = el_suyo(c, id, "cambiar")?;
    if !puede_cambiar(c, &e) && !permisos_alumnado::deja_enlazar(c.bd, id, c.persona.id)? {
        return prohibido("Este escritorio te lo ha dado tu docente: el enlace lo crea su cuenta.");
    }
    let dias = match &c.datos["dias"] {
        Value::Null => None,
        n => match n.as_i64() {
            Some(n @ 1..=365) => Some(n as f64),
            _ => return mal("Revisa cuántos días vale el enlace."),
        },
    };
    if general(c.bd)?["enlaces"] != true {
        return prohibido("Los enlaces directos están desactivados en este portal.");
    }
    // Solo se guarda su huella: la ficha no se vuelve a poder leer.
    let ficha = Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>());
    c.bd.execute(
        "INSERT OR REPLACE INTO enlaces(escritorio,huella,creado,caduca,quien) VALUES(?,?,?,?,?)",
        params![
            id,
            sesion::sha256(&ficha),
            c.ahora,
            dias.map(|n| c.ahora + n * 86400.),
            c.persona.id
        ],
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        // Tras la almohadilla: no sale del navegador ni queda en registros.
        json!({"ruta":format!("/enlace#{ficha}")}),
        Some(format!(
            "Crea un enlace directo a «{}» de {}",
            e.nombre, e.usuario
        )),
    ))
}

fn desenlazar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[1];
    // Quien tiene permiso para crearlos también quita el suyo, aunque el escritorio sea de su docente.
    let propio = permisos_alumnado::deja_enlazar(c.bd, id, c.persona.id)?
        && c.bd
            .prepare("SELECT 1 FROM enlaces WHERE escritorio=? AND quien=?")?
            .exists(params![id, c.persona.id])?;
    let e = el_suyo(c, id, if propio { "cambiar" } else { "borrar" })?;
    c.bd.execute("DELETE FROM enlaces WHERE escritorio=?", [id])?;
    Ok(Cambio::bien(&format!(
        "Quita el enlace directo a «{}» de {}",
        e.nombre, e.usuario
    )))
}

// Quien llega con un enlace puede lo mismo que el dueño, y nada cuando el dueño no podría.
struct Enlazado {
    id: String,
    dueno: Persona,
    /// Quien creó el enlace, si no es el dueño.
    autor: Option<Persona>,
}

fn no_sirve<T>() -> Res<T> {
    recursos::falta("Este enlace ya no sirve. Pide otro a quien te lo dio.")
}

fn enlazado(bd: &Connection, ficha: &Value, ahora: f64) -> Res<Enlazado> {
    let Some(ficha) = ficha.as_str().filter(|s| s.chars().count() < 100) else {
        return no_sirve();
    };
    if general(bd)?["enlaces"] != true {
        return no_sirve();
    }
    let fila: Option<(String, i64, Option<i64>)> = bd
        .query_row(
            "SELECT e.id,e.dueno,n.quien FROM enlaces n JOIN escritorios e ON e.id=n.escritorio JOIN personas p ON p.id=e.dueno
            WHERE n.huella=? AND (n.caduca IS NULL OR n.caduca>?) AND p.activa=1",
            params![sesion::sha256(ficha), ahora],
            |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
        )
        .optional()?;
    let Some((id, dueno, quien)) = fila else {
        return no_sirve();
    };
    if permisos_alumnado::anulado(bd, &id, dueno, quien)? {
        return no_sirve();
    }
    let Some(dueno) = persona(bd, dueno)? else {
        return no_sirve();
    };
    if dueno.rol != Rol::Admin
        && let Some(m) = sesion::mantenimiento(bd, &dueno.categoria)?
    {
        return Err(Fallo::Aviso(StatusCode::SERVICE_UNAVAILABLE, m));
    }
    let autor = match quien.filter(|q| *q != dueno.id) {
        None => None,
        Some(q) => {
            let activa = bd
                .prepare("SELECT 1 FROM personas WHERE id=? AND activa=1")?
                .exists([q])?;
            match persona(bd, q)? {
                Some(p) if activa => Some(p),
                _ => return no_sirve(),
            }
        }
    };
    Ok(Enlazado { id, dueno, autor })
}

/// Oculto por su docente, en la papelera, o quien creó el enlace ya no llega a él: no se dice cuál.
fn llega(c: &Contexto<'_>, id: &str, que: &str) -> Res<Ficha> {
    match suyo(c, id, que)? {
        Ok(e) => Ok(e),
        // Es suyo, pero no ahora.
        Err(f) if f.respuesta.status() == StatusCode::CONFLICT => Err(Fallo::Hecho(f)),
        Err(_) => no_sirve(),
    }
}

/// Hace algo como el dueño del escritorio de ese enlace. Lo que no salga bien se deshace.
pub(super) fn con_enlace<T>(
    portal: &PortalSolo,
    estado: &mut Estado,
    (ficha, que): (&Value, &str),
    f: impl FnOnce(&mut Contexto<'_>, &str, Ficha) -> Res<T>,
) -> Result<Result<T, Respuesta>, Error> {
    let (mut motor, mut aula) = (estado.motor.clone(), estado.aula.clone());
    let equipos = &mut estado.equipos;
    let mut rechazo = None;
    let hecho = estado.bd.a_la_vez(|bd| {
        let ahora = segundos()?;
        let res = enlazado(bd, ficha, ahora).and_then(|x| {
            let mut c = Contexto {
                bd,
                persona: &x.dueno,
                datos: &Value::Null,
                uri: &hyper::Uri::default(),
                camino: &["escritorios", &x.id],
                ahora,
                huella: "",
                ip: std::net::Ipv4Addr::LOCALHOST.into(),
                seguro: false,
                ficha_https: None,
                fallo_correo: portal.fallo_correo(),
                motor: &mut motor,
                equipos,
                aula: &mut aula,
                temporales: &[],
                moviendo: &[],
            };
            let e = llega(&c, &x.id, que)?;
            if let Some(autor) = &x.autor {
                c.persona = autor;
                llega(&c, &x.id, "ver")?;
                c.persona = &x.dueno;
            }
            f(&mut c, &x.id, e)
        });
        match res {
            Ok(x) => Ok(Some(x)),
            Err(Fallo::Interno(e)) => Err(e),
            Err(f) => {
                rechazo = Some(resolver(Err(f))?.respuesta);
                Err("Operación denegada.".into())
            }
        }
    });
    if let Some(r) = rechazo {
        return Ok(Err(r));
    }
    let x = hecho?.ok_or("Falta el resultado.")?;
    estado.motor = motor;
    estado.aula = aula;
    Ok(Ok(x))
}

pub(super) fn sin_cuenta(bd: &Connection, ahora: f64, que: &str) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO registro(cuando,quien,que) VALUES(?,'enlace directo',?)",
        params![ahora, que],
    )?;
    Ok(())
}

/// `capturada`: las redes de este escritorio que se están capturando. Quien lo mira sin cuenta también lo sabe.
fn libre_ver(c: &mut Contexto<'_>, id: &str, e: Ficha, capturada: Vec<String>) -> Res<Cambio> {
    let aviso: String =
        c.bd.query_row("SELECT aviso FROM escritorios WHERE id=?", [id], |f| {
            f.get(0)
        })?;
    let abre = abre(c.bd, c.aula, id)?;
    let sonido = general(c.bd)?["sonido"] == true && examen::sin(c.bd, id)?.tiene("sonido");
    let parada = !c.aula.deja_teclear(c.bd, c.persona, false, id, e.dueno)?;
    let abre = abre.iter().filter(|v| **v == "navegador");
    let mut res = json!({"nombre":e.nombre,"estado":e.estado,"aviso":aviso,"mirando":c.aula.mirando(id)?,
        "sonido":sonido,"parada":parada,"visores":abre.collect::<Vec<_>>()});
    if let Some(motivo) = paradas::leer(c.bd, None, id)? {
        res["motivo_parada"] = motivo;
    }
    if !capturada.is_empty() {
        res["capturada"] = json!(capturada);
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn libre_encender(c: &mut Contexto<'_>, id: &str, e: Ficha) -> Res<Cambio> {
    el_suyo(c, id, "encender")?;
    if let Some(f) = escritorios::ocupado(&e.estado) {
        return Err(Fallo::Hecho(f));
    }
    Ok(ordenar(c, "encender", &e.estado, &e.nombre, &e.usuario)?)
}

/// Como el botón de reinicio de un equipo: vale aunque el sistema de dentro no responda.
fn libre_reiniciar(c: &mut Contexto<'_>, id: &str, e: Ficha) -> Res<Cambio> {
    if !c.aula.deja_teclear(c.bd, c.persona, false, id, e.dueno)? {
        return conflicto("El docente ha parado la clase. Espera a que la reanude.".into());
    }
    if let Some(f) = escritorios::ocupado(&e.estado) {
        return Err(Fallo::Hecho(f));
    }
    if !matches!(e.estado.as_str(), "listo" | "arrancando") {
        return conflicto("El escritorio no está encendido.".into());
    }
    Ok(ordenar(c, "reset", "listo", &e.nombre, &e.usuario)?)
}

impl PortalSolo {
    /// Las órdenes de la consola de quien llega con un enlace directo.
    pub(super) fn enlace_directo(
        &self,
        orden: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let Some(datos) = datos else {
            return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
        };
        let mut estado = self.estado()?;
        let mut capturadas = estado.conmutador.capturas.escritorios(&estado.bd.0)?;
        let r = con_enlace(
            self,
            &mut estado,
            (&datos["ficha"], "enlace"),
            |c, id, e| {
                let r = match orden {
                    "enlace/ver" => libre_ver(c, id, e, capturadas.remove(id).unwrap_or_default()),
                    "enlace/encender" => libre_encender(c, id, e),
                    _ => libre_reiniciar(c, id, e),
                }?;
                if !r.respuesta.status().is_success() {
                    return Err(Fallo::Hecho(r));
                }
                if let Some(m) = r.registro {
                    sin_cuenta(c.bd, c.ahora, &m)?;
                }
                Ok(r.respuesta)
            },
        )?;
        Ok(r.unwrap_or_else(|r| r))
    }
}
