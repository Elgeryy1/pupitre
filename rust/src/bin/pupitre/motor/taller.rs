//! Lo que hace falta antes de encender: el segundo disco, el firmware con logotipo, las variables UEFI y los puertos de las redes de
//! prácticas. Traduce `Motor.definicion`, el `Taller` de `vdi/hardware.py` y `Redes.dominio`.
use super::{
    almacen::{Almacen, MARCA, cerrar, sin_carpeta},
    firmware,
    kvm::Definir,
    maquinas::{Maquinas, Res},
};
use crate::{
    solo::{enchufes, motor::propio},
    xml::ficha::{self, Real},
};
use rusqlite::Connection;
use std::{
    collections::BTreeSet,
    sync::{Arc, Mutex},
};

/// Coge la base, hace algo corto con ella dentro de una transacción y la suelta. Dentro nunca se habla con libvirt.
/// En el portal, al soltarla se entera el conmutador.
pub type ConBase = Arc<dyn Fn(&mut dyn FnMut(&Connection) -> Res<()>) -> Res<()> + Send + Sync>;

/// Con «base-» lo quita `desinstalar.sh`. Lo comparten las instalaciones del mismo servidor.
const CON_LOGO: &str = "base-uefi-";
const CLASES: [&str; 2] = ["uefi", "segura"];

/// Lo que dice la base de un escritorio que se va a encender.
#[derive(PartialEq)]
struct Pedido {
    id: String,
    volumen: String,
    disco2: String,
    disco2_gb: i64,
    firmware: String,
    nvram: String,
    /// Las variables de su plantilla.
    de_plantilla: String,
    tpm: bool,
}
impl Pedido {
    fn leer(bd: &Connection, uuid: &str) -> Res<Self> {
        Ok(bd.query_row(
            "SELECT e.id,e.volumen,e.disco2,e.disco2_gb,e.firmware,e.nvram,coalesce(p.nvram,''),e.tpm FROM escritorios e JOIN plantillas p ON p.id=e.plantilla WHERE e.uuid=?",
            [uuid],
            |f| {
                Ok(Self {
                    id: f.get(0)?,
                    volumen: f.get(1)?,
                    disco2: f.get(2)?,
                    disco2_gb: f.get(3)?,
                    firmware: f.get(4)?,
                    nvram: f.get(5)?,
                    de_plantilla: f.get(6)?,
                    tpm: f.get(7)?,
                })
            },
        )?)
    }
}

/// Las réplicas comparten lo que ya se ha probado.
#[derive(Clone)]
pub struct Taller {
    pub(super) m: Maquinas,
    pub(super) a: Almacen,
    /// Firmware ya comprobado. Solo uno lo hace a la vez.
    probados: Arc<Mutex<BTreeSet<String>>>,
}
impl Taller {
    pub fn nuevo(m: Maquinas, a: Almacen) -> Self {
        let probados = Arc::default();
        Self { m, a, probados }
    }
    fn nuestro(&self, nombre: &str) -> Res<()> {
        if !propio(self.m.prefijo(), nombre) {
            return Err("Volumen ajeno.".into());
        }
        Ok(())
    }
    fn esta(&self, nombre: &str) -> Res<bool> {
        Ok(self.a.nombres()?.iter().any(|n| n == nombre))
    }

    /// Nombre del OVMF de Ubuntu con nuestro logotipo. Se rehace solo cuando Ubuntu lo actualiza.
    fn con_logo(&self, clase: &str) -> Res<String> {
        let f = ficha::firmware(clase).ok_or("Falta el firmware de Ubuntu o el logotipo.")?;
        let mut probados = cerrar(&self.probados);
        if self.esta(&f.nombre)? {
            if probados.contains(&f.nombre) {
                return Ok(f.nombre);
            }
            // Si no se puede leer no se sabe si está mal: no se borra.
            let largo = i64::try_from(f.original.len())?;
            let vale = self.a.ficha(&f.nombre)?.capacidad == largo && {
                let dato = self.a.leer(&f.nombre, 0, largo)?;
                firmware::comprobar(&f.original, &dato, &f.logo).is_ok()
            };
            if vale {
                probados.insert(f.nombre.clone());
                return Ok(f.nombre);
            }
            if self.m.firmwares()?.contains(&f.nombre) {
                return Err("El firmware guardado está mal y lo usa una máquina.".into());
            }
            self.a.borrar_disco(&f.nombre, true)?; // se quedó a medio escribir
        }
        let dato = firmware::con_logo(&f.original, &f.logo)?;
        self.a.crudo_con(&f.nombre, &dato, true)?;
        probados.insert(f.nombre.clone());
        Ok(f.nombre)
    }
    /// Si algo falla se arranca con el original.
    pub fn firmware(&self, clase: &str) -> String {
        match self.con_logo(clase) {
            Ok(n) => self.m.ruta(&n),
            Err(e) => {
                eprintln!("Firmware con logotipo ({clase}): se usa el de Ubuntu. {e}");
                ficha::ovmf(clase, "CODE")
            }
        }
    }
    /// Deja hechos los dos y borra los de versiones anteriores que ya no usa ninguna máquina, sea o no del portal.
    /// Si algo no se puede saber, no se borra ninguno.
    pub fn renovar_firmware(&self) -> Res<()> {
        let buenos = CLASES.map(|c| self.con_logo(c));
        let buenos = buenos.into_iter().collect::<Res<BTreeSet<_>>>()?;
        let en_uso = self.m.firmwares()?;
        for n in self.a.nombres()? {
            if n.starts_with(CON_LOGO) && !buenos.contains(&n) && !en_uso.contains(&n) {
                self.a.borrar_disco(&n, true)?;
            }
        }
        Ok(())
    }
    /// Variables UEFI de esta generación del disco. Si no están, el equipo es nuevo o se ha restaurado: el TPM también empieza de cero.
    fn variables(&self, uuid: &str, p: &Pedido) -> Res<()> {
        let n = &p.nvram;
        self.nuestro(n)?;
        let mut esta = self.esta(n)?;
        if esta && self.a.leer(n, 0, MARCA as i64)?.iter().all(|b| *b == 0) {
            self.a.borrar_disco(n, false)?; // se quedó a medio escribir
            esta = false;
        }
        if esta {
            return Ok(());
        }
        if p.tpm {
            self.m.olvidar_tpm(uuid)?;
        }
        if !p.de_plantilla.is_empty() && self.esta(&p.de_plantilla)? {
            return self.a.copiar_crudo(&p.de_plantilla, n);
        }
        let dato = std::fs::read(ficha::ovmf(&p.firmware, "VARS"))?;
        self.a.crudo_con(n, &dato, false)
    }
    /// Todo lo que toca libvirt. Se puede repetir.
    fn preparar(&self, uuid: &str, p: &Pedido) -> Res<Real> {
        self.nuestro(&p.volumen)?;
        let disco = self.a.ficha(&p.volumen)?;
        if !p.disco2.is_empty() {
            self.nuestro(&p.disco2)?;
            self.a.disco_vacio(&p.disco2, p.disco2_gb)?;
        }
        let mut codigo = None;
        if p.firmware != "bios" {
            codigo = Some(self.firmware(&p.firmware));
            self.variables(uuid, p)?;
        }
        // Los que están en un almacén de más van con su ruta.
        let mut sitios = std::collections::BTreeMap::new();
        for v in [&p.volumen, &p.disco2] {
            if !v.is_empty() && self.a.almacenes().donde(v).is_some() {
                sitios.insert(v.clone(), self.a.ficha(v)?.ruta);
            }
        }
        Ok(Real {
            sitios,
            carpeta: self.m.carpeta().into(),
            disco: disco.ruta,
            base: disco.base,
            codigo,
        })
    }
    /// La definición de verdad de un escritorio, como `Motor.definicion`. En cada intento se eligen otra vez los puertos.
    pub fn definir(self, base: ConBase) -> Definir {
        Arc::new(move |uuid| {
            let mut pedido = None;
            base(&mut |bd| {
                pedido = Some(Pedido::leer(bd, uuid)?);
                Ok(())
            })?;
            let pedido = pedido.ok_or("Falta el escritorio.")?;
            let real = self.preparar(uuid, &pedido)?;
            let mut xml = String::new();
            base(&mut |bd| {
                if Pedido::leer(bd, uuid)? != pedido {
                    return Err("El escritorio ha cambiado mientras se preparaba.".into());
                }
                if let Some(motivo) = enchufes::reservar(bd, &pedido.id)? {
                    return Err(motivo.into());
                }
                xml = ficha::definir(bd, &pedido.id, self.m.prefijo(), Some(&real))?;
                Ok(())
            })?;
            self.m.filtro_puente(&xml)?;
            Ok(xml)
        })
    }
}

impl Maquinas {
    /// El firmware de todas las máquinas de este libvirt, sean o no del portal. Falla si alguna no se puede leer.
    fn firmwares(&self) -> Res<BTreeSet<String>> {
        let l = self.definiciones()?;
        let rutas = l.iter().filter_map(|x| {
            let t = x.get_child("os")?.get_child("loader")?.get_text()?;
            Some(sin_carpeta(t.trim()).to_owned())
        });
        Ok(rutas.collect())
    }
}
