use std::process::Command;

fn probar(parte: &str) -> std::io::Result<()> {
    let salida = Command::new("python3")
        .args([
            "-B",
            "tests/auditoria_altas.py",
            env!("CARGO_BIN_EXE_pupitre"),
            parte,
        ])
        .status()?;
    assert!(salida.success());
    Ok(())
}

#[test]
fn entregar_en_examen() -> std::io::Result<()> {
    probar("entregar_en_examen")
}

#[test]
fn recoger_en_examen() -> std::io::Result<()> {
    probar("recoger_en_examen")
}
