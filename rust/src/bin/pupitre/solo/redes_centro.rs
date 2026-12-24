//! Redes del centro: las que crea administración, con nombre y descripción, y comparte con quien quiere. Son aisladas (van por el
//! conmutador, como las de prácticas) o unidas a un puente del servidor permitido antes. Aquí nunca se toca la red del servidor.
use super::*;
use recursos::{Fallo, Res, conflicto, mal, resolver, vacio};
use rusqlite::{OptionalExtension, params};

const MAX_REDES: i64 = 100;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["redes-puentes"]) => {
            Ruta::nueva(Rol::Admin, |c| resolver(puentes(c)))
        }
        (&Method::POST, ["redes-puentes"]) => Ruta::nueva(Rol::Admin, |c| resolver(permitir(c))),
        _ => return None,
    })
}

// Los puentes del servidor. Solo se miran.
struct Puente {
    nombre: String,
    /// Filtra VLAN: sin eso, una etiqueta no separaría nada.
    vlan: bool,
    /// Lleva una red del propio servidor.
    servidor: bool,
}

/// Los de Pupitre, libvirt y Docker no se ofrecen: por ellos se saltarían los filtros.
fn ofrecible(n: &str) -> bool {
    let docker = n
        .strip_prefix("br-")
        .is_some_and(|h| h.len() == 12 && h.bytes().all(|b| b.is_ascii_hexdigit()));
    !docker
        && (1..=15).contains(&n.len())
        && n.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
        && !["vdi", "virbr", "docker"].iter().any(|x| n.starts_with(x))
}

fn del_servidor() -> Vec<Puente> {
    // Solo al compilar para desarrollo: las pruebas no dependen de los puentes del equipo.
    #[cfg(debug_assertions)]
    if let Ok(s) = std::env::var("VDI_PRUEBA_PUENTES") {
        return s
            .split(',')
            .filter_map(|x| {
                let mut p = x.split(':');
                let nombre = p.next().filter(|n| ofrecible(n))?.to_owned();
                let marcas: Vec<_> = p.collect();
                Some(Puente {
                    nombre,
                    vlan: marcas.contains(&"vlan"),
                    servidor: marcas.contains(&"servidor"),
                })
            })
            .collect();
    }
    let leer = |r: &str| std::fs::read_to_string(r).unwrap_or_default();
    let (rutas, rutas6) = (leer("/proc/net/route"), leer("/proc/net/if_inet6"));
    let mut l: Vec<_> = std::fs::read_dir("/sys/class/net")
        .into_iter()
        .flatten()
        .flatten()
        .filter(|x| x.path().join("bridge").is_dir())
        .filter_map(|x| x.file_name().into_string().ok())
        .filter(|n| ofrecible(n))
        .map(|nombre| Puente {
            vlan: leer(&format!("/sys/class/net/{nombre}/bridge/vlan_filtering")).trim() == "1",
            servidor: rutas
                .lines()
                .any(|r| r.split_whitespace().next() == Some(&nombre))
                || rutas6
                    .lines()
                    .any(|r| r.split_whitespace().last() == Some(&nombre)),
            nombre,
        })
        .collect();
    l.sort_by(|a, b| a.nombre.cmp(&b.nombre));
    l
}

fn nombres(bd: &Connection, puente: &str, vlan: i64) -> rusqlite::Result<Vec<String>> {
    bd.prepare("SELECT r.nombre FROM redes_centro c JOIN redes r ON r.id=c.red WHERE c.puente=? AND c.vlan=? ORDER BY r.nombre")?
        .query_map(params![puente, vlan], |f| f.get(0))?
        .collect()
}

fn puentes(c: &mut Contexto<'_>) -> Res<Cambio> {
    let bd = c.bd;
    let hay = del_servidor();
    let permitidos = bd
        .prepare("SELECT puente,vlan FROM puentes_permitidos ORDER BY puente,vlan")?
        .query_map([], |f| Ok((f.get::<_, String>(0)?, f.get::<_, i64>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let permitidos = permitidos
        .into_iter()
        .map(|(p, v)| {
            let x = hay.iter().find(|x| x.nombre == p);
            Ok(json!({"puente":p,"vlan":v,"redes":nombres(bd, &p, v)?,
                "esta":x.is_some(),"servidor":x.is_some_and(|x| x.servidor)}))
        })
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let hay: Vec<_> = hay
        .iter()
        .map(|x| json!({"nombre":x.nombre,"vlan":x.vlan,"servidor":x.servidor}))
        .collect();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hay":hay,"permitidos":permitidos}),
        None,
    ))
}

fn etiqueta(v: &Value) -> Res<i64> {
    if vacio(v) {
        return Ok(0);
    }
    v.as_i64()
        .or_else(|| v.as_str()?.parse().ok())
        .filter(|n| (0..=4094).contains(n))
        .map_or_else(|| mal("La VLAN es un número entre 1 y 4094."), Ok)
}

fn con_etiqueta(puente: &str, vlan: i64) -> String {
    if vlan == 0 {
        puente.into()
    } else {
        format!("{puente}, VLAN {vlan}")
    }
}

fn permitir(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, d) = (c.bd, c.datos);
    let puente = d["puente"].as_str().unwrap_or_default();
    let vlan = etiqueta(&d["vlan"])?;
    let cual = con_etiqueta(puente, vlan);
    if d["quitar"] == true {
        let usan = nombres(bd, puente, vlan)?;
        if !usan.is_empty() {
            return conflicto(format!(
                "Lo usan estas redes: {}. Elimínalas antes.",
                enumerar(&usan)
            ));
        }
        bd.execute(
            "DELETE FROM puentes_permitidos WHERE puente=? AND vlan=?",
            params![puente, vlan],
        )?;
        return Ok(Cambio::bien(&format!("Deja de permitir el puente {cual}")));
    }
    let Some(x) = del_servidor().into_iter().find(|x| x.nombre == puente) else {
        return mal("Ese puente no está en el servidor. Créalo antes en el sistema.");
    };
    if vlan > 0 && !x.vlan {
        return mal(
            "Ese puente no filtra VLAN, así que la etiqueta no separaría nada. Actívalo en el sistema o permítelo sin VLAN.",
        );
    }
    bd.execute(
        "INSERT OR IGNORE INTO puentes_permitidos VALUES(?,?)",
        params![puente, vlan],
    )?;
    Ok(Cambio::bien(&format!("Permite usar el puente {cual}")))
}

// Redes
fn detalle(d: &Value) -> Res<String> {
    if d["detalle"].as_str().is_none_or(|s| s.trim().is_empty()) {
        return Ok(String::new());
    }
    Ok(claves::texto(d, "detalle", "la descripción", 140)?)
}

/// Llega desde `POST /api/redes` con «centro». No se comparte con nadie hasta que se diga.
pub(super) fn crear(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, d) = (c.bd, c.datos);
    if c.persona.rol != Rol::Admin {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Las redes del centro las crea administración.".into(),
        ));
    }
    let nombre = claves::texto(d, "nombre", "el nombre de la red", 40)?;
    let descripcion = detalle(d)?;
    let ya: i64 = bd.query_row("SELECT COUNT(*) FROM redes_centro", [], |f| f.get(0))?;
    if ya >= MAX_REDES {
        return conflicto("Hay demasiadas redes. Elimina las que ya no uses.".into());
    }
    let (mut puente, mut vlan, mut rango) = (String::new(), 0, None);
    let aislada = match d["tipo"].as_str() {
        Some("aislada") => true,
        Some("puente") => false,
        _ => return mal("Elige si la red es aislada o va a un puente."),
    };
    if aislada {
        if !vacio(&d["rango"]) {
            rango = Some(redes::rango(&d["rango"])?.to_string());
        }
    } else {
        puente = d["puente"].as_str().unwrap_or_default().to_owned();
        vlan = etiqueta(&d["vlan"])?;
        let permitido = bd
            .prepare("SELECT 1 FROM puentes_permitidos WHERE puente=? AND vlan=?")?
            .exists(params![puente, vlan])?;
        if !permitido {
            return mal("Ese puente no está permitido. Permítelo antes en «Puentes».");
        }
    }
    bd.execute(
        "INSERT INTO redes(nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(?,'grupo',0,'','','',?,?,?,?)",
        params![
            nombre,
            aislada && d["dhcp"] != false,
            aislada && d["falsear"] == true,
            aislada && d["proteger"] != false,
            c.ahora
        ],
    )?;
    let i = bd.last_insert_rowid();
    if aislada {
        bd.execute(
            "UPDATE redes SET rango=? WHERE id=?",
            params![rango.unwrap_or_else(|| redes::rango_libre(i)), i],
        )?;
    }
    bd.execute(
        "INSERT INTO redes_centro VALUES(?,?,?,?)",
        params![i, descripcion, puente, vlan],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"id":i}),
        Some(format!("Crea la red del centro «{nombre}»")),
    ))
}

pub(super) fn describir(bd: &Connection, red: i64, d: &Value) -> Res<()> {
    if d.get("detalle").is_some() {
        bd.execute(
            "UPDATE redes_centro SET detalle=? WHERE red=?",
            params![detalle(d)?, red],
        )?;
    }
    Ok(())
}

fn hay(bd: &Connection) -> rusqlite::Result<bool> {
    bd.prepare("SELECT 1 FROM sqlite_master WHERE name='redes_centro'")?
        .exists([])
}

pub(super) fn es(bd: &Connection, red: i64) -> rusqlite::Result<bool> {
    bd.prepare("SELECT 1 FROM redes_centro WHERE red=?")?
        .exists([red])
}

/// Si quien tiene el escritorio puede usarla.
pub(super) fn puede(bd: &Connection, red: i64, persona: i64) -> rusqlite::Result<bool> {
    let quien = bd
        .query_row(
            "SELECT rol,categoria FROM personas WHERE id=?",
            [persona],
            |f| Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?)),
        )
        .optional()?;
    let Some((rol, categoria)) = quien else {
        return Ok(false);
    };
    let Ok(rol) = serde_json::from_value(json!(rol)) else {
        return Ok(false);
    };
    let p = Persona {
        id: persona,
        rol,
        categoria,
    };
    p.accesible(bd, "red", &red.to_string(), None)
}

pub(super) fn sin_compartir(nombre: &str) -> String {
    format!("«{nombre}» no está compartida con quien tiene el escritorio. Compártela antes.")
}

fn enumerar(l: &[String]) -> String {
    let n = l.len();
    let mut s = l.iter().take(5).cloned().collect::<Vec<_>>().join(", ");
    if n > 5 {
        s += &format!(" y {} más", n - 5);
    }
    s
}

/// Una red en uso no se elimina: se dice quién la usa.
pub(super) fn libre_para_borrar(bd: &Connection, red: i64) -> Res<()> {
    let mut usan = vec![];
    for consulta in [
        "SELECT '«'||e.nombre||'» de '||coalesce(p.nombre,'?')||iif(e.estado='papelera',' (en la papelera)','')
            FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio LEFT JOIN personas p ON p.id=e.dueno WHERE t.red=? ORDER BY p.nombre,e.nombre",
        "SELECT 'la plantilla «'||t.nombre||'»' FROM plantilla_redes x JOIN plantillas t ON t.id=x.plantilla
            WHERE x.red=? AND t.estado NOT IN('convertida') ORDER BY t.nombre",
        "SELECT DISTINCT 'el despliegue «'||d.nombre||'»' FROM despliegue_piezas z JOIN despliegues d ON d.id=z.despliegue
            WHERE CAST(json_extract(z.datos,'$.red_practicas') AS INTEGER)=? AND d.borrando=0 ORDER BY d.nombre",
    ] {
        for x in bd.prepare(consulta)?.query_map([red], |f| f.get(0))? {
            usan.push(x?);
        }
    }
    if usan.is_empty() {
        return Ok(());
    }
    conflicto(format!(
        "No se puede eliminar porque la usan: {}. Quítala de ahí antes.",
        enumerar(&usan)
    ))
}

pub(super) fn olvidar(bd: &Connection, red: i64) -> rusqlite::Result<()> {
    if hay(bd)? {
        for t in ["redes_centro", "plantilla_redes"] {
            bd.execute(&format!("DELETE FROM {t} WHERE red=?"), [red])?;
        }
    }
    Ok(())
}

fn recado(bd: &Connection, persona: i64, texto: &str) -> rusqlite::Result<()> {
    bd.execute(
        "INSERT INTO recados(persona,cuando,texto) VALUES(?,unixepoch('subsec'),?)",
        params![persona, texto],
    )?;
    Ok(())
}

/// Los escritorios conectados a ella cuyo dueño ya no puede usarla. Se le avisa: la perderá al volver a iniciar.
pub(super) fn avisar_sin_permiso(bd: &Connection, red: i64, nombre: &str) -> rusqlite::Result<i64> {
    let l = bd
        .prepare("SELECT e.nombre,e.dueno FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio WHERE t.red=? AND e.estado NOT IN('papelera','desechando','borrando')")?
        .query_map([red], |f| Ok((f.get::<_, String>(0)?, f.get::<_, i64>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut n = 0;
    for (escritorio, dueno) in l {
        if !puede(bd, red, dueno)? {
            n += 1;
            recado(
                bd,
                dueno,
                &format!(
                    "Desde el próximo inicio, «{escritorio}» no se conectará a la red «{nombre}»: ya no se comparte contigo."
                ),
            )?;
        }
    }
    Ok(n)
}

/// Al iniciar, fuera las redes del centro que su dueño ya no puede usar.
pub(super) fn retirar(bd: &Connection, id: &str) -> rusqlite::Result<()> {
    if !hay(bd)? {
        return Ok(());
    }
    let l = bd
        .prepare("SELECT t.red,r.nombre,e.nombre,e.dueno FROM tarjetas t JOIN redes_centro c ON c.red=t.red JOIN redes r ON r.id=t.red JOIN escritorios e ON e.id=t.escritorio WHERE t.escritorio=?")?
        .query_map([id], |f| Ok((f.get::<_, i64>(0)?, f.get::<_, String>(1)?, f.get::<_, String>(2)?, f.get::<_, i64>(3)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (red, nombre, escritorio, dueno) in l {
        if puede(bd, red, dueno)? {
            continue;
        }
        for t in ["tarjetas", "enchufes"] {
            bd.execute(
                &format!("DELETE FROM {t} WHERE escritorio=? AND red=?"),
                params![id, red],
            )?;
        }
        recado(
            bd,
            dueno,
            &format!("«{escritorio}» ya no está en la red «{nombre}»: ya no se comparte contigo."),
        )?;
    }
    Ok(())
}

// Plantillas
/// Con «red» al editar una plantilla: la que llevarán sus escritorios nuevos. Vacía, ninguna.
pub(super) fn poner_plantilla(c: &Contexto<'_>, plantilla: &str) -> Result<Option<Cambio>, Error> {
    let Some(v) = c.datos.get("red") else {
        return Ok(None);
    };
    if vacio(v) {
        c.bd.execute("DELETE FROM plantilla_redes WHERE plantilla=?", [plantilla])?;
        return Ok(None);
    }
    let red = v
        .as_i64()
        .or_else(|| v.as_str()?.parse().ok())
        .unwrap_or(-1);
    let ya =
        c.bd.prepare("SELECT 1 FROM plantilla_redes WHERE plantilla=? AND red=?")?
            .exists(params![plantilla, red])?;
    // La que ya tenía se puede dejar aunque ya no la vea.
    if !ya && !(es(c.bd, red)? && c.persona.accesible(c.bd, "red", &red.to_string(), None)?) {
        return Ok(Some(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa red no existe.",
        )));
    }
    c.bd.execute(
        "INSERT INTO plantilla_redes VALUES(?1,?2) ON CONFLICT(plantilla) DO UPDATE SET red=?2",
        params![plantilla, red],
    )?;
    Ok(None)
}

/// Conecta un escritorio recién creado a la red de su plantilla, si su dueño puede usarla.
pub(super) fn de_plantilla(bd: &Connection, id: &str, uuid: &str, dueno: i64) -> Result<(), Error> {
    let x = bd
        .query_row(
            "SELECT r.id,r.rango FROM escritorios e JOIN plantilla_redes x ON x.plantilla=e.plantilla JOIN redes r ON r.id=x.red WHERE e.id=?",
            [id],
            |f| Ok((f.get::<_, i64>(0)?, f.get::<_, String>(1)?)),
        )
        .optional()?;
    if let Some((red, rango)) = x
        && puede(bd, red, dueno)?
    {
        // Si no quedan direcciones, el escritorio se crea sin ella.
        let _ = crear::conectar(bd, id, uuid, red, &rango)?;
    }
    Ok(())
}

/// Lo que la web necesita para elegir: cuáles son del centro y qué plantillas llevan una.
pub(super) fn para_estado(
    bd: &Connection,
    usables: &mut [Value],
) -> rusqlite::Result<serde_json::Map<String, Value>> {
    // Delante de Python la base es la suya, sin esta tabla.
    if !hay(bd)? {
        return Ok(Default::default());
    }
    let mut suyas = vec![];
    for r in usables.iter_mut() {
        let Some(id) = r["id"].as_i64() else { continue };
        if es(bd, id)? {
            r["centro"] = true.into();
            suyas.push(id);
        }
    }
    let l = bd
        .prepare("SELECT plantilla,red FROM plantilla_redes")?
        .query_map([], |f| Ok((f.get::<_, String>(0)?, f.get::<_, i64>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(l.into_iter()
        .filter(|(_, red)| suyas.contains(red))
        .map(|(p, red)| (p, red.into()))
        .collect())
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn solo_se_ofrecen_puentes_ajenos_a_pupitre() {
        for n in ["br0", "br-aulas", "lan.20"] {
            assert!(ofrecible(n), "{n}");
        }
        for n in [
            "",
            "vdi0",
            "virbr0",
            "docker0",
            "br-0123456789ab",
            "a'b",
            "puente_demasiado_largo",
        ] {
            assert!(!ofrecible(n), "{n}");
        }
    }
}
