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
 * Pupitre answered that it cannot do what it was asked for.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class pupitre_exception extends \moodle_exception {
    /**
     * Constructor.
     *
     * @param string $reason What Pupitre says, already written for people. Plain text.
     * @param int $status HTTP status.
     */
    public function __construct(
        /** @var string What Pupitre says. Plain text: escape it before showing it. */
        public readonly string $reason,
        /** @var int HTTP status. */
        public readonly int $status = 409,
    ) {
        parent::__construct('pupitresays', 'assignsubmission_pupitre', '', s($reason));
    }
}
