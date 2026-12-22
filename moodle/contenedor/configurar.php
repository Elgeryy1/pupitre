<?php
// Deja Moodle como Pupitre Aula después de instalarlo o actualizarlo. Se puede repetir: no pisa lo que ya haya cambiado administración.
define('CLI_SCRIPT', true);
require('/var/www/moodle/config.php');
require_once($CFG->libdir . '/clilib.php');
require_once($CFG->libdir . '/adminlib.php');

$primera = !get_config('theme_pupitre', 'aula');

// Idiomas, del servidor oficial de Moodle, que publica la suma de cada paquete.
$idiomas = new \tool_langimport\controller();
$faltan = array_diff(['es', 'ca'], array_keys(get_string_manager()->get_list_of_translations(true)));
if ($faltan) {
    core_php_time_limit::raise();
    $idiomas->install_languagepacks($faltan, false);
} else if (!$primera) {
    $idiomas->update_all_installed_languages();
}
foreach ($idiomas->errors as $e) {
    cli_problem($e);
}

if ($primera) {
    set_config('lang', 'es');
    set_config('langlist', 'es,ca,en');
    set_config('langmenu', 1);
    set_config('autolang', 0);
    set_config('theme', 'pupitre');
    set_config('aula', 1, 'theme_pupitre');
    // Una clase entera entregando a la vez necesita que las tareas pendientes no esperen su turno de una en una.
    set_config('task_adhoc_concurrency_limit', 2);
    $clave = getenv('AULA_ADMIN_CLAVE');
    if ($clave) {
        update_internal_user_password(get_admin(), $clave);
        $DB->set_field('user', 'lang', 'es', ['id' => get_admin()->id]);
    }
}

// Conexión con Pupitre, si se da por entorno. El secreto se guarda cifrado, igual que desde la página de ajustes.
if ($url = getenv('PUPITRE_URL')) {
    set_config('url', $url, 'assignsubmission_pupitre');
    set_config('publicurl', getenv('PUPITRE_URL_PUBLICA') ?: '', 'assignsubmission_pupitre');
    set_config('connection', getenv('AULA_CONEXION'), 'assignsubmission_pupitre');
    set_config('secret', \core\encryption::encrypt(getenv('AULA_SECRETO')), 'assignsubmission_pupitre');
}
theme_reset_all_caches();
purge_all_caches();
cli_writeln('Pupitre Aula: configuración lista.');
