<?php
// Todo lo que cambia de un centro a otro llega por variables de entorno: aquí no hay ninguna contraseña.
unset($CFG);
global $CFG;
$CFG = new stdClass();

$CFG->dbtype = 'pgsql';
$CFG->dblibrary = 'native';
$CFG->dbhost = 'datos';
$CFG->dbname = 'moodle';
$CFG->dbuser = 'moodle';
$CFG->dbpass = getenv('AULA_BD_CLAVE');
$CFG->prefix = 'mdl_';
$CFG->dboptions = ['dbpersist' => false];

$CFG->wwwroot = getenv('AULA_URL') ?: 'http://127.0.0.1:8150';
$CFG->sslproxy = (bool) getenv('AULA_PROXY');
$CFG->dataroot = '/var/moodledata';
$CFG->admin = 'admin';
$CFG->directorypermissions = 02770;
$CFG->routerconfigured = true;

// El código va en la imagen: se actualiza con «aula.sh actualizar», no desde la web.
$CFG->disableupdateautodeploy = true;
$CFG->preventexecpath = true;

require_once(__DIR__ . '/lib/setup.php');
