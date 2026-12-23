#[test]
fn definiciones_frente_a_python() -> std::io::Result<()> {
    let estado = std::process::Command::new("python3")
        .args(["-B", "tests/comparar_xml.py", env!("CARGO_BIN_EXE_pupitre")])
        .status()?;
    assert!(estado.success());
    Ok(())
}
