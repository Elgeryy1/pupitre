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
 * Opens a desktop of whoever asks or, for teachers, a disposable copy of a machine that was handed in.
 *
 * Moodle asks Pupitre for a pass that works once and for a few seconds, and sends the browser there with it.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use assignsubmission_pupitre\event\copy_opened;
use assignsubmission_pupitre\local\client;
use assignsubmission_pupitre\local\delivery;
use assignsubmission_pupitre\local\person;
use assignsubmission_pupitre\local\pupitre_exception;
use assignsubmission_pupitre\local\unreachable_exception;

require(__DIR__ . '/../../../../config.php');
require_once($CFG->dirroot . '/mod/assign/locallib.php');

$id = required_param('id', PARAM_INT);
$submissionid = optional_param('submission', 0, PARAM_INT);
$desktop = optional_param('desktop', '', PARAM_ALPHANUMEXT);

[$course, $cm] = get_course_and_cm_from_cmid($id, 'assign');
require_login($course, false, $cm);
require_sesskey();
$context = context_module::instance($cm->id);
$assign = new assign($context, $cm, $course);
$PAGE->set_url('/mod/assign/submission/pupitre/open.php', ['id' => $id]);
$client = \core\di::get(client::class);

try {
    if ($submissionid) {
        require_capability('mod/assign:grade', $context);
        $submission = $DB->get_record(
            'assign_submission',
            ['id' => $submissionid, 'assignment' => $assign->get_instance()->id],
            '*',
            MUST_EXIST,
        );
        if ($submission->userid) {
            $assign->require_view_submission($submission->userid);
        } else {
            $assign->require_view_group_submission($submission->groupid);
        }
        $row = delivery::get($submissionid);
        if (!delivery::can_open($row)) {
            throw new moodle_exception('elsewhere', 'assignsubmission_pupitre');
        }
        // With anonymous marking, Pupitre must not say whose it is either.
        if ($assign->is_blind_marking()) {
            $label = get_string('participant', 'assignsubmission_pupitre', $assign->get_uniqueid_for_user($row->userid));
        } else if ($submission->userid && get_config('assignsubmission_pupitre', 'sendname')) {
            $label = fullname(core_user::get_user($submission->userid, '*', MUST_EXIST), true);
        } else {
            $label = get_string('handedinmachine', 'assignsubmission_pupitre', $submission->id);
        }
        $url = $client->open_copy(person::teacher($USER->id), $row->deliveryid, core_text::substr($label, 0, 80));
        copy_opened::create_from_delivery($assign, $row, $submission)->trigger();
    } else {
        require_capability('mod/assign:submit', $context);
        $plugin = $assign->get_submission_plugin_by_type('pupitre');
        if (!$plugin->is_enabled() || !$plugin->is_visible() || !isset($plugin->get_desktops($USER->id)[$desktop])) {
            throw new moodle_exception('notyourdesktop', 'assignsubmission_pupitre');
        }
        $url = $client->open_desktop(person::student($USER->id), $desktop);
    }
} catch (unreachable_exception | pupitre_exception $e) {
    redirect(
        new moodle_url('/mod/assign/view.php', ['id' => $id]),
        $e->getMessage(),
        null,
        \core\output\notification::NOTIFY_ERROR,
    );
}
// Pupitre is another server: it does not need to know the page that led to it.
header('Referrer-Policy: no-referrer');
redirect($url);
