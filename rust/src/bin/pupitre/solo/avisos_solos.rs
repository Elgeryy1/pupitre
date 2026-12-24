//! Avisos que salen solos: la papelera antes de borrar, la cuota casi llena y las cuentas de administración nuevas.
//! Las cuentas las apunta la propia base con dos disparadores: valga el camino que valga, no se escapa ninguno.
use super::*;
use chrono::{DateTime, Local};
use rusqlite::OptionalExtension;
use std::path::Path;

const DIA: f64 = 86_400.0;
/// Cada cuánto se miran las cuotas. Lo demás, en cada vuelta.
const CUOTAS: Duration = Duration::from_secs(600);
const INTENTOS: i64 = 5;

const TABLA: &str = "
CREATE TABLE IF NOT EXISTS avisos_solos(
  id INTEGER PRIMARY KEY, persona INTEGER NOT NULL, tipo TEXT NOT NULL, clave TEXT NOT NULL,
  datos TEXT NOT NULL DEFAULT '', por TEXT, creado REAL NOT NULL DEFAULT 0, cerrado REAL,
  activo INTEGER NOT NULL DEFAULT 1, correo REAL, proximo REAL NOT NULL DEFAULT 0,
  fallos INTEGER NOT NULL DEFAULT 0, UNIQUE(persona,tipo,clave));
CREATE TRIGGER IF NOT EXISTS avisos_solos_alta AFTER INSERT ON personas WHEN NEW.rol='admin' BEGIN
  INSERT INTO avisos_solos(persona,tipo,clave,datos)
  SELECT id,'admin',NEW.id||':'||hex(randomblob(6)),NEW.nombre||' ('||NEW.usuario||')'
  FROM personas WHERE rol='admin' AND id<>NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS avisos_solos_ascenso AFTER UPDATE OF rol ON personas WHEN NEW.rol='admin' AND OLD.rol<>'admin' BEGIN
  INSERT INTO avisos_solos(persona,tipo,clave,datos)
  SELECT id,'admin',NEW.id||':'||hex(randomblob(6)),NEW.nombre||' ('||NEW.usuario||')'
  FROM personas WHERE rol='admin' AND id<>NEW.id;
END;
CREATE TRIGGER IF NOT EXISTS avisos_solos_baja AFTER DELETE ON personas BEGIN
  DELETE FROM avisos_solos WHERE persona=OLD.id;
END;";

/// Se llama al abrir la base, antes de poner el autorizador. `ruta`: la de `portal.db`.
pub(crate) fn crear(bd: &Connection, ruta: &Path) -> Result<(), Error> {
    if !bd
        .prepare("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personas'")?
        .exists([])?
    {
        return Ok(());
    }
    bd.execute_batch(TABLA)?;
    // Lo deja «pupitre copias restaurar»: quien venga en la copia administra sin que nadie lo haya visto crear.
    let marca = ruta.with_file_name(".restaurado");
    if marca.exists() {
        bd.execute(
            "INSERT OR IGNORE INTO avisos_solos(persona,tipo,clave,datos,por)
             SELECT a.id,'admin',b.id||':copia',b.nombre||' ('||b.usuario||')','' FROM personas a, personas b
             WHERE a.rol='admin' AND b.rol='admin' AND a.id<>b.id",
            [],
        )?;
        std::fs::remove_file(marca)?;
    }
    Ok(())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let f: fn(&mut Contexto<'_>) -> Result<Cambio, Error> = match camino {
        ["avisos", "solos", "correo"] => correo,
        ["avisos", "solos", i, "visto"] if personas::identificador(i) => visto,
        _ => return None,
    };
    // Nadie cierra los de otro, ni viendo el portal como esa persona.
    (m == Method::POST).then(|| Ruta::nueva(Rol::Alumno, f).en_persona())
}

/// Cierra ese aviso y los de su clase que ya se veían con él.
fn visto(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    c.bd.execute(
        "UPDATE avisos_solos SET cerrado=?1 WHERE persona=?2 AND cerrado IS NULL AND id<=?3
         AND tipo||iif(tipo='cuota',clave,'')=(SELECT tipo||iif(tipo='cuota',clave,'') FROM avisos_solos WHERE id=?3 AND persona=?2)",
        params![c.ahora, c.persona.id, c.camino[2].parse::<i64>()?],
    )?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

fn correo(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some(recibe) = c.datos["recibe"].as_bool() else {
        return Ok(personas::mal("Petición no válida."));
    };
    // Administración lo decide en «Servidor», junto con los avisos del servidor.
    if c.persona.rol == Rol::Admin {
        return Ok(personas::conflicto(
            "Se cambia en «Servidor», «Avisos por correo».",
        ));
    }
    c.bd.execute(
        "UPDATE personas SET avisos=? WHERE id=?",
        params![recibe, c.persona.id],
    )?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

/// Pone quién y cuándo a las cuentas de administración recién apuntadas. A quien lo ha hecho no se le avisa.
pub(super) fn firmar(
    bd: &Connection,
    por: &str,
    actor: Option<i64>,
    ahora: f64,
) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM avisos_solos WHERE tipo='admin' AND por IS NULL AND persona=?",
        [actor],
    )?;
    bd.execute(
        "UPDATE avisos_solos SET por=?,creado=? WHERE tipo='admin' AND por IS NULL",
        params![por, ahora],
    )?;
    Ok(())
}

/// El de una operación del portal: la persona (la de verdad, si ve como otra) y su clave de API.
pub(super) fn firmar_operacion(c: &Contexto<'_>) -> Result<(), Error> {
    if !c
        .bd
        .prepare("SELECT 1 FROM avisos_solos WHERE tipo='admin' AND por IS NULL")?
        .exists([])?
    {
        return Ok(());
    }
    let (actor, mut por): (i64, String) = c.bd.query_row(
        "SELECT id,nombre||' ('||usuario||')' FROM personas
         WHERE id=coalesce((SELECT admin FROM suplencias WHERE huella=?),?)",
        params![c.huella, c.persona.id],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?;
    let llave: Option<String> =
        c.bd.query_row(
            "SELECT nombre FROM claves_api WHERE huella=substr(?,5)",
            [c.huella],
            |f| f.get(0),
        )
        .optional()?;
    if let Some(l) = llave {
        por = format!("{por}, con la clave de API «{l}»");
    }
    firmar(c.bd, &por, Some(actor), c.ahora)
}

/// Apunta lo que toca avisar. No repite: cada cosa tiene su fila, y la fila recuerda si se cerró o se envió.
pub(super) fn repasar(bd: &Connection, ahora: f64, cuotas: bool) -> Result<(), Error> {
    firmar(bd, "el propio portal", None, ahora)?;
    papelera(bd, ahora)?;
    if cuotas {
        mirar_cuotas(bd, ahora)?;
    }
    Ok(())
}

fn papelera(bd: &Connection, ahora: f64) -> Result<(), Error> {
    bd.execute("UPDATE avisos_solos SET activo=0 WHERE tipo='papelera'", [])?;
    // Se entera quien lo tiene y quien lo tiró. Lo que dura un día o menos ya se dijo al tirarlo.
    bd.execute(
        "INSERT INTO avisos_solos(persona,tipo,clave,datos,creado)
         SELECT p.id,'papelera',x.id||':'||x.cuando,
                json_object('tipo',x.tipo,'nombre',x.nombre,'caduca',x.caduca,'quien',x.quien_nombre,
                            'puede',p.id IS x.quien OR p.rol<>'alumno'),?1
         FROM papelera x JOIN personas p ON p.id IN(x.dueno,x.quien) AND p.activa=1
         WHERE x.caduca>?1 AND x.caduca-?1<=?2 AND x.caduca-x.cuando>?2
         ON CONFLICT(persona,tipo,clave) DO UPDATE SET activo=1,datos=excluded.datos",
        params![ahora, DIA],
    )?;
    bd.execute(
        "DELETE FROM avisos_solos WHERE tipo='papelera' AND activo=0",
        [],
    )?;
    Ok(())
}

fn mirar_cuotas(bd: &Connection, ahora: f64) -> Result<(), Error> {
    bd.execute("UPDATE avisos_solos SET activo=0 WHERE tipo='cuota'", [])?;
    let gente = bd
        .prepare("SELECT id,rol,categoria FROM personas WHERE activa=1 AND rol<>'admin'")?
        .query_map([], |f| {
            Ok((
                f.get::<_, i64>(0)?,
                f.get::<_, String>(1)?,
                f.get::<_, String>(2)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (id, rol, categoria) in gente {
        let p = Persona {
            id,
            categoria,
            rol: serde_json::from_value(json!(rol))?,
        };
        let x = sesion::consultas::cuota_personal(bd, &p)?;
        for que in ["disco", "escritorios"] {
            let (Some(max), Some(uso)) = (
                x["cuota"][que].as_i64().filter(|n| *n > 0),
                x["uso"][que].as_i64(),
            ) else {
                continue;
            };
            let datos = json!({"uso":uso,"max":max}).to_string();
            if uso * 10 >= max * 9 {
                bd.execute(
                    "INSERT INTO avisos_solos(persona,tipo,clave,datos,creado) VALUES(?,'cuota',?,?,?)
                     ON CONFLICT(persona,tipo,clave) DO UPDATE SET activo=1,datos=excluded.datos",
                    params![id, que, datos, ahora],
                )?;
            } else if uso * 10 >= max * 8 {
                // Entre el 80 y el 90 no se ve, pero se recuerda: así no parpadea alrededor del límite.
            } else {
                // Ha bajado de verdad: se podrá volver a avisar, pero no antes de un día.
                bd.execute(
                    "DELETE FROM avisos_solos WHERE persona=? AND tipo='cuota' AND clave=? AND ?-creado>=?",
                    params![id, que, ahora, DIA],
                )?;
            }
        }
    }
    Ok(())
}

fn en_examen(bd: &Connection, persona: i64) -> Result<bool, Error> {
    Ok(bd
        .prepare(
            "SELECT 1 FROM examen_puestos u JOIN examenes x ON x.id=u.examen
             WHERE u.persona=? AND u.fase<>'hecho' AND x.estado='curso'",
        )?
        .exists([persona])?)
}

struct Fila {
    id: i64,
    tipo: String,
    clave: String,
    datos: String,
    por: String,
    creado: f64,
}

/// Lo que tiene a la vista. Lo de la papelera, además, tiene que seguir en ella.
fn abiertos(bd: &Connection, persona: i64, admin: bool, ahora: f64) -> Result<Vec<Fila>, Error> {
    Ok(bd
        .prepare(
            "SELECT id,tipo,clave,datos,coalesce(por,''),creado FROM avisos_solos a
             WHERE persona=?1 AND activo=1 AND cerrado IS NULL AND (tipo<>'admin' OR ?2)
             AND (tipo<>'papelera' OR EXISTS(SELECT 1 FROM papelera x WHERE x.id||':'||x.cuando=a.clave AND x.caduca>?3))
             ORDER BY tipo,clave,id",
        )?
        .query_map(params![persona, admin, ahora], |f| {
            Ok(Fila {
                id: f.get(0)?,
                tipo: f.get(1)?,
                clave: f.get(2)?,
                datos: f.get(3)?,
                por: f.get(4)?,
                creado: f.get(5)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?)
}

fn local(t: f64) -> Option<DateTime<Local>> {
    DateTime::from_timestamp(t as i64, 0).map(|d| d.with_timezone(&Local))
}

/// «hoy» o «mañana», según el calendario del servidor.
fn dia(caduca: f64, ahora: f64) -> &'static str {
    let fecha = |t| local(t).map(|d| d.date_naive());
    if fecha(caduca) == fecha(ahora) {
        "hoy"
    } else {
        "mañana"
    }
}

/// «3 escritorios se borran para siempre mañana».
fn titulo_papelera(x: &[Value], ahora: f64) -> String {
    let caduca = |v: &Value| v["caduca"].as_f64().unwrap_or(ahora);
    let cuando = dia(caduca(&x[0]), ahora);
    let cuando = if x.iter().all(|v| dia(caduca(v), ahora) == cuando) {
        cuando
    } else {
        "entre hoy y mañana"
    };
    if let [uno] = x {
        let nombre = uno["nombre"].as_str().unwrap_or_default();
        return format!("«{nombre}» se borra para siempre {cuando}");
    }
    let todos = |t: &str| x.iter().all(|v| v["tipo"] == t);
    let que = if todos("escritorio") {
        "escritorios"
    } else if todos("plantilla") {
        "plantillas"
    } else {
        "cosas de la papelera"
    };
    format!("{} {que} se borran para siempre {cuando}", x.len())
}

fn nota(filas: &[Fila], ahora: f64) -> Result<Value, Error> {
    let id = filas.iter().map(|f| f.id).max().unwrap_or_default();
    let (tono, titulo, texto) = match filas[0].tipo.as_str() {
        "papelera" => {
            let x = filas
                .iter()
                .map(|f| Ok(serde_json::from_str::<Value>(&f.datos)?))
                .collect::<Result<Vec<_>, Error>>()?;
            let mut x = x;
            x.sort_by(|a, b| {
                a["caduca"]
                    .as_f64()
                    .partial_cmp(&b["caduca"].as_f64())
                    .unwrap_or(std::cmp::Ordering::Equal)
            });
            let mut texto = String::new();
            if x.len() > 1 {
                let nombres = x
                    .iter()
                    .take(5)
                    .map(|v| format!("«{}»", v["nombre"].as_str().unwrap_or_default()))
                    .collect::<Vec<_>>()
                    .join(", ");
                texto = match x.len() {
                    n if n > 5 => format!("{nombres} y {} más.\n", n - 5),
                    _ => format!("{nombres}.\n"),
                };
            }
            texto.push_str(if x.iter().all(|v| v["puede"] == 1) {
                "Para recuperarlo, entra en «Papelera» y pulsa «Recuperar»."
            } else {
                "Si lo necesitas, pide ya a tu docente que lo recupere."
            });
            ("ojo", titulo_papelera(&x, ahora), texto)
        }
        "cuota" => {
            let v: Value = serde_json::from_str(&filas[0].datos)?;
            let (uso, max) = (&v["uso"], &v["max"]);
            if filas[0].clave == "disco" {
                (
                    "ojo",
                    "Tienes la cuota de disco casi llena".to_owned(),
                    format!(
                        "Usas {uso} de {max} GB. Elimina escritorios o puntos que no necesites y vacía la papelera, o pide más sitio a quien lleva el portal."
                    ),
                )
            } else {
                (
                    "ojo",
                    "Tienes la cuota de escritorios casi llena".to_owned(),
                    format!(
                        "Usas {uso} de {max}. Elimina alguno que no necesites o pide más a quien lleva el portal."
                    ),
                )
            }
        }
        _ => {
            let mut texto = filas
                .iter()
                .map(|f| {
                    if f.por.is_empty() {
                        format!("{}: venía en una copia restaurada.", f.datos)
                    } else {
                        let cuando = local(f.creado)
                            .map(|d| d.format("%d/%m a las %H:%M").to_string())
                            .unwrap_or_default();
                        format!("{}: el {cuando}, por {}.", f.datos, f.por)
                    }
                })
                .collect::<Vec<_>>()
                .join("\n");
            texto.push_str("\nSi no lo reconoces, revisa las cuentas en «Personas».");
            let titulo = if filas.len() == 1 {
                "Hay una cuenta de administración nueva".to_owned()
            } else {
                format!("Hay {} cuentas de administración nuevas", filas.len())
            };
            ("mal", titulo, texto)
        }
    };
    Ok(json!({"id":id,"tipo":filas[0].tipo,"tono":tono,"titulo":titulo,"texto":texto}))
}

/// Uno por clase de cosa; las cuotas, una de disco y otra de escritorios.
fn grupos(filas: &[Fila]) -> impl Iterator<Item = &[Fila]> {
    filas.chunk_by(|a, b| a.tipo == b.tipo && (a.tipo != "cuota" || a.clave == b.clave))
}

/// Añade `solos` al estado, solo si hay alguno. Durante un examen no sale ninguno.
pub(super) fn estado(
    bd: &Connection,
    p: &Persona,
    ahora: f64,
    res: &mut Value,
) -> Result<(), Error> {
    let hay: bool = bd
        .prepare("SELECT 1 FROM sqlite_master WHERE name='avisos_solos'")?
        .exists([])?;
    if !hay || en_examen(bd, p.id)? {
        return Ok(());
    }
    let filas = abiertos(bd, p.id, p.rol == Rol::Admin, ahora)?;
    if filas.is_empty() {
        return Ok(());
    }
    res["solos"] = Value::Array(
        grupos(&filas)
            .map(|g| nota(g, ahora))
            .collect::<Result<_, _>>()?,
    );
    if p.rol != Rol::Admin && cuidado::tiene_servidor(bd)? {
        let suyo: Option<bool> = bd
            .query_row(
                "SELECT avisos FROM personas WHERE id=? AND correo<>''",
                [p.id],
                |f| f.get(0),
            )
            .optional()?;
        if let Some(recibe) = suyo {
            res["solos_correo"] = json!(recibe);
        }
    }
    Ok(())
}

pub(super) struct Carta {
    para: String,
    cuerpo: String,
    ids: Vec<i64>,
}

/// Un correo por persona con lo que aún no se le ha enviado. Sin nombres de cosas ni de cuentas.
pub(super) fn cartas(bd: &Connection, ahora: f64, sitio: &str) -> Result<Vec<Carta>, Error> {
    if !cuidado::tiene_servidor(bd)? {
        return Ok(vec![]);
    }
    let gente = bd
        .prepare(
            "SELECT DISTINCT p.id,p.rol='admin',p.correo FROM avisos_solos a JOIN personas p ON p.id=a.persona
             WHERE a.correo IS NULL AND a.cerrado IS NULL AND a.activo=1 AND a.proximo<=?1 AND a.fallos<?2
             AND p.activa=1 AND p.correo<>'' AND p.avisos=1",
        )?
        .query_map(params![ahora, INTENTOS], |f| {
            Ok((f.get::<_, i64>(0)?, f.get::<_, bool>(1)?, f.get::<_, String>(2)?))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut res = Vec::new();
    for (id, admin, para) in gente {
        if res.len() == 20 || en_examen(bd, id)? {
            continue;
        }
        let pendientes = bd
            .prepare("SELECT id FROM avisos_solos WHERE persona=?1 AND correo IS NULL AND proximo<=?2 AND fallos<?3")?
            .query_map(params![id, ahora, INTENTOS], |f| f.get(0))?
            .collect::<rusqlite::Result<std::collections::HashSet<i64>>>()?;
        let mut filas = abiertos(bd, id, admin, ahora)?;
        filas.retain(|f| pendientes.contains(&f.id));
        if filas.is_empty() {
            continue;
        }
        let mut lineas = Vec::new();
        for g in grupos(&filas) {
            lineas.push(match g[0].tipo.as_str() {
                "papelera" => {
                    let n = g.len();
                    let que = if n == 1 {
                        "Algo de tu papelera se borra".into()
                    } else {
                        format!("{n} cosas de tu papelera se borran")
                    };
                    format!("- {que} para siempre en menos de un día. Se recupera desde «Papelera», o pídeselo a tu docente.")
                }
                "cuota" => format!(
                    "- Tienes la cuota de {} casi llena. Elimina lo que no necesites o pide más.",
                    g[0].clave
                ),
                _ => "- Hay una cuenta de administración nueva. Si no lo reconoces, revisa las cuentas en «Personas».".into(),
            });
        }
        let pie = if admin {
            "Para no recibir más, quita la casilla en «Servidor», «Avisos por correo»."
        } else {
            "Para no recibir más, dilo en el propio aviso dentro del portal."
        };
        res.push(Carta {
            para,
            cuerpo: format!(
                "{}\n\nEntra en Pupitre para verlo. {sitio}\n{pie}",
                lineas.join("\n")
            ),
            ids: filas.iter().map(|f| f.id).collect(),
        });
    }
    Ok(res)
}

/// Lo enviado no se repite. Lo que falla se vuelve a intentar cada vez más tarde, cinco veces.
pub(super) fn enviada(bd: &Connection, c: &Carta, bien: bool, ahora: f64) -> Result<(), Error> {
    for id in &c.ids {
        if bien {
            bd.execute(
                "UPDATE avisos_solos SET correo=? WHERE id=?",
                params![ahora, id],
            )?;
        } else {
            bd.execute(
                "UPDATE avisos_solos SET fallos=fallos+1,proximo=?+3600*(fallos+1) WHERE id=?",
                params![ahora, id],
            )?;
        }
    }
    Ok(())
}

impl PortalSolo {
    /// Una vuelta. El correo sale con la base suelta.
    pub(super) fn avisar_solos(&self) -> Result<(), Error> {
        let ahora = entrada::ahora()?;
        let deprisa = cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_CUIDADO_MS").is_some();
        let (cartas, cfg, clave) = {
            let mut e = self.estado()?;
            let cuotas = deprisa
                || e.cuidado
                    .fondo
                    .cuotas_miradas
                    .is_none_or(|t| t.elapsed() >= CUOTAS);
            let cartas = e.bd.a_la_vez(|bd| {
                repasar(bd, ahora, cuotas)?;
                let sitio = sesion::ajuste(bd, "direccion")?;
                cartas(bd, ahora, sitio.as_str().unwrap_or_default())
            })?;
            if cuotas {
                e.cuidado.fondo.cuotas_miradas = Some(std::time::Instant::now());
            }
            if cartas.is_empty() {
                return Ok(());
            }
            let cfg = sesion::ajuste(&e.bd.0, "correo")?;
            let clave = if cfg["usuario"].as_str().is_some_and(|s| !s.is_empty()) {
                configuracion_acceso::secreto(&e.bd.0, "correo")?
            } else {
                None
            };
            (cartas, cfg, clave)
        };
        for c in cartas {
            let bien = correo_smtp::enviar_motivo(
                &cfg,
                clave.as_deref(),
                &c.para,
                "Pupitre: tienes un aviso",
                &c.cuerpo,
            )
            .is_ok();
            self.estado()?
                .bd
                .a_la_vez(|bd| enviada(bd, &c, bien, ahora))?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod pruebas;
