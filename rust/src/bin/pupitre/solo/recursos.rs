//! Recursos que no llegan para todos, sus reglas y las reservas que los apartan.
use super::*;
use chrono::{Days, NaiveDate, NaiveDateTime, TimeDelta};
pub(super) use claves::vacio;
use pupitre::permisos::{self, en_grupo};
use rusqlite::OptionalExtension;
use sesion::consultas::{filas, gobierna_como, parametros};
use std::collections::HashSet;

mod cambiar;

const DIA: f64 = 86400.;

pub(super) enum Fallo {
    Aviso(StatusCode, String),
    /// Una negativa ya escrita por otra pieza.
    Hecho(Cambio),
    Interno(Error),
}
impl From<Error> for Fallo {
    fn from(e: Error) -> Self {
        Self::Interno(e)
    }
}
impl From<rusqlite::Error> for Fallo {
    fn from(e: rusqlite::Error) -> Self {
        Self::Interno(e.into())
    }
}
/// Un texto suelto es un dato mal escrito por la persona.
impl From<String> for Fallo {
    fn from(m: String) -> Self {
        Self::Aviso(StatusCode::BAD_REQUEST, m)
    }
}
pub(super) type Res<T> = Result<T, Fallo>;
pub(super) fn mal<T>(m: &str) -> Res<T> {
    Err(m.to_owned().into())
}
pub(super) fn conflicto<T>(m: String) -> Res<T> {
    Err(Fallo::Aviso(StatusCode::CONFLICT, m))
}
pub(super) fn falta<T>(m: &str) -> Res<T> {
    Err(Fallo::Aviso(StatusCode::NOT_FOUND, m.into()))
}
pub(super) fn resolver(r: Res<Cambio>) -> Result<Cambio, Error> {
    match r {
        Ok(c) => Ok(c),
        Err(Fallo::Aviso(s, m)) => Ok(Cambio::fallo(s, &m)),
        Err(Fallo::Hecho(c)) => Ok(c),
        Err(Fallo::Interno(e)) => Err(e),
    }
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    let codigo = |s: &str| {
        (1..=20).contains(&s.len())
            && s.bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit())
    };
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["recursos"]) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(lista(c)))
        }
        (&Method::POST, ["recursos"]) => Ruta::nueva(Rol::Admin, |c| resolver(poner(c))),
        (&Method::POST, ["recursos", i]) if codigo(i) => {
            Ruta::nueva(Rol::Admin, |c| resolver(poner(c)))
        }
        (&Method::DELETE, ["recursos", i]) if codigo(i) => {
            Ruta::nueva(Rol::Admin, |c| resolver(borrar(c)))
        }
        (&Method::POST, ["reglas"]) => Ruta::nueva(Rol::Admin, |c| resolver(poner_regla(c))),
        (&Method::POST, ["reglas", i]) if numero(i) => {
            Ruta::nueva(Rol::Admin, |c| resolver(poner_regla(c)))
        }
        (&Method::DELETE, ["reglas", i]) if numero(i) => Ruta::nueva(Rol::Admin, borrar_regla),
        (&Method::GET | &Method::HEAD, ["reservas"]) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(calendario(c)))
        }
        (&Method::POST, ["reservas"]) => Ruta::nueva(Rol::Alumno, |c| resolver(reservar(c))),
        (&Method::GET | &Method::HEAD, ["reservas", i]) if numero(i) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(cambiar::ver(c)))
        }
        (&Method::POST, ["reservas", i]) if numero(i) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(cambiar::cambiar(c)))
        }
        (&Method::DELETE, ["reservas", i]) if numero(i) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(anular(c)))
        }
        (&Method::DELETE, ["recados", i]) if numero(i) => Ruta::nueva(Rol::Alumno, borrar_recado),
        _ => return None,
    })
}

// Datos recibidos
fn entero(v: &Value, campo: &str, menor: i64, mayor: i64) -> Res<i64> {
    match v.as_i64().filter(|n| (menor..=mayor).contains(n)) {
        Some(n) => Ok(n),
        None => mal(&format!(
            "Revisa {campo}: un número entre {menor} y {mayor}."
        )),
    }
}
fn cuanto(recurso: &str, n: i64) -> String {
    match (recurso, n) {
        ("memoria", _) => encendido::gb(n),
        (_, 1) => "1 unidad".into(),
        _ => format!("{n} unidades"),
    }
}
fn duracion(m: i64) -> String {
    match m {
        60 => "1 hora".into(),
        _ if m != 0 && m % 60 == 0 => format!("{} horas", m / 60),
        _ => format!("{m} minutos"),
    }
}

/// Día y hora de reloj, con las mismas cifras que admite la web.
fn momento(fecha: &Value, reloj: &Value) -> Res<NaiveDateTime> {
    fn cifras(s: &str, min: usize, max: usize) -> Option<u32> {
        ((min..=max).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit()))
            .then(|| s.parse().ok())?
    }
    let leer = || {
        let mut f = fecha.as_str()?.split('-');
        let (a, m, d) = (f.next()?, f.next()?, f.next()?);
        let (h, n) = reloj.as_str()?.split_once(':')?;
        let a = cifras(a, 4, 4).filter(|a| *a > 0 && f.next().is_none())?;
        NaiveDate::from_ymd_opt(a as i32, cifras(m, 1, 2)?, cifras(d, 1, 2)?)?.and_hms_opt(
            cifras(h, 1, 2)?,
            cifras(n, 1, 2)?,
            0,
        )
    };
    leer().map_or_else(|| mal("Revisa el día y las horas."), Ok)
}

fn instante(d: NaiveDateTime) -> Res<f64> {
    pupitre::horarios::instante(d)
        .map_or_else(|| mal("Revisa el día y las horas."), |t| Ok(t as f64))
}

// Recursos
pub(super) struct Recurso {
    id: String,
    nombre: String,
    unidades: i64,
    activo: bool,
}
impl Recurso {
    fn capacidad(&self) -> Result<i64, Error> {
        capacidad(&self.id, self.unidades)
    }
}

fn capacidad(id: &str, unidades: i64) -> Result<i64, Error> {
    if id == "memoria" {
        encendido::memoria()
    } else if id == graficas::RECURSO {
        Ok(graficas::cedibles().len() as i64)
    } else {
        Ok(unidades)
    }
}

/// Con `persona`, solo si puede usarlo.
pub(super) fn buscar(bd: &Connection, id: &str, persona: Option<&Persona>) -> Res<Recurso> {
    let r = bd
        .query_row(
            "SELECT id,nombre,unidades,activo FROM recursos WHERE id=?",
            [id],
            |r| {
                Ok(Recurso {
                    id: r.get(0)?,
                    nombre: r.get(1)?,
                    unidades: r.get(2)?,
                    activo: r.get(3)?,
                })
            },
        )
        .optional()?;
    if let Some(r) = r {
        let visible = match persona {
            None => true,
            Some(p) => {
                p.rol == Rol::Admin || r.activo && p.accesible(bd, "recurso", &r.id, None)?
            }
        };
        if visible {
            return Ok(r);
        }
    }
    falta("Ese recurso no existe.")
}

/// Hay un nodo 3D que se puede compartir. Las NVIDIA no sirven para esto.
pub(super) fn grafica() -> bool {
    use std::os::unix::ffi::OsStrExt;
    if let Some(fijo) = std::env::var_os("VDI_GRAFICA") {
        return fijo.as_bytes().starts_with(b"/dev/dri/renderD") && Path::new(&fijo).exists();
    }
    std::fs::read_dir("/sys/class/drm").is_ok_and(|l| {
        l.flatten()
            .filter(|x| x.file_name().as_bytes().starts_with(b"renderD"))
            .filter_map(|x| x.path().join("device/driver").canonicalize().ok())
            .any(|x| {
                x.file_name()
                    .and_then(|n| n.to_str())
                    .is_some_and(|n| matches!(n, "amdgpu" | "i915" | "xe" | "radeon"))
            })
    })
}

fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, p) = (c.bd, c.persona);
    let admin = p.rol == Rol::Admin;
    let mut res = vec![];
    for mut x in filas(bd, "SELECT * FROM recursos ORDER BY creado", [])? {
        let id = x["id"].as_str().unwrap_or_default().to_owned();
        if !admin && (x["activo"] != 1 || !p.accesible(bd, "recurso", &id, None)?) {
            continue;
        }
        x["unidades"] = capacidad(&id, x["unidades"].as_i64().unwrap_or_default())?.into();
        x["en_uso"] = reservas::repartir(bd, &id, "", &mut [])?.into();
        x["se_puede"] = match id.as_str() {
            "grafica" => grafica(),
            graficas::RECURSO => !graficas::cedibles().is_empty(),
            _ => true,
        }
        .into();
        if admin {
            x["compartida"] = json!(permisos::compartido_con(bd, "recurso", &id)?);
        }
        res.push(x);
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"recursos":res,"regla":regla(bd,p)?}),
        None,
    ))
}

pub(super) fn compartir(c: &Contexto<'_>, tipo: &str, id: &str) -> Res<()> {
    let Some(con) = c.datos.get("con") else {
        return Ok(());
    };
    permisos::compartir_en(c.bd, c.persona, tipo, id, con).map_err(|e| match e {
        permisos::Error::Problema(m, s) => Fallo::Aviso(
            StatusCode::from_u16(s).unwrap_or(StatusCode::BAD_REQUEST),
            m.into(),
        ),
        permisos::Error::Base(e) => e.into(),
    })
}

fn guardado(c: &Contexto<'_>, id: Value, que: &str) -> Cambio {
    let nombre = c.datos["nombre"].as_str().unwrap_or_default();
    Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"id":id}),
        Some(format!("Guarda {que} «{nombre}»")),
    )
}

fn poner(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, d) = (c.bd, c.datos);
    let ya = match c.camino.get(1) {
        Some(i) => Some(buscar(bd, i, None)?.id),
        None => None,
    };
    let i = ya.as_deref().unwrap_or_default();
    if i == "grafica" && d["activo"] != false && !grafica() {
        return conflicto(
            "Este servidor no tiene una gráfica que se pueda compartir (AMD o Intel).".into(),
        );
    }
    let nombre = claves::texto(d, "nombre", "el nombre", 40)?;
    let detalle = &d["detalle"];
    let detalle = if vacio(detalle) || detalle.as_str().is_some_and(|s| s.trim().is_empty()) {
        String::new()
    } else {
        claves::texto(d, "detalle", "la descripción", 140)?
    };
    // Lo que hay lo cuenta el servidor, no quien administra.
    let memoria = i == "memoria" || i == graficas::RECURSO;
    let unidades = if memoria {
        0
    } else {
        entero(&d["unidades"], "las unidades", 1, 1000)?
    };
    let obligatoria = !memoria && d["obligatoria"] != false;
    let activo = d["activo"] != false;
    let id = if ya.is_some() {
        let n = pico(
            &ocupacion(bd, i, c.ahora, c.ahora + 3. * 366. * DIA)?,
            c.ahora,
        );
        if !memoria && unidades < n {
            return conflicto(format!(
                "Hay {} con reserva a la vez. Anula antes las que sobren.",
                cuanto(i, n)
            ));
        }
        bd.execute(
            "UPDATE recursos SET nombre=?,detalle=?,unidades=?,obligatoria=?,activo=? WHERE id=?",
            params![nombre, detalle, unidades, obligatoria, activo, i],
        )?;
        i.to_owned()
    } else {
        let i = format!("{:08x}", rand::random::<u32>());
        bd.execute(
            "INSERT INTO recursos VALUES(?,?,?,?,?,?,?)",
            params![i, nombre, detalle, unidades, obligatoria, activo, c.ahora],
        )?;
        i
    };
    let cosa = quitado::Cosa {
        tipo: "recurso",
        id: &id,
        nombre: &nombre,
        dueno: None,
    };
    // Uno recién creado no lo tenía nadie.
    let antes = quitado::tienen(c.bd, &cosa)?;
    compartir(c, "recurso", &id)?;
    let cambia = quitado::Cambia {
        antes,
        ..Default::default()
    };
    quitado::avisar(c, &cosa, cambia)?;
    Ok(guardado(c, id.into(), "el recurso"))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = buscar(c.bd, c.camino[1], None)?;
    if matches!(r.id.as_str(), "memoria" | "grafica" | graficas::RECURSO) {
        return conflicto("Este recurso es del portal: puedes desactivarlo, no eliminarlo.".into());
    }
    let cosa = quitado::Cosa {
        tipo: "recurso",
        id: &r.id,
        nombre: &r.nombre,
        dueno: None,
    };
    let cambia = quitado::Cambia {
        antes: quitado::tienen(c.bd, &cosa)?,
        borrada: true,
        suyos: quitado::escritorios(
            c.bd,
            "SELECT e.dueno,e.nombre FROM usa x JOIN escritorios e ON e.id=x.escritorio
             WHERE x.recurso=? AND e.estado NOT IN('papelera','desechando','borrando') ORDER BY e.nombre",
            [&r.id],
        )?,
        // Con reserva pendiente ya se les dice que se anula, y por qué.
        avisados: c
            .bd
            .prepare("SELECT persona FROM reservas WHERE recurso=? AND fin>?")?
            .query_map(params![r.id, c.ahora], |f| f.get(0))?
            .collect::<rusqlite::Result<_>>()?,
    };
    grupos::avisar_de(
        c.bd,
        "recurso=?",
        [&r.id],
        "el recurso se ha eliminado",
        c.ahora,
    )?;
    for sql in [
        "DELETE FROM usa WHERE recurso=?",
        "DELETE FROM reservas WHERE recurso=?",
        "DELETE FROM compartido WHERE tipo='recurso' AND objeto=?",
        "DELETE FROM recursos WHERE id=?",
    ] {
        c.bd.execute(sql, [&r.id])?;
    }
    quitado::avisar(c, &cosa, cambia)?;
    Ok(Cambio::bien(&format!("Elimina el recurso «{}»", r.nombre)))
}

// Reglas: persona, grupo, categoría, rol y todos. Si empatan, la de más prioridad.
fn regla(bd: &Connection, p: &Persona) -> Result<Value, Error> {
    let sql = format!(
        "SELECT g.* FROM reglas g JOIN compartido c ON c.tipo='regla' AND c.objeto=CAST(g.id AS TEXT)
        WHERE c.con='todos' OR c.con='rol' AND c.valor=? OR c.con='categoria' AND c.valor=?
        OR c.con='grupo' AND EXISTS(SELECT 1 FROM personas p WHERE p.id=? AND {}) OR c.con='persona' AND c.valor=?
        ORDER BY CASE c.con WHEN 'persona' THEN 0 WHEN 'grupo' THEN 1 WHEN 'categoria' THEN 2 WHEN 'rol' THEN 3 ELSE 4 END,
        g.prioridad DESC LIMIT 1",
        en_grupo("c.valor", "p")
    );
    let args = params![p.rol.nombre(), p.categoria, p.id, p.id.to_string()];
    Ok(filas(bd, &sql, args)?.pop().unwrap_or_else(
        || json!({"nombre":"","prioridad":0,"antelacion":60,"duracion":60,"maximo":1}),
    ))
}

fn poner_regla(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    let nombre = claves::texto(d, "nombre", "el nombre", 40)?;
    let prioridad = entero(&d["prioridad"], "la prioridad", 0, 1000)?;
    let antelacion = entero(&d["antelacion"], "la antelación", 0, 43200)?;
    let dura = entero(&d["duracion"], "la duración", 0, 10080)?;
    let maximo = entero(&d["maximo"], "el número de reservas", 0, 1000)?;
    let id = if let Some(i) = c.camino.get(1) {
        let i: i64 = i.parse().map_err(|_| "Revisa la regla.".to_owned())?;
        if c.bd.execute(
            "UPDATE reglas SET nombre=?,prioridad=?,antelacion=?,duracion=?,maximo=? WHERE id=?",
            params![nombre, prioridad, antelacion, dura, maximo, i],
        )? == 0
        {
            return falta("Esa regla no existe.");
        }
        i
    } else {
        c.bd.execute(
            "INSERT INTO reglas(nombre,prioridad,antelacion,duracion,maximo) VALUES(?,?,?,?,?)",
            params![nombre, prioridad, antelacion, dura, maximo],
        )?;
        c.bd.last_insert_rowid()
    };
    compartir(c, "regla", &id.to_string())?;
    Ok(guardado(c, id.into(), "la regla de reservas"))
}

fn borrar_regla(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let i: i64 = c.camino[1].parse()?;
    c.bd.execute("DELETE FROM reglas WHERE id=?", [i])?;
    c.bd.execute(
        "DELETE FROM compartido WHERE tipo='regla' AND objeto=?",
        [i.to_string()],
    )?;
    Ok(Cambio::bien("Elimina una regla de reservas"))
}

// Reservas
struct Reserva {
    id: i64,
    serie: String,
    titulo: String,
    persona: i64,
    categoria: String,
    grupo: bool,
    objeto: String,
    unidades: i64,
    inicio: f64,
    fin: f64,
    prioridad: i64,
    creado: f64,
}
const CAMPOS: &str = "SELECT id,serie,titulo,persona,categoria,ambito='grupo',objeto,unidades,inicio,fin,prioridad,creado FROM reservas";

fn leer(r: &rusqlite::Row<'_>) -> rusqlite::Result<Reserva> {
    Ok(Reserva {
        id: r.get(0)?,
        serie: r.get(1)?,
        titulo: r.get(2)?,
        persona: r.get(3)?,
        categoria: r.get(4)?,
        grupo: r.get(5)?,
        objeto: r.get(6)?,
        unidades: r.get(7)?,
        inicio: r.get(8)?,
        fin: r.get(9)?,
        prioridad: r.get(10)?,
        creado: r.get(11)?,
    })
}

fn ocupacion(bd: &Connection, r: &str, desde: f64, hasta: f64) -> rusqlite::Result<Vec<Reserva>> {
    bd.prepare(&format!(
        "{CAMPOS} WHERE recurso=? AND fin>? AND inicio<? ORDER BY inicio,id"
    ))?
    .query_map(params![r, desde, hasta], leer)?
    .collect()
}

/// El máximo solo puede cambiar al principio del rato o cuando empieza otra reserva.
fn pico(l: &[Reserva], desde: f64) -> i64 {
    l.iter()
        .map(|x| x.inicio)
        .filter(|t| *t > desde)
        .chain([desde])
        .map(|t| {
            l.iter()
                .filter(|x| x.inicio <= t && t < x.fin)
                .map(|x| x.unidades)
                .sum()
        })
        .max()
        .unwrap_or(0)
}

/// Quita las de menos prioridad, primero las más nuevas, hasta que quepa. None si no cabe.
fn apartar(
    mut l: Vec<Reserva>,
    desde: f64,
    unidades: i64,
    cap: i64,
    prioridad: i64,
    ahora: f64,
) -> Option<Vec<Reserva>> {
    let mut quitar = vec![];
    while pico(&l, desde) + unidades > cap {
        let n = l
            .iter()
            .enumerate()
            .filter(|(_, x)| x.prioridad < prioridad && x.inicio > ahora)
            .min_by(|(_, x), (_, y)| {
                x.prioridad
                    .cmp(&y.prioridad)
                    .then(y.creado.total_cmp(&x.creado))
            })?
            .0;
        quitar.push(l.remove(n));
    }
    Some(quitar)
}

pub(super) fn gobierna_reserva(bd: &Connection, p: &Persona, id: i64) -> rusqlite::Result<bool> {
    let x = bd
        .query_row(&format!("{CAMPOS} WHERE id=?"), [id], leer)
        .optional()?;
    x.map_or(Ok(false), |x| gobierna(bd, p, &x))
}

fn gobierna(bd: &Connection, p: &Persona, x: &Reserva) -> rusqlite::Result<bool> {
    Ok(x.persona == p.id || p.al_menos(Rol::Docente) && p.alcanza(bd, x.persona)?)
}

fn recado(bd: &Connection, persona: i64, ahora: f64, texto: &str) -> Result<(), Error> {
    correo_reservas::avisar(bd, persona, ahora, texto)
}

/// Lo que habría que anular para hacer sitio, a falta de que lo confirme.
fn sustituye(bd: &Connection, p: &Persona, quitar: &[Reserva]) -> Res<Cambio> {
    let mut avisos = vec![];
    for x in quitar {
        let cuando = reservas::dia_hora(x.inicio)?;
        avisos.push(if gobierna(bd, p, x)? {
            format!("{}, {cuando}", x.titulo)
        } else {
            cuando
        });
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"sustituye":avisos}),
        None,
    ))
}

fn desalojar(bd: &Connection, quitar: &[Reserva], ahora: f64) -> Res<()> {
    for x in quitar {
        bd.execute("DELETE FROM reservas WHERE id=?", [x.id])?;
        recado(
            bd,
            x.persona,
            ahora,
            &format!(
                "Se ha anulado tu reserva «{}» del {}: otra con más prioridad ocupa su sitio.",
                x.titulo,
                reservas::dia_hora(x.inicio)?
            ),
        )?;
    }
    Ok(())
}

/// Lo que gasta un despliegue entero: la memoria de sus escritorios, o cuántos usan el recurso.
fn gasto_despliegue(bd: &Connection, r: &Recurso, id: &str) -> Res<i64> {
    let memoria = r.id == "memoria";
    let n: i64 = bd.query_row(
        "SELECT CASE WHEN ?2 THEN coalesce(sum(ram),0) ELSE count(*) END FROM escritorios e
         WHERE despliegue=?1 AND estado NOT IN('papelera','desechando')
         AND (NOT ?2 OR id NOT IN (SELECT escritorio FROM nodo_escritorios))
         AND (?2 OR EXISTS(SELECT 1 FROM usa u WHERE u.escritorio=e.id AND u.recurso=?3))",
        params![id, memoria, r.id],
        |f| f.get(0),
    )?;
    match n {
        0 if memoria => conflicto("Ese despliegue no tiene escritorios.".into()),
        0 => conflicto(format!(
            "Ningún escritorio de ese despliegue usa «{}».",
            r.nombre
        )),
        n => Ok(n),
    }
}

/// Para quién es: si es un grupo, su clave y cuántas unidades gasta.
fn destino(c: &Contexto<'_>, r: &Recurso) -> Res<(bool, String, i64)> {
    let (bd, d) = (c.bd, c.datos);
    let objeto = d["objeto"].as_str().unwrap_or_default();
    let memoria = r.id == "memoria";
    if d["ambito"] == "escritorio" {
        let e = bd
            .query_row(
                "SELECT dueno,ram FROM escritorios WHERE id=?",
                [objeto],
                |f| Ok((f.get::<_, i64>(0)?, f.get(1)?)),
            )
            .optional()?;
        let Some((dueno, ram)) = e else {
            return falta("Ese escritorio no existe.");
        };
        // Ni en la papelera ni oculto por su despliegue. Python solo mira el alcance.
        if !c.persona.alcanza(bd, dueno)? || !fichas_entradas::visible(c, objeto)? {
            return falta("Ese escritorio no existe.");
        }
        if memoria && nodos::de(bd, objeto)?.is_some() {
            return mal(
                "Ese escritorio está en otro servidor: la memoria que se reserva es la del principal.",
            );
        }
        if !memoria
            && !bd
                .prepare("SELECT 1 FROM usa WHERE escritorio=? AND recurso=?")?
                .exists([objeto, &r.id])?
        {
            return mal(&format!(
                "Ese escritorio no usa «{}». Márcalo antes en su menú, en «Recursos reservables».",
                r.nombre
            ));
        }
        return Ok((
            false,
            objeto.into(),
            if memoria { minimas::coste(ram) } else { 1 },
        ));
    }
    if d["ambito"] == "despliegue" {
        if !c.persona.al_menos(Rol::Docente)
            || gobierna_como(bd, c.persona, objeto, false)? != Some(true)
        {
            return falta("Ese despliegue no existe.");
        }
        let gasto = gasto_despliegue(bd, r, objeto)?;
        return Ok((true, format!("{}{objeto}", reservas::DESPLIEGUE), gasto));
    }
    if d["ambito"] == "grupo"
        && c.persona.lleva_grupo(bd, objeto)?
        && bd
            .prepare(&format!(
                "SELECT 1 FROM personas p WHERE {}",
                en_grupo("?", "p")
            ))?
            .exists([objeto])?
    {
        let puestos = entero(&d["puestos"], "el número de escritorios", 1, 500)?;
        let gasto = if memoria {
            entero(&d["ram"], "la memoria", 256, 65536)?
        } else {
            1
        };
        return Ok((true, objeto.into(), puestos * gasto));
    }
    mal("Elige para quién es la reserva.")
}

fn reservar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, p, d, ahora) = (c.bd, c.persona, c.datos, c.ahora);
    let r = buscar(bd, d["recurso"].as_str().unwrap_or_default(), Some(p))?;
    if !r.activo {
        return conflicto("Ese recurso está desactivado.".into());
    }
    let titulo = if vacio(&d["titulo"]) {
        r.nombre.clone()
    } else {
        claves::texto(d, "titulo", "el título", 60)?
    };
    let (grupo, objeto, unidades) = destino(c, &r)?;
    let ambito = if grupo { "grupo" } else { "escritorio" };
    let i = momento(&d["fecha"], &d["desde"])?;
    let mut f = momento(&d["fecha"], &d["hasta"])?;
    if f <= i {
        // Cruza la medianoche.
        f = f
            .checked_add_days(Days::new(1))
            .ok_or_else(|| "Revisa el día y las horas.".to_owned())?;
    }
    let antes = match tandas::minutos(d) {
        Ok(None | Some(None)) => None,
        Ok(Some(m)) if grupo && r.id == "memoria" => m,
        _ => return mal("Por tandas solo se inician las reservas de memoria para una clase."),
    };
    let veces = match d.get("semanas") {
        None => 1,
        Some(v) => entero(v, "las semanas", 1, 45)?,
    };
    let regla = regla(bd, p)?;
    let norma = |k: &str| regla[k].as_i64().unwrap_or_default();
    let tope = Some(norma("duracion")).filter(|n| *n > 0).unwrap_or(10080);
    let minutos = (f - i).num_minutes();
    let espera = (instante(i)? - ahora) / 60.;
    if !(5..=tope).contains(&minutos) {
        return mal(&format!(
            "Una reserva dura entre 5 minutos y {}.",
            duracion(tope)
        ));
    }
    if espera < -5. {
        return mal("Esa hora ya ha pasado.");
    }
    let antelacion = norma("antelacion");
    if antelacion > 0 && espera < antelacion as f64 {
        return mal(&format!(
            "Hay que reservar con {} de antelación.",
            duracion(antelacion)
        ));
    }
    if espera > 366. * 1440. {
        return mal("Como mucho se reserva con un año de antelación.");
    }
    let maximo = norma("maximo");
    if maximo > 0
        && bd.query_row(
            "SELECT COUNT(DISTINCT serie) FROM reservas WHERE persona=? AND fin>?",
            params![p.id, ahora],
            |r| r.get::<_, i64>(0),
        )? >= maximo
    {
        return conflicto(format!(
            "Ya tienes el máximo de reservas pendientes, {maximo}. Anula una para hacer otra."
        ));
    }
    let cap = r.capacidad()?;
    if unidades > cap {
        return conflicto(format!(
            "Pides {} y el servidor tiene {}.",
            cuanto(&r.id, unidades),
            cuanto(&r.id, cap)
        ));
    }
    let prioridad = norma("prioridad");
    let (mut nuevas, mut quitar, mut vistas) = (vec![], vec![], HashSet::new());
    for k in 0..veces {
        // La misma hora de reloj cada semana, también con el cambio de hora.
        let semana = TimeDelta::weeks(k);
        let (a, b) = (instante(i + semana)?, instante(f + semana)?);
        if b - a < 300. {
            return mal(&format!(
                "El {} se adelanta la hora y ese rato no existe. Elige otras horas.",
                (i + semana).format("%d/%m")
            ));
        }
        let cuando = reservas::dia_hora(a)?;
        if bd
            .prepare("SELECT 1 FROM reservas WHERE recurso=? AND ambito=? AND objeto=? AND fin>? AND inicio<?")?
            .exists(params![r.id, ambito, objeto, a, b])?
        {
            return conflicto(format!("Ya hay una reserva para eso el {cuando}."));
        }
        let ocupado = ocupacion(bd, &r.id, a, b)?;
        let lleno = pico(&ocupado, a);
        let Some(fuera) = apartar(ocupado, a, unidades, cap, prioridad, ahora) else {
            return conflicto(format!(
                "No cabe el {cuando}: hay {} con reserva, de {}.",
                cuanto(&r.id, lleno),
                cuanto(&r.id, cap)
            ));
        };
        quitar.extend(fuera.into_iter().filter(|x| vistas.insert(x.id)));
        nuevas.push((a, b));
    }
    if !quitar.is_empty() && d["sustituir"] != true {
        return sustituye(bd, p, &quitar);
    }
    desalojar(bd, &quitar, ahora)?;
    let serie = format!("{:012x}", rand::random::<u64>() >> 16);
    let sitio = d["sitio"] == true && r.id == "memoria" && p.al_menos(Rol::Gestor);
    for (a, b) in &nuevas {
        bd.execute("INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            params![serie, r.id, titulo, p.id, p.categoria, ambito, objeto, unidades, a, b, prioridad, sitio, ahora])?;
        if let Some(m) = antes {
            tandas::pedir(bd, "reserva", bd.last_insert_rowid(), Some(m))?;
        }
    }
    let cuando = reservas::dia_hora(nuevas[0].0)?;
    let mas = if veces > 1 {
        format!(" y {} semanas más", veces - 1)
    } else {
        String::new()
    };
    let registro = format!("Reserva «{titulo}» el {cuando}{mas}");
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechas":veces,"titulo":titulo,"cuando":cuando}),
        Some(registro),
    ))
}

fn anular(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, p, ahora) = (c.bd, c.persona, c.ahora);
    let x = bd
        .query_row(
            &format!("{CAMPOS} WHERE id=?"),
            [c.camino[1].parse::<i64>().unwrap_or(-1)],
            leer,
        )
        .optional()?;
    let no = "Esa reserva no existe.";
    let Some(x) = x else { return falta(no) };
    if !gobierna(bd, p, &x)? {
        return falta(no);
    }
    let serie = parametros(c.uri).is_some_and(|q| q.get("serie").is_some_and(|s| s == "1"));
    let ids = if serie {
        bd.prepare(&format!("{CAMPOS} WHERE serie=? AND fin>? AND inicio>=?"))?
            .query_map(params![x.serie, ahora, x.inicio], leer)?
            .map(|y| y.map(|y| (y.id, y.inicio, y.fin)))
            .collect::<rusqlite::Result<_>>()?
    } else {
        vec![(x.id, x.inicio, x.fin)]
    };
    // Lo ya usado queda anotado con su nuevo final.
    for (id, inicio, fin) in ids {
        if inicio < ahora && ahora < fin {
            bd.execute("UPDATE reservas SET fin=? WHERE id=?", params![ahora, id])?;
        } else {
            bd.execute("DELETE FROM reservas WHERE id=?", [id])?;
        }
    }
    if x.persona != p.id {
        recado(
            bd,
            x.persona,
            ahora,
            &format!(
                "Han anulado tu reserva «{}» del {}.",
                x.titulo,
                reservas::dia_hora(x.inicio)?
            ),
        )?;
    }
    Ok(Cambio::bien(&format!("Anula la reserva «{}»", x.titulo)))
}

fn calendario(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, p) = (c.bd, c.persona);
    let Some(q) = parametros(c.uri) else {
        return mal("Revisa las fechas.");
    };
    let r = buscar(bd, q.get("recurso").map_or("", String::as_str), Some(p))?;
    let fecha = |k: &str| q.get(k)?.trim().parse::<i64>().ok();
    let (Some(desde), Some(hasta)) = (fecha("desde"), fecha("hasta")) else {
        return mal("Revisa las fechas.");
    };
    if !hasta
        .checked_sub(desde)
        .is_some_and(|n| (1..=45 * 86400).contains(&n))
    {
        return mal("Pide como mucho un mes.");
    }
    let mut res = vec![];
    for x in ocupacion(bd, &r.id, desde as f64, hasta as f64)? {
        let puedo = gobierna(bd, p, &x)?;
        let mut y = json!({"id":x.id,"inicio":x.inicio,"fin":x.fin,"unidades":x.unidades,"mia":x.persona==p.id,
            "puedo":puedo,"titulo":"Ocupado","para":"","de":"","serie":0});
        if puedo || p.al_menos(Rol::Docente) && x.categoria == p.categoria {
            let texto = |sql: &str, i: &dyn rusqlite::ToSql| {
                bd.query_row(sql, [i], |r| r.get::<_, String>(0)).optional()
            };
            y["de"] = texto("SELECT nombre FROM personas WHERE id=?", &x.persona)?
                .unwrap_or_default()
                .into();
            y["para"] = if let Some(d) = x.objeto.strip_prefix(reservas::DESPLIEGUE) {
                texto("SELECT nombre FROM despliegues WHERE id=?", &d)?
                    .unwrap_or_default()
                    .into()
            } else if x.grupo {
                x.objeto.split_once('/').map_or("", |g| g.1).into()
            } else {
                texto("SELECT nombre FROM escritorios WHERE id=?", &x.objeto)?
                    .unwrap_or_default()
                    .into()
            };
            y["serie"] = bd
                .query_row(
                    "SELECT COUNT(*) FROM reservas WHERE serie=?",
                    [&x.serie],
                    |r| r.get::<_, i64>(0),
                )?
                .into();
            y["titulo"] = x.titulo.into();
        }
        res.push(y);
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"capacidad":r.capacidad()?,"reservas":res}),
        None,
    ))
}

fn borrar_recado(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    c.bd.execute(
        "DELETE FROM recados WHERE id=? AND persona=?",
        params![c.camino[1].parse::<i64>()?, c.persona.id],
    )?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

pub(super) fn limpiar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    bd.execute("DELETE FROM reservas WHERE fin<?", [ahora - 90. * DIA])?;
    bd.execute("DELETE FROM recados WHERE cuando<?", [ahora - 30. * DIA])?;
    bd.execute("DELETE FROM reservas WHERE NOT EXISTS(SELECT 1 FROM personas p WHERE p.id=reservas.persona)
        OR ambito='escritorio' AND fin>?1 AND objeto NOT IN(SELECT id FROM escritorios)
        OR ambito='grupo' AND fin>?1 AND substr(objeto,1,12)='despliegue:/'
        AND substr(objeto,13) NOT IN(SELECT id FROM despliegues)", [ahora])?;
    Ok(())
}
