//! Si cada forma de abrir un escritorio ya responde. No hay ningún bucle: se pregunta porque alguien pide su página, solo a los
//! escritorios en marcha que salen en ella, pocos a la vez y con plazo. Lo sabido se guarda en memoria y es lo que dice `/api/estado`.
//! Lo que contesta una máquina es hostil: nada suyo llega al navegador; los motivos son frases de aquí.
use super::*;
use entradas::permisos::maquina;
use std::{
    borrow::Cow,
    collections::{BTreeMap, HashMap},
    io::Read,
    os::unix::net::UnixStream,
    sync::{MutexGuard, PoisonError},
    time::Instant,
};
use tokio::sync::{OwnedSemaphorePermit, Semaphore};

/// Escritorios a los que se pregunta a la vez en todo el servidor.
const A_LA_VEZ: usize = 3;
const MUDO: &str = "El escritorio no contesta. Reinícialo; si has instalado tú el sistema, le falta qemu-guest-agent.";
const SIN_SSHD: &str =
    "Falta el servidor SSH: dentro del escritorio, ejecuta sudo apt install openssh-server.";
const PANTALLA: &str = "La pantalla no responde. Para el escritorio y vuelve a iniciarlo.";
const REMOTO: &str = "El escritorio remoto no responde. Reinicia el escritorio; si sigue igual, usa el navegador y mira que dentro esté activado.";

struct Tiempos {
    /// Cuánto se espera a una máquina antes de decir que algo falla. La pantalla, que es del servidor, la sexta parte.
    plazo: Duration,
    repaso: Duration,
}
/// Con el motor de mentira no hay a quién preguntar: solo se mira si la prueba lo pide, con «plazo,repaso» en segundos.
fn tiempos(portal: &PortalSolo) -> Option<Tiempos> {
    static PRUEBA: std::sync::OnceLock<Option<(f64, f64)>> = std::sync::OnceLock::new();
    let prueba = PRUEBA.get_or_init(|| {
        let v = env::var("VDI_PRUEBA_VISOR").ok()?;
        let (a, b) = v.split_once(',')?;
        Some((a.parse().ok()?, b.parse().ok()?))
    });
    let (plazo, repaso) = match prueba {
        _ if portal.puente.real().is_some() => (120., 3.),
        Some(x) => *x,
        None => return None,
    };
    Some(Tiempos {
        plazo: Duration::try_from_secs_f64(plazo).ok()?,
        repaso: Duration::try_from_secs_f64(repaso).ok()?,
    })
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Como {
    Espera,
    Si,
    No,
}
struct Forma {
    como: Como,
    motivo: Cow<'static, str>,
    desde: Instant,
    hecho: Option<Instant>,
    fallos: u8,
}
impl Forma {
    fn nueva() -> Self {
        Self {
            como: Como::Espera,
            motivo: "".into(),
            desde: Instant::now(),
            hecho: None,
            fallos: 0,
        }
    }
    /// La pantalla la pone el servidor: una vez que está, está mientras no se pare.
    fn toca(&self, nombre: &str, t: &Tiempos) -> bool {
        let Some(hecho) = self.hecho else {
            return true;
        };
        match self.como {
            Como::Si if matches!(nombre, "navegador" | "programa") => false,
            // Tras un tropiezo se vuelve a preguntar enseguida: no se ofrece durante minutos algo que ha dejado de ir.
            Como::Si if self.fallos == 0 => hecho.elapsed() >= t.repaso * 20,
            Como::Si | Como::Espera => hecho.elapsed() >= t.repaso,
            Como::No => hecho.elapsed() >= t.repaso * 5,
        }
    }
    fn anotar(&mut self, nombre: &str, r: Hallado, t: &Tiempos) {
        self.hecho = Some(Instant::now());
        let plazo = match nombre {
            "navegador" | "programa" => t.plazo / 6,
            _ => t.plazo,
        };
        match r {
            Ok(()) => (self.como, self.fallos) = (Como::Si, 0),
            // Un tropiezo suelto no quita lo que iba bien.
            Err((m, seguro)) => {
                if self.como == Como::Si {
                    self.fallos += 1;
                    if self.fallos < 2 && !seguro {
                        return;
                    }
                    (self.como, self.desde) = (Como::Espera, Instant::now());
                }
                if seguro || self.desde.elapsed() >= plazo {
                    (self.como, self.motivo) = (Como::No, m);
                }
            }
        }
    }
}
/// Bien, o la frase que lo explica y si ya es seguro que no se arregla esperando.
type Hallado = Result<(), (Cow<'static, str>, bool)>;

/// Un encendido concreto de un escritorio. Lo sabido de otro no vale.
type Arranque = (String, i64, Option<u64>, i64);
struct Sabido {
    arranque: Arranque,
    preguntando: bool,
    formas: BTreeMap<&'static str, Forma>,
}

pub(super) struct Listos {
    sabidos: Mutex<HashMap<String, Sabido>>,
    turno: Arc<Semaphore>,
}
impl Default for Listos {
    fn default() -> Self {
        Self {
            sabidos: Default::default(),
            turno: Arc::new(Semaphore::new(A_LA_VEZ)),
        }
    }
}
impl Listos {
    fn sabidos(&self) -> MutexGuard<'_, HashMap<String, Sabido>> {
        self.sabidos.lock().unwrap_or_else(PoisonError::into_inner)
    }
}

struct Pregunta {
    id: String,
    arranque: Arranque,
    formas: Vec<&'static str>,
    /// El de la web que su clase puede ver.
    puerto: Option<u16>,
    propio: bool,
    visto: Option<Instant>,
}

/// Las formas que tiene a mano quien mira. De los escritorios ajenos no se pregunta nada por dentro, salvo el escritorio remoto.
fn formas(e: &Value, propio: bool, entradas: &Value) -> Vec<&'static str> {
    let tiene = |v: &str| {
        e["visores"]
            .as_array()
            .is_some_and(|l| l.iter().any(|x| x == v))
    };
    // En otro servidor no hay camino para SSH ni para la web: ni se preguntan.
    let linux = !e["so"].as_str().unwrap_or_default().starts_with("win") && e["limitado"] != true;
    [
        ("navegador", !propio || tiene("navegador")),
        ("programa", tiene("programa")),
        ("rdp", tiene("rdp")),
        ("ssh", propio && linux && entradas["ssh"] == true),
        ("web", propio && linux && entradas["web"] == true),
    ]
    .into_iter()
    .filter_map(|(n, si)| si.then_some(n))
    .collect()
}

/// Añade a la página lo que se sabe y deja en marcha las preguntas que toquen. Aquí no se habla con ninguna máquina.
pub(super) fn mirar(
    portal: &Arc<PortalSolo>,
    bd: &Connection,
    persona: i64,
    mirando: bool,
    res: &mut Value,
) -> Result<(), Error> {
    let Some(t) = tiempos(portal) else {
        return Ok(());
    };
    let en_marcha: HashMap<String, Arranque> = bd
        .prepare("SELECT id,uuid,generacion,encendido,dueno FROM escritorios WHERE estado='listo'")?
        .query_map([], |f| {
            let uuid = f.get::<_, Option<String>>(1)?.unwrap_or_default();
            let encendido = f.get::<_, Option<f64>>(3)?.map(f64::to_bits);
            Ok((f.get(0)?, (uuid, f.get(2)?, encendido, f.get(4)?)))
        })?
        .collect::<rusqlite::Result<_>>()?;
    let entradas = res["entradas"].clone();
    let mut tocan = Vec::new();
    let mut sabidos = portal.listos.sabidos();
    sabidos.retain(|id, s| en_marcha.get(id) == Some(&s.arranque));
    for e in res["escritorios"].as_array_mut().into_iter().flatten() {
        let Some((id, arranque)) = e["id"].as_str().and_then(|id| en_marcha.get_key_value(id))
        else {
            continue;
        };
        let propio = e["dueno"] == persona;
        let suyas = formas(e, propio, &entradas);
        let s = sabidos.entry(id.clone()).or_insert_with(|| Sabido {
            arranque: arranque.clone(),
            preguntando: false,
            formas: Default::default(),
        });
        let (mut abre, mut mal) = (serde_json::Map::new(), serde_json::Map::new());
        let (mut pendientes, mut visto) = (Vec::new(), None);
        for n in suyas {
            let f = s.formas.entry(n).or_insert_with(Forma::nueva);
            if f.toca(n, &t) {
                pendientes.push(n);
                visto = visto.max(f.hecho);
            }
            // De los ajenos, lo que aún no se ha preguntado no se anuncia: no hay por qué hacerles esperar.
            if propio || f.hecho.is_some() {
                let como = match f.como {
                    Como::Espera => "espera",
                    Como::Si => "si",
                    Como::No => {
                        mal.insert(n.into(), json!(f.motivo));
                        "no"
                    }
                };
                abre.insert(n.into(), como.into());
            }
        }
        if !abre.is_empty() {
            e["abre"] = abre.into();
        }
        if !mal.is_empty() {
            e["abre_mal"] = mal.into();
        }
        if mirando && !s.preguntando && !pendientes.is_empty() {
            let puerto = e["web_compartida"].as_u64().and_then(|p| p.try_into().ok());
            tocan.push(Pregunta {
                id: id.clone(),
                arranque: arranque.clone(),
                formas: pendientes,
                puerto,
                propio,
                visto,
            });
        }
    }
    // Primero lo propio y, de eso, lo que lleva más sin mirarse. Lo que no quepa, en la siguiente vuelta.
    tocan.sort_by_key(|p| (!p.propio, p.visto));
    let hilo = tokio::runtime::Handle::current();
    for p in tocan {
        let Ok(turno) = portal.listos.turno.clone().try_acquire_owned() else {
            break;
        };
        if let Some(s) = sabidos.get_mut(&p.id) {
            s.preguntando = true;
        }
        hilo.spawn(preguntar(portal.clone(), p, turno));
    }
    Ok(())
}

fn anotar(portal: &PortalSolo, p: &Pregunta, forma: &str, r: Hallado) {
    let Some(t) = tiempos(portal) else {
        return;
    };
    let mut sabidos = portal.listos.sabidos();
    if let Some(s) = sabidos.get_mut(&p.id).filter(|s| s.arranque == p.arranque)
        && let Some(f) = s.formas.get_mut(forma)
    {
        f.anotar(forma, r, &t);
    }
}

/// La pantalla de la máquina. La del navegador tiene además que saludar como tal.
fn pantalla(portal: &PortalSolo, uuid: &str, forma: &str) -> Hallado {
    let tipo = if forma == "programa" { "-spice" } else { "" };
    match portal.puente.grafico(uuid, Some(true), tipo) {
        Ok(Ok(_)) if !tipo.is_empty() => Ok(()),
        Ok(Ok(fd)) => {
            let mut s = UnixStream::from(fd);
            let mut d = [0; 4];
            let leido = s
                .set_read_timeout(Some(Duration::from_secs(2)))
                .and_then(|()| s.read_exact(&mut d));
            if leido.is_ok() && &d == b"RFB " {
                Ok(())
            } else {
                Err((PANTALLA.into(), false))
            }
        }
        // Falta el aparato: esperar no lo trae.
        Ok(Err(texto)) => Err((texto.into(), !tipo.is_empty())),
        Err(_) => Err((PANTALLA.into(), false)),
    }
}

async fn preguntar(portal: Arc<PortalSolo>, p: Pregunta, turno: OwnedSemaphorePermit) {
    if let Err(e) = una_vuelta(&portal, &p).await {
        eprintln!("No se ha podido comprobar cómo se abre un escritorio: {e}");
    }
    if let Some(s) = portal.listos.sabidos().get_mut(&p.id) {
        s.preguntando = false;
    }
    drop(turno);
}

async fn una_vuelta(portal: &Arc<PortalSolo>, p: &Pregunta) -> Result<(), Error> {
    let (quien, id) = (portal.clone(), p.id.clone());
    let m = tokio::task::spawn_blocking(move || -> Result<_, Error> {
        maquina(&quien.estado()?.bd.0, &id)
    })
    .await??;
    // Parado o encendido otra vez mientras esperaba turno.
    let Some(m) = m.filter(|m| {
        m.estado == "listo"
            && m.uuid == p.arranque.0
            && m.encendido.map(f64::to_bits) == p.arranque.2
    }) else {
        return Ok(());
    };
    // De lo más rápido a lo más lento, y cada cosa se sabe en cuanto está.
    for forma in ["navegador", "programa"] {
        if p.formas.contains(&forma) {
            let (quien, uuid) = (portal.clone(), m.uuid.clone());
            let r = tokio::task::spawn_blocking(move || pantalla(&quien, &uuid, forma)).await?;
            anotar(portal, p, forma, r);
        }
    }
    if p.formas.contains(&"rdp") {
        let r = entradas::responde_rdp(portal, &m).await;
        // Sus textos son del portal. El de no contestar se cambia por uno que valga también para quien ya lo tiene activado.
        let r = r.map_err(|t| {
            let t = if t.starts_with("El escritorio remoto no responde") {
                REMOTO.into()
            } else {
                t.into()
            };
            (t, false)
        });
        anotar(portal, p, "rdp", r);
    }
    if !p.formas.iter().any(|f| matches!(*f, "ssh" | "web")) {
        return Ok(());
    }
    let (quien, uuid) = (portal.clone(), m.uuid.clone());
    let dentro = tokio::task::spawn_blocking(move || entradas::dentro(&quien, &uuid)).await?;
    if p.formas.contains(&"ssh") {
        let r = match &dentro {
            None => Err((MUDO.into(), false)),
            Some((_, false)) => Err((SIN_SSHD.into(), true)),
            Some(_) => Ok(()),
        };
        anotar(portal, p, "ssh", r);
    }
    if p.formas.contains(&"web") {
        let r = match (&dentro, p.puerto) {
            (None, _) => Err((MUDO.into(), false)),
            (Some((abiertos, _)), Some(n)) if !abiertos.contains(&n) => Err((
                format!(
                    "Nada responde en el puerto {n}. Abre tu programa web dentro del escritorio."
                )
                .into(),
                false,
            )),
            _ => Ok(()),
        };
        anotar(portal, p, "web", r);
    }
    Ok(())
}

#[test]
fn un_tropiezo_no_quita_lo_que_iba_bien() {
    let t = Tiempos {
        plazo: Duration::from_secs(60),
        repaso: Duration::ZERO,
    };
    let mal = || Err(("x".into(), false));
    let mut f = Forma::nueva();
    f.anotar("rdp", mal(), &t);
    assert_eq!(f.como, Como::Espera);
    f.anotar("rdp", Ok(()), &t);
    f.anotar("rdp", mal(), &t);
    assert_eq!(f.como, Como::Si);
    f.anotar("rdp", mal(), &t);
    assert_eq!(f.como, Como::Espera);
    f.desde -= t.plazo;
    f.anotar("rdp", mal(), &t);
    assert_eq!(f.como, Como::No);
    f.anotar("rdp", Ok(()), &t);
    assert_eq!(f.como, Como::Si);
    let mut s = Forma::nueva();
    s.anotar("ssh", Err(("y".into(), true)), &t);
    assert_eq!(s.como, Como::No);
}
