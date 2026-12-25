//! Cómo va el equipo: `GET /api/servidor` y una muestra por minuto. Todo sale de /proc y /sys.
//! Sin hipervisor no se sabe el uso real de cada máquina, sus versiones ni si hay máquinas ajenas.
use super::*;
use sesion::consultas::filas;
use std::sync::{
    LazyLock, OnceLock,
    atomic::{AtomicBool, AtomicU32, Ordering, Ordering::SeqCst},
};

use crate::motor::CARPETA;
const CHIPS: [&str; 4] = ["k10temp", "coretemp", "zenpower", "cpu_thermal"];
const RESERVA: i64 = 3072;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    (matches!(*m, Method::GET | Method::HEAD) && camino == ["servidor"])
        .then(|| Ruta::nueva(Rol::Admin, todo))
}

fn leer(ruta: impl AsRef<Path>) -> String {
    std::fs::read(ruta).map_or_else(
        |_| String::new(),
        |b| String::from_utf8_lossy(&b).trim().to_owned(),
    )
}

/// Los archivos o carpetas de `ruta` cuyo nombre encaja.
fn dentro(ruta: &Path, encaja: impl Fn(&str) -> bool) -> Vec<std::path::PathBuf> {
    std::fs::read_dir(ruta).map_or_else(
        |_| vec![],
        |l| {
            l.flatten()
                .filter(|x| x.file_name().to_str().is_some_and(&encaja))
                .map(|x| x.path())
                .collect()
        },
    )
}

fn temperatura(raiz: &Path) -> Option<f64> {
    dentro(raiz, |n| n.starts_with("hwmon"))
        .into_iter()
        .filter(|h| CHIPS.contains(&leer(h.join("name")).as_str()))
        .find_map(|h| {
            dentro(&h, |n| n.starts_with("temp") && n.ends_with("_input"))
                .iter()
                .filter_map(|f| leer(f).parse::<i64>().ok())
                .max()
        })
        .map(|t| t as f64 / 1000.)
}

pub(super) struct Lectura {
    cpu: f64,
    ram: i64,
    ram_total: i64,
    intercambio: i64,
    temp: Option<f64>,
}

type Tiempos = (i64, i64);
/// El equipo es uno: la última lectura del procesador y el uso que salió al compararla.
static PROCESADOR: Mutex<(Option<Tiempos>, f64)> = Mutex::new((None, 0.));

/// Tiempo total y sin hacer nada.
fn tiempos(stat: &str) -> Result<Tiempos, Error> {
    let v = stat
        .lines()
        .next()
        .unwrap_or_default()
        .split_whitespace()
        .skip(1)
        .take(8)
        .map(str::parse)
        .collect::<Result<Vec<i64>, _>>()?;
    if v.len() < 5 {
        return Err("Faltan los tiempos del procesador.".into());
    }
    Ok((v.iter().sum(), v[3] + v[4]))
}

fn uso(antes: Option<Tiempos>, (total, quieto): Tiempos) -> Option<f64> {
    antes
        .filter(|a| total > a.0)
        .map(|a| 100. * (1. - (quieto - a.1) as f64 / (total - a.0) as f64))
}

/// En MiB.
fn memoria(meminfo: &str, clave: &str) -> Result<i64, Error> {
    let kib = meminfo
        .lines()
        .find_map(|l| l.strip_prefix(clave)?.strip_prefix(':'))
        .and_then(|l| l.split_whitespace().next())
        .ok_or("Faltan datos de la memoria.")?;
    Ok(kib.parse::<i64>()? / 1024)
}

/// Quien solo quiere la memoria pasa `false` para no acortar el tramo con el que se mide el procesador.
pub(super) fn medir(procesador: bool) -> Result<Lectura, Error> {
    let cpu = {
        let ahora = tiempos(&leer("/proc/stat"))?;
        let mut p = PROCESADOR
            .lock()
            .map_err(|_| "No se puede medir el procesador.")?;
        if procesador {
            p.1 = uso(p.0, ahora).unwrap_or(p.1);
            p.0 = Some(ahora);
        }
        p.1
    };
    let m = leer("/proc/meminfo");
    let total = memoria(&m, "MemTotal")?;
    Ok(Lectura {
        cpu: format!("{cpu:.1}").parse()?,
        ram: total - memoria(&m, "MemAvailable")?,
        ram_total: total,
        intercambio: memoria(&m, "SwapTotal")? - memoria(&m, "SwapFree")?,
        temp: temperatura(Path::new("/sys/class/hwmon")),
    })
}

/// Cómo va el equipo entre dos lecturas, sin tocar la que enseña «Servidor»: procesador (%) y memoria libre (MiB).
#[derive(Default)]
pub(super) struct Reloj(Option<Tiempos>);
impl Reloj {
    pub(super) fn leer(&mut self) -> Option<(f64, i64)> {
        let ahora = tiempos(&leer("/proc/stat")).ok()?;
        let cpu = uso(self.0.replace(ahora), ahora);
        let libre = memoria(&leer("/proc/meminfo"), "MemAvailable").ok()?;
        Some((cpu.unwrap_or(0.), libre))
    }
}

pub(super) struct Espacio {
    pub total: i64,
    pub libre: i64,
}

/// El disco de los escritorios. Si aún no existe la carpeta, el disco donde se crearía.
pub(super) fn espacio() -> Result<Espacio, Error> {
    let carpeta = Path::new(CARPETA)
        .ancestors()
        .find(|p| p.exists())
        .ok_or("Falta la carpeta de los escritorios.")?;
    let x = rustix::fs::statvfs(carpeta)?;
    Ok(Espacio {
        total: x.f_frsize.saturating_mul(x.f_blocks).min(i64::MAX as u64) as i64,
        libre: x.f_frsize.saturating_mul(x.f_bavail).min(i64::MAX as u64) as i64,
    })
}

/// Lo que no cambia mientras el portal está en marcha.
static FICHA: LazyLock<Value> = LazyLock::new(|| {
    let so = leer("/etc/os-release");
    let sistema = so
        .lines()
        .filter_map(|l| l.strip_prefix("PRETTY_NAME="))
        .next_back()
        .unwrap_or_default()
        .trim_matches('"');
    let info = leer("/proc/cpuinfo");
    let procesador = info
        .lines()
        .find(|l| l.starts_with("model name"))
        .and_then(|l| l.split_once(':'))
        .map_or("", |(_, n)| n.trim());
    let hilos = leer("/proc/stat")
        .lines()
        .filter_map(|l| l.strip_prefix("cpu"))
        .filter(|l| l.starts_with(|c: char| c.is_ascii_digit()))
        .count();
    json!({"nombre":leer("/proc/sys/kernel/hostname"),"procesador":procesador,"hilos":hilos,"sistema":sistema,
        "nucleo":leer("/proc/sys/kernel/osrelease"),"libvirt":"–","qemu":"–","grafica":recursos::grafica()})
});

/// Las versiones de libvirt y de QEMU. El motor puede estar en otra máquina y no contestar, y el estado se pide con el portal
/// reservado para quien pregunta: se averiguan aparte, de una en una, y aquí solo se mira lo que ya se sabe.
#[derive(Default)]
struct Versiones {
    sabidas: OnceLock<(String, String)>,
    preguntando: AtomicBool,
}
impl Versiones {
    fn ver(&'static self, uri: &str) -> Option<&'static (String, String)> {
        let sabidas = self.sabidas.get();
        if sabidas.is_none() && !self.preguntando.swap(true, SeqCst) {
            let uri = uri.to_owned();
            std::thread::spawn(move || {
                if let Some(v) = crate::motor::versiones(&uri) {
                    let _ = self.sabidas.set(v);
                }
                self.preguntando.store(false, SeqCst);
            });
        }
        sabidas
    }
}

/// Nada sin motor, o mientras no se sepan. Llamarlo al arrancar las deja listas para cuando se miren.
pub(super) fn versiones() -> Option<&'static (String, String)> {
    static VERSIONES: LazyLock<Versiones> = LazyLock::new(Versiones::default);
    let uri = std::env::var("PUPITRE_LIBVIRT").ok()?;
    VERSIONES.ver(Some(uri.as_str()).filter(|u| !u.is_empty())?)
}

#[test]
fn un_motor_que_no_contesta_no_hace_esperar() -> Result<(), Error> {
    use std::time::Instant;
    let mudo = std::net::TcpListener::bind("127.0.0.1:0")?;
    mudo.set_nonblocking(true)?;
    let uri = format!("test+tcp://{}/default", mudo.local_addr()?);
    let v: &'static Versiones = Box::leak(Default::default());
    let (contesta, respuesta) = std::sync::mpsc::channel();
    std::thread::spawn(move || contesta.send((v.ver(&uri), v.ver(&uri))));
    assert_eq!(
        respuesta.recv_timeout(Duration::from_secs(3))?,
        (None, None)
    );
    // Se ha preguntado de verdad, una sola vez, y sigue sin respuesta.
    let fin = Instant::now() + Duration::from_secs(5);
    let _llega = loop {
        match mudo.accept() {
            Ok(x) => break x,
            Err(e) if Instant::now() > fin => return Err(e.into()),
            Err(_) => std::thread::sleep(Duration::from_millis(20)),
        }
    };
    std::thread::sleep(Duration::from_millis(200));
    assert!(mudo.accept().is_err() && v.preguntando.load(SeqCst));
    Ok(())
}

#[test]
fn las_versiones_se_saben_al_contestar_el_motor() {
    use std::time::Instant;
    let v: &'static Versiones = Box::leak(Default::default());
    let fin = Instant::now() + Duration::from_secs(5);
    while v.ver("test:///default").is_none() {
        assert!(Instant::now() < fin, "no llegan");
        std::thread::sleep(Duration::from_millis(20));
    }
}

/// Memoria de lo que está en marcha. Quien se guarda o se copia la ocupa hasta que su máquina se para.
fn ram_en_uso(bd: &Connection, motor: &dyn Motor) -> Result<i64, Error> {
    let vivos = motor.en_marcha()?;
    let mut s = bd.prepare(&format!(
        "SELECT ram,uuid,estado FROM escritorios WHERE {}",
        nodos::AQUI
    ))?;
    let mut l = s.query([])?;
    let mut suma = 0;
    while let Some(e) = l.next()? {
        if match e.get::<_, String>(2)?.as_str() {
            "arrancando" | "listo" | "apagando" | "suspendiendo" => true,
            "creando" | "restaurando" | "borrando" | "guardando" | "copiando" | "desechando"
            | "papelera" => vivos.contains(&e.get::<_, String>(1)?),
            _ => false,
        } {
            suma += e.get::<_, i64>(0)?;
        }
    }
    Ok(suma)
}

/// Los escritorios que el motor tiene en marcha. Su uso real va vacío: solo lo sabe el hipervisor.
fn maquinas(bd: &Connection, motor: &dyn Motor) -> Result<Vec<Value>, Error> {
    let vivos = motor.en_marcha()?;
    let l = filas(
        bd,
        "SELECT e.uuid,e.id,e.nombre,p.nombre dueno,p.grupo,e.ram,e.cpu cpus,NULL real,NULL cpu
        FROM escritorios e JOIN personas p ON p.id=e.dueno ORDER BY e.rowid",
        [],
    )?;
    Ok(l.into_iter()
        .filter_map(|mut e| {
            let uuid = e.as_object_mut()?.remove("uuid")?;
            vivos.contains(uuid.as_str()?).then_some(e)
        })
        .collect())
}

/// Últimas 24 horas en tramos de cinco minutos.
fn historia(bd: &Connection, ahora: i64) -> Result<Vec<Value>, Error> {
    filas(
        bd,
        "SELECT cuando/300*300 t,AVG(cpu) cpu,MAX(ram)*100.0/MAX(ram_total) ram,MAX(encendidos) encendidos,MAX(temp) temp
        FROM muestras WHERE cuando>? AND cuando<=? GROUP BY 1 ORDER BY 1",
        [ahora - 86400, ahora],
    )
}

pub(super) struct Problema {
    #[cfg_attr(not(test), allow(dead_code))] // la usará cuidado
    pub clave: &'static str,
    pub nivel: &'static str,
    pub texto: String,
}

/// `ya`: el disco estaba lleno, y no deja de estarlo por liberar un poco.
pub(super) fn problemas(
    bd: &Connection,
    motor: &dyn Motor,
    x: &Lectura,
    disco: &Espacio,
    ya: bool,
    ahora: i64,
) -> Result<Vec<Problema>, Error> {
    let mut res = vec![];
    let mut poner = |clave, nivel, texto| {
        res.push(Problema {
            clave,
            nivel,
            texto,
        })
    };
    let minimo = (30. * motor::GIB as f64).max(disco.total as f64 * 0.1);
    if (disco.libre as f64) < minimo * if ya { 1.1 } else { 1. } {
        let gb = disco.libre / motor::GIB;
        poner(
            "disco",
            "mal",
            format!("Quedan {gb} GB de disco para los escritorios."),
        );
    }
    let (libre, max) = (x.ram_total - x.ram, encendido::memoria()?);
    if (libre as f64) < RESERVA as f64 * 1.5 {
        let gb = format!("{:.1}", libre as f64 / 1024.).replace('.', ",");
        poner(
            "memoria",
            "mal",
            format!(
                "Quedan {gb} GB de memoria libre en el equipo. Los próximos escritorios pueden no iniciar."
            ),
        );
    } else if ram_en_uso(bd, motor)? as f64 > max as f64 * 0.85 {
        poner(
            "memoria",
            "ojo",
            "La memoria para escritorios está casi llena. Para los que no se usen.".into(),
        );
    }
    if let Some(t) = x.temp.filter(|t| *t >= 88.) {
        poner(
            "temperatura",
            "ojo",
            format!("El procesador está a {t:.0} °C. Comprueba la ventilación del equipo."),
        );
    }
    let (media, n): (Option<f64>, i64) = bd.query_row(
        "SELECT AVG(cpu),COUNT(*) FROM muestras WHERE cuando>?",
        [ahora - 600],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if n >= 5 && media.is_some_and(|m| m > 85.) {
        poner(
            "procesador",
            "ojo",
            "El procesador lleva 10 minutos por encima del 85 %.".into(),
        );
    }
    if max + RESERVA > x.ram_total {
        poner(
            "asignada",
            "ojo",
            "La memoria asignada a los escritorios es mayor que la del equipo. Baja VDI_RAM_MAX."
                .into(),
        );
    }
    Ok(res)
}

fn todo(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (x, disco, ahora) = (medir(true)?, espacio()?, c.ahora as i64);
    let primero = |ruta: &str| {
        leer(ruta)
            .split_whitespace()
            .next()
            .and_then(|n| n.parse::<f64>().ok())
    };
    let avisos = problemas(c.bd, c.motor, &x, &disco, false, ahora)?
        .into_iter()
        .map(|p| json!([p.nivel, p.texto]))
        .collect::<Vec<_>>();
    let mut res = json!({"cpu":x.cpu,"ram":x.ram,"ram_total":x.ram_total,"intercambio":x.intercambio,"temp":x.temp,
        "disco":{"total":disco.total,"libre":disco.libre},"encendido_desde":c.ahora-primero("/proc/uptime").unwrap_or(0.),
        "carga":primero("/proc/loadavg").ok_or("Falta la carga del equipo.")?,"maquinas":maquinas(c.bd,c.motor)?,"ajenas":{"cuantas":0,"ram":0},
        "ram_escritorios":ram_en_uso(c.bd,c.motor)?,"ram_max":encendido::memoria()?,"historia":historia(c.bd,ahora)?,"avisos":avisos});
    if let (Value::Object(r), Value::Object(f)) = (&mut res, &*FICHA) {
        r.extend(f.clone());
        if let Some((libvirt, qemu)) = versiones() {
            r.insert("libvirt".into(), libvirt.as_str().into());
            r.insert("qemu".into(), qemu.as_str().into());
        }
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn anotar(bd: &Connection, x: &Lectura, libre: i64, ahora: i64) -> Result<(), Error> {
    bd.execute(
        "INSERT OR REPLACE INTO muestras(cuando,cpu,ram,ram_total,encendidos,temp,disco) SELECT ?,?,?,?,COUNT(*),?,?
        FROM escritorios WHERE estado IN('arrancando','listo','apagando') AND id NOT IN (SELECT escritorio FROM nodo_escritorios)",
        params![ahora, x.cpu, x.ram, x.ram_total, x.temp, libre],
    )?;
    // Las posteriores son de cuando el reloj iba adelantado.
    bd.execute(
        "DELETE FROM muestras WHERE cuando<? OR cuando>?",
        [ahora - 25 * 3600, ahora],
    )?;
    Ok(())
}

/// Se llama cada cinco segundos: una muestra a los diez de arrancar y luego una por minuto.
pub(super) fn pasar(bd: &mut Escritor) {
    static VUELTA: AtomicU32 = AtomicU32::new(1);
    if VUELTA.fetch_add(1, Ordering::Relaxed) % 12 != 2 {
        return;
    }
    let mut hecho = || -> Result<(), Error> {
        let (x, disco) = (medir(true)?, espacio()?);
        let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs() as i64;
        bd.a_la_vez(|bd| anotar(bd, &x, disco.libre, ahora))
    };
    if let Err(e) = hecho() {
        eprintln!("No se ha podido anotar cómo va el servidor: {e}");
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;
    const G: i64 = motor::GIB;

    fn base() -> Result<Connection, Error> {
        let bd = Connection::open_in_memory()?;
        bd.execute_batch("CREATE TABLE escritorios(ram INTEGER,uuid TEXT,estado TEXT,id TEXT PRIMARY KEY);
            CREATE TABLE muestras(cuando INTEGER PRIMARY KEY,cpu REAL NOT NULL,ram INTEGER NOT NULL,ram_total INTEGER NOT NULL,encendidos INTEGER NOT NULL,temp REAL,disco INTEGER NOT NULL);")?;
        bd.execute_batch(crate::solo::nodos::tablas())?;
        Ok(bd)
    }
    fn lectura(ram: i64, ram_total: i64, temp: Option<f64>) -> Lectura {
        Lectura {
            cpu: 0.,
            ram,
            ram_total,
            intercambio: 0,
            temp,
        }
    }
    fn motor() -> Result<Simulado, Error> {
        let mut m = Simulado::nuevo(["vdi-a".into()]);
        m.encender("vivo", "vdi-a")?;
        Ok(m)
    }

    /// Los textos y los límites son los de Python.
    #[test]
    fn umbrales() -> Result<(), Error> {
        let (bd, m) = (base()?, motor()?);
        let ver = |x: Lectura, total: i64, libre: i64, ya| -> Result<Vec<String>, Error> {
            let l = problemas(&bd, &m, &x, &Espacio { total, libre }, ya, 10_000)?;
            Ok(l.iter()
                .map(|p| format!("{} {} {}", p.clave, p.nivel, p.texto))
                .collect())
        };
        let bien = || lectura(0, 64_000, None);
        let clave = |l: Vec<String>| {
            l.iter()
                .map(|t| t.split(' ').take(2).collect::<Vec<_>>().join(" "))
                .collect::<Vec<_>>()
        };
        // Disco: 30 GB o la décima parte, y un 10 % más para dejar de avisar.
        assert!(ver(bien(), 100 * G, 30 * G, false)?.is_empty());
        assert_eq!(
            ver(bien(), 100 * G, 30 * G - 1, false)?,
            ["disco mal Quedan 29 GB de disco para los escritorios."]
        );
        assert_eq!(clave(ver(bien(), 1000 * G, 99 * G, false)?), ["disco mal"]);
        assert!(ver(bien(), 1000 * G, 100 * G, false)?.is_empty());
        assert_eq!(clave(ver(bien(), 1000 * G, 109 * G, true)?), ["disco mal"]);
        assert!(ver(bien(), 1000 * G, 111 * G, true)?.is_empty());
        // Memoria libre del equipo. Los empates se redondean al par.
        let disco = |x| ver(x, 1000 * G, 500 * G, false);
        assert!(disco(lectura(64_000 - 4608, 64_000, None))?.is_empty());
        for (libre, gb) in [(4607, "4,5"), (256, "0,2"), (-512, "-0,5")] {
            assert_eq!(
                disco(lectura(64_000 - libre, 64_000, None))?,
                [format!(
                    "memoria mal Quedan {gb} GB de memoria libre en el equipo. Los próximos escritorios pueden no iniciar."
                )]
            );
        }
        // Temperatura
        assert!(disco(lectura(0, 64_000, Some(87.9)))?.is_empty());
        for (t, texto) in [(88., "88"), (88.5, "88"), (89.5, "90")] {
            assert_eq!(
                disco(lectura(0, 64_000, Some(t)))?,
                [format!(
                    "temperatura ojo El procesador está a {texto} °C. Comprueba la ventilación del equipo."
                )]
            );
        }
        // Memoria asignada: 16384 de fábrica y 3072 de reserva.
        assert!(disco(lectura(0, 19_456, None))?.is_empty());
        assert_eq!(
            disco(lectura(0, 19_455, None))?,
            [
                "asignada ojo La memoria asignada a los escritorios es mayor que la del equipo. Baja VDI_RAM_MAX."
            ]
        );
        // Memoria de los escritorios: el 85 % de 16384 es 13926,4.
        bd.execute_batch("INSERT INTO escritorios(ram,uuid,estado) VALUES(13000,'a','listo'),(900,'b','arrancando'),(26,'vivo','guardando'),(9000,'c','guardando'),(9000,'vivo','apagado');")?;
        assert_eq!(ram_en_uso(&bd, &m)?, 13_926);
        assert!(disco(bien())?.is_empty());
        bd.execute("UPDATE escritorios SET ram=27 WHERE ram=26", [])?;
        assert_eq!(
            disco(bien())?,
            ["memoria ojo La memoria para escritorios está casi llena. Para los que no se usen."]
        );
        // Con poca memoria libre solo sale el aviso grave. El orden es el de Python.
        for n in 0..4 {
            bd.execute(
                "INSERT INTO muestras VALUES(?,86,1,1,0,NULL,1)",
                [9_401 + n],
            )?;
        }
        bd.execute("INSERT INTO muestras VALUES(9400,86,1,1,0,NULL,1)", [])?;
        assert_eq!(clave(disco(bien())?), ["memoria ojo"]);
        bd.execute("UPDATE muestras SET cuando=9500 WHERE cuando=9400", [])?;
        assert_eq!(
            clave(ver(lectura(19_000, 19_000, Some(90.)), 100 * G, 0, false)?),
            [
                "disco mal",
                "memoria mal",
                "temperatura ojo",
                "procesador ojo",
                "asignada ojo"
            ]
        );
        bd.execute("UPDATE muestras SET cpu=85", [])?;
        assert_eq!(clave(disco(bien())?), ["memoria ojo"]);
        Ok(())
    }

    #[test]
    fn muestras() -> Result<(), Error> {
        let bd = base()?;
        let ahora = 1_000_000;
        for t in [ahora - 90_001, ahora - 90_000, ahora + 1, ahora] {
            bd.execute("INSERT INTO muestras VALUES(?,5,1,2,0,NULL,1)", [t])?;
        }
        bd.execute_batch("INSERT INTO escritorios(ram,uuid,estado) VALUES(1,'a','listo'),(1,'b','arrancando'),(1,'c','apagando'),(1,'d','guardando'),(1,'e','apagado');")?;
        anotar(&bd, &lectura(7, 8, Some(41.5)), 9, ahora)?;
        let l = filas(&bd, "SELECT * FROM muestras ORDER BY cuando", [])?;
        assert_eq!(l.len(), 2);
        assert_eq!(l[0]["cuando"], ahora - 90_000);
        assert_eq!(
            l[1],
            json!({"cuando":ahora,"cpu":0.,"ram":7,"ram_total":8,"encendidos":3,"temp":41.5,"disco":9})
        );
        Ok(())
    }

    #[test]
    fn lecturas() -> Result<(), Error> {
        let a = tiempos("cpu  10 0 10 70 10 0 0 0 99 99\ncpu0 1")?;
        assert_eq!(a, (100, 80));
        assert_eq!(uso(None, a), None);
        assert_eq!(uso(Some(a), a), None);
        assert_eq!(uso(Some(a), (200, 105)), Some(75.));
        assert!(tiempos("").is_err());
        let m = "MemTotal:  2047 kB\nSwapTotal: 0 kB";
        assert_eq!(memoria(m, "MemTotal")?, 1);
        assert!(memoria(m, "Mem").is_err());

        let d = tempfile::tempdir()?;
        assert_eq!(temperatura(d.path()), None);
        for (h, chip, l) in [
            ("hwmon0", "nvme", &["99000"][..]),
            ("hwmon1", "k10temp", &[][..]),
            ("hwmon2", "coretemp", &["41000", "57125", "x"][..]),
        ] {
            let h = d.path().join(h);
            std::fs::create_dir(&h)?;
            std::fs::write(h.join("name"), format!("{chip}\n"))?;
            std::fs::write(h.join("temp1_crit"), "100000")?;
            for (n, t) in l.iter().enumerate() {
                std::fs::write(h.join(format!("temp{n}_input")), format!("{t}\n"))?;
            }
        }
        assert_eq!(temperatura(d.path()), Some(57.125));
        let e = espacio()?;
        assert!(0 <= e.libre && e.libre < e.total);
        Ok(())
    }
}
