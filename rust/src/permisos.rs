//! Alcance de las cuentas y uso de recursos compartidos.
use rusqlite::{Connection, params, params_from_iter, types::Value as Dato};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeSet;

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "lowercase")]
pub enum Rol {
    Alumno,
    Docente,
    Gestor,
    Admin,
}

impl Rol {
    pub fn nombre(self) -> &'static str {
        match self {
            Self::Alumno => "alumno",
            Self::Docente => "docente",
            Self::Gestor => "gestor",
            Self::Admin => "admin",
        }
    }
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub struct Persona {
    pub id: i64,
    pub rol: Rol,
    pub categoria: String,
}

impl Persona {
    pub fn al_menos(&self, rol: Rol) -> bool {
        self.rol >= rol
    }

    pub fn alcance(&self, alias: &'static str) -> (String, Vec<Dato>) {
        let id = Dato::Integer(self.id);
        let categoria = Dato::Text(self.categoria.clone());
        match self.rol {
            Rol::Admin => ("1".to_owned(), vec![]),
            Rol::Gestor => (
                format!("({alias}.categoria=? AND ({alias}.rol<>'admin' OR {alias}.id=?))"),
                vec![categoria, id],
            ),
            Rol::Docente => (
                format!(
                    "({alias}.id=? OR ({alias}.rol='alumno' AND {alias}.categoria=? AND {alias}.grupo IN (SELECT grupo FROM docencia WHERE persona=?)))"
                ),
                vec![id.clone(), categoria, id],
            ),
            Rol::Alumno => (format!("{alias}.id=?"), vec![id]),
        }
    }

    pub fn alcanza(&self, bd: &Connection, otra: i64) -> rusqlite::Result<bool> {
        let (donde, mut args) = self.alcance("p");
        args.insert(0, otra.into());
        bd.prepare(&format!(
            "SELECT 1 FROM personas p WHERE p.id=? AND {donde}"
        ))?
        .exists(params_from_iter(args))
    }

    pub fn manda_sobre(&self, bd: &Connection, otra: &Persona) -> rusqlite::Result<bool> {
        Ok(self.id != otra.id
            && self.alcanza(bd, otra.id)?
            && (self.rol == Rol::Admin || self.rol > otra.rol))
    }

    pub fn lleva_grupo(&self, bd: &Connection, valor: &str) -> rusqlite::Result<bool> {
        let Some((categoria, grupo)) = valor.split_once('/') else {
            return Ok(false);
        };
        if grupo.is_empty()
            || self.rol == Rol::Alumno
            || (self.rol != Rol::Admin && categoria != self.categoria)
        {
            return Ok(false);
        }
        Ok(self.rol != Rol::Docente
            || bd
                .prepare("SELECT 1 FROM docencia WHERE persona=? AND grupo=?")?
                .exists(params![self.id, grupo])?)
    }

    pub fn grupos_que_lleva(&self, bd: &Connection) -> rusqlite::Result<Vec<Grupo>> {
        let mut consulta=bd.prepare("SELECT p.categoria,p.grupo,p.id FROM personas p WHERE p.rol='alumno' AND p.grupo<>''
            UNION SELECT p.categoria,s.grupo,p.id FROM secundarios s JOIN personas p ON p.id=s.persona WHERE p.rol='alumno' ORDER BY 1,2,3")?;
        let mut filas = consulta.query([])?;
        let mut grupos: Vec<Grupo> = Vec::new();
        while let Some(f) = filas.next()? {
            let categoria: String = f.get(0)?;
            let nombre: String = f.get(1)?;
            let clave = format!("{categoria}/{nombre}");
            if let Some(g) = grupos.last_mut()
                && g.clave == clave
            {
                g.alumnado.push(f.get(2)?);
            } else if self.lleva_grupo(bd, &clave)? {
                grupos.push(Grupo {
                    clave,
                    nombre,
                    categoria,
                    alumnado: vec![f.get(2)?],
                });
            }
        }
        Ok(grupos)
    }

    pub fn accesible(
        &self,
        bd: &Connection,
        tipo: &str,
        objeto: &str,
        dueno: Option<i64>,
    ) -> rusqlite::Result<bool> {
        if self.rol == Rol::Admin || dueno == Some(self.id) {
            return Ok(true);
        }
        bd.prepare(&format!(
            "SELECT 1 FROM compartido WHERE {} AND objeto=?6",
            compartido_con_ella()
        ))?
        .exists(params![
            tipo,
            self.rol.nombre(),
            self.categoria,
            self.id,
            self.id.to_string(),
            objeto
        ])
    }

    /// Todo lo de ese tipo que se ha compartido con ella. No cuenta lo suyo ni lo que ve administración.
    pub fn compartidos(&self, bd: &Connection, tipo: &str) -> rusqlite::Result<BTreeSet<String>> {
        bd.prepare(&format!(
            "SELECT objeto FROM compartido WHERE {}",
            compartido_con_ella()
        ))?
        .query_map(
            params![
                tipo,
                self.rol.nombre(),
                self.categoria,
                self.id,
                self.id.to_string()
            ],
            |f| f.get(0),
        )?
        .collect()
    }
}

#[derive(Debug, Serialize, PartialEq)]
pub struct Grupo {
    pub clave: String,
    pub nombre: String,
    pub categoria: String,
    pub alumnado: Vec<i64>,
}

/// Compartido del tipo ?1 con quien tiene el rol ?2, la categoría ?3 y el número ?4, que en texto es ?5.
fn compartido_con_ella() -> String {
    let grupo = en_grupo("valor", "p");
    format!(
        "tipo=?1 AND (con='todos' OR con='rol' AND valor=?2 OR con='categoria' AND valor=?3
        OR con='grupo' AND EXISTS(SELECT 1 FROM personas p WHERE p.id=?4 AND {grupo}) OR con='persona' AND valor=?5)"
    )
}

// Los fragmentos SQL solo proceden del código. Los datos se pasan aparte.
pub fn en_grupo(valor: &'static str, alias: &'static str) -> String {
    format!(
        "{valor} IN (SELECT {alias}.categoria||'/'||{alias}.grupo WHERE {alias}.grupo<>'' UNION ALL SELECT {alias}.categoria||'/'||sg.grupo FROM secundarios sg WHERE sg.persona={alias}.id)"
    )
}

pub fn grupos_de(bd: &Connection, id: i64) -> rusqlite::Result<BTreeSet<String>> {
    bd.prepare("SELECT categoria||'/'||grupo FROM personas WHERE id=? AND grupo<>'' UNION
        SELECT p.categoria||'/'||s.grupo FROM secundarios s JOIN personas p ON p.id=s.persona WHERE p.id=?")?
        .query_map([id,id],|f|f.get(0))?.collect()
}

#[derive(Debug, Serialize, PartialEq, Eq, PartialOrd, Ord)]
pub struct Destino {
    pub con: String,
    pub valor: String,
}

pub fn compartido_con(bd: &Connection, tipo: &str, objeto: &str) -> rusqlite::Result<Vec<Destino>> {
    bd.prepare("SELECT con,valor FROM compartido WHERE tipo=? AND objeto=? ORDER BY con,valor")?
        .query_map([tipo, objeto], |f| {
            Ok(Destino {
                con: f.get(0)?,
                valor: f.get(1)?,
            })
        })?
        .collect()
}

#[derive(Debug)]
pub enum Error {
    Problema(&'static str, u16),
    Base(rusqlite::Error),
}
impl From<rusqlite::Error> for Error {
    fn from(e: rusqlite::Error) -> Self {
        Self::Base(e)
    }
}

const REVISA: Error = Error::Problema("Revisa con quién se comparte.", 400);

/// Como `str(x.get(clave, ""))` en Python.
pub fn valor(v: Option<&Value>) -> String {
    match v {
        None => String::new(),
        Some(Value::String(s)) => s.clone(),
        Some(Value::Null) => "None".into(),
        Some(Value::Bool(true)) => "True".into(),
        Some(Value::Bool(false)) => "False".into(),
        Some(x) => x.to_string(),
    }
}

pub fn compartir(
    bd: &mut Connection,
    p: &Persona,
    tipo: &str,
    objeto: &str,
    lista: &Value,
) -> Result<(), Error> {
    let cambio = bd.savepoint()?;
    sustituir(&cambio, p, tipo, objeto, lista)?;
    cambio.commit()?;
    Ok(())
}

pub fn compartir_en(
    cambio: &rusqlite::Transaction<'_>,
    p: &Persona,
    tipo: &str,
    objeto: &str,
    lista: &Value,
) -> Result<(), Error> {
    sustituir(cambio, p, tipo, objeto, lista)
}

fn sustituir(
    cambio: &Connection,
    p: &Persona,
    tipo: &str,
    objeto: &str,
    lista: &Value,
) -> Result<(), Error> {
    let lista = lista.as_array().filter(|l| l.len() <= 500).ok_or(REVISA)?;
    let ya = compartido_con(cambio, tipo, objeto)?;
    let mut filas = BTreeSet::new();
    for x in lista {
        let con = x.get("con").and_then(Value::as_str).ok_or(REVISA)?;
        if !matches!(con, "todos" | "rol" | "categoria" | "grupo" | "persona") {
            return Err(REVISA);
        }
        let d = Destino {
            con: con.to_owned(),
            valor: valor(x.get("valor")),
        };
        // Se puede conservar un permiso anterior otorgado por administración.
        if p.rol != Rol::Admin && !ya.contains(&d) {
            let propio = match con {
                "categoria" => d.valor == p.categoria,
                "grupo" => d.valor.starts_with(&format!("{}/", p.categoria)),
                "persona" if d.valor.bytes().all(|b| b.is_ascii_digit()) => {
                    if let Ok(id) = d.valor.parse::<i64>() {
                        cambio
                            .prepare("SELECT 1 FROM personas WHERE id=? AND categoria=?")?
                            .exists(params![id, p.categoria])?
                    } else {
                        false
                    }
                }
                _ => false,
            };
            if !propio {
                return Err(Error::Problema(
                    "Solo puedes compartir dentro de tu categoría.",
                    403,
                ));
            }
        }
        filas.insert(d);
    }
    cambio.execute(
        "DELETE FROM compartido WHERE tipo=? AND objeto=?",
        [tipo, objeto],
    )?;
    for d in filas {
        cambio.execute(
            "INSERT INTO compartido VALUES(?,?,?,?)",
            params![tipo, objeto, d.con, d.valor],
        )?;
    }
    Ok(())
}

pub fn dejar_de_compartir(
    bd: &Connection,
    tipo: &str,
    tabla: &'static str,
    dueno: i64,
    categoria: &str,
) -> rusqlite::Result<()> {
    bd.execute(&format!("DELETE FROM compartido WHERE tipo=? AND objeto IN(SELECT id FROM {tabla} WHERE dueno=?)
        AND (con='categoria' AND valor=? OR con='grupo' AND substr(valor,1,?)=? OR con='persona' AND valor IN(SELECT CAST(id AS TEXT) FROM personas WHERE categoria=?))"),
        params![tipo,dueno,categoria,categoria.chars().count() as i64+1,format!("{categoria}/"),categoria])?;
    Ok(())
}
