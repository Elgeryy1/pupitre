//! Por dónde se entra en una máquina: sus pantallas, por descriptor, y sus puertos, por un `hostfwd` de QEMU que solo escucha en
//! 127.0.0.1 y dura lo que el [`Paso`]. Es la tarjeta «rdp», con `restrict=on`: por ella se entra, pero desde dentro no se sale.
use super::{
    almacen::cerrar,
    maquinas::{Consumo, Maquinas, Res, aparatos, codigo},
};
use pupitre::tunel::Paso;
use std::{
    collections::{BTreeMap, BTreeSet},
    net::TcpListener,
    os::fd::OwnedFd,
    sync::{Mutex, mpsc},
    thread,
    time::{Duration, Instant},
};
use virt::sys;
use xmltree::Element;

/// Por qué no se puede entrar.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Falta {
    Apagado,
    /// Se encendió sin esa pantalla o sin esa tarjeta, o no deja abrir el puerto.
    Aparato,
}
impl Falta {
    pub fn texto(self) -> &'static str {
        match self {
            Self::Apagado => "El escritorio está apagado.",
            Self::Aparato => "Para el escritorio y vuelve a iniciarlo para poder abrirlo así.",
        }
    }
}
type Entrada<T> = Res<Result<T, Falta>>;

/// Un QEMU colgado no contesta nunca. Un programa SPICE abre muchos canales a la vez: caben varias llamadas por máquina.
const A_LA_VEZ: usize = 16;
const COLGADO: &str = "El escritorio no contesta. Espera un momento.";

pub(super) struct Pasos {
    dentro: Mutex<Dentro>,
    pub limite: Mutex<Duration>,
}
#[derive(Default)]
struct Dentro {
    llamadas: BTreeMap<String, usize>,
    /// Los que usa alguien. Se apuntan antes de abrirlos.
    vivos: BTreeSet<(String, u16)>,
    /// Máquinas donde ha podido quedar alguno sin dueño.
    sobran: BTreeSet<String>,
    /// Ya se sabe qué máquinas había al arrancar, que pueden tener los del portal anterior.
    mirado: bool,
}
impl Default for Pasos {
    fn default() -> Self {
        Self {
            dentro: Mutex::default(),
            limite: Mutex::new(Duration::from_secs(15)),
        }
    }
}

/// Los puertos de 127.0.0.1 que llevan a la tarjeta «rdp», según `info usernet`.
fn abiertos(texto: &str) -> Vec<u16> {
    let (mut suya, mut res) = (false, vec![]);
    for l in texto.lines() {
        let x: Vec<_> = l.split_whitespace().collect();
        if l.ends_with("):") {
            suya = l.ends_with("(rdp):");
        } else if let ["TCP[HOST_FORWARD]", _, "127.0.0.1", p, ..] = x[..]
            && suya
        {
            res.extend(p.parse::<u16>());
        }
    }
    res
}
/// Se ha parado mientras se le hablaba.
fn parada(e: &super::Error) -> bool {
    let c = codigo(e);
    matches!(
        c,
        Some(sys::VIR_ERR_NO_DOMAIN | sys::VIR_ERR_OPERATION_INVALID)
    )
}
fn o_apagado<T>(r: Entrada<T>) -> Entrada<T> {
    match r {
        Err(e) if parada(&e) => Ok(Err(Falta::Apagado)),
        r => r,
    }
}

impl Maquinas {
    /// En otro hilo y con plazo. Lo que llegue tarde se suelta, y con ello se cierra.
    pub(super) fn con_plazo<T: Send + 'static>(
        &self,
        uuid: &str,
        f: impl FnOnce(&Self, &str) -> Res<T> + Send + 'static,
    ) -> Res<T> {
        {
            let mut d = cerrar(&self.pasos.dentro);
            let n = d.llamadas.entry(uuid.into()).or_default();
            if *n >= A_LA_VEZ {
                return Err(COLGADO.into());
            }
            *n += 1;
        }
        /// Libera el sitio también si no se llega a crear el hilo.
        struct Sitio(Maquinas, String);
        impl Drop for Sitio {
            fn drop(&mut self) {
                let mut d = cerrar(&self.0.pasos.dentro);
                if let Some(n) = d.llamadas.get_mut(&self.1) {
                    *n -= 1;
                    if *n == 0 {
                        d.llamadas.remove(&self.1);
                    }
                }
            }
        }
        let (sitio, (envia, recibe)) = (Sitio(self.clone(), uuid.into()), mpsc::channel());
        thread::Builder::new().spawn(move || {
            let r = f(&sitio.0, &sitio.1);
            drop(sitio);
            let _ = envia.send(r);
        })?;
        let limite = *cerrar(&self.pasos.limite);
        recibe.recv_timeout(limite).unwrap_or(Err(COLGADO.into()))
    }

    /// La pantalla de ese tipo («vnc» o «spice»), sin contraseña. Sin tipo, la primera, que es la del navegador.
    pub fn grafico(&self, uuid: &str, tipo: Option<&'static str>) -> Entrada<OwnedFd> {
        o_apagado(self.con_plazo(uuid, move |m, uuid| {
            let Some(d) = m.propia(uuid)? else {
                return Ok(Err(Falta::Apagado));
            };
            let mut indice = 0;
            if let Some(tipo) = tipo {
                let raiz = Element::parse(d.xml()?.as_bytes())?;
                let suya = |x: &Element| x.attributes.get("type").is_some_and(|t| t == tipo);
                let Some(n) = aparatos(&raiz, "graphics").position(suya) else {
                    return Ok(Err(Falta::Aparato));
                };
                indice = n.try_into()?;
            }
            Ok(Ok(d.pantalla(indice)?))
        }))
    }

    /// Cuánto gasta la máquina, o nada si está apagada.
    pub fn consumo(&self, uuid: &str) -> Res<Option<Consumo>> {
        self.con_plazo(uuid, |m, uuid| match m.propia(uuid)? {
            Some(d) => d.consumo(),
            None => Ok(None),
        })
    }

    /// Un puerto de 127.0.0.1 que lleva a ese puerto de la máquina. Se quita al soltarlo; lo ya conectado sigue.
    pub fn paso(&self, uuid: &str, dentro: u16) -> Entrada<Paso> {
        o_apagado(self.con_plazo(uuid, move |m, uuid| m.abrir_paso(uuid, dentro)))
    }
    fn abrir_paso(&self, uuid: &str, dentro: u16) -> Entrada<Paso> {
        let Some(d) = self.propia(uuid)? else {
            return Ok(Err(Falta::Apagado));
        };
        for _ in 0..3 {
            let puerto = TcpListener::bind(("127.0.0.1", 0))?.local_addr()?.port();
            let clave = (uuid.to_owned(), puerto);
            if !cerrar(&self.pasos.dentro).vivos.insert(clave.clone()) {
                continue;
            }
            let r = d.monitor(&format!("hostfwd_add rdp tcp:127.0.0.1:{puerto}-:{dentro}"));
            if r.as_ref().is_ok_and(|s| s.trim().is_empty()) {
                let m = self.clone();
                return Ok(Ok(Paso::nuevo(puerto, move || m.quitar_paso(clave))));
            }
            let mut l = cerrar(&self.pasos.dentro);
            l.vivos.remove(&clave);
            match r {
                // Otro programa ha cogido el puerto entre mirarlo y usarlo.
                Ok(s) if s.contains("could not set up") => {}
                Ok(_) => break,
                Err(e) => {
                    // No se sabe si ha llegado a abrirse.
                    l.sobran.insert(uuid.into());
                    return Err(e);
                }
            }
        }
        Ok(Err(Falta::Aparato))
    }
    /// Para quien va a salir en cuanto los suelte, como la orden de un nodo.
    pub fn esperar_pasos(&self) {
        let fin = Instant::now() + Duration::from_secs(5);
        while !cerrar(&self.pasos.dentro).vivos.is_empty() && Instant::now() < fin {
            thread::sleep(Duration::from_millis(10));
        }
    }
    /// Quien lo suelta no espera. Si no se puede quitar, lo hará el repaso.
    fn quitar_paso(&self, clave: (String, u16)) {
        let (m, suya) = (self.clone(), clave.clone());
        let hilo = thread::Builder::new().spawn(move || {
            let puerto = suya.1;
            let quitar = move |m: &Self, uuid: &str| match m.propia(uuid)? {
                Some(d) => d.monitor(&orden_de_quitar(puerto)).map(drop),
                None => Ok(()),
            };
            let mal = m.con_plazo(&suya.0, quitar).is_err_and(|e| !parada(&e));
            m.olvidar_paso(suya, mal);
        });
        if hilo.is_err() {
            self.olvidar_paso(clave, true);
        }
    }
    fn olvidar_paso(&self, clave: (String, u16), sobra: bool) {
        let mut d = cerrar(&self.pasos.dentro);
        d.vivos.remove(&clave);
        if sobra {
            d.sobran.insert(clave.0);
        }
    }
    /// Cierra los que no son de nadie: los que no se pudieron quitar y, la primera vez, los que dejó el portal anterior al caer.
    pub fn repasar_pasos(&self) -> Res<()> {
        if !cerrar(&self.pasos.dentro).mirado {
            let mut l = vec![];
            for d in self.c()?.lista(false)? {
                match d.nombre().and_then(|n| Ok((n, d.uuid()?))) {
                    Ok((n, u)) if self.nuestro(&n) => l.push(u),
                    Err(e) if !parada(&e) => return Err(e),
                    _ => {}
                }
            }
            let mut d = cerrar(&self.pasos.dentro);
            d.sobran.extend(l);
            d.mirado = true;
        }
        let sobran = std::mem::take(&mut cerrar(&self.pasos.dentro).sobran);
        let mut fallo = None;
        for u in sobran {
            match self.con_plazo(&u, Self::limpiar_pasos) {
                Err(e) if !parada(&e) && codigo(&e) != Some(sys::VIR_ERR_NO_SUPPORT) => {
                    cerrar(&self.pasos.dentro).sobran.insert(u);
                    fallo = Some(e);
                }
                _ => {}
            }
        }
        fallo.map_or(Ok(()), Err)
    }
    fn limpiar_pasos(&self, uuid: &str) -> Res<()> {
        let Some(d) = self.propia(uuid)? else {
            return Ok(());
        };
        for p in abiertos(&d.monitor("info usernet")?) {
            if !cerrar(&self.pasos.dentro).vivos.contains(&(uuid.into(), p)) {
                d.monitor(&orden_de_quitar(p))?;
            }
        }
        Ok(())
    }
}
fn orden_de_quitar(puerto: u16) -> String {
    format!("hostfwd_remove rdp tcp:127.0.0.1:{puerto}")
}
