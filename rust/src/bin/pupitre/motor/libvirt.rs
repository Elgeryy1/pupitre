//! Único contacto directo con la biblioteca C. Los punteros prestados no salen de aquí.
#![allow(unsafe_code)]
use super::{Aviso, Datos, Error};
use pupitre::limites::Valores;
use std::ffi::{CStr, CString, c_char, c_void};
use std::os::fd::{FromRawFd, OwnedFd};
use std::{
    ptr,
    sync::{Mutex, PoisonError, mpsc},
    time::Duration,
};
use virt::{connect::Connect, domain::Domain, error::Error as Fallo, stream::Stream, sys};

// La orden al agente está en otra biblioteca del mismo paquete que libvirt.
#[link(name = "virt-qemu")]
unsafe extern "C" {}
unsafe extern "C" {
    fn free(p: *mut c_void);
}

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

/// Guarda la memoria en un archivo y la máquina sale. El paquete `virt` no ofrece esta llamada.
pub fn guardar_memoria(d: &Domain, ruta: &str) -> Result<(), Error> {
    let ruta = CString::new(ruta)?;
    // El dominio y la ruta viven durante la llamada. C no guarda nada.
    unsafe {
        comprobar(sys::virDomainSaveFlags(
            d.as_ptr(),
            ruta.as_ptr(),
            ptr::null(),
            sys::VIR_DOMAIN_SAVE_RUNNING,
        ))?;
    }
    Ok(())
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
/// Hay versiones de libvirt que no aceptan un JSON con acentos («invalid utf-8 string»). Escapados significan lo mismo.
fn sin_acentos(json: &str) -> String {
    let mut res = String::with_capacity(json.len());
    for c in json.chars() {
        if c.is_ascii() {
            res.push(c);
        } else {
            for u in c.encode_utf16(&mut [0; 2]) {
                res.push_str(&format!("\\u{u:04x}"));
            }
        }
    }
    res
}

/// Orden al agente de dentro. La respuesta la escribe quien manda en la máquina: no es de fiar.
pub fn agente(d: &Domain, orden: &str, segundos: i32) -> Result<String, Error> {
    let orden = CString::new(sin_acentos(orden))?;
    // Libvirt devuelve una cadena nueva, que se copia y se suelta aquí.
    unsafe {
        let r = sys::virDomainQemuAgentCommand(d.as_ptr(), orden.as_ptr(), segundos, 0);
        if r.is_null() {
            return Err(Fallo::last_error().into());
        }
        let texto = CStr::from_ptr(r).to_string_lossy().into_owned();
        free(r.cast());
        Ok(texto)
    }
}
/// Orden al monitor de QEMU, como la escribiría una persona. Devuelve lo que sale en la pantalla.
pub fn monitor(d: &Domain, orden: &str) -> Result<String, Error> {
    let orden = CString::new(orden)?;
    let mut r = ptr::null_mut();
    // Libvirt devuelve una cadena nueva, que se copia y se suelta aquí.
    unsafe {
        comprobar(sys::virDomainQemuMonitorCommand(
            d.as_ptr(),
            orden.as_ptr(),
            &mut r,
            sys::VIR_DOMAIN_QEMU_MONITOR_COMMAND_HMP,
        ))?;
        if r.is_null() {
            return Ok(String::new());
        }
        let texto = CStr::from_ptr(r).to_string_lossy().into_owned();
        free(r.cast());
        Ok(texto)
    }
}
// En las cinco siguientes el dominio vive durante la llamada y C no guarda nada.
pub fn tope_agente(d: &Domain, segundos: i32) -> Result<(), Fallo> {
    unsafe {
        comprobar(sys::virDomainAgentSetResponseTimeout(
            d.as_ptr(),
            segundos,
            0,
        ))?
    };
    Ok(())
}
/// Cuántos sistemas de archivos ha congelado.
pub fn congelar(d: &Domain) -> Result<i32, Fallo> {
    unsafe { comprobar(sys::virDomainFSFreeze(d.as_ptr(), ptr::null_mut(), 0, 0)) }
}
pub fn descongelar(d: &Domain) -> Result<i32, Fallo> {
    unsafe { comprobar(sys::virDomainFSThaw(d.as_ptr(), ptr::null_mut(), 0, 0)) }
}
/// Copia sobre un disco que ya existe.
pub fn copiar(d: &Domain, xml: &str) -> Result<(), Error> {
    let xml = CString::new(xml)?;
    let modo = sys::VIR_DOMAIN_BACKUP_BEGIN_REUSE_EXTERNAL;
    unsafe {
        comprobar(sys::virDomainBackupBegin(
            d.as_ptr(),
            xml.as_ptr(),
            ptr::null(),
            modo,
        ))?
    };
    Ok(())
}
pub fn abortar(d: &Domain) -> Result<(), Fallo> {
    unsafe { comprobar(sys::virDomainAbortJob(d.as_ptr()))? };
    Ok(())
}
/// Tipo de la tarea en curso (0, ninguna), o de la última terminada, y si dice que salió bien.
/// La del paquete `virt` hace un `Vec` con un puntero nulo cuando no hay ninguna.
pub fn tarea(d: &Domain, terminada: bool) -> Result<(i32, bool), Fallo> {
    let (mut tipo, mut n, mut bien) = (0, 0, 0);
    let mut datos = ptr::null_mut();
    let modo = if terminada {
        sys::VIR_DOMAIN_JOB_STATS_COMPLETED
    } else {
        0
    };
    // Libvirt reserva los parámetros. Se consultan y se sueltan aquí.
    unsafe {
        comprobar(sys::virDomainGetJobStats(
            d.as_ptr(),
            &mut tipo,
            &mut datos,
            &mut n,
            modo,
        ))?;
        if !datos.is_null() {
            let k: *const c_char = c"success".as_ptr();
            if sys::virTypedParamsGetBoolean(datos, n, k, &mut bien) < 1 {
                bien = 0;
            }
            sys::virTypedParamsFree(datos, n);
        }
    }
    Ok((tipo, bien != 0))
}

/// Los reserva libvirt. Se sueltan siempre, también si no se llegan a mandar.
struct Parametros {
    datos: sys::virTypedParameterPtr,
    n: i32,
    caben: i32,
}
impl Drop for Parametros {
    fn drop(&mut self) {
        unsafe { sys::virTypedParamsFree(self.datos, self.n) }
    }
}
type Limitar = unsafe extern "C" fn(
    sys::virDomainPtr,
    *const c_char,
    sys::virTypedParameterPtr,
    i32,
    u32,
) -> i32;
/// El paquete `virt` no ofrece ninguna de las dos. Libvirt pide enteros de 32 bits para la red y de 64 para el disco.
fn limitar(d: &Domain, cual: &str, x: &Valores, f: Limitar, red: bool) -> Result<(), Error> {
    let cual = CString::new(cual)?;
    let mut p = Parametros {
        datos: ptr::null_mut(),
        n: 0,
        caben: 0,
    };
    for (k, &v) in x {
        let k = CString::new(k.as_str())?;
        // C copia el nombre y amplía la lista, que solo es de `p`.
        unsafe {
            comprobar(if red {
                let v = v.try_into()?;
                sys::virTypedParamsAddUInt(&mut p.datos, &mut p.n, &mut p.caben, k.as_ptr(), v)
            } else {
                sys::virTypedParamsAddULLong(&mut p.datos, &mut p.n, &mut p.caben, k.as_ptr(), v)
            })?
        };
    }
    // El dominio y la lista viven durante la llamada y C no guarda nada.
    unsafe {
        comprobar(f(
            d.as_ptr(),
            cual.as_ptr(),
            p.datos,
            p.n,
            sys::VIR_DOMAIN_AFFECT_LIVE,
        ))?
    };
    Ok(())
}
pub fn limitar_red(d: &Domain, mac: &str, x: &Valores) -> Result<(), Error> {
    limitar(d, mac, x, sys::virDomainSetInterfaceParameters, true)
}
pub fn limitar_disco(d: &Domain, disco: &str, x: &Valores) -> Result<(), Error> {
    limitar(d, disco, x, sys::virDomainSetBlockIoTune, false)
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

/// Lo que se hace con cada aviso. Libvirt lo llama desde el hilo que atiende los avisos.
pub type Buzon = Box<dyn Fn(Aviso) + Send + Sync>;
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
        let recibir = unsafe { &*dato.cast::<Buzon>() };
        recibir(Aviso {
            uuid: d.uuid_string()?,
            nombre: d.name()?,
            que: que as u32,
            detalle: detalle as u32,
        });
        Ok(())
    });
    if matches!(enviado, Ok(Ok(()))) { 0 } else { -1 }
}
unsafe extern "C" fn soltar(dato: *mut c_void) {
    // Es exactamente la caja cedida en escuchar.
    drop(unsafe { Box::from_raw(dato.cast::<Buzon>()) });
}
extern "C" fn despertar(_: i32, _: *mut c_void) {}

pub struct Escucha {
    _suscrita: Suscrita,
    reloj: i32,
    pub avisos: mpsc::Receiver<Aviso>,
}

pub fn preparar() -> Result<(), Fallo> {
    // Se instala una vez por proceso, antes de abrir la conexión.
    static HECHO: Mutex<bool> = Mutex::new(false);
    let mut hecho = HECHO.lock().unwrap_or_else(PoisonError::into_inner);
    if !*hecho {
        unsafe { comprobar(sys::virEventRegisterDefaultImpl())? };
        *hecho = true;
    }
    Ok(())
}
/// Un hilo por proceso atiende los avisos y los saludos. Sin él, una llamada a un libvirt colgado no volvería nunca.
fn girar() -> Result<(), Error> {
    static HILO: Mutex<bool> = Mutex::new(false);
    preparar()?;
    let mut hilo = HILO.lock().unwrap_or_else(PoisonError::into_inner);
    if !*hilo {
        std::thread::Builder::new()
            .name("libvirt".into())
            .spawn(|| {
                loop {
                    // Solo este hilo da vueltas; no se le pasa ningún dato.
                    if let Err(e) = unsafe { comprobar(sys::virEventRunDefaultImpl()) } {
                        eprintln!("Avisos de libvirt: {e}");
                        std::thread::sleep(Duration::from_secs(1));
                    }
                }
            })?;
        *hilo = true;
    }
    Ok(())
}
/// Cada cuántos segundos se comprueba que libvirt sigue ahí. Tras varios sin respuesta se corta y todo lo pendiente falla.
const SALUDO: i32 = 5;
pub fn conectar(uri: &str) -> Result<Connect, Error> {
    conectar_con(uri, 3)
}
/// Al mover un disco entero, un almacén lento puede tenerlo callado un buen rato.
pub const SALUDOS_LARGA: u32 = 24;
/// Abrirla no tiene límite: hay que llamar con plazo.
pub fn conectar_con(uri: &str, saludos: u32) -> Result<Connect, Error> {
    girar()?;
    virt::error::clear_error_callback();
    let c = Connect::open(Some(uri))?;
    match c.set_keep_alive(SALUDO, saludos) {
        // El controlador de pruebas vive en este proceso: no hay a quién saludar.
        Err(e) if e.code().to_raw() != sys::VIR_ERR_NO_SUPPORT => Err(e.into()),
        _ => Ok(c),
    }
}
/// Una conexión que recibe avisos. El registro guarda otra referencia a ella: si no se quita, cortada o no, no se cierra nunca.
pub struct Suscrita(Connect);
impl std::ops::Deref for Suscrita {
    type Target = Connect;
    fn deref(&self) -> &Connect {
        &self.0
    }
}
impl Drop for Suscrita {
    fn drop(&mut self) {
        // La conexión sigue viva hasta después de esto. Aunque esté cortada, el registro se quita aquí y libvirt suelta el buzón.
        unsafe { sys::virConnectDomainEventDeregister(self.0.as_ptr(), Some(aviso)) };
    }
}
/// Llama a `buzon` con cada aviso mientras dure lo que devuelve.
pub fn suscribir(c: &Connect, buzon: Buzon) -> Result<Suscrita, Fallo> {
    // Al registrarlo con éxito, el buzón pasa a ser de libvirt, que lo suelta al quitar el registro.
    unsafe {
        let dato = Box::into_raw(Box::new(buzon)).cast();
        if let Err(e) = comprobar(sys::virConnectDomainEventRegister(
            c.as_ptr(),
            Some(aviso),
            dato,
            Some(soltar),
        )) {
            soltar(dato);
            return Err(e);
        }
    }
    Ok(Suscrita(c.clone()))
}

pub fn escuchar(c: &Connect) -> Result<Escucha, Fallo> {
    let (tx, avisos) = mpsc::channel::<Aviso>();
    let buzon: Buzon = Box::new(move |a| drop(tx.send(a)));
    // El temporizador limita la espera incluso sin cambios.
    unsafe {
        let reloj = comprobar(sys::virEventAddTimeout(
            100,
            Some(despertar),
            ptr::null_mut(),
            None,
        ))?;
        match suscribir(c, buzon) {
            Ok(_suscrita) => Ok(Escucha {
                _suscrita,
                reloj,
                avisos,
            }),
            Err(e) => {
                sys::virEventRemoveTimeout(reloj);
                Err(e)
            }
        }
    }
}
#[cfg(test)]
pub fn simular_aviso(d: &Domain) -> Result<Aviso, Error> {
    let (tx, rx) = mpsc::channel::<Aviso>();
    // El callback recibe un dominio real del controlador de prueba y un buzón
    // válido hasta su retorno. No se ordena apagar nada.
    unsafe {
        let buzon: Buzon = Box::new(move |a| drop(tx.send(a)));
        let dato = ptr::from_ref(&buzon).cast_mut().cast();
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

impl Escucha {
    pub fn esperar(&self) -> Result<(), Fallo> {
        // Solo se ejecuta en el hilo de la orden motor.
        unsafe {
            comprobar(sys::virEventRunDefaultImpl())?;
        }
        Ok(())
    }
}
impl Drop for Escucha {
    fn drop(&mut self) {
        // El reloj no lleva ningún dato.
        unsafe { sys::virEventRemoveTimeout(self.reloj) };
    }
}

#[cfg(test)]
#[test]
fn los_acentos_llegan_escapados() {
    let v = serde_json::json!({"arg":["apagará «hoy»", "\u{1f600}\n\"\\"]});
    let s = sin_acentos(&v.to_string());
    assert!(s.is_ascii());
    assert_eq!(serde_json::from_str::<serde_json::Value>(&s).unwrap(), v);
}
