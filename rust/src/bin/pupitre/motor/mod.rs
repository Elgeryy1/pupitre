//! Diagnóstico local. Nunca se usa la conexión predeterminada del equipo.
mod agente;
pub(crate) mod almacen;
mod almacenes;
mod firmware;
mod instalar;
mod kvm;
mod libvirt;
mod limites;
mod maquinas;
mod miniatura;
mod pasos;
mod taller;
mod windows;
pub use instalar::orden as instalar;
/// Lo que usa el portal.
/// Las versiones de libvirt y de QEMU de la máquina del motor, como «10.0.0». Nada si no contesta.
pub(crate) fn versiones(uri: &str) -> Option<(String, String)> {
    let texto = |n: u32| format!("{}.{}.{}", n / 1_000_000, n / 1000 % 1000, n % 1000);
    let c = Connect::open_read_only(Some(uri)).ok()?;
    Some((texto(c.lib_version().ok()?), texto(c.hyp_version().ok()?)))
}

#[test]
fn versiones_del_motor() {
    let (biblioteca, hipervisor) = versiones("test:///default").expect("motor de pruebas");
    assert_eq!(hipervisor, "0.0.2");
    assert!(biblioteca.split('.').count() == 3 && biblioteca != "0.0.0");
}

pub(crate) mod real {
    #[cfg(test)]
    pub use super::pruebas::de_mentira_mirando;
    pub use super::{
        almacen::Volcado, kvm::Kvm, maquinas::Maquinas, pasos::Falta, taller::ConBase,
    };
    #[cfg(test)]
    pub use super::{
        almacen::pruebas::Mentira,
        pruebas::{Falso, Identidad, de_prueba, de_prueba_definiendo},
    };
}
use super::Error;
use pupitre::plazos::{self, Plazo};
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use virt::{connect::Connect, domain::Domain, sys};
use xmltree::Element;

const URI: &str = "test:///default";
/// El almacén de discos del equipo y su carpeta: los mismos para el portal y las órdenes de consola.
pub(crate) const POZO: &str = "vdi";
pub(crate) const CARPETA: &str = "/var/lib/libvirt/images/vdi";

type Abrir<C> = Arc<dyn Fn() -> Result<C, Error> + Send + Sync>;
/// Conexión que se vuelve a abrir si se ha cortado. Comprobarla y abrirla tiene plazo; mientras siga colgada, los demás fallan al momento.
struct Enlace<C> {
    abrir: Abrir<C>,
    viva: fn(&C) -> bool,
    c: Mutex<Option<C>>,
    plazo: Plazo,
    limite: Duration,
}
impl<C: Clone + Send + 'static> Enlace<C> {
    fn nuevo(
        abrir: impl Fn() -> Result<C, Error> + Send + Sync + 'static,
        viva: fn(&C) -> bool,
    ) -> Self {
        Self {
            abrir: Arc::new(abrir),
            viva,
            c: Mutex::new(None),
            plazo: Plazo::nuevo(
                "El programa que mueve los escritorios no contesta. Espera un momento.",
            ),
            limite: Duration::from_secs(10),
        }
    }
    fn c(&self) -> Result<C, Error> {
        let mut guardada = almacen::cerrar(&self.c);
        let (antes, abrir, viva) = (guardada.take(), self.abrir.clone(), self.viva);
        let hacer = move || match antes.filter(viva) {
            Some(c) => Ok(c),
            None => abrir(),
        };
        let c = match self.plazo.esperar(self.limite, hacer) {
            Ok(r) => r?,
            Err(plazos::Error::Problema(t, _)) => return Err(t.into()),
            Err(plazos::Error::Hilo(e)) => return Err(e.into()),
        };
        *guardada = Some(c.clone());
        Ok(c)
    }
}
/// Un plazo por disco o por máquina: si con uno no se puede, con los demás se sigue.
#[derive(Clone)]
struct Plazos {
    texto: &'static str,
    limite: Duration,
    vivos: Arc<Mutex<BTreeMap<String, Arc<Plazo>>>>,
}
impl Plazos {
    fn nuevos(texto: &'static str, segundos: u64) -> Self {
        Self {
            texto,
            limite: Duration::from_secs(segundos),
            vivos: Arc::default(),
        }
    }
    fn hacer<T: Send + 'static>(
        &self,
        clave: &str,
        f: impl FnOnce() -> Result<T, Error> + Send + 'static,
    ) -> Result<T, Error> {
        let suyo = almacen::cerrar(&self.vivos)
            .entry(clave.into())
            .or_insert_with(|| Arc::new(Plazo::nuevo(self.texto)))
            .clone();
        match suyo.esperar(self.limite, f) {
            Ok(r) => {
                almacen::cerrar(&self.vivos).remove(clave);
                r
            }
            Err(plazos::Error::Problema(t, _)) => Err(t.into()),
            Err(plazos::Error::Hilo(e)) => Err(e.into()),
        }
    }
}
fn viva(c: &Connect) -> bool {
    c.is_alive().is_ok_and(|si| si) && c.lib_version().is_ok_and(|v| v > 0)
}

struct Aviso {
    uuid: String,
    nombre: String,
    que: u32,
    detalle: u32,
}
/// De cada máquina: si acabó bien y si fue ella quien se apagó.
type Finales = BTreeMap<String, (bool, bool)>;
fn anotar(finales: &mut Finales, prefijo: &str, a: Aviso) {
    if a.que == sys::VIR_DOMAIN_EVENT_STARTED {
        finales.remove(&a.uuid);
    } else if a.que == sys::VIR_DOMAIN_EVENT_STOPPED && a.nombre.starts_with(&format!("{prefijo}-"))
    {
        let dentro = a.detalle == sys::VIR_DOMAIN_EVENT_STOPPED_SHUTDOWN;
        let limpio = dentro || a.detalle == sys::VIR_DOMAIN_EVENT_STOPPED_DESTROYED;
        finales.insert(a.uuid, (limpio, dentro));
    }
}

struct Datos {
    uuid: String,
    nombre: String,
    gasto: u64,
    real: u64,
    ram: u64,
}
#[derive(Default)]
struct Medidas(BTreeMap<String, (Duration, u64, Option<f64>)>);
impl Medidas {
    fn cpu(&mut self, uuid: &str, ahora: Duration, gasto: u64) -> Option<f64> {
        let mut uso = None;
        if let Some(&(antes, anterior, ultimo)) = self.0.get(uuid) {
            let tramo = ahora.saturating_sub(antes).as_secs_f64();
            if tramo < 1.0 {
                return ultimo;
            }
            let porcentaje = gasto.saturating_sub(anterior) as f64 / 1e9 / tramo * 100.;
            uso = Some((porcentaje * 10.).round_ties_even() / 10.);
        }
        self.0.insert(uuid.to_owned(), (ahora, gasto, uso));
        uso
    }
    fn maquinas(
        &mut self,
        datos: Vec<Datos>,
        ahora: Duration,
        propias: &BTreeSet<String>,
        prefijo: &str,
    ) -> Value {
        let mut lista = Vec::new();
        let (mut cuantas, mut ram) = (0, 0u64);
        for d in datos {
            if propias.contains(&d.uuid) {
                let cpu = self.cpu(&d.uuid, ahora, d.gasto);
                lista.push(json!({"uuid":d.uuid,"cpu":cpu,"real":d.real}));
            } else if !d.nombre.starts_with(&format!("{prefijo}-prueba-")) {
                cuantas += 1;
                ram = ram.saturating_add(d.ram);
            }
        }
        self.0
            .retain(|_, v| ahora.saturating_sub(v.0) < Duration::from_secs(120));
        lista.sort_by(|x, y| {
            y["cpu"]
                .as_f64()
                .unwrap_or_default()
                .total_cmp(&x["cpu"].as_f64().unwrap_or_default())
        });
        json!({"maquinas":lista,"ajenas":{"cuantas":cuantas,"ram":ram}})
    }
}

fn dominio(c: &Connect, uuid: &str) -> Result<Option<Domain>, Error> {
    match c.lookup_domain_by_uuid_string(uuid) {
        Ok(d) => Ok(Some(d)),
        Err(e) if e.code().to_raw() == sys::VIR_ERR_NO_DOMAIN => Ok(None),
        Err(e) => Err(e.into()),
    }
}

fn pantallas(xml: &str) -> Result<Vec<String>, Error> {
    let raiz = Element::parse(xml.as_bytes())?;
    let dispositivos = raiz
        .get_child("devices")
        .ok_or("Faltan los dispositivos.")?;
    dispositivos
        .children
        .iter()
        .filter_map(|x| x.as_element())
        .filter(|x| x.name == "graphics")
        .map(|x| {
            x.attributes
                .get("type")
                .cloned()
                .ok_or_else(|| "Pantalla sin tipo.".into())
        })
        .collect()
}

fn consultar_estado(
    c: &Connect,
    medidas: &mut Medidas,
    ahora: Duration,
    finales: &Finales,
    prefijo: &str,
) -> Result<Value, Error> {
    let mut activas = BTreeSet::new();
    let mut pausadas = BTreeSet::new();
    let mut estados = BTreeMap::new();
    for d in c.list_all_domains(0)? {
        let u = d.uuid_string()?;
        let (estado, motivo) = libvirt::estado(&d)?;
        if d.is_active()? {
            activas.insert(u.clone());
        }
        if (estado, motivo) == (sys::VIR_DOMAIN_PAUSED, sys::VIR_DOMAIN_PAUSED_IOERROR) {
            pausadas.insert(u.clone());
        }
        estados.insert(
            u,
            json!({"estado":estado,"motivo":motivo,"pantallas":pantallas(&d.xml_desc(0)?)?}),
        );
    }
    // El diagnóstico contiene solo los dominios del controlador de prueba.
    let uso = medidas.maquinas(libvirt::uso(c)?, ahora, &activas, prefijo);
    let finales: BTreeMap<_, _> = finales.iter().map(|(u, f)| (u, f.0)).collect();
    Ok(
        json!({"dominios":estados,"en_marcha":activas,"congeladas":pausadas,"finales":finales,"uso":uso}),
    )
}

pub fn consultar(args: Vec<String>) -> Result<(), Error> {
    if let [orden, resto @ ..] = args.as_slice()
        && orden == "discos"
    {
        return almacen::diagnostico(resto);
    }
    if let [orden, resto @ ..] = args.as_slice()
        && orden == "maquinas"
    {
        return kvm::diagnostico(resto);
    }
    let segundos = match args.as_slice() {
        [] => 0,
        [s] => s.parse::<u16>()?,
        [op, _] if op == "pantalla" => 0,
        _ => return Err("Uso: pupitre motor [segundos], pupitre motor pantalla UUID, pupitre motor discos [uid gid] o pupitre motor maquinas [portal.db [uid gid]]".into()),
    };
    let prefijo = std::env::var("VDI_PREFIJO").unwrap_or_else(|_| "vdi".into());
    libvirt::preparar()?;
    let c = Connect::open_read_only(Some(URI))?;
    if c.uri()? != URI {
        return Err("El controlador de pruebas no está disponible.".into());
    }
    if let [_, uuid] = args.as_slice() {
        let d = dominio(&c, uuid)?.ok_or("El escritorio está apagado.")?;
        let _pantalla = libvirt::pantalla(&d, 0)?;
        println!("Pantalla disponible.");
        return Ok(());
    }
    let escucha = libvirt::escuchar(&c)?;
    let inicio = Instant::now();
    let mut finales = Finales::new();
    let mut medidas = Medidas::default();
    for i in 0..=segundos {
        while inicio.elapsed() < Duration::from_secs(i.into()) {
            escucha.esperar()?;
        }
        for a in escucha.avisos.try_iter() {
            anotar(&mut finales, &prefijo, a);
        }
        if !c.is_alive()? {
            return Err("Se ha perdido la conexión de prueba.".into());
        }
        println!(
            "{}",
            consultar_estado(&c, &mut medidas, inicio.elapsed(), &finales, &prefijo)?
        );
    }
    Ok(())
}

#[cfg(test)]
pub(crate) mod pruebas;
