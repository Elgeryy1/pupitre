//! Copia en un archivo pcapng lo que pasa por una red. Nunca frena a la red: se escribe en otro hilo,
//! y si no da tiempo se pierde de la captura, nunca de la red, y se cuenta.
use serde::Deserialize;
use std::collections::HashMap;
use std::fs::OpenOptions;
use std::io::{BufWriter, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{Receiver, SyncSender, TrySendError, sync_channel};
use std::time::{SystemTime, UNIX_EPOCH};

/// Bytes que se guardan de cada trama. Caben las normales enteras; de una gigante, el principio.
pub const CORTE: usize = 2048;
/// Tramas que esperan a escribirse. Con esta cola llena, las siguientes se pierden de la captura.
const COLA: usize = 1024;
/// Las que se admiten a la vez, aunque el portal pida más.
pub const A_LA_VEZ: usize = 8;

/// Lo que manda el portal por cada captura que debe estar en marcha.
#[derive(Deserialize)]
pub struct Pedida {
    pub id: String,
    pub red: u64,
    pub archivo: PathBuf,
    /// Segundos desde 1970.
    pub hasta: f64,
    pub octetos: u64,
    #[serde(default)]
    pub nombres: HashMap<u16, String>,
}

pub struct Grabacion {
    pub id: String,
    hasta: f64,
    tope: u64,
    pub octetos: u64,
    pub tramas: u64,
    pub perdidas: u64,
    fin: &'static str,
    /// Sin ella, el hilo termina de escribir lo que tenga y cierra el archivo.
    cola: Option<SyncSender<Vec<u8>>>,
    averiada: Arc<AtomicBool>,
    pub nombres: HashMap<u16, String>,
}

fn bloque_de(tipo: u32, cuerpo: &[u8]) -> Vec<u8> {
    let n = (cuerpo.len() + 12) as u32;
    [
        &tipo.to_le_bytes()[..],
        &n.to_le_bytes(),
        cuerpo,
        &n.to_le_bytes(),
    ]
    .concat()
}

/// El principio del archivo: la sección y su única interfaz, Ethernet con horas en microsegundos.
pub fn cabecera() -> Vec<u8> {
    let mut seccion = 0x1a2b_3c4d_u32.to_le_bytes().to_vec();
    seccion.extend([1, 0, 0, 0]);
    seccion.extend((-1i64).to_le_bytes());
    let mut interfaz = vec![1, 0, 0, 0];
    interfaz.extend((CORTE as u32).to_le_bytes());
    [bloque_de(0x0a0d_0d0a, &seccion), bloque_de(1, &interfaz)].concat()
}

fn hasta_cuatro(b: &mut Vec<u8>) {
    b.resize(b.len().next_multiple_of(4), 0);
}

/// Una trama, con la máquina de la que sale en el comentario.
pub fn bloque(trama: &[u8], de: Option<&str>, micros: u64) -> Vec<u8> {
    let guardada = &trama[..trama.len().min(CORTE)];
    let mut c = Vec::with_capacity(guardada.len() + 160);
    c.extend(0u32.to_le_bytes());
    c.extend(((micros >> 32) as u32).to_le_bytes());
    c.extend((micros as u32).to_le_bytes());
    c.extend((guardada.len() as u32).to_le_bytes());
    c.extend((trama.len() as u32).to_le_bytes());
    c.extend(guardada);
    hasta_cuatro(&mut c);
    if let Some(de) = de {
        let mut n = de.len().min(120);
        while !de.is_char_boundary(n) {
            n -= 1;
        }
        c.extend(1u16.to_le_bytes());
        c.extend((n as u16).to_le_bytes());
        c.extend(&de.as_bytes()[..n]);
        hasta_cuatro(&mut c);
        c.extend([0; 4]);
    }
    bloque_de(6, &c)
}

fn escribir(archivo: PathBuf, cola: &Receiver<Vec<u8>>) -> std::io::Result<()> {
    let f = OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(archivo)?;
    let mut f = BufWriter::new(f);
    f.write_all(&cabecera())?;
    f.flush()?;
    while let Ok(b) = cola.recv() {
        f.write_all(&b)?;
        for b in cola.try_iter().take(COLA) {
            f.write_all(&b)?;
        }
        f.flush()?;
    }
    Ok(())
}

fn segundos(t: SystemTime) -> f64 {
    t.duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs_f64()
}

impl Grabacion {
    /// El archivo se abre en el hilo que escribe: un disco atascado no detiene las tramas.
    pub fn nueva(p: Pedida) -> Self {
        let (cola, recibe) = sync_channel(COLA);
        let averiada = Arc::new(AtomicBool::new(false));
        let mal = Arc::clone(&averiada);
        let archivo = p.archivo;
        let hilo = std::thread::Builder::new().spawn(move || {
            if let Err(e) = escribir(archivo, &recibe) {
                eprintln!("No se ha podido escribir una captura: {e}");
                mal.store(true, Ordering::Relaxed);
            }
        });
        Self {
            id: p.id,
            hasta: p.hasta,
            tope: p.octetos,
            octetos: cabecera().len() as u64,
            tramas: 0,
            perdidas: 0,
            fin: if hilo.is_ok() { "" } else { "disco" },
            cola: hilo.is_ok().then_some(cola),
            averiada,
            nombres: p.nombres,
        }
    }

    fn acabar(&mut self, por: &'static str) {
        self.fin = por;
        self.cola = None;
    }

    /// Por qué ha parado sola. Vacío si sigue.
    pub fn fin(&self) -> &'static str {
        if self.averiada.load(Ordering::Relaxed) {
            "disco"
        } else {
            self.fin
        }
    }

    /// `puerto`: el de la tarjeta que la manda, o ninguno si la contesta el propio conmutador.
    pub fn apuntar(&mut self, puerto: Option<u16>, trama: &[u8], ahora: SystemTime) {
        if self.cola.is_none() {
            return;
        }
        let t = segundos(ahora);
        if t >= self.hasta {
            return self.acabar("tiempo");
        }
        let de = match puerto {
            Some(p) => self.nombres.get(&p).map(String::as_str),
            None => Some("Pupitre"),
        };
        let b = bloque(trama, de, (t * 1e6) as u64);
        let n = b.len() as u64;
        if self.octetos + n > self.tope {
            return self.acabar("tamaño");
        }
        let Some(cola) = &self.cola else { return };
        match cola.try_send(b) {
            Ok(()) => {
                self.octetos += n;
                self.tramas += 1;
            }
            Err(TrySendError::Full(_)) => self.perdidas += 1,
            Err(TrySendError::Disconnected(_)) => self.acabar("disco"),
        }
    }

    #[cfg(test)]
    pub(super) fn de_prueba(cola: SyncSender<Vec<u8>>, tope: u64, hasta: f64) -> Self {
        Self {
            id: "prueba".into(),
            hasta,
            tope,
            octetos: 0,
            tramas: 0,
            perdidas: 0,
            fin: "",
            cola: Some(cola),
            averiada: Arc::default(),
            nombres: HashMap::new(),
        }
    }
}

#[cfg(test)]
mod pruebas;
