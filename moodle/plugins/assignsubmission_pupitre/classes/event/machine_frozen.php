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
 * Pupitre has stored the machine of a submission.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class machine_frozen extends machine_base {
    #[\Override]
    public static function get_name() {
        return get_string('eventmachinefrozen', 'assignsubmission_pupitre');
    }

    #[\Override]
    public function get_description() {
        return "The virtual machine '{$this->other['machine']}' of the user with id '$this->relateduserid' was stored for " .
            "the submission with id '{$this->other['submissionid']}'.";
    }
}
