//! Red paso a paso: cada paquete de una red de prácticas espera en el conmutador hasta que se pide el siguiente.
//! Aquí se decide quién puede y se le dice al conmutador, que es quien detiene. Todo lo hablado va por su entrada y salida,
//! así que vale aunque algún día esté en otro servidor. Nada se guarda: al reiniciar no queda nada detenido.
use super::*;
use recursos::{Fallo, Res, mal, resolver};
use std::{
    collections::{BTreeMap, BTreeSet},
    time::{Duration, Instant},
};

/// Sin preguntar en este tiempo, se deja. El conmutador tiene el mismo tope por su cuenta.
const LATIDO: Duration = Duration::from_secs(6);
/// Lo más que dura de principio a fin.
const DURA: Duration = Duration::from_secs(30 * 60);
/// Redes a la vez en todo el servidor.
const SESIONES: usize = 8;
const TIPOS: [&str; 7] = ["arp", "icmp", "dhcp", "dns", "tcp", "udp", "otro"];
const ACCIONES: [&str; 5] = ["siguiente", "seguir", "pasar", "detener", "parar"];

struct Sesion {
    id: u64,
    persona: i64,
    nombre: String,
    docente: bool,
    grabar: bool,
    tipos: Vec<String>,
    entre: Option<[String; 2]>,
    /// Las máquinas que ve quien lo lleva. Solo lo suyo se detiene o se apunta.
    vistas: BTreeSet<String>,
    desde: Instant,
    visto: Instant,
    /// Lo que falta por decirle al conmutador: acción, paso y tipo.
    ordenes: Vec<(String, u64, String)>,
    /// Lo último que ha contestado.
    estado: Option<Value>,
}

#[derive(Default)]
pub(super) struct Pasos {
    sesiones: BTreeMap<i64, Sesion>,
    /// Redes que hay que dejar correr.
    salidas: Vec<(i64, u64)>,
    /// Por qué se ha acabado, para decírselo a quien lo llevaba.
    motivos: BTreeMap<(i64, i64), String>,
    hechas: u64,
}

impl Pasos {
    fn acabar(&mut self, red: i64, motivo: Option<&str>) {
        let Some(s) = self.sesiones.remove(&red) else {
            return;
        };
        self.salidas.push((red, s.id));
        if let Some(m) = motivo {
            self.motivos.insert((red, s.persona), m.to_owned());
        }
    }
    /// Se ha iniciado otro conmutador: nada vuelve a detenerse sin pedirlo.
    pub fn olvidar(&mut self) {
        let redes: Vec<i64> = self.sesiones.keys().copied().collect();
        for red in redes {
            self.acabar(red, Some("El conmutador se ha reiniciado."));
        }
        self.salidas.clear();
    }
    /// La respuesta del conmutador: red y cómo va.
    pub fn contado(&mut self, x: &serde_json::Map<String, Value>) {
        for (red, estado) in x {
            if let Some(s) = red
                .parse()
                .ok()
                .and_then(|r: i64| self.sesiones.get_mut(&r))
                && estado["sesion"] == s.id
            {
                s.estado = Some(estado.clone());
            }
        }
    }
    /// Quién lleva esa red y si solo está grabando.
    pub fn quien(&self, red: i64) -> Option<(i64, &str, bool)> {
        let s = self
            .sesiones
            .get(&red)
            .filter(|s| s.visto.elapsed() < LATIDO)?;
        Some((s.persona, &s.nombre, s.grabar))
    }
}

fn en_examen(bd: &Connection, red: i64) -> rusqlite::Result<bool> {
    bd.prepare("SELECT 1 FROM tarjetas t JOIN examen_puestos u ON u.escritorio=t.escritorio AND u.fase='dentro' WHERE t.red=?")?
        .exists([red])
}

/// Por qué ya no puede seguir, mirando la base.
fn impedimento(bd: &Connection, red: i64, s: &Sesion) -> Result<Option<&'static str>, Error> {
    if !bd
        .prepare("SELECT 1 FROM redes WHERE id=?")?
        .exists([red])?
    {
        return Ok(Some("La red ya no existe."));
    }
    if en_examen(bd, red)? {
        return Ok(Some("Hay un examen en esta red."));
    }
    if !s.docente && red_viva::con_ajenas(bd, red, s.persona)? {
        return Ok(Some("Ha entrado en la red una máquina de otra persona."));
    }
    Ok(None)
}

/// Lo que hay que mandarle ahora al conmutador. Se mira tras cada cambio, así que un permiso perdido vale al momento.
pub(super) fn ordenes(bd: &Connection, m: &red_viva::Memoria) -> Vec<String> {
    m.con_pasos(|p| {
        let redes: Vec<i64> = p.sesiones.keys().copied().collect();
        let mut res = vec![];
        for red in redes {
            let s = &p.sesiones[&red];
            if s.visto.elapsed() >= LATIDO {
                p.acabar(red, Some("Se había dejado de mirar y todo ha seguido solo."));
            } else if s.desde.elapsed() >= DURA {
                p.acabar(red, Some("Ha pasado media hora. Empieza otra vez si lo necesitas."));
            } else {
                match impedimento(bd, red, s) {
                    Ok(None) => {}
                    Ok(Some(motivo)) => p.acabar(red, Some(motivo)),
                    // Ante la duda, que todo siga.
                    Err(e) => {
                        eprintln!("No se ha podido revisar un paso a paso: {e}");
                        p.acabar(red, Some("No se ha podido comprobar el permiso."));
                    }
                }
            }
        }
        for (red, sesion) in p.salidas.drain(..) {
            res.push(json!({"paso":{"red":red,"sesion":sesion,"accion":"salir"}}).to_string());
        }
        for (&red, s) in &mut p.sesiones {
            if s.ordenes.is_empty() {
                continue;
            }
            let puertos = enchufes_de(bd, red).unwrap_or_default();
            let de = |id: &str| puertos.iter().find(|x| x.1 == id).map_or(0, |x| x.0);
            let vistos: Vec<u16> = puertos
                .iter()
                .filter(|x| s.vistas.contains(&x.1))
                .map(|x| x.0)
                .collect();
            let entre = s.entre.as_ref().map(|[a, b]| [de(a), de(b)]);
            for (accion, n, tipo) in s.ordenes.drain(..) {
                res.push(
                    json!({"paso":{"red":red,"sesion":s.id,"grabar":s.grabar,"tipos":s.tipos,"entre":entre,
                        "puertos":vistos,"accion":accion,"n":n,"tipo":tipo}})
                    .to_string(),
                );
            }
        }
        res
    })
}

fn enchufes_de(bd: &Connection, red: i64) -> rusqlite::Result<Vec<(u16, String)>> {
    bd.prepare("SELECT puerto,escritorio FROM enchufes WHERE red=?")?
        .query_map([red], |f| Ok((f.get(0)?, f.get(1)?)))?
        .collect()
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    Some(match camino {
        ["red-viva", i, "paso"] if m == Method::POST && numero(i) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(paso(c)))
        }
        _ => return None,
    })
}

fn conflicto<T>(m: &str) -> Res<T> {
    Err(Fallo::Aviso(StatusCode::CONFLICT, m.into()))
}

fn paso(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = red_viva::red(c)?;
    let accion = c.datos["accion"].as_str().unwrap_or_default().to_owned();
    let (l, _) = red_viva::nodos(c, r.id)?;
    let memoria = c.aula.red_viva.clone();
    // Se comprueba en cada pregunta, no solo al empezar.
    let mut veto = None;
    if accion != "salir" {
        if en_examen(c.bd, r.id)? {
            veto = Some("Hay un examen en esta red: no se puede ver paso a paso.".to_owned());
        } else if !c.persona.al_menos(Rol::Docente) {
            for n in &l {
                if escritorios::limite_examen(c, &n.id, "ver")?.is_some() {
                    veto = Some("Durante un examen no se puede mirar el tráfico.".to_owned());
                }
            }
        }
    }
    let mut registro = None;
    if let Some(veto) = veto {
        memoria.con_pasos(|p| {
            if p.quien(r.id).is_some_and(|x| x.0 == c.persona.id) {
                p.acabar(r.id, None);
            }
        });
        return conflicto(&veto);
    }
    let puertos = enchufes_de(c.bd, r.id)?;
    let yo = c.persona;
    if accion == "empezar" {
        let grabar = c.datos["modo"] == "grabar";
        let tipos: Vec<String> = c.datos["tipos"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .filter(|t| TIPOS.contains(t))
            .map(str::to_owned)
            .collect();
        if tipos.is_empty() {
            return mal("Elige al menos un tipo de paquete.");
        }
        let entre = match c.datos["entre"].as_array() {
            None => None,
            Some(x) => {
                let ids: Vec<&str> = x
                    .iter()
                    .filter_map(Value::as_str)
                    .filter(|id| l.iter().any(|n| n.id == *id))
                    .collect();
                match ids[..] {
                    [a, b] if a != b && x.len() == 2 => Some([a.to_owned(), b.to_owned()]),
                    _ => return mal("Elige dos máquinas distintas de esta red."),
                }
            }
        };
        let nombre: String =
            c.bd.query_row("SELECT nombre FROM personas WHERE id=?", [yo.id], |f| {
                f.get(0)
            })?;
        memoria.con_pasos(|p| {
            if let Some((otra, quien, _)) = p.quien(r.id)
                && otra != yo.id
            {
                return conflicto(&format!("Ya lo está llevando {quien}."));
            }
            p.acabar(r.id, None);
            if p.sesiones.len() >= SESIONES {
                return conflicto(
                    "Hay demasiadas redes paso a paso a la vez. Prueba dentro de un rato.",
                );
            }
            p.motivos.remove(&(r.id, yo.id));
            p.hechas += 1;
            // Que no se repita la de antes de reiniciar el portal.
            let id = (c.ahora as u64) * 1000 + p.hechas % 1000;
            let ahora = Instant::now();
            p.sesiones.insert(
                r.id,
                Sesion {
                    id,
                    persona: yo.id,
                    nombre,
                    docente: yo.al_menos(Rol::Docente),
                    grabar,
                    tipos,
                    entre,
                    vistas: BTreeSet::new(),
                    desde: ahora,
                    visto: ahora,
                    ordenes: vec![],
                    estado: None,
                },
            );
            Ok(())
        })?;
        let que = if grabar {
            "Graba para repasar"
        } else {
            "Paso a paso en"
        };
        registro = Some(format!("{que} la red «{}»", r.nombre));
    }
    let extremo = |v: &Value| match v.as_i64() {
        Some(0) => "todos".to_owned(),
        Some(-1) => "servicio".to_owned(),
        Some(-2) => "nadie".to_owned(),
        p => puertos
            .iter()
            .find(|x| Some(i64::from(x.0)) == p && l.iter().any(|n| n.id == x.1))
            .map_or_else(|| "otro".to_owned(), |x| x.1.clone()),
    };
    let x = memoria.con_pasos(|p| {
        if accion == "salir" && p.quien(r.id).is_some_and(|x| x.0 == yo.id) {
            p.acabar(r.id, None);
        }
        match p.sesiones.get_mut(&r.id) {
            Some(s) if s.persona == yo.id => {
                s.visto = Instant::now();
                s.vistas = l.iter().map(|n| n.id.clone()).collect();
                let orden = if ACCIONES.contains(&accion.as_str()) {
                    accion.clone()
                } else {
                    String::new()
                };
                s.ordenes.push((
                    orden,
                    c.datos["n"].as_u64().unwrap_or(0),
                    c.datos["tipo"].as_str().unwrap_or_default().to_owned(),
                ));
                let mut estado = s.estado.clone().unwrap_or(Value::Null);
                for x in estado["pasos"].as_array_mut().into_iter().flatten() {
                    x["de"] = extremo(&x["de"]).into();
                    x["a"] = extremo(&x["a"]).into();
                }
                let motivo = (estado["activa"] == false)
                    .then_some("El conmutador no admite más redes paso a paso.");
                json!({"activa":true,"motivo":motivo,"grabar":s.grabar,"tipos":s.tipos,"entre":s.entre,"estado":estado})
            }
            otra => {
                let lleva = otra.filter(|s| s.visto.elapsed() < LATIDO).map(|s| s.nombre.clone());
                json!({"activa":false,"motivo":p.motivos.remove(&(r.id, yo.id)),"lleva":lleva})
            }
        }
    });
    Ok(Cambio::json(StatusCode::OK, x, registro))
}
