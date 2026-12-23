/// Lo que este controlador no sabe hacer se compara en `motor/pruebas.rs`, con un libvirt de mentira.
#[test]
fn comparar_maquinas_con_python() -> std::io::Result<()> {
    let estado = std::process::Command::new("python3")
        .args(["-B", "tests/maquinas_libvirt.py", "libvirt"])
        .arg(env!("CARGO_BIN_EXE_pupitre"))
        .status()?;
    assert!(estado.success());
    Ok(())
}
