//! Quién puede entrar, cómo y hasta cuándo. Se pregunta al abrir y se vuelve a preguntar mientras dure.
use super::*;
use aula::{Uso, usar};
use crate::solo::nodos;
use pupitre::permisos::grupos_de;
use rusqlite::{OptionalExtension, Transaction};
use sesion::consultas::filas;

#[derive(Clone, Copy, PartialEq)]
pub(in crate::solo) enum Modo {
    Ssh,
    Web,
}
impl Modo {
    fn nombre(self) -> &'static str {
        match self {
            Self::Ssh => "ssh",
            Self::Web => "web",
        }
    }
}

/// Un escritorio tal como está ahora.
#[derive(Clone)]
pub(in crate::solo) struct Maquina {
    pub id: String,
    pub nombre: String,
    pub estado: String,
    pub uuid: String,
    generacion: i64,
    pub encendido: Option<f64>,
    pub so: String,
    pub dueno: i64,
    pub usuario: String,
    pub persona: String,
    visores: String,
}
impl Maquina {
    pub fn tunel(&self) -> pupitre::tunel::Escritorio {
        pupitre::tunel::Escritorio {
            id: self.id.clone(),
            uuid: self.uuid.clone(),
            generacion: self.generacion,
            encendido: self.encendido,
            so: self.so.clone(),
        }
    }
    pub fn windows(&self) -> bool {
        self.so.starts_with("win")
    }
    /// La misma máquina, encendida desde la misma vez y de la misma persona.
    pub fn misma(&self, otra: &Self) -> bool {
        self.id == otra.id
            && self.dueno == otra.dueno
            && self.uuid == otra.uuid
            && self.encendido == otra.encendido
    }
    fn visores(&self) -> Value {
        serde_json::from_str(&self.visores).unwrap_or_default()
    }
    pub fn usuario_rdp(&self) -> String {
        let v = self.visores();
        v["rdp_usuario"].as_str().unwrap_or_default().to_owned()
    }
}

pub(in crate::solo) fn maquina(bd: &Connection, id: &str) -> Result<Option<Maquina>, Error> {
    Ok(bd
        .query_row(
            "SELECT e.id,e.nombre,e.estado,e.uuid,e.generacion,e.encendido,e.so,e.dueno,p.usuario,p.nombre,e.visores
             FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
            [id],
            |f| {
                Ok(Maquina {
                    id: f.get(0)?,
                    nombre: f.get(1)?,
                    estado: f.get(2)?,
                    uuid: f.get::<_, Option<String>>(3)?.unwrap_or_default(),
                    generacion: f.get(4)?,
                    encendido: f.get(5)?,
                    so: f.get(6)?,
                    dueno: f.get(7)?,
                    usuario: f.get(8)?,
                    persona: f.get(9)?,
                    visores: f.get(10)?,
                })
            },
        )
        .optional()?)
}

// Qué está activado y para quién
pub(in crate::solo) fn general(bd: &Connection) -> Result<Value, Error> {
    let mut res = json!({"ssh":false,"web":false});
    if let Value::Object(datos) = sesion::ajuste(bd, "entradas")? {
        for (k, v) in datos {
            res[k] = v;
        }
    }
    Ok(res)
}
pub(in crate::solo) fn disponible(que: &str) -> bool {
    if que == "ssh" {
        config().ssh != 0
    } else {
        !config().web.is_empty()
    }
}
/// Activado, y para esta persona: todo el profesorado, y el alumnado que diga administración.
pub(in crate::solo) fn permite(bd: &Connection, p: &Persona, que: Modo) -> Result<bool, Error> {
    let q = que.nombre();
    Ok(disponible(q)
        && general(bd)?[q] == true
        && (p.al_menos(Rol::Docente) || p.accesible(bd, "entradas", q, None)?))
}

/// Lo que impone un examen a quien quiere entrar así.
fn examen(c: &Contexto<'_>, id: &str, que: &'static str, cuenta: bool) -> Res<()> {
    examen::antes_de_ver(c, id, que, cuenta)?.map_or(Ok(()), |por| no(409, por))
}

/// A un escritorio de otro servidor el portal no llega por dentro. Lo lee también el alumnado.
pub(in crate::solo) const SIN_CAMINO: &str =
    "Con este escritorio no se puede entrar así. Ábrelo aquí, en el navegador.";

/// A un escritorio de otro servidor el portal no llega por dentro. Lo lee también el alumnado.
pub(in crate::solo) const SIN_CAMINO: &str =
    "Con este escritorio no se puede entrar así. Ábrelo aquí, en el navegador.";

const PARADA: &str = "Tu docente ha parado la clase. Espera a que la reanude.";

/// Todo lo que hace falta para entrar ahora mismo por SSH o ver la web de un escritorio que ya se sabe que alcanza.
/// `cuenta`: si un examen lo impide, queda como intento.
pub(in crate::solo) fn exigir(c: &Contexto<'_>, m: &Maquina, que: Modo, cuenta: bool) -> Res<()> {
    let p = c.persona;
    if !permite(c.bd, p, que)? {
        return no(403, "Aquí no se puede entrar así. Pídeselo a tu docente.");
    }
    if m.windows() {
        return no(409, "Esto solo funciona con escritorios Linux.");
    }
    if nodos::de(c.bd, &m.id)?.is_some() {
        return no(409, SIN_CAMINO);
    }
    if m.estado != "listo" {
        let n = &m.nombre;
        return no(
            409,
            if m.estado == "arrancando" {
                format!("El escritorio «{n}» está arrancando. Espera un momento.")
            } else {
                format!("El escritorio «{n}» está parado. Inícialo en Pupitre y vuelve a probar.")
            },
        );
    }
    examen(c, &m.id, que.nombre(), cuenta)?;
    if p.id == m.dueno && c.aula.parada_para(c.bd, p, &m.id)? {
        return no(409, PARADA);
    }
    Ok(())
}

fn permite_rdp(bd: &Connection, m: &Maquina) -> Result<bool, Error> {
    // En el portal, sí de fábrica; en cada escritorio, no.
    let general = sesion::ajuste(bd, "visores")?["rdp"] != false;
    Ok(config().rdp && general && m.visores()["rdp"] == true)
}

/// Lo mismo para el escritorio remoto, que sigue las normas de los visores.
pub(in crate::solo) fn exigir_rdp(c: &mut Contexto<'_>, m: &Maquina, cuenta: bool) -> Res<()> {
    if !permite_rdp(c.bd, m)? {
        return no(403, "Este escritorio no se puede abrir de esa forma.");
    }
    if !matches!(m.estado.as_str(), "listo" | "arrancando") {
        return no(409, "Inicia antes el escritorio.");
    }
    examen(c, &m.id, "rdp", cuenta)?;
    if c.aula
        .deja_teclear(c.bd, c.persona, false, &m.id, m.dueno)?
    {
        return Ok(());
    }
    no(
        409,
        if c.persona.id == m.dueno {
            PARADA
        } else {
            "Con un programa se entra controlando. Ábrelo antes en el navegador y pulsa «Controlar»."
        },
    )
}

// Webs compartidas con la clase
/// ¿Puede verla por ser de su clase? Solo si un docente lo ha permitido, y solo ese puerto.
pub(in crate::solo) fn compartida(
    bd: &Connection,
    p: &Persona,
    id: &str,
    puerto: Option<u16>,
) -> Result<bool, Error> {
    if p.rol != Rol::Alumno {
        return Ok(false);
    }
    let x: Option<(u16, i64)> = bd
        .query_row(
            "SELECT w.puerto,p.id FROM web_compartida w JOIN escritorios y ON y.id=w.escritorio
             JOIN personas p ON p.id=y.dueno WHERE w.escritorio=? AND p.activa=1 AND y.estado<>'papelera'",
            [id],
            |f| Ok((f.get(0)?, f.get(1)?)),
        )
        .optional()?;
    let Some((suyo, dueno)) = x else {
        return Ok(false);
    };
    Ok(puerto.is_none_or(|n| n == suyo)
        && !grupos_de(bd, dueno)?.is_disjoint(&grupos_de(bd, p.id)?))
}

/// Webs de su clase que su docente deja ver.
pub(in crate::solo) fn companeros(bd: &Connection, p: &Persona) -> Result<Vec<Value>, Error> {
    if p.rol != Rol::Alumno || !permite(bd, p, Modo::Web)? {
        return Ok(vec![]);
    }
    let mut l = filas(
        bd,
        "SELECT e.id,e.nombre,e.estado,p.nombre persona,w.puerto,p.id dueno FROM web_compartida w
         JOIN escritorios e ON e.id=w.escritorio JOIN personas p ON p.id=e.dueno
         WHERE e.estado<>'papelera' AND p.activa=1 AND p.id<>? ORDER BY p.nombre,e.nombre",
        [p.id],
    )?;
    let mios = grupos_de(bd, p.id)?;
    let mut fuera = Vec::new();
    for x in &l {
        let id = x["id"].as_str().ok_or("Falta el escritorio.")?;
        if nodos::de(bd, id)?.is_some() {
            fuera.push(x["id"].clone());
        }
    }
    l.retain(|x| !fuera.contains(&x["id"]));
    let mut de_clase = BTreeMap::new();
    for x in &l {
        let id = x["dueno"].as_i64().ok_or("Falta el dueño.")?;
        if let std::collections::btree_map::Entry::Vacant(v) = de_clase.entry(id) {
            v.insert(!grupos_de(bd, id)?.is_disjoint(&mios));
        }
    }
    l.retain(|x| x["dueno"].as_i64().is_some_and(|id| de_clase[&id]));
    for x in &mut l {
        x.as_object_mut().map(|o| o.remove("dueno"));
    }
    Ok(l)
}

/// Alcanza el escritorio, o es la web que su clase puede ver.
pub(in crate::solo) fn que_vea(
    c: &Contexto<'_>,
    id: &str,
    puerto: u16,
    cuenta: bool,
) -> Res<Maquina> {
    if let Err(e) = usar(c, id, Uso::Ver)
        && !compartida(c.bd, c.persona, id, Some(puerto))?
    {
        return Err(e.into());
    }
    let m = existe(c.bd, id)?;
    exigir(c, &m, Modo::Web, cuenta)?;
    Ok(m)
}
pub(super) fn existe(bd: &Connection, id: &str) -> Res<Maquina> {
    maquina(bd, id)?.map_or_else(|| no(404, "Ese escritorio no existe."), Ok)
}

// Lo que está abierto
pub(super) enum Que {
    /// Ha entrado con esa clave. Sin máquina, aún no ha dicho a cuál va.
    Ssh(i64),
    Rdp {
        huella: String,
    },
    Web {
        huella: String,
        puerto: u16,
    },
}
/// Algo abierto. Cuando deja de estar permitido se cancela `fin`, y quien lo atiende corta.
pub(super) struct Viva {
    pub que: Que,
    pub persona: i64,
    pub maquina: Option<Maquina>,
    pub fin: CancellationToken,
    pub motivo: OnceLock<&'static str>,
    /// Peticiones en marcha. A lo que nadie usa se le pregunta con menos prisa.
    pub activas: AtomicUsize,
    pub mirada: tokio::sync::Mutex<Option<Instant>>,
}
impl Viva {
    pub fn nueva(que: Que, persona: i64, maquina: Option<Maquina>) -> Arc<Self> {
        Arc::new(Self {
            que,
            persona,
            maquina,
            fin: CancellationToken::new(),
            motivo: OnceLock::new(),
            activas: AtomicUsize::new(0),
            mirada: Default::default(),
        })
    }
    pub fn cortar(&self, motivo: &'static str) {
        let _ = self.motivo.set(motivo);
        self.fin.cancel();
    }
}

/// Lo de `f` va en una transacción, con la base y el aula tal como están ahora. Si hay un problema, no se guarda nada.
pub(in crate::solo) fn con<T>(
    estado: &mut Estado,
    f: impl FnOnce(&Transaction<'_>, &mut directo::Aula, &mut Equipos, f64) -> Res<T>,
) -> Res<T> {
    let Estado {
        bd, aula, equipos, ..
    } = estado;
    let mut problema = None;
    let hecho = bd.a_la_vez(|bd| {
        f(bd, aula, equipos, segundos()?).map_err(|p| {
            problema = Some(p);
            Error::from("Operación denegada.")
        })
    });
    match (hecho, problema) {
        (Ok(v), _) => Ok(v),
        (Err(_), Some(p)) => Err(p),
        (Err(e), None) => Err(e.into()),
    }
}

/// Lo que necesitan las comprobaciones que ya existen.
pub(in crate::solo) fn contexto<T>(
    portal: &PortalSolo,
    bd: &Transaction<'_>,
    aula: &mut directo::Aula,
    persona: &Persona,
    huella: &str,
    ahora: f64,
    f: impl FnOnce(&mut Contexto<'_>) -> Res<T>,
) -> Res<T> {
    f(&mut Contexto {
        bd,
        persona,
        datos: &Value::Null,
        uri: &hyper::Uri::default(),
        camino: &[],
        ahora,
        huella,
        ip: std::net::Ipv4Addr::LOCALHOST.into(),
        seguro: false,
        ficha_https: None,
        fallo_correo: portal.fallo_correo(),
        motor: &mut Simulado::nuevo([]),
        aula,
        equipos: &mut Default::default(),
        temporales: &[],
        moviendo: &[],
    })
}

/// Quien tiene esa sesión, si puede usar el portal ahora y no está viendo como otra persona.
pub(super) fn de_sesion(
    portal: &PortalSolo,
    bd: &Connection,
    huella: &str,
    ahora: f64,
) -> Res<Persona> {
    match portal.autorizar(bd, huella, ahora, Rol::Alumno, false, true)? {
        Ok((c, _)) => Ok(c.persona),
        Err(r) => Err(Problema::escrita(r.unwrap_or_else(pendiente))),
    }
}
/// La persona, si ahora mismo puede usar el portal.
pub(in crate::solo) fn de_numero(
    portal: &PortalSolo,
    bd: &Connection,
    id: i64,
    ahora: f64,
) -> Result<Option<Persona>, Error> {
    sesion::por_numero(bd, id, ahora, portal.fallo_correo())
}

const CERRADA: &str =
    "Se ha cerrado la entrada: el escritorio se ha parado o ya no tienes permiso.";
const SIN_CLAVE: &str = "Se ha quitado esta clave.";
const PARADO: &str = "El escritorio se ha parado.";

/// Por qué hay que cortar, o nada si puede seguir.
pub(super) fn sobra(
    portal: &PortalSolo,
    estado: &mut Estado,
    v: &Viva,
) -> Result<Option<&'static str>, Error> {
    let mirado = con(estado, |bd, aula, equipos, ahora| {
        let (persona, huella) = match &v.que {
            Que::Ssh(clave) => {
                let suya = bd
                    .prepare("SELECT 1 FROM claves_ssh WHERE id=? AND persona=?")?
                    .exists([*clave, v.persona])?;
                if !suya {
                    return Ok(Some(SIN_CLAVE));
                }
                let Some(p) = de_numero(portal, bd, v.persona, ahora)? else {
                    return Ok(Some(CERRADA));
                };
                (p, "")
            }
            Que::Rdp { huella } | Que::Web { huella, .. } => {
                (de_sesion(portal, bd, huella, ahora)?, huella.as_str())
            }
        };
        if persona.id != v.persona {
            return Ok(Some(CERRADA));
        }
        let Some(antes) = &v.maquina else {
            let deja = permite(bd, &persona, Modo::Ssh)?;
            return Ok((!deja).then_some(CERRADA));
        };
        let Some(m) = maquina(bd, &antes.id)?.filter(|m| m.misma(antes)) else {
            return Ok(Some(PARADO));
        };
        if !matches!(m.estado.as_str(), "listo" | "arrancando") {
            return Ok(Some(PARADO));
        }
        contexto(portal, bd, aula, &persona, huella, ahora, |c| {
            match &v.que {
                Que::Ssh(_) => {
                    usar(c, &m.id, Uso::Seguir)?;
                    exigir(c, &m, Modo::Ssh, false)
                }
                Que::Web { puerto, .. } => {
                    que_vea(c, &m.id, *puerto, false)?;
                    if persona.id == m.dueno && v.activas.load(SeqCst) > 0 {
                        equipos.mirar(&m.id, ahora);
                    }
                    Ok(())
                }
                Que::Rdp { .. } => {
                    usar(c, &m.id, Uso::Seguir)?;
                    if persona.id != m.dueno {
                        // Quien ya entró controlando sigue, y mientras siga no se le olvida.
                        c.aula.deja_teclear(c.bd, &persona, false, &m.id, m.dueno)?;
                        return Ok(());
                    }
                    exigir_rdp(c, &m, false)
                }
            }
        })?;
        Ok(None)
    });
    Ok(match mirado {
        Ok(v) => v,
        // Si no se sabe, se corta.
        Err(_) => Some(CERRADA),
    })
}
