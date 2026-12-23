//! Servidor SSH del portal: `ssh -p PUERTO <escritorio>@portal`. Sabe quién es por su clave pública y une cada canal con otro dentro del
//! escritorio. Nada abre puertos en el portal ni llega a sus archivos.
use super::*;
use estancia::Estancia;
use permisos::{Modo, Que, Viva, con, contexto, de_numero, exigir, permite};
use russh::{
    Channel, ChannelId, ChannelMsg, ChannelOpenFailure, ChannelReadHalf, ChannelWriteHalf,
    Disconnect, MethodKind, MethodSet, Pty, Sig, SshId,
    keys::{Algorithm, HashAlg, PrivateKey, PublicKey, ssh_key::LineEnding},
    server::{
        self, Auth, ChannelOpenHandle, Handle, Msg, PublicKeyOffer, Session, VerifiedPublicKey,
    },
};
use sesion::consultas::filas;
use std::{collections::VecDeque, net::IpAddr, sync::atomic::AtomicBool};
use tokio::{
    net::TcpStream,
    sync::OwnedSemaphorePermit,
    time::{sleep, timeout},
};

const TOTAL: usize = 300;
const POR_IP: usize = 120;
const POR_PERSONA: usize = 20;
/// Entre consolas, órdenes y túneles.
const CANALES: usize = 60;
const SESIONES: usize = 20;
const FALLOS: usize = 60;
/// Órdenes, variables y demás de un canal, que esperan en memoria a que la máquina conteste. La ventana solo mide los datos.
const PEDIDO: usize = 512 * 1024;
const MINUTO: Duration = Duration::from_secs(60);
const IDENTIFICARSE: Duration = Duration::from_secs(20);
const NO_CONTESTA: &str = "El escritorio no contesta. Vuelve a probar en un momento.";

static HUELLA: Mutex<Option<String>> = Mutex::new(None);
/// Con la que el portal se da a conocer, si está escuchando.
pub(in crate::solo) fn huella() -> Option<String> {
    coger(&HUELLA).clone()
}

/// Se crea una vez: si cambiara, los programas de todo el mundo avisarían de un engaño.
fn clave_propia(ruta: &Path) -> Result<PrivateKey, Error> {
    use std::{io::Write, os::unix::fs::OpenOptionsExt};
    if !ruta.exists() {
        let mut k = PrivateKey::random(&mut rand::rng(), Algorithm::Ed25519)?;
        k.set_comment("pupitre");
        let aparte = ruta.with_file_name("clave-ssh.nueva");
        let _ = std::fs::remove_file(&aparte);
        let mut f = File::options()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(&aparte)?;
        f.write_all(k.to_openssh(LineEnding::LF)?.as_bytes())?;
        f.sync_all()?;
        std::fs::rename(aparte, ruta)?;
    }
    Ok(PrivateKey::from_openssh(std::fs::read_to_string(ruta)?)?)
}

pub(super) struct Puerta {
    portal: Weak<PortalSolo>,
    vivas: Mutex<Vec<Weak<Conexion>>>,
    fallos: Mutex<HashMap<IpAddr, VecDeque<Instant>>>,
    corte: CancellationToken,
}
impl Puerta {
    pub async fn abrir(portal: &Arc<PortalSolo>) -> Res<Arc<Self>> {
        let puerto = config().ssh;
        let oye = TcpListener::bind((config().donde.as_str(), puerto)).await;
        let oye = oye.map_err(|_| {
            let t = format!("No se puede usar el puerto {puerto}: lo ocupa otro programa.");
            Problema::nuevo(409, t)
        })?;
        let ruta = portal.pantallas.with_file_name("clave-ssh");
        let clave = tokio::task::spawn_blocking(move || clave_propia(&ruta)).await??;
        *coger(&HUELLA) = Some(clave.public_key().fingerprint(HashAlg::Sha256).to_string());
        let mut ajustes = server::Config::default();
        ajustes.server_id = SshId::Standard("SSH-2.0-Pupitre".into());
        ajustes.methods = MethodSet::from(&[MethodKind::PublicKey][..]);
        ajustes.auth_rejection_time = Duration::from_millis(200);
        ajustes.auth_rejection_time_initial = Some(Duration::ZERO);
        ajustes.keys = vec![clave];
        // Muchos trozos pequeños no deben parar la conexión entera: quien limita es la ventana de cada canal.
        ajustes.channel_buffer_size = 4096;
        ajustes.max_auth_attempts = 8;
        ajustes.inactivity_timeout = None;
        ajustes.keepalive_interval = Some(Duration::from_secs(20));
        ajustes.keepalive_max = 3;
        ajustes.nodelay = true;
        let yo = Arc::new(Self {
            portal: Arc::downgrade(portal),
            vivas: Default::default(),
            fallos: Default::default(),
            corte: CancellationToken::new(),
        });
        tokio::spawn(yo.clone().escuchar(oye, Arc::new(ajustes)));
        Ok(yo)
    }
    pub fn cerrar(&self) {
        self.corte.cancel();
        *coger(&HUELLA) = None;
        for c in self.abiertas() {
            c.echar("Se ha cerrado la entrada por SSH.");
        }
    }
    fn abiertas(&self) -> Vec<Arc<Conexion>> {
        let mut l = coger(&self.vivas);
        l.retain(|x| x.strong_count() > 0);
        let todas = l.iter().filter_map(Weak::upgrade);
        todas.filter(|c| !c.fin.is_cancelled()).collect()
    }
    // Adivinar una clave es imposible; el freno es para que nadie tenga al portal ocupado. Un aula entera puede llegar desde una dirección.
    fn fallo(&self, ip: IpAddr) {
        let mut l = coger(&self.fallos);
        if l.len() > 2000 {
            l.clear();
        }
        let suyos = l.entry(ip).or_default();
        if suyos.len() == FALLOS {
            suyos.pop_front();
        }
        suyos.push_back(Instant::now());
    }
    fn frenada(&self, ip: IpAddr) -> bool {
        coger(&self.fallos)
            .get(&ip)
            .is_some_and(|l| l.len() == FALLOS && l.front().is_some_and(|t| t.elapsed() < MINUTO))
    }
    async fn escuchar(self: Arc<Self>, oye: TcpListener, ajustes: Arc<server::Config>) {
        loop {
            let llega = tokio::select! {
                () = self.corte.cancelled() => return,
                x = oye.accept() => x,
            };
            let Ok((cliente, ip)) = llega else {
                sleep(Duration::from_millis(100)).await;
                continue;
            };
            let ip = ip.ip().to_canonical();
            let l = self.abiertas();
            if self.frenada(ip)
                || l.len() >= TOTAL
                || l.iter().filter(|x| x.ip == ip).count() >= POR_IP
            {
                continue;
            }
            let c = Arc::new(Conexion {
                portal: self.portal.clone(),
                ip,
                quien: OnceLock::new(),
                destino: OnceLock::new(),
                manda: OnceLock::new(),
                viva: OnceLock::new(),
                dentro: Default::default(),
                fin: CancellationToken::new(),
                fallada: AtomicBool::new(false),
                turnos: Arc::new(Semaphore::new(CANALES)),
                sesiones: Arc::new(Semaphore::new(SESIONES)),
            });
            coger(&self.vivas).push(Arc::downgrade(&c));
            tokio::spawn(self.clone().servir(ajustes.clone(), cliente, c));
        }
    }
    async fn servir(
        self: Arc<Self>,
        ajustes: Arc<server::Config>,
        cliente: TcpStream,
        c: Arc<Conexion>,
    ) {
        let _ = cliente.set_nodelay(true);
        let entrada = Entrada {
            c: c.clone(),
            puerta: self.clone(),
            canales: HashMap::new(),
        };
        let vida = async {
            let abre = server::start_stream(ajustes, cliente, entrada);
            if let Ok(Ok((manda, sesion))) = timeout(IDENTIFICARSE, abre).await {
                let _ = c.manda.set(manda);
                let _ = sesion.await;
            }
        };
        let tarda = async {
            sleep(IDENTIFICARSE).await;
            if c.quien.get().is_some() {
                std::future::pending::<()>().await;
            }
        };
        tokio::select! {
            () = vida => (),
            () = tarda => (),
            () = c.fin.cancelled() => (),
        }
        c.fin.cancel();
        if c.fallada.load(SeqCst) && c.quien.get().is_none() {
            self.fallo(c.ip);
        }
    }
}

struct Conexion {
    portal: Weak<PortalSolo>,
    ip: IpAddr,
    /// Persona y clave con la que ha entrado.
    quien: OnceLock<(i64, i64)>,
    destino: OnceLock<String>,
    manda: OnceLock<Handle>,
    /// Mientras no diga a qué escritorio va, también se vigila su clave.
    viva: OnceLock<Arc<Viva>>,
    dentro: tokio::sync::Mutex<Option<(Maquina, Estancia)>>,
    fin: CancellationToken,
    fallada: AtomicBool,
    turnos: Arc<Semaphore>,
    sesiones: Arc<Semaphore>,
}

/// El identificador, su nombre si solo hay uno, o usuario.nombre.
fn cual(bd: &Connection, p: &Persona, destino: &str) -> Res<String> {
    use lista_entradas::{nombre_ssh, sencillo};
    let quiere = destino.to_lowercase();
    let (donde, mut args) = fichas_entradas::alcance_persona(p);
    args.push(p.id.into());
    let l = filas(
        bd,
        &format!(
            "SELECT e.id,e.nombre,e.dueno,p.usuario FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.estado<>'papelera' AND {donde} ORDER BY e.dueno<>?,p.usuario,e.creado"
        ),
        rusqlite::params_from_iter(args),
    )?;
    let nombre = |e: &Value| sencillo(e["nombre"].as_str().unwrap_or_default());
    let mio = |e: &Value| e["dueno"] == p.id;
    let mut cuales: Vec<&Value> = l.iter().filter(|e| e["id"] == quiere.as_str()).collect();
    if cuales.is_empty() {
        for e in &l {
            if nombre_ssh(e)?.to_lowercase() == quiere {
                cuales.push(e);
            }
        }
    }
    if cuales.is_empty() {
        cuales = l.iter().filter(|e| mio(e) && nombre(e) == quiere).collect();
    }
    if let [e] = cuales[..] {
        return Ok(e["id"].as_str().unwrap_or_default().to_owned());
    }
    let mios: Vec<_> = l.iter().filter(|e| mio(e)).collect();
    let mut texto = if cuales.is_empty() {
        "No tienes ningún escritorio con ese nombre."
    } else {
        "Tienes varios escritorios con ese nombre."
    }
    .to_owned();
    if !mios.is_empty() {
        texto += " Pon delante de la @ uno de estos:";
    }
    for e in mios.iter().take(30) {
        let n = nombre(e);
        let unico = !n.is_empty() && mios.iter().filter(|x| nombre(x) == n).count() == 1;
        let id = e["id"].as_str().unwrap_or_default();
        texto += &format!("\n  {}", if unico { &n } else { id });
    }
    no(404, texto)
}

impl Conexion {
    fn echar(self: &Arc<Self>, motivo: &'static str) {
        let c = self.clone();
        tokio::spawn(async move {
            // Si el otro extremo no lee, no se le espera.
            let _ = timeout(Duration::from_secs(2), async {
                if let Some(h) = c.manda.get() {
                    let por = Disconnect::ByApplication;
                    let _ = h.disconnect(por, motivo.into(), String::new()).await;
                }
                c.fin.cancelled().await;
            })
            .await;
            c.fin.cancel();
        });
    }
    fn vigilar(self: &Arc<Self>, v: &Arc<Viva>) {
        if let Some(p) = self.portal.upgrade() {
            p.entradas.apuntar(v);
        }
        let (c, v) = (Arc::downgrade(self), v.clone());
        let fin = self.fin.clone();
        tokio::spawn(async move {
            tokio::select! {
                () = fin.cancelled() => (),
                () = v.fin.cancelled() => if let Some(c) = c.upgrade() {
                    c.echar(v.motivo.get().copied().unwrap_or("Se ha retirado el permiso."));
                },
            }
        });
    }

    /// La conexión hacia dentro. La primera vez comprueba el permiso y lo apunta; desde entonces se vigila.
    async fn entrar(self: &Arc<Self>) -> Res<pupitre::tunel::Conexion> {
        let mut dentro = self.dentro.lock().await;
        let fuera = || Problema::nuevo(403, "Se ha retirado el permiso.");
        let portal = self.portal.upgrade().ok_or_else(fuera)?;
        let (persona, clave) = *self.quien.get().ok_or_else(fuera)?;
        let maquina = match &*dentro {
            Some((_, e)) if e.viva.fin.is_cancelled() => return Err(fuera()),
            Some((m, _)) => m.clone(),
            None => {
                let destino = self.destino.get().cloned().unwrap_or_default();
                let p = portal.clone();
                let (m, e) = tokio::task::spawn_blocking(move || -> Res<_> {
                    let mut estado = p.estado()?;
                    con(&mut estado, |bd, aula, _, ahora| {
                        let persona = de_numero(&p, bd, persona, ahora)?.ok_or_else(fuera)?;
                        let id = cual(bd, &persona, &destino)?;
                        contexto(&p, bd, aula, &persona, "", ahora, |c| {
                            aula::usar(c, &id, aula::Uso::Ver)?;
                            let m = permisos::existe(c.bd, &id)?;
                            exigir(c, &m, Modo::Ssh, true)?;
                            let usada = c.bd.execute(
                                "UPDATE claves_ssh SET usado=? WHERE id=? AND persona=?",
                                params![ahora, clave, persona.id],
                            )?;
                            if usada != 1 {
                                return Err(fuera());
                            }
                            let v = Viva::nueva(Que::Ssh(clave), persona.id, Some(m.clone()));
                            let e = Estancia::entrar(&p, c, &m, v, "Entra por SSH en")?;
                            Ok((m, e))
                        })
                    })
                })
                .await??;
                self.vigilar(&e.viva);
                *dentro = Some((m.clone(), e));
                m
            }
        };
        drop(dentro);
        Ok(portal.entradas.tuneles.conectar(&maquina.tunel()).await?)
    }
}

#[derive(Default)]
struct Pedido {
    empezado: bool,
    bytes: usize,
}
/// Lo que llega de una conexión. Solo contesta aquí lo inmediato: lo que tarda va en su propia tarea.
struct Entrada {
    c: Arc<Conexion>,
    puerta: Arc<Puerta>,
    /// Lo que ha pedido cada canal.
    canales: HashMap<ChannelId, Pedido>,
}
impl Entrada {
    /// (persona, clave), si esa clave es de alguien que ahora mismo puede entrar así.
    async fn de_clave(&self, k: &PublicKey, algoritmo: &Algorithm) -> Option<(i64, i64)> {
        // SHA-1 ya no vale para firmar.
        if matches!(algoritmo, Algorithm::Rsa { hash: None }) {
            return None;
        }
        let portal = self.c.portal.upgrade()?;
        let huella = k.fingerprint(HashAlg::Sha256).to_string();
        let mirar = move || -> Result<Option<(i64, i64)>, Error> {
            use rusqlite::OptionalExtension;
            let estado = portal.estado()?;
            let bd = &estado.bd.0;
            let sql = "SELECT persona,id FROM claves_ssh WHERE huella=?";
            let Some((persona, id)) = bd
                .query_row(sql, [huella], |f| Ok((f.get(0)?, f.get(1)?)))
                .optional()?
            else {
                return Ok(None);
            };
            let Some(p) = de_numero(&portal, bd, persona, segundos()?)? else {
                return Ok(None);
            };
            Ok(permite(bd, &p, Modo::Ssh)?.then_some((persona, id)))
        };
        let r = tokio::task::spawn_blocking(mirar).await.ok()?.ok()?;
        if r.is_none() {
            self.c.fallada.store(true, SeqCst);
        }
        r
    }
    /// Pasarse corta la conexión.
    fn gasta(&mut self, canal: ChannelId, n: usize) -> Result<(), russh::Error> {
        let p = self.canales.entry(canal).or_default();
        p.bytes += n;
        if p.bytes > PEDIDO {
            return Err(russh::Error::Inconsistent);
        }
        Ok(())
    }
    fn empezar(
        &mut self,
        canal: ChannelId,
        vale: bool,
        s: &mut Session,
    ) -> Result<(), russh::Error> {
        let p = self.canales.entry(canal).or_default();
        if vale && !std::mem::replace(&mut p.empezado, true) {
            s.channel_success(canal)
        } else {
            s.channel_failure(canal)
        }
    }
}
impl server::Handler for Entrada {
    type Error = russh::Error;

    async fn auth_publickey_offered(
        &mut self,
        _: &str,
        k: PublicKeyOffer<'_>,
    ) -> Result<Auth, Self::Error> {
        let suya = self.de_clave(k.public_key, k.algorithm).await;
        Ok(suya.map_or_else(Auth::reject, |_| Auth::Accept))
    }
    async fn auth_publickey(
        &mut self,
        destino: &str,
        k: VerifiedPublicKey<'_>,
    ) -> Result<Auth, Self::Error> {
        let Some(x) = self.de_clave(k.public_key, k.algorithm).await else {
            return Ok(Auth::reject());
        };
        let _ = self.c.quien.set(x);
        let _ = self.c.destino.set(destino.to_owned());
        Ok(Auth::Accept)
    }
    async fn auth_succeeded(&mut self, s: &mut Session) -> Result<(), Self::Error> {
        let Some((persona, clave)) = self.c.quien.get().copied() else {
            return Err(russh::Error::NotAuthenticated);
        };
        let suyas = self.puerta.abiertas();
        let suya = |x: &&Arc<Conexion>| x.quien.get().is_some_and(|q| q.0 == persona);
        if suyas.iter().filter(suya).count() > POR_PERSONA {
            let por = "Tienes demasiadas conexiones abiertas.";
            return s.disconnect(Disconnect::TooManyConnections, por, "");
        }
        let v = Viva::nueva(Que::Ssh(clave), persona, None);
        self.c.vigilar(&v);
        let _ = self.c.viva.set(v);
        Ok(())
    }

    async fn channel_open_session(
        &mut self,
        canal: Channel<Msg>,
        r: ChannelOpenHandle,
        _: &mut Session,
    ) -> Result<(), Self::Error> {
        let turnos = (
            self.c.sesiones.clone().try_acquire_owned(),
            self.c.turnos.clone().try_acquire_owned(),
        );
        let (Ok(sesion), Ok(turno)) = turnos else {
            r.reject(ChannelOpenFailure::ResourceShortage).await;
            return Ok(());
        };
        r.accept().await;
        tokio::spawn(sesion_ssh(self.c.clone(), canal, [sesion, turno]));
        Ok(())
    }
    async fn channel_open_direct_tcpip(
        &mut self,
        canal: Channel<Msg>,
        sitio: &str,
        puerto: u32,
        _: &str,
        _: u32,
        r: ChannelOpenHandle,
        _: &mut Session,
    ) -> Result<(), Self::Error> {
        let sitio = sitio.to_lowercase();
        let aqui = matches!(sitio.as_str(), "localhost" | "127.0.0.1" | "::1" | "")
            || self
                .c
                .destino
                .get()
                .is_some_and(|d| d.to_lowercase() == sitio);
        if !aqui || !(1..65536).contains(&puerto) {
            let por = "Los tuneles solo llegan al propio escritorio: usa localhost";
            r.reject(motivo(por.into())).await;
            return Ok(());
        }
        let Ok(turno) = self.c.turnos.clone().try_acquire_owned() else {
            r.reject(ChannelOpenFailure::ResourceShortage).await;
            return Ok(());
        };
        tokio::spawn(tunel(self.c.clone(), canal, puerto, r, turno));
        Ok(())
    }
    async fn channel_close(
        &mut self,
        canal: ChannelId,
        _: &mut Session,
    ) -> Result<(), Self::Error> {
        self.canales.remove(&canal);
        Ok(())
    }

    async fn pty_request(
        &mut self,
        canal: ChannelId,
        tipo: &str,
        _: u32,
        _: u32,
        _: u32,
        _: u32,
        modos: &[(Pty, u32)],
        s: &mut Session,
    ) -> Result<(), Self::Error> {
        self.gasta(canal, tipo.len() + size_of_val(modos))?;
        s.channel_success(canal)
    }
    async fn env_request(
        &mut self,
        canal: ChannelId,
        k: &str,
        v: &str,
        s: &mut Session,
    ) -> Result<(), Self::Error> {
        self.gasta(canal, k.len() + v.len())?;
        s.channel_success(canal)
    }
    async fn signal(
        &mut self,
        canal: ChannelId,
        que: Sig,
        _: &mut Session,
    ) -> Result<(), Self::Error> {
        match que {
            Sig::Custom(t) => self.gasta(canal, t.len()),
            _ => Ok(()),
        }
    }
    async fn x11_request(
        &mut self,
        canal: ChannelId,
        _: bool,
        a: &str,
        b: &str,
        _: u32,
        s: &mut Session,
    ) -> Result<(), Self::Error> {
        self.gasta(canal, a.len() + b.len())?;
        s.channel_failure(canal)
    }
    async fn shell_request(
        &mut self,
        canal: ChannelId,
        s: &mut Session,
    ) -> Result<(), Self::Error> {
        self.empezar(canal, true, s)
    }
    async fn exec_request(
        &mut self,
        canal: ChannelId,
        que: &[u8],
        s: &mut Session,
    ) -> Result<(), Self::Error> {
        self.gasta(canal, que.len())?;
        self.empezar(canal, true, s)
    }
    async fn subsystem_request(
        &mut self,
        canal: ChannelId,
        que: &str,
        s: &mut Session,
    ) -> Result<(), Self::Error> {
        self.gasta(canal, que.len())?;
        self.empezar(canal, que == "sftp", s)
    }
}

/// Prohibido, con un texto que el programa enseña.
fn motivo(reason: String) -> ChannelOpenFailure {
    ChannelOpenFailure::Other { code: 1, reason }
}

/// Acaba cuando ese lado cierra del todo. Quien solo deja de enviar puede seguir escuchando.
async fn cruzar<S>(oye: &mut ChannelReadHalf, habla: &ChannelWriteHalf<S>)
where
    S: From<(ChannelId, ChannelMsg)> + Send + Sync + 'static,
{
    while let Some(m) = oye.wait().await {
        let hecho = match m {
            ChannelMsg::Data { data } => habla.data_bytes(data).await,
            ChannelMsg::Eof => habla.eof().await,
            ChannelMsg::Close => return,
            _ => Ok(()),
        };
        if hecho.is_err() {
            // El otro ya no escucha. Lo que quede por llegar de él lo dice su lado.
            std::future::pending::<()>().await;
        }
    }
}

async fn tunel(
    c: Arc<Conexion>,
    canal: Channel<Msg>,
    puerto: u32,
    r: ChannelOpenHandle,
    _turno: OwnedSemaphorePermit,
) {
    let vida = async {
        let maquina = match c.entrar().await {
            Ok(m) => m,
            Err(p) => return r.reject(motivo(p.texto)).await,
        };
        let abre = maquina.channel_open_direct_tcpip("localhost", puerto, "127.0.0.1", 0);
        let Ok(otro) = abre.await else {
            return r.reject(ChannelOpenFailure::ConnectFailed).await;
        };
        r.accept().await;
        let ((mut oye, habla), (mut oye_dentro, habla_dentro)) = (canal.split(), otro.split());
        tokio::select! {
            () = cruzar(&mut oye, &habla_dentro) => (),
            () = cruzar(&mut oye_dentro, &habla) => (),
        }
        let _ = habla_dentro.close().await;
        let _ = habla.close().await;
    };
    tokio::select! {
        () = c.fin.cancelled() => (),
        () = vida => (),
    }
}

enum Orden {
    Consola,
    Ejecutar(Vec<u8>),
    Archivos,
}
type Pantalla = (String, [u32; 4], Vec<(Pty, u32)>);

async fn sesion_ssh(c: Arc<Conexion>, canal: Channel<Msg>, _turnos: [OwnedSemaphorePermit; 2]) {
    tokio::select! {
        () = c.fin.cancelled() => (),
        () = unir(&c, canal) => (),
    }
}

async fn unir(c: &Arc<Conexion>, mut canal: Channel<Msg>) {
    let mut pantalla: Option<Pantalla> = None;
    let mut variables = vec![];
    let mut acabado = false;
    let orden = loop {
        match canal.wait().await {
            Some(ChannelMsg::RequestPty {
                term,
                col_width,
                row_height,
                pix_width,
                pix_height,
                terminal_modes,
                ..
            }) => {
                let medidas = [col_width, row_height, pix_width, pix_height];
                pantalla = Some((term, medidas, terminal_modes));
            }
            Some(ChannelMsg::WindowChange {
                col_width,
                row_height,
                pix_width,
                pix_height,
            }) => {
                if let Some(p) = &mut pantalla {
                    p.1 = [col_width, row_height, pix_width, pix_height];
                }
            }
            Some(ChannelMsg::SetEnv {
                variable_name,
                variable_value,
                ..
            }) if variables.len() < 100 => variables.push((variable_name, variable_value)),
            Some(ChannelMsg::RequestShell { .. }) => break Orden::Consola,
            Some(ChannelMsg::Exec { command, .. }) => break Orden::Ejecutar(command),
            Some(ChannelMsg::RequestSubsystem { name, .. }) if name == "sftp" => {
                break Orden::Archivos;
            }
            Some(ChannelMsg::Eof) => acabado = true,
            None | Some(ChannelMsg::Close) => return,
            Some(_) => (),
        }
    };
    let id = canal.id();
    let otro = match c.entrar().await {
        Ok(m) => preparar(&m, orden, pantalla, variables)
            .await
            .ok_or_else(|| NO_CONTESTA.to_owned()),
        // Lo que ha fallado por dentro ya está en el registro del servidor.
        Err(p) if p.codigo.is_server_error() => Err(NO_CONTESTA.to_owned()),
        Err(p) => Err(p.texto),
    };
    let otro = match otro {
        Ok(x) => x,
        Err(por) => {
            let texto = format!("Pupitre: {por}\n").replace('\n', "\r\n");
            let _ = canal.extended_data_bytes(1, texto.into_bytes()).await;
            let _ = canal.exit_status(1).await;
            let _ = canal.eof().await;
            let _ = canal.close().await;
            return;
        }
    };
    let ((mut oye, habla), (mut oye_dentro, habla_dentro)) = (canal.split(), otro.split());
    if acabado {
        let _ = habla_dentro.eof().await;
    }
    let ida = async {
        while let Some(m) = oye.wait().await {
            let hecho = match m {
                ChannelMsg::Data { data } => habla_dentro.data_bytes(data).await,
                ChannelMsg::Eof => habla_dentro.eof().await,
                ChannelMsg::Signal { signal } => habla_dentro.signal(signal).await,
                ChannelMsg::WindowChange {
                    col_width,
                    row_height,
                    pix_width,
                    pix_height,
                } => {
                    habla_dentro
                        .window_change(col_width, row_height, pix_width, pix_height)
                        .await
                }
                ChannelMsg::Close => return,
                _ => Ok(()),
            };
            if hecho.is_err() {
                // La máquina ya no escucha. Lo que quede por llegar de ella lo dice el otro lado.
                std::future::pending::<()>().await;
            }
        }
    };
    let vuelta = async {
        let mut fin = None;
        while let Some(m) = oye_dentro.wait().await {
            let hecho = match m {
                ChannelMsg::Data { data } => habla.data_bytes(data).await,
                ChannelMsg::ExtendedData { data, ext } => {
                    habla.extended_data_bytes(ext, data).await
                }
                ChannelMsg::Eof => habla.eof().await,
                ChannelMsg::Close => break,
                m @ (ChannelMsg::ExitStatus { .. } | ChannelMsg::ExitSignal { .. }) => {
                    fin = Some(m);
                    Ok(())
                }
                _ => Ok(()),
            };
            if hecho.is_err() {
                return;
            }
        }
        match (fin, c.manda.get()) {
            (Some(ChannelMsg::ExitStatus { exit_status }), _) => {
                let _ = habla.exit_status(exit_status).await;
            }
            (
                Some(ChannelMsg::ExitSignal {
                    signal_name,
                    core_dumped,
                    error_message,
                    lang_tag,
                }),
                Some(h),
            ) => {
                let _ = h
                    .exit_signal_request(id, signal_name, core_dumped, error_message, lang_tag)
                    .await;
            }
            _ => {
                let _ = habla.exit_status(255).await;
            }
        }
    };
    tokio::select! {
        () = ida => (),
        () = vuelta => (),
    }
    let _ = habla_dentro.close().await;
    let _ = habla.close().await;
}

/// Pide dentro lo mismo que ha pedido la persona. Nada si la máquina no lo admite.
async fn preparar(
    m: &pupitre::tunel::Conexion,
    orden: Orden,
    pantalla: Option<Pantalla>,
    variables: Vec<(String, String)>,
) -> Option<Channel<russh::client::Msg>> {
    let mut canal = m.channel_open_session().await.ok()?;
    if let Some((term, [a, b, c, d], modos)) = pantalla {
        canal
            .request_pty(false, &term, a, b, c, d, &modos)
            .await
            .ok()?;
    }
    for (k, v) in variables {
        canal.set_env(false, k, v).await.ok()?;
    }
    match orden {
        Orden::Consola => canal.request_shell(true).await,
        Orden::Ejecutar(que) => canal.exec(true, que).await,
        Orden::Archivos => canal.request_subsystem(true, "sftp").await,
    }
    .ok()?;
    loop {
        match canal.wait().await? {
            ChannelMsg::Success => return Some(canal),
            ChannelMsg::Failure | ChannelMsg::Close => return None,
            _ => (),
        }
    }
}

#[test]
fn la_clave_del_portal_no_cambia() -> Result<(), Error> {
    use std::os::unix::fs::MetadataExt;
    let t = tempfile::tempdir()?;
    let ruta = t.path().join("clave-ssh");
    let a = clave_propia(&ruta)?;
    assert_eq!(ruta.metadata()?.mode() & 0o777, 0o600);
    assert_eq!(a.public_key(), clave_propia(&ruta)?.public_key());
    std::fs::write(&ruta, "rota")?;
    assert!(clave_propia(&ruta).is_err());
    assert_eq!(std::fs::read(&ruta)?, b"rota");
    Ok(())
}
