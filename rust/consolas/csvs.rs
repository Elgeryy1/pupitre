//! La validación de roles y la creación de personas siguen en el portal.
use pupitre::csvs::{self, Fila, Problema};
use pyo3::{exceptions::PyValueError, prelude::*};
use serde_json::Value;

fn error(Problema(texto, codigo): Problema) -> PyErr {
    PyValueError::new_err((texto, codigo))
}

#[pyfunction]
pub fn leer(
    texto: Option<String>,
    obligatorias: Vec<String>,
    maximo: usize,
) -> PyResult<Vec<Fila>> {
    let t = texto.map_or(Value::Null, Value::String);
    let nombres: Vec<_> = obligatorias.iter().map(String::as_str).collect();
    csvs::leer(&t, &nombres, maximo).map_err(error)
}

#[pyfunction]
pub fn ignoradas(texto: &str) -> PyResult<Vec<String>> {
    csvs::ignoradas(texto).map_err(error)
}
