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
 * Gives a student the desktop that the assignment asks for.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use assignsubmission_pupitre\local\client;
use assignsubmission_pupitre\local\person;
use assignsubmission_pupitre\local\pupitre_exception;
use assignsubmission_pupitre\local\unreachable_exception;
use core\output\notification;

require(__DIR__ . '/../../../../config.php');
require_once($CFG->dirroot . '/mod/assign/locallib.php');

$id = required_param('id', PARAM_INT);
[$course, $cm] = get_course_and_cm_from_cmid($id, 'assign');
require_login($course, false, $cm);
require_sesskey();
$context = context_module::instance($cm->id);
require_capability('mod/assign:submit', $context);
$PAGE->set_url('/mod/assign/submission/pupitre/prepare.php', ['id' => $id]);

$assign = new assign($context, $cm, $course);
$plugin = $assign->get_submission_plugin_by_type('pupitre');
$back = new moodle_url('/mod/assign/view.php', ['id' => $id]);
if (!$plugin->is_enabled() || !$plugin->is_visible() || !$plugin->get_template() || !$assign->submissions_open($USER->id)) {
    redirect($back, get_string('submissionsclosed', 'assign'), null, notification::NOTIFY_ERROR);
}
try {
    \core\di::get(client::class)->prepare(person::student($USER->id), $plugin->get_template());
} catch (unreachable_exception | pupitre_exception $e) {
    redirect($back, $e->getMessage(), null, notification::NOTIFY_ERROR);
}
redirect($back, get_string('prepared', 'assignsubmission_pupitre'), null, notification::NOTIFY_SUCCESS);
