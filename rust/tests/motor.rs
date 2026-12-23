#[test]
fn comparar_controlador_de_prueba() -> std::io::Result<()> {
    let estado = std::process::Command::new("python3")
        .args(["-B", "tests/motor.py", env!("CARGO_BIN_EXE_pupitre")])
        .status()?;
    assert!(estado.success());
    Ok(())
}
