//! Entrada HTTP de Pupitre.
mod archivos;
mod conexiones;
mod escritura;
mod motor;
mod paso_https;
mod proxy;
mod sesion;
pub mod solo;
mod tls_externo;
mod tls_propio;
mod xml;

use http_body_util::{BodyExt, Full, combinators::UnsyncBoxBody};
use hyper::{
    Request, Response, StatusCode,
    body::{Bytes, Incoming},
    header::HeaderValue,
    server::conn::http1,
    service::service_fn,
};
use hyper_util::rt::{TokioIo, TokioTimer};
use std::{convert::Infallible, env, net::SocketAddr, path::PathBuf, sync::Arc, time::Duration};
use tokio::net::TcpListener;
use tokio_util::sync::CancellationToken;

type Error = Box<dyn std::error::Error + Send + Sync>;
type Cuerpo = UnsyncBoxBody<Bytes, Error>;
type Respuesta = Response<Cuerpo>;
type Peticion = Request<Incoming>;

struct Portal {
    web: PathBuf,
    modo: Modo,
    tls: Option<Arc<tls_externo::TlsExterno>>,
}
enum Modo {
    Delante { python: u16, base: Option<PathBuf> },
    Solo(Arc<solo::PortalSolo>),
}
fn texto(estado: StatusCode, tipo: &'static str, t: impl Into<Bytes>) -> Respuesta {
    let mut res = Response::new(Full::new(t.into()).map_err(|e| match e {}).boxed_unsync());
    *res.status_mut() = estado;
    res.headers_mut()
        .insert("content-type", HeaderValue::from_static(tipo));
    res
}
fn error(estado: StatusCode, mensaje: &str) -> Respuesta {
    let mut r = texto(
        estado,
        "application/json; charset=utf-8",
        serde_json::json!({"error":mensaje}).to_string(),
    );
    archivos::cabeceras(&mut r, "no-store");
    r
}
fn respuesta_raiz(metodo: &hyper::Method, raiz: Option<&[u8]>) -> Respuesta {
    let mut res = if let Some(der) = raiz {
        let mut r = texto(
            StatusCode::OK,
            "application/x-x509-ca-cert",
            if *metodo == hyper::Method::HEAD {
                Vec::new()
            } else {
                der.to_vec()
            },
        );
        r.headers_mut().insert("content-length", der.len().into());
        r.headers_mut().insert(
            "content-disposition",
            HeaderValue::from_static("attachment; filename=\"pupitre-raiz.crt\""),
        );
        r
    } else {
        texto(
            StatusCode::NOT_FOUND,
            "text/plain; charset=utf-8",
            "404: Not Found",
        )
    };
    archivos::cabeceras(&mut res, "no-cache");
    res
}

async fn responder(r: Peticion, ip: SocketAddr, p: &Portal) -> Respuesta {
    if !proxy::valida(&r) {
        return error(StatusCode::BAD_REQUEST, "Petición no válida.");
    }
    if let Some(res) = archivos::servir(&r, &p.web).await {
        return res;
    }
    let raiz = p.tls.as_ref().and_then(|tls| tls.raiz());
    if r.uri().path() == "/raiz.crt"
        && matches!(*r.method(), hyper::Method::GET | hyper::Method::HEAD)
        && (p.tls.is_some() || matches!(&p.modo, Modo::Solo(_)))
    {
        return respuesta_raiz(r.method(), raiz.as_deref());
    }
    let (python, base) = match &p.modo {
        Modo::Solo(s) => return s.atender(r, ip.ip(), p.tls.is_some(), raiz.is_some()).await,
        Modo::Delante { python, base } => (*python, base),
    };
    if let Some(base) = base
        && let Some(res) = sesion::atender(&r, base).await
    {
        return res;
    }
    match proxy::pasar(r, ip.ip(), python, p.tls.is_some()).await {
        Ok(res) => res,
        Err(_) => error(
            StatusCode::BAD_GATEWAY,
            "El portal de Python no responde. Vuelve a intentarlo en unos segundos.",
        ),
    }
}

async fn atender(r: Peticion, ip: SocketAddr, p: &Portal) -> Result<Respuesta, Infallible> {
    use hyper::header;
    let mut res = responder(r, ip, p).await;
    if let Some(tls) = &p.tls {
        let h = res.headers_mut();
        if tls.hsts() {
            h.insert(
                header::STRICT_TRANSPORT_SECURITY,
                HeaderValue::from_static("max-age=2592000"),
            );
        }
        if matches!(&p.modo, Modo::Solo(_)) {
            let galletas: Vec<_> = h.get_all(header::SET_COOKIE).iter().cloned().collect();
            h.remove(header::SET_COOKIE);
            for mut valor in galletas {
                if let Ok(cookie) = valor.to_str()
                    && !cookie
                        .split(';')
                        .skip(1)
                        .any(|s| s.trim().eq_ignore_ascii_case("secure"))
                    && let Ok(segura) = format!("{cookie}; Secure").parse()
                {
                    valor = segura;
                }
                h.append(header::SET_COOKIE, valor);
            }
        }
    }
    Ok(res)
}

async fn servir(
    cliente: impl tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
    ip: SocketAddr,
    p: &Portal,
    cierre: &CancellationToken,
) {
    let servicio = service_fn(|r| atender(r, ip, p));
    let conexion = http1::Builder::new()
        .timer(TokioTimer::new())
        .header_read_timeout(conexiones::CABECERA)
        .serve_connection(TokioIo::new(cliente), servicio)
        .with_upgrades();
    tokio::pin!(conexion);
    tokio::select! {
        _ = conexion.as_mut() => return,
        () = cierre.cancelled() => conexion.as_mut().graceful_shutdown(),
    }
    let _ = conexion.await; // termina lo que estaba contestando
}

fn main() -> Result<(), Error> {
    let hilos = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let salida = hilos.block_on(principal());
    // Lo que siga a medias se retoma al arrancar. Al soltar el último, el portal cierra la base.
    hilos.shutdown_timeout(Duration::from_secs(3));
    salida
}

async fn principal() -> Result<(), Error> {
    if let Some(orden) = env::args().nth(1) {
        return match orden.as_str() {
            "xml" => xml::procesar(),
            "motor" => motor::consultar(env::args().skip(2).collect()),
            _ => Err("Orden no válida.".into()),
        };
    }
    let escucha = env::var("VDI_ESCUCHA").unwrap_or_else(|_| "127.0.0.1".into());
    let puerto = env::var("VDI_PUERTO")
        .unwrap_or_else(|_| "8088".into())
        .parse::<u16>()?;
    let web = env::var_os("PUPITRE_WEB")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../web"))
        .canonicalize()?;
    if !web.join("index.html").is_file() {
        return Err("No se encuentra la web de Pupitre.".into());
    }
    let base = env::var_os("VDI_DATOS")
        .filter(|p| !p.is_empty())
        .map(|p| PathBuf::from(p).join("portal.db"));
    let cargar_tls = || {
        let datos = base.as_deref().and_then(std::path::Path::parent);
        Ok::<_, Error>(tls_externo::cargar(datos, &escucha)?.map(Arc::new))
    };
    let (modo, tls) = match env::var_os("PUPITRE_MODO").as_deref().map(|s| s.to_str()) {
        None | Some(Some("delante")) => {
            let python = env::var("PUPITRE_PUERTO_PYTHON")
                .unwrap_or_else(|_| "8089".into())
                .parse()?;
            let tls = cargar_tls()?;
            (Modo::Delante { python, base }, tls)
        }
        Some(Some("solo")) => {
            if !escucha
                .parse::<std::net::IpAddr>()
                .is_ok_and(|ip| ip.is_loopback())
            {
                return Err("El modo solo requiere una dirección de bucle local.".into());
            }
            let ruta = base.as_ref().ok_or("Falta VDI_DATOS para el modo solo.")?;
            let portal = solo::PortalSolo::abrir(ruta, cargar_tls)?;
            let tls = portal.tls();
            (Modo::Solo(Arc::new(portal)), tls)
        }
        _ => return Err("PUPITRE_MODO debe ser delante o solo.".into()),
    };
    // Desde aquí, una orden de parar cierra bien aunque llegue a mitad del arranque.
    let parar = conexiones::parar()?;
    let plazas = Arc::new(conexiones::Plazas::preparar()?);
    let servidor = TcpListener::bind((escucha.as_str(), puerto)).await?;
    if let Modo::Delante { python, .. } = modo
        && (python == 0 || python == servidor.local_addr()?.port())
    {
        return Err("Elige otro puerto para Python.".into());
    }
    if let Modo::Solo(solo) = &modo {
        solo.vigilar_motor()?;
        solo.vigilar_conmutador();
        solo.vigilar_bajas();
        solo.vigilar_reloj();
        solo.vigilar_equipos();
        solo.vigilar_despliegues();
        solo.vigilar_aula();
        solo.vigilar_copias();
        solo.vigilar_reparto();
        solo.abrir_visores(&escucha)?;
        solo.vigilar_entradas();
        solo.abrir_entradas(&web).await;
    }
    if let Some(tls) = &tls {
        tls.vigilar();
    }
    let paso = if tls.is_some()
        && let Ok(puerto) = env::var("VDI_PUERTO_HTTP")
        && !puerto.is_empty()
    {
        Some(TcpListener::bind((escucha.as_str(), puerto.parse::<u16>()?)).await?)
    } else {
        None
    };
    let esquema = if tls.is_some() { "https" } else { "http" };
    let puerto = servidor.local_addr()?.port();
    println!("Pupitre en {esquema}://{}", servidor.local_addr()?);
    let portal = Arc::new(Portal { web, modo, tls });
    let cierre = CancellationToken::new();
    if let Some(paso) = paso {
        println!("Pupitre en http://{}", paso.local_addr()?);
        tokio::spawn(servir_paso(
            paso,
            portal.clone(),
            puerto,
            plazas.clone(),
            cierre.clone(),
        ));
    }
    tokio::spawn(servir_portal(
        servidor,
        portal,
        plazas.clone(),
        cierre.clone(),
    ));
    parar.await;
    cierre.cancel();
    plazas.vaciar(conexiones::DESPEDIDA).await;
    Ok(())
}

async fn servir_paso(
    servidor: TcpListener,
    portal: Arc<Portal>,
    puerto: u16,
    plazas: Arc<conexiones::Plazas>,
    cierre: CancellationToken,
) {
    while let Some((cliente, _, plaza)) = plazas.recibir(&servidor, &cierre).await {
        let (portal, cierre) = (portal.clone(), cierre.clone());
        tokio::spawn(async move {
            let _plaza = plaza;
            let Some(tls) = &portal.tls else { return };
            let servicio = service_fn(|r| async move {
                let (nombres, raiz) = tls.paso();
                Ok::<_, Infallible>(paso_https::responder(&r, &nombres, puerto, raiz.as_deref()))
            });
            let conexion = http1::Builder::new()
                .timer(TokioTimer::new())
                .header_read_timeout(conexiones::CABECERA)
                .serve_connection(TokioIo::new(cliente), servicio);
            tokio::select! {
                _ = conexion => (),
                () = cierre.cancelled() => (),
            }
        });
    }
}

async fn servir_portal(
    servidor: TcpListener,
    portal: Arc<Portal>,
    plazas: Arc<conexiones::Plazas>,
    cierre: CancellationToken,
) {
    while let Some((cliente, ip, plaza)) = plazas.recibir(&servidor, &cierre).await {
        let (p, cierre) = (portal.clone(), cierre.clone());
        tokio::spawn(async move {
            let _plaza = plaza;
            let Some(tls) = &p.tls else {
                return servir(cliente, ip, &p, &cierre).await;
            };
            let aceptador = tls.aceptador();
            let saludo = tokio::time::timeout(Duration::from_secs(15), aceptador.accept(cliente));
            let seguro = tokio::select! {
                x = saludo => x,
                () = cierre.cancelled() => return,
            };
            if let Ok(Ok(seguro)) = seguro {
                servir(seguro, ip, &p, &cierre).await;
            }
        });
    }
}
