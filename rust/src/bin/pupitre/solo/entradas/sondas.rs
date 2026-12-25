//! Lo que no se puede contestar sin hablar antes con la máquina. La petición comprueba permisos y deja dicho qué falta; aquí, ya sin la
//! base cogida, se pregunta con plazo, se vuelve a comprobar y se escribe la respuesta.
use super::*;
use permisos::{Que, con, contexto, de_sesion, exigir_rdp, que_vea};
use tokio::task::JoinSet;

/// Va dentro de la respuesta de una ruta y nunca llega al navegador.
#[derive(Clone)]
pub(in crate::solo) enum Pide {
    Puertos(Box<Maquina>),
    /// En cuáles escucha ese puerto.
    Clase(Vec<Maquina>, u16),
    Web {
        maquina: Box<Maquina>,
        puerto: u16,
        huella: String,
    },
    Rdp {
        maquina: Box<Maquina>,
        huella: String,
    },
}
impl Pide {
    pub(in crate::solo) fn cambio(self) -> Cambio {
        let mut c = Cambio::json(StatusCode::OK, Value::Null, None);
        c.respuesta.extensions_mut().insert(self);
        c
    }
}

/// Lo que se suele encontrar dentro, para que quien elige puerto sepa cuál es el suyo. Nada si no se sabe; vacío si no es una web.
fn conocido(p: u16) -> Option<&'static str> {
    Some(match p {
        80 => "Servidor web (Apache, Nginx)",
        3000 => "Node o similar",
        4200 => "Angular",
        5000 => "Flask",
        5173 => "Vite",
        8000 => "Django o Python",
        8080 => "Servidor web",
        21 | 22 | 25 | 53 | 110 | 111 | 139 | 143 | 443 | 445 | 631 | 3306 | 3350 | 5355 | 3389
        | 5432 | 5900 | 6379 | 27017 => "",
        _ => return None,
    })
}

/// Preguntas a la vez a un mismo escritorio, entre todo el mundo.
const POR_ESCRITORIO: usize = 2;
struct Turno<'a> {
    e: &'a Entradas,
    id: &'a str,
    sitio: Option<tokio::sync::SemaphorePermit<'a>>,
}
impl Drop for Turno<'_> {
    fn drop(&mut self) {
        let mut l = coger(&self.e.preguntando);
        if let Some(n) = l.get_mut(self.id) {
            *n -= 1;
            if *n == 0 {
                l.remove(self.id);
            }
        }
    }
}
impl Entradas {
    async fn turno<'a>(&'a self, id: &'a str) -> Res<Turno<'a>> {
        {
            let mut l = coger(&self.preguntando);
            let n = l.entry(id.to_owned()).or_default();
            if *n >= POR_ESCRITORIO {
                return no(429, "Demasiadas peticiones a la vez.");
            }
            *n += 1;
        }
        let sitio = None;
        let mut t = Turno { e: self, id, sitio };
        t.sitio = Some(self.preguntas.acquire().await.map_err(Error::from)?);
        Ok(t)
    }
    async fn escuchan(&self, m: &Maquina) -> Res<Vec<u16>> {
        let _turno = self.turno(&m.id).await?;
        Ok(self.tuneles.puertos(&m.tunel()).await?)
    }
}

/// Lo que se le pregunta a una máquina para saber si ya se puede entrar. De lo que conteste solo se miran puertos y una palabra.
const RESPONDE: &str =
    "ss -Hltn | awk '{print $4}' | sort -u | head -80; test -x /usr/sbin/sshd && echo sshd";

/// Saluda al escritorio remoto y cuelga. Si no, por qué.
pub(in crate::solo) async fn responde_rdp(portal: &PortalSolo, m: &Maquina) -> Result<(), String> {
    let _turno = portal.entradas.turno(&m.id).await.map_err(|p| p.texto)?;
    let saludo = rdp::saludar(portal, m, &rdp::PIDE);
    match tokio::time::timeout(Duration::from_secs(6), saludo).await {
        Ok(Ok(_)) => Ok(()),
        Ok(Err(p)) => Err(p.texto),
        Err(_) => Err(rdp::NO_RESPONDE.into()),
    }
}

/// Los puertos en los que escucha y si tiene servidor SSH. Nada si su agente no contesta. Bloquea, con plazo.
pub(in crate::solo) fn dentro(portal: &PortalSolo, uuid: &str) -> Option<(Vec<u16>, bool)> {
    use pupitre::{guiones, tunel::Motor};
    let orden = ["-c", guiones::LEE, "sh"].map(str::to_owned);
    let entrada = guiones::por_la_entrada::<&str>(RESPONDE, &[]);
    let sale = portal
        .entradas
        .camino
        .orden(uuid, "/bin/sh", &orden, &entrada, 4);
    let sale = sale.ok().flatten()?;
    let sshd = sale.split(|&b| b == b'\n').any(|l| l == b"sshd");
    Some((pupitre::tunel::puertos(&sale), sshd))
}

pub(in crate::solo) async fn pedir(
    portal: &Arc<PortalSolo>,
    mut r: Respuesta,
    host: &str,
    seguro: bool,
) -> Respuesta {
    let Some(que) = r.extensions_mut().remove::<Pide>() else {
        return r;
    };
    if !r.status().is_success() {
        return r;
    }
    let dato = match que {
        Pide::Puertos(m) => puertos(portal, &m).await,
        Pide::Clase(l, puerto) => clase(portal, l, puerto).await,
        Pide::Web {
            maquina,
            puerto,
            huella,
        } => web(portal, *maquina, puerto, huella, host, seguro).await,
        Pide::Rdp { maquina, huella } => rdp(portal, *maquina, huella).await,
    };
    match dato {
        Ok(v) => sesion::json_respuesta(StatusCode::OK, v),
        Err(p) => p.responder(),
    }
}

async fn puertos(portal: &PortalSolo, m: &Maquina) -> Res<Value> {
    let l = portal.entradas.escuchan(m).await?;
    Ok(l.into_iter()
        .map(|n| {
            let que = conocido(n);
            json!({"puerto":n,"que":que.unwrap_or_default(),"web":que != Some("")})
        })
        .collect())
}

async fn clase(portal: &Arc<PortalSolo>, l: Vec<Maquina>, puerto: u16) -> Res<Value> {
    let turno = Arc::new(Semaphore::new(6));
    let mut todas = JoinSet::new();
    for m in l {
        let (p, turno) = (portal.clone(), turno.clone());
        todas.spawn(async move {
            let _turno = turno.acquire().await;
            let hay = p.entradas.escuchan(&m).await;
            (m.id, hay.ok().map(|l| l.contains(&puerto)))
        });
    }
    let mut res = serde_json::Map::new();
    while let Some(x) = todas.join_next().await {
        let (id, hay) = x?;
        res.insert(id, json!(hay));
    }
    Ok(res.into())
}

/// El nombre con el que el navegador llega al portal, sin el puerto.
fn servidor(host: &str) -> Res<String> {
    let n = match host.find(']') {
        Some(n) if host.starts_with('[') => &host[..=n],
        _ => host.split(':').next().unwrap_or_default(),
    };
    let puede = |b: u8| b.is_ascii_alphanumeric() || b"[].:-".contains(&b);
    if !(1..=253).contains(&n.len()) || !n.bytes().all(puede) {
        return no(400, "No se reconoce la dirección del portal.");
    }
    Ok(n.to_ascii_lowercase())
}

async fn web(
    portal: &Arc<PortalSolo>,
    m: Maquina,
    puerto: u16,
    huella: String,
    host: &str,
    seguro: bool,
) -> Res<Value> {
    let servidor = servidor(host)?;
    let webs = coger(&portal.entradas.webs).clone().ok_or_else(|| {
        Problema::nuevo(
            409,
            "Las webs de los escritorios no están en marcha. Avisa a administración.",
        )
    })?;
    let h = webs.hueco(portal, &m.id, puerto).await?;
    let (p, hueco) = (portal.clone(), h.clone());
    let viva = tokio::task::spawn_blocking(move || -> Res<_> {
        let mut estado = p.estado()?;
        let (viva, sena) = con(&mut estado, |bd, aula, _, ahora| {
            let persona = de_sesion(&p, bd, &huella, ahora)?;
            contexto(&p, bd, aula, &persona, &huella, ahora, |c| {
                let y = que_vea(c, &m.id, puerto, false)?;
                if !y.misma(&m) {
                    return no(409, "El escritorio está parado.");
                }
                let sena = webs::apuntar_puerto(c.bd, &hueco, ahora)?;
                if persona.id != y.dueno {
                    anotar(
                        c,
                        &format!("Abre la web de «{}» de {}", y.nombre, y.usuario),
                    )?;
                }
                let que = Que::Web {
                    huella: huella.clone(),
                    puerto,
                };
                Ok((permisos::Viva::nueva(que, persona.id, Some(y)), sena))
            })
        })?;
        hueco.poner_sena(sena);
        p.entradas.apuntar(&viva);
        Ok(viva)
    })
    .await??;
    Ok(json!({"url": webs.billete(&servidor, seguro, &h, viva)?}))
}

async fn rdp(portal: &Arc<PortalSolo>, m: Maquina, huella: String) -> Res<Value> {
    let turno = portal.entradas.turno(&m.id).await?;
    let (_, x224, _) = rdp::saludar(portal, &m, &rdp::PIDE).await?;
    drop(turno);
    let elige = cleanpath::elegida(&x224)
        .filter(|n| *n != 0)
        .ok_or_else(|| Problema::nuevo(409, rdp::NO_CIFRA))?;
    let p = portal.clone();
    tokio::task::spawn_blocking(move || -> Res<Value> {
        let mut estado = p.estado()?;
        con(&mut estado, |bd, aula, _, ahora| {
            let persona = de_sesion(&p, bd, &huella, ahora)?;
            contexto(&p, bd, aula, &persona, &huella, ahora, |c| {
                aula::usar(c, &m.id, aula::Uso::Abrir)?;
                let y = permisos::existe(c.bd, &m.id)?;
                if !y.misma(&m) {
                    return no(409, "Inicia antes el escritorio.");
                }
                exigir_rdp(c, &y, false)?;
                Ok(
                    json!({"nombre":y.nombre,"persona":y.persona,"propio":y.dueno==persona.id,
                    "usuario":y.usuario_rdp(),"windows":y.windows(),"nla":elige!=1,
                    "billete":p.entradas.dar_billete(persona.id,&y.id)?}),
                )
            })
        })
    })
    .await?
}
