//! Red viva: el mapa de una red de prácticas, el cable de cada máquina y cuánto pasa por ella.
//! Los cortes los hace el conmutador, así que valen al momento y no tocan la máquina. Del tráfico solo se ven cabeceras.
use super::*;
use recursos::{Fallo, Res, falta, mal, resolver};
use redes::{Red, denegado};
use rusqlite::{OptionalExtension, params};
use std::{
    collections::{BTreeMap, BTreeSet, HashMap},
    sync::Arc,
    time::{Duration, Instant},
};

/// Va antes del guardián, que no deja cambiar el esquema. Un cable cortado se va con su tarjeta: el disparador es de esta conexión.
pub(crate) const PREPARAR: &str = "
CREATE TABLE IF NOT EXISTS red_cortes(red INTEGER NOT NULL, escritorio TEXT NOT NULL, por INTEGER NOT NULL,
    docente INTEGER NOT NULL, cuando REAL NOT NULL, PRIMARY KEY(red,escritorio)) WITHOUT ROWID;
DELETE FROM red_cortes WHERE NOT EXISTS(SELECT 1 FROM tarjetas t WHERE t.red=red_cortes.red AND t.escritorio=red_cortes.escritorio);
CREATE TEMP TRIGGER red_cortes_sin_tarjeta AFTER DELETE ON main.tarjetas BEGIN
    DELETE FROM red_cortes WHERE red=OLD.red AND escritorio=OLD.escritorio;
END;";

/// Cada cuánto, como mucho, tiene que volver a preguntar quien mira.
const MIRANDO: Duration = Duration::from_secs(6);
/// Lo contado hace más que esto ya no se enseña.
const FRESCO: Duration = Duration::from_secs(4);

#[derive(Default)]
struct Dentro {
    /// Red, quién y la última vez que preguntó.
    miran: HashMap<i64, HashMap<i64, Instant>>,
    /// Redes que hay que pedir al conmutador al soltar el estado.
    pedidas: BTreeSet<i64>,
    contado: HashMap<i64, (Instant, Value)>,
    pasos: paso_a_paso::Pasos,
}

/// Lo que solo vale mientras el portal está en marcha. La comparten las peticiones y quien lee al conmutador.
#[derive(Clone, Default)]
pub(super) struct Memoria(Arc<Mutex<Dentro>>);

impl Memoria {
    fn dentro(&self) -> std::sync::MutexGuard<'_, Dentro> {
        self.0
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
    /// Las redes paso a paso.
    pub fn con_pasos<T>(&self, f: impl FnOnce(&mut paso_a_paso::Pasos) -> T) -> T {
        f(&mut self.dentro().pasos)
    }
    pub fn pedidas(&self) -> Vec<i64> {
        std::mem::take(&mut self.dentro().pedidas)
            .into_iter()
            .collect()
    }
    /// La respuesta del conmutador: red y su resumen.
    pub fn contado(&self, x: &serde_json::Map<String, Value>) {
        let mut d = self.dentro();
        d.contado.retain(|_, (t, _)| t.elapsed() < FRESCO);
        for (red, resumen) in x {
            if let Ok(red) = red.parse() {
                d.contado.insert(red, (Instant::now(), resumen.clone()));
            }
        }
    }
    /// Apunta que mira. Devuelve si no lo estaba haciendo ya.
    fn mirar(&self, red: i64, quien: i64) -> bool {
        let mut d = self.dentro();
        d.pedidas.insert(red);
        d.miran
            .entry(red)
            .or_default()
            .insert(quien, Instant::now())
            .is_none_or(|t| t.elapsed() >= MIRANDO)
    }
    fn miran(&self, red: i64) -> Vec<i64> {
        let mut d = self.dentro();
        d.miran.retain(|_, l| {
            l.retain(|_, t| t.elapsed() < MIRANDO);
            !l.is_empty()
        });
        d.miran
            .get(&red)
            .map_or_else(Vec::new, |l| l.keys().copied().collect())
    }
    fn resumen(&self, red: i64) -> Option<Value> {
        let d = self.dentro();
        let (t, v) = d.contado.get(&red)?;
        (t.elapsed() < FRESCO).then(|| v.clone())
    }
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    let leer = matches!(*m, Method::GET | Method::HEAD);
    Some(match camino {
        ["red-viva"] if leer => Ruta::nueva(Rol::Alumno, |c| resolver(lista(c))),
        ["red-viva", "avisos"] if leer => Ruta::nueva(Rol::Alumno, |c| resolver(avisos(c))),
        ["red-viva", "escritorio", i] if leer && !i.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(de_escritorio(c)))
        }
        ["red-viva", i] if leer && numero(i) => Ruta::nueva(Rol::Alumno, |c| resolver(mapa(c))),
        ["red-viva", i, "cable"] if m == Method::POST && numero(i) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(cable(c)))
        }
        ["red-viva", i, "trafico"] if m == Method::POST && numero(i) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(trafico(c)))
        }
        _ => return None,
    })
}

/// Alguna máquina de esa red es de otra persona.
pub(super) fn con_ajenas(bd: &Connection, red: i64, persona: i64) -> rusqlite::Result<bool> {
    bd.prepare(
        "SELECT 1 FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio
        WHERE t.red=? AND e.dueno<>? AND e.estado NOT IN('papelera','desechando')",
    )?
    .exists(params![red, persona])
}

/// El docente, en las redes que administra. El alumnado, solo en una suya en la que todo es suyo.
fn gobierna(bd: &Connection, p: &Persona, r: &Red) -> rusqlite::Result<bool> {
    Ok(r.la_gobierna(bd, p)? && (p.al_menos(Rol::Docente) || !con_ajenas(bd, r.id, p.id)?))
}

pub(super) fn red(c: &Contexto<'_>) -> Res<Red> {
    let r =
        c.bd.query_row(
            &format!("{} WHERE id=?", redes::RED),
            [c.camino[1].parse::<i64>().unwrap_or(-1)],
            redes::leer_red,
        )
        .optional()?;
    match r {
        Some(r) if gobierna(c.bd, c.persona, &r)? => Ok(r),
        Some(r) if r.la_usa(c.bd, c.persona)? => denegado(
            "El mapa de esa red lo tiene quien la administra. Siendo de alumnado, hace falta que la red y todas sus máquinas sean tuyas.",
        ),
        _ => falta("Esa red no existe."),
    }
}

fn en_examen(bd: &Connection, escritorio: &str) -> rusqlite::Result<bool> {
    bd.prepare("SELECT 1 FROM examen_puestos WHERE escritorio=? AND fase='dentro'")?
        .exists([escritorio])
}

pub(super) struct Nodo {
    pub id: String,
    nombre: String,
    estado: String,
    dueno: String,
    numero: i64,
    puerto: Option<i64>,
    /// Quién lo ha cortado, cuándo y si fue alguien que da clase.
    corte: Option<(String, f64, bool)>,
    examen: bool,
}

/// Las máquinas de la red que puede ver, y cuántas más hay.
pub(super) fn nodos(c: &Contexto<'_>, red: i64) -> Result<(Vec<Nodo>, usize), Error> {
    let mut s = c.bd.prepare(
        "SELECT e.id,e.nombre,e.estado,p.nombre,t.numero,n.puerto,x.cuando,q.nombre,x.docente
        FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio JOIN personas p ON p.id=e.dueno
        LEFT JOIN enchufes n ON n.escritorio=e.id AND n.red=t.red
        LEFT JOIN red_cortes x ON x.red=t.red AND x.escritorio=e.id LEFT JOIN personas q ON q.id=x.por
        WHERE t.red=? AND e.estado NOT IN('papelera','desechando','borrando') ORDER BY p.nombre,e.nombre,e.id",
    )?;
    let mut filas = s.query([red])?;
    let (mut l, mut otros) = (vec![], 0);
    while let Some(f) = filas.next()? {
        let id: String = f.get(0)?;
        if redes::alcanzado(c, &id).is_err() {
            otros += 1;
            continue;
        }
        let cuando: Option<f64> = f.get(6)?;
        l.push(Nodo {
            examen: en_examen(c.bd, &id)?,
            id,
            nombre: f.get(1)?,
            estado: f.get(2)?,
            dueno: f.get(3)?,
            numero: f.get(4)?,
            puerto: f.get(5)?,
            corte: match cuando {
                Some(t) => Some((
                    f.get::<_, Option<String>>(7)?
                        .unwrap_or_else(|| "alguien".into()),
                    t,
                    f.get(8)?,
                )),
                None => None,
            },
        });
    }
    Ok((l, otros))
}

fn nombres(bd: &Connection, ids: &[i64]) -> rusqlite::Result<Vec<String>> {
    let mut l = vec![];
    for id in ids {
        l.extend(
            bd.query_row("SELECT nombre FROM personas WHERE id=?", [id], |f| f.get(0))
                .optional()?,
        );
    }
    l.sort();
    Ok(l)
}

fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut res = vec![];
    for r in redes::todas(c.bd, "ORDER BY clase,nombre,id", [])? {
        if !gobierna(c.bd, c.persona, &r)? {
            continue;
        }
        let total: i64 = c.bd.query_row(
            "SELECT COUNT(*) FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio
            WHERE t.red=? AND e.estado NOT IN('papelera','desechando','borrando')",
            [r.id],
            |f| f.get(0),
        )?;
        if r.personal && total == 0 {
            continue;
        }
        let cortados: i64 =
            c.bd.query_row("SELECT COUNT(*) FROM red_cortes WHERE red=?", [r.id], |f| {
                f.get(0)
            })?;
        let de = nombres(c.bd, &[r.dueno])?.pop().unwrap_or_default();
        res.push(json!({"id":r.id,"nombre":r.nombre,"clase":r.clase(),"de":de,"total":total,"cortados":cortados}));
    }
    Ok(Cambio::json(StatusCode::OK, res.into(), None))
}

fn mapa(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = red(c)?;
    let (l, otros) = nodos(c, r.id)?;
    let alumno = !c.persona.al_menos(Rol::Docente);
    let rango = redes::Rango::guardado(&r.rango)?;
    let mut lista = vec![];
    for n in l {
        let ip = if r.dhcp {
            rango.ip(n.numero)?
        } else {
            String::new()
        };
        let de_docente = n.corte.as_ref().is_some_and(|x| x.2);
        lista.push(json!({"id":n.id,"nombre":n.nombre,"dueno":n.dueno,"estado":n.estado,"ip":ip,
            "encendido":matches!(n.estado.as_str(), "listo" | "arrancando" | "apagando"),"unido":n.puerto.is_some(),
            "cortado":n.corte.map(|(por, cuando, _)| json!({"por":por,"cuando":cuando})),
            "examen":n.examen,"puede":!n.examen && !(alumno && de_docente)}));
    }
    let miran = nombres(c.bd, &c.aula.red_viva.miran(r.id))?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"id":r.id,"nombre":r.nombre,"clase":r.clase(),"rango":r.rango,"dhcp":r.dhcp,"nodos":lista,"otros":otros,
            "miran":miran,"prueba":!c.motor.tarda()}),
        None,
    ))
}

fn cable(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = red(c)?;
    let (Some(id), Some(cortar)) = (c.datos["escritorio"].as_str(), c.datos["cortar"].as_bool())
    else {
        return mal("Elige la máquina y si se corta o se conecta.");
    };
    let id = id.to_owned();
    let conectada =
        c.bd.prepare("SELECT 1 FROM tarjetas WHERE red=? AND escritorio=?")?
            .exists(params![r.id, id])?;
    if !conectada {
        return falta("Ese escritorio no está en esta red.");
    }
    redes::alcanzado(c, &id)?;
    if let Some(no) = escritorios::examen(c, &id)? {
        return Err(Fallo::Hecho(no));
    }
    let docente = c.persona.al_menos(Rol::Docente);
    let de_docente: Option<bool> =
        c.bd.query_row(
            "SELECT docente FROM red_cortes WHERE red=? AND escritorio=?",
            params![r.id, id],
            |f| f.get(0),
        )
        .optional()?;
    if !docente && !cortar && de_docente == Some(true) {
        return denegado("Este cable lo ha cortado tu docente: solo se conecta desde su cuenta.");
    }
    let (maquina, usuario): (String, String) = c.bd.query_row(
        "SELECT e.nombre,p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
        [&id],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?;
    if cortar {
        c.bd.execute(
            "INSERT INTO red_cortes(red,escritorio,por,docente,cuando) VALUES(?,?,?,?,?) ON CONFLICT DO UPDATE
            SET por=excluded.por,docente=1,cuando=excluded.cuando WHERE excluded.docente AND NOT red_cortes.docente",
            params![r.id, id, c.persona.id, docente, c.ahora],
        )?;
    } else {
        c.bd.execute(
            "DELETE FROM red_cortes WHERE red=? AND escritorio=?",
            params![r.id, id],
        )?;
    }
    let que = if cortar { "Corta" } else { "Conecta" };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true}),
        Some(format!(
            "{que} el cable de «{maquina}» de {usuario} en la red «{}»",
            r.nombre
        )),
    ))
}

/// Una conversación, con los extremos ya traducidos. Las cifras son por segundo.
type Flujos = BTreeMap<(String, String, String, u64), [f64; 2]>;

fn trafico(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = red(c)?;
    let (l, _) = nodos(c, r.id)?;
    if !c.persona.al_menos(Rol::Docente) {
        for n in &l {
            if let Some(no) = escritorios::limite_examen(c, &n.id, "ver")? {
                return Err(Fallo::Hecho(no));
            }
            if n.examen {
                return Err(Fallo::Aviso(
                    StatusCode::CONFLICT,
                    "Durante un examen no se puede mirar el tráfico.".into(),
                ));
            }
        }
    }
    let nuevo = c.aula.red_viva.mirar(r.id, c.persona.id);
    let puertos = l
        .iter()
        .filter_map(|n| Some((n.puerto?, n.id.as_str())))
        .collect::<HashMap<_, _>>();
    let extremo = |v: &Value| match v.as_i64() {
        Some(0) => "todos".to_owned(),
        Some(-1) => "servicio".to_owned(),
        p => p
            .and_then(|p| puertos.get(&p))
            .map_or_else(|| "otro".to_owned(), |id| (*id).to_owned()),
    };
    let mut flujos = Flujos::new();
    let mut ventana = 1.;
    if let Some(x) = c.aula.red_viva.resumen(r.id) {
        ventana = x["ventana"].as_f64().unwrap_or(1.).max(1.);
        for f in x["flujos"].as_array().into_iter().flatten() {
            let clave = (
                extremo(&f["de"]),
                extremo(&f["a"]),
                f["tipo"].as_str().unwrap_or("otro").to_owned(),
                f["puerto"].as_u64().unwrap_or(0),
            );
            let y = flujos.entry(clave).or_default();
            y[0] += f["tramas"].as_f64().unwrap_or(0.) / ventana;
            y[1] += f["octetos"].as_f64().unwrap_or(0.) / ventana;
        }
    }
    // Con el motor de pruebas no hay máquinas que hablen: se enseña un ejemplo, dicho bien claro.
    let prueba = flujos.is_empty() && !c.motor.tarda();
    if prueba {
        let vivas = l
            .iter()
            .filter(|n| n.puerto.is_some() && (n.corte.is_none() || n.examen))
            .map(|n| n.id.as_str())
            .collect::<Vec<_>>();
        flujos = de_prueba(&vivas, c.ahora as u64);
    }
    let flujos = flujos
        .into_iter()
        .map(|((de, a, tipo, puerto), [tramas, octetos])| {
            json!({"de":de,"a":a,"tipo":tipo,"puerto":puerto,
                "tramas":(tramas * 10.).round() / 10.,"octetos":octetos.round()})
        })
        .collect::<Vec<_>>();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ventana":ventana,"prueba":prueba,"flujos":flujos}),
        nuevo.then(|| format!("Mira el tráfico de la red «{}»", r.nombre)),
    ))
}

/// Tráfico inventado entre las máquinas unidas, que va cambiando. Solo con el motor de pruebas.
fn de_prueba(l: &[&str], segundo: u64) -> Flujos {
    let mut x = Flujos::new();
    let mut pon = |de: &str, a: &str, tipo: &str, puerto, tramas: u64, tam: u64| {
        let y = x
            .entry((de.to_owned(), a.to_owned(), tipo.to_owned(), puerto))
            .or_default();
        y[0] += tramas as f64;
        y[1] += (tramas * tam) as f64;
    };
    for (i, id) in (0u64..).zip(l) {
        let ritmo = (segundo / 4 + i) % 4;
        pon(id, "todos", "arp", 0, 1, 42);
        pon(id, "servicio", "dhcp", 0, 1, 342);
        let Some(primero) = l.first().filter(|p| *p != id) else {
            continue;
        };
        if ritmo > 0 {
            pon(id, primero, "tcp", 80, 3 * ritmo, 200);
            pon(primero, id, "tcp", 80, 4 * ritmo, 900);
        } else {
            pon(id, primero, "icmp", 0, 1, 98);
            pon(id, primero, "dns", 0, 1, 80);
        }
    }
    x
}

/// Los cortes de un escritorio, quién mira alguna de sus redes, sin contar a quien pregunta, y cuáles van paso a paso.
fn de_uno(
    c: &Contexto<'_>,
    id: &str,
    cortes: &mut Vec<Value>,
    miran: &mut Vec<Value>,
    pasos: &mut Vec<Value>,
) -> Res<()> {
    let e: (String, String) = c.bd.query_row(
        "SELECT e.nombre,p.nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?;
    let l =
        c.bd.prepare(
            "SELECT r.id,r.nombre,x.cuando,q.nombre FROM tarjetas t JOIN redes r ON r.id=t.red
        LEFT JOIN red_cortes x ON x.red=t.red AND x.escritorio=t.escritorio LEFT JOIN personas q ON q.id=x.por
        WHERE t.escritorio=? ORDER BY t.orden",
        )?
        .query_map([id], |f| {
            Ok((
                f.get::<_, i64>(0)?,
                f.get::<_, String>(1)?,
                f.get::<_, Option<f64>>(2)?,
                f.get::<_, Option<String>>(3)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let examen = en_examen(c.bd, id)?;
    for (red, nombre, cuando, por) in l {
        if let Some(cuando) = cuando.filter(|_| !examen) {
            cortes.push(
                json!({"escritorio":id,"nombre":e.0,"dueno":e.1,"red":red,"red_nombre":nombre,
                "cuando":cuando,"por":por.unwrap_or_else(|| "alguien".into())}),
            );
        }
        let paso = c.aula.red_viva.con_pasos(|p| {
            p.quien(red)
                .map(|(_, quien, grabar)| (quien.to_owned(), grabar))
        });
        if let Some((quien, grabar)) = paso
            && !pasos.iter().any(|x| x["red"] == red)
        {
            pasos.push(json!({"red":red,"red_nombre":nombre,"quien":quien,"grabar":grabar}));
        }
        let otros = c
            .aula
            .red_viva
            .miran(red)
            .into_iter()
            .filter(|x| *x != c.persona.id)
            .collect::<Vec<_>>();
        if !otros.is_empty() && !miran.iter().any(|x| x["red"] == red) {
            miran.push(json!({"red":red,"red_nombre":nombre,"quienes":nombres(c.bd, &otros)?}));
        }
    }
    Ok(())
}

/// Las redes paso a paso solo se nombran cuando las hay.
fn avisado(mut x: Value, pasos: Vec<Value>) -> Cambio {
    if !pasos.is_empty() {
        x["pasos"] = pasos.into();
    }
    Cambio::json(StatusCode::OK, x, None)
}

/// Lo que hay que saber sin abrir el mapa: cables cortados a los que llega, quién mira sus redes y si tiene algún mapa.
fn avisos(c: &mut Contexto<'_>) -> Res<Cambio> {
    let p = c.persona;
    // De lo que alcanza, lo cortado. De lo suyo, además, quién mira.
    let ids = c
        .bd
        .prepare(
            "SELECT DISTINCT e.id,e.dueno FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio
            WHERE e.estado NOT IN('papelera','desechando','borrando')
            AND (e.dueno=?1 OR EXISTS(SELECT 1 FROM red_cortes x WHERE x.red=t.red AND x.escritorio=t.escritorio))",
        )?
        .query_map([p.id], |f| Ok((f.get::<_, String>(0)?, f.get::<_, i64>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let (mut cortes, mut miran, mut pasos) = (vec![], vec![], vec![]);
    for (id, dueno) in ids {
        if redes::alcanzado(c, &id).is_err() {
            continue;
        }
        let (mut mirones, mut suyos) = (vec![], vec![]);
        de_uno(c, &id, &mut cortes, &mut mirones, &mut suyos)?;
        if dueno == p.id {
            for x in suyos {
                if !pasos.contains(&x) {
                    pasos.push(x);
                }
            }
            for x in mirones {
                if !miran.contains(&x) {
                    miran.push(x);
                }
            }
        }
    }
    let mut mapas = p.al_menos(Rol::Docente);
    if !mapas {
        for r in redes::todas(c.bd, "WHERE dueno=?", [p.id])? {
            mapas |= gobierna(c.bd, p, &r)?;
        }
    }
    Ok(avisado(
        json!({"cortes":cortes,"miran":miran,"mapas":mapas}),
        pasos,
    ))
}

/// Lo mismo para la consola de un escritorio, sea de quien sea.
fn de_escritorio(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2].to_owned();
    redes::alcanzado(c, &id)?;
    let (mut cortes, mut miran, mut pasos) = (vec![], vec![], vec![]);
    de_uno(c, &id, &mut cortes, &mut miran, &mut pasos)?;
    Ok(avisado(json!({"cortes":cortes,"miran":miran}), pasos))
}
