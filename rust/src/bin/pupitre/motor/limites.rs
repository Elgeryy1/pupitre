//! Límites de velocidad en una máquina en marcha. Traduce `Limites.aplicar`.
use super::maquinas::{Maquina, Maquinas, Res};
use pupitre::limites::{self, Dominio, Error, Valores};

struct EnMarcha(Box<dyn Maquina>);
impl Dominio for EnMarcha {
    fn xml(&self) -> Result<String, Error> {
        self.0.xml().map_err(Error::Motor)
    }
    fn cambiar_red_en_vivo(&mut self, mac: &str, datos: &Valores) -> Result<(), Error> {
        self.0.limitar_red(mac, datos).map_err(Error::Motor)
    }
    fn cambiar_disco_en_vivo(&mut self, disco: &str, datos: &Valores) -> Result<(), Error> {
        self.0.limitar_disco(disco, datos).map_err(Error::Motor)
    }
}
impl Maquinas {
    /// Si está parada no hay nada que hacer. Si no es nuestra, falla.
    pub fn limitar(&self, uuid: &str, x: &Valores) -> Res<()> {
        let mut d = self.propia(uuid)?.map(EnMarcha);
        let d = d.as_mut().map(|d| d as &mut dyn Dominio);
        limites::aplicar(x, d).map_err(Error::interno)
    }
}
