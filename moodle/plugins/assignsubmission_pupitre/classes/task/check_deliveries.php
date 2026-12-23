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

namespace assignsubmission_pupitre\task;

use assignsubmission_pupitre\local\client;
use assignsubmission_pupitre\local\delivery;

/**
 * Asks Pupitre about the machines that are on their way. Nobody has to keep the page open.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class check_deliveries extends \core\task\scheduled_task {
    #[\Override]
    public function get_name() {
        return get_string('taskcheckdeliveries', 'assignsubmission_pupitre');
    }

    #[\Override]
    public function execute() {
        global $DB;
        if (!\core\di::get(client::class)->is_configured()) {
            return;
        }
        [$sql, $params] = $DB->get_in_or_equal([delivery::WAITING, delivery::FREEZING]);
        // The ones that have waited the longest first, so that a full round leaves nobody out.
        foreach ($DB->get_fieldset_select(delivery::TABLE, 'id', "status $sql ORDER BY timechecked, id", $params) as $id) {
            try {
                delivery::update($id);
            } catch (\Throwable $e) {
                mtrace("Machine $id: " . $e->getMessage());
            }
        }
    }
}
