<?php
// Valores de fábrica de Pupitre Aula. Administración puede cambiar cualquiera después.
defined('MOODLE_INTERNAL') || die();

$defaults['moodle']['theme'] = 'pupitre';
$defaults['moodle']['enabledashboard'] = 0;
$defaults['moodle']['defaulthomepage'] = 3; // Mis cursos.
$defaults['moodle']['enablemyhome'] = 1; // La portada, para quien aún no ha entrado.
$defaults['moodle']['noreplyaddress'] = 'noreply@example.com';
$defaults['moodle']['frontpageloggedin'] = [];
$defaults['moodle']['frontpage'] = [];
$defaults['moodle']['guestloginbutton'] = 0;
$defaults['moodle']['messaging'] = 0;
$defaults['moodle']['enableblogs'] = 0;
$defaults['moodle']['enablebadges'] = 0;
$defaults['moodle']['usetags'] = 0;
$defaults['moodle']['timezone'] = 'Europe/Madrid';
$defaults['moodle']['country'] = 'ES';
$defaults['moodle']['calendar_startwday'] = 1;
$defaults['moodlecourse']['format'] = 'topics';
$defaults['moodlecourse']['numsections'] = 3;
$defaults['moodlecourse']['showreports'] = 0;
$defaults['block_myoverview']['displaygroupingfavourites'] = 0;
$defaults['block_myoverview']['displaygroupinghidden'] = 0;
$defaults['assign']['submissionstatement'] = '';
$defaults['assignsubmission_file']['default'] = 0;
$defaults['assignsubmission_pupitre']['default'] = 1;
$defaults['assignsubmission_pupitre']['sendname'] = 1;
