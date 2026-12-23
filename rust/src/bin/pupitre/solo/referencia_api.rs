//! Referencia de la API congelada con la versión de Python que se está traduciendo.
use super::*;
use serde::{Deserialize, Serialize};
use serde_json::Map;
use sesion::Permiso;
use std::{collections::BTreeMap, sync::LazyLock};

#[derive(Deserialize, Serialize)]
struct Ficha {
    metodo: String,
    ruta: String,
    rol: Option<Rol>,
    que: String,
    permiso: Permiso,
    #[serde(skip_serializing, default)]
    campos: BTreeMap<String, String>,
}

static CATALOGO: LazyLock<Result<Vec<Ficha>, serde_json::Error>> =
    LazyLock::new(|| serde_json::from_str(include_str!("referencia_api.json")));

const ERRORES: [(u16, &str); 6] = [
    (400, "Falta algo o no vale"),
    (401, "La clave no existe, ha caducado o se ha anulado"),
    (403, "No tienes permiso"),
    (404, "No existe o no lo alcanzas"),
    (409, "Ahora no se puede"),
    (429, "Demasiados intentos"),
];

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["acceso", "rutas" | "openapi.json"]) => {
            Some(Ruta::nueva(Rol::Docente, ver))
        }
        _ => None,
    }
}

/// Las que la referencia no cuenta: son del navegador, no piden cuenta o hay que hacerlas en persona.
/// Hacen falta para no confundirlas con otra: «personas/claves» también casa con «personas/{pid}».
const FUERA: &str = include_str!("referencia_fuera.txt");

/// La ruta de la referencia que corresponde a una petición. Si casan varias, la que más concreta.
fn buscar(m: &Method, camino: &[&str]) -> Result<Option<&'static Ficha>, Error> {
    let m = if m == Method::HEAD { "GET" } else { m.as_str() };
    let huecos = |ruta: &'static str| {
        let trozos = || ruta.split('/').skip(2);
        let casa = trozos().count() == camino.len()
            && trozos()
                .zip(camino)
                .all(|(a, b)| a == *b || a.starts_with('{') && !b.is_empty());
        casa.then(|| trozos().filter(|a| a.starts_with('{')).count())
    };
    let fuera = FUERA
        .lines()
        .filter_map(|l| l.split_once(' '))
        .filter(|(metodo, _)| *metodo == m)
        .filter_map(|(_, ruta)| huecos(ruta))
        .min();
    let dentro = CATALOGO
        .as_ref()
        .map_err(|e| e.to_string())?
        .iter()
        .filter(|f| f.metodo == m)
        .filter_map(|f| Some((huecos(&f.ruta)?, f)))
        .min_by_key(|(n, _)| *n);
    Ok(dentro
        .filter(|(n, _)| fuera.is_none_or(|x| *n < x))
        .map(|(_, f)| f))
}

/// Si se puede pedir con una clave de API. Lo que no está en la referencia es del navegador o hay que hacerlo en persona.
pub(super) fn con_clave(m: &Method, camino: &[&str]) -> Result<bool, Error> {
    Ok(buscar(m, camino)?.is_some())
}

/// Si a una clave le llega el permiso. Con uno limitado también dice si solo vale para lo propio: en lo de otra persona,
/// mirar y encender. Un aviso escondido en una pantalla no debe bastar para tocar las demás.
pub(super) fn limitar(
    m: &Method,
    camino: &[&str],
    llave: Permiso,
) -> Result<Result<bool, Respuesta>, Error> {
    if llave == Permiso::Todo {
        return Ok(Ok(false));
    }
    let ficha = buscar(m, camino)?;
    let valor = |que: &str| {
        let i = ficha?.ruta.split('/').skip(2).position(|a| a == que)?;
        camino.get(i).copied()
    };
    let accion = valor("{accion}");
    if ficha.is_none_or(|f| f.permiso > llave)
        || accion.is_some_and(|a| !matches!(a, "encender" | "apagar"))
    {
        return Ok(Err(error(
            StatusCode::FORBIDDEN,
            "Esta clave de API no permite hacer eso. Hazlo en el portal o usa una clave con más permiso.",
        )));
    }
    Ok(Ok(!matches!(*m, Method::GET | Method::HEAD)
        && valor("{id}").is_some()
        && camino[0] != "tareas"
        && accion != Some("encender")))
}

/// Por qué no puede una clave limitada tocar ese escritorio.
pub(super) fn ajeno(c: &Contexto<'_>, id: &str) -> Result<Option<Cambio>, Error> {
    Ok(match escritorios::suyo(c, id, "ver")? {
        Err(f) => Some(f),
        Ok(e) if e.dueno == c.persona.id => None,
        // Se lo ha permitido a su asistente, en el portal y por un rato.
        Ok(e)
            if sesion::llave(c.bd, c.huella)?.is_some_and(|k| {
                c.aula
                    .permitidos
                    .concede(c.persona.id, k.id, id, e.dueno, c.ahora)
            }) =>
        {
            None
        }
        Ok(_) => Some(Cambio::json(
            StatusCode::FORBIDDEN,
            json!({
                "error": "Es el escritorio de otra persona: con esta clave solo se puede mirar y encender. Hace falta un permiso, que se da en el portal.",
                "falta_permiso": id,
            }),
            None,
        )),
    })
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let llave = sesion::permiso(c.bd, c.huella)?.unwrap_or(Permiso::Todo);
    let fichas = CATALOGO.as_ref().map_err(|e| e.to_string())?;
    let visibles = fichas
        .iter()
        .filter(|f| f.rol.is_none_or(|rol| c.persona.al_menos(rol)) && f.permiso <= llave);
    let dato = if c.camino[1] == "rutas" {
        serde_json::to_value(visibles.collect::<Vec<_>>())?
    } else {
        let direccion = sesion::ajuste(c.bd, "direccion")?;
        openapi(visibles, direccion.as_str().unwrap_or_default())
    };
    Ok(Cambio {
        respuesta: sesion::json_respuesta(StatusCode::OK, dato),
        registro: None,
    })
}

fn nombre_operacion(ruta: &str) -> String {
    ruta.trim_start_matches("/api/")
        .split(|c: char| !c.is_alphanumeric() && c != '_')
        .filter(|p| !p.is_empty())
        .collect::<Vec<_>>()
        .join("_")
        .trim_matches('_')
        .to_owned()
}

fn openapi<'a>(fichas: impl Iterator<Item = &'a Ficha>, direccion: &str) -> Value {
    let mut caminos = Map::new();
    let mut resultados = Map::from_iter([(
        "2XX".into(),
        json!({"description": "Hecho", "content": {"application/json": {"schema": {}}}}),
    )]);
    let mut errores = Map::new();
    for (n, mensaje) in ERRORES {
        resultados.insert(
            n.to_string(),
            json!({"$ref": format!("#/components/responses/E{n}")}),
        );
        errores.insert(
            format!("E{n}"),
            json!({
                "description": mensaje,
                "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
            }),
        );
    }
    let resultados = Value::Object(resultados);
    for f in fichas {
        let que = if f.que.is_empty() {
            "Sin descripción"
        } else {
            &f.que
        };
        let resumen = que.split_once(": ").map_or(que, |(s, _)| s);
        let rol = f.rol.unwrap_or(Rol::Alumno).nombre();
        let metodo = f.metodo.to_ascii_lowercase();
        let mut op = json!({
            "operationId": format!("{metodo}_{}", nombre_operacion(&f.ruta)),
            "summary": resumen.chars().take(120).collect::<String>(),
            "description": format!("{que}.\n\nDesde el tipo de cuenta «{rol}». Basta una clave de API con permiso «{}».", f.permiso.nombre()),
            "tags": [f.ruta.split('/').nth(2).unwrap_or_default()],
            "x-permiso": f.permiso, "x-rol": rol, "responses": resultados,
        });
        if matches!(metodo.as_str(), "post" | "put" | "patch") {
            let propiedades: Map<String, Value> = f
                .campos
                .iter()
                .map(|(k, v)| {
                    let campo = if v.is_empty() {
                        json!({})
                    } else {
                        json!({"description": v})
                    };
                    (k.clone(), campo)
                })
                .collect();
            op["requestBody"] = json!({"content": {"application/json": {"schema": {
                "type": "object", "properties": propiedades,
            }}}});
        }
        let camino = caminos.entry(&f.ruta).or_insert_with(|| {
            let parametros = f.ruta.split('{').skip(1)
                .filter_map(|s| s.split_once('}'))
                .map(|(n, _)| json!({"name": n, "in": "path", "required": true, "schema": {"type": "string"}}))
                .collect::<Vec<_>>();
            if parametros.is_empty() { json!({}) } else { json!({"parameters": parametros}) }
        });
        camino[metodo] = op;
    }
    json!({
        "openapi": "3.1.0",
        "info": {
            "title": "Pupitre", "version": "1",
            "description": "Lo que puedes pedir al portal con tu clave de API. Los datos van y vuelven en JSON; si algo falla, «error» dice por qué.",
        },
        "servers": [{"url": if direccion.is_empty() { "/" } else { direccion }}],
        "security": [{"clave": []}],
        "paths": caminos,
        "components": {
            "securitySchemes": {"clave": {
                "type": "http", "scheme": "bearer",
                "description": "Se crea en «API», dentro del portal. Empieza por pup_",
            }},
            "schemas": {"Error": {
                "type": "object", "properties": {"error": {"type": "string"}}, "required": ["error"],
            }},
            "responses": errores,
        },
    })
}
