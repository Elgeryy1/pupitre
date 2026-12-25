use super::{ESPERA, TOPE, autenticar, leer, mensaje, numero};
use crate::vnc::{Escritor, MAX_TEXTO, Rfb, Suceso};
use std::io;
use std::pin::Pin;
use std::sync::atomic::{AtomicBool, Ordering::SeqCst};
use tokio::io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt};
use tokio::sync::Mutex;
use tokio::time::timeout;

const MONITORES: u32 = 2;
const RESPUESTA: u32 = 3;
const PORTAPAPELES: u32 = 4;
const CAPACIDADES: u32 = 6;
const TENGO: u32 = 7;
const DAME: u32 = 8;
const SUELTO: u32 = 9;
const SABE: u32 = 2 | 4 | 32 | 64 | 128 | 256 | 8192;

#[derive(Debug, PartialEq)]
pub struct Monitor {
    pub ancho: u16,
    pub alto: u16,
    pub x: i32,
    pub y: i32,
}

fn monitores(d: &[u8]) -> Option<Vec<Option<Monitor>>> {
    if d.len() < 4 {
        return None;
    }
    let n = numero(d, 0).min(4) as usize;
    let mut lista = Vec::new();
    for i in 0..n {
        let m = d.get(8 + 20 * i..28 + 20 * i)?;
        let (w, h) = (numero(m, 4), numero(m, 0));
        lista.push(if w == 0 || h == 0 {
            None
        } else {
            Some(Monitor {
                ancho: (w.clamp(320, 7680) & !1) as u16,
                alto: (h.clamp(200, 4320) & !1) as u16,
                x: numero(m, 12) as i32,
                y: numero(m, 16) as i32,
            })
        });
    }
    Some(lista)
}

fn par(a: u32, b: u32) -> Vec<u8> {
    [a.to_le_bytes(), b.to_le_bytes()].concat()
}

fn envolver(tipo: u32, dato: &[u8]) -> Vec<u8> {
    let mut m = par(1, tipo);
    m.extend([0; 8]);
    m.extend((dato.len() as u32).to_le_bytes());
    m.extend(dato);
    let mut salida = Vec::new();
    for trozo in m.chunks(2048) {
        salida.extend(mensaje(109, trozo));
    }
    salida
}

#[derive(Default)]
struct Fragmentos {
    resto: Vec<u8>,
    saltar: usize,
}

impl Fragmentos {
    fn recibir(&mut self, d: &[u8]) -> Vec<(u32, Vec<u8>)> {
        let n = self.saltar.min(d.len());
        self.saltar -= n;
        self.resto.extend(&d[n..]);
        let mut mensajes = Vec::new();
        let mut i = 0;
        while self.resto.len() - i >= 20 {
            let largo = numero(&self.resto, i + 16) as usize;
            let tengo = self.resto.len() - i - 20;
            if largo > MAX_TEXTO + 64 {
                self.saltar = largo.saturating_sub(tengo);
                i += 20 + largo.min(tengo);
            } else if tengo < largo {
                break;
            } else {
                let t = numero(&self.resto, i + 4);
                mensajes.push((t, self.resto[i + 20..i + 20 + largo].to_vec()));
                i += 20 + largo;
            }
        }
        self.resto.drain(..i);
        mensajes
    }
}

pub type AlMedir = Box<dyn Fn(Vec<Option<Monitor>>) + Send + Sync>;

pub struct Agente {
    pub abrir: Pin<Box<dyn Future<Output = io::Result<Rfb>> + Send>>,
    pub al_medir: Option<AlMedir>,
    pub comparte: Box<dyn Fn() -> bool + Send + Sync>,
}

struct Puente<W> {
    cliente: Mutex<W>,
    pantalla: Mutex<Option<Escritor>>,
    vivo: AtomicBool,
    tiene: AtomicBool,
    al_medir: Option<AlMedir>,
    comparte: Box<dyn Fn() -> bool + Send + Sync>,
}

impl Agente {
    pub(super) async fn unir(
        self,
        cl: impl AsyncRead + Unpin,
        ce: impl AsyncWrite + Unpin,
        ml: impl AsyncRead + Unpin,
        me: impl AsyncWrite + Unpin,
    ) -> io::Result<()> {
        let p = Puente {
            cliente: Mutex::new(ce),
            pantalla: Mutex::new(None),
            vivo: AtomicBool::new(false),
            tiene: AtomicBool::new(false),
            al_medir: self.al_medir,
            comparte: self.comparte,
        };
        // La conexión secundaria puede caer sin cortar la pantalla.
        let escritorio = async {
            if let Ok(mut x) = self.abrir.await {
                *p.pantalla.lock().await = Some(x.escribe.clone());
                while let Ok(s) = x.suceso().await {
                    p.del_escritorio(s).await?;
                }
                *p.pantalla.lock().await = None;
            }
            std::future::pending::<io::Result<()>>().await
        };
        tokio::select! {
            r=p.del_cliente(cl,me)=>r,
            r=p.de_la_maquina(ml)=>r,
            r=escritorio=>r,
        }
    }
}

impl<W: AsyncWrite + Unpin> Puente<W> {
    async fn enviar(&self, d: &[u8]) -> io::Result<()> {
        timeout(ESPERA, async {
            self.cliente.lock().await.write_all(d).await
        })
        .await?
    }

    async fn mandar(&self, tipo: u32, d: &[u8]) -> io::Result<()> {
        self.enviar(&envolver(tipo, d)).await
    }

    /// Escribe en la conexión VNC. Si falla o no sale a tiempo, se suelta: el canal SPICE sigue.
    async fn en_pantalla(&self, orden: impl AsyncFnOnce(&mut Escritor) -> io::Result<()>) {
        let mut pantalla = self.pantalla.lock().await;
        if let Some(x) = pantalla.as_mut()
            && !matches!(timeout(ESPERA, orden(x)).await, Ok(Ok(())))
        {
            *pantalla = None;
        }
    }

    async fn de_la_maquina(&self, mut ml: impl AsyncRead + Unpin) -> io::Result<()> {
        let mut resultado = [0; 4];
        ml.read_exact(&mut resultado).await?;
        self.enviar(&resultado).await?;
        loop {
            let (tipo, mut d) = leer(&mut ml, TOPE, false).await?;
            if tipo == 103 && d.len() >= 32 {
                d[16..24].copy_from_slice(&par(1, 10));
            }
            self.enviar(&mensaje(tipo, &d)).await?;
        }
    }

    async fn del_cliente(
        &self,
        mut cl: impl AsyncRead + Unpin,
        mut me: impl AsyncWrite + Unpin,
    ) -> io::Result<()> {
        autenticar(&mut cl, &mut me).await?;
        let mut trozos = Fragmentos::default();
        loop {
            let (tipo, d) = leer(&mut cl, TOPE, true).await?;
            match tipo {
                106 => {
                    self.vivo.store(true, SeqCst);
                    self.mandar(CAPACIDADES, &par(1, SABE)).await?;
                    if self.tiene.load(SeqCst) && (self.comparte)() {
                        self.mandar(TENGO, &par(0, 1)).await?;
                    }
                }
                107 if self.vivo.load(SeqCst) => {
                    self.enviar(&mensaje(110, &1u32.to_le_bytes())).await?;
                    for (t, cuerpo) in trozos.recibir(&d) {
                        self.atender(t, &cuerpo).await?;
                    }
                }
                107 | 108 => (),
                _ => me.write_all(&mensaje(tipo, &d)).await?,
            }
        }
    }

    async fn atender(&self, tipo: u32, d: &[u8]) -> io::Result<()> {
        if tipo == CAPACIDADES {
            if d.len() >= 4 && numero(d, 0) != 0 {
                self.mandar(CAPACIDADES, &par(0, SABE)).await?;
            }
        } else if tipo == MONITORES {
            let Some(lista) = monitores(d) else {
                return Ok(());
            };
            if let Some(Some(m)) = lista.first() {
                self.en_pantalla(async |x| x.medir(m.ancho, m.alto).await)
                    .await;
            }
            if !lista.is_empty()
                && let Some(f) = &self.al_medir
            {
                f(lista);
            }
            self.mandar(RESPUESTA, &par(MONITORES, 1)).await?;
        } else if d.first() == Some(&0) && (self.comparte)() {
            match tipo {
                TENGO if d.len() >= 4 && d[4..].as_chunks::<4>().0.contains(&[1, 0, 0, 0]) => {
                    self.en_pantalla(async |x| x.ofrecer_texto().await).await
                }
                DAME => self.en_pantalla(async |x| x.pedir_texto().await).await,
                PORTAPAPELES if d.len() >= 8 && numero(d, 4) == 1 => {
                    let texto = String::from_utf8_lossy(&d[8..]);
                    self.en_pantalla(async |x| x.dar_texto(&texto).await).await
                }
                _ => (),
            }
        }
        Ok(())
    }

    async fn del_escritorio(&self, s: Suceso) -> io::Result<()> {
        if let Suceso::Hay(si) = s {
            self.tiene.store(si, SeqCst);
        }
        if !self.vivo.load(SeqCst) || !(self.comparte)() {
            return Ok(());
        }
        match s {
            Suceso::Hay(true) => self.mandar(TENGO, &par(0, 1)).await,
            Suceso::Hay(false) => self.mandar(SUELTO, &[0; 4]).await,
            Suceso::Piden => self.mandar(DAME, &par(0, 1)).await,
            Suceso::Texto(t) => {
                let mut b = par(0, 1);
                b.extend(t.as_bytes());
                self.mandar(PORTAPAPELES, &b).await
            }
            _ => Ok(()),
        }
    }
}

#[test]
fn datos_rotos_y_enormes() {
    let mut f = Fragmentos::default();
    for t in 0..16 {
        let d = envolver(t, &[1]);
        assert_eq!(f.recibir(&d[6..]), [(t, vec![1])]);
    }
    assert!(monitores(&[0, 0, 0, 128, 0, 0, 0, 0]).is_none());
    let mut datos = vec![0; 2020];
    datos[19] = 128;
    assert!(f.recibir(&datos).is_empty());
    assert!(f.resto.is_empty());
    assert_eq!(f.saltar, (1 << 31) - 2000);
    assert!(f.recibir(&[0; 65536]).is_empty());
    assert!(f.resto.is_empty());
}
