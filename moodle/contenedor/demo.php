<?php
// Curso y personas inventadas para enseñar y probar Pupitre Aula. Se puede repetir.
define('CLI_SCRIPT', true);
require('/var/www/moodle/config.php');
require_once($CFG->libdir . '/clilib.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once($CFG->dirroot . '/course/modlib.php');
require_once($CFG->dirroot . '/user/lib.php');
require_once($CFG->dirroot . '/lib/enrollib.php');

set_config('noemailever', 1); // Las personas son inventadas: que no salga ni un correo.
\core\session\manager::set_user(get_admin());
$gente = [
    'docente' => ['Marta', 'Vidal', 'editingteacher', 'AULA_CLAVE_DOCENTE'],
    'alumno1' => ['Jan', 'Serra', 'student', 'AULA_CLAVE_ALUMNADO'],
    'alumno2' => ['Laia', 'Puig', 'student', 'AULA_CLAVE_ALUMNADO'],
    'alumno3' => ['Omar', 'Haddad', 'student', 'AULA_CLAVE_ALUMNADO'],
];
$course = $DB->get_record('course', ['shortname' => 'SOX']);
if (!$course) {
    $course = create_course((object) [
        'fullname' => 'Sistemas operativos en red', 'shortname' => 'SOX', 'category' => 1, 'format' => 'topics', 'numsections' => 2,
        'summary' => 'Curso de ejemplo de Pupitre Aula.', 'summaryformat' => FORMAT_HTML, 'showreports' => 0,
    ]);
    course_update_section($course, $DB->get_record('course_sections', ['course' => $course->id, 'section' => 1]), ['name' => 'Servidor web']);
}
$manual = enrol_get_plugin('manual');
$instancia = $DB->get_record('enrol', ['courseid' => $course->id, 'enrol' => 'manual'], '*', MUST_EXIST);
foreach ($gente as $usuario => [$nombre, $apellido, $rol, $clave]) {
    $id = $DB->get_field('user', 'id', ['username' => $usuario]);
    if (!$id) {
        $id = user_create_user((object) [
            'username' => $usuario, 'password' => getenv($clave), 'firstname' => $nombre, 'lastname' => $apellido,
            'email' => "$usuario@example.com", 'confirmed' => 1, 'mnethostid' => $CFG->mnet_localhost_id, 'lang' => 'es', 'auth' => 'manual',
        ]);
    }
    $manual->enrol_user($instancia, $id, $DB->get_field('role', 'id', ['shortname' => $rol], MUST_EXIST));
}

/**
 * Crea una tarea en la que se entrega una máquina virtual, si no está.
 *
 * @param stdClass $course
 * @param string $nombre
 * @param string $texto
 * @param array $cambios
 */
function tarea(stdClass $course, string $nombre, string $texto, array $cambios = []): void {
    global $DB;
    if ($DB->record_exists('assign', ['course' => $course->id, 'name' => $nombre])) {
        return;
    }
    add_moduleinfo((object) ($cambios + [
        'modulename' => 'assign', 'module' => $DB->get_field('modules', 'id', ['name' => 'assign']), 'section' => 1, 'visible' => 1,
        'visibleoncoursepage' => 1, 'cmidnumber' => '', 'groupmode' => NOGROUPS, 'groupingid' => 0, 'availability' => null, 'completion' => 0,
        'name' => $nombre, 'introeditor' => ['text' => $texto, 'format' => FORMAT_HTML, 'itemid' => 0], 'alwaysshowdescription' => 1,
        'submissiondrafts' => 0, 'requiresubmissionstatement' => 0, 'sendnotifications' => 0, 'sendlatenotifications' => 0,
        'sendstudentnotifications' => 1, 'duedate' => time() + WEEKSECS, 'cutoffdate' => 0, 'gradingduedate' => 0,
        'allowsubmissionsfromdate' => 0, 'grade' => 10, 'teamsubmission' => 0, 'requireallteammemberssubmit' => 0,
        'teamsubmissiongroupingid' => 0, 'blindmarking' => 0, 'attemptreopenmethod' => 'manual', 'maxattempts' => 3, 'markingworkflow' => 0,
        'markingallocation' => 0, 'assignsubmission_pupitre_enabled' => 1, 'assignsubmission_pupitre_template' => '',
        'assignfeedback_comments_enabled' => 1,
    ]), $course);
}
tarea($course, 'Instala un servidor web', '<p>Instala Apache en tu escritorio y deja una página con tu nombre. Cuando funcione, entrega la máquina.</p>');
tarea($course, 'Servidor web con plantilla', '<p>Esta práctica se hace en un escritorio nuevo, hecho con la plantilla de clase.</p>', ['assignsubmission_pupitre_template' => 'ubuntu']);
cli_writeln('Demostración lista.');
