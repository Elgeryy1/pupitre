//! Los datos entre Python y Rust. Cada caso va en su proceso: ver auditoria_datos.py.
use std::process::Command;

fn probar(caso: &str) {
    let salida = Command::new("python3")
        .args(["-B", "tests/auditoria_datos.py", env!("CARGO_BIN_EXE_pupitre"), caso])
        .status();
    assert!(salida.is_ok_and(|s| s.success()), "{caso}");
}
