//! Discos del almacén de libvirt. Traduce esa mitad de `vdi/motor.py` con las firmas del trait `Motor`.
//! Aún no está conectado al portal: solo lo usa `pupitre motor discos`, siempre sobre `test:///default`.
use super::{Enlace, Error, Plazos, almacenes::Varios, libvirt as c_libvirt, maquinas::codigo};
use crate::solo::{
    almacenes::Almacenes,
    motor::{Contenido, Disco, GIB, Medida, base_escrita, con_base},
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt,
    fs::File,
    io::{self, BufRead, Read, Write},
    sync::{Arc, Mutex, MutexGuard, PoisonError},
    time::{Duration, Instant},
};
use virt::{
    connect::Connect, error::Error as Fallo, storage_pool::StoragePool, storage_vol::StorageVol,
    stream::Stream, sys,
};
use xmltree::Element;

type Res<T> = Result<T, Error>;
const TROZO: usize = 262_120; // lo máximo que cabe en un mensaje de libvirt
const CABECERA: u64 = 1 << 20;
/// Un volumen sin formato tiene esto escrito solo si se acabó de llenar.
pub const MARCA: usize = 64;
/// Lo que se lee de una vez a la memoria: un firmware entero cabe de sobra.
const TOPE_LECTURA: usize = 16 << 20;

/// Otro disco es una capa sobre este, o aún se está escribiendo. Más adelante se podrá borrar.
#[derive(Debug)]
pub struct EnUso(String);
impl fmt::Display for EnUso {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}
impl std::error::Error for EnUso {}

/// Desde dónde y cuántos bytes.
pub type Tramo = (u64, u64);
/// Las pocas llamadas a libvirt que hacen falta. Las pruebas ponen aquí una carpeta.
pub trait Pozo: Send + Sync {
    fn xml(&self) -> Res<String>;
    fn nombres(&self) -> Res<Vec<String>>;
    /// XML de cada volumen. Se salta los que desaparecen mientras se lista.
    fn fichas(&self) -> Res<Vec<String>>;
    fn ficha(&self, nombre: &str) -> Res<String>;
    /// Con `de`, copia el contenido completo de ese volumen.
    fn crear(&self, xml: &str, de: Option<&str>) -> Res<()>;
    fn borrar(&self, nombre: &str) -> Res<()>;
    fn ampliar(&self, nombre: &str, bytes: u64) -> Res<()>;
    fn refrescar(&self) -> Res<()>;
    /// Sin tramo, el volumen entero por una conexión propia: uno largo no ocupa la de los demás. El largo de un tramo nunca es cero:
    /// para libvirt sería hasta el final.
    fn bajar(&self, nombre: &str, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>>;
    fn subir(&self, nombre: &str, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>>;
    /// Como un tramo de `subir`, pero abierto mucho rato: va por una conexión propia, que se corta si libvirt deja de contestar.
    fn verter(&self, nombre: &str, tramo: Tramo) -> Res<Box<dyn Flujo>>;
}
pub trait Flujo: Send {
    fn recibir(&mut self, b: &mut [u8]) -> Res<usize>;
    fn mandar(&mut self, b: &[u8]) -> Res<usize>;
    fn hueco(&mut self, largo: usize) -> Res<()>;
    fn acabar(self: Box<Self>) -> Res<()>;
    fn abortar(self: Box<Self>);
}

pub struct Libvirt {
    uri: String,
    pozo: String,
    enlace: Enlace<Connect>,
    /// La carpeta de un almacén de más: su pozo se define y se inicia cuando hace falta, nunca solo al arrancar el equipo.
    carpeta: Option<String>,
    /// Los saludos sin contestar que aguanta la conexión de un disco entero.
    saludos: u32,
}
/// Para lo que no atiende a nadie más, como una restauración: cuánto se espera a un libvirt que no contesta. Con el disco
/// del equipo ocupado se han visto más de 20 segundos, y los plazos del portal (10 y 15) cortaban a medias.
const PACIENCIA: Duration = Duration::from_secs(600);
const SALUDOS_PACIENTE: u32 = 120; // uno cada 5 segundos
impl Libvirt {
    fn paciente(mut self) -> Self {
        let uri = self.uri.clone();
        let abrir = move || c_libvirt::conectar_con(&uri, SALUDOS_PACIENTE);
        self.enlace = Enlace::nuevo(abrir, super::viva);
        self.enlace.limite = PACIENCIA;
        self.saludos = SALUDOS_PACIENTE;
        self
    }
    /// Una conexión para un solo disco. Abrirla tiene plazo, como la compartida.
    fn abrir(&self) -> Res<Connect> {
        // Si la compartida no contesta, tampoco se deja otro hilo esperando.
        self.enlace.c()?;
        let uri = self.uri.clone();
        let saludos = self.saludos;
        let abrir = move || c_libvirt::conectar_con(&uri, saludos);
        let mut e = Enlace::nuevo(abrir, super::viva);
        e.limite = self.enlace.limite;
        e.c()
    }
    fn nuevo(uri: &str, pozo: &str, carpeta: Option<String>) -> Self {
        let direccion = uri.to_owned();
        Self {
            uri: uri.into(),
            pozo: pozo.into(),
            enlace: Enlace::nuevo(move || c_libvirt::conectar(&direccion), super::viva),
            carpeta,
            saludos: c_libvirt::SALUDOS_LARGA,
        }
    }
    /// Libvirt reparte las llamadas de cada hilo.
    fn pozo(&self) -> Res<StoragePool> {
        let c = self.enlace.c()?;
        match &self.carpeta {
            None => Ok(c.lookup_storage_pool_by_name(&self.pozo)?),
            Some(carpeta) => self.de_carpeta(&c, carpeta),
        }
    }
    fn de_carpeta(&self, c: &Connect, carpeta: &str) -> Res<StoragePool> {
        if let Ok(p) = c.lookup_storage_pool_by_name(&self.pozo) {
            if carpeta_de(&p)? == carpeta {
                if !p.is_active()? {
                    p.create(0)?;
                }
                return Ok(p);
            }
            // La carpeta del almacén ha cambiado en la configuración.
            if p.is_active()? {
                p.destroy()?;
            }
            p.undefine()?;
        }
        let x = format!(
            "<pool type='dir'><name>{}</name><target><path>{}</path></target></pool>",
            escapar(&self.pozo),
            escapar(carpeta)
        );
        let p = c.define_storage_pool_xml(&x, 0)?;
        p.create(0)?;
        Ok(p)
    }
    /// El disco que se copia: de este pozo, o de otro si se da su ruta entera.
    fn original(&self, p: &StoragePool, de: &str) -> Res<StorageVol> {
        let Some((carpeta, nombre)) = de.rsplit_once('/') else {
            return Ok(p.lookup_storage_vol_by_name(de)?);
        };
        for otro in self.enlace.c()?.list_all_storage_pools(0)? {
            if otro.is_active()? && carpeta_de(&otro)? == carpeta {
                return Ok(otro.lookup_storage_vol_by_name(nombre)?);
            }
        }
        Err("No se encuentra el almacén del disco de origen.".into())
    }
    fn volumen(&self, nombre: &str) -> Res<StorageVol> {
        Ok(self.pozo()?.lookup_storage_vol_by_name(nombre)?)
    }
    fn flujo(
        &self,
        nombre: &str,
        propia: Option<Connect>,
        empezar: impl FnOnce(&StorageVol, &Stream) -> Result<(), Fallo>,
    ) -> Res<Box<dyn Flujo>> {
        let c = propia.map_or_else(|| self.enlace.c(), Ok)?;
        let pozo = match &self.carpeta {
            None => c.lookup_storage_pool_by_name(&self.pozo)?,
            Some(carpeta) => self.de_carpeta(&c, carpeta)?,
        };
        let v = pozo.lookup_storage_vol_by_name(nombre)?;
        let s = Stream::new(&c, 0)?;
        empezar(&v, &s)?;
        Ok(Box::new(s))
    }
}
fn carpeta_de(p: &StoragePool) -> Res<String> {
    let x = Element::parse(p.xml_desc(0)?.as_bytes())?;
    Ok(texto(&x, "target/path").unwrap_or_default())
}
impl Pozo for Libvirt {
    fn xml(&self) -> Res<String> {
        Ok(self.pozo()?.xml_desc(0)?)
    }
    fn nombres(&self) -> Res<Vec<String>> {
        // La otra llamada del paquete `virt` se queda en 1024 nombres sin decirlo.
        let l = self.pozo()?.list_all_volumes(0)?;
        l.iter().map(|v| Ok(v.name()?)).collect()
    }
    fn fichas(&self) -> Res<Vec<String>> {
        let mut res = Vec::new();
        for v in self.pozo()?.list_all_volumes(0)? {
            match v.xml_desc(0) {
                Ok(x) => res.push(x),
                Err(e) if e.code().to_raw() == sys::VIR_ERR_NO_STORAGE_VOL => {}
                Err(e) => return Err(e.into()),
            }
        }
        Ok(res)
    }
    fn ficha(&self, nombre: &str) -> Res<String> {
        Ok(self.volumen(nombre)?.xml_desc(0)?)
    }
    fn crear(&self, xml: &str, de: Option<&str>) -> Res<()> {
        let p = self.pozo()?;
        match de {
            None => StorageVol::create_xml(&p, xml, 0)?,
            Some(o) => StorageVol::create_xml_from(&p, xml, &self.original(&p, o)?, 0)?,
        };
        Ok(())
    }
    fn borrar(&self, nombre: &str) -> Res<()> {
        Ok(self.volumen(nombre)?.delete(0)?)
    }
    fn ampliar(&self, nombre: &str, bytes: u64) -> Res<()> {
        Ok(self.volumen(nombre)?.resize(bytes, 0)?)
    }
    fn refrescar(&self) -> Res<()> {
        Ok(self.pozo()?.refresh(0)?)
    }
    fn bajar(&self, nombre: &str, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>> {
        let (desde, largo) = tramo.unwrap_or_default();
        let propia = tramo.is_none().then(|| self.abrir()).transpose()?;
        self.flujo(nombre, propia, |v, s| v.download(s, desde, largo, 0))
    }
    fn subir(&self, nombre: &str, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>> {
        let (desde, largo) = tramo.unwrap_or_default();
        let modo = match tramo {
            None => sys::VIR_STORAGE_VOL_UPLOAD_SPARSE_STREAM,
            Some(_) => 0,
        };
        let entero = tramo.is_none_or(|t| t.1 > TOPE_LECTURA as u64);
        let propia = entero.then(|| self.abrir()).transpose()?;
        self.flujo(nombre, propia, |v, s| v.upload(s, desde, largo, modo))
    }
    fn verter(&self, nombre: &str, (desde, largo): Tramo) -> Res<Box<dyn Flujo>> {
        let propia = Some(c_libvirt::conectar(&self.uri)?);
        self.flujo(nombre, propia, |v, s| v.upload(s, desde, largo, 0))
    }
}
// El flujo guarda su propia referencia a la conexión.
impl Flujo for Stream {
    fn recibir(&mut self, b: &mut [u8]) -> Res<usize> {
        Ok(self.recv(b)?.try_into()?)
    }
    fn mandar(&mut self, b: &[u8]) -> Res<usize> {
        Ok(self.send(b)?.try_into()?)
    }
    fn hueco(&mut self, largo: usize) -> Res<()> {
        Ok(c_libvirt::hueco(self, largo.try_into()?)?)
    }
    fn acabar(self: Box<Self>) -> Res<()> {
        Ok(self.finish()?)
    }
    fn abortar(self: Box<Self>) {
        let _ = self.abort();
    }
}

/// Un flujo que no llega a acabar se aborta siempre, también si se suelta a medias.
struct Cauce(Option<Box<dyn Flujo>>);
impl Cauce {
    fn flujo(&mut self) -> Res<&mut Box<dyn Flujo>> {
        Ok(self.0.as_mut().ok_or("El disco se ha dejado a medias.")?)
    }
    fn acabar(&mut self) -> Res<()> {
        self.0
            .take()
            .ok_or("El disco se ha dejado a medias.")?
            .acabar()
    }
}
impl Drop for Cauce {
    fn drop(&mut self) {
        if let Some(f) = self.0.take() {
            f.abortar();
        }
    }
}
fn enviar(flujo: &mut dyn Flujo, mut dato: &[u8]) -> Res<()> {
    while !dato.is_empty() {
        match flujo.mandar(&dato[..dato.len().min(TROZO)])? {
            0 => return Err("El almacén no admite más datos.".into()),
            x => dato = dato.get(x..).ok_or("Respuesta del almacén no válida.")?,
        }
    }
    Ok(())
}
/// Todo lo que mande el flujo. El tope se mira antes de guardar cada trozo.
pub(super) fn vaciar(flujo: Box<dyn Flujo>, tope: usize, demasiado: &str) -> Res<Vec<u8>> {
    let (mut cauce, mut b, mut res) = (Cauce(Some(flujo)), vec![0; TROZO], vec![]);
    loop {
        let n = cauce.flujo()?.recibir(&mut b)?;
        if n == 0 {
            cauce.acabar()?;
            return Ok(res);
        }
        if res.len() + n > tope {
            return Err(demasiado.into());
        }
        res.extend_from_slice(&b[..n]);
    }
}
/// Un disco entero, a tramos. De una vez no: el hilo de avisos de libvirt recoge lo que llega aunque nadie lo lea, y con un
/// destino lento (otro servidor, una copia comprimida) el disco entero acaba en la memoria.
struct Lector {
    pozo: Arc<dyn Pozo>,
    nombre: String,
    cauce: Cauce,
    desde: u64,
    /// Lo que ha llegado del tramo abierto.
    del_tramo: u64,
    fin: bool,
    roto: bool,
}
impl Lector {
    /// El final lo marca un tramo que llega corto, no la medida que dio libvirt antes de empezar.
    fn seguir(&mut self, b: &mut [u8]) -> Res<usize> {
        const TRAMO: u64 = TOPE_LECTURA as u64;
        while !self.fin {
            if self.cauce.0.is_none() {
                let tramo = (self.desde, TRAMO);
                self.cauce = Cauce(Some(self.pozo.bajar(&self.nombre, Some(tramo))?));
            }
            let tope = b.len().min(TROZO);
            let n = self.cauce.flujo()?.recibir(&mut b[..tope])?;
            if n > 0 {
                self.desde += u64::try_from(n)?;
                self.del_tramo += u64::try_from(n)?;
                return Ok(n);
            }
            self.cauce.acabar()?;
            self.fin = self.del_tramo < TRAMO;
            self.del_tramo = 0;
        }
        Ok(0)
    }
}
impl Read for Lector {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        if b.is_empty() {
            return Ok(0);
        }
        if self.roto {
            return Err(io::Error::other("El disco se ha dejado a medias."));
        }
        self.seguir(b).map_err(|e| {
            (self.cauce, self.roto) = (Cauce(None), true);
            io::Error::other(e)
        })
    }
}

pub(super) struct Ficha {
    nombre: String,
    pub ruta: String,
    pub capacidad: i64,
    ocupado: i64,
    pub largo: i64,
    /// La ruta entera de la capa de debajo.
    pub base: Option<String>,
    sello: Option<String>,
}
fn texto(x: &Element, camino: &str) -> Option<String> {
    let mut x = x;
    for paso in camino.split('/') {
        x = x.get_child(paso)?;
    }
    x.get_text().map(|t| t.into_owned())
}
/// Un ISO o un disquete no depende de nada, diga lo que diga su cabecera.
pub(super) fn es_medio(nombre: &str) -> bool {
    nombre.contains("-medio-")
}
pub(super) fn sin_carpeta(ruta: &str) -> &str {
    ruta.rsplit('/').next().unwrap_or(ruta)
}
impl Ficha {
    fn leer(xml: &str) -> Res<Self> {
        let x = Element::parse(xml.as_bytes())?;
        let n = |k| texto(&x, k).map_or(Ok(0), |t| t.trim().parse::<i64>());
        let (nombre, ocupado) = (texto(&x, "name").unwrap_or_default(), n("allocation")?);
        let fecha = |k: &str| texto(&x, &format!("target/timestamps/{k}"));
        Ok(Self {
            ruta: texto(&x, "target/path").unwrap_or_default(),
            capacidad: n("capacity")?,
            ocupado,
            largo: match n("physical")? {
                0 => ocupado,
                largo => largo,
            },
            base: texto(&x, "backingStore/path").filter(|_| !es_medio(&nombre)),
            sello: fecha("mtime")
                .zip(fecha("ctime"))
                .map(|(m, c)| format!("{m}/{c}")),
            nombre,
        })
    }
    pub(super) fn base(&self) -> Option<&str> {
        self.base.as_deref().map(sin_carpeta)
    }
    /// La parte del sello que cambia al escribir. La otra cambia también cuando libvirt le pone el dueño a una base.
    fn escrito(&self) -> Option<&str> {
        self.sello.as_deref()?.split('/').next()
    }
    fn sello(&self) -> Res<&str> {
        Ok(self
            .sello
            .as_deref()
            .ok_or("El almacén no dice cuándo ha cambiado el disco.")?)
    }
}

pub(super) fn escapar(t: &str) -> String {
    t.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}
const CAMBIADO: &str = "El disco ha cambiado mientras se copiaba.";
const PROPIO: &str = "<permissions><mode>0600</mode></permissions>";
/// `permisos` y `base` son XML ya hecho. El nombre se escapa aquí.
fn xml(nombre: &str, unidad: &str, tam: i64, tipo: &str, permisos: &str, base: &str) -> String {
    format!(
        "<volume><name>{}</name><capacity unit='{unidad}'>{tam}</capacity><target><format type='{tipo}'/>{permisos}</target>{base}</volume>",
        escapar(nombre)
    )
}
fn bytes(gib: i64) -> Res<i64> {
    Ok(gib.checked_mul(GIB).ok_or("Capacidad no válida.")?)
}
/// Identificadores de `libvirt-qemu` y del grupo `kvm`, si están en este servidor.
fn cuentas() -> Option<(u32, u32)> {
    let buscar = |archivo, nombre| {
        let lineas = std::fs::read_to_string(archivo).ok()?;
        let campos = lineas.lines().map(|l| l.split(':').collect::<Vec<_>>());
        let mut suyos = campos.filter(|c| c[0] == nombre);
        suyos.next()?.get(2)?.parse().ok()
    };
    Some((
        buscar("/etc/passwd", "libvirt-qemu")?,
        buscar("/etc/group", "kvm")?,
    ))
}
pub(super) fn cerrar<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}
/// Llena el trozo salvo que se acabe el origen: así los huecos no dependen de cómo lleguen los datos.
fn llenar(datos: &mut dyn Read, b: &mut [u8]) -> io::Result<usize> {
    let mut n = 0;
    while n < b.len() {
        match datos.read(&mut b[n..]) {
            Ok(0) => break,
            Ok(x) => n += x,
            Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
            Err(e) => return Err(e),
        }
    }
    Ok(n)
}

/// Disco que está en el almacén pero aún no cuenta.
struct Obra {
    base: Option<String>,
    fase: Fase,
}
#[derive(PartialEq)]
enum Fase {
    Escribiendo,
    /// Recibido y comprobado, a la espera de `incorporar`.
    Entero,
    /// Ha fallado y no se ha podido quitar. Solo se puede borrar.
    Roto,
}
type Obras = BTreeMap<String, Obra>;

/// Las réplicas comparten conexión, cerrojo y discos en obra.
#[derive(Clone)]
pub struct Almacen {
    pozo: Arc<dyn Pozo>,
    prefijo: String,
    cuentas: Option<(u32, u32)>,
    reg: Arc<Almacenes>,
    /// Crear una capa y borrar un disco no se cruzan: los dos retienen este cerrojo. Una copia larga solo lo toma para apuntarse.
    capas: Arc<Mutex<Obras>>,
    /// Lo que medirá el archivo de cada disco que está por recibirse.
    previstos: Arc<Mutex<BTreeMap<String, u64>>>,
    /// Reservar entero todo lo que luego se escribe a trozos. Lo hace el del portal; el de diagnóstico crea como el servidor de antes,
    /// con el que se compara.
    reserva: bool,
    plazo: Duration,
    tramos: Plazos,
}
impl Almacen {
    pub fn nuevo(uri: &str, pozo: &str, prefijo: &str) -> Self {
        let pozo = Libvirt::nuevo(uri, pozo, None);
        Self::sobre(Arc::new(pozo), prefijo, cuentas())
    }
    /// Para las órdenes de consola que mueven discos enteros: nadie más espera, y cortar a medias es lo peor.
    pub fn paciente(uri: &str, pozo: &str, prefijo: &str) -> Self {
        let pozo = Libvirt::nuevo(uri, pozo, None).paciente();
        Self::sobre(Arc::new(pozo), prefijo, cuentas())
    }
    /// Una pregunta suelta, sin plazo: para saber cuánto tarda en contestar. Qué conteste da igual.
    pub fn preguntar(uri: &str) {
        let _ = c_libvirt::conectar_con(uri, SALUDOS_PACIENTE).map(|c| c.lib_version());
    }
    /// Con los almacenes de más que permite la configuración.
    pub fn con_almacenes(uri: &str, pozo: &str, prefijo: &str, reg: Arc<Almacenes>) -> Self {
        let principal = Arc::new(Libvirt::nuevo(uri, pozo, None));
        let (uri, pozo, suyo) = (uri.to_owned(), pozo.to_owned(), reg.clone());
        let abrir = move |nombre: &str| -> Res<Arc<dyn Pozo>> {
            let carpeta = suyo
                .carpeta(nombre)
                .ok_or("Ese almacén no está permitido.")?;
            let marca = suyo.marca(nombre).ok_or("Ese almacén no está preparado.")?;
            let pozo = format!("{pozo}-a{}", &marca[..marca.len().min(8)]);
            let carpeta = carpeta.to_string_lossy().into_owned();
            Ok(Arc::new(Libvirt::nuevo(&uri, &pozo, Some(carpeta))))
        };
        let varios = Varios::nuevo(principal, reg.clone(), prefijo, Box::new(abrir));
        let mut a = Self::sobre(Arc::new(varios), prefijo, cuentas());
        (a.reg, a.reserva) = (reg, true);
        a
    }
    fn sobre(pozo: Arc<dyn Pozo>, prefijo: &str, cuentas: Option<(u32, u32)>) -> Self {
        Self {
            pozo,
            prefijo: prefijo.into(),
            cuentas,
            reg: Almacenes::ninguno(),
            capas: Arc::default(),
            previstos: Arc::default(),
            reserva: false,
            plazo: Duration::from_secs(300),
            tramos: Plazos::nuevos("El almacén no contesta. Espera un momento.", 60),
        }
    }

    /// Para los diagnósticos sobre `test:///default`: allí el dueño de un disco da igual y el equipo puede no tener esas cuentas.
    pub(super) fn con_cuentas(&mut self, uid: &str, gid: &str) -> Res<()> {
        self.cuentas = Some((uid.parse()?, gid.parse()?));
        Ok(())
    }

    // Consultas
    pub(super) fn ficha(&self, nombre: &str) -> Res<Ficha> {
        Ficha::leer(&self.pozo.ficha(nombre)?)
    }
    fn fichas(&self) -> Res<Vec<Ficha>> {
        self.pozo.fichas()?.iter().map(|x| Ficha::leer(x)).collect()
    }
    /// Todos los discos ya terminados. `en_marcha` son los que tiene abiertos alguna máquina: aquí no se puede saber.
    pub fn inventario(&self, en_marcha: &BTreeSet<String>) -> Res<BTreeMap<String, Disco>> {
        let obras = cerrar(&self.capas);
        let terminados = self
            .fichas()?
            .into_iter()
            .filter(|x| !obras.contains_key(&x.nombre));
        Ok(terminados
            .map(|x| {
                let disco = Disco {
                    medida: Medida {
                        capacidad: x.capacidad,
                        ocupado: x.ocupado,
                    },
                    base: x.base().map(str::to_owned),
                    en_uso: en_marcha.contains(&x.nombre),
                };
                (x.nombre, disco)
            })
            .collect())
    }
    pub fn refrescar(&self) -> Res<()> {
        self.pozo.refrescar()
    }
    pub fn medida(&self, nombre: &str) -> Res<Medida> {
        let x = self.ficha(nombre)?;
        Ok(Medida {
            capacidad: x.capacidad,
            ocupado: x.ocupado,
        })
    }
    pub fn contenido(&self, nombre: &str) -> Res<Option<Contenido>> {
        let x = self.ficha(nombre)?;
        Ok(Some(Contenido {
            capacidad: x.capacidad,
            ocupado: x.ocupado.try_into()?,
            largo: x.largo.try_into()?,
            base: x.base().map(str::to_owned),
            sello: x.sello()?.to_owned(),
        }))
    }
    /// Los nombres de todo lo que hay, también lo que está a medias.
    pub(super) fn nombres(&self) -> Res<Vec<String>> {
        self.pozo.nombres()
    }
    /// Un disco a medias aún no existe.
    pub fn existe_disco(&self, nombre: &str) -> Res<bool> {
        let obras = cerrar(&self.capas);
        Ok(!obras.contains_key(nombre) && self.pozo.nombres()?.iter().any(|n| n == nombre))
    }
    /// Bytes de la carpeta del almacén: total y libre.
    pub fn espacio(&self) -> Res<(i64, i64)> {
        let x = Element::parse(self.pozo.xml()?.as_bytes())?;
        let carpeta = texto(&x, "target/path").ok_or("El almacén no tiene carpeta.")?;
        let d = rustix::fs::statvfs(carpeta)?;
        let medir = |bloques: u64| i64::try_from(d.f_frsize.saturating_mul(bloques));
        Ok((medir(d.f_blocks)?, medir(d.f_bavail)?))
    }

    pub(super) fn almacenes(&self) -> &Arc<Almacenes> {
        &self.reg
    }

    /// Antes de `recibir` o `subir`: lo que medirá el archivo. El sitio se reserva entero antes de mandar el primer byte,
    /// porque libvirt se cae o se queda colgado si el almacén se llena mientras le llega un disco.
    pub fn prever(&self, nombre: &str, largo: u64) {
        cerrar(&self.previstos).insert(nombre.into(), largo);
    }

    // Crear. Sin refrescar nunca el pozo: libvirt lo rechaza mientras copia una plantilla.
    fn permisos_plantilla(&self) -> Res<String> {
        let (dueno, grupo) = self
            .cuentas
            .ok_or("Falta la cuenta libvirt-qemu o el grupo kvm.")?;
        Ok(format!(
            "<permissions><mode>0400</mode><owner>{dueno}</owner><group>{grupo}</group></permissions>"
        ))
    }
    fn sin_obras(obras: &Obras, nombres: &[&str]) -> Res<()> {
        match nombres.iter().find(|n| obras.contains_key(**n)) {
            Some(n) => Err(EnUso(format!("{n} no está terminado")).into()),
            None => Ok(()),
        }
    }
    /// Capa nueva sobre la plantilla, tan grande como ella o de `gib` si es más. Si ya está, no hace nada.
    pub fn disco_desde(&self, base: &str, nuevo: &str, gib: i64) -> Res<()> {
        let obras = cerrar(&self.capas);
        Self::sin_obras(&obras, &[base, nuevo])?;
        if self.pozo.nombres()?.iter().any(|n| n == nuevo) {
            return Ok(());
        }
        let b = self.ficha(base)?;
        let debajo = format!(
            "<backingStore><path>{}</path><format type='qcow2'/></backingStore>",
            escapar(&b.ruta)
        );
        let tam = b.capacidad.max(bytes(gib)?);
        self.pozo
            .crear(&xml(nuevo, "bytes", tam, "qcow2", PROPIO, &debajo), None)
    }
    pub fn disco_vacio(&self, nuevo: &str, gib: i64) -> Res<()> {
        Self::sin_obras(&cerrar(&self.capas), &[nuevo])?;
        if self.pozo.nombres()?.iter().any(|n| n == nuevo) {
            return Ok(());
        }
        let x = xml(nuevo, "GiB", gib, "qcow2", PROPIO, "");
        let x = x.replacen("<target>", "<allocation>0</allocation><target>", 1);
        self.pozo.crear(&x, None)
    }
    /// Copia completa, sin base debajo. Puede durar minutos: mientras tanto el nuevo no cuenta como disco.
    pub fn copiar_disco(&self, origen: &str, nuevo: &str) -> Res<()> {
        Self::sin_obras(&cerrar(&self.capas), &[origen])?;
        let permisos = self.permisos_plantilla()?;
        self.clonar(origen, nuevo, "qcow2", &permisos)
    }
    /// Copia entera hecha por libvirt. Si entretanto escriben en el origen, no vale.
    fn clonar(&self, origen: &str, nuevo: &str, tipo: &str, permisos: &str) -> Res<()> {
        let antes = self.ficha(origen)?;
        let x = xml(nuevo, "bytes", antes.capacidad, tipo, permisos, "");
        self.en_obra(nuevo, None, false, || {
            self.estrenar(nuevo, &x, Some(origen))?;
            self.ficha(origen)
                .and_then(|ahora| match ahora.escrito() == antes.escrito() {
                    true => Ok(()),
                    false => Err(CAMBIADO.into()),
                })
                .map_err(|e| self.deshacer(nuevo, e))
        })
    }
    /// Un volumen que no estaba, o ninguno. Si se corta a medias, libvirt puede dejarlo incompleto o seguir copiando por su cuenta.
    /// Solo dentro de `en_obra`.
    fn estrenar(&self, nombre: &str, x: &str, de: Option<&str>) -> Res<()> {
        let esta = || Ok::<_, Error>(self.pozo.nombres()?.iter().any(|n| n == nombre));
        let estaba = esta()?;
        self.pozo.crear(x, de).map_err(|e| {
            let ajeno = estaba || codigo(&e) == Some(sys::VIR_ERR_STORAGE_VOL_EXIST);
            if ajeno || matches!(esta(), Ok(false)) {
                return e;
            }
            self.deshacer(nombre, e)
        })
    }
    pub fn importar_plantilla(&self, nombre: &str, gib: i64) -> Res<()> {
        let permisos = self.permisos_plantilla()?;
        self.pozo
            .crear(&xml(nombre, "GiB", gib, "qcow2", &permisos, ""), None)
    }
    pub fn ampliar(&self, nombre: &str, gib: i64) -> Res<()> {
        Self::sin_obras(&cerrar(&self.capas), &[nombre])?;
        let tam = bytes(gib)?;
        if self.ficha(nombre)?.capacidad < tam {
            self.pozo.ampliar(nombre, tam.try_into()?)?;
        }
        Ok(())
    }
    /// `ajeno` es para las plantillas de fábrica ya renovadas, que no llevan el prefijo.
    pub fn borrar_disco(&self, nombre: &str, ajeno: bool) -> Res<()> {
        if !ajeno
            && !nombre
                .strip_prefix(&self.prefijo)
                .is_some_and(|r| r.starts_with('-'))
        {
            return Err("Volumen ajeno.".into());
        }
        self.borrar_con(&mut cerrar(&self.capas), nombre)
    }
    /// Si se quedó roto, vuelve a intentar quitarlo. Hasta entonces no se puede hacer otro con ese nombre.
    pub fn quitar_roto(&self, nombre: &str) -> Res<()> {
        let mut obras = cerrar(&self.capas);
        match obras.get(nombre) {
            Some(o) if o.fase == Fase::Roto => self.borrar_con(&mut obras, nombre),
            _ => Ok(()),
        }
    }
    fn borrar_con(&self, obras: &mut Obras, nombre: &str) -> Res<()> {
        if !obras.get(nombre).is_some_and(|o| o.fase == Fase::Roto) {
            Self::sin_obras(obras, &[nombre])?;
        }
        if !self.pozo.nombres()?.iter().any(|n| n == nombre) {
            obras.remove(nombre);
            return Ok(());
        }
        let ruta = self.ficha(nombre)?.ruta;
        // Si no se puede leer algún disco no se sabe de quién es capa: no se borra nada.
        let hechas = self.fichas()?.into_iter();
        let hechas = hechas.filter(|x| x.base.as_ref() == Some(&ruta));
        let mut encima: BTreeSet<String> = hechas.map(|x| x.nombre).collect();
        let nuevas = obras
            .iter()
            .filter(|(_, o)| o.base.as_deref() == Some(nombre));
        encima.extend(nuevas.map(|(n, _)| n.clone()));
        if !encima.is_empty() {
            let lista: Vec<_> = encima.into_iter().take(5).collect();
            return Err(EnUso(format!("{nombre} es la base de {}", lista.join(", "))).into());
        }
        self.pozo.borrar(nombre)?;
        obras.remove(nombre);
        Ok(())
    }

    // Contenido, por una conexión aparte
    pub fn leer_disco(&self, nombre: &str) -> Res<Box<dyn Read + Send>> {
        Self::sin_obras(&cerrar(&self.capas), &[nombre])?;
        self.releer(nombre)
    }
    /// También uno recién recibido que aún no cuenta: para comprobarlo antes de usarlo.
    pub fn releer(&self, nombre: &str) -> Res<Box<dyn Read + Send>> {
        // El primer tramo se abre ya: un disco que no está falla aquí.
        let primero = self.pozo.bajar(nombre, Some((0, TOPE_LECTURA as u64)))?;
        Ok(Box::new(Lector {
            pozo: self.pozo.clone(),
            nombre: nombre.into(),
            cauce: Cauce(Some(primero)),
            desde: 0,
            del_tramo: 0,
            fin: false,
            roto: false,
        }))
    }
    /// Apunta el disco mientras se hace. Con `esperar`, si sale bien sigue apartado hasta `incorporar`.
    fn en_obra(
        &self,
        nombre: &str,
        base: Option<String>,
        esperar: bool,
        hacer: impl FnOnce() -> Res<()>,
    ) -> Res<()> {
        {
            let mut obras = cerrar(&self.capas);
            Self::sin_obras(&obras, &[nombre])?;
            let fase = Fase::Escribiendo;
            obras.insert(nombre.into(), Obra { base, fase });
        }
        let res = hacer();
        let mut obras = cerrar(&self.capas);
        match obras.get_mut(nombre) {
            Some(o) if o.fase == Fase::Roto => {}
            Some(o) if esperar && res.is_ok() => o.fase = Fase::Entero,
            _ => drop(obras.remove(nombre)),
        }
        res
    }
    /// Disco nuevo con ese contenido, o ninguno. No se da por hecho hasta que libvirt lo reconoce y ve su base.
    pub fn subir(
        &self,
        nombre: &str,
        datos: &mut dyn Read,
        base: Option<&str>,
        capacidad: Option<i64>,
        plantilla: bool,
    ) -> Res<()> {
        self.guardar(nombre, datos, base, (capacidad, plantilla, false), |_| {
            Ok(())
        })
    }
    fn guardar(
        &self,
        nombre: &str,
        datos: &mut dyn Read,
        base: Option<&str>,
        (capacidad, plantilla, esperar): (Option<i64>, bool, bool),
        comprobar: impl FnOnce(i64) -> Res<()>,
    ) -> Res<()> {
        let previsto = cerrar(&self.previstos).remove(nombre).filter(|n| *n > 0);
        let mut b = vec![0; TROZO];
        let n = llenar(datos, &mut b)?;
        if n == 0 {
            return Err("El disco está vacío.".into());
        }
        let qcow2 = b.starts_with(b"QFI\xfb") && !es_medio(nombre);
        let escrita = base_escrita(&b[..n]).filter(|_| qcow2);
        if escrita.as_deref() != base {
            return Err("La base del disco no es la esperada.".into());
        }
        // Desde la versión 3 los datos pueden estar en otro archivo, el que diga su cabecera: sería cualquiera del servidor.
        if qcow2 && b[..n].get(79).is_some_and(|x| x & 4 != 0) && b[4..8] >= [0, 0, 0, 3][..] {
            return Err("El disco guarda sus datos en otro archivo.".into());
        }
        let permisos = if plantilla {
            self.permisos_plantilla()?
        } else {
            PROPIO.into()
        };
        // Al reconocerlo, libvirt lee la capacidad de verdad. Hasta entonces basta con la de la cabecera o con lo que ya ha llegado.
        let tam = match (capacidad, b[..n].get(24..32).filter(|_| qcow2)) {
            (Some(c), _) => c,
            (None, Some(c)) => i64::try_from(c.iter().fold(0, |n, &x| n << 8 | u64::from(x)))?,
            (None, None) => n.try_into()?,
        };
        let tipo = if qcow2 { "qcow2" } else { "raw" };
        let x = match previsto {
            None => xml(nombre, "bytes", tam, tipo, &permisos, ""),
            // Reservado entero y sin formato: libvirt verá lo que es al releerlo.
            Some(p) => xml(nombre, "bytes", p.try_into()?, "raw", &permisos, "").replacen(
                "<target>",
                &format!("<allocation unit='bytes'>{p}</allocation><target>"),
                1,
            ),
        };
        // Recién reservado no dice su capacidad hasta que libvirt lo relee.
        let capacidad = (previsto.is_some() && qcow2).then_some(tam);
        self.en_obra(nombre, escrita, esperar, || {
            self.estrenar(nombre, &x, None)?;
            // A partir de aquí el volumen es nuestro: si algo falla, se quita.
            self.volcar(nombre, datos, (b, n), previsto)
                .and_then(|largo| {
                    let visto = self.reconocer(nombre, base, largo, capacidad);
                    visto.map(|()| largo)
                })
                .and_then(comprobar)
                .map_err(|e| self.deshacer(nombre, e))
        })
    }
    /// Si no se puede, el disco no vuelve a contar hasta que `borrar_disco` lo consiga.
    fn quitar(&self, obras: &mut Obras, nombre: &str) -> bool {
        let bien = match self.pozo.borrar(nombre) {
            Ok(()) => true,
            Err(e) => codigo(&e) == Some(sys::VIR_ERR_NO_STORAGE_VOL),
        };
        if let Some(o) = obras.get_mut(nombre).filter(|_| !bien) {
            o.fase = Fase::Roto;
        }
        bien
    }
    fn deshacer(&self, nombre: &str, e: Error) -> Error {
        if self.quitar(&mut cerrar(&self.capas), nombre) {
            return e;
        }
        format!("{e} Ha quedado a medias {nombre}.").into()
    }
    fn volcar(
        &self,
        nombre: &str,
        datos: &mut dyn Read,
        (mut b, mut n): (Vec<u8>, usize),
        previsto: Option<u64>,
    ) -> Res<i64> {
        let tramo = previsto.map(|p| (0, p));
        let mut cauce = Cauce(Some(self.pozo.subir(nombre, tramo)?));
        let mut largo = 0;
        while n > 0 {
            let flujo = cauce.flujo()?;
            let mut dato = &b[..n];
            if previsto.is_some_and(|p| largo + n as u64 > p) {
                return Err(CAMBIADO.into());
            }
            // El disco recién creado ya tiene escrita su cabecera: ahí los ceros también se mandan. En uno reservado, todos:
            // saltarlos le quitaría el sitio que ya es suyo.
            if previsto.is_none() && largo > CABECERA && dato.iter().all(|x| *x == 0) {
                flujo.hueco(n)?;
                dato = &[];
            }
            enviar(flujo.as_mut(), dato)?;
            largo += n as u64;
            n = llenar(datos, &mut b)?;
        }
        cauce.acabar()?;
        if previsto.is_some_and(|p| largo != p) {
            return Err(CAMBIADO.into());
        }
        Ok(largo.try_into()?)
    }
    fn reconocer(
        &self,
        nombre: &str,
        base: Option<&str>,
        largo: i64,
        capacidad: Option<i64>,
    ) -> Res<()> {
        let inicio = Instant::now();
        loop {
            let _ = self.pozo.refrescar(); // lo rechaza mientras se copia una plantilla
            let x = self.ficha(nombre)?;
            if x.base() == base && x.largo >= largo && capacidad.is_none_or(|c| x.capacidad == c) {
                // El nombre no basta: con otra carpeta delante, la máquina abriría otro archivo del servidor.
                if let Some(b) = base {
                    let carpeta = x.ruta.strip_suffix(nombre).unwrap_or_default();
                    // La base puede estar en otro almacén. Si aún no ha llegado, irá al lado.
                    let suya = self.ficha(b).map(|f| f.ruta);
                    let suya = suya.unwrap_or_else(|_| format!("{carpeta}{b}"));
                    if x.base.as_ref() != Some(&suya) {
                        return Err("La base del disco no es la esperada.".into());
                    }
                }
                return Ok(());
            }
            if inicio.elapsed() > self.plazo {
                return Err(format!("{nombre} no ha quedado como se esperaba.").into());
            }
            std::thread::sleep(Duration::from_millis(300).min(self.plazo));
        }
    }
    /// Disco nuevo del tamaño de `nombre`, para que lo escriba la máquina que lo usa. Si `llenar` falla, se quita.
    pub fn para_copia_viva<T>(
        &self,
        nombre: &str,
        nuevo: &str,
        llenar: impl FnOnce() -> Res<T>,
    ) -> Res<T> {
        let permisos = self.permisos_plantilla()?.replace("0400", "0600");
        let tam = self.ficha(nombre)?.capacidad;
        let x = xml(nuevo, "bytes", tam, "qcow2", &permisos, "");
        let mut res = None;
        // La foto se hace donde está el disco.
        self.reg.destino(nuevo, self.reg.donde(nombre).as_deref());
        let hecho = self.en_obra(nuevo, None, false, || {
            self.estrenar(nuevo, &x, None)?;
            res = Some(llenar().map_err(|e| self.deshacer(nuevo, e))?);
            Ok(())
        });
        self.reg.libre(nuevo);
        hecho?;
        Ok(res.ok_or("La copia no ha terminado.")?)
    }

    // Sin formato: medios, variables UEFI y firmware
    /// Con `comun` lo abren varias máquinas a la vez: QEMU debe poder leerlo sin que libvirt le cambie el dueño.
    pub fn crudo(&self, nombre: &str, tam: i64, comun: bool) -> Res<()> {
        Self::sin_obras(&cerrar(&self.capas), &[nombre])?;
        self.crear_crudo(nombre, tam, comun)
    }
    fn crear_crudo(&self, nombre: &str, tam: i64, comun: bool) -> Res<()> {
        if tam <= 0 {
            return Err("Revisa el archivo de destino.".into());
        }
        let permisos = if comun {
            self.permisos_plantilla()?
        } else {
            PROPIO.into()
        };
        let x = xml(nombre, "bytes", tam, "raw", &permisos, "");
        // Sin <allocation>, libvirt lo reserva entero: no puede faltar sitio a mitad de escribirlo.
        let vacio = x.replacen("<target>", "<allocation>0</allocation><target>", 1);
        self.pozo
            .crear(if self.reserva { &x } else { &vacio }, None)
    }
    /// Se mira el largo del archivo y no la capacidad: esa la dice su contenido, que puede ser de cualquiera.
    fn tramo(&self, nombre: &str, desde: i64, largo: usize) -> Res<Tramo> {
        let (desde, largo) = (u64::try_from(desde)?, u64::try_from(largo)?);
        let tope = u64::try_from(self.ficha(nombre)?.largo)?;
        if desde.checked_add(largo).is_none_or(|fin| fin > tope) {
            return Err("Esa parte no es del archivo.".into());
        }
        Ok((desde, largo))
    }
    pub fn leer(&self, nombre: &str, desde: i64, largo: i64) -> Res<Vec<u8>> {
        let largo = usize::try_from(largo)?;
        if largo > TOPE_LECTURA {
            return Err("Se pide demasiado de una vez.".into());
        }
        Self::sin_obras(&cerrar(&self.capas), &[nombre])?;
        self.con_plazo(nombre, move |a, n| a.leer_tramo(n, desde, largo))
    }
    fn con_plazo<T: Send + 'static>(
        &self,
        nombre: &str,
        f: impl FnOnce(&Self, &str) -> Res<T> + Send + 'static,
    ) -> Res<T> {
        let (a, n) = (self.clone(), nombre.to_owned());
        self.tramos.hacer(nombre, move || f(&a, &n))
    }
    fn leer_tramo(&self, nombre: &str, desde: i64, largo: usize) -> Res<Vec<u8>> {
        let tramo = self.tramo(nombre, desde, largo)?;
        if largo == 0 {
            return Ok(vec![]);
        }
        let mal = "El almacén no ha mandado lo que se le pedía.";
        let dato = vaciar(self.pozo.bajar(nombre, Some(tramo))?, largo, mal)?;
        if dato.len() < largo {
            return Err(mal.into());
        }
        Ok(dato)
    }
    /// Nada cuenta como guardado hasta que vuelve bien.
    pub fn escribir(&self, nombre: &str, desde: i64, dato: &[u8]) -> Res<()> {
        Self::sin_obras(&cerrar(&self.capas), &[nombre])?;
        let dato = dato.to_vec();
        self.con_plazo(nombre, move |a, n| a.escribir_tramo(n, desde, &dato))
    }
    fn escribir_tramo(&self, nombre: &str, desde: i64, dato: &[u8]) -> Res<()> {
        let tramo = self.tramo(nombre, desde, dato.len())?;
        if dato.is_empty() {
            return Ok(());
        }
        let mut cauce = Cauce(Some(self.pozo.subir(nombre, Some(tramo))?));
        enviar(cauce.flujo()?.as_mut(), dato)?;
        cauce.acabar()
    }
    /// Una sola transferencia para muchos trozos seguidos.
    pub fn volcado(&self, nombre: &str, desde: i64, largo: i64) -> Res<Volcado> {
        Self::sin_obras(&cerrar(&self.capas), &[nombre])?;
        // Para libvirt, un largo de cero es hasta el final.
        let queda = usize::try_from(largo).ok().filter(|n| *n > 0);
        let queda = queda.ok_or("Revisa el tamaño del trozo.")?;
        let cauce = self.con_plazo(nombre, move |a, n| {
            let tramo = a.tramo(n, desde, queda)?;
            Ok(Cauce(Some(a.pozo.verter(n, tramo)?)))
        })?;
        Ok(Volcado {
            a: self.clone(),
            nombre: nombre.into(),
            cauce: Some(cauce),
            queda,
        })
    }
    /// Archivo nuevo con ese contenido, o ninguno. El principio se escribe al final: si el servidor se cae, se nota que está a medias.
    pub fn crudo_con(&self, nombre: &str, dato: &[u8], comun: bool) -> Res<()> {
        let dato = dato.to_vec();
        self.en_obra(nombre, None, false, || {
            self.crear_crudo(nombre, dato.len().try_into()?, comun)?;
            let volcar = move |a: &Self, n: &str| {
                let (cabeza, resto) = dato.split_at(MARCA.min(dato.len()));
                a.escribir_tramo(n, cabeza.len().try_into()?, resto)?;
                a.escribir_tramo(n, 0, cabeza)?;
                if a.leer_tramo(n, 0, dato.len())? != dato {
                    return Err("La copia no coincide.".into());
                }
                Ok(())
            };
            self.con_plazo(nombre, volcar)
                .map_err(|e| self.deshacer(nombre, e))
        })
    }
    pub fn copiar_crudo(&self, origen: &str, nuevo: &str) -> Res<()> {
        Self::sin_obras(&cerrar(&self.capas), &[origen])?;
        self.clonar(origen, nuevo, "raw", PROPIO)
    }
    /// Copia exacta, byte a byte, de un disco parado: conserva su base. Clonar no sirve: metería también la base entera.
    pub fn copiar_capa(&self, origen: &str, nuevo: &str) -> Res<()> {
        let antes = self.ficha(origen)?;
        let sello = antes.sello()?;
        if self.reserva {
            self.prever(nuevo, antes.largo.try_into()?);
        }
        // Su cabecera puede nombrar donde estaba antes la base: arranca igual, pero la copia se escribe con la de ahora.
        let mut datos = self.con_la_base_de_aqui(self.leer_disco(origen)?, antes.base())?;
        let como = (Some(antes.capacidad), false, false);
        self.guardar(nuevo, &mut datos, antes.base(), como, |largo| {
            if self.ficha(origen)?.sello()? != sello || largo < antes.largo {
                return Err(CAMBIADO.into());
            }
            Ok(())
        })
    }
    /// Lo que llega de otro sitio trae escrita la ruta que tenía allí su base: se le pone la de aquí.
    pub fn con_la_base_de_aqui<'a>(
        &self,
        datos: impl Read + 'a,
        base: Option<&str>,
    ) -> Res<Box<dyn Read + 'a>> {
        // Si la base no está, no hay ruta que poner: decide `reconocer`.
        Ok(match base.and_then(|b| Some((b, self.ficha(b).ok()?))) {
            Some((b, f)) => Box::new(con_base(datos, b, &f.ruta)?),
            None => Box::new(datos),
        })
    }
    /// Guarda entero un disco de una copia. No cuenta como disco del almacén hasta `incorporar`.
    pub fn recibir(&self, nombre: &str, datos: &mut dyn Read, base: Option<&str>) -> Res<()> {
        // Lo que abren varias máquinas a la vez lleva los permisos de las plantillas.
        let comun = nombre.contains("-plantilla-") || es_medio(nombre);
        let propio = nombre.starts_with(&format!("{}-", self.prefijo));
        let como = (None, base.is_none() && comun || !propio, true);
        self.guardar(nombre, datos, base, como, |_| Ok(()))
    }
    pub fn incorporar(&self, nombre: &str, capacidad: i64, base: Option<&str>) -> Res<()> {
        let mut obras = cerrar(&self.capas);
        let x = self.ficha(nombre)?;
        if !obras.get(nombre).is_some_and(|o| o.fase == Fase::Entero)
            || (x.capacidad, x.base()) != (capacidad, base)
            || base.is_some_and(|b| obras.contains_key(b))
            || base.is_some()
                && !self
                    .pozo
                    .nombres()?
                    .iter()
                    .any(|n| Some(n.as_str()) == base)
        {
            return Err("Revisa el disco nuevo y su base.".into());
        }
        obras.remove(nombre);
        Ok(())
    }
    /// Quita lo recibido que no se ha llegado a incorporar. Un disco del almacén no se toca.
    pub fn descartar(&self, nombre: &str) {
        let mut obras = cerrar(&self.capas);
        let entero = obras.get(nombre).is_some_and(|o| o.fase == Fase::Entero);
        // Si no se puede, sigue apuntado en «sobrantes» y se borrará desde allí.
        if entero && self.quitar(&mut obras, nombre) {
            obras.remove(nombre);
        }
    }
}

/// Un tramo de un medio que se escribe seguido. Nada cuenta como guardado hasta que `cerrar` vuelve bien; si se suelta antes, se aborta.
/// Cada paso tiene plazo. Uno que falla deja el volcado inservible.
pub struct Volcado {
    a: Almacen,
    nombre: String,
    cauce: Option<Cauce>,
    queda: usize,
}
impl Volcado {
    fn paso(&mut self, f: impl FnOnce(&mut Cauce) -> Res<()> + Send + 'static) -> Res<()> {
        let suyo = self.cauce.take();
        let mut cauce = suyo.ok_or("El archivo se ha dejado a medias.")?;
        let hacer = move |_: &Almacen, _: &str| f(&mut cauce).map(|()| cauce);
        self.cauce = Some(self.a.con_plazo(&self.nombre, hacer)?);
        Ok(())
    }
    pub fn escribir(&mut self, dato: Vec<u8>) -> Res<()> {
        let queda = self.queda.checked_sub(dato.len());
        self.queda = queda.ok_or("Esa parte no es del archivo.")?;
        self.paso(move |c| enviar(c.flujo()?.as_mut(), &dato))
    }
    /// También con menos de lo anunciado: vale lo que se ha escrito.
    pub fn cerrar(mut self) -> Res<()> {
        self.paso(Cauce::acabar)
    }
}

/// Una orden por línea, en JSON: `["disco_vacio","vdi-uno",20]`. Solo sirve para comparar con Python.
pub(super) fn ordenar(a: &Almacen, o: &[Value]) -> Res<Value> {
    let t = |i: usize| o.get(i).and_then(Value::as_str).ok_or("Falta un texto.");
    let op = |i: usize| o.get(i).and_then(Value::as_str);
    let n = |i: usize| o.get(i).and_then(Value::as_i64).ok_or("Falta un número.");
    let si = |i: usize| o.get(i).and_then(Value::as_bool).unwrap_or(false);
    let nada = |()| Value::Null;
    let medida = |m: &Medida| json!({"capacidad":m.capacidad,"ocupado":m.ocupado});
    Ok(match t(0)? {
        "ver" => a.pozo.ficha(t(1)?)?.into(),
        "inventario" => {
            let vivos = o[1..].iter().filter_map(Value::as_str).map(str::to_owned);
            let ver =
                |d: &Disco| json!({"medida":medida(&d.medida),"base":d.base,"en_uso":d.en_uso});
            let discos = a.inventario(&vivos.collect())?;
            json!(
                discos
                    .iter()
                    .map(|(n, d)| (n.clone(), ver(d)))
                    .collect::<BTreeMap<_, _>>()
            )
        }
        "medida" => medida(&a.medida(t(1)?)?),
        "contenido" => a.contenido(t(1)?)?.map_or(Value::Null, |c| {
            json!({"capacidad":c.capacidad,"ocupado":c.ocupado,"largo":c.largo,"base":c.base,"sello":c.sello})
        }),
        "existe" => a.existe_disco(t(1)?)?.into(),
        "espacio" => json!(a.espacio()?),
        "disco_desde" => nada(a.disco_desde(t(1)?, t(2)?, n(3)?)?),
        "disco_vacio" => nada(a.disco_vacio(t(1)?, n(2)?)?),
        "copiar_disco" => nada(a.copiar_disco(t(1)?, t(2)?)?),
        "importar" => nada(a.importar_plantilla(t(1)?, n(2)?)?),
        "ampliar" => nada(a.ampliar(t(1)?, n(2)?)?),
        "borrar" => nada(a.borrar_disco(t(1)?, si(2))?),
        "copiar_capa" => nada(a.copiar_capa(t(1)?, t(2)?)?),
        "bajar" => {
            let mut f = File::create_new(t(2)?)?;
            let mut disco = io::BufReader::with_capacity(TROZO, a.leer_disco(t(1)?)?);
            io::copy(&mut disco, &mut f)?.into()
        }
        "subir" => nada(a.subir(
            t(1)?,
            &mut File::open(t(2)?)?,
            op(3),
            o.get(4).and_then(Value::as_i64),
            si(5),
        )?),
        "recibir" => nada(a.recibir(t(1)?, &mut File::open(t(2)?)?, op(3))?),
        "incorporar" => nada(a.incorporar(t(1)?, n(2)?, op(3))?),
        "descartar" => {
            a.descartar(t(1)?);
            Value::Null
        }
        "crudo" => nada(a.crudo(t(1)?, n(2)?, si(3))?),
        "leer_tramo" => json!(a.leer(t(1)?, n(2)?, n(3)?)?),
        // Tantos bytes, todos iguales.
        "escribir" => {
            let dato = vec![n(4)?.try_into()?; n(3)?.try_into()?];
            nada(a.escribir(t(1)?, n(2)?, &dato)?)
        }
        _ => return Err("Orden no válida.".into()),
    })
}
pub(super) fn responder(r: Res<Value>) -> Value {
    match r {
        Ok(v) => json!({"bien":v}),
        Err(e) => match super::maquinas::codigo(&e) {
            Some(c) => {
                let texto = e.downcast_ref::<Fallo>().map(|f| f.message().to_owned());
                json!({"codigo":c,"mal":texto.unwrap_or_else(|| e.to_string())})
            }
            None => json!({"en_uso":e.is::<EnUso>(),"mal":e.to_string()}),
        },
    }
}

/// `pupitre motor discos [uid gid]`: lee las órdenes por la entrada. Los discos solo existen en la memoria de este proceso.
pub fn diagnostico(args: &[String]) -> Res<()> {
    let mut a = Almacen::nuevo(super::URI, "default-pool", "vdi");
    match args {
        [] => {}
        [uid, gid] => a.con_cuentas(uid, gid)?,
        _ => return Err("Uso: pupitre motor discos [uid gid]".into()),
    }
    for linea in io::stdin().lock().lines() {
        let o: Vec<Value> = serde_json::from_str(&linea?)?;
        writeln!(io::stdout(), "{}", responder(ordenar(&a, &o)))?;
    }
    Ok(())
}

#[cfg(test)]
pub(super) mod pruebas {
    //! Un libvirt de mentira sobre una carpeta temporal y `qemu-img`. El de Python está en `tests/almacen_libvirt.py`.
    use super::*;
    use std::os::unix::fs::{FileExt, MetadataExt};
    use std::process::Command;
    use std::sync::Barrier;
    use std::thread;

    struct Estado {
        carpeta: String,
        /// La base que recuerda libvirt. Lo subido no se mira hasta refrescar.
        bases: Mutex<BTreeMap<String, String>>,
        diario: Mutex<Vec<String>>,
        lecturas: Mutex<Vec<String>>,
        fallos: Mutex<Value>,
        /// La primera escritura avisa de que ha llegado y espera permiso para seguir.
        pausa: Mutex<Option<Arc<Barrier>>>,
    }
    #[derive(Clone)]
    pub struct Mentira(Arc<Estado>);
    pub fn qemu_img(args: &[&str]) -> Res<Vec<u8>> {
        let r = Command::new("qemu-img").args(args).output()?;
        if !r.status.success() {
            return Err(String::from_utf8_lossy(&r.stderr).into_owned().into());
        }
        Ok(r.stdout)
    }
    impl Mentira {
        pub fn nueva(carpeta: &str) -> Self {
            Self(Arc::new(Estado {
                carpeta: carpeta.into(),
                bases: Mutex::default(),
                diario: Mutex::default(),
                lecturas: Mutex::default(),
                fallos: Mutex::new(json!({})),
                pausa: Mutex::default(),
            }))
        }
        pub fn ruta(&self, n: &str) -> String {
            format!("{}/{n}", self.0.carpeta)
        }
        fn anotar(&self, que: String) {
            cerrar(&self.0.diario).push(que);
        }
        fn fallo(&self, k: &str) -> Option<u64> {
            cerrar(&self.0.fallos)[k].as_u64()
        }
        pub fn fallar(&self, v: Value) {
            *cerrar(&self.0.fallos) = v;
        }
        /// Lo apuntado desde la última vez.
        pub fn apuntado(&self) -> Vec<String> {
            std::mem::take(&mut *cerrar(&self.0.diario))
        }
        pub fn almacen(&self) -> Almacen {
            let mut a = Almacen::sobre(Arc::new(self.clone()), "vdi", Some((7, 8)));
            a.plazo = Duration::from_millis(100);
            a
        }
        /// Con los almacenes de más que diga el registro: cada uno, otra carpeta.
        pub fn almacen_con(&self, reg: Arc<Almacenes>) -> Almacen {
            let suyo = reg.clone();
            let abrir = move |n: &str| -> Res<Arc<dyn Pozo>> {
                let carpeta = suyo.carpeta(n).ok_or("Ese almacén no está permitido.")?;
                let m = Mentira::nueva(carpeta.to_str().ok_or("Ruta rara.")?);
                Pozo::refrescar(&m)?;
                Ok(Arc::new(m))
            };
            let varios = Varios::nuevo(Arc::new(self.clone()), reg.clone(), "vdi", Box::new(abrir));
            let mut a = Almacen::sobre(Arc::new(varios), "vdi", Some((7, 8)));
            (a.reg, a.plazo) = (reg, Duration::from_secs(20));
            a
        }
        /// Para probar el portal entero, donde un plazo corto fallaría solo porque el equipo va cargado.
        pub fn almacen_paciente(&self) -> Almacen {
            Almacen {
                plazo: Duration::from_secs(20),
                ..self.almacen()
            }
        }
    }
    impl Pozo for Mentira {
        fn xml(&self) -> Res<String> {
            // En /proc nunca queda sitio.
            let c = match self.fallo("sin_sitio") {
                Some(_) => "/proc".into(),
                None => escapar(&self.0.carpeta),
            };
            Ok(format!("<pool><target><path>{c}</path></target></pool>"))
        }
        fn nombres(&self) -> Res<Vec<String>> {
            let l = std::fs::read_dir(&self.0.carpeta)?;
            l.map(|x| Ok(x?.file_name().into_string().map_err(|_| "Nombre raro.")?))
                .collect()
        }
        fn fichas(&self) -> Res<Vec<String>> {
            self.nombres()?.iter().map(|n| self.ficha(n)).collect()
        }
        fn ficha(&self, n: &str) -> Res<String> {
            if cerrar(&self.0.fallos)["ilegible"] == n {
                return Err("mentira: ilegible".into());
            }
            let f = File::open(self.ruta(n)).map_err(|_| "mentira: no está")?;
            let (m, mut c) = (f.metadata()?, [0; 32]);
            let leido = f.read_at(&mut c, 0)?;
            let qcow2 = leido == 32 && c.starts_with(b"QFI\xfb");
            let tam = if qcow2 {
                u64::from_be_bytes(c[24..].try_into()?)
            } else {
                m.len()
            };
            let base = cerrar(&self.0.bases).get(n).map_or(String::new(), |b| {
                format!("<backingStore><path>{}</path></backingStore>", escapar(b))
            });
            let largo = m.len() - self.fallo("encoge").unwrap_or(0);
            Ok(format!(
                "<volume><name>{}</name><capacity unit='bytes'>{tam}</capacity><allocation unit='bytes'>{}</allocation>\
                 <physical unit='bytes'>{largo}</physical><target><path>{}</path><timestamps><mtime>{}.{:09}</mtime>\
                 <ctime>{}.{:09}</ctime></timestamps></target>{base}</volume>",
                escapar(n),
                m.blocks() * 512,
                escapar(&self.ruta(n)),
                m.mtime(),
                m.mtime_nsec(),
                m.ctime(),
                m.ctime_nsec()
            ))
        }
        fn crear(&self, xml: &str, de: Option<&str>) -> Res<()> {
            if self.fallo("caido").is_some() {
                return Err("Cannot recv data: Connection reset by peer".into());
            }
            let corte = cerrar(&self.0.fallos)
                .as_object_mut()
                .and_then(|f| f.remove("corte_crear"));
            if corte.is_some() {
                // Lo hace, pero la respuesta no llega.
                self.crear(xml, de)?;
                return Err("mentira: cortada".into());
            }
            self.anotar(format!("crear {xml} {}", de.unwrap_or("-")));
            let x = Element::parse(xml.as_bytes())?;
            // Como libvirt cuando no le cabe lo que tiene que reservar.
            if x.get_child("allocation").is_some() && self.fallo("sin_reserva").is_some() {
                return Err("mentira: cannot allocate: No space left on device".into());
            }
            let nombre = texto(&x, "name").ok_or("Sin nombre.")?;
            let ruta = self.ruta(&nombre);
            if std::fs::exists(&ruta)? {
                return Err("mentira: ya existe".into());
            }
            let tipo = &x
                .get_child("target")
                .and_then(|t| t.get_child("format"))
                .ok_or("Sin tipo.")?
                .attributes["type"];
            if let Some(o) = de {
                let o = if o.starts_with('/') {
                    o.into()
                } else {
                    self.ruta(o)
                };
                qemu_img(&["convert", "-O", tipo, &o, &ruta])?;
                // Mientras se copiaba, escriben en el origen o solo le cambian el dueño o los permisos.
                if self.fallo("escriben").is_some() {
                    let luego = std::time::SystemTime::now() + Duration::from_secs(60);
                    File::options().write(true).open(&o)?.set_modified(luego)?;
                }
                if self.fallo("permisos").is_some() {
                    std::fs::set_permissions(&o, std::fs::metadata(&o)?.permissions())?;
                }
                return Ok(());
            }
            let gib = x
                .get_child("capacity")
                .is_some_and(|c| c.attributes["unit"] == "GiB");
            let tam = texto(&x, "capacity").ok_or("Sin tamaño.")? + if gib { "G" } else { "" };
            let base = texto(&x, "backingStore/path");
            if tipo == "raw" {
                // Como libvirt, a su medida justa: qemu-img redondea a sectores.
                return Ok(File::create_new(ruta)?.set_len(tam.parse()?)?);
            }
            let mut o = vec!["create", "-q", "-f", tipo];
            if let Some(b) = &base {
                o.extend(["-F", "qcow2", "-b", b]);
                cerrar(&self.0.bases).insert(nombre, b.clone());
            }
            o.extend([ruta.as_str(), &tam]);
            qemu_img(&o)?;
            Ok(())
        }
        fn borrar(&self, n: &str) -> Res<()> {
            self.anotar(format!("borrar {n}"));
            if self.fallo("no_borra").is_some() {
                return Err("mentira: no se borra".into());
            }
            cerrar(&self.0.bases).remove(n);
            Ok(std::fs::remove_file(self.ruta(n))?)
        }
        fn ampliar(&self, n: &str, bytes: u64) -> Res<()> {
            self.anotar(format!("ampliar {n} {bytes}"));
            qemu_img(&[
                "resize",
                "-q",
                "-f",
                "qcow2",
                &self.ruta(n),
                &bytes.to_string(),
            ])?;
            Ok(())
        }
        fn refrescar(&self) -> Res<()> {
            self.anotar("refrescar".into());
            if let Some(n) = self.fallo("rechaza").filter(|n| *n > 0) {
                cerrar(&self.0.fallos)["rechaza"] = json!(n - 1);
                return Err("mentira: ocupado".into());
            }
            let mut bases = BTreeMap::new();
            for n in self.nombres()? {
                let v: Value = serde_json::from_slice(&qemu_img(&[
                    "info",
                    "-U",
                    "--output=json",
                    &self.ruta(&n),
                ])?)?;
                if let Some(b) = v["full-backing-filename"].as_str() {
                    bases.insert(n, b.to_owned());
                }
            }
            if self.fallo("sin_base").is_none() {
                *cerrar(&self.0.bases) = bases;
            }
            Ok(())
        }
        fn bajar(&self, n: &str, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>> {
            if let Some((desde, largo)) = tramo {
                cerrar(&self.0.lecturas).push(format!("bajar {n} {desde} {largo}"));
            }
            self.abrir(n, false, tramo)
        }
        fn subir(&self, n: &str, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>> {
            self.anotar(match tramo {
                None => format!("subir {n}"),
                Some((desde, largo)) => format!("subir {n} {desde} {largo}"),
            });
            self.abrir(n, true, tramo)
        }
        fn verter(&self, n: &str, tramo: Tramo) -> Res<Box<dyn Flujo>> {
            self.subir(n, Some(tramo))
        }
    }
    struct Corriente {
        m: Mentira,
        nombre: String,
        f: File,
        por: u64,
        /// Hasta dónde deja leer o escribir.
        fin: u64,
        sube: bool,
    }
    impl Mentira {
        fn abrir(&self, n: &str, sube: bool, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>> {
            let f = File::options().read(true).write(true).open(self.ruta(n));
            let f = f.map_err(|_| "mentira: no está")?;
            let m = self.clone();
            let (por, largo) = tramo.unwrap_or_default();
            // Como en libvirt, un tramo de largo cero no tiene fin.
            let fin = if largo == 0 { u64::MAX } else { por + largo };
            Ok(Box::new(Corriente {
                m,
                nombre: n.into(),
                f,
                por,
                fin,
                sube,
            }))
        }
    }
    impl Corriente {
        /// Una lectura que no vuelve hasta que se le deja.
        fn colgado(&self) -> Option<Arc<Barrier>> {
            cerrar(&self.m.0.pausa).take_if(|_| {
                cerrar(&self.m.0.fallos)["cuelga"].as_str() == Some(&self.nombre)
            })
        }
        fn anotar(&self, que: String) {
            let e = &self.m.0;
            cerrar(if self.sube { &e.diario } else { &e.lecturas }).push(que);
        }
    }
    impl Flujo for Corriente {
        fn recibir(&mut self, b: &mut [u8]) -> Res<usize> {
            if self.m.fallo("corte_bajada").is_some_and(|n| self.por >= n) {
                return Err("mentira: corte al bajar".into());
            }
            if self.por > 0 && self.m.fallo("cambia").is_some() {
                // Una máquina escribe en su último bloque sin cambiar el tamaño.
                let fin = self.f.metadata()?.len() - 1;
                self.f.write_at(b"\x99", fin)?;
            }
            if let Some(p) = self.colgado() {
                p.wait();
            }
            let tope = b.len().min((self.fin - self.por) as usize);
            let n = self.f.read_at(&mut b[..tope], self.por)?;
            self.por += n as u64;
            Ok(n)
        }
        fn mandar(&mut self, b: &[u8]) -> Res<usize> {
            let pausa = cerrar(&self.m.0.pausa).take();
            if let Some(p) = pausa {
                p.wait();
                p.wait();
            }
            self.anotar(format!("manda {}", b.len()));
            if self.m.fallo("corte_subida").is_some_and(|n| self.por >= n) {
                return Err("mentira: corte al subir".into());
            }
            let n = b
                .len()
                .min(self.m.fallo("parte").unwrap_or(u64::MAX) as usize);
            if self.m.fallo("lleno").is_some_and(|n| self.por >= n) {
                return Err("mentira: No space left on device".into());
            }
            if self.por + n as u64 > self.fin {
                return Err("mentira: fuera del tramo".into());
            }
            self.f.write_all_at(&b[..n], self.por)?;
            self.por += n as u64;
            Ok(n)
        }
        fn hueco(&mut self, n: usize) -> Res<()> {
            self.anotar(format!("hueco {n}"));
            self.por += n as u64;
            if self.f.metadata()?.len() < self.por {
                self.f.set_len(self.por)?;
            }
            Ok(())
        }
        fn acabar(self: Box<Self>) -> Res<()> {
            self.anotar("acabar".into());
            let k = if self.sube {
                "no_acaba_subida"
            } else {
                "no_acaba_bajada"
            };
            match self.m.fallo(k) {
                Some(_) => Err("mentira: no acaba".into()),
                None => Ok(()),
            }
        }
        fn abortar(self: Box<Self>) {
            self.anotar("abortar".into());
        }
    }

    /// Lo arranca `tests/almacen_libvirt.py` con las mismas órdenes que da a `vdi/motor.py`.
    #[test]
    #[ignore = "Lo llama la comparación con Python."]
    fn piloto() -> Res<()> {
        let g: Value = serde_json::from_slice(&std::fs::read(std::env::var("PUPITRE_GUION")?)?)?;
        let m = Mentira::nueva(g["carpeta"].as_str().ok_or("Falta la carpeta.")?);
        m.refrescar()?;
        cerrar(&m.0.diario).clear();
        let mut a = m.almacen();
        let mut salida = Vec::new();
        for o in g["ordenes"].as_array().ok_or("Faltan las órdenes.")? {
            let o = o.as_array().ok_or("Orden no válida.")?;
            if o[0] == "fallos" {
                a.plazo = Duration::from_millis(o[1]["plazo"].as_u64().unwrap_or(100));
                m.fallar(o[1].clone());
                continue;
            }
            let r = responder(ordenar(&a, o));
            let diario = std::mem::take(&mut *cerrar(&m.0.diario));
            let lecturas = std::mem::take(&mut *cerrar(&m.0.lecturas));
            salida.push(json!({"r":r,"diario":diario,"lecturas":lecturas,"nombres":m.nombres()?}));
        }
        Ok(std::fs::write(
            std::env::var("PUPITRE_SALIDA")?,
            json!(salida).to_string(),
        )?)
    }
    #[test]
    fn comparar_contenido_con_python() -> Res<()> {
        let r = Command::new("python3")
            .args(["-B", "tests/almacen_libvirt.py", "mentira"])
            .arg(std::env::current_exe()?)
            .status()?;
        assert!(r.success());
        Ok(())
    }

    fn preparar() -> Res<(tempfile::TempDir, Mentira, Almacen)> {
        let t = tempfile::tempdir()?;
        let m = Mentira::nueva(t.path().to_str().ok_or("Ruta rara.")?);
        let a = m.almacen();
        a.disco_vacio("vdi-plantilla-a", 1)?;
        a.disco_desde("vdi-plantilla-a", "vdi-uno", 0)?;
        // Más de un trozo, con ceros y datos detrás.
        let f = File::options().write(true).open(m.ruta("vdi-uno"))?;
        f.write_all_at(&[0x5a; 4096], 3 << 20)?;
        cerrar(&m.0.diario).clear();
        Ok((t, m, a))
    }
    fn iguales(m: &Mentira, a: &str, b: &str) -> Res<bool> {
        Ok(std::fs::read(m.ruta(a))? == std::fs::read(m.ruta(b))?)
    }
    fn en_uso<T>(r: Res<T>) -> bool {
        r.is_err_and(|e| e.is::<EnUso>())
    }

    #[test]
    fn una_copia_larga_no_bloquea() -> Res<()> {
        let (_t, m, a) = preparar()?;
        a.disco_vacio("vdi-otro", 1)?;
        let p = Arc::new(Barrier::new(2));
        *cerrar(&m.0.pausa) = Some(p.clone());
        thread::scope(|s| {
            let copia = s.spawn(|| a.copiar_capa("vdi-uno", "vdi-copia"));
            p.wait();
            // Si algo de aquí esperase a la copia, la prueba no acabaría: se limita la espera.
            let (tx, rx) = std::sync::mpsc::channel();
            let b = a.clone();
            thread::spawn(move || {
                let hacer = || -> Res<()> {
                    b.disco_vacio("vdi-nuevo", 1)?;
                    b.disco_desde("vdi-plantilla-a", "vdi-dos", 0)?;
                    b.borrar_disco("vdi-otro", false)?;
                    b.copiar_capa("vdi-uno", "vdi-copia-2")?;
                    // A medias no existe, no se usa, no se borra y no se escribe dos veces.
                    assert!(!b.existe_disco("vdi-copia")?);
                    assert!(!b.inventario(&BTreeSet::new())?.contains_key("vdi-copia"));
                    assert!(en_uso(b.disco_desde("vdi-copia", "vdi-x", 0)));
                    assert!(en_uso(b.disco_desde("vdi-plantilla-a", "vdi-copia", 0)));
                    assert!(en_uso(b.disco_vacio("vdi-copia", 1)));
                    assert!(en_uso(b.copiar_disco("vdi-copia", "vdi-x")));
                    assert!(en_uso(b.copiar_capa("vdi-uno", "vdi-copia")));
                    assert!(en_uso(b.leer_disco("vdi-copia")));
                    assert!(en_uso(b.borrar_disco("vdi-copia", false)));
                    b.descartar("vdi-copia");
                    // Libvirt aún no ve la base de la copia, pero ya cuenta.
                    for n in ["vdi-uno", "vdi-dos", "vdi-copia-2"] {
                        b.borrar_disco(n, false)?;
                    }
                    assert!(en_uso(b.borrar_disco("vdi-plantilla-a", false)));
                    Ok(())
                };
                let _ = tx.send(hacer().map_err(|e| e.to_string()));
            });
            let r = rx.recv_timeout(Duration::from_secs(20));
            p.wait();
            r??;
            // El origen se ha borrado entretanto: la copia tampoco vale.
            assert!(copia.join().map_err(|_| "La copia ha fallado.")?.is_err());
            Ok::<_, Error>(())
        })?;
        assert!(!m.nombres()?.contains(&"vdi-copia".to_owned()));
        a.borrar_disco("vdi-plantilla-a", false)
    }
    #[test]
    fn varias_copias_a_la_vez() -> Res<()> {
        let (_t, m, a) = preparar()?;
        thread::scope(|s| {
            let copias: Vec<_> = ["vdi-c1", "vdi-c2", "vdi-c3"]
                .map(|n| s.spawn(|| a.copiar_capa("vdi-uno", n)))
                .into();
            copias
                .into_iter()
                .try_for_each(|h| h.join().map_err(|_| "Ha fallado.")?)
        })?;
        for n in ["vdi-c1", "vdi-c2", "vdi-c3"] {
            assert!(iguales(&m, "vdi-uno", n)?);
            assert_eq!(
                a.contenido(n)?.and_then(|c| c.base).as_deref(),
                Some("vdi-plantilla-a")
            );
        }
        // Mismo destino a la vez: solo gana una, y la que pierde no se lleva por delante el disco.
        let bien = thread::scope(|s| {
            let c = [0; 4].map(|_| s.spawn(|| a.copiar_capa("vdi-uno", "vdi-c4").is_ok()));
            c.into_iter()
                .filter_map(|h| h.join().ok())
                .filter(|x| *x)
                .count()
        });
        assert_eq!(bien, 1);
        assert!(iguales(&m, "vdi-uno", "vdi-c4")?);
        Ok(())
    }
    #[test]
    fn recibir_incorporar_y_descartar() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let base = Some("vdi-plantilla-a");
        let recibir = |n: &str, b| a.recibir(n, &mut File::open(m.ruta("vdi-uno"))?, b);
        assert!(recibir("vdi-r", None).is_err());
        assert!(recibir("vdi-r", Some("vdi-otra")).is_err());
        assert!(a.recibir("vdi-r", &mut io::empty(), None).is_err());
        assert!(
            cerrar(&m.0.diario).is_empty(),
            "no se crea nada antes de mirar la cabecera"
        );
        recibir("vdi-r", base)?;
        assert!(!a.existe_disco("vdi-r")?);
        assert!(en_uso(a.borrar_disco("vdi-r", false)));
        assert!(en_uso(recibir("vdi-r", base)));
        assert!(a.incorporar("vdi-r", 2 * GIB, base).is_err());
        assert!(a.incorporar("vdi-r", GIB, None).is_err());
        assert!(a.incorporar("vdi-uno", GIB, base).is_err());
        a.descartar("vdi-uno");
        assert!(a.existe_disco("vdi-uno")?);
        a.descartar("vdi-r");
        assert!(!m.nombres()?.contains(&"vdi-r".to_owned()));
        recibir("vdi-r", base)?;
        // Una réplica del motor ve lo mismo.
        a.clone().incorporar("vdi-r", GIB, base)?;
        a.descartar("vdi-r");
        assert!(a.existe_disco("vdi-r")? && iguales(&m, "vdi-uno", "vdi-r")?);
        assert!(recibir("vdi-r", base).is_err());
        assert!(
            iguales(&m, "vdi-uno", "vdi-r")?,
            "el que ya estaba no se toca"
        );
        // Si no se puede quitar, se dice.
        m.fallar(json!({"no_acaba_subida":1,"no_borra":1}));
        let e = recibir("vdi-s", base).unwrap_err().to_string();
        assert!(
            e.contains("no acaba") && e.contains("Ha quedado a medias vdi-s."),
            "{e}"
        );
        assert!(a.borrar_disco("vdi-s", false).is_err());
        m.fallar(json!({"no_borra":1}));
        recibir("vdi-t", base)?;
        a.descartar("vdi-t");
        m.fallar(json!({}));
        for n in ["vdi-s", "vdi-t"] {
            assert!(m.nombres()?.contains(&n.to_owned()));
            assert!(!a.existe_disco(n)?, "un disco a medias no existe");
            assert!(en_uso(recibir(n, base)) && en_uso(a.disco_vacio(n, 1)));
            a.borrar_disco(n, false)?;
            assert!(!m.nombres()?.contains(&n.to_owned()));
            a.disco_vacio(n, 1)?;
            assert!(a.existe_disco(n)?);
        }
        Ok(())
    }
    #[test]
    fn permisos_y_tipo_de_lo_recibido() -> Res<()> {
        let (_t, m, mut a) = preparar()?;
        let (vacio, capa) = (
            std::fs::read(m.ruta("vdi-plantilla-a"))?,
            std::fs::read(m.ruta("vdi-uno"))?,
        );
        let base = Some("vdi-plantilla-a");
        for (n, datos, b, modo, tipo) in [
            ("vdi-plantilla-b", &vacio, None, "0400", "qcow2"),
            ("vdi-dos", &vacio, None, "0600", "qcow2"),
            ("base-debian", &vacio, None, "0400", "qcow2"),
            ("vdi-plantilla-c", &capa, base, "0600", "qcow2"),
            // Un medio nunca depende de otro disco, aunque su contenido lo diga.
            ("vdi-medio-a", &capa, None, "0400", "raw"),
        ] {
            cerrar(&m.0.diario).clear();
            a.recibir(n, &mut &datos[..], b)?;
            let d = cerrar(&m.0.diario)[0].clone();
            assert!(
                d.contains(modo) && d.contains(&format!("type='{tipo}'")),
                "{d}"
            );
            assert_eq!(&std::fs::read(m.ruta(n))?, datos);
        }
        a.cuentas = None;
        assert!(a.recibir("vdi-plantilla-d", &mut &vacio[..], None).is_err());
        assert!(!m.nombres()?.contains(&"vdi-plantilla-d".to_owned()));
        Ok(())
    }
    #[test]
    fn el_sitio_de_un_disco_se_reserva_antes_de_mandarlo() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let origen = m.ruta("origen");
        qemu_img(&["create", "-q", "-f", "qcow2", &origen, "8M"])?;
        let mut datos = std::fs::read(&origen)?;
        // Ceros de sobra: en un disco reservado también se mandan.
        datos.resize(3 << 20, 0);
        std::fs::remove_file(&origen)?;
        let largo = datos.len();
        m.apuntado();
        a.prever("vdi-r", largo as u64);
        a.recibir("vdi-r", &mut &datos[..], None)?;
        let d = m.apuntado();
        let reserva = format!("<allocation unit='bytes'>{largo}</allocation>");
        assert!(
            d[0].contains(&reserva) && d[0].contains("type='raw'"),
            "{d:?}"
        );
        // La subida es un tramo de ese largo: ni el disco entero ni con huecos.
        assert!(d.contains(&format!("subir vdi-r 0 {largo}")), "{d:?}");
        assert!(!d.iter().any(|x| x.starts_with("hueco")), "{d:?}");
        assert_eq!(std::fs::read(m.ruta("vdi-r"))?, datos);
        a.incorporar("vdi-r", 8 << 20, None)?;
        // Si no cabe, no se llega a mandar nada y no queda nada.
        m.fallar(json!({"sin_reserva":1}));
        a.prever("vdi-s", largo as u64);
        let e = a.recibir("vdi-s", &mut &datos[..], None).unwrap_err();
        assert!(e.to_string().contains("No space left"), "{e}");
        assert!(!m.apuntado().iter().any(|x| x.starts_with("subir")));
        assert!(!m.nombres()?.contains(&"vdi-s".to_owned()));
        // Si el origen no mide lo previsto, tampoco se da por bueno.
        m.fallar(json!({}));
        for previsto in [largo - 1, largo + 1] {
            a.prever("vdi-t", previsto as u64);
            assert!(a.recibir("vdi-t", &mut &datos[..], None).is_err());
            assert!(!m.nombres()?.contains(&"vdi-t".to_owned()));
        }
        // Los medios, que se escriben a trozos, igual: en el portal no se dice que ocupan cero.
        m.apuntado();
        let mut portal = a.clone();
        portal.reserva = true;
        portal.crudo("vdi-1-medio-r.iso", 1000, true)?;
        assert!(!m.apuntado()[0].contains("<allocation"));
        // Y la copia de una capa reserva lo que mide el origen.
        portal.recibir("vdi-o", &mut &datos[..], None)?;
        portal.incorporar("vdi-o", 8 << 20, None)?;
        m.apuntado();
        portal.copiar_capa("vdi-o", "vdi-c")?;
        let d = m.apuntado();
        assert!(
            d.iter()
                .any(|x| x.contains(&reserva) && x.contains("vdi-c")),
            "{d:?}"
        );
        Ok(())
    }
    #[test]
    fn leer_a_medias_no_parece_un_final() -> Res<()> {
        let (_t, m, a) = preparar()?;
        for f in [
            json!({"corte_bajada":300_000}),
            json!({"no_acaba_bajada":1}),
        ] {
            m.fallar(f);
            let mut l = a.leer_disco("vdi-uno")?;
            assert!(io::copy(&mut l, &mut io::sink()).is_err());
            assert!(l.read(&mut [0; 9]).is_err());
        }
        m.fallar(json!({}));
        cerrar(&m.0.lecturas).clear();
        let mut l = a.leer_disco("vdi-uno")?;
        assert_eq!(l.read(&mut [])?, 0);
        assert_eq!(l.read(&mut [0; 9])?, 9);
        drop(l);
        let tramo = format!("bajar vdi-uno 0 {TOPE_LECTURA}");
        assert_eq!(*cerrar(&m.0.lecturas), [tramo.as_str(), "abortar"]);
        cerrar(&m.0.lecturas).clear();
        let mut l = a.leer_disco("vdi-uno")?;
        io::copy(&mut l, &mut io::sink())?;
        assert_eq!(l.read(&mut [0; 9])?, 0);
        drop(l);
        assert_eq!(*cerrar(&m.0.lecturas), [tramo.as_str(), "acabar"]);
        Ok(())
    }
    #[test]
    fn sin_ver_todos_los_discos_no_se_borra() -> Res<()> {
        let (_t, m, a) = preparar()?;
        m.fallar(json!({"ilegible":"vdi-uno"}));
        assert!(a.borrar_disco("vdi-plantilla-a", false).is_err());
        assert!(a.inventario(&BTreeSet::new()).is_err());
        assert!(m.nombres()?.contains(&"vdi-plantilla-a".to_owned()));
        Ok(())
    }
    /// Donde Python no mira o se queda a medias.
    #[test]
    fn un_medio_no_se_sale_de_su_archivo() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let n = "vdi-1-medio-2.iso";
        a.crudo(n, 1000, true)?;
        assert!(a.crudo("vdi-otro", 0, true).is_err() && a.crudo("vdi-otro", -1, false).is_err());
        a.escribir(n, 0, &[7; 1000])?;
        cerrar(&m.0.diario).clear();
        cerrar(&m.0.lecturas).clear();
        for (desde, largo) in [
            (0, 1001),
            (1000, 1),
            (999, 2),
            (i64::MAX, 1),
            (-1, 1),
            (5, -1),
        ] {
            assert!(a.leer(n, desde, largo).is_err(), "{desde} {largo}");
            if let Ok(largo) = usize::try_from(largo) {
                assert!(a.escribir(n, desde, &vec![1; largo]).is_err());
            }
        }
        assert!(a.leer(n, 0, 17 << 20).is_err());
        // Para libvirt, un largo de cero es hasta el final.
        assert!(a.leer(n, 3, 0)?.is_empty() && a.leer(n, 1000, 0)?.is_empty());
        a.escribir(n, 3, &[])?;
        assert!(cerrar(&m.0.diario).is_empty() && cerrar(&m.0.lecturas).is_empty());
        // Su contenido dice que es un disco enorme sobre otro archivo del servidor.
        let mut falso = vec![0; 1000];
        falso[..4].copy_from_slice(b"QFI\xfb");
        falso[24..32].copy_from_slice(&(1u64 << 40).to_be_bytes());
        a.escribir(n, 0, &falso)?;
        assert_eq!(a.medida(n)?.capacidad, 1 << 40);
        assert!(a.leer(n, 0, 1001).is_err() && a.escribir(n, 1000, &[1]).is_err());
        assert_eq!(a.leer(n, 0, 1000)?, falso);
        assert_eq!(std::fs::metadata(m.ruta(n))?.len(), 1000);
        Ok(())
    }
    #[test]
    fn un_volcado_es_una_sola_transferencia() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let n = "vdi-1-medio-v.iso";
        let dato: Vec<_> = (0..900_000u32).map(|i| (i % 251) as u8).collect();
        let leer = || Ok::<_, Error>(std::fs::read(m.ruta(n))?);
        let nuevo = || -> Res<()> {
            a.borrar_disco(n, false)?;
            a.crudo(n, 900_000, true)?;
            cerrar(&m.0.diario).clear();
            Ok(())
        };
        nuevo()?;
        // Aunque el almacén admita solo una parte cada vez, no falta ni se mueve nada.
        m.fallar(json!({"parte":70_001}));
        let mut v = a.volcado(n, 0, 600_000)?;
        for t in dato[..600_000].chunks(130_000) {
            v.escribir(t.to_vec())?;
        }
        assert!(v.escribir(vec![1]).is_err(), "no se sale de su tramo");
        v.cerrar()?;
        let mut v = a.volcado(n, 600_000, 300_000)?;
        v.escribir(dato[600_000..].to_vec())?;
        v.cerrar()?;
        assert!(leer()? == dato);
        let diario = m.apuntado();
        let de = |x: &str| diario.iter().filter(|d| d.starts_with(x)).count();
        assert_eq!((de("subir"), de("acabar"), de("abortar")), (2, 2, 0));
        for (desde, largo) in [(0, 0), (0, -1), (-1, 5), (0, 900_001), (900_000, 1)] {
            assert!(a.volcado(n, desde, largo).is_err(), "{desde} {largo}");
        }
        assert!(m.apuntado().is_empty());
        // Un corte de quien sube: vale lo que ha llegado.
        nuevo()?;
        m.fallar(json!({}));
        let mut v = a.volcado(n, 0, 900_000)?;
        v.escribir(dato[..5000].to_vec())?;
        v.cerrar()?;
        assert!(leer()?[..5000] == dato[..5000]);
        // Lleno, cortado o sin confirmar: no hay final bueno y tampoco se puede seguir.
        for f in [json!({"lleno":300_000}), json!({"corte_subida":300_000})] {
            m.fallar(f);
            let mut v = a.volcado(n, 0, 900_000)?;
            assert!(v.escribir(dato.clone()).is_err());
            assert!(v.escribir(vec![]).is_err() && v.cerrar().is_err());
            assert_eq!(m.apuntado().last().map(String::as_str), Some("abortar"));
        }
        m.fallar(json!({"no_acaba_subida":1}));
        let mut v = a.volcado(n, 0, 900_000)?;
        v.escribir(dato.clone())?;
        assert!(v.cerrar().is_err());
        m.fallar(json!({}));
        m.apuntado();
        drop(a.volcado(n, 0, 9)?);
        assert_eq!(m.apuntado().last().map(String::as_str), Some("abortar"));
        Ok(())
    }
    #[test]
    fn un_archivo_a_medias_no_se_queda() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let dato: Vec<_> = (0..600_000u32).map(|i| i as u8 | 1).collect();
        for f in [
            json!({"lleno":0}),
            json!({"lleno":300_000}),
            json!({"corte_subida":300_000}),
            json!({"no_acaba_subida":1}),
            json!({"corte_bajada":0}),
            json!({"no_acaba_bajada":1}),
        ] {
            m.fallar(f.clone());
            assert!(a.crudo_con("vdi-vars", &dato, false).is_err(), "{f}");
            assert!(!m.nombres()?.contains(&"vdi-vars".to_owned()), "{f}");
        }
        // Si no contesta, tampoco se queda esperando.
        let (p, mut b) = (Arc::new(Barrier::new(2)), a.clone());
        b.tramos.limite = Duration::from_millis(50);
        *cerrar(&m.0.pausa) = Some(p.clone());
        m.fallar(json!({}));
        let e = b.crudo_con("vdi-lento", &dato, false).unwrap_err();
        assert!(e.to_string().starts_with("El almacén no contesta."), "{e}");
        assert!(!m.nombres()?.contains(&"vdi-lento".to_owned()));
        p.wait();
        p.wait();
        // Si el portal muere a mitad, el principio sigue a cero.
        m.fallar(json!({"lleno":300_000,"no_borra":1}));
        assert!(a.crudo_con("vdi-vars", &dato, false).is_err());
        assert_eq!(std::fs::read(m.ruta("vdi-vars"))?[..MARCA], [0; MARCA]);
        assert!(!a.existe_disco("vdi-vars")? && en_uso(a.leer("vdi-vars", 0, 1)));
        m.fallar(json!({}));
        a.borrar_disco("vdi-vars", false)?;
        a.crudo_con("vdi-vars", &dato, false)?;
        a.copiar_crudo("vdi-vars", "vdi-vars-2")?;
        assert_eq!(std::fs::read(m.ruta("vdi-vars"))?, dato);
        // Los que ya estaban no se tocan.
        assert!(a.crudo_con("vdi-vars", &[1; 90], false).is_err());
        assert!(iguales(&m, "vdi-vars", "vdi-vars")? && std::fs::read(m.ruta("vdi-vars"))? == dato);
        a.crudo_con("vdi-corto", b"abc", true)?;
        assert_eq!(std::fs::read(m.ruta("vdi-corto"))?, b"abc");
        Ok(())
    }
    #[test]
    fn un_medio_colgado_no_para_a_los_demas() -> Res<()> {
        let (_t, m, mut a) = preparar()?;
        for n in ["vdi-1-medio-a", "vdi-1-medio-b"] {
            a.crudo(n, 100, true)?;
        }
        a.tramos.limite = Duration::from_millis(50);
        let p = Arc::new(Barrier::new(2));
        *cerrar(&m.0.pausa) = Some(p.clone());
        m.fallar(json!({"cuelga":"vdi-1-medio-a"}));
        let mal = |r: Res<Vec<u8>>| r.unwrap_err().to_string();
        let texto = "El almacén no contesta. Espera un momento.";
        assert_eq!(mal(a.leer("vdi-1-medio-a", 0, 9)), texto);
        a.tramos.limite = Duration::from_secs(9);
        let inicio = Instant::now();
        assert_eq!(mal(a.leer("vdi-1-medio-a", 0, 9)), texto, "al momento");
        assert_eq!(a.leer("vdi-1-medio-b", 0, 9)?, [0; 9]);
        a.escribir("vdi-1-medio-b", 0, b"b")?;
        assert!(inicio.elapsed() < Duration::from_secs(5));
        p.wait();
        while a.leer("vdi-1-medio-a", 0, 9).is_err() {
            assert!(inicio.elapsed() < Duration::from_secs(9));
            thread::sleep(Duration::from_millis(2));
        }
        Ok(())
    }
    #[test]
    fn mas_de_1024_volumenes() -> Res<()> {
        let _guardada = Connect::open(Some("test:///default"))?; // conserva el estado del controlador
        let l = Libvirt::nuevo("test:///default", "default-pool", None);
        for i in 0..1100 {
            let n = format!("vdi-mil-{i}");
            l.crear(&xml(&n, "bytes", 1, "raw", PROPIO, ""), None)?;
        }
        let nombres = l.nombres()?.into_iter();
        assert_eq!(nombres.filter(|n| n.starts_with("vdi-mil-")).count(), 1100);
        Ok(())
    }
    /// Lento no es mudo: la restauración aguanta lo que al portal le haría cortar.
    #[test]
    fn la_consola_aguanta_un_libvirt_lento() -> Res<()> {
        let mut l = Libvirt::nuevo("test:///default", "default-pool", None).paciente();
        l.enlace.abrir = Arc::new(|| {
            thread::sleep(Duration::from_secs(12)); // más que el plazo del portal
            Ok(Connect::open(Some("test:///default"))?)
        });
        l.enlace.c()?;
        Ok(())
    }
    #[test]
    fn un_libvirt_mudo_no_deja_esperando() -> Res<()> {
        let t = tempfile::tempdir()?;
        let zocalo = t.path().join("s");
        // Deja conectar y no contesta nunca.
        let _oye = std::os::unix::net::UnixListener::bind(&zocalo)?;
        let uri = format!("test+unix:///default?socket={}", zocalo.display());
        let mut l = Libvirt::nuevo(&uri, "default-pool", None);
        l.enlace.limite = Duration::from_millis(200);
        let (tx, rx) = std::sync::mpsc::channel();
        thread::spawn(move || tx.send(l.bajar("x", None).err().map(|e| e.to_string())));
        let e = rx.recv_timeout(Duration::from_secs(8))?;
        assert!(
            e.as_ref().is_some_and(|e| e.contains("no contesta")),
            "{e:?}"
        );
        Ok(())
    }
    #[test]
    fn una_copia_cortada_no_se_queda() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let copias: [&dyn Fn() -> Res<()>; 4] = [
            &|| a.copiar_disco("vdi-uno", "vdi-c"),
            &|| a.copiar_crudo("vdi-uno", "vdi-c"),
            &|| a.copiar_capa("vdi-uno", "vdi-c"),
            &|| a.para_copia_viva("vdi-uno", "vdi-c", || Ok(())),
        ];
        for (i, copiar) in copias.iter().enumerate() {
            m.fallar(json!({"corte_crear":1}));
            assert!(copiar().is_err(), "{i}");
            assert!(!m.nombres()?.contains(&"vdi-c".to_owned()), "{i}");
        }
        // Uno que ya estaba no se toca.
        a.disco_vacio("vdi-c", 1)?;
        for copiar in copias {
            assert!(copiar().is_err());
            assert!(a.existe_disco("vdi-c")?);
        }
        Ok(())
    }
    #[test]
    fn si_escriben_en_el_origen_la_copia_no_vale() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let copias: [&dyn Fn() -> Res<()>; 2] = [&|| a.copiar_disco("vdi-uno", "vdi-c"), &|| {
            a.copiar_crudo("vdi-uno", "vdi-c")
        }];
        for copiar in copias {
            m.fallar(json!({"escriben":1}));
            assert!(copiar().is_err());
            assert!(!m.nombres()?.contains(&"vdi-c".to_owned()));
            // Libvirt cambia el dueño de una base al encender otra máquina: eso no es escribir.
            m.fallar(json!({"permisos":1}));
            copiar()?;
            a.borrar_disco("vdi-c", false)?;
        }
        Ok(())
    }
    #[test]
    fn la_base_tiene_que_ser_la_de_este_almacen() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let fuera = tempfile::tempdir()?;
        let otra = fuera.path().join("vdi-plantilla-a");
        std::fs::copy(m.ruta("vdi-plantilla-a"), &otra)?;
        let capa = fuera.path().join("capa");
        let (de, en) = (otra.to_str(), capa.to_str());
        let (de, en) = (de.ok_or("Ruta rara.")?, en.ok_or("Ruta rara.")?);
        qemu_img(&["create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", de, en])?;
        let base = Some("vdi-plantilla-a");
        assert!(a.recibir("vdi-r", &mut File::open(&capa)?, base).is_err());
        assert!(!m.nombres()?.contains(&"vdi-r".to_owned()));
        Ok(())
    }
    #[test]
    fn un_disco_con_los_datos_en_otro_archivo_no_entra() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let fuera = tempfile::tempdir()?;
        let (datos, disco) = (fuera.path().join("datos"), fuera.path().join("disco"));
        let como = format!("data_file={}", datos.display());
        let en = disco.to_str().ok_or("Ruta rara.")?;
        qemu_img(&["create", "-q", "-f", "qcow2", "-o", &como, en, "1M"])?;
        assert!(a.recibir("vdi-r", &mut File::open(&disco)?, None).is_err());
        assert!(!m.nombres()?.contains(&"vdi-r".to_owned()));
        Ok(())
    }
    #[test]
    fn copiar_una_capa_cuya_base_se_ha_movido() -> Res<()> {
        let (_t, m, a) = preparar()?;
        let vieja = "/antes/vdi-plantilla-a";
        let ruta = m.ruta("vdi-uno");
        qemu_img(&[
            "rebase", "-u", "-f", "qcow2", "-b", vieja, "-F", "qcow2", &ruta,
        ])?;
        a.copiar_capa("vdi-uno", "vdi-c")?;
        let escrito = std::fs::read(m.ruta("vdi-c"))?;
        let dice = |r: &str| escrito.windows(r.len()).any(|x| x == r.as_bytes());
        assert!(dice(&m.ruta("vdi-plantilla-a")) && !dice(vieja));
        Ok(())
    }
}
