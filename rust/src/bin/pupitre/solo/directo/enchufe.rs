//! El WebSocket del portal: apretón de manos, latido y cierre. Lo que envía el navegador no se usa.
use super::*;
use base64ct::{Base64, Encoding};
use futures_util::{SinkExt, StreamExt};
use hyper::upgrade::Upgraded;
use tokio::time::{Instant, timeout, timeout_at};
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
pub(super) fn clave(r: &Peticion) -> Option<String> {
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

pub(super) fn aceptar(clave: &str) -> Result<Respuesta, Error> {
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
    Ok(res)
}

pub(super) struct Enchufe {
    ws: WebSocketStream<TokioIo<Upgraded>>,
    oido: Instant,
    preguntado: bool,
    cierre: CloseCode,
}
impl Enchufe {
    pub async fn nuevo(cliente: Upgraded) -> Self {
        let ajustes = WebSocketConfig::default()
            .read_buffer_size(4096)
            .write_buffer_size(0)
            .max_message_size(Some(TOPE))
            .max_frame_size(Some(TOPE));
        Self {
            ws: WebSocketStream::from_raw_socket(
                TokioIo::new(cliente),
                Role::Server,
                Some(ajustes),
            )
            .await,
            oido: Instant::now(),
            preguntado: false,
            cierre: CloseCode::Normal,
        }
    }

    pub async fn enviar(&mut self, m: Message) -> Result<(), Error> {
        Ok(timeout(ENVIO, self.ws.send(m)).await??)
    }

    /// Vuelve cuando el navegador se va, calla demasiado o manda lo que no debe. Se puede cancelar y repetir.
    pub async fn oir(&mut self, solo_texto: bool) {
        loop {
            let plazo = self.oido
                + LATIDO
                + if self.preguntado {
                    RESPUESTA
                } else {
                    Duration::ZERO
                };
            match timeout_at(plazo, self.ws.next()).await {
                Ok(Some(Ok(Message::Binary(_)))) if solo_texto => return,
                Ok(None | Some(Ok(Message::Close(_)))) => return,
                Ok(Some(Ok(_))) => {
                    self.oido = Instant::now();
                    self.preguntado = false;
                }
                Ok(Some(Err(e))) => {
                    self.cierre = match e {
                        tungstenite::Error::Capacity(_) => CloseCode::Size,
                        _ => CloseCode::Protocol,
                    };
                    return;
                }
                Err(_) if self.preguntado => return,
                Err(_) => {
                    self.preguntado = true;
                    if self
                        .enviar(Message::Ping(Default::default()))
                        .await
                        .is_err()
                    {
                        return;
                    }
                }
            }
        }
    }

    pub async fn cerrar(mut self) {
        let marco = CloseFrame {
            code: self.cierre,
            reason: "".into(),
        };
        // Se espera un poco a que el navegador conteste, para no cortar lo que esté en camino.
        let _ = timeout(Duration::from_secs(3), async {
            self.ws.close(Some(marco)).await?;
            while let Some(Ok(_)) = self.ws.next().await {}
            Ok::<_, tungstenite::Error>(())
        })
        .await;
    }
}
