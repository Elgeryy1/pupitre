use std::process::Command;

#[test]
fn portal_sin_python() -> std::io::Result<()> {
    let salida = Command::new("python3")
        .args(["-B", "tests/solo.py", env!("CARGO_BIN_EXE_pupitre")])
        .status()?;
    assert!(salida.success());
    Ok(())
}

#[test]
fn copia_sin_sesiones() -> std::io::Result<()> {
    let salida = Command::new("python3")
        .args(["-B", "tests/autonomo.py", env!("CARGO_BIN_EXE_pupitre")])
        .status()?;
    assert!(salida.success());
    Ok(())
}
