use super::*;
use pupitre::{limites, permisos};
use rusqlite::{Params, params_from_iter, types::ValueRef};
mod acceso;
pub(crate) use acceso::{entrada, hay_correo, puede as puede_inscribir, vigente};
mod clase;
pub(crate) use clase::{GOBIERNA, gobierna, gobierna_como, horarios_de};
mod cuotas;
pub(crate) mod entregas;
pub(crate) use entregas::{fin as fin_entrega, gente as gente_entrega, ve as ve_entrega};
mod historial;
mod personas;
pub(crate) use cuotas::{leer as cuota_guardada, mia as cuota_personal, uso as uso_cuota};
pub(crate) use historial::{adjunto_csv, conservar, fecha_csv, fechas};
pub(crate) use personas::{arrastre, cuentas, explicar, nombres, politica, yo};
type Parametros = std::collections::BTreeMap<String, String>;
pub(crate) fn parametros(uri: &hyper::Uri) -> Option<Parametros> {
    let mut res = Parametros::new();
    let decodificar = |s: &str| {
        percent_encoding::percent_decode_str(&s.replace('+', " "))
            .decode_utf8()
            .ok()
            .map(|t| t.into_owned())
    };
    for x in uri
        .query()
        .unwrap_or_default()
        .split('&')
        .filter(|s| !s.is_empty())
    {
        let (k, v) = x.split_once('=').unwrap_or((x, ""));
        res.entry(decodificar(k)?).or_insert(decodificar(v)?);
    }
    Some(res)
}

pub(crate) enum Consulta {
    Tarea(String),
    Entregas,
    Recibo(String),
    Horarios,
    Cuota,
    Cuotas(Parametros),
    Registro(Parametros),
    Entradas(Parametros),
    Sesion,
    Condiciones,
    Docentes,
    Ssh,
    Claves,
    Inscripciones,
    Avisos,
    Identidades(i64),
    Personas,
    Categorias,
    Grupos,
    Politica(String, Option<String>),
    Arrastre(String),
    Borrar(i64),
    Almacenaje,
    Reglas,
    Limites,
}
use Consulta::*;

pub(crate) fn codigo(s: &str) -> bool {
    s.len() == 12
        && s.bytes()
            .all(|n| n.is_ascii_digit() || (b'a'..=b'f').contains(&n))
}

pub(crate) fn ruta(uri: &hyper::Uri) -> Option<Consulta> {
    let camino = uri.path();
    let id = |s: &str| {
        if (1..=12).contains(&s.len()) && s.bytes().all(|n| n.is_ascii_digit()) {
            s.parse().ok()
        } else {
            None
        }
    };
    let categoria = |s: &str| {
        (1..=40).contains(&s.len())
            && s.bytes()
                .all(|n| n.is_ascii_lowercase() || n.is_ascii_digit() || n == b'-')
    };
    Some(match camino {
        "/api/entregas" => Entregas,
        "/api/horarios" => Horarios,
        "/api/acceso/sesion" => Sesion,
        "/api/acceso/condiciones" => Condiciones,
        "/api/docentes" => Docentes,
        "/api/cuota" => Cuota,
        "/api/cuotas" => Cuotas(parametros(uri)?),
        "/api/registro" => Registro(parametros(uri)?),
        "/api/entradas" => Entradas(parametros(uri)?),
        "/api/claves-ssh" => Ssh,
        "/api/acceso/claves" => Claves,
        "/api/acceso/inscripciones" => Inscripciones,
        "/api/acceso/avisos" => Avisos,
        "/api/personas" => Personas,
        "/api/categorias" => Categorias,
        "/api/grupos" => Grupos,
        "/api/almacenaje/ajustes" => Almacenaje,
        "/api/reglas" => Reglas,
        "/api/limites" => Limites,
        _ => match camino
            .strip_prefix("/api/")?
            .split('/')
            .collect::<Vec<_>>()
            .as_slice()
        {
            ["tareas", t] if !t.is_empty() && !t.contains('%') => Tarea(t.to_string()),
            ["entregas", "maquinas", i] if codigo(i) => Recibo(i.to_string()),
            ["acceso", "personas", n] => Identidades(id(n)?),
            ["personas", n, "borrar"] => Borrar(id(n)?),
            ["categorias", c, "arrastre"] if categoria(c) => Arrastre(c.to_string()),
            ["categorias", c, "politica"] if categoria(c) => Politica(c.to_string(), None),
            ["categorias", c, "politica", rol]
                if categoria(c) && !rol.is_empty() && !rol.contains('%') =>
            {
                Politica(c.to_string(), Some(rol.to_string()))
            }
            _ => return None,
        },
    })
}

impl Consulta {
    pub(crate) fn rol(&self) -> Rol {
        match self {
            Recibo(_) | Cuota | Sesion | Condiciones | Ssh => Rol::Alumno,
            Tarea(_) | Entregas | Horarios | Docentes | Claves | Inscripciones | Avisos
            | Identidades(_) | Personas => Rol::Docente,
            Cuotas(_) | Registro(_) | Entradas(_) | Categorias | Grupos | Politica(..)
            | Borrar(_) | Almacenaje => Rol::Gestor,
            Reglas | Limites | Arrastre(_) => Rol::Admin,
        }
    }
}

// Las consultas eligen las columnas públicas. No se convierte un BLOB a texto.
pub(crate) fn filas(bd: &Connection, sql: &str, args: impl Params) -> Result<Vec<Value>, Error> {
    let mut s = bd.prepare(sql)?;
    let mut lista = Vec::new();
    let mut cursor = s.query(args)?;
    while let Some(f) = cursor.next()? {
        let mut dato = serde_json::Map::new();
        for (i, k) in f.as_ref().column_names().enumerate() {
            let v = match f.get_ref(i)? {
                ValueRef::Null => Value::Null,
                ValueRef::Integer(n) => json!(n),
                ValueRef::Real(x) => json!(x),
                ValueRef::Text(s) => json!(std::str::from_utf8(s)?),
                ValueRef::Blob(_) => return Err("Dato binario en una consulta de texto.".into()),
            };
            dato.insert(k.into(), v);
        }
        lista.push(Value::Object(dato));
    }
    Ok(lista)
}

fn lista(bd: &Connection, sql: &str, args: impl Params) -> rusqlite::Result<Vec<String>> {
    bd.prepare(sql)?.query_map(args, |r| r.get(0))?.collect()
}
fn mezclar(mut inicial: Value, datos: Value) -> Result<Value, Error> {
    if let Value::Object(x) = datos {
        inicial
            .as_object_mut()
            .ok_or("Faltan los ajustes.")?
            .extend(x);
    }
    Ok(inicial)
}
fn almacenaje(bd: &Connection, p: &Persona) -> Result<Value, Error> {
    let mut v = mezclar(
        json!({"horas":168,"categorias":{}}),
        ajuste(bd, "papelera")?,
    )?;
    let categorias = v["categorias"]
        .as_object_mut()
        .ok_or("Categorías no válidas.")?;
    categorias.retain(|c, _| p.rol == Rol::Admin || c == &p.categoria);
    let mut salida = json!({"horas":v["horas"],"categorias":v["categorias"]});
    if p.rol == Rol::Admin {
        salida["puntos"] = mezclar(json!({"maximo":5,"auto":""}), ajuste(bd, "puntos")?)?;
        salida["disco_maximo"] = ajuste(bd, "disco_maximo")?.as_i64().unwrap_or(200).into();
    }
    Ok(salida)
}
fn ok(datos: Value) -> Respuesta {
    json_respuesta(StatusCode::OK, datos)
}
fn inexistente(m: &str) -> Respuesta {
    error(StatusCode::NOT_FOUND, m)
}

pub(super) fn responder(
    bd: &Connection,
    p: &Persona,
    c: Consulta,
    ahora: f64,
) -> Result<Respuesta, Error> {
    let v = match c {
        Tarea(t) => return clase::tarea(bd, p, &t),
        Entregas => entregas::resumen(bd, p, ahora)?,
        Recibo(i) => return entregas::recibo(bd, p, &i, ahora),
        Horarios => clase::horarios(bd, p).map_err(|_| "Horario no disponible.")?,
        Docentes => Value::Array(filas(
            bd,
            "SELECT id,nombre,grupo FROM personas WHERE rol<>'alumno' AND activa=1 AND id<>? AND (? OR categoria=?) ORDER BY nombre",
            params![p.id, p.rol == Rol::Admin, p.categoria],
        )?),
        Ssh => Value::Array(filas(
            bd,
            "SELECT id,nombre,huella,creado,usado FROM claves_ssh WHERE persona=? ORDER BY id",
            [p.id],
        )?),
        Claves => Value::Array(filas(
            bd,
            "SELECT id,nombre,final,permiso,creado,caduca,usada FROM claves_api WHERE persona=? ORDER BY id DESC",
            [p.id],
        )?),
        Avisos => acceso::avisos(bd, p)?,
        Inscripciones => acceso::inscripciones(bd, p, ahora)?,
        Identidades(n) | Borrar(n) => return personas::otra(bd, p, n, matches!(c, Borrar(_))),
        Personas => personas::cuentas(bd, p)?,
        Cuota => cuotas::mia(bd, p)?,
        Cuotas(q) => return cuotas::ver(bd, p, &q),
        Registro(q) => return historial::consultar(bd, p, &q, true),
        Entradas(q) => return historial::consultar(bd, p, &q, false),
        Categorias => personas::categorias(bd, p)?,
        Grupos => personas::grupos(bd, p)?,
        Politica(ref cid, _) | Arrastre(ref cid) => return personas::categoria(bd, p, cid, &c),
        Almacenaje => almacenaje(bd, p)?,
        Reglas => {
            let mut reglas = filas(
                bd,
                "SELECT id,nombre,prioridad,antelacion,duracion,maximo FROM reglas ORDER BY prioridad,id",
                [],
            )?;
            for r in &mut reglas {
                r["compartida"] =
                    json!(permisos::compartido_con(bd, "regla", &r["id"].to_string())?);
            }
            Value::Array(reglas)
        }
        Limites => mezclar(
            json!({"fabrica":limites::fabrica(),"topes":limites::topes(),"general":{},"categorias":{}}),
            ajuste(bd, "limites")?,
        )?,
        Sesion | Condiciones => return Err("La consulta necesita la sesión.".into()),
    };
    Ok(ok(v))
}
