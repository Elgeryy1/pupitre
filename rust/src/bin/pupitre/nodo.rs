//! `pupitre nodo <orden>`: lo único que el principal puede pedir a un nodo. Llega por SSH con la orden fija en `authorized_keys`,
//! así que las palabras vienen en `SSH_ORIGINAL_COMMAND`. Usa el libvirt de su máquina y no tiene web ni base. Ver docs/nodos.md.
use super::Error;
use crate::solo::motor::Contenido;
use crate::{
    motor::real::{ConBase, Kvm},
    solo::{
        almacenes::Almacenes,
        motor::{Disco, GIB, Motor, de_fabrica},
    },
};
use pupitre::tunel::{PUERTO, Paso};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    io::{self, Read, Write},
    net::TcpStream,
    os::{fd::OwnedFd, unix::net::UnixStream},
    path::PathBuf,
    sync::Arc,
    time::{Duration, Instant},
};
use xmltree::Element;

pub(crate) mod definicion;
#[cfg(debug_assertions)]
mod prueba;

pub(crate) const CARPETA: &str = "/var/lib/libvirt/images/vdi";
/// Las órdenes que se han ido añadiendo. El principal no pide ninguna que el nodo no diga aquí: con un programa anterior se
/// niega antes de tocar nada.
const PUEDE: &[&str] = &[
    "rehacer",
    "copiar",
    "suspender",
    "reanudar",
    "ficha",
    "leer",
    "foto",
    "entrada",
];

/// Lo que hay en la máquina del nodo.
trait Aqui {
    fn vivos(&self) -> Result<BTreeSet<String>, Error>;
    fn discos(&self) -> Result<BTreeMap<String, Disco>, Error>;
    /// Bytes del almacén: total y libre.
    fn espacio(&self) -> Result<(i64, i64), Error>;
    /// MiB: total y disponible.
    fn memoria(&self) -> Result<(i64, i64), Error>;
    fn leer(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error>;
    /// Lo que medirá el disco que se va a `recibir`, para reservar antes su sitio.
    fn prever(&mut self, _nombre: &str, _largo: u64) {}
    /// Guarda el disco entero o no deja nada.
    fn recibir(
        &mut self,
        nombre: &str,
        capacidad: i64,
        base: Option<&str>,
        datos: &mut dyn Read,
    ) -> Result<(), Error>;
    fn crear(&mut self, base: &str, nuevo: &str) -> Result<(), Error>;
    /// Aparta lo que un corte dejara a medias con ese nombre.
    fn sanear(&mut self, _nombre: &str) -> Result<(), Error> {
        Ok(())
    }
    /// Solo hace más grande un disco que no usa nadie.
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Result<(), Error>;
    /// Otro disco igual, con la misma base debajo. El de origen tiene que estar parado.
    fn copiar(&mut self, origen: &str, nuevo: &str) -> Result<(), Error>;
    fn borrar(&mut self, nombre: &str) -> Result<(), Error>;
    /// Para las copias de seguridad: qué es ese disco y cómo leerlo.
    fn contenido(&self, nombre: &str) -> Result<Option<Contenido>, Error>;
    /// Un disco suelto con lo que tiene ahora uno en marcha. Dice si se ha podido congelar su sistema de archivos.
    fn foto(&mut self, origen: &str, nuevo: &str) -> Result<bool, Error>;
    /// Guarda la memoria en el almacén y apaga la máquina.
    fn suspender(&mut self, uuid: &str, archivo: &str) -> Result<(), Error>;
    /// Lo que ocupa esa memoria. Nada: no está entera.
    fn memoria_guardada(&self, archivo: &str) -> Result<Option<i64>, Error>;
    /// Cambia con cada escritura en el disco.
    fn sello(&self, volumen: &str) -> Result<String, Error>;
    fn reanudar(&mut self, uuid: &str, archivo: &str, xml: &str) -> Result<(), Error>;
    fn encender(&mut self, uuid: &str, volumen: &str, xml: &str) -> Result<(), Error>;
    fn apagar(&mut self, uuid: &str) -> Result<(), Error>;
    fn forzar(&mut self, uuid: &str) -> Result<(), Error>;
    fn reiniciar(&mut self, uuid: &str, forzar: bool) -> Result<(), Error>;
    fn pantalla(&self, uuid: &str) -> Result<OwnedFd, Error>;
    /// Los discos con los que está en marcha esa máquina. Ninguno: apagada o no se sabe.
    fn discos_de(&self, uuid: &str) -> Result<Vec<String>, Error>;
    /// Un puerto de 127.0.0.1 de aquí que lleva al SSH del escritorio.
    fn entrada(&self, uuid: &str) -> Result<Paso, Error>;
    /// Lo cierra antes de que acabe la orden.
    fn soltar(&self, paso: Paso) {
        drop(paso);
    }
    fn agente(&self, uuid: &str, orden: &str, segundos: u64) -> Result<Vec<u8>, Error>;
    fn miniatura(&self, uuid: &str, lado: u32) -> Result<Option<Vec<u8>>, Error>;
}

struct Maquina(Kvm);
impl Aqui for Maquina {
    fn vivos(&self) -> Result<BTreeSet<String>, Error> {
        self.0.en_marcha()
    }
    fn discos(&self) -> Result<BTreeMap<String, Disco>, Error> {
        self.0.inventario()
    }
    fn espacio(&self) -> Result<(i64, i64), Error> {
        self.0.espacio()
    }
    fn memoria(&self) -> Result<(i64, i64), Error> {
        let s = std::fs::read_to_string("/proc/meminfo")?;
        let mib = |clave: &str| -> Result<i64, Error> {
            let kib = s
                .lines()
                .find_map(|l| l.strip_prefix(clave))
                .and_then(|l| l.split_whitespace().next())
                .ok_or("Falta la memoria de la máquina.")?;
            Ok(kib.parse::<i64>()? / 1024)
        };
        Ok((mib("MemTotal:")?, mib("MemAvailable:")?))
    }
    fn leer(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        self.0.leer_disco(nombre)
    }
    fn prever(&mut self, nombre: &str, largo: u64) {
        self.0.prever(nombre, largo);
    }
    fn recibir(
        &mut self,
        nombre: &str,
        capacidad: i64,
        base: Option<&str>,
        datos: &mut dyn Read,
    ) -> Result<(), Error> {
        self.0.recibir(nombre, datos, base)?;
        self.0.incorporar(nombre, capacidad, base)
    }
    fn crear(&mut self, base: &str, nuevo: &str) -> Result<(), Error> {
        self.0.disco_desde(base, nuevo)
    }
    fn sanear(&mut self, nombre: &str) -> Result<(), Error> {
        self.0.existe_disco(nombre).map(drop)
    }
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        self.0.ampliar(nombre, gib)
    }
    fn copiar(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        self.0.copiar_capa(origen, nuevo)
    }
    fn borrar(&mut self, nombre: &str) -> Result<(), Error> {
        if de_fabrica(nombre) {
            self.0.borrar_base(nombre)
        } else {
            self.0.borrar_disco(nombre)
        }
    }
    fn contenido(&self, nombre: &str) -> Result<Option<Contenido>, Error> {
        self.0.contenido(nombre)
    }
    fn foto(&mut self, origen: &str, nuevo: &str) -> Result<bool, Error> {
        self.0.copia_viva(origen, nuevo, &|| Ok(()))
    }
    fn suspender(&mut self, uuid: &str, archivo: &str) -> Result<(), Error> {
        self.0.suspender(uuid, archivo)
    }
    fn memoria_guardada(&self, archivo: &str) -> Result<Option<i64>, Error> {
        // Antes se refresca el almacén: si no, el archivo recién escrito no consta.
        let bytes = self.0.memoria(archivo).ok();
        Ok(match bytes {
            Some(b) if self.0.memoria_entera(archivo)? => Some(b),
            _ => None,
        })
    }
    fn sello(&self, volumen: &str) -> Result<String, Error> {
        Ok(self
            .0
            .contenido(volumen)?
            .map(|c| c.sello)
            .unwrap_or_default())
    }
    fn reanudar(&mut self, uuid: &str, archivo: &str, xml: &str) -> Result<(), Error> {
        let m = self.0.maquinas();
        m.recuperar(uuid, &m.ruta(archivo), &|| Ok(xml.to_owned()))
    }
    fn encender(&mut self, uuid: &str, _volumen: &str, xml: &str) -> Result<(), Error> {
        self.0.encender_prueba(uuid, xml)
    }
    fn apagar(&mut self, uuid: &str) -> Result<(), Error> {
        self.0.apagar(uuid)
    }
    fn forzar(&mut self, uuid: &str) -> Result<(), Error> {
        self.0.forzar(uuid)
    }
    fn reiniciar(&mut self, uuid: &str, forzar: bool) -> Result<(), Error> {
        self.0.reiniciar(uuid, forzar)
    }
    fn pantalla(&self, uuid: &str) -> Result<OwnedFd, Error> {
        Ok(self
            .0
            .maquinas()
            .pantalla(uuid)?
            .ok_or("El escritorio está apagado.")?)
    }
    fn discos_de(&self, uuid: &str) -> Result<Vec<String>, Error> {
        let Some(xml) = self.0.maquinas().xml(uuid)? else {
            return Ok(vec![]);
        };
        let raiz = Element::parse(xml.as_bytes())?;
        let aparatos = raiz.get_child("devices").ok_or("Faltan los aparatos.")?;
        let discos = aparatos.children.iter().filter_map(|x| x.as_element());
        // El que no esté en el almacén se queda con su ruta entera: no puede ser de los apuntados.
        Ok(discos
            .filter(|d| d.name == "disk" && d.attributes.get("device").is_none_or(|t| t == "disk"))
            .map(|d| {
                let ruta = d.get_child("source").and_then(|s| s.attributes.get("file"));
                let ruta = ruta.map_or("", String::as_str);
                let dentro = ruta.strip_prefix(CARPETA).and_then(|r| r.strip_prefix('/'));
                dentro.unwrap_or(ruta).to_owned()
            })
            .collect())
    }
    fn entrada(&self, uuid: &str) -> Result<Paso, Error> {
        let paso = self.0.maquinas().paso(uuid, PUERTO)?;
        Ok(paso.map_err(|f| f.texto())?)
    }
    fn soltar(&self, paso: Paso) {
        drop(paso);
        self.0.maquinas().esperar_pasos();
    }
    fn agente(&self, uuid: &str, orden: &str, segundos: u64) -> Result<Vec<u8>, Error> {
        let hasta = Instant::now() + Duration::from_secs(segundos);
        let mut canal = self.0.maquinas().canal(uuid);
        canal
            .pedir(orden, hasta, &|| true)
            .map_err(|_| "El escritorio no responde.".into())
    }
    fn miniatura(&self, uuid: &str, lado: u32) -> Result<Option<Vec<u8>>, Error> {
        self.0.maquinas().miniatura(uuid, lado)
    }
}

fn aqui() -> Result<Box<dyn Aqui>, Error> {
    #[cfg(debug_assertions)]
    if let Some(carpeta) = std::env::var_os("PUPITRE_NODO_PRUEBA") {
        return Ok(Box::new(prueba::Prueba::abrir(carpeta.into())?));
    }
    // El nodo no tiene base: la definición de cada máquina la manda el principal.
    let base: ConBase = Arc::new(|_| Err("Un nodo no tiene base de datos.".into()));
    Ok(Box::new(Maquina(Kvm::abrir(
        "qemu:///system",
        "vdi",
        CARPETA,
        base,
        // Un nodo no tiene almacenes de más.
        Almacenes::ninguno(),
    )?)))
}

/// Este arranque de este equipo. El principal compara el suyo para no contarse dos veces.
pub(crate) fn arranque() -> String {
    std::fs::read_to_string("/proc/sys/kernel/random/boot_id")
        .map(|t| t.trim().to_owned())
        .unwrap_or_default()
}
/// Qué libvirt ve este proceso: el archivo de su enchufe. En contenedores, varios libvirt comparten arranque.
pub(crate) fn libvirt() -> String {
    use std::os::unix::fs::MetadataExt;
    ["/run/libvirt/libvirt-sock", "/run/libvirt/virtqemud-sock"]
        .iter()
        .find_map(|r| std::fs::metadata(r).ok())
        .map(|m| format!("{}:{}", m.dev(), m.ino()))
        .unwrap_or_default()
}
/// Donde el nodo guarda lo suyo.
fn datos() -> Result<PathBuf, Error> {
    #[cfg(debug_assertions)]
    if let Some(c) = std::env::var_os("PUPITRE_NODO_PRUEBA") {
        return Ok(c.into());
    }
    Ok(match std::env::var_os("PUPITRE_NODO_DATOS") {
        Some(c) => c.into(),
        None => PathBuf::from(std::env::var_os("HOME").ok_or("Falta HOME.")?).join(".pupitre-nodo"),
    })
}

/// Los discos que ha puesto aquí el principal. En el mismo equipo puede haber otro Pupitre con los mismos nombres:
/// lo que no está apuntado no se lee, sustituye ni borra.
struct Mios(PathBuf);
impl Mios {
    fn abrir(datos: PathBuf) -> Result<Self, Error> {
        std::fs::create_dir_all(datos.join("mios"))?;
        std::fs::create_dir_all(datos.join("iguales"))?;
        Ok(Self(datos.join("mios")))
    }
    fn es(&self, nombre: &str) -> bool {
        self.0.join(nombre).exists()
    }
    /// Antes de escribir el disco: si se corta a medias, el siguiente intento sabe que puede sustituirlo.
    fn apuntar(&self, nombre: &str) -> io::Result<()> {
        std::fs::File::create(self.0.join(nombre))?.sync_all()
    }
    fn olvidar(&self, nombre: &str) {
        let _ = std::fs::remove_file(self.0.join(nombre));
        let _ = std::fs::remove_file(self.igual(nombre));
    }
    /// Si esa memoria guardada es de ese escritorio. Las que apuntó el programa anterior no lo dicen.
    fn memoria_de(&self, archivo: &str, uuid: &str) -> bool {
        std::fs::read_to_string(self.0.join(archivo)).is_ok_and(|t| t == uuid || t.is_empty())
    }
    fn apuntar_memoria(&self, archivo: &str, uuid: &str) -> io::Result<()> {
        use std::io::Write;
        let mut f = std::fs::File::create(self.0.join(archivo))?;
        f.write_all(uuid.as_bytes())?;
        f.sync_all()
    }
    /// Uno que ya estaba y que el principal ha mandado idéntico: puede usarlo de base, pero no es suyo para quitarlo.
    fn igual(&self, nombre: &str) -> PathBuf {
        self.0.with_file_name("iguales").join(nombre)
    }
    fn vale_de_base(&self, nombre: &str) -> bool {
        self.es(nombre) || self.igual(nombre).exists()
    }
}
pub(crate) const AJENO: &str = "no ha puesto este principal";
fn ajeno(nombre: &str) -> Error {
    format!("En el nodo hay un disco «{nombre}» que {AJENO}. No se toca.").into()
}
/// El nombre que pone el principal a una memoria guardada (`solo/suspender.rs`).
fn de_memoria(nombre: &str) -> bool {
    nombre.starts_with("vdi-") && nombre.ends_with("-memoria.save")
}
/// Un disco que se va a escribir. Las memorias guardadas solo las escribe `suspender`: al recuperarlas, libvirt hace
/// caso a lo que llevan dentro.
fn es_disco(nombre: &str) -> Result<(), Error> {
    if nombre.ends_with(".save") {
        return Err("Ese nombre no es de un disco.".into());
    }
    Ok(())
}

/// Lo que llega del otro lado. Si la red se corta, `ssh` puede no enterarse en horas: sin datos en este rato, se deja.
pub(crate) struct ConPlazo {
    llega: std::sync::mpsc::Receiver<io::Result<Vec<u8>>>,
    trozo: io::Cursor<Vec<u8>>,
    plazo: Duration,
}
impl ConPlazo {
    pub(crate) fn nuevo(mut de: impl Read + Send + 'static, plazo: Duration) -> Self {
        let (manda, llega) = std::sync::mpsc::sync_channel(4);
        std::thread::spawn(move || {
            loop {
                let mut b = vec![0; 1 << 18];
                let r = de.read(&mut b).map(|n| {
                    b.truncate(n);
                    b
                });
                let fin = r.as_ref().map_or(true, Vec::is_empty);
                if manda.send(r).is_err() || fin {
                    break;
                }
            }
        });
        Self {
            llega,
            trozo: io::Cursor::default(),
            plazo,
        }
    }
}
impl Read for ConPlazo {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        if self.trozo.position() == self.trozo.get_ref().len() as u64 {
            match self.llega.recv_timeout(self.plazo) {
                Ok(t) => self.trozo = io::Cursor::new(t?),
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {
                    return Err(io::Error::other("La copia se ha parado."));
                }
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => return Ok(0),
            }
        }
        self.trozo.read(b)
    }
}

/// Un identificador que se crea una vez. Si cambia, el principal no se fía hasta que administración lo confirme.
fn identidad() -> Result<String, Error> {
    #[cfg(debug_assertions)]
    if let Some(c) = std::env::var_os("PUPITRE_NODO_PRUEBA") {
        return Ok(std::fs::read_to_string(PathBuf::from(c).join("identidad"))?
            .trim()
            .to_owned());
    }
    let carpeta = datos()?;
    let ruta = carpeta.join("identidad");
    if let Ok(t) = std::fs::read_to_string(&ruta) {
        return Ok(t.trim().to_owned());
    }
    std::fs::create_dir_all(&carpeta)?;
    let nueva = format!("{:032x}", rand::random::<u128>());
    std::fs::write(&ruta, &nueva)?;
    Ok(nueva)
}

/// Nombres de disco, UUID y números: nada con espacios ni barras.
fn palabra(t: &str) -> bool {
    !t.is_empty()
        && t.len() <= 255
        && !t.starts_with('.')
        && t.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"-_.".contains(&b))
}

/// Los `largo` bytes del disco y, detrás, su SHA-256. Si no coincide o se corta, leer falla y no se guarda nada.
struct Comprobado<'a, R: Read> {
    de: &'a mut R,
    quedan: u64,
    suma: Sha256,
    visto: bool,
}
impl<R: Read> Read for Comprobado<'_, R> {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        if self.quedan == 0 {
            if !self.visto {
                let mut huella = [0; 64];
                self.de.read_exact(&mut huella)?;
                let buena = base16ct::lower::encode_string(&self.suma.clone().finalize());
                if buena.as_bytes() != huella {
                    return Err(io::Error::other("La copia ha llegado dañada."));
                }
                self.visto = true;
            }
            return Ok(0);
        }
        let tope = b
            .len()
            .min(usize::try_from(self.quedan).unwrap_or(usize::MAX));
        let n = self.de.read(&mut b[..tope])?;
        if n == 0 && tope > 0 {
            return Err(io::ErrorKind::UnexpectedEof.into());
        }
        self.suma.update(&b[..n]);
        self.quedan -= n as u64;
        Ok(n)
    }
}
fn huella(de: &mut dyn Read) -> io::Result<String> {
    let (mut suma, mut b) = (Sha256::new(), vec![0; 1 << 20]);
    loop {
        let n = de.read(&mut b)?;
        if n == 0 {
            return Ok(base16ct::lower::encode_string(&suma.finalize()));
        }
        suma.update(&b[..n]);
    }
}

fn recibir(
    m: &mut dyn Aqui,
    mios: &Mios,
    nombre: &str,
    largo: u64,
    capacidad: i64,
    base: Option<&str>,
    entrada: &mut impl Read,
) -> Result<(), Error> {
    es_disco(nombre)?;
    if let Some(b) = base
        && !mios.vale_de_base(b)
    {
        return Err(ajeno(b));
    }
    let mut datos = Comprobado {
        de: entrada,
        quedan: largo,
        suma: Sha256::new(),
        visto: false,
    };
    let discos = m.discos()?;
    if let Some(d) = discos.get(nombre) {
        // Restos de un intento anterior. Si no es nuestro o ya hay escritorios encima, solo vale que sea idéntico.
        let mio = mios.es(nombre);
        if !mio || d.en_uso || discos.values().any(|x| x.base.as_deref() == Some(nombre)) {
            if huella(&mut datos)? != huella(&mut m.leer(nombre)?)? {
                return Err(if mio {
                    "En el nodo hay otro disco con ese nombre y está en uso.".into()
                } else {
                    format!("En el nodo hay un disco «{nombre}» que {AJENO}. No se toca.").into()
                });
            }
            if !mio {
                std::fs::File::create(mios.igual(nombre))?;
            }
            return Ok(());
        }
        m.borrar(nombre)?;
    }
    mios.apuntar(nombre)?;
    m.prever(nombre, largo);
    let hecho = m.recibir(nombre, capacidad, base, &mut datos);
    if hecho.is_err() && !m.discos()?.contains_key(nombre) {
        mios.olvidar(nombre);
    }
    hecho
}

pub(crate) const OCUPADA: &str = "El nodo aún está con otra copia.";

/// Una copia cortada puede seguir aquí un rato: no se escriben dos a la vez. Vale mientras viva lo devuelto.
fn turno(de: &str) -> Result<std::fs::File, Error> {
    let cerrojo = std::fs::File::create(datos()?.join(de))?;
    cerrojo.try_lock().map_err(|_| OCUPADA)?;
    Ok(cerrojo)
}

/// Quita lo que quedara de un intento anterior de hacer un disco que todavía no usa nadie, y lo deja apuntado como nuestro.
fn estrenar(m: &mut dyn Aqui, mios: &Mios, nuevo: &str) -> Result<(), Error> {
    es_disco(nuevo)?;
    m.sanear(nuevo)?;
    let discos = m.discos()?;
    if let Some(d) = discos.get(nuevo) {
        if !mios.es(nuevo) {
            return Err(format!("En el nodo hay un disco «{nuevo}» que {AJENO}.").into());
        }
        if d.en_uso || discos.values().any(|x| x.base.as_deref() == Some(nuevo)) {
            return Err("Ese disco ya está en uso en el nodo.".into());
        }
        m.borrar(nuevo)?;
    }
    Ok(mios.apuntar(nuevo)?)
}

/// Une la pantalla de la máquina, o una conexión con ella, con la entrada y la salida: SSH las lleva hasta el principal.
fn unir(fd: OwnedFd) -> Result<(), Error> {
    let mut de = UnixStream::from(fd);
    de.set_nonblocking(false)?;
    let mut a = de.try_clone()?;
    std::thread::spawn(move || {
        let _ = io::copy(&mut io::stdin().lock(), &mut a);
        let _ = a.shutdown(std::net::Shutdown::Both);
    });
    let (mut salida, mut b) = (io::stdout().lock(), vec![0; 64 * 1024]);
    loop {
        let n = de.read(&mut b)?;
        if n == 0 {
            return Ok(());
        }
        salida.write_all(&b[..n])?;
        salida.flush()?;
    }
}

/// La definición que se le va a dar a libvirt, si todo lo que pide es del principal.
fn revisada(xml: &str, volumen: &str, mios: &Mios) -> Result<String, Error> {
    let red = crate::xml::redes::Configuracion::leer()?;
    definicion::revisar(xml, volumen, &red, &|n| mios.vale_de_base(n))
}

pub(super) fn ejecutar(mut args: Vec<String>) -> Result<(), Error> {
    if args.first().is_some_and(|a| a == "nodo") {
        args.remove(0);
    }
    if let Ok(t) = std::env::var("SSH_ORIGINAL_COMMAND") {
        args = t.split_whitespace().map(str::to_owned).collect();
    }
    if args.is_empty() || !args.iter().all(|a| palabra(a)) {
        return Err("Orden no válida.".into());
    }
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let id = identidad()?;
    let mut m = aqui()?;
    let mios = Mios::abrir(datos()?)?;
    #[cfg(debug_assertions)]
    prueba::antes(&args)?;
    let salida = |v: Value| -> Result<(), Error> {
        println!("{v}");
        Ok(())
    };
    match args.as_slice() {
        ["estado"] => {
            let discos: serde_json::Map<String, Value> = m
                .discos()?
                .into_iter()
                .map(|(n, d)| {
                    let v = json!({"capacidad":d.medida.capacidad,"ocupado":d.medida.ocupado,"base":d.base,"en_uso":d.en_uso});
                    (n, v)
                })
                .collect();
            let ((total, libre), (ram, disponible)) = (m.espacio()?, m.memoria()?);
            #[cfg(debug_assertions)]
            let arranque = match std::env::var_os("PUPITRE_NODO_PRUEBA") {
                Some(c) => std::fs::read_to_string(PathBuf::from(c).join("arranque"))
                    .map(|t| t.trim().to_owned())
                    .unwrap_or_default(),
                None => arranque(),
            };
            #[cfg(not(debug_assertions))]
            let arranque = arranque();
            #[cfg(debug_assertions)]
            let enchufe = match std::env::var_os("PUPITRE_NODO_PRUEBA") {
                Some(c) => std::fs::read_to_string(PathBuf::from(c).join("libvirt"))
                    .map(|t| t.trim().to_owned())
                    .unwrap_or_default(),
                None => libvirt(),
            };
            #[cfg(not(debug_assertions))]
            let enchufe = libvirt();
            #[cfg(debug_assertions)]
            let puede = prueba::puede();
            #[cfg(not(debug_assertions))]
            let puede = PUEDE;
            salida(
                json!({"arranque":arranque,"libvirt":enchufe,"identidad":id,"puede":puede,"vivos":m.vivos()?,"discos":discos,"disco_total":total,"disco_libre":libre,
                "ram_total":ram,"ram_libre":disponible,"cpus":std::thread::available_parallelism().map_or(1, usize::from)}),
            )
        }
        ["preparar"] => {
            // Red, almacén y filtros de libvirt, como al arrancar un portal.
            let base: ConBase = Arc::new(|_| Err("Un nodo no tiene base de datos.".into()));
            let reg = Almacenes::ninguno();
            Kvm::abrir("qemu:///system", "vdi", CARPETA, base, reg)?.preparar()
        }
        ["recibir", nombre, largo, capacidad, base] => {
            let base = (*base != "-").then_some(*base);
            let _turno = turno("cerrojo-copia")?;
            let mut entrada = ConPlazo::nuevo(io::stdin(), Duration::from_secs(120));
            recibir(
                m.as_mut(),
                &mios,
                nombre,
                largo.parse()?,
                capacidad.parse()?,
                base,
                &mut entrada,
            )?;
            salida(json!({"ok":true}))
        }
        ["crear", base, nuevo] => {
            es_disco(nuevo)?;
            if !mios.vale_de_base(base) {
                return Err(ajeno(base));
            }
            if !m.discos()?.contains_key(*nuevo) {
                mios.apuntar(nuevo)?;
                m.crear(base, nuevo)?;
            } else if !mios.es(nuevo) {
                return Err(format!("En el nodo hay un disco «{nuevo}» que {AJENO}.").into());
            }
            salida(json!({"ok":true}))
        }
        // Un disco nuevo que todavía no usa nadie: si quedó de un intento a medias, se hace otra vez desde el principio.
        ["rehacer", base, nuevo] => {
            if !mios.vale_de_base(base) {
                return Err(ajeno(base));
            }
            estrenar(m.as_mut(), &mios, nuevo)?;
            m.crear(base, nuevo)?;
            salida(json!({"ok":true}))
        }
        // El tamaño propio de un escritorio, en un disco recién hecho. Repetible: nunca encoge.
        ["ampliar", nombre, gib] if mios.es(nombre) => {
            let gib: i64 = gib.parse().map_err(|_| "Tamaño no válido.")?;
            let c = m.contenido(nombre)?.ok_or("No se puede leer ese disco.")?;
            if !(1..=2048).contains(&gib) {
                return Err("Tamaño no válido.".into());
            }
            if gib * GIB > c.capacidad {
                m.ampliar(nombre, gib)?;
            }
            salida(json!({"ok":true}))
        }
        ["copiar", origen, nuevo] => {
            let _turno = turno("cerrojo-copia")?;
            if !m.discos()?.contains_key(*origen) {
                return Err("Falta el disco de origen en el nodo.".into());
            }
            if !mios.es(origen) {
                return Err(ajeno(origen));
            }
            estrenar(m.as_mut(), &mios, nuevo)?;
            m.copiar(origen, nuevo)?;
            salida(json!({"ok":true}))
        }
        // Para las copias de seguridad. Solo de los discos que puso el principal.
        ["ficha", nombre] if mios.es(nombre) => {
            let en_uso = m.discos()?.get(*nombre).is_some_and(|d| d.en_uso);
            let c = m.contenido(nombre)?.ok_or("No se puede leer ese disco.")?;
            salida(
                json!({"largo":c.largo,"sello":c.sello,"capacidad":c.capacidad,"base":c.base,"ocupado":c.ocupado,"en_uso":en_uso}),
            )
        }
        ["leer", nombre] if mios.es(nombre) => {
            let mut sale = io::stdout().lock();
            io::copy(&mut m.leer(nombre)?, &mut sale)?;
            Ok(sale.flush()?)
        }
        ["foto", origen, nuevo] => {
            let _turno = turno("cerrojo-copia")?;
            if !mios.es(origen) {
                return Err(ajeno(origen));
            }
            estrenar(m.as_mut(), &mios, nuevo)?;
            salida(json!({"congelado":m.foto(origen, nuevo)?}))
        }
        ["suspender", uuid, archivo, volumen] => {
            // Una orden cortada puede seguir aquí guardando: se espera a que acabe.
            let _turno = turno(&format!("cerrojo-memoria-{uuid}"))?;
            if !de_memoria(archivo) {
                return Err("Ese nombre no es de una memoria guardada.".into());
            }
            if !mios.es(volumen) {
                return Err(ajeno(volumen));
            }
            let vivo = m.vivos()?.contains(*uuid);
            if !mios.memoria_de(archivo, uuid) {
                // Solo se estrena un archivo que no existe: ni se pisa otro ni se da por de este escritorio.
                if mios.es(archivo)
                    || m.memoria_guardada(archivo)?.is_some()
                    || m.discos()?.contains_key(*archivo)
                {
                    return Err(ajeno(archivo));
                }
                if vivo {
                    mios.apuntar_memoria(archivo, uuid)?;
                } else {
                    return Err("No se ha guardado la memoria.".into());
                }
            }
            if vivo {
                m.suspender(uuid, archivo)?;
            }
            // Ya parada: o la memoria está entera (se repite la orden) o no hay nada que dar por guardado.
            let bytes = m
                .memoria_guardada(archivo)?
                .ok_or("No se ha guardado la memoria.")?;
            salida(json!({"bytes":bytes,"sello":m.sello(volumen)?}))
        }
        ["reanudar", uuid, volumen, archivo, sello @ ..] if sello.len() <= 1 => {
            let mut xml = String::new();
            io::stdin().lock().take(1 << 20).read_to_string(&mut xml)?;
            if !m.vivos()?.contains(*uuid) {
                if !mios.es(volumen) {
                    return Err(ajeno(volumen));
                }
                if !de_memoria(archivo) || !mios.memoria_de(archivo, uuid) {
                    return Err("Esa memoria no es de este escritorio.".into());
                }
                let xml = revisada(&xml, volumen, &mios)?;
                // Sobre un disco que ha cambiado, esa memoria lo estropearía.
                let ahora = m.sello(volumen)?.replace('/', "_");
                if ahora != sello.first().copied().unwrap_or_default() {
                    return Err("El disco ha cambiado desde que se suspendió.".into());
                }
                m.reanudar(uuid, archivo, &xml)?;
            }
            salida(json!({"ok":true}))
        }
        ["borrar", nombre] => {
            // Lo que no puso el principal se queda: para él ya no hay nada que borrar.
            if nombre.ends_with(".save") {
                // El almacén no las ve hasta que se refresca.
                m.memoria_guardada(nombre)?;
            }
            if mios.es(nombre) && m.discos()?.contains_key(*nombre) {
                m.borrar(nombre)?;
            }
            mios.olvidar(nombre);
            salida(json!({"ok":true}))
        }
        ["encender", uuid, volumen] => {
            let mut xml = String::new();
            io::stdin().lock().take(1 << 20).read_to_string(&mut xml)?;
            if !m.vivos()?.contains(*uuid) {
                if !m.discos()?.contains_key(*volumen) {
                    return Err("Falta el disco del escritorio.".into());
                }
                let xml = revisada(&xml, volumen, &mios)?;
                m.encender(uuid, volumen, &xml)?;
            }
            salida(json!({"ok":true}))
        }
        [orden @ ("apagar" | "forzar" | "reiniciar" | "reset"), uuid] => {
            if m.vivos()?.contains(*uuid) {
                match *orden {
                    "apagar" => m.apagar(uuid)?,
                    "forzar" => m.forzar(uuid)?,
                    o => m.reiniciar(uuid, o == "reset")?,
                }
            }
            salida(json!({"ok":true}))
        }
        ["pantalla", uuid] => unir(m.pantalla(uuid)?),
        // Solo al SSH que Pupitre pone dentro: el puerto no lo elige quien llama.
        ["entrada", uuid] => {
            // La máquina tiene que ser de este principal: lo dicen los discos con los que está en marcha.
            let discos = m.discos_de(uuid)?;
            if discos.is_empty() || !discos.iter().all(|d| palabra(d) && mios.es(d)) {
                return Err("Esa máquina no está en marcha o no es de este principal.".into());
            }
            let paso = m.entrada(uuid)?;
            let mut dentro = TcpStream::connect(("127.0.0.1", paso.puerto()))?;
            // SSH habla primero: con su saludo ya se está dentro y el puerto se cierra, para que no sirva a nadie más.
            dentro.set_read_timeout(Some(Duration::from_secs(20)))?;
            let mut saludo = [0; 256];
            let n = dentro.read(&mut saludo)?;
            m.soltar(paso);
            if n == 0 {
                return Err("El escritorio no contesta.".into());
            }
            dentro.set_read_timeout(None)?;
            let mut sale = io::stdout().lock();
            sale.write_all(&saludo[..n])?;
            sale.flush()?;
            drop(sale);
            unir(dentro.into())
        }
        ["agente", uuid, segundos] => {
            let mut orden = String::new();
            io::stdin()
                .lock()
                .take(16 << 20)
                .read_to_string(&mut orden)?;
            let r = m.agente(uuid, &orden, segundos.parse()?)?;
            io::stdout().write_all(&r)?;
            Ok(())
        }
        ["miniatura", uuid, lado] => {
            if let Some(f) = m.miniatura(uuid, lado.parse()?)? {
                io::stdout().write_all(&f)?;
            }
            Ok(())
        }
        _ => Err("Orden no válida.".into()),
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn solo_se_admiten_palabras_sencillas() {
        assert!(["estado", "vdi-a-g1.qcow2", "-"].iter().all(|a| palabra(a)));
        assert!(!["", "../x", "a b", "a;b", ".x"].iter().any(|a| palabra(a)));
    }
    #[test]
    fn una_copia_parada_se_deja() {
        let (_sigue_abierta, de) = UnixStream::pair().unwrap();
        let mut c = ConPlazo::nuevo(de, Duration::from_millis(50));
        assert!(c.read(&mut [0; 8]).is_err());
        let mut todo = vec![];
        let mut c = ConPlazo::nuevo(&b"disco"[..], Duration::from_secs(5));
        assert!(c.read_to_end(&mut todo).is_ok() && todo == b"disco");
    }
    #[test]
    fn una_copia_cortada_o_cambiada_no_vale() {
        let datos = b"disco";
        let buena = huella(&mut &datos[..]).unwrap_or_default();
        let lee = |llega: Vec<u8>| {
            let mut de = &llega[..];
            let mut c = Comprobado {
                de: &mut de,
                quedan: 5,
                suma: Sha256::new(),
                visto: false,
            };
            let mut todo = vec![];
            c.read_to_end(&mut todo).map(|_| todo)
        };
        let entera = [datos.as_slice(), buena.as_bytes()].concat();
        assert_eq!(lee(entera.clone()).ok(), Some(datos.to_vec()));
        assert!(lee(entera[..3].to_vec()).is_err());
        assert!(lee(entera[..40].to_vec()).is_err());
        assert!(lee([b"DISCO".as_slice(), buena.as_bytes()].concat()).is_err());
    }
}
