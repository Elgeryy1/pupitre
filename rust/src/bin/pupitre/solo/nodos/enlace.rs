//! Cómo se habla con un nodo: un `ssh` por orden, con tope de tiempo. Nunca con la base ni el estado del portal cogidos.
//! La dirección es `usuario@servidor` o `usuario@servidor:puerto`. Al compilar para desarrollo, `prueba:/carpeta` es un nodo simulado.
use super::Error;
use crate::nodo::ConPlazo;
use std::{
    fs,
    io::{self, Read, Write},
    os::{
        fd::OwnedFd,
        unix::{fs::PermissionsExt, net::UnixStream},
    },
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{
        Arc,
        atomic::{AtomicU64, Ordering},
    },
    thread,
    time::{Duration, Instant},
};

#[derive(Debug, PartialEq)]
pub(crate) enum Falla {
    /// No contesta o la conexión se ha cortado. No se sabe si la orden se ha cumplido.
    Sin(String),
    /// La clave del servidor no es la que se confirmó.
    Identidad,
    /// El nodo ha contestado que no.
    No(String),
}
impl std::fmt::Display for Falla {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Sin(t) | Self::No(t) => f.write_str(t),
            Self::Identidad => f.write_str("La clave del servidor ha cambiado."),
        }
    }
}
impl std::error::Error for Falla {}
impl Falla {
    /// El nodo no admite al principal: insistir no lo arregla y su SSH acaba bloqueando a quien insiste.
    pub fn de_clave(&self) -> bool {
        match self {
            Self::Identidad => true,
            Self::Sin(t) => {
                t.contains("Permission denied") || t.contains("Too many authentication failures")
            }
            Self::No(_) => false,
        }
    }
    /// Lo que se ve cuando ya ha empezado a bloquear.
    pub fn cortada(&self) -> bool {
        matches!(self, Self::Sin(t) if t.contains("Connection closed") || t.contains("Connection reset")
            || t.contains("Broken pipe") || t.contains("Not allowed at this time"))
    }
    /// Lo que se le dice a administración. SSH contesta en inglés y sin decir qué hacer: su texto va aparte.
    pub fn en_claro(&self) -> String {
        let t = self.to_string();
        let lleva = |que: &[&str]| que.iter().any(|q| t.contains(q));
        let claro = match self {
            Self::Sin(_) if lleva(&["Connection refused"]) => {
                "Rechaza la conexión. Comprueba que su SSH está en marcha y que el puerto es ese."
            }
            Self::Sin(_) if lleva(&["timed out", "not responding", "tarda demasiado"]) => {
                "No contesta. Comprueba que está encendido y conectado a la red."
            }
            Self::Sin(_) if lleva(&["Permission denied", "Too many authentication failures"]) => {
                "No admite la clave de Pupitre. Ponla en ese servidor (está en «Cómo preparar un servidor»; tras restaurar una copia puede ser nueva) y pulsa «Probar conexión»."
            }
            Self::Sin(_) if lleva(&["Could not resolve hostname"]) => {
                "No se encuentra ese nombre en la red. Revisa la dirección."
            }
            Self::Sin(_) if lleva(&["No route to host", "Network is unreachable"]) => {
                "No se puede llegar hasta él. Revisa la red y la dirección."
            }
            Self::Sin(_) if lleva(&["Connection closed", "Connection reset", "Broken pipe"]) => {
                "Ha cortado la conexión. Vuelve a probar dentro de un momento."
            }
            Self::Sin(_) if t == "Dirección no válida." => return t,
            Self::Sin(_) => "No se puede hablar con él. Mira el detalle.",
            Self::Identidad => "La identidad del servidor ha cambiado.",
            // Lo que dice el propio nodo ya viene en claro; lo de su consola, no.
            Self::No(_) if lleva(&["command not found", "No such file or directory"]) => {
                "Contesta, pero no está preparado como nodo. Repasa «Cómo preparar un servidor»."
            }
            Self::No(_) => return t,
        };
        claro.into()
    }
}

#[derive(Clone)]
pub(crate) struct Enlace {
    pub direccion: String,
    /// `datos/nodos`: la clave del principal y la de cada nodo.
    pub carpeta: PathBuf,
    pub id: i64,
    /// La línea de `known_hosts` confirmada. Vacía si aún no se ha confirmado.
    pub clave: String,
}

/// Usuario, servidor y puerto. Nada que `ssh` pueda tomar por una opción.
pub(crate) fn partes(direccion: &str) -> Option<(&str, u16)> {
    let (quien, puerto) = match direccion.rsplit_once(':') {
        Some((q, p)) => (q, p.parse().ok().filter(|p| *p > 0)?),
        None => (direccion, 22),
    };
    let (usuario, servidor) = quien.split_once('@')?;
    let bueno = |t: &str| {
        !t.is_empty()
            && !t.starts_with('-')
            && t.len() <= 128
            && t.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
    };
    (bueno(usuario) && bueno(servidor)).then_some((quien, puerto))
}
pub(crate) fn vale(direccion: &str) -> bool {
    if cfg!(debug_assertions)
        && let Some(c) = direccion.strip_prefix("prueba:")
    {
        return c.starts_with('/');
    }
    partes(direccion).is_some()
}

/// La clave con la que el principal entra en los nodos. Se crea la primera vez. Devuelve la parte pública.
pub(crate) fn clave_publica(carpeta: &Path) -> Result<String, Error> {
    let privada = carpeta.join("clave");
    if !privada.is_file() {
        fs::create_dir_all(carpeta)?;
        fs::set_permissions(carpeta, fs::Permissions::from_mode(0o700))?;
        let bien = Command::new("ssh-keygen")
            .args(["-q", "-t", "ed25519", "-N", "", "-C", "pupitre", "-f"])
            .arg(&privada)
            .stdin(Stdio::null())
            .status()?
            .success();
        if !bien {
            return Err("No se ha podido crear la clave para los nodos.".into());
        }
    }
    Ok(fs::read_to_string(carpeta.join("clave.pub"))?
        .trim()
        .to_owned())
}

impl Enlace {
    fn prueba(&self) -> Option<&str> {
        self.direccion
            .strip_prefix("prueba:")
            .filter(|_| cfg!(debug_assertions))
    }
    /// Donde queda la clave que presenta un nodo sin confirmar.
    fn visto(&self) -> PathBuf {
        self.carpeta.join(format!("{}.visto", self.id))
    }
    pub fn clave_vista(&self) -> String {
        fs::read_to_string(self.visto())
            .unwrap_or_default()
            .trim()
            .to_owned()
    }
    fn orden(&self, args: &[&str]) -> Result<Command, Falla> {
        let sin = |e: io::Error| Falla::Sin(e.to_string());
        if let Some(carpeta) = self.prueba() {
            let mut c = Command::new(std::env::current_exe().map_err(sin)?);
            c.arg("nodo")
                .args(args)
                .env("PUPITRE_NODO_PRUEBA", carpeta)
                .env_remove("SSH_ORIGINAL_COMMAND");
            return Ok(c);
        }
        let (quien, puerto) =
            partes(&self.direccion).ok_or_else(|| Falla::Sin("Dirección no válida.".into()))?;
        clave_publica(&self.carpeta).map_err(|e| Falla::Sin(e.to_string()))?;
        let conocidas = if self.clave.is_empty() {
            let v = self.visto();
            let _ = fs::remove_file(&v);
            v
        } else {
            let f = self.carpeta.join(format!("{}.conocida", self.id));
            let linea = format!("{}\n", self.clave);
            // Varias órdenes a la vez usan este archivo: entero siempre, o `ssh` creería que el nodo es otro.
            if fs::read_to_string(&f).ok().as_ref() != Some(&linea) {
                let nueva = f.with_extension(format!("{:08x}", rand::random::<u32>()));
                fs::write(&nueva, linea).map_err(sin)?;
                fs::rename(nueva, &f).map_err(sin)?;
            }
            f
        };
        let mut c = Command::new("ssh");
        for o in [
            "BatchMode=yes",
            "ConnectTimeout=5",
            "ServerAliveInterval=5",
            "ServerAliveCountMax=3",
            "IdentitiesOnly=yes",
            "ForwardAgent=no",
            "GlobalKnownHostsFile=/dev/null",
            if self.clave.is_empty() {
                "StrictHostKeyChecking=accept-new"
            } else {
                "StrictHostKeyChecking=yes"
            },
        ] {
            c.args(["-o", o]);
        }
        let mut opcion = std::ffi::OsString::from("UserKnownHostsFile=");
        opcion.push(&conocidas);
        c.arg("-o")
            .arg(opcion)
            .arg("-i")
            .arg(self.carpeta.join("clave"));
        c.args(["-T", "-p", &puerto.to_string(), "--", quien])
            .args(args);
        Ok(c)
    }

    /// Manda una orden y devuelve lo que contesta. `plazo` cuenta desde la última vez que se ha movido algo.
    pub fn pedir(
        &self,
        args: &[&str],
        entrada: Option<Box<dyn Read + Send>>,
        plazo: Duration,
        llevo: &Arc<AtomicU64>,
    ) -> Result<Vec<u8>, Falla> {
        let sin = |e: io::Error| Falla::Sin(e.to_string());
        let mut c = self.orden(args)?;
        c.stdin(if entrada.is_some() {
            Stdio::piped()
        } else {
            Stdio::null()
        })
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
        let mut hijo = c.spawn().map_err(sin)?;
        if let (Some(mut de), Some(mut a)) = (entrada, hijo.stdin.take()) {
            let llevo = llevo.clone();
            thread::spawn(move || {
                let mut b = vec![0; 1 << 18];
                // Si el otro lado corta, escribir falla y se acaba.
                while let Ok(n) = de.read(&mut b) {
                    if n == 0 || a.write_all(&b[..n]).is_err() {
                        break;
                    }
                    llevo.fetch_add(n as u64, Ordering::SeqCst);
                }
            });
        }
        let leer = |mut de: Box<dyn Read + Send>| {
            thread::spawn(move || {
                let mut todo = vec![];
                let _ = (&mut de).take(32 << 20).read_to_end(&mut todo);
                todo
            })
        };
        let salida = hijo.stdout.take().map(|s| leer(Box::new(s)));
        let errores = hijo.stderr.take().map(|s| leer(Box::new(s)));
        let fin = esperar(&mut hijo, plazo, llevo)?;
        let recoger = |h: Option<thread::JoinHandle<Vec<u8>>>| {
            h.and_then(|h| h.join().ok()).unwrap_or_default()
        };
        let (salida, errores) = (recoger(salida), recoger(errores));
        if fin.success() {
            return Ok(salida);
        }
        let texto = String::from_utf8_lossy(&errores);
        if texto.contains("Host key verification failed")
            || texto.contains("REMOTE HOST IDENTIFICATION HAS CHANGED")
        {
            return Err(Falla::Identidad);
        }
        let ultima = texto
            .lines()
            .map(str::trim)
            .rfind(|l| !l.is_empty())
            .unwrap_or("No contesta.")
            .chars()
            .take(200)
            .collect::<String>();
        Err(match fin.code() {
            Some(255) | None => Falla::Sin(ultima),
            _ => Falla::No(ultima),
        })
    }

    /// Lo que la orden vaya escribiendo, `tope` bytes como mucho. Si al acabar dice que no, se corta, se pasa, calla o manda
    /// a cuentagotas, la lectura falla: nunca parece entero.
    pub fn leer(&self, args: &[&str], tope: u64) -> Result<Lectura, Falla> {
        let mut c = self.orden(args)?;
        c.stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        Lectura::nueva(c, tope, PLAZO_LECTURA)
    }

    /// Una conexión que dura: lo que se escriba llega a la orden del nodo y al revés. Al cerrarla, acaba.
    pub fn tubo(&self, args: &[&str]) -> io::Result<OwnedFd> {
        let (mio, suyo) = UnixStream::pair()?;
        let mut c = self.orden(args).map_err(io::Error::other)?;
        let entra: OwnedFd = suyo.try_clone()?.into();
        let sale: OwnedFd = suyo.into();
        c.stdin(Stdio::from(entra))
            .stdout(Stdio::from(sale))
            .stderr(Stdio::null());
        let mut hijo = c.spawn()?;
        thread::spawn(move || {
            let _ = hijo.wait();
        });
        Ok(mio.into())
    }
}

/// En este rato de espera tienen que llegar al menos `AL_MENOS` bytes, o se da por parada.
const PLAZO_LECTURA: Duration = Duration::from_secs(120);
const AL_MENOS: u64 = 1 << 20;

pub(crate) struct Lectura {
    hijo: Child,
    sale: ConPlazo,
    /// Lo que aún puede llegar.
    queda: u64,
    plazo: Duration,
    /// Cuánto se ha esperado al otro lado, sin contar lo que tarde quien lee en guardarlo, y lo llegado en ese rato.
    esperado: Duration,
    llegado: u64,
}
impl Lectura {
    fn nueva(mut c: Command, tope: u64, plazo: Duration) -> Result<Self, Falla> {
        let mut hijo = c.spawn().map_err(|e| Falla::Sin(e.to_string()))?;
        let sale = hijo
            .stdout
            .take()
            .ok_or_else(|| Falla::Sin("Sin salida.".into()))?;
        Ok(Self {
            hijo,
            sale: ConPlazo::nuevo(sale, plazo),
            queda: tope,
            plazo,
            esperado: Duration::ZERO,
            llegado: 0,
        })
    }
}
impl Read for Lectura {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        if b.is_empty() {
            return Ok(0);
        }
        let desde = Instant::now();
        let n = self.sale.read(b)?;
        if n == 0 {
            // Que haya cerrado la salida no quiere decir que acabe.
            let fin = esperar(&mut self.hijo, self.plazo, &AtomicU64::new(0))
                .map_err(|_| io::Error::other("El servidor no acaba la lectura."))?;
            if !fin.success() {
                return Err(io::Error::other("El servidor ha cortado la lectura."));
            }
            return Ok(0);
        }
        self.queda = self
            .queda
            .checked_sub(n as u64)
            .ok_or_else(|| io::Error::other("El servidor manda más de lo que dijo."))?;
        self.esperado += desde.elapsed();
        self.llegado += n as u64;
        if self.llegado >= AL_MENOS {
            (self.esperado, self.llegado) = (Duration::ZERO, 0);
        } else if self.esperado > self.plazo {
            return Err(io::Error::other("El servidor manda a cuentagotas."));
        }
        Ok(n)
    }
}
impl Drop for Lectura {
    fn drop(&mut self) {
        let _ = self.hijo.kill();
        let _ = self.hijo.wait();
    }
}

fn esperar(
    hijo: &mut Child,
    plazo: Duration,
    llevo: &AtomicU64,
) -> Result<std::process::ExitStatus, Falla> {
    let (mut visto, mut desde) = (llevo.load(Ordering::SeqCst), Instant::now());
    let mut pausa = Duration::from_millis(2);
    loop {
        if let Some(fin) = hijo.try_wait().map_err(|e| Falla::Sin(e.to_string()))? {
            return Ok(fin);
        }
        let ahora = llevo.load(Ordering::SeqCst);
        if ahora != visto {
            (visto, desde) = (ahora, Instant::now());
        }
        if desde.elapsed() > plazo {
            let _ = hijo.kill();
            let _ = hijo.wait();
            return Err(Falla::Sin(
                "El servidor tarda demasiado en contestar.".into(),
            ));
        }
        thread::sleep(pausa);
        pausa = (pausa * 2).min(Duration::from_millis(50));
    }
}

#[test]
fn las_direcciones_no_pueden_ser_opciones() {
    assert_eq!(partes("pupitre@10.0.0.2"), Some(("pupitre@10.0.0.2", 22)));
    assert_eq!(partes("a@b:2222"), Some(("a@b", 2222)));
    for mala in [
        "10.0.0.2",
        "-oProxyCommand=x@b",
        "a@-b",
        "a b@c",
        "a@c:0",
        "a@c:x",
        "a@c;d",
        "@c",
        "",
    ] {
        assert_eq!(partes(mala), None, "{mala}");
    }
}

#[test]
fn una_lectura_de_un_nodo_no_se_pasa_ni_espera_sin_fin() {
    let leer = |guion: &str, tope: u64| {
        let mut c = Command::new("sh");
        c.args(["-c", guion])
            .stdin(Stdio::null())
            .stdout(Stdio::piped());
        let mut todo = vec![];
        let desde = Instant::now();
        let hecho = Lectura::nueva(c, tope, Duration::from_millis(400))
            .ok()
            .and_then(|mut l| l.read_to_end(&mut todo).ok());
        assert!(desde.elapsed() < Duration::from_secs(5), "{guion}");
        hecho.map(|_| todo)
    };
    assert_eq!(leer("printf 123456", 6), Some(b"123456".to_vec()));
    assert_eq!(leer("printf 123456; exit 1", 6), None);
    assert_eq!(leer("printf 1234567", 6), None);
    assert_eq!(leer("exec cat /dev/zero", 1 << 22), None);
    assert_eq!(leer("exec sleep 30", 6), None);
    assert_eq!(
        leer(
            "for i in $(seq 200); do printf x; sleep 0.05; done",
            1 << 30
        ),
        None
    );
    assert_eq!(leer("printf x; exec sleep 30 >&-", 6), None);
}

#[test]
fn lo_que_dice_ssh_se_cuenta_en_claro() {
    let sin = |t: &str| Falla::Sin(t.into()).en_claro();
    for (dicho, claro) in [
        (
            "ssh: connect to host nodo port 22: Connection refused",
            "Rechaza",
        ),
        (
            "ssh: connect to host nodo port 22: Connection timed out",
            "No contesta",
        ),
        ("Timeout, server nodo not responding.", "No contesta"),
        (
            "pupitre@nodo: Permission denied (publickey).",
            "No admite la clave",
        ),
        (
            "ssh: Could not resolve hostname nodo: Name or service not known",
            "No se encuentra",
        ),
        (
            "ssh: connect to host nodo port 22: No route to host",
            "No se puede llegar",
        ),
        ("Connection closed by nodo port 22", "Ha cortado"),
        ("kex_exchange_identification: otra cosa", "Mira el detalle"),
    ] {
        let visto = sin(dicho);
        assert!(visto.contains(claro), "{dicho}: {visto}");
    }
    assert_eq!(
        Falla::Identidad.en_claro(),
        "La identidad del servidor ha cambiado."
    );
    assert!(
        Falla::No("bash: line 1: pupitre: command not found".into())
            .en_claro()
            .contains("no está preparado")
    );
    assert_eq!(
        Falla::No("Orden no válida.".into()).en_claro(),
        "Orden no válida."
    );
}

/// Con el `ssh` de verdad, contra un puerto en el que no escucha nadie.
#[test]
fn el_ssh_de_verdad_rechazado_se_entiende() {
    let puerto = std::net::TcpListener::bind("127.0.0.1:0")
        .and_then(|l| l.local_addr())
        .unwrap()
        .port();
    let carpeta = std::env::temp_dir().join(format!("pupitre-ssh-{:08x}", rand::random::<u32>()));
    let enlace = Enlace {
        direccion: format!("nadie@127.0.0.1:{puerto}"),
        carpeta: carpeta.clone(),
        id: 1,
        clave: String::new(),
    };
    let falla = enlace
        .pedir(&["estado"], None, Duration::from_secs(20), &Arc::default())
        .unwrap_err();
    let _ = fs::remove_dir_all(carpeta);
    assert!(falla.to_string().contains("Connection refused"), "{falla}");
    assert!(falla.en_claro().contains("Rechaza"), "{falla}");
}
