//! Alta y edición de proveedores LDAP, Google y OIDC.
use super::*;
use rusqlite::OptionalExtension;
use std::collections::BTreeMap;

#[derive(Clone, PartialEq)]
pub(super) struct Proveedor {
    pub(super) tipo: String,
    pub(super) activo: bool,
    pub(super) ajustes: String,
    pub(super) nombre: String,
}

pub(super) fn anterior(bd: &Connection, id: &str) -> Result<Option<Proveedor>, Error> {
    Ok(bd
        .query_row(
            "SELECT tipo,activo,ajustes,nombre FROM proveedores WHERE id=?",
            [id],
            |r| {
                Ok(Proveedor {
                    tipo: r.get(0)?,
                    activo: r.get(1)?,
                    ajustes: r.get(2)?,
                    nombre: r.get(3)?,
                })
            },
        )
        .optional()?)
}

pub(super) fn id_nuevo(bd: &Connection, mapa: &BTreeMap<String, String>) -> Result<String, Error> {
    for _ in 0..4 {
        let id = base16ct::lower::encode_string(&rand::random::<[u8; 5]>());
        if !mapa.contains_key(&id)
            && !mapa.contains_key(&format!("saml:{id}"))
            && anterior(bd, &id)?.is_none()
        {
            return Ok(id);
        }
    }
    Err("No se pudo asignar un identificador de proveedor.".into())
}

impl PortalSolo {
    pub(super) fn guardar_proveedor(
        &self,
        huella: &str,
        id: Option<&str>,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let saml = if let Some(id) = id {
            anterior(&self.estado()?.bd.0, id)?.is_some_and(|p| p.tipo == "saml")
        } else {
            datos.as_ref().is_some_and(|d| d["tipo"] == "saml")
        };
        if saml {
            return self.guardar_saml(huella, id, datos);
        }
        let mut estado = self.estado()?;
        let mut retirado = None;
        let mut publicar = None;
        let resultado = estado.bd.a_la_vez(|bd| {
            let ahora = entrada::ahora()?;
            let cuenta = match self.autorizar(bd, huella, ahora, Rol::Admin, false, true)? {
                Ok((c, _)) => c,
                Err(r) => return Ok(r.unwrap_or_else(pendiente)),
            };
            let Some(datos) = datos else {
                return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
            };
            let previo = match id {
                Some(id) => {
                    let Some(previo) = anterior(bd, id)? else {
                        return Ok(error(StatusCode::NOT_FOUND, "Ese proveedor no existe."));
                    };
                    Some(previo)
                }
                None => None,
            };
            let tipo = previo.as_ref().map(|p| p.tipo.as_str()).or_else(|| datos["tipo"].as_str());
            let tipo = match tipo {
                Some(tipo @ ("ldap" | "oidc" | "google")) => tipo,
                Some("saml") => return Ok(error(StatusCode::CONFLICT, "El proveedor ha cambiado. Vuelve a abrir sus ajustes.")),
                _ => return Ok(error(StatusCode::BAD_REQUEST, "Elige el tipo de proveedor.")),
            };
            let nombre = match claves::texto(&datos, "nombre", "el nombre", 40) {
                Ok(nombre) => nombre,
                Err(m) => return Ok(error(StatusCode::BAD_REQUEST, &m)),
            };
            let activo = datos["activo"] == true;
            let previos = previo.as_ref().map(|p| serde_json::from_str(&p.ajustes)).transpose()?.unwrap_or(Value::Null);
            let entrada = &datos["ajustes"];
            let mut config = match reparto_externo::reparto(bd, entrada, &previos)? {
                Ok(c) => c,
                Err(r) => return Ok(r),
            };
            if let Err(r) = config_proveedor::propios(tipo, entrada, &mut config) {
                return Ok(r);
            }
            if tipo != "ldap" && activo && sesion::ajuste(bd, "direccion")?.as_str().is_none_or(str::is_empty) {
                return Ok(error(StatusCode::CONFLICT, "Falta poner la dirección del portal en «Acceso»."));
            }
            if !activo
                && previo.as_ref().is_some_and(|p| p.activo)
                && sesion::ajuste(bd, "solo_externos")? == true
                && bd.query_row("SELECT COUNT(*) FROM proveedores WHERE activo", [], |r| r.get::<_, i64>(0))? == 1
            {
                return Ok(error(StatusCode::CONFLICT, "Es la única forma de entrar que queda. Activa antes la contraseña del portal."));
            }
            let mapa = secretos::leer(bd)?;
            let id = match id {
                Some(id) => id.to_owned(),
                None => id_nuevo(bd, &mapa)?,
            };
            let destino: &[_] = if tipo == "ldap" {
                &["servidor", "puerto", "cifrado", "comprobar", "ca"]
            } else {
                &["emisor", "ca"]
            };
            let cambia = previo.is_some() && destino.iter().any(|k| previos[k] != config[k]);
            let antigua = mapa.get(&id);
            let nueva = match secretos::peticion(&datos, "secreto", antigua.filter(|s| !s.is_empty()).map(String::as_str), cambia) {
                Ok(c) => c,
                Err(r) => return Ok(r),
            };
            bd.execute(
                "INSERT INTO proveedores VALUES(?,?,?,?,?,?)
                 ON CONFLICT(id) DO UPDATE SET nombre=excluded.nombre,activo=excluded.activo,ajustes=excluded.ajustes",
                params![id, tipo, nombre, activo, config.to_string(), ahora],
            )?;
            let verbo = if previo.is_some() { "Cambia" } else { "Añade" };
            apuntar(bd, ahora, huella, cuenta.persona.id, &format!("{verbo} la forma de entrar «{nombre}»"))?;
            if nueva.as_ref() != antigua {
                let mut mapa_nuevo = mapa.clone();
                mapa_nuevo.remove(&id);
                if cambia && antigua.is_some() {
                    retirado = Some((id.clone(), previo.as_ref().map(|p| p.ajustes.clone()), mapa));
                    secretos::guardar(bd, &mapa_nuevo)?;
                }
                if let Some(nueva) = nueva {
                    mapa_nuevo.insert(id.clone(), nueva);
                    publicar = Some(mapa_nuevo);
                } else if !cambia {
                    publicar = Some(mapa_nuevo);
                }
            }
            let codigo = if previo.is_some() { StatusCode::OK } else { StatusCode::CREATED };
            Ok(sesion::json_respuesta(codigo, json!({"id":id})))
        });
        if resultado.is_ok() {
            if let Some(mapa) = publicar {
                secretos::guardar(&estado.bd.0, &mapa)?;
            }
        } else if let Some((id, previos, mapa)) = retirado
            && estado.bd.0.is_autocommit()
            && anterior(&estado.bd.0, &id)?.map(|p| p.ajustes) == previos
        {
            secretos::guardar(&estado.bd.0, &mapa)?;
        }
        resultado
    }
}
