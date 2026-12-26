//! Despliegues: los mismos escritorios para un grupo o para personas concretas, manejados a la vez.
//! A quién va dirigido se guarda como regla. Quien llega después aparece como «falta».
use super::*;
use base64ct::{Base64UrlUnpadded, Encoding};
use futures_util::FutureExt;
use pupitre::permisos::{en_grupo, grupos_de};
use recursos::{Fallo, Res, mal, resolver, vacio};
use rusqlite::{OptionalExtension, Transaction};
use sesion::consultas::{cuota_guardada, cuota_personal, filas, gobierna_como, uso_cuota};
use std::collections::{BTreeMap, BTreeSet, HashSet};

mod atrasados;

const PIEZAS: usize = 6;
const ESCRITORIOS: i64 = 200;
const QUIETO: &str = "('papelera','desechando')";

/// Lo que se apunta, si procede, y lo que se responde.
type Hecho = Res<(Option<String>, Value)>;

fn no<T>(estado: StatusCode, m: &str) -> Res<T> {
    Err(Fallo::Aviso(estado, m.into()))
}
/// La respuesta de otra orden: sus datos o el motivo por el que no se ha hecho.
pub(super) fn pasa(c: Cambio) -> Res<Value> {
    let leer = |r: Respuesta| -> Result<Value, Error> {
        let b = r.into_body().collect().now_or_never();
        Ok(serde_json::from_slice(
            &b.ok_or("Respuesta incompleta.")??.to_bytes(),
        )?)
    };
    let estado = c.respuesta.status();
    let v = leer(c.respuesta)?;
    if estado.is_success() {
        return Ok(v);
    }
    no(estado, v["error"].as_str().unwrap_or_default())
}
fn exige(f: Option<Cambio>) -> Res<()> {
    f.map_or(Ok(()), |c| pasa(c).map(|_| ()))
}
pub(super) fn plural(n: usize) -> String {
    format!("{n} escritorio{}", if n == 1 { "" } else { "s" })
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::POST, ["despliegues"]) => Ruta::nueva(Rol::Docente, |c| resolver(crear(c))),
        (&Method::DELETE, ["despliegues", i]) if !i.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(borrar(c)))
        }
        (&Method::POST, ["despliegues", i, a]) if !i.is_empty() && !a.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(accion(c)))
        }
        _ => return None,
    })
}

struct Despliegue {
    id: String,
    nombre: String,
    dueno: Option<i64>,
    categoria: String,
    visible: bool,
}
#[derive(Clone)]
pub(super) struct Pieza {
    pub(super) id: String,
    nombre: String,
    plantilla: String,
    ram: i64,
    cpu: i64,
    red: String,
    datos: String,
}
#[derive(Clone)]
struct Alguien {
    id: i64,
    nombre: String,
}

/// Otra orden dentro de la misma petición, con sus propios datos.
pub(super) fn con<'b>(
    c: &'b mut Contexto<'_>,
    datos: &'b Value,
    camino: &'b [&'b str],
) -> Contexto<'b> {
    Contexto {
        bd: c.bd,
        persona: c.persona,
        datos,
        uri: c.uri,
        camino,
        ahora: c.ahora,
        huella: c.huella,
        ip: c.ip,
        seguro: c.seguro,
        ficha_https: c.ficha_https,
        fallo_correo: c.fallo_correo,
        motor: &mut *c.motor,
        aula: &mut *c.aula,
        equipos: &mut *c.equipos,
        temporales: &[],
        moviendo: &[],
    }
}

fn el_despliegue(c: &Contexto<'_>, principal: bool) -> Res<Despliegue> {
    let id = c.camino[1];
    if gobierna_como(c.bd, c.persona, id, false)? != Some(true) {
        return no(StatusCode::NOT_FOUND, "Ese despliegue no existe.");
    }
    if principal && gobierna_como(c.bd, c.persona, id, true)? != Some(true) {
        return no(
            StatusCode::FORBIDDEN,
            "Solo puede hacerlo quien lo ha creado.",
        );
    }
    let (d, borrando) = c.bd.query_row(
        "SELECT id,nombre,dueno,categoria,visible,borrando FROM despliegues WHERE id=?",
        [id],
        |r| {
            let d = Despliegue {
                id: r.get(0)?,
                nombre: r.get(1)?,
                dueno: r.get(2)?,
                categoria: r.get(3)?,
                visible: r.get(4)?,
            };
            Ok((d, r.get::<_, bool>(5)?))
        },
    )?;
    if borrando {
        return no(StatusCode::CONFLICT, "Ese despliegue se está eliminando.");
    }
    Ok(d)
}

// Datos recibidos
fn nombre(d: &Value) -> Res<String> {
    Ok(claves::texto(d, "nombre", "el nombre", 50)?)
}
fn detalle(d: &Value) -> Res<String> {
    let v = &d["detalle"];
    if vacio(v) || v.as_str().is_some_and(|s| s.trim().is_empty()) {
        return Ok(String::new());
    }
    Ok(claves::texto(d, "detalle", "la descripción", 200)?)
}

/// Como en Python, 1024.0 vale por 1024.
fn elegido(v: &Value, valen: &[i64]) -> Option<i64> {
    let n = v
        .as_i64()
        .or_else(|| v.as_f64().filter(|x| x.fract() == 0.).map(|x| x as i64))
        .or_else(|| v.as_bool().map(i64::from))?;
    valen.contains(&n).then_some(n)
}
fn equipo<'a>(bd: &Connection, plantilla: &str, d: &'a Value) -> Res<(i64, i64, &'a str)> {
    let mut rams = minimas::NORMALES.to_vec();
    if minimas::es(bd, plantilla)? {
        rams.extend(minimas::MINIMAS);
    }
    match (
        elegido(&d["ram"], &rams),
        elegido(&d["cpu"], &[1, 2, 3, 4]),
        d["red"].as_str(),
    ) {
        (Some(ram), Some(cpu), Some(red @ ("internet" | "aislada"))) => Ok((ram, cpu, red)),
        _ => mal("Revisa la memoria, los procesadores y la red."),
    }
}

pub(super) fn destinatarios(c: &Contexto<'_>, d: &Value) -> Res<BTreeSet<(String, String)>> {
    let Some(lista) = d["para"]
        .as_array()
        .filter(|l| (1..=200).contains(&l.len()))
    else {
        return mal("Elige al menos un grupo o una persona.");
    };
    let mut res = BTreeSet::new();
    for x in lista {
        let valor = match &x["valor"] {
            Value::String(s) => s.clone(),
            Value::Number(n) => n.to_string(),
            _ => String::new(),
        };
        let con = x["con"].as_str().unwrap_or_default();
        let vale = match con {
            "grupo" => !valor.ends_with('/') && c.persona.lleva_grupo(c.bd, &valor)?,
            "persona" => {
                (1..12).contains(&valor.len())
                    && valor.bytes().all(|b| b.is_ascii_digit())
                    && c.persona.alcanza(c.bd, valor.parse().unwrap_or(0))?
            }
            _ => false,
        };
        if !vale {
            return mal("Revisa a quién va dirigido.");
        }
        res.insert((con.to_owned(), valor));
    }
    Ok(res)
}

/// Lo que ocupa escrito por Python, que separa con espacios y escapa lo que no es ASCII.
pub(super) fn largo(v: &Value) -> usize {
    let texto = |s: &str| {
        2 + s
            .chars()
            .map(|c| match c {
                '"' | '\\' | '\n' | '\r' | '\t' | '\u{8}' | '\u{c}' => 2,
                ' '..='~' => 1,
                _ => 6 * c.len_utf16(),
            })
            .sum::<usize>()
    };
    let lista = |n: usize, dentro: usize| 2 + dentro + 2 * n.saturating_sub(1);
    match v {
        Value::String(s) => texto(s),
        Value::Array(l) => lista(l.len(), l.iter().map(largo).sum()),
        Value::Object(o) => lista(
            o.len(),
            o.iter().map(|(k, v)| texto(k) + 2 + largo(v)).sum(),
        ),
        _ => v.to_string().len(),
    }
}

pub(super) fn pieza(c: &Contexto<'_>, x: &Value) -> Res<Pieza> {
    let t = x["plantilla"].as_str().unwrap_or_default();
    let (ram, cpu, red) = equipo(c.bd, t, x)?;
    let suya =
        c.bd.query_row(
            "SELECT nombre,dueno FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
            [t],
            |r| Ok((r.get::<_, String>(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((de_fabrica, dueno)) = suya else {
        return mal("Elige una plantilla disponible.");
    };
    if !c.persona.accesible(c.bd, "plantilla", t, dueno)? {
        return mal("Elige una plantilla disponible.");
    }
    let mut extra = x.clone();
    if let Some(o) = extra.as_object_mut() {
        o.retain(|k, _| {
            !matches!(
                k.as_str(),
                "id" | "nombre"
                    | "plantilla"
                    | "ram"
                    | "cpu"
                    | "red"
                    | "dueno"
                    | "nombres"
                    | "grupo"
                    | "encender"
                    | "sello"
            )
        });
    }
    if largo(&extra) > 20000 {
        return mal("Petición no válida.");
    }
    let nombre = if vacio(&x["nombre"]) {
        json!({"nombre":de_fabrica})
    } else {
        json!({"nombre":x["nombre"]})
    };
    Ok(Pieza {
        id: crear::clave(),
        nombre: claves::texto(&nombre, "nombre", "el nombre del escritorio", 40)?,
        plantilla: t.into(),
        ram,
        cpu,
        red: red.into(),
        datos: extra.to_string(),
    })
}

// Quién tiene y a quién le falta

/// Si la persona `p` está entre lo que nombra `x` (`con` y `valor`).
pub(super) fn nombrada() -> String {
    // Estar en un grupo secundario cuenta igual que en el principal.
    format!(
        "(x.con='persona' AND CAST(p.id AS TEXT)=x.valor OR x.con='grupo' AND p.rol='alumno' AND {})",
        en_grupo("x.valor", "p")
    )
}

/// A quién va dirigido, según el despliegue `x.despliegue`.
pub(super) fn sql_gente(donde: &str) -> String {
    format!(
        "SELECT DISTINCT p.id,p.nombre,p.grupo,p.usuario,x.despliegue FROM despliegue_para x JOIN personas p ON p.activa=1 AND {}
        WHERE NOT EXISTS(SELECT 1 FROM despliegue_para s WHERE s.despliegue=x.despliegue AND s.con='sin' AND s.valor=CAST(p.id AS TEXT))
        AND x.despliegue {donde} ORDER BY p.grupo,p.nombre",
        nombrada()
    )
}

fn gente(bd: &Connection, id: &str) -> Res<Vec<Alguien>> {
    let lista = bd
        .prepare(&sql_gente("=?"))?
        .query_map([id], |r| {
            Ok(Alguien {
                id: r.get(0)?,
                nombre: r.get(1)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?;
    Ok(lista)
}

fn piezas(bd: &Connection, id: &str) -> Res<Vec<Pieza>> {
    let lista = bd
        .prepare("SELECT id,nombre,plantilla,ram,cpu,red,datos FROM despliegue_piezas WHERE despliegue=? ORDER BY creado")?
        .query_map([id], |r| {
            Ok(Pieza {
                id: r.get(0)?,
                nombre: r.get(1)?,
                plantilla: r.get(2)?,
                ram: r.get(3)?,
                cpu: r.get(4)?,
                red: r.get(5)?,
                datos: r.get(6)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?;
    Ok(lista)
}

fn faltan(bd: &Connection, id: &str) -> Res<Vec<(Alguien, Pieza)>> {
    let hay = bd
        .prepare(&format!("SELECT dueno,coalesce(pieza,'') FROM escritorios WHERE despliegue=? AND estado NOT IN{QUIETO}"))?
        .query_map([id], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<HashSet<(i64, String)>>>()?;
    let piezas = piezas(bd, id)?;
    let mut res = vec![];
    for q in gente(bd, id)? {
        for x in &piezas {
            if !hay.contains(&(q.id, x.id.clone())) {
                res.push((q.clone(), x.clone()))
            }
        }
    }
    Ok(res)
}

/// Quien hizo el despliegue puede haber dejado de llevar el grupo.
/// Un codocente actúa con lo que lleva él o quien le invitó.
/// `grupo`: el de un curso enlazado, que cuenta aunque el despliegue no sea para todo él.
fn puede_dar(c: &Contexto<'_>, id: &str, quien: i64, grupo: Option<&str>) -> Res<bool> {
    let bd = c.bd;
    let suyos = grupos_de(bd, quien)?;
    let mut grupos = bd
        .prepare("SELECT valor FROM despliegue_para WHERE despliegue=? AND con='grupo'")?
        .query_map([id], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    grupos.extend(grupo.map(str::to_owned));
    grupos.retain(|g| suyos.contains(g));
    let dueno = bd
        .query_row(
            "SELECT p.id,p.rol,p.categoria FROM personas p JOIN despliegues d ON d.dueno=p.id WHERE d.id=?",
            [id],
            |r| Ok((r.get(0)?, r.get::<_, String>(1)?, r.get(2)?)),
        )
        .optional()?;
    let mut dan = vec![c.persona.clone()];
    if let Some((id, rol, categoria)) = dueno {
        let rol = serde_json::from_value(json!(rol)).map_err(Error::from)?;
        dan.push(Persona { id, rol, categoria })
    }
    for y in dan {
        if y.alcanza(bd, quien)? {
            return Ok(true);
        }
        for g in &grupos {
            if y.lleva_grupo(bd, g)? {
                return Ok(true);
            }
        }
    }
    Ok(false)
}

fn dar(c: &mut Contexto<'_>, id: &str, q: &Alguien, x: &Pieza) -> Res<String> {
    // Quién podía elegirla ya se miró al ponerla en el despliegue.
    if !c
        .bd
        .prepare("SELECT 1 FROM plantillas WHERE id=? AND estado='lista' AND activa=1")?
        .exists([&x.plantilla])?
    {
        return mal(&format!(
            "la plantilla de «{}» está oculta o eliminada.",
            x.nombre
        ));
    }
    let mut datos: Value = serde_json::from_str(&x.datos).map_err(Error::from)?;
    for (k, v) in [
        ("nombre", json!(x.nombre)),
        ("ram", json!(x.ram)),
        ("cpu", json!(x.cpu)),
        ("red", json!(x.red)),
    ] {
        datos[k] = v;
    }
    // Lo que no se pueda dar a una persona no deja restos ni quita lo suyo a las demás.
    let bd = c.bd;
    bd.execute_batch("SAVEPOINT alta")?;
    let r = pasa(crear::nuevo(&mut con(c, &datos, &[]), q.id, &x.plantilla)?);
    if r.is_err() {
        bd.execute_batch("ROLLBACK TO alta")?;
    }
    bd.execute_batch("RELEASE alta")?;
    let nuevo = r?["id"].as_str().unwrap_or_default().to_owned();
    bd.execute(
        "UPDATE escritorios SET despliegue=?,pieza=? WHERE id=?",
        [id, &x.id, &nuevo],
    )?;
    Ok(nuevo)
}

fn crear_faltan(
    c: &mut Contexto<'_>,
    id: &str,
    encender: bool,
    lista: Vec<(Alguien, Pieza)>,
    grupo: Option<&str>,
) -> Res<Value> {
    let mut ajenas = HashSet::new();
    let mut vistas = HashSet::new();
    let mut fallos = vec![];
    for (q, _) in &lista {
        if vistas.insert(q.id) && !puede_dar(c, id, q.id, grupo)? {
            ajenas.insert(q.id);
            fallos.push((q.clone(), "ya no llevas su grupo. Pide a gestión que te lo asigne o que pase el despliegue a otro docente.".to_owned()));
        }
    }
    let lista = lista
        .into_iter()
        .filter(|(q, _)| !ajenas.contains(&q.id))
        .collect::<Vec<_>>();
    let mut ya =
        c.bd.prepare(&format!(
            "SELECT dueno FROM escritorios WHERE despliegue=? AND estado NOT IN{QUIETO}"
        ))?
        .query_map([id], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    let total = (ya.len() + lista.len()) as i64;
    if total > ESCRITORIOS {
        return mal(&format!(
            "Serían {total} escritorios y el máximo por despliegue es {ESCRITORIOS}."
        ));
    }
    if !lista.is_empty() {
        ya.extend(lista.iter().map(|(q, _)| q.id));
        let personas = ya.into_iter().collect::<HashSet<_>>().len() as i64;
        exige(crear::reparto(c, total, personas)?)?;
    }
    let mut nuevos = vec![];
    for (q, x) in &lista {
        match dar(c, id, q, x) {
            Ok(i) => nuevos.push((i, q, x)),
            Err(Fallo::Aviso(_, m)) => fallos.push((q.clone(), m)),
            Err(e) => return Err(e),
        }
    }
    if encender {
        for (i, ..) in &nuevos {
            encender_o_avisar(c, i)?;
        }
    }
    let textos = fallos
        .iter()
        .map(|(q, m)| format!("{}: {m}", q.nombre))
        .collect::<Vec<_>>();
    let mut res = json!({"hechos":nuevos.len(),"fallos":textos});
    // Solo si se pide: con la vista previa, o al confirmar lo que se vio en ella.
    if let Some(visto) = c.datos["sello"].as_str() {
        let sello = sello(&nuevos, &fallos);
        if !visto.is_empty() {
            res["distinto"] = json!(visto != sello);
        }
        res["sello"] = json!(sello);
        res["detalle"] = json!({
            "hechos": nuevos.iter().map(|(i, q, x)| json!({"id":i,"persona":q.id,"escritorio":x.nombre})).collect::<Vec<_>>(),
            "fallos": fallos.iter().map(|(q, m)| json!({"persona":q.id,"nombre":q.nombre,"motivo":m})).collect::<Vec<_>>(),
        });
    }
    Ok(res)
}

/// Huella de quién recibe qué y quién no. No cuenta los números al azar de lo creado.
fn sello(nuevos: &[(String, &Alguien, &Pieza)], fallos: &[(Alguien, String)]) -> String {
    let mut l = nuevos
        .iter()
        .map(|(_, q, x)| json!([q.id, x.nombre, x.plantilla, x.ram, x.cpu, x.red]).to_string())
        .chain(fallos.iter().map(|(q, m)| json!([q.id, m]).to_string()))
        .collect::<Vec<_>>();
    l.sort();
    sesion::sha256(&l.join("\n"))
}
// Lo que se enlaza desde un aula virtual

/// ¿Se puede hacer un escritorio así con lo que tiene quien lo pide?
pub(super) fn vale(c: &Contexto<'_>, x: &Value) -> Res<()> {
    pieza(c, x).map(|_| ())
}
/// Un despliegue sin nadie todavía: cada persona se apunta al entrar. Devuelve su número y el de su escritorio.
pub(super) fn enlazado(c: &mut Contexto<'_>, titulo: &str, x: &Value) -> Res<(String, String)> {
    let x = pieza(c, x)?;
    cupo(c)?;
    let (id, nombre) = (crear::clave(), titulo.chars().take(50).collect::<String>());
    c.bd.execute("INSERT INTO despliegues(id,nombre,detalle,dueno,categoria,visible,restaurable,creado) VALUES(?,?,'Enlazado desde el aula virtual',?,?,1,1,?)",
        params![id,nombre,c.persona.id,c.persona.categoria,c.ahora])?;
    apuntar_pieza(c.bd, &id, &x, c.ahora)?;
    Ok((id, x.id))
}
/// A esa persona, lo que le falte. Se enciende.
pub(super) fn dar_a(c: &mut Contexto<'_>, id: &str, quien: i64, grupo: Option<&str>) -> Res<Value> {
    let mut lista = faltan(c.bd, id)?;
    lista.retain(|(q, _)| q.id == quien);
    crear_faltan(c, id, true, lista, grupo)
}

/// «crea 3 escritorios», con lo que ha devuelto `crear_faltan`.
fn cuantos(res: &Value) -> String {
    plural(res["hechos"].as_u64().unwrap_or_default() as usize)
}

/// Cuántos despliegues puede tener esa persona, su grupo y su categoría.
pub(super) fn cupo(c: &Contexto<'_>) -> Res<()> {
    let (bd, p) = (c.bd, c.persona);
    if p.rol == Rol::Admin {
        return Ok(());
    }
    let mia = cuota_personal(bd, p)?;
    if let Some(n) = mia["cuota"]["despliegues"].as_i64() {
        if n == 0 {
            return no(
                StatusCode::CONFLICT,
                "Tu cuenta no puede crear despliegues. Si lo necesitas, pídelo a quien gestiona las cuentas.",
            );
        }
        if mia["uso"]["despliegues"].as_i64() >= Some(n) {
            return no(
                StatusCode::CONFLICT,
                &format!(
                    "Has llegado a tu máximo de {n} despliegue{}. Elimina alguno o pide más a quien gestiona las cuentas.",
                    if n == 1 { "" } else { "s" }
                ),
            );
        }
    }
    let grupo: String = bd.query_row("SELECT grupo FROM personas WHERE id=?", [p.id], |r| {
        r.get(0)
    })?;
    for (ambito, clave, g, quien) in [
        (
            "limite-grupo",
            format!("{}/{grupo}", p.categoria),
            Some(grupo.as_str()),
            format!("el grupo {grupo}"),
        ),
        (
            "limite-categoria",
            p.categoria.clone(),
            None,
            "la categoría".into(),
        ),
    ] {
        if g != Some("")
            && let Some(n) = cuota_guardada(bd, ambito, &clave)?["despliegues"].as_i64()
            && uso_cuota(bd, None, &p.categoria, g, false)?["despliegues"].as_i64() >= Some(n)
        {
            return no(
                StatusCode::CONFLICT,
                &format!("No caben más despliegues: {quien} ha llegado a su máximo de {n}."),
            );
        }
    }
    Ok(())
}

pub(super) fn apuntar_pieza(bd: &Connection, id: &str, x: &Pieza, cuando: f64) -> Res<()> {
    bd.execute("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,datos,creado) VALUES(?,?,?,?,?,?,?,?,?)",
        params![x.id,id,x.nombre,x.plantilla,x.ram,x.cpu,x.red,x.datos,cuando])?;
    Ok(())
}

// Peticiones
pub(super) fn crear(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (d, bd, p) = (c.datos, c.bd, c.persona);
    let (nombre, detalle) = (nombre(d)?, detalle(d)?);
    let para = destinatarios(c, d)?;
    let Some(l) = d["piezas"]
        .as_array()
        .filter(|l| (1..=PIEZAS).contains(&l.len()))
    else {
        return mal(&format!("Añade entre 1 y {PIEZAS} escritorios."));
    };
    let piezas = l.iter().map(|x| pieza(c, x)).collect::<Res<Vec<_>>>()?;
    cupo(c)?;
    // Es de la categoría de quienes lo reciben, no de la de quien lo crea.
    let mut suyas = BTreeSet::new();
    for (con, valor) in &para {
        suyas.insert(if con == "grupo" {
            valor.split('/').next().unwrap_or_default().to_owned()
        } else {
            bd.query_row(
                "SELECT categoria FROM personas WHERE id=?",
                [valor.parse::<i64>().unwrap_or(0)],
                |r| r.get(0),
            )?
        });
    }
    let categoria = suyas
        .pop_first()
        .filter(|_| suyas.is_empty())
        .unwrap_or_else(|| p.categoria.clone());
    let id = crear::clave();
    bd.execute("INSERT INTO despliegues(id,nombre,detalle,dueno,categoria,visible,restaurable,creado) VALUES(?,?,?,?,?,?,?,?)",
        params![id,nombre,detalle,p.id,categoria,d["visible"]!=false,d["restaurable"]!=false,c.ahora])?;
    permisos_alumnado::guardar(bd, &id, d)?;
    for (con, valor) in &para {
        bd.execute(
            "INSERT INTO despliegue_para VALUES(?,?,?)",
            [&id, con, valor],
        )?;
    }
    for (n, x) in piezas.iter().enumerate() {
        apuntar_pieza(bd, &id, x, c.ahora + n as f64 * 1e-6)?;
    }
    let lista = faltan(bd, &id)?;
    let mut res = crear_faltan(c, &id, d["encender"] == true, lista, None)?;
    // Se apunta el nombre tal como ha llegado.
    let nota = format!(
        "Crea el despliegue «{}», {}",
        d["nombre"].as_str().unwrap_or_default(),
        cuantos(&res)
    );
    res["id"] = json!(id);
    Ok(Cambio::json(StatusCode::CREATED, res, Some(nota)))
}

pub(super) fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = el_despliegue(c, true)?;
    despliegues_borrados::guardar(c, &x.id)?;
    c.bd.execute(
        "UPDATE despliegues SET borrando=1,borra=? WHERE id=?",
        params![c.persona.id, x.id],
    )?;
    let apartado = format!("{}{}", reservas::DESPLIEGUE, x.id);
    grupos::avisar_de(
        c.bd,
        "objeto=?",
        [&apartado],
        "se ha eliminado su despliegue",
        c.ahora,
    )?;
    c.bd.execute(
        "DELETE FROM reservas WHERE objeto=? AND fin>?",
        params![apartado, c.ahora],
    )?;
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(format!(
            "Elimina el despliegue «{}» con sus escritorios",
            x.nombre
        )),
    ))
}

pub(super) fn accion(c: &mut Contexto<'_>) -> Res<Cambio> {
    let que = c.camino[2];
    let f: fn(&mut Contexto<'_>, &Despliegue, &str) -> Hecho = match que {
        "faltan" => poner_faltan,
        "encender" | "apagar" | "forzar" | "restaurar" => bloque,
        "atrasados" => atrasados::atrasados,
        "ver" => ver,
        "editar" => editar,
        "anadir" => anadir,
        "quitar" => quitar,
        "codocentes" => codocentes,
        "dueno" => cambiar_dueno,
        "pieza" => poner_pieza,
        "quitar-pieza" => quitar_pieza,
        "enlaces" => enlaces,
        _ => return no(StatusCode::NOT_FOUND, "Acción desconocida."),
    };
    let x = el_despliegue(c, matches!(que, "codocentes" | "dueno"))?;
    let (nota, res) = f(c, &x, que)?;
    let nota = nota.map(|n| format!("Despliegue «{}»: {n}", x.nombre));
    Ok(Cambio::json(StatusCode::OK, res, nota))
}
fn bien(nota: String) -> Hecho {
    Ok((Some(nota), json!({"ok":true})))
}

fn poner_faltan(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let lista = faltan(c.bd, &x.id)?;
    if c.datos["ver"] == true {
        let l = lista
            .iter()
            .map(|(q, z)| json!({"nombre":q.nombre,"escritorio":z.nombre}))
            .collect::<Vec<_>>();
        return Ok((None, json!({"faltan":l})));
    }
    let res = crear_faltan(c, &x.id, c.datos["encender"] == true, lista, None)?;
    Ok((
        Some(format!("crea {} de los que faltaban", cuantos(&res))),
        res,
    ))
}

// Órdenes a los escritorios. El alcance ya se ha mirado en el despliegue.
fn estado(bd: &Connection, id: &str) -> Res<String> {
    Ok(
        bd.query_row("SELECT estado FROM escritorios WHERE id=?", [id], |r| {
            r.get(0)
        })?,
    )
}
/// Se va a tocar su disco o su equipo, no solo a encender o parar.
fn libre(c: &Contexto<'_>, id: &str) -> Res<()> {
    exige(escritorios::ocupado(&estado(c.bd, id)?))?;
    exige(escritorios::examen(c, id)?)
}
fn orden(c: &mut Contexto<'_>, id: &str, que: &str) -> Res<()> {
    let estado = estado(c.bd, id)?;
    exige(escritorios::ocupado(&estado))?;
    let camino = ["escritorios", id];
    pasa(escritorios::ordenar(
        &mut con(c, &Value::Null, &camino),
        que,
        &estado,
        "",
        "",
    )?)?;
    Ok(())
}
fn encender(c: &mut Contexto<'_>, id: &str) -> Res<()> {
    let (estado, tocado, dueno): (String, bool, i64) = c.bd.query_row(
        "SELECT estado,coalesce(tocado,0)<>0,dueno FROM escritorios WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    if matches!(estado.as_str(), "apagado" | "error") {
        if let Some(m) = encendido::mantenimiento(c.bd, dueno)? {
            return no(StatusCode::SERVICE_UNAVAILABLE, &m);
        }
        // No llegó a crearse, o nadie lo ha usado: se repite desde ahí.
        if estado == "error" && !tocado {
            if let Some(m) = encendido::permitir(c, id)? {
                return no(encendido::codigo(&m), &m);
            }
            let nodo = nodos::de(c.bd, id)?.is_some();
            if nodo || c.motor.tarda() {
                c.bd.execute(
                    "UPDATE escritorios SET estado='creando',aviso='' WHERE id=?",
                    [id],
                )?;
                if nodo {
                    c.bd.execute(
                        "UPDATE nodo_escritorios SET encender=1 WHERE escritorio=?",
                        [id],
                    )?;
                } else {
                    let (que, encender) = (central::Que::Estado, true);
                    c.motor.encargar(id, central::Encargo { que, encender });
                }
                return Ok(());
            }
            crear::preparar(c.bd, c.motor, id, true)?;
        }
    }
    orden(c, id, "encender")
}
/// Lo pidió con otra cosa ya hecha: si no se puede, queda parado con el motivo.
fn encender_o_avisar(c: &mut Contexto<'_>, id: &str) -> Res<()> {
    // Con libvirt su disco todavía se está haciendo: se inicia al terminar, y entonces se mira si se puede.
    if nodos::de(c.bd, id)?.is_some()
        && matches!(estado(c.bd, id)?.as_str(), "creando" | "restaurando")
    {
        c.bd.execute(
            "UPDATE nodo_escritorios SET encender=1 WHERE escritorio=?",
            [id],
        )?;
        return Ok(());
    }
    if c.motor.tarda() && matches!(estado(c.bd, id)?.as_str(), "creando" | "restaurando") {
        let (que, encender) = (central::Que::Estado, true);
        c.motor.encargar(id, central::Encargo { que, encender });
        return Ok(());
    }
    match encender(c, id) {
        Err(Fallo::Aviso(_, m)) => {
            c.bd.execute(
                "UPDATE escritorios SET aviso=? WHERE id=?",
                [m.as_str(), id],
            )?;
            Ok(())
        }
        r => r,
    }
}
fn restaurar(c: &mut Contexto<'_>, id: &str) -> Res<()> {
    libre(c, id)?;
    if matches!(estado(c.bd, id)?.as_str(), "suspendiendo" | "suspendido") {
        return no(StatusCode::CONFLICT, suspender::SUSPENDIDO);
    }
    let vivo = matches!(estado(c.bd, id)?.as_str(), "listo" | "arrancando");
    let camino = ["escritorios", id, "restaurar"];
    // Con «apagando» lo deja parado. Al iniciarlo aquí se mira también el mantenimiento.
    pasa(discos::gestionar(
        &mut con(c, &Value::Null, &camino),
        if vivo { "apagando" } else { "apagado" },
        "",
        "",
    )?)?;
    if vivo {
        encender_o_avisar(c, id)?;
    }
    Ok(())
}
fn tirar(c: &mut Contexto<'_>, id: &str) -> Res<()> {
    libre(c, id)?;
    let (nombre, dueno, categoria): (String, i64, String) = c.bd.query_row(
        "SELECT e.nombre,p.id,p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    escritorios::borrar(c, id, &nombre, dueno, &categoria)?;
    Ok(())
}
/// O se eliminan todos o ninguno.
fn tirar_todos(c: &mut Contexto<'_>, ids: &[String]) -> Res<()> {
    for i in ids {
        libre(c, i)?;
    }
    for i in ids {
        tirar(c, i)?;
    }
    Ok(())
}

fn persona_de(bd: &Connection, x: &Despliegue, quien: &Value) -> Res<(i64, String)> {
    let id = quien.as_i64().unwrap_or(0);
    let usuario = bd
        .query_row("SELECT usuario FROM personas WHERE id=?", [id], |r| {
            r.get(0)
        })
        .optional()?;
    if let Some(u) = usuario
        && (gente(bd, &x.id)?.iter().any(|g| g.id == id)
            || bd
                .prepare("SELECT 1 FROM escritorios WHERE despliegue=? AND dueno=?")?
                .exists(params![x.id, id])?)
    {
        return Ok((id, u));
    }
    no(
        StatusCode::NOT_FOUND,
        "Esa persona no está en el despliegue.",
    )
}

/// A todo el despliegue o a los escritorios de una persona.
fn bloque(c: &mut Contexto<'_>, x: &Despliegue, que: &str) -> Hecho {
    let q = match c.datos.get("persona") {
        Some(v) => Some(persona_de(c.bd, x, v)?),
        None => None,
    };
    let lista = c
        .bd
        .prepare(&format!("SELECT e.id,e.estado,p.nombre FROM escritorios e JOIN personas p ON p.id=e.dueno
            WHERE e.despliegue=?1 AND (?2 IS NULL OR e.dueno=?2) AND e.estado NOT IN{QUIETO} ORDER BY p.nombre"))?
        .query_map(params![x.id, q.as_ref().map(|q| q.0)], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?))
        })?
        .collect::<rusqlite::Result<Vec<(String, String, String)>>>()?;
    let (mut hechos, mut fallos) = (0, vec![]);
    for (id, estado, nombre) in lista {
        if matches!(que, "apagar" | "forzar") {
            tandas::dejar(c.bd, &id)?;
        }
        if matches!(
            (que, estado.as_str()),
            ("encender", "listo" | "arrancando")
                | ("apagar" | "forzar", "apagado" | "error" | "suspendido")
                | ("apagar", "apagando")
        ) {
            continue;
        }
        let r = match que {
            "encender" => encender(c, &id),
            "restaurar" => restaurar(c, &id),
            _ => orden(c, &id, que),
        };
        match r {
            Ok(()) => hechos += 1,
            Err(Fallo::Aviso(_, m)) => fallos.push(format!("{nombre}: {m}")),
            Err(e) => return Err(e),
        }
    }
    let de = q.map(|q| format!(" de {}", q.1)).unwrap_or_default();
    Ok((
        Some(format!("orden de {que} a {}{de}", plural(hechos))),
        json!({"hechos":hechos,"fallos":fallos}),
    ))
}

/// Todo el despliegue, o de una persona en todos sus escritorios o en uno.
fn ver(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let (d, bd) = (c.datos, c.bd);
    let visible = d["visible"] == true;
    let todas = piezas(bd, &x.id)?;
    let suyas = todas
        .iter()
        .filter(|z| d["pieza"].is_null() || d["pieza"] == *z.id)
        .collect::<Vec<_>>();
    let mut a_quien = String::new();
    let mut persona = None;
    if d["persona"].is_null() {
        bd.execute(
            "UPDATE despliegues SET visible=? WHERE id=?",
            params![visible, x.id],
        )?;
        if visible {
            // «Mostrar todo» también quita lo oculto persona a persona.
            for z in &suyas {
                bd.execute("DELETE FROM despliegue_ocultos WHERE pieza=?", [&z.id])?;
            }
        }
    } else {
        let (id, usuario) = persona_de(bd, x, &d["persona"])?;
        let ocultar = "INSERT OR IGNORE INTO despliegue_ocultos VALUES(?,?)";
        if visible && !x.visible {
            // Al enseñar a alguien algo que estaba oculto para todos, el resto sigue sin verlo.
            bd.execute("UPDATE despliegues SET visible=1 WHERE id=?", [&x.id])?;
            for otra in gente(bd, &x.id)? {
                for z in &todas {
                    bd.execute(ocultar, params![z.id, otra.id])?;
                }
            }
        }
        for z in &suyas {
            let sql = if visible {
                "DELETE FROM despliegue_ocultos WHERE pieza=? AND persona=?"
            } else {
                ocultar
            };
            bd.execute(sql, params![z.id, id])?;
        }
        persona = Some(id);
        a_quien = format!(" a {usuario}");
    }
    let (mut hechos, mut fallos) = (0, vec![]);
    if !visible && d["parar"] == true {
        let vivos = bd
            .prepare("SELECT id,coalesce(pieza,'') FROM escritorios WHERE despliegue=?1 AND (?2 IS NULL OR dueno=?2) AND estado IN('listo','arrancando')")?
            .query_map(params![x.id, persona], |r| Ok((r.get(0)?, r.get(1)?)))?
            .collect::<rusqlite::Result<Vec<(String, String)>>>()?;
        for (id, z) in vivos {
            if !suyas.iter().any(|s| s.id == z) {
                continue;
            }
            match orden(c, &id, "apagar") {
                Ok(()) => hechos += 1,
                Err(Fallo::Aviso(_, m)) => fallos.push(m),
                Err(e) => return Err(e),
            }
        }
    }
    let paran = if hechos > 0 {
        format!(" y se paran {hechos}")
    } else {
        String::new()
    };
    let como = if visible { "se muestra" } else { "se oculta" };
    Ok((
        Some(format!("{como}{a_quien}{paran}")),
        json!({"hechos":hechos,"fallos":fallos}),
    ))
}

fn editar(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let d = c.datos;
    let (nombre, detalle) = (nombre(d)?, detalle(d)?);
    c.bd.execute(
        "UPDATE despliegues SET nombre=?,detalle=?,restaurable=? WHERE id=?",
        params![nombre, detalle, d["restaurable"] == true, x.id],
    )?;
    permisos_alumnado::guardar(c.bd, &x.id, d)?;
    bien("cambia sus datos".into())
}

fn anadir(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let (d, bd) = (c.datos, c.bd);
    let para = destinatarios(c, d)?;
    let mut estaban = gente(bd, &x.id)?
        .into_iter()
        .map(|q| q.id)
        .collect::<HashSet<_>>();
    for (con, valor) in &para {
        bd.execute(
            "INSERT OR IGNORE INTO despliegue_para VALUES(?,?,?)",
            [&x.id, con, valor],
        )?;
        if con == "persona" {
            bd.execute(
                "DELETE FROM despliegue_para WHERE despliegue=? AND con='sin' AND valor=?",
                [&x.id, valor],
            )?;
            // Nombrar a alguien sí es pedirlo para esa persona.
            estaban.remove(&valor.parse().unwrap_or(0));
        }
    }
    // Lo que se borró a los demás se borró a propósito: para eso está «crear los que faltan».
    let mut lista = faltan(bd, &x.id)?;
    lista.retain(|(q, _)| !estaban.contains(&q.id));
    // Si no caben, se deshace todo y el despliegue se queda como estaba.
    let res = crear_faltan(c, &x.id, d["encender"] == true, lista, None)?;
    Ok((Some(format!("añade personas, {}", cuantos(&res))), res))
}

fn quitar(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let bd = c.bd;
    let (id, usuario) = persona_de(bd, x, &c.datos["persona"])?;
    let es = bd
        .prepare(&format!(
            "SELECT id FROM escritorios WHERE despliegue=? AND dueno=? AND estado NOT IN{QUIETO}"
        ))?
        .query_map(params![x.id, id], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    tirar_todos(c, &es)?;
    let valor = id.to_string();
    bd.execute(
        "DELETE FROM despliegue_para WHERE despliegue=? AND con='persona' AND valor=?",
        [&x.id, &valor],
    )?;
    bd.execute(
        "INSERT OR IGNORE INTO despliegue_para VALUES(?,'sin',?)",
        [&x.id, &valor],
    )?;
    bien(format!("quita a {usuario} con {}", plural(es.len())))
}

fn codocentes(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let bd = c.bd;
    let Some(l) = c.datos["personas"]
        .as_array()
        .filter(|l| l.len() <= 30)
        .and_then(|l| l.iter().map(Value::as_i64).collect::<Option<BTreeSet<_>>>())
    else {
        return mal("Revisa los codocentes.");
    };
    for i in &l {
        if !bd
            .prepare("SELECT 1 FROM personas WHERE id=? AND rol<>'alumno' AND (? OR categoria=?)")?
            .exists(params![i, c.persona.rol == Rol::Admin, x.categoria])?
        {
            return mal("Solo puede ser codocente quien tiene cuenta de docente en tu categoría.");
        }
    }
    bd.execute("DELETE FROM codocentes WHERE despliegue=?", [&x.id])?;
    for i in l.iter().filter(|i| Some(**i) != x.dueno) {
        bd.execute("INSERT INTO codocentes VALUES(?,?)", params![x.id, i])?;
    }
    let nombres = bd
        .prepare("SELECT usuario FROM personas p JOIN codocentes c ON c.persona=p.id WHERE c.despliegue=?")?
        .query_map([&x.id], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    bien(format!(
        "codocentes: {}",
        if nombres.is_empty() {
            "ninguno".into()
        } else {
            nombres.join(", ")
        }
    ))
}

fn cambiar_dueno(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let bd = c.bd;
    let q = bd
        .query_row(
            "SELECT id,usuario,categoria FROM personas WHERE id=? AND rol<>'alumno' AND activa=1",
            [c.datos["persona"].as_i64().unwrap_or(0)],
            |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                ))
            },
        )
        .optional()?;
    let Some((id, usuario, categoria)) =
        q.filter(|q| c.persona.rol == Rol::Admin || q.2 == x.categoria)
    else {
        return mal("Elige a una persona docente de tu categoría.");
    };
    bd.execute(
        "UPDATE despliegues SET dueno=?,categoria=? WHERE id=?",
        params![id, categoria, x.id],
    )?;
    bd.execute(
        "DELETE FROM codocentes WHERE despliegue=? AND persona=?",
        params![x.id, id],
    )?;
    bd.execute(
        "UPDATE horarios SET persona=? WHERE ambito='despliegue' AND objeto=? AND persona=?",
        params![id, x.id, x.dueno],
    )?;
    bien(format!("pasa a {usuario}"))
}

/// Como texto, para buscarla. Lo que no sea texto ni número no coincide con ninguna.
fn la_pieza(bd: &Connection, x: &Despliegue, id: &Value) -> Res<Pieza> {
    let id = match id {
        Value::String(s) => s.clone(),
        v => v.to_string(),
    };
    match piezas(bd, &x.id)?.into_iter().find(|z| z.id == id) {
        Some(z) => Ok(z),
        None => no(StatusCode::NOT_FOUND, "Ese escritorio no existe."),
    }
}

/// Con «id», cambia el equipo de una ya creada, con todo parado. Sin él, añade otro escritorio por persona.
fn poner_pieza(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let (d, bd) = (c.datos, c.bd);
    if vacio(&d["id"]) {
        if piezas(bd, &x.id)?.len() >= PIEZAS {
            return mal(&format!("El máximo es {PIEZAS} escritorios por persona."));
        }
        let z = pieza(c, d)?;
        apuntar_pieza(bd, &x.id, &z, c.ahora)?;
        let mut lista = faltan(bd, &x.id)?;
        lista.retain(|(_, y)| y.id == z.id);
        let res = crear_faltan(c, &x.id, d["encender"] == true, lista, None)?;
        return Ok((Some(format!("añade «{}» a cada persona", z.nombre)), res));
    }
    let z = la_pieza(bd, x, &d["id"])?;
    if bd
        .prepare("SELECT 1 FROM escritorios WHERE pieza=? AND estado NOT IN('apagado','error','papelera','desechando')")?
        .exists([&z.id])?
    {
        return no(StatusCode::CONFLICT, "Para antes todos esos escritorios.");
    }
    let (ram, cpu, red) = equipo(bd, &z.plantilla, d)?;
    let nombre = claves::texto(d, "nombre", "el nombre del escritorio", 40)?;
    for sql in [
        "UPDATE despliegue_piezas SET nombre=?,ram=?,cpu=?,red=? WHERE id=?",
        "UPDATE escritorios SET nombre=?,ram=?,cpu=?,red=? WHERE pieza=?",
    ] {
        bd.execute(sql, params![nombre, ram, cpu, red, z.id])?;
    }
    bien(format!("cambia el equipo de «{nombre}»"))
}

fn quitar_pieza(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let bd = c.bd;
    let z = la_pieza(bd, x, &c.datos["pieza"])?;
    if piezas(bd, &x.id)?.len() < 2 {
        return no(
            StatusCode::CONFLICT,
            "Es el único que tiene cada persona. Elimina el despliegue entero.",
        );
    }
    let es = bd
        .prepare(&format!(
            "SELECT id FROM escritorios WHERE pieza=? AND estado NOT IN{QUIETO}"
        ))?
        .query_map([&z.id], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    tirar_todos(c, &es)?;
    bd.execute("DELETE FROM despliegue_piezas WHERE id=?", [&z.id])?;
    bien(format!("quita «{}» a cada persona", z.nombre))
}

/// Si el portal admite enlaces directos.
pub(super) fn con_enlaces(bd: &Connection) -> Result<bool, Error> {
    let visores = sesion::ajuste(bd, "visores")?;
    Ok(visores.get("enlaces").is_none_or(|v| !vacio(v)))
}

/// Un enlace nuevo por escritorio. Con «nuevos», solo a los que no tienen uno en vigor.
/// Se guarda la huella: la ficha no se puede volver a leer.
fn enlaces(c: &mut Contexto<'_>, x: &Despliegue, _: &str) -> Hecho {
    let (d, bd) = (c.datos, c.bd);
    if !con_enlaces(bd)? {
        return no(
            StatusCode::NOT_IMPLEMENTED,
            "Este portal no tiene enlaces directos.",
        );
    }
    let mut lista = filas(
        bd,
        &format!("SELECT e.id,p.nombre,p.usuario,e.nombre escritorio FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.despliegue=? AND e.estado NOT IN{QUIETO}
            AND NOT(? AND EXISTS(SELECT 1 FROM enlaces l WHERE l.escritorio=e.id AND (l.caduca IS NULL OR l.caduca>?))) ORDER BY p.nombre"),
        params![x.id, d["nuevos"] == true, c.ahora],
    )?;
    let dias = d["dias"].as_i64().filter(|n| (1..=365).contains(n));
    if !lista.is_empty() && dias.is_none() && !d["dias"].is_null() {
        return mal("Revisa cuántos días vale el enlace.");
    }
    let caduca = dias.map(|n| c.ahora + n as f64 * 86400.);
    for f in &mut lista {
        let ficha = Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>());
        bd.execute(
            "INSERT OR REPLACE INTO enlaces(escritorio,huella,creado,caduca,quien) VALUES(?,?,?,?,?)",
            params![f["id"].as_str(), sesion::sha256(&ficha), c.ahora, caduca, c.persona.id],
        )?;
        f["enlace"] = json!(format!("/enlace#{ficha}"));
        f.as_object_mut().and_then(|o| o.remove("id"));
    }
    Ok((
        Some("crea enlaces directos nuevos".into()),
        json!({"filas":lista}),
    ))
}

// Borrado
/// Lo que se puede tirar ahora. Lo ocupado se queda para la siguiente vuelta.
/// Los escritorios que se lleva por delante eliminar un despliegue.
pub(super) const VIVOS: &str = "estado NOT IN('papelera','borrando','desechando')";

fn vaciar(
    bd: &Transaction<'_>,
    motor: &mut dyn Motor,
    id: &str,
    borra: Option<i64>,
    ahora: f64,
) -> Result<(), Error> {
    let quien = Persona {
        id: borra.unwrap_or(0),
        rol: Rol::Admin,
        categoria: String::new(),
    };
    let mut c = Contexto {
        bd,
        persona: &quien,
        datos: &Value::Null,
        uri: &hyper::Uri::default(),
        camino: &[],
        ahora,
        huella: "",
        ip: std::net::Ipv4Addr::LOCALHOST.into(),
        seguro: false,
        ficha_https: None,
        fallo_correo: 0.,
        motor,
        aula: &mut Default::default(),
        equipos: &mut Default::default(),
        temporales: &[],
        moviendo: &[],
    };
    let es = bd
        .prepare(&format!(
            "SELECT id FROM escritorios WHERE despliegue=? AND {VIVOS} AND aviso<>?"
        ))?
        .query_map([id, &faenas::borrado_rendido()], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for e in es {
        if let Err(Fallo::Interno(e)) = tirar(&mut c, &e) {
            return Err(e);
        }
    }
    if !bd
        .prepare("SELECT 1 FROM escritorios WHERE despliegue=? AND estado<>'papelera'")?
        .exists([id])?
    {
        // Lo que quede en la papelera ya no es de ninguno.
        bd.execute(
            "UPDATE escritorios SET despliegue=NULL,pieza=NULL WHERE despliegue=?",
            [id],
        )?;
        bd.execute("DELETE FROM despliegues WHERE id=?", [id])?;
    }
    Ok(())
}

/// Termina los borrados pedidos, también tras una caída del portal.
pub(super) fn seguir(bd: &mut Escritor, motor: &mut Central, ahora: f64) -> Result<(), Error> {
    let lista =
        bd.0.prepare("SELECT id,borra FROM despliegues WHERE borrando=1")?
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
            .collect::<rusqlite::Result<BTreeMap<String, Option<i64>>>>()?;
    for (id, borra) in lista {
        // La segunda pasada cierra el despliegue si no se conserva nada en la papelera.
        for _ in 0..2 {
            // La réplica solo se publica si también se confirma SQLite.
            let mut copia = motor.clone();
            if bd
                .a_la_vez(|t| vaciar(t, &mut copia, &id, borra, ahora))
                .is_err()
            {
                eprintln!("No se ha podido eliminar un despliegue. Se volverá a intentar.");
                break;
            }
            *motor = copia;
            if !bd
                .0
                .prepare("SELECT 1 FROM escritorios WHERE despliegue=? AND estado='borrando'")?
                .exists([&id])?
            {
                break;
            }
            bajas::retomar(bd, motor, ahora)?;
        }
    }
    Ok(())
}

impl PortalSolo {
    pub(crate) fn vigilar_despliegues(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(2)).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || -> Result<(), Error> {
                    let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
                    let Estado { bd, motor, .. } = &mut *p.estado()?;
                    seguir(bd, motor, ahora)
                })
                .await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se han podido revisar los despliegues que se eliminan.");
                }
            }
        });
    }
}

#[test]
fn mide_como_python() {
    let v = json!({"a":[1,true,null],"ñ":"\u{7f}\"😀\n","b":{},"c":[]});
    // json.dumps(v) da {"a": [1, true, null], "\u00f1": "\u007f\"\ud83d\ude00\n", "b": {}, "c": []}
    assert_eq!(
        largo(&v),
        r#"{"a": [1, true, null], "\u00f1": "\u007f\"\ud83d\ude00\n", "b": {}, "c": []}"#.len()
    );
}
