use super::*;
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
