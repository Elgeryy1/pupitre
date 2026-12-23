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
fn paginas_de_entradas() -> std::io::Result<()> {
    probar("tests/paginas_entradas.py")
}

#[test]
fn ajustes_de_entradas() -> std::io::Result<()> {
    probar("tests/ajustes_entradas.py")
}

#[test]
fn fichas_de_entradas() -> std::io::Result<()> {
    probar("tests/fichas_entradas.py")
}

#[test]
fn lista_de_entradas() -> std::io::Result<()> {
    probar("tests/lista_entradas.py")
}

#[test]
fn compartir_webs_de_entradas() -> std::io::Result<()> {
    probar("tests/compartir_entradas.py")
}

#[test]
fn entrada_local() -> std::io::Result<()> {
    probar("tests/entrada.py")
}

#[test]
fn mi_cuenta() -> std::io::Result<()> {
    probar("tests/cuenta_solo.py")
}

#[test]
fn referencia_api_y_openapi() -> std::io::Result<()> {
    probar("tests/referencia_api.py")
}

#[test]
fn configuracion_de_acceso() -> std::io::Result<()> {
    probar("tests/configuracion_acceso.py")
}

#[test]
fn identidades_de_acceso() -> std::io::Result<()> {
    probar("tests/identidades_acceso.py")
}

#[test]
fn plazos_y_confirmacion_de_correo() -> std::io::Result<()> {
    probar("tests/plazos_correo.py")
}

#[test]
fn avisos_del_portal() -> std::io::Result<()> {
    probar("tests/avisos.py")
}

#[test]
fn inscripciones_y_claves() -> std::io::Result<()> {
    probar("tests/inscripciones.py")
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
fn ordenes_por_grupo() -> std::io::Result<()> {
    probar("tests/orden_grupo.py")
}

#[test]
fn miniaturas_de_escritorios() -> std::io::Result<()> {
    probar("tests/miniaturas.py")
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
fn estado_del_portal() -> std::io::Result<()> {
    probar("tests/estado_portal.py")
}

#[test]
fn consultas_con_clave_api() -> std::io::Result<()> {
    probar("tests/api_lectura.py")
}

#[test]
fn mudanzas_de_cuentas() -> std::io::Result<()> {
    probar("tests/mudanzas.py")
}

#[test]
fn direccion_publica_de_acceso() -> std::io::Result<()> {
    probar("tests/direccion_acceso.py")
}

#[test]
fn preparar_clase_del_portal() -> std::io::Result<()> {
    probar("tests/preparar_clase.py")
}

#[test]
fn alta_inicial_de_plantilla() -> std::io::Result<()> {
    probar("tests/alta_plantilla.py")
}

#[test]
fn recuperar_clave_con_ficha() -> std::io::Result<()> {
    probar("tests/recuperar_clave.py")
}

#[test]
fn prueba_de_correo_smtp() -> std::io::Result<()> {
    probar("tests/correo_smtp.py")
}

#[test]
fn https_con_certificado_externo() -> std::io::Result<()> {
    probar("tests/https_externo.py")
}

#[test]
fn https_con_autoridad_propia() -> std::io::Result<()> {
    probar("tests/https_propio.py")
}

#[test]
fn https_desde_puerto_http() -> std::io::Result<()> {
    probar("tests/https_paso.py")
}

#[test]
fn https_ficha_administrativa() -> std::io::Result<()> {
    probar("tests/https_ficha.py")
}

#[test]
fn acceso_metadatos_saml() -> std::io::Result<()> {
    probar("tests/saml_metadatos.py")
}

#[test]
fn acceso_correo_obligatorio() -> std::io::Result<()> {
    probar("tests/obligar_correo.py")
}

#[test]
fn acceso_ajustes_de_correo() -> std::io::Result<()> {
    probar("tests/ajustes_correo.py")
}

#[test]
fn acceso_baja_de_proveedor() -> std::io::Result<()> {
    probar("tests/baja_proveedor.py")
}

#[test]
fn acceso_guardar_proveedores() -> std::io::Result<()> {
    probar("tests/guardar_proveedor.py")
}

#[test]
fn acceso_guardar_saml() -> std::io::Result<()> {
    probar("tests/guardar_saml.py")
}

#[test]
fn acceso_probar_oidc() -> std::io::Result<()> {
    probar("tests/probar_oidc.py")
}

#[test]
fn acceso_probar_ldap() -> std::io::Result<()> {
    probar("tests/probar_ldap.py")
}

#[test]
fn acceso_probar_saml() -> std::io::Result<()> {
    probar("tests/probar_saml.py")
}

#[test]
fn envio_de_recuperacion() -> std::io::Result<()> {
    probar("tests/enviar_recuperacion.py")
}

#[test]
fn cambiar_correo_propio() -> std::io::Result<()> {
    probar("tests/cambiar_correo.py")
}
