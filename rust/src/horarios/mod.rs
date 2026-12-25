//! Horas locales del servidor. Se guarda la fecha de cada orden antes de enviarla.
use crate::permisos::{Persona, Rol, en_grupo, grupos_de};
use chrono::{Datelike, Local, NaiveDate, NaiveDateTime, NaiveTime, TimeDelta, TimeZone};
use rusqlite::{
    Connection, OptionalExtension, Row, params, params_from_iter, types::Value as Dato,
};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use std::time::{Duration, Instant};
use unicode_general_category::{GeneralCategory, get_general_category};

mod ordenes;
pub use ordenes::{Orden, Servicio, ventana};
#[cfg(test)]
mod pruebas;

pub const ESQUEMA:&str="
CREATE TABLE IF NOT EXISTS horarios(
  id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, persona INTEGER NOT NULL, ambito TEXT NOT NULL, objeto TEXT NOT NULL,
  dias TEXT NOT NULL, encender TEXT NOT NULL DEFAULT '', apagar TEXT NOT NULL DEFAULT '', activo INTEGER NOT NULL DEFAULT 1, saltar TEXT NOT NULL DEFAULT '',
  hecho_encender TEXT NOT NULL DEFAULT '', hecho_apagar TEXT NOT NULL DEFAULT '', resultado TEXT NOT NULL DEFAULT '', creado REAL NOT NULL);
";

#[derive(Debug)]
pub enum Error {
    Problema(String, u16),
    Base(rusqlite::Error),
    Datos(serde_json::Error),
}
impl From<rusqlite::Error> for Error {
    fn from(e: rusqlite::Error) -> Self {
        Self::Base(e)
    }
}
impl From<serde_json::Error> for Error {
    fn from(e: serde_json::Error) -> Self {
        Self::Datos(e)
    }
}
type Resultado<T> = Result<T, Error>;
fn problema(texto: &str) -> Error {
    Error::Problema(texto.into(), 400)
}
fn falta(texto: &str) -> Error {
    Error::Problema(texto.into(), 404)
}

#[derive(Debug, Clone)]
pub struct Horario {
    pub id: i64,
    pub nombre: String,
    pub persona: i64,
    pub ambito: String,
    pub objeto: String,
    pub dias: String,
    pub encender: String,
    pub apagar: String,
    pub activo: bool,
    pub saltar: String,
    pub hecho_encender: String,
    pub hecho_apagar: String,
    pub resultado: String,
}
fn horario(f: &Row) -> rusqlite::Result<Horario> {
    Ok(Horario {
        id: f.get("id")?,
        nombre: f.get("nombre")?,
        persona: f.get("persona")?,
        ambito: f.get("ambito")?,
        objeto: f.get("objeto")?,
        dias: f.get("dias")?,
        encender: f.get("encender")?,
        apagar: f.get("apagar")?,
        activo: f.get("activo")?,
        saltar: f.get("saltar")?,
        hecho_encender: f.get("hecho_encender")?,
        hecho_apagar: f.get("hecho_apagar")?,
        resultado: f.get("resultado")?,
    })
}
#[derive(Debug)]
pub struct Escritorio {
    pub id: String,
    pub dueno: i64,
    pub dueno_nombre: String,
    pub estado: String,
}
fn escritorio(f: &Row) -> rusqlite::Result<Escritorio> {
    Ok(Escritorio {
        id: f.get(0)?,
        dueno: f.get(1)?,
        dueno_nombre: f.get(2)?,
        estado: f.get(3)?,
    })
}

fn persona(f: &Row) -> rusqlite::Result<(Persona, String)> {
    let rol = match f.get::<_, String>("rol")?.as_str() {
        "admin" => Rol::Admin,
        "gestor" => Rol::Gestor,
        "docente" => Rol::Docente,
        "alumno" => Rol::Alumno,
        _ => return Err(rusqlite::Error::InvalidQuery),
    };
    Ok((
        Persona {
            id: f.get("id")?,
            categoria: f.get("categoria")?,
            rol,
        },
        f.get("nombre")?,
    ))
}

pub type Insistir = BTreeMap<(String, Orden), Instant>;
pub struct Horarios<'a> {
    bd: &'a Connection,
    pub alcance: fn(&Persona) -> (String, Vec<Dato>),
    /// Lo que estaba ocupado a su hora, y hasta cuándo se vuelve a intentar.
    pub insistir: Insistir,
    /// Horarios cuyo inicio lleva otro (por tandas): aquí solo se paran.
    pub aparte: BTreeSet<i64>,
}
impl<'a> Horarios<'a> {
    pub fn nuevo(bd: &'a Connection) -> Self {
        Self {
            bd,
            alcance: |p| p.alcance("p"),
            insistir: BTreeMap::new(),
            aparte: BTreeSet::new(),
        }
    }
    fn lleva(&self, p: &Persona, g: &str) -> Resultado<bool> {
        Ok(p.lleva_grupo(self.bd, g)?
            && self
                .bd
                .prepare(&format!(
                    "SELECT 1 FROM personas p WHERE {}",
                    en_grupo("?", "p")
                ))?
                .exists([g])?)
    }
    fn hay_despliegues(&self) -> Resultado<bool> {
        Ok(self
            .bd
            .prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='despliegues'")?
            .exists([])?)
    }
    fn lleva_despliegue(&self, p: &Persona, id: &str) -> Resultado<bool> {
        if !p.al_menos(Rol::Docente) || !self.hay_despliegues()? {
            return Ok(false);
        }
        let Some((dueno, categoria)) = self
            .bd
            .query_row(
                "SELECT dueno,categoria FROM despliegues WHERE id=?",
                [id],
                |r| Ok((r.get::<_, Option<i64>>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?
        else {
            return Ok(false);
        };
        Ok(p.rol == Rol::Admin
            || p.rol == Rol::Gestor && p.categoria == categoria
            || dueno == Some(p.id)
            || self
                .bd
                .prepare("SELECT 1 FROM codocentes WHERE despliegue=? AND persona=?")?
                .exists(params![id, p.id])?)
    }
    fn gobierna(&self, p: &Persona, x: &Horario) -> Resultado<bool> {
        Ok(p.alcanza(self.bd, x.persona)?
            || x.ambito == "grupo" && self.lleva(p, &x.objeto)?
            || x.ambito == "despliegue" && self.lleva_despliegue(p, &x.objeto)?)
    }
    pub fn ver(&self, p: &Persona, id: i64) -> Resultado<Horario> {
        if let Some(x) = self
            .bd
            .query_row("SELECT * FROM horarios WHERE id=?", [id], horario)
            .optional()?
            && self.gobierna(p, &x)?
        {
            return Ok(x);
        }
        Err(falta("Ese horario no existe."))
    }
    pub fn lista(&self, p: &Persona) -> Resultado<Vec<Horario>> {
        let mut consulta = self
            .bd
            .prepare("SELECT * FROM horarios ORDER BY nombre,id")?;
        let mut res = vec![];
        for x in consulta.query_map([], horario)? {
            let x = x?;
            if self.gobierna(p, &x)? {
                res.push(x)
            }
        }
        Ok(res)
    }
    pub fn poner(
        &self,
        p: &Persona,
        d: &Value,
        id: Option<i64>,
        hoy: NaiveDateTime,
    ) -> Resultado<i64> {
        if let Some(i) = id {
            self.ver(p, i)?;
        }
        let nombre = nombre(&d["nombre"])?;
        let ambito = d["ambito"].as_str().unwrap_or_default();
        let objeto = d["objeto"].as_str().unwrap_or_default();
        match ambito {
            "grupo" => {
                if !self.lleva(p, objeto)? {
                    return Err(problema("Elige uno de tus grupos."));
                }
            }
            "despliegue" => {
                if !d["objeto"].is_string() || !self.lleva_despliegue(p, objeto)? {
                    return Err(falta("Ese despliegue no existe."));
                }
            }
            "escritorio" => {
                let dueno = self
                    .bd
                    .query_row("SELECT dueno FROM escritorios WHERE id=?", [objeto], |r| {
                        r.get(0)
                    })
                    .optional()?;
                if dueno.is_none() || !p.alcanza(self.bd, dueno.unwrap_or_default())? {
                    return Err(falta("Ese escritorio no existe."));
                }
            }
            _ => return Err(problema("Elige un grupo o un escritorio.")),
        }
        let sin_dias = || problema("Marca al menos un día.");
        let mut dias = BTreeSet::new();
        for dia in d["dias"].as_array().ok_or_else(sin_dias)? {
            let n = dia.as_u64().filter(|n| *n <= 6).ok_or_else(sin_dias)?;
            dias.insert(char::from(b'0' + n as u8));
        }
        if dias.is_empty() {
            return Err(sin_dias());
        }
        let dias: String = dias.into_iter().collect();
        let a = hora(&d["encender"])?;
        let b = hora(&d["apagar"])?;
        if a.is_empty() && b.is_empty() {
            return Err(horas_invalidas());
        }
        if a == b {
            return Err(problema("Las dos horas no pueden ser iguales."));
        }
        let activo = d["activo"] != false;
        let hecho = |h: &str| -> Resultado<String> {
            if h.is_empty() {
                Ok(String::new())
            } else {
                Ok(ultima(hoy, h)?.date().to_string())
            }
        };
        let (inicio, fin) = (hecho(a)?, hecho(b)?);
        if let Some(i) = id {
            self.bd.execute("UPDATE horarios SET nombre=?,ambito=?,objeto=?,dias=?,encender=?,apagar=?,activo=?,hecho_encender=?,hecho_apagar=? WHERE id=?",
                params![nombre,ambito,objeto,dias,a,b,activo,inicio,fin,i])?;
            Ok(i)
        } else {
            Ok(self.bd.prepare("INSERT INTO horarios(nombre,ambito,objeto,dias,encender,apagar,activo,hecho_encender,hecho_apagar,persona,creado) VALUES(?,?,?,?,?,?,?,?,?,?,?)")?
                .insert(params![nombre,ambito,objeto,dias,a,b,activo,inicio,fin,p.id,ahora()])?)
        }
    }

    pub fn responsable(&self, x: &Horario) -> Resultado<Option<(Persona, String)>> {
        Ok(self
            .bd
            .query_row("SELECT * FROM personas WHERE id=?", [x.persona], persona)
            .optional()?)
    }
    fn grupos(&self, x: &Horario) -> Resultado<(BTreeSet<String>, BTreeSet<String>)> {
        let (mut propios, mut ajenos) = (BTreeSet::new(), BTreeSet::new());
        if self.hay_despliegues()? {
            let responsable = self.responsable(x)?;
            let dueno = self
                .bd
                .query_row(
                    "SELECT p.* FROM personas p JOIN despliegues d ON d.dueno=p.id WHERE d.id=?",
                    [&x.objeto],
                    persona,
                )
                .optional()?;
            let mut consulta = self
                .bd
                .prepare("SELECT valor FROM despliegue_para WHERE despliegue=? AND con='grupo'")?;
            for g in consulta.query_map([&x.objeto], |r| r.get::<_, String>(0))? {
                let g = g?;
                let mut lleva = false;
                for (p, _) in [&responsable, &dueno].into_iter().flatten() {
                    if p.lleva_grupo(self.bd, &g)? {
                        lleva = true;
                        break;
                    }
                }
                if lleva {
                    propios.insert(g);
                } else {
                    ajenos.insert(g);
                }
            }
        }
        Ok((propios, ajenos))
    }
    pub fn escritorios(&self, x: &Horario) -> Resultado<Vec<Escritorio>> {
        let (donde, mut args) = match x.ambito.as_str() {
            "escritorio" => ("e.id=?".to_owned(), vec![]),
            "despliegue" => {
                if !self.hay_despliegues()? {
                    return Ok(vec![]);
                }
                ("e.despliegue=?".to_owned(), vec![])
            }
            _ => {
                let Some((p, _)) = self.responsable(x)? else {
                    return Ok(vec![]);
                };
                let (donde, args) = (self.alcance)(&p);
                (
                    format!("p.rol='alumno' AND {} AND ({donde})", en_grupo("?", "p")),
                    args,
                )
            }
        };
        args.insert(0, x.objeto.clone().into());
        let mut consulta=self.bd.prepare(&format!("SELECT e.id,e.dueno,p.nombre,e.estado FROM escritorios e JOIN personas p ON p.id=e.dueno
            WHERE {donde} AND e.estado NOT IN('papelera','desechando') ORDER BY p.nombre"))?;
        let (propios, ajenos) = if x.ambito == "despliegue" {
            self.grupos(x)?
        } else {
            Default::default()
        };
        let mut res = vec![];
        for e in consulta.query_map(params_from_iter(args), escritorio)? {
            let e = e?;
            if !ajenos.is_empty() {
                let g = grupos_de(self.bd, e.dueno)?;
                if !g.is_disjoint(&ajenos) && g.is_disjoint(&propios) {
                    continue;
                }
            }
            res.push(e)
        }
        Ok(res)
    }
    pub fn pausa(&self, x: &Horario) -> Resultado<String> {
        let Some((p, nombre)) = self.responsable(x)? else {
            return Ok("No tiene responsable.".into());
        };
        let motivo = match x.ambito.as_str() {
            "grupo" => {
                if p.lleva_grupo(self.bd, &x.objeto)? {
                    return Ok(String::new());
                }
                x.objeto.split_once('/').map_or("", |(_, grupo)| grupo)
            }
            "despliegue" => {
                let (propios, ajenos) = self.grupos(x)?;
                if self.lleva_despliegue(&p, &x.objeto)?
                    && (!propios.is_empty() || ajenos.is_empty())
                {
                    return Ok(String::new());
                }
                "ese despliegue"
            }
            _ => {
                let (donde, mut args) = (self.alcance)(&p);
                args.insert(0, x.objeto.clone().into());
                if self.bd.prepare(&format!("SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND ({donde})"))?.exists(params_from_iter(args))? {return Ok(String::new())}
                "ese escritorio"
            }
        };
        Ok(format!("{nombre} ya no lleva {motivo}."))
    }
    pub fn pasar_a(&self, p: &Persona, id: i64, nuevo: &Value) -> Resultado<(Persona, String)> {
        let mut x = self.ver(p, id)?;
        let invalido = || problema("Elige a una persona docente de tu categoría.");
        let i = nuevo.as_i64().ok_or_else(invalido)?;
        let q = self
            .bd
            .query_row(
                "SELECT * FROM personas WHERE id=? AND rol<>'alumno' AND activa=1",
                [i],
                persona,
            )
            .optional()?
            .ok_or_else(invalido)?;
        if !p.alcanza(self.bd, i)? {
            return Err(invalido());
        }
        x.persona = i;
        if !self.pausa(&x)?.is_empty() {
            return Err(Error::Problema(
                format!(
                    "{} no lleva eso. Asígnale antes el grupo o el despliegue.",
                    q.1
                ),
                409,
            ));
        }
        self.bd
            .execute("UPDATE horarios SET persona=? WHERE id=?", params![i, id])?;
        Ok(q)
    }
    pub fn heredar(&self, ambito: &str, objeto: &str, de: i64, a: i64) -> Resultado<()> {
        self.bd.execute(
            "UPDATE horarios SET persona=? WHERE ambito=? AND objeto=? AND persona=?",
            params![a, ambito, objeto, de],
        )?;
        Ok(())
    }
    pub fn limpiar(&self) -> Resultado<()> {
        self.bd.execute("DELETE FROM horarios WHERE NOT EXISTS(SELECT 1 FROM personas p WHERE p.id=horarios.persona) OR ambito='escritorio' AND objeto NOT IN(SELECT id FROM escritorios)",[])?;
        if self.hay_despliegues()? {
            self.bd.execute("DELETE FROM horarios WHERE ambito='despliegue' AND objeto NOT IN(SELECT id FROM despliegues)",[])?;
        }
        Ok(())
    }
    pub fn festivos(&self) -> Resultado<Vec<String>> {
        let valor: Option<String> = self
            .bd
            .query_row(
                "SELECT valor FROM ajustes WHERE clave='festivos'",
                [],
                |r| r.get(0),
            )
            .optional()?;
        Ok(match valor {
            Some(v) => serde_json::from_str(&v)?,
            None => vec![],
        })
    }
    pub fn poner_festivos(&self, fechas: &Value) -> Resultado<()> {
        let lista = fechas
            .as_array()
            .filter(|l| l.len() <= 200)
            .ok_or_else(|| problema("Revisa las fechas."))?;
        let mut dias = BTreeSet::new();
        for f in lista {
            let dia = f
                .as_str()
                .and_then(fecha)
                .ok_or_else(|| problema("Escribe cada fecha como 2026-12-24."))?;
            dias.insert(dia.to_string());
        }
        self.bd.execute("INSERT INTO ajustes VALUES('festivos',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",[serde_json::to_string(&dias)?])?;
        Ok(())
    }
}

/// Como `datetime.timestamp()`: de una hora repetida vale la primera, y una que se salta
/// se cuenta con el desfase anterior. En la repetida, chrono no garantiza el orden de las dos.
pub fn instante(d: NaiveDateTime) -> Option<i64> {
    let primera = |d: NaiveDateTime| {
        let t = d.and_local_timezone(Local);
        Some(t.earliest()?.timestamp().min(t.latest()?.timestamp()))
    };
    let salto = TimeDelta::hours(3);
    primera(d).or_else(|| Some(primera(d.checked_sub_signed(salto)?)? + salto.num_seconds()))
}

fn ahora() -> f64 {
    Local::now().timestamp_micros() as f64 / 1e6
}

fn nombre(d: &Value) -> Resultado<String> {
    use GeneralCategory::*;
    let t = d.as_str().ok_or_else(|| problema("Falta el nombre."))?;
    let t = t
        .split(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c))
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if t.is_empty()
        || t.chars().count() > 40
        || t.chars().any(|c| {
            matches!(
                get_general_category(c),
                Control | Format | Unassigned | PrivateUse | Surrogate
            )
        })
    {
        return Err(problema("Revisa el nombre: entre 1 y 40 caracteres."));
    }
    Ok(t)
}

fn fecha(s: &str) -> Option<NaiveDate> {
    let formato = match s.len() {
        10 if s.as_bytes().get(5) == Some(&b'W') => "%G-W%V-%u",
        10 => "%Y-%m-%d",
        8 if s.as_bytes().get(4) == Some(&b'W') => "%GW%V%u",
        8 if s.as_bytes().get(5) == Some(&b'W') => "%G-W%V",
        8 => "%Y%m%d",
        7 => "%GW%V",
        _ => return None,
    };
    let dia = if formato.ends_with("%V") {
        NaiveDate::parse_from_str(&format!("{s}-1"), &format!("{formato}-%u")).ok()?
    } else {
        NaiveDate::parse_from_str(s, formato).ok()?
    };
    (dia.year() > 0 && dia.year() <= 9999 && dia.format(formato).to_string() == s).then_some(dia)
}

fn horas_invalidas() -> Error {
    problema("Pon la hora de inicio, la de parada o las dos.")
}
fn hora(v: &Value) -> Resultado<&str> {
    if v.is_null()
        || v == false
        || v.as_f64() == Some(0.)
        || v.as_array().is_some_and(Vec::is_empty)
        || v.as_object().is_some_and(|o| o.is_empty())
    {
        return Ok("");
    }
    let h = v.as_str().ok_or_else(horas_invalidas)?;
    if !h.is_empty() {
        reloj(h)?;
    }
    Ok(h)
}
fn reloj(h: &str) -> Resultado<NaiveTime> {
    // La referencia admite un dígito decimal de otro alfabeto en las unidades.
    let mut cifras = h.chars();
    let (Some(a @ '0'..='2'), Some(b), Some(':'), Some(c @ '0'..='5'), Some(d), None) = (
        cifras.next(),
        cifras.next(),
        cifras.next(),
        cifras.next(),
        cifras.next(),
        cifras.next(),
    ) else {
        return Err(horas_invalidas());
    };
    if a == '2' && !matches!(b, '0'..='3') {
        return Err(horas_invalidas());
    }
    fn unidad(c: char) -> Resultado<u32> {
        if get_general_category(c) != GeneralCategory::DecimalNumber {
            return Err(horas_invalidas());
        }
        let mut n = 0;
        while char::from_u32(c as u32 - n - 1)
            .is_some_and(|v| get_general_category(v) == GeneralCategory::DecimalNumber)
        {
            n += 1;
        }
        Ok(n % 10)
    }
    NaiveTime::from_hms_opt(
        (a as u32 - 48) * 10 + unidad(b)?,
        (c as u32 - 48) * 10 + unidad(d)?,
        0,
    )
    .ok_or_else(horas_invalidas)
}
fn ultima(hoy: NaiveDateTime, h: &str) -> Resultado<NaiveDateTime> {
    let t = hoy.date().and_time(reloj(h)?);
    if t <= hoy {
        Ok(t)
    } else {
        t.checked_sub_signed(TimeDelta::days(1))
            .ok_or_else(horas_invalidas)
    }
}
