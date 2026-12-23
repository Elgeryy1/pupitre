use super::*;
use pupitre::horarios::{Error as Fallo, Horarios};

pub(super) fn ruta(metodo: &Method, camino: &[&str]) -> Option<Ruta> {
    match (metodo, camino) {
        (&Method::POST, ["festivos"]) => Some(Ruta::nueva(Rol::Admin, poner)),
        _ => None,
    }
}

fn poner(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    match Horarios::nuevo(c.bd).poner_festivos(&c.datos["fechas"]) {
        Ok(()) => Ok(Cambio::bien("Cambia los días sin horarios")),
        Err(Fallo::Problema(m, codigo)) => Ok(Cambio::fallo(StatusCode::from_u16(codigo)?, &m)),
        Err(Fallo::Base(e)) => Err(e.into()),
        Err(Fallo::Datos(e)) => Err(e.into()),
    }
}
