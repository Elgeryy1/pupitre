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

namespace assignsubmission_pupitre\external;

use assignsubmission_pupitre\local\delivery;
use core_external\external_api;
use core_external\external_function_parameters;
use core_external\external_single_structure;
use core_external\external_value;

/**
 * Tells whether the machine of a submission is still on its way.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class get_status extends external_api {
    /**
     * Parameters.
     *
     * @return external_function_parameters
     */
    public static function execute_parameters(): external_function_parameters {
        return new external_function_parameters([
            'submissionid' => new external_value(PARAM_INT, 'Submission.'),
        ]);
    }

    /**
     * Asks Pupitre if it has not been asked in the last seconds.
     *
     * @param int $submissionid
     * @return array
     */
    public static function execute(int $submissionid): array {
        global $DB;
        $params = self::validate_parameters(self::execute_parameters(), ['submissionid' => $submissionid]);
        $submissionid = $params['submissionid'];
        $submission = $DB->get_record('assign_submission', ['id' => $submissionid], '*', MUST_EXIST);
        $row = delivery::get($submissionid);
        if (!$row) {
            return ['pending' => false];
        }
        $assign = delivery::assign_of($row);
        self::validate_context($assign->get_context());
        if ($submission->userid) {
            $assign->require_view_submission($submission->userid);
        } else {
            $assign->require_view_group_submission($submission->groupid);
        }
        return ['pending' => delivery::is_pending(delivery::update($row->id, $assign))];
    }

    /**
     * What it returns.
     *
     * @return external_single_structure
     */
    public static function execute_returns(): external_single_structure {
        return new external_single_structure([
            'pending' => new external_value(PARAM_BOOL, 'Whether it is still on its way.'),
        ]);
    }
}
