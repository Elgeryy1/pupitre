//! Máquinas de libvirt. Traduce esa mitad de `vdi/motor.py`. Se buscan siempre por UUID, y antes de parar, cambiar o borrar una se
//! mira que su nombre lleve nuestro prefijo: en el mismo libvirt hay máquinas ajenas.
use super::{
    Enlace, Error, Finales, Plazos,
    almacen::{Almacen, Flujo, cerrar, escapar, sin_carpeta, vaciar},
    anotar, libvirt as c_libvirt, miniatura,
};
use crate::xml::redes::Configuracion;
use pupitre::foto_vnc::fotografiar;
use std::{
    collections::{BTreeMap, BTreeSet},
    os::fd::OwnedFd,
    sync::{Arc, Mutex},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use virt::{
    domain::Domain, error::Error as Fallo, network::Network,
    storage_pool::StoragePool, stream::Stream, sys,
};
use xmltree::{Element, EmitterConfig, XMLNode};

pub type Res<T> = Result<T, Error>;
type Una = Box<dyn Maquina>;

/// Las llamadas a libvirt que hacen falta. Las pruebas ponen aquí uno de mentira.
pub trait Conexion: Send + Sync {
    fn viva(&self) -> bool;
    fn maquina(&self, uuid: &str) -> Res<Option<Una>>;
    /// Las encendidas, o solo las que están en pausa.
    fn lista(&self, en_pausa: bool) -> Res<Vec<Una>>;
    /// También las definidas que están apagadas.
    fn todas(&self) -> Res<Vec<Una>>;
    fn crear(&self, xml: &str) -> Res<()>;
    fn definir(&self, xml: &str) -> Res<Una>;
    fn almacenes(&self) -> Res<Vec<String>>;
    fn definir_almacen(&self, xml: &str) -> Res<Box<dyn Recurso>>;
    fn almacen(&self, nombre: &str) -> Res<Box<dyn Recurso>>;
    fn redes(&self) -> Res<Vec<String>>;
    fn definir_red(&self, xml: &str) -> Res<Box<dyn Recurso>>;
    fn red(&self, nombre: &str) -> Res<Box<dyn Recurso>>;
    fn filtros(&self) -> Res<Vec<String>>;
    fn definir_filtro(&self, xml: &str) -> Res<()>;
    fn quitar_filtro(&self, nombre: &str) -> Res<()>;
}
pub trait Recurso {
    fn construir(&self) -> Res<()>;
    /// Que se encienda con el servidor.
    fn siempre(&self) -> Res<()>;
    fn activo(&self) -> Res<bool>;
    fn iniciar(&self) -> Res<()>;
}
pub trait Maquina: Send {
    /// La misma, con su propia referencia.
    fn otra(&self) -> Una;
    fn uuid(&self) -> Res<String>;
    fn nombre(&self) -> Res<String>;
    fn xml(&self) -> Res<String>;
    fn estado(&self) -> Res<(u32, u32)>;
    fn reanudar(&self) -> Res<()>;
    fn poner_hora(&self, hora: Duration) -> Res<()>;
    /// Cambia un aparato de la máquina en marcha.
    fn cambiar(&self, xml: &str) -> Res<()>;
    fn apagar(&self, modo: u32) -> Res<()>;
    fn reiniciar(&self) -> Res<()>;
    fn reset(&self) -> Res<()>;
    fn destruir(&self) -> Res<()>;
    /// Solo si QEMU acaba a tiempo por las buenas.
    fn destruir_con_cuidado(&self) -> Res<()>;
    /// Olvida la definición y su TPM.
    fn olvidar(&self) -> Res<()>;
    fn agente(&self, orden: &str, segundos: i32) -> Res<String>;
    fn tope_agente(&self, segundos: i32) -> Res<()>;
    fn congelar(&self) -> Res<i32>;
    fn descongelar(&self) -> Res<()>;
    fn copiar(&self, xml: &str) -> Res<()>;
    fn ocupada(&self) -> Res<bool>;
    fn copia_bien(&self) -> Res<bool>;
    fn abortar(&self) -> Res<()>;
    fn pantalla(&self) -> Res<OwnedFd>;
    /// Imagen de la primera pantalla. El formato lo elige libvirt.
    fn captura(&self) -> Res<Box<dyn Flujo>>;
}
/// Las esperas también se cambian en las pruebas.
pub trait Reloj: Send + Sync {
    fn ahora(&self) -> Duration;
    fn dormir(&self, cuanto: Duration);
    /// Desde 1970.
    fn hora(&self) -> Duration;
}

/// Lo que ha dicho libvirt. Sin código si el fallo es nuestro.
pub fn codigo(e: &Error) -> Option<u32> {
    #[cfg(test)]
    if let Some(x) = e.downcast_ref::<super::pruebas::Rechazo>() {
        return Some(x.0);
    }
    Some(e.downcast_ref::<Fallo>()?.code().to_raw())
}
fn si_esta<T>(r: Result<T, Fallo>) -> Res<Option<T>> {
    match r {
        Ok(x) => Ok(Some(x)),
        Err(e) if e.code().to_raw() == sys::VIR_ERR_NO_DOMAIN => Ok(None),
        Err(e) => Err(e.into()),
    }
}
impl Conexion for c_libvirt::Suscrita {
    fn viva(&self) -> bool {
        super::viva(self)
    }
    fn maquina(&self, uuid: &str) -> Res<Option<Una>> {
        let d = si_esta(self.lookup_domain_by_uuid_string(uuid))?;
        Ok(d.map(|d| Box::new(d) as _))
    }
    fn lista(&self, en_pausa: bool) -> Res<Vec<Una>> {
        let cuales = if en_pausa {
            sys::VIR_CONNECT_LIST_DOMAINS_PAUSED
        } else {
            sys::VIR_CONNECT_LIST_DOMAINS_ACTIVE
        };
        let l = self.list_all_domains(cuales)?;
        Ok(l.into_iter().map(|d| Box::new(d) as _).collect())
    }
    fn todas(&self) -> Res<Vec<Una>> {
        let l = self.list_all_domains(0)?;
        Ok(l.into_iter().map(|d| Box::new(d) as _).collect())
    }
    fn crear(&self, xml: &str) -> Res<()> {
        self.create_domain_xml(xml, 0)?;
        Ok(())
    }
    fn definir(&self, xml: &str) -> Res<Una> {
        Ok(Box::new(self.define_domain_xml(xml)?))
    }
    fn almacenes(&self) -> Res<Vec<String>> {
        let l = self.list_all_storage_pools(0)?;
        l.iter().map(|p| Ok(p.name()?)).collect()
    }
    fn definir_almacen(&self, xml: &str) -> Res<Box<dyn Recurso>> {
        Ok(Box::new(self.define_storage_pool_xml(xml, 0)?))
    }
    fn almacen(&self, nombre: &str) -> Res<Box<dyn Recurso>> {
        Ok(Box::new(self.lookup_storage_pool_by_name(nombre)?))
    }
    fn redes(&self) -> Res<Vec<String>> {
        let l = self.list_all_networks(0)?;
        l.iter().map(|n| Ok(n.name()?)).collect()
    }
    fn definir_red(&self, xml: &str) -> Res<Box<dyn Recurso>> {
        Ok(Box::new(self.define_network_xml(xml)?))
    }
    fn red(&self, nombre: &str) -> Res<Box<dyn Recurso>> {
        Ok(Box::new(self.lookup_network_by_name(nombre)?))
    }
    fn filtros(&self) -> Res<Vec<String>> {
        Ok(self.list_nw_filters()?)
    }
    fn definir_filtro(&self, xml: &str) -> Res<()> {
        self.define_nwfilter_xml(xml)?;
        Ok(())
    }
    fn quitar_filtro(&self, nombre: &str) -> Res<()> {
        Ok(self.lookup_nwfilter_by_name(nombre)?.undefine()?)
    }
}
impl Recurso for StoragePool {
    fn construir(&self) -> Res<()> {
        Ok(self.build(0)?)
    }
    fn siempre(&self) -> Res<()> {
        Ok(self.set_autostart(true)?)
    }
    fn activo(&self) -> Res<bool> {
        Ok(self.is_active()?)
    }
    fn iniciar(&self) -> Res<()> {
        Ok(self.create(0)?)
    }
}
impl Recurso for Network {
    fn construir(&self) -> Res<()> {
        Ok(())
    }
    fn siempre(&self) -> Res<()> {
        Ok(self.set_autostart(true)?)
    }
    fn activo(&self) -> Res<bool> {
        Ok(self.is_active()?)
    }
    fn iniciar(&self) -> Res<()> {
        Ok(self.create()?)
    }
}
impl Maquina for Domain {
    fn otra(&self) -> Una {
        Box::new(self.clone())
    }
    fn uuid(&self) -> Res<String> {
        Ok(self.uuid_string()?)
    }
    fn nombre(&self) -> Res<String> {
        Ok(self.name()?)
    }
    fn xml(&self) -> Res<String> {
        Ok(self.xml_desc(0)?)
    }
    fn estado(&self) -> Res<(u32, u32)> {
        Ok(c_libvirt::estado(self)?)
    }
    fn reanudar(&self) -> Res<()> {
        Ok(self.resume()?)
    }
    fn poner_hora(&self, hora: Duration) -> Res<()> {
        let (s, ns) = (hora.as_secs().try_into()?, hora.subsec_nanos().try_into()?);
        Ok(self.set_time(s, ns, 0)?)
    }
    fn cambiar(&self, xml: &str) -> Res<()> {
        Ok(self.update_device_flags(xml, sys::VIR_DOMAIN_AFFECT_LIVE)?)
    }
    fn apagar(&self, modo: u32) -> Res<()> {
        Ok(self.shutdown_flags(modo)?)
    }
    fn reiniciar(&self) -> Res<()> {
        Ok(self.reboot(0)?)
    }
    fn reset(&self) -> Res<()> {
        Ok(Domain::reset(self)?)
    }
    fn destruir(&self) -> Res<()> {
        Ok(self.destroy()?)
    }
    fn destruir_con_cuidado(&self) -> Res<()> {
        Ok(self.destroy_flags(sys::VIR_DOMAIN_DESTROY_GRACEFUL)?)
    }
    fn olvidar(&self) -> Res<()> {
        Ok(self.undefine_flags(sys::VIR_DOMAIN_UNDEFINE_TPM)?)
    }
    fn agente(&self, orden: &str, segundos: i32) -> Res<String> {
        c_libvirt::agente(self, orden, segundos)
    }
    fn tope_agente(&self, segundos: i32) -> Res<()> {
        Ok(c_libvirt::tope_agente(self, segundos)?)
    }
    fn congelar(&self) -> Res<i32> {
        Ok(c_libvirt::congelar(self)?)
    }
    fn descongelar(&self) -> Res<()> {
        c_libvirt::descongelar(self)?;
        Ok(())
    }
    fn copiar(&self, xml: &str) -> Res<()> {
        c_libvirt::copiar(self, xml)
    }
    fn ocupada(&self) -> Res<bool> {
        Ok(c_libvirt::tarea(self, false)?.0 != 0)
    }
    fn copia_bien(&self) -> Res<bool> {
        Ok(c_libvirt::tarea(self, true)?.1)
    }
    fn abortar(&self) -> Res<()> {
        Ok(c_libvirt::abortar(self)?)
    }
    fn pantalla(&self) -> Res<OwnedFd> {
        c_libvirt::pantalla(self, 0)
    }
    fn captura(&self) -> Res<Box<dyn Flujo>> {
        let s = Stream::new(&self.connect()?, 0)?;
        self.screenshot(&s, 0, 0)?;
        Ok(Box::new(s))
    }
}
struct Pared(Instant);
impl Reloj for Pared {
    fn ahora(&self) -> Duration {
        self.0.elapsed()
    }
    fn dormir(&self, cuanto: Duration) {
        std::thread::sleep(cuanto);
    }
    fn hora(&self) -> Duration {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
    }
}

/// Dónde está abierto un disco.
pub struct Uso {
    pub uuid: String,
    pub destino: String,
    pub lectura: bool,
}
const AJENA: &str = "Esa máquina no es de este portal.";
/// Segundos que se espera al agente. Sin decirlo, libvirt espera sin fin a uno que no conteste.
const AGENTE: i32 = 10;

fn a_texto(x: &Element) -> Res<String> {
    let mut b = Vec::new();
    x.write_with_config(
        &mut b,
        EmitterConfig::new().write_document_declaration(false),
    )?;
    Ok(String::from_utf8(b)?)
}
fn nodo(nombre: &str, atributos: &[(&str, &str)], dentro: Vec<Element>) -> Element {
    let mut x = Element::new(nombre);
    let l = atributos.iter().map(|(k, v)| ((*k).into(), (*v).into()));
    x.attributes.extend(l);
    x.children = dentro.into_iter().map(XMLNode::Element).collect();
    x
}
pub(super) fn aparatos<'a>(raiz: &'a Element, clase: &'a str) -> impl Iterator<Item = &'a Element> {
    let todos = raiz.get_child("devices").into_iter();
    todos
        .flat_map(|d| d.children.iter().filter_map(XMLNode::as_element))
        .filter(move |x| x.name == clase)
}
pub(super) fn dato<'a>(x: &'a Element, hijo: &str, clave: &str) -> Option<&'a str> {
    Some(x.get_child(hijo)?.attributes.get(clave)?.as_str())
}
fn texto(x: &Element, hijo: &str) -> String {
    let t = x.get_child(hijo).and_then(Element::get_text);
    t.unwrap_or_default().trim().to_owned()
}

/// Las réplicas comparten la conexión y los avisos.
#[derive(Clone)]
pub struct Maquinas {
    enlace: Arc<Enlace<Arc<dyn Conexion>>>,
    /// De cada máquina, si su último final fue un apagado o se cayó.
    finales: Arc<Mutex<Finales>>,
    pub(super) reloj: Arc<dyn Reloj>,
    red: Arc<Configuracion>,
    pozo: String,
    carpeta: String,
    pub(super) fotos: Plazos,
}
impl Maquinas {
    pub fn nuevas(uri: &str, pozo: &str, carpeta: &str, red: Configuracion) -> Self {
        let finales: Arc<Mutex<Finales>> = Arc::default();
        let (uri, prefijo, de_aviso) = (uri.to_owned(), red.prefijo.clone(), finales.clone());
        let abrir = move || {
            let c = c_libvirt::conectar(&uri, c_libvirt::SALUDOS)?;
            let (prefijo, finales) = (prefijo.clone(), de_aviso.clone());
            let buzon = move |a| anotar(&mut cerrar(&finales), &prefijo, a);
            Ok(Arc::new(c_libvirt::suscribir(c, Box::new(buzon))?) as _)
        };
        let enlace = Enlace::nuevo(abrir, |c: &Arc<dyn Conexion>| c.viva());
        let reloj = Arc::new(Pared(Instant::now()));
        Self::sobre(enlace, finales, reloj, red, (pozo, carpeta))
    }
    pub(super) fn sobre(
        enlace: Enlace<Arc<dyn Conexion>>,
        finales: Arc<Mutex<Finales>>,
        reloj: Arc<dyn Reloj>,
        red: Configuracion,
        (pozo, carpeta): (&str, &str),
    ) -> Self {
        Self {
            enlace: Arc::new(enlace),
            finales,
            reloj,
            red: Arc::new(red),
            pozo: pozo.into(),
            carpeta: carpeta.into(),
            fotos: Plazos::nuevos("El escritorio no manda su imagen. Espera un momento.", 20),
        }
    }
    pub fn prefijo(&self) -> &str {
        &self.red.prefijo
    }
    pub fn carpeta(&self) -> &str {
        &self.carpeta
    }
    pub fn ruta(&self, disco: &str) -> String {
        format!("{}/{disco}", self.carpeta)
    }
    fn c(&self) -> Res<Arc<dyn Conexion>> {
        self.enlace.c()
    }
    fn nuestro(&self, nombre: &str) -> bool {
        nombre
            .strip_prefix(self.prefijo())
            .is_some_and(|r| r.starts_with('-'))
    }
    pub(super) fn dormir(&self, ms: u64) {
        self.reloj.dormir(Duration::from_millis(ms));
    }
    /// `None` si no está. Si no es nuestra, falla.
    pub fn propia(&self, uuid: &str) -> Res<Option<Una>> {
        self.propia_de(self.c()?.as_ref(), uuid)
    }
    fn propia_de(&self, c: &dyn Conexion, uuid: &str) -> Res<Option<Una>> {
        match c.maquina(uuid)? {
            Some(d) if !self.nuestro(&d.nombre()?) => Err(AJENA.into()),
            Some(d) if self.de_olvido(d.as_ref())? => Ok(None),
            d => Ok(d),
        }
    }
    fn para_olvidar(&self, id: &str) -> String {
        format!("{}-olvidar-{id}", self.prefijo())
    }
    /// La que se define para olvidar un TPM. Si se quedó a medias tiene el mismo UUID, pero no es el escritorio ni está en marcha.
    fn de_olvido(&self, d: &dyn Maquina) -> Res<bool> {
        Ok(d.nombre()? == self.para_olvidar(&d.uuid()?))
    }

    /// Cómo acabó la última vez: `true`, la apagaron desde dentro o desde aquí; `false`, se cayó; `None`, no se sabe.
    /// Las máquinas son de un solo arranque: al pararse, libvirt ya no guarda el motivo.
    pub fn ultimo_final(&self, uuid: &str) -> Option<bool> {
        cerrar(&self.finales).get(uuid).copied()
    }

    // Preparación: solo crea lo que falta y nunca cambia recursos ajenos
    pub fn preparar(&self) -> Res<Vec<&'static str>> {
        let (c, red, mut hecho) = (self.c()?, &self.red, vec![]);
        if !c.almacenes()?.contains(&self.pozo) {
            let p = c.definir_almacen(&format!(
                "<pool type='dir'><name>{}</name><target><path>{}</path></target></pool>",
                escapar(&self.pozo),
                escapar(&self.carpeta)
            ))?;
            p.construir()?;
            p.siempre()?;
            hecho.push("almacén");
        }
        let p = c.almacen(&self.pozo)?;
        if !p.activo()? {
            p.iniciar()?;
        }
        if !c.filtros()?.contains(&red.filtro) {
            c.definir_filtro(&red.xml_filtro())?;
            hecho.push("filtro");
        }
        self.quitar_filtros(Some(&red.filtro))?;
        if !c.redes()?.contains(&red.red) {
            // Sin «no-ping», dnsmasq tarda 3 s por escritorio y de uno en uno: una clase entera se queda sin red al arrancar.
            let n = c.definir_red(&format!(
                "<network xmlns:dnsmasq='http://libvirt.org/schemas/network/dnsmasq/1.0'><name>{}</name><forward mode='nat'/>\
                 <bridge name='vdi0' stp='on' delay='0'/><ip address='10.77.0.1' netmask='255.255.255.0'><dhcp>\
                 <range start='10.77.0.10' end='10.77.0.250'><lease expiry='30' unit='minutes'/></range></dhcp></ip>\
                 <dnsmasq:options><dnsmasq:option value='no-ping'/></dnsmasq:options></network>",
                escapar(&red.red)
            ))?;
            n.siempre()?;
            hecho.push("red");
        }
        let n = c.red(&red.red)?;
        if !n.activo()? {
            n.iniciar()?;
        }
        Ok(hecho)
    }
    /// Los de versiones anteriores que ya no usa nadie. Libvirt no deja quitar uno que use una máquina encendida.
    pub fn quitar_filtros(&self, menos: Option<&str>) -> Res<()> {
        let c = self.c()?;
        for n in c.filtros()? {
            if self.red.filtro_propio(&n) && menos != Some(n.as_str()) {
                let _ = c.quitar_filtro(&n);
            }
        }
        Ok(())
    }

    // Consultas
    /// Todas las encendidas, sean o no del portal.
    pub fn en_marcha(&self) -> Res<BTreeSet<String>> {
        self.c()?.lista(false)?.iter().map(|d| d.uuid()).collect()
    }
    /// En pausa por un error al escribir en su disco, casi siempre porque el servidor se ha quedado sin sitio. QEMU las para para no perder nada.
    pub fn congeladas(&self) -> Res<BTreeSet<String>> {
        let l = self.c()?.lista(true)?;
        let por_disco = (sys::VIR_DOMAIN_PAUSED, sys::VIR_DOMAIN_PAUSED_IOERROR);
        let mut res = BTreeSet::new();
        for d in l {
            match d.estado() {
                Ok(e) if e == por_disco => drop(res.insert(d.uuid()?)),
                Ok(_) => {}
                Err(e) if codigo(&e) == Some(sys::VIR_ERR_NO_DOMAIN) => {}
                // Si no se sabe, no se puede decir que ya siga.
                Err(e) => return Err(e),
            }
        }
        Ok(res)
    }
    /// Lo que usa cada máquina encendida, sea o no del portal.
    fn encendidas(&self) -> Res<Vec<(String, Element)>> {
        let mut res = vec![];
        for d in self.c()?.lista(false)? {
            match d.uuid().and_then(|u| Ok((u, d.xml()?))) {
                Ok((u, x)) => res.push((u, Element::parse(x.as_bytes())?)),
                Err(e) if codigo(&e) == Some(sys::VIR_ERR_NO_DOMAIN) => {}
                // Si no se sabe qué discos usa, no se puede decir que estén libres.
                Err(e) => return Err(e),
            }
        }
        Ok(res)
    }
    /// Si lo tiene abierto alguna, como disco o como variables UEFI.
    pub fn en_uso(&self, nombre: &str) -> Res<bool> {
        let ruta = self.ruta(nombre);
        Ok(self.encendidas()?.iter().any(|(_, x)| {
            let vars = x.get_child("os").is_some_and(|os| {
                let otra = os.get_child("nvram").and_then(|n| dato(n, "source", "file"));
                texto(os, "nvram") == ruta || otra == Some(&ruta)
            });
            vars || aparatos(x, "disk").any(|d| dato(d, "source", "file") == Some(&ruta))
        }))
    }
    /// Los discos del almacén que tiene abiertos cualquier máquina encendida, sea o no del portal.
    pub fn discos_en_marcha(&self) -> Res<BTreeMap<String, Uso>> {
        let mut res = BTreeMap::new();
        for (uuid, raiz) in self.encendidas()? {
            for x in aparatos(&raiz, "disk") {
                let ruta = dato(x, "source", "file").unwrap_or_default();
                let nombre = sin_carpeta(ruta);
                if ruta != format!("{}/{nombre}", self.carpeta) {
                    continue;
                }
                let uso = Uso {
                    uuid: uuid.clone(),
                    destino: dato(x, "target", "dev").unwrap_or_default().into(),
                    lectura: x.get_child("readonly").is_some(),
                };
                res.insert(nombre.into(), uso);
            }
        }
        Ok(res)
    }
    /// Las de todas las máquinas, sean o no del portal, también apagadas.
    pub fn definiciones(&self) -> Res<Vec<Element>> {
        let mut res = vec![];
        for d in self.c()?.todas()? {
            match d.xml() {
                Ok(x) => res.push(Element::parse(x.as_bytes())?),
                Err(e) if codigo(&e) == Some(sys::VIR_ERR_NO_DOMAIN) => {}
                Err(e) => return Err(e),
            }
        }
        Ok(res)
    }
    /// Lo que usa la máquina en marcha.
    pub fn xml(&self, uuid: &str) -> Res<Option<String>> {
        self.propia(uuid)?.map(|d| d.xml()).transpose()
    }

    // Ciclo de vida
    /// `definir` da el XML en cada intento. Puede tardar: hay que llamar aquí sin tener cogida la base.
    pub fn encender(&self, uuid: &str, definir: &dyn Fn() -> Res<String>) -> Res<()> {
        for quedan in (0..3).rev() {
            match self.c()?.maquina(uuid)? {
                Some(d) if self.de_olvido(d.as_ref())? => d.olvidar()?,
                Some(d) if !self.nuestro(&d.nombre()?) => return Err(AJENA.into()),
                Some(_) => return Ok(()),
                None => {}
            }
            let xml = definir()?;
            let x = Element::parse(xml.as_bytes())?;
            if !texto(&x, "uuid").eq_ignore_ascii_case(uuid) || !self.nuestro(&texto(&x, "name")) {
                return Err("La definición no es de este escritorio.".into());
            }
            // Lo que pasó en el arranque anterior ya no cuenta, aunque se pierda el aviso de este.
            cerrar(&self.finales).remove(uuid);
            let Err(e) = self.c()?.crear(&xml) else {
                return Ok(());
            };
            if self.propia(uuid)?.is_some() {
                return Ok(());
            }
            // Sin efecto observado: el fallo es real. Si otro programa ha cogido el puerto de una red de prácticas entre mirarlo y usarlo,
            // al rehacer la definición se elige otro.
            if quedan == 0 || !e.to_string().contains("Address already in use") {
                return Err(e);
            }
            eprintln!("Puerto ocupado al encender un escritorio. Se prueba con otro.");
        }
        Ok(())
    }
    /// Lo pide, no lo espera. Si no hace caso, pasado un tiempo se fuerza.
    pub fn apagar(&self, uuid: &str) -> Res<()> {
        if let Some(d) = self.propia(uuid)? {
            let _ = d
                .apagar(0)
                .or_else(|_| d.apagar(sys::VIR_DOMAIN_SHUTDOWN_ACPI_POWER_BTN));
        }
        Ok(())
    }
    pub fn reset(&self, uuid: &str) -> Res<()> {
        self.propia(uuid)?.map_or(Ok(()), |d| d.reset())
    }
    pub fn reiniciar(&self, uuid: &str) -> Res<()> {
        self.propia(uuid)?.map_or(Ok(()), |d| d.reiniciar())
    }
    /// Al volver, la máquina ya no está.
    pub fn forzar(&self, uuid: &str) -> Res<()> {
        // Puede acabar sola entre una orden y otra.
        let ya = |e: &Error| {
            matches!(
                codigo(e),
                Some(sys::VIR_ERR_NO_DOMAIN | sys::VIR_ERR_OPERATION_INVALID)
            )
        };
        if let Some(d) = self.propia(uuid)?
            && d.destruir_con_cuidado().is_err_and(|e| !ya(&e))
            && let Err(e) = d.destruir()
            && !ya(&e)
        {
            return Err(e);
        }
        for _ in 0..100 {
            if self.propia(uuid)?.is_none() {
                return Ok(());
            }
            self.dormir(100);
        }
        Err("La máquina no ha salido.".into())
    }
    pub fn seguir(&self, uuid: &str) -> Res<()> {
        let Some(d) = self.propia(uuid)? else {
            return Ok(());
        };
        d.reanudar()?;
        // Su reloj se quedó parado con ella. Sin «hwclock» dentro, como en Debian 13, el agente da error pero la hora ya está puesta.
        let _ = d
            .tope_agente(AGENTE)
            .and_then(|()| d.poner_hora(self.reloj.hora()));
        if self.red.atar {
            self.reenchufar(d.as_ref())?;
        }
        Ok(())
    }
    /// Tras una pausa larga su dirección ha caducado aquí y dentro no lo saben. Al quitar y poner el cable de internet la vuelven a pedir.
    fn reenchufar(&self, d: &dyn Maquina) -> Res<()> {
        let raiz = Element::parse(d.xml()?.as_bytes())?;
        for x in aparatos(&raiz, "interface") {
            // Con el cable quitado, alguien lo ha hecho a propósito.
            if x.attributes.get("type").map(String::as_str) != Some("network")
                || dato(x, "link", "state") == Some("down")
            {
                continue;
            }
            let mut x = x.clone();
            if x.get_child("link").is_none() {
                x.children.push(XMLNode::Element(Element::new("link")));
            }
            let mut poner = |que: &str| {
                let cable = x.get_mut_child("link").ok_or("Falta el cable.")?;
                cable.attributes.insert("state".into(), que.into());
                d.cambiar(&a_texto(&x)?)
            };
            let quitado = poner("down");
            if quitado.is_ok() {
                self.dormir(1000);
            }
            // Si se quedara quitado, la próxima vez parecería hecho a propósito.
            let mut puesto = poner("up");
            for _ in 0..2 {
                if puesto.is_err() {
                    self.dormir(500);
                    puesto = poner("up");
                }
            }
            puesto?;
            quitado?;
        }
        Ok(())
    }
    /// El estado del TPM es de libvirt y solo lo borra al olvidar una máquina definida: se define una vacía y se quita.
    pub fn olvidar_tpm(&self, uuid: &str) -> Res<()> {
        let id = uuid::Uuid::parse_str(uuid)?.hyphenated().to_string();
        let c = self.c()?;
        let nombre = self.para_olvidar(&id);
        let d = match c.maquina(&id)? {
            // Se quedó a medias la otra vez. Mientras siga ahí, el escritorio no puede arrancar.
            Some(d) if d.nombre()? == nombre => d,
            Some(_) => return Err("La máquina sigue en marcha.".into()),
            None => c.definir(&format!(
                "<domain type='kvm'><name>{}</name><uuid>{id}</uuid><memory unit='MiB'>64</memory>\
                 <os><type arch='x86_64' machine='q35'>hvm</type></os><devices><tpm model='tpm-crb'><backend type='emulator' version='2.0'/></tpm></devices></domain>",
                escapar(&nombre)
            ))?,
        };
        d.olvidar()
    }
    /// La primera pantalla, sin contraseña.
    pub fn pantalla(&self, uuid: &str) -> Res<Option<OwnedFd>> {
        self.propia(uuid)?.map(|d| d.pantalla()).transpose()
    }
    /// La primera pantalla en JPEG, dentro de un cuadrado de `lado`. `None` si está parada.
    pub fn miniatura(&self, uuid: &str, lado: u32) -> Res<Option<Vec<u8>>> {
        let (m, u) = (self.clone(), uuid.to_owned());
        self.fotos.hacer(uuid, move || {
            let Some(d) = m.propia(&u)? else {
                return Ok(None);
            };
            let toda = |f| vaciar(f, miniatura::TOPE + 1024, miniatura::DEMASIADO);
            let foto = match d.captura().and_then(toda) {
                Ok(b) => miniatura::leer(&b)?,
                // Con aceleración 3D libvirt no puede: se le pide a la propia pantalla.
                Err(e) if codigo(&e).is_some() => {
                    let Some(fd) = m.pantalla(&u)? else {
                        return Ok(None);
                    };
                    let (w, h, b) = fotografiar(fd, Duration::from_secs(5))?;
                    miniatura::de_vnc(w, h, &b)?
                }
                Err(e) => return Err(e),
            };
            Ok(Some(miniatura::encoger(&foto, lado)?))
        })
    }

    // Copias de un disco en uso
    /// Congelado no puede escribir nada: si se ha cortado la conexión, se insiste con otra durante un minuto.
    fn descongelar(&self, uuid: &str, mut c: Arc<dyn Conexion>, mut d: Una) {
        let (fin, mut veces) = (self.reloj.ahora() + Duration::from_secs(60), 0);
        while let Err(fallo) = d.descongelar() {
            self.dormir(500);
            let viva = c.viva();
            veces += u8::from(viva);
            if veces == 3 || self.reloj.ahora() > fin {
                eprintln!("No se ha podido descongelar un escritorio: {fallo}");
                return;
            }
            if !viva && let Ok(otra) = self.c() {
                match self.propia_de(otra.as_ref(), uuid) {
                    Ok(Some(x)) => (c, d) = (otra, x),
                    Ok(None) => return,
                    Err(_) => {}
                }
            }
        }
    }
    /// Lo que se le pide a libvirt: solo ese disco, sobre uno que ya existe.
    fn orden_de_copia(&self, d: &dyn Maquina, destino: &str, nuevo: &str) -> Res<String> {
        let (ruta, mut discos) = (format!("{}/{nuevo}", self.carpeta), vec![]);
        for x in aparatos(&Element::parse(d.xml()?.as_bytes())?, "disk") {
            let dev = dato(x, "target", "dev").ok_or("Hay un disco sin destino.")?;
            discos.push(if dev == destino {
                let como = [("name", dev), ("backup", "yes"), ("type", "file")];
                let tipo = nodo("driver", &[("type", "qcow2")], vec![]);
                nodo(
                    "disk",
                    &como,
                    vec![tipo, nodo("target", &[("file", &ruta)], vec![])],
                )
            } else {
                nodo("disk", &[("name", dev), ("backup", "no")], vec![])
            });
        }
        let discos = nodo("disks", &[], discos);
        a_texto(&nodo("domainbackup", &[("mode", "push")], vec![discos]))
    }
    /// Foto de un disco en uso, completa y de un solo instante, sin parar la máquina ni tocar su cadena. Devuelve si el invitado congeló
    /// sus archivos; si no, queda como tras un corte de luz: coherente, pero sin lo que estuviera a medio escribir.
    /// `cortar` falla cuando hay que dejarlo. Si algo sale mal, no queda el disco nuevo.
    pub fn copia_viva(
        &self,
        a: &Almacen,
        nombre: &str,
        nuevo: &str,
        cortar: &dyn Fn() -> Res<()>,
    ) -> Res<bool> {
        let parada = "La máquina ya no está en marcha.";
        if !self.nuestro(nuevo) {
            return Err("Volumen ajeno.".into());
        }
        let uso = self.discos_en_marcha()?.remove(nombre).ok_or(parada)?;
        let c = self.c()?;
        let d = self.propia_de(c.as_ref(), &uso.uuid)?.ok_or(parada)?;
        a.para_copia_viva(nombre, nuevo, || {
            let orden = self.orden_de_copia(d.as_ref(), &uso.destino, nuevo)?;
            let congelado = d.tope_agente(AGENTE).and_then(|()| d.congelar());
            let empezada = d.copiar(&orden);
            self.descongelar(&uso.uuid, c.clone(), d.otra());
            empezada?;
            let acabar = || -> Res<()> {
                while d.ocupada()? {
                    cortar()?;
                    self.dormir(300);
                }
                if !d.copia_bien()? {
                    return Err("Libvirt no ha completado la copia.".into());
                }
                Ok(())
            };
            acabar().inspect_err(|_| drop(d.abortar()))?;
            Ok(congelado.is_ok_and(|n| n > 0))
        })
    }
    /// El portal se cayó con una copia en marcha: se cancela y se descongela, por si fue justo en ese momento.
    pub fn soltar_copias<'a>(&self, uuids: impl IntoIterator<Item = &'a str>) -> Res<()> {
        let soltar = |u: &str| -> Res<()> {
            let c = self.c()?;
            let Some(d) = c.maquina(u)? else {
                return Ok(());
            };
            if !self.nuestro(&d.nombre()?) {
                return Ok(());
            }
            if d.ocupada().unwrap_or(false) {
                let _ = d.abortar();
            }
            let _ = d.tope_agente(AGENTE);
            self.descongelar(u, c, d);
            Ok(())
        };
        // Que falle una no deja congeladas a las demás.
        uuids
            .into_iter()
            .fold(Ok(()), |res, u| res.and(soltar(u)))
    }
}
