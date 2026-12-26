//! Guardar y publicar plantillas con el motor real, sobre el libvirt de mentira y `qemu-img`: el controlador de pruebas no copia discos.
use super::*;
use crate::motor::real::Identidad;
use rusqlite::hooks::{AuthContext, Authorization};
use std::{path::PathBuf, process::Command};

const DISCO: &str = "vdi-e.qcow2";
const VARS: &str = "vdi-e-vars.fd";

struct Prueba {
    p: Arc<PortalSolo>,
    x: Identidad,
    dir: PathBuf,
    /// Quien la creó la borra al acabar.
    t: Option<tempfile::TempDir>,
}
/// El agente acepta el guion y termina bien.
fn limpia() -> Value {
    json!([{"bien":{"return":{"pid":7}}},{"bien":{"return":{"exited":true,"exitcode":0}}}])
}
fn imagen(args: &[&str]) -> Result<String, Error> {
    let r = Command::new("qemu-img").args(args).output()?;
    if !r.status.success() {
        return Err(String::from_utf8_lossy(&r.stderr).into_owned().into());
    }
    Ok(String::from_utf8(r.stdout)?)
}
impl Prueba {
    /// Un escritorio sin sistema declarado, con UEFI, en marcha y con lo suyo en una capa sobre su plantilla.
    fn nueva(responde: Value) -> Result<Self, Error> {
        let t = tempfile::tempdir()?;
        let (datos, pozo) = (t.path().join("datos"), t.path().join("pozo"));
        std::fs::create_dir(&datos)?;
        std::fs::create_dir(&pozo)?;
        let ruta = |n: &str| pozo.join(n).to_string_lossy().into_owned();
        let crudo = t.path().join("crudo").to_string_lossy().into_owned();
        std::fs::write(&crudo, vec![0x5a; 1 << 20])?;
        imagen(&["convert", "-O", "qcow2", &crudo, &ruta("vdi-base")])?;
        let (base, disco) = (ruta("vdi-base"), ruta(DISCO));
        imagen(&[
            "create", "-q", "-f", "qcow2", "-F", "qcow2", "-b", &base, &disco,
        ])?;
        std::fs::write(pozo.join(VARS), [7; 9000])?;
        let hecho = Command::new("python3")
            .args(["-B", "tests/esquema.py"])
            .arg(&datos)
            .status()?;
        assert!(hecho.success());
        let bd = Connection::open(datos.join("portal.db"))?;
        bd.pragma_update(None, "application_id", 0x5055_5054)?;
        bd.execute_batch(&format!(
            "DELETE FROM sobrantes;
            UPDATE plantillas SET volumen='vdi-base',dueno=1 WHERE id='base';
            UPDATE escritorios SET estado='listo',volumen='{DISCO}',so='',firmware='uefi',nvram='{VARS}',encendido=1,tocado=1,edita='base';
            INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta) VALUES('e','E',1,'ana','Ana','docente','A','general',1024,1,1,1);"
        ))?;
        drop(bd);
        let dir = t.path().to_owned();
        Ok(Self {
            t: Some(t),
            ..Self::abrir(&dir, responde)?
        })
    }
    /// El portal que arranca sobre los datos y el almacén que haya en esa carpeta.
    fn abrir(dir: &std::path::Path, responde: Value) -> Result<Self, Error> {
        let pozo = dir.join("pozo");
        let p = PortalSolo::abrir(&dir.join("datos/portal.db"), || Ok(None))?;
        let x = Identidad::nuevo(&pozo.to_string_lossy(), "u", DISCO, responde)?;
        let real = Real::nuevo(x.kvm.clone())?;
        p.estado()?.motor = Central::Real(Box::new(real));
        x.apuntado();
        Ok(Self {
            p: Arc::new(p),
            x,
            dir: dir.to_owned(),
            t: None,
        })
    }
    /// La limpieza de siempre vacía la cola.
    fn limpiar(&self) -> Result<(), Error> {
        equipo::apagado::limpiar(&mut *self.p.estado()?)?;
        let r = self.p.real()?;
        for carril in crate::solo::colas::Carril::TODOS {
            while let Some(o) = r.cola.sacar(carril) {
                self.p.cumplir(&o.obra, |_, _| {})?;
                r.cola.hecha(&o.obra);
                r.soltar(o.obra.de());
            }
        }
        Ok(())
    }
    fn ruta(&self, n: &str) -> PathBuf {
        self.dir.join("pozo").join(n)
    }
    /// Un puerto de una red de prácticas, que se suelta al parar.
    fn enchufar(&self) -> Result<(), Error> {
        self.sql("INSERT INTO enchufes VALUES(20001,'e',1,'52:54:00:00:00:01')")
    }
    /// Lo que haría la petición, hasta confirmarla.
    fn pedir(
        &self,
        hacer: fn(&mut Contexto<'_>) -> Result<Cambio, Error>,
    ) -> Result<StatusCode, Error> {
        let mut e = self.p.estado()?;
        let Estado {
            bd,
            motor,
            equipos,
            aula,
            ..
        } = &mut *e;
        let mut copia = motor.clone();
        let r = bd.a_la_vez(|bd| {
            hacer(&mut Contexto {
                bd,
                persona: &Persona {
                    id: 1,
                    categoria: "general".into(),
                    rol: Rol::Docente,
                },
                datos: &json!({"escritorio":"e","nombre":"Con GIMP"}),
                uri: &"/api/discos/e/publicar".parse()?,
                camino: &["discos", "e", "publicar"],
                ahora: 2.,
                huella: "",
                ip: "127.0.0.1".parse()?,
                seguro: false,
                ficha_https: None,
                fallo_correo: 0.,
                motor: &mut copia,
                equipos,
                aula,
                temporales: &[],
                moviendo: &[],
            })
        })?;
        *motor = copia;
        Ok(r.respuesta.status())
    }
    fn guardar(&self) -> Result<StatusCode, Error> {
        self.pedir(alta_plantilla::guardar)
    }
    fn publicar(&self) -> Result<StatusCode, Error> {
        self.pedir(plantillas::publicar)
    }
    fn uno<T: rusqlite::types::FromSql>(&self, sql: &str) -> Result<T, Error> {
        Ok(self
            .p
            .estado()?
            .bd
            .0
            .query_row(&format!("SELECT {sql}"), [], |f| f.get(0))?)
    }
    fn sql(&self, sql: &str) -> Result<(), Error> {
        Ok(self.p.estado()?.bd.0.execute_batch(sql)?)
    }
    /// Lanza la faena pendiente y espera a que termine.
    fn faena(&self) -> Result<(String, String), Error> {
        self.p.empezar_faenas(
            &Arc::default(),
            &Arc::default(),
            &Arc::<Mutex<usize>>::default(),
        )?;
        let inicio = Instant::now();
        while self.uno::<String>("estado FROM escritorios")? == "guardando"
            || self.p.real()?.ocupado("u")
        {
            assert!(inicio.elapsed() < Duration::from_secs(30), "no termina");
            thread::sleep(Duration::from_millis(20));
        }
        Ok((
            self.uno("estado FROM escritorios")?,
            self.uno("aviso FROM escritorios")?,
        ))
    }
    /// La copia no depende de nadie y dice lo mismo. Las variables, byte a byte.
    fn copiado(&self, volumen: &str, nvram: &str) -> Result<(), Error> {
        let (nuevo, viejo) = (self.ruta(volumen), self.ruta(DISCO));
        let (nuevo, viejo) = (nuevo.to_string_lossy(), viejo.to_string_lossy());
        imagen(&["compare", &nuevo, &viejo])?;
        let info: Value = serde_json::from_str(&imagen(&["info", "--output=json", &nuevo])?)?;
        assert!(info.get("backing-filename").is_none(), "{info}");
        assert_eq!(std::fs::read(self.ruta(nvram))?, [7; 9000]);
        Ok(())
    }
    /// Todo lo que haya en el almacén y no sea de nadie está en la cola de borrado.
    fn sin_restos(&self) -> Result<(), Error> {
        let sql = format!(
            "SELECT volumen FROM ({} UNION ALL SELECT volumen FROM sobrantes)",
            motor::REFERENCIAS
        );
        let e = self.p.estado()?;
        let nombrados =
            e.bd.0
                .prepare(&sql)?
                .query_map([], |f| f.get(0))?
                .collect::<rusqlite::Result<BTreeSet<String>>>()?;
        for f in std::fs::read_dir(self.ruta(""))? {
            let n = f?.file_name().to_string_lossy().into_owned();
            assert!(nombrados.contains(&n), "{n} se ha quedado suelto");
        }
        Ok(())
    }
    fn igual_que_antes(&self) -> Result<(), Error> {
        assert_eq!(
            self.uno::<i64>("count(*) FROM plantillas WHERE nombre='Con GIMP'")?,
            0
        );
        assert_eq!(
            self.uno::<String>("volumen||version||estado FROM plantillas WHERE id='base'")?,
            "vdi-base1lista"
        );
        assert_eq!(self.uno::<String>("volumen FROM escritorios")?, DISCO);
        assert_eq!(self.uno::<i64>("count(*) FROM usos WHERE abierto=1")?, 0);
        self.sin_restos()
    }
}

#[test]
fn guarda_una_plantilla() -> Result<(), Error> {
    let x = Prueba::nueva(limpia())?;
    assert_eq!(x.guardar()?, StatusCode::ACCEPTED);
    // Aceptado y sin tocar nada: falta la faena.
    assert_eq!(x.uno::<String>("estado FROM escritorios")?, "guardando");
    assert_eq!(
        x.uno::<String>("estado FROM plantillas WHERE nombre='Con GIMP'")?,
        "guardando"
    );
    assert_eq!(x.x.apuntado(), (vec![], vec![]));
    assert_eq!(x.guardar()?, StatusCode::CONFLICT);
    assert_eq!(x.publicar()?, StatusCode::CONFLICT);
    assert_eq!(x.faena()?, ("apagado".into(), String::new()));
    let (ordenes, _) = x.x.apuntado();
    // El guion llega por la entrada, no en la orden.
    let limpia = ordenes[0].split_once('\n');
    assert!(
        limpia.is_some_and(|(o, e)| !o.contains("machine-id") && e.contains("machine-id"))
            && ordenes.len() == 3,
        "{ordenes:?}"
    );
    assert!(ordenes[2].starts_with(r#"["apagar""#), "{ordenes:?}");
    let de = |k: &str| {
        x.uno::<String>(&format!(
            "{k} FROM plantillas WHERE nombre='Con GIMP' AND estado='lista' AND version=1"
        ))
    };
    x.copiado(&de("volumen")?, &de("nvram")?)?;
    let equipo: Value = serde_json::from_str(&de("equipo")?)?;
    assert_eq!(
        (&equipo["firmware"], &equipo["so"]),
        (&json!("uefi"), &json!(""))
    );
    assert_eq!(x.uno::<i64>("count(*) FROM sobrantes")?, 0);
    assert_eq!(x.uno::<i64>("count(*) FROM usos WHERE abierto=1")?, 0);
    assert_eq!(x.uno::<Option<f64>>("encendido FROM escritorios")?, None);
    x.sin_restos()
}

#[test]
fn al_verse_apagado_tras_guardar_la_plantilla_ya_no_esta_cogido() -> Result<(), Error> {
    let x = Prueba::nueva(limpia())?;
    assert_eq!(x.guardar()?, StatusCode::ACCEPTED);
    // Justo cuando acaba de publicarse cómo queda: lo que mira «Iniciar».
    let (avisa, avisado) = std::sync::mpsc::channel();
    let p = x.p.clone();
    *x.p.real()?.cola.pausa.lock().expect("pausa") = Some(Box::new(move || {
        let cogido = p.real().map(|r| r.ocupado("u"));
        let _ = avisa.send(cogido.ok());
    }));
    assert_eq!(x.faena()?.0, "apagado");
    assert_eq!(avisado.recv_timeout(Duration::from_secs(10))?, Some(false));
    Ok(())
}

#[test]
fn publica_una_version() -> Result<(), Error> {
    let x = Prueba::nueva(json!([]))?;
    // Con el sistema declarado no se le pide nada al agente, como en Python.
    x.sql("UPDATE escritorios SET so='linux'; UPDATE plantillas SET nvram='vdi-vieja-vars.fd' WHERE id='base'")?;
    std::fs::write(x.ruta("vdi-vieja-vars.fd"), "x")?;
    assert_eq!(x.publicar()?, StatusCode::ACCEPTED);
    assert_eq!(
        x.uno::<String>("volumen FROM plantillas WHERE id='base'")?,
        "vdi-base"
    );
    assert_eq!(x.faena()?, ("apagado".into(), String::new()));
    let (ordenes, _) = x.x.apuntado();
    assert!(
        ordenes.len() == 1 && ordenes[0].starts_with(r#"["apagar""#),
        "{ordenes:?}"
    );
    let de = |k: &str| {
        x.uno::<String>(&format!(
            "{k} FROM plantillas WHERE id='base' AND version=2"
        ))
    };
    x.copiado(&de("volumen")?, &de("nvram")?)?;
    // Lo de antes espera en la cola: el escritorio sigue encima de la versión anterior.
    assert_eq!(
        x.uno::<String>("group_concat(volumen) FROM (SELECT volumen FROM sobrantes ORDER BY 1)")?,
        "vdi-base,vdi-vieja-vars.fd"
    );
    assert_eq!(x.uno::<Option<f64>>("tocado FROM escritorios")?, None);
    x.sin_restos()
}

#[test]
fn sin_agente_no_se_copia() -> Result<(), Error> {
    for pedir in [Prueba::guardar, Prueba::publicar] {
        let x = Prueba::nueva(json!([{"mal":[86,"sin agente"]}]))?;
        x.enchufar()?;
        assert_eq!(pedir(&x)?, StatusCode::ACCEPTED);
        assert_eq!(x.faena()?, ("error".into(), FALLO.into()));
        let (ordenes, discos) = x.x.apuntado();
        assert!(
            ordenes.len() == 1 && discos.is_empty(),
            "{ordenes:?} {discos:?}"
        );
        assert_eq!(x.uno::<i64>("count(*) FROM enchufes")?, 1);
        // Sigue en marcha: la vigilancia lo devuelve a su sitio sin perder el porqué.
        x.p.conciliar(&mut BTreeMap::new(), false)?;
        assert_eq!(
            x.uno::<String>("estado||aviso FROM escritorios")?,
            format!("arrancando{FALLO}")
        );
        x.sql("UPDATE usos SET abierto=0")?;
        x.igual_que_antes()?;
    }
    Ok(())
}

#[test]
fn si_no_para_no_se_copia() -> Result<(), Error> {
    for (pedir, fin) in [
        (
            Prueba::guardar as fn(&Prueba) -> _,
            "La plantilla no se ha guardado.",
        ),
        (Prueba::publicar, "La versión no se ha publicado."),
    ] {
        let x = Prueba::nueva(limpia())?;
        x.x.sorda();
        assert_eq!(pedir(&x)?, StatusCode::ACCEPTED);
        let que = x.p.real()?.encargos["e"].que.clone();
        let Que::Plantilla(g) = &que else {
            return Err("Falta el encargo.".into());
        };
        let e =
            x.p.guardar_plantilla("e", g, Duration::ZERO, |_| {})
                .unwrap_err();
        x.p.faena_fallida("e", "u", "guardando", &que, &e.to_string(), &mut None)?;
        assert_eq!(
            x.uno::<String>("estado||aviso FROM escritorios")?,
            format!("errorEl escritorio no se ha apagado a tiempo. {fin}")
        );
        assert!(x.x.apuntado().1.is_empty());
        x.igual_que_antes()?;
    }
    Ok(())
}

/// El disco ya está copiado y fallan las variables o SQLite: no cambia nada y lo copiado se borra.
#[test]
fn un_fallo_al_final_no_deja_restos() -> Result<(), Error> {
    for (pedir, base) in [
        (Prueba::guardar as fn(&Prueba) -> _, false),
        (Prueba::guardar, true),
        (Prueba::publicar, false),
        (Prueba::publicar, true),
    ] {
        let x = Prueba::nueva(limpia())?;
        x.enchufar()?;
        assert_eq!(pedir(&x)?, StatusCode::ACCEPTED);
        if base {
            // El portal no deja cambiar el esquema: solo aquí se le quita el guardián.
            let mut e = x.p.estado()?;
            e.bd.0
                .authorizer(None::<fn(AuthContext<'_>) -> Authorization>)?;
            e.bd.0.execute_batch("CREATE TRIGGER rechazo BEFORE UPDATE ON plantillas BEGIN SELECT RAISE(ABORT,'fallo secreto'); END")?;
        } else {
            x.x.fallar_discos(json!({"corte_subida":0}));
        }
        assert_eq!(x.faena()?, ("error".into(), FALLO.into()));
        x.x.fallar_discos(json!({}));
        let creados =
            x.x.apuntado()
                .1
                .iter()
                .filter(|d| d.starts_with("crear"))
                .count();
        assert_eq!(creados, 2, "disco y variables");
        assert_eq!(x.uno::<i64>("count(*) FROM enchufes")?, 0);
        x.igual_que_antes()?;
        x.limpiar()?;
        let r = x.p.real()?;
        assert_eq!(x.uno::<i64>("count(*) FROM sobrantes")?, 0);
        assert_eq!(std::fs::read_dir(x.ruta(""))?.count(), 3);
        assert!(!r.vista.vivos.contains("u"));
    }
    Ok(())
}

/// El proceso que se muere. Solo hace algo cuando lo llama la prueba de abajo.
#[test]
fn guardado_que_se_corta() -> Result<(), Error> {
    let Some(dir) = std::env::var_os("PUPITRE_CARPETA_CORTADA") else {
        return Ok(());
    };
    let x = Prueba::abrir(std::path::Path::new(&dir), limpia())?;
    if std::env::var_os("PUPITRE_PUBLICA").is_some() {
        x.publicar()?;
    } else {
        x.guardar()?;
    }
    if std::env::var("PUPITRE_CORTE").is_ok_and(|p| p == "plantilla-pedida") {
        std::process::abort();
    }
    x.faena()?;
    Ok(())
}

/// Matar el portal en cada paso: vuelve a arrancar, la versión es la de antes o la nueva entera, no quedan restos y el escritorio lo dice.
#[test]
fn matar_el_portal_guardando_o_publicando() -> Result<(), Error> {
    use std::os::unix::process::ExitStatusExt;
    for publica in [false, true] {
        for paso in [
            "plantilla-pedida",
            "plantilla-identidad",
            "plantilla-parado",
            "plantilla-disco",
            "plantilla-vars",
            "plantilla-apuntada",
        ] {
            let de = format!("{paso}, publica: {publica}");
            let mut antes = Prueba::nueva(limpia())?;
            let dir = antes.t.take().ok_or("Sin carpeta.")?;
            drop(antes);
            let mut hijo = Command::new(std::env::current_exe()?);
            hijo.args(["guardado_que_se_corta", "--test-threads=1"])
                .env("PUPITRE_CARPETA_CORTADA", dir.path())
                .env("PUPITRE_CORTE", paso);
            if publica {
                hijo.env("PUPITRE_PUBLICA", "1");
            }
            assert_eq!(
                hijo.output()?.status.signal(),
                Some(6),
                "{de}: no se ha cortado"
            );

            let x = Prueba::abrir(dir.path(), json!([]))?;
            if !["plantilla-pedida", "plantilla-identidad"].contains(&paso) {
                x.x.kvm.clone().forzar("u")?;
            }
            x.limpiar()?;
            let entera = paso == "plantilla-apuntada";
            let (estado, aviso): (String, String) = (
                x.uno("estado FROM escritorios")?,
                x.uno("aviso FROM escritorios")?,
            );
            assert!(
                ["listo", "apagado"].contains(&estado.as_str()),
                "{de}: {estado}"
            );
            assert_eq!(
                aviso,
                if entera { "" } else { plantillas::INTERRUMPIDO },
                "{de}"
            );
            let nuevas = x.uno::<i64>("count(*) FROM plantillas WHERE nombre='Con GIMP'")?;
            assert_eq!(nuevas, i64::from(entera && !publica), "{de}");
            let base =
                x.uno::<String>("volumen||' '||version||estado FROM plantillas WHERE id='base'")?;
            if entera {
                let de_quien = if publica {
                    "id='base' AND version=2"
                } else {
                    "nombre='Con GIMP' AND estado='lista'"
                };
                let campo =
                    |k: &str| x.uno::<String>(&format!("{k} FROM plantillas WHERE {de_quien}"));
                x.copiado(&campo("volumen")?, &campo("nvram")?)?;
            }
            if !(entera && publica) {
                assert_eq!(base, "vdi-base 1lista", "{de}");
            }
            x.sin_restos().map_err(|e| format!("{de}: {e}"))?;
        }
    }
    Ok(())
}

#[test]
fn si_quitan_la_plantilla_no_se_publica() -> Result<(), Error> {
    let x = Prueba::nueva(limpia())?;
    assert_eq!(x.publicar()?, StatusCode::ACCEPTED);
    x.sql("UPDATE plantillas SET estado='papelera' WHERE id='base'")?;
    assert_eq!(x.faena()?, ("error".into(), plantillas::ELIMINADA.into()));
    assert_eq!(x.x.apuntado(), (vec![], vec![]));
    x.sql("UPDATE plantillas SET estado='lista' WHERE id='base'")?;
    x.igual_que_antes()
}

/// Su guion no está: se dice al momento, sin tocar la máquina ni el almacén.
#[test]
fn windows_todavia_no() -> Result<(), Error> {
    let x = Prueba::nueva(limpia())?;
    x.sql("UPDATE escritorios SET so='win11',windows='preparado'")?;
    for r in [x.guardar()?, x.publicar()?] {
        assert_eq!(r, StatusCode::CONFLICT);
    }
    // Ni aunque llegue a la cola.
    let g = plantillas::Guardado::nuevo(&x.p.estado()?.motor, "base", false, true);
    let e =
        x.p.guardar_plantilla("e", &g, Duration::ZERO, |_| {})
            .unwrap_err();
    assert_eq!(e.to_string(), central::SIN_WINDOWS);
    assert_eq!(x.uno::<String>("estado||aviso FROM escritorios")?, "listo");
    assert_eq!(x.x.apuntado(), (vec![], vec![]));
    x.sql("UPDATE usos SET abierto=0")?;
    x.igual_que_antes()
}

/// Limpiar la identidad no tiene vuelta atrás: lo que se rechaza antes no llega a tocar la máquina.
#[test]
fn un_rechazo_no_toca_la_maquina() -> Result<(), Error> {
    for pedir in [Prueba::guardar, Prueba::publicar] {
        // Al pedirlo
        for sql in [
            "",
            "UPDATE escritorios SET estado='apagado'",
            "UPDATE escritorios SET estado='copiando'",
        ] {
            let x = Prueba::nueva(limpia())?;
            x.sql(sql)?;
            if sql.is_empty() {
                let mut e = x.p.estado()?;
                let r = e.motor.real_mut().ok_or("El motor es simulado.")?;
                let v = Arc::make_mut(&mut r.vista);
                // Sin almacenes de más, el de los escritorios es el principal.
                (v.espacio, v.principal) = ((100 << 30, 1 << 30), (100 << 30, 1 << 30));
            }
            // Disco lleno, como en Python: guardar no crea nada (507) y publicar no se puede (409).
            let guarda = std::ptr::fn_addr_eq(pedir, Prueba::guardar as fn(&Prueba) -> _);
            let no = if sql.is_empty() && guarda {
                StatusCode::INSUFFICIENT_STORAGE
            } else {
                StatusCode::CONFLICT
            };
            assert_eq!(pedir(&x)?, no, "{sql}");
            assert_eq!(x.x.apuntado(), (vec![], vec![]));
        }
        // Con una orden aún por salir
        let x = Prueba::nueva(limpia())?;
        let reserva = Reserva::nueva(&x.p.real()?, "u");
        assert_eq!(pedir(&x)?, StatusCode::CONFLICT);
        drop(reserva);
        // Entre pedirlo y hacerlo
        for (sitio, aviso) in [(true, espacio::NO_QUEDA), (false, FALLO)] {
            let x = Prueba::nueva(limpia())?;
            assert_eq!(pedir(&x)?, StatusCode::ACCEPTED);
            if sitio {
                x.x.fallar_discos(json!({"sin_sitio":1}));
            } else {
                std::fs::remove_file(x.ruta(VARS))?;
            }
            assert_eq!(x.faena()?, ("error".into(), aviso.into()));
            assert_eq!(x.x.apuntado(), (vec![], vec![]));
            assert!(x.p.real()?.kvm.en_marcha()?.contains("u"));
            x.igual_que_antes()?;
        }
    }
    Ok(())
}

/// Los mismos pasos, en el mismo orden y para los mismos sistemas que `vdi/servicio.py`.
#[test]
fn limpia_cuando_python() -> Result<(), Error> {
    let r = Command::new("python3")
        .args(["-B", "tests/identidad_plantilla.py"])
        .output()?;
    assert!(r.status.success(), "{}", String::from_utf8_lossy(&r.stderr));
    let python: Value = serde_json::from_slice(&r.stdout)?;
    for (que, pedir) in [
        ("guardar", Prueba::guardar as fn(&Prueba) -> _),
        ("publicar", Prueba::publicar),
    ] {
        for so in ["", "linux", "otro"] {
            let x = Prueba::nueva(limpia())?;
            x.sql(&format!(
                "UPDATE escritorios SET so='{so}',nvram='',firmware='bios'"
            ))?;
            assert_eq!(pedir(&x)?, StatusCode::ACCEPTED);
            assert_eq!(x.faena()?.0, "apagado");
            let (ordenes, discos) = x.x.apuntado();
            let mut hecho = vec![];
            for o in &ordenes {
                if o.contains("machine-id") {
                    hecho.push("limpiar");
                } else if o.starts_with(r#"["apagar""#) {
                    hecho.push("apagar");
                }
            }
            hecho.extend(discos.iter().map(|_| "copiar"));
            assert_eq!(json!(hecho), python[que][so], "{que} {so}");
        }
    }
    Ok(())
}

/// Lo que se ve parado sin haberlo pedido nadie, y lo pedido, que pasa por «apagando».
#[test]
fn dice_por_que_se_paro() -> Result<(), Error> {
    // El detalle del aviso de libvirt: 0 apagado desde dentro, 1 cortado, 5 fallo.
    for (pedido, detalle, motivo) in [
        (false, 0, "dentro"),
        (false, 1, ""),
        (false, 5, "caida"),
        (true, 0, "persona"),
    ] {
        let x = Prueba::nueva(json!([]))?;
        if pedido {
            // Como lo deja `ordenar`; la orden entera se prueba en `motor_solo.py`.
            paradas::pedir(&x.p.estado()?.bd.0, "e", "persona", Some(1), "")?;
            x.sql("UPDATE escritorios SET estado='apagando' WHERE id='e'")?;
        }
        x.x.kvm.clone().forzar("u")?;
        x.x.se_paro("u", detalle);
        x.p.conciliar(&mut Default::default(), true)?;
        assert_eq!(x.uno::<String>("estado FROM escritorios")?, "apagado");
        let visto = x.uno::<String>("motivo FROM paradas WHERE cuando>0")?;
        assert_eq!(visto, motivo);
    }
    Ok(())
}
