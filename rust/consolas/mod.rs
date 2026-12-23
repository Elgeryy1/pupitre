//! Adaptador de Python para los canales que todavía abre el motor original.
mod csvs;
mod emision;
mod vnc;
use pupitre::rfb;
use pyo3::{exceptions::PyValueError, prelude::*};

#[pyclass(module = "consolas", subclass)]
struct Filtro(rfb::Filtro);

#[pymethods]
impl Filtro {
    #[new]
    #[pyo3(signature = (propia=true))]
    fn nuevo(propia: bool) -> Self {
        Self(rfb::Filtro::nuevo(propia))
    }

    #[getter]
    fn manda(&self) -> bool {
        self.0.manda()
    }
    #[getter]
    fn x(&self) -> u16 {
        self.0.x
    }
    #[getter]
    fn y(&self) -> u16 {
        self.0.y
    }

    fn pasar(&mut self, dato: &[u8]) -> PyResult<Vec<u8>> {
        self.0.pasar(dato).map_err(PyValueError::new_err)
    }
    fn compartir(&mut self, si: bool) -> Vec<u8> {
        self.0.compartir(si)
    }
    fn mandar(&mut self, si: bool) -> Vec<u8> {
        self.0.mandar(si)
    }
}

#[pyfunction]
fn fotografiar(
    py: Python<'_>,
    enviar: &Bound<'_, PyAny>,
    espera: f64,
) -> PyResult<(u16, u16, Vec<u8>)> {
    let fd = vnc::recibir(enviar)?.ok_or_else(|| {
        pyo3::exceptions::PyConnectionError::new_err("El escritorio está apagado.")
    })?;
    let plazo = std::time::Duration::try_from_secs_f64(espera)
        .map_err(|_| PyValueError::new_err("Plazo no válido."))?;
    Ok(py.detach(move || pupitre::foto_vnc::fotografiar(fd, plazo))?)
}

#[pymodule]
fn consolas(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(csvs::leer, m)?)?;
    m.add_function(wrap_pyfunction!(csvs::ignoradas, m)?)?;
    m.add_function(wrap_pyfunction!(fotografiar, m)?)?;
    m.add_class::<Filtro>()?;
    m.add_class::<vnc::Rfb>()?;
    m.add_class::<emision::Emisiones>()
}
