//! Baja de proveedores y sus vínculos, con retirada previa de credenciales.
use super::*;
use rusqlite::OptionalExtension;

impl PortalSolo {
    pub(super) fn borrar_proveedor(&self, huella: &str, id: &str) -> Result<Respuesta, Error> {
        let mut estado = self.estado()?;
        let mut secretos_antes = None;
        let resultado = estado.bd.a_la_vez(|bd| {
            let ahora = entrada::ahora()?;
            let cuenta = match self.autorizar(bd, huella, ahora, Rol::Admin, false, true)? {
                Ok((c, _)) => c,
                Err(r) => return Ok(r.unwrap_or_else(pendiente)),
            };
            let proveedor: Option<(String, bool)> = bd
                .query_row(
                    "SELECT nombre,activo FROM proveedores WHERE id=?",
                    [id],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )
                .optional()?;
            let Some((nombre, activo)) = proveedor else {
                return Ok(error(StatusCode::NOT_FOUND, "Ese proveedor no existe."));
            };
            if activo
                && sesion::ajuste(bd, "solo_externos")? == true
                && bd.query_row("SELECT COUNT(*) FROM proveedores WHERE activo", [], |r| {
                    r.get::<_, i64>(0)
                })? == 1
            {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Es la única forma de entrar que queda. Activa antes la contraseña del portal.",
                ));
            }
            if bd.execute("DELETE FROM proveedores WHERE id=?", [id])? != 1 {
                return Err("No se pudo borrar el proveedor.".into());
            }
            apuntar(
                bd,
                ahora,
                huella,
                cuenta.persona.id,
                &format!("Quita la forma de entrar «{nombre}»"),
            )?;
            let antes = secretos::leer(bd)?;
            let saml = format!("saml:{id}");
            if antes.contains_key(id) || antes.contains_key(&saml) {
                let mut mapa = antes.clone();
                mapa.remove(id);
                mapa.remove(&saml);
                // Guardar puede fallar después de sustituir el archivo.
                secretos_antes = Some(antes);
                secretos::guardar(bd, &mapa)?;
            }
            Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true})))
        });
        if resultado.is_err()
            && let Some(mapa) = secretos_antes
        {
            let bd = &estado.bd.0;
            // Solo se devuelve la credencial si la baja se ha revertido.
            if bd.is_autocommit()
                && bd.query_row(
                    "SELECT EXISTS(SELECT 1 FROM proveedores WHERE id=?)",
                    [id],
                    |r| r.get::<_, bool>(0),
                )?
            {
                secretos::guardar(bd, &mapa)?;
            }
        }
        resultado
    }
}
