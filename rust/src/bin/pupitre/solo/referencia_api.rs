//! Referencia de la API congelada con la versión de Python que se está traduciendo.
use super::*;
use serde::{Deserialize, Serialize};
use serde_json::Map;
use std::{collections::BTreeMap, sync::LazyLock};

#[derive(Deserialize, Serialize)]
struct Ficha {
    metodo: String,
    ruta: String,
    rol: Option<Rol>,
    que: String,
    permiso: String,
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

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    Ok(Cambio {
        respuesta: consultar(c.bd, c.persona, c.camino[1] == "rutas", |_| true)?,
        registro: None,
    })
}

pub(super) fn consultar(
    bd: &Connection,
    p: &Persona,
    solo_rutas: bool,
    permite: impl Fn(&str) -> bool,
) -> Result<Respuesta, Error> {
    let fichas = CATALOGO.as_ref().map_err(|e| e.to_string())?;
    let visibles = fichas
        .iter()
        .filter(|f| f.rol.is_none_or(|rol| p.al_menos(rol)) && permite(&f.permiso));
    let dato = if solo_rutas {
        serde_json::to_value(visibles.collect::<Vec<_>>())?
    } else {
        let direccion = sesion::ajuste(bd, "direccion")?;
        openapi(visibles, direccion.as_str().unwrap_or_default())
    };
    Ok(sesion::json_respuesta(StatusCode::OK, dato))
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
            "description": format!("{que}.\n\nDesde el tipo de cuenta «{rol}». Basta una clave de API con permiso «{}».", f.permiso),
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
