//! Retos de seguridad para clase: cada persona tiene sus máquinas, sin salida a ninguna parte, y un código propio que
//! tiene que encontrar en ellas. El código se calcula aquí a partir de un secreto y nunca sale por la API.
//! La red se cierra en dos sitios: `retos/red.rs` la mira al abrir y al arrancar, y los disparadores de
//! `escritura/propias.sql` impiden cambiarla, venga el cambio de donde venga.
use super::*;
use base64ct::{Base64, Encoding};
use recursos::{Fallo, Res, conflicto, falta, mal, resolver};
use rusqlite::OptionalExtension;
use sesion::consultas::{filas, gobierna};
use sha2::{Digest, Sha256};
use subtle::ConstantTimeEq;
mod ejemplos;
mod fondo;
mod red;

const TIPOS: [&str; 5] = ["defensa", "analisis", "redes", "sistemas", "otro"];
/// Intentos para enviar un código en cada ventana, y lo que dura.
const INTENTOS: i64 = 10;
const VENTANA: f64 = 600.;
/// Con menos gente no se cuenta cómo va la clase: cualquier cifra diría algo de alguien.
const CLASE_MINIMA: usize = 6;
/// Ni «falta 1» ni «solo 1».
const MARGEN: usize = 3;
const ALFABETO: &[u8] = b"ABCDEFGHJKMNPQRSTVWXYZ23456789";
/// Sin guion del docente, el código queda en un archivo de la cuenta de administración de la máquina.
const PREPARAR: &str = "umask 077\nprintf '%s\\n' \"$1\" >/root/codigo.txt";
const NORMAS: &str = "Actúa solo contra las máquinas de este reto, que son las tuyas. No ataques, no explores ni molestes a ningún otro equipo, cuenta o red. No uses fuera de clase lo que aprendas aquí sin permiso por escrito de quien sea dueño del sistema. Al aceptar queda apuntado el día y la hora.";
const PERMISO: &str = "Actívalo solo si tienes permiso del centro. Los retos enseñan seguridad en máquinas preparadas a propósito, sin internet y sin acceso a la red del centro.";
const APAGADOS: &str = "Los retos están desactivados.";

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if camino.first() != Some(&"retos") || camino.contains(&"") {
        return None;
    }
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let (pone, quita) = (*m == Method::POST, *m == Method::DELETE);
    let de = |rol, f| Some(Ruta::nueva(rol, f));
    let docente = |f| de(Rol::Docente, f);
    let alumno = |f| de(Rol::Alumno, f);
    match &camino[1..] {
        ["ajustes"] if lee => alumno(|c| resolver(ajustes(c))),
        ["ajustes", "activar"] if pone => {
            de(Rol::Admin, |c| resolver(activar(c))).map(Ruta::en_persona)
        }
        ["mios"] if lee => alumno(|c| resolver(mios(c))),
        ["ejemplos"] if pone => docente(|c| resolver(activos(c).and_then(|()| ejemplos::crear(c)))),
        ["partidas"] if lee => docente(|c| resolver(partidas(c))),
        ["partidas", _] if lee => docente(|c| resolver(partida(c))),
        ["partidas", _] if quita => docente(|c| resolver(borrar_partida(c))),
        ["partidas", _, "parar"] if pone => docente(|c| resolver(parar(c))),
        ["partidas", _, "marcador"] if pone => docente(|c| resolver(marcador(c))),
        ["partidas", _, "colocar"] if pone => alumno(|c| resolver(colocar(c))),
        ["partidas", _, "normas"] if pone => alumno(|c| resolver(aceptar(c))).map(Ruta::en_persona),
        ["partidas", _, "entregar"] if pone => {
            alumno(|c| resolver(entregar(c))).map(Ruta::en_persona)
        }
        ["partidas", _, "pista"] if pone => alumno(|c| resolver(pista(c))).map(Ruta::en_persona),
        ["partidas", _, "apodo"] if pone => alumno(|c| resolver(apodo(c))).map(Ruta::en_persona),
        [] if lee => docente(|c| resolver(lista(c))),
        [] if pone => docente(|c| resolver(guardar(c, None))),
        [id] if !matches!(*id, "ajustes" | "mios" | "ejemplos" | "partidas") => {
            if lee {
                docente(|c| resolver(ver(c)))
            } else if pone {
                docente(|c| resolver(editar(c)))
            } else if quita {
                docente(|c| resolver(borrar(c)))
            } else {
                None
            }
        }
        [_, "abrir"] if pone => docente(|c| resolver(abrir(c))).map(Ruta::en_persona),
        _ => None,
    }
}

// Lo que usan otras partes

/// El aviso de un disparador, para contestarlo tal cual en vez de como una avería.
pub(super) fn negado(e: &Error) -> Option<String> {
    e.to_string()
        .split_once("reto: ")
        .map(|(_, m)| m.to_owned())
}

/// El reto abierto en el que está ese escritorio. Las pruebas sueltas usan bases sin estas tablas.
fn abierto(bd: &Connection, id: &str) -> Result<Option<(String, String)>, Error> {
    if !bd
        .prepare("SELECT 1 FROM sqlite_master WHERE name='reto_maquinas'")?
        .exists([])?
    {
        return Ok(None);
    }
    Ok(bd
        .query_row(
            "SELECT a.id,json_extract(a.foto,'$.titulo') FROM reto_maquinas m JOIN reto_aperturas a ON a.id=m.apertura WHERE a.abierta AND m.escritorio=?",
            [id],
            |f| Ok((f.get(0)?, f.get(1)?)),
        )
        .optional()?)
}

/// Por qué no se entra en él de otra forma que por el navegador: por SSH o por una web se puede sacar un túnel, y con
/// un programa se le puede conectar un aparato USB con su propia red.
pub(super) fn cerrada(bd: &Connection, id: &str) -> Result<Option<String>, Error> {
    Ok(abierto(bd, id)?.map(|(_, t)| {
        format!("Este escritorio está en el reto «{t}»: solo se usa desde el navegador, sin SSH, sin programas y sin USB.")
    }))
}

/// Si quien lo tiene que resolver no ha aceptado las normas.
fn sin_normas(c: &Contexto<'_>, apertura: &str, id: &str) -> Result<Option<String>, Error> {
    let falta = c
        .bd
        .prepare("SELECT 1 FROM reto_jugadores WHERE apertura=? AND escritorio=? AND persona=? AND normas IS NULL")?
        .exists(params![apertura, id, c.persona.id])?;
    Ok(falta.then(|| "Acepta antes las normas del reto en la página «Retos».".into()))
}

/// Abrir su pantalla pide haber aceptado las normas.
pub(super) fn al_usar(c: &Contexto<'_>, id: &str, que: &str) -> Result<Option<String>, Error> {
    match abierto(c.bd, id)? {
        Some((a, _)) if que == "abrir" => sin_normas(c, &a, id),
        _ => Ok(None),
    }
}

/// Antes de arrancar una máquina de un reto se vuelve a mirar que no tenga salida.
pub(super) fn al_iniciar(c: &Contexto<'_>, id: &str) -> Result<Option<String>, Error> {
    let Some((apertura, titulo)) = abierto(c.bd, id)? else {
        return Ok(None);
    };
    if let Some(por) = red::salida(c.bd, &maquinas(c.bd, &apertura)?)? {
        return Ok(Some(if c.persona.rol == Rol::Alumno {
            format!("El reto «{titulo}» no tiene la red cerrada. Avisa a tu docente.")
        } else {
            por
        }));
    }
    sin_normas(c, &apertura, id)
}

// Piezas comunes

fn texto_de<'a>(v: &'a Value, k: &str) -> &'a str {
    v[k].as_str().unwrap_or_default()
}
fn ajuste(bd: &Connection, clave: &str) -> Result<Option<String>, Error> {
    Ok(bd
        .query_row(
            "SELECT valor FROM reto_ajustes WHERE clave=?",
            [clave],
            |f| f.get(0),
        )
        .optional()?)
}
fn activo(bd: &Connection) -> Result<bool, Error> {
    Ok(ajuste(bd, "activo")?.as_deref() == Some("1"))
}
fn activos(c: &Contexto<'_>) -> Res<()> {
    if activo(c.bd)? {
        Ok(())
    } else {
        conflicto(APAGADOS.into())
    }
}
fn secreto(bd: &Connection) -> Result<Option<Vec<u8>>, Error> {
    Ok(match ajuste(bd, "secreto")? {
        Some(s) => Some(Base64::decode_vec(&s).map_err(|_| "Secreto de los retos no válido.")?),
        None => None,
    })
}
/// El de esa persona en esa apertura: nadie más tiene el mismo.
fn codigo(secreto: &[u8], apertura: &str, persona: i64) -> String {
    let llave = ring::hmac::Key::new(ring::hmac::HMAC_SHA256, secreto);
    let firma = ring::hmac::sign(&llave, format!("{apertura}|{persona}").as_bytes());
    let mut s = String::from("PUPITRE");
    for (i, b) in firma.as_ref().iter().take(16).enumerate() {
        if i % 4 == 0 {
            s.push('-');
        }
        s.push(char::from(ALFABETO[usize::from(*b) % ALFABETO.len()]));
    }
    s
}
fn maquinas(bd: &Connection, apertura: &str) -> Result<Vec<String>, Error> {
    Ok(bd
        .prepare("SELECT escritorio FROM reto_maquinas WHERE apertura=? ORDER BY escritorio")?
        .query_map([apertura], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?)
}
/// Lo de cada cual: es suyo o le alcanza.
fn alcanza(c: &Contexto<'_>, autor: &Value) -> Result<bool, Error> {
    Ok(c.persona.rol == Rol::Admin
        || match autor.as_i64() {
            Some(a) => c.persona.alcanza(c.bd, a)?,
            None => false,
        })
}
fn uno(c: &Contexto<'_>, sql: &str, id: &str) -> Result<Option<Value>, Error> {
    Ok(filas(c.bd, sql, [id])?.into_iter().next())
}
fn el_reto(c: &Contexto<'_>) -> Res<Value> {
    match uno(c, "SELECT * FROM retos WHERE id=?", c.camino[1])? {
        Some(x) if alcanza(c, &x["autor"])? => Ok(x),
        _ => falta("Ese reto no existe."),
    }
}
/// La abre quien manda sobre el despliegue; si ya no existe, quien la abrió.
fn gobernada(c: &Contexto<'_>, x: &Value) -> Result<bool, Error> {
    Ok(
        match gobierna(c.bd, c.persona, texto_de(x, "despliegue"))? {
            Some(si) => si,
            None => alcanza(c, &x["autor"])?,
        },
    )
}
fn la_partida(c: &Contexto<'_>) -> Res<Value> {
    match uno(c, "SELECT * FROM reto_aperturas WHERE id=?", c.camino[2])? {
        Some(x) if gobernada(c, &x)? => Ok(x),
        _ => falta("Ese reto abierto no existe."),
    }
}
fn foto(x: &Value) -> Result<Value, Error> {
    Ok(serde_json::from_str(texto_de(x, "foto"))?)
}
/// Lo que vale acertar, quitando las pistas vistas.
fn puntos(foto: &Value, pistas: i64) -> i64 {
    let gasto = foto["pistas"]
        .as_array()
        .into_iter()
        .flatten()
        .take(usize::try_from(pistas).unwrap_or(0))
        .filter_map(|p| p["coste"].as_i64())
        .sum::<i64>();
    (foto["puntos"].as_i64().unwrap_or(0) - gasto).max(0)
}

// Activar

fn ajustes(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut x = json!({"activo":activo(c.bd)?});
    if c.persona.rol == Rol::Admin {
        x["permiso"] = json!(PERMISO);
    }
    Ok(Cambio::json(StatusCode::OK, x, None))
}

fn poner_ajuste(c: &Contexto<'_>, clave: &str, valor: &str) -> Result<(), Error> {
    c.bd.execute(
        "INSERT INTO reto_ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        [clave, valor],
    )?;
    Ok(())
}

fn activar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let si = c.datos["activo"] == true;
    if si && c.datos["permiso"] != true {
        return mal("Confirma que tienes permiso del centro.");
    }
    if !si
        && c.bd
            .prepare("SELECT 1 FROM reto_aperturas WHERE abierta")?
            .exists([])?
    {
        return conflicto("Para antes los retos que estén abiertos.".into());
    }
    if secreto(c.bd)?.is_none() {
        poner_ajuste(
            c,
            "secreto",
            &Base64::encode_string(&rand::random::<[u8; 32]>()),
        )?;
    }
    poner_ajuste(c, "activo", if si { "1" } else { "0" })?;
    Ok(Cambio::bien(if si {
        "Activa los retos de seguridad, con permiso del centro"
    } else {
        "Desactiva los retos de seguridad"
    }))
}

// Definir retos

/// Texto de varias líneas, sin caracteres de control.
fn parrafo(v: &Value, nombre: &str, max: usize) -> Result<String, String> {
    let s = v
        .as_str()
        .unwrap_or_default()
        .replace("\r\n", "\n")
        .trim()
        .to_owned();
    let raro = |c: char| c.is_control() && c != '\n' && c != '\t';
    if s.chars().count() > max || s.chars().any(raro) {
        return Err(format!("Revisa {nombre}: {max} caracteres como mucho."));
    }
    Ok(s)
}

struct Leido {
    titulo: String,
    enunciado: String,
    tipo: String,
    puntos: i64,
    pistas: String,
    preparar: String,
    solucion: String,
    plantilla: Option<String>,
    practica: Option<String>,
}

fn leer(c: &Contexto<'_>, antes: Option<&Value>) -> Res<Leido> {
    let d = c.datos;
    let titulo = claves::texto(d, "titulo", "el título", 60)?;
    let enunciado = parrafo(&d["enunciado"], "el enunciado", 4000)?;
    if enunciado.is_empty() {
        return mal("Escribe el enunciado.");
    }
    let tipo = texto_de(d, "tipo").to_owned();
    if !TIPOS.contains(&tipo.as_str()) {
        return mal("Elige el tipo de reto.");
    }
    let Some(puntos) = d["puntos"].as_i64().filter(|n| (1..=1000).contains(n)) else {
        return mal("Los puntos van de 1 a 1000.");
    };
    let vacias = vec![];
    let l = match &d["pistas"] {
        Value::Null => &vacias,
        Value::Array(l) if l.len() <= 5 => l,
        _ => return mal("Cinco pistas como mucho."),
    };
    let mut pistas = vec![];
    for p in l {
        let texto = parrafo(&p["texto"], "una pista", 300)?;
        let Some(coste) = p["coste"].as_i64().filter(|n| (0..=1000).contains(n)) else {
            return mal("Cada pista cuesta de 0 a 1000 puntos.");
        };
        if !texto.is_empty() {
            pistas.push(json!({"texto":texto,"coste":coste}));
        }
    }
    let preparar = match parrafo(&d["preparar"], "el guion", 8000)? {
        s if s.is_empty() => PREPARAR.into(),
        s => s,
    };
    let mut plantilla = Some(texto_de(d, "plantilla").to_owned()).filter(|p| !p.is_empty());
    let practica = Some(texto_de(d, "practica").to_owned()).filter(|p| !p.is_empty());
    let igual = |k: &str, v: &Option<String>| antes.is_some_and(|a| a[k].as_str() == v.as_deref());
    if let Some(p) = &practica
        && !igual("practica", &practica)
    {
        match uno(c, "SELECT autor,plantilla FROM practicas WHERE id=?", p)? {
            Some(x) if alcanza(c, &x["autor"])? => {
                plantilla = plantilla.or_else(|| x["plantilla"].as_str().map(str::to_owned));
            }
            _ => return mal("Elige una práctica tuya."),
        }
    }
    if let Some(p) = &plantilla
        && !igual("plantilla", &plantilla)
    {
        let x = uno(
            c,
            "SELECT dueno FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
            p,
        )?;
        let suya = match x {
            Some(x) => c
                .persona
                .accesible(c.bd, "plantilla", p, x["dueno"].as_i64())?,
            None => false,
        };
        if !suya {
            return mal("Elige una plantilla disponible.");
        }
    }
    Ok(Leido {
        titulo,
        enunciado,
        tipo,
        puntos,
        pistas: serde_json::to_string(&pistas).map_err(Error::from)?,
        preparar,
        solucion: parrafo(&d["solucion"], "la solución", 4000)?,
        plantilla,
        practica,
    })
}

fn guardar(c: &mut Contexto<'_>, antes: Option<&Value>) -> Res<Cambio> {
    activos(c)?;
    let x = leer(c, antes)?;
    let id = antes.map_or_else(crear::clave, |a| texto_de(a, "id").to_owned());
    c.bd.execute(
        "INSERT INTO retos(id,titulo,enunciado,tipo,puntos,pistas,preparar,solucion,plantilla,practica,autor,creado) VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9,?10,?11,?12)
         ON CONFLICT(id) DO UPDATE SET titulo=?2,enunciado=?3,tipo=?4,puntos=?5,pistas=?6,preparar=?7,solucion=?8,plantilla=?9,practica=?10",
        params![id, x.titulo, x.enunciado, x.tipo, x.puntos, x.pistas, x.preparar, x.solucion, x.plantilla, x.practica, c.persona.id, c.ahora],
    )?;
    let (estado, verbo) = if antes.is_some() {
        (StatusCode::OK, "Cambia")
    } else {
        (StatusCode::CREATED, "Crea")
    };
    Ok(Cambio::json(
        estado,
        json!({"ok":true,"id":id}),
        Some(format!("{verbo} el reto «{}»", x.titulo)),
    ))
}

fn editar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let antes = el_reto(c)?;
    guardar(c, Some(&antes))
}

fn con_pistas(mut x: Value) -> Result<Value, Error> {
    x["pistas"] = serde_json::from_str(texto_de(&x, "pistas"))?;
    Ok(x)
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    activos(c)?;
    let x = con_pistas(el_reto(c)?)?;
    Ok(Cambio::json(StatusCode::OK, x, None))
}

fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    activos(c)?;
    let mut res = vec![];
    for x in filas(
        c.bd,
        "SELECT id,titulo,tipo,puntos,plantilla,autor,(SELECT nombre FROM plantillas WHERE id=retos.plantilla) plantilla_nombre,
         (SELECT COUNT(*) FROM reto_aperturas WHERE reto=retos.id AND abierta) abiertos FROM retos ORDER BY creado DESC,titulo LIMIT 500",
        [],
    )? {
        if alcanza(c, &x["autor"])? {
            res.push(x);
        }
    }
    Ok(Cambio::json(StatusCode::OK, res.into(), None))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    activos(c)?;
    let x = el_reto(c)?;
    if c.bd
        .prepare("SELECT 1 FROM reto_aperturas WHERE reto=? AND abierta")?
        .exists([texto_de(&x, "id")])?
    {
        return conflicto("Ese reto está abierto. Páralo antes.".into());
    }
    c.bd.execute("DELETE FROM retos WHERE id=?", [texto_de(&x, "id")])?;
    Ok(Cambio::bien(&format!(
        "Elimina el reto «{}»",
        texto_de(&x, "titulo")
    )))
}

// Abrir y parar

struct Maquina {
    id: String,
    nombre: String,
    dueno: i64,
    pieza: String,
    estado: String,
    uuid: String,
}

fn abrir(c: &mut Contexto<'_>) -> Res<Cambio> {
    activos(c)?;
    let reto = el_reto(c)?;
    let despliegue = texto_de(c.datos, "despliegue").to_owned();
    let nombre = aula::el_despliegue(c.bd, c.persona, &despliegue)?;
    let piezas = filas(
        c.bd,
        "SELECT id FROM despliegue_piezas WHERE despliegue=? ORDER BY creado",
        [&despliegue],
    )?;
    let pieza = match texto_de(c.datos, "pieza") {
        "" => piezas.first(),
        p => piezas.iter().find(|z| z["id"] == p),
    };
    let Some(pieza) = pieza.map(|z| texto_de(z, "id").to_owned()) else {
        return mal("Elige uno de los escritorios de ese despliegue.");
    };
    let todas = c
        .bd
        .prepare("SELECT id,nombre,dueno,coalesce(pieza,''),estado,uuid FROM escritorios WHERE despliegue=? AND estado NOT IN('papelera','desechando','borrando') ORDER BY nombre,id")?
        .query_map([&despliegue], |f| {
            Ok(Maquina {
                id: f.get(0)?,
                nombre: f.get(1)?,
                dueno: f.get(2)?,
                pieza: f.get(3)?,
                estado: f.get(4)?,
                uuid: f.get(5)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    if !todas.iter().any(|m| m.pieza == pieza) {
        return conflicto("En ese despliegue todavía no hay escritorios.".into());
    }
    let ids = todas.iter().map(|m| m.id.clone()).collect::<Vec<_>>();
    let vivas = c.motor.en_marcha()?;
    for m in &todas {
        if abierto(c.bd, &m.id)?.is_some() {
            return conflicto(format!("«{}» ya está en otro reto abierto.", m.nombre));
        }
        if let Some(no) = escritorios::examen(c, &m.id)? {
            return Ok(no);
        }
        if let Some(por) = red::salida(c.bd, &ids)? {
            return conflicto(por);
        }
        // Lo que ya está en marcha puede llevar puesta una tarjeta que aquí ya no consta.
        if !matches!(m.estado.as_str(), "apagado" | "error") || vivas.contains(&m.uuid) {
            return conflicto(format!(
                "Para antes «{}»: el reto empieza con todo parado.",
                m.nombre
            ));
        }
    }
    let mut foto = con_pistas(reto)?;
    let titulo = texto_de(&foto, "titulo").to_owned();
    let reto_id = texto_de(&foto, "id").to_owned();
    foto.as_object_mut().map(|o| o.remove("autor"));
    let id = crear::clave();
    c.bd.execute(
        "INSERT INTO reto_aperturas(id,reto,foto,despliegue,autor,marcador,abierta,creado) VALUES(?,?,?,?,?,?,1,?)",
        params![id, reto_id, foto.to_string(), despliegue, c.persona.id, c.datos["marcador"] == true, c.ahora],
    )?;
    for m in &todas {
        c.bd.execute(
            "INSERT INTO reto_maquinas(apertura,escritorio) VALUES(?,?)",
            [&id, &m.id],
        )?;
        c.bd.execute(
            "INSERT OR IGNORE INTO reto_redes(apertura,red) SELECT ?,red FROM tarjetas WHERE escritorio=?",
            [&id, &m.id],
        )?;
        if m.pieza == pieza {
            c.bd.execute(
                "INSERT OR IGNORE INTO reto_jugadores(apertura,persona,escritorio) VALUES(?,?,?)",
                params![id, m.dueno, m.id],
            )?;
        }
    }
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"ok":true,"id":id}),
        Some(format!("Abre el reto «{titulo}» en «{nombre}»")),
    ))
}

/// Se cierra y se apagan de golpe todas sus máquinas.
fn parar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = la_partida(c)?;
    let id = texto_de(&x, "id");
    if x["abierta"] == 0 {
        return conflicto("Ese reto ya está parado.".into());
    }
    c.bd.execute(
        "UPDATE reto_aperturas SET abierta=0,cerrado=? WHERE id=?",
        params![c.ahora, id],
    )?;
    let mut apagadas = 0;
    for m in maquinas(c.bd, id)? {
        let Some(e) = uno(c, "SELECT estado FROM escritorios WHERE id=?", &m)? else {
            continue;
        };
        let estado = texto_de(&e, "estado");
        if matches!(estado, "listo" | "arrancando" | "apagando") {
            let camino = ["escritorios", m.as_str()];
            let mut suya = despliegues::con(c, &Value::Null, &camino);
            if escritorios::ordenar(&mut suya, "forzar", estado, "", "")?
                .respuesta
                .status()
                .is_success()
            {
                apagadas += 1;
            }
        }
    }
    let titulo = texto_de(&foto(&x)?, "titulo").to_owned();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"apagadas":apagadas}),
        Some(format!("Para el reto «{titulo}» y apaga sus máquinas")),
    ))
}

fn borrar_partida(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = la_partida(c)?;
    if x["abierta"] != 0 {
        return conflicto("Para antes el reto.".into());
    }
    c.bd.execute(
        "DELETE FROM reto_aperturas WHERE id=?",
        [texto_de(&x, "id")],
    )?;
    Ok(Cambio::bien(&format!(
        "Elimina los resultados del reto «{}»",
        texto_de(&foto(&x)?, "titulo")
    )))
}

// Lo que ve quien da clase

fn partidas(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut res = vec![];
    for x in filas(
        c.bd,
        "SELECT a.*,(SELECT nombre FROM despliegues WHERE id=a.despliegue) para,
         (SELECT COUNT(*) FROM reto_jugadores WHERE apertura=a.id) personas,
         (SELECT COUNT(*) FROM reto_jugadores WHERE apertura=a.id AND acertado IS NOT NULL) resueltos
         FROM reto_aperturas a ORDER BY a.abierta DESC,a.creado DESC LIMIT 200",
        [],
    )? {
        if !gobernada(c, &x)? {
            continue;
        }
        res.push(json!({"id":x["id"],"titulo":foto(&x)?["titulo"],"para":x["para"],"abierta":x["abierta"] != 0,
            "creado":x["creado"],"cerrado":x["cerrado"],"personas":x["personas"],"resueltos":x["resueltos"]}));
    }
    Ok(Cambio::json(StatusCode::OK, res.into(), None))
}

fn partida(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = la_partida(c)?;
    let id = texto_de(&x, "id");
    let f = foto(&x)?;
    let ajenos = filas(
        c.bd,
        "SELECT z.persona,z.cuando,p.nombre de FROM reto_ajenos z LEFT JOIN personas p ON p.id=z.de WHERE z.apertura=? ORDER BY z.cuando",
        [id],
    )?;
    let mut gente = vec![];
    for j in filas(
        c.bd,
        "SELECT j.*,p.nombre,p.usuario,p.grupo,e.nombre maquina,e.estado FROM reto_jugadores j JOIN personas p ON p.id=j.persona
         LEFT JOIN escritorios e ON e.id=j.escritorio WHERE j.apertura=? ORDER BY p.grupo,p.nombre",
        [id],
    )? {
        let pistas = j["pistas"].as_i64().unwrap_or(0);
        let de = ajenos
            .iter()
            .filter(|z| z["persona"] == j["persona"])
            .map(|z| json!({"de":z["de"],"cuando":z["cuando"]}))
            .collect::<Vec<_>>();
        gente.push(json!({"persona":j["persona"],"nombre":j["nombre"],"usuario":j["usuario"],"grupo":j["grupo"],
            "escritorio":j["maquina"],"estado":j["estado"],"normas":j["normas"],"acertado":j["acertado"],"pistas":pistas,
            "intentos":j["total"],"puntos":if j["acertado"].is_null() { 0 } else { puntos(&f, pistas) },
            "preparado":!j["colocado"].is_null(),"aviso":j["aviso"],"apodo":j["apodo"],"ajenos":de}));
    }
    let res = json!({"id":id,"titulo":f["titulo"],"enunciado":f["enunciado"],"solucion":f["solucion"],"puntos":f["puntos"],
        "abierta":x["abierta"] != 0,"marcador":x["marcador"] != 0,"creado":x["creado"],"cerrado":x["cerrado"],"personas":gente});
    Ok(Cambio::json(StatusCode::OK, res, None))
}

/// Activa o quita el marcador con apodos, o borra el apodo de alguien.
fn marcador(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = la_partida(c)?;
    let id = texto_de(&x, "id");
    if let Some(si) = c.datos["marcador"].as_bool() {
        c.bd.execute(
            "UPDATE reto_aperturas SET marcador=? WHERE id=?",
            params![si, id],
        )?;
    }
    if let Some(persona) = c.datos["quitar"].as_i64() {
        c.bd.execute(
            "UPDATE reto_jugadores SET apodo=NULL WHERE apertura=? AND persona=?",
            params![id, persona],
        )?;
    }
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

// Lo que ve y hace quien lo resuelve

/// Su fila en ese reto abierto. Durante un examen, nada.
fn mia(c: &Contexto<'_>) -> Res<(Value, Value)> {
    activos(c)?;
    if examen::en_curso(c.bd, c.persona.id)? {
        return conflicto("Durante un examen no se pueden usar los retos.".into());
    }
    let id = c.camino[2];
    let j = filas(
        c.bd,
        "SELECT * FROM reto_jugadores WHERE apertura=? AND persona=?",
        params![id, c.persona.id],
    )?
    .into_iter()
    .next();
    let x = uno(c, "SELECT * FROM reto_aperturas WHERE id=?", id)?;
    match (j, x) {
        (Some(j), Some(x)) => Ok((x, j)),
        _ => falta("Ese reto no existe."),
    }
}
/// Lo mismo, con el reto en marcha y las normas aceptadas.
fn jugando(c: &Contexto<'_>) -> Res<(Value, Value)> {
    let (x, j) = mia(c)?;
    if x["abierta"] == 0 {
        return conflicto("El reto está cerrado.".into());
    }
    if j["normas"].is_null() {
        return conflicto("Acepta antes las normas del reto.".into());
    }
    Ok((x, j))
}
fn hecho(datos: Value) -> Res<Cambio> {
    Ok(Cambio::json(StatusCode::OK, datos, None))
}

fn aceptar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, j) = mia(c)?;
    if x["abierta"] == 0 {
        return conflicto("El reto está cerrado.".into());
    }
    if j["normas"].is_null() {
        c.bd.execute(
            "UPDATE reto_jugadores SET normas=? WHERE apertura=? AND persona=?",
            params![c.ahora, texto_de(&x, "id"), c.persona.id],
        )?;
    }
    let titulo = texto_de(&foto(&x)?, "titulo").to_owned();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true}),
        Some(format!("Acepta las normas del reto «{titulo}»")),
    ))
}

fn resueltos(bd: &Connection, apertura: &str) -> Result<Vec<i64>, Error> {
    Ok(bd
        .prepare("SELECT persona FROM reto_jugadores WHERE apertura=? AND acertado IS NOT NULL ORDER BY persona")?
        .query_map([apertura], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?)
}
/// Lo que ve la clase solo cambia cuando son varias personas las que faltan por contar: así no se sabe quién ha sido.
fn publicar(c: &Contexto<'_>, x: &Value) -> Result<(), Error> {
    let id = texto_de(x, "id");
    let antes: Vec<i64> = serde_json::from_str(texto_de(x, "publicado"))?;
    let ahora = resueltos(c.bd, id)?;
    let nuevas = ahora.iter().filter(|p| !antes.contains(p)).count();
    let idas = antes.iter().filter(|p| !ahora.contains(p)).count();
    if nuevas + idas >= MARGEN {
        c.bd.execute(
            "UPDATE reto_aperturas SET publicado=? WHERE id=?",
            params![serde_json::to_string(&ahora)?, id],
        )?;
    }
    Ok(())
}

fn entregar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, j) = jugando(c)?;
    let id = texto_de(&x, "id").to_owned();
    let yo = c.persona.id;
    if !j["acertado"].is_null() {
        return conflicto("Ya lo has resuelto.".into());
    }
    let desde = j["desde"].as_f64().unwrap_or(0.);
    let (desde, llevaba) = if c.ahora - desde >= VENTANA {
        (c.ahora, 0)
    } else {
        (desde, j["intentos"].as_i64().unwrap_or(0))
    };
    if llevaba >= INTENTOS {
        let minutos = ((desde + VENTANA - c.ahora) / 60.).ceil().max(1.);
        return Err(Fallo::Aviso(
            StatusCode::TOO_MANY_REQUESTS,
            format!("Demasiados intentos. Vuelve a probar en {minutos:.0} min."),
        ));
    }
    let dado = c.datos["codigo"]
        .as_str()
        .unwrap_or_default()
        .trim()
        .to_ascii_uppercase();
    let dado = Sha256::digest(dado.as_bytes());
    let Some(secreto) = secreto(c.bd)? else {
        return conflicto(APAGADOS.into());
    };
    let todos =
        c.bd.prepare("SELECT persona FROM reto_jugadores WHERE apertura=?")?
            .query_map([&id], |f| f.get::<_, i64>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
    // Se compara con todos y sin salir antes: lo que tarda no dice si se parece a alguno.
    let mut de = None;
    for p in todos {
        let suyo = Sha256::digest(codigo(&secreto, &id, p).as_bytes());
        if bool::from(dado.as_slice().ct_eq(suyo.as_slice())) {
            de = Some(p);
        }
    }
    let acertado = de == Some(yo);
    c.bd.execute(
        "UPDATE reto_jugadores SET desde=?,intentos=?,total=total+1,acertado=? WHERE apertura=? AND persona=?",
        params![desde, llevaba + 1, acertado.then_some(c.ahora), id, yo],
    )?;
    if acertado {
        publicar(c, &x)?;
    } else if let Some(de) = de {
        c.bd.execute(
            "INSERT INTO reto_ajenos(apertura,persona,de,cuando) VALUES(?,?,?,?)",
            params![id, yo, de, c.ahora],
        )?;
    }
    // Lo mismo para cualquier código que no sea el suyo.
    hecho(json!({"acertado":acertado,"quedan":INTENTOS - llevaba - 1}))
}

fn pista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, j) = jugando(c)?;
    if !j["acertado"].is_null() {
        return conflicto("Ya lo has resuelto.".into());
    }
    let vistas = j["pistas"].as_i64().unwrap_or(0);
    let hay = foto(&x)?["pistas"].as_array().map_or(0, Vec::len);
    if usize::try_from(vistas).unwrap_or(0) >= hay {
        return conflicto("No quedan más pistas.".into());
    }
    c.bd.execute(
        "UPDATE reto_jugadores SET pistas=pistas+1 WHERE apertura=? AND persona=?",
        params![texto_de(&x, "id"), c.persona.id],
    )?;
    hecho(json!({"ok":true}))
}

/// Minúsculas, sin acentos y solo letras y cifras.
fn llano(s: &str) -> String {
    s.to_lowercase()
        .chars()
        .filter_map(|c| match c {
            'á' | 'à' | 'ä' | 'â' => Some('a'),
            'é' | 'è' | 'ë' | 'ê' => Some('e'),
            'í' | 'ì' | 'ï' | 'î' => Some('i'),
            'ó' | 'ò' | 'ö' | 'ô' => Some('o'),
            'ú' | 'ù' | 'ü' | 'û' => Some('u'),
            c => c.is_alphanumeric().then_some(c),
        })
        .collect()
}

fn apodo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, _) = jugando(c)?;
    let id = texto_de(&x, "id");
    if x["marcador"] == 0 {
        return conflicto("Este reto no tiene marcador con apodos.".into());
    }
    let apodo = if c.datos["apodo"] == "" {
        None
    } else {
        let a = claves::texto(c.datos, "apodo", "el apodo", 20)?;
        let junto = llano(&a);
        if junto.is_empty() {
            return mal("El apodo necesita letras o cifras.");
        }
        let gente = filas(
            c.bd,
            "SELECT j.persona,j.apodo,p.nombre,p.usuario,p.categoria FROM reto_jugadores j JOIN personas p ON p.id=j.persona WHERE j.apertura=?",
            [id],
        )?;
        for q in &gente {
            let real = format!("{} {}", texto_de(q, "nombre"), texto_de(q, "usuario"));
            // Solo con los de su categoría: el rechazo diría cómo se llama alguien de otro centro.
            if q["categoria"] == c.persona.categoria.as_str()
                && real
                    .split_whitespace()
                    .map(llano)
                    .any(|p| p.chars().count() >= 3 && junto.contains(&p))
            {
                return mal("El apodo no puede llevar el nombre de nadie de la clase.");
            }
            if q["persona"] != c.persona.id && llano(texto_de(q, "apodo")) == junto {
                return conflicto("Ese apodo ya está cogido.".into());
            }
        }
        Some(a)
    };
    c.bd.execute(
        "UPDATE reto_jugadores SET apodo=? WHERE apertura=? AND persona=?",
        params![apodo, id, c.persona.id],
    )?;
    hecho(json!({"ok":true}))
}

/// Vuelve a dejar el código en su máquina, por si lo ha borrado.
fn colocar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, _) = jugando(c)?;
    c.bd.execute(
        "UPDATE reto_jugadores SET colocado=NULL,probado=0,aviso='' WHERE apertura=? AND persona=?",
        params![texto_de(&x, "id"), c.persona.id],
    )?;
    hecho(json!({"ok":true}))
}

/// Cómo va la clase, sin nombres. Las cifras salen de lo publicado, no de lo último.
fn progreso(bd: &Connection, x: &Value) -> Result<Value, Error> {
    let de: usize = bd.query_row(
        "SELECT COUNT(*) FROM reto_jugadores WHERE apertura=?",
        [texto_de(x, "id")],
        |f| f.get::<_, i64>(0),
    )? as usize;
    if de < CLASE_MINIMA {
        return Ok(Value::Null);
    }
    let n = serde_json::from_str::<Vec<i64>>(texto_de(x, "publicado"))?.len();
    let mut y = json!({"de":de});
    if n < MARGEN {
        y["menos_de"] = json!(MARGEN);
    } else if n > de - MARGEN {
        y["al_menos"] = json!(de - MARGEN + 1);
    } else {
        y["hechos"] = json!(n);
    }
    Ok(y)
}

fn mios(c: &mut Contexto<'_>) -> Res<Cambio> {
    if !activo(c.bd)? {
        return hecho(json!({"activo":false,"retos":[]}));
    }
    let yo = c.persona.id;
    if examen::en_curso(c.bd, yo)? {
        return hecho(json!({"activo":true,"examen":true,"retos":[]}));
    }
    let mut res = vec![];
    for x in filas(
        c.bd,
        "SELECT a.* FROM reto_aperturas a JOIN reto_jugadores j ON j.apertura=a.id WHERE j.persona=? ORDER BY a.abierta DESC,a.creado DESC LIMIT 20",
        [yo],
    )? {
        let id = texto_de(&x, "id");
        let f = foto(&x)?;
        let Some(j) = filas(
            c.bd,
            "SELECT j.*,e.nombre maquina,e.estado FROM reto_jugadores j LEFT JOIN escritorios e ON e.id=j.escritorio AND e.dueno=j.persona WHERE j.apertura=? AND j.persona=?",
            params![id, yo],
        )?
        .into_iter()
        .next() else {
            continue;
        };
        let normas = !j["normas"].is_null();
        let vistas = usize::try_from(j["pistas"].as_i64().unwrap_or(0)).unwrap_or(0);
        let pistas = f["pistas"]
            .as_array()
            .into_iter()
            .flatten()
            .enumerate()
            .map(|(i, p)| {
                let mut y = json!({"coste":p["coste"]});
                if normas && i < vistas {
                    y["texto"] = p["texto"].clone();
                }
                y
            })
            .collect::<Vec<_>>();
        let resuelto = !j["acertado"].is_null();
        let desde = j["desde"].as_f64().unwrap_or(0.);
        let quedan = if c.ahora - desde >= VENTANA {
            INTENTOS
        } else {
            (INTENTOS - j["intentos"].as_i64().unwrap_or(0)).max(0)
        };
        let abierta = x["abierta"] != 0;
        let mut y = json!({"id":id,"titulo":f["titulo"],"tipo":f["tipo"],"puntos":f["puntos"],"abierto":abierta,"normas":normas,
            "pistas":pistas,"resuelto":resuelto,"obtenidos":if resuelto { puntos(&f, j["pistas"].as_i64().unwrap_or(0)) } else { 0 },
            "quedan":quedan,"preparado":!j["colocado"].is_null(),"aviso":j["aviso"],
            "escritorio":{"id":j["escritorio"],"nombre":j["maquina"],"estado":j["estado"]},
            "clase":progreso(c.bd, &x)?,"marcador":x["marcador"] != 0,"apodo":j["apodo"]});
        if normas {
            y["enunciado"] = f["enunciado"].clone();
        } else {
            y["texto_normas"] = json!(NORMAS);
        }
        if x["marcador"] != 0 {
            let mut tabla = filas(
                c.bd,
                "SELECT persona,apodo,acertado,pistas FROM reto_jugadores WHERE apertura=? AND apodo IS NOT NULL",
                [id],
            )?
            .into_iter()
            .map(|q| {
                let n = if q["acertado"].is_null() {
                    0
                } else {
                    puntos(&f, q["pistas"].as_i64().unwrap_or(0))
                };
                (n, texto_de(&q, "apodo").to_owned(), q["persona"] == yo)
            })
            .collect::<Vec<_>>();
            tabla.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
            y["tabla"] = tabla
                .into_iter()
                .map(|(n, a, tuyo)| json!({"apodo":a,"puntos":n,"tuyo":tuyo}))
                .collect();
        }
        res.push(y);
    }
    hecho(json!({"activo":true,"retos":res}))
}
