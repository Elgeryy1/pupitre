//! Una llamada que no vuelve no puede agotar los hilos del servidor.
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
    mpsc,
};
use std::time::Duration;

#[derive(Debug)]
pub enum Error {
    Problema(String, u16),
    Hilo(std::io::Error),
}

pub struct Plazo {
    texto: String,
    ocupado: Arc<AtomicBool>,
}

impl Plazo {
    pub fn nuevo(texto: impl Into<String>) -> Self {
        Self {
            texto: texto.into(),
            ocupado: Arc::default(),
        }
    }

    pub fn llamar<T: Send + 'static>(
        &self,
        f: impl FnOnce() -> T + Send + 'static,
    ) -> Result<T, Error> {
        self.esperar(Duration::from_secs(15), f)
    }

    pub fn esperar<T: Send + 'static>(
        &self,
        plazo: Duration,
        f: impl FnOnce() -> T + Send + 'static,
    ) -> Result<T, Error> {
        let agotado = || Error::Problema(self.texto.clone(), 504);
        if self.ocupado.swap(true, Ordering::AcqRel) {
            return Err(agotado());
        }
        let ocupado = self.ocupado.clone();
        let (enviar, recibir) = mpsc::channel();
        let hilo = std::thread::Builder::new()
            .name("con plazo".into())
            .spawn(move || {
                let resultado = std::panic::catch_unwind(std::panic::AssertUnwindSafe(f));
                ocupado.store(false, Ordering::Release);
                let _ = enviar.send(resultado);
            });
        if let Err(e) = hilo {
            self.ocupado.store(false, Ordering::Release);
            return Err(Error::Hilo(e));
        }
        match recibir.recv_timeout(plazo) {
            Ok(Ok(valor)) => Ok(valor),
            Ok(Err(e)) => std::panic::resume_unwind(e),
            Err(_) => Err(agotado()),
        }
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use std::time::Instant;

    #[test]
    fn carpeta_colgada() -> Result<(), Error> {
        let p = Plazo::nuevo("no contesta");
        assert_eq!(p.llamar(|| 7)?, 7);
        assert_eq!(p.llamar(|| Err::<(), _>("error"))?, Err("error"));
        let (suelta, espera) = mpsc::channel();
        let r = p.esperar(Duration::from_millis(50), move || espera.recv());
        assert!(matches!(r,Err(Error::Problema(t,504)) if t=="no contesta"));
        let antes = Instant::now();
        let r = p.esperar(Duration::from_secs(5), || panic!("Se creó otro hilo"));
        assert!(matches!(r, Err(Error::Problema(_, 504))));
        assert!(antes.elapsed() < Duration::from_secs(1));
        suelta.send(()).unwrap();
        while p.ocupado.load(Ordering::Acquire) {
            assert!(antes.elapsed() < Duration::from_secs(3));
            std::thread::yield_now();
        }
        assert_eq!(p.llamar(|| 8)?, 8);
        Ok(())
    }

    #[test]
    fn al_fallar_se_libera() {
        let p = Plazo::nuevo("no contesta");
        let fallo = std::panic::catch_unwind(|| p.llamar(|| panic!("fallo de prueba")));
        assert!(fallo.is_err());
        assert!(matches!(p.llamar(|| 9), Ok(9)));
    }
}
