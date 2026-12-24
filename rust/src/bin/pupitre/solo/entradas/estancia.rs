//! Alguien dentro de un escritorio, por SSH o con escritorio remoto. Cuenta como una pantalla abierta mientras exista.
use super::*;

pub(super) struct Estancia {
    pub viva: Arc<permisos::Viva>,
    _sitio: directo::Sitio,
}
impl Estancia {
    /// Apunta que entra. Va en la misma transacción que comprueba el permiso.
    pub fn entrar(
        portal: &Arc<PortalSolo>,
        c: &Contexto<'_>,
        m: &Maquina,
        viva: Arc<permisos::Viva>,
        anuncio: &str,
    ) -> Res<Self> {
        let que = format!("{anuncio} «{}» de {}", m.nombre, m.usuario);
        let visor = match viva.que {
            permisos::Que::Ssh(_) => "ssh",
            _ => "rdp",
        };
        let Some(sitio) = directo::Sitio::sin_pantalla(portal, c, &m.id, m.dueno, (&que, visor))?
        else {
            return no(429, "Hay demasiadas conexiones a este escritorio.");
        };
        // Por SSH queda apuntado también lo propio.
        if matches!(viva.que, permisos::Que::Ssh(_)) && c.persona.id == m.dueno {
            anotar(c, &que)?;
        }
        Ok(Self {
            viva,
            _sitio: sitio,
        })
    }
}
