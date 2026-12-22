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

namespace assignsubmission_pupitre\event;

/**
 * Somebody has chosen again the desktop that they hand in.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class submission_updated extends \mod_assign\event\submission_updated {
    #[\Override]
    protected function init() {
        parent::init();
        $this->data['objecttable'] = 'assignsubmission_pupitre';
    }

    #[\Override]
    public function get_description() {
        return "The user with id '$this->userid' chose again a virtual machine for the submission with id " .
            "'{$this->other['submissionid']}' in the assignment with course module id '$this->contextinstanceid'.";
    }

    /**
     * Machines are not mapped when a log is restored.
     *
     * @return array
     */
    public static function get_objectid_mapping() {
        return ['db' => 'assignsubmission_pupitre', 'restore' => \core\event\base::NOT_MAPPED];
    }
}
