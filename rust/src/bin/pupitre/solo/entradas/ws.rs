//! El WebSocket de una web: dos conexiones distintas, unidas mensaje a mensaje. Ninguna cabecera cruza sin mirarla.
use super::*;
use directo::{aceptar, clave};
use futures_util::{
    SinkExt, StreamExt,
    stream::{SplitSink, SplitStream},
};
use hyper::{client::conn::http1, upgrade, upgrade::Upgraded};
use tokio::time::timeout;
use tokio_tungstenite::{
    WebSocketStream,
    tungstenite::{
        self, Message,
        protocol::{CloseFrame, Role, WebSocketConfig, frame::coding::CloseCode},
    },
};
use webs::Paso;

pub(super) type Ws = WebSocketStream<TokioIo<Upgraded>>;
pub(super) type Boca = tokio::sync::Mutex<SplitSink<Ws, Message>>;
const LATIDO: Duration = Duration::from_secs(25);
const RESPUESTA: Duration = Duration::from_millis(12_500);
/// Quien no recoge un mensaje en este tiempo ya no está.
pub(super) const ENVIO: Duration = Duration::from_secs(30);
/// aiohttp, con un tope de 4 MiB, corta ya al llegar a él.
const TOPE: usize = 4 * 1024 * 1024 - 1;

pub(super) async fn enchufe(u: Upgraded, papel: Role) -> Ws {
    let ajustes = WebSocketConfig::default()
        .read_buffer_size(16 * 1024)
        .write_buffer_size(0)
        .max_message_size(Some(TOPE))
        .max_frame_size(Some(TOPE));
    WebSocketStream::from_raw_socket(TokioIo::new(u), papel, Some(ajustes)).await
}

/// Los protocolos que ofrece el navegador, si son todos nombres válidos.
fn protocolos(r: &Peticion) -> Vec<String> {
    r.headers()
        .get_all(header::SEC_WEBSOCKET_PROTOCOL)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .map(|p| p.trim().to_owned())
        .filter(|p| !p.is_empty())
        .collect()
}

/// Nada si la web no contesta como un WebSocket.
pub(super) async fn unir(mut r: Peticion, mut paso: Paso) -> Res<Option<Respuesta>> {
    use base64ct::{Base64, Encoding};
    let mal = || Problema::nuevo(400, "Petición no válida.");
    let mut res = aceptar(&clave(&r).ok_or_else(mal)?, None)?;
    let ofrece = protocolos(&r);
    let Ok((mut manda, conexion)) = http1::handshake(paso.canal).await else {
        return Ok(None);
    };
    let tarea = tokio::spawn(async { _ = conexion.with_upgrades().await });
    paso.guarda.vigilar(tarea.abort_handle());
    let mut azar = [0u8; 16];
    ring::rand::SecureRandom::fill(&ring::rand::SystemRandom::new(), &mut azar)
        .map_err(|_| Problema::nuevo(500, FALLO))?;
    let mia = Base64::encode_string(&azar);
    let mut pide = Request::new(http_body_util::Empty::<Bytes>::new());
    *pide.uri_mut() = paso.camino.parse().map_err(|_| mal())?;
    let h = pide.headers_mut();
    *h = paso.ida;
    h.remove(header::CONTENT_LENGTH);
    let mut poner = |k, v: &str| v.parse().map(|v: HeaderValue| h.insert(k, v)).is_ok();
    let vale = poner(header::CONNECTION, "Upgrade")
        && poner(header::UPGRADE, "websocket")
        && poner(header::SEC_WEBSOCKET_VERSION, "13")
        && poner(header::SEC_WEBSOCKET_KEY, &mia)
        && (ofrece.is_empty() || poner(header::SEC_WEBSOCKET_PROTOCOL, &ofrece.join(",")));
    if !vale {
        return Err(mal());
    }
    let Ok(mut x) = manda.send_request(pide).await else {
        return Ok(None);
    };
    let h = x.headers();
    let cab = |k| h.get(k).and_then(|v: &HeaderValue| v.to_str().ok());
    let junto = format!("{mia}258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
    let junto = ring::digest::digest(&ring::digest::SHA1_FOR_LEGACY_USE_ONLY, junto.as_bytes());
    let elige = cab(header::SEC_WEBSOCKET_PROTOCOL).map(str::to_owned);
    if x.status() != StatusCode::SWITCHING_PROTOCOLS
        || !cab(header::UPGRADE).is_some_and(|v| v.eq_ignore_ascii_case("websocket"))
        || cab(header::SEC_WEBSOCKET_ACCEPT) != Some(&Base64::encode_string(junto.as_ref()))
        || h.contains_key(header::SEC_WEBSOCKET_EXTENSIONS)
        || elige.as_ref().is_some_and(|p| !ofrece.contains(p))
    {
        return Ok(None);
    }
    if let Some(p) = elige {
        let p = p.parse().map_err(|_| mal())?;
        res.headers_mut().insert(header::SEC_WEBSOCKET_PROTOCOL, p);
    }
    let (cliente, maquina) = (upgrade::on(&mut r), upgrade::on(&mut x));
    let guarda = paso.guarda;
    tokio::spawn(async move {
        let _manda = manda;
        let viva = guarda.viva().clone();
        let vida = async {
            let Ok(Ok((c, m))) = timeout(ENVIO, async { tokio::try_join!(cliente, maquina) }).await
            else {
                return;
            };
            hablar(
                enchufe(c, Role::Server).await,
                enchufe(m, Role::Client).await,
            )
            .await;
        };
        tokio::select! {
            () = viva.fin.cancelled() => (), // se ha retirado el permiso: se corta sin despedida
            () = vida => (),
        }
        drop(guarda);
    });
    Ok(Some(res))
}

pub(super) async fn enviar(a: &Boca, m: Message) -> bool {
    let envia = async { a.lock().await.send(m).await.is_ok() };
    timeout(ENVIO, envia).await.unwrap_or(false)
}

/// El siguiente mensaje con datos, o con qué código hay que cerrar. Si calla, se le pregunta si sigue ahí.
pub(super) async fn siguiente(de: &mut SplitStream<Ws>, suya: &Boca) -> Result<Message, CloseCode> {
    let mut preguntado = false;
    loop {
        let plazo = if preguntado { RESPUESTA } else { LATIDO };
        match timeout(plazo, de.next()).await {
            Err(_) if preguntado => return Err(CloseCode::Normal),
            Err(_) => {
                preguntado = true;
                if !enviar(suya, Message::Ping(Bytes::new())).await {
                    return Err(CloseCode::Normal);
                }
            }
            Ok(Some(Ok(m @ (Message::Text(_) | Message::Binary(_))))) => return Ok(m),
            Ok(Some(Ok(Message::Close(f)))) => {
                return Err(match f.map(|f| f.code) {
                    Some(c)
                        if matches!(
                            u16::from(c),
                            1000 | 1001 | 1003 | 1007..=1009 | 1011 | 3000..5000
                        ) =>
                    {
                        c
                    }
                    _ => CloseCode::Normal,
                });
            }
            Ok(Some(Ok(_))) => preguntado = false,
            Ok(Some(Err(tungstenite::Error::Capacity(_)))) => return Err(CloseCode::Size),
            Ok(Some(Err(tungstenite::Error::Utf8(_)))) => return Err(CloseCode::Invalid),
            Ok(None | Some(Err(_))) => return Err(CloseCode::Normal),
        }
    }
}

async fn pasar(de: &mut SplitStream<Ws>, suya: &Boca, otra: &Boca) -> CloseCode {
    loop {
        match siguiente(de, suya).await {
            Ok(m) => {
                if !enviar(otra, m).await {
                    return CloseCode::Normal;
                }
            }
            Err(c) => return c,
        }
    }
}

/// Se despide y espera un poco a que conteste, para no cortar lo que esté en camino.
pub(super) async fn despedir(a: Boca, mut de: SplitStream<Ws>, code: CloseCode) {
    let _ = timeout(Duration::from_secs(2), async {
        let reason = "".into();
        enviar(&a, Message::Close(Some(CloseFrame { code, reason }))).await;
        while let Some(Ok(_)) = de.next().await {}
    })
    .await;
}

async fn hablar(cliente: Ws, maquina: Ws) {
    let ((ca, mut cde), (ma, mut mde)) = (cliente.split(), maquina.split());
    let (ca, ma) = (Boca::new(ca), Boca::new(ma));
    let codigo = tokio::select! {
        c = pasar(&mut cde, &ca, &ma) => c,
        c = pasar(&mut mde, &ma, &ca) => c,
    };
    tokio::join!(despedir(ca, cde, codigo), despedir(ma, mde, codigo));
}
