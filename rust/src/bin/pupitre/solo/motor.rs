//! Motor de pruebas. Nunca abre una conexión con el hipervisor.
use super::Error;
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
};

#[cfg(test)]
#[path = "motor_kvm.rs"]
mod kvm;

pub(super) fn propio(prefijo: &str, nombre: &str) -> bool {
    !prefijo.is_empty()
        && nombre
            .strip_prefix(prefijo)
            .and_then(|s| s.strip_prefix('-'))
            .is_some_and(|s| !s.is_empty())
        && nombre.len() <= 255
        && nombre
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
}

pub const GIB: i64 = 1 << 30;

pub struct Medida {
    pub capacidad: i64,
    pub ocupado: i64,
}

pub struct Disco {
    pub medida: Medida,
    pub base: Option<String>,
    pub en_uso: bool,
}

pub trait Motor {
    /// Todos los discos del almacén, sean o no del portal.
    fn inventario(&self) -> Result<BTreeMap<String, Disco>, Error>;
    /// Bytes del almacén: total y libre.
    fn espacio(&self) -> Result<(i64, i64), Error>;
    fn medida(&self, nombre: &str) -> Result<Medida, Error>;
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Result<(), Error>;
    fn liberar(&mut self, uuid: &str) -> Result<bool, Error>;
    fn prefijo(&self) -> &str;
    fn disco_vacio(&mut self, nombre: &str, gib: i64) -> Result<(), Error>;
    fn copiar_capa(&mut self, origen: &str, nuevo: &str) -> Result<(), Error>;
    /// Copia completa, sin base debajo: el disco de una versión de plantilla.
    fn copiar_disco(&mut self, origen: &str, nuevo: &str) -> Result<(), Error>;
    /// Quita del sistema encendido lo que no se puede repetir en otras máquinas.
    fn sin_identidad(&mut self, uuid: &str, windows: bool) -> Result<(), Error>;
    fn propio(&self, nombre: &str) -> bool;
    fn existe_disco(&self, nombre: &str) -> bool;
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Result<(), Error>;
    fn borrar_disco(&mut self, nombre: &str) -> Result<(), Error>;
    fn encender(&mut self, uuid: &str, volumen: &str) -> Result<(), Error>;
    fn apagar(&mut self, uuid: &str) -> Result<(), Error>;
    fn forzar(&mut self, uuid: &str) -> Result<(), Error> {
        self.apagar(uuid)
    }
    fn reiniciar(&mut self, uuid: &str, forzar: bool) -> Result<(), Error>;
    fn en_marcha(&self) -> BTreeSet<String>;
    /// Archivo sin formato para un medio. Se escribe seguido y se lee para reconocerlo.
    fn crudo(&mut self, _nombre: &str, _tam: i64) -> Result<(), Error> {
        Err("Este motor no guarda medios.".into())
    }
    fn escribir(&mut self, _nombre: &str, _desde: i64, _dato: &[u8]) -> Result<(), Error> {
        Err("Este motor no guarda medios.".into())
    }
    fn leer(&self, _nombre: &str, _desde: i64, _largo: i64) -> Result<Vec<u8>, Error> {
        Err("Este motor no guarda medios.".into())
    }
    fn olvidar_tpm(&mut self, _uuid: &str) -> Result<(), Error> {
        Err("Este motor no guarda TPM.".into())
    }
    // Ningún aviso de apagado equivale a un final desconocido.
    fn apagado_limpio(&self, _uuid: &str) -> Option<bool> {
        None
    }
}

#[derive(Clone)]
pub struct Simulado {
    prefijo: String,
    bases: BTreeMap<String, String>,
    tamanos: BTreeMap<String, i64>,
    vivos: BTreeMap<String, String>,
    apagados: BTreeSet<String>,
    /// De cada medio, solo el principio: es lo único que se vuelve a leer.
    crudos: BTreeMap<String, Arc<Vec<u8>>>,
}
const PRINCIPIO: usize = 40960;
// En una copia marcada, el inventario representa los discos de la simulación.
// No se deduce de él la cadena qcow2 real ni se abre ningún fichero.
pub(super) const REFERENCIAS:&str="SELECT volumen FROM plantillas UNION ALL SELECT nvram FROM plantillas
    UNION ALL SELECT volumen FROM escritorios UNION ALL SELECT disco2 FROM escritorios UNION ALL SELECT nvram FROM escritorios
    UNION ALL SELECT volumen FROM puntos UNION ALL SELECT volumen FROM medios
    UNION ALL SELECT disco FROM maquinas_entregadas WHERE borrada IS NULL
    UNION ALL SELECT disco2 FROM maquinas_entregadas WHERE borrada IS NULL
    UNION ALL SELECT nvram FROM maquinas_entregadas WHERE borrada IS NULL";

impl Simulado {
    pub(super) fn desde_base(bd: &rusqlite::Connection) -> Result<Self, Error> {
        let sql = format!(
            "SELECT volumen FROM ({REFERENCIAS} UNION ALL SELECT volumen FROM sobrantes) WHERE volumen<>''"
        );
        let discos = bd
            .prepare(&sql)?
            .query_map([], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?;
        let mut motor = Self::nuevo(discos);
        motor.prefijo = std::env::var("VDI_PREFIJO").unwrap_or_else(|_| "vdi".into());
        let mut s=bd.prepare("SELECT e.volumen,p.volumen,e.uuid,e.estado FROM escritorios e JOIN plantillas p ON e.plantilla=p.id")?;
        let mut filas = s.query([])?;
        while let Some(r) = filas.next()? {
            let v: String = r.get(0)?;
            let base: String = r.get(1)?;
            if !base.is_empty() && base != v {
                motor.bases.insert(v.clone(), base);
            }
            if matches!(
                r.get::<_, String>(3)?.as_str(),
                "listo" | "apagando" | "guardando" | "arrancando"
            ) {
                motor.vivos.insert(r.get(2)?, v);
            }
        }
        let mut s=bd.prepare("SELECT volumen,CASE WHEN disco_gb>0 THEN max(disco,disco_gb) ELSE max(disco,20) END FROM escritorios
            UNION ALL SELECT disco2,disco2_gb FROM escritorios WHERE disco2<>'' UNION ALL SELECT volumen,CASE WHEN disco>0 THEN disco ELSE 20 END FROM puntos")?;
        for fila in s.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))? {
            let (nombre, gib) = fila?;
            motor.tamanos.insert(nombre, gib);
        }
        Ok(motor)
    }

    pub fn nuevo(discos: impl IntoIterator<Item = String>) -> Self {
        Self {
            bases: discos.into_iter().map(|n| (n, String::new())).collect(),
            prefijo: "vdi".into(),
            vivos: BTreeMap::new(),
            tamanos: BTreeMap::new(),
            apagados: BTreeSet::new(),
            crudos: BTreeMap::new(),
        }
    }
}
impl Motor for Simulado {
    fn inventario(&self) -> Result<BTreeMap<String, Disco>, Error> {
        self.bases
            .iter()
            .map(|(n, base)| {
                let disco = Disco {
                    medida: self.medida(n)?,
                    base: (!base.is_empty()).then(|| base.clone()),
                    en_uso: self.vivos.values().any(|v| v == n),
                };
                Ok((n.clone(), disco))
            })
            .collect()
    }
    // Lo mismo que el motor de mentira de Python.
    fn espacio(&self) -> Result<(i64, i64), Error> {
        Ok((1_000_000_000_000, 100_000_000_000))
    }
    fn medida(&self, nombre: &str) -> Result<Medida, Error> {
        if !self.existe_disco(nombre) {
            return Err("Falta el disco.".into());
        }
        let gib = self.tamanos.get(nombre).copied().unwrap_or(20);
        Ok(Medida {
            capacidad: gib.checked_mul(GIB).ok_or("Capacidad no válida.")?,
            ocupado: 0,
        })
    }
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        if !self.propio(nombre)
            || !(1..=2048).contains(&gib)
            || self.medida(nombre)?.capacidad >= gib * GIB
            || self
                .vivos
                .values()
                .chain(self.bases.values())
                .any(|v| v == nombre)
        {
            return Err("No se puede ampliar el disco.".into());
        }
        self.tamanos.insert(nombre.to_string(), gib);
        Ok(())
    }
    fn liberar(&mut self, uuid: &str) -> Result<bool, Error> {
        Ok(self.vivos.contains_key(uuid))
    }

    fn disco_vacio(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        if !self.propio(nombre) || self.existe_disco(nombre) || !(1..=2048).contains(&gib) {
            return Err("Revisa el disco de destino.".into());
        }
        self.bases.insert(nombre.into(), String::new());
        self.tamanos.insert(nombre.into(), gib);
        Ok(())
    }
    fn prefijo(&self) -> &str {
        &self.prefijo
    }
    fn copiar_capa(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        if self.existe_disco(nuevo)
            || !self.propio(nuevo)
            || self.vivos.values().any(|v| v == origen)
        {
            return Err("Revisa los discos.".into());
        }
        let base = self
            .bases
            .get(origen)
            .ok_or("Falta el disco de origen.")?
            .clone();
        self.tamanos
            .insert(nuevo.into(), self.medida(origen)?.capacidad / GIB);
        self.bases.insert(nuevo.into(), base);
        Ok(())
    }
    fn copiar_disco(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        self.copiar_capa(origen, nuevo)?;
        self.bases.insert(nuevo.into(), String::new());
        Ok(())
    }
    fn sin_identidad(&mut self, uuid: &str, _windows: bool) -> Result<(), Error> {
        if !self.vivos.contains_key(uuid) {
            return Err("El escritorio no está encendido.".into());
        }
        Ok(())
    }
    fn propio(&self, nombre: &str) -> bool {
        propio(&self.prefijo, nombre)
    }
    fn existe_disco(&self, nombre: &str) -> bool {
        self.bases.contains_key(nombre)
    }
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Result<(), Error> {
        if !self.existe_disco(base) || !self.propio(nuevo) || self.existe_disco(nuevo) {
            return Err("Revisa el disco de origen y el de destino.".into());
        }
        self.tamanos
            .insert(nuevo.into(), self.medida(base)?.capacidad / GIB);
        self.bases.insert(nuevo.into(), base.into());
        Ok(())
    }
    fn borrar_disco(&mut self, nombre: &str) -> Result<(), Error> {
        if !self.propio(nombre) {
            return Err("Volumen ajeno.".into());
        }
        if self
            .vivos
            .values()
            .chain(self.bases.values())
            .any(|x| x == nombre)
        {
            return Err("El disco está en uso.".into());
        }
        self.bases.remove(nombre);
        self.tamanos.remove(nombre);
        self.crudos.remove(nombre);
        Ok(())
    }
    fn crudo(&mut self, nombre: &str, tam: i64) -> Result<(), Error> {
        if !self.propio(nombre) || self.existe_disco(nombre) || tam <= 0 {
            return Err("Revisa el archivo de destino.".into());
        }
        self.bases.insert(nombre.into(), String::new());
        Ok(())
    }
    fn escribir(&mut self, nombre: &str, desde: i64, dato: &[u8]) -> Result<(), Error> {
        if !self.propio(nombre) || !self.existe_disco(nombre) {
            return Err("Falta el archivo.".into());
        }
        let desde = usize::try_from(desde)?;
        if desde < PRINCIPIO {
            let fin = PRINCIPIO.min(desde + dato.len());
            let c = Arc::make_mut(self.crudos.entry(nombre.into()).or_default());
            if c.len() < fin {
                c.resize(fin, 0);
            }
            c[desde..fin].copy_from_slice(&dato[..fin - desde]);
        }
        Ok(())
    }
    fn leer(&self, nombre: &str, desde: i64, largo: i64) -> Result<Vec<u8>, Error> {
        let (desde, largo) = (usize::try_from(desde)?, usize::try_from(largo)?);
        let c = self.crudos.get(nombre).ok_or("Falta el archivo.")?;
        Ok(c.iter().skip(desde).take(largo).copied().collect())
    }
    fn olvidar_tpm(&mut self, _uuid: &str) -> Result<(), Error> {
        Ok(())
    }
    fn encender(&mut self, uuid: &str, volumen: &str) -> Result<(), Error> {
        if !self.existe_disco(volumen) || self.vivos.iter().any(|(u, v)| u != uuid && v == volumen)
        {
            return Err("Disco no disponible.".into());
        }
        self.apagados.remove(uuid);
        self.vivos.insert(uuid.into(), volumen.into());
        Ok(())
    }
    fn apagar(&mut self, uuid: &str) -> Result<(), Error> {
        if self.vivos.remove(uuid).is_some() {
            self.apagados.insert(uuid.into());
        }
        Ok(())
    }
    fn reiniciar(&mut self, uuid: &str, _forzar: bool) -> Result<(), Error> {
        let volumen = self
            .vivos
            .get(uuid)
            .ok_or("El escritorio no está encendido.")?
            .clone();
        self.apagar(uuid)?;
        self.encender(uuid, &volumen)
    }
    fn apagado_limpio(&self, uuid: &str) -> Option<bool> {
        self.apagados.contains(uuid).then_some(true)
    }
    fn en_marcha(&self) -> BTreeSet<String> {
        self.vivos.keys().cloned().collect()
    }
}

#[test]
fn respeta_bases_y_discos_abiertos() -> Result<(), Error> {
    let mut m = Simulado::nuevo(["vdi-base".into()]);
    for nombre in [
        "otro-disco",
        "vdi-",
        "vdi-/ruta",
        "vdi-../otro",
        r"vdi-uno\dos",
    ] {
        assert!(m.borrar_disco(nombre).is_err());
        assert!(m.disco_desde("vdi-base", nombre).is_err());
    }
    m.disco_desde("vdi-base", "vdi-uno")?;
    m.encender("a", "vdi-uno")?;
    assert!(m.en_marcha().contains("a"));
    assert!(m.encender("b", "vdi-uno").is_err());
    assert!(m.borrar_disco("vdi-uno").is_err());
    assert!(m.copiar_disco("vdi-uno", "vdi-dos").is_err());
    m.apagar("a")?;
    assert!(m.sin_identidad("a", false).is_err());
    m.copiar_disco("vdi-uno", "vdi-dos")?;
    assert!(m.copiar_disco("vdi-uno", "vdi-dos").is_err());
    assert_eq!(m.bases["vdi-dos"], "");
    assert!(m.borrar_disco("vdi-base").is_err());
    m.borrar_disco("vdi-uno")?;
    m.borrar_disco("vdi-base")?;
    assert!(m.encender("a", "vdi-uno").is_err());
    Ok(())
}
