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

namespace assignsubmission_pupitre;

use assignsubmission_pupitre\local\client;
use assignsubmission_pupitre\local\http_client;

/**
 * Hook callbacks.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class hook_callbacks {
    /**
     * Tells Moodle which client talks to Pupitre. Tests replace it with a double.
     *
     * @param \core\hook\di_configuration $hook
     */
    public static function provide_di_configuration(\core\hook\di_configuration $hook): void {
        $hook->add_definition(
            id: client::class,
            definition: function (): client {
                return http_client::from_settings();
            },
        );
    }
}
