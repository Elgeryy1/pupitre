<?php
// This file is part of Moodle - http://moodle.org/
//
// Moodle is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// Moodle is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with Moodle.  If not, see <http://www.gnu.org/licenses/>.

/**
 * Checks the connection with Pupitre.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use assignsubmission_pupitre\local\client;
use assignsubmission_pupitre\local\pupitre_exception;
use assignsubmission_pupitre\local\unreachable_exception;
use core\output\notification;

require(__DIR__ . '/../../../../config.php');
require_once($CFG->libdir . '/adminlib.php');

require_login();
require_capability('moodle/site:config', context_system::instance());
require_sesskey();
$PAGE->set_context(context_system::instance());
$PAGE->set_url('/mod/assign/submission/pupitre/test.php');

$back = new moodle_url('/admin/settings.php', ['section' => 'assignsubmission_pupitre']);
cache::make('assignsubmission_pupitre', 'unreachable')->purge();
try {
    $info = \core\di::get(client::class)->info();
} catch (unreachable_exception | pupitre_exception $e) {
    redirect($back, $e->getMessage() . ($e->debuginfo ? ' (' . s($e->debuginfo) . ')' : ''), null, notification::NOTIFY_ERROR);
}
redirect($back, get_string('testok', 'assignsubmission_pupitre', array_map('s', $info)), null, notification::NOTIFY_SUCCESS);
