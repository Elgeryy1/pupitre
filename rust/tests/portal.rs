use std::process::Command;

#[test]
fn portal_con_motor_simulado() {
    let salida = Command::new("python3")
        .args(["-B", "tests/portal.py", env!("CARGO_BIN_EXE_pupitre")])
        .status()
        .unwrap();
    assert!(salida.success());
}
