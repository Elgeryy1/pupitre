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
 * A desktop of a student, as Pupitre describes it.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class desktop {
    /**
     * Constructor.
     *
     * @param string $id
     * @param string $name
     * @param bool $running
     * @param int $size Bytes, or 0 if unknown.
     * @param string $problem Why it cannot be handed in, or nothing.
     * @param string $warning Something to know before handing it in, or nothing.
     */
    public function __construct(
        /** @var string Identifier in Pupitre. */
        public readonly string $id,
        /** @var string Name given by its owner. Plain text. */
        public readonly string $name,
        /** @var bool Whether it is switched on. */
        public readonly bool $running = false,
        /** @var int Bytes, or 0 if unknown. */
        public readonly int $size = 0,
        /** @var string Why it cannot be handed in, or nothing. */
        public readonly string $problem = '',
        /** @var string Something to know before handing it in, or nothing. */
        public readonly string $warning = '',
    ) {
    }
}
