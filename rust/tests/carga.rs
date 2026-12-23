//! Mide tiempos y memoria: Cargo ejecuta cada programa de pruebas aparte, y aquí nada le quita procesador.
#[test]
fn carga_de_portadas() -> std::io::Result<()> {
    let salida = std::process::Command::new("python3")
        .args([
            "-B",
            "tests/portadas_solo.py",
            env!("CARGO_BIN_EXE_pupitre"),
        ])
        .arg("carga")
        .status()?;
    assert!(salida.success());
    Ok(())
}
