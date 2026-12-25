//! «¿Cabe la clase de mañana?»: la memoria de un día, por tramos, a partir de reservas, horarios y despliegues.
//! Reservado y programado (un horario lo enciende solo) se dan por seguros. Lo demás de los despliegues de un grupo
//! con reserva es lo que puede llegar a encenderse. Lo que cubre una reserva se cuenta como al iniciar.
use super::*;
use chrono::{Days, Local, NaiveDate, TimeZone};
use pupitre::permisos::{en_grupo, grupos_de};
use recursos::{Res, mal, resolver};
use rusqlite::OptionalExtension;
use sesion::consultas::{cuota_guardada, horarios_de, parametros};
use std::collections::{BTreeMap, BTreeSet};

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["reservas", "cabe"]) => {
            Some(Ruta::nueva(Rol::Docente, |c| resolver(cabe(c))))
        }
        _ => None,
    }
}

/// Una clase según quien mira. De las que no puede ver solo sale que están.
struct Clase {
    nombre: String,
    visible: bool,
    mia: bool,
}

/// MiB de una clase en un tramo.
#[derive(Clone, Copy, Default, PartialEq)]
struct Gasto {
    reservado: i64,
    programado: i64,
    posible: i64,
}

#[derive(PartialEq)]
struct Tramo {
    desde: i64,
    hasta: i64,
    clases: BTreeMap<String, Gasto>,
    topes: BTreeSet<String>,
}
impl Tramo {
    fn seguro(&self) -> i64 {
        self.clases
            .values()
            .map(|g| g.reservado + g.programado)
            .sum()
    }
    fn total(&self) -> i64 {
        self.seguro() + self.clases.values().map(|g| g.posible).sum::<i64>()
    }
    fn cabe(&self, cap: i64) -> &'static str {
        if self.seguro() > cap {
            "no"
        } else if self.total() > cap {
            "quiza"
        } else {
            "si"
        }
    }
    fn falta(&self, cap: i64) -> i64 {
        match self.cabe(cap) {
            "no" => self.seguro() - cap,
            "quiza" => self.total() - cap,
            _ => 0,
        }
    }
}

#[derive(Clone)]
pub(super) struct Maquina {
    pub(super) id: String,
    dueno: i64,
    ram: i64,
}

struct Programa {
    clave: String,
    horas: Vec<(i64, i64)>,
    maquinas: Vec<Maquina>,
}

struct Quien<'a> {
    bd: &'a Connection,
    p: &'a Persona,
    /// Si ve el calendario de la memoria: entonces ve los nombres de su categoría, como allí.
    calendario: bool,
    clases: BTreeMap<String, Clase>,
}
impl Quien<'_> {
    fn apuntar(&mut self, clave: &str, nombre: &str, visible: bool, mia: bool) {
        let x = self.clases.entry(clave.into()).or_insert_with(|| Clase {
            nombre: nombre.into(),
            visible: false,
            mia: false,
        });
        if visible && !x.visible {
            x.visible = true;
            x.nombre = nombre.into();
        }
        x.mia |= mia && self.p.rol == Rol::Docente;
    }

    /// «categoria/grupo» como se dice. La categoría solo se añade si no es la suya.
    fn grupo(&self, valor: &str) -> Result<String, Error> {
        let (categoria, grupo) = valor.split_once('/').unwrap_or(("", valor));
        if categoria == self.p.categoria {
            return Ok(grupo.into());
        }
        let nombre: Option<String> = self
            .bd
            .query_row(
                "SELECT nombre FROM categorias WHERE id=?",
                [categoria],
                |r| r.get(0),
            )
            .optional()?;
        Ok(format!(
            "{grupo} ({})",
            nombre.as_deref().unwrap_or(categoria)
        ))
    }

    /// El nombre de un escritorio, un despliegue o una persona.
    fn texto(&self, sql: &str, id: &dyn rusqlite::ToSql) -> Result<String, Error> {
        Ok(self
            .bd
            .query_row(sql, [id], |r| r.get(0))
            .optional()?
            .unwrap_or_default())
    }

    fn reserva(&mut self, x: &reservas::Reserva) -> Result<String, Error> {
        let (categoria, titulo): (String, String) = self.bd.query_row(
            "SELECT categoria,titulo FROM reservas WHERE id=?",
            [x.id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        let visible = x.persona == self.p.id
            || self.p.alcanza(self.bd, x.persona)?
            || self.calendario && categoria == self.p.categoria;
        let mut mia = x.persona == self.p.id;
        let (clave, nombre, lleva) = if x.grupo {
            let lleva = self.p.lleva_grupo(self.bd, &x.objeto)?;
            mia |= lleva;
            (format!("g:{}", x.objeto), self.grupo(&x.objeto)?, lleva)
        } else {
            let nombre = self.texto("SELECT nombre FROM escritorios WHERE id=?", &x.objeto)?;
            let nombre = if nombre.is_empty() { titulo } else { nombre };
            (format!("e:{}", x.objeto), nombre, false)
        };
        self.apuntar(&clave, &nombre, visible || lleva, mia);
        Ok(clave)
    }
}

/// Las máquinas que un horario enciende, sin las de cuentas desactivadas ni las de otros servidores:
/// la cuenta es la de la memoria del principal.
pub(super) fn maquinas(
    bd: &Connection,
    ids: impl Iterator<Item = String>,
) -> Result<Vec<Maquina>, Error> {
    let mut consulta = bd.prepare(
        "SELECT e.id,e.dueno,e.ram FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND p.activa=1
         AND e.id NOT IN (SELECT escritorio FROM nodo_escritorios)",
    )?;
    let mut res = vec![];
    for id in ids {
        let x = consulta
            .query_row([id], |r| {
                Ok(Maquina {
                    id: r.get(0)?,
                    dueno: r.get(1)?,
                    ram: r.get(2)?,
                })
            })
            .optional()?;
        res.extend(x);
    }
    Ok(res)
}

fn programas(q: &mut Quien<'_>, dia: NaiveDate) -> Result<Vec<Programa>, Error> {
    let h = horarios_de(q.bd);
    let fallo = |_| "No se han podido leer los horarios.";
    let suyos: BTreeSet<i64> = h.lista(q.p).map_err(fallo)?.iter().map(|x| x.id).collect();
    let mut res = vec![];
    for x in h.activos().map_err(fallo)? {
        let horas = h.tramos(&x, dia).map_err(fallo)?;
        if horas.is_empty() {
            continue;
        }
        let ids = h.escritorios(&x).map_err(fallo)?.into_iter().map(|e| e.id);
        let visible = suyos.contains(&x.id);
        let (clave, nombre) = match x.ambito.as_str() {
            "grupo" => (format!("g:{}", x.objeto), q.grupo(&x.objeto)?),
            "despliegue" => (
                format!("d:{}", x.objeto),
                q.texto("SELECT nombre FROM despliegues WHERE id=?", &x.objeto)?,
            ),
            _ => (
                format!("e:{}", x.objeto),
                q.texto("SELECT nombre FROM escritorios WHERE id=?", &x.objeto)?,
            ),
        };
        let lleva = x.ambito == "grupo" && q.p.lleva_grupo(q.bd, &x.objeto)?;
        q.apuntar(&clave, &nombre, visible || lleva, visible);
        res.push(Programa {
            clave,
            horas,
            maquinas: maquinas(q.bd, ids)?,
        });
    }
    Ok(res)
}

/// El despliegue del grupo que más memoria pide: con varias máquinas por persona, todas.
/// De varios no se sabe cuál toca en esa clase, así que no se suman.
pub(super) fn del_despliegue(bd: &Connection, grupo: &str) -> Result<Vec<Maquina>, Error> {
    let sql = format!(
        "SELECT e.despliegue,e.id,e.dueno,e.ram FROM escritorios e JOIN despliegues d ON d.id=e.despliegue JOIN personas p ON p.id=e.dueno
        WHERE d.borrando=0 AND p.activa=1 AND p.rol='alumno' AND e.estado NOT IN('papelera','desechando')
        AND e.id NOT IN (SELECT escritorio FROM nodo_escritorios) AND {} ORDER BY e.despliegue,e.id",
        en_grupo("?", "p")
    );
    let mut consulta = bd.prepare(&sql)?;
    let mut por: BTreeMap<String, Vec<Maquina>> = BTreeMap::new();
    let mut filas = consulta.query([grupo])?;
    while let Some(r) = filas.next()? {
        por.entry(r.get(0)?).or_default().push(Maquina {
            id: r.get(1)?,
            dueno: r.get(2)?,
            ram: r.get(3)?,
        });
    }
    Ok(por
        .into_values()
        .max_by_key(|l| l.iter().map(|x| x.ram).sum::<i64>())
        .unwrap_or_default())
}

/// Los topes de grupo y de categoría que dejarían fuera parte de lo programado, solo de lo que puede ver.
fn topes(q: &Quien<'_>, encender: &[Maquina]) -> Result<BTreeSet<String>, Error> {
    let mut por: BTreeMap<(&str, String), (i64, i64)> = BTreeMap::new();
    for m in encender {
        let (categoria, grupo): (String, String) = q.bd.query_row(
            "SELECT categoria,grupo FROM personas WHERE id=?",
            [m.dueno],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        let mut sumar = |ambito, clave| {
            let x = por.entry((ambito, clave)).or_default();
            *x = (x.0 + 1, x.1 + m.ram);
        };
        if !grupo.is_empty() {
            sumar("limite-grupo", format!("{categoria}/{grupo}"));
        }
        sumar("limite-categoria", categoria);
    }
    let mut res = BTreeSet::new();
    for ((ambito, clave), (n, ram)) in por {
        let quien = if ambito == "limite-grupo" {
            if !q.p.lleva_grupo(q.bd, &clave)? {
                continue;
            }
            q.grupo(&clave)?
        } else {
            if !(q.p.rol == Rol::Admin || q.p.rol == Rol::Gestor && q.p.categoria == clave) {
                continue;
            }
            let nombre = q.texto("SELECT nombre FROM categorias WHERE id=?", &clave)?;
            format!(
                "La categoría «{}»",
                if nombre.is_empty() { &clave } else { &nombre }
            )
        };
        let lim = cuota_guardada(q.bd, ambito, &clave)?;
        if let Some(max) = lim["marcha"].as_i64()
            && n > max
        {
            res.insert(format!(
                "{quien} puede tener {max} en marcha a la vez y se iniciarían {n}."
            ));
        }
        if let Some(max) = lim["ram"].as_i64()
            && ram > max
        {
            res.insert(format!(
                "{quien} puede usar {} a la vez y se iniciarían {}.",
                encendido::gb(max),
                encendido::gb(ram)
            ));
        }
    }
    Ok(res)
}

fn tramo(
    q: &mut Quien<'_>,
    reservas: &mut [reservas::Reserva],
    programas: &[Programa],
    desde: i64,
    hasta: i64,
) -> Result<Tramo, Error> {
    let mut clases: BTreeMap<String, Gasto> = BTreeMap::new();
    let t = desde as f64;
    let mut activas: Vec<&mut reservas::Reserva> = reservas
        .iter_mut()
        .filter(|x| x.inicio <= t && x.fin > t)
        .collect();
    activas.sort_by_key(|x| x.grupo);
    let mut grupos = BTreeSet::new();
    for x in &activas {
        let clave = q.reserva(x)?;
        clases.entry(clave).or_default().reservado += x.unidades;
        if x.grupo {
            grupos.insert(x.objeto.clone());
        }
    }
    // Cada reserva se gasta de nuevo en cada tramo.
    for x in &mut activas {
        x.queda = x.unidades;
    }
    let mut vistas = BTreeSet::new();
    let mut encender = vec![];
    let mut programados = BTreeSet::new();
    for p in programas {
        if !p.horas.iter().any(|(a, b)| *a <= desde && desde < *b) {
            continue;
        }
        for m in &p.maquinas {
            if !vistas.insert(m.id.clone()) {
                continue;
            }
            programados.extend(grupos_de(q.bd, m.dueno)?);
            encender.push(m.clone());
            if !reservas::cubrir(q.bd, &m.id, m.dueno, m.ram, &mut activas)? {
                clases.entry(p.clave.clone()).or_default().programado += m.ram;
            }
        }
    }
    // Si un horario ya dice qué enciende ese grupo, no se supone nada más.
    for g in grupos.difference(&programados) {
        for m in del_despliegue(q.bd, g)? {
            if vistas.insert(m.id.clone())
                && !reservas::cubrir(q.bd, &m.id, m.dueno, m.ram, &mut activas)?
            {
                clases.entry(format!("g:{g}")).or_default().posible += m.ram;
            }
        }
    }
    clases.retain(|_, g| *g != Gasto::default());
    Ok(Tramo {
        desde,
        hasta,
        clases,
        topes: topes(q, &encender)?,
    })
}

fn hora(t: i64) -> Result<String, Error> {
    let d = Local
        .timestamp_opt(t, 0)
        .earliest()
        .ok_or("Fecha no válida.")?;
    Ok(d.format("%-H:%M").to_string())
}

fn lista(l: &[String]) -> String {
    match l {
        [] => String::new(),
        [x] => x.clone(),
        [antes @ .., x] => format!("{} y {x}", antes.join(", ")),
    }
}

/// «1.º A, 2.º B y otra clase».
fn nombres(t: &Tramo, clases: &BTreeMap<String, Clase>) -> (usize, String) {
    let (mut l, mut ocultas) = (vec![], 0);
    for clave in t.clases.keys() {
        match clases.get(clave) {
            Some(x) if x.visible => l.push(x.nombre.clone()),
            _ => ocultas += 1,
        }
    }
    l.sort();
    let visibles = l.len();
    match ocultas {
        0 => {}
        1 if visibles > 0 => l.push("otra clase".into()),
        1 => l.push("una clase".into()),
        n if visibles > 0 => l.push(format!("otras {n} clases")),
        n => l.push(format!("{n} clases")),
    }
    (visibles + ocultas, lista(&l))
}

fn resumen(
    tramos: &[Tramo],
    clases: &BTreeMap<String, Clase>,
    cap: i64,
    cuando: &str,
) -> Result<String, Error> {
    let para = cuando.to_lowercase();
    let peor = ["no", "quiza"]
        .iter()
        .find_map(|c| tramos.iter().find(|t| t.cabe(cap) == *c));
    let a_las = |t: i64| -> Result<String, Error> {
        let h = hora(t)?;
        Ok(format!(
            "a {} {h}",
            if h.starts_with("1:") { "la" } else { "las" }
        ))
    };
    Ok(if let Some(t) = peor {
        let (n, quienes) = nombres(t, clases);
        let falta = encendido::gb(t.falta(cap));
        let cuando = format!("{cuando} {}", a_las(t.desde)?);
        if t.cabe(cap) == "no" {
            let verbo = if n == 1 { "cabe" } else { "caben" };
            format!("{cuando} no {verbo} {quienes}: faltan {falta}.")
        } else {
            let verbo = if n == 1 { "quepa" } else { "quepan" };
            format!(
                "{cuando} puede que no {verbo} {quienes}: si se encienden todos los escritorios, faltan {falta}."
            )
        }
    } else if let Some(t) = tramos.iter().rev().max_by_key(|t| t.total()) {
        format!(
            "{cuando} cabe todo. Como mucho se usarán {} de {}, {}.",
            encendido::gb(t.total()),
            encendido::gb(cap),
            a_las(t.desde)?
        )
    } else {
        format!("Para {para} no hay nada reservado ni programado.")
    })
}

fn cabe(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, p) = (c.bd, c.persona);
    let hoy = Local
        .timestamp_opt(c.ahora as i64, 0)
        .earliest()
        .ok_or_else(|| "Fecha no válida.".to_owned())?
        .date_naive();
    let manana = hoy + Days::new(1);
    let pedido = parametros(c.uri).and_then(|q| q.get("dia").cloned());
    let dia = match pedido.as_deref() {
        None | Some("") => manana,
        Some(t) => match NaiveDate::parse_from_str(t, "%Y-%m-%d") {
            Ok(d) if t.len() == 10 && d >= hoy && d <= hoy + Days::new(366) => d,
            _ => return mal("Elige un día entre hoy y dentro de un año."),
        },
    };
    let medianoche = |d: NaiveDate| {
        d.and_hms_opt(0, 0, 0)
            .and_then(pupitre::horarios::instante)
            .ok_or_else(|| "Fecha no válida.".to_owned())
    };
    let (d0, d1) = (medianoche(dia)?, medianoche(dia + Days::new(1))?);
    let cuando = if dia == hoy {
        "Hoy".to_owned()
    } else if dia == manana {
        "Mañana".to_owned()
    } else {
        let t = reservas::dia_hora(d0 as f64 + 43200.)?;
        format!("El {}", t.split(" a las ").next().unwrap_or_default())
    };
    let cap = encendido::memoria()?;
    let mut q = Quien {
        bd,
        p,
        calendario: recursos::buscar(bd, "memoria", Some(p)).is_ok(),
        clases: BTreeMap::new(),
    };
    let mut reservas = reservas::leer(bd, "memoria", d0 as f64, d1 as f64)?;
    let programas = programas(&mut q, dia)?;
    // Solo puede cambiar donde empieza o acaba algo.
    let mut cortes = BTreeSet::from([d0, d1]);
    let horas = programas.iter().flat_map(|p| p.horas.iter().copied());
    for (a, b) in reservas
        .iter()
        .map(|x| (x.inicio as i64, x.fin as i64))
        .chain(horas)
    {
        cortes.extend([a.clamp(d0, d1), b.clamp(d0, d1)]);
    }
    let cortes: Vec<i64> = cortes.into_iter().collect();
    let mut tramos: Vec<Tramo> = vec![];
    for par in cortes.windows(2) {
        let t = tramo(&mut q, &mut reservas, &programas, par[0], par[1])?;
        if t.clases.is_empty() {
            continue;
        }
        match tramos.last_mut() {
            Some(a) if a.hasta == t.desde && a.clases == t.clases && a.topes == t.topes => {
                a.hasta = t.hasta
            }
            _ => tramos.push(t),
        }
    }
    let resumen = resumen(&tramos, &q.clases, cap, &cuando)?;
    let topes: BTreeSet<&String> = tramos.iter().flat_map(|t| &t.topes).collect();
    let lista: Vec<Value> = tramos
        .iter()
        .map(|t| {
            let mut clases = vec![];
            let mut otras = vec![];
            for (clave, g) in &t.clases {
                let ficha =
                    json!({"reservado":g.reservado,"programado":g.programado,"posible":g.posible});
                match q.clases.get(clave) {
                    Some(x) if x.visible => {
                        let mut y = ficha;
                        y["nombre"] = x.nombre.clone().into();
                        y["mia"] = x.mia.into();
                        clases.push(y);
                    }
                    _ => otras.push(ficha),
                }
            }
            clases.sort_by_key(|x| x["nombre"].as_str().unwrap_or_default().to_owned());
            // Ni el orden de las que no se ven dice cuál es cuál.
            otras.sort_by_key(Value::to_string);
            json!({"desde":t.desde,"hasta":t.hasta,"cabe":t.cabe(cap),"falta":t.falta(cap),
                "seguro":t.seguro(),"total":t.total(),"clases":clases,"otras":otras})
        })
        .collect();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"dia":dia.to_string(),"manana":dia==manana,"capacidad":cap,"resumen":resumen,"tramos":lista,"topes":topes}),
        None,
    ))
}
