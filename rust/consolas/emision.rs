use crate::vnc::recibir;
use pupitre::emision::{self, Mensaje, Paso};
use pyo3::{IntoPyObjectExt, exceptions::PyConnectionError, prelude::*};
use pyo3_async_runtimes::tokio::{future_into_py, get_runtime};
use std::{io, sync::Arc};
use tokio::sync::Mutex;

#[pyclass(module = "consolas")]
pub struct Emisiones(emision::Emisiones);

#[pyclass(module = "consolas")]
struct Espectador(Arc<Mutex<emision::Espectador>>);

#[pymethods]
impl Emisiones {
    #[new]
    fn nueva() -> Self {
        Self(emision::Emisiones::default())
    }

    fn ver(&mut self, clave: &str, abrir: Py<PyAny>, cursor: Py<PyAny>) -> Espectador {
        let _runtime = get_runtime().enter();
        let espectador = self.0.ver(
            clave,
            move || Python::attach(|py| recibir(abrir.bind(py)).map_err(io::Error::other)),
            move || {
                Python::attach(|py| {
                    cursor
                        .call0(py)
                        .and_then(|v| v.extract(py))
                        .unwrap_or_default()
                })
            },
        );
        Espectador(Arc::new(Mutex::new(espectador)))
    }
}

#[pymethods]
impl Espectador {
    fn paso<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let espectador = self.0.clone();
        future_into_py(py, async move {
            let cambio = espectador
                .lock()
                .await
                .paso()
                .await
                .map_err(|e| PyConnectionError::new_err(e.to_string()))?;
            Python::attach(|py| match cambio {
                Paso::Enviar(Mensaje::Imagen(b)) => b.as_slice().into_py_any(py),
                Paso::Enviar(Mensaje::Cursor(c)) => c.to_string().into_py_any(py),
                Paso::Revisar => Ok(py.None()),
                Paso::Fin => false.into_py_any(py),
            })
        })
    }
}
