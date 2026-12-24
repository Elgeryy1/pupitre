//! Cuánto pasa por cada red que alguien está mirando. Solo cabeceras: nunca el contenido, ni los nombres que se preguntan al DNS.
use super::paquetes::carga;
use serde::Serialize;
use std::collections::{HashMap, VecDeque};
use std::time::{Duration, Instant};

/// Los extremos que no son una tarjeta: todos los de la red, y el que da las direcciones.
pub const TODOS: i32 = 0;
pub const SERVICIO: i32 = -1;
/// Sin que nadie pregunte en este tiempo, se deja de contar.
const PLAZO: Duration = Duration::from_secs(5);
/// Segundos que entran en el resumen.
const VENTANA: u64 = 5;
/// Conversaciones distintas que se apuntan por segundo y red. Las demás se juntan en una.
pub const FLUJOS: usize = 64;
/// Redes que se cuentan a la vez.
pub const REDES: usize = 16;

/// Quién, a quién, de qué tipo y, en TCP y UDP, por qué puerto.
type Clave = (i32, i32, &'static str, u16);

pub struct Recuento {
    pub hasta: Instant,
    desde: Instant,
    segundos: VecDeque<(u64, HashMap<Clave, [u64; 2]>)>,
}

#[derive(Serialize)]
pub struct Flujo {
    pub de: i32,
    pub a: i32,
    pub tipo: &'static str,
    pub puerto: u16,
    pub tramas: u64,
    pub octetos: u64,
}
#[derive(Serialize)]
pub struct Resumen {
    /// Segundos a los que corresponden las cifras.
    pub ventana: u64,
    pub flujos: Vec<Flujo>,
}

impl Recuento {
    pub fn nuevo(ahora: Instant) -> Self {
        Self {
            hasta: ahora + PLAZO,
            desde: ahora,
            segundos: VecDeque::new(),
        }
    }

    pub fn renovar(&mut self, ahora: Instant) {
        self.hasta = ahora + PLAZO;
    }

    fn segundo(&self, ahora: Instant) -> u64 {
        ahora.saturating_duration_since(self.desde).as_secs()
    }

    pub fn apuntar(&mut self, de: i32, a: i32, trama: &[u8], ahora: Instant) {
        let s = self.segundo(ahora);
        if self.segundos.back().is_none_or(|x| x.0 != s) {
            self.segundos.push_back((s, HashMap::new()));
            while self.segundos.front().is_some_and(|x| x.0 + VENTANA <= s) {
                self.segundos.pop_front();
            }
        }
        let Some((_, l)) = self.segundos.back_mut() else {
            return;
        };
        let (tipo, puerto) = clase(trama);
        let mut clave = (de, a, tipo, puerto);
        if l.len() >= FLUJOS && !l.contains_key(&clave) {
            clave = (TODOS, TODOS, "otro", 0);
        }
        let x = l.entry(clave).or_default();
        x[0] += 1;
        x[1] += trama.len() as u64;
    }

    pub fn resumen(&self, ahora: Instant) -> Resumen {
        let s = self.segundo(ahora);
        let mut suma: HashMap<Clave, [u64; 2]> = HashMap::new();
        for (_, l) in self.segundos.iter().filter(|x| x.0 + VENTANA > s) {
            for (k, v) in l {
                let x = suma.entry(*k).or_default();
                x[0] += v[0];
                x[1] += v[1];
            }
        }
        let mut flujos: Vec<Flujo> = suma
            .into_iter()
            .map(|((de, a, tipo, puerto), [tramas, octetos])| Flujo {
                de,
                a,
                tipo,
                puerto,
                tramas,
                octetos,
            })
            .collect();
        flujos.sort_by_key(|x| (std::cmp::Reverse(x.octetos), x.de, x.a, x.puerto));
        flujos.truncate(2 * FLUJOS);
        Resumen {
            ventana: (s + 1).min(VENTANA),
            flujos,
        }
    }
}

/// El tipo de una trama y el puerto del servicio. De TCP y UDP, el menor de los dos.
pub fn clase(trama: &[u8]) -> (&'static str, u16) {
    let Some(resto) = trama.get(12..) else {
        return ("otro", 0);
    };
    match carga(resto) {
        [8, 6, ..] => ("arp", 0),
        [8, 0, ip @ ..] if ip.len() >= 20 => {
            let u = (ip[0] & 15) as usize * 4;
            // De un fragmento que no es el primero no se saben los puertos.
            let primero = ip[6] & 31 == 0 && ip[7] == 0;
            let puertos = ip.get(u..u + 4).filter(|_| primero && u >= 20);
            let (origen, destino) = puertos.map_or((0, 0), |p| {
                (
                    u16::from_be_bytes([p[0], p[1]]),
                    u16::from_be_bytes([p[2], p[3]]),
                )
            });
            let menor = origen.min(destino);
            match ip[9] {
                1 => ("icmp", 0),
                6 => ("tcp", menor),
                17 if menor == 67 || menor == 68 => ("dhcp", 0),
                17 if menor == 53 => ("dns", 0),
                17 => ("udp", menor),
                _ => ("otro", 0),
            }
        }
        _ => ("otro", 0),
    }
}
