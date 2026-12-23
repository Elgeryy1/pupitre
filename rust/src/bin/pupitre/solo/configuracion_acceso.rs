//! Configuración de acceso para administración. Las credenciales solo se indican por presencia.
use super::*;
use sesion::{ajuste, consultas::filas};
use std::collections::BTreeSet;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!(
        (m, camino),
        (&Method::GET | &Method::HEAD, ["acceso", "ajustes"])
    )
    .then(|| Ruta::nueva(Rol::Admin, ver))
}

pub(super) fn secreto(bd: &Connection, clave: &str) -> Result<Option<String>, Error> {
    Ok(super::secretos::leer(bd)?
        .remove(clave)
        .filter(|v| !v.is_empty()))
}

fn secretos(bd: &Connection) -> Result<BTreeSet<String>, Error> {
    Ok(super::secretos::leer(bd)?
        .into_iter()
        .filter_map(|(clave, valor)| (!valor.is_empty()).then_some(clave))
        .collect())
}

fn proveedores(
    bd: &Connection,
    base: &str,
    secretos: &BTreeSet<String>,
) -> Result<Vec<Value>, Error> {
    let mut lista = filas(
        bd,
        "SELECT v.id,v.tipo,v.nombre,v.activo,v.ajustes,
            (SELECT COUNT(*) FROM identidades i WHERE i.proveedor=v.id) AS personas
         FROM proveedores v ORDER BY v.creado,v.id",
        [],
    )?;
    for v in &mut lista {
        let id = v["id"]
            .as_str()
            .ok_or("Falta el identificador del proveedor.")?;
        let saml = v["tipo"] == "saml";
        let mut ajustes: serde_json::Map<String, Value> =
            serde_json::from_str(v["ajustes"].as_str().ok_or("Faltan los ajustes.")?)?;
        ajustes.remove("cert");
        let hay_secreto = secretos.contains(id);
        let (vuelta, entidad) = if base.is_empty() {
            (json!(""), json!(""))
        } else if saml {
            (
                json!(format!("{base}/api/acceso/saml/{id}")),
                json!(format!("{base}/api/acceso/saml/{id}/metadatos")),
            )
        } else {
            (
                json!(format!("{base}/api/acceso/vuelta/{id}")),
                json!(false),
            )
        };
        v["ajustes"] = Value::Object(ajustes);
        v["hay_secreto"] = json!(hay_secreto);
        v["vuelta"] = vuelta;
        v["entidad"] = entidad;
    }
    Ok(lista)
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let bd = c.bd;
    let secretos = secretos(bd)?;
    let direccion = ajuste(bd, "direccion")?;
    let base = direccion.as_str().unwrap_or_default();
    let proveedores = proveedores(bd, base, &secretos)?;
    let mut correo = ajuste(bd, "correo")?
        .as_object()
        .cloned()
        .unwrap_or_default();
    correo.insert("hay_clave".into(), json!(secretos.contains("correo")));
    let condiciones = ajuste(bd, "condiciones")?;
    let aceptadas: i64 = bd.query_row(
        "SELECT COUNT(*) FROM personas WHERE rol<>'admin' AND condiciones>=?",
        [condiciones["version"].as_i64().unwrap_or(1)],
        |r| r.get(0),
    )?;
    let mantenimiento = ajuste(bd, "mantenimiento")?;
    let mut sesion = json!({"horas":12,"inactiva":120});
    if let Value::Object(datos) = ajuste(bd, "sesion")? {
        sesion
            .as_object_mut()
            .ok_or("Faltan los plazos.")?
            .extend(datos);
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({
            "local": ajuste(bd, "solo_externos")? != true,
            "direccion": base,
            "correo_obligatorio": ajuste(bd, "correo_obligatorio")?.as_array().cloned().unwrap_or_default(),
            "correo": correo,
            "proveedores": proveedores,
            "condiciones": condiciones.as_object().filter(|x| !x.is_empty()).map_or(
                json!({"activas":false,"texto":"","version":0}), |x| json!(x)),
            "mantenimiento": mantenimiento.as_object().filter(|x| !x.is_empty()).map_or(
                json!({"global":false,"texto":"","categorias":[]}), |x| json!(x)),
            "sesion": sesion,
            "aceptadas": aceptadas,
            "https": c.ficha_https,
            "cifrada": c.seguro,
        }),
        None,
    ))
}
