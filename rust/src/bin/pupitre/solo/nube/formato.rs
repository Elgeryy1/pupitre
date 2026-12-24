//! El archivo que describe las máquinas. Formato propio, por líneas, para decir en qué línea está cada error.
use std::collections::HashMap;

/// Máquinas que puede describir un archivo.
pub(super) const POR_ARCHIVO: i64 = 10;
/// Tamaño máximo del texto, en bytes y en líneas.
pub(super) const BYTES: usize = 8 * 1024;
const LINEAS: usize = 200;
const FALLOS: usize = 20;
const CLAVES: &str = "plantilla, memoria, procesadores, red y cuántas";
const MEMORIAS: [i64; 7] = [1024, 1536, 2048, 3072, 4096, 6144, 8192];

#[derive(Debug, PartialEq)]
pub(super) struct Fallo {
    pub linea: usize,
    pub texto: String,
}

#[derive(Debug, PartialEq, Clone)]
pub(super) struct Bloque {
    pub nombre: String,
    pub linea: usize,
    /// El nombre o el código de la plantilla, y la línea donde se escribió.
    pub plantilla: (String, usize),
    pub ram: i64,
    pub cpu: i64,
    pub red: &'static str,
    pub cuantas: i64,
}

impl Bloque {
    /// Con varias, «web-1», «web-2»… Con una sola, «web».
    pub fn nombre_de(&self, numero: i64) -> String {
        if self.cuantas == 1 {
            self.nombre.clone()
        } else {
            format!("{}-{numero}", self.nombre)
        }
    }
}

/// Mayúsculas y tildes no cambian una palabra del formato.
fn llana(s: &str) -> String {
    s.to_lowercase()
        .chars()
        .map(|c| match c {
            'á' => 'a',
            'é' => 'e',
            'í' => 'i',
            'ó' => 'o',
            'ú' => 'u',
            x => x,
        })
        .collect()
}

fn nombre_valido(s: &str) -> bool {
    (1..=30).contains(&s.chars().count())
        && s.chars().all(|c| c.is_alphanumeric() || "-_".contains(c))
        && s.chars().next().is_some_and(char::is_alphanumeric)
}

fn memoria(s: &str) -> Option<i64> {
    let s = llana(s).replace(' ', "").replace(',', ".");
    let (n, unidad) = match s.find(|c: char| c.is_alphabetic()) {
        Some(i) => s.split_at(i),
        None => (s.as_str(), ""),
    };
    let n: f64 = n.parse().ok()?;
    let mib = match unidad {
        "gb" | "g" => n * 1024.,
        "mb" | "m" => n,
        // Sin unidad: un número pequeño son GB y uno grande, MB.
        "" if n <= 64. => n * 1024.,
        "" => n,
        _ => return None,
    };
    MEMORIAS.into_iter().find(|m| *m as f64 == mib)
}

struct Abierto {
    nombre: String,
    linea: usize,
    plantilla: Option<(String, usize)>,
    ram: i64,
    cpu: i64,
    red: &'static str,
    cuantas: i64,
    dichas: Vec<String>,
}

/// Los bloques, o todo lo que hay que arreglar.
pub(super) fn leer(texto: &str) -> Result<Vec<Bloque>, Vec<Fallo>> {
    let mut fallos = vec![];
    let mal = |fallos: &mut Vec<Fallo>, linea, texto: String| {
        if fallos.len() < FALLOS {
            fallos.push(Fallo { linea, texto });
        }
    };
    if texto.len() > BYTES || texto.lines().count() > LINEAS {
        return Err(vec![Fallo {
            linea: 0,
            texto: format!("El archivo es demasiado grande: {LINEAS} líneas como mucho."),
        }]);
    }
    let mut abiertos: Vec<Abierto> = vec![];
    for (i, cruda) in texto.lines().enumerate() {
        let (linea, resto) = (i + 1, cruda.trim().trim_start_matches('\u{feff}'));
        if resto.is_empty() || resto.starts_with('#') {
            continue;
        }
        if resto.chars().any(|c| c.is_control() && c != '\t') {
            mal(
                &mut fallos,
                linea,
                "Hay un carácter que no se puede leer.".into(),
            );
            continue;
        }
        let mut palabras = resto.split_whitespace();
        let primera = palabras.next().unwrap_or_default();
        if llana(primera).trim_end_matches(':') == "maquina" {
            let nombre = resto[primera.len()..].trim().trim_end_matches(':').trim();
            if !nombre_valido(nombre) {
                mal(&mut fallos, linea, "Pon después de «maquina» un nombre de hasta 30 letras, números o guiones, sin espacios. Por ejemplo: maquina web".into());
            }
            abiertos.push(Abierto {
                nombre: nombre.to_owned(),
                linea,
                plantilla: None,
                ram: 2048,
                cpu: 2,
                red: "internet",
                cuantas: 1,
                dichas: vec![],
            });
            continue;
        }
        let Some((clave, valor)) = resto.split_once(':') else {
            mal(
                &mut fallos,
                linea,
                "No entiendo esta línea. Escribe «maquina nombre» o «clave: valor».".into(),
            );
            continue;
        };
        let (dicha, valor) = (llana(clave.trim()), valor.trim());
        let Some(b) = abiertos.last_mut() else {
            mal(
                &mut fallos,
                linea,
                "Antes de esto falta una línea «maquina nombre».".into(),
            );
            continue;
        };
        if !matches!(
            dicha.as_str(),
            "plantilla" | "memoria" | "procesadores" | "red" | "cuantas"
        ) {
            mal(
                &mut fallos,
                linea,
                format!(
                    "No conozco «{}». Lo que se puede poner es: {CLAVES}.",
                    clave.trim()
                ),
            );
            continue;
        }
        if b.dichas.contains(&dicha) {
            mal(
                &mut fallos,
                linea,
                format!("«{}» ya está puesto en esta máquina.", clave.trim()),
            );
            continue;
        }
        b.dichas.push(dicha.clone());
        if valor.is_empty() {
            mal(
                &mut fallos,
                linea,
                format!("Falta el valor de «{}».", clave.trim()),
            );
            continue;
        }
        match dicha.as_str() {
            "plantilla" => {
                b.plantilla = Some((
                    valor.split_whitespace().collect::<Vec<_>>().join(" "),
                    linea,
                ))
            }
            "memoria" => match memoria(valor) {
                Some(m) => b.ram = m,
                None => mal(
                    &mut fallos,
                    linea,
                    "La memoria puede ser 1, 1,5, 2, 3, 4, 6 u 8 GB.".into(),
                ),
            },
            "procesadores" => match valor.parse() {
                Ok(n @ 1..=4) => b.cpu = n,
                _ => mal(&mut fallos, linea, "Los procesadores van de 1 a 4.".into()),
            },
            "red" => match llana(valor).as_str() {
                "internet" => b.red = "internet",
                "aislada" => b.red = "aislada",
                _ => mal(
                    &mut fallos,
                    linea,
                    "La red es «internet» o «aislada».".into(),
                ),
            },
            _ => match valor.parse() {
                Ok(n) if (1..=POR_ARCHIVO).contains(&n) => b.cuantas = n,
                _ => mal(
                    &mut fallos,
                    linea,
                    format!("«cuántas» va de 1 a {POR_ARCHIVO}."),
                ),
            },
        }
    }
    let mut bloques = vec![];
    let (mut nombres, mut total) = (HashMap::new(), 0);
    for a in abiertos {
        let Some(plantilla) = a.plantilla else {
            if !a.dichas.iter().any(|d| d == "plantilla") {
                mal(
                    &mut fallos,
                    a.linea,
                    format!("A «{}» le falta la línea «plantilla: nombre».", a.nombre),
                );
            }
            continue;
        };
        let b = Bloque {
            nombre: a.nombre,
            linea: a.linea,
            plantilla,
            ram: a.ram,
            cpu: a.cpu,
            red: a.red,
            cuantas: a.cuantas,
        };
        total += b.cuantas;
        if total > POR_ARCHIVO && total - b.cuantas <= POR_ARCHIVO {
            mal(
                &mut fallos,
                b.linea,
                format!("Un archivo describe {POR_ARCHIVO} máquinas como mucho."),
            );
        }
        // El propio nombre del bloque cuenta: es lo que lo distingue de una vez para otra.
        let mut suyos: Vec<String> = (1..=b.cuantas).map(|n| llana(&b.nombre_de(n))).collect();
        if b.cuantas > 1 {
            suyos.push(llana(&b.nombre));
        }
        for n in suyos {
            if let Some(otra) = nombres.insert(n.clone(), b.linea)
                && otra != b.linea
            {
                mal(
                    &mut fallos,
                    b.linea,
                    format!("El nombre «{n}» ya sale en la línea {otra}."),
                );
                break;
            }
        }
        bloques.push(b);
    }
    if fallos.is_empty() {
        Ok(bloques)
    } else {
        fallos.sort_by_key(|f| f.linea);
        Err(fallos)
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn lineas(t: &str) -> Vec<usize> {
        leer(t).map_or_else(|f| f.iter().map(|f| f.linea).collect(), |_| vec![])
    }

    #[test]
    fn lee_con_tildes_sangrias_y_valores_de_fabrica() {
        let l = leer("# mi nube\n\nMáquina web\n  plantilla:  Ubuntu   24.04\n\nmaquina bd\nplantilla: x\nmemoria: 1,5 GB\nprocesadores: 1\nred: AISLADA\ncuantas: 2\n").unwrap();
        assert_eq!(
            (
                l[0].nombre.as_str(),
                l[0].plantilla.0.as_str(),
                l[0].ram,
                l[0].cpu,
                l[0].red,
                l[0].cuantas
            ),
            ("web", "Ubuntu 24.04", 2048, 2, "internet", 1)
        );
        assert_eq!(
            (l[1].ram, l[1].cpu, l[1].red, l[1].nombre_de(2)),
            (1536, 1, "aislada", "bd-2".into())
        );
        assert_eq!(leer("").unwrap(), vec![]);
        for (t, m) in [
            ("2", 2048),
            ("2048", 2048),
            ("2048 MB", 2048),
            ("8gb", 8192),
        ] {
            assert_eq!(memoria(t), Some(m), "{t}");
        }
        for t in ["0", "5 GB", "2 TB", "mucha", "-2", "NaN", "inf"] {
            assert_eq!(memoria(t), None, "{t}");
        }
    }

    #[test]
    fn dice_la_linea_de_cada_error() {
        assert_eq!(lineas("plantilla: x"), [1]);
        assert_eq!(lineas("maquina a b\nplantilla: x"), [1]);
        assert_eq!(
            lineas(
                "maquina a\nplantilla: x\nmemoria: 7 GB\nramm: 1\nprocesadores: 9\ncuántas: 100\nred: wifi\nsuelta"
            ),
            [3, 4, 5, 6, 7, 8]
        );
        assert_eq!(lineas("maquina a\nmemoria: 2"), [1]);
        assert_eq!(lineas("maquina a\nplantilla: x\nplantilla: y"), [3]);
        assert_eq!(
            lineas("maquina a\nplantilla: x\nmaquina A\nplantilla: x"),
            [3]
        );
        assert_eq!(
            lineas("maquina a\nplantilla: x\ncuantas: 2\nmaquina a-2\nplantilla: x"),
            [4]
        );
        assert_eq!(
            lineas("maquina a\nplantilla: x\ncuantas: 6\nmaquina b\nplantilla: x\ncuantas: 6"),
            [4]
        );
        assert_eq!(lineas(&"#\n".repeat(LINEAS + 1)), [0]);
        assert_eq!(lineas(&"maquina a\nx\n".repeat(60)).len(), FALLOS);
    }
}
