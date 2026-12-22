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

use assignsubmission_pupitre\local\delivery;

/**
 * Event observers.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class observer {
    /**
     * The work has been submitted for grading, with or without drafts: only now is the machine requested from Pupitre.
     *
     * Waiting for this event, instead of asking while the form is being saved, means that no machine is stored
     * when another submission plugin rejects the form.
     *
     * @param \mod_assign\event\assessable_submitted $event
     */
    public static function assessable_submitted(\mod_assign\event\assessable_submitted $event): void {
        $assign = $event->get_assign();
        $plugin = $assign->get_submission_plugin_by_type('pupitre');
        if (!$plugin || !$plugin->is_enabled() || !$plugin->is_visible()) {
            return;
        }
        try {
            delivery::request($assign, $event->objectid);
        } catch (\Throwable $e) {
            // The submission is already saved. The scheduled task keeps trying.
            debugging('assignsubmission_pupitre: ' . $e->getMessage(), DEBUG_DEVELOPER);
        }
    }
}
