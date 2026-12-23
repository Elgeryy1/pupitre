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
 * What Pupitre says about a machine it was asked to store.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class receipt {
    /** @var string Waiting for its turn or being copied. */
    const FREEZING = 'guardando';

    /** @var string Stored. It will not change any more. */
    const FROZEN = 'guardada';

    /** @var string It could not be stored. There is no machine. */
    const FAILED = 'fallo';

    /** @var string It was stored and Pupitre has already deleted it. Only the receipt remains. */
    const DELETED = 'borrada';

    /**
     * Constructor.
     *
     * @param string $status One of the constants.
     * @param int $timefrozen
     * @param int $size Bytes.
     * @param string $hash SHA-256.
     * @param string $reason Why it failed.
     * @param int $timeexpires When Pupitre will delete it. Zero if it did not say.
     */
    public function __construct(
        /** @var string One of the constants. */
        public readonly string $status,
        /** @var int When its disk stopped changing. */
        public readonly int $timefrozen = 0,
        /** @var int Bytes. */
        public readonly int $size = 0,
        /** @var string SHA-256 of what was stored. */
        public readonly string $hash = '',
        /** @var string Why it failed. Plain text. */
        public readonly string $reason = '',
        /** @var int When Pupitre will delete it. Zero if it did not say. */
        public readonly int $timeexpires = 0,
    ) {
    }
}
