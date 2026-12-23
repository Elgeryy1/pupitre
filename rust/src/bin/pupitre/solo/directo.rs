//! El aula mientras ocurre: controlar, parar la clase, enseñar una pantalla y avisar a las consolas abiertas.
//! Lo que dura una clase vive en memoria: si el portal se reinicia, nadie se queda bloqueado.
use super::*;
use aula::{Ambito, hecho, puede};
use pupitre::permisos::valor;
use recursos::{Fallo, Res, conflicto, resolver};
use rusqlite::{OptionalExtension, params_from_iter};
use sesion::consultas::filas;
use std::{
    collections::{HashMap, HashSet},
    time::Instant,
};
use tokio::sync::watch;

mod canales;
mod enchufe;
#[cfg(test)]
mod pruebas;
pub(super) use canales::directo;

/// Sin noticias del docente, se suelta la clase. Un navegador oculto pregunta cada minuto.
const AUSENTE: Duration = Duration::from_secs(100);
/// Lo que se recuerda el modo «controlar» tras cortarse la conexión.
const MANDO: Duration = Duration::from_secs(20);

#[derive(Clone)]
pub(super) struct Puesto {
    pub id: String,
    pub persona: i64,
    pub de: String,
    pub ambito: Ambito,
    pub desde: f64,
}
impl Puesto {
    fn nuevo(c: &Contexto<'_>, ambito: Ambito) -> Result<Self, Error> {
        Ok(Self {
            id: format!("{:08x}", rand::random::<u32>()),
            persona: c.persona.id,
            de: nombre(c.bd, c.persona.id)?,
            ambito,
            desde: c.ahora,
        })
    }
}
#[derive(Clone)]
pub(super) struct Muestra {
    pub puesto: Puesto,
    pub escritorio: String,
    pub titular: String,
    pub ajena: bool,
}
impl Muestra {
    pub fn json(&self) -> Value {
        json!({"escritorio":self.escritorio,"de":self.puesto.de,"titular":self.titular,"ajena":self.ajena})
    }
}

/// Quien está dentro de un escritorio. Hoy solo las emisiones; las consolas se añadirán aquí con `manda`.
struct Dentro {
    escritorio: String,
    persona: i64,
    nombre: String,
    suplente: bool,
    manda: bool,
}
type Mirones = Arc<Mutex<Vec<Arc<Dentro>>>>;

/// Cada petición trabaja sobre una copia, que sustituye a la original si se confirma SQLite.
/// El aviso y los mirones son los mismos en todas las copias.
#[derive(Clone)]
pub struct Aula {
    vistos: HashMap<i64, Instant>,
    pub(super) bloqueos: Vec<Puesto>,
    pub(super) muestras: Vec<Muestra>,
    modos: HashMap<(i64, String), Instant>,
    mirones: Mirones,
    pulso: Arc<watch::Sender<()>>,
    pub(super) intentos: examen::Intentos,
    pub(super) puertas: Arc<visores::Puertas>,
}
impl Default for Aula {
    fn default() -> Self {
        Self {
            vistos: HashMap::new(),
            bloqueos: vec![],
            muestras: vec![],
            modos: HashMap::new(),
            mirones: Default::default(),
            pulso: Arc::new(watch::channel(()).0),
            intentos: Default::default(),
            puertas: Default::default(),
        }
    }
}

/// Mientras exista, esa persona cuenta como que está mirando.
struct Plaza {
    quien: Arc<Dentro>,
    mirones: Mirones,
    pulso: Arc<watch::Sender<()>>,
}
impl Drop for Plaza {
    fn drop(&mut self) {
        if let Ok(mut l) = self.mirones.lock() {
            l.retain(|x| !Arc::ptr_eq(x, &self.quien));
        }
        self.pulso.send_replace(());
    }
}

fn nombre(bd: &Connection, id: i64) -> Result<String, Error> {
    Ok(bd.query_row("SELECT nombre FROM personas WHERE id=?", [id], |f| f.get(0))?)
}
pub(super) fn persona(bd: &Connection, id: i64) -> Result<Option<Persona>, Error> {
    let Some((rol, categoria)) = bd
        .query_row("SELECT rol,categoria FROM personas WHERE id=?", [id], |f| {
            Ok((f.get::<_, String>(0)?, f.get(1)?))
        })
        .optional()?
    else {
        return Ok(None);
    };
    let rol = serde_json::from_value(rol.into())?;
    Ok(Some(Persona { id, rol, categoria }))
}

/// Si algún escritorio del ámbito cumple esa condición. El alcance es el de quien lo puso, tal como esté ahora.
fn cumple(bd: &Connection, a: &Ambito, sql: &str, id: &dyn rusqlite::ToSql) -> Result<bool, Error> {
    let (donde, args) = a.dentro(persona(bd, a.de)?.as_ref());
    let mut todos: Vec<&dyn rusqlite::ToSql> = vec![id];
    todos.extend(args.iter().map(|x| x as &dyn rusqlite::ToSql));
    Ok(bd
        .prepare(&format!(
            "SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {sql}=? AND {donde}"
        ))?
        .exists(params_from_iter(todos))?)
}

impl Aula {
    /// Algo ha cambiado: se avisa a las consolas abiertas. Quien despierte espera a que termine la petición en curso.
    pub fn cambio(&self) {
        self.pulso.send_replace(());
    }

    fn bloqueo_de(&self, bd: &Connection, p: &Persona, id: &str) -> Result<Option<&Puesto>, Error> {
        if p.rol != Rol::Alumno {
            return Ok(None);
        }
        for b in &self.bloqueos {
            if cumple(bd, &b.ambito, "e.id", &id)? {
                return Ok(Some(b));
            }
        }
        Ok(None)
    }

    /// Si llegan a la máquina su teclado y su ratón. Preguntarlo mantiene el modo «controlar».
    pub(super) fn deja_teclear(
        &mut self,
        bd: &Connection,
        p: &Persona,
        suplente: bool,
        id: &str,
        dueno: i64,
    ) -> Result<bool, Error> {
        if p.id == dueno && !suplente {
            return Ok(self.bloqueo_de(bd, p, id)?.is_none());
        }
        Ok(match self.modos.get_mut(&(p.id, id.to_owned())) {
            Some(t) => {
                *t = Instant::now();
                true
            }
            None => false,
        })
    }

    /// Cuántas consolas hay abiertas.
    pub(super) fn mirando(&self, _: &str) -> Result<usize, Error> {
        Ok(0)
    }

    /// La pantalla que se está enseñando a esa persona, si alguna.
    pub(super) fn muestra_de(
        &self,
        bd: &Connection,
        p: &Persona,
    ) -> Result<Option<&Muestra>, Error> {
        if p.rol != Rol::Alumno {
            return Ok(None);
        }
        for m in self.muestras.iter().rev() {
            if cumple(bd, &m.puesto.ambito, "p.id", &p.id)? {
                return Ok(Some(m));
            }
        }
        Ok(None)
    }

    /// Esa persona sigue ahí: conserva lo que haya parado o esté enseñando. No se guarda en la base.
    pub(super) fn visto(&mut self, persona: i64) {
        self.vistos.insert(persona, Instant::now());
    }

    /// Los escritorios con alguien dentro.
    pub(super) fn mirados(&self) -> Result<HashSet<String>, Error> {
        let l = self
            .mirones
            .lock()
            .map_err(|_| "Fallo al mirar quién está.")?;
        Ok(l.iter().map(|x| x.escritorio.clone()).collect())
    }

    fn cuantas(&self, id: &str, persona: i64) -> Result<usize, Error> {
        let l = self
            .mirones
            .lock()
            .map_err(|_| "Fallo al mirar quién está.")?;
        Ok(l.iter()
            .filter(|x| x.escritorio == id && x.persona == persona)
            .count())
    }

    fn entrar(&self, quien: Dentro) -> Result<Plaza, Error> {
        let quien = Arc::new(quien);
        self.mirones
            .lock()
            .map_err(|_| "Fallo al apuntar quién está.")?
            .push(quien.clone());
        self.cambio();
        Ok(Plaza {
            quien,
            mirones: self.mirones.clone(),
            pulso: self.pulso.clone(),
        })
    }

    /// `[{nombre, modo}]` de quienes están dentro, sin repetir personas ni contar a `menos` (0: a todas).
    pub(super) fn quien_mira(&self, id: &str, menos: i64) -> Result<Value, Error> {
        let l = self
            .mirones
            .lock()
            .map_err(|_| "Fallo al mirar quién está.")?;
        let mut res: Vec<(i64, &str, bool)> = vec![];
        for x in l
            .iter()
            .filter(|x| x.escritorio == id && (x.persona != menos || x.suplente))
        {
            match res.iter_mut().find(|y| y.0 == x.persona) {
                Some(y) => y.2 |= x.manda,
                None => {
                    let nombre = if x.suplente {
                        "Administración"
                    } else {
                        &x.nombre
                    };
                    res.push((x.persona, nombre, x.manda))
                }
            }
        }
        res.sort_by_key(|x| x.1);
        Ok(res
            .into_iter()
            .map(|(_, n, manda)| json!({"nombre":n,"modo":if manda{"controlar"}else{"mirar"}}))
            .collect())
    }

    /// Lo que la consola necesita saber ahora mismo.
    fn situacion(
        &self,
        bd: &Connection,
        p: &Persona,
        id: &str,
        dueno: i64,
    ) -> Result<Value, Error> {
        let propia = p.id == dueno;
        let ayuda = bd
            .query_row(
                "SELECT id,cuando FROM ayudas WHERE persona=? AND atendida IS NULL",
                [dueno],
                |f| Ok((f.get::<_, i64>(0)?, f.get::<_, f64>(1)?)),
            )
            .optional()?;
        let mostrada = self.muestras.iter().find(|m| m.escritorio == id);
        let mut res = json!({"propia":propia,"vigilada":propia && p.rol==Rol::Alumno,
            "mostrada":mostrada.map(|m|&m.puesto.ambito.nombre),"dentro":self.quien_mira(id,p.id)?,
            "ayuda":ayuda.map(|(id,cuando)|json!({"id":id,"cuando":cuando}))});
        if !propia {
            let mut parada = false;
            for b in &self.bloqueos {
                parada = parada || cumple(bd, &b.ambito, "e.id", &id)?;
            }
            res["de"] = nombre(bd, dueno)?.into();
            res["modo"] = if self.modos.contains_key(&(p.id, id.to_owned())) {
                "controlar"
            } else {
                "mirar"
            }
            .into();
            res["parada"] = parada.into();
            return Ok(res);
        }
        if let Some((_, cuando)) = ayuda {
            res["ayuda"]["puesto"] = bd
                .query_row(
                    "SELECT 1+COUNT(*) FROM ayudas a JOIN personas q ON q.id=a.persona JOIN personas yo ON yo.id=?
                    WHERE a.atendida IS NULL AND a.cuando<? AND q.categoria=yo.categoria AND q.grupo=yo.grupo",
                    params![p.id, cuando],
                    |f| f.get::<_, i64>(0),
                )?
                .into();
        }
        res["bloqueo"] = self
            .bloqueo_de(bd, p, id)?
            .map_or(Value::Null, |b| json!({"de":b.de}));
        res["mensajes"] = mensajes_de(bd, p.id)?.into();
        res["muestra"] = self
            .muestra_de(bd, p)?
            .filter(|m| m.escritorio != id)
            .map_or(Value::Null, Muestra::json);
        res["tareas"] = tareas_de(bd, p.id, Some(id))?.into();
        res["recogiendo"] = bd
            .query_row(
                "SELECT t.titulo FROM tarea_para x JOIN tareas t ON t.id=x.tarea WHERE x.escritorio=? AND x.entrega='copiando' LIMIT 1",
                [id],
                |f| f.get::<_, String>(0),
            )
            .optional()?
            .into();
        Ok(res)
    }

    /// Lo que se enseña se retira si su escritorio se para.
    pub fn retirar_paradas(&mut self, bd: &Connection) -> Result<(), Error> {
        let antes = self.muestras.len();
        let mut quedan = vec![];
        for m in &self.muestras {
            if bd
                .prepare(
                    "SELECT 1 FROM escritorios WHERE id=? AND estado IN('listo','arrancando')",
                )?
                .exists([&m.escritorio])?
            {
                quedan.push(m.clone());
            }
        }
        if quedan.len() != antes {
            self.muestras = quedan;
            self.cambio();
        }
        Ok(())
    }

    /// Suelta lo de quien ya no está y olvida los modos sin usar. Devuelve lo que hay que apuntar.
    fn vencer(&mut self, ahora: Instant) -> Vec<String> {
        let pasa = |t: Instant, tope| ahora.saturating_duration_since(t) > tope;
        let vistos = &self.vistos;
        let fuera = |x: &Puesto| vistos.get(&x.persona).is_none_or(|t| pasa(*t, AUSENTE));
        let sueltos: Vec<_> = self
            .bloqueos
            .extract_if(.., |b| fuera(b))
            .map(|b| format!("Suelta la clase «{}»: {} ya no está", b.ambito.nombre, b.de))
            .collect();
        let antes = self.muestras.len();
        self.muestras.retain(|m| !fuera(&m.puesto));
        self.modos.retain(|_, t| !pasa(*t, MANDO));
        let hay_cambio = !sueltos.is_empty() || self.muestras.len() != antes;
        // Lo que ya no decide nada no se guarda para siempre.
        self.vistos.retain(|_, t| !pasa(*t, AUSENTE));
        if hay_cambio {
            self.cambio();
        }
        sueltos
    }

    fn ocioso(&self) -> bool {
        self.bloqueos.is_empty()
            && self.muestras.is_empty()
            && self.modos.is_empty()
            && self.vistos.is_empty()
    }
}

pub(super) fn mensajes_de(bd: &Connection, persona: i64) -> Result<Vec<Value>, Error> {
    filas(
        bd,
        "SELECT id,de,texto,cuando FROM mensajes WHERE persona=? AND leido IS NULL ORDER BY id DESC LIMIT 10",
        [persona],
    )
}

/// Las del alumnado, todas o las de un escritorio, con lo que falta por entregar primero.
pub(super) fn tareas_de(
    bd: &Connection,
    persona: i64,
    escritorio: Option<&str>,
) -> Result<Vec<Value>, Error> {
    let mut l = filas(
        bd,
        "SELECT t.id,t.titulo,t.detalle,t.carpeta,t.limite,t.recoge,t.creado,q.nombre de,x.escritorio,x.reparto,x.entrega,x.entrega_aviso,x.entrega_cuando,x.entrega_por,x.n
        FROM tarea_para x JOIN tareas t ON t.id=x.tarea LEFT JOIN personas q ON q.id=t.autor
        WHERE x.persona=?1 AND t.estado='activa' AND x.reparto<>'sin' AND (?2 IS NULL OR x.escritorio=?2) ORDER BY t.creado DESC LIMIT 50",
        params![persona, escritorio],
    )?;
    let hecha = |x: &Value| recursos::vacio(&x["recoge"]) || x["entrega"] == "hecho";
    let limite = |x: &Value| x["limite"].as_f64().filter(|n| *n != 0.).unwrap_or(9e12);
    l.sort_by(|a, b| {
        hecha(a)
            .cmp(&hecha(b))
            .then(limite(a).total_cmp(&limite(b)))
    });
    Ok(l)
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if m != Method::POST {
        return None;
    }
    Some(match camino {
        ["aula", "modo"] => Ruta::nueva(Rol::Docente, |c| resolver(modo(c))),
        ["aula", "bloquear"] => Ruta::nueva(Rol::Docente, |c| resolver(bloquear(c))),
        ["aula", "soltar"] => Ruta::nueva(Rol::Docente, |c| resolver(soltar(c))),
        ["aula", "mostrar"] => Ruta::nueva(Rol::Docente, |c| resolver(mostrar(c))),
        ["aula", "no-mostrar"] => Ruta::nueva(Rol::Docente, |c| resolver(no_mostrar(c))),
        _ => return None,
    })
}

fn modo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let e = puede(c, &valor(c.datos.get("escritorio")), false)?;
    let clave = (c.persona.id, e.id);
    let controla = c.datos["modo"] == "controlar";
    if controla == c.aula.modos.contains_key(&clave) {
        return hecho(None);
    }
    c.aula.cambio();
    if controla {
        c.aula.modos.insert(clave, Instant::now());
        return hecho(Some(format!(
            "Toma el control de la pantalla de {}",
            e.usuario
        )));
    }
    c.aula.modos.remove(&clave);
    hecho(None)
}

fn bloquear(c: &mut Contexto<'_>) -> Res<Cambio> {
    let ambito = Ambito::leer(c, &c.datos["ambito"])?;
    let yo = c.persona.id;
    if c.aula
        .bloqueos
        .iter()
        .any(|b| b.persona == yo && b.ambito.valor == ambito.valor)
    {
        return hecho(None);
    }
    let registro = format!(
        "Para la clase «{}»: teclado y ratón bloqueados",
        ambito.nombre
    );
    let nuevo = Puesto::nuevo(c, ambito)?;
    c.aula.bloqueos.push(nuevo);
    c.aula.visto(yo);
    c.aula.cambio();
    hecho(Some(registro))
}

/// Lo quita quien lo puso o cualquiera que gobierne ese ámbito.
fn mio<'a>(c: &Contexto<'_>, mut lista: impl Iterator<Item = &'a Puesto>) -> Res<Option<Puesto>> {
    let Some(x) = lista.find(|x| c.datos["id"] == x.id.as_str()) else {
        return Ok(None);
    };
    if x.persona != c.persona.id {
        x.ambito.gobierna(c.bd, c.persona)?;
    }
    Ok(Some(x.clone()))
}

fn soltar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let Some(b) = mio(c, c.aula.bloqueos.iter())? else {
        return hecho(None);
    };
    c.aula.bloqueos.retain(|x| x.id != b.id);
    c.aula.cambio();
    hecho(Some(format!("Suelta la clase «{}»", b.ambito.nombre)))
}

fn mostrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let ambito = Ambito::leer(c, &c.datos["ambito"])?;
    let e = puede(c, &valor(c.datos.get("escritorio")), false)?;
    if e.estado != "listo" {
        return conflicto("Enciende antes ese escritorio.".into());
    }
    let registro = format!("Muestra la pantalla de {} a «{}»", e.usuario, ambito.nombre);
    let nueva = Muestra {
        titular: nombre(c.bd, e.dueno)?,
        ajena: e.dueno != c.persona.id,
        escritorio: e.id,
        puesto: Puesto::nuevo(c, ambito)?,
    };
    c.aula
        .muestras
        .retain(|m| m.puesto.ambito.valor != nueva.puesto.ambito.valor);
    c.aula.muestras.push(nueva);
    c.aula.visto(c.persona.id);
    c.aula.cambio();
    hecho(Some(registro))
}

fn no_mostrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let Some(m) = mio(c, c.aula.muestras.iter().map(|m| &m.puesto))? else {
        return hecho(None);
    };
    c.aula.muestras.retain(|x| x.puesto.id != m.id);
    c.aula.cambio();
    hecho(Some(format!(
        "Deja de mostrar una pantalla a «{}»",
        m.ambito.nombre
    )))
}

fn revisar(bd: &mut Escritor, aula: &mut Aula, ahora: Instant) -> Result<(), Error> {
    if aula.ocioso() {
        return Ok(());
    }
    let mut copia = aula.clone();
    let sueltos = copia.vencer(ahora);
    if !sueltos.is_empty() {
        let hora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
        bd.a_la_vez(|bd| {
            for que in &sueltos {
                bd.execute(
                    "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
                    params![hora, que],
                )?;
            }
            Ok(())
        })?;
    }
    *aula = copia;
    aula.retirar_paradas(&bd.0)
}

impl PortalSolo {
    pub(crate) fn vigilar_aula(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(2)).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || {
                    let mut estado = p.estado()?;
                    let Estado { bd, aula, .. } = &mut *estado;
                    revisar(bd, aula, Instant::now())
                })
                .await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se ha podido revisar el aula.");
                }
            }
        });
    }
}
