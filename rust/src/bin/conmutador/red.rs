use super::captura::{A_LA_VEZ, Grabacion, Pedida};
use super::paquetes::{arp, dhcp, suplanta};
use serde::Deserialize;
use std::collections::{HashMap, HashSet, VecDeque};
use std::net::Ipv4Addr;
use std::time::{Duration, Instant, SystemTime};

type Mac = [u8; 6];
const TRAMAS: f64 = 40000.;
const MAXIMO: usize = 9018;
const APRENDE: usize = 256;
const CADUCA: Duration = Duration::from_secs(300);

#[derive(Deserialize)]
pub struct Orden {
    pub redes: Option<Vec<Red>>,
    tarjetas: Option<Vec<Ficha>>,
    #[serde(default)]
    pub cuenta: serde_json::Value,
    /// Las capturas que deben estar en marcha. Las que no vengan se cierran.
    #[serde(default)]
    capturas: Vec<Pedida>,
    /// Se quiere saber cómo van.
    #[serde(default)]
    pub grabado: bool,
}

#[derive(Clone, Deserialize)]
pub struct Red {
    id: u64,
    falsear: bool,
    servidor: Option<Ipv4Addr>,
    #[serde(default)]
    prefijo: u8,
    #[serde(default)]
    dadas: HashSet<Ipv4Addr>,
    #[serde(skip)]
    puertos: Vec<u16>,
}

#[derive(Deserialize)]
struct Ficha {
    puerto: u16,
    red: u64,
    mac: String,
    ip: Option<Ipv4Addr>,
    mbps: f64,
}

fn leer_mac(texto: &str) -> Result<Mac, &'static str> {
    let texto = texto.replace(':', "");
    if texto.len() != 12 || !texto.is_ascii() {
        return Err("MAC incorrecta.");
    }
    let mut mac = [0; 6];
    for (i, x) in mac.iter_mut().enumerate() {
        *x = u8::from_str_radix(&texto[2 * i..2 * i + 2], 16).map_err(|_| "MAC incorrecta.")?;
    }
    Ok(mac)
}

struct Tarjeta {
    red: u64,
    mac: Mac,
    ip: Option<Ipv4Addr>,
    ritmo: f64,
    saldo: f64,
    difusion: f64,
    hora: Instant,
    cupo: f64,
    cuando: Instant,
    tramas: u64,
    octetos: u64,
    tiradas: u64,
    aprendidas: VecDeque<Mac>,
}

impl Tarjeta {
    fn nueva(f: &Ficha, mac: Mac, ritmo: f64, ahora: Instant) -> Self {
        Self {
            red: f.red,
            mac,
            ip: f.ip,
            ritmo,
            saldo: ritmo * 0.25,
            difusion: 400.,
            hora: ahora,
            cupo: TRAMAS / 4.,
            cuando: ahora,
            tramas: 0,
            octetos: 0,
            tiradas: 0,
            aprendidas: VecDeque::new(),
        }
    }

    fn admite(&mut self, ahora: Instant) -> bool {
        self.cupo = (self.cupo + (ahora - self.cuando).as_secs_f64() * TRAMAS).min(TRAMAS / 4.);
        self.cuando = ahora;
        if self.cupo < 1. {
            self.tiradas += 1;
            return false;
        }
        self.cupo -= 1.;
        true
    }

    fn pasa(&mut self, n: usize, difusion: bool, ahora: Instant) -> bool {
        let lapso = (ahora - self.hora).as_secs_f64();
        self.hora = ahora;
        self.saldo = (self.saldo + lapso * self.ritmo).min(self.ritmo * 0.25);
        self.difusion = (self.difusion + lapso * 400.).min(400.);
        if self.saldo < n as f64 || (difusion && self.difusion < 1.) {
            self.tiradas += 1;
            return false;
        }
        self.saldo -= n as f64;
        if difusion {
            self.difusion -= 1.;
        }
        self.tramas += 1;
        self.octetos += n as u64;
        true
    }
}

#[derive(Default)]
pub struct Conmutador {
    tarjetas: HashMap<u16, Tarjeta>,
    redes: HashMap<u64, Red>,
    sitio: HashMap<(u64, Mac), u16>,
    aprendidas: HashMap<(u64, Mac), (u16, Instant)>,
    /// Por red. Vacío mientras nadie captura.
    pub(super) capturas: HashMap<u64, Grabacion>,
}

/// Solo lo que llega a alguien: se llama donde la trama se entrega.
fn grabar(capturas: &mut HashMap<u64, Grabacion>, red: u64, de: Option<u16>, trama: &[u8]) {
    if !capturas.is_empty()
        && let Some(g) = capturas.get_mut(&red)
    {
        g.apuntar(de, trama, SystemTime::now());
    }
}

impl Conmutador {
    pub fn poner(&mut self, orden: &mut Orden, ahora: Instant) -> Result<(), &'static str> {
        let mut nuevo = Self::default();
        for r in orden.redes.as_ref().ok_or("Faltan las redes.")? {
            if r.prefijo > 32 {
                return Err("Prefijo incorrecto.");
            }
            nuevo.redes.insert(r.id, r.clone());
        }
        let mut fichas = Vec::new();
        let mut usados = HashSet::new();
        for f in orden.tarjetas.as_ref().ok_or("Faltan las tarjetas.")? {
            let red = nuevo.redes.get_mut(&f.red).ok_or("Red desconocida.")?;
            if !usados.insert(f.puerto) || f.puerto == 0 {
                return Err("Puerto incorrecto.");
            }
            let mac = leer_mac(&f.mac)?;
            let ritmo = f.mbps * 125000.;
            if !ritmo.is_finite() || ritmo < 0. {
                return Err("Velocidad incorrecta.");
            }
            red.puertos.push(f.puerto);
            fichas.push((f, mac, ritmo));
        }
        // Solo se cambia la configuración después de validar la orden entera.
        for (f, mac, ritmo) in fichas {
            let mut t = self
                .tarjetas
                .remove(&f.puerto)
                .unwrap_or_else(|| Tarjeta::nueva(f, mac, ritmo, ahora));
            if t.red != f.red || !nuevo.redes[&f.red].falsear {
                t.aprendidas.clear();
            }
            for &m in &t.aprendidas {
                if let Some(&v) = self.aprendidas.get(&(t.red, m)) {
                    nuevo.aprendidas.insert((t.red, m), v);
                }
            }
            (t.red, t.mac, t.ip, t.ritmo) = (f.red, mac, f.ip, ritmo);
            nuevo.sitio.insert((t.red, t.mac), f.puerto);
            nuevo.tarjetas.insert(f.puerto, t);
        }
        for p in std::mem::take(&mut orden.capturas)
            .into_iter()
            .take(A_LA_VEZ)
        {
            let red = p.red;
            let g = match self.capturas.remove(&red) {
                Some(mut g) if g.id == p.id => {
                    g.nombres = p.nombres;
                    g
                }
                _ => Grabacion::nueva(p),
            };
            nuevo.capturas.insert(red, g);
        }
        *self = nuevo;
        Ok(())
    }

    pub fn cuenta(&self) -> HashMap<u16, [u64; 3]> {
        self.tarjetas
            .iter()
            .map(|(&p, t)| (p, [t.tramas, t.octetos, t.tiradas]))
            .collect()
    }

    /// De cada captura: tramas, perdidas, octetos y por qué ha parado.
    pub fn grabado(&self) -> HashMap<&str, (u64, u64, u64, &str)> {
        self.capturas
            .values()
            .map(|g| (g.id.as_str(), (g.tramas, g.perdidas, g.octetos, g.fin())))
            .collect()
    }

    fn olvidar(&mut self, red: u64, mac: Mac) {
        if let Some((puerto, _)) = self.aprendidas.remove(&(red, mac))
            && let Some(t) = self.tarjetas.get_mut(&puerto)
        {
            t.aprendidas.retain(|&x| x != mac);
        }
    }

    fn aprender(&mut self, puerto: u16, red: u64, mac: Mac, ahora: Instant) {
        self.olvidar(red, mac);
        if let Some(t) = self.tarjetas.get_mut(&puerto) {
            t.aprendidas.push_back(mac);
            self.aprendidas.insert((red, mac), (puerto, ahora));
            if t.aprendidas.len() > APRENDE
                && let Some(vieja) = t.aprendidas.pop_front()
            {
                self.aprendidas.remove(&(red, vieja));
            }
        }
    }

    fn donde(&mut self, red: u64, mac: Mac, ahora: Instant) -> Option<u16> {
        if let Some(&(p, vista)) = self.aprendidas.get(&(red, mac)) {
            if ahora - vista < CADUCA {
                return Some(p);
            }
            self.olvidar(red, mac);
        }
        self.sitio.get(&(red, mac)).copied()
    }

    pub fn tratar(
        &mut self,
        trama: &[u8],
        puerto: u16,
        ahora: Instant,
        mut enviar: impl FnMut(&[u8], u16),
    ) {
        let Some(t) = self.tarjetas.get_mut(&puerto) else {
            return;
        };
        // El límite también cuenta las tramas que luego se descartan por su origen.
        if !(14..=MAXIMO).contains(&trama.len()) || !t.admite(ahora) {
            return;
        }
        let mut origen = [0; 6];
        let mut destino = [0; 6];
        origen.copy_from_slice(&trama[6..12]);
        destino.copy_from_slice(&trama[..6]);
        let difusion = destino[0] & 1 != 0;
        let id = t.red;
        let distinta = origen != t.mac;
        let falsear = self.redes[&id].falsear;
        if distinta && (!falsear || origen[0] & 1 != 0) {
            t.tiradas += 1;
            return;
        }
        if !t.pasa(trama.len(), difusion, ahora) {
            return;
        }
        let red = &self.redes[&id];
        if !red.dadas.is_empty() && suplanta(trama, t.ip, &red.dadas) {
            t.tiradas += 1;
            return;
        }
        let ip = t.ip;
        let (servidor, prefijo) = (red.servidor, red.prefijo);
        if distinta {
            self.aprender(puerto, id, origen, ahora);
        } else if falsear {
            self.olvidar(id, origen);
        }
        if let (Some(servidor), Some(ip)) = (servidor, ip)
            && let Some(r) =
                arp(trama, servidor).or_else(|| dhcp(trama, ip, servidor, prefijo, &[]))
        {
            grabar(&mut self.capturas, id, Some(puerto), trama);
            grabar(&mut self.capturas, id, None, &r);
            return enviar(&r, puerto);
        }
        if !difusion {
            if let Some(p) = self.donde(id, destino, ahora) {
                if p != puerto {
                    grabar(&mut self.capturas, id, Some(puerto), trama);
                    enviar(trama, p);
                }
                return;
            }
            if !falsear {
                return;
            }
        }
        grabar(&mut self.capturas, id, Some(puerto), trama);
        for &p in &self.redes[&id].puertos {
            if p != puerto {
                enviar(trama, p);
            }
        }
    }
}

#[cfg(test)]
mod pruebas;
