//! Tareas y lo que se pide con ellas. De llevar y recoger los archivos se ocupa `reparto`.
use super::*;
pub(super) mod archivos;
pub(super) mod reparto;
use aula::{alcanza, el_despliegue, es_suyo, puede};
use pupitre::permisos::valor;
use recursos::{Res, conflicto, falta, mal, resolver, vacio};
use rusqlite::OptionalExtension;
use sesion::consultas::gobierna;
use std::collections::HashSet;
use unicode_general_category::{GeneralCategory::*, get_general_category};
use unicode_normalization::UnicodeNormalization;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::POST, ["tareas"]) => Ruta::nueva(Rol::Docente, |c| resolver(nueva(c))),
        (&Method::DELETE, ["tareas", i]) if !i.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(borrar(c)))
        }
        (&Method::PUT, ["tareas", i, "archivos"]) if !i.is_empty() => {
            Ruta::con_archivo(Rol::Docente, &archivos::SUBIDA)
        }
        (&Method::GET, ["tareas", i, "entregas.zip"]) if !i.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(archivos::descargar(c, true)))
        }
        (&Method::HEAD, ["tareas", i, "entregas.zip"]) if !i.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(archivos::descargar(c, false)))
        }
        (&Method::POST, ["tareas", i, "entregar"]) if !i.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(entregar(c))).en_persona()
        }
        (&Method::POST, ["tareas", i, a]) if !i.is_empty() && !a.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(accion(c)))
        }
        _ => return None,
    })
}

struct Tarea {
    id: String,
    titulo: String,
    limite: Option<f64>,
    recoge: bool,
    borrador: bool,
}

fn la_tarea(c: &Contexto<'_>) -> Res<Tarea> {
    let fila = c
        .bd
        .query_row(
            "SELECT id,titulo,limite,recoge,estado='borrador',autor,coalesce(despliegue,'') FROM tareas WHERE id=?",
            [c.camino[1]],
            |f| {
                let t = Tarea {
                    id: f.get(0)?,
                    titulo: f.get(1)?,
                    limite: f.get(2)?,
                    recoge: f.get(3)?,
                    borrador: f.get(4)?,
                };
                Ok((t, f.get::<_, Option<i64>>(5)?, f.get::<_, String>(6)?))
            },
        )
        .optional()?;
    if let Some((t, autor, despliegue)) = fila {
        let p = c.persona;
        let suya = match autor {
            _ if p.rol == Rol::Admin => true,
            Some(a) => p.alcanza(c.bd, a)?,
            None => false,
        };
        if suya || gobierna(c.bd, p, &despliegue)? == Some(true) {
            return Ok(t);
        }
    }
    falta("Esa tarea no existe.")
}

// Datos recibidos
fn detalle(c: &Contexto<'_>) -> Result<String, String> {
    let v = &c.datos["detalle"];
    if vacio(v) || v.as_str().is_some_and(|s| s.trim().is_empty()) {
        return Ok(String::new());
    }
    claves::texto(c.datos, "detalle", "las instrucciones", 500)
}
fn limite(c: &Contexto<'_>) -> Result<Option<f64>, String> {
    let v = &c.datos["limite"];
    if v.is_null() {
        return Ok(None);
    }
    match v
        .as_f64()
        .filter(|n| c.ahora < *n && *n < c.ahora + 2. * 366. * 86400.)
    {
        Some(n) => Ok(Some(n)),
        None => Err("La fecha límite tiene que ser futura.".into()),
    }
}
const SOLO_SI_RECOGE: &str = "La fecha límite solo sirve si se recogen entregas.";

/// Un nombre que valga en Linux, Windows y dentro de un zip. Vacío si no queda nada. Las carpetas las separa `archivos::ruta_limpia`.
fn limpio(nombre: &str) -> String {
    let t = nombre
        .nfc()
        .map(|c| {
            let raro = matches!(
                get_general_category(c),
                Control | Format | Surrogate | PrivateUse | LineSeparator | ParagraphSeparator
            );
            if raro || "<>:\"|?*".contains(c) {
                '_'
            } else {
                c
            }
        })
        .collect::<String>();
    let mut t = t.trim().trim_end_matches(['.', ' ']).to_owned();
    let raiz = t.split('.').next().unwrap_or_default().to_lowercase();
    let puerto = raiz
        .strip_prefix("com")
        .or_else(|| raiz.strip_prefix("lpt"))
        .is_some_and(|n| matches!(n.as_bytes(), [b'1'..=b'9']));
    if puerto || matches!(raiz.as_str(), "con" | "prn" | "aux" | "nul") {
        t.insert(0, '_');
    }
    while t.len() > 120 {
        // Se acorta el nombre y se conserva la extensión.
        let fin = match t.rfind('.') {
            Some(n) if t[n + 1..].chars().count() < 12 && t[..n].chars().count() > 1 => n,
            _ => t.len(),
        };
        let Some((n, _)) = t[..fin].char_indices().next_back() else {
            break;
        };
        t.remove(n);
    }
    t
}

/// Windows no distingue mayúsculas: ni dos tareas pueden compartir carpeta ni dos archivos, nombre. Los usados van en minúsculas.
pub(super) fn sin_repetir(base: String, usados: &HashSet<String>) -> String {
    let (mut res, mut n) = (base.clone(), 1);
    while usados.contains(&res.to_lowercase()) {
        n += 1;
        let (carpeta, nombre) = base.split_at(base.rfind('/').map_or(0, |i| i + 1));
        res = match nombre.rsplit_once('.').filter(|(raiz, _)| !raiz.is_empty()) {
            Some((raiz, ext)) => format!("{carpeta}{raiz} ({n}).{ext}"),
            None => format!("{base} ({n})"),
        };
    }
    res
}

fn plural(n: usize) -> String {
    format!("{n} escritorio{}", if n == 1 { "" } else { "s" })
}

fn apuntar(c: &Contexto<'_>, tarea: &str) -> Res<usize> {
    let ids = c.datos["escritorios"]
        .as_array()
        .filter(|l| (1..=200).contains(&l.len()))
        .and_then(|l| l.iter().map(Value::as_str).collect::<Option<Vec<_>>>());
    let Some(ids) = ids else {
        return mal("Elige al menos a una persona.");
    };
    let mut ya = HashSet::new();
    for i in ids.into_iter().filter(|i| ya.insert(*i)) {
        let e = puede(c, i, false)?;
        c.bd.execute(
            "INSERT OR IGNORE INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo) SELECT ?,?,id,nombre,usuario,grupo FROM personas WHERE id=?",
            params![tarea, e.id, e.dueno],
        )?;
    }
    Ok(ya.len())
}

/// Nace en borrador. La carpeta de sus archivos la creará quien los suba.
fn nueva(c: &mut Contexto<'_>) -> Res<Cambio> {
    let titulo = claves::texto(c.datos, "titulo", "el título", 60)?;
    let detalle = detalle(c)?;
    let carpeta = limpio(&titulo.replace(": ", " - ").replace(['/', '\\', ':'], "-"));
    let (limite, recoge) = (limite(c)?, c.datos["recoge"] == true);
    if carpeta.is_empty() {
        return mal("Revisa el título.");
    }
    if limite.is_some() && !recoge {
        return mal(SOLO_SI_RECOGE);
    }
    let d = &c.datos["despliegue"];
    let despliegue = if vacio(d) {
        None
    } else {
        let d = d.as_str().unwrap_or_default();
        el_despliegue(c.bd, c.persona, d)?;
        Some(d)
    };
    let usados =
        c.bd.prepare("SELECT carpeta FROM tareas")?
            .query_map([], |f| Ok(f.get::<_, String>(0)?.to_lowercase()))?
            .collect::<rusqlite::Result<_>>()?;
    let carpeta = sin_repetir(carpeta, &usados);
    let id = crear::clave();
    c.bd.execute(
        "INSERT INTO tareas(id,titulo,detalle,carpeta,autor,despliegue,creado,limite,recoge) VALUES(?,?,?,?,?,?,?,?,?)",
        params![id, titulo, detalle, carpeta, c.persona.id, despliegue, c.ahora, limite, recoge],
    )?;
    apuntar(c, &id)?;
    Ok(Cambio::json(StatusCode::CREATED, json!({"id":id}), None))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let t = la_tarea(c)?;
    let copiando =
        c.bd.prepare("SELECT 1 FROM tarea_para WHERE tarea=? AND 'copiando' IN(reparto,entrega)")?
            .exists([&t.id])?;
    if copiando {
        return conflicto("Se están copiando archivos de esta tarea. Espera un momento.".into());
    }
    c.bd.execute("DELETE FROM tareas WHERE id=?", [&t.id])?;
    let registro =
        (!t.borrador).then(|| format!("Elimina la tarea «{}» y sus entregas del portal", t.titulo));
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), registro))
}

fn accion(c: &mut Contexto<'_>) -> Res<Cambio> {
    let t = la_tarea(c)?;
    let mut res = json!({"ok":true});
    let registro = match c.camino[2] {
        "repartir" => {
            if !t.borrador {
                return conflicto("Esta tarea ya está repartida.".into());
            }
            let n: i64 = c.bd.query_row(
                "SELECT COUNT(*) FROM tarea_archivos WHERE tarea=?",
                [&t.id],
                |f| f.get(0),
            )?;
            if n == 0 && !t.recoge {
                return mal("Añade algún archivo.");
            }
            c.bd.execute("UPDATE tareas SET estado='activa' WHERE id=?", [&t.id])?;
            Some(format!("Reparte la tarea «{}», {n} archivos", t.titulo))
        }
        "editar" => {
            let detalle = detalle(c)?;
            // Se puede conservar un plazo que ya ha vencido.
            let limite = if t.limite.is_some() && c.datos["limite"].as_f64() == t.limite {
                t.limite
            } else {
                limite(c)?
            };
            if limite.is_some() && !t.recoge {
                return mal(SOLO_SI_RECOGE);
            }
            c.bd.execute(
                "UPDATE tareas SET detalle=?,limite=?,cerrada=? WHERE id=?",
                params![detalle, limite, limite.is_some_and(|l| l < c.ahora), t.id],
            )?;
            Some(format!("Cambia la tarea «{}»", t.titulo))
        }
        "anadir" => Some(format!(
            "Reparte «{}» a {} más",
            t.titulo,
            apuntar(c, &t.id)?
        )),
        "reintentar" => {
            c.bd.execute("UPDATE tarea_para SET reparto='pendiente',reparto_aviso='' WHERE tarea=? AND reparto='error'", [&t.id])?;
            None
        }
        "recoger" => {
            let n = recoger(c, &t)?;
            res = json!({"hechos":n});
            Some(format!(
                "Recoge las entregas de «{}», {}",
                t.titulo,
                plural(n)
            ))
        }
        _ => return falta("Acción desconocida."),
    };
    Ok(Cambio::json(StatusCode::OK, res, registro))
}

fn recoger(c: &Contexto<'_>, t: &Tarea) -> Res<usize> {
    if !t.recoge || t.borrador {
        return mal("Esta tarea no tiene entregas.");
    }
    let solo = c.datos.get("escritorio").filter(|v| !vacio(v));
    let solo = solo.map(|v| valor(Some(v)));
    let vencida = t.limite.is_some_and(|l| l < c.ahora);
    let ya: Option<(String, Option<String>)> = c
        .bd
        .query_row(
            "SELECT nombre,entrega_por FROM tarea_para WHERE tarea=? AND escritorio=? AND lote IS NOT NULL",
            params![t.id, solo],
            |f| Ok((f.get(0)?, f.get(1)?)),
        )
        .optional()?;
    if let Some((nombre, por)) = ya
        && (vencida || por.as_deref() != Some("docente"))
        && c.datos["sustituir"] != true
    {
        return conflicto(format!(
            "Ya hay una entrega de {nombre}. Si la vuelves a recoger, se borra y queda la de ahora."
        ));
    }
    // Sin elegir a nadie, no se toca lo que ya hay: ni lo que entregó cada cual, ni lo que se recogió al acabar el plazo.
    // Antes del plazo sí se renueva lo que recogió su docente, que es una copia de trabajo.
    let suyas = suyas(c.bd, c.persona, &t.id)?;
    Ok(c.bd.execute(
        "UPDATE tarea_para SET entrega='pendiente',entrega_aviso='',pide='docente',pedida=?1 WHERE tarea=?2
        AND escritorio IN(SELECT value FROM json_each(?3)) AND entrega NOT IN('pendiente','copiando')
        AND CASE WHEN ?4 IS NULL THEN lote IS NULL OR entrega_por='docente' AND NOT ?5 ELSE escritorio=?4 END",
        params![c.ahora, t.id, suyas, solo, vencida],
    )?)
}

/// En JSON, los escritorios que esa persona alcanza y siguen siendo de quien recibió la tarea.
fn suyas(bd: &Connection, p: &Persona, tarea: &str) -> Result<String, Error> {
    let lista = bd
        .prepare("SELECT escritorio,persona FROM tarea_para WHERE tarea=? AND reparto<>'sin' AND reparto_cuando IS NOT NULL")?
        .query_map([tarea], |f| Ok((f.get(0)?, f.get(1)?)))?
        .collect::<rusqlite::Result<Vec<(String, i64)>>>()?;
    let mut res = vec![];
    for (id, persona) in lista {
        if alcanza(bd, p, &id)?.is_some_and(|e| e.dueno == persona) {
            res.push(id);
        }
    }
    Ok(serde_json::to_string(&res)?)
}

fn entregar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = valor(c.datos.get("escritorio"));
    if !es_suyo(c, &id)? {
        return falta("Esa tarea no existe.");
    }
    let e = puede(c, &id, true)?;
    let Some((reparto, generacion, entrega, limite, guardada)) = c
        .bd
        .query_row(
            "SELECT x.reparto,x.reparto_generacion,x.entrega,t.limite,x.lote IS NOT NULL FROM tarea_para x JOIN tareas t ON t.id=x.tarea
            WHERE t.id=? AND x.escritorio=? AND t.estado='activa' AND t.recoge=1",
            [c.camino[1], &id],
            |f| {
                Ok((
                    f.get::<_, String>(0)?,
                    f.get::<_, Option<i64>>(1)?,
                    f.get::<_, String>(2)?,
                    f.get::<_, Option<f64>>(3)?,
                    f.get::<_, bool>(4)?,
                ))
            },
        )
        .optional()?
    else {
        return falta("Esa tarea no existe.");
    };
    if e.estado != "listo" {
        return conflicto("Enciende tu escritorio para poder entregar.".into());
    }
    // Si el disco es otro, la carpeta ya no está: hay que volver a llevarla.
    if reparto != "hecho" || generacion.is_some_and(|g| g != e.generacion) {
        return conflicto("La tarea aún está llegando a tu escritorio.".into());
    }
    if matches!(entrega.as_str(), "pendiente" | "copiando") {
        return conflicto("Ya se está entregando.".into());
    }
    if guardada && limite.is_some_and(|l| c.ahora > l) {
        return conflicto("El plazo ha terminado y tu entrega ya está guardada.".into());
    }
    c.bd.execute(
        "UPDATE tarea_para SET entrega='pendiente',entrega_aviso='',pide='alumno',pedida=? WHERE tarea=? AND escritorio=?",
        params![c.ahora, c.camino[1], id],
    )?;
    Ok(Cambio::json(StatusCode::ACCEPTED, json!({"ok":true}), None))
}

/// Al arrancar, lo que se quedó a medio copiar vuelve a la espera.
pub(super) fn retomar(bd: &Connection) -> Result<(), Error> {
    for sql in [
        "UPDATE tarea_para SET reparto='pendiente' WHERE reparto='copiando'",
        "UPDATE tarea_para SET entrega='pendiente' WHERE entrega='copiando'",
    ] {
        bd.execute(sql, [])?;
    }
    archivos::retomar(bd)
}

/// Vence los plazos y descarta borradores olvidados.
pub(super) fn revisar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    // Antes de descartar nada: la carpeta de lo que se descarte ahora se retira en el próximo repaso, ya confirmado.
    archivos::sueltas(bd)?;
    vencer(bd, ahora)?;
    bd.execute(
        "DELETE FROM tareas WHERE estado='borrador' AND creado<?",
        [ahora - 86400.],
    )?;
    Ok(())
}

/// Pide las entregas de lo que ha vencido y vuelve a poner en espera lo repartido a un disco que ya no está.
fn vencer(bd: &Connection, ahora: f64) -> Result<(), Error> {
    bd.execute(
        "UPDATE tarea_para SET reparto='pendiente' WHERE reparto='hecho' AND reparto_generacion<>(SELECT generacion FROM escritorios WHERE id=escritorio)",
        [],
    )?;
    let vencidas = bd
        // Con su despliegue eliminado pero recuperable, el plazo espera: no hay de dónde recoger.
        .prepare("SELECT id,titulo,autor,limite FROM tareas WHERE estado='activa' AND recoge=1 AND cerrada=0 AND limite<=?
            AND NOT EXISTS(SELECT 1 FROM despliegues_borrados b WHERE b.id=tareas.despliegue)")?
        .query_map([ahora], |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?)))?
        .collect::<rusqlite::Result<Vec<(String, String, Option<i64>, f64)>>>()?;
    for (id, titulo, autor, limite) in vencidas {
        bd.execute("UPDATE tareas SET cerrada=1 WHERE id=?", [&id])?;
        let autor = sesion::consultas::filas(
            bd,
            "SELECT id,rol,categoria FROM personas WHERE id=?",
            [autor],
        )?;
        let Some(autor) = autor.into_iter().next() else {
            continue;
        };
        let suyas = suyas(bd, &serde_json::from_value(autor)?, &id)?;
        let n = bd.execute(
            "UPDATE tarea_para SET entrega='pendiente',pide='limite',pedida=? WHERE tarea=? AND escritorio IN(SELECT value FROM json_each(?))
            AND lote IS NULL AND entrega NOT IN('pendiente','copiando')",
            params![limite, id, suyas],
        )?;
        bd.execute(
            "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
            params![
                ahora,
                format!("Termina el plazo de «{titulo}»: recoge {}", plural(n))
            ],
        )?;
    }
    Ok(())
}
