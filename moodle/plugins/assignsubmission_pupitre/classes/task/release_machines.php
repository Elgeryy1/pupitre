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
 * Tells Pupitre that some machines are no longer needed. If Pupitre does not answer, Moodle tries again later.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class release_machines extends \core\task\adhoc_task {
    #[\Override]
    public function get_name() {
        return get_string('taskreleasemachines', 'assignsubmission_pupitre');
    }

    #[\Override]
    public function execute() {
        $client = \core\di::get(client::class);
        $requests = delivery::unused((array) $this->get_custom_data()->requests);
        if ($requests && $client->is_configured()) {
            $client->release($requests);
        }
    }
}
