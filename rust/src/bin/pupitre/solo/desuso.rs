//! Escritorios que nadie usa: se avisa a su dueño con una fecha y, pasada, van a la papelera.
//!
//! Solo mira lo del principal: lo que hay en otros servidores ni se cuenta aquí ni se toca.
//! Apagado de fábrica. Nada se borra del todo: lo que se tira así no caduca. Si no consta cuándo se
//! usó, o el reloj del servidor ha ido hacia atrás, no se toca.
use super::*;
use chrono::{Local, TimeZone};
use pupitre::permisos::grupos_de;
use rusqlite::OptionalExtension;
use sesion::consultas::horarios_de;
use std::{
    collections::{BTreeMap, HashSet},
    sync::Arc,
};

const DIA: f64 = 86400.;
/// Margen por si el reloj se ha ajustado solo.
const RELOJ: f64 = 300.;
/// En la papelera, lo que llega por no usarse no se borra solo.
const NUNCA: f64 = 1e11;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["desuso"]) => {
            Ruta::nueva(Rol::Admin, |c| recursos::resolver(ver(c)))
        }
        (&Method::POST, ["desuso"]) => Ruta::nueva(Rol::Admin, |c| recursos::resolver(guardar(c))),
        (&Method::POST, ["desuso", "proteger"]) => {
            Ruta::nueva(Rol::Admin, |c| recursos::resolver(proteger(c)))
        }
        (&Method::POST, ["equipos", id, "necesito"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| recursos::resolver(necesito(c)))
        }
        _ => return None,
    })
}

struct Ajustes {
    activo: bool,
    dias: i64,
    aviso: i64,
    tope: i64,
    /// Lo más tarde que ha marcado el reloj.
    reloj: f64,
    /// Desde cuándo se apunta el uso: de lo anterior no hay datos.
    desde: f64,
    /// La última pasada del día.
    pasada: f64,
}

fn ajustes(bd: &Connection) -> rusqlite::Result<Option<Ajustes>> {
    bd.query_row(
        "SELECT activo,dias,aviso,tope,reloj,desde,pasada FROM desuso",
        [],
        |f| {
            Ok(Ajustes {
                activo: f.get(0)?,
                dias: f.get(1)?,
                aviso: f.get(2)?,
                tope: f.get(3)?,
                reloj: f.get(4)?,
                desde: f.get(5)?,
                pasada: f.get(6)?,
            })
        },
    )
    .optional()
}

/// Los ajustes. La primera vez, apagado y contando desde ahora.
fn abrir(bd: &Connection, ahora: f64) -> rusqlite::Result<Ajustes> {
    bd.execute(
        "INSERT OR IGNORE INTO desuso VALUES(1,0,180,14,5,?1,?1,0)",
        [ahora],
    )?;
    ajustes(bd)?.ok_or(rusqlite::Error::QueryReturnedNoRows)
}

fn atrasado(a: &Ajustes, ahora: f64) -> bool {
    ahora < a.reloj - RELOJ
}

struct Uno {
    id: String,
    nombre: String,
    dueno: i64,
    persona: String,
    usuario: String,
    correo: String,
    estado: String,
    uuid: String,
    /// La última vez que consta que se usó, si consta.
    ultimo: Option<f64>,
    protegido: bool,
    avisado: Option<(f64, f64, bool)>,
}

fn todos(bd: &Connection, a: &Ajustes, ahora: f64) -> rusqlite::Result<Vec<Uno>> {
    bd.prepare(
        "SELECT e.id,e.nombre,e.dueno,p.nombre,p.usuario,p.correo,e.estado,e.uuid,e.encendido,e.visto,u.cuando,e.creado,
            EXISTS(SELECT 1 FROM desuso_protegidos x WHERE x.escritorio=e.id),v.avisado,v.fecha,v.correo,
            (SELECT max(w.usado) FROM web_puertos w WHERE w.escritorio=e.id)
         FROM escritorios e JOIN personas p ON p.id=e.dueno LEFT JOIN desuso_usos u ON u.escritorio=e.id
         LEFT JOIN desuso_avisos v ON v.escritorio=e.id
         WHERE e.estado NOT IN('papelera','desechando','borrando') AND e.id NOT IN (SELECT escritorio FROM nodo_escritorios)
         ORDER BY p.nombre,e.nombre",
    )?
    .query_map([], |f| {
        // Iniciado, abierto, en marcha y entrado por la web. SSH y RDP solo entran en lo que está en marcha.
        let usos: [Option<f64>; 4] = [f.get(8)?, f.get(9)?, f.get(10)?, f.get(16)?];
        let creado: f64 = f.get(11)?;
        // De lo creado antes de apuntar el uso, sin ningún uso guardado, no se sabe nada.
        let ultimo = usos
            .into_iter()
            .flatten()
            .chain((creado >= a.desde).then_some(creado))
            .max_by(f64::total_cmp)
            // Una hora del futuro dice que el reloj ha cambiado.
            .filter(|t| *t <= ahora + RELOJ);
        let avisado: Option<f64> = f.get(13)?;
        Ok(Uno {
            id: f.get(0)?,
            nombre: f.get(1)?,
            dueno: f.get(2)?,
            persona: f.get(3)?,
            usuario: f.get(4)?,
            correo: f.get(5)?,
            estado: f.get(6)?,
            uuid: f.get(7)?,
            ultimo,
            protegido: f.get(12)?,
            avisado: match avisado {
                Some(t) => Some((t, f.get(14)?, f.get(15)?)),
                None => None,
            },
        })
    })?
    .collect()
}

/// Lo que deja fuera a un escritorio, además de estar protegido.
fn fuera(
    bd: &Connection,
    x: &Uno,
    programados: &HashSet<String>,
    ahora: f64,
) -> Result<Option<&'static str>, Error> {
    if x.estado != "apagado" {
        return Ok(Some("No está parado."));
    }
    if programados.contains(&x.id) {
        return Ok(Some("Lo inicia o lo para un horario."));
    }
    let hay = |sql: &str| -> rusqlite::Result<bool> { bd.prepare(sql)?.exists([&x.id]) };
    for (sql, que) in [
        // Quien no puede entrar no puede ver el aviso ni salvarlo.
        (
            "SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND NOT p.activa",
            "Su cuenta está desactivada.",
        ),
        (
            "SELECT 1 FROM tanda_puestos x JOIN tandas t ON t.id=x.tanda WHERE x.escritorio=? AND x.hecho=0 AND t.cerrada=0",
            "Espera su turno para iniciarse.",
        ),
        (
            "SELECT 1 FROM nube_maquinas WHERE escritorio=?1
             UNION ALL SELECT 1 FROM reto_maquinas WHERE escritorio=?1
             UNION ALL SELECT 1 FROM reto_jugadores WHERE escritorio=?1
             UNION ALL SELECT 1 FROM laboratorio WHERE escritorio=?1
             UNION ALL SELECT 1 FROM maleta_alumnos WHERE escritorio=?1
             UNION ALL SELECT 1 FROM guardia_puestos WHERE escritorio=?1",
            "Es de una actividad de clase.",
        ),
        (
            "SELECT 1 FROM escritorios WHERE id=? AND (servidor=1 OR temporal=1)",
            "Es un servidor o de usar y tirar.",
        ),
        (
            "SELECT 1 FROM escritorios WHERE id=? AND despliegue IS NOT NULL",
            "Es de una clase.",
        ),
        (
            "SELECT 1 FROM escritorios WHERE id=? AND (entrega<>'' OR edita<>'')",
            "Se está corrigiendo o es de una plantilla.",
        ),
        ("SELECT 1 FROM examen_puestos WHERE escritorio=?", "Es de un examen."),
        (
            "SELECT 1 FROM tarea_para x JOIN tareas t ON t.id=x.tarea WHERE x.escritorio=?1
             AND (t.estado='activa' OR x.entrega IN('pendiente','copiando') OR x.reparto='copiando')
             UNION ALL SELECT 1 FROM entregas WHERE escritorio=?1",
            "Tiene una tarea o una entrega.",
        ),
        (
            "SELECT 1 FROM practica_alumnos WHERE escritorio=?1 OR propia=?1
             UNION ALL SELECT 1 FROM maquinas_entregadas WHERE escritorio=?1
             UNION ALL SELECT 1 FROM maquinas_turno WHERE escritorio=?1",
            "Es de una práctica o una entrega.",
        ),
        (
            "SELECT 1 FROM enlaces WHERE escritorio=?1 UNION ALL SELECT 1 FROM web_compartida WHERE escritorio=?1",
            "Está compartido.",
        ),
        (
            "SELECT 1 FROM escritorios e WHERE e.id=?1 AND EXISTS(SELECT 1 FROM plantillas p WHERE p.volumen IN(e.volumen,e.disco2)
                UNION ALL SELECT 1 FROM escritorios o WHERE o.id<>e.id AND (o.volumen IN(e.volumen,e.disco2) OR o.disco2 IN(e.volumen,nullif(e.disco2,''))))",
            "Otros dependen de su disco.",
        ),
    ] {
        if hay(sql)? {
            return Ok(Some(que));
        }
    }
    let reservas = bd
        .prepare("SELECT ambito,objeto,persona FROM reservas WHERE fin>?")?
        .query_map([ahora], |f| {
            Ok((
                f.get::<_, String>(0)?,
                f.get::<_, String>(1)?,
                f.get::<_, i64>(2)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    if !reservas.is_empty() {
        let grupos = grupos_de(bd, x.dueno)?;
        if reservas.iter().any(|(ambito, objeto, persona)| {
            if ambito == "grupo" {
                *persona == x.dueno || grupos.contains(objeto)
            } else {
                *objeto == x.id
            }
        }) {
            return Ok(Some("Tiene una reserva."));
        }
    }
    Ok(None)
}

fn programados(bd: &Connection) -> Result<HashSet<String>, Error> {
    Ok(horarios_de(bd)
        .incluidos()
        .map_err(|_| "No se han podido leer los horarios.")?)
}

/// Los discos de los que sale otro disco que no es del mismo escritorio.
fn con_hijos(bd: &Connection, motor: &dyn Motor) -> Result<BTreeMap<String, i64>, Error> {
    let inventario = motor.inventario()?;
    let mut suyos = bd.prepare(
        "SELECT volumen FROM escritorios WHERE id=?1 UNION SELECT disco2 FROM escritorios WHERE id=?1 AND disco2<>''
         UNION SELECT volumen FROM puntos WHERE escritorio=?1",
    )?;
    let ids = bd
        .prepare("SELECT id FROM escritorios")?
        .query_map([], |f| f.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut res = BTreeMap::new();
    for id in ids {
        let discos = suyos
            .query_map([&id], |f| f.get::<_, String>(0))?
            .collect::<rusqlite::Result<HashSet<_>>>()?;
        let ajeno = inventario.iter().any(|(nombre, d)| {
            !discos.contains(nombre) && d.base.as_ref().is_some_and(|b| discos.contains(b))
        });
        let ocupado = discos
            .iter()
            .filter_map(|v| inventario.get(v))
            .map(|d| d.medida.ocupado)
            .sum::<i64>();
        // Negativo: de él depende otro disco.
        res.insert(id, if ajeno { -1 } else { ocupado });
    }
    Ok(res)
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, recursos::Fallo> {
    let a = abrir(c.bd, c.ahora)?;
    let programados = programados(c.bd)?;
    let ocupan = con_hijos(c.bd, &*c.motor)?;
    let (mut lista, mut sin_datos) = (vec![], 0);
    for x in todos(c.bd, &a, c.ahora)? {
        let ocupa = ocupan.get(&x.id).copied().unwrap_or(0);
        if ocupa < 0 || fuera(c.bd, &x, &programados, c.ahora)?.is_some() {
            continue;
        }
        let Some(ultimo) = x.ultimo else {
            sin_datos += 1;
            continue;
        };
        lista.push(
            json!({"id":x.id,"nombre":x.nombre,"dueno":x.persona,"ultimo":ultimo,"ocupa":ocupa,
            "protegido":x.protegido,"fecha":x.avisado.map(|v| v.1)}),
        );
    }
    let v = json!({
        "ajustes": {"activo":a.activo,"dias":a.dias,"aviso":a.aviso,"tope":a.tope},
        "atrasado": atrasado(&a, c.ahora),
        "correo": sesion::consultas::hay_correo(c.bd)?,
        "ahora": c.ahora,
        "sin_datos": sin_datos,
        "lista": lista,
    });
    Ok(Cambio::json(StatusCode::OK, v, None))
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, recursos::Fallo> {
    let entero = |k: &str, de: i64, a: i64| c.datos[k].as_i64().filter(|n| (de..=a).contains(n));
    let (Some(activo), Some(dias), Some(aviso), Some(tope)) = (
        c.datos["activo"].as_bool(),
        entero("dias", 30, 1095),
        entero("aviso", 7, 90),
        entero("tope", 1, 50),
    ) else {
        return recursos::mal(
            "Sin usar: de 30 días a 3 años. Aviso: de 7 a 90 días. Cada día, de 1 a 50 escritorios.",
        );
    };
    let antes = abrir(c.bd, c.ahora)?;
    c.bd.execute(
        "UPDATE desuso SET activo=?,dias=?,aviso=?,tope=?",
        params![activo, dias, aviso, tope],
    )?;
    // Al cambiar qué se considera sin usar o cuánto se avisa, los avisos empiezan de nuevo.
    if activo != antes.activo || dias != antes.dias || aviso != antes.aviso {
        c.bd.execute("DELETE FROM desuso_avisos", [])?;
        // Con el reloj bien puesto otra vez, volver a activarlo lo toma como referencia.
        c.bd.execute("UPDATE desuso SET pasada=0,reloj=?", [c.ahora])?;
    }
    Ok(Cambio::bien(&if activo {
        format!(
            "Activa la limpieza de lo que nadie usa: {dias} días sin usar, {aviso} de aviso, {tope} al día"
        )
    } else {
        "Desactiva la limpieza de lo que nadie usa".into()
    }))
}

fn proteger(c: &mut Contexto<'_>) -> Result<Cambio, recursos::Fallo> {
    let id = c.datos["id"].as_str().unwrap_or("");
    let nombre: Option<String> =
        c.bd.query_row("SELECT nombre FROM escritorios WHERE id=?", [id], |f| {
            f.get(0)
        })
        .optional()?;
    let (Some(nombre), Some(si)) = (nombre, c.datos["si"].as_bool()) else {
        return recursos::falta("Ese escritorio no existe.");
    };
    if si {
        c.bd.execute("INSERT OR IGNORE INTO desuso_protegidos VALUES(?)", [id])?;
        c.bd.execute("DELETE FROM desuso_avisos WHERE escritorio=?", [id])?;
    } else {
        c.bd.execute("DELETE FROM desuso_protegidos WHERE escritorio=?", [id])?;
    }
    Ok(Cambio::bien(&format!(
        "{} «{nombre}» de la limpieza",
        if si { "Protege" } else { "Deja de proteger" }
    )))
}

/// «Lo sigo necesitando»: cuenta como un uso. Solo su dueño o administración.
fn necesito(c: &mut Contexto<'_>) -> Result<Cambio, recursos::Fallo> {
    let id = c.camino[1];
    let nombre: Option<String> =
        c.bd.query_row(
            "SELECT nombre FROM escritorios WHERE id=?1 AND (dueno=?2 OR ?3) AND estado NOT IN('papelera','desechando','borrando')",
            params![id, c.persona.id, c.persona.rol == Rol::Admin],
            |f| f.get(0),
        )
        .optional()?;
    let Some(nombre) = nombre else {
        return recursos::falta("Ese escritorio no existe.");
    };
    usado(c.bd, id, c.ahora)?;
    Ok(Cambio::bien(&format!("Sigue necesitando «{nombre}»")))
}

/// Apunta un uso y retira el aviso.
pub(super) fn usado(bd: &Connection, id: &str, ahora: f64) -> rusqlite::Result<()> {
    bd.execute(
        "INSERT OR REPLACE INTO desuso_usos VALUES(?,?)",
        params![id, ahora],
    )?;
    bd.execute("DELETE FROM desuso_avisos WHERE escritorio=?", [id])?;
    Ok(())
}

pub(super) struct Carta {
    persona: i64,
    para: String,
    ids: Vec<String>,
    texto: String,
}

fn dia(t: f64) -> String {
    Local
        .timestamp_opt(t as i64, 0)
        .earliest()
        .map(|d| d.format("%-d/%-m/%Y").to_string())
        .unwrap_or_default()
}

/// Una vuelta. Cada minuto apunta lo que está en marcha y retira los avisos de lo que ya no toca; una vez
/// al día avisa y manda a la papelera, como mucho `tope` de cada. Devuelve los correos por mandar.
pub(super) fn revisar(e: &mut Estado, ahora: f64) -> Result<Vec<Carta>, Error> {
    let Estado { bd, motor, .. } = e;
    let vivos = motor.en_marcha()?;
    let (a, hacer) = bd.a_la_vez(|bd| {
        let a = abrir(bd, ahora)?;
        bd.execute(
            "INSERT OR REPLACE INTO desuso_usos SELECT id,?1 FROM escritorios e
             WHERE estado IN('arrancando','listo','apagando','guardando','suspendiendo','suspendido')",
            [ahora],
        )?;
        bd.execute(
            "DELETE FROM desuso_avisos WHERE escritorio IN
             (SELECT v.escritorio FROM desuso_avisos v JOIN desuso_usos u ON u.escritorio=v.escritorio WHERE u.cuando>=v.avisado)",
            [],
        )?;
        if atrasado(&a, ahora) {
            return Ok((a, false));
        }
        // Tras un salto, o con el portal parado días, nadie ha podido ver el aviso: se cuenta otra vez.
        if ahora - a.reloj > 2. * DIA {
            bd.execute(
                "UPDATE desuso_avisos SET fecha=max(fecha,?)",
                [ahora + a.aviso as f64 * DIA],
            )?;
        }
        // Desactivada no hay nada que vigilar, y así no se escribe cada minuto.
        if a.activo {
            bd.execute("UPDATE desuso SET reloj=?", [ahora.max(a.reloj)])?;
        }
        let hacer = a.activo;
        Ok((a, hacer))
    })?;
    if !hacer {
        return Ok(vec![]);
    }
    let diaria = a.pasada == 0. || ahora - a.pasada >= DIA;
    let ocupan = con_hijos(&bd.0, motor)?;
    let mut cartas: BTreeMap<i64, Carta> = BTreeMap::new();
    let mut copia = motor.clone();
    bd.a_la_vez(|bd| {
        let programados = programados(bd)?;
        let limite = ahora - a.dias as f64 * DIA;
        let mut tocan = vec![];
        for x in todos(bd, &a, ahora)? {
            let vale = !x.protegido
                && !vivos.contains(&x.uuid)
                && ocupan.get(&x.id).is_none_or(|n| *n >= 0)
                && x.ultimo.is_some_and(|t| t < limite)
                && fuera(bd, &x, &programados, ahora)?.is_none();
            if vale {
                tocan.push(x);
            } else if x.avisado.is_some() {
                bd.execute("DELETE FROM desuso_avisos WHERE escritorio=?", [&x.id])?;
            }
        }
        if !diaria {
            return Ok(());
        }
        // Lo que más lleva sin usarse, primero.
        tocan.sort_by(|x, y| {
            x.ultimo
                .partial_cmp(&y.ultimo)
                .unwrap_or(std::cmp::Ordering::Equal)
        });
        let (mut tirados, mut avisados) = (0, 0);
        for x in &tocan {
            match x.avisado {
                Some((_, fecha, _)) if fecha <= ahora && tirados < a.tope => {
                    tirar(bd, &mut copia, x, ahora)?;
                    tirados += 1;
                }
                None if avisados < a.tope => {
                    bd.execute(
                        "INSERT INTO desuso_avisos VALUES(?,?,?,0)",
                        params![x.id, ahora, ahora + a.aviso as f64 * DIA],
                    )?;
                    avisados += 1;
                }
                _ => {}
            }
        }
        for x in &tocan {
            let carta: Option<(f64, bool)> = bd
                .query_row(
                    "SELECT fecha,correo FROM desuso_avisos WHERE escritorio=?",
                    [&x.id],
                    |f| Ok((f.get(0)?, f.get(1)?)),
                )
                .optional()?;
            if let Some((fecha, false)) = carta
                && !x.correo.is_empty()
            {
                let c = cartas.entry(x.dueno).or_insert_with(|| Carta {
                    persona: x.dueno,
                    para: x.correo.clone(),
                    ids: vec![],
                    texto: String::new(),
                });
                c.ids.push(x.id.clone());
                c.texto
                    .push_str(&format!("- «{}»: el {}\n", x.nombre, dia(fecha)));
            }
        }
        bd.execute("UPDATE desuso SET pasada=?", [ahora])?;
        Ok(())
    })?;
    *motor = copia;
    Ok(cartas.into_values().collect())
}

fn tirar(bd: &Connection, m: &mut dyn Motor, x: &Uno, ahora: f64) -> Result<(), Error> {
    // Su dueño consta como quien lo tira: así lo ve en su papelera y lo puede recuperar.
    bd.execute(
        "INSERT OR REPLACE INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca,lote)
         VALUES('escritorio',?,?,?,?,'no usarse',?,?,'')",
        params![x.id, x.nombre, x.dueno, x.dueno, ahora, NUNCA],
    )?;
    escritorios::llevar(bd, m, &x.id, ahora)?;
    // En su historia consta por qué.
    bd.execute(
        "UPDATE historia SET texto='Nadie lo usaba.' WHERE n=(SELECT max(n) FROM historia WHERE escritorio=? AND tipo='papelera')",
        [&x.id],
    )?;
    bd.execute("DELETE FROM desuso_avisos WHERE escritorio=?", [&x.id])?;
    bd.execute(
        "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
        params![
            ahora,
            format!(
                "Manda a la papelera «{}» de {}: nadie lo usaba",
                x.nombre, x.usuario
            )
        ],
    )?;
    Ok(())
}

impl PortalSolo {
    pub(crate) fn vigilar_desuso(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        let prisa = cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_PRISA").is_some();
        let cada = Duration::from_secs(if prisa { 1 } else { 60 });
        tokio::spawn(async move {
            loop {
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || -> Result<(), Error> {
                    let cartas = revisar(&mut *p.estado()?, segundos()?)?;
                    p.mandar_desuso(cartas)
                })
                .await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se ha podido mirar lo que nadie usa.");
                }
                tokio::time::sleep(cada).await;
            }
        });
    }

    /// El correo sale sin tener la base cogida. Si falla, se vuelve a intentar en la pasada siguiente.
    fn mandar_desuso(&self, cartas: Vec<Carta>) -> Result<(), Error> {
        if cartas.is_empty() {
            return Ok(());
        }
        let (cfg, clave, sitio) = {
            let e = self.estado()?;
            let cfg = sesion::ajuste(&e.bd.0, "correo")?;
            if cfg["servidor"].as_str().is_none_or(str::is_empty) {
                return Ok(());
            }
            let clave = if cfg["usuario"].as_str().is_some_and(|s| !s.is_empty()) {
                configuracion_acceso::secreto(&e.bd.0, "correo")?
            } else {
                None
            };
            let sitio = sesion::ajuste(&e.bd.0, "direccion")?;
            (cfg, clave, sitio.as_str().unwrap_or_default().to_owned())
        };
        for c in cartas {
            let texto = format!(
                "Hace tiempo que nadie usa estos escritorios tuyos de Pupitre. En la fecha que se indica irán a la papelera:\n\n{}\nNo se borran: se pueden recuperar. Si los sigues necesitando, inícialos o pulsa «Lo sigo necesitando» en el portal.\n{sitio}",
                c.texto
            );
            let res = correo_smtp::enviar_motivo(
                &cfg,
                clave.as_deref(),
                &c.para,
                "Escritorios sin usar en Pupitre",
                &texto,
            );
            self.resultado_correo(
                &res.as_ref()
                    .map(|_| ())
                    .map_err(|m| error(StatusCode::BAD_GATEWAY, m)),
            );
            if res.is_ok() {
                let mut e = self.estado()?;
                e.bd.a_la_vez(|bd| {
                    for id in &c.ids {
                        bd.execute(
                            "UPDATE desuso_avisos SET correo=1 WHERE escritorio=? AND EXISTS(SELECT 1 FROM escritorios WHERE id=escritorio AND dueno=?)",
                            params![id, c.persona],
                        )?;
                    }
                    Ok(())
                })?;
            }
        }
        Ok(())
    }
}

#[cfg(test)]
#[path = "desuso/pruebas.rs"]
mod pruebas;
