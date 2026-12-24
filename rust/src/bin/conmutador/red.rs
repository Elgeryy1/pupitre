use super::captura::{A_LA_VEZ, Grabacion, Pedida};
use super::paquetes::{arp, dhcp, suplanta};
use super::paso::{self, Destino, ESPERA, Estado, LATIDO, SESIONES, Sesion, TOTAL};
use super::trafico::{REDES, Recuento, Resumen, SERVICIO, TODOS};
use serde::Deserialize;
use std::collections::{HashMap, HashSet, VecDeque};
use std::net::Ipv4Addr;
use std::sync::Arc;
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
    /// Redes cuyo tráfico se quiere saber. Se sigue contando unos segundos.
    pub mirar: Option<Vec<u64>>,
    /// Lo de quien está viendo una red paso a paso.
    pub paso: Option<paso::Orden>,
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
    /// Con el cable quitado desde el portal: ni manda ni recibe.
    #[serde(default)]
    cortada: bool,
    /// Red lenta a propósito: milisegundos de más y tramas perdidas de cada cien.
    #[serde(default)]
    retardo: u16,
    #[serde(default)]
    perdida: u8,
}

/// Puerto, y el retraso y la pérdida que se le han puesto.
pub type Lentas = HashMap<u16, (u16, u8)>;

/// Lo que tarda en llegar una trama de una tarjeta a otra, o nada si se pierde. `azar` da un número de 0 a 99.
/// Con las dos lentas se suman. Lo que contesta el propio conmutador cuenta una vez.
pub fn demora(lentas: &Lentas, de: u16, a: u16, mut azar: impl FnMut() -> u8) -> Option<Duration> {
    let mut ms = 0;
    for p in [Some(de), (a != de).then_some(a)].into_iter().flatten() {
        if let Some(&(retardo, perdida)) = lentas.get(&p) {
            if perdida > 0 && azar() < perdida {
                return None;
            }
            ms += u64::from(retardo);
        }
    }
    Some(Duration::from_millis(ms))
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
    cortada: bool,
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
            cortada: false,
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
    /// Vacío casi siempre. Compartido para que quien manda las tramas no lo copie.
    pub lentas: Arc<Lentas>,
    /// Vacío mientras nadie mira: entonces no se cuenta nada.
    pub(super) mirado: HashMap<u64, Recuento>,
    /// Las redes paso a paso. Vacío casi siempre.
    pub(super) pasos: HashMap<u64, Sesion>,
    /// Por red. Vacío mientras nadie captura.
    pub(super) capturas: HashMap<u64, Grabacion>,
}

fn apuntar(
    mirado: &mut HashMap<u64, Recuento>,
    red: u64,
    de: i32,
    a: i32,
    trama: &[u8],
    ahora: Instant,
) {
    let Some(r) = mirado.get_mut(&red) else {
        return;
    };
    if ahora < r.hasta {
        r.apuntar(de, a, trama, ahora);
    } else {
        mirado.remove(&red);
    }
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
        let mut lentas = Lentas::new();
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
            if !f.cortada {
                red.puertos.push(f.puerto);
            }
            if f.retardo > 0 || f.perdida > 0 {
                lentas.insert(f.puerto, (f.retardo.min(5000), f.perdida.min(100)));
            }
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
            t.cortada = f.cortada;
            nuevo.sitio.insert((t.red, t.mac), f.puerto);
            nuevo.tarjetas.insert(f.puerto, t);
        }
        nuevo.lentas = Arc::new(lentas);
        nuevo.mirado = std::mem::take(&mut self.mirado);
        nuevo.mirado.retain(|id, _| nuevo.redes.contains_key(id));
        nuevo.pasos = std::mem::take(&mut self.pasos);
        nuevo.pasos.retain(|id, _| nuevo.redes.contains_key(id));
        // Lo que esperaba de una máquina que ya no está, o que ahora es otra, se pierde.
        for (&red, s) in &mut nuevo.pasos {
            let sigue = |puerto: i32, mac: Mac| {
                u16::try_from(puerto)
                    .ok()
                    .and_then(|p| nuevo.tarjetas.get(&p))
                    .is_some_and(|t| t.red == red && t.mac == mac)
            };
            s.cola.retain(|r| match (r.de, r.a) {
                (-1, Destino::Puerto(p)) => sigue(p.into(), r.mac),
                (de, _) => sigue(de, r.mac),
            });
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

    /// Lo contado de esas redes. Pedirlo hace que se siga contando.
    pub fn trafico(&mut self, redes: &[u64], ahora: Instant) -> HashMap<u64, Resumen> {
        self.mirado.retain(|_, r| ahora < r.hasta);
        let mut res = HashMap::new();
        for &id in redes {
            let cabe = self.mirado.len() < REDES || self.mirado.contains_key(&id);
            if cabe && self.redes.contains_key(&id) {
                let r = self
                    .mirado
                    .entry(id)
                    .or_insert_with(|| Recuento::nuevo(ahora));
                r.renovar(ahora);
                res.insert(id, r.resumen(ahora));
            }
        }
        res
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
        if t.cortada {
            return;
        }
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
        if distinta {
            self.aprender(puerto, id, origen, ahora);
        } else if falsear {
            self.olvidar(id, origen);
        }
        let a = if self.respuesta(puerto, id, trama).is_some() {
            Destino::Servicio
        } else if difusion {
            Destino::Todos
        } else if let Some(p) = self.donde(id, destino, ahora) {
            if p == puerto {
                return;
            }
            Destino::Puerto(p)
        } else if falsear {
            Destino::Todos
        } else if self.pasos.contains_key(&id) {
            // Paso a paso se cuenta también lo que no llega a nadie.
            Destino::Nadie
        } else {
            return;
        };
        self.encaminar(id, i32::from(puerto), a, trama, ahora, &mut enviar);
    }

    /// Lo que contesta el propio conmutador a esa trama, si le toca a él.
    fn respuesta(&self, puerto: u16, red: u64, trama: &[u8]) -> Option<Vec<u8>> {
        let ip = self.tarjetas.get(&puerto)?.ip?;
        let r = &self.redes[&red];
        let servidor = r.servidor?;
        arp(trama, servidor).or_else(|| dhcp(trama, ip, servidor, r.prefijo, &[]))
    }

    /// Entrega la trama, salvo que la red esté paso a paso y le toque esperar.
    fn encaminar(
        &mut self,
        red: u64,
        de: i32,
        a: Destino,
        trama: &[u8],
        ahora: Instant,
        enviar: &mut dyn FnMut(&[u8], u16),
    ) {
        if !self.pasos.is_empty() {
            let cabe = self.pasos.values().map(|s| s.cola.len()).sum::<usize>() < TOTAL;
            let maquina = match (u16::try_from(de), a) {
                (Ok(p), _) | (Err(_), Destino::Puerto(p)) => self.tarjetas.get(&p).map(|t| t.mac),
                _ => None,
            };
            if let (Some(s), Some(mac)) = (self.pasos.get_mut(&red), maquina)
                && s.llega(de, a, mac, trama, cabe, ahora)
            {
                return;
            }
        }
        self.entregar(red, de, a, trama, ahora, enviar);
    }

    /// Los cables cortados se miran aquí, al entregar: lo que esperaba tampoco los salta.
    fn entregar(
        &mut self,
        red: u64,
        de: i32,
        a: Destino,
        trama: &[u8],
        ahora: Instant,
        enviar: &mut dyn FnMut(&[u8], u16),
    ) {
        let cortada = |p| self.tarjetas.get(&p).is_none_or(|t| t.cortada);
        let origen = u16::try_from(de).ok();
        if origen.is_some_and(cortada) || matches!(a, Destino::Puerto(p) if cortada(p)) {
            return;
        }
        if !self.mirado.is_empty() && a != Destino::Nadie {
            let para = match a {
                Destino::Servicio => SERVICIO,
                Destino::Puerto(p) => i32::from(p),
                _ => TODOS,
            };
            apuntar(&mut self.mirado, red, de, para, trama, ahora);
        }
        if a != Destino::Nadie {
            grabar(&mut self.capturas, red, origen, trama);
        }
        match a {
            Destino::Puerto(p) => enviar(trama, p),
            Destino::Todos => {
                for &p in &self.redes[&red].puertos {
                    if Some(p) != origen {
                        enviar(trama, p);
                    }
                }
            }
            Destino::Servicio => {
                if let Some(p) = origen
                    && let Some(r) = self.respuesta(p, red, trama)
                {
                    self.encaminar(red, SERVICIO, Destino::Puerto(p), &r, ahora, enviar);
                }
            }
            Destino::Nadie => {}
        }
    }

    /// Deja ir la primera que espera. Falso si no había.
    fn soltar_una(&mut self, red: u64, ahora: Instant, enviar: &mut dyn FnMut(&[u8], u16)) -> bool {
        let Some(r) = self.pasos.get_mut(&red).and_then(|s| s.cola.pop_front()) else {
            return false;
        };
        self.entregar(red, r.de, r.a, &r.trama, ahora, enviar);
        true
    }

    /// Acaba el paso a paso de una red: lo que esperaba sigue su camino, en orden.
    fn acabar(&mut self, red: u64, ahora: Instant, enviar: &mut dyn FnMut(&[u8], u16)) {
        let Some(s) = self.pasos.remove(&red) else {
            return;
        };
        for r in s.cola {
            self.entregar(red, r.de, r.a, &r.trama, ahora, enviar);
        }
    }

    /// Los topes de tiempo. Se llama a menudo, haya tramas o no.
    pub fn vencer(&mut self, ahora: Instant, mut enviar: impl FnMut(&[u8], u16)) {
        if self.pasos.is_empty() {
            return;
        }
        let redes: Vec<u64> = self.pasos.keys().copied().collect();
        for red in redes {
            if ahora >= self.pasos[&red].latido + LATIDO {
                self.acabar(red, ahora, &mut enviar);
                continue;
            }
            while self
                .pasos
                .get(&red)
                .and_then(|s| s.cola.front())
                .is_some_and(|r| ahora >= r.desde + ESPERA)
            {
                self.soltar_una(red, ahora, &mut enviar);
            }
        }
    }

    /// Lo que pide quien lo lleva. Cada orden vale además de señal de que sigue ahí.
    pub fn paso(
        &mut self,
        o: &paso::Orden,
        ahora: Instant,
        mut enviar: impl FnMut(&[u8], u16),
    ) -> Estado {
        self.vencer(ahora, &mut enviar);
        let accion = o.accion.as_deref().unwrap_or_default();
        if accion == "salir" || !self.redes.contains_key(&o.red) {
            self.acabar(o.red, ahora, &mut enviar);
            return Estado::fuera(o.sesion);
        }
        if self
            .pasos
            .get(&o.red)
            .is_some_and(|s| s.orden.sesion != o.sesion)
        {
            self.acabar(o.red, ahora, &mut enviar);
        }
        if !self.pasos.contains_key(&o.red) {
            if self.pasos.len() >= SESIONES {
                return Estado::fuera(o.sesion);
            }
            self.pasos.insert(o.red, Sesion::nueva(o, ahora));
        }
        let Some(s) = self.pasos.get_mut(&o.red) else {
            return Estado::fuera(o.sesion);
        };
        s.latido = ahora;
        s.orden = o.clone();
        let primera = s.cola.front().map(|r| r.n);
        match accion {
            "siguiente" if primera == Some(o.n) => {
                self.soltar_una(o.red, ahora, &mut enviar);
            }
            "seguir" if s.detener => {
                s.buscando = Some(o.tipo.clone());
                while self.soltar_una(o.red, ahora, &mut enviar) {
                    let s = &self.pasos[&o.red];
                    let n = s.cola.front().map(|r| r.n);
                    if s.vistos
                        .iter()
                        .any(|v| Some(v.n) == n && v.explica.tipo == o.tipo)
                    {
                        break;
                    }
                }
                if let Some(s) = self.pasos.get_mut(&o.red)
                    && !s.cola.is_empty()
                {
                    s.buscando = None;
                }
            }
            "pasar" => {
                s.detener = false;
                s.buscando = None;
                while self.soltar_una(o.red, ahora, &mut enviar) {}
            }
            "detener" if !o.grabar => s.detener = true,
            "parar" => s.parar(),
            _ => {}
        }
        self.pasos
            .get(&o.red)
            .map_or_else(|| Estado::fuera(o.sesion), |s| s.estado(ahora))
    }
}

#[cfg(test)]
mod pruebas;
