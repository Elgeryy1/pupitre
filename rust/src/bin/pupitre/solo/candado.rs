//! Cuánto se espera y cuánto se retiene el estado, por cada sitio que lo pide.
//! Solo mide si `VDI_PRUEBA_CANDADO` dice en qué archivo dejarlo: lo lee la prueba de carga.
use serde_json::json;
use std::{
    collections::HashMap,
    panic::Location,
    path::PathBuf,
    sync::{LazyLock, Mutex},
    time::{Duration, Instant},
};

#[derive(Default)]
struct Sitio {
    veces: u32,
    dentro: Duration,
    maximo: Duration,
    espera: Duration,
    espera_maxima: Duration,
}
struct Cuentas {
    escrito: Instant,
    sitios: HashMap<String, Sitio>,
}
static ARCHIVO: LazyLock<Option<PathBuf>> =
    LazyLock::new(|| std::env::var_os("VDI_PRUEBA_CANDADO").map(PathBuf::from));
static CUENTAS: LazyLock<Mutex<Cuentas>> = LazyLock::new(|| {
    Mutex::new(Cuentas {
        escrito: Instant::now(),
        sitios: HashMap::new(),
    })
});

/// Empieza al pedir el estado y acaba al soltarlo.
pub(super) struct Medida(Option<(&'static Location<'static>, Instant, Instant)>);
impl Medida {
    #[track_caller]
    pub(super) fn pedir() -> Self {
        let ahora = Instant::now();
        Self(
            ARCHIVO
                .is_some()
                .then(|| (Location::caller(), ahora, ahora)),
        )
    }
    pub(super) fn cogido(mut self) -> Self {
        if let Some(x) = &mut self.0 {
            x.2 = Instant::now();
        }
        self
    }
}
impl Drop for Medida {
    fn drop(&mut self) {
        let Some((donde, pedido, cogido)) = self.0 else {
            return;
        };
        let (espera, dentro) = (cogido - pedido, cogido.elapsed());
        let Ok(mut c) = CUENTAS.lock() else { return };
        let s = c
            .sitios
            .entry(format!("{}:{}", donde.file(), donde.line()))
            .or_default();
        s.veces += 1;
        s.dentro += dentro;
        s.maximo = s.maximo.max(dentro);
        s.espera += espera;
        s.espera_maxima = s.espera_maxima.max(espera);
        if c.escrito.elapsed() > Duration::from_millis(500)
            && let Some(ruta) = &*ARCHIVO
        {
            c.escrito = Instant::now();
            let ms = |d: Duration| d.as_secs_f64() * 1000.;
            let l: serde_json::Map<_, _> = c.sitios.iter().map(|(k, s)| (k.clone(), json!({"veces":s.veces,
                "dentro":ms(s.dentro),"maximo":ms(s.maximo),"espera":ms(s.espera),"espera_maxima":ms(s.espera_maxima)}))).collect();
            let _ = std::fs::write(ruta, serde_json::Value::Object(l).to_string());
        }
    }
}
