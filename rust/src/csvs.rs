//! Listas de personas. El número de línea incluye los saltos dentro de una celda.
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use std::iter::Peekable;
use std::str::Chars;
use unicode_normalization::{UnicodeNormalization, char::canonical_combining_class};

type Alias = &'static [(&'static str, &'static [&'static str])];
pub const COLUMNAS: Alias = &[
    ("usuario", &["usuario", "username", "user", "login"]),
    (
        "nombre",
        &["nombre", "name", "nombre completo", "nombre y apellidos"],
    ),
    (
        "apellidos",
        &["apellidos", "apellido", "surname", "last name", "cognoms"],
    ),
    ("grupo", &["grupo", "group", "clase"]),
    (
        "secundarios",
        &["secundarios", "grupos secundarios", "secondary_groups"],
    ),
    ("categoria", &["categoria", "category"]),
    ("rol", &["rol", "role", "tipo", "tipo de cuenta"]),
    ("activa", &["activa", "activo", "active"]),
];
pub const ROL: Alias = &[
    (
        "alumno",
        &["alumno", "alumna", "alumnado", "estudiante", "user"],
    ),
    (
        "docente",
        &[
            "docente",
            "profesor",
            "profesora",
            "profesorado",
            "advanced",
        ],
    ),
    ("gestor", &["gestor", "gestora", "gestion", "manager"]),
    (
        "admin",
        &["admin", "administrador", "administradora", "administracion"],
    ),
];
pub const SI: &[&str] = &["si", "s", "1", "true", "yes", "activa", "activo"];
pub const NO: &[&str] = &["no", "n", "0", "false", "inactiva", "inactivo"];
pub type Fila = (usize, BTreeMap<&'static str, String>);

#[derive(Debug, PartialEq)]
pub struct Problema(pub String, pub u16);
fn error(t: impl Into<String>) -> Problema {
    Problema(t.into(), 400)
}
fn espacio(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

pub fn llano(t: &str) -> String {
    t.nfd()
        .filter(|&c| canonical_combining_class(c) == 0)
        .collect::<String>()
        .to_lowercase()
        .split(espacio)
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
}
pub fn cual(tabla: Alias, valor: &str) -> Option<&'static str> {
    let v = llano(valor);
    tabla
        .iter()
        .find(|(_, a)| a.contains(&v.as_str()))
        .map(|&(k, _)| k)
}

pub fn escribir(cabecera: &[String], filas: &[Vec<Option<String>>]) -> String {
    let mut salida = String::from("\u{feff}");
    let cab: Vec<_> = cabecera.iter().cloned().map(Some).collect();
    for fila in std::iter::once(&cab).chain(filas) {
        for (i, x) in fila.iter().enumerate() {
            if i > 0 {
                salida.push(';');
            }
            salida.push('"');
            let t = x.as_deref().unwrap_or_default();
            if t.starts_with(['=', '+', '-', '@', '\t', '\r', '\n']) {
                salida.push('\'');
            }
            salida.push_str(&t.replace('"', "\"\""));
            salida.push('"');
        }
        salida.push_str("\r\n");
    }
    salida
}

struct Lector<'a> {
    datos: Peekable<Chars<'a>>,
    separador: char,
    linea: usize,
}

impl<'a> Lector<'a> {
    fn nuevo(t: &'a str) -> Result<Self, Problema> {
        let t = t.trim_start_matches('\u{feff}').trim_start_matches(espacio);
        if t.is_empty() {
            // El portal de referencia devuelve este error si solo queda la marca inicial.
            return Err(Problema(
                "Algo ha fallado en el servidor. Inténtalo de nuevo.".into(),
                500,
            ));
        }
        let primera = t
            .split([
                '\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e', '\u{85}', '\u{2028}',
                '\u{2029}',
            ])
            .next()
            .unwrap_or_default();
        let separador = ['\t', ',', ';']
            .into_iter()
            .max_by_key(|&c| primera.matches(c).count())
            .unwrap_or(';');
        Ok(Self {
            datos: t.chars().peekable(),
            separador,
            linea: 0,
        })
    }

    fn fallo(&self) -> Problema {
        error(format!(
            "No se entiende la línea {}. Revisa las comillas y los separadores.",
            self.linea
        ))
    }

    fn fila(&mut self) -> Result<Option<Vec<String>>, Problema> {
        if self.datos.peek().is_none() {
            return Ok(None);
        }
        self.linea += 1;
        let mut fila = Vec::new();
        loop {
            let mut campo = String::new();
            let mut n = 0;
            let mut citado = self.datos.next_if_eq(&'"').is_some();
            loop {
                let Some(&c) = self.datos.peek() else {
                    if citado {
                        return Err(self.fallo());
                    }
                    break;
                };
                if !citado && (c == self.separador || matches!(c, '\n' | '\r')) {
                    break;
                }
                self.datos.next();
                if citado && c == '"' && self.datos.next_if_eq(&'"').is_none() {
                    citado = false;
                    break;
                }
                if c == '\n' && self.datos.peek().is_some() {
                    self.linea += 1;
                }
                n += 1;
                if n > 131072 {
                    return Err(self.fallo());
                }
                campo.push(c);
            }
            if citado {
                return Err(self.fallo());
            }
            fila.push(campo);
            match self.datos.next() {
                Some(c) if c == self.separador => continue,
                Some('\r') => {
                    while self.datos.next_if_eq(&'\r').is_some() {}
                    if !matches!(self.datos.next(), None | Some('\n')) {
                        return Err(self.fallo());
                    }
                }
                Some('\n') | None => (),
                _ => return Err(self.fallo()),
            }
            return Ok(Some(fila));
        }
    }
}

pub fn ignoradas(texto: &str) -> Result<Vec<String>, Problema> {
    let cab = Lector::nuevo(texto)?.fila()?.unwrap_or_default();
    Ok(cab
        .iter()
        .map(|x| x.trim_matches(espacio))
        .filter(|s| {
            !s.is_empty()
                && cual(COLUMNAS, s).is_none()
                && !matches!(llano(s).as_str(), "ultimo_acceso" | "creada")
        })
        .take(20)
        .map(|s| s.chars().take(40).collect())
        .collect())
}

pub fn leer(texto: &Value, obligatorias: &[&str], maximo: usize) -> Result<Vec<Fila>, Problema> {
    let t = texto
        .as_str()
        .filter(|x| !x.trim_matches(espacio).is_empty())
        .ok_or_else(|| error("El archivo está vacío."))?;
    if t.chars().count() > 200000 || t.contains('\0') {
        return Err(error("El archivo no es válido o es demasiado grande."));
    }
    let mut lector = Lector::nuevo(t)?;
    let titulos = lector.fila()?.ok_or_else(|| lector.fallo())?;
    let cab: Vec<_> = titulos.iter().map(|x| cual(COLUMNAS, x)).collect();
    for &c in obligatorias {
        if !cab.contains(&Some(c)) {
            return Err(error(format!(
                "En la primera línea falta la columna «{c}»."
            )));
        }
    }
    let mut vistas = BTreeSet::new();
    if cab.iter().flatten().any(|c| !vistas.insert(c)) {
        return Err(error("Hay columnas repetidas en la primera línea."));
    }
    let mut res = Vec::new();
    while let Some(fila) = lector.fila()? {
        if fila.iter().all(|x| x.trim_matches(espacio).is_empty()) {
            continue;
        }
        if res.len() >= maximo {
            return Err(error(format!(
                "Como máximo, {maximo} personas por archivo. Divídelo en varios."
            )));
        }
        if fila
            .iter()
            .skip(cab.len())
            .any(|x| !x.trim_matches(espacio).is_empty())
        {
            return Err(error(format!(
                "En la línea {} hay más datos que columnas. Si un nombre lleva una coma, escríbelo entre comillas.",
                lector.linea
            )));
        }
        let mut d = BTreeMap::new();
        for (columna, x) in cab.iter().zip(fila) {
            if let Some(c) = columna {
                let x = x.trim_matches(espacio);
                let limpio = x
                    .strip_prefix('\'')
                    .filter(|s| s.starts_with(['=', '+', '-', '@']))
                    .unwrap_or(x);
                d.insert(*c, limpio.to_owned());
            }
        }
        if let Some(apellidos) = d.remove("apellidos")
            && !apellidos.is_empty()
            && let Some(nombre) = d.get_mut("nombre")
            && !nombre.is_empty()
            && !llano(nombre).ends_with(&llano(&apellidos))
        {
            nombre.push(' ');
            nombre.push_str(&apellidos);
        }
        res.push((lector.linea, d));
    }
    if res.is_empty() {
        return Err(error("El archivo no tiene ninguna persona."));
    }
    Ok(res)
}
