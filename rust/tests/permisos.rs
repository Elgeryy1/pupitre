use pupitre::permisos::*;
use rusqlite::Connection;
use serde_json::{Value, json};
use std::io::Write;
use std::process::{Command, Stdio};

const DATOS: &str = "
INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,creado,categoria) VALUES
(1,'admin','Admin','','admin','',0,'general'),
(2,'doc','Doc','','docente','',0,'general'),
(3,'ges','Ges','','gestor','',0,'general'),
(4,'a','A','G1','alumno','',0,'general'),
(5,'b','B','G2','alumno','',0,'general'),
(6,'c','C','G1','alumno','',0,'otra'),
(7,'doc2','Doc2','','docente','',0,'general'),
(8,'ges2','Ges2','','gestor','',0,'general');
INSERT INTO docencia VALUES(2,'G1'),(7,'Refuerzo');
INSERT INTO secundarios VALUES(4,'Refuerzo'),(5,'Refuerzo'),(6,'G2');
INSERT INTO compartido VALUES ('plantilla','a','todos',''),('plantilla','b','rol','gestor'),
('plantilla','c','categoria','otra'),('plantilla','d','grupo','general/Refuerzo'),
('plantilla','e','persona','4'),('plantilla','f','grupo','general/G1');
";

fn base() -> (Connection, Vec<Persona>, Value, Value) {
    let mut cmd = Command::new("python3")
        .args(["-B", "tests/permisos.py"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    cmd.stdin
        .take()
        .unwrap()
        .write_all(DATOS.as_bytes())
        .unwrap();
    let r = cmd.wait_with_output().unwrap();
    assert!(r.status.success());
    let (sql, personas, res, casos): (String, Vec<Persona>, Value, Value) =
        serde_json::from_slice(&r.stdout).unwrap();
    let bd = Connection::open_in_memory().unwrap();
    bd.execute_batch(&sql).unwrap();
    bd.execute_batch(DATOS).unwrap();
    (bd, personas, res, casos)
}

#[test]
fn alcance_y_grupos() -> rusqlite::Result<()> {
    let (bd, personas, res, _) = base();
    for (i, p) in personas.iter().enumerate() {
        let ve = personas
            .iter()
            .map(|q| p.alcanza(&bd, q.id))
            .collect::<rusqlite::Result<Vec<_>>>()?;
        let manda = personas
            .iter()
            .map(|q| p.manda_sobre(&bd, q))
            .collect::<rusqlite::Result<Vec<_>>>()?;
        let recursos = ["a", "b", "c", "d", "e", "f", "g"]
            .iter()
            .map(|k| p.accesible(&bd, "plantilla", k, Some(2)))
            .collect::<rusqlite::Result<Vec<_>>>()?;
        assert_eq!(
            json!({"ve":ve,"manda":manda,"grupos":grupos_de(&bd,p.id)?,"lleva":p.grupos_que_lleva(&bd)?,"recursos":recursos}),
            res[i]
        );
        assert!(!p.alcanza(&bd, 9999)?);
        assert!(!p.lleva_grupo(&bd, "general/")?);
    }
    assert!(personas[3].accesible(&bd, "plantilla", "d", None)?);
    assert!(!personas[6].alcanza(&bd, 4)?);
    assert!(!personas[2].manda_sobre(&bd, &personas[7])?);
    assert!(personas[1].manda_sobre(&bd, &personas[3])?);
    Ok(())
}

#[test]
fn comparar_cambios() {
    let (mut bd, _, _, casos) = base();
    let casos = casos.as_array().unwrap();
    assert_eq!(casos.len(), 96);
    for c in casos {
        let p: Persona = serde_json::from_value(c[0].clone()).unwrap();
        let r = match compartir(&mut bd, &p, "red", "r", &c[1]) {
            Ok(()) => json!([200, ""]),
            Err(Error::Problema(texto, codigo)) => json!([codigo, texto]),
            Err(e) => panic!("{e:?}"),
        };
        assert_eq!(r, c[2]);
        assert_eq!(json!(compartido_con(&bd, "red", "r").unwrap()), c[3]);
    }
}

#[test]
fn al_cambiar_categoria() -> Result<(), Error> {
    let (mut bd, p, _, _) = base();
    bd.execute_batch("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('tt','T','t','lista',0,2),('aa','A','a','lista',0,1);
        CREATE TABLE medios(id TEXT PRIMARY KEY,dueno INTEGER); INSERT INTO medios VALUES('mm',2);")?;
    let lista = json!([{"con":"categoria","valor":"general"},{"con":"grupo","valor":"general/G1"},{"con":"persona","valor":4}]);
    for (t, o) in [("plantilla", "tt"), ("plantilla", "aa"), ("medio", "mm")] {
        compartir(&mut bd, &p[0], t, o, &lista)?;
        assert!(p[3].accesible(&bd, t, o, None)?);
    }
    dejar_de_compartir(&bd, "plantilla", "plantillas", 2, "general")?;
    dejar_de_compartir(&bd, "medio", "medios", 2, "general")?;
    assert!(!p[3].accesible(&bd, "plantilla", "tt", None)?);
    assert!(!p[3].accesible(&bd, "medio", "mm", None)?);
    assert!(p[3].accesible(&bd, "plantilla", "aa", None)?);
    Ok(())
}

#[test]
fn no_perder_lo_anterior() -> Result<(), Error> {
    let (mut bd, p, _, _) = base();
    let antes = json!([{"con":"todos"},{"con":"grupo","valor":"general/G2"}]);
    compartir(&mut bd, &p[0], "medio", "x", &antes)?;
    compartir(&mut bd, &p[1], "medio", "x", &antes)?;
    let guardado = compartido_con(&bd, "medio", "x")?;
    let lista = Value::Array(vec![json!({"con":"todos"}); 501]);
    assert!(matches!(
        compartir(&mut bd, &p[0], "medio", "x", &lista),
        Err(Error::Problema(_, 400))
    ));
    bd.execute_batch("CREATE TRIGGER interrumpir BEFORE INSERT ON compartido BEGIN SELECT RAISE(ABORT,'fallo'); END;")?;
    assert!(matches!(
        compartir(&mut bd, &p[0], "medio", "x", &json!([{"con":"todos"}])),
        Err(Error::Base(_))
    ));
    assert_eq!(compartido_con(&bd, "medio", "x")?, guardado);
    Ok(())
}

#[test]
fn compartir_con_digitos_unicode_y_dejar_multibyte() -> Result<(), Error> {
    let (mut bd, p, _, _) = base();
    assert!(matches!(
        compartir(
            &mut bd,
            &p[1],
            "medio",
            "u",
            &json!([{"con":"persona","valor":"١"}])
        ),
        Err(Error::Problema(_, 403))
    ));
    assert!(compartido_con(&bd, "medio", "u")?.is_empty());

    let cat = "informática-ñandú";
    let grupo = format!("{cat}/G1");
    let otro = format!("{cat}2/G1");
    bd.execute_batch("INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno) VALUES('mu','M','m','lista',0,2);")?;
    bd.execute(
        "INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,creado,categoria) VALUES(9,'u9','U9','G1','alumno','',0,?1)",
        [cat],
    )?;
    let lista = json!([
        {"con":"categoria","valor":cat},
        {"con":"grupo","valor":grupo},
        {"con":"grupo","valor":otro},
        {"con":"persona","valor":9},
        {"con":"categoria","valor":"otra"}
    ]);
    compartir(&mut bd, &p[0], "plantilla", "mu", &lista)?;
    dejar_de_compartir(&bd, "plantilla", "plantillas", 2, cat)?;
    assert_eq!(
        compartido_con(&bd, "plantilla", "mu")?,
        vec![
            Destino {
                con: "categoria".into(),
                valor: "otra".into(),
            },
            Destino {
                con: "grupo".into(),
                valor: otro,
            },
        ]
    );
    Ok(())
}
