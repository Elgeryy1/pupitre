//! Una conexión SSH por arranque del escritorio. La clave privada solo vive en memoria.
use crate::guiones;
use russh::{
    Disconnect, client,
    keys::{Algorithm, PrivateKey, PrivateKeyWithHashAlg, PublicKey, PublicKeyOrCertificate},
};
use std::{
    collections::{BTreeSet, HashMap, HashSet},
    io,
    os::unix::net::UnixStream,
    sync::Arc,
    time::Duration,
};
use tokio::{
    sync::Mutex,
    task::spawn_blocking,
    time::{Instant, sleep, timeout},
};

pub const PUERTO: u16 = 10022;
const OCIOSO: Duration = Duration::from_secs(600);
const PLAZO: Duration = Duration::from_secs(15);
const ARRANQUE: &str = include_str!("arranque.sh");
const ESCUCHAN: &str = "ss -Hltn | awk '{print $4}' | sort -u | head -80";
const SIN_AGENTE: &str = "El escritorio no contesta. Espera a que termine de arrancar. Si lo has instalado tú, necesita el paquete qemu-guest-agent.";
const FALLO: &str =
    "No se ha podido preparar la entrada en este escritorio. Reinícialo y vuelve a probar.";

#[derive(Debug, PartialEq)]
pub struct Problema(pub &'static str, pub u16);

#[derive(Clone, PartialEq)]
pub struct Escritorio {
    pub id: String,
    pub uuid: String,
    pub generacion: i64,
    pub encendido: Option<f64>,
    pub so: String,
}

// El motor mantiene el paso local hasta terminar la identificación, también si se cancela.
pub struct Paso {
    puerto: u16,
    quitar: Option<Box<dyn FnOnce() + Send>>,
    /// En vez de un puerto de 127.0.0.1, la conexión ya hecha: la de un escritorio de otro servidor.
    tubo: Option<UnixStream>,
}

impl Paso {
    pub fn nuevo(puerto: u16, quitar: impl FnOnce() + Send + 'static) -> Self {
        Self {
            puerto,
            quitar: Some(Box::new(quitar)),
            tubo: None,
        }
    }
    /// Sin puerto en ninguna parte: nadie más puede entrar por él. El tubo tiene que venir sin bloqueo.
    pub fn tubo(tubo: UnixStream) -> Self {
        Self {
            puerto: 0,
            quitar: None,
            tubo: Some(tubo),
        }
    }
    pub fn puerto(&self) -> u16 {
        self.puerto
    }
}

impl Drop for Paso {
    fn drop(&mut self) {
        if let Some(quitar) = self.quitar.take() {
            quitar();
        }
    }
}

pub trait Motor: Send + Sync + 'static {
    fn orden(
        &self,
        uuid: &str,
        programa: &str,
        args: &[String],
        entrada: &str,
        espera: u64,
    ) -> io::Result<Option<Vec<u8>>>;
    fn paso_local(
        &self,
        e: &Escritorio,
        puerto: u16,
    ) -> impl Future<Output = Result<Paso, Problema>> + Send;
}

fn ascii(s: &[u8]) -> String {
    s.iter()
        .map(|&b| if b.is_ascii() { b as char } else { '\u{fffd}' })
        .collect()
}

fn espacio(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

pub fn puertos(salida: &[u8]) -> Vec<u16> {
    let mut res = BTreeSet::new();
    for linea in ascii(salida).split(['\n', '\r', '\x0b', '\x0c', '\x1c', '\x1d', '\x1e']) {
        let Some((direccion, p)) = linea.trim_matches(espacio).rsplit_once(':') else {
            continue;
        };
        if !(1..=60).contains(&direccion.chars().count())
            || direccion.contains(espacio)
            || p.len() > 5
            || !p.bytes().all(|b| b.is_ascii_digit())
        {
            continue;
        }
        if let Ok(n) = p.parse::<u16>()
            && n != 0
            && n != PUERTO
        {
            res.insert(n);
        }
    }
    res.into_iter().take(60).collect()
}

fn respuesta(salida: &[u8]) -> Result<(String, PublicKey), Problema> {
    let texto = ascii(salida);
    let ultima = texto
        .trim_matches(espacio)
        .rsplit('\n')
        .next()
        .unwrap_or_default();
    let error = Problema(FALLO, 409);
    let Some((usuario, base)) = ultima
        .strip_prefix("ok ")
        .and_then(|s| s.split_once(" ssh-ed25519 "))
    else {
        return Err(Problema(
            match ultima {
                "falta" => {
                    "A este escritorio le falta el servidor SSH. Dentro de él, abre un terminal y escribe: sudo apt install openssh-server"
                }
                "nadie" => "Este escritorio no tiene ninguna cuenta de usuario con la que entrar.",
                "tarjeta" => "Para el escritorio y vuelve a iniciarlo para poder entrar así.",
                "direccion" => {
                    "El escritorio aún no tiene lista su red. Espera unos segundos y vuelve a probar."
                }
                _ => FALLO,
            },
            409,
        ));
    };
    if !matches!(usuario.as_bytes().first(), Some(b'a'..=b'z' | b'_'))
        || usuario.len() > 32
        || !usuario
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b"_.-".contains(&b))
        || !(40..=200).contains(&base.len())
        || !base
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"+/=".contains(&b))
    {
        return Err(error);
    }
    let clave = PublicKey::from_openssh(&format!("ssh-ed25519 {base}")).map_err(|_| error)?;
    Ok((usuario.to_owned(), clave))
}

pub struct Cliente(PublicKey);

impl client::Handler for Cliente {
    type Error = russh::Error;

    async fn check_server_key(
        &mut self,
        clave: &PublicKeyOrCertificate,
    ) -> Result<bool, Self::Error> {
        Ok(
            matches!(clave,PublicKeyOrCertificate::PublicKey{key,..} if key.key_data()==self.0.key_data()),
        )
    }
}

pub type Conexion = Arc<client::Handle<Cliente>>;
struct Viva {
    de: Escritorio,
    conexion: Conexion,
    usado: Instant,
}

impl Viva {
    async fn cerrar(self) {
        let _ = self
            .conexion
            .disconnect(Disconnect::ByApplication, "", "")
            .await;
    }
}

type Entrada = Arc<Mutex<Option<Viva>>>;
pub struct Tuneles<M> {
    motor: Arc<M>,
    entradas: Mutex<HashMap<String, Entrada>>,
}

impl<M: Motor> Tuneles<M> {
    pub fn nuevos(motor: Arc<M>) -> Self {
        Self {
            motor,
            entradas: Mutex::new(HashMap::new()),
        }
    }

    async fn orden(
        &self,
        e: &Escritorio,
        script: &str,
        args: &[String],
        espera: u64,
    ) -> Result<Vec<u8>, Problema> {
        let orden = ["-c", guiones::LEE, "pupitre"].map(str::to_owned);
        let entrada = guiones::por_la_entrada(script, args);
        for vez in 0..6 {
            let m = self.motor.clone();
            let uuid = e.uuid.clone();
            let (argumentos, entrada) = (orden.clone(), entrada.clone());
            let pide = move || m.orden(&uuid, "/bin/sh", &argumentos, &entrada, espera);
            match spawn_blocking(pide).await {
                Ok(Ok(Some(datos))) => return Ok(datos),
                Ok(Err(_)) if vez < 5 => sleep(Duration::from_secs(1)).await,
                _ => break,
            }
        }
        Err(Problema(SIN_AGENTE, 409))
    }

    pub async fn puertos(&self, e: &Escritorio) -> Result<Vec<u16>, Problema> {
        Ok(puertos(&self.orden(e, ESCUCHAN, &[], 8).await?))
    }

    async fn abrir(&self, e: &Escritorio) -> Result<Conexion, Problema> {
        let fallo = || Problema(FALLO, 409);
        let clave =
            PrivateKey::random(&mut rand::rng(), Algorithm::Ed25519).map_err(|_| fallo())?;
        let publica = clave.public_key().to_openssh().map_err(|_| fallo())?;
        let salida = self
            .orden(e, ARRANQUE, &[publica, PUERTO.to_string()], 25)
            .await?;
        let (usuario, servidor) = respuesta(&salida)?;
        let mut paso = self.motor.paso_local(e, PUERTO).await?;
        let mut config = client::Config::default();
        config.keepalive_interval = Some(Duration::from_secs(20));
        config.keepalive_max = 3;
        // Muchos trozos pequeños no deben parar la conexión entera: quien limita es la ventana de cada canal.
        config.channel_buffer_size = 4096;
        let config = Arc::new(config);
        let mut sesion = match paso.tubo.take() {
            Some(t) => {
                let t = tokio::net::UnixStream::from_std(t).map_err(|_| fallo())?;
                timeout(PLAZO, client::connect_stream(config, t, Cliente(servidor))).await
            }
            None => {
                let a = ("127.0.0.1", paso.puerto);
                timeout(PLAZO, client::connect(config, a, Cliente(servidor))).await
            }
        }
        .map_err(|_| fallo())?
        .map_err(|_| fallo())?;
        let autenticar = sesion
            .authenticate_publickey(usuario, PrivateKeyWithHashAlg::new(Arc::new(clave), None));
        if !timeout(PLAZO, autenticar)
            .await
            .map_err(|_| fallo())?
            .map_err(|_| fallo())?
            .success()
        {
            return Err(fallo());
        }
        Ok(Arc::new(sesion))
    }

    pub async fn conectar(&self, e: &Escritorio) -> Result<Conexion, Problema> {
        let entrada = self
            .entradas
            .lock()
            .await
            .entry(e.id.clone())
            .or_default()
            .clone();
        let mut actual = entrada.lock().await;
        if let Some(c) = actual.as_mut()
            && c.de.uuid == e.uuid
            && c.de.generacion == e.generacion
            && c.de.encendido == e.encendido
            && !c.conexion.is_closed()
        {
            c.usado = Instant::now();
            return Ok(c.conexion.clone());
        }
        if let Some(c) = actual.take() {
            c.cerrar().await;
        }
        if e.so.starts_with("win") {
            return Err(Problema(
                "Esto solo funciona con escritorios Linux. En Windows, usa el escritorio remoto.",
                409,
            ));
        }
        let conexion = self.abrir(e).await?;
        *actual = Some(Viva {
            de: e.clone(),
            conexion: conexion.clone(),
            usado: Instant::now(),
        });
        Ok(conexion)
    }

    pub async fn cerrar(&self, id: &str) {
        let entrada = self.entradas.lock().await.get(id).cloned();
        if let Some(entrada) = entrada
            && let Some(c) = entrada.lock().await.take()
        {
            c.cerrar().await;
        }
    }

    pub async fn olvidar(&self, id: &str) {
        let entrada = self.entradas.lock().await.remove(id);
        if let Some(entrada) = entrada
            && let Some(c) = entrada.lock().await.take()
        {
            c.cerrar().await;
        }
    }

    pub async fn vacios(&self) -> bool {
        self.entradas.lock().await.is_empty()
    }

    /// Cierra los de escritorios que ya no están como cuando se abrieron. El que se está abriendo se mira en la siguiente vuelta.
    pub async fn conservar(&self, vale: impl Fn(&Escritorio) -> bool) {
        let mut entradas = self.entradas.lock().await;
        let mut fuera = vec![];
        entradas.retain(|_, entrada| {
            let Ok(mut actual) = entrada.try_lock() else {
                return true;
            };
            if let Some(c) = actual.take_if(|c| c.conexion.is_closed() || !vale(&c.de)) {
                fuera.push(c);
            }
            let vacia = actual.is_none();
            drop(actual);
            !vacia || Arc::strong_count(entrada) > 1
        });
        drop(entradas);
        for c in fuera {
            c.cerrar().await;
        }
    }

    pub async fn repasar(&self, en_uso: &HashSet<String>) {
        let entradas = self.entradas.lock().await.clone();
        for (id, entrada) in entradas {
            let Ok(mut actual) = entrada.try_lock() else {
                continue;
            };
            if let Some(c) = actual.as_ref()
                && (c.conexion.is_closed() || (!en_uso.contains(&id) && c.usado.elapsed() > OCIOSO))
                && let Some(c) = actual.take()
            {
                c.cerrar().await;
            }
        }
    }
}

#[cfg(test)]
mod pruebas;
