use std::process::Command;

#[test]
fn proceso_frente_a_python() -> std::io::Result<()> {
    let resultado = Command::new("python3")
        .args([
            "-B",
            "tests/conmutador.py",
            env!("CARGO_BIN_EXE_conmutador"),
        ])
        .status()?;
    assert!(resultado.success());
    Ok(())
}

#[test]
fn seleccion_y_reinicio_desde_redes() -> std::io::Result<()> {
    let resultado = Command::new("python3")
        .args(["-B", "tests/redes.py", env!("CARGO_BIN_EXE_conmutador")])
        .status()?;
    assert!(resultado.success());
    Ok(())
}
