//! Calcula la cuenta que correspondería a una identidad externa.
use super::{
    Connection, Error, Rol, Value, editar, grupos::existente, json, sesion::consultas::nombres,
};
use caseless::default_case_fold_str;
use fancy_regex::{Regex, RegexBuilder};
use pupitre::csvs::llano;
use std::{borrow::Cow, collections::HashSet};
use unicode_general_category::{GeneralCategory::*, get_general_category};

const ESCAPABLES: &[u8] = b",\\#+<>;\"= ";

fn ava(parte: &str) -> Option<&str> {
    let (tipo, valor) = parte.split_once('=')?;
    if tipo != "<GUID"
        && (!tipo.as_bytes().first().is_some_and(u8::is_ascii_alphabetic)
            || !tipo.bytes().all(|c| c.is_ascii_alphanumeric() || c == b'-'))
    {
        return None;
    }
    if valor.is_empty() || valor.starts_with(' ') || valor.ends_with(' ') && !valor.ends_with("\\ ")
    {
        return None;
    }
    let mut bytes = valor.bytes();
    while let Some(c) = bytes.next() {
        if c == b'\\' {
            let escape = bytes.next()?;
            if escape.is_ascii_hexdigit() {
                if !bytes.next().is_some_and(|b| b.is_ascii_hexdigit()) {
                    return None;
                }
            } else if !ESCAPABLES.contains(&escape) && escape != 0 {
                return None;
            }
        } else if c == 0 || b"\"#+,;<>=".contains(&c) {
            return None;
        }
    }
    Some(valor)
}

fn primer_ava(dn: &str) -> Option<&str> {
    let mut inicio = 0;
    let mut escapado = false;
    let mut primero = None;
    for (i, c) in dn.bytes().enumerate() {
        if escapado {
            escapado = false;
        } else if c == b'\\' {
            escapado = true;
        } else if matches!(c, b',' | b'+') {
            let valor = ava(&dn[inicio..i])?;
            primero.get_or_insert(valor);
            inicio = i + 1;
        }
    }
    let ultimo = ava(&dn[inicio..])?;
    Some(primero.unwrap_or(ultimo))
}

fn primer_rdn(valor: &str) -> Cow<'_, str> {
    let Some(primero) = primer_ava(valor) else {
        return Cow::Borrowed(valor);
    };
    if !primero.contains('\\') {
        return Cow::Borrowed(primero);
    }
    let mut limpio = String::new();
    let mut chars = primero.chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            if let Some(escape) = chars.next() {
                if !escape.is_ascii() || !ESCAPABLES.contains(&(escape as u8)) {
                    limpio.push(c);
                }
                limpio.push(escape);
            }
        } else {
            limpio.push(c);
        }
    }
    Cow::Owned(limpio)
}

fn atributo<'a>(ident: &'a Value, nombre: &str, patron: &Value) -> Result<Vec<Cow<'a, str>>, ()> {
    let valores = ident["atributos"][nombre]
        .as_array()
        .map_or(&[][..], Vec::as_slice);
    let patron = patron.as_str().unwrap_or_default();
    if patron.is_empty() {
        return Ok(valores
            .iter()
            .filter_map(Value::as_str)
            .map(primer_rdn)
            .collect());
    }
    if patron.chars().take(201).count() > 200 || valores.len() > 500 {
        return Err(());
    }
    let regex = RegexBuilder::new(patron)
        .backtrack_limit(20_000)
        .delegate_size_limit(1 << 20)
        .max_prog_size(1 << 20)
        .build()
        .map_err(|_| ())?;
    valores
        .iter()
        .filter_map(Value::as_str)
        .map(|valor| coincidencia(&regex, valor))
        .filter_map(Result::transpose)
        .collect()
}

fn coincidencia<'a>(regex: &Regex, valor: &'a str) -> Result<Option<Cow<'a, str>>, ()> {
    let inicial = valor
        .char_indices()
        .nth(500)
        .map_or(valor, |(i, _)| &valor[..i]);
    let capturas = regex.captures(inicial).map_err(|_| ())?;
    Ok(capturas
        .and_then(|m| m.get(usize::from(regex.captures_len() > 1)))
        .map(|m| Cow::Borrowed(m.as_str())))
}

fn categoria(bd: &Connection, cfg: &Value, ident: &Value) -> Result<Option<String>, Error> {
    let campo = cfg["categoria_atributo"].as_str().unwrap_or_default();
    if campo.is_empty() {
        return Ok(cfg["categoria"].as_str().map(str::to_owned));
    }
    let Ok(valores) = atributo(ident, campo, &cfg["categoria_patron"]) else {
        return Ok(None);
    };
    let valores: HashSet<_> = valores
        .iter()
        .filter(|s| !s.is_empty())
        .map(|s| default_case_fold_str(s))
        .collect();
    let mut consulta = bd.prepare("SELECT id,nombre FROM categorias")?;
    let filas = consulta.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?;
    for fila in filas {
        let (id, nombre) = fila?;
        if valores.contains(&default_case_fold_str(&id))
            || valores.contains(&default_case_fold_str(&nombre))
        {
            return Ok(Some(id));
        }
    }
    Ok(None)
}

fn rol(valor: &Value) -> Option<Rol> {
    let nombre = valor.as_str()?;
    [Rol::Alumno, Rol::Docente, Rol::Gestor, Rol::Admin]
        .into_iter()
        .find(|r| r.nombre() == nombre)
}

fn reglas<'a>(cfg: &'a Value, ident: &Value) -> Vec<&'a Value> {
    let grupos = ident["grupos"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_str);
    let completos: HashSet<_> = grupos.clone().map(default_case_fold_str).collect();
    let cortos: HashSet<_> = grupos
        .map(|g| default_case_fold_str(&primer_rdn(g)))
        .collect();
    cfg["reglas"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|r| {
            let Some(valor) = r["valor"].as_str() else {
                return false;
            };
            let plegado = default_case_fold_str(valor);
            completos.contains(&plegado) || !valor.contains('=') && cortos.contains(&plegado)
        })
        .collect()
}

fn limpiar_grupo(nombre: &str) -> String {
    let caracteres: String = nombre
        .chars()
        .map(|c| match get_general_category(c) {
            Control | Format | PrivateUse | Unassigned | SpaceSeparator | LineSeparator
            | ParagraphSeparator => ' ',
            _ => c,
        })
        .collect();
    caracteres
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(30)
        .collect::<String>()
        .trim_end()
        .to_owned()
}

/// La cuenta que le toca a una identidad. `docencia` son los grupos en los que da clase.
pub(super) struct Reparto {
    pub categoria: String,
    pub grupo: String,
    pub rol: Rol,
    pub docencia: Vec<String>,
}

pub(super) fn atribuir(
    bd: &Connection,
    cfg: &Value,
    ident: &Value,
) -> Result<Option<Value>, Error> {
    Ok(repartir(bd, cfg, ident)?
        .map(|r| json!({"categoria":r.categoria, "grupo":r.grupo, "rol":r.rol.nombre()})))
}

/// Si el proveedor solo admite unos dominios, el correo tiene que ser de uno de ellos y de fiar.
pub(super) fn dominio(cfg: &Value, ident: &Value) -> bool {
    let Some(dominios) = cfg["dominios"].as_array().filter(|d| !d.is_empty()) else {
        return true;
    };
    let correo = ident["correo"].as_str().unwrap_or_default();
    let dominio = correo.rsplit('@').next().unwrap_or_default().to_lowercase();
    ident["correo_fiable"] == true && dominios.iter().any(|d| d == &dominio)
}

/// None si no le toca nada: es mejor no entrar que entrar de más.
pub(super) fn repartir(
    bd: &Connection,
    cfg: &Value,
    ident: &Value,
) -> Result<Option<Reparto>, Error> {
    if !dominio(cfg, ident) {
        return Ok(None);
    }
    let Some(categoria) = categoria(bd, cfg, ident)? else {
        return Ok(None);
    };
    let reglas = reglas(cfg, ident);
    let Some(rol_elegido) = reglas
        .iter()
        .filter_map(|r| rol(&r["rol"]))
        .max()
        .or_else(|| rol(&cfg["rol"]))
    else {
        return Ok(None);
    };
    let tope = match cfg["rol_maximo"].as_str() {
        None | Some("") => Rol::Admin,
        Some(_) => match rol(&cfg["rol_maximo"]) {
            Some(r) => r,
            None => return Ok(None),
        },
    };
    let grupos = match cfg["grupo_atributo"].as_str().filter(|s| !s.is_empty()) {
        Some(campo) => match atributo(ident, campo, &cfg["grupo_patron"]) {
            Ok(grupos) => grupos,
            Err(()) => return Ok(None),
        },
        None => Vec::new(),
    };
    // «1A» y «1a» son el mismo grupo: queda el primero.
    let mut vistos = HashSet::new();
    let grupos: Vec<_> = grupos
        .iter()
        .map(Cow::as_ref)
        .chain(reglas.iter().filter_map(|r| r["grupo"].as_str()))
        .map(limpiar_grupo)
        .filter(|g| !g.is_empty() && vistos.insert(llano(g)))
        .collect();
    let existentes = nombres(bd, &categoria)?;
    let elegido = grupos
        .first()
        .map_or_else(|| cfg["grupo"].clone(), |g| Value::String(g.clone()));
    let Ok(grupo) = editar::grupo(&elegido, true, &existentes) else {
        return Ok(None);
    };
    let rol = rol_elegido.min(tope);
    let docencia = if rol == Rol::Docente {
        grupos
            .into_iter()
            .map(|g| existente(&existentes, g))
            .collect()
    } else {
        Vec::new()
    };
    Ok(Some(Reparto {
        categoria,
        grupo,
        rol,
        docencia,
    }))
}
