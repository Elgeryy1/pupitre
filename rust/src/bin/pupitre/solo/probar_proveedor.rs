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
            if datos.is_none() {
                return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
            }
            let Some(proveedor) = guardar_proveedor::anterior(bd, id)? else {
                return Ok(error(StatusCode::NOT_FOUND, "Ese proveedor no existe."));
            };
            proveedor
        };
        match proveedor.tipo.as_str() {
            "oidc" | "google" => self.probar_oidc(huella, id, proveedor),
            _ => Ok(pendiente()),
        }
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
            return Ok(error(
                StatusCode::CONFLICT,
                "El proveedor ha cambiado. Vuelve a abrir sus ajustes.",
            ));
        }
        probados
            .0
            .insert(id.to_owned(), (proveedor, Instant::now()));
        Ok(bien_oidc())
    }
}
