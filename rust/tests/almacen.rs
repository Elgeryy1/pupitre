/// El contenido de los discos se compara en `motor/almacen.rs`, porque este controlador no lo admite.
#[test]
fn comparar_discos_con_python() -> std::io::Result<()> {
    let estado = std::process::Command::new("python3")
        .args(["-B", "tests/almacen_libvirt.py", "libvirt"])
        .arg(env!("CARGO_BIN_EXE_pupitre"))
        .status()?;
    assert!(estado.success());
    Ok(())
}
