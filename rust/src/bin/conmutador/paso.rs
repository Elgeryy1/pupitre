//! Paso a paso: las tramas de una red se quedan esperando en el conmutador hasta que se pide la siguiente,
//! o se apuntan para repasarlas después sin detener nada. Ninguna máquina se congela.
//! Todo tiene tope: de tramas, de tiempo y de redes. Sin noticias del portal, todo sigue solo.
use super::explica::{Explica, explicar};
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
use std::time::{Duration, Instant};

/// Redes a la vez en todo el servidor.
pub const SESIONES: usize = 8;
/// Tramas esperando en una red, y en todas juntas. Con la cola llena, las siguientes pasan.
pub const COLA: usize = 32;
pub const TOTAL: usize = 128;
/// Pasos que se recuerdan para volver a verlos.
pub const HISTORIA: usize = 100;
/// Sin noticias de quien lo lleva en este tiempo, todo sigue.
pub const LATIDO: Duration = Duration::from_secs(6);
/// Lo más que espera una trama.
pub const ESPERA: Duration = Duration::from_secs(120);
/// Lo más que dura una grabación.
pub const GRABA: Duration = Duration::from_secs(60);

/// A dónde iba una trama.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Destino {
    Servicio,
    Todos,
    Puerto(u16),
    /// No hay quien tenga esa tarjeta: se pierde.
    Nadie,
}
impl Destino {
    /// Como en el resumen del tráfico: 0 todos, -1 el servicio, o el puerto. -2, nadie.
    fn numero(self) -> i32 {
        match self {
            Self::Todos => 0,
            Self::Servicio => -1,
            Self::Nadie => -2,
            Self::Puerto(p) => p.into(),
        }
    }
}

/// Lo que manda el portal, cada vez que pregunta quien lo lleva.
#[derive(Deserialize, Clone)]
pub struct Orden {
    pub red: u64,
    pub sesion: u64,
    /// Solo apuntar, sin detener.
    #[serde(default)]
    pub grabar: bool,
    #[serde(default)]
    pub tipos: Vec<String>,
    /// Solo lo que va de una de estas dos tarjetas a la otra, o a todas.
    #[serde(default)]
    pub entre: Option<[u16; 2]>,
    /// Las tarjetas que puede ver quien lo lleva. Las demás ni se detienen ni se apuntan.
    #[serde(default)]
    pub puertos: Vec<u16>,
    /// «siguiente», «seguir», «pasar», «detener», «parar» o «salir».
    #[serde(default)]
    pub accion: Option<String>,
    /// El paso que se deja ir: así pulsar dos veces no suelta dos.
    #[serde(default)]
    pub n: u64,
    #[serde(default)]
    pub tipo: String,
}

#[derive(Serialize, Clone)]
pub struct Visto {
    pub n: u64,
    pub de: i32,
    pub a: i32,
    /// Veces que ha vuelto a mandar lo mismo mientras esperaba.
    pub repetida: u32,
    #[serde(flatten)]
    pub explica: Explica,
}

pub struct Retenida {
    pub n: u64,
    pub de: i32,
    pub a: Destino,
    /// La tarjeta de la máquina de la que sale o, si contesta el servicio, a la que va.
    pub mac: [u8; 6],
    pub trama: Vec<u8>,
    pub desde: Instant,
}

pub struct Sesion {
    pub orden: Orden,
    pub latido: Instant,
    desde: Instant,
    pub detener: bool,
    /// Tipo que se espera tras «seguir hasta».
    pub buscando: Option<String>,
    pub cola: VecDeque<Retenida>,
    pub vistos: VecDeque<Visto>,
    n: u64,
    /// Han pasado sin detenerse porque no cabían.
    pub llenas: u64,
}

#[derive(Serialize)]
pub struct Estado {
    pub sesion: u64,
    pub activa: bool,
    pub grabar: bool,
    pub grabando: bool,
    pub detener: bool,
    pub buscando: Option<String>,
    pub cola: usize,
    /// El paso que está esperando y cuántos segundos le quedan.
    pub actual: Option<u64>,
    pub quedan: u64,
    pub llenas: u64,
    pub pasos: Vec<Visto>,
}
impl Estado {
    pub fn fuera(sesion: u64) -> Self {
        Self {
            sesion,
            activa: false,
            grabar: false,
            grabando: false,
            detener: false,
            buscando: None,
            cola: 0,
            actual: None,
            quedan: 0,
            llenas: 0,
            pasos: vec![],
        }
    }
}

impl Sesion {
    pub fn nueva(orden: &Orden, ahora: Instant) -> Self {
        Self {
            orden: orden.clone(),
            latido: ahora,
            desde: ahora,
            detener: !orden.grabar,
            buscando: None,
            cola: VecDeque::new(),
            vistos: VecDeque::new(),
            n: 0,
            llenas: 0,
        }
    }

    pub fn grabando(&self, ahora: Instant) -> bool {
        self.orden.grabar
            && !self.detener
            && self.vistos.len() < HISTORIA
            && ahora < self.desde + GRABA
    }

    /// Deja de apuntar; lo apuntado se queda para repasarlo.
    pub fn parar(&mut self) {
        self.desde = self.desde.checked_sub(GRABA).unwrap_or(self.desde);
    }

    fn quiere(&self, x: &Explica, de: i32, a: Destino) -> bool {
        // Lo que contesta el servicio es cosa de la máquina a la que va.
        let maquina = if de < 0 { a.numero() } else { de };
        let Ok(maquina) = u16::try_from(maquina) else {
            return false;
        };
        if !self.orden.puertos.contains(&maquina) {
            return false;
        }
        if let Some([p, q]) = self.orden.entre {
            let va = match u16::try_from(de) {
                Ok(d) if d == p => matches!(a, Destino::Todos) || a == Destino::Puerto(q),
                Ok(d) if d == q => matches!(a, Destino::Todos) || a == Destino::Puerto(p),
                _ => false,
            };
            if !va {
                return false;
            }
        }
        // De una conexión TCP se enseña cómo empieza y acaba: los datos pasan solos.
        if x.tipo == "tcp" && !x.sin_datos {
            return false;
        }
        match &self.buscando {
            Some(t) => t == x.tipo,
            None => self.orden.tipos.iter().any(|t| t == x.tipo),
        }
    }

    fn apuntar(&mut self, de: i32, a: Destino, explica: Explica) -> u64 {
        self.n += 1;
        self.vistos.push_back(Visto {
            n: self.n,
            de,
            a: a.numero(),
            repetida: 0,
            explica,
        });
        while self.vistos.len() > HISTORIA {
            self.vistos.pop_front();
        }
        self.n
    }

    /// Qué hacer con una trama que va a salir. Verdadero: se queda aquí (o sobra, por repetida).
    #[allow(clippy::too_many_arguments)]
    pub fn llega(
        &mut self,
        de: i32,
        a: Destino,
        mac: [u8; 6],
        trama: &[u8],
        cabe: bool,
        ahora: Instant,
    ) -> bool {
        if !self.detener && !self.grabando(ahora) {
            return false;
        }
        let x = explicar(trama);
        if !self.quiere(&x, de, a) {
            return false;
        }
        if !self.detener {
            self.apuntar(de, a, x);
            return false;
        }
        // Quien no tiene respuesta insiste. Lo repetido no hace cola otra vez.
        let insiste = matches!(x.tipo, "arp" | "dhcp" | "tcp");
        let igual = self.cola.iter().find(|r| {
            r.de == de
                && r.a == a
                && (r.trama == trama
                    || insiste
                        && self
                            .vistos
                            .iter()
                            .any(|v| v.n == r.n && v.explica.titulo == x.titulo))
        });
        if let Some(n) = igual.map(|r| r.n) {
            if let Some(v) = self.vistos.iter_mut().find(|v| v.n == n) {
                v.repetida += 1;
            }
            return true;
        }
        if !cabe || self.cola.len() >= COLA {
            self.llenas += 1;
            return false;
        }
        self.buscando = None;
        let n = self.apuntar(de, a, x);
        self.cola.push_back(Retenida {
            n,
            de,
            a,
            mac,
            trama: trama.to_vec(),
            desde: ahora,
        });
        true
    }

    pub fn estado(&self, ahora: Instant) -> Estado {
        let primera = self.cola.front();
        Estado {
            sesion: self.orden.sesion,
            activa: true,
            grabar: self.orden.grabar,
            grabando: self.grabando(ahora),
            detener: self.detener,
            buscando: self.buscando.clone(),
            cola: self.cola.len(),
            actual: primera.map(|r| r.n),
            quedan: primera.map_or(0, |r| {
                (r.desde + ESPERA)
                    .saturating_duration_since(ahora)
                    .as_secs()
            }),
            llenas: self.llenas,
            pasos: self.vistos.iter().cloned().collect(),
        }
    }
}

#[cfg(test)]
mod pruebas;
