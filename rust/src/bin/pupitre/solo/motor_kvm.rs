//! Ensayo manual del contrato de baja en una carpeta nueva. Sin red ni libvirt.
use super::{Error, Motor, propio};
use crate::solo::bajas;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};
use tempfile::TempDir;

struct Prueba {
    maquina: Option<Child>,
    carpeta: TempDir,
}

impl Prueba {
    fn esta(&self, n: &str) -> bool {
        self.propio(n) && self.carpeta.path().join(n).is_file()
    }
    fn marca(&self, disco: &str, orden: &str) -> Result<(), Error> {
        assert!(
            Command::new("timeout")
                .args(["10", "qemu-io", "-f", "qcow2", "-c", orden, disco])
                .current_dir(self.carpeta.path())
                .status()?
                .success()
        );
        Ok(())
    }
    fn imagen(&self, args: &[&str]) -> Result<Vec<u8>, Error> {
        let res = Command::new("timeout")
            .args(["15", "qemu-img"])
            .args(args)
            .current_dir(self.carpeta.path())
            .output()?;
        if !res.status.success() {
            return Err(String::from_utf8_lossy(&res.stderr).into_owned().into());
        }
        Ok(res.stdout)
    }
    fn comprobar(&self, reinicio: bool) -> Result<(), Error> {
        let inicio = Instant::now();
        let mut socket = loop {
            match UnixStream::connect(self.carpeta.path().join("monitor")) {
                Ok(s) => break s,
                Err(_) if inicio.elapsed() < Duration::from_secs(8) => {
                    std::thread::sleep(Duration::from_millis(50))
                }
                Err(e) => return Err(e.into()),
            }
        };
        socket.set_read_timeout(Some(Duration::from_secs(5)))?;
        let mut lector = BufReader::new(socket.try_clone()?);
        let mut linea = String::new();
        lector.read_line(&mut linea)?;
        assert!(serde_json::from_str::<Value>(&linea)?["QMP"].is_object());
        let mut ordenes = vec!["qmp_capabilities", "query-kvm"];
        if reinicio {
            ordenes.push("system_reset");
        }
        ordenes.push("query-status");
        for orden in ordenes {
            writeln!(socket, "{}", json!({"execute":orden}))?;
            loop {
                linea.clear();
                lector.read_line(&mut linea)?;
                let r: Value = serde_json::from_str(&linea)?;
                if r.get("event").is_some() {
                    continue;
                }
                let valor = r.get("return").ok_or("QEMU ha rechazado la consulta.")?;
                match orden {
                    "query-kvm" => assert_eq!(valor["enabled"], true),
                    "query-status" => assert_eq!(valor["running"], true),
                    _ => {}
                }
                break;
            }
        }
        Ok(())
    }
}

impl Drop for Prueba {
    fn drop(&mut self) {
        let _ = self.apagar("u");
    }
}

impl Motor for Prueba {
    fn inventario(&self) -> Result<BTreeMap<String, super::Disco>, Error> {
        let mut res = BTreeMap::new();
        for e in std::fs::read_dir(self.carpeta.path())? {
            let nombre = e?.file_name();
            let n = nombre.to_str().ok_or("Nombre no válido.")?;
            if self.esta(n) {
                let info: Value =
                    serde_json::from_slice(&self.imagen(&["info", "--output=json", n])?)?;
                let disco = super::Disco {
                    medida: self.medida(n)?,
                    base: info["backing-filename"].as_str().map(str::to_owned),
                    en_uso: false, // con la máquina en marcha ya ha fallado la medida
                };
                res.insert(n.to_owned(), disco);
            }
        }
        Ok(res)
    }
    fn espacio(&self) -> Result<(i64, i64), Error> {
        let s = rustix::fs::statvfs(self.carpeta.path())?;
        let en = |bloques: u64| i64::try_from(bloques * s.f_frsize);
        Ok((en(s.f_blocks)?, en(s.f_bavail)?))
    }
    fn medida(&self, nombre: &str) -> Result<super::Medida, Error> {
        if !self.esta(nombre) || self.maquina.is_some() {
            return Err("Disco ajeno o en uso.".into());
        }
        let v: Value = serde_json::from_slice(&self.imagen(&["info", "--output=json", nombre])?)?;
        Ok(super::Medida {
            capacidad: v["virtual-size"].as_i64().ok_or("Falta la capacidad.")?,
            ocupado: v["actual-size"].as_i64().ok_or("Falta la ocupación.")?,
        })
    }
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        if !(1..=2048).contains(&gib) || self.medida(nombre)?.capacidad >= gib * super::GIB {
            return Err("No se puede ampliar el disco.".into());
        }
        self.imagen(&["resize", "-f", "qcow2", nombre, &format!("{gib}G")])?;
        Ok(())
    }
    fn liberar(&mut self, _uuid: &str, _volumen: &str, _windows: bool) -> Result<bool, Error> {
        Ok(false)
    }

    fn disco_vacio(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        if !self.propio(nombre) || self.esta(nombre) || !(1..=2048).contains(&gib) {
            return Err("Revisa el disco de destino.".into());
        }
        self.imagen(&["create", "-f", "qcow2", nombre, &format!("{gib}G")])?;
        Ok(())
    }
    fn prefijo(&self) -> &str {
        "vditest"
    }
    fn copiar_capa(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        if !self.esta(origen) || !self.propio(nuevo) || self.esta(nuevo) || self.maquina.is_some() {
            return Err("Revisa los discos.".into());
        }
        let info: Value =
            serde_json::from_slice(&self.imagen(&["info", "--output=json", origen])?)?;
        let mut args = vec!["convert", "-f", "qcow2", "-O", "qcow2"];
        if let Some(base) = info["backing-filename"].as_str() {
            if !self.esta(base) {
                return Err("La base no es de la prueba.".into());
            }
            args.extend(["-b", base, "-F", "qcow2"]);
        }
        args.extend([origen, nuevo]);
        self.imagen(&args)?;
        Ok(())
    }
    fn copiar_disco(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        if !self.esta(origen) || !self.propio(nuevo) || self.esta(nuevo) || self.maquina.is_some() {
            return Err("Revisa los discos.".into());
        }
        self.imagen(&["convert", "-f", "qcow2", "-O", "qcow2", origen, nuevo])?;
        Ok(())
    }
    fn sin_identidad(&mut self, _uuid: &str, _windows: bool) -> Result<(), Error> {
        Err("La máquina de ensayo no tiene agente.".into())
    }
    fn propio(&self, n: &str) -> bool {
        propio("vditest", n)
    }
    fn existe_disco(&self, n: &str) -> Result<bool, Error> {
        Ok(self.esta(n))
    }
    fn disco_desde(&mut self, base: &str, n: &str) -> Result<(), Error> {
        if !self.esta(base) || !self.propio(n) || self.esta(n) {
            return Err("Revisa los discos.".into());
        }
        self.imagen(&["create", "-f", "qcow2", "-F", "qcow2", "-b", base, n])?;
        Ok(())
    }
    fn borrar_disco(&mut self, n: &str) -> Result<(), Error> {
        if !self.propio(n) || self.maquina.is_some() {
            return Err("Disco ajeno o en uso.".into());
        }
        if !self.esta(n) {
            return Ok(());
        }
        for e in std::fs::read_dir(self.carpeta.path())? {
            let nombre = e?.file_name();
            let otro = nombre.to_str().ok_or("Nombre no válido.")?;
            if !self.esta(otro) || otro == n {
                continue;
            }
            let info: Value =
                serde_json::from_slice(&self.imagen(&["info", "--output=json", otro])?)?;
            if info["backing-filename"] == n {
                return Err("El disco es una base en uso.".into());
            }
        }
        // Apartar hasta que se confirme SQLite. El ensayo solo opera en su propio directorio.
        std::fs::rename(
            self.carpeta.path().join(n),
            self.carpeta.path().join(format!("apartado-{n}")),
        )?;
        Ok(())
    }
    fn encender(&mut self, id: &str, v: &str) -> Result<(), Error> {
        if id != "u" || self.maquina.is_some() || !self.esta(v) {
            return Err("Revisa la máquina.".into());
        }
        self.maquina = Some(
            Command::new("qemu-system-x86_64")
                .current_dir(self.carpeta.path())
                .args([
                    "-machine",
                    "pc,accel=kvm",
                    "-m",
                    "64",
                    "-smp",
                    "1",
                    "-nodefaults",
                    "-display",
                    "none",
                    "-nic",
                    "none",
                    "-qmp",
                    "unix:monitor,server=on,wait=off",
                    "-drive",
                    &format!("file={v},format=qcow2,if=ide"),
                ])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .spawn()?,
        );
        self.comprobar(false)
    }
    fn reiniciar(&mut self, id: &str, forzar: bool) -> Result<(), Error> {
        if id != "u" || !forzar || self.maquina.is_none() {
            return Err("Solo se prueba el reinicio forzado de la máquina de ensayo.".into());
        }
        self.comprobar(true)
    }
    fn apagar(&mut self, id: &str) -> Result<(), Error> {
        if id != "u" {
            return Err("Máquina ajena.".into());
        }
        if let Some(mut q) = self.maquina.take() {
            q.kill()?;
            q.wait()?;
        }
        Ok(())
    }
    fn en_marcha(&self) -> Result<BTreeSet<String>, Error> {
        Ok(self.maquina.iter().map(|_| "u".to_owned()).collect())
    }
}

#[test]
#[ignore = "Requiere KVM y QEMU. Solo en una máquina de pruebas."]
fn baja_kvm() -> Result<(), Error> {
    let mut m = Prueba {
        maquina: None,
        carpeta: tempfile::tempdir()?,
    };
    let base = "vditest-base.qcow2";
    let disco = "vditest-uno.qcow2";
    let datos = m.carpeta.path().join("datos");
    std::fs::create_dir(&datos)?;
    assert!(
        Command::new("python3")
            .args(["-B", "tests/esquema.py"])
            .arg(&datos)
            .status()?
            .success()
    );
    let mut bd = rusqlite::Connection::open(datos.join("portal.db"))?;
    bd.execute("UPDATE plantillas SET volumen=? WHERE id='base'", [base])?;
    bd.execute(
        "UPDATE escritorios SET volumen=?,estado='borrando' WHERE id='e'",
        [disco],
    )?;
    m.imagen(&["create", "-f", "qcow2", base, "16M"])?;
    m.disco_desde(base, disco)?;
    assert!(m.borrar_disco("otra-instancia").is_err());
    assert!(m.borrar_disco(base).is_err());
    m.encender("u", disco)?;
    assert!(m.borrar_disco(disco).is_err());
    assert!(m.en_marcha()?.contains("u"));
    m.reiniciar("u", true)?;
    bd.execute_batch("CREATE TRIGGER rechazo BEFORE DELETE ON escritorios BEGIN SELECT RAISE(ABORT,'fallo'); END;")?;
    {
        let t = bd.transaction()?;
        assert!(bajas::eliminar(&t, &mut m, "e", 1.).is_err());
    }
    assert!(m.en_marcha()?.is_empty());
    assert!(
        bd.prepare("SELECT 1 FROM escritorios WHERE estado='borrando'")?
            .exists([])?
    );
    assert!(m.carpeta.path().join(format!("apartado-{disco}")).is_file());
    drop(bd);
    let mut bd = rusqlite::Connection::open(datos.join("portal.db"))?;
    bd.execute_batch("DROP TRIGGER rechazo")?;
    let t = bd.transaction()?;
    bajas::eliminar(&t, &mut m, "e", 2.)?;
    t.commit()?;
    assert!(!bd.prepare("SELECT 1 FROM escritorios")?.exists([])?);
    assert!(m.existe_disco(base)? && !m.existe_disco(disco)?);
    m.imagen(&["check", base])?;
    Ok(())
}

#[test]
#[ignore = "Requiere KVM, QEMU, qemu-io y el binario de pruebas en PUPITRE_BIN."]
fn temporal_kvm() -> Result<(), Error> {
    use crate::solo::{
        PortalSolo,
        temporales::{Paso, revisar},
    };
    let bin = std::env::var("PUPITRE_BIN")?;
    let mut m = Prueba {
        maquina: None,
        carpeta: tempfile::tempdir()?,
    };
    let datos = m.carpeta.path().join("datos");
    std::fs::create_dir(&datos)?;
    assert!(
        Command::new("python3")
            .args(["-B", "tests/esquema.py"])
            .arg(&datos)
            .status()?
            .success()
    );
    let base = "vditest-base.qcow2";
    let disco = "vditest-temporal.qcow2";
    let ruta = datos.join("portal.db");
    {
        let bd = rusqlite::Connection::open(&ruta)?;
        bd.pragma_update(None, "application_id", 0x50555054)?;
        bd.execute("UPDATE plantillas SET volumen=? WHERE id='base'", [base])?;
        bd.execute(
            "UPDATE escritorios SET volumen=?,estado='listo',temporal=1,encendido=1 WHERE id='e'",
            [disco],
        )?;
    }
    m.imagen(&["create", "-f", "qcow2", base, "16M"])?;
    m.disco_desde(base, disco)?;
    m.marca(disco, "write -P 0x5a 1M 4k")?;
    m.encender("u", disco)?;
    let portal = PortalSolo::abrir(&ruta, || Ok(None))?;
    {
        let mut estado = portal.estado()?;
        let bd = &mut estado.bd;
        let ahora = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)?
            .as_secs_f64();
        assert!(!bd.a_la_vez(|t| revisar(t, &m, ahora, Paso::Aviso))?);
        assert!(
            bd.0.prepare("SELECT 1 FROM escritorios WHERE estado='listo'")?
                .exists([])?
        );
        // Caída del proceso de esta prueba, sin evento de apagado limpio.
        let q = m.maquina.as_mut().unwrap();
        q.kill()?;
        assert!(!q.wait()?.success());
        m.maquina = None;
        assert!(bd.a_la_vez(|t| revisar(t, &m, ahora, Paso::Aviso))?);
        assert!(
            bd.0.prepare("SELECT 1 FROM escritorios WHERE estado='apagado'")?
                .exists([])?
        );
        assert!(!bd.a_la_vez(|t| revisar(t, &m, ahora + 2., Paso::Plazo))?);
        assert!(
            bd.0.prepare("SELECT 1 FROM escritorios WHERE estado='papelera'")?
                .exists([])?
        );
    }
    drop(portal);
    assert!(
        Command::new("python3")
            .args(["-B", "tests/temporales.py", &bin])
            .arg(&datos)
            .status()?
            .success()
    );
    m.marca(disco, "read -P 0x5a 1M 4k")?;
    m.imagen(&["check", disco])?;
    m.encender("u", disco)?;
    m.apagar("u")?;
    Ok(())
}

#[test]
#[ignore = "Requiere KVM, QEMU, qemu-io y qemu-img con convert -b."]
fn puntos_kvm() -> Result<(), Error> {
    let mut m = Prueba {
        maquina: None,
        carpeta: tempfile::tempdir()?,
    };
    let datos = m.carpeta.path().join("datos");
    std::fs::create_dir(&datos)?;
    assert!(
        Command::new("python3")
            .args(["-B", "tests/esquema.py"])
            .arg(&datos)
            .status()?
            .success()
    );
    let base = "vditest-base.qcow2";
    let disco = "vditest-e.qcow2";
    let ruta = datos.join("portal.db");
    let mut bd = rusqlite::Connection::open(&ruta)?;
    bd.pragma_update(None, "application_id", 0x50555054)?;
    bd.execute("UPDATE plantillas SET volumen=? WHERE id='base'", [base])?;
    bd.execute(
        "UPDATE escritorios SET volumen=?,estado='listo',tocado=1 WHERE id='e'",
        [disco],
    )?;
    m.imagen(&["create", "-f", "qcow2", base, "16M"])?;
    m.disco_desde(base, disco)?;
    assert!(
        Command::new("timeout")
            .args([
                "10",
                "qemu-io",
                "-f",
                "qcow2",
                "-c",
                "write -P 0x7c 2M 8k",
                disco
            ])
            .current_dir(m.carpeta.path())
            .status()?
            .success()
    );
    m.encender("u", disco)?;
    for (volver, referencia) in [(false, base), (true, disco)] {
        let t = bd.transaction()?;
        crate::solo::discos::restaurar_prueba(&t, &mut m, volver)?;
        t.commit()?;
        let nuevo: String =
            bd.query_row("SELECT volumen FROM escritorios WHERE id='e'", [], |r| {
                r.get(0)
            })?;
        assert_ne!(nuevo, referencia);
        m.imagen(&["check", &nuevo])?;
        m.imagen(&["compare", &nuevo, referencia])?;
        m.encender("u", &nuevo)?;
    }
    m.apagar("u")?;
    assert_eq!(
        bd.query_row("SELECT generacion FROM escritorios WHERE id='e'", [], |r| r
            .get::<_, i64>(0))?,
        3
    );
    Ok(())
}

fn ampliar_vacio(bd: &mut rusqlite::Connection, m: &mut Prueba) -> Result<(), Error> {
    use crate::solo::{Contexto, Persona, Rol, discos};
    let t = bd.transaction()?;
    let mut c = Contexto {
        bd: &t,
        persona: &Persona {
            id: 1,
            categoria: "general".into(),
            rol: Rol::Docente,
        },
        datos: &json!({"gib":2}),
        uri: &"/api/discos/e/ampliar".parse()?,
        camino: &["discos", "e", "ampliar"],
        ahora: 1.,
        huella: "",
        ip: "127.0.0.1".parse()?,
        seguro: false,
        ficha_https: None,
        fallo_correo: 0.,
        motor: m,
        equipos: &mut Default::default(),
        aula: &mut Default::default(),
        temporales: &[],
        moviendo: &[],
    };
    let cambio = discos::gestionar(&mut c, "apagado", "E", "ana")?;
    assert!(cambio.respuesta.status().is_success());
    t.commit()?;
    Ok(())
}

#[test]
#[ignore = "Requiere KVM, QEMU y qemu-io. Solo en una máquina de pruebas."]
fn crear_kvm() -> Result<(), Error> {
    let mut m = Prueba {
        maquina: None,
        carpeta: tempfile::tempdir()?,
    };
    let datos = m.carpeta.path().join("datos");
    std::fs::create_dir(&datos)?;
    assert!(
        Command::new("python3")
            .args(["-B", "tests/esquema.py"])
            .arg(&datos)
            .status()?
            .success()
    );
    let base = "vditest-base.qcow2";
    let ruta = datos.join("portal.db");
    let mut bd = rusqlite::Connection::open(&ruta)?;
    bd.pragma_update(None, "application_id", 0x50555054)?;
    bd.execute("UPDATE plantillas SET volumen=? WHERE id='base'", [base])?;
    m.imagen(&["create", "-f", "qcow2", base, "16M"])?;
    for (plantilla, volumen) in [
        ("base", "vditest-uno.qcow2"),
        ("sin-plantilla", "vditest-dos.qcow2"),
    ] {
        bd.execute(
            "UPDATE escritorios SET volumen=?,estado='creando',plantilla=?,disco_gb=1 WHERE id='e'",
            [volumen, plantilla],
        )?;
        let t = bd.transaction()?;
        crate::solo::crear::preparar(&t, &mut m, "e", false)?;
        t.commit()?;
        let info: Value =
            serde_json::from_slice(&m.imagen(&["info", "--output=json", volumen])?)?;
        if plantilla == "base" {
            assert_eq!(info["backing-filename"], base)
        } else {
            assert!(info.get("backing-filename").is_none());
            assert_eq!(info["virtual-size"], super::GIB);
            bd.execute_batch("CREATE TRIGGER rechazo BEFORE UPDATE OF disco ON escritorios BEGIN SELECT RAISE(ABORT,'fallo'); END")?;
            m.marca(volumen, "write -P 0x5a 1M 4k")?;
            let fallo = ampliar_vacio(&mut bd, &mut m).unwrap_err();
            assert_eq!(fallo.to_string(), "fallo");
            assert_eq!(m.medida(volumen)?.capacidad, 2 * super::GIB);
            let tamanos = |bd: &rusqlite::Connection| {
                bd.query_row(
                    "SELECT disco,disco_gb FROM escritorios WHERE id='e'",
                    [],
                    |r| Ok((r.get::<_, i64>(0)?, r.get::<_, i64>(1)?)),
                )
            };
            assert_eq!(tamanos(&bd)?, (0, 1));
            bd.execute_batch("DROP TRIGGER rechazo")?;
            ampliar_vacio(&mut bd, &mut m)?;
            assert_eq!(tamanos(&bd)?, (2, 2));
            m.marca(volumen, "read -P 0x5a 1M 4k")?;
        }
        m.encender("u", volumen)?;
        assert!(m.ampliar(volumen, 3).is_err());
        m.apagar("u")?;
        if plantilla == "sin-plantilla" {
            assert_eq!(m.medida(volumen)?.capacidad, 2 * super::GIB);
        }
        let antes = m.imagen(&["info", "--output=json", volumen])?;
        bd.execute("UPDATE escritorios SET estado='creando' WHERE id='e'", [])?;
        crate::solo::crear::preparar(&bd, &mut m, "e", true)?;
        assert_eq!(antes, m.imagen(&["info", "--output=json", volumen])?);
        m.imagen(&["check", volumen])?;
    }
    Ok(())
}
