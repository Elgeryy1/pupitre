//! El aula mientras ocurre: controlar, parar la clase, enseñar una pantalla y avisar a las consolas abiertas.
//! Lo que dura una clase vive en memoria: si el portal se reinicia, nadie se queda bloqueado.
use super::*;
use aula::{Ambito, hecho, puede};
use pupitre::permisos::valor;
use recursos::{Fallo, Res, conflicto, resolver};
use rusqlite::{OptionalExtension, params_from_iter};
use sesion::consultas::filas;
use std::{collections::HashMap, time::Instant};
use tokio::sync::watch;

mod canales;
mod consolas;
mod diagnostico;
mod enchufe;
mod pantalla;
mod programas;
mod tinta;
pub use programas::Pasos;
#[cfg(test)]
mod pruebas;
use canales::hora;
pub(super) use canales::{directo, mirando};
use consolas::Abiertas;
pub(super) use consolas::Sitio;
pub(super) use enchufe::{aceptar, clave};

/// Sin noticias del docente, se suelta la clase. Un navegador oculto pregunta cada minuto.
const AUSENTE: Duration = Duration::from_secs(100);
/// Lo que se recuerda el modo «controlar» tras cortarse la conexión.
const MANDO: Duration = Duration::from_secs(20);

#[derive(Clone)]
struct Puesto {
    id: String,
    persona: i64,
    de: String,
    ambito: Ambito,
    desde: f64,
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
    fn json(&self) -> Value {
        json!({"id":self.id,"persona":self.persona,"de":self.de,"ambito":self.ambito.json(),"desde":self.desde})
    }
}
#[derive(Clone)]
struct Muestra {
    puesto: Puesto,
    escritorio: String,
    titular: String,
    ajena: bool,
}
impl Muestra {
    fn json(&self) -> Value {
        json!({"escritorio":self.escritorio,"de":self.puesto.de,"titular":self.titular,"ajena":self.ajena})
    }
}

/// Quien mira un escritorio sin abrir su pantalla.
struct Dentro {
    escritorio: String,
    persona: i64,
    nombre: String,
    suplente: bool,
}
type Mirones = Arc<Mutex<Vec<Arc<Dentro>>>>;

/// Cada petición trabaja sobre una copia, que sustituye a la original si se confirma SQLite.
/// El aviso y los mirones son los mismos en todas las copias.
#[derive(Clone)]
pub struct Aula {
    vistos: HashMap<i64, Instant>,
    bloqueos: Vec<Puesto>,
    pub(super) parejas: Vec<copiloto::Pareja>,
    muestras: Vec<Muestra>,
    modos: HashMap<(i64, String), Instant>,
    mirones: Mirones,
    abiertas: Arc<Abiertas>,
    pulso: Arc<watch::Sender<()>>,
    tinta: Arc<tinta::Tinta>,
    pub(super) intentos: examen::Intentos,
    pub(super) examenes: examen::Memoria,
    pub(super) puertas: Arc<visores::Puertas>,
    pub(super) practicas: practicas::Memoria,
    pub(super) cambiado: cambiado::Memoria,
    pub(super) permitidos: asistente::Permitidos,
    pub(super) presentes: asistente::Presentes,
    pub(super) red_viva: red_viva::Memoria,
}
impl Default for Aula {
    fn default() -> Self {
        let pulso = Arc::new(watch::channel(()).0);
        Self {
            vistos: HashMap::new(),
            bloqueos: vec![],
            parejas: vec![],
            muestras: vec![],
            modos: HashMap::new(),
            mirones: Default::default(),
            abiertas: Default::default(),
            presentes: asistente::Presentes::nuevos(pulso.clone()),
            pulso,
            tinta: Default::default(),
            intentos: Default::default(),
            examenes: Default::default(),
            puertas: Default::default(),
            practicas: Default::default(),
            cambiado: Default::default(),
            permitidos: Default::default(),
            red_viva: Default::default(),
        }
    }
}

/// Mientras exista, esa persona cuenta como que está mirando.
pub(super) struct Plaza {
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
    /// Si hace tanto que no se sabe nada de esa persona.
    pub(super) fn ausente(&self, persona: i64, tope: Duration) -> bool {
        self.vistos.get(&persona).is_none_or(|t| t.elapsed() > tope)
    }

    /// Algo ha cambiado: se avisa a las consolas abiertas. Quien despierte espera a que termine la petición en curso.
    pub fn cambio(&self) {
        self.tinta.podar(&self.muestras);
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
            return Ok(self.bloqueo_de(bd, p, id)?.is_none() && !copiloto::tiene_el_turno(self, id));
        }
        // El copiloto teclea en su turno, y nunca con la clase parada.
        if copiloto::es_copiloto(self, id, p.id) {
            return Ok(copiloto::tiene_el_turno(self, id) && self.bloqueo_de(bd, p, id)?.is_none());
        }
        Ok(match self.modos.get_mut(&(p.id, id.to_owned())) {
            Some(t) => {
                *t = Instant::now();
                true
            }
            None => false,
        })
    }

    /// Si su docente ha parado la clase.
    pub(super) fn parada_para(
        &self,
        bd: &Connection,
        p: &Persona,
        id: &str,
    ) -> Result<bool, Error> {
        Ok(self.bloqueo_de(bd, p, id)?.is_some())
    }

    /// Cuántas pantallas de ese escritorio hay abiertas.
    pub(super) fn mirando(&self, id: &str) -> Result<usize, Error> {
        self.abiertas.cuantas(id)
    }

    /// Si esa persona tiene abierto ese escritorio.
    pub(super) fn conectado(&self, id: &str, persona: i64) -> Result<bool, Error> {
        Ok(!self.con_que(id, persona)?.is_empty())
    }
    /// Con qué lo tiene abierto, sin contar a quien solo está viendo como esa persona.
    pub(super) fn con_que(&self, id: &str, persona: i64) -> Result<Vec<&'static str>, Error> {
        let l = self.abiertas.lista()?;
        let suyas = l
            .iter()
            .filter(|c| c.escritorio == id && c.persona == persona && !c.suplente);
        Ok(suyas.map(|c| c.visor).collect())
    }

    /// Con qué está abierto ese escritorio, sea de quien sea.
    pub(super) fn abiertas_de(&self, id: &str) -> Result<Vec<&'static str>, Error> {
        let l = self.abiertas.lista()?;
        Ok(l.iter()
            .filter(|c| c.escritorio == id)
            .map(|c| c.visor)
            .collect())
    }
    /// Si tiene su pantalla delante, en el navegador y como sí mismo.
    pub(super) fn conectado_en_navegador(&self, id: &str, persona: i64) -> Result<bool, Error> {
        Ok(self.con_que(id, persona)?.contains(&"navegador"))
    }

    /// Total de pantallas abiertas en todo el portal.
    pub(super) fn pantallas_abiertas(&self) -> Result<usize, Error> {
        Ok(self.abiertas.lista()?.len())
    }

    /// Las filas de asistencia de quienes siguen dentro.
    pub(super) fn conexiones(&self) -> Result<Vec<i64>, Error> {
        let l = self.abiertas.lista()?;
        Ok(l.iter().filter_map(|c| c.conexion).collect())
    }

    /// Lo del aula que se ve en la página principal.
    pub(super) fn estado(
        &mut self,
        bd: &Connection,
        p: &Persona,
        res: &mut Value,
    ) -> Result<(), Error> {
        self.visto(p.id);
        let docente = p.al_menos(Rol::Docente);
        for e in res["escritorios"]
            .as_array_mut()
            .ok_or("Faltan los escritorios.")?
        {
            let id = e["id"].as_str().ok_or("Falta el escritorio.")?.to_owned();
            let (mut n, mut en_uso) = (0, false);
            for c in self.abiertas.lista()?.iter().filter(|c| c.escritorio == id) {
                n += 1;
                en_uso |= c.propia;
            }
            e["mirando"] = n.into();
            let mirones = {
                let l = self
                    .mirones
                    .lock()
                    .map_err(|_| "Fallo al mirar quién está.")?;
                l.iter().any(|x| x.escritorio == id)
            };
            if docente && (n > 0 || mirones || !self.presentes.dentro(&id).is_empty()) {
                e["dentro"] = self.quien_mira(&id, None)?;
                e["en_uso"] = en_uso.into();
            }
        }
        if !docente {
            res["mensajes"] = mensajes_de(bd, p.id)?.into();
            res["muestra"] = self.muestra_de(bd, p)?.map_or(Value::Null, Muestra::json);
            return Ok(());
        }
        let (donde, mut args) = fichas_entradas::alcance_persona(p);
        args.insert(0, p.id.into());
        res["ayudas"] = filas(
            bd,
            &format!(
                "SELECT a.id,a.cuando,a.escritorio,p.nombre,p.grupo,e.estado FROM ayudas a JOIN escritorios e ON e.id=a.escritorio
                JOIN personas p ON p.id=a.persona WHERE a.atendida IS NULL AND a.persona<>? AND {donde} ORDER BY a.cuando"
            ),
            params_from_iter(args),
        )?
        .into();
        let ve = |x: &Puesto| {
            if x.persona == p.id {
                return Ok(true);
            }
            match x.ambito.gobierna(bd, p) {
                Ok(()) => Ok(true),
                Err(Fallo::Interno(e)) => Err(e),
                Err(_) => Ok(false),
            }
        };
        let (mut bloqueos, mut muestras) = (vec![], vec![]);
        for b in &self.bloqueos {
            if ve(b)? {
                bloqueos.push(b.json());
            }
        }
        for m in &self.muestras {
            if ve(&m.puesto)? {
                let mut x = m.puesto.json();
                x["escritorio"] = m.escritorio.as_str().into();
                x["titular"] = m.titular.as_str().into();
                x["ajena"] = m.ajena.into();
                muestras.push(x);
            }
        }
        res["bloqueos"] = bloqueos.into();
        res["muestras"] = muestras.into();
        Ok(())
    }

    /// La pantalla que se está enseñando a esa persona, si alguna.
    fn muestra_de(&self, bd: &Connection, p: &Persona) -> Result<Option<&Muestra>, Error> {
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

    /// `[{nombre, modo}]` de quienes están dentro, sin repetir personas.
    fn quien_mira(&self, id: &str, menos: Option<i64>) -> Result<Value, Error> {
        let mut res: Vec<(Option<i64>, String, bool)> = vec![];
        let mut pon = |persona: Option<i64>, nombre: &str, suplente, manda| match res
            .iter_mut()
            .find(|y| y.0 == persona)
        {
            Some(y) => y.2 |= manda,
            None => {
                let nombre = if suplente { "Administración" } else { nombre };
                res.push((persona, nombre.into(), manda))
            }
        };
        let otra = |persona, suplente| Some(persona) != menos || suplente;
        for c in self.abiertas.lista()?.iter().filter(|c| c.escritorio == id) {
            if c.enlace {
                // Sin cuenta no se sabe quién es, pero sí que hay alguien.
                pon(None, "Alguien con el enlace directo", false, true);
            } else if !c.propia && otra(c.persona, c.suplente) {
                pon(
                    Some(c.persona),
                    &c.nombre,
                    c.suplente,
                    c.deja.borrow().manda,
                );
            }
        }
        let l = self
            .mirones
            .lock()
            .map_err(|_| "Fallo al mirar quién está.")?;
        for x in l
            .iter()
            .filter(|x| x.escritorio == id && otra(x.persona, x.suplente))
        {
            pon(Some(x.persona), &x.nombre, x.suplente, false);
        }
        let mut res: Vec<_> = res
            .into_iter()
            .map(|(_, n, manda)| (n, if manda { "controlar" } else { "mirar" }))
            .collect();
        // El asistente de alguien no es ese alguien: puede estar trabajando sin nadie delante.
        let mut asistentes = self.presentes.dentro(id);
        asistentes.sort_by_key(|x| (x.0, x.2));
        res.extend(
            asistentes
                .into_iter()
                .filter(|x| Some(x.0) != menos)
                .map(|(_, nombre, modo)| (nombre, modo)),
        );
        res.sort_by(|a, b| a.0.cmp(&b.0));
        Ok(res
            .into_iter()
            .map(|(nombre, modo)| json!({"nombre":nombre,"modo":modo}))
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
        let invitado = copiloto::es_copiloto(self, id, p.id);
        let mut res = json!({"propia":propia,"vigilada":propia && p.rol==Rol::Alumno,
            "mostrada":mostrada.map(|m|&m.puesto.ambito.nombre),"dentro":self.quien_mira(id,Some(p.id))?,
            "ayuda":ayuda.map(|(id,cuando)|json!({"id":id,"cuando":cuando}))});
        if invitado {
            res["copiloto"] = true.into();
        }
        copiloto::situacion(bd, self, p, id, &mut res)?;
        if !propia {
            let mut parada = false;
            for b in &self.bloqueos {
                parada = parada || cumple(bd, &b.ambito, "e.id", &id)?;
            }
            res["de"] = nombre(bd, dueno)?.into();
            // Lo del docente (mensajes, ayudas) no es cosa del copiloto.
            if invitado {
                res["ayuda"] = Value::Null;
            }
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

/// Los que aún no ha leído.
fn mensajes_de(bd: &Connection, persona: i64) -> Result<Vec<Value>, Error> {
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
    if let Some(r) = tinta::ruta(m, camino) {
        return Some(r);
    }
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
    let ambito = Ambito::leer(c.bd, c.persona, &c.datos["ambito"])?;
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
    let ambito = Ambito::leer(c.bd, c.persona, &c.datos["ambito"])?;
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
    if aula.ocioso() && aula.parejas.is_empty() {
        return Ok(());
    }
    let mut copia = aula.clone();
    let mut sueltos = copia.vencer(ahora);
    if !copia.parejas.is_empty() {
        sueltos.extend(copiloto::repasar(&bd.0, &mut copia, canales::hora()?)?);
    }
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
            for vez in 1u64.. {
                tokio::time::sleep(Duration::from_secs(2)).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || {
                    let mut estado = p.estado()?;
                    let Estado { bd, aula, .. } = &mut *estado;
                    if vez % 15 == 0 {
                        consolas::alargar(bd, aula)?;
                    }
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
