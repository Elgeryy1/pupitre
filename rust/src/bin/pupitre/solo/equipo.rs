//! Perfil de la plantilla o del sistema que se instalará desde un medio.
pub(super) mod apagado;
pub(super) mod bajada;
mod editar;
pub(super) mod medios;
pub(super) mod portada;
pub(super) mod subida;
pub(super) mod vertido;
use super::*;
use aula::Uso;
use personas::mal;
use rusqlite::OptionalExtension;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    editar::ruta(m, camino)
        .or_else(|| apagado::ruta(m, camino))
        .or_else(|| portada::ruta(m, camino))
        .or_else(|| subida::ruta(m, camino))
}

type Opciones = (&'static str, &'static [&'static str], &'static str);
const OPCIONES: [Opciones; 4] = [
    ("disco_bus", &["virtio", "sata"], "la conexión del disco"),
    ("tarjeta_red", &["virtio", "e1000e"], "la tarjeta de red"),
    ("video", &["virtio", "vga", "qxl"], "la tarjeta gráfica"),
    ("arranque", &["disco", "cd"], "el orden de arranque"),
];

pub(super) fn visores(d: &Value) -> Result<String, &'static str> {
    let error = "Revisa los visores.";
    let mut x =
        json!({"navegador":true,"programa":true,"rdp":false,"pantallas":1,"rdp_usuario":""});
    for (k, v) in d.as_object().ok_or(error)? {
        if x.get(k).is_none() {
            return Err(error);
        }
        x[k] = v.clone();
    }
    let opciones = ["navegador", "programa", "rdp"];
    if !matches!(x["pantallas"].as_i64(), Some(1..=4))
        || opciones.iter().any(|k| !x[*k].is_boolean())
    {
        return Err(error);
    }
    if !x["rdp_usuario"].as_str().is_some_and(|s| {
        s.chars().count() <= 64
            && s.chars()
                .all(|ch| ch.is_alphanumeric() || "_.@\\ -".contains(ch))
    }) {
        return Err("Revisa el usuario del escritorio remoto.");
    }
    if opciones.iter().all(|k| x[*k] == false) {
        return Err("Deja al menos una forma de abrirlo.");
    }
    Ok(x.to_string())
}

fn minutos(d: &Value, k: &str) -> Option<i64> {
    let n = if k == "apagar_inactivo"
        && let Some(s) = d.get("parar_solo")
    {
        let s = s.as_str()?;
        if s.len() > 5 || !s.bytes().all(|v| v.is_ascii_digit()) {
            return None;
        }
        s.parse().ok()?
    } else {
        d.get(k).map_or(Some(0), Value::as_i64)?
    };
    matches!(n, 0 | 10..=10080).then_some(n)
}

fn medios(c: &Contexto<'_>, id: &str, windows: bool) -> Result<Option<Cambio>, Error> {
    let d = c.datos;
    let cuantos = || mal("Se pueden conectar hasta 4 medios distintos.");
    let mut ids = vec![&d["medio"]];
    if let Some(extra) = d.get("medios") {
        let Some(lista) = extra.as_array() else {
            return Ok(Some(cuantos()));
        };
        for x in lista {
            if x == &d["medio"] {
                continue;
            }
            if ids.len() == 4 || ids.contains(&x) {
                return Ok(Some(cuantos()));
            }
            ids.push(x)
        }
    }
    if ids == [&Value::Null] {
        ids.clear(); // un disco traído no necesita ningún medio
    }
    let mut disquetes = 0;
    for (i, x) in ids.iter().enumerate() {
        let m = x.as_str().unwrap_or("");
        let error = || mal("Elige un medio disponible.");
        let Some((dueno, tipo)) =
            c.bd.query_row(
                "SELECT dueno,tipo FROM medios WHERE id=? AND estado='listo'",
                [m],
                |r| Ok((r.get::<_, Option<i64>>(0)?, r.get::<_, String>(1)?)),
            )
            .optional()?
        else {
            return Ok(Some(error()));
        };
        if !(c.persona.accesible(c.bd, "medio", m, dueno)? || medios::gobierna(c, dueno)?) {
            return Ok(Some(error()));
        }
        if tipo == "disquete" {
            disquetes += 1;
        }
        c.bd.execute(
            "INSERT INTO escritorio_medios(escritorio,medio,orden) VALUES(?,?,?)",
            params![id, m, i as i64],
        )?;
    }
    if disquetes > 2 {
        return Ok(Some(mal("Se pueden conectar dos disquetes como mucho.")));
    }
    if windows
        && ids.len() < 4
        && let Some(cd) = sesion::ajuste(c.bd, "windows_cd")?["medio"].as_str()
    {
        c.bd.execute("INSERT OR IGNORE INTO escritorio_medios(escritorio,medio,orden) SELECT ?,id,? FROM medios WHERE id=? AND estado='listo'",params![id,ids.len() as i64,cd])?;
    }
    Ok(None)
}

pub(super) fn configurar(
    c: &Contexto<'_>,
    id: &str,
    plantilla: &str,
) -> Result<Option<Cambio>, Error> {
    let d = c.datos;
    let mut x = json!({"so":"","firmware":"bios","tpm":0,"disco_bus":"virtio","tarjeta_red":"virtio","video":"virtio","arranque":"disco"});
    let mut gb = 0;
    let mut preparado = false;
    let mut visor = None;
    if plantilla == "sin-plantilla" {
        let so = d["so"].as_str().unwrap_or("");
        let windows = matches!(so, "win10" | "win11" | "winserver");
        if !windows && so != "linux" {
            return Ok(Some(mal("Elige qué sistema vas a instalar.")));
        }
        x["so"] = json!(so);
        if windows {
            x["firmware"] = json!(if so == "win11" { "segura" } else { "uefi" });
            x["tpm"] = json!(i64::from(so == "win11"));
            x["disco_bus"] = json!("sata");
            x["video"] = json!("vga");
            x["tarjeta_red"] = json!("e1000e");
        }
        let max = sesion::ajuste(c.bd, "disco_maximo")?
            .as_i64()
            .unwrap_or(200);
        gb = d
            .get("disco_gb")
            .map_or(max.min(if windows { 64 } else { 20 }), |v| {
                v.as_i64().unwrap_or(0)
            });
        if !(1..=max).contains(&gb) {
            return Ok(Some(mal(&format!(
                "Revisa el tamaño del disco en GB: entre 1 y {max}."
            ))));
        }
        if so != "win11" {
            if let Some(f) = d.get("firmware") {
                if !matches!(f.as_str(), Some("bios" | "uefi" | "segura")) {
                    return Ok(Some(mal("Revisa el tipo de arranque.")));
                }
                x["firmware"] = f.clone();
            }
            if d.get("tpm").is_some() {
                x["tpm"] = json!(i64::from(d["tpm"] == true));
            }
        }
        if let Some(f) = medios(c, id, windows)? {
            return Ok(Some(f));
        }
    } else {
        let (perfil, w): (String, String) = c.bd.query_row(
            "SELECT equipo,coalesce(windows,'') FROM plantillas WHERE id=?",
            [plantilla],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        for (k, v) in serde_json::from_str::<serde_json::Map<String, Value>>(&perfil)? {
            if x.get(&k).is_some() {
                x[k] = v
            }
        }
        if x["so"].as_str().is_some_and(|s| s.starts_with("win")) && !w.is_empty() {
            preparado = true;
            if d.get("visores").is_none() {
                visor = Some(w)
            }
        }
    }
    for (k, opciones, nombre) in OPCIONES {
        if let Some(v) = d.get(k) {
            if !v.as_str().is_some_and(|s| opciones.contains(&s)) {
                return Ok(Some(mal(&format!("Revisa {nombre}."))));
            }
            x[k] = v.clone();
        }
    }
    let (Some(tras), Some(inactivo)) = (minutos(d, "apagar_tras"), minutos(d, "apagar_inactivo"))
    else {
        return Ok(Some(mal(
            "El tiempo de apagado va de 10 minutos a 7 días. Pon 0 para no usarlo.",
        )));
    };
    let detalle =
        if d["detalle"].is_null() || d["detalle"].as_str().is_some_and(|s| s.trim().is_empty()) {
            String::new()
        } else {
            match claves::texto(d, "detalle", "la descripción", 255) {
                Ok(s) => s,
                Err(m) => return Ok(Some(mal(&m))),
            }
        };
    let nvram = if x["firmware"] == "bios" {
        String::new()
    } else {
        format!(
            "{}-{id}-{:08x}-vars.fd",
            c.motor.prefijo(),
            rand::random::<u32>()
        )
    };
    if !d["visores"].is_null() {
        match visores(&d["visores"]) {
            Ok(v) => visor = Some(v),
            Err(m) => return Ok(Some(mal(m))),
        }
    }
    c.bd.execute("UPDATE escritorios SET so=?,firmware=?,tpm=?,disco_bus=?,tarjeta_red=?,video=?,arranque=?,disco_gb=?,temporal=?,apagar_tras=?,apagar_inactivo=?,detalle=?,nvram=?,visores=coalesce(?,visores),windows=CASE WHEN ? THEN 'preparado' ELSE windows END WHERE id=?",
        params![x["so"].as_str(),x["firmware"].as_str(),x["tpm"].as_i64().unwrap_or_else(||i64::from(x["tpm"]==true)),x["disco_bus"].as_str(),x["tarjeta_red"].as_str(),x["video"].as_str(),x["arranque"].as_str(),gb,d["temporal"]==true,tras,inactivo,detalle,nvram,visor,preparado,id])?;
    Ok(None)
}

/// El portal de «esquema.py», con lo que añada cada prueba.
/// Cambia el motor por el de verdad, sobre un libvirt de mentira que guarda los discos en `carpeta/discos`.
#[cfg(test)]
pub(super) fn con_libvirt(
    p: &PortalSolo,
    carpeta: &std::path::Path,
) -> Result<(crate::motor::real::Falso, crate::motor::real::Mentira), Error> {
    let discos = carpeta.join("discos");
    std::fs::create_dir_all(&discos)?;
    let (k, maquinas, pozo) = crate::motor::real::de_prueba(discos.to_str().ok_or("Ruta rara.")?)?;
    p.estado()?.motor = central::Central::Real(Box::new(central::Real::nuevo(k)?));
    Ok((maquinas, pozo))
}
#[cfg(test)]
pub(super) fn portal_de_prueba(carpeta: &std::path::Path, sql: &str) -> Result<PortalSolo, Error> {
    let hecho = std::process::Command::new("python3")
        .args(["-B", "tests/esquema.py"])
        .arg(carpeta)
        .status()?;
    assert!(hecho.success());
    let base = carpeta.join("portal.db");
    let bd = Connection::open(&base)?;
    bd.pragma_update(None, "application_id", 0x5055_5054)?;
    bd.execute_batch(sql)?;
    drop(bd);
    PortalSolo::abrir(&base, || Ok(None))
}
