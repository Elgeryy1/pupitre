//! Alta repetible de cuentas y escritorios de un grupo.
use super::*;
use personas::{conflicto, mal};
use pupitre::csvs::llano;
use rusqlite::OptionalExtension;
use std::collections::BTreeSet;
use unicode_normalization::UnicodeNormalization;

struct Plan {
    grupo: String,
    categoria: String,
    plantilla: String,
    escritorio: String,
    docencia: bool,
    nombres: Vec<String>,
    fallos: Vec<String>,
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!((m, camino), (&Method::POST, ["clase"])).then(|| Ruta::nueva(Rol::Docente, preparar))
}

fn plan(bd: &Connection, p: &Persona, d: &Value) -> Result<Result<Plan, Cambio>, Error> {
    let plantilla = d["plantilla"].as_str().unwrap_or_default();
    let t: Option<(String, Option<i64>)> = bd
        .query_row(
            "SELECT nombre,dueno FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
            [plantilla],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((escritorio, dueno)) = t else {
        return Ok(Err(mal("Elige una plantilla disponible.")));
    };
    if !p.accesible(bd, "plantilla", plantilla, dueno)? {
        return Ok(Err(mal("Elige una plantilla disponible.")));
    }
    let grupo = match claves::texto(d, "grupo", "el grupo", 30) {
        Ok(grupo) => grupo,
        Err(m) => return Ok(Err(mal(&m))),
    };
    let categoria = if p.rol == Rol::Admin && !claves::vacio(&d["categoria"]) {
        let Some(cat) = d["categoria"].as_str() else {
            return Ok(Err(mal("Elige una categoría.")));
        };
        if !bd
            .prepare("SELECT 1 FROM categorias WHERE id=?")?
            .exists([cat])?
        {
            return Ok(Err(mal("Elige una categoría.")));
        }
        cat
    } else {
        &p.categoria
    };
    let grupos = sesion::consultas::nombres(bd, categoria)?;
    let grupo = grupos::existente(&grupos, grupo);
    let docencia = p.rol == Rol::Docente
        && !bd
            .prepare("SELECT 1 FROM docencia WHERE persona=? AND grupo=?")?
            .exists(params![p.id, grupo])?;
    if docencia && grupos.contains(&grupo) {
        return Ok(Err(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Ese grupo ya existe y no es tuyo. Pide a quien gestiona las cuentas que te lo asigne.",
        )));
    }
    let Some(lista) = d["nombres"]
        .as_array()
        .filter(|l| (1..=40).contains(&l.len()))
    else {
        return Ok(Err(mal("Escribe entre 1 y 40 nombres, uno por línea.")));
    };
    let mut unicos = BTreeSet::new();
    let mut nombres = Vec::new();
    let mut fallos = Vec::new();
    for entrada in lista {
        let nombre = match claves::texto(&json!({"n":entrada}), "n", "cada nombre", 60) {
            Ok(nombre) => nombre,
            Err(m) => return Ok(Err(mal(&m))),
        };
        if unicos.insert(llano(&nombre)) {
            nombres.push(nombre);
        } else {
            fallos.push(format!(
                "{nombre}: está dos veces en la lista y se ha hecho una. Si son dos personas, añade algo que las distinga."
            ));
        }
    }
    if !matches!(
        (d["ram"].as_i64(), d["cpu"].as_i64(), d["red"].as_str()),
        (
            Some(1024 | 1536 | 2048 | 3072 | 4096 | 6144 | 8192),
            Some(1..=4),
            Some("internet" | "aislada")
        )
    ) {
        return Ok(Err(mal("Revisa la memoria, los procesadores y la red.")));
    }
    Ok(Ok(Plan {
        grupo,
        categoria: categoria.to_owned(),
        plantilla: plantilla.to_owned(),
        escritorio,
        docencia,
        nombres,
        fallos,
    }))
}

impl Plan {
    fn alumnos(&self, bd: &Connection) -> Result<Vec<(i64, String, String)>, Error> {
        let mut s = bd.prepare(
            "SELECT id,usuario,nombre FROM personas WHERE categoria=? AND grupo=? AND rol='alumno' ORDER BY id",
        )?;
        Ok(s.query_map(params![self.categoria, self.grupo], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?))
        })?
        .collect::<Result<_, _>>()?)
    }

    fn cupo(&self, bd: &Connection, n: i64) -> Result<Option<String>, Error> {
        if personas::baja(bd, &self.categoria)? {
            return Ok(Some("Esa categoría se está eliminando.".into()));
        }
        personas::cupo(bd, &self.categoria, &self.grupo, n, false)
    }

    fn nuevas(&self, bd: &Connection, alumnos: &[(i64, String, String)]) -> Result<usize, Error> {
        let conocidos: BTreeSet<_> = alumnos.iter().map(|(_, _, n)| llano(n)).collect();
        let faltan = self
            .nombres
            .iter()
            .filter(|n| !conocidos.contains(&llano(n)))
            .count();
        let mut n = 0;
        while n < faltan && self.cupo(bd, n as i64 + 1)?.is_none() {
            n += 1;
        }
        Ok(n)
    }
}

pub(super) fn cantidad(bd: &Connection, p: &Persona, d: &Value) -> Result<usize, Error> {
    let Ok(p) = plan(bd, p, d)? else {
        return Ok(0);
    };
    p.nuevas(bd, &p.alumnos(bd)?)
}

pub(super) fn usuario(bd: &Connection, nombre: &str) -> Result<String, Error> {
    let plano: String = nombre.nfkd().filter(char::is_ascii).collect();
    let mut base = plano
        .to_ascii_lowercase()
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
        .take(2)
        .collect::<Vec<_>>()
        .join(".");
    base.truncate(26);
    let base = base.trim_matches('.');
    libre(bd, if base.len() < 2 { "alumno" } else { base })
}

/// Ese usuario, o con un número detrás si ya lo tiene alguien.
pub(super) fn libre(bd: &Connection, base: &str) -> Result<String, Error> {
    let mut existe = bd.prepare("SELECT 1 FROM personas WHERE usuario=?")?;
    let mut candidato = base.to_owned();
    let mut n = 1;
    while existe.exists([&candidato])? {
        n += 1;
        candidato = format!("{base}{n}");
    }
    Ok(candidato)
}

fn anotar_fallo(
    fallos: &mut Vec<String>,
    primero: &mut Option<Cambio>,
    nombre: &str,
    f: Cambio,
) -> Result<(), Error> {
    let motivo = f
        .respuesta
        .extensions()
        .get::<MotivoCambio>()
        .ok_or("Falta el motivo de la orden denegada.")?;
    fallos.push(format!("{nombre}: {}", motivo.0));
    if primero.is_none() {
        *primero = Some(f);
    }
    Ok(())
}

pub(super) fn preparar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let mut p = match plan(c.bd, c.persona, c.datos)? {
        Ok(p) => p,
        Err(f) => return Ok(f),
    };
    let alumnos = p.alumnos(c.bd)?;
    if p.nuevas(c.bd, &alumnos)? > c.temporales.len() {
        return Ok(conflicto(
            "Ha cambiado el grupo. Revisa la lista e inténtalo de nuevo.",
        ));
    }
    if p.docencia {
        c.bd.execute(
            "INSERT INTO docencia VALUES(?,?)",
            params![c.persona.id, p.grupo],
        )?;
    }
    let mut claves = c.temporales.iter();
    let mut personas = Vec::new();
    let mut primero = None;
    let mut bien = false;
    let mut datos = c.datos.clone();
    datos["nombre"] = json!(p.escritorio);
    datos
        .as_object_mut()
        .ok_or("Faltan los datos de la clase.")?
        .remove("medio");
    let mut ya_tiene = c.bd.prepare(
        "SELECT 1 FROM escritorios WHERE dueno=? AND plantilla=? AND estado NOT IN('papelera','desechando')",
    )?;
    for nombre in &p.nombres {
        let plano = llano(nombre);
        let existente = alumnos
            .iter()
            .filter(|(_, _, n)| llano(n) == plano)
            .min_by_key(|(_, _, n)| n != nombre);
        let (id, usuario, clave) = if let Some((id, u, _)) = existente {
            (*id, u.clone(), None)
        } else {
            if let Some(m) = p.cupo(c.bd, 1)? {
                anotar_fallo(&mut p.fallos, &mut primero, nombre, conflicto(&m))?;
                continue;
            }
            // Antes de crear a nadie, no con la primera cuenta ya hecha.
            if c.datos.get("parar_solo").is_some()
                && equipo::minutos(c.datos, "apagar_inactivo").is_none()
            {
                anotar_fallo(&mut p.fallos, &mut primero, nombre, mal(
                    "El tiempo de apagado va de 10 minutos a 7 días. Pon 0 para no usarlo.",
                ))?;
                continue;
            }
            let t = claves.next().ok_or("Falta la contraseña temporal.")?;
            let u = usuario(c.bd, nombre)?;
            let id = personas::insertar(
                c.bd,
                &u,
                nombre,
                Some((&p.grupo, Rol::Alumno, &p.categoria)),
                &t.guardada,
                c.ahora,
            )?;
            bien = true;
            (id, u, Some(&t.clave))
        };
        personas.push(json!({"nombre":nombre,"usuario":usuario,"clave":clave}));
        if !ya_tiene.exists(params![id, p.plantilla])? {
            datos["dueno"] = json!(id);
            c.bd.execute_batch("SAVEPOINT preparar_clase")?;
            let f = crear::alta(&mut Contexto {
                datos: &datos,
                motor: &mut *c.motor,
                aula: &mut *c.aula,
                equipos: &mut *c.equipos,
                ..*c
            })?;
            if !f.respuesta.status().is_success() {
                c.bd.execute_batch("ROLLBACK TO preparar_clase; RELEASE preparar_clase")?;
                anotar_fallo(&mut p.fallos, &mut primero, nombre, f)?;
                continue;
            }
            c.bd.execute_batch("RELEASE preparar_clase")?;
        }
        bien = true;
    }
    if !bien {
        return primero.ok_or_else(|| "No se pudo preparar la clase.".into());
    }
    let mut registro = format!(
        "Prepara la clase «{}», {} personas",
        c.datos["grupo"].as_str().unwrap_or_default(),
        personas.len()
    );
    if !p.fallos.is_empty() {
        registro.push_str(&format!(" y {} fallos", p.fallos.len()));
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"personas":personas,"fallos":p.fallos}),
        Some(registro),
    ))
}
