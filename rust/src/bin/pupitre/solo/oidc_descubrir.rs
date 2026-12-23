//! Descubrimiento público de proveedores OpenID Connect.
use super::{Respuesta, StatusCode, Value, claves, error, http_proveedor};

const MALA_RESPUESTA: &str = "El proveedor de acceso no ha respondido como se esperaba.";
const DIRECCION: &str = "Una dirección que publica el proveedor";

pub(super) fn descubrir(cfg: &Value) -> Result<Value, Respuesta> {
    let fallo = || error(StatusCode::BAD_GATEWAY, MALA_RESPUESTA);
    let emisor = cfg["emisor"]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or_else(fallo)?;
    let url = format!(
        "{}/.well-known/openid-configuration",
        emisor.trim_end_matches('/')
    );
    let documento = http_proveedor::bajar(&url, cfg["ca"].as_str().unwrap_or_default())?;
    let datos = serde_json::from_str::<Value>(&documento)
        .ok()
        .filter(Value::is_object)
        .ok_or_else(fallo)?;
    if datos["issuer"].as_str() != Some(emisor) {
        return Err(error(
            StatusCode::BAD_GATEWAY,
            "El proveedor se presenta con otro nombre de emisor. Copia el que publica en su configuración.",
        ));
    }

    let mut campos = vec!["authorization_endpoint", "token_endpoint", "jwks_uri"];
    if !claves::vacio(&datos["userinfo_endpoint"]) {
        campos.push("userinfo_endpoint");
    }
    for campo in campos {
        let url = datos[campo].as_str().unwrap_or_default();
        http_proveedor::direccion(url, DIRECCION)
            .map_err(|m| error(StatusCode::BAD_REQUEST, &m))?;
    }
    Ok(datos)
}
