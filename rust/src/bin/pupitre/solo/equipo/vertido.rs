//! Por dónde entra el contenido de un medio. Con el motor real es una sola transferencia, siempre con la base suelta: nada cuenta como
//! guardado hasta que `cerrar` vuelve bien. Quien escribe espera a cada trozo antes de leer el siguiente.
use super::*;
use crate::motor::real::{Kvm, Volcado};
use central::Obra;
use faenas::Reserva;
use std::sync::Arc;

pub(in crate::solo) const JUNTO: usize = 1 << 20;

/// El orden importa: el archivo se suelta antes que su reserva, y hasta entonces no se borra.
pub(in crate::solo) struct Abierto {
    v: Volcado,
    _reserva: Reserva,
}
impl Abierto {
    /// Con `nuevo`, el archivo empieza a cero y con ese tamaño.
    pub fn abrir(
        portal: &PortalSolo,
        (mut k, reserva): (Kvm, Reserva),
        volumen: &str,
        (desde, largo): (i64, i64),
        nuevo: Option<i64>,
    ) -> Result<Self, Error> {
        if let Some(tam) = nuevo {
            let obra = Obra::Medio(volumen.into(), tam);
            portal.aplicar(&mut k, &obra, Duration::ZERO)?;
        }
        Ok(Self {
            v: k.volcar(volumen, desde, largo)?,
            _reserva: reserva,
        })
    }
    pub fn escribir(&mut self, dato: Vec<u8>) -> Result<(), Error> {
        self.v.escribir(dato)
    }
    pub fn cerrar(self) -> Result<(), Error> {
        self.v.cerrar()
    }
}

/// Aparta un archivo. Con el estado cogido, para que no se borre entre medias.
pub(in crate::solo) fn apartar(e: &Estado, volumen: &str) -> Option<(Kvm, Reserva)> {
    let r = e.motor.real()?;
    Some((r.kvm.clone(), Reserva::nueva(r, volumen)))
}

pub(super) struct Vertido {
    portal: Arc<PortalSolo>,
    volumen: String,
    por: i64,
    /// El motor simulado escribe con el estado cogido.
    real: Option<Abierto>,
}
impl Vertido {
    pub async fn abrir(
        portal: &Arc<PortalSolo>,
        volumen: &str,
        parte: (i64, i64),
        nuevo: Option<i64>,
        aparte: Option<(Kvm, Reserva)>,
    ) -> Result<Self, Error> {
        let mut real = None;
        if let Some(x) = aparte {
            let (p, v) = (portal.clone(), volumen.to_owned());
            let abrir = move || Abierto::abrir(&p, x, &v, parte, nuevo);
            real = Some(tokio::task::spawn_blocking(abrir).await??);
        }
        Ok(Self {
            portal: portal.clone(),
            volumen: volumen.into(),
            por: parte.0,
            real,
        })
    }
    /// Por dónde va.
    pub fn por(&self) -> i64 {
        self.por
    }
    /// Si falla no se puede seguir: hay que soltarlo.
    pub async fn escribir(&mut self, dato: Vec<u8>) -> Result<(), Error> {
        let (p, volumen, desde) = (self.portal.clone(), self.volumen.clone(), self.por);
        let (n, real) = (dato.len() as i64, self.real.take());
        let hacer = move || match real {
            Some(mut x) => x.escribir(dato).map(|()| Some(x)),
            None => {
                p.estado()?.motor.escribir(&volumen, desde, &dato)?;
                Ok(None)
            }
        };
        self.real = tokio::task::spawn_blocking(hacer).await??;
        self.por += n;
        Ok(())
    }
    pub async fn cerrar(mut self) -> Result<(), Error> {
        if let Some(x) = self.real.take() {
            tokio::task::spawn_blocking(move || x.cerrar()).await??;
        }
        Ok(())
    }
}
impl Drop for Vertido {
    fn drop(&mut self) {
        if let Some(x) = self.real.take() {
            std::thread::spawn(move || drop(x)); // abortar habla con libvirt
        }
    }
}

pub(super) async fn leer(
    p: &Arc<PortalSolo>,
    volumen: &str,
    desde: i64,
    largo: i64,
) -> Result<Vec<u8>, Error> {
    let (p, v) = (p.clone(), volumen.to_owned());
    tokio::task::spawn_blocking(move || {
        let e = p.estado()?;
        let Some(k) = e.motor.real().map(|r| r.kvm.clone()) else {
            return e.motor.leer(&v, desde, largo);
        };
        drop(e);
        k.leer(&v, desde, largo)
    })
    .await?
}
