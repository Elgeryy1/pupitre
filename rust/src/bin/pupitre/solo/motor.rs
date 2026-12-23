//! Motor de pruebas. Nunca abre una conexión con el hipervisor.
use super::Error;
use std::collections::{BTreeMap, BTreeSet};

pub trait Motor {
    fn existe_disco(&self, nombre: &str) -> bool;
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Result<(), Error>;
    fn borrar_disco(&mut self, nombre: &str) -> Result<(), Error>;
    fn encender(&mut self, uuid: &str, volumen: &str) -> Result<(), Error>;
    fn apagar(&mut self, uuid: &str);
    fn en_marcha(&self) -> BTreeSet<String>;
}

#[derive(Clone, Default)]
pub struct Simulado {
    bases: BTreeMap<String, String>,
    vivos: BTreeMap<String, String>,
}
impl Simulado {
    pub fn nuevo(discos: impl IntoIterator<Item = String>) -> Self {
        Self {
            bases: discos.into_iter().map(|n| (n, String::new())).collect(),
            ..Self::default()
        }
    }
}
impl Motor for Simulado {
    fn existe_disco(&self, nombre: &str) -> bool {
        self.bases.contains_key(nombre)
    }
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Result<(), Error> {
        if !self.existe_disco(base) || nuevo.is_empty() || self.existe_disco(nuevo) {
            return Err("Revisa el disco de origen y el de destino.".into());
        }
        self.bases.insert(nuevo.into(), base.into());
        Ok(())
    }
    fn borrar_disco(&mut self, nombre: &str) -> Result<(), Error> {
        if self
            .vivos
            .values()
            .chain(self.bases.values())
            .any(|x| x == nombre)
        {
            return Err("El disco está en uso.".into());
        }
        self.bases.remove(nombre);
        Ok(())
    }
    fn encender(&mut self, uuid: &str, volumen: &str) -> Result<(), Error> {
        if !self.existe_disco(volumen) || self.vivos.iter().any(|(u, v)| u != uuid && v == volumen)
        {
            return Err("Disco no disponible.".into());
        }
        self.vivos.insert(uuid.into(), volumen.into());
        Ok(())
    }
    fn apagar(&mut self, uuid: &str) {
        self.vivos.remove(uuid);
    }
    fn en_marcha(&self) -> BTreeSet<String> {
        self.vivos.keys().cloned().collect()
    }
}

#[test]
fn respeta_bases_y_discos_abiertos() -> Result<(), Error> {
    let mut m = Simulado::nuevo(["base".into()]);
    m.disco_desde("base", "uno")?;
    m.encender("a", "uno")?;
    assert!(m.en_marcha().contains("a"));
    assert!(m.encender("b", "uno").is_err());
    assert!(m.borrar_disco("uno").is_err());
    m.apagar("a");
    assert!(m.borrar_disco("base").is_err());
    m.borrar_disco("uno")?;
    m.borrar_disco("base")?;
    assert!(m.encender("a", "uno").is_err());
    Ok(())
}
