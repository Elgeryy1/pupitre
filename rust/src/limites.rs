//! Límites de red en Mbit/s y de disco en MB/s. Cero quita el límite.
use crate::permisos::Rol;
use rusqlite::{Connection, OptionalExtension, params};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeMap;
use xmltree::{Element, XMLNode};

pub type Valores = BTreeMap<String, u64>;
const CAMPOS: [(&str, u64, u64); 6] = [
    ("bajada", 10000, 200),
    ("subida", 10000, 50),
    ("practicas", 10000, 200),
    ("lectura", 20000, 400),
    ("escritura", 20000, 200),
    ("iops", 1000000, 15000),
];

pub fn fabrica() -> Valores {
    CAMPOS.iter().map(|&(k, _, v)| (k.to_owned(), v)).collect()
}
pub fn topes() -> Valores {
    CAMPOS.iter().map(|&(k, v, _)| (k.to_owned(), v)).collect()
}

#[derive(Debug)]
pub enum Error {
    Problema(&'static str, u16),
    Base(rusqlite::Error),
    Datos(serde_json::Error),
    Motor(Box<dyn std::error::Error + Send + Sync>),
}
impl Error {
    /// Para el registro del proceso. Conserva el fallo de libvirt con su código.
    pub fn interno(self) -> Box<dyn std::error::Error + Send + Sync> {
        match self {
            Self::Problema(t, _) => t.into(),
            Self::Base(e) => e.into(),
            Self::Datos(e) => e.into(),
            Self::Motor(e) => e,
        }
    }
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

pub fn leer(d: &Value) -> Result<Valores, Error> {
    if !d.is_object() {
        return Err(Error::Problema("Revisa los límites.", 400));
    }
    let mut res = Valores::new();
    for (k, tope, _) in CAMPOS {
        let v = &d[k];
        if v.is_null() || v == "" {
            continue;
        }
        let n = v.as_u64().filter(|n| *n <= tope).ok_or(Error::Problema(
            "Escribe números enteros, o 0 para no poner límite.",
            400,
        ))?;
        res.insert(k.to_owned(), n);
    }
    Ok(res)
}

pub fn red(mbps: u64) -> Valores {
    Valores::from([
        ("average".into(), mbps * 125),
        (
            "burst".into(),
            if mbps == 0 { 0 } else { (mbps * 25).max(64) },
        ),
    ])
}

pub fn disco(x: &Valores) -> Valores {
    let mut r = Valores::new();
    for (clave, v) in [
        ("read_bytes_sec", x["lectura"] * 1000000),
        ("write_bytes_sec", x["escritura"] * 1000000),
        ("total_iops_sec", x["iops"]),
    ] {
        r.insert(clave.into(), v);
        r.insert(format!("{clave}_max"), v * 3);
        if v != 0 {
            r.insert(format!("{clave}_max_length"), 20);
        }
    }
    r
}

#[derive(Default, Serialize, Deserialize)]
pub struct Ajustes {
    pub general: Valores,
    pub categorias: BTreeMap<String, Valores>,
}

pub fn guardados(bd: &Connection) -> Result<Ajustes, Error> {
    let d: Option<String> = bd
        .query_row("SELECT valor FROM ajustes WHERE clave='limites'", [], |f| {
            f.get(0)
        })
        .optional()?;
    match d {
        None => Ok(Ajustes::default()),
        Some(s) => Ok(serde_json::from_str(&s)?),
    }
}

pub fn de(bd: &Connection, dueno: i64, propios: &str) -> Result<Valores, Error> {
    let g = guardados(bd)?;
    let categoria: String = bd
        .query_row("SELECT categoria FROM personas WHERE id=?", [dueno], |f| {
            f.get(0)
        })
        .optional()?
        .unwrap_or_default();
    let mut x = fabrica();
    x.extend(g.general);
    if let Some(c) = g.categorias.get(&categoria) {
        x.extend(c.clone());
    }
    if !propios.is_empty() {
        x.extend(leer(&serde_json::from_str(propios)?)?);
    }
    leer(&serde_json::to_value(x)?)
}

pub fn practicas(bd: &Connection, id: &str) -> Result<u64, Error> {
    let fila = bd
        .query_row(
            "SELECT dueno,limites FROM escritorios WHERE id=?",
            [id],
            |f| Ok((f.get::<_, i64>(0)?, f.get::<_, String>(1)?)),
        )
        .optional()?;
    let Some((dueno, limites)) = fila else {
        return Ok(fabrica()["practicas"]);
    };
    let n = de(bd, dueno, &limites)?["practicas"];
    Ok(if n == 0 { topes()["practicas"] } else { n })
}

pub fn poner(bd: &Connection, rol: Rol, d: &Value) -> Result<(), Error> {
    if rol != Rol::Admin {
        return Err(Error::Problema("No tienes permiso.", 403));
    }
    let mut g = guardados(bd)?;
    let cat = &d["categoria"];
    let vacia = match cat {
        Value::Array(a) => a.is_empty(),
        Value::Object(o) => o.is_empty(),
        _ => cat.is_null() || cat == "" || cat == false || cat.as_f64() == Some(0.),
    };
    if vacia {
        g.general = leer(&d["limites"])?;
    } else {
        let Some(c) = cat.as_str() else {
            return Err(Error::Problema("Esa categoría no existe.", 404));
        };
        if !bd
            .prepare("SELECT 1 FROM categorias WHERE id=?")?
            .exists([c])?
        {
            return Err(Error::Problema("Esa categoría no existe.", 404));
        }
        g.categorias.insert(c.to_owned(), leer(&d["limites"])?);
    }
    bd.execute("INSERT INTO ajustes VALUES('limites',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",[serde_json::to_string(&g)?])?;
    Ok(())
}

pub fn poner_escritorio(bd: &Connection, rol: Rol, id: &str, d: &Value) -> Result<(), Error> {
    if rol == Rol::Alumno {
        return Err(Error::Problema("No tienes permiso.", 403));
    }
    let x = leer(&d["limites"])?;
    if rol != Rol::Admin {
        let dueno = bd.query_row("SELECT dueno FROM escritorios WHERE id=?", [id], |f| {
            f.get(0)
        })?;
        let suyo = de(bd, dueno, "")?;
        if x.iter()
            .any(|(k, &v)| suyo[k] != 0 && (v == 0 || v > suyo[k]))
        {
            return Err(Error::Problema(
                "Puedes bajar los límites, no subirlos. Pídelo a quien administra el portal.",
                403,
            ));
        }
    }
    let s = if x.is_empty() {
        String::new()
    } else {
        serde_json::to_string(&x)?
    };
    bd.execute(
        "UPDATE escritorios SET limites=? WHERE id=?",
        params![s, id],
    )?;
    Ok(())
}

const LADOS: [(&str, &str); 2] = [("inbound", "bajada"), ("outbound", "subida")];
fn tarjeta(t: &Element) -> bool {
    t.name == "interface" && t.attributes.get("type").is_some_and(|x| x == "network")
}
fn unidad(t: &Element) -> bool {
    t.name == "disk" && t.attributes.get("device").is_some_and(|x| x == "disk")
}

pub fn dominio(x: &Valores, raiz: &mut Element) {
    for dispositivos in raiz
        .children
        .iter_mut()
        .filter_map(XMLNode::as_mut_element)
        .filter(|e| e.name == "devices")
    {
        for aparato in dispositivos
            .children
            .iter_mut()
            .filter_map(XMLNode::as_mut_element)
        {
            let mut nodo;
            if tarjeta(aparato) {
                nodo = Element::new("bandwidth");
                for (lado, campo) in LADOS {
                    if x[campo] == 0 {
                        continue;
                    }
                    let mut n = Element::new(lado);
                    for (k, v) in red(x[campo]) {
                        n.attributes.insert(k, v.to_string());
                    }
                    nodo.children.push(XMLNode::Element(n));
                }
            } else if unidad(aparato) {
                nodo = Element::new("iotune");
                let topes = disco(x);
                for clave in ["read_bytes_sec", "write_bytes_sec", "total_iops_sec"] {
                    for sufijo in ["", "_max", "_max_length"] {
                        let k = format!("{clave}{sufijo}");
                        if let Some(&v) = topes.get(&k)
                            && v != 0
                        {
                            let mut n = Element::new(&k);
                            n.children.push(XMLNode::Text(v.to_string()));
                            nodo.children.push(XMLNode::Element(n));
                        }
                    }
                }
            } else {
                continue;
            }
            if !nodo.children.is_empty() {
                aparato.children.push(XMLNode::Element(nodo));
            }
        }
    }
}

pub trait Dominio {
    fn xml(&self) -> Result<String, Error>;
    fn cambiar_red_en_vivo(&mut self, mac: &str, datos: &Valores) -> Result<(), Error>;
    fn cambiar_disco_en_vivo(&mut self, disco: &str, datos: &Valores) -> Result<(), Error>;
}

fn atributo<'a>(n: &'a Element, hijo: &str, clave: &str) -> Result<&'a str, Error> {
    n.get_child(hijo)
        .and_then(|x| x.attributes.get(clave))
        .map(String::as_str)
        .ok_or_else(|| Error::Motor(format!("Falta {hijo}/{clave}.").into()))
}

pub fn aplicar(x: &Valores, d: Option<&mut dyn Dominio>) -> Result<(), Error> {
    let Some(d) = d else { return Ok(()) };
    let raiz = Element::parse(d.xml()?.as_bytes()).map_err(|e| Error::Motor(e.into()))?;
    let aparatos = raiz
        .children
        .iter()
        .filter_map(XMLNode::as_element)
        .filter(|e| e.name == "devices")
        .flat_map(|e| e.children.iter().filter_map(XMLNode::as_element))
        .collect::<Vec<_>>();
    let mut parametros = Valores::new();
    for (lado, campo) in LADOS {
        for (k, v) in red(x[campo]) {
            parametros.insert(format!("{lado}.{k}"), v);
        }
    }
    for t in aparatos.iter().filter(|t| tarjeta(t)) {
        d.cambiar_red_en_vivo(atributo(t, "mac", "address")?, &parametros)?;
    }
    for t in aparatos.iter().filter(|t| unidad(t)) {
        d.cambiar_disco_en_vivo(atributo(t, "target", "dev")?, &disco(x))?;
    }
    Ok(())
}
