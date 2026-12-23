//! Ajustes de alta y reparto comunes a los proveedores de acceso.
use super::{Connection, Error, Respuesta, StatusCode, Value, ajustes_correo, claves, error, json};
use fancy_regex::Regex;
use std::borrow::Cow;
use unicode_general_category::{GeneralCategory::*, get_general_category};

const ROLES: [&str; 5] = ["", "alumno", "docente", "gestor", "admin"];
const DOMINIOS: &str = "Revisa los dominios de correo, por ejemplo micentro.cat";

fn blanco(c: char) -> bool {
    c.is_whitespace() || matches!(c, '\u{001c}'..='\u{001f}')
}

fn imprimible(c: char) -> bool {
    c == ' '
        || !matches!(
            get_general_category(c),
            Control
                | Format
                | PrivateUse
                | Unassigned
                | SpaceSeparator
                | LineSeparator
                | ParagraphSeparator
        )
}

pub(super) fn corto<'a>(
    valor: &'a Value,
    nombre: &str,
    maximo: usize,
    vacio: bool,
) -> Result<&'a str, String> {
    let texto = valor.as_str().unwrap_or("").trim_matches(blanco);
    if (!vacio && texto.is_empty())
        || texto.chars().take(maximo + 1).count() > maximo
        || !texto.chars().all(imprimible)
    {
        return Err(format!("Revisa {nombre}."));
    }
    Ok(texto)
}

fn con_defecto<'a>(v: &'a Value, defecto: &'a str) -> Option<&'a str> {
    if claves::vacio(v) {
        Some(defecto)
    } else {
        v.as_str()
    }
}

fn grupo(valor: &Value) -> Result<String, String> {
    let texto = con_defecto(valor, "").ok_or("Falta el grupo.")?;
    let limpio = texto
        .split(blanco)
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ");
    if limpio.chars().take(31).count() > 30 || !limpio.chars().all(imprimible) {
        return Err("Revisa el grupo: entre 1 y 30 caracteres.".into());
    }
    Ok(limpio)
}

fn como_texto(v: &Value) -> Cow<'_, str> {
    match v {
        Value::String(s) => Cow::Borrowed(s),
        Value::Null => Cow::Borrowed("None"),
        Value::Bool(true) => Cow::Borrowed("True"),
        Value::Bool(false) => Cow::Borrowed("False"),
        _ => Cow::Owned(v.to_string()),
    }
}

fn dominios(v: &Value) -> Result<Vec<String>, String> {
    let mut res = Vec::new();
    let mut anadir = |texto: &str| -> Result<(), String> {
        let texto = texto.trim_matches(blanco);
        if texto.is_empty() {
            return Ok(());
        }
        let minusculas = texto.to_lowercase();
        let dominio = minusculas.trim_start_matches('@');
        if !dominio.contains('.')
            || !dominio.split('.').all(|tramo| {
                !tramo.is_empty()
                    && tramo
                        .bytes()
                        .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-')
            })
        {
            return Err(DOMINIOS.into());
        }
        if !res.iter().any(|d| d == dominio) {
            if res.len() == 50 {
                return Err(DOMINIOS.into());
            }
            res.push(dominio.to_owned());
        }
        Ok(())
    };
    if let Some(lista) = v.as_array() {
        for dominio in lista {
            anadir(&como_texto(dominio))?;
        }
    } else if !claves::vacio(v) {
        for dominio in como_texto(v).split(|c| blanco(c) || matches!(c, ',' | ';')) {
            anadir(dominio)?;
        }
    }
    Ok(res)
}

fn patron(valor: &Value) -> Result<&str, String> {
    let patron = corto(valor, "el patrón", 200, true)?;
    Regex::new(patron).map_err(|_| "El patrón no está bien escrito.")?;
    Ok(patron)
}

fn limitar(rol: &str, tope: &str, origen: &str) -> Result<(), String> {
    let nivel = |r| ROLES.iter().position(|&x| x == r);
    if nivel(rol) > nivel(tope) {
        return Err(format!(
            "No cuadra: {origen} da más de lo que permites como máximo. Sube el máximo o cambia ese tipo de cuenta."
        ));
    }
    Ok(())
}

fn completar(datos: &Value, antes: &Value, categoria: &str) -> Result<Value, String> {
    let rol = con_defecto(&datos["rol"], "")
        .filter(|r| ROLES.contains(r))
        .ok_or("Revisa el tipo de cuenta.")?;
    let reglas = if claves::vacio(&datos["reglas"]) {
        &[][..]
    } else {
        datos["reglas"]
            .as_array()
            .filter(|reglas| reglas.len() <= 200)
            .ok_or("Revisa las reglas.")?
            .as_slice()
    };
    let reglas = reglas
        .iter()
        .map(|regla| {
            let campos = regla.as_object().ok_or("Revisa las reglas.")?;
            let rol = match campos.get("rol") {
                Some(valor) => valor.as_str().filter(|r| ROLES.contains(r)),
                None => Some(""),
            }
            .ok_or("Revisa las reglas.")?;
            Ok((regla, rol))
        })
        .collect::<Result<Vec<_>, &str>>()?;
    let valor_tope = if claves::vacio(&datos["rol_maximo"]) {
        &antes["rol_maximo"]
    } else {
        &datos["rol_maximo"]
    };
    let tope = con_defecto(valor_tope, "admin")
        .filter(|r| ROLES[1..].contains(r))
        .ok_or("Revisa el tipo de cuenta máximo.")?;
    limitar(rol, tope, "el tipo de cuenta por defecto")?;
    for (regla, rol) in &reglas {
        let valor: String = como_texto(&regla["valor"]).chars().take(60).collect();
        limitar(rol, tope, &format!("la regla «{valor}»"))?;
    }

    let atributo_categoria = corto(
        &datos["categoria_atributo"],
        "el atributo de la categoría",
        200,
        true,
    )?;
    let nombre_grupo = grupo(&datos["grupo"])?;
    let atributo_grupo = corto(&datos["grupo_atributo"], "el atributo del grupo", 200, true)?;
    let reglas = reglas
        .into_iter()
        .map(|(regla, rol)| {
            let valor = corto(&regla["valor"], "las reglas", 500, false)?;
            let grupo = grupo(&regla["grupo"])?;
            Ok(json!({"valor": valor, "rol": rol, "grupo": grupo}))
        })
        .collect::<Result<Vec<_>, String>>()?;
    let ca = if claves::vacio(&datos["ca"]) {
        ""
    } else {
        datos["ca"]
            .as_str()
            .filter(|s| {
                s.chars().take(20_001).count() <= 20_000 && ajustes_correo::autoridad_certificada(s)
            })
            .ok_or("El certificado de la autoridad debe estar en formato PEM.")?
            .trim_matches(blanco)
    };
    Ok(json!({
        "alta": datos["alta"] == true,
        "mudanza": datos["mudanza"] == true,
        "recalcular": datos["recalcular"] == true,
        "categoria": categoria,
        "categoria_atributo": atributo_categoria,
        "categoria_patron": patron(&datos["categoria_patron"])?,
        "rol": rol,
        "rol_maximo": tope,
        "grupo": nombre_grupo,
        "grupo_atributo": atributo_grupo,
        "grupo_patron": patron(&datos["grupo_patron"])?,
        "reglas": reglas,
        "ca": ca,
        "dominios": dominios(&datos["dominios"])?,
    }))
}

pub(super) fn reparto(
    bd: &Connection,
    datos: &Value,
    antes: &Value,
) -> Result<Result<Value, Respuesta>, Error> {
    let mal = |m: &str| error(StatusCode::BAD_REQUEST, m);
    let Some(categoria) = con_defecto(&datos["categoria"], "general") else {
        return Ok(Err(mal("Revisa la categoría.")));
    };
    if !bd
        .prepare("SELECT 1 FROM categorias WHERE id=?")?
        .exists([categoria])?
    {
        return Ok(Err(mal("Revisa la categoría.")));
    }
    Ok(completar(datos, antes, categoria).map_err(|m| mal(&m)))
}
