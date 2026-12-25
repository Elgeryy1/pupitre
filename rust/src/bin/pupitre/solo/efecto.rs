//! Lo que pasará al borrar algo, calculado con las mismas reglas y consultas que lo borran.
//! Quien confirma manda la huella de lo que vio (`?visto=`): si ya no es eso, se le vuelve a preguntar.
use super::*;
use rusqlite::types::Value as Dato;
use rusqlite::{OptionalExtension, params_from_iter};
use std::collections::{BTreeMap, BTreeSet};

/// Qué le pasa, a qué cosa y, si va a la papelera, cuántas horas.
type Clave = (&'static str, &'static str, u64);

#[derive(Default)]
struct Efecto {
    /// Cada cosa con su nombre, si quien pregunta puede verlo.
    lineas: BTreeMap<Clave, BTreeMap<String, Option<String>>>,
    personas: BTreeSet<i64>,
    destino: String,
}

impl Efecto {
    fn pon(&mut self, clave: Clave, id: impl ToString, nombre: Option<String>) {
        self.lineas
            .entry(clave)
            .or_default()
            .insert(id.to_string(), nombre);
    }

    /// La consulta da identificador y nombre. Sin nombre: solo cuenta.
    fn de<P: rusqlite::Params>(
        &mut self,
        c: &Contexto<'_>,
        clave: Clave,
        sql: &str,
        p: P,
    ) -> Result<(), Error> {
        let mut q = c.bd.prepare(sql)?;
        let mut filas = q.query(p)?;
        while let Some(f) = filas.next()? {
            let id = match f.get::<_, Dato>(0)? {
                Dato::Integer(n) => n.to_string(),
                Dato::Text(t) => t,
                _ => continue,
            };
            self.pon(clave, id, f.get(1)?);
        }
        Ok(())
    }

    /// Escritorios que se eliminan: a la papelera o para siempre, según dónde esté cada cual.
    /// `para_siempre` no mira la papelera: así se van los de una cuenta que se elimina.
    fn escritorios(
        &mut self,
        c: &Contexto<'_>,
        donde: &str,
        args: &[Dato],
        para_siempre: bool,
    ) -> Result<(), Error> {
        let (visible, mut todos) = c.persona.alcance("p");
        todos.extend_from_slice(args);
        let filas = c.bd
            .prepare(&format!("SELECT e.id,CASE WHEN {visible} THEN e.nombre END,p.id,p.categoria,e.estado FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {donde}"))?
            .query_map(params_from_iter(todos), |f| {
                Ok((f.get::<_, String>(0)?, f.get::<_, Option<String>>(1)?, f.get::<_, i64>(2)?, f.get::<_, String>(3)?, f.get::<_, String>(4)?))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for (id, nombre, dueno, categoria, estado) in filas {
            self.personas.insert(dueno);
            let horas = if para_siempre {
                0
            } else {
                papelera::horas(c.bd, &categoria)?
            };
            if horas > 0 {
                self.pon(("papelera", "escritorio", horas), id, nombre);
                continue;
            }
            self.de(
                c,
                ("siempre", "punto", 0),
                "SELECT id,NULL FROM puntos WHERE escritorio=?",
                [&id],
            )?;
            let que = match estado.as_str() {
                "papelera" | "desechando" => "tirado",
                _ => "escritorio",
            };
            self.pon(("siempre", que, 0), id, nombre);
        }
        Ok(())
    }

    /// Una cuenta que se elimina. `destino`: a quién pasan sus escritorios en vez de borrarse.
    fn cuenta(&mut self, c: &Contexto<'_>, id: i64, destino: Option<i64>) -> Result<(), Error> {
        self.personas.insert(id);
        self.de(
            c,
            ("siempre", "cuenta", 0),
            "SELECT id,nombre FROM personas WHERE id=?",
            [id],
        )?;
        let suyos = [Dato::Integer(id)];
        if let Some(a) = destino {
            self.destino =
                c.bd.query_row("SELECT nombre FROM personas WHERE id=?", [a], |f| f.get(0))?;
            self.de(
                c,
                ("pasa_a", "escritorio", 0),
                "SELECT id,nombre FROM escritorios WHERE dueno=?",
                [id],
            )?;
        } else {
            self.escritorios(c, "e.dueno=?", &suyos, true)?;
        }
        // Lo que hereda quien la elimina: la misma lista que usa la baja.
        for (tabla, campo, cosa, nombre) in despedir::HEREDA {
            self.de(
                c,
                ("pasa", cosa, 0),
                &format!("SELECT id,{nombre} FROM {tabla} WHERE {campo}=?"),
                [id],
            )?;
        }
        self.de(
            c,
            ("siempre", "red", 0),
            "SELECT id,nombre FROM redes WHERE dueno=? AND clase='personal'",
            [id],
        )?;
        self.de(
            c,
            ("pasa", "red", 0),
            "SELECT id,nombre FROM redes WHERE dueno=? AND clase<>'personal'",
            [id],
        )?;
        self.de(
            c,
            ("pasa", "horario", 0),
            "SELECT id,nombre FROM horarios WHERE persona=?",
            [id],
        )?;
        self.de(
            c,
            ("siempre", "reserva", 0),
            "SELECT id,titulo FROM reservas WHERE persona=?1 AND ambito='escritorio' AND fin>?2",
            params![id, c.ahora],
        )?;
        self.de(
            c,
            ("pasa", "reserva", 0),
            "SELECT id,titulo FROM reservas WHERE persona=?1 AND ambito<>'escritorio' AND fin>?2",
            params![id, c.ahora],
        )?;
        self.de(
            c,
            ("siempre", "grabacion", 0),
            "SELECT id,NULL FROM examen_videos WHERE persona=?",
            [id],
        )?;
        self.de(c, ("sin_cuenta", "entrega", 0), "SELECT id,escritorio_nombre FROM maquinas_entregadas WHERE persona=? AND borrada IS NULL", [id])
    }

    fn json(self) -> Value {
        let huella = sesion::sha256(&format!(
            "{:?}{:?}{}",
            self.lineas
                .iter()
                .map(|(k, v)| (k, v.keys().collect::<Vec<_>>()))
                .collect::<Vec<_>>(),
            self.personas,
            self.destino,
        ));
        let lineas = self
            .lineas
            .into_iter()
            .map(|((a, que, horas), cosas)| {
                let n = cosas.len();
                let nombres = cosas.into_values().flatten().take(3).collect::<Vec<_>>();
                json!({"a":a,"que":que,"horas":horas,"n":n,"nombres":nombres})
            })
            .collect::<Vec<_>>();
        json!({"huella":huella,"lineas":lineas,"personas":self.personas.len(),"destino":self.destino})
    }
}

/// `None` si no es un borrado de los que se explican, o si quien pregunta no lo puede hacer.
fn calcular(c: &Contexto<'_>, camino: &[&str], d: &Value) -> Result<Option<Value>, Error> {
    let mut e = Efecto::default();
    let rol = c.persona.rol;
    let vale = match camino {
        ["personas", "bloque"] if rol >= Rol::Gestor && d["accion"] == "borrar" => {
            for id in bloque::ids(d).unwrap_or_default() {
                if id != c.persona.id && manda(c, id)? {
                    e.cuenta(c, id, None)?;
                }
            }
            true
        }
        ["personas", id] | ["personas", id, "borrar"] if rol >= Rol::Gestor => {
            let id = id.parse().unwrap_or(0);
            let vale = id != c.persona.id && manda(c, id)?;
            if vale {
                let destino = match d["destino"].as_i64() {
                    Some(a) if a != id && c.persona.alcanza(c.bd, a)? => Some(a),
                    _ => None,
                };
                e.cuenta(c, id, destino)?;
            }
            vale
        }
        ["grupos", que @ ("borrar" | "vaciar")] if rol >= Rol::Gestor => {
            grupo(c, &mut e, *que == "vaciar", d)?
        }
        ["plantillas", id] | ["plantillas", id, "borrar"] if rol >= Rol::Docente => {
            plantilla(c, &mut e, id)?
        }
        ["despliegues", id] if rol >= Rol::Docente => {
            let vale = sesion::consultas::gobierna_como(c.bd, c.persona, id, false)? == Some(true)
                && c.bd
                    .prepare("SELECT 1 FROM despliegues WHERE id=? AND borrando=0")?
                    .exists([id])?;
            if vale {
                e.escritorios(
                    c,
                    &format!("e.despliegue=? AND e.{}", despliegues::VIVOS),
                    &[Dato::Text((*id).into())],
                    false,
                )?;
            }
            vale
        }
        ["medios", id] => {
            let vale = equipo::medios::propio(c, id)?.is_some();
            if vale {
                e.de(
                    c,
                    ("siempre", "medio", 0),
                    "SELECT id,nombre FROM medios WHERE id=?",
                    [id],
                )?;
                desconecta(
                    c,
                    &mut e,
                    "SELECT escritorio FROM escritorio_medios WHERE medio=?",
                    id,
                )?;
            }
            vale
        }
        ["redes", id] => {
            let id = id.parse::<i64>().unwrap_or(-1);
            let vale = redes::gobierna(c, id)?;
            if vale {
                e.de(
                    c,
                    ("siempre", "red", 0),
                    "SELECT id,nombre FROM redes WHERE id=?",
                    [id],
                )?;
                desconecta(
                    c,
                    &mut e,
                    "SELECT escritorio FROM (SELECT escritorio,red FROM tarjetas UNION SELECT escritorio,red FROM enchufes) WHERE CAST(red AS TEXT)=?",
                    &id.to_string(),
                )?;
            }
            vale
        }
        ["practicas", id] if rol >= Rol::Docente => {
            let vale = practicas::alcanzada(c, id);
            if vale {
                e.de(
                    c,
                    ("siempre", "practica", 0),
                    "SELECT id,titulo FROM practicas WHERE id=?",
                    [id],
                )?;
                e.de(
                    c,
                    ("siempre", "propuesta", 0),
                    "SELECT id,NULL FROM practica_propuestas WHERE practica=?",
                    [id],
                )?;
                e.de(
                    c,
                    ("queda", "reparto", 0),
                    "SELECT id,titulo FROM practica_repartos WHERE practica=?",
                    [id],
                )?;
            }
            vale
        }
        ["repartos", id] if rol >= Rol::Docente => {
            let vale = practicas::repartida(c, id);
            if vale {
                e.de(
                    c,
                    ("siempre", "reparto", 0),
                    "SELECT id,titulo FROM practica_repartos WHERE id=?",
                    [id],
                )?;
                e.de(c, ("siempre", "resultado", 0), "SELECT persona,NULL FROM practica_alumnos WHERE reparto=? AND resultados IS NOT NULL", [id])?;
                e.de(c, ("siempre", "nota", 0), "SELECT persona,NULL FROM practica_alumnos WHERE reparto=? AND publicado IS NOT NULL", [id])?;
                e.de(
                    c,
                    ("siempre", "propuesta", 0),
                    "SELECT id,NULL FROM practica_propuestas WHERE reparto=?",
                    [id],
                )?;
                let alumnos =
                    c.bd.prepare("SELECT persona FROM practica_alumnos WHERE reparto=?")?
                        .query_map([id], |f| f.get(0))?
                        .collect::<rusqlite::Result<Vec<i64>>>()?;
                e.personas.extend(alumnos);
            }
            vale
        }
        _ => false,
    };
    Ok(vale.then(|| e.json()))
}

fn manda(c: &Contexto<'_>, id: i64) -> Result<bool, Error> {
    let fila =
        c.bd.query_row("SELECT rol,categoria FROM personas WHERE id=?", [id], |f| {
            Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?))
        })
        .optional()?;
    let Some((rol, categoria)) = fila else {
        return Ok(false);
    };
    let otra = Persona {
        id,
        categoria,
        rol: serde_json::from_value(json!(rol))?,
    };
    Ok(c.persona.manda_sobre(c.bd, &otra)?)
}

/// Escritorios a los que se les quita algo, sin borrarlos.
fn desconecta(c: &Contexto<'_>, e: &mut Efecto, cuales: &str, id: &str) -> Result<(), Error> {
    let (visible, mut args) = c.persona.alcance("p");
    args.push(Dato::Text(id.into()));
    let filas = c.bd
        .prepare(&format!("SELECT e.id,CASE WHEN {visible} THEN e.nombre END,p.id FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id IN({cuales})"))?
        .query_map(params_from_iter(args), |f| Ok((f.get::<_, String>(0)?, f.get(1)?, f.get::<_, i64>(2)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (escritorio, nombre, dueno) in filas {
        e.personas.insert(dueno);
        e.pon(("desconecta", "escritorio", 0), escritorio, nombre);
    }
    Ok(())
}

fn grupo(c: &Contexto<'_>, e: &mut Efecto, vaciar: bool, d: &Value) -> Result<bool, Error> {
    let cat = d["categoria"]
        .as_str()
        .filter(|s| !s.is_empty())
        .unwrap_or(&c.persona.categoria);
    let Some(g) = d["nombre"].as_str() else {
        return Ok(false);
    };
    if grupos::comprobar(c, cat)?.is_some()
        || !sesion::consultas::nombres(c.bd, cat)?
            .iter()
            .any(|x| x == g)
    {
        return Ok(false);
    }
    let cuentas = vaciar || d["cuentas"] == true;
    if cuentas {
        let ids =
            c.bd.prepare(grupos::ALUMNADO)?
                .query_map([cat, g], |f| f.get(0))?
                .collect::<rusqlite::Result<Vec<i64>>>()?;
        for id in ids {
            e.cuenta(c, id, None)?;
        }
    }
    if vaciar {
        return Ok(true);
    }
    let clave = format!("{cat}/{g}");
    // Quienes siguen en Pupitre pero se quedan sin el grupo.
    let quedan = if cuentas { " AND rol<>'alumno'" } else { "" };
    let sql = format!("SELECT id,nombre FROM personas WHERE categoria=? AND grupo=?{quedan}");
    e.de(c, ("sin_grupo", "cuenta", 0), &sql, [cat, g])?;
    e.de(
        c,
        ("sin_grupo", "red", 0),
        "SELECT id,nombre FROM redes WHERE categoria=? AND grupo=?",
        [cat, g],
    )?;
    e.de(c, ("pierde", "docente", 0), "SELECT p.id,p.nombre FROM docencia d JOIN personas p ON p.id=d.persona WHERE d.grupo=? AND p.categoria=?", [g, cat])?;
    e.de(
        c,
        ("sin_compartir", "compartido", 0),
        "SELECT tipo||'/'||objeto,NULL FROM compartido WHERE con='grupo' AND valor=?",
        [&clave],
    )?;
    e.de(
        c,
        ("siempre", "reserva", 0),
        "SELECT id,titulo FROM reservas WHERE ambito='grupo' AND objeto=?1 AND fin>?2",
        params![clave, c.ahora],
    )?;
    e.de(
        c,
        ("siempre", "horario", 0),
        "SELECT id,nombre FROM horarios WHERE ambito='grupo' AND objeto=?",
        [&clave],
    )?;
    e.de(
        c,
        ("siempre", "examen", 0),
        "SELECT id,titulo FROM examenes WHERE tipo='grupo' AND valor=? AND estado='programado'",
        [&clave],
    )?;
    let resto = c.bd
        .prepare("SELECT id FROM personas WHERE categoria=?1 AND grupo=?2 UNION SELECT s.persona FROM secundarios s JOIN personas p ON p.id=s.persona WHERE p.categoria=?1 AND s.grupo=?2 UNION SELECT s.persona FROM docencia s JOIN personas p ON p.id=s.persona WHERE p.categoria=?1 AND s.grupo=?2")?
        .query_map([cat, g], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    e.personas.extend(resto);
    Ok(true)
}

fn plantilla(c: &Contexto<'_>, e: &mut Efecto, id: &str) -> Result<bool, Error> {
    let fila = c.bd
        .query_row(
            "SELECT t.nombre,t.dueno,p.categoria FROM plantillas t LEFT JOIN personas p ON p.id=t.dueno WHERE t.id=? AND t.id<>'sin-plantilla' AND t.estado='lista'",
            [id],
            |f| Ok((f.get::<_, String>(0)?, f.get::<_, Option<i64>>(1)?, f.get::<_, Option<String>>(2)?)),
        )
        .optional()?;
    let Some((nombre, dueno, categoria)) = fila else {
        return Ok(false);
    };
    if !plantillas::gobierna(c.bd, c.persona, id, dueno)? {
        return Ok(false);
    }
    let horas = papelera::horas(c.bd, categoria.as_deref().unwrap_or(&c.persona.categoria))?;
    let a = if horas > 0 { "papelera" } else { "siempre" };
    e.pon((a, "plantilla", horas), id, Some(nombre));
    // Los sueltos no se van con ella.
    let sueltos = cuidar_discos::sueltos(c.bd, c.motor)?;
    let mut donde = String::from("e.plantilla=? AND e.estado NOT IN('papelera','desechando')");
    let mut args = vec![Dato::Text(id.into())];
    for i in &sueltos {
        donde.push_str(" AND e.id<>?");
        args.push(Dato::Text(i.clone()));
    }
    e.escritorios(c, &donde, &args, false)?;
    if horas == 0 {
        // Lo que ya estaba en la papelera no se puede recuperar sin su plantilla.
        e.de(c, ("siempre", "tirado", 0), "SELECT id,NULL FROM escritorios WHERE plantilla=? AND estado IN('papelera','desechando')", [id])?;
    }
    let (lista, otros) = plantillas::despliegues(c, id)?;
    for (n, nombre) in lista
        .into_iter()
        .map(Some)
        .chain((0..otros).map(|_| None))
        .enumerate()
    {
        e.pon(("sin_plantilla", "despliegue", 0), n, nombre);
    }
    Ok(true)
}

/// `POST /api/efecto`, con la orden de borrado y sus datos.
pub(super) fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let orden = c.datos["orden"].as_str().unwrap_or_default();
    let camino = orden.split('/').collect::<Vec<_>>();
    Ok(match calcular(c, &camino, &c.datos["datos"])? {
        Some(v) => Cambio::json(StatusCode::OK, v, None),
        None => Cambio::fallo(StatusCode::NOT_FOUND, "Eso ya no existe."),
    })
}

/// Si la petición dice lo que vio y ya no es eso, no se borra nada.
pub(super) fn cambiado(c: &Contexto<'_>, consulta: &str) -> Result<Option<Cambio>, Error> {
    let Some(visto) = consulta.split('&').find_map(|x| x.strip_prefix("visto=")) else {
        return Ok(None);
    };
    // Si no se puede calcular, la propia orden dirá por qué.
    Ok(calcular(c, c.camino, c.datos)?
        .filter(|v| v["huella"] != visto)
        .map(|_| personas::conflicto(CAMBIADO)))
}
const CAMBIADO: &str = "Ha cambiado lo que se va a borrar. Revísalo otra vez.";
