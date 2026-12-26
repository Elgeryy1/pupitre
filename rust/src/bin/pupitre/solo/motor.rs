//! Motor de pruebas. Nunca abre una conexión con el hipervisor.
use super::{
    Error,
    almacenes::{self, Almacenes},
    central::Encargo,
};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::File,
    io::{Read, Seek},
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::{Path, PathBuf},
    sync::Arc,
};

#[cfg(test)]
#[path = "motor_kvm.rs"]
mod kvm;

pub(crate) fn propio(prefijo: &str, nombre: &str) -> bool {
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

/// Una plantilla de fábrica. El firmware con logotipo empieza igual, pero no es de ninguna tabla.
pub(crate) fn de_fabrica(nombre: &str) -> bool {
    propio("base", nombre) && !nombre.starts_with("base-uefi-")
}

pub const GIB: i64 = 1 << 30;

#[derive(Clone)]
pub struct Medida {
    pub capacidad: i64,
    pub ocupado: i64,
}
/// Un disco cuyos bytes se pueden leer. El sello cambia con cada escritura.
pub struct Contenido {
    pub capacidad: i64,
    pub ocupado: u64,
    pub largo: u64,
    pub base: Option<String>,
    pub sello: String,
}
/// Nombre de la base que lleva escrita la cabecera de un qcow2.
pub(crate) fn base_escrita(primero: &[u8]) -> Option<String> {
    let numero = |r: std::ops::Range<usize>| {
        primero
            .get(r)
            .map(|b| b.iter().fold(0, |n, &x| n << 8 | usize::from(x)))
    };
    let (sitio, largo) = (numero(8..16)?, numero(16..20)?);
    if !primero.starts_with(b"QFI\xfb") || sitio == 0 || largo >= 1024 {
        return None;
    }
    let ruta = std::str::from_utf8(primero.get(sitio..sitio.checked_add(largo)?)?).ok()?;
    ruta.rsplit('/').next().map(str::to_owned)
}

/// Un qcow2 lleva escrita la ruta de su base en el primer bloque: aquí se le pone otra. Si la base que nombra no es `antes`, no vale.
pub(crate) fn con_base<R: Read>(
    mut f: R,
    antes: &str,
    ruta: &str,
) -> Result<impl Read + use<R>, Error> {
    let mut b = Vec::new();
    // qemu escribe la ruta al principio. Pedir más adelantaría la lectura de lo que se está copiando.
    f.by_ref().take(64 << 10).read_to_end(&mut b)?;
    if base_escrita(&b).as_deref() != Some(antes) {
        return Err("La base del disco no es la esperada.".into());
    }
    let numero = |r: std::ops::Range<usize>| {
        let n = b.get(r)?.iter().fold(0u64, |n, x| n << 8 | u64::from(*x));
        usize::try_from(n).ok()
    };
    let nuevo = ruta.as_bytes();
    let hueco = || {
        let (sitio, largo, bits) = (numero(8..16)?, numero(16..20)?, numero(20..24)?);
        let tope = b
            .len()
            .min(1 << u32::try_from(bits).ok().filter(|n| *n < 32)?);
        let fin = sitio.checked_add(largo.max(nuevo.len()))?;
        let vale = sitio > 0 && fin <= tope;
        // Si la ruta nueva es más larga, no puede pisar nada.
        (vale && b[(sitio + largo).min(fin)..fin].iter().all(|x| *x == 0)).then_some(sitio..fin)
    };
    let Some(hueco) = hueco() else {
        return Err("No se puede cambiar la base del disco: la ruta nueva no cabe.".into());
    };
    b[hueco.clone()].fill(0);
    b[hueco.start..hueco.start + nuevo.len()].copy_from_slice(nuevo);
    b[16..20].copy_from_slice(&u32::try_from(nuevo.len())?.to_be_bytes());
    Ok(std::io::Cursor::new(b).chain(f))
}

#[derive(Clone)]
pub struct Disco {
    pub medida: Medida,
    pub base: Option<String>,
    pub en_uso: bool,
}

pub trait Motor {
    /// Si no, cada orden ya está hecha al volver. Si tarda, se deja encargada y el estado dice qué falta.
    fn tarda(&self) -> bool {
        false
    }
    /// Si las órdenes para esa máquina se quedan encargadas. La de otro servidor, siempre.
    fn tarda_en(&self, _uuid: &str) -> bool {
        self.tarda()
    }
    /// Los demás servidores, si el motor los lleva.
    fn red(&self) -> Option<&std::sync::Arc<super::nodos::Red>> {
        None
    }
    /// Tiene una orden o una copia a medias.
    fn ocupado(&self, _clave: &str) -> bool {
        false
    }
    /// Qué hacer con un escritorio que se ha dejado a medias en esta transacción.
    fn retenido(&self, clave: &str) -> bool {
        self.ocupado(clave)
    }
    fn encargar(&mut self, _id: &str, _e: Encargo) {}
    fn encargado(&self, _id: &str) -> Option<Encargo> {
        None
    }
    /// Las colas de órdenes. Con el simulado no hay: todo está hecho al volver.
    fn colas(&self) -> Option<std::sync::Arc<super::colas::Cola>> {
        None
    }
    fn retirar(&mut self, _trabajo: i64) -> bool {
        false
    }
    /// Lo que un intento anterior dejó con ese nombre.
    fn borrar_resto(&mut self, nombre: &str) -> Result<(), Error> {
        self.borrar_disco(nombre)
    }
    /// Todos los discos del almacén, sean o no del portal.
    fn inventario(&self) -> Result<BTreeMap<String, Disco>, Error>;
    /// Bytes del almacén: total y libre.
    fn espacio(&self) -> Result<(i64, i64), Error>;
    /// Bytes del almacén donde está ese disco o, si aún no existe, del que le tocaría.
    fn espacio_de(&self, _nombre: &str) -> Result<(i64, i64), Error> {
        self.espacio()
    }
    /// Bytes del almacén de siempre.
    fn espacio_principal(&self) -> Result<(i64, i64), Error> {
        self.espacio()
    }
    /// El más justo de los almacenes en uso, para avisar a tiempo.
    fn espacio_minimo(&self) -> Result<(i64, i64), Error> {
        self.espacio()
    }
    /// Por qué no se puede usar ese disco: su almacén, o el de la base, no está montado.
    fn averia(&self, _nombre: &str) -> Option<String> {
        None
    }
    fn medida(&self, nombre: &str) -> Result<Medida, Error>;
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Result<(), Error>;
    /// El sistema de dentro dice qué bloques ya no usa.
    fn liberar(&mut self, uuid: &str, volumen: &str, windows: bool) -> Result<bool, Error>;
    fn prefijo(&self) -> &str;
    fn disco_vacio(&mut self, nombre: &str, gib: i64) -> Result<(), Error>;
    fn copiar_capa(&mut self, origen: &str, nuevo: &str) -> Result<(), Error>;
    /// Copia completa, sin base debajo: el disco de una versión de plantilla.
    fn copiar_disco(&mut self, origen: &str, nuevo: &str) -> Result<(), Error>;
    /// Las variables UEFI de una máquina parada, para una plantilla.
    fn copiar_vars(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        self.copiar_capa(origen, nuevo)
    }
    /// Quita del sistema encendido lo que no se puede repetir en otras máquinas.
    fn sin_identidad(&mut self, uuid: &str, windows: bool) -> Result<(), Error>;
    fn propio(&self, nombre: &str) -> bool;
    /// Falla si no se puede saber. Un fallo nunca significa que no esté.
    fn existe_disco(&self, nombre: &str) -> Result<bool, Error>;
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Result<(), Error>;
    fn borrar_disco(&mut self, nombre: &str) -> Result<(), Error>;
    /// Una plantilla de fábrica (`base-…`) apuntada en «sobrantes».
    fn borrar_base(&mut self, _nombre: &str) -> Result<(), Error> {
        Err("Volumen ajeno.".into())
    }
    fn encender(&mut self, uuid: &str, volumen: &str) -> Result<(), Error>;
    fn apagar(&mut self, uuid: &str) -> Result<(), Error>;
    fn forzar(&mut self, uuid: &str) -> Result<(), Error> {
        self.apagar(uuid)
    }
    fn reiniciar(&mut self, uuid: &str, forzar: bool) -> Result<(), Error>;
    /// Guarda su memoria en ese archivo del almacén y la para.
    fn suspender(&mut self, _uuid: &str, _archivo: &str) -> Result<(), Error> {
        Err("Este motor no puede suspender.".into())
    }
    /// La sigue donde estaba. `sello` es el de sus discos al guardarla: si han cambiado, no se carga.
    fn reanudar(
        &mut self,
        _uuid: &str,
        _volumen: &str,
        _archivo: &str,
        _sello: &str,
    ) -> Result<(), Error> {
        Err("Este motor no puede suspender.".into())
    }
    /// Pone sus límites de velocidad de ahora en la máquina en marcha.
    fn limitar(&mut self, _uuid: &str) -> Result<(), Error> {
        Ok(())
    }
    /// Deja sin cable las tarjetas de esos tipos (`network`, `udp`) y lo devuelve a las demás. Quien no pueda hacerlo tiene que decirlo.
    fn desenchufar(&mut self, _uuid: &str, _fuera: &[&str]) -> Result<(), Error> {
        Err("Este motor no puede cortar la red.".into())
    }
    /// Pone o quita en la máquina en marcha un disco aparte, en memoria, que da errores. Puede tardar.
    fn averiar_disco(&self, _uuid: &str, _poner: bool) -> Result<(), Error> {
        Err("Este motor no puede poner un disco que falle.".into())
    }
    /// Falla si no se puede saber. Un fallo nunca significa que estén paradas.
    fn en_marcha(&self) -> Result<BTreeSet<String>, Error>;
    /// La pantalla en pequeño, en JPEG. `None` si está parada o no hay imagen. Puede tardar: se llama sin retener el portal.
    fn miniatura(&self, _uuid: &str) -> Result<Option<Vec<u8>>, Error> {
        Ok(None)
    }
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
    /// Lo apagó su propio sistema.
    fn apagado_dentro(&self, _uuid: &str) -> bool {
        false
    }
    fn apagado_limpio(&self, _uuid: &str) -> Option<bool> {
        None
    }
    // Discos por trozos, para las copias. Leer y recibir pueden tardar: se llaman sobre una réplica, sin retener el portal.
    /// `None` si el disco existe pero no hay bytes que leer.
    fn contenido(&self, _nombre: &str) -> Result<Option<Contenido>, Error> {
        Ok(None)
    }
    fn leer_disco(&self, _nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        Err("No se puede leer el disco.".into())
    }
    /// Guarda un disco nuevo entero o no deja nada. No está en el almacén hasta `incorporar`.
    fn recibir(
        &self,
        _nombre: &str,
        _datos: &mut dyn Read,
        _base: Option<&str>,
    ) -> Result<(), Error> {
        Err("No se puede escribir el disco.".into())
    }
    /// Lo que medirá el archivo que se va a `recibir`, para reservar antes su sitio.
    fn prever(&self, _nombre: &str, _largo: u64) {}
    fn incorporar(
        &mut self,
        _nombre: &str,
        _capacidad: i64,
        _base: Option<&str>,
    ) -> Result<(), Error> {
        Err("No se puede añadir el disco.".into())
    }
    /// Quita lo recibido que no se ha llegado a incorporar. Un disco del almacén no se toca.
    fn descartar(&self, _nombre: &str) {}
    /// Como `leer_disco`, también para uno recibido que aún no cuenta.
    fn releer(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        self.leer_disco(nombre)
    }
}

/// Carpeta de VDI_DATOS con bytes de prueba, un archivo por disco. Nunca se crea aquí.
pub(super) const DISCOS_DE_PRUEBA: &str = "discos-de-prueba";

#[derive(Clone)]
pub struct Simulado {
    discos: Option<PathBuf>,
    prefijo: String,
    bases: BTreeMap<String, String>,
    tamanos: BTreeMap<String, i64>,
    vivos: BTreeMap<String, String>,
    apagados: BTreeSet<String>,
    /// De cada medio, solo el principio: es lo único que se vuelve a leer.
    crudos: BTreeMap<String, Arc<Vec<u8>>>,
    almacenes: Arc<Almacenes>,
    /// Solo para preguntar fuera de una petición: a qué escritorios de otro servidor se llega.
    pub(super) red: Option<Arc<super::nodos::Red>>,
}
const PRINCIPIO: usize = 40960;
// En una copia marcada, el inventario representa los discos de la simulación.
// No se deduce de él la cadena qcow2 real ni se abre ningún fichero.
pub(super) const REFERENCIAS:&str="SELECT volumen FROM plantillas UNION ALL SELECT nvram FROM plantillas
    UNION ALL SELECT volumen FROM escritorios UNION ALL SELECT disco2 FROM escritorios UNION ALL SELECT nvram FROM escritorios
    UNION ALL SELECT volumen FROM puntos UNION ALL SELECT volumen FROM puntos_disco2 UNION ALL SELECT volumen FROM medios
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
                "listo" | "apagando" | "guardando" | "arrancando" | "suspendiendo"
            ) {
                motor.vivos.insert(r.get(2)?, v);
            }
        }
        let mut s=bd.prepare("SELECT volumen,CASE WHEN disco_gb>0 THEN max(disco,disco_gb) ELSE max(disco,20) END FROM escritorios
            UNION ALL SELECT disco2,disco2_gb FROM escritorios WHERE disco2<>'' UNION ALL SELECT volumen,CASE WHEN disco>0 THEN disco ELSE 20 END FROM puntos
            UNION ALL SELECT volumen,gb FROM puntos_disco2 WHERE volumen<>''")?;
        for fila in s.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))? {
            let (nombre, gib) = fila?;
            motor.tamanos.insert(nombre, gib);
        }
        Ok(motor)
    }

    pub fn nuevo(discos: impl IntoIterator<Item = String>) -> Self {
        Self {
            red: None,
            bases: discos.into_iter().map(|n| (n, String::new())).collect(),
            prefijo: "vdi".into(),
            discos: None,
            vivos: BTreeMap::new(),
            tamanos: BTreeMap::new(),
            apagados: BTreeSet::new(),
            crudos: BTreeMap::new(),
            almacenes: Almacenes::ninguno(),
        }
    }
    pub(super) fn con_almacenes(mut self, a: Arc<Almacenes>) -> Self {
        self.almacenes = a;
        self
    }
    /// Apunta en qué almacén va un disco nuevo. Falla si el suyo no está montado.
    fn situar(&self, nuevo: &str, origen: Option<&str>) -> Result<(), Error> {
        if let Some(e) = origen.and_then(|o| self.almacenes.averia(o)) {
            return Err(e.into());
        }
        let hay: Vec<String> = self.bases.keys().cloned().collect();
        match self.almacenes.elegir(nuevo, origen, &self.prefijo, &hay) {
            Some(a) => {
                self.almacenes.estado(&a)?;
                self.almacenes.intencion(nuevo, &a);
            }
            None => self.almacenes.olvidar(nuevo),
        }
        Ok(())
    }

    /// Para ensayar un borrado sin tocar nada: los mismos discos, cada uno sobre el mismo de debajo.
    pub(super) fn de_inventario(discos: &BTreeMap<String, Disco>, prefijo: &str) -> Self {
        let mut m = Self::nuevo([]);
        m.prefijo = prefijo.into();
        let base = |d: &Disco| d.base.clone().unwrap_or_default();
        m.bases = discos.iter().map(|(n, d)| (n.clone(), base(d))).collect();
        m
    }

    pub(super) fn con_discos(mut self, datos: &Path) -> Self {
        let c = datos.join(DISCOS_DE_PRUEBA);
        self.discos = c.symlink_metadata().is_ok_and(|m| m.is_dir()).then_some(c);
        // Con bytes delante, la base es la que dice la cabecera.
        let escritas: Vec<_> = self
            .bases
            .keys()
            .filter_map(|n| {
                let mut primero = Vec::new();
                let f = File::open(self.archivo(n)?).ok()?;
                f.take(1 << 16).read_to_end(&mut primero).ok()?;
                let base = base_escrita(&primero).unwrap_or_default();
                primero.starts_with(b"QFI").then(|| (n.clone(), base))
            })
            .collect();
        self.bases.extend(escritas);
        self
    }
    /// Dónde estarían los bytes de un disco. El nombre nunca sale de la carpeta.
    fn archivo(&self, nombre: &str) -> Option<PathBuf> {
        let bueno = !nombre.starts_with('.')
            && nombre
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b));
        let de_mas = self.almacenes.donde(nombre);
        de_mas
            .and_then(|a| self.almacenes.carpeta(&a))
            .or_else(|| self.discos.clone())
            .filter(|_| bueno && !nombre.is_empty())
            .map(|c| c.join(nombre))
    }
    fn esta(&self, nombre: &str) -> bool {
        self.bases.contains_key(nombre)
    }
    fn quitar(&mut self, nombre: &str) -> Result<(), Error> {
        if self
            .vivos
            .values()
            .chain(self.bases.values())
            .any(|x| x == nombre)
        {
            return Err("El disco está en uso.".into());
        }
        if let Some(e) = self.almacenes.averia(nombre) {
            return Err(e.into());
        }
        self.bases.remove(nombre);
        self.tamanos.remove(nombre);
        self.crudos.remove(nombre);
        if let Some(ruta) = self.archivo(nombre) {
            // Y lo que dejó a medias una caída.
            let _ = std::fs::remove_file(ruta.with_file_name(format!(".{nombre}.a-medias")));
            let _ = std::fs::remove_file(ruta);
        }
        self.almacenes.olvidar(nombre);
        Ok(())
    }
}
/// ¿Es que el programa que mueve los escritorios no contesta o se ha caído? Lo dicen el portal y libvirt, cada uno a su manera.
pub(super) fn sin_motor(motivo: &str) -> bool {
    [
        "El programa que mueve los escritorios no contesta",
        "End of file while reading data",
        "Cannot recv data",
        "Cannot write data",
        "Failed to connect socket",
        "client socket is closed",
        "keepalive timeout",
    ]
    .iter()
    .any(|x| motivo.contains(x))
}
/// Las pruebas llenan el disco con un archivo: el motor simulado falla como con el almacén lleno.
fn lleno_de_prueba(archivo: &str) -> Result<(), Error> {
    if cfg!(debug_assertions) && std::env::var_os(archivo).is_some_and(|f| Path::new(&f).exists()) {
        return Err("error: cannot allocate: No space left on device".into());
    }
    Ok(())
}
impl Simulado {
    /// Las pruebas tiran el motor con un archivo: cada orden falla como con libvirt caído.
    fn contesta(&self) -> Result<(), Error> {
        if cfg!(debug_assertions)
            && std::env::var_os("VDI_PRUEBA_SIN_MOTOR").is_some_and(|f| Path::new(&f).exists())
        {
            return Err("error: End of file while reading data: Input/output error".into());
        }
        Ok(())
    }
}
impl Motor for Simulado {
    fn red(&self) -> Option<&Arc<super::nodos::Red>> {
        self.red.as_ref()
    }
    /// No tiene cables.
    fn desenchufar(&mut self, _uuid: &str, _fuera: &[&str]) -> Result<(), Error> {
        Ok(())
    }
    fn inventario(&self) -> Result<BTreeMap<String, Disco>, Error> {
        self.contesta()?;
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
        self.contesta()?;
        let principal = self.espacio_principal()?;
        let suyo = self.almacenes.uso(almacenes::USOS[0]);
        Ok(suyo
            .and_then(|a| self.almacenes.espacio(&a))
            .unwrap_or(principal))
    }
    fn espacio_principal(&self) -> Result<(i64, i64), Error> {
        self.contesta()?;
        // Las pruebas lo llenan con un archivo junto a la base.
        let lleno = cfg!(debug_assertions)
            && std::env::var_os("VDI_PRUEBA_LLENO").is_some_and(|f| Path::new(&f).exists());
        Ok((
            1_000_000_000_000,
            if lleno { 4 * GIB } else { 100_000_000_000 },
        ))
    }
    fn espacio_de(&self, nombre: &str) -> Result<(i64, i64), Error> {
        self.contesta()?;
        let a = if self.esta(nombre) {
            self.almacenes.donde(nombre)
        } else {
            self.almacenes.categoria(nombre)
        };
        match a.and_then(|a| self.almacenes.espacio(&a)) {
            Some(x) => Ok(x),
            None => self.espacio_principal(),
        }
    }
    fn espacio_minimo(&self) -> Result<(i64, i64), Error> {
        Ok(self.almacenes.minimo(self.espacio()?))
    }
    fn averia(&self, nombre: &str) -> Option<String> {
        let base = self.bases.get(nombre).filter(|b| !b.is_empty());
        self.almacenes
            .averia(nombre)
            .or_else(|| base.and_then(|b| self.almacenes.averia(b)))
    }
    fn medida(&self, nombre: &str) -> Result<Medida, Error> {
        self.contesta()?;
        if !self.esta(nombre) {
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
    fn liberar(&mut self, uuid: &str, _volumen: &str, _windows: bool) -> Result<bool, Error> {
        Ok(self.vivos.contains_key(uuid))
    }

    fn disco_vacio(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        self.contesta()?;
        if !self.propio(nombre) || self.esta(nombre) || !(1..=2048).contains(&gib) {
            return Err("Revisa el disco de destino.".into());
        }
        self.situar(nombre, None)?;
        self.bases.insert(nombre.into(), String::new());
        self.tamanos.insert(nombre.into(), gib);
        Ok(())
    }
    fn prefijo(&self) -> &str {
        &self.prefijo
    }
    fn copiar_capa(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        if self.esta(nuevo) || !self.propio(nuevo) || self.vivos.values().any(|v| v == origen) {
            return Err("Revisa los discos.".into());
        }
        let base = self
            .bases
            .get(origen)
            .ok_or("Falta el disco de origen.")?
            .clone();
        self.situar(nuevo, Some(origen))?;
        self.tamanos
            .insert(nuevo.into(), self.medida(origen)?.capacidad / GIB);
        self.bases.insert(nuevo.into(), base);
        if let (Some(o), Some(n)) = (self.archivo(origen), self.archivo(nuevo))
            && o.symlink_metadata().is_ok_and(|m| m.is_file())
        {
            std::fs::copy(o, n)?;
        }
        Ok(())
    }
    fn copiar_disco(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        self.copiar_capa(origen, nuevo)?;
        self.bases.insert(nuevo.into(), String::new());
        Ok(())
    }
    /// Aquí nadie las crea al encender: las de un escritorio nuevo no están en ningún sitio.
    fn copiar_vars(&mut self, _origen: &str, nuevo: &str) -> Result<(), Error> {
        if self.esta(nuevo) || !self.propio(nuevo) {
            return Err("Revisa el archivo de destino.".into());
        }
        self.situar(nuevo, None)?;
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
    fn existe_disco(&self, nombre: &str) -> Result<bool, Error> {
        self.contesta()?;
        Ok(self.esta(nombre))
    }
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Result<(), Error> {
        self.contesta()?;
        if !self.esta(base) || !self.propio(nuevo) || self.esta(nuevo) {
            return Err("Revisa el disco de origen y el de destino.".into());
        }
        if let Some(e) = self.almacenes.averia(base) {
            return Err(e.into());
        }
        self.situar(nuevo, None)?;
        self.tamanos
            .insert(nuevo.into(), self.medida(base)?.capacidad / GIB);
        self.bases.insert(nuevo.into(), base.into());
        Ok(())
    }
    fn borrar_disco(&mut self, nombre: &str) -> Result<(), Error> {
        if !self.propio(nombre) {
            return Err("Volumen ajeno.".into());
        }
        self.quitar(nombre)
    }
    fn borrar_base(&mut self, nombre: &str) -> Result<(), Error> {
        if !de_fabrica(nombre) {
            return Err("Volumen ajeno.".into());
        }
        self.quitar(nombre)
    }
    fn crudo(&mut self, nombre: &str, tam: i64) -> Result<(), Error> {
        if !self.propio(nombre) || self.esta(nombre) || tam <= 0 {
            return Err("Revisa el archivo de destino.".into());
        }
        self.bases.insert(nombre.into(), String::new());
        Ok(())
    }
    fn escribir(&mut self, nombre: &str, desde: i64, dato: &[u8]) -> Result<(), Error> {
        lleno_de_prueba("VDI_PRUEBA_SIN_SITIO")?;
        if !self.propio(nombre) || !self.esta(nombre) {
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
        self.contesta()?;
        if let Some(e) = self.averia(volumen) {
            return Err(e.into());
        }
        if !self.esta(volumen) || self.vivos.iter().any(|(u, v)| u != uuid && v == volumen) {
            return Err("Disco no disponible.".into());
        }
        self.apagados.remove(uuid);
        self.vivos.insert(uuid.into(), volumen.into());
        Ok(())
    }
    fn suspender(&mut self, uuid: &str, _archivo: &str) -> Result<(), Error> {
        self.contesta()?;
        self.vivos
            .remove(uuid)
            .map(drop)
            .ok_or_else(|| "El escritorio no está encendido.".into())
    }
    fn reanudar(
        &mut self,
        uuid: &str,
        volumen: &str,
        _archivo: &str,
        _sello: &str,
    ) -> Result<(), Error> {
        self.encender(uuid, volumen)
    }
    fn apagar(&mut self, uuid: &str) -> Result<(), Error> {
        self.contesta()?;
        if self.vivos.remove(uuid).is_some() {
            self.apagados.insert(uuid.into());
        }
        Ok(())
    }
    fn reiniciar(&mut self, uuid: &str, _forzar: bool) -> Result<(), Error> {
        self.contesta()?;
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
    fn averiar_disco(&self, uuid: &str, poner: bool) -> Result<(), Error> {
        if poner && !self.vivos.contains_key(uuid) {
            return Err("El escritorio no está encendido.".into());
        }
        Ok(())
    }
    fn en_marcha(&self) -> Result<BTreeSet<String>, Error> {
        self.contesta()?;
        Ok(self.vivos.keys().cloned().collect())
    }
    fn contenido(&self, nombre: &str) -> Result<Option<Contenido>, Error> {
        let capacidad = self.medida(nombre)?.capacidad;
        let Some(ruta) = self.archivo(nombre) else {
            return Ok(None);
        };
        let Some(m) = ruta.symlink_metadata().ok().filter(|m| m.is_file()) else {
            return Ok(None);
        };
        let mut primero = Vec::new();
        File::open(ruta)?.take(1 << 16).read_to_end(&mut primero)?;
        Ok(Some(Contenido {
            capacidad,
            ocupado: m.blocks() * 512,
            largo: m.len(),
            base: base_escrita(&primero).filter(|_| !nombre.contains("-medio-")),
            sello: format!(
                "{}.{:09}/{}.{:09}",
                m.mtime(),
                m.mtime_nsec(),
                m.ctime(),
                m.ctime_nsec()
            ),
        }))
    }
    fn leer_disco(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        // A quien copia, el fallo le llega a mitad, como al escribir lo que va leyendo.
        if let Err(e) = lleno_de_prueba("VDI_PRUEBA_SIN_SITIO_AL_LEER") {
            struct Falla(String);
            impl Read for Falla {
                fn read(&mut self, _: &mut [u8]) -> std::io::Result<usize> {
                    Err(std::io::Error::other(self.0.clone()))
                }
            }
            return Ok(Box::new(Falla(e.to_string())));
        }
        let ruta = self.archivo(nombre).ok_or("No hay bytes de ese disco.")?;
        Ok(Box::new(File::open(ruta)?))
    }
    fn recibir(&self, nombre: &str, datos: &mut dyn Read, base: Option<&str>) -> Result<(), Error> {
        if !self.esta(nombre) {
            self.situar(nombre, None)?;
        }
        let ruta = self
            .archivo(nombre)
            .filter(|_| !self.esta(nombre))
            .ok_or("El motor simulado no puede guardar ese disco.")?;
        let tmp = ruta.with_file_name(format!(".{nombre}.a-medias"));
        let _ = std::fs::remove_file(&tmp);
        let mut guardar = || -> Result<(), Error> {
            lleno_de_prueba("VDI_PRUEBA_SIN_SITIO")?;
            let mut f = File::options()
                .read(true)
                .write(true)
                .create_new(true)
                .mode(0o600)
                .open(&tmp)?;
            std::io::copy(datos, &mut f)?;
            f.sync_all()?;
            let mut primero = Vec::new();
            f.rewind()?;
            f.take(1 << 16).read_to_end(&mut primero)?;
            if base_escrita(&primero).as_deref() != base {
                return Err("La base del disco recuperado no es la esperada.".into());
            }
            Ok(std::fs::rename(&tmp, &ruta)?)
        };
        guardar().inspect_err(|_| {
            let _ = std::fs::remove_file(&tmp);
        })
    }
    fn descartar(&self, nombre: &str) {
        if let Some(ruta) = self.archivo(nombre).filter(|_| !self.esta(nombre)) {
            let _ = std::fs::remove_file(ruta);
        }
    }
    fn incorporar(
        &mut self,
        nombre: &str,
        capacidad: i64,
        base: Option<&str>,
    ) -> Result<(), Error> {
        if self.esta(nombre) || base.is_some_and(|b| !self.esta(b)) {
            return Err("Revisa el disco nuevo y su base.".into());
        }
        self.bases
            .insert(nombre.into(), base.unwrap_or_default().into());
        self.tamanos.insert(nombre.into(), capacidad / GIB);
        Ok(())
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
    assert!(m.en_marcha()?.contains("a"));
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

#[test]
fn cambia_la_base_escrita() -> Result<(), Error> {
    let hacer = |ruta: &[u8], despues: u8| {
        let mut b = vec![0; 70000];
        b[..4].copy_from_slice(b"QFI\xfb");
        b[14..16].copy_from_slice(&400u16.to_be_bytes());
        b[19] = ruta.len() as u8;
        b[23] = 16;
        b[400..400 + ruta.len()].copy_from_slice(ruta);
        b[400 + ruta.len()] = despues;
        b
    };
    let nombre = |r: &'static str| r.rsplit('/').next().unwrap_or(r);
    for (antes, nueva) in [
        ("/a/vdi-base", "/a/b"),
        ("/a/b", "/almacen/vdi-prueba-g0.qcow2"),
    ] {
        let mut sale = Vec::new();
        con_base(&hacer(antes.as_bytes(), 0)[..], nombre(antes), nueva)?.read_to_end(&mut sale)?;
        assert_eq!(sale, hacer(nueva.as_bytes(), 0));
    }
    // No hay sitio, no es un qcow2, no tiene base o la cabecera miente.
    assert!(con_base(&hacer(b"/a/b", 7)[..], "b", "/a/larga").is_err());
    let mut raro = hacer(b"/a/b", 0);
    raro[23] = 200;
    assert!(con_base(&raro[..], "b", "/a/c").is_err());
    raro[23] = 16;
    raro[8] = 255;
    assert!(con_base(&raro[..], "b", "/a/c").is_err());
    assert!(con_base(&b"QFI\xfb"[..], "b", "/a/c").is_err());
    assert!(con_base(&vec![0; 4096][..], "b", "/a/c").is_err());
    // Nombra otra base.
    assert!(con_base(&hacer(b"/a/b", 0)[..], "otra", "/a/c").is_err());
    Ok(())
}
