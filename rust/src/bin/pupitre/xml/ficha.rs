//! La definición de un escritorio con lo que dice la base de datos. No abre discos ni reserva nada.
use super::*;
use rusqlite::{Connection, OptionalExtension};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::{fs, path::Path};

const CARPETA: &str = "/var/lib/libvirt/images/vdi";

/// Lo que solo se sabe al ir a encenderlo.
pub(crate) struct Real {
    /// La del almacén.
    pub carpeta: String,
    /// Los discos que no están en `carpeta`, con su ruta entera.
    pub sitios: std::collections::BTreeMap<String, String>,
    pub disco: String,
    /// La capa que tiene debajo, según el almacén: si no fuera esa, el disco se estropearía.
    pub base: Option<String>,
    pub codigo: Option<String>,
}
pub(crate) struct Firmware {
    pub nombre: String,
    pub original: Vec<u8>,
    pub logo: Vec<u8>,
}
/// Archivo de Ubuntu, `CODE` o `VARS`.
pub(crate) fn ovmf(clase: &str, parte: &str) -> String {
    let marca = if clase == "segura" { ".ms" } else { "" };
    format!("/usr/share/OVMF/OVMF_{parte}_4M{marca}.fd")
}
fn activo(v: &Value, k: &str, de_serie: bool) -> bool {
    v.get(k).map_or(de_serie, |v| v == true)
}

/// Van dentro del programa. El guion de Python solo cuenta para el nombre: así los dos usan el mismo volumen.
const LOGO: &[u8] = include_bytes!("../../../../../vdi/arranque.bmp");
const GUION: &[u8] = include_bytes!("../../../../../vdi/firmware.py");

/// OVMF con nuestro logotipo. Si falta algún archivo se arranca con el de Ubuntu.
pub(crate) fn firmware(clase: &str) -> Option<Firmware> {
    let original = fs::read(ovmf(clase, "CODE")).ok()?;
    let mut h = Sha256::new();
    h.update(Sha256::digest(&original));
    h.update(Sha256::digest(LOGO));
    h.update(GUION);
    let huella = base16ct::lower::encode_string(&h.finalize());
    let nombre = format!("base-uefi-{clase}-{}.fd", &huella[..16]);
    Some(Firmware {
        nombre,
        original,
        logo: LOGO.to_vec(),
    })
}

/// Nodo 3D que se puede compartir. Nunca una NVIDIA: suele ser de otra máquina.
fn grafica() -> Option<String> {
    if let Ok(fijo) = std::env::var("VDI_GRAFICA") {
        return (fijo.starts_with("/dev/dri/renderD") && Path::new(&fijo).exists()).then_some(fijo);
    }
    let mut nodos: Vec<_> = fs::read_dir("/sys/class/drm")
        .ok()?
        .filter_map(|x| x.ok()?.file_name().into_string().ok())
        .filter(|n| n.starts_with("renderD"))
        .collect();
    nodos.sort();
    nodos
        .into_iter()
        .find(|n| {
            fs::canonicalize(format!("/sys/class/drm/{n}/device/driver")).is_ok_and(|p| {
                ["amdgpu", "i915", "xe", "radeon"]
                    .iter()
                    .any(|x| p.ends_with(x))
            })
        })
        .map(|n| format!("/dev/dri/{n}"))
}

/// Sin `real` es una vista previa, que no crea ni reserva nada.
pub(crate) fn definir(
    bd: &Connection,
    id: &str,
    prefijo: &str,
    real: Option<&Real>,
) -> Result<String, Error> {
    let carpeta = real.map_or(CARPETA, |r| &r.carpeta);
    let disco = |nombre: &str| match real.and_then(|r| r.sitios.get(nombre)) {
        Some(ruta) => ruta.clone(),
        None => format!("{carpeta}/{nombre}"),
    };
    let ajuste = |k: &str| crate::sesion::ajuste(bd, k);
    let puerto =
        |k: &str| std::env::var(k).is_ok_and(|v| v.trim().parse::<u32>().is_ok_and(|n| n > 0));
    let (mut e, propios, limites, windows, base) = bd.query_row(
        "SELECT e.*,p.volumen de_base,coalesce(e.limites,'') sus_limites,coalesce(e.windows,'') preparado FROM escritorios e JOIN plantillas p ON p.id=e.plantilla WHERE e.id=?",
        [id],
        |f| {
            let discos = (f.get::<_, String>("disco2")?, f.get::<_, String>("nvram")?);
            Ok((
                Equipo {
                    id: id.into(),
                    generacion: f.get("generacion")?,
                    nombre: f.get("nombre")?,
                    uuid: f.get("uuid")?,
                    ram: f.get("ram")?,
                    cpu: f.get("cpu")?,
                    so: f.get("so")?,
                    firmware: f.get("firmware")?,
                    tpm: f.get("tpm")?,
                    codigo: None,
                    nvram: Some(disco(&discos.1)),
                    disco_bus: f.get("disco_bus")?,
                    disco: disco(&f.get::<_, String>("volumen")?),
                    base: None,
                    disco2: (!discos.0.is_empty()).then(|| disco(&discos.0)),
                    arranque: f.get("arranque")?,
                    medios: vec![],
                    preparar: None,
                    video: f.get("video")?,
                    grafica: None,
                    pci: vec![],
                    programa: false,
                    usb: false,
                    sonido: false,
                    pantallas: 1,
                    rdp: false,
                    entradas: false,
                    tarjeta_red: f.get("tarjeta_red")?,
                    red: f.get("red")?,
                    red_sitio: f.get::<_, u32>("red_sitio")? as usize,
                    tarjetas: vec![],
                    conmutador: 0,
                    examen: "todo".into(),
                    limites: f.get::<_, i64>("dueno")?.into(),
                },
                f.get::<_, String>("visores")?,
                f.get::<_, String>("sus_limites")?,
                f.get::<_, String>("preparado")?,
                (f.get::<_, String>("plantilla")?, f.get::<_, String>("de_base")?),
            ))
        },
    )?;
    if base.0 != "sin-plantilla" {
        e.base = Some(disco(&base.1));
    }
    if e.firmware != "bios" {
        e.codigo = firmware(&e.firmware).map(|f| disco(&f.nombre));
    }
    if let Some(r) = real {
        (e.disco, e.base, e.codigo) = (r.disco.clone(), r.base.clone(), r.codigo.clone());
    }
    let dueno = e.limites.as_i64().ok_or("Falta el dueño.")?;
    e.limites =
        serde_json::to_value(limites::de(bd, dueno, &limites).map_err(|_| "Revisa los límites.")?)?;

    let conectados = bd
        .prepare("SELECT m.id,m.tipo,m.volumen FROM escritorio_medios x JOIN medios m ON m.id=x.medio WHERE x.escritorio=? AND m.estado='listo' ORDER BY x.orden")?
        .query_map([id], |f| Ok((f.get::<_, String>(0)?, f.get(1)?, disco(&f.get::<_, String>(2)?))))?
        .collect::<rusqlite::Result<Vec<(_, String, _)>>>()?;
    if e.windows() && windows.is_empty() {
        let cd = ajuste("windows_cd")?;
        e.preparar = conectados
            .iter()
            .find(|m| cd["medio"] == m.0)
            .map(|m| m.2.clone());
    }
    e.medios = conectados.into_iter().map(|m| (m.1, m.2)).collect();

    let (general, propio) = (
        ajuste("visores")?,
        serde_json::from_str::<Value>(&propios).unwrap_or_default(),
    );
    e.programa = activo(&general, "programa", true)
        && activo(&propio, "programa", true)
        && puerto("VDI_PUERTO_SPICE");
    e.rdp =
        activo(&general, "rdp", true) && activo(&propio, "rdp", false) && puerto("VDI_PUERTO_RDP");
    e.usb = activo(&general, "usb", true);
    e.sonido = activo(&general, "sonido", true);
    e.pantallas = propio
        .get("pantallas")
        .map_or(Some(1), Value::as_u64)
        .and_then(|n| n.try_into().ok())
        .ok_or("Revisa las pantallas.")?;
    let entradas = ajuste("entradas")?;
    e.entradas = activo(&entradas, "ssh", false) || activo(&entradas, "web", false);

    e.tarjetas = bd
        .prepare("SELECT t.red,t.orden,t.mac,coalesce(n.puerto,0) FROM tarjetas t LEFT JOIN enchufes n ON n.escritorio=t.escritorio AND n.red=t.red WHERE t.escritorio=? ORDER BY t.orden,t.red")?
        .query_map([id], |f| {
            Ok(redes::Tarjeta {
                red: f.get(0)?,
                orden: f.get::<_, u32>(1)? as usize,
                mac: f.get(2)?,
                puerto: if real.is_some() { f.get(3)? } else { 0 },
                puente: String::new(),
                vlan: 0,
            })
        })?
        .collect::<rusqlite::Result<_>>()?;
    // Las redes del centro unidas a un puente. Una base de Python no tiene esa tabla.
    if bd
        .prepare("SELECT 1 FROM sqlite_master WHERE name='redes_centro'")?
        .exists([])?
    {
        for t in &mut e.tarjetas {
            if let Some(x) = bd
                .query_row(
                    "SELECT puente,vlan FROM redes_centro WHERE red=? AND puente<>''",
                    [t.red],
                    |f| Ok((f.get(0)?, f.get(1)?)),
                )
                .optional()?
            {
                (t.puente, t.vlan) = x;
            }
        }
    }
    e.conmutador = ajuste("conmutador")?
        .as_u64()
        .and_then(|n| n.try_into().ok())
        .unwrap_or(0);
    if real.is_some()
        && (e.tarjetas.iter().any(|t| t.puerto == 0) || !e.tarjetas.is_empty() && e.conmutador == 0)
    {
        return Err("Las redes de prácticas no están preparadas.".into());
    }
    let permiso: Option<String> = bd
        .query_row(
            "SELECT json_extract(x.permite,'$.red') FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.escritorio=? AND u.fase<>'hecho'",
            [id],
            |f| f.get(0),
        )
        .optional()?;
    if let Some(p) = permiso {
        e.examen = p;
    }
    if bd
        .prepare("SELECT 1 FROM usa WHERE escritorio=? AND recurso='grafica'")?
        .exists([id])?
    {
        e.grafica = Some(grafica().ok_or("Este servidor no tiene una gráfica que se pueda compartir. Quita la aceleración 3D del escritorio.")?);
    }
    // La vista previa no reserva nada. Al encender, la que se le ha asignado y solo si sigue reservada para máquinas.
    if real.is_some()
        && bd
            .prepare("SELECT 1 FROM usa WHERE escritorio=? AND recurso='tarjeta'")?
            .exists([id])?
    {
        let direccion: Option<String> = bd
            .query_row(
                "SELECT direccion FROM graficas_puestas WHERE escritorio=?",
                [id],
                |f| f.get(0),
            )
            .optional()?;
        e.pci = pupitre::tarjetas::leer()
            .into_iter()
            .find(|t| t.motivo.is_none() && Some(&t.direccion) == direccion.as_ref())
            .map(|t| t.van)
            .ok_or("La gráfica de este escritorio ya no está reservada para máquinas. Míralo en Reservas › Gráficas.")?;
    }
    let mut red = redes::Configuracion::leer()?;
    red.prefijo = prefijo.into();
    // Con sangrías, como lo enseña libvirt.
    let raiz = Element::parse(e.generar(&red)?.as_bytes())?;
    let mut datos = Vec::new();
    raiz.write_with_config(
        &mut datos,
        EmitterConfig::new()
            .write_document_declaration(false)
            .perform_indent(true),
    )?;
    Ok(String::from_utf8(datos)?)
}
