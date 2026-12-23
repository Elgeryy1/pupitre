//! Los metadatos SAML que se bajan de una dirección se renuevan cada día: el proveedor puede cambiar de certificado. De nombre, no.
use super::{
    guardar_proveedor::{Proveedor, anterior},
    *,
};
use std::time::Duration;

const DIA: f64 = 86400.;
const HORA: Duration = Duration::from_secs(3600);

/// Los activos con dirección que llevan más de un día sin mirarse.
fn viejos(bd: &Connection, ahora: f64) -> Result<Vec<(String, Proveedor, Value)>, Error> {
    let ids = bd
        .prepare("SELECT id FROM proveedores WHERE activo AND tipo='saml' ORDER BY creado,id")?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    let mut l = vec![];
    for id in ids {
        let Some(p) = anterior(bd, &id)? else {
            continue;
        };
        let cfg: Value = serde_json::from_str(&p.ajustes)?;
        if cfg["metadatos_url"].as_str().is_some_and(|u| !u.is_empty())
            && ahora - cfg["idp_cuando"].as_f64().unwrap_or_default() > DIA
        {
            l.push((id, p, cfg));
        }
    }
    Ok(l)
}

impl PortalSolo {
    /// Con la base suelta mientras contesta el proveedor. Si falla, se deja lo que había y se repite en la siguiente vuelta.
    fn renovar_saml(&self) -> Result<(), Error> {
        let lista = viejos(&self.estado()?.bd.0, segundos()?)?;
        for (id, antes, mut cfg) in lista {
            let texto = |k: &str| cfg[k].as_str().unwrap_or_default();
            let nuevo = http_proveedor::bajar(texto("metadatos_url"), texto("ca"))
                .and_then(|xml| leer_saml::leer(&xml));
            let Ok(idp) = nuevo else {
                eprintln!(
                    "No se han podido renovar los metadatos de «{}».",
                    antes.nombre
                );
                continue;
            };
            if idp["entityId"] != cfg["idp"]["entityId"] {
                eprintln!(
                    "Los metadatos de «{}» son de otro proveedor. Se conservan los de antes.",
                    antes.nombre
                );
                continue;
            }
            cfg["idp"] = idp;
            cfg["idp_cuando"] = json!(segundos()?);
            self.estado()?.bd.a_la_vez(|bd| {
                // Si administración lo ha cambiado entretanto, vale lo suyo.
                if anterior(bd, &id)?.as_ref() == Some(&antes) {
                    bd.execute(
                        "UPDATE proveedores SET ajustes=? WHERE id=?",
                        params![cfg.to_string(), id],
                    )?;
                }
                Ok(())
            })?;
        }
        Ok(())
    }

    pub(crate) fn vigilar_saml(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        let cada = std::env::var("VDI_PRUEBA_METADATOS_MS")
            .ok()
            .and_then(|v| v.parse().ok())
            .map_or(HORA, Duration::from_millis);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(cada).await;
                let Some(p) = portal.upgrade() else { break };
                if !matches!(
                    tokio::task::spawn_blocking(move || p.renovar_saml()).await,
                    Ok(Ok(()))
                ) {
                    eprintln!("No se han podido revisar los metadatos SAML.");
                }
            }
        });
    }
}
