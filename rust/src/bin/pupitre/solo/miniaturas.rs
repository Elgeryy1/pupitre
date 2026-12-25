//! La imagen de cada escritorio. En marcha se le pide a la máquina, con la base suelta; parado, vale la última que se guardó.
//! El motor simulado no tiene pantallas: solo enseña las guardadas.
use super::*;
use rustix::{
    fs::{AtFlags, Mode, OFlags, mkdirat, open, openat, renameat, unlinkat},
    io::Errno,
};
use std::{
    collections::HashMap,
    io::{self, Read, Write},
    os::fd::AsRawFd,
    os::unix::fs::MetadataExt,
    sync::PoisonError,
    time::Instant,
};
use tokio::sync::Semaphore;

const MAXIMA: u64 = 5 * 1024 * 1024;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET, ["escritorios", id, "miniatura"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, ver))
        }
        (&Method::HEAD, ["escritorios", id, "miniatura"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Alumno, cabecera))
        }
        _ => None,
    }
}

fn id_seguro(id: &str) -> bool {
    id.len() <= 128
        && id
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
}

pub(super) fn guardada(bd: &Connection, id: &str) -> Option<Vec<u8>> {
    let datos = Path::new(bd.path()?).parent()?;
    let directorio = OFlags::PATH | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    let raiz = open(datos, directorio, Mode::empty()).ok()?;
    let carpeta = openat(&raiz, "capturas", directorio, Mode::empty()).ok()?;
    let fd = openat(
        &carpeta,
        format!("{id}.jpg").as_str(),
        OFlags::PATH | OFlags::NOFOLLOW | OFlags::CLOEXEC,
        Mode::empty(),
    )
    .ok()?;
    let apuntada = File::from(fd);
    let meta = apuntada.metadata().ok()?;
    if !meta.is_file() || meta.nlink() != 1 || !(1..=MAXIMA).contains(&meta.len()) {
        return None;
    }
    // O_PATH permite comprobar el tipo sin abrir un dispositivo ni esperar a una tubería.
    // La lectura abre ese mismo descriptor comprobado aunque cambie la entrada del directorio.
    let archivo = File::open(format!("/proc/self/fd/{}", apuntada.as_raw_fd())).ok()?;
    let mut foto = Vec::new();
    archivo.take(MAXIMA + 1).read_to_end(&mut foto).ok()?;
    (!foto.is_empty() && foto.len() as u64 <= MAXIMA).then_some(foto)
}

/// La última de un escritorio, para enseñarla cuando esté parado. Hay que llamar con el estado cogido: así no se cruza con una restauración.
fn guardar(datos: &Path, id: &str, foto: &[u8]) -> io::Result<()> {
    let directorio = OFlags::PATH | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC;
    let raiz = open(datos, directorio, Mode::empty())?;
    match mkdirat(&raiz, "capturas", Mode::RWXU) {
        Err(e) if e != Errno::EXIST => return Err(e.into()),
        _ => {}
    }
    let carpeta = openat(&raiz, "capturas", directorio, Mode::empty())?;
    let (nombre, nuevo) = (format!("{id}.jpg"), format!("{id}.jpg.nueva"));
    let _ = unlinkat(&carpeta, nuevo.as_str(), AtFlags::empty()); // de una caída anterior
    let modo = OFlags::WRONLY | OFlags::CREATE | OFlags::EXCL | OFlags::CLOEXEC;
    let mut f = File::from(openat(
        &carpeta,
        nuevo.as_str(),
        modo,
        Mode::RUSR | Mode::WUSR,
    )?);
    f.write_all(foto)?;
    Ok(renameat(
        &carpeta,
        nuevo.as_str(),
        &carpeta,
        nombre.as_str(),
    )?)
}
/// Al restaurar o borrar, la de antes ya no vale.
pub(super) fn olvidar(datos: &Path, id: &str) {
    if id_seguro(id)
        && let Err(e) = std::fs::remove_file(datos.join("capturas").join(format!("{id}.jpg")))
        && e.kind() != io::ErrorKind::NotFound
    {
        eprintln!("No se ha podido borrar la imagen de un escritorio: {e}");
    }
}

/// Las pantallas de las máquinas en marcha: dos a la vez en todo el servidor y, de cada una, una cada pocos segundos.
pub(super) struct Camara {
    turno: Arc<Semaphore>,
    fotos: Mutex<HashMap<(String, i64), Ultima>>,
}
/// Un fallo también se recuerda.
type Ultima = Arc<tokio::sync::Mutex<Option<(Instant, Option<Vec<u8>>)>>>;
impl Default for Camara {
    fn default() -> Self {
        Self {
            turno: Arc::new(Semaphore::new(2)),
            fotos: Mutex::default(),
        }
    }
}
const DURA: Duration = Duration::from_secs(4);
const LADO: u32 = 560;
const LADO_ASISTENTE: u32 = 1280;
impl Camara {
    /// Si quien la pide se va, se acaba igual: la aprovechan los demás.
    async fn hacer(&self, puente: &puente::Puente, p: &Pedida) -> Option<Vec<u8>> {
        let nodo = match puente.red().and_then(|r| r.enlace(&p.uuid)) {
            Some(r) => Some(r.ok()?),
            None => None,
        };
        let m = puente.real();
        if nodo.is_none() && m.is_none() {
            return None;
        }
        let una = {
            let mut l = self.fotos.lock().unwrap_or_else(PoisonError::into_inner);
            if l.len() >= 200 {
                l.clear();
            }
            l.entry((p.uuid.clone(), p.generacion)).or_default().clone()
        };
        let (turno, m, uuid, lado) = (self.turno.clone(), m.cloned(), p.uuid.clone(), p.lado());
        let hacer = async move {
            let mut ultima = una.lock().await;
            if lado == LADO
                && let Some((t, foto)) = &*ultima
                && t.elapsed() < DURA
            {
                return foto.clone();
            }
            let turno = turno.acquire_owned().await.ok()?;
            let foto = tokio::task::spawn_blocking(move || {
                let _turno = turno;
                if let Some(e) = nodo {
                    let lado = lado.to_string();
                    let args = ["miniatura", &uuid, &lado];
                    let r = e.pedir(&args, None, DURA * 3, &Arc::default());
                    return r.ok().filter(|f| !f.is_empty());
                }
                m.and_then(|m| m.miniatura(&uuid, lado).ok().flatten())
            });
            let foto = foto.await.ok().flatten();
            if lado == LADO {
                *ultima = Some((Instant::now(), foto.clone()));
            }
            foto
        };
        tokio::spawn(hacer).await.ok().flatten()
    }
}

/// Falta pedir la imagen a la máquina, ya con la base suelta. Va en la respuesta.
#[derive(Clone)]
struct Pedida {
    id: String,
    uuid: String,
    generacion: i64,
    dueno: i64,
    huella: String,
    asistente: bool,
    /// Sin esto solo se piden las cabeceras.
    ver: bool,
}
impl Pedida {
    fn nueva(bd: &Connection, id: &str, huella: &str) -> Result<Self, Error> {
        Ok(bd.query_row(
            "SELECT uuid,generacion,dueno FROM escritorios WHERE id=?",
            [id],
            |r| {
                Ok(Self {
                    id: id.into(),
                    uuid: r.get(0)?,
                    generacion: r.get(1)?,
                    dueno: r.get(2)?,
                    huella: huella.into(),
                    asistente: false,
                    ver: true,
                })
            },
        )?)
    }
    fn lado(&self) -> u32 {
        if self.asistente { LADO_ASISTENTE } else { LADO }
    }
}
/// Una captura grande y recién hecha de un escritorio en marcha, para quien ya ha mirado los permisos.
pub(super) async fn grande(portal: &PortalSolo, uuid: &str, generacion: i64) -> Option<Vec<u8>> {
    let p = Pedida {
        id: String::new(),
        uuid: uuid.into(),
        generacion,
        dueno: 0,
        huella: String::new(),
        asistente: true,
        ver: true,
    };
    portal.camara.hacer(&portal.puente, &p).await
}
/// La captura de un asistente, que ya tiene permiso y está apuntada.
pub(super) fn de_asistente(
    bd: &Connection,
    id: &str,
    huella: &str,
    ver: bool,
) -> Result<Respuesta, Error> {
    let p = Pedida {
        asistente: true,
        ver,
        ..Pedida::nueva(bd, id, huella)?
    };
    let mut r = vacia();
    r.extensions_mut().insert(p);
    Ok(r)
}
/// Hace la foto que haya quedado pedida. Después se vuelve a mirar si se puede enseñar.
pub(super) async fn pedir(portal: &Arc<PortalSolo>, mut r: Respuesta) -> Respuesta {
    let Some(p) = r.extensions_mut().remove::<Pedida>() else {
        return r;
    };
    let foto = portal.camara.hacer(&portal.puente, &p).await;
    let portal = portal.clone();
    let hecho = tokio::task::spawn_blocking(move || {
        if p.asistente {
            de_vuelta_asistente(&portal, &p, foto)
        } else {
            de_vuelta(&portal, &p, foto)
        }
    });
    match hecho.await {
        Ok(Ok(r)) => r,
        _ => averia(),
    }
}
/// La ficha para fotografiar un escritorio en marcha, solo si esa sesión puede pararlo.
fn al_parar(portal: &PortalSolo, id: &str, huella: &str) -> Result<Option<Pedida>, Error> {
    let e = portal.estado()?;
    let cuenta = portal.autorizar(&e.bd.0, huella, segundos()?, Rol::Alumno, false, false)?;
    let Ok((cuenta, _)) = cuenta else {
        return Ok(None);
    };
    let en_marcha = "SELECT 1 FROM escritorios WHERE id=? AND estado='listo'";
    if escritorios::alcanzado(&e.bd.0, &cuenta.persona, id, "apagar")?.is_err()
        || !e.bd.0.prepare(en_marcha)?.exists([id])?
    {
        return Ok(None);
    }
    Ok(Some(Pedida::nueva(&e.bd.0, id, huella)?))
}
/// Guarda lo que se ve antes de parar. Si algo falla, se para igual.
pub(super) async fn antes_de_apagar(portal: &Arc<PortalSolo>, id: &str, huella: String) {
    if portal.puente.real().is_none() && portal.puente.red().is_none() {
        return;
    }
    let (quien, id) = (portal.clone(), id.to_owned());
    let pedida = tokio::task::spawn_blocking(move || al_parar(&quien, &id, &huella));
    let Ok(Ok(Some(p))) = pedida.await else {
        return;
    };
    let Some(foto) = portal.camara.hacer(&portal.puente, &p).await else {
        return;
    };
    let portal = portal.clone();
    let hecho = tokio::task::spawn_blocking(move || -> Result<(), Error> {
        let Some(ahora) = al_parar(&portal, &p.id, &p.huella)? else {
            return Ok(());
        };
        if (ahora.uuid, ahora.generacion, ahora.dueno) == (p.uuid, p.generacion, p.dueno) {
            let _estado = portal.estado()?; // que no se cruce con una restauración
            guardar(&portal.datos, &p.id, &foto)?;
        }
        Ok(())
    });
    if !matches!(hecho.await, Ok(Ok(()))) {
        eprintln!("No se ha podido guardar la imagen de un escritorio.");
    }
}
fn de_vuelta(portal: &PortalSolo, p: &Pedida, foto: Option<Vec<u8>>) -> Result<Respuesta, Error> {
    let cuenta = {
        let e = portal.estado()?;
        match portal.autorizar(&e.bd.0, &p.huella, segundos()?, Rol::Alumno, false, false)? {
            Ok((c, _)) => c,
            Err(r) => return Ok(r.unwrap_or_else(pendiente)),
        }
    };
    let r = directo::mirando(portal, &p.huella, &cuenta.persona, |c| {
        if let Some(no) = negada(c, &p.id, p.ver)? {
            return Ok(no.respuesta);
        }
        let igual = "SELECT 1 FROM escritorios WHERE id=? AND uuid=? AND generacion=? AND dueno=? AND estado='listo'";
        let igual =
            c.bd.prepare(igual)
                .map_err(Error::from)?
                .exists(params![p.id, p.uuid, p.generacion, p.dueno])
                .map_err(Error::from)?;
        let Some(foto) = foto.filter(|_| igual) else {
            return Ok(vacia());
        };
        if let Err(e) = guardar(&portal.datos, &p.id, &foto) {
            eprintln!("No se ha podido guardar la imagen de un escritorio: {e}");
        }
        Ok(imagen(foto, p.ver))
    });
    match r {
        Ok(r) => Ok(r),
        Err(recursos::Fallo::Interno(e)) => Err(e),
        Err(recursos::Fallo::Aviso(s, m)) => Ok(error(s, &m)),
        Err(recursos::Fallo::Hecho(c)) => Ok(c.respuesta),
    }
}
fn de_vuelta_asistente(
    portal: &PortalSolo,
    p: &Pedida,
    foto: Option<Vec<u8>>,
) -> Result<Respuesta, Error> {
    Ok(match portal.sigue_viendo(&p.huella, &p.id)? {
        Err(no) => no,
        Ok(dueno) => match foto.filter(|_| dueno == p.dueno) {
            Some(foto) => imagen(foto, p.ver),
            None => error(StatusCode::CONFLICT, "La pantalla no está disponible."),
        },
    })
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    miniatura(c, true)
}

fn cabecera(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    miniatura(c, false)
}

fn negada(c: &Contexto<'_>, id: &str, ver: bool) -> Result<Option<Cambio>, Error> {
    if !id_seguro(id) || !fichas_entradas::visible(c, id)? {
        return Ok(Some(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Ese escritorio no existe.",
        )));
    }
    escritorios::limite_examen(c, id, if ver { "ver" } else { "cambiar" })
}
fn imagen(foto: Vec<u8>, ver: bool) -> Respuesta {
    let largo = foto.len();
    let foto = if ver { foto } else { Vec::new() };
    let mut r = texto(StatusCode::OK, "image/jpeg", foto);
    r.headers_mut().insert(header::CONTENT_LENGTH, largo.into());
    archivos::cabeceras(&mut r, "no-store");
    r
}
fn vacia() -> Respuesta {
    let mut r = Response::new(
        Full::new(Bytes::new())
            .map_err(|e| match e {})
            .boxed_unsync(),
    );
    *r.status_mut() = StatusCode::NO_CONTENT;
    archivos::cabeceras(&mut r, "no-store");
    r
}

fn miniatura(c: &Contexto<'_>, ver: bool) -> Result<Cambio, Error> {
    let id = c.camino[1];
    if let Some(no) = negada(c, id, ver)? {
        return Ok(no);
    }
    let estado: String =
        c.bd.query_row("SELECT estado FROM escritorios WHERE id=?", [id], |r| {
            r.get(0)
        })?;
    let mut respuesta = vacia();
    if estado != "listo" {
        if let Some(foto) = guardada(c.bd, id) {
            respuesta = imagen(foto, ver);
        }
    } else {
        let p = Pedida {
            ver,
            ..Pedida::nueva(c.bd, id, c.huella)?
        };
        if c.motor.tarda_en(&p.uuid) {
            respuesta.extensions_mut().insert(p);
        }
    }
    Ok(Cambio {
        respuesta,
        registro: None,
    })
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use crate::motor::pruebas::{de_mentira, tres};

    fn pedida(uuid: &str, generacion: i64, asistente: bool) -> Pedida {
        Pedida {
            id: "e".into(),
            uuid: uuid.into(),
            generacion,
            dueno: 1,
            huella: String::new(),
            asistente,
            ver: true,
        }
    }
    #[test]
    fn una_foto_para_todos() -> Result<(), Error> {
        let t = tempfile::tempdir()?;
        let ruta = t.path().join("foto");
        std::fs::write(&ruta, b"P6 1 1 255\nabc")?;
        let estado = || tres(json!({"foto":ruta.to_str()}));
        let (f, m) = de_mentira(estado(), json!({}))?;
        let m = puente::Puente::Real(m);
        let c = Camara::default();
        let hilo = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()?;
        hilo.block_on(async {
            let veces = || f.diario("captura").len();
            // Quien la pide se va antes de tenerla: la aprovecha el siguiente.
            let una = pedida("a", 1, false);
            // Una sola consulta y se suelta: con un plazo, por corto que sea, a veces llegaba a tiempo.
            {
                let mut ido = std::pin::pin!(c.hacer(&m, &una));
                let primera = std::future::poll_fn(|cx| {
                    std::task::Poll::Ready(std::future::Future::poll(ido.as_mut(), cx).is_pending())
                });
                assert!(primera.await);
            }
            let (x, y) = tokio::join!(c.hacer(&m, &una), c.hacer(&m, &una));
            assert!(x.is_some_and(|b| b.starts_with(b"\xff\xd8")) && y.is_some());
            assert_eq!(veces(), 1);
            // Tras restaurar no vale la de antes. La del asistente es siempre nueva.
            assert!(c.hacer(&m, &pedida("a", 2, false)).await.is_some());
            for _ in 0..2 {
                assert!(c.hacer(&m, &pedida("a", 2, true)).await.is_some());
            }
            assert_eq!(veces(), 4);
            // Ni parada ni ajena. Lo que falla no se repite al momento.
            for uuid in ["nada", "c"] {
                assert!(c.hacer(&m, &pedida(uuid, 1, false)).await.is_none());
            }
            assert_eq!(veces(), 4);
            f.poner(estado(), json!({"captura":[{"mal":[42,"se ha parado"]}]}));
            std::fs::write(&ruta, b"no es una foto")?;
            for _ in 0..2 {
                assert!(c.hacer(&m, &pedida("b", 1, false)).await.is_none());
            }
            assert_eq!(veces(), 1);
            Ok::<_, Error>(())
        })
    }
    #[test]
    fn se_guarda_sin_salir_de_su_carpeta() -> Result<(), Error> {
        let t = tempfile::tempdir()?;
        let (datos, fuera) = (t.path().join("datos"), t.path().join("fuera"));
        std::fs::create_dir(&datos)?;
        std::fs::write(&fuera, b"intacto")?;
        let suya = datos.join("capturas/e.jpg");
        for foto in [&b"una"[..], b"dos"] {
            guardar(&datos, "e", foto)?;
            assert_eq!(std::fs::read(&suya)?, foto);
        }
        std::fs::remove_file(&suya)?;
        std::os::unix::fs::symlink(&fuera, &suya)?;
        std::os::unix::fs::symlink(&fuera, datos.join("capturas/e.jpg.nueva"))?;
        guardar(&datos, "e", b"tres")?;
        assert_eq!(std::fs::read(&suya)?, b"tres");
        assert_eq!(std::fs::read(&fuera)?, b"intacto");
        olvidar(&datos, "e");
        olvidar(&datos, "../../fuera");
        assert!(!suya.exists() && fuera.exists());
        // Con la carpeta cambiada por un enlace no se escribe.
        std::fs::remove_dir(datos.join("capturas"))?;
        std::os::unix::fs::symlink(t.path(), datos.join("capturas"))?;
        assert!(guardar(&datos, "e", b"x").is_err() && !t.path().join("e.jpg").exists());
        Ok(())
    }
}
