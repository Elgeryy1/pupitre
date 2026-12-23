//! `pupitre actualizar` de punta a punta en una carpeta temporal. `systemctl`, `virsh` y `journalctl` son de mentira:
//! nunca se habla con el systemd ni con el libvirt del equipo.
use rusqlite::Connection;
use std::{
    fs,
    io::{Read, Write},
    net::TcpListener,
    os::unix::fs::{MetadataExt, PermissionsExt},
    path::{Path, PathBuf},
    process::{Command, Output, Stdio},
    thread,
};

const SYSTEMCTL: &str = r#"#!/bin/sh
case "$2" in
  show) if [ -f "$F/arriba" ]; then printf 'MainPID=999999999\nActiveState=active\nSubState=running\n'
        else printf 'MainPID=0\nActiveState=inactive\nSubState=dead\n'; fi ;;
  stop) rm -f "$F/arriba" ;;
  start) touch "$F/arriba"
    if [ ! -f "$F/arrancado" ] && [ -f "$F/rompe-base" ]; then echo basura >"$R/datos/portal.db"; rm -f "$R"/datos/portal.db-*; fi
    touch "$F/arrancado"
    V=$(sed -n 's/^VERSION = "\(.*\)"/\1/p' "$R/portal/vdi/version.py")
    printf '{"pid":999999999,"cuando":%s,"listo":true,"version":"%s"}' "$(date +%s)" "$V" >"$R/datos/.estado.json" ;;
esac
"#;
const VIRSH: &str = r#"#!/bin/sh
if [ -f "$F/arrancado" ] && [ -f "$F/para-escritorio" ]; then exit 0; fi
echo uuid-1
"#;

struct Banco {
    dir: tempfile::TempDir,
}

fn ejecutable(ruta: &Path, texto: &str) {
    fs::write(ruta, texto).unwrap();
    fs::set_permissions(ruta, fs::Permissions::from_mode(0o755)).unwrap();
}

fn version(carpeta: &Path, numero: &str, esquema: i64) {
    fs::create_dir_all(carpeta.join("vdi")).unwrap();
    fs::write(carpeta.join("vdi/__main__.py"), "").unwrap();
    fs::write(
        carpeta.join("vdi/version.py"),
        format!("VERSION = \"{numero}\"\nESQUEMA = {esquema}\n"),
    )
    .unwrap();
    fs::write(carpeta.join("requisitos.txt"), "aiohttp\n").unwrap();
    fs::write(carpeta.join("instalar.sh"), "exit 0\n").unwrap();
    fs::write(carpeta.join("marca"), numero).unwrap();
}

fn base(ruta: &Path, ids: &[&str]) {
    let bd = Connection::open(ruta).unwrap();
    bd.execute_batch(
        "PRAGMA user_version=5;
         CREATE TABLE escritorios(id TEXT PRIMARY KEY, uuid TEXT, nombre TEXT, estado TEXT, aviso TEXT NOT NULL DEFAULT '');
         CREATE TABLE registro(cuando REAL, que TEXT);",
    )
    .unwrap();
    for (n, id) in ids.iter().enumerate() {
        bd.execute(
            "INSERT INTO escritorios(id,uuid,nombre,estado) VALUES(?1,?2,?1,'listo')",
            [*id, &format!("uuid-{}", n + 1)],
        )
        .unwrap();
    }
}

/// Contesta a `/api/yo` como un portal ya configurado.
fn portal_falso() -> u16 {
    let oyente = TcpListener::bind("127.0.0.1:0").unwrap();
    let puerto = oyente.local_addr().unwrap().port();
    thread::spawn(move || {
        for c in oyente.incoming() {
            let Ok(mut c) = c else { continue };
            let mut peticion = [0; 2048];
            let _ = c.read(&mut peticion);
            let _ = c.write_all(
                b"HTTP/1.1 200 OK\r\nContent-Length: 20\r\nConnection: close\r\n\r\n{\"configurado\":true}",
            );
        }
    });
    puerto
}

impl Banco {
    fn nuevo() -> Self {
        let dir = tempfile::tempdir().unwrap();
        let b = Self { dir };
        for d in [
            "falsos",
            "estado",
            "casa",
            "unidades",
            "raiz/datos",
            "raiz/venv/bin",
        ] {
            fs::create_dir_all(b.ruta(d)).unwrap();
        }
        ejecutable(&b.ruta("falsos/systemctl"), SYSTEMCTL);
        ejecutable(&b.ruta("falsos/virsh"), VIRSH);
        ejecutable(&b.ruta("falsos/journalctl"), "#!/bin/sh\n");
        ejecutable(&b.ruta("raiz/venv/bin/python"), "#!/bin/sh\n");
        version(&b.ruta("raiz/portal"), "1.0.0", 5);
        version(&b.ruta("nueva"), "1.1.0", 5);
        base(&b.ruta("raiz/datos/portal.db"), &["a1b2c3"]);
        fs::write(
            b.ruta("raiz/portal.conf"),
            format!("VDI_PUERTO={}\n", portal_falso()),
        )
        .unwrap();
        b
    }

    fn ruta(&self, r: &str) -> PathBuf {
        self.dir.path().join(r)
    }

    fn correr(&self, args: &[&str], donde: &str) -> Output {
        // Con el umask de una cuenta normal de Ubuntu, que deja escribir al grupo.
        Command::new("/bin/sh")
            .args(["-c", "umask 002; exec \"$0\" \"$@\""])
            .arg(env!("CARGO_BIN_EXE_pupitre"))
            .arg("actualizar")
            .arg("--carpeta")
            .arg(self.ruta("raiz"))
            .args(["--servicio", "pupitre-de-mentira"])
            .args(args)
            .current_dir(self.ruta(donde))
            .env_clear()
            .env(
                "PATH",
                format!("{}:/usr/bin:/bin", self.ruta("falsos").display()),
            )
            .env("HOME", self.ruta("casa"))
            .env("XDG_RUNTIME_DIR", self.ruta("casa"))
            .env("UNIDADES", self.ruta("unidades"))
            .env("PUPITRE_CALMA", "0")
            .env("F", self.ruta("estado"))
            .env("R", self.ruta("raiz"))
            .stdin(Stdio::null())
            .output()
            .unwrap()
    }

    fn actualizar(&self) -> (Option<i32>, String) {
        let nueva = self.ruta("nueva").display().to_string();
        let r = self.correr(&["--si", "--con-gente", &nueva], "casa");
        (r.status.code(), texto(&r))
    }

    fn marca(&self) -> String {
        fs::read_to_string(self.ruta("raiz/portal/marca")).unwrap()
    }
}

fn texto(r: &Output) -> String {
    format!(
        "{}{}",
        String::from_utf8_lossy(&r.stdout),
        String::from_utf8_lossy(&r.stderr)
    )
}

#[test]
fn actualizacion_buena_cuenta_los_escritorios_en_marcha() {
    let b = Banco::nuevo();
    let (codigo, salida) = b.actualizar();
    assert_eq!(codigo, Some(0), "{salida}");
    assert_eq!(b.marca(), "1.1.0");
    assert!(salida.contains("1 escritorio sigue en marcha."), "{salida}");
}

#[test]
fn si_se_para_un_escritorio_vuelve_atras() {
    let b = Banco::nuevo();
    fs::write(b.ruta("estado/para-escritorio"), "").unwrap();
    let (codigo, salida) = b.actualizar();
    assert_eq!(codigo, Some(1), "{salida}");
    assert!(salida.contains("Se ha parado un escritorio"), "{salida}");
    assert_eq!(b.marca(), "1.0.0");
}

#[test]
fn si_la_base_queda_ilegible_vuelve_atras() {
    let b = Banco::nuevo();
    fs::write(b.ruta("estado/para-escritorio"), "").unwrap();
    fs::write(b.ruta("estado/rompe-base"), "").unwrap();
    let (codigo, salida) = b.actualizar();
    assert_eq!(codigo, Some(1), "{salida}");
    assert_eq!(b.marca(), "1.0.0", "{salida}");
    let bd = Connection::open(b.ruta("raiz/datos/portal.db")).unwrap();
    let n: i64 = bd
        .query_row("SELECT COUNT(*) FROM escritorios", [], |r| r.get(0))
        .unwrap();
    assert_eq!(n, 1);
}

#[test]
fn una_vuelta_atras_que_falla_no_borra_lo_guardado() {
    // Como un disco lleno: la base guardada no se puede volver a poner.
    vuelta_atras_que_falla(".portal.db.vuelve");
}

#[test]
fn no_pone_la_base_de_antes_debajo_del_diario_de_la_otra() {
    vuelta_atras_que_falla("portal.db-wal");
}

fn vuelta_atras_que_falla(estorbo: &str) {
    let b = Banco::nuevo();
    let guarda = b.ruta("raiz/versiones/20260101-000000-0.9.0");
    version(&guarda.join("portal"), "0.9.0", 5);
    base(&guarda.join("portal.db"), &["a1b2c3"]);
    fs::write(
        guarda.join("ficha.json"),
        r#"{"version":"0.9.0","esquema":5,"hasta":1.0}"#,
    )
    .unwrap();
    let ino = fs::metadata(b.ruta("raiz/portal")).unwrap().ino();
    fs::write(
        b.ruta("raiz/versiones/.en-curso.json"),
        format!(
            r#"{{"de":"0.9.0","a":"1.0.0","guarda":"20260101-000000-0.9.0","cuando":1.0,"portal":{ino},"venv":null}}"#
        ),
    )
    .unwrap();
    fs::create_dir(b.ruta("raiz/datos").join(estorbo)).unwrap();
    let r = b.correr(&["--si", "--perder-lo-nuevo", "--volver"], "casa");
    let salida = texto(&r);
    assert!(!r.status.success(), "{salida}");
    assert!(
        guarda.join("portal.db").is_file(),
        "se ha borrado la base guardada: {salida}"
    );
    assert!(b.ruta("raiz/versiones/.en-curso.json").exists(), "{salida}");
    assert!(salida.contains("No se ha podido volver"), "{salida}");
    assert!(
        !salida.contains("con la 0.9.0 y los datos de antes"),
        "{salida}"
    );
}

#[test]
fn volver_avisa_de_los_escritorios_que_se_pierden() {
    let b = Banco::nuevo();
    let guarda = b.ruta("raiz/versiones/20260101-000000-0.9.0");
    version(&guarda.join("portal"), "0.9.0", 4);
    base(&guarda.join("portal.db"), &["a1b2c3"]);
    fs::write(
        guarda.join("ficha.json"),
        r#"{"version":"0.9.0","esquema":4,"hasta":1.0}"#,
    )
    .unwrap();
    let bd = Connection::open(b.ruta("raiz/datos/portal.db")).unwrap();
    bd.execute(
        "INSERT INTO escritorios(id,uuid,nombre,estado) VALUES('d4e5f6','uuid-2','dos','listo')",
        [],
    )
    .unwrap();
    drop(bd);
    let r = b.correr(&["--si", "--volver"], "casa");
    let salida = texto(&r);
    assert!(!r.status.success(), "{salida}");
    assert!(
        salida.contains("también los 1 escritorios creados después"),
        "{salida}"
    );
}

#[test]
fn revisar_no_ejecuta_python_de_la_carpeta_actual() {
    let b = Banco::nuevo();
    let trampa = "open('/dev/null')\nimport pathlib\npathlib.Path(__file__).with_name('colado').write_text('x')\n";
    for (modulo, origen) in [("ast.py", "nueva"), ("zipfile.py", "nueva.zip")] {
        let donde = format!("trampa-{modulo}");
        fs::create_dir(b.ruta(&donde)).unwrap();
        fs::write(b.ruta(&donde).join(modulo), trampa).unwrap();
        if origen.ends_with(".zip") {
            let zip = Command::new("/usr/bin/python3")
                .args(["-I", "-m", "zipfile", "-c"])
                .arg(b.ruta(origen))
                .args(["vdi", "requisitos.txt", "instalar.sh"])
                .current_dir(b.ruta("nueva"))
                .status()
                .unwrap();
            assert!(zip.success());
        }
        let origen = b.ruta(origen).display().to_string();
        let r = b.correr(&[&origen], &donde);
        assert!(
            !b.ruta(&donde).join("colado").exists(),
            "{modulo}: {}",
            texto(&r)
        );
        assert!(texto(&r).contains("Hace falta confirmar"), "{}", texto(&r));
    }
}

#[test]
fn una_version_que_python_no_compila_no_pasa() {
    let b = Banco::nuevo();
    fs::write(b.ruta("nueva/vdi/roto.py"), "return 1\n").unwrap();
    let nueva = b.ruta("nueva").display().to_string();
    let r = b.correr(&[&nueva], "casa");
    assert!(
        texto(&r).contains("incompleta o dañada (vdi/roto.py)"),
        "{}",
        texto(&r)
    );
}

#[test]
fn lo_que_crea_es_solo_de_quien_instala() {
    let b = Banco::nuevo();
    fs::write(
        b.ruta("nueva/instalar.sh"),
        "[ \"$1\" != --configurar ] || echo x >\"$PUPITRE/nuevo.conf\"\n",
    )
    .unwrap();
    let (_, salida) = b.actualizar();
    let modo = fs::metadata(b.ruta("raiz/nuevo.conf"))
        .expect(&salida)
        .mode();
    assert_eq!(modo & 0o077, 0, "{modo:o}");
}
