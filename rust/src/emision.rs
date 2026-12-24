//! Una conexión de solo lectura por escritorio. Cada espectador conserva solo su número de versión.
use crate::vnc::conectar;
use jpeg_encoder::{ColorType, Encoder};
use std::collections::HashMap;
use std::io;
use std::os::fd::OwnedFd;
use std::sync::{Arc, Weak};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::UnixStream;
use tokio::sync::{OnceCell, watch};
use tokio::task::{JoinHandle, spawn_blocking};
use tokio::time::{sleep, timeout};

const PAUSA: Duration = Duration::from_millis(120);
const CALIDAD: u8 = 72;
const TOPE: usize = 5120 * 2880;
pub const FORMATO: [u8; 20] = [
    0, 0, 0, 0, 32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 16, 8, 0, 0, 0, 0,
];

#[derive(Clone, Debug)]
pub struct Imagen {
    pub ancho: u16,
    pub alto: u16,
    pub rgb: Vec<u8>,
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Caja {
    pub x: usize,
    pub y: usize,
    pub fin_x: usize,
    pub fin_y: usize,
}

impl Imagen {
    fn nueva(ancho: u16, alto: u16) -> io::Result<Self> {
        let n = ancho as usize * alto as usize;
        if !(1..=TOPE).contains(&n) {
            return Err(io::Error::other("medida"));
        }
        Ok(Self {
            ancho,
            alto,
            rgb: vec![0; n * 3],
        })
    }

    fn entera(&self) -> Caja {
        Caja {
            x: 0,
            y: 0,
            fin_x: self.ancho.into(),
            fin_y: self.alto.into(),
        }
    }

    fn pegar(&mut self, c: Caja, bgrx: &[u8]) {
        let ancho = self.ancho as usize;
        let w = c.fin_x.min(ancho).saturating_sub(c.x);
        if w == 0 {
            return;
        }
        for y in c.y..c.fin_y.min(self.alto.into()) {
            let destino = (y * ancho + c.x) * 3;
            let origen = (y - c.y) * (c.fin_x - c.x) * 4;
            for (rgb, bgr) in self.rgb[destino..destino + w * 3]
                .as_chunks_mut::<3>()
                .0
                .iter_mut()
                .zip(bgrx[origen..origen + w * 4].as_chunks::<4>().0)
            {
                *rgb = [bgr[2], bgr[1], bgr[0]];
            }
        }
    }

    fn paquete(&self, c: Caja) -> io::Result<Arc<Vec<u8>>> {
        let w = c.fin_x - c.x;
        let h = c.fin_y - c.y;
        let mut salida = Vec::new();
        for v in [
            self.ancho, self.alto, c.x as u16, c.y as u16, w as u16, h as u16,
        ] {
            salida.extend(v.to_be_bytes());
        }
        let mut recorte = Vec::new();
        let datos = if c == self.entera() {
            &self.rgb
        } else {
            recorte.reserve(w * h * 3);
            for y in c.y..c.fin_y {
                let i = (y * self.ancho as usize + c.x) * 3;
                recorte.extend(&self.rgb[i..i + 3 * w]);
            }
            &recorte
        };
        Encoder::new(&mut salida, CALIDAD)
            .encode(datos, w as u16, h as u16, ColorType::Rgb)
            .map_err(io::Error::other)?;
        Ok(Arc::new(salida))
    }
}

pub struct Pantalla {
    socket: UnixStream,
    imagen: Arc<Imagen>,
}

pub enum Cambio {
    Otro,
    Quieto,
    Recuadro(Caja),
}

impl Pantalla {
    pub async fn abrir(fd: OwnedFd, espera: Duration) -> io::Result<Self> {
        timeout(espera, Self::saludar(conectar(fd)?)).await?
    }

    async fn saludar(mut s: UnixStream) -> io::Result<Self> {
        s.read_exact(&mut [0; 12]).await?;
        s.write_all(b"RFB 003.008\n").await?;
        let mut tipos = vec![0; s.read_u8().await? as usize];
        s.read_exact(&mut tipos).await?;
        if !tipos.contains(&1) {
            return Err(io::Error::other("seguridad"));
        }
        s.write_u8(1).await?;
        if s.read_u32().await? != 0 {
            return Err(io::Error::other("rechazada"));
        }
        s.write_u8(1).await?;
        let (w, h) = (s.read_u16().await?, s.read_u16().await?);
        s.read_exact(&mut [0; 16]).await?;
        let n = s.read_u32().await?.min(4096);
        s.read_exact(&mut vec![0; n as usize]).await?;
        let imagen = Arc::new(Imagen::nueva(w, h)?);
        s.write_all(&FORMATO).await?;
        s.write_all(&[2, 0, 0, 2, 0, 0, 0, 0]).await?;
        s.write_i32(-223).await?;
        let mut p = Self { socket: s, imagen };
        p.pedir(false).await?;
        Ok(p)
    }

    pub fn imagen(&self) -> &Imagen {
        &self.imagen
    }
    pub fn copia(&self) -> Arc<Imagen> {
        self.imagen.clone()
    }

    pub async fn pedir(&mut self, parcial: bool) -> io::Result<()> {
        let mut pide = vec![3, u8::from(parcial), 0, 0, 0, 0];
        pide.extend(self.imagen.ancho.to_be_bytes());
        pide.extend(self.imagen.alto.to_be_bytes());
        self.socket.write_all(&pide).await
    }

    pub async fn leer(&mut self) -> io::Result<Cambio> {
        let s = &mut self.socket;
        match s.read_u8().await? {
            2 => return Ok(Cambio::Otro),
            3 => {
                s.read_exact(&mut [0; 3]).await?;
                let mut n = s.read_i32().await?.unsigned_abs() as usize;
                let mut buf = vec![0; n.min(65536)];
                while n > 0 {
                    let k = n.min(buf.len());
                    s.read_exact(&mut buf[..k]).await?;
                    n -= k;
                }
                return Ok(Cambio::Otro);
            }
            0 => (),
            t => return Err(io::Error::other(format!("mensaje {t}"))),
        }
        let mut caja: Option<Caja> = None;
        s.read_u8().await?;
        for _ in 0..s.read_u16().await? {
            let x = s.read_u16().await? as usize;
            let y = s.read_u16().await? as usize;
            let (w, h) = (s.read_u16().await?, s.read_u16().await?);
            match s.read_i32().await? {
                -223 => {
                    self.imagen = Arc::new(Imagen::nueva(w, h)?);
                    caja = Some(self.imagen.entera());
                    continue;
                }
                0 => (),
                c => return Err(io::Error::other(format!("codificación {c}"))),
            }
            let n = w as usize * h as usize;
            if n > TOPE {
                return Err(io::Error::other("recuadro"));
            }
            if n == 0 {
                continue;
            }
            let mut dato = vec![0; n * 4];
            s.read_exact(&mut dato).await?;
            let mut c = Caja {
                x,
                y,
                fin_x: x + w as usize,
                fin_y: y + h as usize,
            };
            Arc::make_mut(&mut self.imagen).pegar(c, &dato);
            if let Some(anterior) = caja {
                c.x = c.x.min(anterior.x);
                c.y = c.y.min(anterior.y);
                c.fin_x = c.fin_x.max(anterior.fin_x);
                c.fin_y = c.fin_y.max(anterior.fin_y);
            }
            caja = Some(c);
        }
        Ok(caja.map_or(Cambio::Quieto, Cambio::Recuadro))
    }
}

struct Cuadro {
    version: u64,
    imagen: Arc<Imagen>,
    trozo: Arc<Vec<u8>>,
    es_entera: bool,
    completa: OnceCell<Arc<Vec<u8>>>,
}

impl Cuadro {
    async fn para(&self, vista: u64) -> io::Result<Arc<Vec<u8>>> {
        if (vista != 0 && vista + 1 == self.version) || self.es_entera {
            return Ok(self.trozo.clone());
        }
        let img = self.imagen.clone();
        let foto = self
            .completa
            .get_or_try_init(|| async { spawn_blocking(move || img.paquete(img.entera())).await? })
            .await?;
        Ok(foto.clone())
    }
}

type Ultimo = Option<Arc<Cuadro>>;
async fn correr(
    abrir: impl FnOnce() -> io::Result<Option<OwnedFd>> + Send + 'static,
    avisar: watch::Sender<Ultimo>,
) -> io::Result<()> {
    let Some(fd) = spawn_blocking(abrir).await?? else {
        return Ok(());
    };
    let mut p = Pantalla::abrir(fd, Duration::from_secs(10)).await?;
    let mut version = 0;
    loop {
        match p.leer().await? {
            Cambio::Otro => continue,
            Cambio::Quieto => (),
            Cambio::Recuadro(mut c) => {
                let imagen = p.imagen.clone();
                c.fin_x = c.fin_x.min(imagen.ancho.into());
                c.fin_y = c.fin_y.min(imagen.alto.into());
                if c.x < c.fin_x && c.y < c.fin_y {
                    let img = imagen.clone();
                    let trozo = spawn_blocking(move || img.paquete(c)).await??;
                    version += 1;
                    avisar.send_replace(Some(Arc::new(Cuadro {
                        version,
                        es_entera: c == imagen.entera(),
                        imagen,
                        trozo,
                        completa: OnceCell::new(),
                    })));
                }
            }
        }
        sleep(PAUSA).await;
        p.pedir(true).await?;
    }
}

type Cursor = Option<(u32, u32)>;
struct Emision {
    tarea: JoinHandle<()>,
    ultimo: watch::Receiver<Ultimo>,
    cursor: Box<dyn Fn() -> Cursor + Send + Sync>,
}
impl Drop for Emision {
    fn drop(&mut self) {
        self.tarea.abort();
    }
}

#[derive(Default)]
pub struct Emisiones(HashMap<String, Weak<Emision>>);
pub struct Espectador {
    emision: Arc<Emision>,
    cambios: watch::Receiver<Ultimo>,
    vista: u64,
    raton: Cursor,
}

pub enum Mensaje {
    Imagen(Arc<Vec<u8>>),
    Cursor(serde_json::Value),
}

pub enum Paso {
    Enviar(Mensaje),
    Revisar,
    Fin,
}

/// Que la pantalla se cierre es lo normal al parar un escritorio: no se apunta.
fn mensaje_fin_emision(res: io::Result<()>) -> Option<String> {
    use io::ErrorKind::{BrokenPipe, ConnectionReset, UnexpectedEof};
    res.err()
        .filter(|e| !matches!(e.kind(), BrokenPipe | ConnectionReset | UnexpectedEof))
        .map(|e| format!("La emisión se ha parado: {e}"))
}

impl Emisiones {
    pub fn ver(
        &mut self,
        clave: &str,
        abrir: impl FnOnce() -> io::Result<Option<OwnedFd>> + Send + 'static,
        cursor: impl Fn() -> Cursor + Send + Sync + 'static,
    ) -> Espectador {
        self.0.retain(|_, e| e.strong_count() > 0);
        let emision = self
            .0
            .get(clave)
            .and_then(Weak::upgrade)
            .filter(|e| !e.tarea.is_finished())
            .unwrap_or_else(|| {
                let (tx, ultimo) = watch::channel(None);
                let e = Arc::new(Emision {
                    tarea: tokio::spawn(async move {
                        if let Some(m) = mensaje_fin_emision(correr(abrir, tx).await) {
                            eprintln!("{m}");
                        }
                    }),
                    ultimo,
                    cursor: Box::new(cursor),
                });
                self.0.insert(clave.to_owned(), Arc::downgrade(&e));
                e
            });
        Espectador {
            cambios: emision.ultimo.clone(),
            emision,
            vista: 0,
            raton: None,
        }
    }
}

impl Espectador {
    pub async fn siguiente(
        &mut self,
        mut sigue: impl FnMut() -> bool,
    ) -> io::Result<Option<Mensaje>> {
        while sigue() {
            match self.paso().await? {
                Paso::Enviar(m) => return Ok(Some(m)),
                Paso::Fin => break,
                Paso::Revisar => continue,
            }
        }
        Ok(None)
    }

    // El portal revisa la sesión incluso si la imagen no cambia.
    pub async fn paso(&mut self) -> io::Result<Paso> {
        if self.emision.tarea.is_finished() {
            return Ok(Paso::Fin);
        }
        let actual = self.cambios.borrow_and_update().clone();
        if let Some(c) = actual
            && self.vista != c.version
        {
            let foto = c.para(self.vista).await?;
            self.vista = c.version;
            return Ok(Paso::Enviar(Mensaje::Imagen(foto)));
        }
        let cursor = (self.emision.cursor)();
        if cursor != self.raton {
            self.raton = cursor;
            let dato = match cursor {
                Some((x, y)) => serde_json::json!({"x":x,"y":y}),
                None => serde_json::json!({}),
            };
            return Ok(Paso::Enviar(Mensaje::Cursor(dato)));
        }
        if let Ok(Err(_)) = timeout(Duration::from_millis(150), self.cambios.changed()).await {
            return Ok(Paso::Fin);
        }
        Ok(Paso::Revisar)
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn mensaje_fin_emision_conserva_el_error() {
        assert_eq!(mensaje_fin_emision(Ok(())), None);
        let cerrada = io::Error::from(io::ErrorKind::UnexpectedEof);
        assert_eq!(mensaje_fin_emision(Err(cerrada)), None);
        assert_eq!(
            mensaje_fin_emision(Err(io::Error::other("socket caído"))),
            Some("La emisión se ha parado: socket caído".to_owned())
        );
    }

    #[tokio::test]
    async fn fallo_en_correr_cierra_canal_y_termina_limpio() {
        let mut emisiones = Emisiones::default();
        let mut espectador =
            emisiones.ver("esc-1", || Err(io::Error::other("fallo al abrir")), || None);
        assert!(espectador.cambios.changed().await.is_err());
        assert!(matches!(espectador.paso().await.unwrap(), Paso::Fin));
        timeout(Duration::from_secs(1), async {
            while !espectador.emision.tarea.is_finished() {
                sleep(Duration::from_millis(1)).await;
            }
        })
        .await
        .unwrap();
        drop(espectador);
        let mut otro = emisiones.ver("esc-2", || Ok(None), || None);
        assert!(!emisiones.0.contains_key("esc-1"));
        assert!(otro.cambios.changed().await.is_err());
        assert!(matches!(otro.paso().await.unwrap(), Paso::Fin));
    }
}
