use super::*;

fn aviso_de(e: &Estado) -> Result<Option<(f64, bool)>, Error> {
    e.equipos.aviso(&e.bd.0, "e")
}
fn datos(e: &Estado) -> Result<(String, String), Error> {
    Ok(e.bd.0.query_row(
        "SELECT estado,aviso FROM escritorios WHERE id='e'",
        [],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?)
}

#[test]
fn avisa_y_para() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(
        t.path(),
        "UPDATE escritorios SET estado='listo',encendido=1000,apagar_tras=10;
        INSERT INTO apagados VALUES('general',30,0);",
    )?;
    let mut e = p.estado()?;
    let e = &mut *e;
    e.equipos.inicio = 1000.;
    assert!(!apagados(e, 1299.)?);
    assert_eq!(aviso_de(e)?, None);
    // Faltan cuatro minutos, pero el aviso siempre es de cinco.
    apagados(e, 1360.)?;
    assert_eq!(aviso_de(e)?, Some((1660., true)));
    assert_eq!(e.equipos.previstos(&e.bd.0)?, [("e".into(), 1660., true)]);
    assert!(!apagados(e, 1659.)?);
    // Al dar más tiempo deja de avisar.
    e.bd.0.execute("UPDATE escritorios SET prorroga=3460", [])?;
    apagados(e, 1659.)?;
    assert_eq!(aviso_de(e)?, None);
    apagados(e, 3200.)?;
    assert_eq!(aviso_de(e)?, Some((3500., true)));
    // Si alguien lo reinicia, el aviso era de antes.
    e.bd.0
        .execute("UPDATE escritorios SET encendido=3300,prorroga=0", [])?;
    assert_eq!(aviso_de(e)?, None);
    apagados(e, 3500.)?;
    assert_eq!(datos(e)?.0, "listo");
    apagados(e, 3700.)?;
    assert!(apagados(e, 4000.)?);
    assert_eq!(
        datos(e)?,
        (
            "apagado".into(),
            "Se ha parado solo: llevaba encendido el tiempo máximo.".into()
        )
    );
    assert_eq!(aviso_de(e)?, None);
    let nota: (String, String) = e.bd.0.query_row(
        "SELECT quien,que FROM registro ORDER BY rowid DESC LIMIT 1",
        [],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?;
    assert_eq!(
        nota,
        ("portal".into(), "Para «E» de ana: tiempo máximo".into())
    );
    Ok(())
}

#[test]
fn sin_uso_y_en_examen() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(
        t.path(),
        "UPDATE escritorios SET estado='listo',encendido=1000,visto=1200;
        INSERT INTO apagados VALUES('general',0,10);
        INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado)
        VALUES('q','Final',1,'A','grupo','general/A','A',1,60,'{}','{}','curso',1);
        INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('q','e',1,'E',9e9,'dentro');
        CREATE TRIGGER rechazo BEFORE INSERT ON registro WHEN (SELECT detalle FROM escritorios)='falla' BEGIN SELECT RAISE(ABORT,'fallo'); END;",
    )?;
    let mut e = p.estado()?;
    let e = &mut *e;
    e.equipos.inicio = 0.;
    // En un examen no se para, y el rato sin uso empieza a contar al acabar.
    for ahora in [1500., 5000.] {
        assert!(!apagados(e, ahora)?);
        assert_eq!(aviso_de(e)?, None);
    }
    e.bd.0
        .execute("UPDATE examen_puestos SET fase='hecho'", [])?;
    apagados(e, 5200.)?;
    assert_eq!(aviso_de(e)?, None);
    apagados(e, 5300.)?;
    assert_eq!(aviso_de(e)?, Some((5600., false)));
    // Un servidor no se para nunca.
    e.bd.0.execute("UPDATE escritorios SET servidor=1", [])?;
    assert!(!apagados(e, 9000.)?);
    assert_eq!(aviso_de(e)?, None);
    e.bd.0.execute("UPDATE escritorios SET servidor=0", [])?;
    // Si no se puede anotar, sigue encendido.
    apagados(e, 9000.)?;
    e.bd.0
        .execute("UPDATE escritorios SET detalle='falla'", [])?;
    assert!(apagados(e, 9300.).is_err());
    assert_eq!(datos(e)?.0, "listo");
    assert!(e.motor.en_marcha()?.contains("u"));
    e.bd.0.execute("UPDATE escritorios SET detalle=''", [])?;
    assert!(apagados(e, 9300.)?);
    assert_eq!(
        datos(e)?.1,
        "Se ha parado solo porque nadie lo estaba usando."
    );
    assert!(e.motor.en_marcha()?.is_empty());
    Ok(())
}

#[test]
fn arrancan_con_el_portal() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(
        t.path(),
        "UPDATE escritorios SET servidor=1;
        INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,servidor)
        VALUES('f','F',1,'base','w','falta',1024,1,'aislada','apagado',0,1);",
    )?;
    let mut e = p.estado()?;
    let e = &mut *e;
    let ahora = e.equipos.inicio;
    e.motor = Central::Simulado(Simulado::nuevo(["base".into(), "antes".into()])); // el disco de «f» no está
    servidores(e, ahora + 1.)?;
    assert_eq!(datos(e)?.0, "apagado");
    servidores(e, ahora + 3.)?;
    assert!(matches!(datos(e)?.0.as_str(), "listo" | "arrancando"));
    let f = |e: &Estado| -> Result<(String, String), Error> {
        Ok(e.bd.0.query_row(
            "SELECT estado,aviso FROM escritorios WHERE id='f'",
            [],
            |f| Ok((f.get(0)?, f.get(1)?)),
        )?)
    };
    assert_ne!(f(e)?.0, "listo");
    assert!(e.equipos.caidos.contains_key("f"));
    // Se insiste cada tres segundos y, después de cien veces, cada minuto.
    if let Some(c) = e.equipos.caidos.get_mut("f") {
        c.intentos = 100;
    }
    servidores(e, ahora + 10.)?;
    assert_eq!(e.equipos.caidos["f"].siguiente, ahora + 70.);
    // Si alguien lo ha iniciado y parado, ya no se toca.
    e.bd.0.execute(
        "UPDATE escritorios SET encendido=5,estado='apagado',aviso='' WHERE id='f'",
        [],
    )?;
    servidores(e, ahora + 80.)?;
    assert!(e.equipos.caidos.is_empty());
    assert_eq!(f(e)?, ("apagado".into(), String::new()));
    Ok(())
}

#[test]
fn limpieza_de_restos() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(
        t.path(),
        "INSERT INTO sobrantes VALUES('vdi-suelto'),('vdi-usado'),('vdi-copia');
        INSERT INTO tpm_sobrantes VALUES('u1');
        UPDATE escritorios SET disco2='vdi-usado';
        INSERT INTO plantillas(id,nombre,volumen,estado,creado,portada) VALUES('conportada','P','vdi-p','lista',0,7);
        INSERT INTO medios(id,nombre,tipo,volumen,estado,creado,tocado) VALUES
        ('viejo','V','iso','vdi-viejo','subiendo',0,1000),('nuevo','N','iso','vdi-nuevo','subiendo',0,1001),('activo','A','iso','vdi-activo','subiendo',0,1);",
    )?;
    let carpeta = t.path().join("portadas");
    std::fs::create_dir_all(&carpeta)?;
    std::fs::create_dir_all(carpeta.join(".provisionales"))?;
    for f in ["e.jpg", "conportada.jpg", "borrado.jpg", "e.nueva"] {
        std::fs::write(carpeta.join(f), "x")?;
    }
    let mut e = p.estado()?;
    let e = &mut *e;
    e.equipos.escribiendo.insert("activo".into());
    let Estado { bd, equipos, .. } = &mut *e;
    bd.a_la_vez(|bd| subida::olvidadas(bd, equipos, 1000.5 + 48. * 3600.))?;
    let obra = e.en_obra.reservar(["vdi-copia".to_owned()]);
    limpiar(e)?;
    let lista = |sql: &str| -> Result<Vec<String>, Error> {
        Ok(e.bd
            .0
            .prepare(sql)?
            .query_map([], |f| f.get(0))?
            .collect::<rusqlite::Result<_>>()?)
    };
    assert_eq!(
        lista("SELECT id FROM medios ORDER BY id")?,
        ["activo", "nuevo"]
    );
    // «nuevo» no es nuestro, «vdi-usado» aún lo tiene un escritorio y «vdi-copia» se está escribiendo.
    let sobran = "SELECT volumen FROM sobrantes ORDER BY 1";
    assert_eq!(lista(sobran)?, ["nuevo", "vdi-copia", "vdi-usado"]);
    assert!(lista("SELECT uuid FROM tpm_sobrantes")?.is_empty());
    assert!(!e.motor.existe_disco("vdi-suelto")? && !e.motor.existe_disco("vdi-viejo")?);
    // La carpeta «.provisionales» es de las portadas de las plantillas.
    let quedan = std::fs::read_dir(carpeta)?
        .filter(|f| !f.as_ref().is_ok_and(|f| f.path().is_dir()))
        .map(|f| f.map(|f| f.file_name()))
        .collect::<Result<BTreeSet<_>, _>>()?;
    assert!(quedan.iter().eq(["conportada.jpg", "e.jpg"]));
    drop(obra);
    limpiar(e)?;
    assert_eq!(
        e.bd.0.query_row(
            "SELECT count(*) FROM sobrantes WHERE volumen='vdi-copia'",
            [],
            |f| f.get::<_, i64>(0)
        )?,
        0
    );
    Ok(())
}

fn plazos(e: &Estado) -> Result<[(i64, String); 2], Error> {
    let bd = &e.bd.0;
    let d = bd.query_row(
        "SELECT e.apagar_tras,coalesce(g.tras,0),e.apagar_inactivo,coalesce(g.inactivo,0),p.id,p.rol,p.categoria
         FROM escritorios e JOIN personas p ON p.id=e.dueno LEFT JOIN apagados g ON g.categoria=p.categoria WHERE e.id='e'",
        [],
        |f| {
            Ok(reglas::Dueno {
                propio: [f.get(0)?, f.get(2)?],
                tope: [f.get(1)?, f.get(3)?],
                persona: f.get(4)?,
                rol: f.get(5)?,
                categoria: f.get(6)?,
            })
        },
    )?;
    Ok(reglas::Reglas::leer(bd)?.de(bd, &d)?.map(|p| {
        let (n, de) = p.aplica();
        (n, de.to_owned())
    }))
}

#[test]
fn manda_la_regla_mas_concreta_sin_pasar_del_tope() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(
        t.path(),
        "UPDATE personas SET grupo='A' WHERE usuario='ana';",
    )?;
    let e = p.estado()?;
    let persona: i64 =
        e.bd.0
            .query_row("SELECT dueno FROM escritorios WHERE id='e'", [], |f| {
                f.get(0)
            })?;
    let rol: String =
        e.bd.0
            .query_row("SELECT rol FROM personas WHERE id=?", [persona], |f| {
                f.get(0)
            })?;
    let regla = |ambito: &str, clave: &str, tras: Option<i64>| -> Result<(), Error> {
        e.bd.0.execute(
            "INSERT OR REPLACE INTO apagado_reglas VALUES('general',?,?,?,NULL,NULL,NULL)",
            params![ambito, clave, tras],
        )?;
        Ok(())
    };
    let tras = || -> Result<(i64, String), Error> { Ok(plazos(&e)?[0].clone()) };
    assert_eq!(tras()?.0, 0);
    regla("rol", &rol, Some(120))?;
    assert_eq!(tras()?.0, 120);
    // El grupo manda sobre el tipo de cuenta, aunque sea más largo.
    regla("grupo", "A", Some(240))?;
    assert_eq!(tras()?, (240, "regla del grupo A".into()));
    // Con varios grupos vale la más corta, y sin límite es la más larga.
    e.bd.0
        .execute("INSERT INTO secundarios VALUES(?,'B')", [persona])?;
    regla("grupo", "B", Some(60))?;
    assert_eq!(tras()?, (60, "regla del grupo B".into()));
    regla("grupo", "B", Some(0))?;
    assert_eq!(tras()?.0, 240);
    // La persona manda sobre todo lo anterior.
    regla("persona", &persona.to_string(), Some(600))?;
    assert_eq!(tras()?, (600, "regla de su cuenta".into()));
    // El límite de la categoría no se supera, tampoco con «sin límite».
    e.bd.0
        .execute("INSERT INTO apagados VALUES('general',30,0)", [])?;
    assert_eq!(tras()?, (30, "límite de la categoría".into()));
    regla("persona", &persona.to_string(), Some(0))?;
    assert_eq!(tras()?.0, 30);
    // Y el ajuste del escritorio solo puede acortar.
    e.bd.0
        .execute("UPDATE escritorios SET apagar_tras=20", [])?;
    assert_eq!(tras()?, (20, "ajuste de este escritorio".into()));
    Ok(())
}

#[test]
fn las_reglas_no_paran_lo_que_esta_en_uso_ni_lo_protegido() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(
        t.path(),
        "UPDATE escritorios SET estado='listo',encendido=1000;
        INSERT INTO tareas(id,titulo,carpeta,creado,recoge) VALUES('t','T','T',1,1);
        INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo,entrega) VALUES('t','e',1,'E','ana','','pendiente');",
    )?;
    let mut e = p.estado()?;
    let e = &mut *e;
    e.equipos.inicio = 1000.;
    e.bd.0.execute(
        "INSERT INTO apagado_reglas VALUES('general','persona',(SELECT CAST(dueno AS TEXT) FROM escritorios),10,NULL,NULL,NULL)",
        [],
    )?;
    // Con una entrega en curso no hay ni aviso.
    apagados(e, 5000.)?;
    assert_eq!(aviso_de(e)?, None);
    e.bd.0
        .execute("UPDATE tarea_para SET entrega='hecho'", [])?;
    // Con una reserva ahora, tampoco.
    e.bd.0.execute(
        "INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado)
         VALUES('s','memoria','R',1,'general','escritorio','e',1,4000,6000,1,1)",
        [],
    )?;
    apagados(e, 5000.)?;
    assert_eq!(aviso_de(e)?, None);
    // En uso, la regla espera.
    e.equipos.mirado.insert("e".into(), 6999.);
    apagados(e, 7000.)?;
    assert_eq!(aviso_de(e)?, None);
    // Al dejar de usarlo avisa cinco minutos antes.
    apagados(e, 7100.)?;
    assert_eq!(aviso_de(e)?, Some((7400., true)));
    // Un cambio de regla da un cuarto de hora a lo que ya estaba en marcha.
    reglas::cambiado(&e.bd.0, 7200.)?;
    e.equipos.avisados.clear();
    apagados(e, 7300.)?;
    assert_eq!(aviso_de(e)?, None);
    apagados(e, 7800.)?;
    assert_eq!(aviso_de(e)?, Some((8100., true)));
    assert!(!apagados(e, 8099.)?);
    assert!(apagados(e, 8100.)?);
    // El tope de la categoría sí para lo que se está usando.
    e.bd.0.execute_batch(
        "UPDATE escritorios SET estado='listo',encendido=9000; INSERT INTO apagados VALUES('general',10,0);",
    )?;
    e.motor = Central::Simulado(Simulado::nuevo(["base".into()]));
    e.equipos.mirado.insert("e".into(), 9700.);
    apagados(e, 9700.)?;
    assert_eq!(aviso_de(e)?, Some((10000., true)));
    Ok(())
}

#[test]
fn sin_uso_suspende_solo_si_se_elige() -> Result<(), Error> {
    for (elegido, tpm, queda) in [
        (true, 0, "suspendido"),
        (false, 0, "apagado"),
        (true, 1, "apagado"),
    ] {
        let t = tempfile::tempdir()?;
        let p = portal_de_prueba(
            t.path(),
            "UPDATE escritorios SET estado='listo',encendido=1000,visto=1200;
            INSERT INTO apagados VALUES('general',0,10);",
        )?;
        let mut e = p.estado()?;
        let e = &mut *e;
        e.equipos.inicio = 0.;
        e.bd.0.execute("UPDATE escritorios SET tpm=?", [tpm])?;
        if elegido {
            e.bd.0
                .execute("INSERT INTO suspender_inactivos VALUES('e')", [])?;
        }
        apagados(e, 5000.)?;
        apagados(e, 5400.)?;
        assert_eq!(datos(e)?.0, queda, "{elegido} {tpm}");
        let guardado = suspender::guardado(&e.bd.0, "e")?.is_some();
        assert_eq!(guardado, queda == "suspendido");
        // Lo que lo saca de ahí por otro camino se lleva la memoria, y lo dice.
        if guardado {
            e.bd.0
                .execute("UPDATE escritorios SET estado='apagado',aviso=''", [])?;
            memorias(e)?;
            assert!(suspender::guardado(&e.bd.0, "e")?.is_none());
            assert_eq!(datos(e)?.1, suspender::DESCARTADO);
        }
    }
    Ok(())
}

#[test]
fn no_se_prorroga_contra_la_grafica_de_otra_persona() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(
        t.path(),
        "UPDATE escritorios SET estado='listo',encendido=1000;
        INSERT INTO recursos(id,nombre,unidades,obligatoria,creado) VALUES('tarjeta','Gráfica',1,0,0);
        INSERT INTO usa VALUES('e','tarjeta',2000);
        INSERT INTO graficas_puestas VALUES('0000:01:00.0','e',0);",
    )?;
    let e = p.estado()?;
    let (d, _) = reglas::dueno(&e.bd.0, "e")?;
    let yo = Persona {
        id: d.persona,
        rol: Rol::Docente,
        categoria: d.categoria,
    };
    let que = prorroga::que(&e.bd.0, &yo, "e", (1800., true), 1500.)?;
    assert!(que.motivo().is_some_and(|m| m.contains("gráfica")));
    // Sin nadie esperando la tarjeta, se puede.
    e.bd.0.execute("UPDATE usa SET hasta=0", [])?;
    let que = prorroga::que(&e.bd.0, &yo, "e", (1800., true), 1500.)?;
    assert!(que.boton().is_some());
    Ok(())
}

#[test]
fn la_prorroga_alarga_los_dos_plazos_y_se_cuenta() -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(
        t.path(),
        "UPDATE escritorios SET estado='listo',encendido=1000;",
    )?;
    let mut e = p.estado()?;
    let e = &mut *e;
    e.equipos.inicio = 1000.;
    e.bd.0.execute(
        "INSERT INTO apagado_reglas VALUES('general','persona',(SELECT CAST(dueno AS TEXT) FROM escritorios),NULL,10,30,1)",
        [],
    )?;
    apagados(e, 1400.)?;
    assert_eq!(aviso_de(e)?, Some((1700., false)));
    let (yo, _) = reglas::dueno(&e.bd.0, "e")?;
    let yo = Persona {
        id: yo.persona,
        rol: serde_json::from_value(json!(yo.rol))?,
        categoria: yo.categoria,
    };
    let que =
        |e: &Estado, fin: f64, ahora: f64| prorroga::que(&e.bd.0, &yo, "e", (fin, false), ahora);
    let prorroga::Que::Alargar {
        minutos: 30,
        contar: true,
    } = que(e, 1700., 1500.)?
    else {
        panic!("no deja alargar");
    };
    prorroga::alargar(&e.bd.0, "e", 3500., true)?;
    e.equipos.avisados.clear();
    // Ni para ni avisa hasta que se acerque la hora nueva.
    for ahora in [1700., 2500., 3100.] {
        assert!(!apagados(e, ahora)?);
        assert_eq!(aviso_de(e)?, None);
    }
    apagados(e, 3250.)?;
    assert_eq!(aviso_de(e)?, Some((3550., false)));
    assert!(
        que(e, 3550., 3250.)?
            .motivo()
            .is_some_and(|m| m.contains("1 vez"))
    );
    assert!(apagados(e, 3550.)?);
    // Encendido otra vez, la cuenta empieza de nuevo.
    e.bd.0.execute(
        "UPDATE escritorios SET estado='listo',encendido=4000,prorroga=0",
        [],
    )?;
    assert!(que(e, 4600., 4400.)?.boton().is_some());
    Ok(())
}
