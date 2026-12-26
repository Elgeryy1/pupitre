use std::process::Command;

fn probar(archivo: &str) -> std::io::Result<()> {
    partes(archivo, &[])
}

/// Solo esas partes, para repartir una prueba larga.
fn partes(archivo: &str, partes: &[&str]) -> std::io::Result<()> {
    let salida = Command::new("python3")
        .args(["-B", archivo, env!("CARGO_BIN_EXE_pupitre")])
        .args(partes)
        .status()?;
    assert!(salida.success());
    Ok(())
}

#[test]
fn bases_anteriores() -> std::io::Result<()> {
    probar("tests/migrar.py")
}

#[test]
fn equipos_y_medios() -> std::io::Result<()> {
    probar("tests/equipos_solo.py")
}

#[test]
fn limpieza_de_lo_que_no_se_usa() -> std::io::Result<()> {
    probar("tests/desuso_solo.py")
}

#[test]
fn portal_sin_python() -> std::io::Result<()> {
    probar("tests/solo.py")
}

#[test]
fn conexiones_y_apagado() -> std::io::Result<()> {
    probar("tests/conexiones.py")
}

#[test]
fn asistente_a_la_vista() -> std::io::Result<()> {
    probar("tests/asistente_a_la_vista.py")
}

#[test]
fn temporal_en_examen() -> std::io::Result<()> {
    probar("tests/temporal_en_examen.py")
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
fn como_servicio() -> std::io::Result<()> {
    probar("tests/servicio_solo.py")
}

#[test]
fn mudanzas_con_directorio() -> std::io::Result<()> {
    probar("tests/mudanzas_ldap.py")
}

#[test]
fn windows_por_su_cuenta() -> std::io::Result<()> {
    probar("tests/windows_ciclo.py")
}

#[test]
fn historial_al_volver() -> std::io::Result<()> {
    probar("tests/historial_fondo.py")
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
fn suspender_y_recuperar() -> std::io::Result<()> {
    probar("tests/suspender_solo.py")
}

#[test]
fn ordenes_por_grupo() -> std::io::Result<()> {
    probar("tests/orden_grupo.py")
}

#[test]
fn ordenes_a_los_marcados() -> std::io::Result<()> {
    probar("tests/marcados.py")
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
fn historia_de_un_escritorio() -> std::io::Result<()> {
    probar("tests/historia_solo.py")
}

#[test]
fn crear_escritorios() -> std::io::Result<()> {
    probar("tests/crear.py")
}

#[test]
fn conductor_y_copiloto() -> std::io::Result<()> {
    probar("tests/copiloto_solo.py")
}

#[test]
fn recursos_y_reservas() -> std::io::Result<()> {
    probar("tests/recursos.py")
}

#[test]
fn arranque_por_tandas() -> std::io::Result<()> {
    probar("tests/tandas_solo.py")
}

#[test]
fn horarios_y_fin_de_reservas() -> std::io::Result<()> {
    probar("tests/horarios_solo.py")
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
fn redes_del_centro() -> std::io::Result<()> {
    probar("tests/redes_centro_solo.py")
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
fn por_que_se_paro() -> std::io::Result<()> {
    probar("tests/paradas.py")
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
fn tinta_encima() -> std::io::Result<()> {
    probar("tests/tinta_solo.py")
}

#[test]
fn visores_y_enlaces() -> std::io::Result<()> {
    probar("tests/visores_solo.py")
}

#[test]
fn taller_de_averias() -> std::io::Result<()> {
    probar("tests/taller_solo.py")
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
fn avisos_y_limites() -> std::io::Result<()> {
    probar("tests/avisos.py")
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
    let todo = "permisos cerrado topes cortes caida limpieza denegados";
    partes(
        "tests/portadas_solo.py",
        &todo.split(' ').collect::<Vec<_>>(),
    )
}

#[test]
fn imagenes_de_las_portadas_1() -> std::io::Result<()> {
    partes("tests/portadas_solo.py", &["imagenes/0/3"])
}

#[test]
fn imagenes_de_las_portadas_2() -> std::io::Result<()> {
    partes("tests/portadas_solo.py", &["imagenes/1/3"])
}

#[test]
fn imagenes_de_las_portadas_3() -> std::io::Result<()> {
    partes("tests/portadas_solo.py", &["imagenes/2/3"])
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
fn https_recarga_en_caliente() -> std::io::Result<()> {
    probar("tests/https_recarga.py")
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

#[test]
fn reparto_y_recogida() -> std::io::Result<()> {
    probar("tests/reparto_solo.py")
}

#[test]
fn guardia_de_empresa() -> std::io::Result<()> {
    probar("tests/guardia_solo.py")
}

#[test]
fn partes_del_estado() -> std::io::Result<()> {
    probar("tests/estado_partes.py")
}

#[test]
fn acceso_entrar_oidc() -> std::io::Result<()> {
    probar("tests/entrar_oidc.py")
}

#[test]
fn acceso_entrar_saml() -> std::io::Result<()> {
    probar("tests/entrar_saml.py")
}

#[test]
fn acceso_ataques_saml() -> std::io::Result<()> {
    probar("tests/ataques_saml.py")
}

#[test]
fn acceso_salir_saml() -> std::io::Result<()> {
    probar("tests/salir_saml.py")
}

#[test]
fn acceso_entrar_ldap() -> std::io::Result<()> {
    probar("tests/entrar_ldap.py")
}

#[test]
fn acceso_variantes_firma() -> std::io::Result<()> {
    probar("tests/variantes_firma.py")
}

#[test]
fn acceso_carreras_externas() -> std::io::Result<()> {
    probar("tests/carreras_externas.py")
}

#[test]
fn programas_de_escritorio() -> std::io::Result<()> {
    probar("tests/programas_solo.py")
}

#[test]
fn pantalla_y_sonido() -> std::io::Result<()> {
    probar("tests/pantalla_solo.py")
}

#[test]
fn windows_y_controladores() -> std::io::Result<()> {
    probar("tests/windows_solo.py")
}

#[test]
fn cuidado_del_servidor() -> std::io::Result<()> {
    probar("tests/cuidado_solo.py")
}

#[test]
fn asistente_ia() -> std::io::Result<()> {
    probar("tests/asistente_solo.py")
}

#[test]
fn entradas_web() -> std::io::Result<()> {
    probar("tests/entradas_web.py")
}

#[test]
fn entradas_rdp() -> std::io::Result<()> {
    probar("tests/entradas_rdp.py")
}

#[test]
fn entradas_ssh() -> std::io::Result<()> {
    partes(
        "tests/entradas_ssh.py",
        &["quien", "dentro", "nombres", "topes"],
    )
}

#[test]
fn entradas_corte() -> std::io::Result<()> {
    probar("tests/entradas_corte.py")
}

#[test]
fn entradas_ssh_calla() -> std::io::Result<()> {
    partes("tests/entradas_ssh.py", &["calla"])
}

#[test]
fn entradas_examen() -> std::io::Result<()> {
    probar("tests/entradas_examen.py")
}

#[test]
fn claves_de_api() -> std::io::Result<()> {
    partes("tests/api_claves.py", &["matriz", "cuentas", "efectos"])
}

#[test]
fn claves_de_api_abiertas() -> std::io::Result<()> {
    partes("tests/api_claves.py", &["abiertas"])
}

#[test]
fn moodle() -> std::io::Result<()> {
    probar("tests/moodle_solo.py")
}

#[test]
fn examen_rutas() -> std::io::Result<()> {
    partes(
        "tests/examen_solo.py",
        &["permisos", "datos", "gestion", "practicas", "sin_apuntar"],
    )
}

#[test]
fn examen_ciclo() -> std::io::Result<()> {
    partes("tests/examen_solo.py", &["ciclo", "sin_punto", "abiertas"])
}

#[test]
fn examen_grabacion() -> std::io::Result<()> {
    partes("tests/examen_solo.py", &["video", "graba"])
}

#[test]
fn practicas() -> std::io::Result<()> {
    probar("tests/practicas_solo.py")
}

#[test]
fn datos_distintos_por_persona() -> std::io::Result<()> {
    probar("tests/datos_distintos.py")
}

#[test]
fn claves_de_api_caducadas() -> std::io::Result<()> {
    partes("tests/api_claves.py", &["limpieza"])
}

#[test]
fn motor_ordenes() -> std::io::Result<()> {
    partes("tests/motor_solo.py", &["ordenes"])
}

#[test]
fn motor_caida() -> std::io::Result<()> {
    partes("tests/motor_solo.py", &["caida"])
}

#[test]
fn motor_examen() -> std::io::Result<()> {
    partes("tests/motor_solo.py", &["examen"])
}

#[test]
fn motor_plantillas() -> std::io::Result<()> {
    partes("tests/motor_solo.py", &["plantillas"])
}

#[test]
fn motor_entrega() -> std::io::Result<()> {
    partes("tests/motor_solo.py", &["entrega"])
}

#[test]
fn motor_altas() -> std::io::Result<()> {
    partes("tests/motor_solo.py", &["altas"])
}

#[test]
fn almacenaje_sin_sitio() -> std::io::Result<()> {
    probar("tests/regresion_almacenaje.py")
}

#[test]
fn cuidado_segundo_plano() -> std::io::Result<()> {
    probar("tests/cuidado_fondo.py")
}

#[test]
fn entregas_resto() -> std::io::Result<()> {
    partes(
        "tests/entregas_resto.py",
        &[
            "entregar_ver_y_comprobar",
            "plazos_sustitucion_y_reabierta",
            "vencimiento_automatico",
            "caducidad_y_caidas",
        ],
    )
}

#[test]
fn entregas_sin_parar_el_portal() -> std::io::Result<()> {
    partes("tests/entregas_resto.py", &["sin_parar_el_portal"])
}

#[test]
fn entregas_parada_a_medias() -> std::io::Result<()> {
    partes("tests/entregas_resto.py", &["parada_a_medias"])
}

#[test]
fn rescate_por_consola() -> std::io::Result<()> {
    probar("tests/rescate_cli.py")
}

#[test]
fn copias_por_consola() -> std::io::Result<()> {
    probar("tests/copias_cli.py")
}

#[test]
fn restaurar_por_consola() -> std::io::Result<()> {
    probar("tests/restaurar_cli.py")
}

#[test]
fn volver_a_la_anterior() -> std::io::Result<()> {
    probar("tests/volver.py")
}

#[test]
fn volver_a_la_anterior_en_contenedores() -> std::io::Result<()> {
    probar("tests/volver_contenedores.py")
}

#[test]
fn actualizar_por_consola() -> std::io::Result<()> {
    probar("tests/actualizar_cli.py")
}

#[test]
fn cambio_de_version() -> std::io::Result<()> {
    partes(
        "tests/actualizar_cambio.py",
        &[
            "buena_solo_tres_y_volver",
            "volver_perdiendo_lo_nuevo",
            "rota_vuelve_con_su_base",
            "archivos",
        ],
    )
}

#[test]
fn cambio_de_version_a_medias() -> std::io::Result<()> {
    partes(
        "tests/actualizar_cambio.py",
        &[
            "corte_de_luz",
            "no_se_corta_a_mitad",
            "lo_que_no_se_acepta",
            "no_se_deja_parar",
        ],
    )
}

#[test]
fn cambio_de_version_que_no_contesta() -> std::io::Result<()> {
    partes(
        "tests/actualizar_cambio.py",
        &["un_error_no_es_una_respuesta"],
    )
}

#[test]
fn regresion_recursos_ocultos() -> std::io::Result<()> {
    partes("tests/regresion_recursos.py", &["ocultos"])
}

#[test]
fn regresion_recursos_a_la_vez() -> std::io::Result<()> {
    partes("tests/regresion_recursos.py", &["a_la_vez"])
}

#[test]
fn regresion_recursos_cadena() -> std::io::Result<()> {
    partes("tests/regresion_recursos.py", &["cadena"])
}

#[test]
fn regresion_recursos_persona() -> std::io::Result<()> {
    partes("tests/regresion_recursos.py", &["persona"])
}

#[test]
fn regresion_acceso() -> std::io::Result<()> {
    probar("tests/regresion_acceso.py")
}

#[test]
fn motor_medios() -> std::io::Result<()> {
    partes("tests/motor_medios.py", &["discos", "medios", "caida"])
}

#[test]
fn motor_copias() -> std::io::Result<()> {
    partes("tests/motor_copias.py", &["copias"])
}

#[test]
fn motor_comprobacion() -> std::io::Result<()> {
    partes("tests/motor_copias.py", &["comprobacion"])
}

#[test]
fn motor_caida_copiando() -> std::io::Result<()> {
    partes("tests/motor_copias.py", &["caida"])
}

#[test]
fn motor_imagenes() -> std::io::Result<()> {
    partes("tests/motor_pantalla.py", &["imagenes"])
}

#[test]
fn motor_caminos() -> std::io::Result<()> {
    partes("tests/motor_pantalla.py", &["caminos"])
}

#[test]
fn servidor_nuevo() -> std::io::Result<()> {
    partes("tests/puesta_solo.py", &["nueva"])
}

#[test]
fn servidor_nuevo_con_libvirt() -> std::io::Result<()> {
    partes("tests/puesta_solo.py", &["libvirt"])
}

#[test]
fn servidor_nuevo_negativas() -> std::io::Result<()> {
    partes("tests/puesta_solo.py", &["negativas"])
}

#[test]
fn servidor_nuevo_interrumpido() -> std::io::Result<()> {
    partes("tests/puesta_solo.py", &["cortes"])
}

#[test]
fn ordenes_de_instalacion() -> std::io::Result<()> {
    probar("tests/instalar_cli.py")
}

#[test]
fn atascados_en_este_paso() -> std::io::Result<()> {
    probar("tests/atascados_solo.py")
}

#[test]
fn atrasados() -> std::io::Result<()> {
    probar("tests/atrasados_solo.py")
}

#[test]
fn por_que_no_me_va() -> std::io::Result<()> {
    probar("tests/diagnostico_solo.py")
}

#[test]
fn informe_mensual() -> std::io::Result<()> {
    probar("tests/informe_solo.py")
}

#[test]
fn cierre_de_curso() -> std::io::Result<()> {
    probar("tests/cierre_solo.py")
}

#[test]
fn efecto_de_los_borrados() -> std::io::Result<()> {
    probar("tests/efecto_solo.py")
}

#[test]
fn aviso_al_quitar_un_recurso() -> std::io::Result<()> {
    probar("tests/quitar_recurso_solo.py")
}

#[test]
fn maquinas_minimas() -> std::io::Result<()> {
    probar("tests/minimas_solo.py")
}

#[test]
fn carrera_en_directo() -> std::io::Result<()> {
    probar("tests/carrera_solo.py")
}

#[test]
fn cabe_la_clase() -> std::io::Result<()> {
    probar("tests/cabe_solo.py")
}

#[test]
fn factura_de_mentira() -> std::io::Result<()> {
    probar("tests/factura_solo.py")
}

#[test]
fn arbol_de_plantillas() -> std::io::Result<()> {
    probar("tests/arbol_solo.py")
}

#[test]
fn antes_de_repartir() -> std::io::Result<()> {
    probar("tests/reparto_previo.py")
}

#[test]
fn nombre_y_logotipo_del_centro() -> std::io::Result<()> {
    probar("tests/centro_solo.py")
}

#[test]
fn numeros_de_error() -> std::io::Result<()> {
    probar("tests/averias_solo.py")
}

#[test]
fn plantillas_viajeras() -> std::io::Result<()> {
    probar("tests/plantilla_viajera_solo.py")
}

#[test]
fn despliegues_borrados() -> std::io::Result<()> {
    probar("tests/despliegues_borrados_solo.py")
}

#[test]
fn red_viva() -> std::io::Result<()> {
    probar("tests/red_viva_solo.py")
}

#[test]
fn paso_a_paso() -> std::io::Result<()> {
    probar("tests/paso_a_paso_solo.py")
}

#[test]
fn capturas_de_red() -> std::io::Result<()> {
    probar("tests/captura_solo.py")
}

#[test]
fn sucesos_en_directo() -> std::io::Result<()> {
    probar("tests/sucesos_solo.py")
}

#[test]
fn traer_un_disco_ya_hecho() -> std::io::Result<()> {
    probar("tests/traer_disco_solo.py")
}

#[test]
fn traer_un_centro_de_otro_portal() -> std::io::Result<()> {
    probar("tests/mudanza_centro_solo.py")
}

#[test]
fn cuidar_discos() -> std::io::Result<()> {
    probar("tests/cuidar_discos_solo.py")
}

#[test]
fn prevision_de_disco() -> std::io::Result<()> {
    probar("tests/prevision_solo.py")
}

#[test]
fn cuaderno_de_capturas() -> std::io::Result<()> {
    partes("tests/cuaderno_solo.py", &["principal"])
}

#[test]
fn cuaderno_con_libvirt_de_pruebas() -> std::io::Result<()> {
    partes("tests/cuaderno_solo.py", &["maquinas"])
}

#[test]
fn avisos_que_salen_solos() -> std::io::Result<()> {
    probar("tests/avisos_solos.py")
}

#[test]
fn nube_de_clase() -> std::io::Result<()> {
    probar("tests/nube_solo.py")
}

#[test]
fn laboratorio() -> std::io::Result<()> {
    probar("tests/laboratorio_solo.py")
}

#[test]
fn retos_en_red_cerrada() -> std::io::Result<()> {
    probar("tests/retos_solo.py")
}

#[test]
fn motor_caido() -> std::io::Result<()> {
    probar("tests/motor_caido_solo.py")
}

#[test]
fn medios_sin_sitio() -> std::io::Result<()> {
    probar("tests/medios_lleno_solo.py")
}

#[test]
fn maleta_forense() -> std::io::Result<()> {
    probar("tests/maleta_solo.py")
}

#[test]
fn que_ha_cambiado() -> std::io::Result<()> {
    probar("tests/cambiado_solo.py")
}

#[test]
fn hora_punta() -> std::io::Result<()> {
    probar("tests/hora_punta_solo.py")
}

#[test]
fn guias_grabadas() -> std::io::Result<()> {
    probar("tests/grabar_guia_solo.py")
}

#[test]
fn reglas_de_apagado() -> std::io::Result<()> {
    probar("tests/apagado_reglas_solo.py")
}

#[test]
fn segundo_disco_en_los_puntos() -> std::io::Result<()> {
    probar("tests/discos_segundo_solo.py")
}

#[test]
fn permisos_del_alumnado() -> std::io::Result<()> {
    probar("tests/permisos_alumnado_solo.py")
}

#[test]
fn almacen_de_paquetes() -> std::io::Result<()> {
    probar("tests/almacen_paquetes_solo.py")
}

#[test]
fn cambiar_reservas() -> std::io::Result<()> {
    probar("tests/cambiar_reserva_solo.py")
}

#[test]
fn uso_por_periodos() -> std::io::Result<()> {
    probar("tests/uso_periodos_solo.py")
}

#[test]
fn formas_de_abrir_que_responden() -> std::io::Result<()> {
    probar("tests/visor_listo_solo.py")
}

#[test]
fn grafica_entera() -> std::io::Result<()> {
    probar("tests/graficas_solo.py")
}

#[test]
fn grafica_en_uso_no_se_toca() -> std::io::Result<()> {
    probar("tests/graficas_traza.py")
}

#[test]
fn varios_servidores() -> std::io::Result<()> {
    probar("tests/segundo_nodo_solo.py")
}

#[test]
fn lo_que_un_nodo_no_admite() -> std::io::Result<()> {
    probar("tests/nodo_ordenes_solo.py")
}
#[test]
fn varios_almacenes() -> std::io::Result<()> {
    probar("tests/almacenes_solo.py")
}

#[test]
fn prorroga_del_apagado() -> std::io::Result<()> {
    probar("tests/prorroga_solo.py")
}

#[test]
fn regresion_entradas_cabeceras() -> std::io::Result<()> {
    partes("tests/regresion_entradas.py", &["cabeceras"])
}

#[test]
fn regresion_entradas_preguntas() -> std::io::Result<()> {
    partes("tests/regresion_entradas.py", &["preguntas"])
}

#[test]
fn regresion_entradas_remoto() -> std::io::Result<()> {
    partes("tests/regresion_entradas.py", &["remoto"])
}

#[test]
fn regresion_entradas_web() -> std::io::Result<()> {
    partes("tests/regresion_entradas.py", &["web"])
}

#[test]
fn regresion_entradas_vigia() -> std::io::Result<()> {
    partes("tests/regresion_entradas.py", &["vigia"])
}

#[test]
fn regresion_entradas_tuneles() -> std::io::Result<()> {
    partes("tests/regresion_entradas.py", &["tuneles"])
}

#[test]
fn regresion_entradas_memoria() -> std::io::Result<()> {
    partes("tests/regresion_entradas.py", &["memoria"])
}

#[test]
fn laboratorio_timos() -> std::io::Result<()> {
    probar("tests/timos_solo.py")
}

#[test]
fn ultima_copia_de_cada_escritorio() -> std::io::Result<()> {
    probar("tests/copias_escritorio_solo.py")
}

#[test]
fn permisos_de_las_sesiones_de_timos() -> std::io::Result<()> {
    probar("tests/permisos_timos_solo.py")
}

#[test]
fn permisos_de_todas_las_rutas() -> std::io::Result<()> {
    probar("tests/permisos_rutas_solo.py")
}

#[test]
fn alcance_sobre_lo_ajeno() -> std::io::Result<()> {
    probar("tests/permisos_alcance_solo.py")
}

#[test]
fn los_nombres_de_otro_centro() -> std::io::Result<()> {
    probar("tests/permisos_nombres_solo.py")
}

#[test]
fn pendientes_y_relevo() -> std::io::Result<()> {
    probar("tests/permisos_relevo_solo.py")
}
