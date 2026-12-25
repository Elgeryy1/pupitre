//! Máquinas de libvirt. Traduce esa mitad de `vdi/motor.py`. Se buscan siempre por UUID, y antes de parar, cambiar o borrar una se
//! mira que su nombre lleve nuestro prefijo: en el mismo libvirt hay máquinas ajenas.
use super::{
    Enlace, Error, Finales, Plazos,
    almacen::{Almacen, Flujo, cerrar, escapar, sin_carpeta, vaciar},
    anotar, libvirt as c_libvirt, miniatura,
    pasos::Pasos,
};
use crate::xml::redes::Configuracion;
use pupitre::{foto_vnc::fotografiar, limites::Valores};
use std::{
    collections::{BTreeMap, BTreeSet},
    os::fd::OwnedFd,
    sync::{Arc, Mutex},
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use virt::{
    domain::Domain, error::Error as Fallo, network::Network, storage_pool::StoragePool,
    stream::Stream, sys,
};
use xmltree::{Element, EmitterConfig, XMLNode};

pub type Res<T> = Result<T, Error>;
type Una = Box<dyn Maquina>;

/// A dónde va cada tarjeta.
fn tarjetas(raiz: &Element) -> Vec<String> {
    let mut l: Vec<String> = aparatos(raiz, "interface")
        .map(|x| {
            [
                x.attributes.get("type").map(String::as_str),
                dato(x, "mac", "address"),
                dato(x, "source", "network"),
                dato(x, "source", "port"),
                dato(x, "filterref", "filter"),
            ]
            .map(|v| v.unwrap_or("").to_ascii_lowercase())
            .join(" ")
        })
        .collect();
    l.sort();
    l
}

/// Las llamadas a libvirt que hacen falta. Las pruebas ponen aquí uno de mentira.
pub trait Conexion: Send + Sync {
    fn viva(&self) -> bool;
    fn maquina(&self, uuid: &str) -> Res<Option<Una>>;
    /// Las encendidas, o solo las que están en pausa.
    fn lista(&self, en_pausa: bool) -> Res<Vec<Una>>;
    /// También las definidas que están apagadas.
    fn todas(&self) -> Res<Vec<Una>>;
    fn crear(&self, xml: &str) -> Res<()>;
    /// La máquina de una memoria guardada, con lo que lleva. Falla si está a medias.
    fn memoria(&self, ruta: &str) -> Res<String>;
    fn restaurar(&self, ruta: &str) -> Res<()>;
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
    fn uuid(&self) -> Res<String>;
    fn nombre(&self) -> Res<String>;
    fn xml(&self) -> Res<String>;
    fn estado(&self) -> Res<(u32, u32)>;
    fn reanudar(&self) -> Res<()>;
    /// Guarda la memoria en ese archivo y la máquina sale.
    fn guardar_memoria(&self, ruta: &str) -> Res<()>;
    fn poner_hora(&self, hora: Duration) -> Res<()>;
    /// Cambia un aparato de la máquina en marcha.
    fn cambiar(&self, xml: &str) -> Res<()>;
    /// Topes en marcha de una tarjeta, por su MAC, y de un disco, por su destino.
    fn limitar_red(&self, mac: &str, x: &Valores) -> Res<()>;
    fn limitar_disco(&self, disco: &str, x: &Valores) -> Res<()>;
    fn apagar(&self, modo: u32) -> Res<()>;
    fn reiniciar(&self) -> Res<()>;
    fn reset(&self) -> Res<()>;
    /// Pulsa una tecla, con su código de Linux.
    fn tecla(&self, codigo: u32, ms: u32) -> Res<()>;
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
    /// La pantalla que ocupa ese sitio entre las que tiene.
    fn pantalla(&self, indice: u32) -> Res<OwnedFd>;
    /// Una orden al monitor de QEMU. Vacío si no tiene nada que decir.
    fn monitor(&self, orden: &str) -> Res<String>;
    /// Imagen de la primera pantalla. El formato lo elige libvirt.
    fn captura(&self) -> Res<Box<dyn Flujo>>;
    /// Cuánto gasta ahora. Las de mentira no lo saben.
    fn consumo(&self) -> Res<Option<Consumo>> {
        Ok(None)
    }
}
pub struct Consumo {
    /// Tiempo de procesador acumulado, en ns, y cuántos procesadores tiene.
    pub ns: u64,
    pub cpus: u32,
    /// Memoria ocupada, en tanto por ciento.
    pub ram: Option<f64>,
}
const AVERIADO: &str = "pupitre-averiado";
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
    fn memoria(&self, ruta: &str) -> Res<String> {
        Ok(self.save_image_xml_desc(ruta, 0)?)
    }
    fn restaurar(&self, ruta: &str) -> Res<()> {
        Ok(self.restore_domain_flags(ruta, None, sys::VIR_DOMAIN_SAVE_RUNNING)?)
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
    fn consumo(&self) -> Res<Option<Consumo>> {
        let i = self.info()?;
        // Sin un periodo, lo que dice el invitado de su memoria se queda como al arrancar.
        let _ = self.set_memory_stats_period(1, sys::VIR_DOMAIN_AFFECT_LIVE);
        let datos = self.memory_stats(0).unwrap_or_default();
        let de = |tag| {
            let x = datos.iter().find(|x| x.tag == tag);
            x.map(|x| x.val as f64)
        };
        // Lo que puede usar el invitado; si no lo cuenta, lo que ocupa su proceso en el servidor.
        let ram = match (
            de(sys::VIR_DOMAIN_MEMORY_STAT_USABLE),
            de(sys::VIR_DOMAIN_MEMORY_STAT_AVAILABLE),
        ) {
            (Some(libre), Some(total)) if total > 0. => Some(100. * (1. - libre / total)),
            _ => de(sys::VIR_DOMAIN_MEMORY_STAT_RSS)
                .filter(|_| i.memory > 0)
                .map(|r| 100. * r / i.memory as f64),
        };
        Ok(Some(Consumo {
            ns: i.cpu_time,
            cpus: i.nr_virt_cpu,
            ram: ram.map(|r| r.clamp(0., 100.)),
        }))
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
    fn guardar_memoria(&self, ruta: &str) -> Res<()> {
        c_libvirt::guardar_memoria(self, ruta)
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
    fn limitar_red(&self, mac: &str, x: &Valores) -> Res<()> {
        c_libvirt::limitar_red(self, mac, x)
    }
    fn limitar_disco(&self, disco: &str, x: &Valores) -> Res<()> {
        c_libvirt::limitar_disco(self, disco, x)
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
    fn tecla(&self, mut codigo: u32, ms: u32) -> Res<()> {
        Ok(self.send_key(sys::VIR_KEYCODE_SET_LINUX, ms, &mut codigo, 1, 0)?)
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
    fn pantalla(&self, indice: u32) -> Res<OwnedFd> {
        c_libvirt::pantalla(self, indice)
    }
    fn monitor(&self, orden: &str) -> Res<String> {
        c_libvirt::monitor(self, orden)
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
/// Segundos que se espera al agente. Sin decirlo, libvirt puede esperar sin fin a uno que no conteste.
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
    /// Las de los almacenes de más: sus discos también son del portal.
    otras: Vec<String>,
    pub(super) fotos: Plazos,
    pub(super) pasos: Arc<Pasos>,
}
impl Maquinas {
    pub fn nuevas(uri: &str, pozo: &str, carpeta: &str, red: Configuracion) -> Self {
        let finales: Arc<Mutex<Finales>> = Arc::default();
        let (uri, prefijo, de_aviso) = (uri.to_owned(), red.prefijo.clone(), finales.clone());
        let abrir = move || {
            let c = c_libvirt::conectar(&uri)?;
            let (prefijo, finales) = (prefijo.clone(), de_aviso.clone());
            let buzon = move |a| anotar(&mut cerrar(&finales), &prefijo, a);
            Ok(Arc::new(c_libvirt::suscribir(&c, Box::new(buzon))?) as _)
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
            otras: vec![],
            fotos: Plazos::nuevos("El escritorio no manda su imagen. Espera un momento.", 20),
            pasos: Arc::default(),
        }
    }
    pub fn prefijo(&self) -> &str {
        &self.red.prefijo
    }
    pub fn con_carpetas(mut self, otras: Vec<String>) -> Self {
        self.otras = otras;
        self
    }
    pub fn carpeta(&self) -> &str {
        &self.carpeta
    }
    pub fn ruta(&self, disco: &str) -> String {
        format!("{}/{disco}", self.carpeta)
    }
    pub(super) fn c(&self) -> Res<Arc<dyn Conexion>> {
        self.enlace.c()
    }
    pub(super) fn nuestro(&self, nombre: &str) -> bool {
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
        cerrar(&self.finales).get(uuid).map(|f| f.0)
    }

    /// Se apagó desde dentro: ni se cayó ni la cortaron desde fuera.
    pub fn apagado_dentro(&self, uuid: &str) -> bool {
        cerrar(&self.finales).get(uuid).is_some_and(|f| f.1)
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
    /// El de las tarjetas que van a un puente del centro: se define la primera vez que una máquina lo pide.
    pub fn filtro_puente(&self, xml: &str) -> Res<()> {
        let (nombre, filtro) = crate::xml::redes::filtro_puente(&self.red.familia);
        let c = self.c()?;
        if xml.contains(&format!("\"{nombre}\"")) && !c.filtros()?.contains(&nombre) {
            c.definir_filtro(&filtro)?;
        }
        Ok(())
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
    /// La definición de cada máquina encendida, sea o no del portal, con su UUID.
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
    /// Si alguna lo tiene abierto, como disco o como variables UEFI.
    pub fn en_uso(&self, nombre: &str) -> Res<bool> {
        let carpetas = std::iter::once(&self.carpeta).chain(&self.otras);
        let rutas: Vec<_> = carpetas.map(|c| format!("{c}/{nombre}")).collect();
        let es = |ruta: &str| rutas.iter().any(|r| r == ruta);
        Ok(self.encendidas()?.iter().any(|(_, x)| {
            let variables = x.get_child("os").is_some_and(|os| {
                let aparte = os.get_child("nvram");
                es(&texto(os, "nvram"))
                    || aparte
                        .and_then(|n| dato(n, "source", "file"))
                        .is_some_and(es)
            });
            variables || aparatos(x, "disk").any(|d| dato(d, "source", "file").is_some_and(es))
        }))
    }
    /// Los discos del almacén que tiene abiertos cualquier máquina encendida, sea o no del portal.
    pub fn discos_en_marcha(&self) -> Res<BTreeMap<String, Uso>> {
        let mut res = BTreeMap::new();
        for (uuid, raiz) in self.encendidas()? {
            for x in aparatos(&raiz, "disk") {
                let ruta = dato(x, "source", "file").unwrap_or_default();
                let nombre = sin_carpeta(ruta);
                let en = |c: &String| ruta == format!("{c}/{nombre}");
                if !en(&self.carpeta) && !self.otras.iter().any(en) {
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
                Some(d) if !self.nuestro(&d.nombre()?) => return Err(AJENA.into()),
                // Mientras siga definido ese resto, no se puede crear la de verdad.
                Some(d) if self.de_olvido(d.as_ref())? => d.olvidar()?,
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
    /// Guarda la memoria en `ruta` y para la máquina. Si falla, sigue en marcha.
    pub fn suspender(&self, uuid: &str, ruta: &str) -> Res<()> {
        let d = self
            .propia(uuid)?
            .ok_or("El escritorio no está encendido.")?;
        let raiz = Element::parse(d.xml()?.as_bytes())?;
        if aparatos(&raiz, "hostdev").next().is_some() {
            return Err("Tiene un aparato del servidor conectado.".into());
        }
        if aparatos(&raiz, "filesystem").next().is_some() {
            return Err("Tiene una carpeta del servidor compartida.".into());
        }
        d.guardar_memoria(ruta)
    }
    /// Sigue la máquina donde estaba y le pone la hora. `definir` da la que se crearía hoy: si sus tarjetas ya no van al mismo
    /// sitio, no se carga, o entraría en una red que ya no le toca.
    pub fn recuperar(&self, uuid: &str, ruta: &str, definir: &dyn Fn() -> Res<String>) -> Res<()> {
        if self.propia(uuid)?.is_none() {
            let antes = Element::parse(self.c()?.memoria(ruta)?.as_bytes())?;
            if !texto(&antes, "uuid").eq_ignore_ascii_case(uuid)
                || !self.nuestro(&texto(&antes, "name"))
            {
                return Err("La memoria guardada no es de este escritorio.".into());
            }
            let hoy = Element::parse(definir()?.as_bytes())?;
            if tarjetas(&antes) != tarjetas(&hoy) {
                return Err("Ha cambiado la red de este escritorio.".into());
            }
            cerrar(&self.finales).remove(uuid);
            // Un resto de «olvidar_tpm» con este UUID no dejaría cargarla.
            if let Some(d) = self.c()?.maquina(uuid)?
                && self.de_olvido(d.as_ref())?
            {
                d.olvidar()?;
            }
            self.c()?.restaurar(ruta)?;
        }
        // Su reloj se quedó parado. Sin «hwclock» dentro, como en Debian 13, el agente da error pero la hora ya está puesta.
        if let Some(d) = self.propia(uuid)? {
            let _ = d.tope_agente(AGENTE);
            for _ in 0..10 {
                let Err(e) = d.poner_hora(self.reloj.hora()) else {
                    break;
                };
                if e.to_string().contains("hwclock") {
                    break;
                }
                self.dormir(500);
            }
        }
        Ok(())
    }
    pub fn memoria_entera(&self, ruta: &str) -> Res<bool> {
        Ok(self.c()?.memoria(ruta).is_ok())
    }
    pub fn trabajando(&self, uuid: &str) -> Res<bool> {
        self.propia(uuid)?.map_or(Ok(false), |d| d.ocupada())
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
        let _ = d.tope_agente(AGENTE);
        let _ = d.poner_hora(self.reloj.hora());
        if self.red.atar {
            self.reenchufar(d.as_ref())?;
        }
        Ok(())
    }
    /// Desenchufa las tarjetas de los tipos de `fuera` y enchufa las demás. Es QEMU quien deja de pasar tramas: dentro no se puede
    /// deshacer, y lo que ya estaba conectado también se queda sin salida. Que una falle no deja puestas las otras.
    pub fn desenchufar(&self, uuid: &str, fuera: &[&str]) -> Res<()> {
        let Some(d) = self.propia(uuid)? else {
            return Ok(());
        };
        let raiz = Element::parse(d.xml()?.as_bytes())?;
        let mut hecho = Ok(());
        for x in aparatos(&raiz, "interface") {
            let tipo = x.attributes.get("type").map_or("", String::as_str);
            let quitar = fuera.contains(&tipo);
            if (dato(x, "link", "state") == Some("down")) == quitar {
                continue;
            }
            let mut x = x.clone();
            if x.get_child("link").is_none() {
                x.children.push(XMLNode::Element(Element::new("link")));
            }
            let cable = x.get_mut_child("link").ok_or("Falta el cable.")?;
            let estado = if quitar { "down" } else { "up" };
            cable.attributes.insert("state".into(), estado.into());
            hecho = hecho.and(d.cambiar(&a_texto(&x)?));
        }
        hecho
    }
    /// Un disco USB de 64 MB que da errores de lectura, escritura y vaciado. Es `null-co` con `blkdebug`: vive en la memoria de
    /// QEMU, no toca ningún archivo del servidor ni los discos de la máquina, y se va al apagarla.
    pub fn averiar_disco(&self, uuid: &str, poner: bool) -> Res<()> {
        self.con_plazo(uuid, move |m, uuid| {
            let Some(d) = m.propia(uuid)? else {
                return if poner {
                    Err("El escritorio no está encendido.".into())
                } else {
                    Ok(())
                };
            };
            if !poner {
                // Quitar el aparato suelta también el disco. Repetirlo no es un fallo.
                let dicho = d.monitor(&format!("device_del {AVERIADO}-d"))?;
                if !dicho.trim().is_empty() && !dicho.contains("not found") {
                    return Err("No se ha podido quitar el disco.".into());
                }
                d.monitor(&format!("drive_del {AVERIADO}"))?;
                return Ok(());
            }
            let fallos = ["read", "write", "flush"].iter().enumerate().map(|(i, x)| {
                format!(",inject-error.{i}.event=none,inject-error.{i}.iotype={x},inject-error.{i}.errno=5")
            });
            let disco = format!(
                "drive_add 0 if=none,id={AVERIADO},driver=blkdebug,image.driver=null-co,image.size=67108864,image.read-zeroes=on{}",
                fallos.collect::<String>()
            );
            if !d.monitor(&disco)?.trim().starts_with("OK") {
                return Err("Este servidor no puede preparar el disco que falla.".into());
            }
            let dicho = d.monitor(&format!(
                "device_add usb-storage,drive={AVERIADO},id={AVERIADO}-d,removable=on"
            ))?;
            if !dicho.trim().is_empty() {
                d.monitor(&format!("drive_del {AVERIADO}"))?;
                return Err("El escritorio no admite el disco: le falta el USB.".into());
            }
            Ok(())
        })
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
        self.propia(uuid)?.map(|d| d.pantalla(0)).transpose()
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
    fn descongelar(&self, uuid: &str, c: &dyn Conexion, d: &dyn Maquina) {
        let (fin, mut veces) = (self.reloj.ahora() + Duration::from_secs(60), 0);
        let mut otra: Option<(Arc<dyn Conexion>, Una)> = None;
        loop {
            let (c, d): (&dyn Conexion, &dyn Maquina) = match &otra {
                Some((c, d)) => (c.as_ref(), d.as_ref()),
                None => (c, d),
            };
            let Err(fallo) = d.descongelar() else {
                return;
            };
            self.dormir(500);
            let viva = c.viva();
            veces += u8::from(viva);
            if veces == 3 || self.reloj.ahora() > fin {
                eprintln!("No se ha podido descongelar un escritorio: {fallo}");
                return;
            }
            if !viva && let Ok(c) = self.c() {
                match self.propia_de(c.as_ref(), uuid) {
                    Ok(Some(d)) => {
                        // Si libvirt se ha reiniciado, el plazo del agente ya no está.
                        let _ = d.tope_agente(AGENTE);
                        otra = Some((c, d));
                    }
                    Ok(None) => return,
                    Err(_) => {}
                }
            }
        }
    }
    /// Lo que se le pide a libvirt: solo ese disco, sobre uno que ya existe.
    fn orden_de_copia(&self, d: &dyn Maquina, destino: &str, ruta: &str) -> Res<String> {
        let mut discos = vec![];
        for x in aparatos(&Element::parse(d.xml()?.as_bytes())?, "disk") {
            let dev = dato(x, "target", "dev").ok_or("Hay un disco sin destino.")?;
            discos.push(if dev == destino {
                let como = [("name", dev), ("backup", "yes"), ("type", "file")];
                let tipo = nodo("driver", &[("type", "qcow2")], vec![]);
                nodo(
                    "disk",
                    &como,
                    vec![tipo, nodo("target", &[("file", ruta)], vec![])],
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
            let ruta = a.ficha(nuevo)?.ruta;
            let orden = self.orden_de_copia(d.as_ref(), &uso.destino, &ruta)?;
            let congelado = d.tope_agente(AGENTE).and_then(|()| d.congelar());
            let empezada = d.copiar(&orden);
            self.descongelar(&uso.uuid, c.as_ref(), d.as_ref());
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
            self.descongelar(u, c.as_ref(), d.as_ref());
            Ok(())
        };
        // Que falle una no deja congeladas a las demás.
        let mut res = Ok(());
        for u in uuids {
            res = res.and(soltar(u));
        }
        res
    }
}

#[cfg(test)]
#[test]
fn suspender_y_recuperar() -> Res<()> {
    use serde_json::json;
    let maquina = |dentro: &str| {
        format!("<domain><name>vdi-a-g1</name><uuid>a</uuid><devices>{dentro}</devices></domain>")
    };
    let tarjeta = |red: &str| {
        format!(
            "<interface type='network'><mac address='52:54:00:00:00:01'/><source network='{red}'/></interface>"
        )
    };
    let con = |dentro: &str| {
        super::pruebas::de_mentira(
            json!({"maquinas":{"a":{"nombre":"vdi-a-g1","xml":maquina(dentro),"estado":[1,1]}},
                "memorias":{"/x/m":maquina(&tarjeta("vdinet"))}}),
            json!({}),
        )
    };
    // Con un aparato del servidor no se intenta.
    let (f, m) = con("<hostdev type='usb'/>")?;
    assert!(m.suspender("a", "/x/m").is_err());
    assert_eq!(f.diario("guardar memoria").len(), 0);
    let (f, m) = con("")?;
    m.suspender("a", "/x/m")?;
    assert_eq!(f.diario("guardar memoria").len(), 1);
    // Ya parada: solo se carga si sus tarjetas siguen yendo al mismo sitio.
    f.poner(
        json!({"maquinas":{},"memorias":{"/x/m":maquina(&tarjeta("vdinet"))}}),
        json!({}),
    );
    let hoy = |red: &str| Ok(maquina(&tarjeta(red)));
    let otra = m.recuperar("a", "/x/m", &|| hoy("otra")).unwrap_err();
    assert!(otra.to_string().contains("la red"), "{otra}");
    assert!(m.recuperar("a", "/x/no", &|| hoy("vdinet")).is_err());
    assert_eq!(f.diario("restaurar").len(), 0);
    m.recuperar("a", "/x/m", &|| hoy("vdinet"))?;
    assert_eq!(f.diario("restaurar").len(), 1);
    Ok(())
}
