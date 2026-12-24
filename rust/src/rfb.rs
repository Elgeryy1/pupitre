//! Filtro de los mensajes que el navegador envía a la máquina.
pub const BOTONES_EXTRA: i32 = -316;
pub const PORTAPAPELES: i32 = i32::from_be_bytes([0xc0, 0xa1, 0xe5, 0xce]);
const TOPE_TEXTO: usize = 1 << 20;

enum Fase {
    Version,
    Seguridad,
    Compartida,
    Abierta,
}

// Un tamaño distinto del que lee la máquina podría dejar pasar una tecla escondida.
fn largo(fase: &Fase, b: &[u8]) -> Result<usize, String> {
    match fase {
        Fase::Version => return Ok(12),
        Fase::Seguridad | Fase::Compartida => return Ok(1),
        Fase::Abierta => {}
    }
    Ok(match b {
        [] => 0,
        [0, ..] => 20,
        [3, ..] => 10,
        [4, ..] => 8,
        [5, ..] => 6,
        [250, ..] => 4,
        [2, _, a, b, ..] => 4 + 4 * usize::from(u16::from_be_bytes([*a, *b])),
        [6, _, _, _, a, b, c, d, ..] => {
            let n = i32::from_be_bytes([*a, *b, *c, *d]).unsigned_abs() as usize;
            if n > TOPE_TEXTO {
                return Err("texto demasiado largo".into());
            }
            8 + n
        }
        [251, _, _, _, _, _, n, _, ..] => 8 + 16 * usize::from(*n),
        [255, 0, ..] => 12,
        [255, 1, 0, 2, ..] => 10,
        [255, 1, _, _, ..] => 4,
        [2 | 6 | 251, ..] | [255] | [255, 1, ..] => 0,
        [t, ..] => return Err(format!("mensaje {t}")),
    })
}

pub struct Filtro {
    propia: bool,
    /// De un copiloto solo pasan la imagen, las teclas y el ratón: ni sonido, ni tamaño, ni apagado.
    solo_teclas: bool,
    manda: bool,
    texto: bool,
    fase: Fase,
    pendiente: Vec<u8>,
    teclas: Vec<Vec<u8>>,
    botones: u8,
    pub x: u16,
    pub y: u16,
    codificaciones: Vec<i32>,
}

impl Filtro {
    pub fn nuevo(propia: bool) -> Self {
        Self {
            solo_teclas: false,
            propia,
            manda: propia,
            texto: true,
            fase: Fase::Version,
            pendiente: Vec::new(),
            teclas: Vec::new(),
            botones: 0,
            x: 0,
            y: 0,
            codificaciones: Vec::new(),
        }
    }

    pub fn copiloto() -> Self {
        Self {
            solo_teclas: true,
            ..Self::nuevo(false)
        }
    }

    pub fn manda(&self) -> bool {
        self.manda
    }

    pub fn pasar(&mut self, dato: &[u8]) -> Result<Vec<u8>, String> {
        let mut b = std::mem::take(&mut self.pendiente);
        b.extend(dato);
        let mut salida = Vec::new();
        let mut i = 0;
        while i < b.len() {
            let n = largo(&self.fase, &b[i..])?;
            if n == 0 || b.len() - i < n {
                break;
            }
            self.mensaje(&b[i..i + n], &mut salida)?;
            i += n;
        }
        b.drain(..i);
        self.pendiente = b;
        Ok(salida)
    }

    fn mensaje(&mut self, m: &[u8], salida: &mut Vec<u8>) -> Result<(), String> {
        match self.fase {
            Fase::Version => {
                if m != b"RFB 003.007\n" && m != b"RFB 003.008\n" {
                    return Err("versión".into());
                }
                self.fase = Fase::Seguridad;
            }
            Fase::Seguridad => {
                if m != [1] {
                    return Err("seguridad".into());
                }
                self.fase = Fase::Compartida;
            }
            Fase::Compartida => {
                self.fase = Fase::Abierta;
                salida.push(1);
                return Ok(());
            }
            Fase::Abierta if self.solo_teclas && !matches!(m, [0 | 2..=5, ..] | [255, 0, ..]) => {
                return Ok(());
            }
            Fase::Abierta => match m[0] {
                0 | 3 => (),
                2 => {
                    self.codificaciones = m[4..]
                        .as_chunks::<4>()
                        .0
                        .iter()
                        .map(|x| i32::from_be_bytes(*x))
                        .collect();
                    salida.extend(self.codificar());
                    return Ok(());
                }
                251 => {
                    if !self.propia {
                        return Ok(());
                    }
                }
                255 if m[1] == 1 => {
                    if !self.propia && !self.manda {
                        return Ok(());
                    }
                }
                t if !self.manda || (t == 6 && !self.texto) => return Ok(()),
                4 => self.tecla(m, 1, 2),
                255 => self.tecla(m, 2, 4),
                5 => {
                    self.botones = m[1];
                    self.x = u16::from_be_bytes([m[2], m[3]]);
                    self.y = u16::from_be_bytes([m[4], m[5]]);
                }
                _ => (),
            },
        }
        salida.extend(m);
        Ok(())
    }

    fn tecla(&mut self, m: &[u8], inicio: usize, fin: usize) {
        let tecla = self
            .teclas
            .iter()
            .position(|t| t[0] == m[0] && t[t.len() - 4..] == m[m.len() - 4..]);
        if m[inicio..fin].iter().all(|&b| b == 0) {
            if let Some(i) = tecla {
                self.teclas.remove(i);
            }
        } else if self.teclas.len() < 64 {
            let mut soltar = m.to_vec();
            soltar[inicio..fin].fill(0);
            if let Some(i) = tecla {
                self.teclas[i] = soltar;
            } else {
                self.teclas.push(soltar);
            }
        }
    }

    fn codificar(&self) -> Vec<u8> {
        let mut salida = vec![2, 0, 0, 0];
        let comparte = self.texto && (self.propia || self.manda);
        for &c in &self.codificaciones {
            if c != BOTONES_EXTRA && (comparte || c != PORTAPAPELES) {
                salida.extend(c.to_be_bytes());
            }
        }
        let n = ((salida.len() - 4) / 4) as u16;
        salida[2..4].copy_from_slice(&n.to_be_bytes());
        salida
    }

    pub fn compartir(&mut self, si: bool) -> Vec<u8> {
        if self.texto == si {
            return vec![];
        }
        self.texto = si;
        if matches!(self.fase, Fase::Abierta) && !self.codificaciones.is_empty() {
            self.codificar()
        } else {
            vec![]
        }
    }

    pub fn mandar(&mut self, si: bool) -> Vec<u8> {
        if self.manda == si {
            return vec![];
        }
        self.manda = si;
        let mut salida = Vec::new();
        if !si {
            for tecla in self.teclas.drain(..) {
                salida.extend(tecla);
            }
            if self.botones != 0 {
                self.botones = 0;
                salida.extend([5, 0]);
                salida.extend(self.x.to_be_bytes());
                salida.extend(self.y.to_be_bytes());
            }
        }
        if !self.propia && !self.codificaciones.is_empty() {
            salida.extend(self.codificar());
        }
        salida
    }
}
