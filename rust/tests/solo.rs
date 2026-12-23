use std::process::Command;

fn probar(archivo: &str) -> std::io::Result<()> {
    let salida = Command::new("python3")
        .args(["-B", archivo, env!("CARGO_BIN_EXE_pupitre")])
        .status()?;
    assert!(salida.success());
    Ok(())
}

#[test]
fn portal_sin_python() -> std::io::Result<()> {
    probar("tests/solo.py")
}

#[test]
fn copia_sin_sesiones() -> std::io::Result<()> {
    probar("tests/autonomo.py")
}

#[test]
fn entrada_local() -> std::io::Result<()> {
    probar("tests/entrada.py")
}

#[test]
fn cuentas_y_contrasenas() -> std::io::Result<()> {
    probar("tests/personas.py")
}

#[test]
fn categorias_y_grupos() -> std::io::Result<()> {
    probar("tests/grupos.py")
}

#[test]
fn sesiones_y_cuotas() -> std::io::Result<()> {
    probar("tests/gestion.py")
}

#[test]
fn ver_como_otra_persona() -> std::io::Result<()> {
    probar("tests/suplencias.py")
}

#[test]
fn importar_cuentas() -> std::io::Result<()> {
    probar("tests/importar.py")
}

#[test]
fn horas_de_uso() -> std::io::Result<()> {
    probar("tests/uso.py")
}

#[test]
fn recuperar_borrado() -> std::io::Result<()> {
    probar("tests/bajas.py")
}

#[test]
fn bajas_de_cuentas() -> std::io::Result<()> {
    probar("tests/despedir.py")
}

#[test]
fn baja_de_categoria() -> std::io::Result<()> {
    probar("tests/retirar_categoria.py")
}

#[test]
fn papelera() -> std::io::Result<()> {
    probar("tests/papelera.py")
}

#[test]
fn plantillas() -> std::io::Result<()> {
    probar("tests/plantillas.py")
}

#[test]
fn temporales() -> std::io::Result<()> {
    probar("tests/temporales.py")
}

#[test]
fn ordenes_de_escritorios() -> std::io::Result<()> {
    probar("tests/ordenes.py")
}

#[test]
fn discos_y_puntos() -> std::io::Result<()> {
    probar("tests/discos.py")
}

#[test]
fn crear_escritorios() -> std::io::Result<()> {
    probar("tests/crear.py")
}

#[test]
fn recursos_y_reservas() -> std::io::Result<()> {
    probar("tests/recursos.py")
}

#[test]
fn horarios_y_fin_de_reservas() -> std::io::Result<()> {
    probar("tests/horarios_solo.py")
}

#[test]
fn avisos_y_limites() -> std::io::Result<()> {
    probar("tests/avisos.py")
}

#[test]
fn inscripciones_y_claves() -> std::io::Result<()> {
    probar("tests/inscripciones.py")
}

#[test]
fn ayuda_mensajes_y_asistencia() -> std::io::Result<()> {
    probar("tests/aula_solo.py")
}

#[test]
fn tareas() -> std::io::Result<()> {
    probar("tests/tareas_solo.py")
}

#[test]
fn redes_y_ficha_del_escritorio() -> std::io::Result<()> {
    probar("tests/redes_solo.py")
}

#[test]
fn despliegues() -> std::io::Result<()> {
    probar("tests/despliegues.py")
}

#[test]
fn mudanzas_de_cuentas() -> std::io::Result<()> {
    probar("tests/mudanzas.py")
}

#[test]
fn manual_y_bienvenida() -> std::io::Result<()> {
    probar("tests/manual.py")
}

#[test]
fn versiones_y_espacio() -> std::io::Result<()> {
    probar("tests/plantillas_solo.py")
}

#[test]
fn estado_del_servidor() -> std::io::Result<()> {
    probar("tests/servidor_solo.py")
}

#[test]
fn archivos_de_las_tareas() -> std::io::Result<()> {
    probar("tests/tareas_archivos.py")
}

#[test]
fn aula_en_directo() -> std::io::Result<()> {
    probar("tests/directo_solo.py")
}

#[test]
fn conmutador_y_enchufes() -> std::io::Result<()> {
    probar("tests/enchufes_solo.py")
}

#[test]
fn copias_de_seguridad() -> std::io::Result<()> {
    probar("tests/copias_solo.py")
}

#[test]
fn portadas_de_las_plantillas() -> std::io::Result<()> {
    probar("tests/portadas_solo.py")
}
