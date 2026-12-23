//! Comprueba los argumentos de una herramienta contra su esquema, con la misma manga ancha que el programa de Python:
//! un número puede llegar escrito, y una lista puede llegar como texto JSON.
use crate::Fallo;
use serde_json::{Map, Value};

fn valor(e: &Value, v: &Value) -> Result<Value, String> {
    let tipo = e["type"].as_str().unwrap_or_default();
    let mut v = v.clone();
    if tipo != "string"
        && let Some(t) = v.as_str()
        && let Ok(x) = serde_json::from_str::<Value>(t)
        && (x.is_array() || x.is_object() || x.is_null())
    {
        v = x;
    }
    // Una lista cerrada se compara tal cual: «"2"» no es 2.
    if let Some(vale) = e["enum"].as_array() {
        let igual = vale
            .iter()
            .find(|x| **x == v || v.as_f64().is_some_and(|n| x.as_f64() == Some(n)));
        return igual.cloned().ok_or_else(|| {
            let l: Vec<String> = vale.iter().map(Value::to_string).collect();
            format!("tiene que ser uno de estos: {}", l.join(", "))
        });
    }
    match tipo {
        "string" => {
            let t = v.as_str().ok_or("tiene que ser un texto")?;
            if let Some(max) = e["maxLength"].as_u64()
                && t.chars().count() as u64 > max
            {
                return Err(format!("no puede pasar de {max} caracteres"));
            }
        }
        "integer" => {
            let n = match &v {
                Value::Bool(b) => Some(i64::from(*b)),
                Value::String(t) => t.trim().parse().ok(),
                v => v
                    .as_i64()
                    .or_else(|| v.as_f64().filter(|n| n.fract() == 0.0).map(|n| n as i64)),
            }
            .ok_or("tiene que ser un número entero")?;
            if let Some(min) = e["minimum"].as_i64()
                && n < min
            {
                return Err(format!("tiene que ser {min} o más"));
            }
            if let Some(max) = e["maximum"].as_i64()
                && n > max
            {
                return Err(format!("tiene que ser {max} o menos"));
            }
            v = n.into();
        }
        "boolean" => {
            let b = match &v {
                Value::Bool(b) => Some(*b),
                Value::Number(n) => match n.as_f64() {
                    Some(0.0) => Some(false),
                    Some(1.0) => Some(true),
                    _ => None,
                },
                Value::String(t) => match t.to_ascii_lowercase().as_str() {
                    "true" | "t" | "yes" | "y" | "on" | "1" => Some(true),
                    "false" | "f" | "no" | "n" | "off" | "0" => Some(false),
                    _ => None,
                },
                _ => None,
            };
            v = b.ok_or("tiene que ser verdadero o falso")?.into();
        }
        "array" => {
            let l = v.as_array().ok_or("tiene que ser una lista")?;
            if let Some(max) = e["maxItems"].as_u64()
                && l.len() as u64 > max
            {
                return Err(format!("no puede tener más de {max} elementos"));
            }
            v = l
                .iter()
                .map(|x| valor(&e["items"], x))
                .collect::<Result<Vec<_>, _>>()?
                .into();
        }
        "object" => {
            let o = v.as_object().ok_or("tiene que ser un objeto")?;
            if let Some(max) = e["maxProperties"].as_u64()
                && o.len() as u64 > max
            {
                return Err(format!("no puede tener más de {max} elementos"));
            }
            for x in o.values() {
                valor(&e["additionalProperties"], x)?;
            }
        }
        _ => {}
    }
    Ok(v)
}

/// Devuelve los argumentos con sus valores por defecto. Lo que no está en el esquema se ignora.
pub fn comprobar(esquema: &Value, args: &Value) -> Result<Map<String, Value>, Fallo> {
    let (mut sale, mut mal) = (Map::new(), Vec::new());
    for (nombre, e) in esquema["properties"].as_object().into_iter().flatten() {
        match args.get(nombre) {
            Some(v) => match valor(e, v) {
                Ok(v) => {
                    sale.insert(nombre.clone(), v);
                }
                Err(t) => mal.push(format!("«{nombre}» {t}")),
            },
            None => match e.get("default") {
                Some(d) => {
                    sale.insert(nombre.clone(), d.clone());
                }
                None => mal.push(format!("falta «{nombre}»")),
            },
        }
    }
    if mal.is_empty() {
        Ok(sale)
    } else {
        Err(Fallo(format!("Argumentos no válidos: {}.", mal.join("; "))))
    }
}
