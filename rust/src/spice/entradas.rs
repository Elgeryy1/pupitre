use super::{autenticar, leer, mensaje, numero};
use std::collections::BTreeSet;
use std::io;
use tokio::io::{AsyncRead, AsyncWrite, AsyncWriteExt};
use tokio::sync::watch;

#[derive(Clone, Copy)]
pub(super) struct Permiso {
    pub manda: bool,
    cortes: u64,
}

pub struct Control {
    permiso: watch::Sender<Permiso>,
    posicion: watch::Sender<(u32, u32)>,
}

impl Control {
    pub fn nuevo(manda: bool) -> Self {
        Self {
            permiso: watch::channel(Permiso { manda, cortes: 0 }).0,
            posicion: watch::channel((0, 0)).0,
        }
    }
    pub fn posicion(&self) -> (u32, u32) {
        *self.posicion.borrow()
    }
    pub fn manda(&self) -> bool {
        self.permiso.borrow().manda
    }
    pub fn mandar(&self, si: bool) {
        self.permiso.send_if_modified(|p| {
            if si == p.manda {
                return false;
            }
            p.manda = si;
            if !si {
                p.cortes += 1;
            }
            true
        });
    }
    pub(super) fn escuchar(&self) -> watch::Receiver<Permiso> {
        self.permiso.subscribe()
    }
}

pub fn suelta(t: u32) -> u32 {
    t | if t & 255 == 224 { 0x8000 } else { 0x80 }
}

pub struct Entradas {
    manda: bool,
    pub x: u32,
    pub y: u32,
    teclas: BTreeSet<u32>,
    botones: BTreeSet<u8>,
}

impl Entradas {
    pub fn nuevas(manda: bool) -> Self {
        Self {
            manda,
            x: 0,
            y: 0,
            teclas: BTreeSet::new(),
            botones: BTreeSet::new(),
        }
    }

    pub fn pasar(&mut self, tipo: u16, mut d: Vec<u8>) -> io::Result<Option<Vec<u8>>> {
        let minimo = match tipo {
            101 | 102 => 4,
            104 => 1,
            111 => 10,
            112 => 11,
            113 | 114 => 3,
            _ => 0,
        };
        if d.len() < minimo {
            return Err(io::Error::other("mensaje SPICE incompleto"));
        }
        if tipo == 112 {
            (self.x, self.y) = (numero(&d, 0), numero(&d, 4));
        }
        if !self.manda {
            // La máquina debe confirmar los movimientos, incluso sin mando.
            match tipo {
                111 | 112 => d[8..10].fill(0),
                101..=114 => return Ok(None),
                _ => (),
            }
        } else {
            match tipo {
                101 if self.teclas.len() < 64 => {
                    self.teclas.insert(numero(&d, 0));
                }
                102 => self.teclas.retain(|&t| suelta(t) != numero(&d, 0)),
                113 => {
                    self.botones.insert(d[0]);
                }
                114 => {
                    self.botones.remove(&d[0]);
                }
                _ => (),
            }
        }
        Ok(Some(d))
    }

    pub fn mandar(&mut self, si: bool) -> Vec<u8> {
        let mut r = Vec::new();
        if self.manda && !si {
            for t in std::mem::take(&mut self.teclas) {
                r.extend(mensaje(102, &suelta(t).to_le_bytes()));
            }
            for b in std::mem::take(&mut self.botones) {
                r.extend(mensaje(114, &[b, 0, 0]));
            }
        }
        self.manda = si;
        r
    }
}

pub(super) async fn del_cliente(
    mut cl: impl AsyncRead + Unpin,
    mut me: impl AsyncWrite + Unpin,
    mut permiso: watch::Receiver<Permiso>,
    control: &Control,
) -> io::Result<()> {
    autenticar(&mut cl, &mut me).await?;
    let inicial = *permiso.borrow_and_update();
    let mut f = Entradas::nuevas(inicial.manda);
    let mut cortes = inicial.cortes;
    loop {
        // Un cambio de permiso no puede interrumpir una cabecera leída a medias.
        let lectura = leer(&mut cl, 65536, true);
        tokio::pin!(lectura);
        let (tipo, dato) = loop {
            tokio::select! {
                biased;
                estado=permiso.changed()=>{
                    if estado.is_err(){return Ok(());}
                    let p=*permiso.borrow_and_update();
                    if p.cortes!=cortes {
                        me.write_all(&f.mandar(false)).await?;
                        cortes=p.cortes;
                    }
                    f.mandar(p.manda);
                }
                r=&mut lectura=>break r?,
            }
        };
        if let Some(d) = f.pasar(tipo, dato)? {
            if tipo == 112 {
                control.posicion.send_replace((f.x, f.y));
            }
            me.write_all(&mensaje(tipo, &d)).await?;
        }
    }
}
