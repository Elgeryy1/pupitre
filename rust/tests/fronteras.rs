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

#[test]
fn websocket_cortado_no_se_queda() {
    probar("mudo");
}

#[test]
fn sin_descriptores_no_se_muere() {
    probar("lleno");
}

#[test]
fn detras_de_un_proxy_como_python() {
    probar("tras_proxy");
}
