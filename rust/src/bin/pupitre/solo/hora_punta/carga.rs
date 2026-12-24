//! Las visitas y lo que se saca de ellas. Solo sabe hablar con un puerto de 127.0.0.1, que le da quien ya ha comprobado de quién es:
//! peticiones GET normales, una por conexión, con plazo, con el cuerpo leído hasta un tope y tirado, y sin seguir redirecciones.
use http_body_util::{BodyExt, Empty};
use hyper::{body::Bytes, client::conn::http1, header};
use hyper_util::rt::TokioIo;
use serde_json::{Value, json};
use std::{
    io,
    sync::{Arc, Mutex, MutexGuard, PoisonError},
};
use tokio::{
    io::{AsyncRead, AsyncWrite},
    net::TcpStream,
    time::{Duration, Instant, sleep, sleep_until, timeout},
};
use tokio_rustls::{
    TlsConnector,
    rustls::{
        ClientConfig, DigitallySignedStruct, SignatureScheme,
        client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier},
        crypto::{CryptoProvider, verify_tls12_signature, verify_tls13_signature},
        pki_types::{CertificateDer, ServerName, UnixTime},
    },
};

// Topes. Administración solo puede bajarlos: nada de lo que llegue de fuera los sube.
pub const MAX_VISITAS: u32 = 50;
pub const MAX_POR_SEGUNDO: u32 = 200;
pub const MAX_SEGUNDOS: u32 = 60;
pub const MIN_SEGUNDOS: u32 = 3;
pub const PUERTOS: [u16; 10] = [80, 443, 3000, 4200, 5000, 5173, 8000, 8080, 8443, 8888];
const PLAZO: Duration = Duration::from_secs(5);
const PAUSA: Duration = Duration::from_millis(250);
const CUERPO: usize = 64 << 10;
/// A partir de aquí, una respuesta es lenta.
const LENTA: u32 = 2000;
const LLENO: f64 = 90.;

/// Solo la ruta: ni servidor, ni puerto, ni nada que pueda cambiar adónde va la petición.
pub fn ruta_valida(r: &str) -> bool {
    r.len() <= 100
        && r.starts_with('/')
        && !r.starts_with("//")
        && r.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"/._~-?=&".contains(&b))
}
pub fn cifrado(puerto: u16) -> bool {
    matches!(puerto, 443 | 8443)
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Plan {
    pub visitas: u32,
    pub por_segundo: u32,
    pub segundos: u32,
}
impl Plan {
    /// Cuántas visitas a la vez tocan: suben poco a poco y el último quinto se quedan arriba.
    pub fn a_la_vez(&self, pasado: f64) -> u32 {
        let subida = f64::from(self.segundos) * 0.8;
        ((pasado / subida * f64::from(self.visitas)) as u32 + 1).min(self.visitas)
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Como {
    Bien,
    Redirige,
    Cliente(u16),
    Servidor(u16),
    /// No se ha podido conectar o ha cortado sin contestar.
    Cerrada,
    Tarde,
    /// El paso ya no existe: la máquina no está.
    SinPaso,
}
impl Como {
    fn falla(self) -> bool {
        !matches!(self, Self::Bien | Self::Redirige)
    }
}

/// Acepta cualquier certificado, porque las webs de prácticas lo llevan propio. Solo para este destino; la firma sí se comprueba.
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
    ) -> Result<ServerCertVerified, tokio_rustls::rustls::Error> {
        Ok(ServerCertVerified::assertion())
    }
    fn verify_tls12_signature(
        &self,
        m: &[u8],
        c: &CertificateDer<'_>,
        f: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, tokio_rustls::rustls::Error> {
        verify_tls12_signature(m, c, f, &self.0.signature_verification_algorithms)
    }
    fn verify_tls13_signature(
        &self,
        m: &[u8],
        c: &CertificateDer<'_>,
        f: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, tokio_rustls::rustls::Error> {
        verify_tls13_signature(m, c, f, &self.0.signature_verification_algorithms)
    }
    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.0.signature_verification_algorithms.supported_schemes()
    }
}

#[derive(Clone)]
pub struct Destino {
    local: u16,
    puerto: u16,
    ruta: String,
    tls: Option<TlsConnector>,
}
impl Destino {
    pub fn nuevo(local: u16, puerto: u16, ruta: String) -> io::Result<Self> {
        let tls = if cifrado(puerto) {
            let p = pupitre::descarga::cifrado();
            let c = ClientConfig::builder_with_provider(p.clone())
                .with_safe_default_protocol_versions()
                .map_err(io::Error::other)?
                .dangerous()
                .with_custom_certificate_verifier(Arc::new(Cualquiera(p)))
                .with_no_client_auth();
            Some(TlsConnector::from(Arc::new(c)))
        } else {
            None
        };
        Ok(Self {
            local,
            puerto,
            ruta,
            tls,
        })
    }

    pub async fn visita(&self) -> Como {
        timeout(PLAZO, self.pedir()).await.unwrap_or(Como::Tarde)
    }
    async fn pedir(&self) -> Como {
        let s = match TcpStream::connect(("127.0.0.1", self.local)).await {
            Ok(s) => s,
            Err(e) if e.kind() == io::ErrorKind::ConnectionRefused => return Como::SinPaso,
            Err(_) => return Como::Cerrada,
        };
        let Some(tls) = &self.tls else {
            return self.por(s).await;
        };
        let Ok(nombre) = ServerName::try_from("localhost") else {
            return Como::Cerrada;
        };
        match tls.connect(nombre, s).await {
            Ok(s) => self.por(s).await,
            Err(_) => Como::Cerrada,
        }
    }
    /// La conexión se lleva aquí dentro, no en otra tarea: al soltar la visita se cierra.
    async fn por(&self, s: impl AsyncRead + AsyncWrite + Unpin) -> Como {
        let mut b = http1::Builder::new();
        b.max_buf_size(16 << 10);
        let Ok((mut envia, conexion)) = b.handshake::<_, Empty<Bytes>>(TokioIo::new(s)).await
        else {
            return Como::Cerrada;
        };
        let Ok(peticion) = hyper::Request::get(&self.ruta)
            .header(header::HOST, format!("localhost:{}", self.puerto))
            .header(header::USER_AGENT, "Pupitre-HoraPunta")
            .header(header::CONNECTION, "close")
            .body(Empty::new())
        else {
            return Como::Cerrada;
        };
        let respuesta = async {
            let Ok(mut r) = envia.send_request(peticion).await else {
                return Como::Cerrada;
            };
            let codigo = r.status().as_u16();
            let mut leido = 0;
            while leido <= CUERPO {
                match r.body_mut().frame().await {
                    Some(Ok(f)) => leido += f.data_ref().map_or(0, Bytes::len),
                    Some(Err(_)) => return Como::Cerrada,
                    None => break,
                }
            }
            match codigo {
                200..=299 => Como::Bien,
                300..=399 => Como::Redirige,
                400..=499 => Como::Cliente(codigo),
                _ => Como::Servidor(codigo),
            }
        };
        tokio::pin!(respuesta, conexion);
        tokio::select! {
            biased;
            c = &mut respuesta => c,
            _ = &mut conexion => respuesta.await,
        }
    }
}

/// Lo que ha pasado con las visitas lanzadas habiendo un mismo número a la vez.
#[derive(Clone, Default)]
struct Escalon {
    ms: Vec<u32>,
    fallos: usize,
    lentas: usize,
    cpu: Vec<f64>,
    ram: Vec<f64>,
}
impl Escalon {
    fn mal(&self) -> bool {
        let malas = self.fallos + self.lentas;
        malas * 20 > self.ms.len() && (malas > 1 || malas == self.ms.len())
    }
}
fn percentil(ms: &mut [u32], p: usize) -> Option<u32> {
    ms.sort_unstable();
    ms.get((ms.len() * p).div_ceil(100).saturating_sub(1))
        .copied()
}
fn media(v: &[f64]) -> Option<f64> {
    (!v.is_empty()).then(|| v.iter().sum::<f64>() / v.len() as f64)
}

/// Lo que se va apuntando. No crece con las visitas más que hasta el tope de ritmo por duración.
#[derive(Default)]
pub struct Cuenta {
    escalones: Vec<Escalon>,
    /// Lo del segundo en curso.
    ms: Vec<u32>,
    fallos: usize,
    pub serie: Vec<Value>,
    bien: usize,
    redirigidas: usize,
    cliente: usize,
    servidor: usize,
    cerradas: usize,
    tarde: usize,
    codigo: u16,
    pub sin_paso: bool,
    /// Visitas sin acabar: cuándo salieron y cuántas había entonces.
    volando: Vec<Option<(Instant, u32)>>,
}
impl Cuenta {
    fn escalon(&mut self, n: u32) -> &mut Escalon {
        let n = n as usize;
        if self.escalones.len() <= n {
            self.escalones.resize(n + 1, Escalon::default());
        }
        &mut self.escalones[n]
    }
    pub fn apuntar(&mut self, n: u32, ms: u32, como: Como) {
        match como {
            Como::Bien => self.bien += 1,
            Como::Redirige => self.redirigidas += 1,
            Como::Cliente(c) => {
                self.cliente += 1;
                self.codigo = c;
            }
            Como::Servidor(c) => {
                self.servidor += 1;
                self.codigo = c;
            }
            Como::Cerrada => self.cerradas += 1,
            Como::Tarde => self.tarde += 1,
            Como::SinPaso => {
                self.sin_paso = true;
                return;
            }
        }
        self.ms.push(ms);
        self.fallos += usize::from(como.falla());
        let e = self.escalon(n);
        e.ms.push(ms);
        if como.falla() {
            e.fallos += 1;
        } else if ms > LENTA {
            e.lentas += 1;
        }
    }
    /// Cierra un segundo de la gráfica.
    pub fn segundo(&mut self, t: u32, n: u32, cpu: Option<f64>, ram: Option<f64>) {
        let mut ms = std::mem::take(&mut self.ms);
        let uno = |x: f64| (x * 10.).round() / 10.;
        self.serie.push(json!({"t":t,"a_la_vez":n,"contestadas":ms.len()-self.fallos.min(ms.len()),"errores":self.fallos,
            "mitad":percentil(&mut ms, 50),"casi_todas":percentil(&mut ms, 95),"cpu":cpu.map(uno),"ram":ram.map(uno)}));
        self.fallos = 0;
        let e = self.escalon(n);
        e.cpu.extend(cpu);
        e.ram.extend(ram);
    }
    /// Al terminar por su tiempo, lo que lleva ya demasiado sin contestar cuenta como lento.
    pub fn sin_acabar(&mut self) {
        for (desde, n) in std::mem::take(&mut self.volando).into_iter().flatten() {
            let ms = desde.elapsed().as_millis() as u32;
            if ms > LENTA {
                self.apuntar(n, ms, Como::Tarde);
            }
        }
    }
    pub fn totales(&self) -> Value {
        json!({"bien":self.bien,"redirigidas":self.redirigidas,"error_peticion":self.cliente,"error_web":self.servidor,
            "cortadas":self.cerradas,"tarde":self.tarde})
    }

    /// Cuántas a la vez aguanta, si se sabe, y la frase. La causa solo se dice si los datos la sostienen.
    /// `entera`: ha llegado hasta el final sin que nada la recorte.
    pub fn resumen(&self, puerto: u16, servidor_cargado: bool) -> (Option<u32>, String) {
        let total = self.bien
            + self.redirigidas
            + self.cliente
            + self.servidor
            + self.cerradas
            + self.tarde;
        if total == 0 {
            return (None, "No ha dado tiempo a ninguna visita.".into());
        }
        if self.bien + self.redirigidas == 0 {
            let que = if self.cliente > 0 {
                format!(
                    "La web ha contestado siempre con el código {}. Comprueba que la ruta que has puesto existe.",
                    self.codigo
                )
            } else if self.servidor > 0 {
                format!(
                    "La web ha contestado siempre con un error suyo (código {}). Mira su registro dentro del escritorio.",
                    self.codigo
                )
            } else {
                format!(
                    "La web no ha contestado ninguna visita. Mira dentro del escritorio: que el servicio esté en marcha, que escuche en el puerto {puerto} \
                     en todas las direcciones (0.0.0.0, no solo 127.0.0.1) y que el cortafuegos deje pasar ese puerto."
                )
            };
            return (Some(0), que);
        }
        let medidos = self
            .escalones
            .iter()
            .enumerate()
            .filter(|(_, e)| !e.ms.is_empty())
            .collect::<Vec<_>>();
        // Un tropiezo suelto no cuenta: tiene que seguir mal en el escalón siguiente, si lo hay.
        let primero = (0..medidos.len())
            .find(|&i| medidos[i].1.mal() && medidos.get(i + 1).is_none_or(|x| x.1.mal()));
        let ultimo = medidos.last().map_or(0, |x| x.0);
        let mut frase;
        let aguanta;
        if let Some(i) = primero {
            let (n, e) = medidos[i];
            aguanta = i.checked_sub(1).map_or(0, |j| medidos[j].0 as u32);
            frase = if aguanta == 0 {
                format!("Va mal desde el principio: con {n} a la vez ya ")
            } else {
                format!("Aguanta bien hasta {aguanta} visitas a la vez. A partir de ahí ")
            };
            let resto = &medidos[i..];
            let suma = |f: fn(&Escalon) -> usize| resto.iter().map(|x| f(x.1)).sum::<usize>();
            let (fallos, lentas, visitas) =
                (suma(|e| e.fallos), suma(|e| e.lentas), suma(|e| e.ms.len()));
            if fallos >= lentas {
                frase += &format!(
                    "falla {} de cada 100 visitas",
                    (fallos * 100).div_ceil(visitas.max(1))
                );
            } else {
                let p = percentil(&mut e.ms.clone(), 95).unwrap_or(LENTA);
                frase += &format!(
                    "tarda más de 2 segundos (hasta {:.1} s)",
                    f64::from(p) / 1000.
                )
                .replace('.', ",");
            }
            let cerca = |f: fn(&Escalon) -> &Vec<f64>| {
                media(
                    &resto
                        .iter()
                        .take(3)
                        .flat_map(|x| f(x.1).iter().copied())
                        .collect::<Vec<_>>(),
                )
            };
            let (cpu, ram) = (cerca(|e| &e.cpu), cerca(|e| &e.ram));
            if servidor_cargado {
                frase += ". El servidor iba cargado, así que no se puede saber si la causa está en el escritorio.";
            } else if let Some(c) = cpu.filter(|c| *c >= LLENO) {
                frase += &format!(" porque el procesador del escritorio está al {c:.0} %.");
            } else if let Some(r) = ram.filter(|r| *r >= LLENO) {
                frase += &format!(" porque la memoria del escritorio está al {r:.0} %.");
            } else if cpu.is_some() {
                frase += ". El procesador y la memoria del escritorio no estaban al límite: con estos datos no se puede saber la causa.";
            } else {
                frase += ". No hay datos del procesador del escritorio para saber la causa.";
            }
        } else {
            aguanta = ultimo as u32;
            let mut todas = medidos
                .iter()
                .flat_map(|x| x.1.ms.iter().copied())
                .collect::<Vec<_>>();
            let p = percentil(&mut todas, 95).unwrap_or(0);
            frase = format!(
                "Aguanta bien las {ultimo} visitas a la vez que se han llegado a probar: casi todas contestadas en menos de {p} ms."
            );
        }
        if self.redirigidas > self.bien {
            frase += " La mayoría eran redirecciones, que no se siguen: prueba con la ruta a la que llevan.";
        }
        (Some(aguanta), frase)
    }
}

pub fn coger(c: &Mutex<Cuenta>) -> MutexGuard<'_, Cuenta> {
    c.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Una visita que se repite. Dura hasta que se aborta.
pub async fn visitante(
    i: usize,
    destino: Destino,
    cuenta: Arc<Mutex<Cuenta>>,
    turno: Arc<Mutex<Instant>>,
    cada: Duration,
    a_la_vez: tokio::sync::watch::Receiver<u32>,
) {
    loop {
        // El ritmo de todos juntos tiene tope: cada salida tiene su hueco.
        let hueco = {
            let mut t = turno.lock().unwrap_or_else(PoisonError::into_inner);
            let hueco = (*t).max(Instant::now());
            *t = hueco + cada;
            hueco
        };
        sleep_until(hueco).await;
        let n = *a_la_vez.borrow();
        let desde = Instant::now();
        {
            let mut c = coger(&cuenta);
            if c.volando.len() <= i {
                c.volando.resize(i + 1, None);
            }
            c.volando[i] = Some((desde, n));
        }
        let como = destino.visita().await;
        {
            let mut c = coger(&cuenta);
            if let Some(x) = c.volando.get_mut(i) {
                *x = None;
            }
            c.apuntar(n, desde.elapsed().as_millis() as u32, como);
        }
        sleep(PAUSA).await;
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn solo_rutas() {
        for r in ["/", "/index.html", "/a/b?x=1&y=2", "/~ana/"] {
            assert!(ruta_valida(r), "{r}");
        }
        let larga = format!("/{}", "a".repeat(100));
        for r in [
            "",
            "a",
            "//otra.example/",
            "http://x/",
            "/a b",
            "/a\r\nHost: x",
            "/%2e",
            "/#",
            "/@x",
            "/a:1",
            larga.as_str(),
        ] {
            assert!(!ruta_valida(r), "{r}");
        }
    }

    #[test]
    fn suben_poco_a_poco_hasta_el_tope() {
        let p = Plan {
            visitas: 50,
            por_segundo: 200,
            segundos: 60,
        };
        assert_eq!(
            (
                p.a_la_vez(0.),
                p.a_la_vez(24.),
                p.a_la_vez(48.),
                p.a_la_vez(59.)
            ),
            (1, 26, 50, 50)
        );
    }

    fn cuenta(f: impl Fn(u32) -> (u32, Como), cpu: f64) -> Cuenta {
        let mut c = Cuenta::default();
        for n in 1..=10 {
            for _ in 0..20 {
                let (ms, como) = f(n);
                c.apuntar(n, ms, como);
            }
            c.segundo(n - 1, n, Some(cpu), Some(30.));
        }
        c
    }

    #[test]
    fn la_causa_solo_si_los_datos_la_sostienen() {
        let lenta = |n| (if n > 6 { 2500 } else { 20 }, Como::Bien);
        let (n, t) = cuenta(lenta, 100.).resumen(8000, false);
        assert_eq!(n, Some(6));
        assert!(
            t.contains("hasta 6 visitas")
                && t.contains("2,5 s")
                && t.contains("procesador del escritorio está al 100 %"),
            "{t}"
        );
        let (_, t) = cuenta(lenta, 40.).resumen(8000, false);
        assert!(t.contains("no se puede saber la causa"), "{t}");
        let (_, t) = cuenta(lenta, 100.).resumen(8000, true);
        assert!(
            t.contains("El servidor iba cargado") && !t.contains("porque el procesador"),
            "{t}"
        );
        let (n, t) = cuenta(|_| (10, Como::Bien), 10.).resumen(8000, false);
        assert!(n == Some(10) && t.contains("las 10 visitas"), "{t}");
        let (n, t) = cuenta(|_| (10, Como::Cerrada), 0.).resumen(8080, false);
        assert!(
            n == Some(0) && t.contains("8080") && t.contains("cortafuegos"),
            "{t}"
        );
        let (_, t) = cuenta(|_| (10, Como::Cliente(404)), 0.).resumen(80, false);
        assert!(t.contains("404"), "{t}");
    }
}
