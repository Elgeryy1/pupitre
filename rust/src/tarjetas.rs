//! Tarjetas gráficas que se pueden ceder enteras. Solo se lee de `/sys`: nunca se escribe en él ni se suelta,
//! descarga o reinicia nada. Ceder una es cosa de quien administra el servidor, al encenderlo.
use std::{
    fs,
    path::{Path, PathBuf},
};

/// El único controlador con el que un aparato está apartado para máquinas.
const APARTADO: &str = "vfio-pci";

/// Un grupo IOMMU con al menos una gráfica: es lo que se cede, todo junto.
pub struct Tarjeta {
    /// La de la primera gráfica del grupo.
    pub direccion: String,
    pub nombre: String,
    /// Lo que se le pasa a la máquina: todo el grupo menos los puentes.
    pub van: Vec<String>,
    /// Por qué no se puede ceder.
    pub motivo: Option<String>,
}

/// `0000:01:00.0`: dominio, bus, ranura y función. Nada más pasa por una dirección.
pub fn partes(s: &str) -> Option<(u16, u8, u8, u8)> {
    let b = s.as_bytes();
    let bien = b.len() == 12
        && b.iter().enumerate().all(|(n, &x)| match n {
            4 | 7 => x == b':',
            10 => x == b'.',
            _ => x.is_ascii_digit() || (b'a'..=b'f').contains(&x),
        });
    let h = |r: std::ops::Range<usize>| u16::from_str_radix(s.get(r)?, 16).ok();
    if !bien {
        return None;
    }
    let (ranura, funcion) = (h(8..10)?, h(11..12)?);
    (ranura < 32 && funcion < 8).then_some((h(0..4)?, h(5..7)? as u8, ranura as u8, funcion as u8))
}

/// Al desarrollar, las pruebas ponen un `/sys` de mentira.
fn raiz() -> PathBuf {
    #[cfg(debug_assertions)]
    if let Some(r) = std::env::var_os("VDI_PRUEBA_SYS") {
        return r.into();
    }
    "/sys".into()
}

pub fn leer() -> Vec<Tarjeta> {
    en(&raiz())
}

struct Aparato {
    direccion: String,
    clase: u32,
    id: String,
    controlador: Option<String>,
}

fn aparato(pci: &Path, direccion: &str) -> Option<Aparato> {
    partes(direccion)?;
    let d = pci.join(direccion);
    let numero = |f: &str| {
        let s = fs::read_to_string(d.join(f)).ok()?;
        u32::from_str_radix(s.trim().strip_prefix("0x")?, 16).ok()
    };
    Some(Aparato {
        direccion: direccion.into(),
        clase: numero("class")?,
        id: format!("{:04x}:{:04x}", numero("vendor")?, numero("device")?),
        controlador: fs::read_link(d.join("driver"))
            .ok()
            .and_then(|x| Some(x.file_name()?.to_str()?.to_owned())),
    })
}

fn nombres(carpeta: &Path) -> Vec<String> {
    let mut l: Vec<_> = fs::read_dir(carpeta)
        .into_iter()
        .flatten()
        .filter_map(|x| x.ok()?.file_name().into_string().ok())
        .collect();
    l.sort();
    l
}

fn grafica(a: &Aparato) -> bool {
    a.clase >> 16 == 0x03
}
/// Los puentes se quedan con el sistema.
fn puente(a: &Aparato) -> bool {
    matches!(a.clase >> 8, 0x0600 | 0x0604)
}

pub fn en(sys: &Path) -> Vec<Tarjeta> {
    let pci = sys.join("bus/pci/devices");
    let mut vistos = std::collections::BTreeSet::new();
    let mut res = vec![];
    for direccion in nombres(&pci) {
        let Some(a) = aparato(&pci, &direccion).filter(grafica) else {
            continue;
        };
        if vistos.contains(&direccion) {
            continue;
        }
        let pantalla = fs::read_to_string(pci.join(&direccion).join("boot_vga"))
            .is_ok_and(|x| x.trim() == "1");
        let marca = match &a.id[..4] {
            "10de" => "NVIDIA",
            "1002" => "AMD",
            "8086" => "Intel",
            _ => "Gráfica",
        };
        let nombre = format!("{marca} {} en {direccion}", a.id);
        let grupo = nombres(&pci.join(&direccion).join("iommu_group/devices"));
        let mut van = vec![];
        let mut motivo = grupo.is_empty().then(|| {
            "El servidor no tiene la IOMMU activada, así que no se puede apartar.".to_owned()
        });
        let mio = |x: &Aparato| x.controlador.as_deref() == Some(APARTADO);
        if !mio(&a) {
            motivo.get_or_insert_with(|| match &a.controlador {
                Some(c) if pantalla => {
                    format!("La está usando el sistema para la pantalla, con el controlador «{c}».")
                }
                Some(c) => format!("La está usando el sistema, con el controlador «{c}»."),
                None => "No está reservada para máquinas: le falta el controlador vfio-pci.".into(),
            });
        }
        for otro in &grupo {
            vistos.insert(otro.clone());
            // Lo que no se puede leer no se da por bueno.
            let Some(x) = aparato(&pci, otro) else {
                motivo.get_or_insert_with(|| "No se puede leer todo su grupo IOMMU.".into());
                continue;
            };
            if puente(&x) {
                continue;
            }
            if !mio(&x) {
                motivo.get_or_insert_with(|| {
                    format!(
                        "Su grupo IOMMU está incompleto: {otro} no está reservado para máquinas{}.",
                        x.controlador
                            .as_ref()
                            .map(|c| format!(" (lo usa «{c}»)"))
                            .unwrap_or_default()
                    )
                });
            }
            van.push(x.direccion);
        }
        res.push(Tarjeta {
            direccion,
            nombre,
            van,
            motivo,
        });
    }
    res
}

#[cfg(test)]
mod pruebas {
    #[test]
    fn solo_direcciones_pci() {
        assert_eq!(super::partes("0000:01:1f.7"), Some((0, 1, 31, 7)));
        for mala in [
            "0000:01:00.8",
            "0000:01:20.0",
            "0000:01:00",
            "0000:0A:00.0",
            "../../../etc",
            "0000:01:00.0 ",
            "+000:01:00.0",
            "0000:01:00.0/x",
        ] {
            assert_eq!(super::partes(mala), None, "{mala}");
        }
    }
}
