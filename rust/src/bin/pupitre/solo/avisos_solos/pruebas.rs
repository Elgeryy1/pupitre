//! Con la base vacía de verdad y el reloj en la mano.
use super::*;

/// Mediodía, para que «mañana» no dependa de la zona horaria.
const HOY: f64 = 1_800_000_000.0 - (1_800_000_000 % 86_400) as f64 + 43_200.0;
const H: f64 = 3600.0;

fn base() -> Result<Connection, Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch(include_str!("../puesta.sql"))?;
    crear(&bd, Path::new("/no/existe/portal.db"))?;
    for (id, usuario, rol) in [
        (1, "jefa", "admin"),
        (3, "doc", "docente"),
        (4, "ana", "alumno"),
    ] {
        alta(&bd, id, usuario, rol)?;
    }
    Ok(bd)
}

fn alta(bd: &Connection, id: i64, usuario: &str, rol: &str) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO personas(id,usuario,nombre,rol,clave,creado,categoria,correo)
         VALUES(?1,?2,?2,?3,'x',0,'general',?2||'@centro.test')",
        params![id, usuario, rol],
    )?;
    Ok(())
}

fn tirar(bd: &Connection, nombre: &str, dueno: i64, quien: i64, caduca: f64) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca)
         VALUES('escritorio',?1,?1,?2,?3,'x',?4,?5)",
        params![nombre, dueno, quien, caduca - 168.0 * H, caduca],
    )?;
    Ok(())
}

fn ver(bd: &Connection, id: i64, rol: Rol, ahora: f64) -> Result<Vec<Value>, Error> {
    let p = Persona {
        id,
        rol,
        categoria: "general".into(),
    };
    let mut res = json!({});
    estado(bd, &p, ahora, &mut res)?;
    Ok(res["solos"].as_array().cloned().unwrap_or_default())
}

fn cerrar(bd: &Connection, persona: i64, ahora: f64) -> Result<(), Error> {
    bd.execute(
        "UPDATE avisos_solos SET cerrado=? WHERE persona=? AND cerrado IS NULL",
        params![ahora, persona],
    )?;
    Ok(())
}

fn con_correo(bd: &Connection) -> Result<(), Error> {
    bd.execute(
        "INSERT OR REPLACE INTO ajustes VALUES('correo','{\"servidor\":\"correo.test\"}')",
        [],
    )?;
    Ok(())
}

#[test]
fn papelera_el_dia_antes_agrupada_y_una_sola_vez() -> Result<(), Error> {
    let bd = base()?;
    for n in ["uno", "dos", "tres"] {
        tirar(&bd, n, 4, 3, HOY + 30.0 * H)?;
    }
    repasar(&bd, HOY, false)?;
    assert!(ver(&bd, 4, Rol::Alumno, HOY)?.is_empty(), "aún no toca");
    let ahora = HOY + 7.0 * H;
    repasar(&bd, ahora, false)?;
    let ana = ver(&bd, 4, Rol::Alumno, ahora)?;
    assert_eq!(ana.len(), 1);
    assert_eq!(
        ana[0]["titulo"],
        "3 escritorios se borran para siempre mañana"
    );
    assert!(
        ana[0]["texto"]
            .as_str()
            .unwrap_or_default()
            .contains("docente")
    );
    let doc = ver(&bd, 3, Rol::Docente, ahora)?;
    assert!(
        doc[0]["texto"]
            .as_str()
            .unwrap_or_default()
            .contains("Recuperar")
    );
    // Recuperado antes de tiempo: ni siquiera hace falta otra vuelta.
    bd.execute("DELETE FROM papelera WHERE objeto='uno'", [])?;
    assert_eq!(
        ver(&bd, 4, Rol::Alumno, ahora)?[0]["titulo"],
        "2 escritorios se borran para siempre mañana"
    );
    // Cerrado, no vuelve, ni con más vueltas ni al reiniciar.
    cerrar(&bd, 4, ahora)?;
    crear(&bd, Path::new("/no/existe/portal.db"))?;
    repasar(&bd, ahora + H, false)?;
    assert!(ver(&bd, 4, Rol::Alumno, ahora + H)?.is_empty());
    // Lo nuevo sí se avisa, y solo lo nuevo.
    tirar(&bd, "cuatro", 4, 4, ahora + 20.0 * H)?;
    repasar(&bd, ahora + H, false)?;
    assert_eq!(
        ver(&bd, 4, Rol::Alumno, ahora + H)?[0]["titulo"],
        "«cuatro» se borra para siempre mañana"
    );
    repasar(&bd, ahora + 40.0 * H, false)?;
    assert!(ver(&bd, 4, Rol::Alumno, ahora + 40.0 * H)?.is_empty());
    Ok(())
}

#[test]
fn lo_que_dura_un_dia_o_menos_no_avisa() -> Result<(), Error> {
    let bd = base()?;
    bd.execute(
        "INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,cuando,caduca) VALUES('escritorio','a','a',4,4,?1,?1+86400)",
        [HOY],
    )?;
    repasar(&bd, HOY + H, false)?;
    assert!(ver(&bd, 4, Rol::Alumno, HOY + H)?.is_empty());
    Ok(())
}

fn escritorios(bd: &Connection, n: usize) -> Result<(), Error> {
    bd.execute_batch("PRAGMA foreign_keys=OFF; DELETE FROM escritorios")?;
    for i in 0..n {
        bd.execute(
            "INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,disco_gb)
             VALUES(?1,?1,4,4,'p',?1,?1,1024,1,'aislada','apagado',0,10)",
            [format!("e{i}")],
        )?;
    }
    Ok(())
}

#[test]
fn cuota_con_holgura() -> Result<(), Error> {
    let bd = base()?;
    bd.execute(
        "INSERT OR REPLACE INTO cuotas VALUES('persona','4','{\"escritorios\":10,\"disco\":1000}')",
        [],
    )?;
    let titulos = |ahora| -> Result<usize, Error> {
        repasar(&bd, ahora, true)?;
        Ok(ver(&bd, 4, Rol::Alumno, ahora)?.len())
    };
    escritorios(&bd, 8)?;
    assert_eq!(titulos(HOY)?, 0);
    escritorios(&bd, 9)?;
    assert_eq!(titulos(HOY)?, 1);
    cerrar(&bd, 4, HOY)?;
    // Alrededor del límite no parpadea.
    for (i, n) in [8, 9, 8, 10].into_iter().enumerate() {
        escritorios(&bd, n)?;
        assert_eq!(titulos(HOY + i as f64 * H)?, 0, "{n}");
    }
    // Baja de verdad, pero el mismo día: tampoco.
    escritorios(&bd, 2)?;
    assert_eq!(titulos(HOY + 5.0 * H)?, 0);
    escritorios(&bd, 9)?;
    assert_eq!(titulos(HOY + 6.0 * H)?, 0);
    // Baja de verdad y pasa un día: se puede volver a avisar.
    escritorios(&bd, 2)?;
    assert_eq!(titulos(HOY + 25.0 * H)?, 0);
    escritorios(&bd, 9)?;
    assert_eq!(titulos(HOY + 26.0 * H)?, 1);
    Ok(())
}

fn admins(bd: &Connection, id: i64, ahora: f64) -> Result<Vec<String>, Error> {
    Ok(ver(bd, id, Rol::Admin, ahora)?
        .iter()
        .map(|a| a["texto"].as_str().unwrap_or_default().to_owned())
        .collect())
}

#[test]
fn administracion_por_cualquier_camino() -> Result<(), Error> {
    let bd = base()?;
    assert!(
        admins(&bd, 1, HOY)?.is_empty(),
        "la primera no avisa a nadie"
    );
    // Alta (a mano, CSV o API): la hace la jefa, así que a ella no.
    alta(&bd, 5, "eva", "admin")?;
    firmar(&bd, "jefa (jefa)", Some(1), HOY)?;
    assert!(admins(&bd, 1, HOY)?.is_empty());
    // Ascenso: lo hace eva; se entera la jefa.
    bd.execute("UPDATE personas SET rol='admin' WHERE id=3", [])?;
    firmar(&bd, "eva (eva)", Some(5), HOY)?;
    assert!(admins(&bd, 5, HOY)?.is_empty());
    let jefa = admins(&bd, 1, HOY)?;
    assert!(jefa[0].contains("doc (doc): el ") && jefa[0].contains("por eva (eva)."));
    // Guardar a la misma persona otra vez no vuelve a avisar.
    bd.execute("UPDATE personas SET rol='admin' WHERE id=3", [])?;
    repasar(&bd, HOY + H, true)?;
    assert_eq!(admins(&bd, 1, HOY + H)?.len(), 1);
    // Lo que se cuela sin firmar (Python, una orden) lo firma el repaso. Se agrupan.
    bd.execute("UPDATE personas SET rol='admin' WHERE id=4", [])?;
    repasar(&bd, HOY + H, false)?;
    let jefa = ver(&bd, 1, Rol::Admin, HOY + H)?;
    assert_eq!(jefa.len(), 1);
    assert_eq!(jefa[0]["titulo"], "Hay 2 cuentas de administración nuevas");
    // Quien lo hizo cierra lo suyo, no lo de los demás; y borrar la cuenta nueva no borra el aviso.
    cerrar(&bd, 5, HOY + H)?;
    bd.execute("DELETE FROM personas WHERE id=3", [])?;
    assert_eq!(ver(&bd, 1, Rol::Admin, HOY + H)?.len(), 1);
    // A quien deja de administrar ya no se le enseña.
    assert!(ver(&bd, 1, Rol::Docente, HOY + H)?.is_empty());
    Ok(())
}

#[test]
fn desde_un_proveedor_de_acceso() -> Result<(), Error> {
    let bd = base()?;
    bd.execute(
        "INSERT INTO proveedores VALUES('l','ldap','Directorio',1,'{\"alta\":true,\"rol\":\"admin\",\"categoria\":\"general\",\"recalcular\":true}',0)",
        [],
    )?;
    let v = reconocer::Externo::activo(&bd, "l")?.ok_or("sin proveedor")?;
    let r = reconocer::reconocer(&bd, &v, &json!({"externo":"z","usuario":"zoe"}), HOY)?;
    assert!(r.is_ok_and(|c| c.is_some()));
    let jefa = admins(&bd, 1, HOY)?;
    assert!(jefa[0].contains("el acceso con «Directorio»"), "{jefa:?}");
    // Y un ascenso al volver a entrar.
    bd.execute("UPDATE personas SET rol='docente' WHERE usuario='zoe'", [])?;
    cerrar(&bd, 1, HOY)?;
    let r = reconocer::reconocer(&bd, &v, &json!({"externo":"z","usuario":"zoe"}), HOY + H)?;
    assert!(r.is_ok());
    assert_eq!(admins(&bd, 1, HOY + H)?.len(), 1);
    Ok(())
}

#[test]
fn tras_restaurar_una_copia() -> Result<(), Error> {
    let bd = base()?;
    alta(&bd, 5, "eva", "admin")?;
    bd.execute("DELETE FROM avisos_solos", [])?;
    let dir = std::env::temp_dir().join(format!("avisos-solos-{}", std::process::id()));
    std::fs::create_dir_all(&dir)?;
    std::fs::write(dir.join(".restaurado"), "")?;
    crear(&bd, &dir.join("portal.db"))?;
    assert!(!dir.join(".restaurado").exists());
    crear(&bd, &dir.join("portal.db"))?;
    std::fs::remove_dir(&dir)?;
    let jefa = admins(&bd, 1, HOY)?;
    assert_eq!(jefa.len(), 1);
    assert!(jefa[0].contains("eva (eva): venía en una copia restaurada."));
    Ok(())
}

#[test]
fn correo_sin_datos_de_mas_una_vez_y_nunca_en_un_examen() -> Result<(), Error> {
    let bd = base()?;
    tirar(&bd, "secreto", 4, 4, HOY + 20.0 * H)?;
    repasar(&bd, HOY, false)?;
    assert!(cartas(&bd, HOY, "")?.is_empty(), "sin correo configurado");
    con_correo(&bd)?;
    bd.execute(
        "INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado)
         VALUES('x','Final',3,'D','grupo','general/A','A',1,60,'{}','{}','curso',1)",
        [],
    )?;
    bd.execute(
        "INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) VALUES('x','e',4,'ana',?,'dentro')",
        [HOY + H],
    )?;
    assert!(ver(&bd, 4, Rol::Alumno, HOY)?.is_empty());
    assert!(cartas(&bd, HOY, "")?.is_empty());
    bd.execute("UPDATE examen_puestos SET fase='hecho'", [])?;
    assert_eq!(ver(&bd, 4, Rol::Alumno, HOY)?.len(), 1);
    let l = cartas(&bd, HOY, "https://pupitre.test")?;
    assert_eq!(l.len(), 1);
    assert!(!l[0].cuerpo.contains("secreto"), "{}", l[0].cuerpo);
    // Si falla, se reintenta más tarde; enviado, no se repite.
    enviada(&bd, &l[0], false, HOY)?;
    assert!(cartas(&bd, HOY + 60.0, "")?.is_empty());
    let l = cartas(&bd, HOY + 2.0 * H, "")?;
    enviada(&bd, &l[0], true, HOY + 2.0 * H)?;
    repasar(&bd, HOY + 3.0 * H, false)?;
    assert!(cartas(&bd, HOY + 3.0 * H, "")?.is_empty());
    // Quien no lo quiere no lo recibe.
    tirar(&bd, "otro", 4, 4, HOY + 22.0 * H)?;
    bd.execute("UPDATE personas SET avisos=0 WHERE id=4", [])?;
    repasar(&bd, HOY + 3.0 * H, false)?;
    assert!(cartas(&bd, HOY + 3.0 * H, "")?.is_empty());
    Ok(())
}
