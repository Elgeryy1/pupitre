//! El reloj de los exámenes: empezar, meter a quien falta, cerrar a su hora y guardar el trabajo.
//! Manda la hora de la base: si el portal se reinicia, cada examen sigue por donde iba.
use super::super::central::{Central, Encargo, Nuevo, Que};
use super::{
    gestion::{Examen, examenes, extras, hora, repasar},
    *,
};
use pupitre::horarios::Orden;
use recursos::{Fallo, Res, conflicto};
use std::collections::{BTreeMap, HashSet};

/// Lo que puede empezar tarde un examen si el portal estaba parado.
const TARDE: f64 = 1800.;
/// Veces que se prueba a guardar el trabajo.
const VECES: u32 = 3;
const PLAZO: f64 = 300.;
const SIGUE: &str = "El escritorio no se ha parado a tiempo.";
const QUEJA: &str = "No se ha podido guardar el punto. El escritorio está como estaba.";

pub(super) type Clave = (String, String);
/// Lo que no está en la base. Al arrancar se vuelve a calcular.
#[derive(Clone, Default)]
pub struct Memoria {
    /// Quien sigue en otro examen y entrará en este al acabarlo: examen y persona.
    esperan: HashSet<(String, i64)>,
    /// Escritorios a los que no se ha podido cortar o devolver la red.
    pub(super) sin_cortar: HashSet<String>,
    fallos: HashMap<Clave, (u32, Instant)>,
    /// Con un motor que tarda: los que están guardando su punto en segundo plano.
    guardando: HashSet<Clave>,
    /// Cómo estaba cada escritorio la última vez que se miró.
    estados: HashMap<Clave, String>,
    pub video: Arc<video::Videos>,
}

/// Lo que hace falta para meter gente en un examen.
pub(super) struct Entran<'a, 'b> {
    pub bd: &'a rusqlite::Transaction<'b>,
    pub motor: &'a mut dyn Motor,
    pub aula: &'a mut directo::Aula,
    pub ahora: f64,
}
impl<'a, 'b> Entran<'a, 'b> {
    pub fn de(c: &'a mut Contexto<'b>) -> Self {
        Entran {
            bd: c.bd,
            motor: &mut *c.motor,
            aula: &mut *c.aula,
            ahora: c.ahora,
        }
    }
}

/// La hora de empezar es la de ahora: si empieza tarde, nadie pierde tiempo.
pub(super) fn empezar(e: &mut Entran<'_, '_>, id: &str, quien: &str) -> Res<()> {
    let ahora = e.ahora;
    if e.bd.execute(
        "UPDATE examenes SET estado='marcha',empieza=?,nota=? WHERE id=? AND estado='programado'",
        params![ahora, format!("Empezó a las {}.", hora(ahora)), id],
    )? == 0
    {
        return conflicto("Ese examen ya ha empezado.".into());
    }
    let x = Examen::leer(e.bd, id)?.ok_or_else(|| Error::from("Falta el examen."))?;
    completar(e, &x)?;
    e.bd.execute(
        "INSERT INTO registro(cuando,quien,que,persona,rol,categoria) SELECT ?1,?2,?3,p.id,p.rol,p.categoria FROM (SELECT 1) LEFT JOIN personas p ON p.usuario=?2",
        params![ahora, quien, format!("Empieza el examen «{}» de «{}»", x.titulo, x.nombre)],
    )?;
    if !x.encender {
        return Ok(());
    }
    let parados = e
        .bd
        .prepare("SELECT u.escritorio FROM examen_puestos u JOIN escritorios e ON e.id=u.escritorio WHERE u.examen=? AND e.estado IN('apagado','error')")?
        .query_map([id], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for u in parados {
        let mut reloj = horarios::Reloj {
            bd: e.bd,
            motor: &mut *e.motor,
            ahora,
        };
        // Un escritorio estropeado no deja a los demás sin examen.
        let por = match reloj.hacer(&u, Orden::Encender) {
            Ok(por) => por,
            Err(_) => Some("No se ha podido iniciar el escritorio.".into()),
        };
        if let Some(por) = por {
            e.bd.execute(
                "UPDATE examen_puestos SET aviso=? WHERE examen=? AND escritorio=?",
                params![por, id, u],
            )?;
        }
    }
    Ok(())
}

/// Mete en el examen a quien falte: al empezar, todos; después, quien llegue al grupo. Quien ya está sigue dentro aunque cambie de grupo.
pub(super) fn completar(e: &mut Entran<'_, '_>, x: &Examen) -> Result<(), Error> {
    let (bd, ahora) = (e.bd, e.ahora);
    let ya: HashSet<String> = bd
        .prepare("SELECT escritorio FROM examen_puestos WHERE examen=?")?
        .query_map([&x.id], |f| f.get(0))?
        .collect::<rusqlite::Result<_>>()?;
    let extra = extras(bd, &x.id)?;
    let mut otro =
        bd.prepare("SELECT 1 FROM examen_puestos WHERE persona=? AND fase<>'hecho' AND examen<>?")?;
    let (mut nuevos, mut otros) = (vec![], BTreeMap::new());
    let mut fuera = vec![];
    for q in x.escritorios(bd)? {
        if ya.contains(&q.id) {
            continue;
        }
        // En otro servidor no se le puede cortar la red ni guardar su disco: no entra, y se dice.
        if nodos::de(bd, &q.id)?.is_some() {
            fuera.push(q.nombre);
            continue;
        }
        if otro.exists(params![q.dueno, x.id])? {
            otros.insert(q.dueno, q.nombre);
            continue;
        }
        // Quien venía de otro examen tiene el rato entero desde que llega. Quien se incorpora al grupo, el que quede.
        let esperaba = e.aula.examenes.esperan.contains(&(x.id.clone(), q.dueno));
        let desde = if esperaba { ahora } else { x.empieza };
        let mas = extra.get(&q.dueno).copied().unwrap_or(0);
        let fin = desde + (60 * (x.minutos + mas)) as f64;
        if fin <= ahora {
            continue;
        }
        bd.execute(
            "INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin) VALUES(?,?,?,?,?)",
            params![x.id, q.id, q.dueno, q.nombre, fin],
        )?;
        bd.execute(
            "UPDATE examen_puestos SET bloqueado=0 WHERE escritorio=? AND bloqueado=1",
            [&q.id],
        )?;
        nuevos.push((q.id, q.dueno));
    }
    let esperan = &mut e.aula.examenes.esperan;
    esperan.retain(|k| k.0 != x.id);
    esperan.extend(otros.keys().map(|p| (x.id.clone(), *p)));
    let aviso = if otros.is_empty() {
        String::new()
    } else {
        let mut l: Vec<_> = otros.into_values().collect();
        l.sort();
        l.dedup();
        l.truncate(5);
        format!(
            "Falta {}: sigue en otro examen. Entrará en este cuando lo acabe, con todo su tiempo.",
            l.join(", ")
        )
    };
    let aviso = if fuera.is_empty() {
        aviso
    } else {
        fuera.truncate(5);
        format!(
            "{aviso} No entran en el examen, porque su escritorio está en otro servidor: {}.",
            fuera.join(", ")
        )
        .trim()
        .to_owned()
    };
    if aviso != x.aviso {
        bd.execute(
            "UPDATE examenes SET aviso=? WHERE id=?",
            params![aviso, x.id],
        )?;
    }
    if nuevos.is_empty() {
        return Ok(());
    }
    // Lo que el propio examen va a cerrar no cuenta como haber entrado.
    for (id, persona) in nuevos {
        let sin = sin(bd, &id)?;
        let sigue = sin.0.as_ref().is_some_and(|y| y.sin_leer().is_none())
            && e.aula
                .con_que(&id, persona)?
                .iter()
                .any(|v| *v == "navegador" || sin.tiene(v) && !sin.sin_programas());
        if sigue {
            al_abrir(bd, &id, persona, ahora)?;
        }
    }
    e.aula.cambio();
    Ok(())
}

/// Ya no entra nadie más: queda pendiente de guardar.
pub(super) fn terminar_puesto(
    bd: &Connection,
    examen: &str,
    escritorio: &str,
    grabar: bool,
    ahora: f64,
) -> Result<(), Error> {
    bd.execute(
        "UPDATE examen_puestos SET fase='cerrando',cerrado=? WHERE examen=? AND escritorio=? AND fase='dentro'",
        params![ahora, examen, escritorio],
    )?;
    // Uno de usar y tirar desaparecería al pararse, con el examen dentro.
    bd.execute("UPDATE escritorios SET temporal=0 WHERE id=?", [escritorio])?;
    if grabar {
        marcar(bd, examen, escritorio, ahora, "fin", "Acabó el examen")?;
    }
    Ok(())
}

struct Pendiente {
    clave: Clave,
    titulo: String,
    autor: Option<i64>,
    bloquear: bool,
    cerrado: f64,
    estado: Option<String>,
}

/// Para el escritorio, guarda su punto y lo bloquea si toca. Se puede repetir desde el principio: así sigue tras una caída del portal.
fn guardar(
    bd: &mut Escritor,
    motor: &mut Central,
    aula: &mut directo::Aula,
    x: &Pendiente,
    ahora: f64,
) -> Result<(), Error> {
    let (examen, id) = &x.clave;
    let memoria = &mut aula.examenes;
    if let Some((n, t)) = memoria.fallos.get(&x.clave)
        && t.elapsed() < Duration::from_secs(u64::from(5 * n))
    {
        return Ok(());
    }
    let hecho = |bd: &Connection| -> Result<bool, Error> {
        Ok(bd
            .prepare("SELECT 1 FROM puntos WHERE escritorio=? AND tipo='examen' AND creado>=?")?
            .exists(params![id, x.cerrado])?)
    };
    let punto = || Nuevo {
        id: discos::clave(),
        nombre: format!("Examen: {}", x.titulo),
        quien: x.autor,
        tipo: "examen",
    };
    if x.estado.as_deref() == Some("copiando") && memoria.guardando.contains(&x.clave) {
        return Ok(()); // copiar un disco grande puede tardar más que el plazo
    }
    let intentado = memoria.guardando.remove(&x.clave);
    let mut fallo = None;
    let mut aviso = String::new();
    match x.estado.as_deref() {
        None | Some("papelera" | "desechando" | "borrando") => {
            aviso = "El escritorio ya no existe.".into();
        }
        Some("creando" | "restaurando" | "guardando" | "copiando") => {
            if ahora - x.cerrado < PLAZO {
                return Ok(());
            }
            fallo = Some(SIGUE);
        }
        // Parar y copiar lo hace una faena. Aquí solo se encarga y se mira cómo ha acabado.
        Some(_) if motor.tarda() => {
            if !hecho(&bd.0)? {
                if !intentado {
                    bd.a_la_vez(|bd| {
                        paradas::pedir(bd, id, "examen", None, "")?;
                        bd.execute(
                            "UPDATE escritorios SET estado='copiando',aviso='' WHERE id=?",
                            [id],
                        )?;
                        Ok(())
                    })?;
                    let que = Que::Guardar(punto());
                    motor.encargar(
                        id,
                        Encargo {
                            que,
                            encender: false,
                        },
                    );
                    memoria.guardando.insert(x.clave.clone());
                    return Ok(());
                }
                let sigue =
                    "SELECT 1 FROM escritorios WHERE id=? AND substr(aviso,1,length(?2))=?2";
                fallo = Some(if bd.0.prepare(sigue)?.exists([id, SIGUE])? {
                    SIGUE
                } else {
                    QUEJA
                });
            }
        }
        Some(estado) => {
            if !matches!(estado, "apagado" | "error") {
                let mut copia = motor.clone();
                match bd.a_la_vez(|bd| {
                    paradas::pedir(bd, id, "examen", None, "")?;
                    discos::parar(bd, &mut copia, id, ahora, false)
                }) {
                    Ok(()) => *motor = copia,
                    Err(_) => fallo = Some(SIGUE),
                }
            }
            if fallo.is_none() && !hecho(&bd.0)? {
                let mut copia = motor.clone();
                let copiado = bd.a_la_vez(|bd| {
                    discos::guardar(bd, &mut copia, id, &punto(), ahora)?;
                    bd.execute(
                        "UPDATE escritorios SET estado='apagado',aviso='' WHERE id=?",
                        [id],
                    )?;
                    Ok(())
                });
                match copiado {
                    Ok(()) => *motor = copia,
                    Err(_) => {
                        bd.a_la_vez(|bd| {
                            bd.execute(
                                "UPDATE escritorios SET estado='apagado',aviso=? WHERE id=?",
                                [QUEJA, id],
                            )?;
                            Ok(())
                        })?;
                        fallo = Some(QUEJA);
                    }
                }
            }
        }
    }
    if let Some(por) = fallo {
        aviso = format!("Sin punto guardado. {por}");
        let n = memoria.fallos.get(&x.clave).map_or(1, |f| f.0 + 1);
        memoria.fallos.insert(x.clave.clone(), (n, Instant::now()));
        if n < VECES {
            return bd.a_la_vez(|bd| {
                bd.execute(
                    "UPDATE examen_puestos SET aviso=? WHERE examen=? AND escritorio=?",
                    params![aviso, examen, id],
                )?;
                Ok(())
            });
        }
    }
    memoria.fallos.remove(&x.clave);
    bd.a_la_vez(|bd| {
        bd.execute(
            "UPDATE examen_puestos SET fase='hecho',aviso=?,guardado=?,bloqueado=? WHERE examen=? AND escritorio=? AND fase='cerrando'",
            params![aviso, hecho(bd)?, x.bloquear, examen, id],
        )?;
        Ok(())
    })?;
    aula.cambio();
    Ok(())
}

/// Las tarjetas que se desenchufan: la de internet y las de las redes de prácticas.
fn corta(red: &Value) -> &'static [&'static str] {
    match red.as_str() {
        Some("nada") => &["network", "udp", "bridge"],
        // Un puente del centro puede salir a internet.
        Some("practicas") => &["network", "bridge"],
        _ => &[],
    }
}

/// La red que le toca a un escritorio.
struct Cable {
    examen: String,
    id: String,
    uuid: String,
    vivo: bool,
    fuera: &'static [&'static str],
    /// Ya no está en ningún examen: hay que devolvérsela.
    libre: bool,
}
fn cortada(bd: &mut Escritor, examen: &str, id: &str, si: bool) -> Result<(), Error> {
    bd.a_la_vez(|bd| {
        bd.execute(
            "UPDATE examen_puestos SET cortada=?1 WHERE examen=?2 AND escritorio=?3 AND (?1 OR fase='hecho')",
            params![si, examen, id],
        )?;
        Ok(())
    })
}
/// Deja la red de cada escritorio como manda su examen, o como estaba si ya ha acabado. Se repasa siempre: una tarjeta añadida en marcha
/// también se corta.
fn por_repasar(bd: &mut Escritor) -> Result<Vec<Cable>, Error> {
    type Fila = (String, String, bool, String, String);
    let l = bd
        .0
        .prepare("SELECT u.examen,u.escritorio,u.cortada,e.uuid,e.estado FROM examen_puestos u JOIN escritorios e ON e.id=u.escritorio WHERE u.fase<>'hecho' OR u.cortada=1")?
        .query_map([], |f| {
            Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?, f.get(4)?))
        })?
        .collect::<rusqlite::Result<Vec<Fila>>>()?;
    let mut r = vec![];
    for (examen, id, ya, uuid, estado) in l {
        let y = dentro(&bd.0, &id)?.filter(|y| y.fase != "hecho");
        if y.as_ref().is_some_and(|y| y.examen != examen) {
            // Ya está en otro examen: su red es cosa de ese.
            if ya {
                cortada(bd, &examen, &id, false)?;
            }
            continue;
        }
        let fuera = y.as_ref().map_or(&[][..], |y| corta(&y.permite["red"]));
        // Antes de cortar: si el portal cae, se sabe que hay que devolverla.
        if !fuera.is_empty() && !ya {
            cortada(bd, &examen, &id, true)?;
        }
        r.push(Cable {
            examen,
            id,
            uuid,
            vivo: matches!(estado.as_str(), "listo" | "arrancando" | "apagando"),
            fuera,
            libre: y.is_none(),
        });
    }
    Ok(r)
}
/// Si no se ha podido, el panel lo dice y se vuelve a intentar.
fn repasado(
    bd: &mut Escritor,
    memoria: &mut Memoria,
    x: Cable,
    hecho: Result<(), Error>,
) -> Result<(), Error> {
    if let Err(e) = hecho {
        if memoria.sin_cortar.insert(x.id) {
            eprintln!("No se ha podido cambiar la red de un examen: {e}");
        }
        return Ok(());
    }
    memoria.sin_cortar.remove(&x.id);
    if x.libre {
        cortada(bd, &x.examen, &x.id, false)?;
    }
    Ok(())
}
pub(super) fn cables(
    bd: &mut Escritor,
    motor: &mut Central,
    memoria: &mut Memoria,
) -> Result<(), Error> {
    if motor.tarda() {
        return Ok(()); // lo hace `cables_reales`
    }
    for x in por_repasar(bd)? {
        let hecho = if x.vivo {
            motor.desenchufar(&x.uuid, x.fuera)
        } else {
            Ok(())
        };
        repasado(bd, memoria, x, hecho)?;
    }
    Ok(())
}

/// Apunta en la grabación que la máquina se ha apagado o se ha puesto en marcha.
pub(in crate::solo) fn al_cambiar(bd: &mut Escritor, memoria: &mut Memoria) -> Result<(), Error> {
    let l = bd
        .0
        .prepare("SELECT u.examen,u.escritorio,e.estado,coalesce(u.visto,0)<>0 FROM examen_puestos u JOIN examenes x ON x.id=u.examen
            JOIN escritorios e ON e.id=u.escritorio WHERE u.fase='dentro' AND x.grabar=1")?
        .query_map([], |f| {
            Ok(((f.get(0)?, f.get(1)?), f.get(2)?, f.get(3)?))
        })?
        .collect::<rusqlite::Result<Vec<(Clave, String, bool)>>>()?;
    let mut ahora = HashMap::new();
    for (k, estado, visto) in l {
        let texto = match estado.as_str() {
            "apagado" => "Se apagó el escritorio",
            "listo" => "El escritorio está en marcha",
            _ => "",
        };
        let otro = memoria.estados.get(&k).is_some_and(|x| *x != estado);
        if visto && otro && !texto.is_empty() {
            let t = segundos()?;
            bd.a_la_vez(|bd| marcar(bd, &k.0, &k.1, t, "maquina", texto))?;
        }
        ahora.insert(k, estado);
    }
    memoria.estados = ahora;
    Ok(())
}

fn vuelta(estado: &mut Estado) -> Result<(), Error> {
    let ahora = segundos()?;
    let Estado {
        bd, motor, aula, ..
    } = estado;
    for x in examenes(&bd.0, "estado='programado' AND empieza<=?", &[&ahora])? {
        let mut copia = motor.clone();
        bd.a_la_vez(|bd| {
            if x.empieza < ahora - TARDE {
                bd.execute(
                    "UPDATE examenes SET estado='acabado',acabado=?,aviso='No llegó a empezar: el portal estaba parado a esa hora.' WHERE id=?",
                    params![ahora, x.id],
                )?;
                return Ok(());
            }
            let mut e = Entran {
                bd,
                motor: &mut copia,
                aula,
                ahora,
            };
            match empezar(&mut e, &x.id, "Pupitre") {
                Err(Fallo::Interno(e)) => Err(e),
                Err(_) => Err("No se ha podido empezar un examen.".into()),
                Ok(()) => Ok(()),
            }
        })?;
        *motor = copia;
    }
    bd.a_la_vez(|bd| {
        repasar(&mut Entran {
            bd,
            motor,
            aula,
            ahora,
        })
    })?;
    let acaban = bd.a_la_vez(|bd| {
        let l = bd
            .prepare("SELECT u.examen,u.escritorio,x.grabar FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.fase='dentro' AND u.fin<=?")?
            .query_map([ahora], |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)))?
            .collect::<rusqlite::Result<Vec<(String, String, bool)>>>()?;
        for (examen, id, grabar) in &l {
            terminar_puesto(bd, examen, id, *grabar, ahora)?;
        }
        Ok(l.len())
    })?;
    if acaban > 0 {
        aula.cambio();
    }
    let pendientes = bd
        .0
        .prepare("SELECT u.examen,u.escritorio,x.titulo,x.autor,x.al_acabar='bloquear',coalesce(u.cerrado,0),e.estado FROM examen_puestos u
            JOIN examenes x ON x.id=u.examen LEFT JOIN escritorios e ON e.id=u.escritorio WHERE u.fase='cerrando'")?
        .query_map([], |f| {
            Ok(Pendiente {
                clave: (f.get(0)?, f.get(1)?),
                titulo: f.get(2)?,
                autor: f.get(3)?,
                bloquear: f.get(4)?,
                cerrado: f.get(5)?,
                estado: f.get(6)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for x in &pendientes {
        guardar(bd, motor, aula, x, ahora)?;
    }
    let acabados = bd
        .0
        .prepare("SELECT id FROM examenes WHERE (estado='cerrando' OR estado='marcha' AND empieza+minutos*60<=?)
            AND NOT EXISTS(SELECT 1 FROM examen_puestos WHERE examen=examenes.id AND fase<>'hecho')")?
        .query_map([ahora], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for id in acabados {
        if !aula.examenes.esperan.iter().any(|k| k.0 == id) {
            bd.a_la_vez(|bd| {
                bd.execute(
                    "UPDATE examenes SET estado='acabado',acabado=?,aviso='' WHERE id=?",
                    params![ahora, id],
                )?;
                Ok(())
            })?;
        }
    }
    cables(bd, motor, &mut aula.examenes)
}

/// Solo al compilar para desarrollo: donde Python tiene parados sus repasos, aquí también.
fn quietos() -> bool {
    cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_SIN_REPASOS").is_some()
}

/// Al arrancar: nadie sigue conectado, y queda apuntado por qué se cortó.
pub(in crate::solo) fn preparar(
    bd: &mut Escritor,
    datos: &Path,
    ahora: f64,
) -> Result<Memoria, Error> {
    let video = Arc::new(video::Videos::abrir(datos)?);
    bd.a_la_vez(|bd| {
        bd.execute("UPDATE examen_puestos SET salio=? WHERE fase='dentro' AND entro IS NOT NULL AND salio IS NULL", [ahora])?;
        if quietos() {
            return Ok(());
        }
        for x in puestos(bd, "u.fase='dentro' AND x.grabar=1 AND coalesce(u.visto,0)<>0", &[])? {
            marcar(bd, &x.examen, &x.escritorio, ahora, "portal", "Pupitre se reinició")?;
        }
        Ok(())
    })?;
    Ok(Memoria {
        video,
        ..Default::default()
    })
}

impl PortalSolo {
    /// Habla con libvirt sin tener cogida la base. Se le pregunta aunque conste parado: puede seguir en marcha.
    fn cables_reales(&self) -> Result<(), Error> {
        let (l, mut k) = {
            let mut e = self.estado()?;
            let Some(k) = e.motor.real().map(|r| r.kvm.clone()) else {
                return Ok(());
            };
            (por_repasar(&mut e.bd)?, k)
        };
        for x in l {
            let hecho = k.desenchufar(&x.uuid, x.fuera);
            let mut e = self.estado()?;
            let Estado { bd, aula, .. } = &mut *e;
            repasado(bd, &mut aula.examenes, x, hecho)?;
        }
        Ok(())
    }
    /// Va aparte: un libvirt que no contesta no para el reloj de los exámenes.
    fn vigilar_cables(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            while let Some(p) = portal.upgrade() {
                let hecho = tokio::task::spawn_blocking(move || p.cables_reales()).await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se ha podido repasar la red de los exámenes.");
                }
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        });
    }
    pub(crate) fn vigilar_examenes(self: &Arc<Self>) {
        if quietos() {
            return;
        }
        if self.estado().is_ok_and(|e| e.motor.tarda()) {
            self.vigilar_cables();
        }
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            if let Some(p) = portal.upgrade() {
                // Antes de que empiece ninguna: rehacerlas puede tardar y va aparte.
                let sueltos = p.estado().and_then(|e| video::a_medias(&e.bd.0));
                tokio::task::spawn_blocking(move || {
                    video::recuperar(&p, sueltos.unwrap_or_default());
                });
            }
            loop {
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || {
                    let mut estado = p.estado()?;
                    let hecho = vuelta(&mut estado);
                    video::vuelta(&p, &mut estado, true).and(hecho)
                })
                .await;
                match hecho {
                    Ok(Ok(())) => {}
                    Ok(Err(e)) => eprintln!("No se han podido revisar los exámenes: {e}"),
                    Err(_) => eprintln!("No se han podido revisar los exámenes."),
                }
                tokio::time::sleep(Duration::from_secs(2)).await;
            }
        });
    }
}
