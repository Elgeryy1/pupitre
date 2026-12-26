//! Un hilo por nodo: mira cómo está y hace que sus máquinas coincidan con la base. Un nodo lento solo se frena a sí mismo, y nunca
//! habla con él con el estado del portal cogido.
use super::{
    super::{horarios::Reloj, *},
    Copia, Enlace, Red, SIN_CONEXION, Vista, cifra,
    enlace::Falla,
};
use pupitre::horarios::Orden;
use rusqlite::OptionalExtension;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet, HashMap},
    io::{self, Read},
    sync::{Arc, Weak, atomic::Ordering},
    thread,
    time::{Duration, Instant},
};

const PAUSA: Duration = Duration::from_millis(700);
/// Cuando un nodo no admite la clave o la identidad no es la suya: cada vez se espera el doble, entre estos dos.
const PRIMERA_ESPERA: Duration = Duration::from_secs(10);
const MAYOR_ESPERA: Duration = Duration::from_secs(300);

struct Espera {
    paso: Duration,
    hasta: Instant,
    /// Dirección, identidad y clave con las que falló. Si cambian, se prueba al momento.
    con: [String; 3],
}
const CORTO: Duration = Duration::from_secs(20);
/// Comprobar y guardar una plantilla grande no da señales mientras dura.
const COPIA: Duration = Duration::from_secs(600);
const APAGAR_CADA: Duration = Duration::from_secs(10);
const HARTO: Duration = Duration::from_secs(120);
/// Copiar un disco dentro del nodo no da señales mientras dura.
const COPIA_DISCO: Duration = Duration::from_secs(7200);

impl PortalSolo {
    /// Arranca un hilo por cada nodo dado de alta, y uno nuevo cuando se da de alta otro.
    pub fn vigilar_nodos(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        let Some(red) = self.estado().ok().and_then(|e| e.motor.red().cloned()) else {
            return;
        };
        thread::spawn(move || {
            let mut hilos: BTreeMap<i64, thread::JoinHandle<()>> = BTreeMap::new();
            while !red.parar.load(Ordering::SeqCst) {
                let Some(p) = portal.upgrade() else { return };
                for id in p.nodos_apuntados().unwrap_or_default() {
                    if hilos.get(&id).is_none_or(thread::JoinHandle::is_finished) {
                        let (portal, red) = (portal.clone(), red.clone());
                        hilos.insert(id, thread::spawn(move || seguir(&portal, &red, id)));
                    }
                }
                drop(p);
                thread::sleep(PAUSA);
            }
        });
    }
    fn nodos_apuntados(&self) -> Result<Vec<i64>, Error> {
        let e = self.estado()?;
        let mut s = e.bd.0.prepare("SELECT id FROM nodos")?;
        let l = s.query_map([], |r| r.get(0))?;
        Ok(l.collect::<rusqlite::Result<_>>()?)
    }
}

/// Lo que este hilo recuerda entre vueltas. Se puede perder: al reiniciar el portal se vuelve a mirar.
#[derive(Default)]
struct Memoria {
    /// Encendidos ya pedidos con éxito.
    enviados: BTreeSet<String>,
    /// Desde cuándo se está apagando y cuándo se pidió por última vez.
    apagando: HashMap<String, (Instant, Instant)>,
    /// Los que estaban en marcha cuando su servidor dejó de contestar.
    perdidos: BTreeSet<String>,
    /// Puesta mientras el nodo no nos admite.
    espera: Option<Espera>,
}

#[derive(Clone)]
struct Ficha {
    id: String,
    uuid: String,
    volumen: String,
    estado: String,
    encender: bool,
    windows: bool,
}

fn seguir(portal: &Weak<PortalSolo>, red: &Arc<Red>, id: i64) {
    let mut m = Memoria::default();
    while !red.parar.load(Ordering::SeqCst) {
        let Some(p) = portal.upgrade() else { return };
        match vuelta(&p, portal, red, id, &mut m) {
            Ok(true) => {}
            Ok(false) => break,
            Err(e) => eprintln!("No se ha podido atender un nodo: {e}"),
        }
        drop(p);
        thread::sleep(PAUSA);
    }
    red.dentro().vistas.remove(&id);
}

/// `false`: ese nodo ya no está dado de alta.
fn vuelta(
    p: &PortalSolo,
    portal: &Weak<PortalSolo>,
    red: &Arc<Red>,
    id: i64,
    m: &mut Memoria,
) -> Result<bool, Error> {
    let fila = {
        let e = p.estado()?;
        e.bd.0
            .query_row(
                "SELECT direccion,identidad,clave FROM nodos WHERE id=?",
                [id],
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, String>(2)?,
                    ))
                },
            )
            .optional()?
    };
    let Some((direccion, identidad, clave)) = fila else {
        return Ok(false);
    };
    let con = [direccion.clone(), identidad.clone(), clave.clone()];
    // Administración ha pulsado «Probar conexión» o ha tocado su ficha: se empieza de nuevo.
    if red.dentro().probar.remove(&id) || m.espera.as_ref().is_some_and(|e| e.con != con) {
        m.espera = None;
    }
    if m.espera.as_ref().is_some_and(|e| Instant::now() < e.hasta) {
        return Ok(true);
    }
    let enlace = Enlace {
        direccion,
        carpeta: red.carpeta.clone(),
        id,
        clave,
    };
    let antes = red.vista(id);
    let vista = mirar(&enlace, &identidad, &antes);
    m.espera = vista.rechazado.then(|| {
        let paso = m
            .espera
            .as_ref()
            .map_or(PRIMERA_ESPERA, |e| (e.paso * 2).min(MAYOR_ESPERA));
        let hasta = Instant::now() + paso;
        Espera { paso, hasta, con }
    });
    let (conectado, cambia) = (
        vista.conectado,
        !antes.mirado || vista.conectado != antes.conectado,
    );
    red.dentro().vistas.insert(id, vista);
    if cambia {
        m.perdidos.extend(avisar(p, id, conectado)?);
    }
    if !conectado {
        return Ok(true);
    }
    for f in fichas(p, id)? {
        if let Err(e) = cumplir(p, portal, red, &enlace, &f, m) {
            // Sin conexión, el resto tampoco va a salir en esta vuelta.
            if matches!(
                e.downcast_ref::<Falla>(),
                Some(Falla::Sin(_) | Falla::Identidad)
            ) {
                break;
            }
            eprintln!("Un escritorio de un nodo no se ha podido atender: {e}");
        }
    }
    automatico(p, red, id)?;
    limpiar(p, red, &enlace)?;
    Ok(true)
}

/// Pregunta al nodo cómo está. Si no contesta o no es el que era, se conserva lo último que se supo de sus máquinas.
fn mirar(enlace: &Enlace, identidad: &str, antes: &Vista) -> Vista {
    let mut v = Vista {
        conectado: false,
        mirado: true,
        miradas: antes.miradas + 1,
        aviso: String::new(),
        detalle: String::new(),
        rechazado: false,
        identidad_vista: String::new(),
        clave_vista: String::new(),
        enlace: Some(enlace.clone()),
        ..antes.clone()
    };
    let pedir = |e: &Enlace| -> Result<Value, Falla> {
        let r = e.pedir(&["estado"], None, CORTO, &Arc::default())?;
        serde_json::from_slice(&r).map_err(|_| Falla::No("No contesta como un nodo.".into()))
    };
    let nuevo = identidad.is_empty();
    let dicho = pedir(enlace);
    let dicho = match dicho {
        // Para que administración pueda ver la clave nueva y decidir.
        Err(Falla::Identidad) => {
            v.rechazado = true;
            v.aviso = "La clave del servidor ha cambiado. No se usa hasta que la confirmes.".into();
            let otro = Enlace {
                clave: String::new(),
                ..enlace.clone()
            };
            if let Ok(d) = pedir(&otro) {
                v.identidad_vista = d["identidad"].as_str().unwrap_or_default().into();
                v.clave_vista = otro.clave_vista();
            }
            return v;
        }
        Err(e) => {
            v.rechazado = e.de_clave() || (antes.rechazado && e.cortada());
            v.aviso = e.en_claro();
            // El corte de un nodo que ya bloquea no dice qué pasa; lo de antes, sí.
            if v.rechazado && !e.de_clave() {
                v.aviso.clone_from(&antes.aviso);
            }
            v.detalle = Some(e.to_string())
                .filter(|t| *t != v.aviso)
                .unwrap_or_default();
            return v;
        }
        Ok(d) => d,
    };
    let arranque = dicho["arranque"].as_str().unwrap_or_default();
    // El mismo equipo y el mismo libvirt. Con contenedores puede haber nodos en el mismo equipo, cada uno con el suyo.
    let suyo = dicho["libvirt"].as_str().unwrap_or_default();
    if !arranque.is_empty()
        && arranque == crate::nodo::arranque()
        && (suyo.is_empty() || suyo == crate::nodo::libvirt())
    {
        v.aviso = "Es el propio servidor principal: no se puede añadir como otro servidor.".into();
        return v;
    }
    let suya = dicho["identidad"].as_str().unwrap_or_default().to_owned();
    if suya.is_empty() {
        v.aviso = "No contesta como un nodo.".into();
        return v;
    }
    if nuevo || suya != identidad {
        v.aviso = if nuevo {
            "Comprueba que es tu servidor y confírmalo."
        } else {
            "No es el mismo servidor de antes. No se usa hasta que lo confirmes."
        }
        .into();
        v.identidad_vista = suya;
        v.clave_vista = if enlace.clave.is_empty() {
            enlace.clave_vista()
        } else {
            enlace.clave.clone()
        };
        return v;
    }
    let numero = |k: &str| cifra(&dicho[k]);
    v.conectado = true;
    v.vivos = dicho["vivos"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|x| x.as_str().map(str::to_owned))
        .collect();
    v.discos = dicho["discos"]
        .as_object()
        .into_iter()
        .flatten()
        .map(|(n, d)| (n.clone(), d["base"].as_str().map(str::to_owned)))
        .collect();
    (v.ram_total, v.ram_libre) = (numero("ram_total"), numero("ram_libre"));
    (v.disco_total, v.disco_libre) = (numero("disco_total"), numero("disco_libre"));
    v.medidas = dicho["discos"]
        .as_object()
        .into_iter()
        .flatten()
        .map(|(n, d)| {
            let n_ = |k: &str| cifra(&d[k]);
            (n.clone(), (n_("capacidad"), n_("ocupado")))
        })
        .collect();
    v.cpus = numero("cpus");
    v.puede = dicho["puede"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|x| x.as_str().map(str::to_owned))
        .collect();
    v
}

/// Deja dicho en sus escritorios que no contesta, y lo quita cuando vuelve.
/// Al volver devuelve los que estaban en marcha cuando se fue, aunque entretanto se haya reiniciado el portal.
fn avisar(p: &PortalSolo, nodo: i64, conectado: bool) -> Result<Vec<String>, Error> {
    let mut e = p.estado()?;
    let suyos = "id IN (SELECT escritorio FROM nodo_escritorios WHERE nodo=?1)";
    e.bd.a_la_vez(|bd| {
        let mut perdidos = vec![];
        if conectado {
            let mut s = bd.prepare(&format!(
                "SELECT id FROM escritorios WHERE aviso=?2 AND estado IN('arrancando','listo') AND {suyos}"
            ))?;
            perdidos = s
                .query_map(params![nodo, SIN_CONEXION], |r| r.get(0))?
                .collect::<rusqlite::Result<_>>()?;
            bd.execute(
                &format!("UPDATE escritorios SET aviso='' WHERE aviso=?2 AND {suyos}"),
                params![nodo, SIN_CONEXION],
            )?;
        } else {
            bd.execute(
                &format!("UPDATE escritorios SET aviso=?2 WHERE {suyos}"),
                params![nodo, SIN_CONEXION],
            )?;
        }
        Ok(perdidos)
    })
}

fn fichas(p: &PortalSolo, nodo: i64) -> Result<Vec<Ficha>, Error> {
    let e = p.estado()?;
    let mut s = e.bd.0.prepare(
        "SELECT e.id,e.uuid,e.volumen,e.estado,n.encender,e.so LIKE 'win%' FROM nodo_escritorios n
         JOIN escritorios e ON e.id=n.escritorio WHERE n.nodo=? ORDER BY e.rowid",
    )?;
    let l = s.query_map([nodo], |r| {
        Ok(Ficha {
            id: r.get(0)?,
            uuid: r.get(1)?,
            volumen: r.get(2)?,
            estado: r.get(3)?,
            encender: r.get(4)?,
            windows: r.get(5)?,
        })
    })?;
    Ok(l.collect::<rusqlite::Result<_>>()?)
}

/// Cambia un escritorio solo si sigue como se vio.
fn cambiar(
    p: &PortalSolo,
    f: &Ficha,
    hacer: impl FnOnce(&rusqlite::Transaction<'_>) -> Result<(), Error>,
) -> Result<bool, Error> {
    let mut e = p.estado()?;
    e.bd.a_la_vez(|bd| {
        let sigue = bd
            .prepare("SELECT 1 FROM escritorios WHERE id=? AND estado=? AND uuid=?")?
            .exists([&f.id, &f.estado, &f.uuid])?;
        if sigue {
            hacer(bd)?;
        }
        Ok(sigue)
    })
}
fn parado(bd: &Connection, id: &str, estado: &str, aviso: &str) -> Result<(), Error> {
    bd.execute(
        "UPDATE escritorios SET estado=?,aviso=?,encendido=NULL WHERE id=?",
        [estado, aviso, id],
    )?;
    enchufes::soltar(bd, id)?;
    // Un temporal que se para se elimina, como en el principal.
    if estado == "apagado" {
        bd.execute(
            "UPDATE escritorios SET estado='borrando' WHERE id=? AND temporal=1
             AND NOT EXISTS(SELECT 1 FROM examen_puestos WHERE escritorio=escritorios.id AND fase<>'hecho')",
            [id],
        )?;
    }
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![segundos()?, id],
    )?;
    Ok(())
}
fn orden(e: &Enlace, args: &[&str], entrada: Option<Vec<u8>>) -> Result<(), Error> {
    let entrada = entrada.map(|d| Box::new(io::Cursor::new(d)) as Box<dyn Read + Send>);
    e.pedir(args, entrada, CORTO, &Arc::default())?;
    Ok(())
}

/// Un paso para que la máquina coincida con lo que dice la base. Lo que se vio se acaba de mirar en esta misma vuelta.
fn cumplir(
    p: &PortalSolo,
    portal: &Weak<PortalSolo>,
    red: &Arc<Red>,
    enlace: &Enlace,
    f: &Ficha,
    m: &mut Memoria,
) -> Result<(), Error> {
    let vista = red.vista(enlace.id);
    let vivo = vista.vivos.contains(&f.uuid);
    // Volvió y sigue encendido: una parada de más adelante ya no es por aquello.
    if vivo {
        m.perdidos.remove(&f.id);
    }
    let (forzar, reiniciar) = {
        let mut d = red.dentro();
        (d.forzar.remove(&f.uuid), d.reiniciar.remove(&f.uuid))
    };
    if f.estado != "arrancando" {
        m.enviados.remove(&f.uuid);
    }
    if !matches!(f.estado.as_str(), "apagando" | "copiando") {
        m.apagando.remove(&f.uuid);
    }
    if let Some(a_la_fuerza) = reiniciar
        && vivo
    {
        let que = if a_la_fuerza { "reset" } else { "reiniciar" };
        orden(enlace, &[que, &f.uuid], None)?;
    }
    match (f.estado.as_str(), vivo) {
        ("creando", _) => crear(p, portal, red, enlace, f)?,
        ("arrancando", true) => {
            m.enviados.remove(&f.uuid);
            cambiar(p, f, |bd| {
                bd.execute(
                    "UPDATE escritorios SET estado='listo',aviso='' WHERE id=?",
                    [&f.id],
                )?;
                Ok(())
            })?;
        }
        ("arrancando", false) if m.enviados.contains(&f.uuid) => {
            cambiar(p, f, |bd| {
                parado(bd, &f.id, "apagado", "Se ha apagado al arrancar.")
            })?;
        }
        ("arrancando", false) => encender(p, red, enlace, f, m)?,
        ("listo", false) => {
            let caido = m.perdidos.remove(&f.id);
            cambiar(p, f, |bd| {
                if caido {
                    paradas::pedir(bd, &f.id, "nodo", None, "")?;
                }
                parado(bd, &f.id, "apagado", "")
            })?;
        }
        // Está en marcha aunque la base diga que no: se dice la verdad, no se apaga.
        ("apagado" | "error", true) => {
            cambiar(p, f, |bd| {
                let ahora = segundos()?;
                bd.execute(
                    "UPDATE escritorios SET estado='listo',aviso='',encendido=coalesce(encendido,?) WHERE id=?",
                    params![ahora, f.id],
                )?;
                encendido::abrir_uso(bd, &f.id, ahora)?;
                Ok(())
            })?;
        }
        ("apagando" | "copiando", true) => apagar(enlace, f, forzar, m)?,
        ("apagando", false) => {
            cambiar(p, f, |bd| parado(bd, &f.id, "apagado", ""))?;
        }
        ("borrando" | "papelera" | "guardado", true) => {
            orden(enlace, &["forzar", &f.uuid], None)?;
        }
        ("borrando", false) => borrar(p, f)?,
        ("restaurando", true) => {
            orden(enlace, &["forzar", &f.uuid], None)?;
        }
        ("restaurando", false) => restaurar(p, portal, red, enlace, f)?,
        ("copiando", false) => copiar_punto(p, portal, red, enlace, f)?,
        ("suspendiendo", _) => guardar_memoria(p, red, enlace, f)?,
        _ => {}
    }
    Ok(())
}

/// Se le pide que se apague cada poco y, si no hace caso, se fuerza.
fn apagar(enlace: &Enlace, f: &Ficha, forzar: bool, m: &mut Memoria) -> Result<(), Error> {
    let ahora = Instant::now();
    let (desde, pedido) = m
        .apagando
        .get(&f.uuid)
        .copied()
        .unwrap_or((ahora, ahora - APAGAR_CADA));
    let tope = if f.windows { 2 * HARTO } else { HARTO };
    if forzar || desde.elapsed() > tope {
        orden(enlace, &["forzar", &f.uuid], None)?;
    } else if pedido.elapsed() >= APAGAR_CADA {
        orden(enlace, &["apagar", &f.uuid], None)?;
        m.apagando.insert(f.uuid.clone(), (desde, ahora));
    }
    Ok(())
}

/// La máquina ya está parada: se quita de la base, y su disco queda apuntado para borrarlo en el nodo.
fn borrar(p: &PortalSolo, f: &Ficha) -> Result<(), Error> {
    let mut e = p.estado()?;
    let Estado { bd, motor, .. } = &mut *e;
    let ahora = segundos()?;
    let mut copia = motor.clone();
    bd.a_la_vez(|bd| bajas::eliminar(bd, &mut copia, &f.id, ahora))?;
    *motor = copia;
    Ok(())
}

fn encender(
    p: &PortalSolo,
    red: &Arc<Red>,
    enlace: &Enlace,
    f: &Ficha,
    m: &mut Memoria,
) -> Result<(), Error> {
    let xml = {
        let mut e = p.estado()?;
        let Estado { bd, motor, .. } = &mut *e;
        let base: String = bd.0.query_row(
            "SELECT p.volumen FROM escritorios e JOIN plantillas p ON p.id=e.plantilla WHERE e.id=?",
            [&f.id],
            |r| r.get(0),
        )?;
        // La capa que tiene debajo, según el nodo: si la plantilla ha cambiado, no es la de ahora.
        let debajo = red
            .vista(enlace.id)
            .discos
            .get(&f.volumen)
            .cloned()
            .flatten();
        // La ruta entera, como en el principal: libvirt no la deduce del nombre.
        let base = Some(format!(
            "{}/{}",
            crate::nodo::CARPETA,
            debajo.unwrap_or(base)
        ));
        let real = crate::xml::ficha::Real {
            carpeta: crate::nodo::CARPETA.into(),
            // En un nodo no hay almacenes de más: todo en su carpeta.
            sitios: Default::default(),
            disco: format!("{}/{}", crate::nodo::CARPETA, f.volumen),
            base,
            codigo: None,
        };
        let prefijo = motor.prefijo().to_owned();
        bd.a_la_vez(|bd| crate::xml::ficha::definir(bd, &f.id, &prefijo, Some(&real)))
    };
    // Suspendido: se sigue donde se estaba, con la misma definición.
    let memoria = suspender::guardado(&p.estado()?.bd.0, &f.id)?;
    // Una orden no admite barras, y el sello de un disco de verdad las lleva.
    let viaja = memoria
        .as_ref()
        .map(|(_, s)| s.replace('/', "_"))
        .unwrap_or_default();
    let args: Vec<&str> = match &memoria {
        Some((archivo, sello)) if sello.is_empty() => {
            vec!["reanudar", &f.uuid, &f.volumen, archivo]
        }
        Some((archivo, _)) => vec!["reanudar", &f.uuid, &f.volumen, archivo, &viaja],
        None => vec!["encender", &f.uuid, &f.volumen],
    };
    let dicho = match xml {
        Ok(x) => orden(enlace, &args, Some(x.into_bytes())),
        Err(e) => Err(Falla::No(e.to_string()).into()),
    };
    match dicho {
        Ok(()) => {
            m.enviados.insert(f.uuid.clone());
            Ok(())
        }
        Err(e) if matches!(e.downcast_ref::<Falla>(), Some(Falla::No(_))) => {
            eprintln!("Un nodo no ha podido iniciar un escritorio: {e}");
            cambiar(p, f, |bd| {
                if memoria.is_some() {
                    // Lo que quedó abierto sigue guardado.
                    quieto(
                        bd,
                        &f.id,
                        "No se ha podido recuperar lo que quedó abierto. Vuelve a intentarlo.",
                    )?;
                    bd.execute(
                        "UPDATE escritorios SET estado='suspendido' WHERE id=?",
                        [&f.id],
                    )?;
                    Ok(())
                } else {
                    parado(
                        bd,
                        &f.id,
                        "error",
                        "No se ha podido iniciar en su servidor.",
                    )
                }
            })?;
            Ok(())
        }
        Err(e) => Err(e),
    }
}

/// El nodo guarda la memoria y apaga. Repetir la orden no la guarda dos veces: si ya está entera, lo dice.
fn guardar_memoria(
    p: &PortalSolo,
    red: &Arc<Red>,
    enlace: &Enlace,
    f: &Ficha,
) -> Result<(), Error> {
    let Some((archivo, _)) = suspender::guardado(&p.estado()?.bd.0, &f.id)? else {
        return no_se_ha_podido(p, f, "No se ha podido suspender.");
    };
    let args = ["suspender", &f.uuid, &archivo, &f.volumen];
    match enlace.pedir(&args, None, COPIA, &Arc::default()) {
        Ok(r) => {
            let dicho: Value = serde_json::from_slice(&r)?;
            // Ya no está en marcha: que nadie la vea así antes de volver a mirar el nodo.
            if let Some(v) = red.dentro().vistas.get_mut(&enlace.id) {
                v.vivos.remove(&f.uuid);
            }
            let bytes = cifra(&dicho["bytes"]);
            let sello = dicho["sello"].as_str().unwrap_or_default();
            cambiar(p, f, |bd| {
                suspender::confirmar(bd, &f.id, sello, bytes, segundos()?)
            })?;
        }
        Err(Falla::No(m)) if !m.contains(crate::nodo::OCUPADA) => {
            eprintln!("Un nodo no ha podido suspender un escritorio: {m}");
            let vivo = red.vista(enlace.id).vivos.contains(&f.uuid);
            cambiar(p, f, |bd| {
                suspender::soltar(bd, &f.id)?;
                if vivo {
                    bd.execute(
                        "UPDATE escritorios SET estado='listo',aviso='No se ha podido suspender y sigue en marcha.' WHERE id=?",
                        [&f.id],
                    )?;
                    Ok(())
                } else {
                    parado(
                        bd,
                        &f.id,
                        "apagado",
                        "Se apagó sin terminar de guardar lo que había abierto.",
                    )
                }
            })?;
        }
        Err(e) => return Err(e.into()),
    }
    Ok(())
}

/// Deja la plantilla en el nodo (una vez, aunque la pidan muchos). Devuelve su disco y su versión cuando ya está entera;
/// mientras se copia, lo dice en el escritorio y devuelve nada.
fn plantilla(
    p: &PortalSolo,
    portal: &Weak<PortalSolo>,
    red: &Arc<Red>,
    enlace: &Enlace,
    f: &Ficha,
) -> Result<Option<(String, i64)>, Error> {
    let (base, version, marcada, buenas) = {
        let e = p.estado()?;
        let buenas: BTreeSet<String> = {
            let mut s =
                e.bd.0
                    .prepare("SELECT volumen FROM nodo_plantillas WHERE nodo=?")?;
            let l = s.query_map([enlace.id], |r| r.get(0))?;
            l.collect::<rusqlite::Result<_>>()?
        };
        let (base, version, marcada) = e.bd.0.query_row(
            "SELECT t.volumen,t.version,EXISTS(SELECT 1 FROM nodo_plantillas WHERE nodo=?1 AND volumen=t.volumen)
             FROM escritorios e JOIN plantillas t ON t.id=e.plantilla WHERE e.id=?2",
            params![enlace.id, f.id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?, r.get::<_, bool>(2)?)),
        )?;
        (base, version, marcada, buenas)
    };
    let vista = red.vista(enlace.id);
    if marcada && vista.discos.contains_key(&base) {
        return Ok(Some((base, version)));
    }
    copiar(p, portal, red, enlace, &base, buenas)?;
    let hecho = red
        .dentro()
        .copias
        .get(&(enlace.id, base))
        .map(|c| c.llevo.load(Ordering::SeqCst) * 100 / c.total.load(Ordering::SeqCst).max(1));
    if let Some(n) = hecho {
        let aviso = format!("Copiando la plantilla a su servidor: {} %.", n.min(100));
        cambiar(p, f, |bd| {
            bd.execute("UPDATE escritorios SET aviso=? WHERE id=?", [&aviso, &f.id])?;
            Ok(())
        })?;
    }
    Ok(None)
}

/// Hace el disco del escritorio y, si se pidió, lo inicia.
fn crear(
    p: &PortalSolo,
    portal: &Weak<PortalSolo>,
    red: &Arc<Red>,
    enlace: &Enlace,
    f: &Ficha,
) -> Result<(), Error> {
    let version = if red.vista(enlace.id).discos.contains_key(&f.volumen) {
        // Ya lo tiene: solo falta apuntarlo.
        let e = p.estado()?;
        e.bd.0.query_row(
            "SELECT t.version FROM escritorios e JOIN plantillas t ON t.id=e.plantilla WHERE e.id=?",
            [&f.id],
            |r| r.get(0),
        )?
    } else {
        let Some((base, version)) = plantilla(p, portal, red, enlace, f)? else {
            return Ok(());
        };
        if let Err(e) = orden(enlace, &["crear", &base, &f.volumen], None) {
            if matches!(e.downcast_ref::<Falla>(), Some(Falla::No(_))) {
                cambiar(p, f, |bd| {
                    parado(
                        bd,
                        &f.id,
                        "error",
                        "Su servidor no ha podido crear el disco.",
                    )
                })?;
            }
            return Err(e);
        }
        version
    };
    let creado = cambiar(p, f, |bd| {
        bd.execute(
            "UPDATE escritorios SET estado='apagado',aviso='',version=? WHERE id=?",
            params![version, f.id],
        )?;
        Ok(())
    })?;
    if creado && f.encender {
        iniciar(p, f)?;
    }
    Ok(())
}

/// Lo que quedó pedido para cuando su disco estuviera listo, con los mismos permisos que si se pulsara entonces.
fn iniciar(p: &PortalSolo, f: &Ficha) -> Result<(), Error> {
    let mut e = p.estado()?;
    let Estado { bd, motor, .. } = &mut *e;
    let mut copia = motor.clone();
    let ahora = segundos()?;
    bd.a_la_vez(|bd| {
        bd.execute(
            "UPDATE nodo_escritorios SET encender=0 WHERE escritorio=?",
            [&f.id],
        )?;
        let mut reloj = Reloj {
            bd,
            motor: &mut copia,
            ahora,
        };
        if let Some(aviso) = reloj.hacer(&f.id, Orden::Encender)? {
            bd.execute("UPDATE escritorios SET aviso=? WHERE id=?", [&aviso, &f.id])?;
        }
        Ok(())
    })?;
    *motor = copia;
    Ok(())
}

/// La máquina ya está parada: disco nuevo desde la plantilla, con otro nombre. El de antes no se toca hasta que el nodo
/// dice que el nuevo está hecho, y entonces queda apuntado para borrarlo.
fn restaurar(
    p: &PortalSolo,
    portal: &Weak<PortalSolo>,
    red: &Arc<Red>,
    enlace: &Enlace,
    f: &Ficha,
) -> Result<(), Error> {
    let Some((base, version)) = plantilla(p, portal, red, enlace, f)? else {
        return Ok(());
    };
    let (nuevo, generacion) = siguiente(p, f)?;
    // Repetible: si un corte dejó ese disco a medias, el nodo lo rehace; nadie lo usa hasta apuntarlo aquí.
    let gib: i64 =
        p.estado()?
            .bd
            .0
            .query_row("SELECT disco FROM escritorios WHERE id=?", [&f.id], |r| {
                r.get(0)
            })?;
    let mut hecho = orden(enlace, &["rehacer", &base, &nuevo], None);
    // El tamaño que se le puso: la plantilla puede ser más pequeña. Como en el principal.
    if hecho.is_ok() && (1..=2048).contains(&gib) {
        hecho = orden(enlace, &["ampliar", &nuevo, &gib.to_string()], None);
    }
    if let Err(e) = hecho {
        if matches!(e.downcast_ref::<Falla>(), Some(Falla::No(_))) {
            no_se_ha_podido(
                p,
                f,
                "No se ha podido restaurar en su servidor. El escritorio está como estaba.",
            )?;
        }
        return Err(e);
    }
    red.apuntar(enlace.id, &f.uuid, &nuevo);
    let nodo = enlace.id;
    let hecho = cambiar(p, f, |bd| {
        estrenar(bd, nodo, f, &nuevo, generacion, "Antes de restaurar")?;
        bd.execute(
            "UPDATE escritorios SET version=?,tocado=NULL WHERE id=?",
            params![version, f.id],
        )?;
        quieto(bd, &f.id, "")
    })?;
    if hecho && f.encender {
        iniciar(p, f)?;
    }
    Ok(())
}

/// El escritorio pasa a usar el disco nuevo, ya hecho. El de antes se guarda como punto si en su categoría se guarda algo y
/// se había usado, como en el principal; si no, queda apuntado para borrarlo.
fn estrenar(
    bd: &rusqlite::Transaction<'_>,
    nodo: i64,
    f: &Ficha,
    nuevo: &str,
    generacion: i64,
    motivo: &str,
) -> Result<(), Error> {
    let (categoria, tocado): (String, bool) = bd.query_row(
        "SELECT p.categoria,coalesce(e.tocado,0)<>0 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
        [&f.id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let horas = papelera::horas(bd, &categoria)?;
    let ahora = segundos()?;
    let antes = |t: &rusqlite::Transaction<'_>| -> Result<(), Error> {
        if horas > 0 && tocado {
            t.execute(
                "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,caduca)
                SELECT ?1,id,?2,volumen,?3,'red',version,max(disco,disco_gb),?4 FROM escritorios WHERE id=?5",
                params![
                    discos::clave(),
                    motivo.chars().take(80).collect::<String>(),
                    ahora,
                    ahora + 3600. * horas as f64,
                    f.id
                ],
            )?;
        } else {
            t.execute(
                "INSERT OR IGNORE INTO nodo_borrar VALUES(?,?)",
                params![nodo, f.volumen],
            )?;
        }
        Ok(())
    };
    Escritor::cambiar_disco_en(bd, &f.id, &f.volumen, nuevo, generacion, Some(&antes))?;
    bd.execute(
        "UPDATE nodo_escritorios SET volumen=? WHERE escritorio=?",
        params![nuevo, f.id],
    )?;
    Ok(())
}

/// Guarda un punto o vuelve a uno: copia un disco dentro del nodo sin parar este hilo. La base no cambia hasta que está
/// hecho; cortado o repetido, se hace otra vez con el mismo nombre.
fn copiar_punto(
    p: &PortalSolo,
    portal: &Weak<PortalSolo>,
    red: &Arc<Red>,
    enlace: &Enlace,
    f: &Ficha,
) -> Result<(), Error> {
    // Antes que la base: si la copia ha terminado, lo apuntado ya no está.
    if red.dentro().obras.contains(&f.uuid) {
        return Ok(());
    }
    let pedido = {
        let e = p.estado()?;
        e.bd.0
            .query_row(
                "SELECT punto,volver,nombre,quien,tipo FROM nodo_trabajos WHERE escritorio=?",
                [&f.id],
                |r| {
                    Ok(Pedido {
                        punto: r.get(0)?,
                        volver: r.get(1)?,
                        nombre: r.get(2)?,
                        quien: r.get(3)?,
                        tipo: r.get(4)?,
                    })
                },
            )
            .optional()?
    };
    let Some(pedido) = pedido else {
        return no_se_ha_podido(
            p,
            f,
            "Se interrumpió la copia del disco. No se ha perdido nada.",
        );
    };
    let (origen, nuevo, generacion) = if pedido.volver {
        let origen: Option<String> = {
            let e = p.estado()?;
            e.bd.0
                .query_row(
                    "SELECT volumen FROM puntos WHERE id=? AND escritorio=?",
                    [&pedido.punto, &f.id],
                    |r| r.get(0),
                )
                .optional()?
        };
        let Some(origen) = origen else {
            return no_se_ha_podido(
                p,
                f,
                "Ese punto ya no existe. El escritorio está como estaba.",
            );
        };
        let (nuevo, generacion) = siguiente(p, f)?;
        (origen, nuevo, generacion)
    } else {
        let prefijo = p.estado()?.motor.prefijo().to_owned();
        let nuevo = format!("{prefijo}-{}-p{}.qcow2", f.id, pedido.punto);
        (f.volumen.clone(), nuevo, 0)
    };
    red.dentro().obras.insert(f.uuid.clone());
    let (portal, red, enlace, f) = (portal.clone(), red.clone(), enlace.clone(), f.clone());
    thread::spawn(move || {
        let hecho = enlace.pedir(
            &["copiar", &origen, &nuevo],
            None,
            COPIA_DISCO,
            &Arc::default(),
        );
        let apuntado = match portal.upgrade() {
            Some(p) => match hecho {
                Ok(_) => copiado(
                    &p,
                    &red,
                    enlace.id,
                    &f,
                    &pedido,
                    (&origen, &nuevo),
                    generacion,
                ),
                // Aún con la de antes: a la siguiente vuelta se pide otra vez.
                Err(Falla::No(m)) if !m.contains(crate::nodo::OCUPADA) => {
                    eprintln!("Un nodo no ha podido copiar un disco: {m}");
                    no_copiado(&p, &f)
                }
                Err(e) => {
                    thread::sleep(Duration::from_secs(1));
                    eprintln!("Un nodo no ha podido copiar un disco todavía: {e}");
                    Ok(())
                }
            },
            None => Ok(()),
        };
        if let Err(e) = apuntado {
            eprintln!("No se ha podido apuntar la copia de un disco: {e}");
        }
        red.dentro().obras.remove(&f.uuid);
    });
    Ok(())
}
struct Pedido {
    punto: String,
    volver: bool,
    nombre: String,
    quien: Option<i64>,
    tipo: String,
}
fn no_copiado(p: &PortalSolo, f: &Ficha) -> Result<(), Error> {
    cambiar(p, f, |bd| {
        bd.execute("DELETE FROM nodo_trabajos WHERE escritorio=?", [&f.id])?;
        quieto(
            bd,
            &f.id,
            "No se ha podido copiar el disco en su servidor. El escritorio está como estaba.",
        )
    })?;
    Ok(())
}
/// El nodo dice que la copia está entera: ahora sí cuenta.
fn copiado(
    p: &PortalSolo,
    red: &Arc<Red>,
    nodo: i64,
    f: &Ficha,
    pedido: &Pedido,
    (origen, nuevo): (&str, &str),
    generacion: i64,
) -> Result<(), Error> {
    // Mide lo mismo que el de origen, hasta que se vuelva a mirar el nodo: que no conste como si faltara.
    {
        let mut d = red.dentro();
        if let Some(v) = d.vistas.get_mut(&nodo)
            && let Some(m) = v.medidas.get(origen).copied()
        {
            v.medidas.insert(nuevo.to_owned(), m);
        }
    }
    if pedido.volver {
        red.apuntar(nodo, &f.uuid, nuevo);
    }
    let hecho = cambiar(p, f, |bd| {
        if pedido.volver {
            let (nombre, version, disco): (String, i64, i64) = bd.query_row(
                "SELECT nombre,version,disco FROM puntos WHERE id=? AND escritorio=?",
                [&pedido.punto, &f.id],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )?;
            let motivo = format!("Antes de volver a «{nombre}»");
            estrenar(bd, nodo, f, nuevo, generacion, &motivo)?;
            bd.execute(
                "UPDATE escritorios SET version=?1,disco=?2,disco_gb=CASE WHEN disco_gb>0 AND ?2>0 THEN ?2 ELSE disco_gb END,tocado=creado WHERE id=?3",
                params![version, disco, f.id],
            )?;
        } else {
            bd.execute(
                "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,quien)
                SELECT ?1,id,?2,?3,?4,?5,version,max(disco,disco_gb),?6 FROM escritorios WHERE id=?7",
                params![pedido.punto, pedido.nombre, nuevo, segundos()?, pedido.tipo, pedido.quien, f.id],
            )?;
        }
        bd.execute("DELETE FROM nodo_trabajos WHERE escritorio=?", [&f.id])?;
        quieto(bd, &f.id, "")
    })?;
    if hecho && f.encender {
        iniciar(p, f)?;
    }
    Ok(())
}

/// Los puntos automáticos de sus escritorios, de uno en uno.
fn automatico(p: &PortalSolo, red: &Arc<Red>, nodo: i64) -> Result<(), Error> {
    let v = red.vista(nodo);
    if !v.puede.contains("copiar") || !red.dentro().obras.is_empty() {
        return Ok(());
    }
    let mut e = p.estado()?;
    e.bd.a_la_vez(|bd| {
        if bd
            .prepare("SELECT 1 FROM nodo_trabajos t JOIN nodo_escritorios n ON n.escritorio=t.escritorio WHERE n.nodo=?")?
            .exists([nodo])?
        {
            return Ok(());
        }
        let ajuste = sesion::ajuste(bd, "puntos")?;
        let general = ajuste["auto"].as_str().unwrap_or("");
        let toca = discos::toca_automatico(bd, general, segundos()?, Some(nodo))?;
        // Sin sitio, ya se guardará.
        let Some(id) = toca else { return Ok(()) };
        let volumen: String =
            bd.query_row("SELECT volumen FROM escritorios WHERE id=?", [&id], |r| r.get(0))?;
        if v.disco_libre - v.medidas.get(&volumen).map_or(0, |m| m.1) < 5 * motor::GIB {
            return Ok(());
        }
        bd.execute(
            "INSERT OR REPLACE INTO nodo_trabajos(escritorio,punto,volver,nombre,tipo) VALUES(?,?,0,'Automático','auto')",
            params![id, discos::clave()],
        )?;
        bd.execute(
            "UPDATE escritorios SET estado='copiando',aviso='' WHERE id=?",
            [&id],
        )?;
        bd.execute(
            "UPDATE nodo_escritorios SET encender=0 WHERE escritorio=?",
            [&id],
        )?;
        Ok(())
    })
}

/// El nombre que tendrá su próximo disco. Sale de la base: repetir la orden no hace discos de más.
fn siguiente(p: &PortalSolo, f: &Ficha) -> Result<(String, i64), Error> {
    let e = p.estado()?;
    let generacion: i64 = e.bd.0.query_row(
        "SELECT generacion+1 FROM escritorios WHERE id=?",
        [&f.id],
        |r| r.get(0),
    )?;
    let nuevo = format!("{}-{}-g{generacion}.qcow2", e.motor.prefijo(), f.id);
    Ok((nuevo, generacion))
}

/// Apagado, sin máquina ni uso abierto. No es una parada de su dueño: un temporal no se elimina por esto.
fn quieto(bd: &Connection, id: &str, aviso: &str) -> Result<(), Error> {
    bd.execute(
        "UPDATE escritorios SET estado='apagado',aviso=?,encendido=NULL WHERE id=?",
        [aviso, id],
    )?;
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![segundos()?, id],
    )?;
    enchufes::soltar(bd, id)
}
fn no_se_ha_podido(p: &PortalSolo, f: &Ficha, aviso: &str) -> Result<(), Error> {
    cambiar(p, f, |bd| quieto(bd, &f.id, aviso))?;
    Ok(())
}

/// Los bytes del disco y, detrás, su SHA-256: el nodo no lo guarda si no coincide.
struct Sellado {
    de: Box<dyn Read + Send>,
    quedan: u64,
    suma: Sha256,
    cola: Option<io::Cursor<Vec<u8>>>,
}
impl Read for Sellado {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        if self.quedan > 0 {
            let tope = b
                .len()
                .min(usize::try_from(self.quedan).unwrap_or(usize::MAX));
            let n = self.de.read(&mut b[..tope])?;
            if n == 0 && tope > 0 {
                return Err(io::ErrorKind::UnexpectedEof.into());
            }
            self.suma.update(&b[..n]);
            self.quedan -= n as u64;
            return Ok(n);
        }
        let suma = &self.suma;
        self.cola
            .get_or_insert_with(|| {
                let h = base16ct::lower::encode_string(&suma.clone().finalize());
                io::Cursor::new(h.into_bytes())
            })
            .read(b)
    }
}

/// Copia al nodo un disco de plantilla, con lo que tenga debajo, en un hilo aparte. Si ya se está copiando, nada.
fn copiar(
    p: &PortalSolo,
    portal: &Weak<PortalSolo>,
    red: &Arc<Red>,
    enlace: &Enlace,
    base: &str,
    buenas: BTreeSet<String>,
) -> Result<(), Error> {
    let clave = (enlace.id, base.to_owned());
    let copia = Copia {
        llevo: Arc::default(),
        total: Arc::default(),
    };
    {
        let mut d = red.dentro();
        if d.copias.contains_key(&clave) {
            return Ok(());
        }
        d.copias.insert(clave.clone(), copia.clone());
    }
    // Un duplicado del motor: leer el disco no retiene el portal.
    let motor = p.estado()?.motor.clone();
    let (portal, red, enlace) = (portal.clone(), red.clone(), enlace.clone());
    thread::spawn(move || {
        let hecho = enviar(&motor, &red, &enlace, &clave.1, &copia, &buenas)
            .and_then(|hechos| apuntar(&portal, enlace.id, &hechos));
        if let Err(e) = hecho {
            eprintln!("No se ha podido copiar una plantilla a un nodo: {e}");
            // No se arregla reintentando: se dice en los escritorios que la esperan.
            if e.to_string().contains(crate::nodo::AJENO) {
                let dicho = portal
                    .upgrade()
                    .map(|p| rechazar(&p, enlace.id, &e.to_string()));
                if let Some(Err(e)) = dicho {
                    eprintln!("No se ha podido avisar de una copia rechazada: {e}");
                }
            }
            // Un descanso antes de volver a intentarlo.
            thread::sleep(Duration::from_secs(3));
        }
        red.dentro().copias.remove(&clave);
    });
    Ok(())
}
fn enviar(
    motor: &central::Central,
    red: &Arc<Red>,
    enlace: &Enlace,
    volumen: &str,
    copia: &Copia,
    buenas: &BTreeSet<String>,
) -> Result<Vec<String>, Error> {
    let mut cadena = vec![(volumen.to_owned(), None)];
    // De abajo arriba: primero lo que haga de base.
    loop {
        let (nombre, _) = &cadena[cadena.len() - 1];
        let c = motor
            .contenido(nombre)?
            .ok_or("El disco de la plantilla no se puede leer.")?;
        let debajo = c.base.clone();
        let ultimo = cadena.len() - 1;
        cadena[ultimo].1 = Some(c);
        match debajo {
            Some(b) if cadena.len() < 8 => cadena.push((b, None)),
            Some(_) => return Err("La plantilla tiene demasiadas capas.".into()),
            None => break,
        }
    }
    let largos = cadena.iter().filter_map(|c| c.1.as_ref()).map(|c| c.largo);
    copia.total.store(largos.sum(), Ordering::SeqCst);
    let mut hechos = vec![];
    for (nombre, c) in cadena.into_iter().rev() {
        let c = c.ok_or("Falta un disco.")?;
        // Estar allí no basta: un corte puede haber dejado medio disco. Solo se salta lo ya dado por bueno.
        if !(buenas.contains(&nombre) && red.vista(enlace.id).discos.contains_key(&nombre)) {
            let de = Sellado {
                de: motor.leer_disco(&nombre)?,
                quedan: c.largo,
                suma: Sha256::new(),
                cola: None,
            };
            let (largo, capacidad) = (c.largo.to_string(), c.capacidad.to_string());
            let base = c.base.as_deref().unwrap_or("-");
            let args = ["recibir", &nombre, &largo, &capacidad, base];
            enlace.pedir(&args, Some(Box::new(de)), COPIA, &copia.llevo)?;
        }
        hechos.push(nombre);
    }
    Ok(hechos)
}
fn rechazar(p: &PortalSolo, nodo: i64, aviso: &str) -> Result<(), Error> {
    let mut e = p.estado()?;
    e.bd.a_la_vez(|bd| {
        for (antes, despues) in [("creando", "error"), ("restaurando", "apagado")] {
            bd.execute(
                "UPDATE escritorios SET estado=?3,aviso=?2 WHERE estado=?4
                 AND id IN (SELECT escritorio FROM nodo_escritorios WHERE nodo=?1)",
                params![nodo, aviso, despues, antes],
            )?;
        }
        Ok(())
    })
}
/// Desde aquí la copia se da por buena.
fn apuntar(portal: &Weak<PortalSolo>, nodo: i64, discos: &[String]) -> Result<(), Error> {
    let p = portal.upgrade().ok_or("El portal se está cerrando.")?;
    let mut e = p.estado()?;
    e.bd.a_la_vez(|bd| {
        for d in discos {
            bd.execute(
                "INSERT OR IGNORE INTO nodo_plantillas(nodo,volumen) SELECT id,?2 FROM nodos WHERE id=?1",
                params![nodo, d],
            )?;
        }
        Ok(())
    })
}

/// Borra en el nodo lo apuntado, y apunta las plantillas que ya no usa nadie.
fn limpiar(p: &PortalSolo, red: &Arc<Red>, enlace: &Enlace) -> Result<(), Error> {
    let vista = red.vista(enlace.id);
    let en_uso: BTreeSet<&str> = vista
        .discos
        .values()
        .flatten()
        .map(String::as_str)
        .collect();
    let borrar: Vec<String> = {
        let mut e = p.estado()?;
        e.bd.a_la_vez(|bd| {
            let mut s = bd.prepare(
                "SELECT volumen FROM nodo_plantillas WHERE nodo=? AND volumen NOT IN (SELECT volumen FROM plantillas)",
            )?;
            let viejas = s
                .query_map([enlace.id], |r| r.get::<_, String>(0))?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            for v in viejas.iter().filter(|v| !en_uso.contains(v.as_str())) {
                let esperando = "SELECT 1 FROM nodo_escritorios n JOIN escritorios e ON e.id=n.escritorio
                     WHERE n.nodo=? AND e.estado IN('creando','restaurando')";
                if !bd.prepare(esperando)?.exists([enlace.id])? {
                    bd.execute("INSERT OR IGNORE INTO nodo_borrar VALUES(?,?)", params![enlace.id, v])?;
                    bd.execute("DELETE FROM nodo_plantillas WHERE nodo=? AND volumen=?", params![enlace.id, v])?;
                }
            }
            let mut s = bd.prepare("SELECT volumen FROM nodo_borrar WHERE nodo=?")?;
            let l = s.query_map([enlace.id], |r| r.get(0))?;
            Ok(l.collect::<rusqlite::Result<_>>()?)
        })?
    };
    for v in borrar {
        if red.dentro().reservados.contains(&v) {
            continue;
        }
        match orden(enlace, &["borrar", &v], None) {
            Ok(()) => {
                let mut e = p.estado()?;
                e.bd.a_la_vez(|bd| {
                    bd.execute(
                        "DELETE FROM nodo_borrar WHERE nodo=? AND volumen=?",
                        params![enlace.id, v],
                    )?;
                    Ok(())
                })?;
            }
            Err(e) if matches!(e.downcast_ref::<Falla>(), Some(Falla::No(_))) => {}
            Err(e) => return Err(e),
        }
    }
    Ok(())
}
