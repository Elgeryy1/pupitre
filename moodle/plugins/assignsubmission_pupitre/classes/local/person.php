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
 * What Pupitre is told about somebody: an identifier, a role and, if the centre allows it, a name. Never the email.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class person {
    /** @var string Works on their own desktops. */
    const STUDENT = 'alumno';

    /** @var string Opens copies of what others have handed in. It is the highest role that this plugin can ever send. */
    const TEACHER = 'docente';

    /**
     * Constructor.
     *
     * @param int $id User id.
     * @param string $role One of the constants.
     * @param string $name Empty if it must not be sent.
     */
    private function __construct(
        /** @var int User id. */
        public readonly int $id,
        /** @var string Role. */
        public readonly string $role,
        /** @var string Name, or nothing. */
        public readonly string $name,
    ) {
    }

    /**
     * Somebody as a student.
     *
     * @param int $userid
     * @return self
     */
    public static function student(int $userid): self {
        return self::from($userid, self::STUDENT);
    }

    /**
     * Somebody as a teacher. Administrators of Moodle are also just teachers for Pupitre.
     *
     * @param int $userid
     * @return self
     */
    public static function teacher(int $userid): self {
        return self::from($userid, self::TEACHER);
    }

    /**
     * Builds it.
     *
     * @param int $userid
     * @param string $role
     * @return self
     */
    private static function from(int $userid, string $role): self {
        $name = '';
        if (get_config('assignsubmission_pupitre', 'sendname')) {
            $name = \core_text::substr(fullname(\core_user::get_user($userid, '*', MUST_EXIST), true), 0, 80);
        }
        return new self($userid, $role, $name);
    }

    /**
     * As Pupitre expects it.
     *
     * @return array
     */
    public function export(): array {
        return ['id' => (string) $this->id, 'rol' => $this->role] + ($this->name === '' ? [] : ['nombre' => $this->name]);
    }
}
