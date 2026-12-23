//! Límites de velocidad generales y de cada categoría.
use super::*;
use pupitre::limites;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    (m == Method::POST && camino == ["limites"]).then(|| Ruta::nueva(Rol::Admin, poner))
}

fn poner(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    match limites::poner(c.bd, c.persona.rol, c.datos) {
        Ok(()) => {
            limites_vivos::encargar(c, None)?;
            Ok(Cambio::bien("Cambia los límites de velocidad"))
        }
        Err(limites::Error::Problema(m, s)) => Ok(Cambio::fallo(StatusCode::from_u16(s)?, m)),
        Err(e) => Err(e.interno()),
    }
}
