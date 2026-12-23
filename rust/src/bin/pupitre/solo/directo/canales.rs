//! Las dos conexiones que se quedan abiertas: los avisos de la consola y la emisión de solo lectura.
//! La sesión y los permisos se vuelven a comprobar mientras duran.
use super::*;
use enchufe::{Enchufe, aceptar, clave};
use hyper::upgrade;
use pupitre::emision::{Mensaje, Paso};
use std::{io, os::fd::OwnedFd};
use tokio::time::{Instant as Hora, timeout_at};
use tokio_tungstenite::tungstenite::Message;

const REPASO: Duration = Duration::from_secs(2);
const PERMISO: Duration = Duration::from_secs(3);
const EMISIONES: usize = 4;

#[derive(Clone, Copy, PartialEq)]
pub enum Directo {
    Avisos,
    Emision,
    Pantalla,
    Sonido,
    LibrePantalla,
    LibreSonido,
}
pub fn directo(m: &Method, camino: &[&str]) -> Option<Directo> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["escritorios", _, "aula"]) => Some(Directo::Avisos),
        (&Method::GET | &Method::HEAD, ["escritorios", _, "emision", "pantalla"]) => {
            Some(Directo::Emision)
        }
        (&Method::GET | &Method::HEAD, ["escritorios", _, "pantalla"]) => Some(Directo::Pantalla),
        (&Method::GET | &Method::HEAD, ["escritorios", _, "sonido"]) => Some(Directo::Sonido),
        (&Method::GET | &Method::HEAD, ["enlace", "pantalla"]) => Some(Directo::LibrePantalla),
        (&Method::GET | &Method::HEAD, ["enlace", "sonido"]) => Some(Directo::LibreSonido),
        _ => None,
    }
}

/// Lo que se sabe de una emisión al abrirla.
struct Vista {
    uuid: String,
    publica: bool,
    _plaza: Option<Plaza>,
}

/// La pantalla de la máquina, o nada si no hay. El motor de pruebas no tiene: vale el enchufe que
/// alguien haya dejado en la carpeta `pantallas` de la copia. Con libvirt, aquí irá su descriptor.
fn abrir_pantalla(carpeta: &Path, uuid: &str, tipo: &str) -> io::Result<Option<OwnedFd>> {
    if uuid.is_empty() || !uuid.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-') {
        return Ok(None);
    }
    match std::os::unix::net::UnixStream::connect(carpeta.join(format!("{uuid}{tipo}"))) {
        Ok(s) => Ok(Some(s.into())),
        Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e),
    }
}

/// La pantalla normal de una máquina, para grabarla.
pub(in crate::solo) fn pantalla_de(carpeta: &Path, uuid: &str) -> io::Result<Option<OwnedFd>> {
    abrir_pantalla(carpeta, uuid, "")
}

/// Una conexión con la máquina, o por qué no se puede. De la pantalla basta con saber que está; de lo demás se dice qué falta.
/// `tipo`: vacío para la pantalla normal, o con qué acaba el nombre de las otras.
pub(super) fn abrir_grafico(
    carpeta: &Path,
    uuid: &str,
    vivo: Option<bool>,
    tipo: &str,
) -> io::Result<Result<OwnedFd, &'static str>> {
    const APAGADO: &str = "El escritorio está apagado.";
    if vivo == Some(false) {
        return Ok(Err(APAGADO));
    }
    let falta = if vivo.is_none() {
        APAGADO
    } else {
        "Para el escritorio y vuelve a iniciarlo para poder abrirlo así."
    };
    Ok(abrir_pantalla(carpeta, uuid, tipo)?.ok_or(falta))
}

pub(super) fn hora() -> Result<f64, Error> {
    Ok(SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64())
}

/// Lo mismo que una petición de lectura, con la base y el aula tal como están ahora.
pub(in crate::solo) fn mirando<T>(
    portal: &PortalSolo,
    huella: &str,
    persona: &Persona,
    f: impl FnOnce(&mut Contexto<'_>) -> Res<T>,
) -> Res<T> {
    let mut estado = portal.estado()?;
    let Estado {
        bd, motor, aula, ..
    } = &mut *estado;
    let bd = bd.0.transaction()?;
    f(&mut Contexto {
        bd: &bd,
        persona,
        datos: &Value::Null,
        uri: &hyper::Uri::default(),
        camino: &[],
        ahora: hora()?,
        huella,
        ip: std::net::Ipv4Addr::LOCALHOST.into(),
        seguro: false,
        ficha_https: None,
        fallo_correo: portal.fallo_correo(),
        motor,
        aula,
        equipos: &mut Default::default(),
        temporales: &[],
    })
}

/// Quién sigue ahí: nadie si la sesión se ha cerrado o ha caducado, o si no se le deja entrar ahora.
pub(super) fn sigue(portal: &PortalSolo, huella: &str) -> Result<Option<Persona>, Error> {
    let (estado, ahora) = (portal.estado()?, hora()?);
    sesion::usada(&estado.bd.0, huella, ahora)?;
    Ok(sesion::identificar(&estado.bd.0, huella, ahora, false)?
        .ok()
        .map(|c| c.persona))
}

/// Lo que hay que enviar a la consola, o nada si hay que cortar.
fn aviso(portal: &PortalSolo, huella: &str, id: &str) -> Result<Option<String>, Error> {
    let Some(p) = sigue(portal, huella)? else {
        return Ok(None);
    };
    let dato = mirando(portal, huella, &p, |c| {
        let e = puede(c, id, false)?;
        c.aula.visto(p.id);
        Ok(c.aula.situacion(c.bd, &p, id, e.dueno)?)
    });
    match dato {
        Ok(v) => Ok(Some(v.to_string())),
        Err(Fallo::Interno(e)) => Err(e),
        Err(_) => Ok(None),
    }
}

fn mostrada(c: &Contexto<'_>, id: &str) -> Result<bool, Error> {
    Ok(c.aula
        .muestra_de(c.bd, c.persona)?
        .is_some_and(|m| m.escritorio == id))
}

fn puede_seguir(portal: &PortalSolo, huella: &str, id: &str, publica: bool) -> Result<bool, Error> {
    let Some(p) = sigue(portal, huella)? else {
        return Ok(false);
    };
    let vale = mirando(portal, huella, &p, |c| {
        if publica {
            return Ok(mostrada(c, id)?);
        }
        puede(c, id, false)?;
        Ok(true)
    });
    match vale {
        Ok(v) => Ok(v),
        Err(Fallo::Interno(e)) => Err(e),
        Err(_) => Ok(false),
    }
}

/// Permisos y límites de una emisión. Si es la pantalla de otra persona, deja apuntado quién la mira.
fn preparar(c: &Contexto<'_>, id: &str, entra: bool) -> Res<Vista> {
    let publica = mostrada(c, id)?;
    let dueno = if publica {
        c.bd.query_row("SELECT dueno FROM escritorios WHERE id=?", [id], |f| {
            f.get(0)
        })
        .optional()?
    } else {
        Some(puede(c, id, false)?.dueno)
    };
    let maquina =
        c.bd.query_row(
            "SELECT uuid FROM escritorios WHERE id=? AND estado='listo'",
            [id],
            |f| f.get::<_, String>(0),
        )
        .optional()?;
    let (Some(dueno), Some(uuid)) = (dueno, maquina) else {
        return conflicto("El escritorio está parado.".into());
    };
    if c.aula.cuantas(id, c.persona.id)? >= EMISIONES {
        return Err(Fallo::Aviso(
            StatusCode::TOO_MANY_REQUESTS,
            "Ya tienes esta pantalla abierta varias veces.".into(),
        ));
    }
    let suplente =
        c.bd.prepare("SELECT 1 FROM suplencias WHERE huella=?")?
            .exists([c.huella])?;
    let plaza = if entra && !publica && (c.persona.id != dueno || suplente) {
        let usuario: String =
            c.bd.query_row("SELECT usuario FROM personas WHERE id=?", [dueno], |f| {
                f.get(0)
            })?;
        anotar(c, &format!("Fija la pantalla de {usuario}"))?;
        Some(c.aula.entrar(Dentro {
            escritorio: id.into(),
            persona: c.persona.id,
            nombre: nombre(c.bd, c.persona.id)?,
            suplente,
        })?)
    } else {
        None
    };
    Ok(Vista {
        uuid,
        publica,
        _plaza: plaza,
    })
}

struct Abierta {
    portal: Arc<PortalSolo>,
    huella: String,
    id: String,
}
impl Abierta {
    async fn consultar<T: Send + 'static>(
        self: &Arc<Self>,
        f: impl FnOnce(&Self) -> Result<T, Error> + Send + 'static,
    ) -> Result<T, Error> {
        let yo = self.clone();
        tokio::task::spawn_blocking(move || f(&yo)).await?
    }

    /// Comprueba quién es y qué puede hacer. Si vale, deja la plaza cogida antes de aceptar la conexión.
    fn permitir(
        &self,
        que: Directo,
        origen: bool,
        ws: bool,
    ) -> Result<Result<Option<Vista>, Respuesta>, Error> {
        let mut estado = self.portal.estado()?;
        let Estado {
            bd, motor, aula, ..
        } = &mut *estado;
        let mut rechazo = None;
        let vista = bd.a_la_vez(|bd| {
            let ahora = hora()?;
            let cuenta =
                match self
                    .portal
                    .autorizar(bd, &self.huella, ahora, Rol::Alumno, false, false)?
                {
                    Ok((c, _)) => c,
                    Err(r) => {
                        rechazo = Some(r.unwrap_or_else(pendiente));
                        return Ok(None);
                    }
                };
            let c = Contexto {
                bd,
                persona: &cuenta.persona,
                datos: &Value::Null,
                uri: &hyper::Uri::default(),
                camino: &[],
                ahora,
                huella: &self.huella,
                ip: std::net::Ipv4Addr::LOCALHOST.into(),
                seguro: false,
                ficha_https: None,
                fallo_correo: self.portal.fallo_correo(),
                motor,
                aula,
                equipos: &mut Default::default(),
                temporales: &[],
            };
            let res = match que {
                Directo::Avisos if !origen => Err(Fallo::Aviso(
                    StatusCode::FORBIDDEN,
                    "Origen no permitido.".into(),
                )),
                Directo::Avisos => puede(&c, &self.id, false).map(|_| None),
                _ => preparar(&c, &self.id, ws).map(Some),
            };
            match res {
                Ok(v) => Ok(v),
                Err(f) => {
                    rechazo = Some(resolver(Err(f))?.respuesta);
                    Ok(None)
                }
            }
        })?;
        Ok(match rechazo {
            Some(r) => Err(r),
            None => Ok(vista),
        })
    }

    async fn avisar(self: Arc<Self>, ws: &mut Enchufe) -> Result<(), Error> {
        let mut pulso = self.portal.estado_pulso().await?;
        let mut ultimo = String::new();
        loop {
            pulso.borrow_and_update(); // lo que cambie desde aquí obliga a otra vuelta
            let Some(dato) = self
                .consultar(|x| aviso(&x.portal, &x.huella, &x.id))
                .await?
            else {
                return Ok(());
            };
            if dato != ultimo {
                ws.enviar(Message::text(dato.clone())).await?;
                ultimo = dato;
            }
            tokio::select! {
                _ = ws.oir(true) => return Ok(()),
                _ = timeout_at(Hora::now() + REPASO, pulso.changed()) => (),
            }
        }
    }

    async fn emitir(self: Arc<Self>, ws: &mut Enchufe, v: &Vista) -> Result<(), Error> {
        let (carpeta, uuid) = (self.portal.pantallas.clone(), v.uuid.clone());
        // El puntero lo sabe la consola de quien manda.
        let (abiertas, id) = self
            .consultar(|x| Ok((x.portal.estado()?.aula.abiertas.clone(), x.id.clone())))
            .await?;
        let mut espectador = self
            .portal
            .emisiones
            .lock()
            .map_err(|_| "Fallo al abrir la emisión.")?
            .ver(
                &self.id,
                move || abrir_pantalla(&carpeta, &uuid, ""),
                move || abiertas.puntero(&id),
            );
        let mut ultima = Hora::now();
        loop {
            if ultima.elapsed() > PERMISO {
                let publica = v.publica;
                if !self
                    .consultar(move |x| puede_seguir(&x.portal, &x.huella, &x.id, publica))
                    .await?
                {
                    return Ok(());
                }
                ultima = Hora::now();
            }
            let paso = tokio::select! {
                biased;
                _ = ws.oir(false) => return Ok(()),
                p = espectador.paso() => p?,
            };
            match paso {
                Paso::Enviar(Mensaje::Imagen(foto)) => {
                    ws.enviar(Message::binary(foto.as_ref().clone())).await?
                }
                Paso::Enviar(Mensaje::Cursor(d)) => ws.enviar(Message::text(d.to_string())).await?,
                Paso::Revisar => (),
                Paso::Fin => return Ok(()),
            }
        }
    }
}

impl PortalSolo {
    pub(in crate::solo) async fn estado_pulso(
        self: &Arc<Self>,
    ) -> Result<watch::Receiver<()>, Error> {
        let p = self.clone();
        tokio::task::spawn_blocking(move || Ok(p.estado()?.aula.pulso.subscribe())).await?
    }

    pub(in crate::solo) async fn abrir_directo(
        self: &Arc<Self>,
        mut r: Peticion,
        que: Directo,
        id: &str,
        seguro: bool,
    ) -> Respuesta {
        let mal_origen = || error(StatusCode::FORBIDDEN, "Origen no permitido.");
        if !origen(&r, seguro) {
            return mal_origen();
        }
        if !matches!(que, Directo::Avisos | Directo::Emision) {
            return self.abrir_pantalla(r, que, id, seguro).await;
        }
        let Some(huella) = sesion::huella(r.headers()) else {
            return error(StatusCode::UNAUTHORIZED, "Entra con tu cuenta.");
        };
        let abierta = Arc::new(Abierta {
            portal: self.clone(),
            huella,
            id: id.to_owned(),
        });
        let (clave, propio) = (clave(&r), mismo_origen(&r, seguro));
        let ws = clave.is_some();
        let vista = match abierta
            .consultar(move |x| x.permitir(que, propio, ws))
            .await
        {
            Ok(Ok(v)) => v,
            Ok(Err(res)) => return res,
            Err(_) => {
                return error(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "Algo ha fallado en el servidor. Inténtalo de nuevo.",
                );
            }
        };
        let Some(Ok(respuesta)) = clave.as_deref().map(|c| aceptar(c, None)) else {
            return error(StatusCode::BAD_REQUEST, "Petición no válida.");
        };
        let cliente = upgrade::on(&mut r);
        tokio::spawn(async move {
            let Ok(cliente) = cliente.await else { return };
            let mut ws = Enchufe::nuevo(cliente).await;
            // Si algo falla, se corta: el navegador vuelve a conectar por su cuenta.
            let _ = match &vista {
                Some(v) => abierta.emitir(&mut ws, v).await,
                None => abierta.avisar(&mut ws).await,
            };
            drop(vista);
            ws.cerrar().await;
        });
        respuesta
    }
}
