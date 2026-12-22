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

namespace assignsubmission_pupitre\local;

/**
 * Pupitre did not answer, or its answer cannot be trusted. It is worth trying again later.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class unreachable_exception extends \moodle_exception {
    /**
     * Constructor.
     *
     * @param string $detail For administrators. Never contains the secret.
     * @param string $errorcode String identifier.
     * @param string $reason What Pupitre says, if it says something.
     */
    public function __construct(string $detail = '', string $errorcode = 'unreachable', string $reason = '') {
        parent::__construct($errorcode, 'assignsubmission_pupitre', '', s($reason), $detail);
    }
}
