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
 * Restore of the machines that have been handed in.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use assignsubmission_pupitre\local\client;
use assignsubmission_pupitre\local\delivery;

/**
 * In the same Moodle the machines can still be opened. In another one only their receipts are left.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class restore_assignsubmission_pupitre_subplugin extends restore_subplugin {
    /**
     * Paths that this plugin handles.
     *
     * @return restore_path_element[]
     */
    protected function define_submission_subplugin_structure() {
        return [new restore_path_element($this->get_namefor('submission'), $this->get_pathfor('/submission_pupitre'))];
    }

    /**
     * Restores a row.
     *
     * @param array $data
     */
    public function process_assignsubmission_pupitre_submission($data) {
        global $DB;
        $data = (object) $data;
        $data->assignment = $this->get_new_parentid('assign');
        $data->submission = $this->get_mappingid('submission', $data->submission);
        $data->userid = $this->get_mappingid('user', $data->userid, 0);
        $data->timechecked = 0;
        // The file may come from anywhere: only what this very site wrote can point to machines of Pupitre.
        // No connection means that nothing had been stored yet.
        $known = ['', \core\di::get(client::class)->connection()];
        $same = $this->task->is_samesite() && in_array($data->connection, $known, true);
        if (!$same) {
            $data->deliveryid = '';
            $data->connection = '';
            $data->requestid = '';
            $data->desktopid = '';
        }
        if (delivery::is_pending($data)) {
            // The original submission is the one that waits for that machine.
            $data->status = $data->timefrozen ? delivery::FROZEN : delivery::CHOSEN;
            $data->requestid = $data->deliveryid;
        }
        if ($data->desktopid !== '' || $data->timefrozen) {
            $DB->insert_record('assignsubmission_pupitre', $data);
        }
    }
}
