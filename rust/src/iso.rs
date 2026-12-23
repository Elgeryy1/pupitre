//! ISO 9660 con dos directorios raíz, uno de nombres 8.3 y otro Joliet.
use chrono::{DateTime, Datelike, Timelike, Utc};
use std::collections::HashSet;

const SECTOR: usize = 2048;
const GRANDE: &str = "La imagen es demasiado grande.";

pub struct Archivo<'a> {
    pub nombre: &'a str,
    pub datos: &'a [u8],
    pub oculto: bool,
}

fn dos(n: u16) -> [u8; 4] {
    let [a, b] = n.to_le_bytes();
    [a, b, b, a]
}
fn cuatro(n: u32) -> [u8; 8] {
    let [a, b, c, d] = n.to_le_bytes();
    [a, b, c, d, d, c, b, a]
}

fn permitido(s: &str) -> String {
    s.to_uppercase()
        .chars()
        .map(|c| {
            if c.is_ascii_uppercase() || c.is_ascii_digit() {
                c
            } else {
                '_'
            }
        })
        .collect()
}

fn corto(n: &str, usados: &mut HashSet<String>) -> Vec<u8> {
    let (base, ext) = n.rsplit_once('.').unwrap_or((n, ""));
    let mut base = permitido(base);
    if base.is_empty() {
        base.push('_');
    }
    base.truncate(8);
    let mut ext = permitido(ext);
    ext.truncate(3);
    let mut c = format!("{base}.{ext};1");
    let mut k = 0u32;
    while !usados.insert(c.clone()) {
        k += 1;
        let sufijo = k.to_string();
        let largo = base.len().min(8usize.saturating_sub(sufijo.len()));
        c = format!("{}{sufijo}.{ext};1", &base[..largo]);
    }
    c.into_bytes()
}

fn largo(n: &str) -> Vec<u8> {
    n.encode_utf16().flat_map(u16::to_be_bytes).collect()
}

fn registro(nombre: &[u8], sector: u32, tam: u32, fecha: &[u8; 7], banderas: u8) -> Vec<u8> {
    let n = (33 + nombre.len()).next_multiple_of(2);
    let mut r = vec![n as u8, 0];
    r.extend(cuatro(sector));
    r.extend(cuatro(tam));
    r.extend(fecha);
    r.extend([banderas, 0, 0]);
    r.extend(dos(1));
    r.push(nombre.len() as u8);
    r.extend(nombre);
    r.resize(n, 0);
    r
}

struct Raiz {
    nombres: Vec<Vec<u8>>,
    orden: Vec<usize>,
    sector: u32,
    tam: u32,
}

impl Raiz {
    fn nueva(nombres: Vec<Vec<u8>>, sector: u32) -> Result<Self, &'static str> {
        let mut orden: Vec<_> = (0..nombres.len()).collect();
        orden.sort_by_key(|&i| &nombres[i]);
        let mut tam = 68usize;
        for &i in &orden {
            let n = (33 + nombres[i].len()).next_multiple_of(2);
            if n > 255 {
                return Err("nombre no válido");
            }
            if tam % SECTOR + n > SECTOR {
                tam = tam.next_multiple_of(SECTOR);
            }
            tam += n;
        }
        let tam = u32::try_from(tam.next_multiple_of(SECTOR)).map_err(|_| GRANDE)?;
        Ok(Self {
            nombres,
            orden,
            sector,
            tam,
        })
    }

    fn fin(&self) -> u32 {
        self.sector + self.tam / SECTOR as u32
    }

    fn escribir(&self, res: &mut Vec<u8>, archivos: &[Archivo], donde: &[u32], fecha: &[u8; 7]) {
        for n in [0, 1] {
            res.extend(registro(&[n], self.sector, self.tam, fecha, 2));
        }
        for &i in &self.orden {
            let a = &archivos[i];
            let r = registro(
                &self.nombres[i],
                donde[i],
                a.datos.len() as u32,
                fecha,
                u8::from(a.oculto),
            );
            if res.len() % SECTOR + r.len() > SECTOR {
                alinear(res);
            }
            res.extend(r);
        }
        alinear(res);
    }
}

fn alinear(d: &mut Vec<u8>) {
    d.resize(d.len().next_multiple_of(SECTOR), 0);
}

fn descriptor(
    raiz: &Raiz,
    etiqueta: &str,
    libre: u32,
    fecha: &[u8; 7],
    instante: DateTime<Utc>,
    joliet: bool,
) -> Vec<u8> {
    let campo = |s: &str, n: usize| {
        let mut t = if joliet {
            largo(s)
        } else {
            s.as_bytes().to_vec()
        };
        t.resize(n, if joliet { 0 } else { b' ' });
        t
    };
    let tabla: u32 = if joliet { 21 } else { 19 };
    let titulo = if joliet {
        etiqueta.chars().take(16).collect()
    } else {
        permitido(etiqueta)
    };
    let mut d = vec![if joliet { 2 } else { 1 }];
    d.extend(b"CD001\x01\0");
    d.extend(campo("", 32));
    d.extend(campo(&titulo, 32));
    d.extend([0; 8]);
    d.extend(cuatro(libre));
    if joliet {
        d.extend(b"%/E");
    }
    d.resize(120, 0);
    d.extend(dos(1));
    d.extend(dos(1));
    d.extend(dos(SECTOR as u16));
    d.extend(cuatro(10));
    d.extend(tabla.to_le_bytes());
    d.extend([0; 4]);
    d.extend((tabla + 1).to_be_bytes());
    d.extend([0; 4]);
    d.extend(registro(&[0], raiz.sector, raiz.tam, fecha, 2));
    for s in ["", "Pupitre", "", "PUPITRE"] {
        d.extend(campo(s, 128));
    }
    for _ in 0..3 {
        d.extend(campo("", 37));
    }
    for _ in 0..2 {
        d.extend(instante.format("%Y%m%d%H%M%S00").to_string().bytes());
        d.push(0);
    }
    for _ in 0..2 {
        d.extend([b'0'; 16]);
        d.push(0);
    }
    d.extend([1, 0]);
    d.resize(SECTOR, 0);
    d
}

pub fn crear(
    etiqueta: &str,
    archivos: &[Archivo],
    cuando: Option<i64>,
) -> Result<Vec<u8>, &'static str> {
    let instante = match cuando {
        Some(t) => DateTime::from_timestamp_secs(t).ok_or("fecha no válida")?,
        None => Utc::now(),
    };
    let fecha = [
        u8::try_from(instante.year() - 1900).map_err(|_| "fecha no válida")?,
        instante.month() as u8,
        instante.day() as u8,
        instante.hour() as u8,
        instante.minute() as u8,
        instante.second() as u8,
        0,
    ];
    let mut vistos = HashSet::new();
    if archivos.is_empty()
        || archivos.iter().any(|a| {
            a.nombre.is_empty()
                || a.nombre == "."
                || a.nombre == ".."
                || a.nombre.chars().count() > 64
                || a.nombre.contains(['*', '/', ':', ';', '?', '\\', '\0'])
                || !vistos.insert(a.nombre)
        })
    {
        return Err("nombre no válido");
    }
    let mut usados = HashSet::new();
    // Descriptores en 16–18 y las cuatro tablas de rutas en 19–22.
    let corta = Raiz::nueva(
        archivos
            .iter()
            .map(|a| corto(a.nombre, &mut usados))
            .collect(),
        23,
    )?;
    let larga = Raiz::nueva(
        archivos.iter().map(|a| largo(a.nombre)).collect(),
        corta.fin(),
    )?;
    let mut libre = larga.fin();
    let mut donde = Vec::new();
    for a in archivos {
        donde.push(libre);
        let n = u32::try_from(a.datos.len()).map_err(|_| GRANDE)?;
        libre = libre.checked_add(n.div_ceil(SECTOR as u32)).ok_or(GRANDE)?;
    }
    let mut res = Vec::new();
    res.try_reserve_exact(libre as usize * SECTOR)
        .map_err(|_| GRANDE)?;
    res.resize(16 * SECTOR, 0);
    res.extend(descriptor(&corta, etiqueta, libre, &fecha, instante, false));
    res.extend(descriptor(&larga, etiqueta, libre, &fecha, instante, true));
    res.extend(b"\xffCD001\x01");
    alinear(&mut res);
    for r in [&corta, &larga] {
        for menor in [true, false] {
            res.extend([1, 0]);
            res.extend(if menor {
                r.sector.to_le_bytes()
            } else {
                r.sector.to_be_bytes()
            });
            res.extend(if menor { [1, 0] } else { [0, 1] });
            alinear(&mut res);
        }
    }
    for r in [&corta, &larga] {
        r.escribir(&mut res, archivos, &donde, &fecha);
    }
    for a in archivos {
        res.extend(a.datos);
        alinear(&mut res);
    }
    Ok(res)
}
