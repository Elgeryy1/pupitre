//! Quién va primero. Las órdenes a libvirt se reparten en colas con obreros propios, para que lo urgente no espere detrás de lo largo, y
//! entre quienes piden se turnan: la clase entera de una persona no deja atrás a quien pide una sola cosa.
//!
//! Orden de los candados: el del estado del portal va antes que este, nunca al revés. Con este cogido no se toma ningún otro, no se toca la
//! base y no se habla con libvirt. Por eso no puede haber interbloqueos.
use super::central::Obra;
use std::{
    collections::{BTreeMap, BTreeSet, VecDeque},
    sync::{Condvar, Mutex, MutexGuard, PoisonError},
    time::{Duration, Instant},
};

/// Cada carril tiene sus obreros: ninguno espera a los de otro.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(super) enum Carril {
    /// Forzar la parada o el reinicio.
    Urgente,
    Parar,
    Iniciar,
    /// Borrar discos, límites y demás cosas que nadie está mirando.
    Fondo,
}
impl Carril {
    pub const TODOS: [Self; 4] = [Self::Urgente, Self::Parar, Self::Iniciar, Self::Fondo];
    pub(super) fn de(o: &Obra) -> Self {
        match o {
            Obra::Forzar(_) | Obra::Reiniciar { forzar: true, .. } => Self::Urgente,
            Obra::Apagar(_) | Obra::Reiniciar { .. } => Self::Parar,
            Obra::Encender { .. } => Self::Iniciar,
            _ => Self::Fondo,
        }
    }
    /// Cuántas órdenes de este carril se cumplen a la vez. Los inicios se pueden cambiar con `VDI_ARRANQUES`.
    pub(super) fn obreros(self) -> usize {
        match self {
            Self::Urgente | Self::Parar => 3,
            Self::Fondo => 2,
            Self::Iniciar => std::env::var("VDI_ARRANQUES")
                .ok()
                .and_then(|n| n.parse().ok())
                .filter(|n| (1..=32).contains(n))
                .unwrap_or(4),
        }
    }
}

/// Turnos entre quienes piden. Cada petición de alguien va una vuelta por detrás de su anterior, y quien llega entra en la vuelta siguiente a
/// la que se está sirviendo. Así quien pide uno solo no espera a toda una clase, y una riada de recién llegados no deja sin turno a la clase.
#[derive(Default)]
struct Turnos {
    ahora: u64,
    ultima: BTreeMap<i64, u64>,
}
impl Turnos {
    fn dar(&mut self, quien: i64) -> u64 {
        let v = self
            .ultima
            .get(&quien)
            .map_or(self.ahora, |u| (*u).max(self.ahora))
            + 1;
        self.ultima.insert(quien, v);
        v
    }
}

/// Una orden que espera.
#[derive(Clone, Debug)]
pub(super) struct Orden {
    pub obra: Obra,
    /// Su fila en la lista de trabajos. Cero: nadie la ve.
    pub trabajo: i64,
    vuelta: u64,
    llegada: u64,
}

/// Desde cuándo se está haciendo algo.
#[derive(Clone, Copy)]
pub(super) struct Curso {
    pub trabajo: i64,
    pub desde: f64,
}

/// Lo largo que espera: crear, restaurar, copiar y guardar plantillas.
struct Larga {
    vuelta: u64,
    llegada: u64,
    desde: Option<f64>,
    plantilla: bool,
}

#[derive(Default)]
struct Dentro {
    espera: VecDeque<Orden>,
    curso: BTreeMap<String, Curso>,
    turnos: [Turnos; 4],
    largas: BTreeMap<String, Larga>,
    turnos_largas: Turnos,
    llegadas: u64,
    /// Se apunta en la lista de trabajos: ya hay tabla.
    apunta: bool,
    iniciando: usize,
}

/// Órdenes ya confirmadas en SQLite. Las de una misma máquina o disco salen por orden de llegada; las demás, a la vez.
#[derive(Default)]
pub struct Cola {
    dentro: Mutex<Dentro>,
    hay: Condvar,
    /// Para las pruebas: se llama justo cuando algo acaba de publicar cómo queda un escritorio, sin tener cogido nada.
    #[cfg(test)]
    pub pausa: Mutex<Option<Pausa>>,
}
#[cfg(test)]
pub type Pausa = Box<dyn FnMut() + Send>;
#[cfg(test)]
impl Cola {
    pub fn parar_aqui(&self) {
        // Se saca para no tener nada cogido mientras la prueba mira.
        let pausa = self.pausa.lock().expect("pausa").take();
        if let Some(mut f) = pausa {
            f();
            self.pausa.lock().expect("pausa").get_or_insert(f);
        }
    }
}

/// Qué órdenes que aún esperan deja sin sentido una que llega después.
fn sustituye(nueva: &Obra, vieja: &Obra) -> bool {
    match nueva {
        Obra::Forzar(_) => matches!(
            vieja,
            Obra::Encender { .. } | Obra::Apagar(_) | Obra::Reiniciar { .. } | Obra::Limites(_)
        ),
        Obra::Apagar(_) => matches!(
            vieja,
            Obra::Encender { .. } | Obra::Reiniciar { .. } | Obra::Limites(_)
        ),
        _ => false,
    }
}

impl Cola {
    fn dentro(&self) -> MutexGuard<'_, Dentro> {
        self.dentro.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub(super) fn apuntar_desde_ahora(&self) {
        self.dentro().apunta = true;
    }
    pub(super) fn apunta(&self) -> bool {
        self.dentro().apunta
    }

    /// Pone las órdenes de una petición. Devuelve las que ya no se van a cumplir, para soltar lo que ocupaban.
    pub(super) fn poner(&self, l: Vec<(Obra, i64)>, quien: i64) -> Vec<(Obra, i64)> {
        let mut fuera = vec![];
        let mut d = self.dentro();
        for (obra, trabajo) in l {
            let clave = obra.de().to_owned();
            // La misma orden repetida mientras espera no se hace dos veces.
            let ultima = d.espera.iter().rev().find(|x| x.obra.de() == clave);
            if ultima.is_some_and(|x| x.obra == obra) {
                fuera.push((obra, trabajo));
                continue;
            }
            d.espera.retain(|x| {
                let va = x.obra.de() == clave && sustituye(&obra, &x.obra);
                if va {
                    fuera.push((x.obra.clone(), x.trabajo));
                }
                !va
            });
            let carril = Carril::de(&obra) as usize;
            let vuelta = d.turnos[carril].dar(quien);
            d.llegadas += 1;
            let llegada = d.llegadas;
            d.espera.push_back(Orden {
                obra,
                trabajo,
                vuelta,
                llegada,
            });
        }
        self.hay.notify_all();
        fuera
    }

    /// La siguiente de ese carril que no tenga nada de su máquina delante. Espera como mucho un segundo.
    pub(super) fn sacar(&self, carril: Carril) -> Option<Orden> {
        let mut d = self.dentro();
        let fin = Instant::now() + Duration::from_secs(1);
        loop {
            let mut antes: BTreeSet<&str> = d.curso.keys().map(String::as_str).collect();
            let mut mejor: Option<(u64, u64, usize)> = None;
            for (n, o) in d.espera.iter().enumerate() {
                // `insert` devuelve falso si esa clave ya tiene algo delante.
                if antes.insert(o.obra.de())
                    && Carril::de(&o.obra) == carril
                    && mejor.is_none_or(|m| (o.vuelta, o.llegada) < (m.0, m.1))
                {
                    mejor = Some((o.vuelta, o.llegada, n));
                }
            }
            if let Some((vuelta, _, n)) = mejor {
                let o = d.espera.remove(n)?;
                let t = &mut d.turnos[carril as usize];
                t.ahora = t.ahora.max(vuelta);
                if !d.espera.iter().any(|x| Carril::de(&x.obra) == carril) {
                    d.turnos[carril as usize].ultima.clear();
                }
                let desde = super::segundos().unwrap_or_default();
                let curso = Curso {
                    trabajo: o.trabajo,
                    desde,
                };
                d.curso.insert(o.obra.de().to_owned(), curso);
                d.iniciando += usize::from(carril == Carril::Iniciar);
                return Some(o);
            }
            let queda = fin.checked_duration_since(Instant::now())?;
            let r = self.hay.wait_timeout(d, queda);
            d = r.unwrap_or_else(PoisonError::into_inner).0;
        }
    }
    /// Devuelve desde cuándo se estaba haciendo.
    pub(super) fn hecha(&self, o: &Obra) {
        let mut d = self.dentro();
        d.curso.remove(o.de());
        if Carril::de(o) == Carril::Iniciar {
            d.iniciando = d.iniciando.saturating_sub(1);
        }
        self.hay.notify_all();
    }
    /// Hay una parada esperando a que termine lo que se está haciendo con esa máquina.
    pub(super) fn apremia(&self, clave: &str) -> bool {
        self.dentro()
            .espera
            .iter()
            .any(|o| o.obra.de() == clave && matches!(o.obra, Obra::Forzar(_) | Obra::Apagar(_)))
    }
    /// Cuántas veces ocupan esa máquina las órdenes de la cola.
    pub(super) fn ocupa(&self, clave: &str) -> usize {
        let d = self.dentro();
        let esperan = d.espera.iter();
        esperan
            .filter(|o| o.obra.de() == clave && o.obra.ocupa())
            .count()
            + usize::from(d.curso.contains_key(clave))
    }
    /// Quita una orden que aún espera.
    pub(super) fn retirar(&self, trabajo: i64) -> Option<Obra> {
        let mut d = self.dentro();
        let n = d.espera.iter().position(|o| o.trabajo == trabajo)?;
        let o = d.espera.remove(n)?;
        self.hay.notify_all();
        Some(o.obra)
    }

    /// Se está cumpliendo algún inicio.
    pub(super) fn iniciando(&self) -> bool {
        self.dentro().iniciando > 0
    }

    /// Por cada inicio que espera, su puesto en la cola: el primero es el 1.
    pub(super) fn puestos(&self) -> BTreeMap<String, usize> {
        let d = self.dentro();
        let mut l: Vec<_> = d
            .espera
            .iter()
            .filter(|o| Carril::de(&o.obra) == Carril::Iniciar)
            .collect();
        l.sort_by_key(|o| (o.vuelta, o.llegada));
        l.iter()
            .enumerate()
            .map(|(n, o)| (o.obra.de().to_owned(), n + 1))
            .collect()
    }
    /// Lo mismo por fila de la lista de trabajos, en cada carril.
    pub(super) fn puestos_de_trabajos(&self) -> BTreeMap<i64, usize> {
        let d = self.dentro();
        let mut l: Vec<_> = d.espera.iter().collect();
        l.sort_by_key(|o| (o.vuelta, o.llegada));
        let mut van = [0; 4];
        l.iter()
            .map(|o| {
                let c = Carril::de(&o.obra) as usize;
                van[c] += 1;
                (o.trabajo, van[c])
            })
            .filter(|x| x.0 > 0)
            .collect()
    }
    /// Las filas de la lista de trabajos cuya orden se está cumpliendo.
    pub(super) fn en_curso(&self) -> BTreeMap<i64, f64> {
        let d = self.dentro();
        d.curso.values().map(|c| (c.trabajo, c.desde)).collect()
    }

    /// Apunta algo largo en la fila, si no estaba ya. Falso si ya estaba.
    pub(super) fn larga(&self, id: &str, quien: i64, plantilla: bool) -> bool {
        let mut d = self.dentro();
        if d.largas.contains_key(id) {
            return false;
        }
        let vuelta = d.turnos_largas.dar(quien);
        d.llegadas += 1;
        let llegada = d.llegadas;
        let l = Larga {
            vuelta,
            llegada,
            desde: None,
            plantilla,
        };
        d.largas.insert(id.into(), l);
        true
    }
    /// De estos escritorios con algo largo pendiente, en qué orden toca. Lo que ya no está se olvida y se devuelve aparte.
    pub(super) fn orden_largas(&self, ids: &[&str]) -> (Vec<String>, Vec<String>) {
        let mut d = self.dentro();
        let mut sobran = vec![];
        d.largas.retain(|id, l| {
            let sigue = l.desde.is_some() || ids.contains(&id.as_str());
            if !sigue {
                sobran.push(id.clone());
            }
            sigue
        });
        if d.largas.values().all(|l| l.desde.is_some()) {
            d.turnos_largas.ultima.clear();
        }
        let mut l: Vec<_> = d.largas.iter().filter(|x| x.1.desde.is_none()).collect();
        l.sort_by_key(|x| (x.1.vuelta, x.1.llegada));
        (l.into_iter().map(|x| x.0.clone()).collect(), sobran)
    }
    /// Empieza, salvo que sea una plantilla y ya haya `tope` guardándose: tiene que quedar sitio para restaurar y crear.
    pub(super) fn empezar_larga(&self, id: &str, tope: usize) -> bool {
        let mut d = self.dentro();
        let van = d
            .largas
            .values()
            .filter(|l| l.plantilla && l.desde.is_some())
            .count();
        let ahora = super::segundos().unwrap_or_default();
        let Some(l) = d.largas.get_mut(id) else {
            return false;
        };
        if l.plantilla && van >= tope {
            return false;
        }
        l.desde = Some(ahora);
        let vuelta = l.vuelta;
        d.turnos_largas.ahora = d.turnos_largas.ahora.max(vuelta);
        true
    }
    pub(super) fn acabar_larga(&self, id: &str) {
        self.dentro().largas.remove(id);
    }
    /// Desde cuándo se está haciendo, si ya ha empezado.
    pub(super) fn larga_en_curso(&self, id: &str) -> Option<f64> {
        self.dentro().largas.get(id).and_then(|l| l.desde)
    }
    /// Quita de la fila algo largo que aún no ha empezado. Falso si ya está en marcha.
    pub(super) fn retirar_larga(&self, id: &str) -> bool {
        let mut d = self.dentro();
        if d.largas.get(id).is_some_and(|l| l.desde.is_some()) {
            return false;
        }
        d.largas.remove(id);
        true
    }
    pub(super) fn puestos_largas(&self) -> BTreeMap<String, usize> {
        let d = self.dentro();
        if d.largas.values().all(|l| l.desde.is_none()) {
            return BTreeMap::new();
        }
        let mut l: Vec<_> = d.largas.iter().filter(|x| x.1.desde.is_none()).collect();
        l.sort_by_key(|x| (x.1.vuelta, x.1.llegada));
        l.into_iter()
            .enumerate()
            .map(|(n, x)| (x.0.clone(), n + 1))
            .collect()
    }
}

#[cfg(test)]
#[path = "colas/pruebas.rs"]
mod pruebas;
