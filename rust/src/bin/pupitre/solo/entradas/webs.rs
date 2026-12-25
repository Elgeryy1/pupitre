//! La web que sirve un escritorio, vista con la sesión del portal. Cada una tiene su puerto, que es otro origen.
//! Se entra con un billete de un solo uso que se cambia por una galleta propia; la del portal aquí no vale.
use super::*;
use galletas::Tarro;
use http_body_util::Empty;
use hyper::{HeaderMap, body::Frame, client, ext::ReasonPhrase};
use paginas::{AQUI, pagina, poner};
use permisos::Viva;
use proxy::cab;
use tokio::{
    net::TcpStream,
    sync::{OwnedSemaphorePermit, oneshot},
    task::AbortHandle,
    time::{sleep, timeout},
};

const BILLETE: Duration = Duration::from_secs(30);
const OLVIDO: Duration = Duration::from_secs(12 * 3600);
const A_LA_VEZ: usize = 60;
const CONEXIONES: usize = 1024;
/// Billetes sin usar de una persona.
const POR_PERSONA: usize = 40;
const ABRIR: Duration = Duration::from_secs(15);

/// Una persona viendo una web. Mientras dure su sesión del portal, aquí están las galletas de esa web.
struct Visita {
    tarro: Arc<Mutex<Tarro>>,
    viva: Arc<Viva>,
}
/// Un puerto del portal, ocupado por un puerto de un escritorio.
pub(super) struct Hueco {
    pub fuera: u16,
    pub escritorio: String,
    pub dentro: u16,
    /// Cambia si el puerto pasa a ser de otro: lo que dejó la web de antes en un navegador no es para esta.
    sena: Mutex<String>,
    visitas: Mutex<HashMap<String, Visita>>,
    usado: Mutex<Instant>,
    corte: CancellationToken,
}
impl Hueco {
    fn ocupado(&self) -> bool {
        coger(&self.visitas)
            .values()
            .any(|v| coger(&v.tarro).activas > 0)
    }
    pub fn poner_sena(&self, sena: String) {
        *coger(&self.sena) = sena;
    }
}
struct Billete {
    vence: Instant,
    fuera: u16,
    viva: Arc<Viva>,
}

#[derive(Default)]
pub(super) struct Webs {
    huecos: Mutex<BTreeMap<u16, Arc<Hueco>>>,
    billetes: Mutex<HashMap<String, Billete>>,
    abriendo: tokio::sync::Mutex<()>,
}

impl Webs {
    fn soltar(&self, h: &Hueco) {
        coger(&self.huecos).remove(&h.fuera);
        h.corte.cancel();
        for (_, v) in coger(&h.visitas).drain() {
            v.viva.cortar("Se ha cerrado la web.");
        }
    }
    pub fn cerrar(&self) {
        let todos: Vec<_> = coger(&self.huecos).values().cloned().collect();
        for h in todos {
            self.soltar(&h);
        }
        coger(&self.billetes).clear();
    }
    pub fn repasar(&self) {
        let ahora = Instant::now();
        coger(&self.billetes).retain(|_, b| b.vence > ahora);
        let todos: Vec<_> = coger(&self.huecos).values().cloned().collect();
        for h in todos {
            coger(&h.visitas).retain(|_, v| {
                let t = coger(&v.tarro);
                t.activas > 0 || !v.viva.fin.is_cancelled() && t.usada.elapsed() < OLVIDO
            });
            if coger(&h.visitas).is_empty() && coger(&h.usado).elapsed().as_secs() > 1800 {
                self.soltar(&h);
            }
        }
    }

    /// El mismo puerto para la misma web siempre que se pueda. Si no quedan, el que lleve más tiempo sin usarse.
    pub async fn hueco(
        &self,
        portal: &Arc<PortalSolo>,
        escritorio: &str,
        dentro: u16,
    ) -> Res<Arc<Hueco>> {
        let _turno = self.abriendo.lock().await;
        let ya = |h: &&Arc<Hueco>| h.escritorio == escritorio && h.dentro == dentro;
        if let Some(h) = coger(&self.huecos).values().find(ya) {
            *coger(&h.usado) = Instant::now();
            return Ok(h.clone());
        }
        let p = portal.clone();
        let filas = tokio::task::spawn_blocking(move || -> Result<Vec<_>, Error> {
            Ok(p.estado()?
                .bd
                .0
                .prepare("SELECT fuera,escritorio,dentro,usado FROM web_puertos")?
                .query_map([], |f| {
                    Ok((
                        f.get::<_, i64>(0)?,
                        f.get::<_, String>(1)?,
                        f.get::<_, i64>(2)?,
                        f.get::<_, f64>(3)?,
                    ))
                })?
                .collect::<Result<_, _>>()?)
        })
        .await??;
        // Se prefiere el que ya tuvo y, después, los que no han sido de nadie.
        let orden = |p: u16| {
            let x = filas.iter().find(|x| x.0 == i64::from(p));
            let suyo = x.is_some_and(|x| x.1 == escritorio && x.2 == i64::from(dentro));
            (!suyo, x.map_or(0., |x| x.3))
        };
        for otra_vez in [false, true] {
            let mut libres: Vec<u16> = {
                let l = coger(&self.huecos);
                let libre = |p: &u16| !l.contains_key(p);
                config().web.iter().copied().filter(libre).collect()
            };
            libres.sort_by(|a, b| {
                let (a, b) = (orden(*a), orden(*b));
                a.0.cmp(&b.0).then(a.1.total_cmp(&b.1))
            });
            for fuera in libres {
                // Puede tenerlo otro programa del servidor.
                let Ok(oye) = TcpListener::bind((config().donde.as_str(), fuera)).await else {
                    continue;
                };
                let h = Arc::new(Hueco {
                    fuera,
                    escritorio: escritorio.to_owned(),
                    dentro,
                    sena: Mutex::new(ficha()?),
                    visitas: Default::default(),
                    usado: Mutex::new(Instant::now()),
                    corte: CancellationToken::new(),
                });
                coger(&self.huecos).insert(fuera, h.clone());
                tokio::spawn(escuchar(Arc::downgrade(portal), oye, h.clone()));
                return Ok(h);
            }
            let viejo = {
                let l = coger(&self.huecos);
                l.values()
                    .filter(|h| !h.ocupado() && coger(&h.usado).elapsed().as_secs() > 600)
                    .min_by_key(|h| *coger(&h.usado))
                    .cloned()
            };
            match viejo {
                Some(h) if !otra_vez => {
                    self.soltar(&h);
                    tokio::task::yield_now().await; // su puerto se suelta en su propia tarea
                }
                _ => break,
            }
        }
        no(
            503,
            "Hay demasiadas webs abiertas a la vez. Vuelve a probar dentro de unos minutos.",
        )
    }

    /// Una dirección que vale una vez y treinta segundos.
    pub fn billete(&self, servidor: &str, seguro: bool, h: &Hueco, viva: Arc<Viva>) -> Res<String> {
        let b = ficha()?;
        let mut l = coger(&self.billetes);
        let ahora = Instant::now();
        l.retain(|_, x| x.vence > ahora);
        if l.values()
            .filter(|x| x.viva.persona == viva.persona)
            .count()
            >= POR_PERSONA
        {
            return no(429, "Demasiadas peticiones a la vez.");
        }
        l.insert(
            sesion::sha256(&b),
            Billete {
                vence: ahora + BILLETE,
                fuera: h.fuera,
                viva,
            },
        );
        let nombre = match config().nombre.as_str() {
            "" => servidor.to_owned(),
            n => n.replace('*', &format!("web{}", h.fuera)),
        };
        let esquema = if seguro { "https" } else { "http" };
        Ok(format!(
            "{esquema}://{nombre}:{}{AQUI}entrar?billete={b}",
            h.fuera
        ))
    }
}

async fn escuchar(portal: Weak<PortalSolo>, oye: TcpListener, h: Arc<Hueco>) {
    let plazas = Arc::new(Semaphore::new(CONEXIONES));
    loop {
        let llega = tokio::select! {
            () = h.corte.cancelled() => return,
            x = oye.accept() => x,
        };
        let Ok((cliente, _)) = llega else {
            sleep(Duration::from_millis(100)).await;
            continue;
        };
        let (Ok(plaza), Some(p)) = (plazas.clone().try_acquire_owned(), portal.upgrade()) else {
            continue;
        };
        let _ = cliente.set_nodelay(true);
        tokio::spawn(atender_conexion(p, h.clone(), cliente, plaza));
    }
}

async fn atender_conexion(
    portal: Arc<PortalSolo>,
    h: Arc<Hueco>,
    cliente: TcpStream,
    _plaza: OwnedSemaphorePermit,
) {
    // Retirar un permiso corta la conexión entera, también a media descarga.
    let corte = h.corte.child_token();
    // El de ahora: el certificado se renueva sin reiniciar.
    let tls = portal.tls.as_ref().map(|t| t.aceptador());
    let vida = async {
        match tls {
            Some(t) => {
                if let Ok(Ok(s)) = timeout(ABRIR, t.accept(cliente)).await {
                    servir_web(&portal, &h, s, true, &corte).await;
                }
            }
            None => servir_web(&portal, &h, cliente, false, &corte).await,
        }
    };
    tokio::select! {
        () = corte.cancelled() => (),
        () = vida => (),
    }
}
async fn servir_web(
    portal: &Arc<PortalSolo>,
    h: &Arc<Hueco>,
    cliente: impl tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
    seguro: bool,
    corte: &CancellationToken,
) {
    let servicio = hyper::service::service_fn(|r| async move {
        let res = atender(portal, h, r, seguro, corte)
            .await
            .unwrap_or_else(|p| pagina("No se puede ver esta web", &p.texto, p.codigo.as_u16()));
        Ok::<_, std::convert::Infallible>(res)
    });
    let _ = hyper::server::conn::http1::Builder::new()
        .timer(hyper_util::rt::TokioTimer::new())
        .header_read_timeout(Duration::from_secs(30))
        .serve_connection(TokioIo::new(cliente), servicio)
        .with_upgrades()
        .await;
}

/// Una petición en marcha. Mientras exista, se vigila su permiso.
pub(super) struct Activa {
    viva: Arc<Viva>,
    tarro: Arc<Mutex<Tarro>>,
    tarea: Option<AbortHandle>,
    corta: Option<oneshot::Sender<()>>,
}
impl Drop for Activa {
    fn drop(&mut self) {
        self.viva.activas.fetch_sub(1, SeqCst);
        let mut t = coger(&self.tarro);
        t.usada = Instant::now();
        t.activas -= 1;
        drop(t);
        if let Some(t) = &self.tarea {
            t.abort();
        }
    }
}
fn activa(viva: &Arc<Viva>, tarro: &Arc<Mutex<Tarro>>) -> Activa {
    viva.activas.fetch_add(1, SeqCst);
    coger(tarro).activas += 1;
    Activa {
        viva: viva.clone(),
        tarro: tarro.clone(),
        tarea: None,
        corta: None,
    }
}

/// ¿Puede seguir? Se vuelve a preguntar como mucho una vez por segundo: una página pide cien cosas a la vez.
async fn permitida(portal: &Arc<PortalSolo>, viva: &Arc<Viva>) -> Res<bool> {
    let mut mirada = viva.mirada.lock().await;
    if !viva.fin.is_cancelled() && mirada.is_none_or(|t| t.elapsed().as_secs() >= 1) {
        let (p, v) = (portal.clone(), viva.clone());
        tokio::task::spawn_blocking(move || -> Result<(), Error> {
            let mut estado = p.estado()?;
            if let Some(por) = permisos::sobra(&p, &mut estado, &v)? {
                v.cortar(por);
            }
            Ok(())
        })
        .await??;
        *mirada = Some(Instant::now());
    }
    Ok(!viva.fin.is_cancelled())
}

/// El cuerpo, con algo que se suelta cuando acaba o se corta.
fn con_cuerpo(c: hyper::body::Incoming, guarda: Activa) -> Cuerpo {
    c.map_frame(move |f| {
        let _ = &guarda;
        match f.into_data() {
            Ok(d) => Frame::data(d),
            // Los finales de un envío por trozos no se pasan.
            Err(_) => Frame::data(Bytes::new()),
        }
    })
    .map_err(Error::from)
    .boxed_unsync()
}

async fn atender(
    portal: &Arc<PortalSolo>,
    h: &Arc<Hueco>,
    r: Peticion,
    seguro: bool,
    corte: &CancellationToken,
) -> Res<Respuesta> {
    let mal = || Problema::nuevo(400, "Petición no válida.");
    let c = r.headers();
    let host = cab(c, "host").unwrap_or_default().to_owned();
    let raro = |b: u8| !(b.is_ascii_alphanumeric() || b"_.:[]-".contains(&b));
    if !crate::proxy::valida(&r) || r.method() == Method::TRACE || host.bytes().any(raro) {
        return Err(mal());
    }
    if let Some(cual) = r.uri().path().strip_prefix(AQUI) {
        if r.method() != Method::GET {
            return no(405, "Petición no válida.");
        }
        if cual == "entrar" {
            return entrar(portal, h, &r, seguro).await;
        }
        return paginas::fijo(cual).ok_or_else(|| Problema::nuevo(404, "Aquí no hay nada."));
    }
    let nombre = format!("pupitre_web_{}", h.fuera);
    let vienen = galletas::vienen(c);
    let visita = {
        let l = coger(&h.visitas);
        let mut suyas = vienen.iter().filter(|x| x.0 == nombre);
        suyas
            .find_map(|x| l.get(&sesion::sha256(&x.1)))
            .map(|v| (v.viva.clone(), v.tarro.clone()))
    };
    let sin = || {
        pagina(
            "Abre esta web desde Pupitre",
            "Para verla hace falta tu sesión. Entra en Pupitre y vuelve a abrirla.",
            403,
        )
    };
    let Some((viva, tarro)) = visita else {
        return Ok(sin());
    };
    let mut guarda = activa(&viva, &tarro);
    if !permitida(portal, &viva).await? {
        return Ok(sin());
    }
    guarda.cortar_con(corte);
    let ws = c.contains_key(header::UPGRADE);
    let origen = format!("{}://{host}", if seguro { "https" } else { "http" });
    let sitio = cab(c, "sec-fetch-site");
    let lee = matches!(*r.method(), Method::GET | Method::HEAD | Method::OPTIONS);
    let ajena = match c.get(header::ORIGIN) {
        Some(o) => o.as_bytes() != origen.as_bytes(),
        None => (ws || !lee) && !matches!(sitio, None | Some("same-origin" | "none")),
    };
    if ajena
        || matches!(sitio, Some("same-site" | "cross-site"))
            && cab(c, "sec-fetch-mode") != Some("navigate")
    {
        return no(403, "Esta petición viene de otra página.");
    }
    if c.contains_key("service-worker") || cab(c, "sec-fetch-dest") == Some("serviceworker") {
        return no(403, "Aquí no se pueden usar service workers.");
    }
    if coger(&tarro).activas > A_LA_VEZ {
        return no(429, "Demasiadas peticiones a la vez.");
    }
    *coger(&h.usado) = Instant::now();
    let maquina = viva.maquina.as_ref().ok_or_else(mal)?;
    let tunel = portal.entradas.tuneles.conectar(&maquina.tunel()).await?;
    let nadie = || {
        Problema::nuevo(
            502,
            format!(
                "En el puerto {} de este escritorio no contesta ninguna web. Comprueba que el programa que la sirve está en marcha.",
                h.dentro
            ),
        )
    };
    // Siempre a «localhost» de esa máquina: el destino no sale de la petición.
    let canal = timeout(
        ABRIR,
        tunel.channel_open_direct_tcpip("localhost", h.dentro.into(), "127.0.0.1", 0),
    )
    .await
    .map_err(|_| nadie())?
    .map_err(|_| nadie())?;
    let camino = r.uri().path_and_query().map_or("/", |x| x.as_str());
    let camino = camino.to_owned();
    // Con «*.» cada web tiene su nombre. Con uno fijo lo comparten todas, y las galletas de una no son para otra.
    let todas = config().nombre.contains('*');
    let g = coger(&tarro).para(r.uri().path(), &vienen, todas);
    let ida = proxy::ida(c, h.dentro, g);
    let paso = Paso {
        canal: TokioIo::new(canal.into_stream()),
        camino,
        ida,
        guarda,
    };
    if ws {
        return ws::unir(r, paso).await?.ok_or_else(nadie);
    }
    pedir(r, paso, h, &tarro, &origen).await?.ok_or_else(nadie)
}

type Canal = TokioIo<russh::ChannelStream<russh::client::Msg>>;
/// Lo que hace falta para hablar con la web, ya comprobado.
pub(super) struct Paso {
    pub canal: Canal,
    pub camino: String,
    pub ida: HeaderMap,
    pub guarda: Activa,
}
impl Activa {
    /// Desde aquí, perder el permiso corta la conexión. Antes no: quien ya no lo tiene recibe la página que lo dice.
    fn cortar_con(&mut self, corte: &CancellationToken) {
        let (tx, rx) = oneshot::channel();
        let (v, corte) = (self.viva.clone(), corte.clone());
        tokio::spawn(async move {
            tokio::select! {
                () = v.fin.cancelled() => corte.cancel(),
                _ = rx => (),
            }
        });
        self.corta = Some(tx);
    }
    /// Se corta cuando acabe la petición.
    pub fn vigilar(&mut self, t: AbortHandle) {
        self.tarea = Some(t);
    }
    pub fn viva(&self) -> &Arc<Viva> {
        &self.viva
    }
}

/// Nada si no contesta una web.
async fn pedir(
    r: Peticion,
    mut paso: Paso,
    h: &Hueco,
    tarro: &Mutex<Tarro>,
    origen: &str,
) -> Res<Option<Respuesta>> {
    let (metodo, pagina_de) = (r.method().clone(), r.uri().path().to_owned());
    let abre = client::conn::http1::Builder::new()
        .max_buf_size(128 * 1024)
        .handshake(paso.canal);
    let Ok((mut manda, conexion)) = abre.await else {
        return Ok(None);
    };
    let tarea = tokio::spawn(async { _ = conexion.await });
    paso.guarda.vigilar(tarea.abort_handle());
    let cuerpo = r.into_body();
    let cuerpo = if hyper::body::Body::is_end_stream(&cuerpo) {
        Empty::new().map_err(|e| match e {}).boxed_unsync()
    } else {
        cuerpo.map_err(Error::from).boxed_unsync()
    };
    let mut pide = Request::new(cuerpo);
    *pide.method_mut() = metodo.clone();
    *pide.uri_mut() = paso.camino.parse().map_err(|_| proxy::no_se_entiende())?;
    *pide.headers_mut() = paso.ida;
    let Ok(x) = manda.send_request(pide).await else {
        return Ok(None);
    };
    let (partes, cuerpo) = x.into_parts();
    let codigo = partes.status.as_u16();
    if codigo < 200 {
        return Err(proxy::no_se_entiende());
    }
    let galletas = |r: &mut Respuesta| {
        for g in coger(tarro).guardar(&pagina_de, &partes.headers) {
            r.headers_mut().append(header::SET_COOKIE, g);
        }
    };
    let mut cabeceras = proxy::vuelta(&partes.headers, origen)?;
    if (300..400).contains(&codigo)
        && let Some(sitio) = partes.headers.get(header::LOCATION)
    {
        match proxy::destino(&String::from_utf8_lossy(sitio.as_bytes()), h.dentro) {
            proxy::Destino::Lejos(sitio) => {
                let mut r = paginas::lejos(&sitio);
                galletas(&mut r);
                return Ok(Some(r));
            }
            proxy::Destino::Cerca(ruta) => {
                let v = HeaderValue::from_bytes(ruta.as_bytes());
                cabeceras.insert(header::LOCATION, v.map_err(|_| proxy::no_se_entiende())?);
            }
        }
    }
    let sin_cuerpo = metodo == Method::HEAD || matches!(codigo, 204 | 304);
    let mut res = if sin_cuerpo {
        if codigo == 204 {
            cabeceras.remove(header::CONTENT_LENGTH);
        }
        texto(partes.status, paginas::HTML, "")
    } else {
        // La medida la pone quien ha leído el cuerpo, no la web.
        cabeceras.remove(header::CONTENT_LENGTH);
        if let Some(n) = hyper::body::Body::size_hint(&cuerpo).exact() {
            cabeceras.insert(header::CONTENT_LENGTH, n.into());
        }
        let mut res = Response::new(con_cuerpo(cuerpo, paso.guarda));
        *res.status_mut() = partes.status;
        res
    };
    *res.headers_mut() = cabeceras;
    if let Some(f) = proxy::frase(partes.extensions.get::<ReasonPhrase>()) {
        res.extensions_mut().insert(f);
    }
    galletas(&mut res);
    Ok(Some(res))
}

async fn entrar(portal: &Arc<PortalSolo>, h: &Hueco, r: &Peticion, seguro: bool) -> Res<Respuesta> {
    let caducado = || {
        pagina(
            "Este enlace ya no vale",
            "Vuelve a Pupitre y abre la web otra vez.",
            403,
        )
    };
    let billete = r.uri().query().unwrap_or_default();
    let billete = url::form_urlencoded::parse(billete.as_bytes())
        .find(|x| x.0 == "billete")
        .map(|x| sesion::sha256(&x.1));
    let webs = coger(&portal.entradas.webs).clone();
    let x = billete
        .zip(webs)
        .and_then(|(b, w)| coger(&w.billetes).remove(&b));
    let Some(x) = x.filter(|x| x.vence > Instant::now() && x.fuera == h.fuera) else {
        return Ok(caducado());
    };
    if !permitida(portal, &x.viva).await? {
        return Ok(caducado());
    }
    let (web, sena) = (
        format!("pupitre_web_{}", h.fuera),
        format!("pupitre_sena_{}", h.fuera),
    );
    let vienen = galletas::vienen(r.headers());
    let suya = |n: &str| vienen.iter().rfind(|x| x.0 == n).map(|x| x.1.clone());
    // Si ya la tenía abierta, conserva las galletas de la web.
    let (ficha, tarro) = {
        let l = coger(&h.visitas);
        suya(&web)
            .and_then(|f| {
                let v = l.get(&sesion::sha256(&f))?;
                let (a, b) = (v.viva.maquina.as_ref()?, x.viva.maquina.as_ref()?);
                (v.viva.persona == x.viva.persona && a.dueno == b.dueno)
                    .then(|| (f, v.tarro.clone()))
            })
            .map_or_else(|| Ok::<_, Error>((ficha()?, Default::default())), Ok)?
    };
    coger(&tarro).usada = Instant::now();
    let visita = Visita {
        tarro,
        viva: x.viva,
    };
    coger(&h.visitas).insert(sesion::sha256(&ficha), visita);
    let senal = coger(&h.sena).clone();
    // Ese puerto pudo ser antes de otro escritorio: lo que su página dejara guardado en este navegador no es para esta.
    let mut res = if suya(&sena).as_ref() == Some(&senal) {
        let mut res = texto(StatusCode::SEE_OTHER, "application/octet-stream", "");
        poner(&mut res, &[("location", "/")]);
        res
    } else {
        paginas::limpiar()
    };
    let seguro = if seguro { "; Secure" } else { "" };
    for (n, v) in [(web, ficha), (sena, senal)] {
        let v = format!("{n}={v}; HttpOnly; Max-Age=43200; Path=/; SameSite=Lax{seguro}");
        let v = v.parse().map_err(|_| Problema::nuevo(500, FALLO))?;
        res.headers_mut().append(header::SET_COOKIE, v);
    }
    poner(
        &mut res,
        &[
            ("cache-control", "no-store"),
            ("referrer-policy", "no-referrer"),
        ],
    );
    Ok(res)
}

/// Deja apuntado que ese puerto es de esa web y devuelve su señal: la misma mientras no cambie de manos.
pub(super) fn apuntar_puerto(bd: &Connection, h: &Hueco, ahora: f64) -> Res<String> {
    use rusqlite::OptionalExtension;
    let (dentro, fuera) = (h.dentro, h.fuera);
    let ya: Option<String> = bd
        .query_row(
            "SELECT sena FROM web_puertos WHERE escritorio=? AND dentro=? AND fuera=?",
            params![h.escritorio, dentro, fuera],
            |f| f.get(0),
        )
        .optional()?;
    let sena = match ya {
        Some(s) => s,
        None => ficha()?.chars().take(22).collect(),
    };
    bd.execute("DELETE FROM web_puertos WHERE fuera=?", [fuera])?;
    bd.execute(
        "INSERT OR REPLACE INTO web_puertos VALUES(?,?,?,?,?)",
        params![h.escritorio, dentro, fuera, sena, ahora],
    )?;
    Ok(sena)
}
