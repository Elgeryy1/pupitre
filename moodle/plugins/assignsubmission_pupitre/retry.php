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
 * Asks again for a machine that could not be stored.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use assignsubmission_pupitre\local\delivery;
use assignsubmission_pupitre\output\machine;
use core\output\notification;

require(__DIR__ . '/../../../../config.php');
require_once($CFG->dirroot . '/mod/assign/locallib.php');

$id = required_param('id', PARAM_INT);
[$course, $cm] = get_course_and_cm_from_cmid($id, 'assign');
require_login($course, false, $cm);
require_sesskey();
$context = context_module::instance($cm->id);
require_capability('mod/assign:submit', $context);
$PAGE->set_url('/mod/assign/submission/pupitre/retry.php', ['id' => $id]);

$assign = new assign($context, $cm, $course);
$submission = $assign->get_instance()->teamsubmission
    ? $assign->get_group_submission($USER->id, 0, false)
    : $assign->get_user_submission($USER->id, false);
$back = new moodle_url('/mod/assign/view.php', ['id' => $id]);
if (
    !$submission || !machine::can_retry($assign, $submission, $USER->id)
    || !delivery::request($assign, $submission->id, true)
) {
    redirect($back, get_string('cannotretry', 'assignsubmission_pupitre'), null, notification::NOTIFY_ERROR);
}
redirect($back);
