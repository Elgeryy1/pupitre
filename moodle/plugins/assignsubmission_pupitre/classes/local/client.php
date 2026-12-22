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
 * All that this plugin asks Pupitre for.
 *
 * Every method throws {@see unreachable_exception} when it is worth trying later and {@see pupitre_exception} when
 * Pupitre says no.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
interface client {
    /**
     * Whether an administrator has already connected this Moodle to Pupitre.
     *
     * @return bool
     */
    public function is_configured(): bool;

    /**
     * Identifier of this Moodle in Pupitre. A machine can only be opened through the connection that stored it.
     *
     * @return string
     */
    public function connection(): string;

    /**
     * Who answers: nombre, categoria, version.
     *
     * @return array
     */
    public function info(): array;

    /**
     * Templates that a teacher can choose for an assignment.
     *
     * @return string[] Names indexed by identifier.
     */
    public function templates(): array;

    /**
     * Desktops that somebody can hand in.
     *
     * @param person $person
     * @param string $template Only the ones made from it, or all if empty.
     * @return desktop[] Indexed by identifier.
     */
    public function desktops(person $person, string $template): array;

    /**
     * Gives somebody a desktop made from a template, unless they already have one.
     *
     * @param person $person
     * @param string $template
     */
    public function prepare(person $person, string $template): void;

    /**
     * Address that opens a desktop in the browser of its owner. It works once and for a few seconds.
     *
     * @param person $person
     * @param string $desktop
     * @return \moodle_url
     */
    public function open_desktop(person $person, string $desktop): \moodle_url;

    /**
     * Address that opens a disposable copy of a stored machine. The stored one does not change.
     *
     * @param person $person Teacher.
     * @param string $request Identifier with which the machine was stored.
     * @param string $label Name for the copy.
     * @return \moodle_url
     */
    public function open_copy(person $person, string $request, string $label): \moodle_url;

    /**
     * Asks for a desktop to be stored just as it is. Asking twice with the same identifier stores it once.
     *
     * @param string $request Identifier chosen by Moodle for this machine.
     * @param person $person Owner of the desktop.
     * @param string $desktop
     * @param string $title Name of the assignment.
     * @param int $time When it was handed in.
     * @param int $assignment A machine replaces the earlier one of the same person, assignment and attempt.
     * @param int $attempt Starts at 1.
     * @return receipt
     */
    public function deliver(
        string $request,
        person $person,
        string $desktop,
        string $title,
        int $time,
        int $assignment,
        int $attempt,
    ): receipt;

    /**
     * How a machine is doing.
     *
     * @param string $request
     * @return receipt|null Nothing if Pupitre does not know about it.
     */
    public function status(string $request): ?receipt;

    /**
     * Tells Pupitre that Moodle no longer needs some machines, stored or being stored.
     *
     * @param string[] $requests
     */
    public function release(array $requests): void;
}
