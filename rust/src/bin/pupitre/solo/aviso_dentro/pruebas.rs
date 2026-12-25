use super::*;
use std::{
    io::{BufRead, BufReader, Write},
    os::unix::{fs::PermissionsExt, net::UnixListener},
    sync::mpsc,
};

fn previsto(fin: f64) -> Previsto {
    Previsto {
        id: "e".into(),
        uuid: "u".into(),
        windows: false,
        alumno: true,
        encendido: Some(1.),
        fin,
        por: "horario",
        boton: None,
    }
}
/// Si en ese momento sale aviso, y se da por dado.
fn toca(d: &mut Dados, x: Previsto, ahora: f64) -> bool {
    let l = [x];
    let res = !d.pendientes(&l, ahora).is_empty();
    if res {
        d.dado(&l[0], ahora);
    }
    res
}

#[test]
fn cada_aviso_una_vez_y_otra_si_se_aplaza() {
    let mut d = Dados::default();
    assert!(!toca(&mut d, previsto(2000.), 1000.), "aún es pronto");
    assert!(toca(&mut d, previsto(2000.), 1400.));
    assert!(!toca(&mut d, previsto(2000.), 1405.));
    assert!(d.pendientes(&[], 1500.).is_empty());
    assert!(!toca(&mut d, previsto(2000.), 1505.), "faltó un momento");
    assert!(toca(&mut d, previsto(2000.), 1880.));
    assert!(!toca(&mut d, previsto(2000.), 1990.));
    assert!(!toca(&mut d, previsto(2000.), 2000.), "ya no hay tiempo");
    // Aplazada: se vuelve a avisar.
    assert!(toca(&mut d, previsto(3800.), 3300.));
    // Reiniciado: lo dicho era de la vez anterior.
    let otra = Previsto {
        encendido: Some(2.),
        ..previsto(3800.)
    };
    assert!(toca(&mut d, otra, 3310.));
    // Visto por primera vez al final, sale uno solo.
    let mut d = Dados::default();
    assert!(toca(&mut d, previsto(2000.), 1950.));
    assert!(!toca(&mut d, previsto(2000.), 1960.));
    // El que antes se para va delante.
    let l = [
        previsto(2000.),
        Previsto {
            id: "f".into(),
            ..previsto(1800.)
        },
    ];
    assert_eq!(Dados::default().pendientes(&l, 1700.)[0].id, "f");
}

#[test]
fn que_dice_a_cada_cual() {
    let x = Previsto {
        por: "tiempo",
        ..previsto(1000.)
    };
    let (titulo, texto) = mensaje(&x, 880.);
    assert!(titulo.starts_with("El escritorio se apagará en 2 minutos, a las "));
    assert!(texto.contains("pídelo a tu docente"));
    let boton = Some("Dar 30 minutos más".to_owned());
    let (titulo, texto) = mensaje(
        &Previsto {
            alumno: false,
            boton,
            ..x
        },
        950.,
    );
    assert!(titulo.contains("en 1 minuto, "));
    assert!(texto.contains("Dar 30 minutos más"));
}

#[test]
fn quien_entra_en_la_lista() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = equipo::portal_de_prueba(
        t.path(),
        "UPDATE escritorios SET estado='listo',encendido=1000,so='win11';
        INSERT INTO recursos VALUES('r','GPU','',1,1,1,1);
        INSERT INTO usa VALUES('e','r',1500);",
    )?;
    let e = p.estado()?;
    let l = previstos(&e, 1000.)?;
    assert_eq!(l.len(), 1);
    assert_eq!((l[0].fin, l[0].por, l[0].windows), (1500., "reserva", true));
    // Parado no hay a quién decírselo, y en un examen no se avisa.
    e.bd.0
        .execute("UPDATE escritorios SET estado='apagado'", [])?;
    assert!(previstos(&e, 1000.)?.is_empty());
    e.bd.0.execute_batch(
        "UPDATE escritorios SET estado='listo';
        INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado)
        VALUES('q','Final',1,'A','grupo','general/A','A',1,60,'{}','{}','curso',1);
        INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','e',1,'E',9e9,'dentro');",
    )?;
    assert!(previstos(&e, 1000.)?.is_empty());
    Ok(())
}

/// Un agente que dice que todo va bien y cuenta lo que le mandan ejecutar.
fn agente(ruta: PathBuf) -> std::io::Result<mpsc::Receiver<Value>> {
    let escucha = UnixListener::bind(ruta)?;
    let (manda, recibe) = mpsc::channel();
    std::thread::spawn(move || {
        for s in escucha.incoming().flatten() {
            let Ok(mut sale) = s.try_clone() else { break };
            for l in BufReader::new(s).lines().map_while(Result::ok) {
                let v: Value = serde_json::from_str(&l).unwrap_or_default();
                let r = match v["execute"].as_str() {
                    Some("guest-sync") => v["arguments"]["id"].clone(),
                    Some("guest-exec") => {
                        let _ = manda.send(v["arguments"].clone());
                        json!({"pid":1})
                    }
                    _ => json!({"exited":true,"exitcode":0}),
                };
                if writeln!(sale, "{}", json!({"return":r})).is_err() {
                    break;
                }
            }
        }
    });
    Ok(recibe)
}

#[test]
fn el_texto_viaja_como_dato() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let ruta = t.path().join("a");
    let mandado = agente(ruta.clone())?;
    let malo = "$(touch /tmp/no) 'x'";
    assert!(enviar(invitado::enchufe(ruta.clone()), false, "T", malo).is_ok());
    let v = mandado.recv()?;
    assert_eq!(v["path"], json!("/bin/sh"));
    assert_eq!(v["arg"], json!(["-c", pupitre::guiones::LEE, "sh"]));
    let entra = v["input-data"].as_str().and_then(invitado::de_base64);
    let datos = ["T", malo];
    let esperado = pupitre::guiones::por_la_entrada(LINUX, &datos);
    assert_eq!(entra, Some(esperado.into_bytes()));
    assert!(enviar(invitado::enchufe(ruta), true, "T", malo).is_ok());
    let v = mandado.recv()?;
    assert_eq!(v["path"], json!(invitado::CONSOLA));
    assert!(!v["arg"].to_string().contains("touch"));
    let entra = v["input-data"].as_str().and_then(invitado::de_base64);
    let entra: Vec<String> = serde_json::from_slice(&entra.unwrap_or_default())?;
    assert_eq!(entra, [WINDOWS.to_owned(), format!("T. {malo}")]);
    // Sin agente, falla y ya está.
    let nadie = invitado::enchufe(t.path().join("nadie"));
    assert!(enviar(nadie, false, "T", "x").is_err());
    Ok(())
}

/// El guion de Linux, con las órdenes del invitado fingidas.
#[test]
fn a_la_sesion_grafica_o_a_los_terminales() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let d = t.path();
    std::fs::create_dir_all(d.join("run/1000"))?;
    std::fs::File::create(d.join("run/1000/bus"))?;
    for (nombre, hace) in [
        ("id", "echo ana"),
        ("timeout", "shift; exec \"$@\""),
        (
            "runuser",
            "echo \"$2\" >>\"$D/quien\"; shift 3; exec \"$@\"",
        ),
        (
            "notify-send",
            "[ -e \"$D/mudo\" ] && exit 1; printf '%s\\n' \"$@\" >>\"$D/nota\"",
        ),
        ("wall", "cat >>\"$D/muro\""),
    ] {
        let r = d.join(nombre);
        std::fs::write(&r, format!("#!/bin/sh\n{hace}\n"))?;
        std::fs::set_permissions(r, std::fs::Permissions::from_mode(0o755))?;
    }
    let guion = LINUX.replace("/run/user", &format!("{}/run", d.display()));
    let correr = |texto: &str| {
        std::process::Command::new("/bin/sh")
            .args(["-c", &guion, "sh", "Titulo", texto])
            .env("PATH", format!("{}:/usr/bin:/bin", d.display()))
            .env("D", d)
            .current_dir(d)
            .status()
    };
    let malo = "-x $(touch mal) `touch mal`";
    assert!(correr(malo)?.success());
    assert_eq!(std::fs::read_to_string(d.join("quien"))?, "ana\n");
    assert!(std::fs::read_to_string(d.join("nota"))?.contains(&format!("Titulo\n{malo}\n")));
    assert!(!d.join("muro").exists() && !d.join("mal").exists());
    std::fs::File::create(d.join("mudo"))?;
    assert!(correr(malo)?.success());
    assert_eq!(
        std::fs::read_to_string(d.join("muro"))?,
        format!("Titulo\n{malo}\n")
    );
    assert!(!d.join("mal").exists());
    Ok(())
}

#[test]
fn la_grafica_de_otro_no_se_cuenta_como_una_clase_que_necesita_sitio() {
    let x = Previsto {
        por: "grafica",
        ..previsto(2000.)
    };
    assert_eq!(
        mensaje(&x, 1400.).1,
        "Otra persona tiene reservada la gráfica. Guarda tu trabajo."
    );
}
