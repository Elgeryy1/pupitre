//! Un reinicio o un final sin confirmar no demuestran que se haya terminado el trabajo.
use super::*;

#[derive(Clone, Copy, PartialEq)]
pub(super) enum Paso {
    Arranque,
    Aviso,
    Plazo,
}

pub(super) fn revisar(
    bd: &Connection,
    m: &dyn Motor,
    ahora: f64,
    paso: Paso,
) -> Result<bool, Error> {
    let vivos = m.en_marcha()?;
    let mut repetir = false;
    let mut s=bd.prepare("SELECT e.id,e.uuid,e.nombre,e.dueno,p.categoria,e.estado,e.generacion,
        EXISTS(SELECT 1 FROM examen_puestos WHERE escritorio=e.id AND fase<>'hecho') FROM escritorios e JOIN personas p ON p.id=e.dueno
        WHERE e.temporal=1 AND (e.estado IN('listo','apagando') OR (e.estado='apagado' AND e.encendido IS NOT NULL))")?;
    let filas = s
        .query_map([], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, i64>(3)?,
                r.get::<_, String>(4)?,
                r.get::<_, String>(5)?,
                r.get::<_, i64>(6)?,
                r.get::<_, bool>(7)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (id, uuid, nombre, dueno, categoria, estado, generacion, examen) in filas {
        // En un examen queda parado, como cualquier otro, y se elimina cuando acabe.
        if vivos.contains(&uuid) || examen && estado == "apagado" {
            continue;
        }
        let limpio = m.apagado_limpio(&uuid);
        let esperar = limpio.is_none()
            && paso != Paso::Arranque
            && (paso == Paso::Aviso || estado != "apagado");
        let caida = paso == Paso::Arranque || limpio != Some(true);
        let horas = if caida {
            papelera::horas(bd, &categoria)?
        } else {
            0
        };
        let nuevo = if esperar || examen {
            "apagado"
        } else if horas == 0 {
            "borrando"
        } else {
            "papelera"
        };
        if bd.execute("UPDATE escritorios SET estado=?1,aviso='',encendido=CASE WHEN ?1='apagado' THEN coalesce(encendido,?2) ELSE NULL END WHERE id=?3 AND estado=?4 AND generacion=?5 AND temporal=1",
            params![nuevo,ahora,id,estado,generacion])?==0{continue}
        enchufes::soltar(bd, &id)?;
        bd.execute(
            "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
            params![ahora, id],
        )?;
        if esperar || examen {
            repetir |= esperar && !examen;
            continue;
        }
        let mensaje = if horas > 0 {
            bajas::soltar_reservas(bd, &id, ahora)?;
            bd.execute("INSERT OR REPLACE INTO papelera(tipo,objeto,nombre,dueno,quien_nombre,cuando,caduca) VALUES('escritorio',?,?,?,'El portal',?,?)",
                params![id,nombre,dueno,ahora,ahora+horas as f64*3600.])?;
            format!("Lleva a la papelera el escritorio temporal «{nombre}», que no se apagó bien")
        } else {
            format!("Elimina el escritorio temporal «{nombre}»")
        };
        bd.execute(
            "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
            params![ahora, mensaje],
        )?;
    }
    Ok(repetir)
}

#[test]
fn solo_se_elimina_con_apagado_confirmado() -> Result<(), Error> {
    for (paso, queda) in [(Paso::Arranque, true), (Paso::Aviso, false)] {
        let dir = tempfile::tempdir()?;
        assert!(
            std::process::Command::new("python3")
                .args(["-B", "tests/esquema.py"])
                .arg(dir.path())
                .status()?
                .success()
        );
        let mut bd = Connection::open(dir.path().join("portal.db"))?;
        bd.execute_batch(include_str!("../escritura/propias.sql"))?;
        bd.execute(
            "UPDATE escritorios SET volumen='vdi-uno',estado='listo',temporal=1,encendido=1",
            [],
        )?;
        let mut m = Simulado::nuevo(["vdi-uno".into()]);
        m.encender("u", "vdi-uno")?;
        m.apagar("u")?;
        let t = bd.transaction()?;
        assert!(!revisar(&t, &m, 10., paso)?);
        if queda {
            assert!(
                t.prepare(
                    "SELECT 1 FROM escritorios WHERE estado='papelera' AND encendido IS NULL"
                )?
                .exists([])?
            );
            assert!(m.existe_disco("vdi-uno")?);
        } else {
            bajas::eliminar(&t, &mut m, "e", 10.)?;
            assert!(!m.existe_disco("vdi-uno")?);
            assert!(!t.prepare("SELECT 1 FROM escritorios")?.exists([])?);
        }
        assert_eq!(
            t.query_row("SELECT count(*) FROM papelera", [], |r| r.get::<_, i64>(0))?,
            i64::from(queda)
        );
        t.commit()?;
    }
    Ok(())
}

#[test]
fn en_un_examen_se_para_y_se_elimina_al_acabar() -> Result<(), Error> {
    let dir = tempfile::tempdir()?;
    assert!(
        std::process::Command::new("python3")
            .args(["-B", "tests/esquema.py"])
            .arg(dir.path())
            .status()?
            .success()
    );
    let bd = Connection::open(dir.path().join("portal.db"))?;
    bd.execute_batch("UPDATE escritorios SET volumen='vdi-uno',estado='listo',temporal=1,encendido=1;
        INSERT INTO usos(escritorio,titulo,persona,usuario,nombre,rol,grupo,categoria,ram,cpu,desde,hasta) SELECT 'e','E',dueno,'ana','Ana','docente','A','general',1024,1,1,1 FROM escritorios;
        INSERT INTO examenes(id,titulo,autor,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,estado,creado) VALUES('q','Final',1,'D','grupo','general/A','A',1,60,'{}','{}','curso',1);
        INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin,fase) SELECT 'q','e',dueno,'E',9e9,'dentro' FROM escritorios;")?;
    let mut m = Simulado::nuevo(["vdi-uno".into()]);
    m.encender("u", "vdi-uno")?;
    m.apagar("u")?;
    let como = || -> Result<(String, bool, f64), Error> {
        Ok(bd.query_row(
            "SELECT estado,abierto,hasta FROM escritorios e JOIN usos ON escritorio=e.id",
            [],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )?)
    };
    for (paso, ahora) in [
        (Paso::Aviso, 10.),
        (Paso::Plazo, 20.),
        (Paso::Arranque, 30.),
    ] {
        assert!(!revisar(&bd, &m, ahora, paso)?);
        assert_eq!(como()?, ("apagado".into(), false, 10.));
    }
    bd.execute("UPDATE examen_puestos SET fase='hecho'", [])?;
    revisar(&bd, &m, 40., Paso::Aviso)?;
    assert_eq!(como()?.0, "borrando");
    Ok(())
}
