//! Una copia solo vale si se puede volver a usar: se recupera un escritorio en una máquina aparte. Sigue a `vdi/autocomprobacion.py`.
//! Encenderla es cosa de `cuidado.rs`.
use super::*;
use crate::motor::real::Kvm;
use formato::{Disco, Lee};
use sesion::consultas::filas;
use std::collections::BTreeMap;

/// Los equipos que se pueden probar: arrancan sin nada más que su disco.
pub(in crate::solo) struct Candidato {
    pub id: String,
    pub equipo: BTreeMap<&'static str, String>,
    disco: Disco,
    base: Option<Disco>,
    largo: u64,
}
impl Candidato {
    pub fn con_base(&self) -> bool {
        self.base.is_some()
    }
    /// Lo que tiene que quedar libre en el almacén.
    pub fn cabe(&self, libre: i64) -> bool {
        let falta = self.largo.saturating_add(self.largo / 5) + 5 * GIB;
        falta < libre.max(0) as u64
    }
}
pub(in crate::solo) struct Ultima {
    pub carpeta: PathBuf,
    pub cuando: f64,
    pub candidatos: Vec<Candidato>,
    pub(super) clave: Option<Clave>,
}
impl Ultima {
    pub(in crate::solo) fn clave(&self) -> Option<&Clave> {
        self.clave.as_ref()
    }
}
/// Cómo queda la comprobación si no se llega a encender nada: «luego» o «mal», y por qué.
type Sin<T> = Result<T, (&'static str, String)>;
fn luego<T>(s: &str) -> Sin<T> {
    Err(("luego", s.into()))
}

/// De serie, y lo que un escritorio pasa a su plantilla. Sin Windows ni UEFI: necesitan más memoria y otros archivos.
fn probables(l: &[Value], discos: &BTreeMap<&str, &Disco>) -> Vec<Candidato> {
    let uno = |x: &Value| {
        let dato = |k: &str, serie: &str| match &x[k] {
            Value::Null => serie.to_owned(),
            v => v.as_str().unwrap_or("?").to_owned(),
        };
        let disco = *discos.get(x["volumen"].as_str()?)?;
        let base = match &disco.base {
            Some(b) => Some(*discos.get(b.as_str()).filter(|b| b.base.is_none())?),
            None => None,
        };
        let vale = dato("firmware", "bios") == "bios"
            && recursos::vacio(&x["tpm"])
            && matches!(dato("so", "").as_str(), "" | "linux");
        vale.then(|| {
            Some(Candidato {
                id: x["id"].as_str()?.to_owned(),
                equipo: [
                    ("so", ""),
                    ("disco_bus", "virtio"),
                    ("tarjeta_red", "virtio"),
                    ("video", "virtio"),
                ]
                .into_iter()
                .map(|(k, serie)| (k, dato(k, serie)))
                .collect(),
                largo: disco.archivo.largo + base.map_or(0, |b| b.archivo.largo),
                disco: disco.clone(),
                base: base.cloned(),
            })
        })?
    };
    l.iter().filter_map(uno).collect()
}
/// Un qcow2 lleva escrita la ruta de su base en el primer bloque: aquí se llama de otra manera.
fn con_base<R: Read>(mut f: R, ruta: &str) -> Res<impl Read + use<R>> {
    let mut b = Vec::new();
    f.by_ref().take(1 << 20).read_to_end(&mut b)?;
    let numero = |r: std::ops::Range<usize>| {
        let n = b.get(r)?.iter().fold(0u64, |n, x| n << 8 | u64::from(*x));
        usize::try_from(n).ok()
    };
    let nuevo = ruta.as_bytes();
    let hueco = || {
        let (sitio, largo, bits) = (numero(8..16)?, numero(16..20)?, numero(20..24)?);
        let tope = b
            .len()
            .min(1 << u32::try_from(bits).ok().filter(|n| *n < 32)?);
        let fin = sitio.checked_add(largo.max(nuevo.len()))?;
        let vale = b.starts_with(b"QFI\xfb") && sitio > 0 && fin <= tope;
        // Si la ruta nueva es más larga, no puede pisar nada.
        (vale && b[(sitio + largo).min(fin)..fin].iter().all(|x| *x == 0)).then_some(sitio..fin)
    };
    let Some(hueco) = hueco() else {
        return conflicto("No se puede cambiar la base de un disco de la copia.");
    };
    b[hueco.clone()].fill(0);
    b[hueco.start..hueco.start + nuevo.len()].copy_from_slice(nuevo);
    b[16..20].copy_from_slice(&u32::try_from(nuevo.len()).unwrap_or(0).to_be_bytes());
    Ok(io::Cursor::new(b).chain(f))
}

impl PortalSolo {
    /// La última copia y qué se puede probar de ella: primero lo que hace más que no se prueba, y de eso lo que menos ocupa.
    pub(in crate::solo) fn ultima_copia(&self) -> Sin<Ultima> {
        if self.copias.hay_trabajo() {
            return luego("Hay una tarea de copias en marcha.");
        }
        let ilegible = |_| {
            (
                "luego",
                "No se ha podido leer la última copia de seguridad.".into(),
            )
        };
        let carpeta = self
            .carpeta_de_copias()
            .and_then(|c| Ok(formato::todas(&c)?.into_iter().next()))
            .map_err(ilegible)?;
        let Some(d) = carpeta else {
            return luego("Todavía no hay ninguna copia de seguridad.");
        };
        let leer = || -> Res<_> {
            let m = Manifiesto::leer(&d)?;
            let corte = AtomicBool::new(false);
            let marcha = Marcha {
                corte: &corte,
                sigue: &|_| (),
            };
            let clave = self.copias.clave_de(&m)?;
            let bd = recuperar::leer_base(&d, &m, &marcha, clave.as_ref())?;
            let escritorios = filas(&bd, "SELECT * FROM escritorios", [])?;
            let mut plantillas = filas(&bd, "SELECT * FROM plantillas", [])?;
            for x in &mut plantillas {
                let equipo = x["equipo"].as_str().filter(|s| !s.is_empty());
                let mut y: Value = serde_json::from_str(equipo.unwrap_or("{}"))?;
                if !y.is_object() {
                    return conflicto("La copia no está bien.");
                }
                (y["id"], y["volumen"]) = (x["id"].take(), x["volumen"].take());
                *x = y;
            }
            Ok((m, escritorios, plantillas, clave))
        };
        let (m, escritorios, plantillas, clave) = leer().map_err(|e| {
            eprintln!("comprobar la última copia: {e}");
            if !d.is_dir() {
                let ido = "No se ha podido leer la última copia de seguridad.";
                return ("luego", ido.to_owned());
            }
            let roto = "La última copia está dañada: no se pueden leer sus cuentas. Haz otra.";
            ("mal", roto.to_owned())
        })?;
        let discos = m.discos.iter().map(|d| (d.volumen.as_str(), d)).collect();
        let mut candidatos = probables(&escritorios, &discos);
        if candidatos.is_empty() {
            candidatos = probables(&plantillas, &discos);
        }
        let hechas = self
            .estado()
            .and_then(|e| ajuste(&e.bd.0, "copia_probada"))
            .unwrap_or_default();
        let hechas = hechas.as_array().cloned().unwrap_or_default();
        candidatos.sort_by_cached_key(|c| {
            let hace = hechas.iter().position(|i| *i == *c.id);
            (std::cmp::Reverse(hace.unwrap_or(usize::MAX)), c.largo)
        });
        Ok(Ultima {
            carpeta: d,
            cuando: m.cuando,
            candidatos,
            clave,
        })
    }
    /// Deja listos los discos de la máquina de prueba. También la base sale de la copia: se prueba que con ella basta.
    pub(in crate::solo) fn traer_prueba(
        k: &mut Kvm,
        de: &Path,
        x: &Candidato,
        (volumen, base): (&str, &str),
        corte: &AtomicBool,
        sigue: &(dyn Fn(u64) + Sync),
        clave: Option<&Clave>,
    ) -> Result<(), Error> {
        let marcha = Marcha { corte, sigue };
        if let Some(b) = &x.base {
            k.recibir(base, &mut Lee::nuevo(de, &b.archivo, &marcha, clave)?, None)?;
            k.incorporar(base, b.capacidad, None)?;
        }
        let mut datos = Lee::nuevo(de, &x.disco.archivo, &marcha, clave)?;
        let suya = x.base.as_ref().map(|_| base);
        if suya.is_some() {
            let mut datos = con_base(datos, &k.ruta(base))?;
            k.recibir(volumen, &mut datos, suya)?;
        } else {
            k.recibir(volumen, &mut datos, None)?;
        }
        k.incorporar(volumen, x.disco.capacidad, suya)
    }
}

#[test]
fn cambia_la_base_escrita() -> Res<()> {
    let hacer = |ruta: &[u8], despues: u8| {
        let mut b = vec![0; 70000];
        b[..4].copy_from_slice(b"QFI\xfb");
        b[14..16].copy_from_slice(&400u16.to_be_bytes());
        b[19] = ruta.len() as u8;
        b[23] = 16;
        b[400..400 + ruta.len()].copy_from_slice(ruta);
        b[400 + ruta.len()] = despues;
        b
    };
    for (antes, nueva) in [
        ("/a/vdi-base", "/a/b"),
        ("/a/b", "/almacen/vdi-prueba-g0.qcow2"),
    ] {
        let mut sale = Vec::new();
        con_base(&hacer(antes.as_bytes(), 0)[..], nueva)?.read_to_end(&mut sale)?;
        assert_eq!(sale, hacer(nueva.as_bytes(), 0));
    }
    // No hay sitio, no es un qcow2, no tiene base o la cabecera miente.
    assert!(con_base(&hacer(b"/a/b", 7)[..], "/a/larga").is_err());
    let mut raro = hacer(b"/a/b", 0);
    raro[23] = 200;
    assert!(con_base(&raro[..], "/a/c").is_err());
    raro[23] = 16;
    raro[8] = 255;
    assert!(con_base(&raro[..], "/a/c").is_err());
    assert!(con_base(&b"QFI\xfb"[..], "/a/c").is_err());
    assert!(con_base(&vec![0; 4096][..], "/a/c").is_err());
    Ok(())
}
