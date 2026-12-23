//! El freno usa tiempo monótono y no conserva las contraseñas.
use std::{
    collections::HashMap,
    time::{Duration, Instant},
};

#[derive(Default)]
pub(super) struct Freno(HashMap<String, (u32, Instant, Instant)>);

impl Freno {
    pub fn espera(&self, claves: &[&str]) -> u64 {
        let ahora = Instant::now();
        claves
            .iter()
            .filter_map(|k| self.0.get(*k))
            .filter_map(|(_, hasta, _)| hasta.checked_duration_since(ahora))
            .map(|d| d.as_secs() + 1)
            .max()
            .unwrap_or(0)
    }

    pub fn fallo(&mut self, claves: &[&str]) {
        let ahora = Instant::now();
        if self.0.len() > 5000 {
            self.0
                .retain(|_, (_, _, t)| ahora.duration_since(*t).as_secs() < 3600);
            if self.0.len() > 5000 {
                let mut orden: Vec<_> = self
                    .0
                    .iter()
                    .map(|(k, (_, hasta, t))| (*hasta, *t, k.clone()))
                    .collect();
                orden.sort_unstable();
                for (_, _, k) in orden.into_iter().take(1000) {
                    self.0.remove(&k);
                }
            }
        }
        for &k in claves {
            let n = self
                .0
                .get(k)
                .filter(|(_, _, t)| ahora.duration_since(*t).as_secs() < 3600)
                .map_or(1, |(n, _, _)| n.saturating_add(1));
            let limite = if k.starts_with("ip:") {
                30
            } else if k.starts_with("t:") {
                20
            } else {
                5
            };
            let segundos = if n < limite || k.starts_with("de:") {
                0
            } else {
                (1_u64 << (n - limite + 1).min(9)).min(300)
            };
            self.0.insert(
                k.to_owned(),
                (n, ahora + Duration::from_secs(segundos), ahora),
            );
        }
    }

    pub fn olvidar(&mut self, clave: &str) {
        self.0.remove(clave);
    }

    pub fn acierto(&mut self, claves: &[&str], suyos: &str, ip: &str) {
        for &k in claves {
            self.0.remove(k);
        }
        if let Some((n, _, t)) = self.0.remove(suyos)
            && t.elapsed().as_secs() < 3600
            && let Some((total, _, _)) = self.0.get_mut(ip)
        {
            *total = total.saturating_sub(n);
        }
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;
    #[test]
    fn aula() {
        let mut f = Freno::default();
        for _ in 0..5 {
            f.fallo(&["u:ana", "t:ana", "ip:aula", "de:ana"]);
        }
        assert!(f.espera(&["u:ana"]) > 0);
        assert_eq!(f.espera(&["t:ana", "ip:aula"]), 0);
        for _ in 0..24 {
            f.fallo(&["ip:aula"]);
        }
        f.acierto(&["u:ana", "t:ana"], "de:ana", "ip:aula");
        for _ in 0..5 {
            f.fallo(&["ip:aula"]);
        }
        assert_eq!(f.espera(&["u:ana", "ip:aula"]), 0);
        f.fallo(&["ip:aula"]);
        assert!(f.espera(&["ip:aula"]) > 0);
    }
}

// Se cuenta también a quien espera turno. Si el cliente se desconecta durante
// el cálculo, el turno sigue ocupado hasta que termina el hilo.
use std::{
    net::IpAddr,
    sync::{Arc, Mutex},
};

#[derive(Default)]
pub(super) struct Intentos(Mutex<HashMap<(IpAddr, String), usize>>);

pub(super) struct Reserva {
    intentos: Arc<Intentos>,
    clave: (IpAddr, String),
}

impl Intentos {
    pub fn reservar(self: &Arc<Self>, ip: IpAddr, usuario: String) -> Option<Reserva> {
        let mut actuales = self.0.lock().ok()?;
        let mut red = 0;
        let mut cuenta = 0;
        for ((addr, u), n) in actuales.iter() {
            if addr == &ip {
                red += n
            }
            if u == &usuario {
                cuenta += n
            }
        }
        if red >= 40 || cuenta >= 3 {
            return None;
        }
        let clave = (ip, usuario);
        *actuales.entry(clave.clone()).or_default() += 1;
        Some(Reserva {
            intentos: self.clone(),
            clave,
        })
    }
}

impl Drop for Reserva {
    fn drop(&mut self) {
        if let Ok(mut actuales) = self.intentos.0.lock()
            && let Some(n) = actuales.get_mut(&self.clave)
        {
            *n -= 1;
            if *n == 0 {
                actuales.remove(&self.clave);
            }
        }
    }
}

#[test]
fn intentos_a_la_vez() {
    let intentos = Arc::new(Intentos::default());
    let ip = IpAddr::V4(std::net::Ipv4Addr::LOCALHOST);
    let mut aula = Vec::new();
    for i in 0..40 {
        let nombre = if i < 3 {
            "ana".to_owned()
        } else {
            i.to_string()
        };
        aula.push(intentos.reservar(ip, nombre).expect("Debe caber"));
        if i == 2 {
            assert!(intentos.reservar(ip, "ana".into()).is_none());
        }
    }
    assert!(intentos.reservar(ip, "otro".into()).is_none());
    aula.clear();
    assert!(intentos.reservar(ip, "ana".into()).is_some());
}
