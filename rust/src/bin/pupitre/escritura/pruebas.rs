use super::*;
use serde_json::json;
use std::process::Command;

fn preparar() -> Result<tempfile::TempDir, Error> {
    let dir = tempfile::tempdir_in("target")?;
    let salida = Command::new("python3")
        .args(["-B", "tests/esquema.py"])
        .arg(dir.path())
        .status()?;
    assert!(salida.success());
    Ok(dir)
}

#[test]
fn propietario_y_efectos_indirectos() -> Result<(), Error> {
    let d = preparar()?;
    let ruta = d.path().join("portal.db");
    let mut e = Escritor::abrir(&ruta, &["ajustes", "registro", "sesiones", "personas"])?;
    e.ajustar("prueba", &json!({"n":2}))?;
    e.anotar(1.0, "ana", "Prueba", Some("nombre"))?;
    let rol: String =
        e.0.query_row("SELECT rol FROM registro WHERE llave='nombre'", [], |r| {
            r.get(0)
        })?;
    assert_eq!(rol, "docente");
    for sql in [
        "UPDATE escritorios SET nombre='Otro'",
        "INSERT INTO sesiones SELECT 'prueba',id,123 FROM personas",
        "DELETE FROM personas",
        "PRAGMA user_version=9",
        "CREATE TABLE otra(n INT)",
        "ATTACH DATABASE ':memory:' AS otra",
    ] {
        assert!(
            e.a_la_vez(|t| {
                t.execute("DELETE FROM ajustes WHERE clave='prueba'", [])?;
                t.execute_batch(sql)?;
                Ok(())
            })
            .is_err(),
            "{sql}"
        );
        let texto: String =
            e.0.query_row("SELECT valor FROM ajustes WHERE clave='prueba'", [], |r| {
                r.get(0)
            })?;
        assert_eq!(texto, r#"{"n":2}"#);
    }
    let mut con_historial = Escritor::abrir(&ruta, &["sesiones", "accesos"])?;
    con_historial.a_la_vez(|t| {
        t.execute(
            "INSERT INTO sesiones SELECT 'prueba',id,123 FROM personas",
            [],
        )?;
        Ok(())
    })?;
    let n: i64 = e.0.query_row(
        "SELECT count(*) FROM accesos WHERE huella='prueba'",
        [],
        |r| r.get(0),
    )?;
    assert_eq!(n, 1);
    let mut nadie = Escritor::abrir(&ruta, &[])?;
    assert!(nadie.ajustar("prueba", &json!(0)).is_err());
    Connection::open(&ruta)?.execute_batch("PRAGMA user_version=6")?;
    assert!(e.ajustar("prueba", &json!(0)).is_err());
    Ok(())
}

#[test]
fn cambio_de_disco_y_caida() -> Result<(), Error> {
    let tablas = &["escritorios", "sobrantes"];
    if std::env::var_os("PRUEBA_SIN_COMMIT").is_some() {
        let mut e = Escritor::abrir(Path::new("portal.db"), tablas)?;
        return e.cambiar_disco("e", "antes", "nuevo", 2, None, &|_| std::process::exit(19));
    }
    let d = preparar()?;
    let ruta = d.path().join("portal.db");
    let salida = Command::new(std::env::current_exe()?)
        .current_dir(d.path())
        .args(["--exact", "escritura::pruebas::cambio_de_disco_y_caida"])
        .env("PRUEBA_SIN_COMMIT", "1")
        .status()?;
    assert_eq!(salida.code(), Some(19));
    let mut e = Escritor::abrir(&ruta, tablas)?;
    let leer = || -> Result<(String, i64, String), Error> {
        let bd = Connection::open_with_flags(&ruta, OpenFlags::SQLITE_OPEN_READ_ONLY)?;
        Ok(bd.query_row("SELECT volumen,generacion,(SELECT volumen FROM sobrantes WHERE volumen IN ('antes','nuevo')) FROM escritorios WHERE id='e'",[],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?)))?)
    };
    let antes = ("antes".to_owned(), 1, "nuevo".to_owned());
    assert_eq!(leer()?, antes);
    assert!(
        e.cambiar_disco("e", "otro", "nuevo", 2, None, &|_| Ok(()))
            .is_err()
    );
    assert!(
        e.cambiar_disco("e", "antes", "nuevo", 2, None, &|t| {
            t.execute("DELETE FROM ajustes", [])?;
            Ok(())
        })
        .is_err()
    );
    assert_eq!(leer()?, antes);
    e.cambiar_disco("e", "antes", "nuevo", 2, None, &|_| {
        assert_eq!(leer()?, antes);
        Ok(())
    })?;
    assert_eq!(leer()?, ("nuevo".into(), 2, "antes".into()));
    Ok(())
}
