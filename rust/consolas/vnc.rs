use pupitre::vnc::{self, Suceso};
use pyo3::{IntoPyObjectExt, exceptions::PyConnectionError, prelude::*};
use pyo3_async_runtimes::tokio::future_into_py;
use rustix::net::{RecvAncillaryBuffer, RecvAncillaryMessage, RecvFlags, recvmsg};
use std::{
    io::{self, IoSliceMut},
    mem::MaybeUninit,
    os::{
        fd::{AsRawFd, OwnedFd},
        unix::net::UnixDatagram,
    },
    sync::Arc,
};
use tokio::{
    sync::{Mutex, mpsc},
    task::JoinHandle,
};

// El núcleo entrega una copia propia. No se convierte un entero del exterior en un descriptor de Rust.
pub fn recibir(enviar: &Bound<'_, PyAny>) -> PyResult<Option<OwnedFd>> {
    let (a, b) = UnixDatagram::pair()?;
    if !enviar.call1((a.as_raw_fd(),))?.is_truthy()? {
        return Ok(None);
    }
    let mut espacio = [MaybeUninit::uninit(); rustix::cmsg_space!(ScmRights(1))];
    let mut datos = RecvAncillaryBuffer::new(&mut espacio);
    recvmsg(
        &b,
        &mut [IoSliceMut::new(&mut [0])],
        &mut datos,
        RecvFlags::CMSG_CLOEXEC | RecvFlags::DONTWAIT,
    )
    .map_err(io::Error::from)?;
    for aviso in datos.drain() {
        if let RecvAncillaryMessage::ScmRights(mut fds) = aviso
            && let Some(fd) = fds.next()
        {
            return Ok(Some(fd));
        }
    }
    Err(PyConnectionError::new_err("No se recibió la pantalla."))
}

enum Orden {
    Oir,
    Medir(u16, u16),
    Ofrecer,
    Pedir,
    Dar(String),
}

async fn escribir(mut salida: vnc::Escritor, mut cola: mpsc::Receiver<Orden>) -> io::Result<()> {
    while let Some(orden) = cola.recv().await {
        match orden {
            Orden::Oir => salida.oir().await?,
            Orden::Medir(w, h) => salida.medir(w, h).await?,
            Orden::Ofrecer => salida.ofrecer_texto().await?,
            Orden::Pedir => salida.pedir_texto().await?,
            Orden::Dar(t) => salida.dar_texto(&t).await?,
        }
    }
    Ok(())
}

#[pyclass(module = "consolas")]
pub struct Rfb {
    cliente: Option<Arc<Mutex<vnc::Rfb>>>,
    cola: mpsc::Sender<Orden>,
    tarea: JoinHandle<io::Result<()>>,
}

impl Rfb {
    fn mandar(&self, orden: Orden) -> PyResult<()> {
        self.cola
            .try_send(orden)
            .map_err(|_| PyConnectionError::new_err("La pantalla no admite más datos."))
    }
}
impl Drop for Rfb {
    fn drop(&mut self) {
        self.tarea.abort();
    }
}

#[pymethods]
impl Rfb {
    #[staticmethod]
    fn abrir<'py>(
        py: Python<'py>,
        enviar: &Bound<'_, PyAny>,
        extras: Vec<i32>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let fd = recibir(enviar)?
            .ok_or_else(|| PyConnectionError::new_err("El escritorio está apagado."))?;
        future_into_py(py, async move {
            let cliente = vnc::Rfb::abrir(fd, &extras)
                .await
                .map_err(|e| PyConnectionError::new_err(e.to_string()))?;
            let (cola, entrada) = mpsc::channel(16);
            let tarea = tokio::spawn(escribir(cliente.escribe.clone(), entrada));
            Ok(Self {
                cliente: Some(Arc::new(Mutex::new(cliente))),
                cola,
                tarea,
            })
        })
    }
    fn cerrar(&mut self) {
        self.tarea.abort();
        self.cliente = None;
    }
    fn oir(&self) -> PyResult<()> {
        self.mandar(Orden::Oir)
    }
    fn medir(&self, ancho: u16, alto: u16) -> PyResult<()> {
        self.mandar(Orden::Medir(ancho, alto))
    }
    fn ofrecer_texto(&self) -> PyResult<()> {
        self.mandar(Orden::Ofrecer)
    }
    fn pedir_texto(&self) -> PyResult<()> {
        self.mandar(Orden::Pedir)
    }
    fn dar_texto(&self, texto: String) -> PyResult<()> {
        self.mandar(Orden::Dar(texto))
    }
    fn suceso<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let cliente = self
            .cliente
            .clone()
            .ok_or_else(|| PyConnectionError::new_err("Pantalla cerrada."))?;
        let cola = self.cola.clone();
        future_into_py(py, async move {
            let mut cliente = cliente.lock().await;
            // Si muere el escritor, no esperamos indefinidamente una respuesta.
            let suceso = tokio::select! {
                _ = cola.closed() => return Err(PyConnectionError::new_err("Se ha cerrado la escritura de la pantalla.")),
                dato = cliente.suceso() => dato.map_err(|e| PyConnectionError::new_err(e.to_string()))?,
            };
            drop(cliente);
            Python::attach(|py| match suceso {
                Suceso::Empieza => ("empieza", py.None()).into_py_any(py),
                Suceso::Para => ("para", py.None()).into_py_any(py),
                Suceso::Timbre => ("timbre", py.None()).into_py_any(py),
                Suceso::Sonido(b) => ("sonido", b).into_py_any(py),
                Suceso::Hay(v) => ("hay", v).into_py_any(py),
                Suceso::Piden => ("piden", py.None()).into_py_any(py),
                Suceso::Texto(t) => ("texto", t).into_py_any(py),
            })
        })
    }
}
