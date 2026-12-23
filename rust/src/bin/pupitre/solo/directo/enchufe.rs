//! El WebSocket del portal: apretón de manos, latido y cierre.
use super::*;
use base64ct::{Base64, Encoding};
use futures_util::{
    SinkExt, StreamExt,
    stream::{SplitSink, SplitStream},
};
use hyper::upgrade::Upgraded;
use tokio::{
    io::AsyncReadExt,
    sync::Notify,
    time::{Instant, timeout, timeout_at},
};
use tokio_tungstenite::{
    WebSocketStream,
    tungstenite::{
        self, Message,
        protocol::{CloseFrame, Role, WebSocketConfig, frame::coding::CloseCode},
    },
};

const LATIDO: Duration = Duration::from_secs(20);
const RESPUESTA: Duration = Duration::from_secs(10);
/// Quien no recibe nada en este tiempo ya no está.
const ENVIO: Duration = Duration::from_secs(30);
/// aiohttp, con un tope de 1024, corta ya al llegar a él.
const TOPE: usize = 1023;

/// Lo que hay que responder a la clave del navegador, o nada si la petición no es de WebSocket.
pub(in crate::solo) fn clave(r: &Peticion) -> Option<String> {
    let h = r.headers();
    h.get(header::UPGRADE)?; // `proxy::valida` ya ha comprobado que pide un WebSocket
    let version = h.get(header::SEC_WEBSOCKET_VERSION)?.to_str().ok()?;
    let clave = h.get(header::SEC_WEBSOCKET_KEY)?.to_str().ok()?;
    if !matches!(version, "13" | "8" | "7") || Base64::decode_vec(clave).ok()?.len() != 16 {
        return None;
    }
    let junto = format!("{clave}258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
    let huella = ring::digest::digest(&ring::digest::SHA1_FOR_LEGACY_USE_ONLY, junto.as_bytes());
    Some(Base64::encode_string(huella.as_ref()))
}

/// `protocolo`: el que se elige de los que ofrece el navegador.
pub(in crate::solo) fn aceptar(
    clave: &str,
    protocolo: Option<&'static str>,
) -> Result<Respuesta, Error> {
    let mut res = texto(
        StatusCode::SWITCHING_PROTOCOLS,
        "application/octet-stream",
        "",
    );
    archivos::cabeceras(&mut res, "no-store");
    let h = res.headers_mut();
    h.remove(header::CONTENT_TYPE);
    h.insert(header::CONNECTION, HeaderValue::from_static("Upgrade"));
    h.insert(header::UPGRADE, HeaderValue::from_static("websocket"));
    h.insert(header::SEC_WEBSOCKET_ACCEPT, clave.parse()?);
    if let Some(p) = protocolo {
        h.insert(header::SEC_WEBSOCKET_PROTOCOL, HeaderValue::from_static(p));
    }
    Ok(res)
}

type Ws = WebSocketStream<TokioIo<Upgraded>>;

/// Lo que se envía al navegador.
pub(super) struct Boca {
    ws: SplitSink<Ws, Message>,
    toca: Arc<Notify>,
}
impl Boca {
    pub async fn enviar(&mut self, m: Message) -> Result<(), Error> {
        Ok(timeout(ENVIO, self.ws.send(m)).await??)
    }
    /// Espera a que haya que preguntar si sigue ahí, y pregunta.
    pub async fn latir(&mut self) -> Result<(), Error> {
        self.toca.notified().await;
        self.enviar(Message::Ping(Default::default())).await
    }
}

/// Lo que llega del navegador.
pub(super) struct Oreja {
    ws: SplitStream<Ws>,
    toca: Arc<Notify>,
    oido: Instant,
    preguntado: bool,
    cierre: CloseCode,
}
impl Oreja {
    /// Lo siguiente que llega. Nada cuando el navegador se va, calla demasiado o se pasa de tamaño. Se puede cancelar y repetir.
    pub async fn oir(&mut self) -> Option<Message> {
        loop {
            let plazo = self.oido
                + LATIDO
                + if self.preguntado {
                    RESPUESTA
                } else {
                    Duration::ZERO
                };
            match timeout_at(plazo, self.ws.next()).await {
                Ok(None | Some(Ok(Message::Close(_)))) => return None,
                Ok(Some(Ok(m))) => {
                    self.oido = Instant::now();
                    self.preguntado = false;
                    return Some(m);
                }
                Ok(Some(Err(e))) => {
                    self.cierre = match e {
                        tungstenite::Error::Capacity(_) => CloseCode::Size,
                        _ => CloseCode::Protocol,
                    };
                    return None;
                }
                Err(_) if self.preguntado => return None,
                Err(_) => {
                    self.preguntado = true;
                    self.toca.notify_one();
                }
            }
        }
    }

    pub async fn despedir(mut self, mut boca: Boca) {
        let marco = CloseFrame {
            code: self.cierre,
            reason: "".into(),
        };
        // Se espera un poco a que el navegador conteste, para no cortar lo que esté en camino.
        let _ = timeout(Duration::from_secs(3), async {
            // Falla si ha sido el navegador quien ha cerrado: falta mandarle la respuesta.
            let _ = boca.ws.send(Message::Close(Some(marco))).await;
            while let Some(Ok(_)) = self.ws.next().await {}
            // Si se ha dejado algo a medias, hay que leerlo: cerrar con datos pendientes corta la conexión y se pierde el motivo.
            if let Ok(mut ws) = self.ws.reunite(boca.ws) {
                let mut nada = [0; 8192];
                while matches!(ws.get_mut().read(&mut nada).await, Ok(n) if n > 0) {}
            }
        })
        .await;
    }
}

/// Para enviar y recibir a la vez.
pub(super) async fn partir(cliente: Upgraded, tope: usize) -> (Boca, Oreja) {
    let ajustes = WebSocketConfig::default()
        .read_buffer_size(4096)
        .write_buffer_size(0)
        .max_message_size(Some(tope))
        .max_frame_size(Some(tope));
    let (envia, recibe) =
        WebSocketStream::from_raw_socket(TokioIo::new(cliente), Role::Server, Some(ajustes))
            .await
            .split();
    let toca = Arc::new(Notify::new());
    let oreja = Oreja {
        ws: recibe,
        toca: toca.clone(),
        oido: Instant::now(),
        preguntado: false,
        cierre: CloseCode::Normal,
    };
    (Boca { ws: envia, toca }, oreja)
}

/// Un WebSocket que casi solo habla: lo que envía el navegador no se usa.
pub(super) struct Enchufe {
    boca: Boca,
    oreja: Oreja,
}
impl Enchufe {
    pub async fn nuevo(cliente: Upgraded) -> Self {
        let (boca, oreja) = partir(cliente, TOPE).await;
        Self { boca, oreja }
    }

    pub async fn enviar(&mut self, m: Message) -> Result<(), Error> {
        self.boca.enviar(m).await
    }

    /// Vuelve cuando el navegador se va, calla demasiado o manda lo que no debe. Se puede cancelar y repetir.
    pub async fn oir(&mut self, solo_texto: bool) {
        loop {
            tokio::select! {
                m = self.oreja.oir() => match m {
                    None => return,
                    Some(Message::Binary(_)) if solo_texto => return,
                    _ => (),
                },
                r = self.boca.latir() => if r.is_err() {
                    return;
                },
            }
        }
    }

    pub async fn cerrar(self) {
        self.oreja.despedir(self.boca).await;
    }
}
