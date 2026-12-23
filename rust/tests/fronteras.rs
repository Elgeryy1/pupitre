use std::process::Command;

fn probar(parte: &str) {
    let salida = Command::new("python3")
        .args([
            "-B",
            "tests/fronteras.py",
            env!("CARGO_BIN_EXE_pupitre"),
            parte,
        ])
        .status()
        .unwrap();
    assert!(salida.success());
}

#[test]
fn archivos_como_python() {
    probar("archivos");
}

#[test]
fn paso_rechaza_destinos_sin_camino() {
    probar("paso");
}

#[test]
fn proxy_sin_contrabando() {
    probar("proxy");
}
