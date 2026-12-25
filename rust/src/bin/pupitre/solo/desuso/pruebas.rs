use super::*;
use crate::solo::equipo::portal_de_prueba;

const HOY: f64 = 1000. * DIA;

/// Activa: 30 días sin usar, 7 de aviso. `tope` por pasada.
fn activar(e: &Estado, tope: i64) -> Result<(), Error> {
    e.bd.0.execute(
        "INSERT OR REPLACE INTO desuso VALUES(1,1,30,7,?,0,0,0)",
        [tope],
    )?;
    Ok(())
}
fn portal(sql: &str) -> Result<(tempfile::TempDir, PortalSolo), Error> {
    let t = tempfile::tempdir()?;
    let p = portal_de_prueba(t.path(), sql)?;
    Ok((t, p))
}
fn uno<T: rusqlite::types::FromSql>(e: &Estado, sql: &str) -> Result<Option<T>, Error> {
    Ok(e.bd.0.query_row(sql, [], |f| f.get(0)).optional()?)
}
fn fecha(e: &Estado) -> Result<Option<f64>, Error> {
    uno(e, "SELECT fecha FROM desuso_avisos WHERE escritorio='e'")
}
fn estado(e: &Estado) -> Result<String, Error> {
    Ok(uno(e, "SELECT estado FROM escritorios WHERE id='e'")?.unwrap_or_default())
}
/// Una vuelta al día, como con el portal siempre encendido.
fn dias(e: &mut Estado, de: i64, a: i64) -> Result<(), Error> {
    for n in de..=a {
        revisar(e, HOY + n as f64 * DIA)?;
    }
    Ok(())
}

#[test]
fn apagada_de_fabrica() -> Result<(), Error> {
    let (_t, p) = portal("")?;
    let mut e = p.estado()?;
    dias(&mut e, 0, 100)?;
    assert_eq!(fecha(&e)?, None);
    assert_eq!(estado(&e)?, "apagado");
    assert_eq!(uno::<bool>(&e, "SELECT activo FROM desuso")?, Some(false));
    Ok(())
}

#[test]
fn avisa_con_fecha_y_despues_a_la_papelera() -> Result<(), Error> {
    let (_t, p) = portal("")?;
    let mut e = p.estado()?;
    activar(&e, 5)?;
    dias(&mut e, 0, 0)?;
    assert_eq!(fecha(&e)?, Some(HOY + 7. * DIA));
    // Ni una hora antes.
    dias(&mut e, 1, 6)?;
    revisar(&mut e, HOY + 7. * DIA - 3600.)?;
    assert_eq!(estado(&e)?, "apagado");
    revisar(&mut e, HOY + 8. * DIA)?;
    assert_eq!(estado(&e)?, "papelera");
    assert_eq!(fecha(&e)?, None);
    assert_eq!(
        uno::<String>(&e, "SELECT texto FROM historia WHERE tipo='papelera'")?.unwrap(),
        "Nadie lo usaba."
    );
    // No caduca: no se borra solo.
    assert_eq!(
        uno::<f64>(&e, "SELECT caduca FROM papelera WHERE objeto='e'")?,
        Some(NUNCA)
    );
    assert_eq!(
        uno::<String>(&e, "SELECT que FROM registro ORDER BY rowid DESC LIMIT 1")?.unwrap(),
        "Manda a la papelera «E» de ana: nadie lo usaba"
    );
    Ok(())
}

#[test]
fn usarlo_lo_salva() -> Result<(), Error> {
    let (_t, p) = portal("")?;
    let mut e = p.estado()?;
    activar(&e, 5)?;
    dias(&mut e, 0, 2)?;
    // «Lo sigo necesitando».
    usado(&e.bd.0, "e", HOY + 2.5 * DIA)?;
    assert_eq!(fecha(&e)?, None);
    dias(&mut e, 3, 32)?;
    assert_eq!((fecha(&e)?, estado(&e)?), (None, "apagado".into()));
    dias(&mut e, 33, 33)?;
    assert_eq!(fecha(&e)?, Some(HOY + 40. * DIA));
    // Iniciado el último día: se apunta y se retira el aviso.
    dias(&mut e, 34, 39)?;
    e.bd.0
        .execute("UPDATE escritorios SET estado='listo'", [])?;
    revisar(&mut e, HOY + 39.5 * DIA)?;
    assert_eq!(fecha(&e)?, None);
    e.bd.0
        .execute("UPDATE escritorios SET estado='apagado'", [])?;
    dias(&mut e, 40, 60)?;
    assert_eq!((fecha(&e)?, estado(&e)?), (None, "apagado".into()));
    Ok(())
}

#[test]
fn lo_que_no_se_toca() -> Result<(), Error> {
    let (_t, p) = portal("")?;
    let mut e = p.estado()?;
    activar(&e, 5)?;
    let casos = [
        ("UPDATE escritorios SET estado='suspendido'", "UPDATE escritorios SET estado='apagado'"),
        ("UPDATE escritorios SET servidor=1", "UPDATE escritorios SET servidor=0"),
        ("UPDATE escritorios SET temporal=1", "UPDATE escritorios SET temporal=0"),
        ("UPDATE escritorios SET despliegue='d'", "UPDATE escritorios SET despliegue=NULL"),
        ("UPDATE escritorios SET entrega='x'", "UPDATE escritorios SET entrega=''"),
        ("UPDATE escritorios SET edita='base'", "UPDATE escritorios SET edita=''"),
        ("UPDATE plantillas SET volumen='antes'", "UPDATE plantillas SET volumen='base'"),
        ("INSERT INTO desuso_protegidos VALUES('e')", "DELETE FROM desuso_protegidos"),
        ("INSERT INTO enlaces VALUES('e','h',0,NULL,1)", "DELETE FROM enlaces"),
        ("INSERT INTO web_compartida VALUES('e',80,1,0)", "DELETE FROM web_compartida"),
        (
            "INSERT INTO reservas(serie,recurso,titulo,persona,categoria,ambito,objeto,unidades,inicio,fin,prioridad,creado)
             VALUES('s','r','t',1,'A','escritorio','e',1,9e9,9.1e9,0,0)",
            "DELETE FROM reservas",
        ),
        // Creado antes de apuntar el uso y sin ningún uso guardado: no se sabe nada.
        ("UPDATE desuso SET desde=1", "UPDATE desuso SET desde=0"),
        // Una fecha del futuro: el reloj ha cambiado.
        ("UPDATE escritorios SET visto=9e9", "UPDATE escritorios SET visto=NULL"),
    ];
    let mut n = 0;
    for (poner, quitar) in casos {
        e.bd.0.execute(poner, [])?;
        e.bd.0.execute("UPDATE desuso SET pasada=0", [])?;
        revisar(&mut e, HOY + n as f64)?;
        assert_eq!(fecha(&e)?, None, "{poner}");
        e.bd.0.execute(quitar, [])?;
        e.bd.0.execute("DELETE FROM desuso_usos", [])?;
        n += 1;
    }
    // Sin nada de eso sí se avisa, y lo que llega después retira el aviso.
    for (poner, quitar) in casos.iter().take(11) {
        e.bd.0.execute("UPDATE desuso SET pasada=0", [])?;
        revisar(&mut e, HOY + n as f64)?;
        assert!(fecha(&e)?.is_some(), "{quitar}");
        e.bd.0.execute(poner, [])?;
        revisar(&mut e, HOY + n as f64 + 1.)?;
        assert_eq!(fecha(&e)?, None, "{poner}");
        e.bd.0.execute(quitar, [])?;
        e.bd.0.execute("DELETE FROM desuso_usos", [])?;
        n += 2;
    }
    Ok(())
}

#[test]
fn ni_lo_de_una_actividad_ni_lo_de_quien_no_puede_entrar() -> Result<(), Error> {
    let (_t, p) = portal("")?;
    let mut e = p.estado()?;
    activar(&e, 5)?;
    for (n, (poner, quitar)) in [
        (
            "UPDATE personas SET activa=0",
            "UPDATE personas SET activa=1",
        ),
        (
            "INSERT INTO tandas(id,origen,de,hora,creado) VALUES(1,'horario',1,0,0);
             INSERT INTO tanda_puestos(tanda,escritorio) VALUES(1,'e')",
            "DELETE FROM tanda_puestos; DELETE FROM tandas",
        ),
        (
            "INSERT INTO reto_aperturas(id,reto,foto,despliegue,abierta,creado) VALUES('a','r','{}','d',0,0);
             INSERT INTO reto_maquinas VALUES('a','e')",
            "DELETE FROM reto_aperturas",
        ),
    ]
    .into_iter()
    .enumerate()
    {
        e.bd.0.execute_batch(poner)?;
        e.bd.0.execute("UPDATE desuso SET pasada=0", [])?;
        revisar(&mut e, HOY + n as f64)?;
        assert_eq!(fecha(&e)?, None, "{poner}");
        e.bd.0.execute_batch(quitar)?;
    }
    // Lo último que se sabe de él es una entrada por la web de hace poco.
    e.bd.0.execute(
        "INSERT INTO web_puertos VALUES('e',80,20000,'s',?)",
        [HOY - DIA],
    )?;
    e.bd.0.execute("UPDATE desuso SET pasada=0", [])?;
    revisar(&mut e, HOY + 10.)?;
    assert_eq!(fecha(&e)?, None);
    e.bd.0.execute("DELETE FROM web_puertos", [])?;
    e.bd.0.execute("UPDATE desuso SET pasada=0", [])?;
    revisar(&mut e, HOY + 11.)?;
    assert!(fecha(&e)?.is_some());
    Ok(())
}

#[test]
fn lo_suspendido_cuenta_como_usado() -> Result<(), Error> {
    let (_t, p) = portal("")?;
    let mut e = p.estado()?;
    activar(&e, 5)?;
    e.bd.0
        .execute("UPDATE escritorios SET estado='suspendido'", [])?;
    revisar(&mut e, HOY)?;
    // Descartado lo guardado, el plazo empieza a contar desde entonces.
    e.bd.0
        .execute("UPDATE escritorios SET estado='apagado'", [])?;
    dias(&mut e, 1, 29)?;
    assert_eq!(fecha(&e)?, None);
    dias(&mut e, 30, 31)?;
    assert!(fecha(&e)?.is_some());
    Ok(())
}

#[test]
fn con_el_reloj_cambiado_no_toca_nada() -> Result<(), Error> {
    let (_t, p) = portal("")?;
    let mut e = p.estado()?;
    activar(&e, 5)?;
    dias(&mut e, 0, 3)?;
    // Hacia atrás.
    revisar(&mut e, HOY - 100. * DIA)?;
    assert_eq!(fecha(&e)?, Some(HOY + 7. * DIA));
    assert_eq!(estado(&e)?, "apagado");
    // Un salto hacia delante, o el portal parado semanas: el plazo de aviso empieza otra vez.
    revisar(&mut e, HOY + 100. * DIA)?;
    assert_eq!(estado(&e)?, "apagado");
    assert_eq!(fecha(&e)?, Some(HOY + 107. * DIA));
    dias(&mut e, 101, 108)?;
    assert_eq!(estado(&e)?, "papelera");
    Ok(())
}

#[test]
fn con_tope_en_cada_pasada() -> Result<(), Error> {
    let (_t, p) = portal(
        "INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
         SELECT 'e'||n,'E'||n,dueno,plantilla,'u'||n,'v'||n,ram,cpu,red,estado,creado
         FROM escritorios,(SELECT 2 n UNION SELECT 3 UNION SELECT 4 UNION SELECT 5)",
    )?;
    let mut e = p.estado()?;
    activar(&e, 2)?;
    let cuantos = |e: &Estado, sql| uno::<i64>(e, sql).map(Option::unwrap_or_default);
    const AVISOS: &str = "SELECT count(*) FROM desuso_avisos";
    const TIRADOS: &str = "SELECT count(*) FROM escritorios WHERE estado='papelera'";
    dias(&mut e, 0, 0)?;
    assert_eq!(cuantos(&e, AVISOS)?, 2);
    // Otra vuelta el mismo día no avisa de más.
    revisar(&mut e, HOY + 60.)?;
    assert_eq!(cuantos(&e, AVISOS)?, 2);
    dias(&mut e, 1, 2)?;
    assert_eq!(cuantos(&e, AVISOS)?, 5);
    dias(&mut e, 3, 7)?;
    assert_eq!(cuantos(&e, TIRADOS)?, 2);
    revisar(&mut e, HOY + 7. * DIA + 60.)?;
    assert_eq!(cuantos(&e, TIRADOS)?, 2);
    Ok(())
}

#[test]
fn un_corte_a_mitad_no_deja_nada_a_medias() -> Result<(), Error> {
    let (_t, p) = portal(
        "CREATE TRIGGER corte BEFORE INSERT ON registro WHEN NEW.que LIKE 'Manda a la papelera%'
         AND (SELECT detalle FROM escritorios WHERE id='e')='corte' BEGIN SELECT RAISE(ABORT,'corte'); END;",
    )?;
    let mut e = p.estado()?;
    activar(&e, 5)?;
    dias(&mut e, 0, 6)?;
    e.bd.0
        .execute("UPDATE escritorios SET detalle='corte'", [])?;
    assert!(revisar(&mut e, HOY + 8. * DIA).is_err());
    assert_eq!(estado(&e)?, "apagado");
    assert_eq!(fecha(&e)?, Some(HOY + 7. * DIA));
    assert_eq!(uno::<i64>(&e, "SELECT count(*) FROM papelera")?, Some(0));
    e.bd.0.execute("UPDATE escritorios SET detalle=''", [])?;
    revisar(&mut e, HOY + 8. * DIA + 60.)?;
    assert_eq!(estado(&e)?, "papelera");
    Ok(())
}
