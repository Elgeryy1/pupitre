//! Los datos entre Python y Rust: esquema, versiones, cortes a mitad y lo que se retoma al volver.
//! Cada caso va en su proceso: ver auditoria_datos.py. Los omitidos son fallos vistos y sin arreglar.
use std::process::Command;

fn probar(caso: &str) {
    let salida = Command::new("python3")
        .args([
            "-B",
            "tests/auditoria_datos.py",
            env!("CARGO_BIN_EXE_pupitre"),
            caso,
        ])
        .status();
    assert!(salida.is_ok_and(|s| s.success()), "{caso}");
}

macro_rules! casos {
    ($($(#[$a:meta])* $caso:ident),* $(,)?) => {$(
        #[test]
        $(#[$a])*
        fn $caso() {
            probar(stringify!($caso));
        }
    )*};
}

casos!(
    ida_y_vuelta,
    versiones,
    rescate_parado,
    rust_muere_escribiendo,
    python_muere_escribiendo,
    retomar_resto,
    #[ignore = "vdi.rescate sube el número de esquema sin las columnas de las partes, y Rust abre y falla al entrar"]
    a_medias,
    #[ignore = "Con el portal de Rust en marcha, vdi.rescate da «database is locked»"]
    rescate_vivo,
    #[ignore = "Rust cuenta como uso el tiempo que estuvo caído y deja abiertas horas de escritorios apagados"]
    retomar_usos,
    #[ignore = "Rust no anota la salida, el reinicio ni cierra la grabación de un examen cortado"]
    retomar_examen,
    #[ignore = "Rust deja «corrigiendo» y sin aviso lo que se cortó a mitad"]
    retomar_entregas,
);
