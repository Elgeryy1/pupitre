//! Único contacto directo con la biblioteca C. Los punteros prestados no salen de aquí.
#![allow(unsafe_code)]
use super::{Aviso, Datos, Error};
use std::ffi::{CStr, c_void};
use std::os::fd::{FromRawFd, OwnedFd};
use std::{ptr, sync::mpsc};
use virt::{connect::Connect, domain::Domain, error::Error as Fallo, stream::Stream, sys};

fn comprobar(n: i32) -> Result<i32, Fallo> {
    if n < 0 {
        Err(Fallo::last_error())
    } else {
        Ok(n)
    }
}

pub fn estado(d: &Domain) -> Result<(u32, u32), Fallo> {
    let (mut estado, mut motivo) = (0, 0);
    // El dominio vive durante la llamada. C rellena dos enteros.
    unsafe {
        comprobar(sys::virDomainGetState(
            d.as_ptr(),
            &mut estado,
            &mut motivo,
            0,
        ))?;
    }
    Ok((estado as u32, motivo as u32))
}

pub fn pantalla(d: &Domain, indice: u32) -> Result<OwnedFd, Error> {
    let fd = d.open_graphics_fd(indice, sys::VIR_DOMAIN_OPEN_GRAPHICS_SKIPAUTH)?;
    // Libvirt entrega un descriptor nuevo. Solo OwnedFd lo cierra.
    Ok(unsafe { OwnedFd::from_raw_fd(fd.try_into()?) })
}

/// Avanza sin mandar los ceros. El paquete `virt` no ofrece esta llamada.
pub fn hueco(s: &Stream, largo: i64) -> Result<(), Fallo> {
    // El flujo vive durante la llamada y C no guarda nada.
    unsafe { comprobar(sys::virStreamSendHole(s.as_ptr(), largo, 0))? };
    Ok(())
}

// El callback y las estadísticas prestan el dominio. Tomamos una referencia
// independiente que Domain soltará al salir, también si alguna consulta falla.
unsafe fn prestado(d: sys::virDomainPtr) -> Result<Domain, Fallo> {
    unsafe {
        comprobar(sys::virDomainRef(d))?;
        Ok(Domain::from_ptr(d))
    }
}

struct Lista(*mut sys::virDomainStatsRecordPtr);
impl Drop for Lista {
    fn drop(&mut self) {
        // Libvirt libera registros, parámetros y referencias de una vez.
        unsafe { sys::virDomainStatsRecordListFree(self.0) }
    }
}

pub fn uso(c: &Connect) -> Result<Vec<Datos>, Fallo> {
    let mut registros = ptr::null_mut();
    let mut salida = Vec::new();
    // Libvirt devuelve n registros no nulos, válidos hasta soltar la lista.
    unsafe {
        let n = comprobar(sys::virConnectGetAllDomainStats(
            c.as_ptr(),
            sys::VIR_DOMAIN_STATS_CPU_TOTAL | sys::VIR_DOMAIN_STATS_BALLOON,
            &mut registros,
            sys::VIR_CONNECT_GET_ALL_DOMAINS_STATS_ACTIVE,
        ))?;
        let lista = Lista(registros);
        for i in 0..n as usize {
            let r = &**lista.0.add(i);
            let d = prestado(r.dom)?;
            let leer = |clave: &CStr| -> Result<u64, Fallo> {
                let mut valor = 0;
                comprobar(sys::virTypedParamsGetULLong(
                    r.params,
                    r.nparams,
                    clave.as_ptr(),
                    &mut valor,
                ))?;
                Ok(valor)
            };
            salida.push(Datos {
                uuid: d.uuid_string()?,
                nombre: d.name()?,
                gasto: leer(c"cpu.time")?,
                real: leer(c"balloon.rss")? / 1024,
                ram: leer(c"balloon.current")? / 1024,
            });
        }
    }
    Ok(salida)
}

type Buzon = mpsc::Sender<Aviso>;
unsafe extern "C" fn aviso(
    _: sys::virConnectPtr,
    d: sys::virDomainPtr,
    que: i32,
    detalle: i32,
    dato: *mut c_void,
) -> i32 {
    // Ni un pánico ni un objeto de libvirt deben cruzar de vuelta a C.
    let enviado = std::panic::catch_unwind(|| -> Result<(), Error> {
        let d = unsafe { prestado(d)? };
        // El buzón sigue registrado hasta que la biblioteca llama a soltar.
        let tx = unsafe { &*dato.cast::<Buzon>() };
        tx.send(Aviso {
            uuid: d.uuid_string()?,
            nombre: d.name()?,
            que: que as u32,
            detalle: detalle as u32,
        })?;
        Ok(())
    });
    if matches!(enviado, Ok(Ok(()))) { 0 } else { -1 }
}
unsafe extern "C" fn soltar(dato: *mut c_void) {
    // Es exactamente la caja cedida en escuchar.
    drop(unsafe { Box::from_raw(dato.cast::<Buzon>()) });
}
extern "C" fn despertar(_: i32, _: *mut c_void) {}

pub struct Escucha<'a> {
    c: &'a Connect,
    reloj: i32,
    pub avisos: mpsc::Receiver<Aviso>,
}

pub fn preparar() -> Result<(), Fallo> {
    // Se instala una vez por proceso, antes de abrir la conexión.
    unsafe {
        comprobar(sys::virEventRegisterDefaultImpl())?;
    }
    Ok(())
}

pub fn escuchar(c: &Connect) -> Result<Escucha<'_>, Fallo> {
    let (tx, avisos) = mpsc::channel::<Aviso>();
    // El temporizador limita la espera incluso sin cambios. Al registrar
    // con éxito el buzón pasa a ser propiedad de libvirt.
    unsafe {
        let reloj = comprobar(sys::virEventAddTimeout(
            100,
            Some(despertar),
            ptr::null_mut(),
            None,
        ))?;
        let dato = Box::into_raw(Box::new(tx)).cast();
        if let Err(e) = comprobar(sys::virConnectDomainEventRegister(
            c.as_ptr(),
            Some(aviso),
            dato,
            Some(soltar),
        )) {
            soltar(dato);
            sys::virEventRemoveTimeout(reloj);
            return Err(e);
        }
        Ok(Escucha { c, reloj, avisos })
    }
}
#[cfg(test)]
pub fn simular_aviso(d: &Domain) -> Result<Aviso, Error> {
    let (tx, rx) = mpsc::channel::<Aviso>();
    // El callback recibe un dominio real del controlador de prueba y un buzón
    // válido hasta su retorno. No se ordena apagar nada.
    unsafe {
        let dato = ptr::from_ref(&tx).cast_mut().cast();
        comprobar(aviso(
            ptr::null_mut(),
            d.as_ptr(),
            sys::VIR_DOMAIN_EVENT_STOPPED as i32,
            0,
            dato,
        ))?;
    }
    Ok(rx.try_recv()?)
}

impl Escucha<'_> {
    pub fn esperar(&self) -> Result<(), Fallo> {
        // Solo se ejecuta en el hilo de la orden motor.
        unsafe {
            comprobar(sys::virEventRunDefaultImpl())?;
        }
        Ok(())
    }
}
impl Drop for Escucha<'_> {
    fn drop(&mut self) {
        // La conexión sigue viva mientras exista Escucha.
        unsafe {
            sys::virConnectDomainEventDeregister(self.c.as_ptr(), Some(aviso));
            sys::virEventRemoveTimeout(self.reloj);
        }
    }
}
