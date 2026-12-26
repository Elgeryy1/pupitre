//! Redes de prácticas y ficha de un escritorio.
use super::*;
use crear::mac;
use pupitre::{limites, permisos};
use recursos::{Fallo, Res, conflicto, falta, mal, resolver, vacio};
use rusqlite::{OptionalExtension, Row, params_from_iter};
use sesion::consultas::horarios_de;
use std::collections::BTreeSet;
use std::net::{Ipv4Addr, Ipv6Addr};

const MAX_TARJETAS: usize = 5;
/// La que contesta al DHCP en el conmutador.
const MAC_SERVICIO: &str = "52:54:01:00:00:01";
const PRIVADAS: [&str; 3] = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"];
/// Internet de los escritorios, acceso desde fuera y tarjeta de RDP.
const OCUPADAS: [&str; 3] = ["10.77.0.0/24", "10.78.0.0/16", "10.0.2.0/24"];

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["redes"]) => {
            Ruta::nueva(Rol::Docente, |c| resolver(lista(c)))
        }
        (&Method::POST, ["redes"]) => Ruta::nueva(Rol::Docente, |c| resolver(crear(c))),
        (&Method::POST, ["redes", i]) if numero(i) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(cambiar(c)))
        }
        (&Method::DELETE, ["redes", i]) if numero(i) => {
            Ruta::nueva(Rol::Docente, |c| resolver(borrar(c)))
        }
        (&Method::POST, ["redes", i, "conectar"]) if numero(i) => {
            Ruta::nueva(Rol::Docente, |c| resolver(conectar_varios(c)))
        }
        (&Method::POST, ["redes", i, "compartir"]) if numero(i) => {
            Ruta::nueva(Rol::Docente, |c| resolver(compartir(c)))
        }
        (&Method::POST, ["redes-personales"]) => {
            Ruta::nueva(Rol::Docente, |c| resolver(personales(c)))
        }
        (&Method::GET | &Method::HEAD, ["recursos", "escritorio", i]) if !i.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(ficha(c)))
        }
        (&Method::POST, ["recursos", "escritorio", i, "redes" | "usos" | "limites"])
            if !i.is_empty() =>
        {
            Ruta::nueva(Rol::Alumno, |c| resolver(cambiar_ficha(c)))
        }
        _ => return None,
    })
}

// Rangos
#[derive(Clone, Copy)]
pub(super) struct Rango {
    base: u32,
    bits: u32,
}
impl Rango {
    /// Lee lo mismo que `ipaddress.ip_network` con IPv4: prefijo, máscara o máscara invertida.
    fn leer(s: &str) -> Option<Self> {
        let (ip, prefijo) = s.split_once('/').map_or((s, None), |(a, b)| (a, Some(b)));
        let base = u32::from(ip.parse::<Ipv4Addr>().ok()?);
        let bits = match prefijo {
            None => 32,
            Some(p) => cifras(p, 32).or_else(|| {
                let m = u32::from(p.parse::<Ipv4Addr>().ok()?);
                [m, !m]
                    .into_iter()
                    .find(|m| m.leading_ones() + m.trailing_zeros() == 32)
                    .map(u32::leading_ones)
            })?,
        };
        let n = Self { base, bits };
        (base & !n.mascara() == 0).then_some(n)
    }
    pub(super) fn guardado(s: &str) -> Result<Self, Error> {
        Self::leer(s).ok_or_else(|| "Rango guardado no válido.".into())
    }
    fn mascara(self) -> u32 {
        u32::MAX.checked_shl(32 - self.bits).unwrap_or(0)
    }
    pub(super) fn bits(self) -> u32 {
        self.bits
    }
    pub(super) fn direcciones(self) -> i64 {
        1 << (32 - self.bits)
    }
    /// Las direcciones bajas quedan libres para ponerlas a mano.
    fn primero(self) -> i64 {
        (self.direcciones() / 3).min(100)
    }
    fn coincide(self, otro: Self) -> bool {
        let m = self.mascara() & otro.mascara();
        self.base & m == otro.base & m
    }
    fn ocupado(self) -> bool {
        OCUPADAS
            .iter()
            .filter_map(|x| Self::leer(x))
            .any(|x| self.coincide(x))
    }
    pub(super) fn ip(self, numero: i64) -> Result<String, Error> {
        if !(0..self.direcciones()).contains(&numero) {
            return Err("Dirección fuera de su red.".into());
        }
        Ok(Ipv4Addr::from(self.base + u32::try_from(numero)?).to_string())
    }
}
impl std::fmt::Display for Rango {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}/{}", Ipv4Addr::from(self.base), self.bits)
    }
}

fn cifras(s: &str, max: u32) -> Option<u32> {
    let vale = !s.is_empty() && s.bytes().all(|b| b.is_ascii_digit());
    s.parse().ok().filter(|n| vale && *n <= max)
}

/// Una red IPv6 bien escrita. No sirve, pero el aviso es otro.
fn es_ipv6(s: &str) -> bool {
    let (ip, prefijo) = s.split_once('/').unwrap_or((s, "128"));
    let (ip, zona) = ip.split_once('%').unwrap_or((ip, "z"));
    let (Ok(ip), Some(bits)) = (ip.parse::<Ipv6Addr>(), cifras(prefijo, 128)) else {
        return false;
    };
    !zona.is_empty()
        && !zona.contains('%')
        && u128::from(ip) & u128::MAX.checked_shr(bits).unwrap_or(0) == 0
}

pub(super) fn rango(v: &Value) -> Res<Rango> {
    let s = v.as_str().unwrap_or_default().trim();
    let n = Rango::leer(s);
    if n.is_none() && !es_ipv6(s) {
        return mal("Escribe un rango como 192.168.10.0/24.");
    }
    let Some(n) = n.filter(|n| {
        (16..=27).contains(&n.bits)
            && PRIVADAS
                .iter()
                .filter_map(|x| Rango::leer(x))
                .any(|x| n.coincide(x))
    }) else {
        return mal("El rango tiene que ser de direcciones privadas, entre /16 y /27.");
    };
    if n.ocupado() {
        return mal("Ese rango ya lo usa Pupitre. Elige otro.");
    }
    Ok(n)
}

pub(super) fn rango_libre(i: i64) -> String {
    format!("10.{}.{}.0/24", 100 + i / 250 % 100, i % 250 + 1)
}

// Redes y permisos
pub(super) struct Red {
    pub id: i64,
    pub nombre: String,
    pub personal: bool,
    pub dueno: i64,
    categoria: String,
    grupo: String,
    pub rango: String,
    pub dhcp: bool,
    falsear: bool,
    proteger: bool,
    /// Del centro: la crea administración y la usa aquel con quien la comparta.
    centro: bool,
    detalle: String,
    puente: String,
    vlan: i64,
}
pub(super) const RED: &str =
    "SELECT id,nombre,clase='personal',dueno,categoria,grupo,rango,dhcp,falsear,proteger,
    EXISTS(SELECT 1 FROM redes_centro c WHERE c.red=redes.id),
    coalesce((SELECT detalle FROM redes_centro c WHERE c.red=redes.id),''),
    coalesce((SELECT puente FROM redes_centro c WHERE c.red=redes.id),''),
    coalesce((SELECT vlan FROM redes_centro c WHERE c.red=redes.id),0) FROM redes";

pub(super) fn leer_red(r: &Row<'_>) -> rusqlite::Result<Red> {
    Ok(Red {
        id: r.get(0)?,
        nombre: r.get(1)?,
        personal: r.get(2)?,
        dueno: r.get(3)?,
        categoria: r.get(4)?,
        grupo: r.get(5)?,
        rango: r.get(6)?,
        dhcp: r.get(7)?,
        falsear: r.get(8)?,
        proteger: r.get(9)?,
        centro: r.get(10)?,
        detalle: r.get(11)?,
        puente: r.get(12)?,
        vlan: r.get(13)?,
    })
}
impl Red {
    pub fn clase(&self) -> &'static str {
        if self.centro {
            "centro"
        } else if self.personal {
            "personal"
        } else {
            "grupo"
        }
    }
    pub fn la_usa(&self, bd: &Connection, p: &Persona) -> rusqlite::Result<bool> {
        Ok(
            p.accesible(bd, "red", &self.id.to_string(), Some(self.dueno))?
                || !self.centro && p.al_menos(Rol::Docente) && p.alcanza(bd, self.dueno)?,
        )
    }
    pub fn la_gobierna(&self, bd: &Connection, p: &Persona) -> rusqlite::Result<bool> {
        if self.centro {
            return Ok(p.rol == Rol::Admin);
        }
        Ok(self.dueno == p.id || p.al_menos(Rol::Gestor) && p.alcanza(bd, self.dueno)?)
    }
}

fn ver(c: &Contexto<'_>, id: i64) -> Res<Red> {
    let r =
        c.bd.query_row(&format!("{RED} WHERE id=?"), [id], leer_red)
            .optional()?;
    match r {
        Some(r) if r.la_usa(c.bd, c.persona)? => Ok(r),
        _ => falta("Esa red no existe."),
    }
}

/// La red de la ruta.
fn pedida(c: &Contexto<'_>) -> Res<Red> {
    ver(c, c.camino[1].parse().unwrap_or(-1))
}

fn exige_gobierno(c: &Contexto<'_>, r: &Red) -> Res<()> {
    if r.la_gobierna(c.bd, c.persona)? {
        Ok(())
    } else {
        denegado("Esa red es de otra persona.")
    }
}

/// ¿La puede eliminar quien pregunta?
pub(super) fn gobierna(c: &Contexto<'_>, id: i64) -> Result<bool, Error> {
    Ok(ver(c, id).is_ok_and(|r| exige_gobierno(c, &r).is_ok()))
}

fn suya(c: &Contexto<'_>) -> Res<Red> {
    let r = pedida(c)?;
    exige_gobierno(c, &r)?;
    Ok(r)
}

pub(super) fn denegado<T>(m: &str) -> Res<T> {
    Err(Fallo::Aviso(StatusCode::FORBIDDEN, m.into()))
}

fn bien(datos: Value, registro: String) -> Cambio {
    let mut d = datos;
    d["ok"] = true.into();
    Cambio::json(StatusCode::OK, d, Some(registro))
}

// Escritorios
pub(super) struct Escritorio {
    id: String,
    nombre: String,
    dueno: i64,
    creador: Option<i64>,
    uuid: String,
    internet: bool,
    sitio: i64,
    estado: String,
    limites: String,
}
const ESCRITORIO: &str = "SELECT e.id,e.nombre,e.dueno,e.creador,e.uuid,e.red='internet',e.red_sitio,e.estado,e.limites FROM escritorios e JOIN personas p ON p.id=e.dueno";

fn leer_escritorio(r: &Row<'_>) -> rusqlite::Result<Escritorio> {
    Ok(Escritorio {
        id: r.get(0)?,
        nombre: r.get(1)?,
        dueno: r.get(2)?,
        creador: r.get(3)?,
        uuid: r.get(4)?,
        internet: r.get(5)?,
        sitio: r.get(6)?,
        estado: r.get(7)?,
        limites: r.get(8)?,
    })
}
impl Escritorio {
    fn en_marcha(&self) -> bool {
        matches!(self.estado.as_str(), "listo" | "arrancando")
    }
}

/// El escritorio, si lo alcanza y no se lo oculta el despliegue del que salió.
pub(super) fn alcanzado(c: &Contexto<'_>, id: &str) -> Res<Escritorio> {
    let p = c.persona;
    let (donde, mut args) = (horarios_de(c.bd).alcance)(p);
    args.insert(0, id.to_owned().into());
    let e =
        c.bd.query_row(
            &format!("{ESCRITORIO} WHERE e.id=? AND e.estado<>'papelera' AND {donde}"),
            params_from_iter(args),
            leer_escritorio,
        )
        .optional()?;
    let oculto = "SELECT 1 FROM escritorios e JOIN despliegues d ON d.id=e.despliegue WHERE e.id=?1 AND e.dueno=?2 AND ?3<>'admin'
        AND NOT(d.visible AND NOT EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno))
        AND NOT(?3='gestor' AND d.categoria=?4 AND NOT EXISTS(SELECT 1 FROM escritorios b JOIN personas q ON q.id=b.dueno WHERE b.despliegue=d.id AND q.categoria<>?4))
        AND NOT(?3<>'alumno' AND (coalesce(d.dueno=?2,0) OR EXISTS(SELECT 1 FROM codocentes WHERE despliegue=d.id AND persona=?2)))";
    match e {
        Some(e)
            if !c
                .bd
                .prepare(oculto)?
                .exists(params![id, p.id, p.rol.nombre(), p.categoria])? =>
        {
            Ok(e)
        }
        _ => falta("Ese escritorio no existe."),
    }
}

/// El de la ruta, con los límites de los exámenes. Si no deja, devuelve la respuesta.
fn el_de_la_ruta(c: &Contexto<'_>) -> Res<Result<Escritorio, Cambio>> {
    let e = alcanzado(c, c.camino[2])?;
    let cambia = c.camino.len() > 3;
    Ok(
        match escritorios::limite_examen(c, &e.id, if cambia { "cambiar" } else { "ver" })? {
            Some(no) => Err(no),
            None => Ok(e),
        },
    )
}

/// Los del alumnado de un grupo a los que llega, menos los que se están eliminando.
fn del_grupo(c: &Contexto<'_>, v: &Value) -> Res<Vec<Escritorio>> {
    let Some(grupo) = v.as_str().filter(|g| !g.is_empty()) else {
        return mal("Elige uno de tus grupos.");
    };
    if !c.persona.lleva_grupo(c.bd, grupo)? || !hay_gente(c.bd, grupo)? {
        return mal("Elige uno de tus grupos.");
    }
    let (donde, mut args) = (horarios_de(c.bd).alcance)(c.persona);
    args.insert(0, grupo.to_owned().into());
    let l = c
        .bd
        .prepare(&format!(
            "{ESCRITORIO} WHERE p.rol='alumno' AND {} AND e.estado NOT IN('papelera','desechando') AND {donde} ORDER BY p.nombre",
            permisos::en_grupo("?", "p")
        ))?
        .query_map(params_from_iter(args), leer_escritorio)?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(l.into_iter().filter(|e| e.estado != "borrando").collect())
}

fn hay_gente(bd: &Connection, grupo: &str) -> rusqlite::Result<bool> {
    bd.prepare(&format!(
        "SELECT 1 FROM personas p WHERE {}",
        permisos::en_grupo("?", "p")
    ))?
    .exists([grupo])
}

// Tarjetas
struct Tarjeta {
    red: i64,
    nombre: String,
    clase: String,
    orden: i64,
    ip: String,
    mac: String,
}

fn tarjetas(bd: &Connection, e: &Escritorio) -> Result<Vec<Tarjeta>, Error> {
    let mut l = vec![];
    let mut consulta = bd.prepare("SELECT t.red,r.nombre,iif(EXISTS(SELECT 1 FROM redes_centro c WHERE c.red=r.id),'centro',r.clase),t.orden,r.rango,r.dhcp,t.numero,t.mac FROM tarjetas t JOIN redes r ON r.id=t.red WHERE t.escritorio=?")?;
    let mut filas = consulta.query([&e.id])?;
    while let Some(f) = filas.next()? {
        let red: i64 = f.get(0)?;
        let otra: String = f.get(7)?;
        l.push(Tarjeta {
            red,
            nombre: f.get(1)?,
            clase: f.get(2)?,
            orden: f.get(3)?,
            ip: if f.get(5)? {
                Rango::guardado(&f.get::<_, String>(4)?)?.ip(f.get(6)?)?
            } else {
                String::new()
            },
            mac: if otra.is_empty() {
                mac(&e.uuid, &red.to_string())
            } else {
                otra
            },
        });
    }
    if e.internet {
        l.push(Tarjeta {
            red: 0,
            nombre: "Internet".into(),
            clase: "internet".into(),
            orden: e.sitio,
            ip: String::new(),
            mac: String::new(),
        });
    }
    l.sort_by_key(|x| (x.orden, x.red));
    Ok(l)
}

/// La red personal, que nace la primera vez que hace falta.
fn propia(c: &Contexto<'_>, dueno: i64) -> Result<Red, Error> {
    let buscar = || {
        c.bd.query_row(
            &format!("{RED} WHERE clase='personal' AND dueno=?"),
            [dueno],
            leer_red,
        )
        .optional()
    };
    if let Some(r) = buscar()? {
        return Ok(r);
    }
    c.bd.execute("INSERT INTO redes(nombre,clase,dueno,categoria,rango,creado) SELECT 'Red personal','personal',id,categoria,'',? FROM personas WHERE id=?",
        params![c.ahora, dueno])?;
    let i = c.bd.last_insert_rowid();
    c.bd.execute(
        "UPDATE redes SET rango=? WHERE id=?",
        params![rango_libre(i), i],
    )?;
    buscar()?.ok_or_else(|| "No se ha creado la red personal.".into())
}

/// Añade el escritorio a una red. Vale desde el siguiente encendido.
fn conectar(bd: &Connection, e: &Escritorio, r: &Red) -> Res<bool> {
    if bd
        .prepare("SELECT 1 FROM tarjetas WHERE escritorio=? AND red=?")?
        .exists(params![e.id, r.id])?
    {
        return Ok(false);
    }
    if r.personal && r.dueno != e.dueno {
        return mal("Una red personal solo sirve para los escritorios de su dueño.");
    }
    if r.centro && !redes_centro::puede(bd, r.id, e.dueno)? {
        return mal(&redes_centro::sin_compartir(&r.nombre));
    }
    // La de un puente no reparte direcciones.
    let mut numero = 0;
    if r.puente.is_empty() {
        let n = Rango::guardado(&r.rango)?;
        let usados = bd
            .prepare("SELECT numero FROM tarjetas WHERE red=?")?
            .query_map([r.id], |f| f.get(0))?
            .collect::<rusqlite::Result<BTreeSet<i64>>>()?;
        let Some(libre) = (n.primero()..n.direcciones() - 2).find(|k| !usados.contains(k)) else {
            return conflicto("No quedan direcciones en esa red.".into());
        };
        numero = libre;
    }
    let l = tarjetas(bd, e)?;
    if l.len() >= MAX_TARJETAS {
        return mal(&format!(
            "Un escritorio admite {MAX_TARJETAS} conexiones como mucho."
        ));
    }
    let orden = l.iter().map(|x| x.orden).max().unwrap_or(0).max(0) + 1;
    bd.execute(
        "INSERT INTO tarjetas(escritorio,red,orden,numero,mac) VALUES(?,?,?,?,?)",
        params![e.id, r.id, orden, numero, mac_libre(bd, e, r.id)?],
    )?;
    Ok(true)
}

/// Vacía si le vale la suya, que sale de su identificador. Otra si ya la usa alguien en esa red o el propio escritorio.
fn mac_libre(bd: &Connection, e: &Escritorio, red: i64) -> rusqlite::Result<String> {
    let mut usadas = bd
        .prepare("SELECT t.red,t.mac,e.uuid FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio WHERE t.red=? OR t.escritorio=?")?
        .query_map(params![red, e.id], |f| {
            let otra: String = f.get(1)?;
            Ok(if otra.is_empty() {
                mac(&f.get::<_, String>(2)?, &f.get::<_, i64>(0)?.to_string())
            } else {
                otra
            })
        })?
        .collect::<rusqlite::Result<BTreeSet<_>>>()?;
    usadas.insert(MAC_SERVICIO.into());
    if !usadas.contains(&mac(&e.uuid, &red.to_string())) {
        return Ok(String::new());
    }
    Ok((1..)
        .map(|k: u32| mac(&e.uuid, &format!("{red}/{k}")))
        .find(|m| !usadas.contains(m))
        .unwrap_or_default())
}

fn desconectar(bd: &Connection, e: &Escritorio, red: i64) -> Res<()> {
    // Lo que va a un puente no se puede cortar con la máquina en marcha.
    if e.estado != "apagado"
        && e.estado != "error"
        && bd
            .prepare("SELECT 1 FROM enchufes n JOIN redes_centro c ON c.red=n.red WHERE n.escritorio=? AND n.red=? AND c.puente<>''")?
            .exists(params![e.id, red])?
    {
        return conflicto(format!("Para «{}» antes de quitarle esa red.", e.nombre));
    }
    for t in ["tarjetas", "enchufes"] {
        bd.execute(
            &format!("DELETE FROM {t} WHERE escritorio=? AND red=?"),
            params![e.id, red],
        )?;
    }
    Ok(())
}

/// Aviso si un escritorio tiene dos redes con las mismas direcciones: desde dentro, una de las dos parece rota.
fn choque(bd: &Connection, id: &str) -> Result<Option<String>, Error> {
    let l = bd
        .prepare("SELECT r.nombre,r.rango FROM tarjetas t JOIN redes r ON r.id=t.red WHERE t.escritorio=? AND r.rango<>'' ORDER BY t.orden")?
        .query_map([id], |f| Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?)))?
        .map(|x| {
            let (nombre, rango) = x?;
            Ok((nombre, Rango::guardado(&rango)?))
        })
        .collect::<Result<Vec<_>, Error>>()?;
    for (i, (a, n)) in l.iter().enumerate() {
        if let Some((b, _)) = l[i + 1..].iter().find(|(_, o)| n.coincide(*o)) {
            return Ok(Some(format!(
                "«{a}» y «{b}» usan las mismas direcciones: en un mismo escritorio solo funcionará una. Cambia el rango de una de las dos."
            )));
        }
    }
    Ok(l.iter().find(|(_, n)| n.ocupado()).map(|(a, _)| {
        format!("El rango de «{a}» también lo usa Pupitre por dentro y puede fallar. Cámbialo.")
    }))
}

/// Lo mismo para muchos escritorios, en una frase. Vacío si no hay nada que avisar.
fn chocan<'a>(bd: &Connection, ids: impl Iterator<Item = &'a str>) -> Result<String, Error> {
    let mut l = vec![];
    for id in ids {
        l.extend(choque(bd, id)?);
    }
    Ok(match l.as_slice() {
        [] => String::new(),
        [uno] => uno.clone(),
        [uno, ..] => format!("En {} escritorios. {uno}", l.len()),
    })
}

// Rutas de redes
fn publica(c: &Contexto<'_>, r: &Red) -> Result<Value, Error> {
    let (bd, p) = (c.bd, c.persona);
    let (mut en, mut total) = (vec![], 0);
    let mut consulta = bd.prepare("SELECT e.id,e.nombre,e.estado,e.dueno,p.nombre,t.numero,n.puerto,octetos(n.puerto) FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio JOIN personas p ON p.id=e.dueno
        LEFT JOIN enchufes n ON n.escritorio=e.id AND n.red=t.red WHERE t.red=? AND e.estado NOT IN('papelera','desechando') ORDER BY p.nombre,e.nombre")?;
    let mut filas = consulta.query([r.id])?;
    while let Some(f) = filas.next()? {
        total += 1;
        if !p.alcanza(bd, f.get(3)?)? {
            continue;
        }
        let ip = if r.dhcp {
            Rango::guardado(&r.rango)?.ip(f.get(5)?)?
        } else {
            String::new()
        };
        en.push(json!({"id":f.get::<_,String>(0)?,"nombre":f.get::<_,String>(1)?,"dueno":f.get::<_,String>(4)?,
            "estado":f.get::<_,String>(2)?,"ip":ip,"unido":f.get::<_,Option<i64>>(6)?.is_some(),"octetos":f.get::<_,i64>(7)?}));
    }
    let mia = r.la_gobierna(bd, p)?;
    let de = bd
        .query_row("SELECT nombre FROM personas WHERE id=?", [r.dueno], |f| {
            f.get::<_, String>(0)
        })
        .optional()?
        .unwrap_or_default();
    let mut x = json!({"id":r.id,"nombre":r.nombre,"clase":r.clase(),"categoria":r.categoria,"grupo":r.grupo,"rango":r.rango,
        "dhcp":r.dhcp,"falsear":r.falsear,"proteger":r.proteger,"mia":mia,"de":de,"escritorios":en,"total":total});
    if mia && !r.personal {
        x["compartida"] = json!(permisos::compartido_con(bd, "red", &r.id.to_string())?);
    }
    if r.centro {
        x["detalle"] = r.detalle.clone().into();
        x["puente"] = r.puente.clone().into();
        x["vlan"] = r.vlan.into();
    }
    Ok(x)
}

pub(super) fn todas(
    bd: &Connection,
    resto: &str,
    args: impl rusqlite::Params,
) -> rusqlite::Result<Vec<Red>> {
    bd.prepare(&format!("{RED} {resto}"))?
        .query_map(args, leer_red)?
        .collect()
}

fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut res = vec![];
    for r in todas(c.bd, "ORDER BY clase,nombre,id", [])? {
        if !r.la_usa(c.bd, c.persona)? {
            continue;
        }
        let x = publica(c, &r)?;
        if !r.personal || x["total"] != 0 {
            res.push(x);
        }
    }
    Ok(Cambio::json(StatusCode::OK, res.into(), None))
}

pub(super) fn crear(c: &mut Contexto<'_>) -> Res<Cambio> {
    if c.datos["centro"] == true {
        return redes_centro::crear(c);
    }
    let (bd, p, d) = (c.bd, c.persona, c.datos);
    // Un nombre con solo cifras puede llegar como número.
    let texto = |v: &Value| match v {
        Value::String(s) => Some(s.clone()),
        Value::Number(n) if !n.is_f64() => Some(n.to_string()),
        _ => None,
    };
    let nombre = claves::texto(d, "nombre", "el nombre de la red", 40)?;
    let categoria = if p.rol == Rol::Admin && !vacio(&d["categoria"]) {
        texto(&d["categoria"])
    } else {
        Some(p.categoria.clone())
    };
    let (Some(categoria), Some(grupo)) = (categoria, texto(&d["grupo"])) else {
        return mal("Elige uno de tus grupos.");
    };
    let clave = format!("{categoria}/{grupo}");
    if !p.lleva_grupo(bd, &clave)? || !hay_gente(bd, &clave)? {
        return mal("Elige uno de tus grupos.");
    }
    let n = if vacio(&d["rango"]) {
        None
    } else {
        Some(rango(&d["rango"])?)
    };
    let suyas: i64 = bd.query_row(
        "SELECT COUNT(*) FROM redes WHERE clase='grupo' AND dueno=?",
        [p.id],
        |f| f.get(0),
    )?;
    if suyas >= 60 {
        return conflicto("Tienes demasiadas redes. Elimina las que ya no uses.".into());
    }
    bd.execute(
        "INSERT INTO redes(nombre,clase,dueno,categoria,grupo,rango,dhcp,falsear,proteger,creado) VALUES(?,'grupo',?,?,?,'',?,?,?,?)",
        params![nombre, p.id, categoria, grupo, d["dhcp"] != false, d["falsear"] == true, d["proteger"] != false, c.ahora],
    )?;
    let i = bd.last_insert_rowid();
    let n = n.map_or_else(|| rango_libre(i), |n| n.to_string());
    bd.execute("UPDATE redes SET rango=? WHERE id=?", params![n, i])?;
    bd.execute(
        "INSERT INTO compartido VALUES('red',?,'grupo',?)",
        [&i.to_string(), &clave],
    )?;
    Ok(bien(
        json!({"id":i}),
        format!("Crea la red de prácticas «{nombre}» para {grupo}"),
    ))
}

fn cambiar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, d) = (c.bd, c.datos);
    let r = suya(c)?;
    let nombre = if r.personal || d.get("nombre").is_none() {
        r.nombre.clone()
    } else {
        claves::texto(d, "nombre", "el nombre de la red", 40)?
    };
    // Un rango de antes puede estar ya reservado: solo se revisa si cambia.
    if r.centro {
        redes_centro::describir(bd, r.id, d)?;
    }
    if !r.puente.is_empty() {
        bd.execute(
            "UPDATE redes SET nombre=? WHERE id=?",
            params![nombre, r.id],
        )?;
        return Ok(bien(json!({}), format!("Cambia la red «{}»", r.nombre)));
    }
    let v = &d["rango"];
    let n = if v.is_null() || v == "" || *v == r.rango {
        Rango::guardado(&r.rango)?
    } else {
        rango(v)?
    }
    .to_string();
    if n != r.rango {
        let nuevo = Rango::guardado(&n)?;
        let en = bd
            .prepare("SELECT escritorio FROM tarjetas WHERE red=? ORDER BY numero")?
            .query_map([r.id], |f| f.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if en.len() as i64 > nuevo.direcciones() - 3 - nuevo.primero() {
            return conflicto(
                "En ese rango no caben los escritorios que ya están conectados.".into(),
            );
        }
        for (numero, e) in (nuevo.primero()..).zip(en) {
            bd.execute(
                "UPDATE tarjetas SET numero=? WHERE red=? AND escritorio=?",
                params![numero, r.id, e],
            )?;
        }
    }
    let marca = |k: &str, ya: bool| d.get(k).map_or(ya, |v| !vacio(v));
    bd.execute(
        "UPDATE redes SET nombre=?,rango=?,dhcp=?,falsear=?,proteger=? WHERE id=?",
        params![
            nombre,
            n,
            marca("dhcp", r.dhcp),
            marca("falsear", r.falsear),
            marca("proteger", r.proteger),
            r.id
        ],
    )?;
    let mut ids = vec![];
    for x in bd
        .prepare("SELECT e.id,e.dueno FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio WHERE t.red=?")?
        .query_map([r.id], |f| Ok((f.get::<_, String>(0)?, f.get(1)?)))?
    {
        let (id, dueno) = x?;
        if c.persona.alcanza(bd, dueno)? {
            ids.push(id);
        }
    }
    Ok(bien(
        json!({"aviso":chocan(bd, ids.iter().map(String::as_str))?}),
        format!("Cambia la red «{}»", r.nombre),
    ))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = suya(c)?;
    if r.centro {
        redes_centro::libre_para_borrar(c.bd, r.id)?;
    }
    let id = r.id.to_string();
    let cosa = cosa(c.bd, &id, &r.nombre, r.id)?;
    let cambia = quitado::Cambia {
        antes: quitado::tienen(c.bd, &cosa)?,
        borrada: true,
        suyos: quitado::escritorios(
            c.bd,
            "SELECT e.dueno,e.nombre FROM (SELECT escritorio,red FROM tarjetas UNION SELECT escritorio,red FROM enchufes) x
             JOIN escritorios e ON e.id=x.escritorio WHERE x.red=? AND e.estado NOT IN('papelera','desechando','borrando') ORDER BY e.nombre",
            [r.id],
        )?,
        ..Default::default()
    };
    despedir::quitar_red(c.bd, r.id)?;
    quitado::avisar(c, &cosa, cambia)?;
    Ok(Cambio::bien(&format!("Elimina la red «{}»", r.nombre)))
}

/// Las redes de quien ya no está, con sus tarjetas.
pub(super) fn limpiar(bd: &Connection) -> Result<(), Error> {
    let l = bd
        .prepare(
            "SELECT id FROM redes WHERE NOT EXISTS(SELECT 1 FROM personas p WHERE p.id=redes.dueno)
            AND NOT EXISTS(SELECT 1 FROM redes_centro c WHERE c.red=redes.id)",
        )?
        .query_map([], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    for id in l {
        despedir::quitar_red(bd, id)?;
    }
    Ok(())
}

fn cosa<'a>(
    bd: &Connection,
    id: &'a str,
    nombre: &'a str,
    red: i64,
) -> rusqlite::Result<quitado::Cosa<'a>> {
    Ok(quitado::Cosa {
        tipo: "red",
        id,
        nombre,
        dueno: bd.query_row("SELECT dueno FROM redes WHERE id=?", [red], |f| f.get(0))?,
    })
}

fn compartir(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = suya(c)?;
    if r.personal {
        return mal("Una red personal no se comparte.");
    }
    if c.datos.get("con").is_none() {
        return mal("Revisa con quién se comparte.");
    }
    let id = r.id.to_string();
    let cosa = cosa(c.bd, &id, &r.nombre, r.id)?;
    let antes = quitado::tienen(c.bd, &cosa)?;
    recursos::compartir(c, "red", &id)?;
    let mut x = json!({"ok":true});
    let mut cambia = quitado::Cambia {
        antes,
        ..Default::default()
    };
    if r.centro {
        cambia.suyos = redes_centro::sin_permiso(c.bd, r.id)?;
        x["pierden"] = cambia.suyos.values().map(Vec::len).sum::<usize>().into();
    }
    quitado::avisar(c, &cosa, cambia)?;
    Ok(Cambio::json(StatusCode::OK, x, None))
}

/// Conecta o quita de una vez los escritorios de un grupo, o los de la lista.
fn conectar_varios(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, d) = (c.bd, c.datos);
    let r = pedida(c)?;
    let quitar = d["quitar"] == true;
    // De una red del centro, cada cual quita los escritorios a los que llega.
    if quitar && !r.centro {
        exige_gobierno(c, &r)?;
    }
    let es = if vacio(&d["grupo"]) {
        let l = d["escritorios"].as_array().map_or(&[][..], Vec::as_slice);
        let ids = l.iter().take(500).filter_map(Value::as_str);
        let es = ids
            .map(|id| alcanzado(c, id))
            .collect::<Result<Vec<_>, _>>()?;
        if es.is_empty() {
            return falta("Elige los escritorios.");
        }
        es
    } else {
        del_grupo(c, &d["grupo"])?
    };
    for e in &es {
        if let Some(no) = escritorios::examen(c, &e.id)? {
            return Ok(no);
        }
    }
    let mut n = 0;
    for e in &es {
        if quitar {
            desconectar(bd, e, r.id)?;
            n += 1;
        } else {
            n += i64::from(conectar(bd, e, &r)?);
        }
    }
    let (aviso, que, de) = if quitar {
        (String::new(), "Quita", "de")
    } else {
        (
            chocan(bd, es.iter().map(|e| e.id.as_str()))?,
            "Conecta",
            "a",
        )
    };
    Ok(bien(
        json!({"hechos":n,"marcha":es.iter().filter(|e| e.en_marcha()).count(),"aviso":aviso}),
        format!("{que} {n} escritorios {de} la red «{}»", r.nombre),
    ))
}

/// Da a cada persona de un grupo su red personal.
fn personales(c: &mut Contexto<'_>) -> Res<Cambio> {
    let es = del_grupo(c, &c.datos["grupo"])?;
    let mut n = 0;
    for e in &es {
        n += i64::from(conectar(c.bd, e, &propia(c, e.dueno)?)?);
    }
    let grupo = c.datos["grupo"].as_str().unwrap_or_default();
    let grupo = grupo.split_once('/').map_or("", |g| g.1);
    Ok(bien(
        json!({"hechos":n,"marcha":es.iter().filter(|e| e.en_marcha()).count(),
            "aviso":chocan(c.bd, es.iter().map(|e| e.id.as_str()))?}),
        format!("Da su red personal a {n} escritorios de {grupo}"),
    ))
}

// Ficha de un escritorio
impl From<limites::Error> for Fallo {
    fn from(e: limites::Error) -> Self {
        match e {
            limites::Error::Problema(m, s) => Self::Aviso(
                StatusCode::from_u16(s).unwrap_or(StatusCode::BAD_REQUEST),
                m.into(),
            ),
            limites::Error::Base(e) => e.into(),
            limites::Error::Datos(e) => Self::Interno(e.into()),
            limites::Error::Motor(e) => Self::Interno(e),
        }
    }
}

fn usos(bd: &Connection, id: &str) -> rusqlite::Result<Vec<String>> {
    bd.prepare("SELECT recurso FROM usa WHERE escritorio=?")?
        .query_map([id], |f| f.get(0))?
        .collect()
}

fn ficha(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, p) = (c.bd, c.persona);
    let e = match el_de_la_ruta(c)? {
        Ok(e) => e,
        Err(no) => return Ok(no),
    };
    let (mut redes, mut personal) = (vec![], false);
    for r in todas(
        bd,
        "WHERE clase='grupo' OR dueno=? ORDER BY clase DESC,nombre",
        [e.dueno],
    )? {
        if r.la_usa(bd, p)? {
            personal |= r.personal;
            let mut x = json!({"id":r.id,"nombre":r.nombre,"clase":r.clase()});
            if r.centro {
                x["detalle"] = r.detalle.into();
                x["puente"] = (!r.puente.is_empty()).into();
            }
            redes.push(x);
        }
    }
    let unidas = bd
        .prepare("SELECT red FROM enchufes WHERE escritorio=?")?
        .query_map([&e.id], |f| f.get(0))?
        .collect::<rusqlite::Result<BTreeSet<i64>>>()?;
    let cortadas = bd
        .prepare("SELECT red FROM red_cortes WHERE escritorio=?")?
        .query_map([&e.id], |f| f.get(0))?
        .collect::<rusqlite::Result<BTreeSet<i64>>>()?;
    let tarjetas = tarjetas(bd, &e)?
        .into_iter()
        .map(|x| {
            let mut t = json!({"red":x.red,"nombre":x.nombre,"clase":x.clase,"orden":x.orden,"ip":x.ip,"mac":x.mac,
            "unida":unidas.contains(&x.red)});
            if redes_centro::es(bd, x.red)? && !redes_centro::puede(bd, x.red, e.dueno)? {
                t["sin_permiso"] = true.into();
            }
            if cortadas.contains(&x.red) {
                t["cortada"] = true.into();
            }
            Ok(t)
        })
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"tarjetas":tarjetas,"redes":redes,"personal":personal,"maximo":MAX_TARJETAS,"choque":choque(bd,&e.id)?,
            "fijo":p.rol==Rol::Alumno && e.creador!=Some(p.id),"marcha":e.en_marcha(),"usos":usos(bd,&e.id)?,
            "limites":limites::de(bd,e.dueno,&e.limites)?,"heredados":limites::de(bd,e.dueno,"")?}),
        None,
    ))
}

fn cambiar_ficha(c: &mut Contexto<'_>) -> Res<Cambio> {
    let e = match el_de_la_ruta(c)? {
        Ok(e) => e,
        Err(no) => return Ok(no),
    };
    let mut aviso = None;
    let que = match c.camino[3] {
        "redes" => {
            ordenar(c, &e)?;
            aviso = choque(c.bd, &e.id)?;
            "las redes"
        }
        "usos" => {
            poner_usos(c, &e)?;
            "los recursos"
        }
        _ => {
            limites::poner_escritorio(c.bd, c.persona.rol, &e.id, c.datos)?;
            limites_vivos::encargar(c, Some(&e.id))?;
            "los límites"
        }
    };
    let usuario: String =
        c.bd.query_row("SELECT usuario FROM personas WHERE id=?", [e.dueno], |f| {
            f.get(0)
        })?;
    Ok(bien(
        json!({"aviso":aviso.unwrap_or_default()}),
        format!("Cambia {que} de «{}» de {usuario}", e.nombre),
    ))
}

/// Deja exactamente esas conexiones y en ese orden. Cero es internet.
fn ordenar(c: &Contexto<'_>, e: &Escritorio) -> Res<()> {
    let bd = c.bd;
    let no = || format!("Elige hasta {MAX_TARJETAS} redes distintas.");
    let mut ids = vec![];
    for v in c.datos["redes"].as_array().ok_or_else(no)? {
        ids.push(match v {
            v if v == "personal" => propia(c, e.dueno)?.id,
            // Un entero que no cabe no es de ninguna red.
            v if v.is_u64() || v.is_i64() => v.as_i64().unwrap_or(-1),
            _ => return Err(no().into()),
        });
    }
    let quiere = ids.iter().copied().collect::<BTreeSet<_>>();
    if quiere.len() != ids.len() || ids.len() > MAX_TARJETAS {
        return Err(no().into());
    }
    let tenia = tarjetas(bd, e)?
        .iter()
        .map(|x| x.red)
        .collect::<BTreeSet<_>>();
    let p = c.persona;
    let internet = quiere.contains(&0);
    if p.rol == Rol::Alumno && e.creador != Some(p.id) && !(e.internet && internet) {
        return denegado(
            "Quien te dio este escritorio decide si tiene internet. Pídele el cambio.",
        );
    }
    let nuevas = ids
        .iter()
        .filter(|x| **x != 0 && !tenia.contains(x))
        .map(|x| ver(c, *x))
        .collect::<Result<Vec<_>, _>>()?;
    for x in tenia.difference(&quiere).filter(|x| **x != 0) {
        desconectar(bd, e, *x)?;
    }
    for r in &nuevas {
        conectar(bd, e, r)?;
    }
    for (k, x) in (0i64..).zip(&ids) {
        bd.execute(
            "UPDATE tarjetas SET orden=? WHERE escritorio=? AND red=?",
            params![k, e.id, x],
        )?;
    }
    let sitio = ids.iter().position(|x| *x == 0).unwrap_or(0) as i64;
    bd.execute(
        "UPDATE escritorios SET red=?,red_sitio=? WHERE id=?",
        params![if internet { "internet" } else { "aislada" }, sitio, e.id],
    )?;
    Ok(())
}

/// Qué recursos con reserva necesita un escritorio.
fn poner_usos(c: &Contexto<'_>, e: &Escritorio) -> Res<()> {
    let (bd, p) = (c.bd, c.persona);
    let l = c.datos["usos"].as_array().filter(|l| l.len() <= 20);
    let quiere = l.and_then(|l| {
        l.iter()
            .map(|x| x.as_str().map(str::to_owned))
            .collect::<Option<BTreeSet<_>>>()
    });
    let Some(quiere) = quiere else {
        return mal("Revisa los recursos.");
    };
    let tenia = usos(bd, &e.id)?.into_iter().collect::<BTreeSet<_>>();
    for i in quiere.difference(&tenia) {
        recursos::buscar(bd, i, Some(p))?;
        if i == "memoria" {
            return mal("La memoria no hace falta marcarla.");
        }
    }
    let sobran = tenia.difference(&quiere).collect::<Vec<_>>();
    // Quitarlo se saltaría la reserva.
    if !sobran.is_empty() && p.rol == Rol::Alumno && e.creador != Some(p.id) {
        return denegado(
            "Este escritorio te lo ha dado tu docente: lo que necesita lo decide su cuenta.",
        );
    }
    for i in sobran {
        bd.execute(
            "DELETE FROM usa WHERE escritorio=? AND recurso=?",
            [&e.id, i],
        )?;
    }
    for i in quiere.difference(&tenia) {
        bd.execute(
            "INSERT INTO usa(escritorio,recurso) VALUES(?,?)",
            [&e.id, i],
        )?;
    }
    Ok(())
}
