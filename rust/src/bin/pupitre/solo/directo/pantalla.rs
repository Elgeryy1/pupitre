//! La pantalla y el sonido de una máquina en el navegador, con cuenta o con un enlace directo.
//! Lo que llega del navegador se lee mensaje a mensaje: quien no manda, no teclea.
use super::canales::{Directo, hora, mirando, sigue};
use super::consolas::{Consola, Deja, Oyente, Sitio, TOPE, apuntar};
use super::enchufe::{Boca, Oreja, aceptar, clave, partir};
use super::*;
use escritorios::Ficha;
use hyper::upgrade;
use pupitre::{
    rfb::Filtro,
    spice::Control,
    vnc::{Rfb, SONIDO, Suceso, conectar},
};
use std::{io, os::fd::OwnedFd, sync::atomic::AtomicU32};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::unix::{OwnedReadHalf, OwnedWriteHalf},
    sync::mpsc,
    time::timeout,
};
use tokio_tungstenite::tungstenite::Message;
use tokio_util::bytes::BytesMut;

const REPASO: Duration = Duration::from_secs(4);
const REPASO_SONIDO: Duration = Duration::from_secs(5);
const LECTURA: usize = 65536;
/// A trozos: un mensaje enorme no puede parar a los demás.
const TROZO: usize = 4096;
/// Bloques de sonido que esperan a salir. Con la línea atascada, lo nuevo se tira: mejor un salto que un retraso.
const COLA: usize = 15;
/// Bloques seguidos de silencio a partir de los que se deja de enviar: medio segundo.
const CALLADO: usize = 50;

/// Con qué entra quien abre.
pub(super) enum Llave {
    /// La huella de su sesión.
    Cuenta(String),
    Enlace(Value),
}
pub(super) struct Toma {
    pub portal: Arc<PortalSolo>,
    pub llave: Llave,
    /// Vacío hasta saber de qué escritorio es el enlace.
    pub id: String,
    pub sonido: bool,
    /// Con qué programa se entra, si no es con el navegador, y lo que aplica en él quién manda.
    pub visor: Option<(&'static str, Arc<Control>)>,
}
/// Lo que hace falta para llegar a la máquina.
struct Grafico {
    id: String,
    uuid: String,
    vivo: bool,
    oyente: Option<Oyente>,
}
pub(super) type Hecho<T> = Result<Result<T, Respuesta>, Error>;

fn demasiadas<T>() -> Res<T> {
    Err(Fallo::Aviso(
        StatusCode::TOO_MANY_REQUESTS,
        "Hay demasiadas conexiones a este escritorio.".into(),
    ))
}
fn suplente(c: &Contexto<'_>) -> Result<bool, Error> {
    Ok(c.bd
        .prepare("SELECT 1 FROM suplencias WHERE huella=?")?
        .exists([c.huella])?)
}
/// En el escritorio de otra persona solo se oye con su pantalla abierta: así sabe que hay alguien.
fn oye(c: &Contexto<'_>, id: &str, dueno: i64) -> Result<bool, Error> {
    Ok(c.persona.id == dueno && !suplente(c)? || c.aula.abiertas.tiene(id, c.persona.id)?)
}
fn en_navegador(c: &Contexto<'_>, id: &str) -> Result<bool, Error> {
    Ok(visores::abre(c.bd, c.aula, id)?.contains(&"navegador"))
}

impl Toma {
    pub(super) async fn consultar<T: Send + 'static>(
        self: &Arc<Self>,
        f: impl FnOnce(&Self) -> Result<T, Error> + Send + 'static,
    ) -> Result<T, Error> {
        let yo = self.clone();
        tokio::task::spawn_blocking(move || f(&yo)).await?
    }

    /// Hace algo como quien abre, en una transacción. Lo que no salga bien se deshace.
    /// `despues`: lo que se hace cuando ya está guardado.
    fn con<T, U>(
        &self,
        f: impl FnOnce(&mut Contexto<'_>, &str, Ficha) -> Res<T>,
        despues: impl FnOnce(&Aula, T) -> Result<U, Error>,
    ) -> Hecho<U> {
        let mut estado = self.portal.estado()?;
        let huella = match &self.llave {
            Llave::Enlace(ficha) => {
                let r = visores::con_enlace(&self.portal, &mut estado, (ficha, "enlace"), f)?;
                return Ok(match r {
                    Ok(x) => Ok(despues(&estado.aula, x)?),
                    Err(r) => Err(r),
                });
            }
            Llave::Cuenta(h) => h,
        };
        let Estado {
            bd, motor, aula, ..
        } = &mut *estado;
        let mut rechazo = None;
        let hecho = bd.a_la_vez(|bd| {
            let ahora = hora()?;
            let cuenta =
                match self
                    .portal
                    .autorizar(bd, huella, ahora, Rol::Alumno, false, false)?
                {
                    Ok((c, _)) => c,
                    Err(r) => {
                        rechazo = Some(r.unwrap_or_else(pendiente));
                        return Err("Operación denegada.".into());
                    }
                };
            let mut c = Contexto {
                bd,
                persona: &cuenta.persona,
                datos: &Value::Null,
                uri: &hyper::Uri::default(),
                camino: &[],
                ahora,
                huella,
                ip: std::net::Ipv4Addr::LOCALHOST.into(),
                seguro: false,
                ficha_https: None,
                fallo_correo: self.portal.fallo_correo(),
                motor,
                aula,
                equipos: &mut Default::default(),
                temporales: &[],
                moviendo: &[],
            };
            let que = if self.sonido || self.visor.is_some() {
                "seguir"
            } else {
                "abrir"
            };
            match self.ficha(&c, que).and_then(|e| f(&mut c, &self.id, e)) {
                Ok(x) => Ok(x),
                Err(Fallo::Interno(e)) => Err(e),
                Err(e) => {
                    rechazo = Some(resolver(Err(e))?.respuesta);
                    Err("Operación denegada.".into())
                }
            }
        });
        if let Some(r) = rechazo {
            return Ok(Err(r));
        }
        Ok(Ok(despues(aula, hecho?)?))
    }

    /// El escritorio, si lo puede abrir: el que alcanza su cuenta o, solo para ver su pantalla en el navegador, aquel del que es copiloto.
    fn ficha(&self, c: &Contexto<'_>, que: &str) -> Res<Ficha> {
        match visores::el_suyo(c, &self.id, que) {
            Err(f) if !self.sonido && self.visor.is_none() => {
                if copiloto::vale(c, &self.id)? {
                    Ok(c.bd.query_row(
                        "SELECT e.nombre,e.dueno,e.creador,e.estado,p.usuario,p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
                        [&self.id],
                        |f| {
                            Ok(Ficha {
                                nombre: f.get(0)?,
                                dueno: f.get(1)?,
                                creador: f.get(2)?,
                                estado: f.get(3)?,
                                usuario: f.get(4)?,
                                categoria: f.get(5)?,
                            })
                        },
                    )?)
                } else {
                    Err(f)
                }
            }
            r => r,
        }
    }

    /// Si ahora mismo puede abrirla.
    fn permite(&self, c: &Contexto<'_>, id: &str, e: &Ficha) -> Res<()> {
        let libre = matches!(self.llave, Llave::Enlace(_));
        if self.visor.is_some() {
            if !self.vale(c, e)? {
                return visores::prohibido("Este escritorio no se puede abrir de esa forma.");
            }
        } else if !libre {
            visores::antes_de_ver(c, id, e, "navegador")?;
        } else if !en_navegador(c, id)? {
            return visores::prohibido("Este escritorio no se puede abrir en el navegador.");
        }
        if !self.sonido {
            return if c.aula.abiertas.cuantas(id)? < TOPE {
                Ok(())
            } else {
                demasiadas()
            };
        }
        if let Some(por) = examen::sin(c.bd, id)?.por("sonido") {
            return conflicto(por);
        }
        if !libre && !oye(c, id, e.dueno)? {
            return conflicto("Abre antes la pantalla de este escritorio.".into());
        }
        if visores::general(c.bd)?["sonido"] != true {
            return conflicto("El sonido está desactivado en este portal.".into());
        }
        Ok(())
    }

    fn mirar(&self) -> Hecho<Grafico> {
        self.con(
            |c, id, e| {
                self.permite(c, id, &e)?;
                let oyente = if self.sonido {
                    let Some(o) = Oyente::nuevo(&c.aula.abiertas, id)? else {
                        return demasiadas();
                    };
                    Some(o)
                } else {
                    None
                };
                let uuid: String =
                    c.bd.query_row("SELECT uuid FROM escritorios WHERE id=?", [id], |f| {
                        f.get(0)
                    })?;
                Ok(Grafico {
                    id: id.into(),
                    vivo: c.motor.en_marcha()?.contains(&uuid),
                    uuid,
                    oyente,
                })
            },
            |_, x| Ok(x),
        )
    }

    /// Mientras se conectaba con la máquina ha podido cambiar algo: se vuelve a mirar todo antes de apuntarla.
    pub(super) fn entrar(&self) -> Hecho<(Sitio, watch::Receiver<()>)> {
        self.con(
            |c, id, e| {
                if id != self.id {
                    return conflicto("El enlace ya no es de este escritorio.".into());
                }
                self.permite(c, id, &e)?;
                let enlace = matches!(self.llave, Llave::Enlace(_));
                let suplente = !enlace && suplente(c)?;
                let propia = c.persona.id == e.dueno && !suplente;
                let que = format!("Abre la pantalla de {}", e.usuario);
                let conexion = apuntar(c, id, &que, (propia, suplente, enlace))?;
                Ok(Consola {
                    escritorio: id.into(),
                    persona: c.persona.id,
                    nombre: nombre(c.bd, c.persona.id)?,
                    dueno: e.dueno,
                    propia,
                    suplente,
                    enlace,
                    invitado: copiloto::es_copiloto(c.aula, id, c.persona.id),
                    visor: match &self.visor {
                        Some((visor, _)) => visor,
                        None if enlace => "enlace",
                        None => "navegador",
                    },
                    deja: watch::channel(deja(c, id, e.dueno, suplente)?).0,
                    raton: AtomicU32::new(0),
                    control: self.visor.as_ref().map(|v| v.1.clone()),
                    conexion,
                })
            },
            |aula, consola| {
                // Antes de avisar a los demás, para no perder lo que cambie desde aquí.
                let pulso = aula.pulso.subscribe();
                Ok((Sitio::nuevo(&self.portal, aula, consola)?, pulso))
            },
        )
    }

    /// Lo mismo que al abrir, sin apuntar nada, o nada si hay que cortar.
    pub(super) fn repasar<T>(
        &self,
        f: impl FnOnce(&mut Contexto<'_>, &Ficha) -> Res<T>,
    ) -> Res<Option<T>> {
        match &self.llave {
            Llave::Cuenta(huella) => {
                let Some(p) = sigue(&self.portal, huella)? else {
                    return Ok(None);
                };
                mirando(&self.portal, huella, &p, |c| {
                    let e = self.ficha(c, "seguir")?;
                    f(c, &e).map(Some)
                })
            }
            Llave::Enlace(ficha) => {
                let mut estado = self.portal.estado()?;
                let r = visores::con_enlace(
                    &self.portal,
                    &mut estado,
                    (ficha, "seguir"),
                    |c, id, e| {
                        let vale = id == self.id
                            && en_navegador(c, id)?
                            && examen::sin(c.bd, id)?.tiene("enlace");
                        if vale { f(c, &e).map(Some) } else { Ok(None) }
                    },
                )?;
                Ok(r.unwrap_or(None))
            }
        }
    }

    /// Vuelve cuando hay que cortar: cerrar la sesión o perder la cuenta corta también la pantalla.
    pub(super) async fn vigilar(
        self: &Arc<Self>,
        x: &Arc<Consola>,
        mut pulso: watch::Receiver<()>,
    ) -> Result<(), Error> {
        loop {
            let _ = timeout(REPASO, pulso.changed()).await;
            pulso.borrow_and_update();
            let x = x.clone();
            let sigue = self
                .consultar(move |yo| {
                    let nuevo = yo.repasar(|c, e| {
                        if e.dueno != x.dueno || !yo.vale(c, e)? {
                            return Ok(None);
                        }
                        let nuevo = deja(c, &yo.id, e.dueno, x.suplente)?;
                        if x.deja.send_replace(nuevo).manda != nuevo.manda {
                            c.aula.cambio();
                        }
                        Ok(Some(()))
                    });
                    seguir(nuevo.map(Option::flatten))
                })
                .await?;
            if !sigue {
                return Ok(());
            }
        }
    }

    async fn vigilar_sonido(self: &Arc<Self>) -> Result<(), Error> {
        let libre = matches!(self.llave, Llave::Enlace(_));
        loop {
            tokio::time::sleep(REPASO_SONIDO).await;
            let sigue = self
                .consultar(move |yo| {
                    let vale = yo.repasar(|c, e| {
                        Ok(examen::sin(c.bd, &yo.id)?.tiene("sonido")
                            && (c.persona.id != e.dueno || en_navegador(c, &yo.id)?)
                            && (libre || oye(c, &yo.id, e.dueno)?))
                    });
                    seguir(vale.map(|v| v.filter(|v| *v).map(|_| ())))
                })
                .await?;
            if !sigue {
                return Ok(());
            }
        }
    }

    async fn ver(
        self: Arc<Self>,
        cliente: upgrade::Upgraded,
        fd: OwnedFd,
        sitio: Sitio,
        pulso: watch::Receiver<()>,
    ) {
        let (mut boca, mut oreja) = partir(cliente, 2 * (1 << 20) - 1).await;
        if let Ok(s) = conectar(fd) {
            let (mut lee, escribe) = s.into_split();
            let mut maquina = Maquina {
                escribe,
                cola: BytesMut::new(),
                filtro: if sitio.consola.invitado {
                    Filtro::copiloto()
                } else {
                    Filtro::nuevo(sitio.consola.propia)
                },
            };
            tokio::select! {
                _ = hacia_navegador(&mut lee, &mut boca) => (),
                _ = maquina.recibir(&mut oreja, &sitio.consola) => (),
                _ = self.vigilar(&sitio.consola, pulso) => (),
            }
            maquina.soltar().await;
        }
        drop(sitio);
        oreja.despedir(boca).await;
    }

    async fn oir(self: Arc<Self>, cliente: upgrade::Upgraded, mut x: Rfb, oyente: Oyente) {
        let (mut boca, mut oreja) = partir(cliente, 1023).await;
        let (pone, mut quita) = mpsc::channel(COLA);
        tokio::select! {
            _ = escuchar(&mut x, pone) => (),
            _ = async {
                loop {
                    let r = tokio::select! {
                        d = quita.recv() => match d {
                            Some(d) => boca.enviar(Message::binary::<Vec<u8>>(d)).await,
                            None => break,
                        },
                        r = boca.latir() => r,
                    };
                    if r.is_err() {
                        break;
                    }
                }
            } => (),
            _ = async { while oreja.oir().await.is_some() {} } => (),
            _ = self.vigilar_sonido() => (),
        }
        let _ = x.cerrar().await;
        drop(oyente);
        oreja.despedir(boca).await;
    }
}

fn seguir(r: Res<Option<()>>) -> Result<bool, Error> {
    match r {
        Ok(x) => Ok(x.is_some()),
        Err(Fallo::Interno(e)) => Err(e),
        Err(_) => Ok(false),
    }
}

fn deja(c: &mut Contexto<'_>, id: &str, dueno: i64, suplente: bool) -> Result<Deja, Error> {
    Ok(Deja {
        manda: c.aula.deja_teclear(c.bd, c.persona, suplente, id, dueno)?,
        // Un copiloto no se lleva ni trae nada: ni el portapapeles.
        comparte: !copiloto::es_copiloto(c.aula, id, c.persona.id)
            && examen::sin(c.bd, id)?.tiene("portapapeles"),
    })
}

async fn hacia_navegador(lee: &mut OwnedReadHalf, boca: &mut Boca) -> Result<(), Error> {
    let mut b = BytesMut::new();
    loop {
        b.reserve(LECTURA);
        tokio::select! {
            n = lee.read_buf(&mut b) => {
                if n? == 0 {
                    return Ok(());
                }
                boca.enviar(Message::Binary(b.split().freeze())).await?;
            }
            r = boca.latir() => r?,
        }
    }
}

struct Maquina {
    escribe: OwnedWriteHalf,
    /// Lo que aún no ha salido. Nunca se deja un mensaje a medias.
    cola: BytesMut,
    filtro: Filtro,
}
impl Maquina {
    async fn vaciar(&mut self) -> io::Result<()> {
        while !self.cola.is_empty() {
            if self.escribe.write_buf(&mut self.cola).await? == 0 {
                return Err(io::ErrorKind::WriteZero.into());
            }
        }
        Ok(())
    }
    fn aplicar(&mut self, d: Deja) {
        self.cola.extend(self.filtro.mandar(d.manda));
        self.cola.extend(self.filtro.compartir(d.comparte));
    }

    async fn recibir(&mut self, oreja: &mut Oreja, x: &Consola) -> Result<(), Error> {
        let mut deja = x.deja.subscribe();
        let d = *deja.borrow_and_update();
        self.aplicar(d);
        loop {
            self.vaciar().await?;
            let m = tokio::select! {
                biased;
                r = deja.changed() => {
                    r?;
                    let d = *deja.borrow_and_update();
                    self.aplicar(d);
                    continue;
                }
                m = oreja.oir() => m,
            };
            let d = match m {
                Some(Message::Binary(d)) => d,
                Some(Message::Ping(_) | Message::Pong(_)) => continue,
                _ => return Ok(()),
            };
            for t in d.chunks(TROZO) {
                if deja.has_changed()? {
                    let d = *deja.borrow_and_update();
                    self.aplicar(d);
                }
                self.cola.extend(self.filtro.pasar(t)?);
                x.mover(self.filtro.x, self.filtro.y);
                self.vaciar().await?;
                if d.len() > TROZO {
                    tokio::task::yield_now().await;
                }
            }
        }
    }

    /// Sin teclas pegadas al irse con una pulsada.
    async fn soltar(mut self) {
        self.cola.extend(self.filtro.mandar(false));
        let _ = timeout(Duration::from_secs(1), async {
            self.vaciar().await?;
            self.escribe.shutdown().await
        })
        .await;
    }
}

async fn escuchar(x: &mut Rfb, pone: mpsc::Sender<Vec<u8>>) -> io::Result<()> {
    x.escribe.oir().await?;
    let mut callado = 0;
    loop {
        if let Suceso::Sonido(d) = x.suceso().await? {
            callado = if d.iter().any(|b| *b != 0) {
                0
            } else {
                callado + 1
            };
            if callado < CALLADO {
                let _ = pone.try_send(d);
            }
        }
    }
}

/// La ficha viaja como subprotocolo del WebSocket: fuera de la dirección y de los registros.
fn protocolos(r: &Peticion) -> Vec<&str> {
    r.headers()
        .get_all(header::SEC_WEBSOCKET_PROTOCOL)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|v| v.split(','))
        .map(str::trim)
        .collect()
}

impl PortalSolo {
    pub(super) async fn abrir_pantalla(
        self: &Arc<Self>,
        r: Peticion,
        que: Directo,
        id: &str,
        seguro: bool,
    ) -> Respuesta {
        match self.tomar(r, que, id, seguro).await {
            Ok(r) => r,
            Err(e) => averia_por(e),
        }
    }

    async fn tomar(
        self: &Arc<Self>,
        mut r: Peticion,
        que: Directo,
        id: &str,
        seguro: bool,
    ) -> Result<Respuesta, Error> {
        let sonido = matches!(que, Directo::Sonido | Directo::LibreSonido);
        let ofrece = protocolos(&r);
        let libre = matches!(que, Directo::LibrePantalla | Directo::LibreSonido);
        let binario = libre && ofrece.contains(&"binary");
        let llave = if libre {
            let ficha = ofrece.iter().find_map(|x| x.strip_prefix("ficha."));
            Llave::Enlace(ficha.unwrap_or("").into())
        } else {
            let Some(huella) = sesion::huella(r.headers()) else {
                return Ok(error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta."));
            };
            Llave::Cuenta(huella)
        };
        if (libre || sonido) && !mismo_origen(&r, seguro) {
            // Con cuenta, antes de decir nada se mira si la tiene.
            if let Llave::Cuenta(h) = &llave {
                let (p, h) = (self.clone(), h.clone());
                let r = tokio::task::spawn_blocking(move || {
                    let e = p.estado()?;
                    let r = p.autorizar(&e.bd.0, &h, hora()?, Rol::Alumno, false, false)?;
                    Ok::<_, Error>(r.err().map(|r| r.unwrap_or_else(pendiente)))
                })
                .await??;
                if let Some(r) = r {
                    return Ok(r);
                }
            }
            return Ok(error(StatusCode::FORBIDDEN, "Origen no permitido."));
        }
        let mut toma = Toma {
            portal: self.clone(),
            llave,
            id: id.into(),
            sonido,
            visor: None,
        };
        let (g, yo) =
            tokio::task::spawn_blocking(move || Ok::<_, Error>((toma.mirar()?, toma))).await??;
        toma = yo;
        let g = match g {
            Ok(g) => g,
            Err(r) => return Ok(r),
        };
        toma.id = g.id;
        let puente = self.puente.clone();
        let fd = tokio::task::spawn_blocking(move || {
            puente.grafico(&g.uuid, sonido.then_some(g.vivo), "")
        })
        .await??;
        let fd = match fd {
            Ok(fd) => fd,
            Err(m) => return Ok(error(StatusCode::CONFLICT, m)),
        };
        let toma = Arc::new(toma);
        let mal = || error(StatusCode::BAD_REQUEST, "Petición no válida.");
        let acepta = |clave: Option<&str>| clave.map(|c| aceptar(c, binario.then_some("binary")));
        let clave = clave(&r);
        if sonido {
            let x = Rfb::abrir(fd, &[SONIDO]).await?;
            let (Some(res), Some(oyente)) = (acepta(clave.as_deref()), g.oyente) else {
                return Ok(mal());
            };
            let cliente = upgrade::on(&mut r);
            tokio::spawn(async move {
                if let Ok(cliente) = cliente.await {
                    toma.oir(cliente, x, oyente).await;
                }
            });
            return res;
        }
        let Some(res) = acepta(clave.as_deref()) else {
            return Ok(mal());
        };
        let (sitio, pulso) = match toma.consultar(|x| x.entrar()).await? {
            Ok(x) => x,
            Err(r) => return Ok(r),
        };
        let cliente = upgrade::on(&mut r);
        tokio::spawn(async move {
            if let Ok(cliente) = cliente.await {
                toma.ver(cliente, fd, sitio, pulso).await;
            }
        });
        res
    }
}
