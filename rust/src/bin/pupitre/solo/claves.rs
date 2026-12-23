use super::*;

pub(super) fn vacio(v: &Value) -> bool {
    match v {
        Value::Null | Value::Bool(false) => true,
        Value::Bool(true) => false,
        Value::Number(n) => n.as_f64() == Some(0.),
        Value::String(s) => s.is_empty(),
        Value::Array(l) => l.is_empty(),
        Value::Object(o) => o.is_empty(),
    }
}
use base16ct::lower::{decode, encode_string};
use subtle::ConstantTimeEq;

fn calcular(clave: &str, sal: &[u8]) -> Result<[u8; 64], Error> {
    let mut valor = [0; 64];
    let parametros =
        scrypt::Params::new(15, 8, 1).map_err(|_| "Parámetros de contraseña no válidos.")?;
    scrypt::scrypt(clave.as_bytes(), sal, &parametros, &mut valor)
        .map_err(|_| "No se pudo comprobar la contraseña.")?;
    Ok(valor)
}

pub(super) fn cifrar(clave: &str) -> Result<String, Error> {
    let sal = rand::random::<[u8; 16]>();
    Ok(format!(
        "scrypt${}${}",
        encode_string(&sal),
        encode_string(&calcular(clave, &sal)?)
    ))
}

pub(super) fn coincide(clave: &str, guardada: &str) -> Result<bool, Error> {
    let mut sal = [0; 16];
    let mut esperado = [0; 64];
    // También se calcula para usuarios desconocidos y cuentas externas.
    let valida = guardada
        .strip_prefix("scrypt$")
        .and_then(|v| v.split_once('$'))
        .is_some_and(|(s, v)| {
            s.len() == 32
                && v.len() == 128
                && decode(s, &mut sal).is_ok()
                && decode(v, &mut esperado).is_ok()
        });
    let igual = calcular(clave, &sal)?.ct_eq(&esperado);
    Ok(valida && bool::from(igual))
}

pub(super) fn texto(d: &Value, campo: &str, nombre: &str, max: usize) -> Result<String, String> {
    use unicode_general_category::{GeneralCategory::*, get_general_category};
    let Some(s) = d[campo].as_str() else {
        return Err(format!("Falta {nombre}."));
    };
    let s = s.split_whitespace().collect::<Vec<_>>().join(" ");
    if s.is_empty()
        || s.chars().count() > max
        || s.chars().any(|c| {
            matches!(
                get_general_category(c),
                Control | Format | PrivateUse | Unassigned
            )
        })
    {
        return Err(format!("Revisa {nombre}: entre 1 y {max} caracteres."));
    }
    Ok(s)
}

pub(super) fn usuario(d: &Value) -> Result<String, String> {
    let u = texto(d, "usuario", "el usuario", 32)?.to_lowercase();
    if u.len() < 2
        || !u
            .bytes()
            .enumerate()
            .all(|(i, b)| b.is_ascii_alphanumeric() || i > 0 && b"._-".contains(&b))
    {
        return Err(
            "El usuario solo admite letras sin tilde, números, punto, guion y guion bajo (2 a 32)."
                .into(),
        );
    }
    Ok(u)
}

// Además de Nd, str.isdigit de Python admite cifras como los superíndices.
fn digito(c: char) -> bool {
    use unicode_general_category::{GeneralCategory, get_general_category};
    get_general_category(c) == GeneralCategory::DecimalNumber
        || matches!(c as u32,0xb2..=0xb3|0xb9|0x1369..=0x1371|0x19da|0x2070|0x2074..=0x2079|
        0x2080..=0x2089|0x2460..=0x2468|0x2474..=0x247c|0x2488..=0x2490|0x24ea|
        0x24f5..=0x24fd|0x24ff|0x2776..=0x277e|0x2780..=0x2788|0x278a..=0x2792|
        0x10a40..=0x10a43|0x10e60..=0x10e68|0x11052..=0x1105a|0x1f100..=0x1f10a)
}

pub(super) fn cumple(n: &Value, usuario: &str, clave: &str) -> bool {
    let minimo = |k: &str| n[k].as_u64().unwrap_or_default() as usize;
    clave.chars().count() >= minimo("largo")
        && clave.chars().filter(|c| c.is_lowercase()).count() >= minimo("minuscula")
        && clave.chars().filter(|c| c.is_uppercase()).count() >= minimo("mayuscula")
        && clave.chars().filter(|c| digito(*c)).count() >= minimo("numero")
        && clave
            .chars()
            .filter(|c| !c.is_alphanumeric() && !c.is_whitespace())
            .count()
            >= minimo("simbolo")
        && (n["sin_usuario"] != true || !clave.to_lowercase().contains(&usuario.to_lowercase()))
}

#[derive(PartialEq)]
struct Historial {
    id: i64,
    usuario: String,
    guardada: String,
    normas: Value,
    antes: Vec<String>,
}

fn historial(bd: &Connection, huella: &str) -> Result<Result<Historial, Respuesta>, Error> {
    let p = match sesion::identificar(bd, huella, entrada::ahora()?, true)? {
        Ok(c) => match c.solo_portal(true) {
            Some(r) => return Ok(Err(r)),
            None => c.persona,
        },
        Err(r) => return Ok(Err(r)),
    };
    let (usuario, guardada): (String, String) = bd.query_row(
        "SELECT usuario,clave FROM personas WHERE id=?",
        [p.id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if guardada == "externa$$" {
        return Ok(Err(error(
            StatusCode::CONFLICT,
            "Entras con una cuenta externa. Su contraseña se cambia donde te la dieron.",
        )));
    }
    let normas = sesion::consultas::politica(bd, &p.categoria, Some(p.rol.nombre()))?;
    let ultimas = normas["ultimas"]
        .as_u64()
        .filter(|n| *n <= 10)
        .ok_or("Historial de contraseñas no válido.")?;
    let antes = bd
        .prepare("SELECT clave FROM claves_antes WHERE persona=? ORDER BY n DESC LIMIT ?")?
        .query_map(params![p.id, ultimas.saturating_sub(1) as i64], |r| {
            r.get(0)
        })?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    Ok(Ok(Historial {
        id: p.id,
        usuario,
        guardada,
        normas,
        antes,
    }))
}

impl PortalSolo {
    pub(super) fn cambiar_clave(
        &self,
        d: &Value,
        huella: &str,
        ip: &str,
    ) -> Result<Respuesta, Error> {
        let anterior = match historial(&self.estado()?.bd.0, huella)? {
            Ok(a) => a,
            Err(r) => return Ok(r),
        };
        let marca = format!("clave:{}", anterior.usuario);
        if self.estado()?.freno.espera(&[&marca]) > 0 {
            return Ok(error(
                StatusCode::TOO_MANY_REQUESTS,
                "Demasiados intentos. Espera un momento.",
            ));
        }
        let actual = d["actual"].as_str().unwrap_or("");
        if !coincide(actual, &anterior.guardada)? {
            self.estado()?.freno.fallo(&[&marca]);
            return Ok(error(
                StatusCode::FORBIDDEN,
                "La contraseña actual no es correcta.",
            ));
        }
        let nueva = d["nueva"].as_str().unwrap_or("");
        let mal = |m| Ok(error(StatusCode::BAD_REQUEST, m));
        if nueva == actual {
            return mal("La contraseña nueva debe ser distinta.");
        }
        if !(10..=200).contains(&nueva.chars().count()) {
            return mal("La contraseña debe tener al menos 10 caracteres.");
        }
        if !cumple(&anterior.normas, &anterior.usuario, nueva) {
            return mal(&format!(
                "Esa contraseña no vale. {}",
                sesion::consultas::explicar(&anterior.normas)
            ));
        }
        for clave in &anterior.antes {
            if coincide(nueva, clave)? {
                return mal("Esa contraseña ya la has usado. Elige una distinta.");
            }
        }
        let guardada = cifrar(nueva)?;
        self.estado()?.bd.a_la_vez(|bd| {
            let vigente = match historial(bd, huella)? {
                Ok(a) => a,
                Err(r) => return Ok(r),
            };
            if vigente != anterior {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "La cuenta ha cambiado. Inténtalo de nuevo.",
                ));
            }
            let t = entrada::ahora()?;
            personas::cambiar(bd, anterior.id, &guardada, t, false)?;
            entrada::abrir(bd, anterior.id, huella, ip, t, entrada::Motivo::Clave)
        })
    }
}

pub(super) fn opcional(d: &Value, campo: &str, nombre: &str, max: usize) -> Result<String, String> {
    let vacio = match &d[campo] {
        Value::Null | Value::Bool(false) => true,
        Value::Number(n) => n.as_f64() == Some(0.),
        Value::String(s) => s.trim().is_empty(),
        Value::Array(a) => a.is_empty(),
        Value::Object(o) => o.is_empty(),
        _ => false,
    };
    if vacio {
        Ok(String::new())
    } else {
        texto(d, campo, nombre, max)
    }
}
