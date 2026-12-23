//! Comprobaciones administrativas de un proveedor guardado.
use super::{
    guardar_proveedor::{self, Proveedor},
    *,
};
use std::{
    collections::BTreeMap,
    time::{Duration, Instant},
};

#[derive(Default)]
pub(super) struct OidcProbados(BTreeMap<String, (Proveedor, Instant)>);

fn bien_oidc() -> Respuesta {
    sesion::json_respuesta(
        StatusCode::OK,
        json!({"bien":"El proveedor responde y su configuración es correcta."}),
    )
}

impl PortalSolo {
    pub(super) fn probar_proveedor(
        &self,
        huella: &str,
        id: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let proveedor = {
            let estado = self.estado()?;
            let bd = &estado.bd.0;
            if let Err(r) =
                self.autorizar(bd, huella, entrada::ahora()?, Rol::Admin, false, true)?
            {
                return Ok(r.unwrap_or_else(pendiente));
            }
            let Some(proveedor) = guardar_proveedor::anterior(bd, id)? else {
                return Ok(error(StatusCode::NOT_FOUND, "Ese proveedor no existe."));
            };
            proveedor
        };
        let Some(datos) = datos else {
            return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
        };
        match proveedor.tipo.as_str() {
            "oidc" | "google" => self.probar_oidc(huella, id, proveedor),
            "ldap" => self.probar_ldap(huella, id, proveedor, &datos),
            "saml" => self.probar_saml(id, proveedor),
            _ => Ok(pendiente()),
        }
    }

    fn probar_saml(&self, id: &str, proveedor: Proveedor) -> Result<Respuesta, Error> {
        let estado = self.estado()?;
        let bd = &estado.bd.0;
        if guardar_proveedor::anterior(bd, id)?.as_ref() != Some(&proveedor) {
            return Ok(proveedor_cambiado());
        }
        let direccion = sesion::ajuste(bd, "direccion")?;
        let Some(base) = direccion.as_str().filter(|s| !s.is_empty()) else {
            return Ok(error(
                StatusCode::CONFLICT,
                "Falta poner la dirección del portal en «Acceso».",
            ));
        };
        let secreto = configuracion_acceso::secreto(bd, &format!("saml:{id}"))?;
        drop(estado);
        let cfg: Value = serde_json::from_str(&proveedor.ajustes)?;
        let vuelta = format!("{base}/api/acceso/saml/{id}");
        let portal = saml_peticion::Portal {
            ajustes: &cfg,
            vuelta: &vuelta,
            secreto: secreto.as_deref(),
        };
        let (uri, _) = portal.ida("prueba")?;
        let host = uri.host().ok_or("Falta el nombre del proveedor SAML.")?;
        let host = match host {
            url::Host::Ipv6(ip) => ip.to_string(),
            otro => otro.to_string(),
        };
        Ok(sesion::json_respuesta(
            StatusCode::OK,
            json!({"bien":format!("Configuración correcta. Se entra en {host}.")}),
        ))
    }

    fn probar_ldap(
        &self,
        huella: &str,
        id: &str,
        proveedor: Proveedor,
        datos: &Value,
    ) -> Result<Respuesta, Error> {
        let usuario = match reparto_externo::corto(&datos["usuario"], "el usuario", 128, false) {
            Ok(u) => u,
            Err(m) => return Ok(error(StatusCode::BAD_REQUEST, &m)),
        };
        let cfg = serde_json::from_str::<Value>(&proveedor.ajustes)?;
        let secreto = {
            let estado = self.estado()?;
            let bd = &estado.bd.0;
            if guardar_proveedor::anterior(bd, id)?.as_ref() != Some(&proveedor) {
                return Ok(proveedor_cambiado());
            }
            configuracion_acceso::secreto(bd, id)?
        };
        let Ok(_turno) = self.pruebas_ldap.try_acquire() else {
            return Ok(error(
                StatusCode::TOO_MANY_REQUESTS,
                "Ya se están probando varios directorios.",
            ));
        };
        let identidad = match ldap_leer::buscar(&cfg, secreto.as_deref(), usuario) {
            Ok(i) => i,
            Err(r) => return Ok(r),
        };
        let estado = self.estado()?;
        let bd = &estado.bd.0;
        if let Err(r) = self.autorizar(bd, huella, entrada::ahora()?, Rol::Admin, false, true)? {
            return Ok(r.unwrap_or_else(pendiente));
        }
        if guardar_proveedor::anterior(bd, id)?.as_ref() != Some(&proveedor) {
            return Ok(proveedor_cambiado());
        }
        let resultado = if let Some(i) = identidad {
            json!({
                "identidad": {"externo": i["externo"], "usuario": i["usuario"], "nombre": i["nombre"],
                              "correo": i["correo"], "grupos": i["grupos"]},
                "toca": atribuir_externo::atribuir(bd, &cfg, &i)?,
            })
        } else {
            json!({"mal":"El directorio responde, pero no encuentra a esa persona (o encuentra a varias)."})
        };
        Ok(sesion::json_respuesta(StatusCode::OK, resultado))
    }

    fn probar_oidc(
        &self,
        huella: &str,
        id: &str,
        proveedor: Proveedor,
    ) -> Result<Respuesta, Error> {
        let Ok(mut probados) = self.oidc_probados.try_lock() else {
            return Ok(error(
                StatusCode::TOO_MANY_REQUESTS,
                "Ya se está probando un proveedor.",
            ));
        };
        probados
            .0
            .retain(|_, (_, t)| t.elapsed() < Duration::from_secs(3600));
        if probados
            .0
            .get(id)
            .is_some_and(|(anterior, _)| anterior == &proveedor)
        {
            return Ok(bien_oidc());
        }
        let cfg = serde_json::from_str(&proveedor.ajustes)?;
        if let Err(r) = oidc_descubrir::descubrir(&cfg) {
            return Ok(r);
        }
        let estado = self.estado()?;
        let bd = &estado.bd.0;
        if let Err(r) = self.autorizar(bd, huella, entrada::ahora()?, Rol::Admin, false, true)? {
            return Ok(r.unwrap_or_else(pendiente));
        }
        if guardar_proveedor::anterior(bd, id)?.as_ref() != Some(&proveedor) {
            return Ok(proveedor_cambiado());
        }
        probados
            .0
            .insert(id.to_owned(), (proveedor, Instant::now()));
        Ok(bien_oidc())
    }
}

fn proveedor_cambiado() -> Respuesta {
    error(
        StatusCode::CONFLICT,
        "El proveedor ha cambiado. Vuelve a abrir sus ajustes.",
    )
}
