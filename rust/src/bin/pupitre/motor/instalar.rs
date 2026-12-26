//! Lo que `instalar.sh` y `desinstalar.sh` piden a Python: `Motor.preparar`, `Motor.importar_plantilla`, `Taller.renovar_firmware` y
//! `hardware.olvidar_todos`. Cada orden se puede repetir.
use super::{
    almacen::Almacen,
    maquinas::{Maquinas, Res},
    taller::Taller,
};
use crate::xml::redes::Configuracion;
use rusqlite::{Connection, OpenFlags};
use std::{
    fs::File,
    io::{BufReader, Read, Seek},
    path::Path,
};

const USO: &str = "\
Uso: pupitre instalar preparar
     pupitre instalar plantilla <archivo.qcow2>
     pupitre instalar minima <archivo.qcow2>
     pupitre instalar firmware
     pupitre instalar olvidar-tpm <prefijo> <portal.db>
La conexión con libvirt se da en PUPITRE_LIBVIRT, igual que al portal.";
/// La que busca el portal al arrancar (`BASE` en `vdi/web.py`).
pub(super) const FABRICA: &str = "base-debian13-xfce-2.qcow2";

/// `uri` nunca se deduce: la da quien lo ejecuta.
fn abrir(prefijo: Option<&str>) -> Res<Taller> {
    let uri = std::env::var("PUPITRE_LIBVIRT").unwrap_or_default();
    if uri.is_empty() {
        return Err("Falta PUPITRE_LIBVIRT, la dirección de libvirt.".into());
    }
    let (pozo, carpeta) = if cfg!(debug_assertions) && uri.starts_with("test:") {
        ("default-pool", "/default-pool")
    } else {
        (super::POZO, super::CARPETA)
    };
    let mut red = Configuracion::leer()?;
    if let Some(p) = prefijo {
        red.prefijo = p.into();
    }
    let a = Almacen::nuevo(&uri, pozo, &red.prefijo);
    Ok(Taller::nuevo(Maquinas::nuevas(&uri, pozo, carpeta, red), a))
}

pub fn orden(args: Vec<String>) -> Res<()> {
    let args: Vec<_> = args.iter().map(String::as_str).collect();
    match args[..] {
        ["preparar"] => {
            let hecho = abrir(None)?.m.preparar()?;
            let nada = "nada, ya estaba".to_owned();
            println!(
                "creado: {}",
                if hecho.is_empty() {
                    nada
                } else {
                    hecho.join(", ")
                }
            );
        }
        [que @ ("plantilla" | "minima"), ruta] => {
            let volumen = if que == "minima" {
                crate::solo::minimas::BASE
            } else {
                FABRICA
            };
            let nueva = plantilla_en(&abrir(None)?.a, Path::new(ruta), volumen)?;
            println!(
                "{}",
                if nueva {
                    "plantilla copiada y comprobada"
                } else {
                    "la plantilla ya estaba"
                }
            );
        }
        ["firmware"] => {
            let t = abrir(None)?;
            // Sin logotipo también se arranca: no impide instalar.
            if let Err(e) = t.renovar_firmware() {
                eprintln!("No se han podido renovar los firmwares con logotipo: {e}");
            }
            println!("UEFI: {} {}", t.firmware("uefi"), t.firmware("segura"));
        }
        ["olvidar-tpm", prefijo, base] => {
            let uuids = con_tpm(Path::new(base))?;
            if !uuids.is_empty() {
                olvidar(&abrir(Some(prefijo))?.m, &uuids)?;
            }
        }
        _ => return Err(USO.into()),
    }
    Ok(())
}

/// Sube la plantilla de fábrica y la vuelve a leer entera. Devuelve `false` si ya estaba.
#[cfg(test)]
pub(super) fn plantilla(a: &Almacen, ruta: &Path) -> Res<bool> {
    plantilla_en(a, ruta, FABRICA)
}
fn plantilla_en(a: &Almacen, ruta: &Path, volumen: &str) -> Res<bool> {
    let mut f =
        File::open(ruta).map_err(|e| format!("No se puede leer {}: {e}", ruta.display()))?;
    let mut marca = [0; 4];
    if f.read_exact(&mut marca).is_err() || marca != *b"QFI\xfb" {
        return Err("La plantilla tiene que ser un disco qcow2.".into());
    }
    f.rewind()?;
    let largo = i64::try_from(f.metadata()?.len())?;
    if a.nombres()?.iter().any(|n| n == volumen) {
        // Si se cortó al subirla, tiene su nombre pero le falta el final.
        if a.ficha(volumen)?.largo < largo {
            return Err(format!("{volumen} ya está en el almacén, pero es más corta que el archivo: se quedó a medias o es otra. No se ha tocado.").into());
        }
        return Ok(false);
    }
    a.prever(volumen, f.metadata()?.len());
    a.subir(volumen, &mut f, None, None, true)?;
    f.rewind()?;
    match a.leer_disco(volumen).and_then(|d| iguales(f, d)) {
        Ok(true) => Ok(true),
        r => {
            let motivo = r.err().map(|e| format!(" {e}")).unwrap_or_default();
            // La acaba de crear esta orden.
            Err(match a.borrar_disco(volumen, true) {
                Ok(()) => format!("La copia no coincide y se ha quitado.{motivo}"),
                Err(e) => {
                    format!("La copia no coincide y {volumen} no se ha podido quitar: {e}{motivo}")
                }
            }
            .into())
        }
    }
}
/// Lo guardado empieza por el archivo entero. Detrás puede llevar relleno.
fn iguales(f: impl Read, d: impl Read) -> Res<bool> {
    let (mut f, mut d) = (BufReader::with_capacity(1 << 20, f), d);
    let (mut a, mut b) = (vec![0; 1 << 20], vec![0; 1 << 20]);
    loop {
        let n = f.read(&mut a)?;
        if n == 0 {
            // Hasta el final: es cuando libvirt dice si la bajada ha ido bien.
            std::io::copy(&mut d, &mut std::io::sink())?;
            return Ok(true);
        }
        match d.read_exact(&mut b[..n]) {
            Ok(()) if a[..n] == b[..n] => {}
            Ok(()) => return Ok(false),
            Err(e) if e.kind() == std::io::ErrorKind::UnexpectedEof => return Ok(false),
            Err(e) => return Err(e.into()),
        }
    }
}

/// Las máquinas con TPM que apuntó esa instalación, y solo esas. Sin base no hay ninguna.
pub(super) fn con_tpm(base: &Path) -> Res<Vec<String>> {
    if !base.try_exists()? {
        return Ok(vec![]);
    }
    let bd = Connection::open_with_flags(base, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    let hay = "SELECT 1 FROM pragma_table_info('escritorios') WHERE name='tpm'";
    if !bd.prepare(hay)?.exists([])? {
        return Ok(vec![]);
    }
    let mut q = bd
        .prepare("SELECT uuid FROM escritorios WHERE tpm=1 UNION SELECT uuid FROM tpm_sobrantes")?;
    let l = q.query_map([], |f| f.get(0))?;
    Ok(l.collect::<rusqlite::Result<_>>()?)
}
/// Si con una no se puede, sigue con las demás y falla al final.
pub(super) fn olvidar(m: &Maquinas, uuids: &[String]) -> Res<()> {
    let mut mal = vec![];
    for u in uuids {
        if let Err(e) = m.olvidar_tpm(u) {
            mal.push(format!("No se ha podido olvidar el TPM de {u}: {e}"));
        }
    }
    if mal.is_empty() {
        return Ok(());
    }
    Err(mal.join("\n").into())
}
