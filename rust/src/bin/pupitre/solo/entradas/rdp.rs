//! Escritorio remoto dentro del navegador. El protocolo lo habla IronRDP en la página; aquí se le lleva hasta el puerto 3389 de su
//! escritorio. El TLS lo abre el portal y le da el certificado de la máquina: la contraseña va cifrada para ella y aquí ni se lee.
use super::*;
use cleanpath::{elegida, fallo, negocia, peticion, respuesta};
use directo::{aceptar, clave};
use estancia::Estancia;
use futures_util::StreamExt;
use hyper::upgrade;
use permisos::{Que, Viva, con, contexto, de_sesion, exigir_rdp};
use pupitre::tunel::{Motor as _, Paso};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpStream,
    time::timeout,
};
use tokio_rustls::{
    TlsConnector,
    client::TlsStream,
    rustls::{
        self, ClientConfig, DigitallySignedStruct, SignatureScheme,
        client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier},
        crypto::{CryptoProvider, verify_tls12_signature, verify_tls13_signature},
        pki_types::{CertificateDer, ServerName, UnixTime},
    },
};
use tokio_tungstenite::tungstenite::{
    Message,
    protocol::{Role, frame::coding::CloseCode},
};

const DURA: Duration = Duration::from_secs(60);
const PLAZO: Duration = Duration::from_secs(6);
pub(super) const NO_RESPONDE: &str = "El escritorio remoto no responde. Actívalo dentro del escritorio: en Windows, «Escritorio remoto»; en Linux, el paquete xrdp.";
pub(super) const NO_CIFRA: &str = "El escritorio remoto de esa máquina no cifra la conexión, y así no se abre. En Linux, pon security_layer=tls en /etc/xrdp/xrdp.ini, comprueba que xrdp puede leer su certificado y reinícialo.";
/// Admite TLS y NLA.
pub(super) const PIDE: [u8; 8] = [1, 0, 8, 0, 3, 0, 0, 0];

static IRONRDP: OnceLock<PathBuf> = OnceLock::new();
pub(super) fn donde(web: &Path) {
    let _ = IRONRDP.set(web.join("ironrdp"));
}
/// El programa que habla el protocolo en la página lo deja el instalador.
pub(in crate::solo) fn instalado() -> Res<()> {
    if IRONRDP.get().is_some_and(|d| d.is_dir()) {
        return Ok(());
    }
    no(
        409,
        "Falta instalar el escritorio remoto del navegador. Ejecuta instalar.sh en el servidor.",
    )
}

/// Un WebSocket no puede llevar la señal de la sesión: la comprueba la petición que da el billete, y sin él no se abre.
pub(super) struct Billete {
    persona: i64,
    escritorio: String,
    vence: Instant,
}
impl Entradas {
    pub(super) fn dar_billete(&self, persona: i64, escritorio: &str) -> Result<String, Error> {
        let billete = ficha()?;
        let mut l = coger(&self.billetes);
        let ahora = Instant::now();
        l.retain(|_, b| b.vence > ahora);
        while l.values().filter(|b| b.persona == persona).count() > 4 {
            let suyos = l.iter().filter(|x| x.1.persona == persona);
            let Some(k) = suyos.min_by_key(|x| x.1.vence).map(|x| x.0.clone()) else {
                break;
            };
            l.remove(&k);
        }
        let nuevo = Billete {
            persona,
            escritorio: escritorio.to_owned(),
            vence: ahora + DURA,
        };
        l.insert(sesion::sha256(&billete), nuevo);
        Ok(billete)
    }
    /// Vale una vez, para esa persona y ese escritorio. Uno ajeno no se gasta: solo lo gasta quien lo pidió.
    fn gastar_billete(&self, billete: &str, persona: i64, escritorio: &str) -> bool {
        let mut l = coger(&self.billetes);
        let k = sesion::sha256(billete);
        if !l
            .get(&k)
            .is_some_and(|b| b.persona == persona && b.escritorio == escritorio)
        {
            return false;
        }
        l.remove(&k).is_some_and(|b| b.vence > Instant::now())
    }
}

/// Saluda al 3389 del escritorio. Devuelve la conexión, su primera respuesta y el paso, que hay que conservar hasta identificarse.
pub(super) async fn saludar(
    portal: &PortalSolo,
    m: &Maquina,
    pide: &[u8],
) -> Res<(TcpStream, Vec<u8>, Paso)> {
    let paso = portal.entradas.camino.paso_local(&m.tunel(), 3389).await?;
    let puerto = paso.puerto();
    let hablar = async {
        let mut s = timeout(PLAZO, TcpStream::connect(("127.0.0.1", puerto))).await??;
        s.set_nodelay(true)?;
        let n = pide.len() as u8;
        let saludo = [&[3, 0, 0, 11 + n, 6 + n, 0xE0, 0, 0, 0, 0, 0], pide].concat();
        s.write_all(&saludo).await?;
        let mut r = vec![0; 4];
        timeout(PLAZO, s.read_exact(&mut r)).await??;
        let largo = usize::from(u16::from_be_bytes([r[2], r[3]]));
        if r[0] != 3 || !(7..=1024).contains(&largo) {
            return Err(std::io::ErrorKind::InvalidData.into());
        }
        r.resize(largo, 0);
        timeout(PLAZO, s.read_exact(&mut r[4..])).await??;
        Ok::<_, std::io::Error>((s, r))
    };
    match hablar.await {
        Ok((s, r)) => Ok((s, r, paso)),
        Err(_) => no(409, NO_RESPONDE),
    }
}

/// El certificado de la máquina no lo firma nadie, y no hace falta: el camino hasta ella no sale de este equipo. Sí se comprueba que
/// quien lo enseña tiene su clave.
#[derive(Debug)]
struct Cualquiera(Arc<CryptoProvider>);
impl ServerCertVerifier for Cualquiera {
    fn verify_server_cert(
        &self,
        _: &CertificateDer<'_>,
        _: &[CertificateDer<'_>],
        _: &ServerName<'_>,
        _: &[u8],
        _: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        Ok(ServerCertVerified::assertion())
    }
    fn verify_tls12_signature(
        &self,
        m: &[u8],
        c: &CertificateDer<'_>,
        f: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls12_signature(m, c, f, &self.0.signature_verification_algorithms)
    }
    fn verify_tls13_signature(
        &self,
        m: &[u8],
        c: &CertificateDer<'_>,
        f: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        verify_tls13_signature(m, c, f, &self.0.signature_verification_algorithms)
    }
    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.0.signature_verification_algorithms.supported_schemes()
    }
}

async fn cifrar(s: TcpStream) -> Result<TlsStream<TcpStream>, Error> {
    let ring = Arc::new(crate::tls_externo::proveedor());
    let mut c = ClientConfig::builder_with_provider(ring.clone())
        .with_safe_default_protocol_versions()?
        .dangerous()
        .with_custom_certificate_verifier(Arc::new(Cualquiera(ring)))
        .with_no_client_auth();
    c.enable_sni = false;
    let nombre = ServerName::try_from("escritorio")?;
    let abre = TlsConnector::from(Arc::new(c)).connect(nombre, s);
    Ok(timeout(Duration::from_secs(10), abre).await??)
}

struct Llega {
    portal: Arc<PortalSolo>,
    huella: String,
    persona: i64,
    maquina: Maquina,
}

pub(in crate::solo) fn es_canal(m: &Method, camino: &[&str]) -> bool {
    m == Method::GET && matches!(camino, ["entradas", id, "rdp"] if !id.is_empty())
}

/// El WebSocket por el que habla la página.
pub(in crate::solo) async fn canal(
    portal: &Arc<PortalSolo>,
    mut r: Peticion,
    id: &str,
    seguro: bool,
) -> Respuesta {
    if !origen(&r, seguro) {
        return error(StatusCode::FORBIDDEN, "Origen no permitido.");
    }
    let Some(huella) = sesion::huella(r.headers()) else {
        return error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta.");
    };
    let (p, id) = (portal.clone(), id.to_owned());
    let mirado = tokio::task::spawn_blocking(move || -> Res<Llega> {
        let mut estado = p.estado()?;
        let (persona, maquina) = con(&mut estado, |bd, aula, _, ahora| {
            let persona = de_sesion(&p, bd, &huella, ahora)?;
            contexto(&p, bd, aula, &persona, &huella, ahora, |c| {
                aula::usar(c, &id, aula::Uso::Ver)?;
                instalado()?;
                let m = permisos::existe(c.bd, &id)?;
                exigir_rdp(c, &m, true)?;
                Ok((c.persona.id, m))
            })
        })?;
        drop(estado);
        Ok(Llega {
            portal: p,
            huella,
            persona,
            maquina,
        })
    })
    .await;
    let llega = match mirado {
        Ok(Ok(x)) => x,
        Ok(Err(p)) => return p.responder(),
        Err(_) => return averia(),
    };
    let Some(Ok(res)) = clave(&r).as_deref().map(|c| aceptar(c, None)) else {
        return error(StatusCode::BAD_REQUEST, "Petición no válida.");
    };
    let cliente = upgrade::on(&mut r);
    tokio::spawn(async move {
        let Ok(cliente) = cliente.await else { return };
        let (boca, mut oido) = ws::enchufe(cliente, Role::Server).await.split();
        let boca = ws::Boca::new(boca);
        if let Err(p) = conversar(llega, &boca, &mut oido).await {
            eprintln!("escritorio remoto en el navegador: {}", p.texto);
        }
        ws::despedir(boca, oido, CloseCode::Normal).await;
    });
    res
}

async fn conversar(
    x: Llega,
    boca: &ws::Boca,
    oido: &mut futures_util::stream::SplitStream<ws::Ws>,
) -> Res<()> {
    let primero = timeout(Duration::from_secs(15), ws::siguiente(oido, boca)).await;
    let Ok(Ok(Message::Binary(d))) = primero else {
        return Ok(());
    };
    let Some((pide, billete)) = peticion(&d) else {
        return no(400, "Petición no válida.");
    };
    if !x
        .portal
        .entradas
        .gastar_billete(&billete, x.persona, &x.maquina.id)
    {
        return no(403, "billete que no vale");
    }
    let abrir = async {
        let (s, x224, paso) = saludar(&x.portal, &x.maquina, negocia(pide)).await?;
        if !elegida(&x224).is_some_and(|n| n != 0) {
            return no(409, NO_CIFRA);
        }
        let s = cifrar(s)
            .await
            .map_err(|_| Problema::nuevo(409, NO_RESPONDE))?;
        drop(paso);
        Ok((s, x224))
    };
    let (s, x224) = match abrir.await {
        Ok(v) => v,
        Err(p) => {
            let m = Message::binary(fallo(cleanpath::NO_RESPONDE));
            ws::enviar(boca, m).await;
            return Err(p);
        }
    };
    let certificado = s.get_ref().1.peer_certificates().and_then(|l| l.first());
    let certificado = certificado
        .ok_or_else(|| Problema::nuevo(409, NO_RESPONDE))?
        .to_vec();
    // Ha pasado un rato desde que se miró: se vuelve a mirar y, en la misma transacción, se apunta que entra.
    let entra = tokio::task::spawn_blocking(move || -> Res<Estancia> {
        let mut estado = x.portal.estado()?;
        con(&mut estado, |bd, aula, _, ahora| {
            let persona = de_sesion(&x.portal, bd, &x.huella, ahora)?;
            contexto(&x.portal, bd, aula, &persona, &x.huella, ahora, |c| {
                aula::usar(c, &x.maquina.id, aula::Uso::Ver)?;
                let m = permisos::existe(c.bd, &x.maquina.id)?;
                if persona.id != x.persona || !m.misma(&x.maquina) {
                    return no(409, "Inicia antes el escritorio.");
                }
                exigir_rdp(c, &m, false)?;
                let que = Que::Rdp {
                    huella: x.huella.clone(),
                };
                let viva = Viva::nueva(que, persona.id, Some(m.clone()));
                let anuncio = "Abre con escritorio remoto en el navegador";
                let e = Estancia::entrar(&x.portal, c, &m, viva, anuncio)?;
                x.portal.entradas.apuntar(&e.viva);
                Ok(e)
            })
        })
    })
    .await??;
    if !ws::enviar(boca, Message::binary(respuesta(&x224, &certificado))).await {
        return Ok(());
    }
    let (mut lee, mut escribe) = tokio::io::split(s);
    let ida = async {
        while let Ok(m) = ws::siguiente(oido, boca).await {
            let Message::Binary(d) = m else { continue };
            // Si la máquina no recoge, tampoco se oye al navegador, y no se sabría si sigue ahí.
            let manda = async {
                escribe.write_all(&d).await?;
                escribe.flush().await
            };
            if !matches!(timeout(ws::ENVIO, manda).await, Ok(Ok(()))) {
                return;
            }
        }
    };
    let vuelta = async {
        let mut d = vec![0; 65536];
        while let Ok(n) = lee.read(&mut d).await {
            if n == 0 || !ws::enviar(boca, Message::binary(d[..n].to_vec())).await {
                return;
            }
        }
    };
    tokio::select! {
        () = entra.viva.fin.cancelled() => (),
        () = ida => (),
        () = vuelta => (),
    }
    Ok(())
}
