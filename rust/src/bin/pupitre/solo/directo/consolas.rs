//! Las pantallas abiertas: de quién son, si su teclado llega a la máquina y lo que queda apuntado al abrirlas y al cerrarlas.
use super::*;
use pupitre::spice::Control;
use std::sync::atomic::{AtomicU32, Ordering};

/// Cuántas pantallas, o cuántos sonidos, caben a la vez en un escritorio.
pub(super) const TOPE: usize = 6;

/// Lo que se le deja hacer ahora. Quien lleva la conexión lo aplica en cuanto cambia.
#[derive(Clone, Copy, PartialEq)]
pub(super) struct Deja {
    pub manda: bool,
    pub comparte: bool,
}

pub(super) struct Consola {
    pub escritorio: String,
    pub persona: i64,
    pub nombre: String,
    pub dueno: i64,
    /// La abre su dueño, o alguien con su enlace directo.
    pub propia: bool,
    pub suplente: bool,
    pub enlace: bool,
    /// Entra de copiloto: solo pantalla, teclado y ratón.
    pub invitado: bool,
    /// Con qué se abre, tal como lo nombran los límites de un examen.
    pub visor: &'static str,
    pub deja: watch::Sender<Deja>,
    /// Por dónde va el ratón de quien manda.
    pub raton: AtomicU32,
    /// Con un programa, lo lleva su canal de teclado y ratón.
    pub control: Option<Arc<Control>>,
    /// Su fila de asistencia.
    pub conexion: Option<i64>,
}
impl Consola {
    fn puntero(&self) -> (u32, u32) {
        if let Some(c) = &self.control {
            return c.posicion();
        }
        let n = self.raton.load(Ordering::Relaxed);
        (n >> 16, n & 0xffff)
    }
    pub fn mover(&self, x: u16, y: u16) {
        self.raton
            .store(u32::from(x) << 16 | u32::from(y), Ordering::Relaxed);
    }
}

/// Las mismas en todas las copias del aula.
#[derive(Default)]
pub(super) struct Abiertas {
    consolas: Mutex<Vec<Arc<Consola>>>,
    /// Los escritorios que alguien está oyendo.
    oyentes: Mutex<Vec<String>>,
}
type Lista<'a, T> = std::sync::MutexGuard<'a, Vec<T>>;
fn ver<T>(l: &Mutex<Vec<T>>) -> Result<Lista<'_, T>, Error> {
    Ok(l.lock().map_err(|_| "Fallo al mirar quién está.")?)
}
impl Abiertas {
    pub fn lista(&self) -> Result<Lista<'_, Arc<Consola>>, Error> {
        ver(&self.consolas)
    }
    pub fn cuantas(&self, id: &str) -> Result<usize, Error> {
        Ok(self.lista()?.iter().filter(|c| c.escritorio == id).count())
    }
    pub fn tiene(&self, id: &str, persona: i64) -> Result<bool, Error> {
        let l = self.lista()?;
        Ok(l.iter().any(|c| c.escritorio == id && c.persona == persona))
    }
    /// La imagen de la máquina no trae el puntero: se saca de lo que mueve quien manda en ella.
    pub fn puntero(&self, id: &str) -> Option<(u32, u32)> {
        let l = self.lista().ok()?;
        l.iter()
            .filter(|c| c.escritorio == id && c.deja.borrow().manda)
            .map(|c| c.puntero())
            .find(|p| *p != (0, 0))
    }
}

/// Mientras exista, cuenta como que alguien oye ese escritorio.
pub(super) struct Oyente(Arc<Abiertas>, String);
impl Oyente {
    /// Nada si ya no caben más.
    pub fn nuevo(abiertas: &Arc<Abiertas>, id: &str) -> Result<Option<Self>, Error> {
        let mut l = ver(&abiertas.oyentes)?;
        if l.iter().filter(|x| *x == id).count() >= TOPE {
            return Ok(None);
        }
        l.push(id.into());
        Ok(Some(Self(abiertas.clone(), id.into())))
    }
}
impl Drop for Oyente {
    fn drop(&mut self) {
        if let Ok(mut l) = self.0.oyentes.lock()
            && let Some(i) = l.iter().position(|x| *x == self.1)
        {
            l.swap_remove(i);
        }
    }
}

/// Mientras exista, la pantalla está abierta. Al soltarla queda apuntado que se ha cerrado.
pub(in crate::solo) struct Sitio {
    portal: Arc<PortalSolo>,
    pub(super) consola: Arc<Consola>,
}
impl Sitio {
    pub(super) fn nuevo(
        portal: &Arc<PortalSolo>,
        aula: &Aula,
        consola: Consola,
    ) -> Result<Self, Error> {
        let consola = Arc::new(consola);
        aula.abiertas.lista()?.push(consola.clone());
        aula.cambio();
        Ok(Self {
            portal: portal.clone(),
            consola,
        })
    }
}
impl Sitio {
    /// Quien entra por SSH o con escritorio remoto: cuenta como una pantalla más. Nada si ya no caben.
    pub(in crate::solo) fn sin_pantalla(
        portal: &Arc<PortalSolo>,
        c: &Contexto<'_>,
        id: &str,
        dueno: i64,
        (que, visor): (&str, &'static str),
    ) -> Result<Option<Self>, Error> {
        if c.aula.mirando(id)? >= TOPE {
            return Ok(None);
        }
        let propia = c.persona.id == dueno;
        let consola = Consola {
            escritorio: id.into(),
            persona: c.persona.id,
            nombre: nombre(c.bd, c.persona.id)?,
            dueno,
            propia,
            suplente: false,
            enlace: false,
            invitado: false,
            visor,
            // Si deja de mandar, se le corta.
            deja: watch::channel(Deja {
                manda: true,
                comparte: false,
            })
            .0,
            raton: AtomicU32::new(0),
            control: None,
            conexion: apuntar(c, id, que, (propia, false, false))?,
        };
        Self::nuevo(portal, c.aula, consola).map(Some)
    }
}
impl Drop for Sitio {
    fn drop(&mut self) {
        let (portal, consola) = (self.portal.clone(), self.consola.clone());
        // Si el portal se está cerrando, ya no hay a quién pedírselo.
        if let Ok(h) = tokio::runtime::Handle::try_current() {
            h.spawn_blocking(move || {
                if cerrar(&portal, &consola).is_err() {
                    eprintln!("No se ha podido apuntar el cierre de una pantalla.");
                }
            });
        }
    }
}

/// Lo que se apunta al abrir. Devuelve la fila de asistencia: con un enlace directo no se sabe quién es.
pub(super) fn apuntar(
    c: &Contexto<'_>,
    id: &str,
    que: &str,
    (propia, suplente, enlace): (bool, bool, bool),
) -> Result<Option<i64>, Error> {
    let (bd, yo) = (c.bd, c.persona.id);
    if propia {
        bd.execute(
            "UPDATE escritorios SET visto=? WHERE id=?",
            params![c.ahora, id],
        )?;
    }
    if enlace {
        visores::sin_cuenta(bd, c.ahora, que)?;
    } else if !propia {
        bd.execute(
            "INSERT INTO registro(cuando,quien,que,persona,rol,categoria,llave) SELECT ?1,p.usuario,?2,p.id,p.rol,p.categoria,
            (SELECT nombre||' (…'||final||')' FROM claves_api WHERE huella=substr(?3,5))
            FROM personas q LEFT JOIN suplencias s ON s.huella=?3 JOIN personas p ON p.id=coalesce(s.admin,q.id) WHERE q.id=?4",
            params![c.ahora, que, c.huella, yo],
        )?;
    }
    if !suplente {
        examen::al_abrir(bd, id, yo, c.ahora)?;
    }
    if !propia || enlace {
        return Ok(None);
    }
    bd.execute(
        "INSERT INTO conexiones(persona,escritorio,inicio,fin) VALUES(?1,?2,?3,?3)",
        params![yo, id, c.ahora],
    )?;
    Ok(Some(bd.last_insert_rowid()))
}

fn cerrar(portal: &PortalSolo, x: &Arc<Consola>) -> Result<(), Error> {
    let mut estado = portal.estado()?;
    let Estado { bd, aula, .. } = &mut *estado;
    let sigue = {
        let mut l = aula.abiertas.lista()?;
        l.retain(|y| !Arc::ptr_eq(x, y));
        l.iter()
            .any(|y| y.escritorio == x.escritorio && y.persona == x.persona && !y.suplente)
    };
    aula.cambio();
    let ahora = hora()?;
    bd.a_la_vez(|bd| {
        if let Some(n) = x.conexion {
            bd.execute("UPDATE conexiones SET fin=? WHERE id=?", params![ahora, n])?;
        }
        if !x.suplente && !sigue {
            examen::al_cerrar(bd, &x.escritorio, x.persona, ahora)?;
        }
        Ok(())
    })
}

/// Si el portal cae, se pierde como mucho medio minuto de asistencia.
pub(super) fn alargar(bd: &mut Escritor, aula: &Aula) -> Result<(), Error> {
    let vivas = aula.conexiones()?;
    let ahora = hora()?;
    bd.a_la_vez(|bd| {
        for n in &vivas {
            bd.execute("UPDATE conexiones SET fin=? WHERE id=?", params![ahora, n])?;
        }
        bd.execute("DELETE FROM enlaces WHERE caduca<?", [ahora])?;
        Ok(())
    })
}
