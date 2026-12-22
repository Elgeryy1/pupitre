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
use assignsubmission_pupitre\local\desktop;
use assignsubmission_pupitre\local\person;
use assignsubmission_pupitre\local\pupitre_exception;
use assignsubmission_pupitre\local\receipt;
use assignsubmission_pupitre\local\unreachable_exception;

/**
 * Plays the part of Pupitre inside the tests.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class fake_client implements client {
    /** @var array Every call: name and arguments. */
    public array $calls = [];

    /** @var bool Whether Pupitre does not answer. */
    public bool $down = false;

    /** @var array Desktops, by person. */
    public array $desktops = [];

    /** @var receipt[] What Pupitre has stored, by request. */
    public array $receipts = [];

    /** @var string Reason for refusing the next delivery. */
    public string $refuse = '';

    /** @var string Connection. */
    public string $connection = 'moodle-test';

    /**
     * Pupitre finishes storing a machine.
     *
     * @param string $request
     * @param int $time
     */
    public function finish(string $request, int $time): void {
        $hash = hash('sha256', $request);
        $this->receipts[$request] = new receipt(receipt::FROZEN, $time, 5 * 1024 ** 3, $hash, '', $time + 90 * DAYSECS);
    }

    /**
     * Arguments of all the calls with a name.
     *
     * @param string $name
     * @return array
     */
    public function calls_to(string $name): array {
        return array_values(array_map(fn($call) => $call[1], array_filter($this->calls, fn($call) => $call[0] === $name)));
    }

    /**
     * Notes down a call.
     *
     * @param string $name
     * @param mixed ...$args
     */
    private function call(string $name, mixed ...$args): void {
        if ($this->down) {
            throw new unreachable_exception('down');
        }
        $this->calls[] = [$name, $args];
    }

    #[\Override]
    public function is_configured(): bool {
        return true;
    }

    #[\Override]
    public function connection(): string {
        return $this->connection;
    }

    #[\Override]
    public function info(): array {
        return ['nombre' => 'Fake', 'categoria' => 'test', 'version' => '1'];
    }

    #[\Override]
    public function templates(): array {
        $this->call('templates');
        return ['ubuntu' => 'Ubuntu'];
    }

    #[\Override]
    public function desktops(person $person, string $template): array {
        $this->call('desktops', $person, $template);
        return $this->desktops[$person->id] ?? [];
    }

    #[\Override]
    public function prepare(person $person, string $template): void {
        $this->call('prepare', $person, $template);
    }

    #[\Override]
    public function open_desktop(person $person, string $desktop): \moodle_url {
        $this->call('open_desktop', $person, $desktop);
        return new \moodle_url('https://pupitre.example/moodle/entrar');
    }

    #[\Override]
    public function open_copy(person $person, string $request, string $label): \moodle_url {
        $this->call('open_copy', $person, $request, $label);
        return new \moodle_url('https://pupitre.example/moodle/entrar');
    }

    #[\Override]
    public function deliver(
        string $request,
        person $person,
        string $desktop,
        string $title,
        int $time,
        int $assignment,
        int $attempt,
    ): receipt {
        $this->call('deliver', $request, $person, $desktop, $title, $time, $assignment, $attempt);
        if ($this->refuse !== '') {
            throw new pupitre_exception($this->refuse);
        }
        return $this->receipts[$request] ??= new receipt(receipt::FREEZING);
    }

    #[\Override]
    public function status(string $request): ?receipt {
        $this->call('status', $request);
        return $this->receipts[$request] ?? null;
    }

    #[\Override]
    public function release(array $requests): void {
        $this->call('release', $requests);
    }

    /**
     * Gives a desktop to somebody.
     *
     * @param int $userid
     * @param string $id
     * @param string $problem
     */
    public function give(int $userid, string $id, string $problem = ''): void {
        $this->desktops[$userid][$id] = new desktop($id, "Desktop $id", true, 1024 ** 3, $problem);
    }
}
