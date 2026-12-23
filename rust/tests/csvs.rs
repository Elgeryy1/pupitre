use pupitre::csvs::*;
use serde_json::{Value, json};
use std::process::Command;

#[test]
fn columnas_y_apellidos() -> Result<(), Problema> {
    let d = json!(
        "\u{feff}Nombre;Cognoms;gruppo;Categoría;último_acceso;creada\r\nAna;Gil Núñez;G;general;;\r\nEva Gil;gíl;;;;\n"
    );
    let r = leer(&d, &["nombre"], 200)?;
    assert_eq!(r[0].0, 2);
    assert_eq!(r[0].1["nombre"], "Ana Gil Núñez");
    assert_eq!(r[1].1["nombre"], "Eva Gil");
    assert_eq!(ignoradas(d.as_str().unwrap())?, ["gruppo"]);
    assert_eq!(cual(ROL, "  GESTIÓN "), Some("gestor"));
    let fila = leer(&json!("nombre;grupo\nAna Gil;1A;;\n"), &["nombre"], 200)?;
    assert_eq!(fila[0].1["grupo"], "1A");
    assert!(
        leer(
            &json!("nombre,grupo\nAna Gil,1A\nGil, Eva,1A\n"),
            &["nombre"],
            200
        )
        .unwrap_err()
        .0
        .contains("línea 3")
    );
    Ok(())
}

#[test]
fn exportar_sin_formulas() -> Result<(), Problema> {
    let datos = [
        "=1+1",
        "+3",
        "-3",
        "@x",
        "\tx",
        "bien",
        "co\"mi;lla",
        "\nx",
        "\rx",
        "ana\ngil",
    ];
    let filas = datos
        .iter()
        .map(|t| vec![Some(t.to_string())])
        .collect::<Vec<_>>();
    let t = escribir(&["nombre".into()], &filas);
    assert_eq!(t.matches("\"'").count(), 7);
    assert!(t.contains("\"co\"\"mi;lla\""));
    let r = leer(&json!(t), &["nombre"], 200)?;
    assert_eq!(r[0].1["nombre"], "=1+1");
    assert_eq!(r[1].1["nombre"], "+3");
    assert_eq!(r[2].1["nombre"], "-3");
    assert_eq!(r[3].1["nombre"], "@x");
    assert_eq!(r[4].1["nombre"], "'\tx");
    assert_eq!(r[7].1["nombre"], "'\nx");
    assert_eq!(r[8].1["nombre"], "'\rx");
    assert_eq!(r[9].1["nombre"], "ana\ngil");
    assert_eq!(
        leer(&json!("nombre\n'hola\n"), &["nombre"], 200)?[0].1["nombre"],
        "'hola"
    );
    let py = Command::new("python3")
        .args([
            "-B",
            "-c",
            r#"
from vdi.csvs import escribir
import sys
sys.stdout.buffer.write(escribir(['nombre'],[[x] for x in sys.argv[1:]]).encode())
"#,
        ])
        .args(datos)
        .current_dir("..")
        .output()
        .unwrap();
    assert!(py.status.success());
    assert_eq!(t.as_bytes(), py.stdout);
    Ok(())
}

#[test]
fn topes() {
    for d in [
        json!(""),
        json!("hola"),
        json!("nombre\n\"Ana"),
        json!(7),
        json!("nombre,name\nAna,Ana"),
        json!("nombre\n\n"),
        json!("nombre\n\0"),
        json!(format!("nombre\n{}", "a".repeat(131073))),
        json!(format!("nombre\n{}", "Ana\n".repeat(201))),
        json!("x".repeat(200001)),
    ] {
        assert_eq!(leer(&d, &["nombre"], 200).unwrap_err().1, 400);
    }
    for s in ["\u{feff}", "\u{feff}\r\n  ", "\u{feff}\u{feff}\t"] {
        assert_eq!(
            leer(&json!(s), &["nombre"], 200).unwrap_err(),
            Problema("El archivo está vacío.".into(), 400)
        );
        assert_eq!(
            ignoradas(s).unwrap_err(),
            Problema("El archivo está vacío.".into(), 400)
        );
    }
    let muchas = format!("nombre;{};{}\nAna\n", "ñ".repeat(70), "x;".repeat(30));
    let columnas = ignoradas(&muchas).unwrap();
    assert_eq!((columnas.len(), columnas[0].chars().count()), (20, 40));
}

#[test]
fn comparar_lector() {
    let py = Command::new("python3")
        .current_dir("..")
        .args([
            "-B",
            "-c",
            r#"
import random,json
from vdi import csvs
from vdi.almacen import Problema
r=random.Random(222)
salida=[]
for i in range(1500):
    sep=r.choice([';',',','\t'])
    s='Nombre'+sep+'grupo'+sep+'cosas\r\n'+''.join(r.choices('a ñ"b\r\n;,\t=',k=r.randrange(1,60)))
    try: dato=[csvs.leer(s,['nombre']),csvs.ignoradas(s)]
    except Problema as e: dato=[e.codigo,str(e)]
    salida.append([s,dato])
print(json.dumps(salida))
"#,
        ])
        .output()
        .unwrap();
    assert!(py.status.success());
    let casos: Vec<(String, Value)> = serde_json::from_slice(&py.stdout).unwrap();
    assert_eq!(casos.len(), 1500);
    for (s, esperado) in casos {
        let dato = match leer(&json!(s), &["nombre"], 200) {
            Ok(r) => json!([r, ignoradas(&s).unwrap()]),
            Err(Problema(e, c)) => json!([c, e]),
        };
        assert_eq!(dato, esperado, "{s:?}");
    }
}

#[test]
fn desempate_separadores_y_retornos() -> Result<(), Problema> {
    let con_punto_coma = "nombre;grupo,rol\tactiva\nAna;1A,alumno\tsi\n";
    let r = leer(&json!(con_punto_coma), &["nombre"], 200)?;
    assert_eq!(r[0].1["nombre"], "Ana");
    assert_eq!(ignoradas(con_punto_coma)?, ["grupo,rol\tactiva"]);

    let con_coma = "nombre,grupo\trol\nAna,1A\talumno\n";
    let r = leer(&json!(con_coma), &["nombre"], 200)?;
    assert_eq!(r[0].1["nombre"], "Ana");
    assert_eq!(ignoradas(con_coma)?, ["grupo\trol"]);

    let r = leer(&json!("nombre\r\r\nAna\r\r\nEva\r\r"), &["nombre"], 200)?;
    assert_eq!((r[0].0, r[0].1["nombre"].as_str()), (2, "Ana"));
    assert_eq!((r[1].0, r[1].1["nombre"].as_str()), (3, "Eva"));
    assert_eq!(
        leer(&json!("nombre\rAna\n"), &["nombre"], 200)
            .unwrap_err()
            .1,
        400
    );

    let r = leer(
        &json!("nombre;apellidos\n;Gil\nAna;\n"),
        &["nombre"],
        200,
    )?;
    assert_eq!(r[0].1["nombre"], "");
    assert_eq!(r[1].1["nombre"], "Ana");
    Ok(())
}
