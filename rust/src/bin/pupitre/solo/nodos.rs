//! Varios servidores a la vez. El principal tiene el portal y la base; los demás nodos solo ponen máquinas (docs/nodos.md).
//!
//! - Cada escritorio es de un nodo desde que se crea (`nodo_escritorios`) y no cambia. Lo que no está ahí es del principal.
//! - `Varios` envuelve el motor de siempre: lo de un escritorio de un nodo no llega a libvirt. Solo cambia su estado en la base, y
//!   el hilo de su nodo (`hilo.rs`) hace que la máquina coincida con él.
//! - Un nodo que no contesta conserva lo último que se supo: nada suyo se da por apagado, borrado ni libre.
use super::{
    central::{Central, Encargo},
    motor::{self, Disco, Medida, Motor},
    *,
};
use pupitre::tunel::{Paso, Problema};
use rusqlite::OptionalExtension;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet, HashMap},
    io::Read,
    os::{fd::OwnedFd, unix::net::UnixStream},
    path::PathBuf,
    sync::{
        Arc, Mutex, MutexGuard, PoisonError,
        atomic::{AtomicBool, AtomicU64, Ordering},
    },
    time::Duration,
};
use tokio::net::TcpListener;

pub(in crate::solo) mod enlace;
mod hilo;
pub(super) mod ordenes;
mod reparto;

pub(crate) use enlace::Enlace;

/// Las tablas de los nodos tal como están en `propias.sql`, para las pruebas con una base mínima.
#[cfg(test)]
pub(crate) fn tablas() -> &'static str {
    let todo = include_str!("../escritura/propias.sql");
    let desde = todo.find("-- Varios servidores.").unwrap_or(todo.len());
    let hasta = todo
        .find("-- Fin de varios servidores.")
        .unwrap_or(todo.len());
    &todo[desde..hasta]
}

/// Condición para quedarse con los escritorios del principal.
pub(super) const AQUI: &str = "id NOT IN (SELECT escritorio FROM nodo_escritorios)";
pub(super) const SIN_CONEXION: &str =
    "El servidor de este escritorio no contesta. Sigue como estaba.";
/// Una cifra que manda un nodo: ni negativa ni tan grande que al sumar unas cuantas se desborde.
pub(crate) fn cifra(v: &serde_json::Value) -> i64 {
    v.as_i64()
        .or_else(|| v.as_u64().map(|_| i64::MAX))
        .unwrap_or_default()
        .clamp(0, 1 << 50)
}
const SOLO_PRINCIPAL: &str = "Este escritorio usa algo que solo funciona en el servidor principal (redes de prácticas, UEFI, otro disco, medios o gráfica).";
pub(super) const AUN_NO: &str = "Esto aún no se puede hacer con un escritorio de otro servidor.";
/// Lo lee también el alumnado: su nodo tiene un programa sin la orden `entrada`.
const SIN_CAMINO: &str =
    "Con este escritorio no se puede entrar así. Ábrelo aquí, en el navegador.";
/// MiB que un nodo se guarda para él si no se le dice otra cosa.
const PARA_EL_NODO: i64 = 2048;
/// Los que tienen que quedar libres de verdad al encender.
const DE_SOBRA: i64 = 1024;

/// Lo último que se supo de un nodo. Se rellena sin la base ni el estado.
#[derive(Clone, Default)]
pub(crate) struct Vista {
    /// Contesta y es el que se confirmó.
    pub conectado: bool,
    /// Ya se ha intentado hablar con él.
    pub mirado: bool,
    /// Cuántas veces se le ha preguntado: así «Probar conexión» sabe cuándo hay respuesta nueva.
    pub miradas: u64,
    /// Por qué no se usa.
    pub aviso: String,
    /// El texto original de ese aviso, si se ha traducido.
    pub detalle: String,
    pub vivos: BTreeSet<String>,
    /// Cada disco y el que tiene debajo.
    pub discos: BTreeMap<String, Option<String>>,
    pub ram_total: i64,
    pub ram_libre: i64,
    pub disco_total: i64,
    pub disco_libre: i64,
    pub cpus: i64,
    /// Las órdenes añadidas que entiende su programa.
    pub puede: BTreeSet<String>,
    /// Lo que mide cada disco y lo que ocupa.
    pub medidas: BTreeMap<String, (i64, i64)>,
    /// Lo que presenta sin estar confirmado.
    pub identidad_vista: String,
    pub clave_vista: String,
    pub enlace: Option<Enlace>,
}
/// Una plantilla que se está copiando a un nodo.
#[derive(Clone)]
pub(crate) struct Copia {
    pub llevo: Arc<AtomicU64>,
    pub total: Arc<AtomicU64>,
}
#[derive(Default)]
pub(crate) struct Dentro {
    /// Nodo de cada uuid y de cada disco de escritorio.
    de: HashMap<String, i64>,
    pub vistas: HashMap<i64, Vista>,
    pub forzar: BTreeSet<String>,
    /// `true`: a la fuerza.
    pub reiniciar: HashMap<String, bool>,
    pub copias: HashMap<(i64, String), Copia>,
    /// Los escritorios cuyo disco se está copiando en su nodo.
    pub obras: BTreeSet<String>,
    /// Discos de paso que una copia de seguridad está leyendo: la limpieza aún no los borra.
    pub reservados: BTreeSet<String>,
}
pub struct Red {
    pub carpeta: PathBuf,
    dentro: Mutex<Dentro>,
    pub parar: AtomicBool,
}
impl Red {
    /// Lo que hay apuntado. Lo que estaba en marcha sigue contando como tal hasta que su nodo diga otra cosa.
    pub(super) fn abrir(bd: &Connection, carpeta: PathBuf) -> Result<Arc<Self>, Error> {
        let mut d = Dentro::default();
        let mut s = bd.prepare(
            "SELECT n.nodo,n.uuid,n.volumen,e.estado IN('arrancando','listo','apagando') FROM nodo_escritorios n
             JOIN escritorios e ON e.id=n.escritorio",
        )?;
        let mut l = s.query([])?;
        while let Some(f) = l.next()? {
            let (nodo, uuid, volumen): (i64, String, String) = (f.get(0)?, f.get(1)?, f.get(2)?);
            if f.get::<_, bool>(3)? {
                d.vistas.entry(nodo).or_default().vivos.insert(uuid.clone());
            }
            d.de.insert(uuid, nodo);
            d.de.insert(volumen, nodo);
        }
        Ok(Arc::new(Self {
            carpeta,
            dentro: Mutex::new(d),
            parar: AtomicBool::new(false),
        }))
    }
    pub(super) fn dentro(&self) -> MutexGuard<'_, Dentro> {
        self.dentro.lock().unwrap_or_else(PoisonError::into_inner)
    }
    /// Si algún escritorio es de otro servidor.
    pub(super) fn hay(&self) -> bool {
        !self.dentro().de.is_empty()
    }
    /// El nodo de un escritorio o de su disco. Nada: es del principal.
    pub(super) fn nodo(&self, clave: &str) -> Option<i64> {
        self.dentro().de.get(clave).copied()
    }
    pub(super) fn vista(&self, nodo: i64) -> Vista {
        self.dentro().vistas.get(&nodo).cloned().unwrap_or_default()
    }
    fn apuntar(&self, nodo: i64, uuid: &str, volumen: &str) {
        let mut d = self.dentro();
        d.de.insert(uuid.into(), nodo);
        d.de.insert(volumen.into(), nodo);
    }
    /// El camino a la máquina de un escritorio de otro nodo. Nada si es del principal.
    pub(super) fn enlace(&self, uuid: &str) -> Option<Result<Enlace, &'static str>> {
        let d = self.dentro();
        let v = d.vistas.get(d.de.get(uuid)?);
        Some(
            v.filter(|v| v.conectado)
                .and_then(|v| v.enlace.clone())
                .ok_or(SIN_CONEXION),
        )
    }
    pub(super) fn pantalla(
        &self,
        uuid: &str,
    ) -> Option<std::io::Result<Result<OwnedFd, &'static str>>> {
        Some(match self.enlace(uuid)? {
            Ok(e) => e.tubo(&["pantalla", uuid]).map(Ok),
            Err(m) => Ok(Err(m)),
        })
    }
    /// Por qué no se puede entrar ahora por SSH en un escritorio. Nada: se puede, o es del principal.
    pub(super) fn sin_entrada(&self, uuid: &str) -> Option<&'static str> {
        let d = self.dentro();
        let v = d.vistas.get(d.de.get(uuid)?);
        match v.filter(|v| v.conectado && v.enlace.is_some()) {
            None => Some(SIN_CONEXION),
            Some(v) => (!v.puede.contains("entrada")).then_some(SIN_CAMINO),
        }
    }
    /// Un puerto de 127.0.0.1 del principal que lleva, por el enlace de su nodo, al SSH de un escritorio de otro servidor.
    /// Admite una sola conexión. Al soltarlo deja de esperarla; la que ya haya entrado sigue.
    pub(super) async fn paso(&self, uuid: &str) -> Result<Paso, Problema> {
        if let Some(por) = self.sin_entrada(uuid) {
            return Err(Problema(por, 409));
        }
        let mal = |_| Problema("El escritorio no contesta. Espera un momento.", 504);
        let enlace = self.enlace(uuid).and_then(Result::ok);
        let enlace = enlace.ok_or(Problema(SIN_CONEXION, 409))?;
        let oyente = TcpListener::bind(("127.0.0.1", 0)).await.map_err(mal)?;
        let puerto = oyente.local_addr().map_err(mal)?.port();
        let tubo = UnixStream::from(enlace.tubo(&["entrada", uuid]).map_err(mal)?);
        tubo.set_nonblocking(true).map_err(mal)?;
        let mut alli = tokio::net::UnixStream::from_std(tubo).map_err(mal)?;
        let (soltar, soltado) = tokio::sync::oneshot::channel::<()>();
        tokio::spawn(async move {
            let entra = tokio::select! { x = oyente.accept() => x, _ = soltado => return };
            if let Ok((mut aqui, _)) = entra {
                drop(oyente);
                let _ = tokio::io::copy_bidirectional(&mut aqui, &mut alli).await;
            }
        });
        Ok(Paso::nuevo(puerto, move || drop(soltar)))
    }
    pub(super) fn agente(&self, uuid: &str) -> Option<invitado::Res<Box<dyn invitado::Canal>>> {
        Some(match self.enlace(uuid)? {
            Ok(enlace) => Ok(Box::new(Agente {
                enlace,
                uuid: uuid.into(),
            })),
            Err(m) => Err(invitado::Falla::Mudo(m)),
        })
    }
}
struct Agente {
    enlace: Enlace,
    uuid: String,
}
impl invitado::Canal for Agente {
    fn pedir(
        &mut self,
        orden: &str,
        hasta: std::time::Instant,
        sigue: &dyn Fn() -> bool,
    ) -> invitado::Res<Vec<u8>> {
        let queda = hasta.saturating_duration_since(std::time::Instant::now());
        if !sigue() {
            return Err(invitado::Falla::Cancelado);
        }
        let segundos = queda.as_secs().max(1).to_string();
        let entrada = Box::new(std::io::Cursor::new(orden.as_bytes().to_vec()));
        self.enlace
            .pedir(
                &["agente", &self.uuid, &segundos],
                Some(entrada),
                queda + Duration::from_secs(10),
                &Arc::default(),
            )
            .map_err(|_| invitado::Falla::Mudo("El escritorio no responde."))
    }
}

/// El motor del principal, con lo de los demás nodos aparte.
#[derive(Clone)]
pub(super) struct Varios {
    pub aqui: Central,
    pub red: Arc<Red>,
}
impl Varios {
    fn suyo(&self, clave: &str) -> Option<Vista> {
        let n = self.red.nodo(clave)?;
        Some(self.red.vista(n))
    }
    /// Para una orden a un escritorio de un nodo: solo si contesta.
    fn contesta(&self, clave: &str) -> Option<Result<(), Error>> {
        self.suyo(clave).map(|v| {
            if v.conectado {
                Ok(())
            } else {
                Err(SIN_CONEXION.into())
            }
        })
    }
}
type Res<T> = Result<T, Error>;
/// Lo que en un nodo no se hace.
macro_rules! aqui_o_no {
    ($($f:ident($clave:ident $(, $a:ident: $t:ty)*) -> $r:ty;)*) => {$(
        fn $f(&mut self, $clave: &str $(, $a: $t)*) -> $r {
            if self.red.nodo($clave).is_some() {
                return Err(AUN_NO.into());
            }
            self.aqui.$f($clave $(, $a)*)
        }
    )*};
}
impl Motor for Varios {
    fn red(&self) -> Option<&Arc<Red>> {
        Some(&self.red)
    }
    fn tarda(&self) -> bool {
        self.aqui.tarda()
    }
    fn tarda_en(&self, uuid: &str) -> bool {
        self.red.nodo(uuid).is_some() || self.aqui.tarda()
    }
    fn prefijo(&self) -> &str {
        self.aqui.prefijo()
    }
    fn ocupado(&self, clave: &str) -> bool {
        self.red.nodo(clave).is_none() && self.aqui.ocupado(clave)
    }
    fn encargar(&mut self, id: &str, e: Encargo) {
        self.aqui.encargar(id, e);
    }
    fn retenido(&self, clave: &str) -> bool {
        self.red.nodo(clave).is_none() && self.aqui.retenido(clave)
    }
    fn encargado(&self, id: &str) -> Option<Encargo> {
        self.aqui.encargado(id)
    }
    fn colas(&self) -> Option<Arc<super::colas::Cola>> {
        self.aqui.colas()
    }
    fn retirar(&mut self, trabajo: i64) -> bool {
        self.aqui.retirar(trabajo)
    }
    /// Solo lo del principal: los discos de un nodo son cosa suya.
    fn inventario(&self) -> Res<BTreeMap<String, Disco>> {
        self.aqui.inventario()
    }
    fn espacio(&self) -> Res<(i64, i64)> {
        self.aqui.espacio()
    }
    fn espacio_de(&self, nombre: &str) -> Res<(i64, i64)> {
        self.aqui.espacio_de(nombre)
    }
    fn espacio_principal(&self) -> Res<(i64, i64)> {
        self.aqui.espacio_principal()
    }
    fn espacio_minimo(&self) -> Res<(i64, i64)> {
        self.aqui.espacio_minimo()
    }
    fn averia(&self, nombre: &str) -> Option<String> {
        match self.red.nodo(nombre) {
            Some(_) => None,
            None => self.aqui.averia(nombre),
        }
    }
    fn releer(&self, nombre: &str) -> Res<Box<dyn Read + Send>> {
        self.aqui.releer(nombre)
    }
    fn medida(&self, nombre: &str) -> Res<Medida> {
        if self.red.nodo(nombre).is_some() {
            return Ok(Medida {
                capacidad: 0,
                ocupado: 0,
            });
        }
        self.aqui.medida(nombre)
    }
    aqui_o_no! {
        ampliar(nombre, gib: i64) -> Res<()>;
        disco_vacio(nombre, gib: i64) -> Res<()>;
        sin_identidad(uuid, windows: bool) -> Res<()>;
        escribir(nombre, desde: i64, dato: &[u8]) -> Res<()>;
    }
    fn liberar(&mut self, uuid: &str, volumen: &str, windows: bool) -> Res<bool> {
        if self.red.nodo(uuid).is_some() {
            return Err(AUN_NO.into());
        }
        self.aqui.liberar(uuid, volumen, windows)
    }
    fn copiar_capa(&mut self, origen: &str, nuevo: &str) -> Res<()> {
        if self.red.nodo(origen).is_some() {
            return Err(AUN_NO.into());
        }
        self.aqui.copiar_capa(origen, nuevo)
    }
    fn copiar_disco(&mut self, origen: &str, nuevo: &str) -> Res<()> {
        if self.red.nodo(origen).is_some() {
            return Err(AUN_NO.into());
        }
        self.aqui.copiar_disco(origen, nuevo)
    }
    fn copiar_vars(&mut self, origen: &str, nuevo: &str) -> Res<()> {
        self.aqui.copiar_vars(origen, nuevo)
    }
    fn propio(&self, nombre: &str) -> bool {
        self.aqui.propio(nombre)
    }
    fn existe_disco(&self, nombre: &str) -> Res<bool> {
        match self.contesta(nombre) {
            Some(r) => r.map(|()| true),
            None => self.aqui.existe_disco(nombre),
        }
    }
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Res<()> {
        if self.red.nodo(nuevo).is_some() {
            return Err(AUN_NO.into());
        }
        self.aqui.disco_desde(base, nuevo)
    }
    /// El de un nodo lo borra su hilo, de lo apuntado en `nodo_borrar`.
    fn borrar_disco(&mut self, nombre: &str) -> Res<()> {
        match self.contesta(nombre) {
            Some(r) => r,
            None => self.aqui.borrar_disco(nombre),
        }
    }
    fn borrar_resto(&mut self, nombre: &str) -> Res<()> {
        match self.contesta(nombre) {
            Some(r) => r,
            None => self.aqui.borrar_resto(nombre),
        }
    }
    fn borrar_base(&mut self, nombre: &str) -> Res<()> {
        self.aqui.borrar_base(nombre)
    }
    // Las órdenes a un nodo no salen de aquí: quien llama deja el estado, y el hilo del nodo lo cumple.
    fn encender(&mut self, uuid: &str, volumen: &str) -> Res<()> {
        match self.contesta(uuid) {
            Some(r) => r,
            None => self.aqui.encender(uuid, volumen),
        }
    }
    fn apagar(&mut self, uuid: &str) -> Res<()> {
        match self.contesta(uuid) {
            Some(r) => r,
            None => self.aqui.apagar(uuid),
        }
    }
    fn forzar(&mut self, uuid: &str) -> Res<()> {
        match self.contesta(uuid) {
            Some(r) => {
                r?;
                self.red.dentro().forzar.insert(uuid.into());
                Ok(())
            }
            None => self.aqui.forzar(uuid),
        }
    }
    fn reiniciar(&mut self, uuid: &str, forzar: bool) -> Res<()> {
        match self.contesta(uuid) {
            Some(r) => {
                r?;
                self.red.dentro().reiniciar.insert(uuid.into(), forzar);
                Ok(())
            }
            None => self.aqui.reiniciar(uuid, forzar),
        }
    }
    fn limitar(&mut self, uuid: &str) -> Res<()> {
        match self.red.nodo(uuid) {
            Some(_) => Ok(()),
            None => self.aqui.limitar(uuid),
        }
    }
    fn desenchufar(&mut self, uuid: &str, fuera: &[&str]) -> Res<()> {
        if self.red.nodo(uuid).is_some() {
            return Err("La red de un escritorio de otro servidor no se puede cortar.".into());
        }
        self.aqui.desenchufar(uuid, fuera)
    }
    fn suspender(&mut self, uuid: &str, archivo: &str) -> Res<()> {
        match self.contesta(uuid) {
            Some(r) => r,
            None => self.aqui.suspender(uuid, archivo),
        }
    }
    fn reanudar(&mut self, uuid: &str, volumen: &str, archivo: &str, sello: &str) -> Res<()> {
        match self.contesta(uuid) {
            Some(r) => r,
            None => self.aqui.reanudar(uuid, volumen, archivo, sello),
        }
    }
    fn averiar_disco(&self, uuid: &str, poner: bool) -> Res<()> {
        match self.red.nodo(uuid) {
            Some(_) => Err(AUN_NO.into()),
            None => self.aqui.averiar_disco(uuid, poner),
        }
    }
    fn apagado_dentro(&self, uuid: &str) -> bool {
        self.red.nodo(uuid).is_none() && self.aqui.apagado_dentro(uuid)
    }
    fn en_marcha(&self) -> Res<BTreeSet<String>> {
        let mut vivos = self.aqui.en_marcha()?;
        for v in self.red.dentro().vistas.values() {
            vivos.extend(v.vivos.iter().cloned());
        }
        Ok(vivos)
    }
    fn miniatura(&self, uuid: &str) -> Res<Option<Vec<u8>>> {
        self.aqui.miniatura(uuid)
    }
    fn crudo(&mut self, nombre: &str, tam: i64) -> Res<()> {
        self.aqui.crudo(nombre, tam)
    }
    fn leer(&self, nombre: &str, desde: i64, largo: i64) -> Res<Vec<u8>> {
        self.aqui.leer(nombre, desde, largo)
    }
    fn olvidar_tpm(&mut self, uuid: &str) -> Res<()> {
        match self.red.nodo(uuid) {
            Some(_) => Ok(()),
            None => self.aqui.olvidar_tpm(uuid),
        }
    }
    fn apagado_limpio(&self, uuid: &str) -> Option<bool> {
        match self.red.nodo(uuid) {
            Some(_) => None,
            None => self.aqui.apagado_limpio(uuid),
        }
    }
    fn contenido(&self, nombre: &str) -> Res<Option<motor::Contenido>> {
        self.aqui.contenido(nombre)
    }
    fn leer_disco(&self, nombre: &str) -> Res<Box<dyn Read + Send>> {
        self.aqui.leer_disco(nombre)
    }
    fn recibir(&self, nombre: &str, datos: &mut dyn Read, base: Option<&str>) -> Res<()> {
        self.aqui.recibir(nombre, datos, base)
    }
    fn prever(&self, nombre: &str, largo: u64) {
        self.aqui.prever(nombre, largo);
    }
    fn incorporar(&mut self, nombre: &str, capacidad: i64, base: Option<&str>) -> Res<()> {
        self.aqui.incorporar(nombre, capacidad, base)
    }
    fn descartar(&self, nombre: &str) {
        self.aqui.descartar(nombre);
    }
}

/// El nodo de un escritorio, según la base.
pub(super) fn de(bd: &Connection, id: &str) -> Result<Option<i64>, Error> {
    Ok(bd
        .query_row(
            "SELECT nodo FROM nodo_escritorios WHERE escritorio=?",
            [id],
            |r| r.get(0),
        )
        .optional()?)
}
/// Por qué no se le pueden dar órdenes: su servidor no contesta.
pub(super) fn sin_conexion(m: &dyn Motor, uuid: &str) -> Option<&'static str> {
    m.red()?.enlace(uuid)?.err()
}

/// Lo que un nodo no sabe poner: se mira sobre `escritorios e`.
const SOLO_AQUI: &str = "(e.firmware<>'bios' OR e.tpm OR e.disco2<>'' OR e.arranque<>'disco' OR e.plantilla='sin-plantilla' OR e.entrega<>''
    OR EXISTS(SELECT 1 FROM escritorio_medios x WHERE x.escritorio=e.id)
    OR EXISTS(SELECT 1 FROM usa u WHERE u.escritorio=e.id)
    OR EXISTS(SELECT 1 FROM tarjetas t WHERE t.escritorio=e.id))";

/// Lo que solo funciona en el principal, si el escritorio lo tiene.
fn solo_principal(bd: &Connection, id: &str) -> Result<bool, Error> {
    let sql = format!("SELECT {SOLO_AQUI} FROM escritorios e WHERE e.id=?");
    Ok(bd.query_row(&sql, [id], |r| r.get(0))?)
}

/// Cuántos escritorios de un nodo llevan algo que allí no se puede poner. Ninguna petición puede hacer que suba: así vale
/// igual para su equipo, las redes, los aparatos, los retos y lo que venga, sin mirarlo una a una.
pub(super) fn incompatibles(bd: &Connection) -> Result<i64, Error> {
    let sql = format!(
        "SELECT count(*) FROM nodo_escritorios n JOIN escritorios e ON e.id=n.escritorio WHERE {SOLO_AQUI}"
    );
    Ok(bd.query_row(&sql, [], |r| r.get(0))?)
}
pub(super) const NO_EN_NODO: &str = "Su escritorio está en otro servidor, y allí no se puede usar: redes de prácticas, UEFI, otro disco, medios, aparatos ni entregas.";

/// Lo que se puede pedir sobre un escritorio de otro servidor por su camino. Todo lo demás se niega: una función nueva
/// queda fuera hasta que se apunte aquí.
fn vale_en_nodo(camino: &[&str]) -> bool {
    match camino {
        ["escritorios", _] => true,
        ["escritorios", _, accion, ..] => matches!(
            *accion,
            "encender"
                | "apagar"
                | "forzar"
                | "reiniciar"
                | "reset"
                | "borrar"
                | "restaurar"
                // Solo leen, o van por el agente y la pantalla, que sí llegan.
                | "miniatura"
                | "captura"
                | "pantalla"
                | "sonido"
                | "aula"
                | "emision"
                | "tinta"
                | "historia"
                | "cambios"
                | "copiloto"
                | "diagnostico"
                | "suspender"
                | "descartar"
        ),
        ["discos", _] | ["discos", _, "puntos", ..] | ["discos", _, "automaticos"] => true,
        ["discos" | "windows" | "hora-punta", ..] => false,
        ["entradas", _, "rdp"] | ["visores", _, "programa" | "rdp" | "enlace"] => false,
        _ => true,
    }
}

/// Antes de hacer nada: si el camino habla de un escritorio de un nodo que quien pide puede ver y eso allí no se hace, lo dice.
/// A quien no lo ve se le contesta como siempre.
pub(super) fn negar(c: &Contexto<'_>) -> Result<Option<Cambio>, Error> {
    let Some(id) = c.camino.get(1) else {
        return Ok(None);
    };
    if vale_en_nodo(c.camino)
        || de(c.bd, id)?.is_none()
        || escritorios::alcanzado(c.bd, c.persona, id, "ver")?.is_err()
    {
        return Ok(None);
    }
    Ok(Some(personas::conflicto(AUN_NO)))
}

/// La memoria que se reserva y la que se pregunta «¿cabe mañana?» es la del principal.
#[test]
fn lo_de_un_nodo_no_cuenta_en_la_memoria_del_principal() -> Result<(), Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch(include_str!("puesta.sql"))?;
    bd.execute_batch(include_str!("../escritura/propias.sql"))?;
    bd.execute_batch(
        "PRAGMA foreign_keys=OFF;
        INSERT INTO personas(id,usuario,nombre,rol,grupo,categoria,clave,activa,creado) VALUES(9,'ana','Ana','alumno','A','general','',1,0);
        INSERT INTO despliegues(id,nombre,dueno,categoria,creado) VALUES('d','Clase',9,'general',0);
        INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,visto,despliegue)
            VALUES('a','A',9,'p','ua','va',2048,1,'aislada','listo',0,20,'d'),('n','N',9,'p','un','vn',4096,1,'aislada','listo',0,10,'d');
        INSERT INTO nodo_escritorios(escritorio,nodo,uuid,volumen,encender) VALUES('n',1,'un','vn',0);
        INSERT OR IGNORE INTO recursos VALUES('memoria','Memoria del servidor','',0,0,1,0);
        INSERT INTO tandas(id,origen,de,hora,creado) VALUES(1,'reserva',1,0,0);
        INSERT INTO tanda_puestos(tanda,escritorio,hecho) VALUES(1,'a',1),(1,'n',1);",
    )?;
    let ids = |l: Vec<cabe::Maquina>| l.into_iter().map(|x| x.id).collect::<Vec<_>>();
    // «¿Cabe mañana?»: lo que enciende un horario y lo de un despliegue.
    let horario = ["a", "n"].into_iter().map(str::to_owned);
    assert_eq!(ids(cabe::maquinas(&bd, horario)?), ["a"]);
    assert_eq!(ids(cabe::del_despliegue(&bd, "general/A")?), ["a"]);
    // Tandas: lo del nodo ni gasta la reserva ni se frena por ella.
    assert!(tandas::cabe_en_reserva(&bd, 1, "a", 1024, 3072)?);
    assert!(!tandas::cabe_en_reserva(&bd, 1, "a", 2048, 3072)?);
    assert!(tandas::cabe_en_reserva(&bd, 1, "n", 999_999, 3072)?);
    // Hacer sitio a una clase: aunque el del nodo lleve más sin usarse, no se apaga ni cuenta.
    let libre = encendido::memoria()?;
    bd.execute(
        "INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,sitio,creado)
         VALUES('s','memoria','Clase',1,'general','grupo','general/B',?1,100,9000,0,1,0)",
        [libre],
    )?;
    let (_, sobran) = reservas::sobran(&bd, 100., |_| Ok(false))?;
    assert_eq!(sobran, ["a"]);
    // Prorrogar: lo que un horario vaya a iniciar en otro servidor no quita sitio en el principal.
    bd.execute_batch(
        "DELETE FROM reservas;
        UPDATE escritorios SET estado='apagado',ram=1000000000 WHERE id='n';
        INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
            VALUES('c','C',9,'p','uc','vc',1000000000,1,'aislada','apagado',0);",
    )?;
    let viene = |id: &str| {
        let arranques = [(150., vec![id.to_owned()])];
        reservas::sin_sitio(&bd, "a", 100., 200., &arranques)
    };
    assert!(viene("c")?.is_some(), "uno del principal sí cuenta");
    assert_eq!(viene("n")?, None);
    Ok(())
}

#[test]
fn en_un_nodo_solo_vale_lo_apuntado() {
    for bien in [
        "escritorios/a",
        "escritorios/a/apagar",
        "escritorios/a/restaurar",
        "escritorios/a/suspender",
        "escritorios/a/descartar",
        "discos/a",
        "discos/a/puntos",
        "discos/a/puntos/b/volver",
        "discos/a/automaticos",
        "escritorios/a/miniatura",
        "equipos/a",
        "entradas/a",
    ] {
        assert!(vale_en_nodo(&bien.split('/').collect::<Vec<_>>()), "{bien}");
    }
    for mal in [
        "escritorios/a/lo-que-venga",
        "discos/a/ampliar",
        "discos/a/publicar",
        "entradas/a/web",
        "visores/a/rdp",
        "hora-punta/a",
        "windows/a/cd",
    ] {
        assert!(!vale_en_nodo(&mal.split('/').collect::<Vec<_>>()), "{mal}");
    }
}
/// MiB de todos los escritorios de cada nodo (el 0 es el principal), estén encendidos o no.
fn asignada(bd: &Connection, salvo: &str) -> Result<HashMap<i64, i64>, Error> {
    let mut s = bd.prepare(&format!(
        "SELECT coalesce(n.nodo,0),sum{} FROM escritorios e LEFT JOIN nodo_escritorios n ON n.escritorio=e.id
         WHERE e.id<>? AND e.estado<>'papelera' GROUP BY 1",
        minimas::COSTE
    ))?;
    let l = s.query_map([salvo], |r| Ok((r.get(0)?, r.get(1)?)))?;
    Ok(l.collect::<rusqlite::Result<_>>()?)
}
/// Elige el nodo de un escritorio recién apuntado. Sin nodos dados de alta no hace nada.
pub(super) fn colocar(
    c: &Contexto<'_>,
    id: &str,
    uuid: &str,
    volumen: &str,
) -> Result<Option<Cambio>, Error> {
    let forzado = c.datos["nodo"]
        .as_i64()
        .or_else(|| c.datos["nodo"].as_str()?.parse().ok());
    let nodos: Vec<(i64, i64, bool, bool)> = {
        let mut s =
            c.bd.prepare("SELECT id,ram,mantenimiento,identidad<>'' FROM nodos ORDER BY id")?;
        let l = s.query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?;
        l.collect::<rusqlite::Result<_>>()?
    };
    let no = |m: &str| Ok(Some(Cambio::fallo(StatusCode::CONFLICT, m)));
    let Some(red) = c.motor.red().filter(|_| !nodos.is_empty()) else {
        return match forzado {
            Some(n) if n != 0 => no("Ese servidor no existe."),
            _ => Ok(None),
        };
    };
    if forzado.is_some() && c.persona.rol != Rol::Admin {
        return Ok(Some(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Solo administración elige el servidor.",
        )));
    }
    if solo_principal(c.bd, id)? {
        return match forzado {
            Some(n) if n != 0 => no(SOLO_PRINCIPAL),
            _ => Ok(None),
        };
    }
    let asignada = asignada(c.bd, id)?;
    let de = |n: i64| asignada.get(&n).copied().unwrap_or_default();
    let mut sitios = vec![reparto::Sitio {
        id: 0,
        ram: encendido::memoria()?,
        asignada: de(0),
        disco: c.motor.espacio()?.1,
        vale: true,
    }];
    for (n, ram, mantenimiento, confirmado) in nodos {
        let v = red.vista(n);
        sitios.push(reparto::Sitio {
            id: n,
            ram: if ram > 0 {
                ram
            } else {
                v.ram_total - PARA_EL_NODO
            },
            asignada: de(n),
            disco: v.disco_libre,
            vale: v.conectado && confirmado && !mantenimiento,
        });
    }
    let n = match reparto::elegir(&sitios, forzado) {
        Ok(n) => n,
        Err(m) => return no(m),
    };
    if n != 0 {
        c.bd.execute(
            "INSERT INTO nodo_escritorios(escritorio,nodo,uuid,volumen) VALUES(?,?,?,?)",
            params![id, n, uuid, volumen],
        )?;
        red.apuntar(n, uuid, volumen);
    }
    Ok(None)
}
/// La cuenta de memoria de un nodo al encender.
pub(super) fn permitir(
    c: &Contexto<'_>,
    id: &str,
    nodo: i64,
    ram: i64,
    usada: i64,
    pendiente: i64,
) -> Result<Option<String>, Error> {
    let v = c.motor.red().map(|r| r.vista(nodo)).unwrap_or_default();
    if !v.conectado {
        return Ok(Some(SIN_CONEXION.into()));
    }
    // Se le puede haber añadido después de crearlo.
    if solo_principal(c.bd, id)? {
        return Ok(Some(SOLO_PRINCIPAL.into()));
    }
    let tope: i64 =
        c.bd.query_row("SELECT ram FROM nodos WHERE id=?", [nodo], |r| r.get(0))?;
    let tope = if tope > 0 {
        tope
    } else {
        v.ram_total - PARA_EL_NODO
    };
    if usada + ram > tope {
        return Ok(Some(
            "No queda memoria en su servidor para otro escritorio. Para alguno e inténtalo de nuevo."
                .into(),
        ));
    }
    if v.ram_libre - pendiente - ram < DE_SOBRA {
        return Ok(Some(
            "Su servidor va justo de memoria ahora mismo. Apaga algún escritorio.".into(),
        ));
    }
    if v.disco_libre < 2 * motor::GIB {
        return Ok(Some("Su servidor no tiene sitio en disco.".into()));
    }
    Ok(None)
}

// Administración. Ninguna petición habla con el nodo: apunta o lee lo que el hilo ha visto.

pub(super) fn ruta(metodo: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    Some(match (metodo, camino) {
        (&Method::GET | &Method::HEAD, ["nodos"]) => Ruta::nueva(Rol::Admin, ver),
        (&Method::POST, ["nodos"]) => Ruta::nueva(Rol::Admin, alta),
        (&Method::POST, ["nodos", n]) if numero(n) => Ruta::nueva(Rol::Admin, cambiar),
        (&Method::POST, ["nodos", n, "confirmar"]) if numero(n) => {
            Ruta::nueva(Rol::Admin, confirmar)
        }
        (&Method::DELETE, ["nodos", n]) if numero(n) => Ruta::nueva(Rol::Admin, quitar),
        _ => return None,
    })
}
/// La huella de una línea de `known_hosts`, como la enseña `ssh-keygen -l`.
fn huella(linea: &str) -> String {
    use base64ct::{Base64, Base64Unpadded, Encoding};
    linea
        .split_whitespace()
        .nth(2)
        .and_then(|b| Base64::decode_vec(b).ok())
        .map(|b| {
            format!(
                "SHA256:{}",
                Base64Unpadded::encode_string(&Sha256::digest(b))
            )
        })
        .unwrap_or_default()
}
fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let red = c.motor.red().cloned().ok_or("Falta la red de nodos.")?;
    let asignada = asignada(c.bd, "")?;
    let mut s = c.bd.prepare(
        "SELECT n.id,n.nombre,n.direccion,n.identidad,n.mantenimiento,n.ram,
         (SELECT count(*) FROM nodo_escritorios x WHERE x.nodo=n.id) FROM nodos n ORDER BY n.id",
    )?;
    let mut l = s.query([])?;
    let mut nodos = vec![];
    while let Some(f) = l.next()? {
        let (id, identidad, mantenimiento): (i64, String, bool) = (f.get(0)?, f.get(3)?, f.get(4)?);
        let v = red.vista(id);
        let presenta = !v.identidad_vista.is_empty();
        let estado = if v.conectado {
            if mantenimiento {
                "mantenimiento"
            } else {
                "conectado"
            }
        } else if presenta && identidad.is_empty() {
            "por-confirmar"
        } else if presenta {
            "identidad"
        } else if v.mirado {
            "sin-conexion"
        } else {
            "conectando"
        };
        let marca = if v.clave_vista.is_empty() {
            v.identidad_vista.clone()
        } else {
            huella(&v.clave_vista)
        };
        let copias: Vec<Value> = red
            .dentro()
            .copias
            .iter()
            .filter(|((n, _), _)| *n == id)
            .map(|((_, volumen), x)| {
                let total = x.total.load(Ordering::SeqCst).max(1);
                json!({"disco":volumen,"hecho":(x.llevo.load(Ordering::SeqCst) * 100 / total).min(100)})
            })
            .collect();
        nodos.push(json!({"id":id,"nombre":f.get::<_,String>(1)?,"direccion":f.get::<_,String>(2)?,"estado":estado,
            "aviso":v.aviso,"detalle":v.detalle,"mantenimiento":mantenimiento,"huella":marca,"ram":f.get::<_,i64>(5)?,"ram_total":v.ram_total,
            "ram_asignada":asignada.get(&id),"disco_total":v.disco_total,"disco_libre":v.disco_libre,"cpus":v.cpus,
            "miradas":v.miradas,"escritorios":f.get::<_,i64>(6)?,"encendidos":v.vivos.len(),"copias":copias}));
    }
    let clave = std::fs::read_to_string(red.carpeta.join("clave.pub")).unwrap_or_default();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"nodos":nodos,"clave":clave.trim(),"principal":{"ram":encendido::memoria()?,"ram_asignada":asignada.get(&0)}}),
        None,
    ))
}
const MALA_DIRECCION: &str = "La dirección se escribe usuario@servidor o usuario@servidor:puerto.";
/// La línea de `known_hosts` confirmada, con la clave de siempre y el nombre de la dirección nueva.
fn clave_en(linea: &str, direccion: &str) -> String {
    let (Some((quien, puerto)), Some((_, resto))) =
        (enlace::partes(direccion), linea.split_once(' '))
    else {
        return linea.to_owned();
    };
    let servidor = quien.split_once('@').map_or(quien, |(_, s)| s);
    if puerto == 22 {
        format!("{servidor} {resto}")
    } else {
        format!("[{servidor}]:{puerto} {resto}")
    }
}
#[test]
fn la_clave_confirmada_sigue_a_la_direccion() {
    let antes = "|1|sal|resumen ssh-ed25519 AAAA";
    assert_eq!(
        clave_en(antes, "n@otro:2222"),
        "[otro]:2222 ssh-ed25519 AAAA"
    );
    assert_eq!(clave_en(antes, "n@10.0.0.9"), "10.0.0.9 ssh-ed25519 AAAA");
    assert_eq!(clave_en("", "n@otro"), "");
}
fn nombre_y_direccion(c: &Contexto<'_>) -> Result<Result<(String, String), Cambio>, Error> {
    let texto = |k: &str| c.datos[k].as_str().unwrap_or_default().trim().to_owned();
    let (nombre, direccion) = (texto("nombre"), texto("direccion"));
    let mal = |m: &str| Ok(Err(Cambio::fallo(StatusCode::BAD_REQUEST, m)));
    if nombre.is_empty() || nombre.chars().count() > 40 {
        return mal("Ponle un nombre de 40 letras como mucho.");
    }
    if !enlace::vale(&direccion) {
        return mal(MALA_DIRECCION);
    }
    Ok(Ok((nombre, direccion)))
}
fn ram(c: &Contexto<'_>) -> Option<i64> {
    match &c.datos["ram"] {
        Value::Null => Some(0),
        v => v.as_i64().filter(|n| (0..=16 << 20).contains(n)),
    }
}
fn alta(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let red = c.motor.red().cloned().ok_or("Falta la red de nodos.")?;
    let (nombre, direccion) = match nombre_y_direccion(c)? {
        Ok(x) => x,
        Err(f) => return Ok(f),
    };
    let Some(ram) = ram(c) else {
        return Ok(Cambio::fallo(StatusCode::BAD_REQUEST, "Memoria no válida."));
    };
    if c.bd
        .prepare("SELECT 1 FROM nodos WHERE nombre=? OR direccion=?")?
        .exists([&nombre, &direccion])?
    {
        return Ok(Cambio::fallo(
            StatusCode::CONFLICT,
            "Ya hay un servidor con ese nombre o esa dirección.",
        ));
    }
    if !direccion.starts_with("prueba:") {
        enlace::clave_publica(&red.carpeta)?;
    }
    c.bd.execute(
        "INSERT INTO nodos(nombre,direccion,ram,creado) VALUES(?,?,?,?)",
        params![nombre, direccion, ram, c.ahora],
    )?;
    let id = c.bd.last_insert_rowid();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true,"id":id}),
        Some(format!("Da de alta el servidor «{nombre}»")),
    ))
}
fn este(c: &Contexto<'_>) -> Result<Option<(i64, String)>, Error> {
    let id: i64 = c.camino[1].parse()?;
    Ok(c.bd
        .query_row("SELECT nombre FROM nodos WHERE id=?", [id], |r| {
            Ok((id, r.get(0)?))
        })
        .optional()?)
}
fn no_existe() -> Result<Cambio, Error> {
    Ok(Cambio::fallo(
        StatusCode::NOT_FOUND,
        "Ese servidor no existe.",
    ))
}
fn cambiar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some((id, nombre)) = este(c)? else {
        return no_existe();
    };
    if let Some(m) = c.datos["mantenimiento"].as_bool() {
        c.bd.execute(
            "UPDATE nodos SET mantenimiento=? WHERE id=?",
            params![m, id],
        )?;
    }
    if !c.datos["ram"].is_null() {
        let Some(n) = ram(c) else {
            return Ok(Cambio::fallo(StatusCode::BAD_REQUEST, "Memoria no válida."));
        };
        c.bd.execute("UPDATE nodos SET ram=? WHERE id=?", params![n, id])?;
    }
    // El mismo servidor en otro sitio (por ejemplo, ha cambiado su IP): se le exige la misma clave e identidad.
    if let Some(d) = c.datos["direccion"].as_str().map(str::trim) {
        if !enlace::vale(d) {
            return Ok(Cambio::fallo(StatusCode::BAD_REQUEST, MALA_DIRECCION));
        }
        if c.bd
            .prepare("SELECT 1 FROM nodos WHERE direccion=? AND id<>?")?
            .exists(params![d, id])?
        {
            return Ok(Cambio::fallo(
                StatusCode::CONFLICT,
                "Ya hay un servidor con esa dirección.",
            ));
        }
        let clave: String =
            c.bd.query_row("SELECT clave FROM nodos WHERE id=?", [id], |r| r.get(0))?;
        c.bd.execute(
            "UPDATE nodos SET direccion=?,clave=? WHERE id=?",
            params![d, clave_en(&clave, d), id],
        )?;
    }
    Ok(Cambio::bien(&format!("Cambia el servidor «{nombre}»")))
}
/// Administración da por bueno lo que presenta ahora. Tiene que repetirlo para no confirmar lo que no ha visto.
fn confirmar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some((id, nombre)) = este(c)? else {
        return no_existe();
    };
    let red = c.motor.red().cloned().ok_or("Falta la red de nodos.")?;
    let v = red.vista(id);
    let marca = if v.clave_vista.is_empty() {
        v.identidad_vista.clone()
    } else {
        huella(&v.clave_vista)
    };
    if v.identidad_vista.is_empty() || c.datos["huella"].as_str() != Some(&marca) {
        return Ok(Cambio::fallo(
            StatusCode::CONFLICT,
            "Vuelve a mirar el servidor: lo que presenta ha cambiado o aún no ha contestado.",
        ));
    }
    if c.bd
        .prepare("SELECT 1 FROM nodos WHERE identidad=? AND id<>?")?
        .exists(params![v.identidad_vista, id])?
    {
        return Ok(Cambio::fallo(
            StatusCode::CONFLICT,
            "Ese servidor ya está dado de alta con otro nombre.",
        ));
    }
    c.bd.execute(
        "UPDATE nodos SET identidad=?,clave=? WHERE id=?",
        params![v.identidad_vista, v.clave_vista, id],
    )?;
    // Puede ser otra máquina: ninguna copia de plantilla se da por buena.
    c.bd.execute("DELETE FROM nodo_plantillas WHERE nodo=?", [id])?;
    Ok(Cambio::bien(&format!(
        "Confirma la identidad del servidor «{nombre}»"
    )))
}
fn quitar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some((id, nombre)) = este(c)? else {
        return no_existe();
    };
    if c.bd
        .prepare("SELECT 1 FROM nodo_escritorios WHERE nodo=?")?
        .exists([id])?
    {
        return Ok(Cambio::fallo(
            StatusCode::CONFLICT,
            "Aún tiene escritorios. Ponlo en mantenimiento y elimínalos antes de quitarlo.",
        ));
    }
    c.bd.execute("DELETE FROM nodos WHERE id=?", [id])?;
    Ok(Cambio::bien(&format!("Quita el servidor «{nombre}»")))
}

#[test]
fn la_memoria_asignada_se_cuenta_por_nodo() -> Result<(), Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch("CREATE TABLE escritorios(id TEXT PRIMARY KEY, ram INTEGER, estado TEXT);")?;
    bd.execute_batch(tablas())?;
    bd.execute_batch(
        "INSERT INTO nodos(id,nombre,direccion,creado) VALUES(1,'uno','a@b',1);
         INSERT INTO escritorios VALUES('a',1024,'listo'),('b',2048,'apagado'),('c',4096,'apagado'),('d',8192,'papelera'),('e',512,'creando');
         INSERT INTO nodo_escritorios(escritorio,nodo,uuid,volumen) VALUES('b',1,'u-b','v-b'),('c',1,'u-c','v-c'),('d',1,'u-d','v-d');",
    )?;
    let todo = asignada(&bd, "")?;
    assert_eq!((todo.get(&0), todo.get(&1)), (Some(&1600), Some(&6144)));
    assert_eq!(asignada(&bd, "c")?.get(&1), Some(&2048));
    // Lo que estaba en marcha sigue contando como tal hasta que su nodo diga otra cosa.
    bd.execute("UPDATE escritorios SET estado='listo' WHERE id='b'", [])?;
    let red = Red::abrir(&bd, PathBuf::new())?;
    assert_eq!(
        (red.nodo("u-b"), red.nodo("v-c"), red.nodo("u-a")),
        (Some(1), Some(1), None)
    );
    assert_eq!(red.vista(1).vivos, BTreeSet::from(["u-b".to_owned()]));
    assert!(matches!(red.enlace("u-b"), Some(Err(SIN_CONEXION))) && red.enlace("u-a").is_none());
    Ok(())
}

#[test]
fn las_cifras_de_un_nodo_se_acotan() {
    use serde_json::json;
    let todas = [
        json!(-1),
        json!(i64::MIN),
        json!("7"),
        json!(null),
        json!(1.5),
    ];
    assert!(todas.iter().all(|v| cifra(v) == 0));
    assert_eq!(cifra(&json!(4096)), 4096);
    assert!(
        [json!(i64::MAX), json!(u64::MAX)]
            .iter()
            .all(|v| cifra(v) == 1 << 50)
    );
}
