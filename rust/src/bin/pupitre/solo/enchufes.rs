//! El proceso que une las tarjetas de las redes de prácticas y los puertos que usa cada una.
//! La configuración sale siempre de lo ya confirmado: se revisa al soltar el estado, si algo ha cambiado en la base.
use super::*;
use redes::Rango;
use rusqlite::functions::FunctionFlags;
use serde::Serialize;
use std::{
    collections::{BTreeMap, BTreeSet},
    io::{BufRead, BufReader, Write},
    net::{Ipv4Addr, UdpSocket},
    ops::{Deref, DerefMut, Range},
    process::{Child, ChildStdin, ChildStdout, Command, Stdio},
    sync::{
        MutexGuard,
        mpsc::{Receiver, Sender, SyncSender, TrySendError, channel, sync_channel},
    },
    thread,
    time::Instant,
};

/// Por debajo de los que el sistema reparte solo.
const PUERTOS: Range<u16> = 20000..28000;
const PLAZO: Duration = Duration::from_secs(5);
/// Líneas sin recoger. Con tantas, el proceso está atascado.
const COLA: usize = 64;
type Cuenta = Arc<Mutex<BTreeMap<u16, i64>>>;

fn libre(p: u16) -> bool {
    UdpSocket::bind((Ipv4Addr::LOCALHOST, p)).is_ok()
}
fn guardado(bd: &Connection) -> Result<Option<u16>, Error> {
    let v = sesion::ajuste(bd, "conmutador")?;
    Ok(v.as_u64()
        .and_then(|n| u16::try_from(n).ok())
        .filter(|n| *n > 0))
}
/// Las pruebas empiezan en otro sitio: a la vez corren más portales, y todos cogerían los mismos.
fn primero() -> u16 {
    cfg!(debug_assertions)
        .then(|| std::env::var("VDI_PRUEBA_PUERTOS").ok()?.parse().ok())
        .flatten()
        .filter(|p| PUERTOS.contains(p))
        .unwrap_or(PUERTOS.start)
}
/// Los que no tiene nadie, ni reservados ni en uso.
fn libres(bd: &Connection) -> Result<impl Iterator<Item = u16> + use<>, Error> {
    let mut usados = bd
        .prepare("SELECT puerto FROM enchufes")?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<BTreeSet<i64>>>()?;
    usados.extend(guardado(bd)?.map(i64::from));
    Ok((primero()..PUERTOS.end).filter(move |p| !usados.contains(&i64::from(*p)) && libre(*p)))
}

// Encendido y parada, dentro de la transacción de quien los pide
/// Da un puerto a cada tarjeta de prácticas. Devuelve el motivo si no quedan, sin haber tocado nada.
pub(crate) fn reservar(bd: &Connection, id: &str) -> Result<Option<String>, Error> {
    redes_centro::retirar(bd, id)?;
    let tarjetas = bd
        .prepare("SELECT t.red,t.mac,e.uuid FROM tarjetas t JOIN redes r ON r.id=t.red JOIN escritorios e ON e.id=t.escritorio WHERE t.escritorio=? ORDER BY t.orden,t.red")?
        .query_map([id], |f| {
            let (red, otra): (i64, String) = (f.get(0)?, f.get(1)?);
            Ok(if otra.is_empty() {
                (red, crear::mac(&f.get::<_, String>(2)?, &red.to_string()))
            } else {
                (red, otra)
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    if tarjetas.is_empty() {
        return Ok(None);
    }
    let puertos = libres(bd)?.take(tarjetas.len()).collect::<Vec<_>>();
    if puertos.len() < tarjetas.len() {
        return Ok(Some(
            "No quedan puertos para las redes de prácticas.".into(),
        ));
    }
    soltar(bd, id)?;
    for (puerto, (red, mac)) in puertos.iter().zip(tarjetas) {
        bd.execute(
            "INSERT INTO enchufes(puerto,escritorio,red,mac) VALUES(?,?,?,?)",
            params![puerto, id, red, mac],
        )?;
    }
    Ok(None)
}
/// La máquina ya no está en marcha.
pub(super) fn soltar(bd: &Connection, id: &str) -> Result<(), Error> {
    bd.execute("DELETE FROM enchufes WHERE escritorio=?", [id])?;
    Ok(())
}
/// Los de máquinas que deberían estar en marcha y se han encontrado paradas.
fn soltar_paradas(bd: &Connection, m: &dyn Motor) -> Result<(), Error> {
    // Sin saber qué está en marcha no se suelta ninguno: se volverá a mirar.
    let Ok(vivos) = m.en_marcha() else {
        return Ok(());
    };
    let l = bd
        .prepare("SELECT DISTINCT e.id,e.uuid FROM enchufes n JOIN escritorios e ON e.id=n.escritorio WHERE e.estado IN('arrancando','listo','apagando')")?
        .query_map([], |f| Ok((f.get(0)?, f.get(1)?)))?
        .collect::<rusqlite::Result<Vec<(String, String)>>>()?;
    for (id, _) in l
        .iter()
        .filter(|(_, uuid)| !vivos.contains(uuid) && !m.ocupado(uuid))
    {
        soltar(bd, id)?;
    }
    Ok(())
}

// Lo que se le manda, con los mismos nombres que Python
#[derive(Serialize)]
struct Configuracion {
    redes: Vec<Red>,
    tarjetas: Vec<Tarjeta>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    capturas: Vec<captura::Pedida>,
}
#[derive(Serialize)]
struct Red {
    id: i64,
    falsear: bool,
    servidor: Option<String>,
    prefijo: u32,
    dadas: Vec<String>,
}
#[derive(Serialize)]
struct Tarjeta {
    puerto: u16,
    red: i64,
    mac: String,
    ip: Option<String>,
    mbps: u64,
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    cortada: bool,
    /// Milisegundos de más y tramas perdidas de cada cien: un suceso de «red lenta».
    #[serde(skip_serializing_if = "es_cero")]
    retardo: u32,
    #[serde(skip_serializing_if = "es_cero")]
    perdida: u32,
}
#[allow(clippy::trivially_copy_pass_by_ref)]
fn es_cero(n: &u32) -> bool {
    *n == 0
}

/// Una sola mal escrita pararía el conmutador y dejaría sin red a todas.
fn vale(mac: &str) -> bool {
    mac.split(':').count() == 6
        && mac
            .split(':')
            .all(|s| s.len() == 2 && s.bytes().all(|b| b.is_ascii_hexdigit()))
}

/// Direcciones que solo puede usar su tarjeta, también si está parada, y la del propio servicio.
fn dadas(bd: &Connection, red: i64, n: Rango) -> Result<Vec<String>, Error> {
    let mut l = vec![n.ip(n.direcciones() - 2)?];
    for k in bd
        .prepare("SELECT numero FROM tarjetas WHERE red=? ORDER BY numero")?
        .query_map([red], |f| f.get(0))?
    {
        l.push(n.ip(k?)?);
    }
    Ok(l)
}

fn configuracion(bd: &Connection, capturas: &captura::Capturas) -> Result<String, Error> {
    let mut c = Configuracion {
        redes: vec![],
        tarjetas: vec![],
        capturas: capturas.pedidas(bd)?,
    };
    let mut vistas = BTreeSet::new();
    // En un examen manda el examen: un cable cortado desde el mapa espera a que acabe.
    let mut consulta = bd.prepare("SELECT n.puerto,n.mac,n.escritorio,r.id,r.rango,r.dhcp,r.falsear,r.proteger,t.numero,
        (EXISTS(SELECT 1 FROM red_cortes c WHERE c.red=n.red AND c.escritorio=n.escritorio)
            OR EXISTS(SELECT 1 FROM sucesos s WHERE s.escritorio=n.escritorio AND s.tipo='cable' AND s.fase='puesto'))
        AND NOT EXISTS(SELECT 1 FROM examen_puestos u WHERE u.escritorio=n.escritorio AND u.fase='dentro'),
        coalesce((SELECT s.retardo*100+s.perdida FROM sucesos s WHERE s.escritorio=n.escritorio AND s.tipo='lenta' AND s.fase='puesto'
            AND NOT EXISTS(SELECT 1 FROM examen_puestos u WHERE u.escritorio=n.escritorio AND u.fase='dentro')),0)
        FROM enchufes n JOIN redes r ON r.id=n.red JOIN tarjetas t ON t.red=n.red AND t.escritorio=n.escritorio
        WHERE r.rango<>''")?;
    let mut filas = consulta.query([])?;
    while let Some(f) = filas.next()? {
        let (mac, red, dhcp): (String, i64, bool) = (f.get(1)?, f.get(3)?, f.get(5)?);
        if !vale(&mac) {
            continue;
        }
        let n = Rango::guardado(&f.get::<_, String>(4)?)?;
        if vistas.insert(red) {
            c.redes.push(Red {
                id: red,
                falsear: f.get(6)?,
                servidor: dhcp.then(|| n.ip(n.direcciones() - 2)).transpose()?,
                prefijo: n.bits(),
                dadas: if dhcp && f.get(7)? {
                    dadas(bd, red, n)?
                } else {
                    vec![]
                },
            });
        }
        c.tarjetas.push(Tarjeta {
            puerto: f.get(0)?,
            red,
            mac,
            ip: dhcp.then(|| n.ip(f.get(8)?)).transpose()?,
            mbps: pupitre::limites::practicas(bd, &f.get::<_, String>(2)?)
                .map_err(|_| "Límites guardados no válidos.")?,
            cortada: f.get(9)?,
            retardo: f.get::<_, u32>(10)? / 100,
            perdida: f.get::<_, u32>(10)? % 100,
        });
    }
    Ok(serde_json::to_string(&c)?)
}

// El proceso
/// Al soltarlo se le cierra la entrada, y con eso acaba. Si el portal muere sin avisar, la cierra el sistema.
struct Proceso {
    hijo: Child,
    ordenes: Option<SyncSender<String>>,
    puerto: u16,
    /// Lo último que se le ha mandado y los cambios que llevaba la base al mirarla.
    enviado: String,
    visto: Option<u64>,
}
impl Proceso {
    fn iniciar(
        puerto: u16,
        cuenta: Cuenta,
        viva: red_viva::Memoria,
        capturas: captura::Contado,
    ) -> Result<Self, Error> {
        let mut hijo = Command::new(std::env::current_exe()?.with_file_name("conmutador"))
            .arg(puerto.to_string())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let (entrada, salida) = (hijo.stdin.take(), hijo.stdout.take());
        let (ordenes, cola) = sync_channel(COLA);
        let mut p = Self {
            hijo,
            ordenes: Some(ordenes),
            puerto,
            enviado: String::new(),
            visto: None,
        };
        let (avisa, puerto) = channel();
        let (entrada, salida) = (entrada.ok_or("Sin entrada.")?, salida.ok_or("Sin salida.")?);
        thread::Builder::new().spawn(move || escribir(entrada, &cola))?;
        thread::Builder::new().spawn(move || leer(salida, &avisa, &cuenta, &viva, &capturas))?;
        p.puerto = puerto
            .recv_timeout(PLAZO)
            .map_err(|_| "No ha dicho su puerto.")?;
        Ok(p)
    }
    fn mandar(&mut self, linea: String) {
        let Some(cola) = &self.ordenes else { return };
        match cola.try_send(linea) {
            Ok(()) => {}
            Err(TrySendError::Disconnected(_)) => eprintln!("El conmutador no responde."),
            Err(TrySendError::Full(_)) => {
                eprintln!("El conmutador no responde. Se vuelve a iniciar.");
                let _ = self.hijo.kill();
            }
        }
    }
}
impl Drop for Proceso {
    fn drop(&mut self) {
        self.ordenes = None;
        let fin = Instant::now() + Duration::from_secs(3);
        while matches!(self.hijo.try_wait(), Ok(None)) {
            if Instant::now() > fin {
                let _ = self.hijo.kill();
                let _ = self.hijo.wait();
                return;
            }
            thread::sleep(Duration::from_millis(5));
        }
    }
}

/// En su propio hilo: si el proceso deja de leer, el portal no se queda esperando.
fn escribir(mut entrada: ChildStdin, cola: &Receiver<String>) {
    for linea in cola {
        if writeln!(entrada, "{linea}")
            .and_then(|()| entrada.flush())
            .is_err()
        {
            return;
        }
    }
}
fn leer(
    salida: ChildStdout,
    puerto: &Sender<u16>,
    cuenta: &Cuenta,
    viva: &red_viva::Memoria,
    capturas: &captura::Contado,
) {
    for linea in BufReader::new(salida).lines() {
        let Ok(linea) = linea else { return };
        let d = serde_json::from_str::<Value>(&linea).unwrap_or_default();
        if let Some(p) = d["puerto"].as_u64().and_then(|p| u16::try_from(p).ok()) {
            let _ = puerto.send(p);
        } else if let Some(l) = d["cuenta"].as_object() {
            let l = l
                .iter()
                .filter_map(|(p, x)| Some((p.parse().ok()?, x[1].as_i64()?)));
            if let Ok(mut c) = cuenta.lock() {
                *c = l.collect();
            }
        } else if let Some(x) = d["trafico"].as_object() {
            viva.contado(x);
        } else if let Some(x) = d["paso"].as_object() {
            viva.con_pasos(|p| p.contado(x));
        } else if let Ok(l) = serde_json::from_value(d["grabado"].clone()) {
            if let Ok(mut c) = capturas.lock() {
                *c = l;
            }
        } else {
            eprintln!("conmutador: {linea}");
        }
    }
}

#[derive(Default)]
pub(super) struct Conmutador {
    proceso: Option<Proceso>,
    cuenta: Cuenta,
    viva: red_viva::Memoria,
    /// Ya se ha dicho que no arranca.
    avisado: bool,
    pub capturas: captura::Capturas,
}
impl Conmutador {
    /// Con la función `octetos(puerto)`, lo que ha pasado por cada tarjeta según la última cuenta.
    pub(super) fn nuevo(bd: &Connection, viva: red_viva::Memoria) -> Result<Self, Error> {
        let c = Self {
            viva,
            ..Self::default()
        };
        let cuenta = c.cuenta.clone();
        bd.create_scalar_function("octetos", 1, FunctionFlags::SQLITE_UTF8, move |x| {
            let puerto = x.get::<Option<u16>>(0)?;
            let l = cuenta.lock().ok();
            Ok(puerto.and_then(|p| l?.get(&p).copied()).unwrap_or_default())
        })?;
        Ok(c)
    }
    /// Si hay sitio en la cola. Mejor una cuenta vieja que dar por atascado al proceso.
    pub(super) fn contar(&self) {
        if let Some(cola) = self.proceso.as_ref().and_then(|p| p.ordenes.as_ref()) {
            let _ = cola.try_send(r#"{"cuenta":1}"#.into());
        }
    }
    /// Lo de las redes paso a paso. Si no cabe se pierde, y el tope de tiempo del conmutador lo suelta todo.
    fn ordenar(&self, lineas: Vec<String>) {
        if let Some(cola) = self.proceso.as_ref().and_then(|p| p.ordenes.as_ref()) {
            for linea in lineas {
                let _ = cola.try_send(linea);
            }
        }
    }
    /// Pide lo contado de esas redes. La respuesta llega después: la recoge quien lee.
    fn mirar(&self, redes: &[i64]) {
        if let Some(cola) = self.proceso.as_ref().and_then(|p| p.ordenes.as_ref())
            && !redes.is_empty()
        {
            let _ = cola.try_send(json!({ "mirar": redes }).to_string());
        }
    }
    pub(super) fn en_marcha(&self) -> bool {
        self.proceso.is_some()
    }
    /// Que diga cómo van las capturas.
    pub(super) fn contar_capturas(&self) {
        if !self.capturas.alguna() {
            return;
        }
        if let Some(cola) = self.proceso.as_ref().and_then(|p| p.ordenes.as_ref()) {
            let _ = cola.try_send(r#"{"grabado":true}"#.into());
        }
    }
    pub(super) fn avisar_capturas(&self, bd: &Connection, datos: &mut Value) -> Result<(), Error> {
        Ok(self.capturas.avisar(bd, datos)?)
    }
    fn sincronizar(&mut self, bd: &Connection) -> Result<(), Error> {
        let Some(p) = &mut self.proceso else {
            return Ok(());
        };
        let mut cambios = Some(bd.total_changes());
        if p.visto == cambios && !self.capturas.tocada {
            return Ok(());
        }
        // Antes de mandar una tarjeta nueva, fuera las capturas que ya no pueden verla. Va todo en la misma orden.
        self.capturas.revisar(bd, segundos()?);
        self.capturas.tocada = false;
        let linea = configuracion(bd, &self.capturas)?;
        cambios = Some(bd.total_changes());
        p.visto = cambios;
        if linea != p.enviado {
            p.enviado.clone_from(&linea);
            p.mandar(linea);
        }
        Ok(())
    }
    /// Si ha muerto, lo suelta para que se inicie otro.
    fn vivo(&mut self) -> bool {
        match self.proceso.as_mut().map(|p| p.hijo.try_wait()) {
            None => return false,
            Some(Ok(None)) => return true,
            Some(Ok(Some(s))) => {
                eprintln!("El conmutador ha terminado ({s}). Se vuelve a iniciar.");
            }
            Some(Err(e)) => eprintln!("No se sabe cómo está el conmutador ({e})."),
        }
        self.proceso = None;
        self.capturas.cortar_todas(segundos().unwrap_or_default());
        false
    }
}

/// El estado mientras se usa. Al soltarlo, lo que haya cambiado en redes, tarjetas o límites llega al conmutador.
pub(super) struct Turno<'a>(pub(super) MutexGuard<'a, Estado>);
impl Deref for Turno<'_> {
    type Target = Estado;
    fn deref(&self) -> &Estado {
        &self.0
    }
}
impl DerefMut for Turno<'_> {
    fn deref_mut(&mut self) -> &mut Estado {
        &mut self.0
    }
}
impl Drop for Turno<'_> {
    fn drop(&mut self) {
        if thread::panicking() {
            return;
        }
        let Estado {
            bd,
            conmutador,
            aula,
            motor,
            ..
        } = &mut *self.0;
        faenas::despachar(&bd.0, motor);
        if let Err(e) = aula.intentos.guardar(bd) {
            eprintln!("No se ha podido apuntar lo intentado en un examen: {e}");
        }
        if let Err(e) = examen::al_cambiar(bd, &mut aula.examenes) {
            eprintln!("No se ha podido apuntar cómo está un escritorio en examen: {e}");
        }
        entradas::cambio(&bd.0);
        // Antes que la configuración: si alguien pierde el permiso, se suelta antes de que entre la tarjeta nueva.
        conmutador.ordenar(paso_a_paso::ordenes(&bd.0, &aula.red_viva));
        if let Err(e) = conmutador.sincronizar(&bd.0) {
            eprintln!("No se ha podido preparar la configuración del conmutador: {e}");
        }
        conmutador.mirar(&aula.red_viva.pedidas());
    }
}

fn recordar(bd: &Connection, puerto: u16) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES('conmutador',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        [puerto.to_string()],
    )?;
    // Se iniciaron contra el puerto de antes.
    bd.execute("UPDATE escritorios SET aviso='Para e inicia el escritorio para recuperar la red de prácticas.' WHERE id IN(SELECT escritorio FROM enchufes)", [])?;
    Ok(())
}

impl PortalSolo {
    /// Lo inicia si no está. Espera al proceso sin retener el estado: el portal sigue atendiendo.
    fn unir_tarjetas(&self) -> Result<(), Error> {
        let (antes, quiere, (cuenta, viva, contado)) = {
            let mut e = self.estado()?;
            let Estado {
                bd,
                motor,
                conmutador,
                ..
            } = &mut *e;
            if conmutador.vivo() {
                conmutador.capturas.repasar(&bd.0, segundos()?);
                conmutador.contar_capturas();
                return bd.a_la_vez(|bd| soltar_paradas(bd, motor));
            }
            let antes = guardado(&bd.0)?;
            let quiere = match antes {
                Some(p) => p,
                None => libres(&bd.0)?.next().unwrap_or(0),
            };
            let contado = conmutador.capturas.contado.clone();
            (
                antes,
                quiere,
                (conmutador.cuenta.clone(), conmutador.viva.clone(), contado),
            )
        };
        // Tras un reinicio, el de antes puede estar aún cerrándose. Con otro puerto habría que parar los escritorios.
        for _ in 0..20 {
            if libre(quiere) {
                break;
            }
            thread::sleep(Duration::from_millis(100));
        }
        viva.con_pasos(paso_a_paso::Pasos::olvidar);
        let p = Proceso::iniciar(quiere, cuenta, viva, contado)?;
        let mut e = self.estado()?;
        let Estado {
            bd,
            motor,
            conmutador,
            ..
        } = &mut *e;
        bd.a_la_vez(|bd| {
            soltar_paradas(bd, motor)?;
            if antes != Some(p.puerto) {
                recordar(bd, p.puerto)?;
            }
            Ok(())
        })?;
        (conmutador.proceso, conmutador.avisado) = (Some(p), false);
        Ok(())
    }
    fn revisar_conmutador(&self) {
        let Err(e) = self.unir_tarjetas() else { return };
        if let Ok(mut estado) = self.estado()
            && !std::mem::replace(&mut estado.conmutador.avisado, true)
        {
            eprintln!(
                "No se ha podido iniciar el conmutador ({e}). Las redes de prácticas no funcionan. Se seguirá intentando."
            );
        }
    }
    /// La primera vez, antes de atender a nadie. Después lo vuelve a iniciar si muere.
    pub(crate) fn vigilar_conmutador(self: &Arc<Self>) {
        self.revisar_conmutador();
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(PLAZO).await;
                let Some(p) = portal.upgrade() else { break };
                let _ = tokio::task::spawn_blocking(move || p.revisar_conmutador()).await;
            }
        });
    }
}

#[test]
fn suelta_lo_que_encuentra_parado() -> Result<(), Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch("CREATE TABLE escritorios(id TEXT,uuid TEXT,estado TEXT); CREATE TABLE enchufes(puerto INTEGER PRIMARY KEY,escritorio TEXT,red INTEGER,mac TEXT);
        INSERT INTO escritorios VALUES('a','a','listo'),('b','b','listo'),('c','c','arrancando'),('d','d','guardando');
        INSERT INTO enchufes VALUES(1,'a',1,''),(2,'a',2,''),(3,'b',1,''),(4,'c',1,''),(5,'d',1,'');")?;
    let mut m = Simulado::nuevo(["vdi-a".into()]);
    m.encender("a", "vdi-a")?;
    soltar_paradas(&bd, &m)?;
    let quedan = bd
        .prepare("SELECT puerto FROM enchufes ORDER BY 1")?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    assert_eq!(quedan, [1, 2, 5]);
    Ok(())
}
