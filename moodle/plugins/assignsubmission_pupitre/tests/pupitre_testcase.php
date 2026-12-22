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
use assignsubmission_pupitre\local\delivery;

defined('MOODLE_INTERNAL') || die();

global $CFG;
require_once($CFG->dirroot . '/mod/assign/tests/generator.php');
require_once(__DIR__ . '/fixtures/fake_client.php');

/**
 * What the tests of the plugin share.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
abstract class pupitre_testcase extends \advanced_testcase {
    use \mod_assign_test_generator;

    /** @var fake_client Pupitre. */
    protected fake_client $pupitre;

    /** @var \core\clock Time stands still until a test moves it. */
    protected \core\clock $clock;

    /** @var \stdClass Course. */
    protected \stdClass $course;

    /** @var \stdClass Student. */
    protected \stdClass $student;

    /** @var \stdClass Teacher. */
    protected \stdClass $teacher;

    #[\Override]
    protected function setUp(): void {
        parent::setUp();
        $this->resetAfterTest();
        $this->clock = $this->mock_clock_with_frozen(time());
        $this->pupitre = new fake_client();
        \core\di::set(client::class, $this->pupitre);
        $this->course = $this->getDataGenerator()->create_course();
        $this->student = $this->getDataGenerator()->create_and_enrol($this->course, 'student');
        $this->teacher = $this->getDataGenerator()->create_and_enrol($this->course, 'editingteacher');
        $this->pupitre->give($this->student->id, 'pc1');
    }

    /**
     * An assignment in which machines are handed in.
     *
     * @param array $params
     * @return \assign
     */
    protected function assignment(array $params = []): \assign {
        return $this->create_instance($this->course, $params + [
            'assignsubmission_pupitre_enabled' => 1,
            'assignsubmission_pupitre_template' => '',
            'submissiondrafts' => 0,
        ]);
    }

    /**
     * Somebody saves the submission form.
     *
     * @param \assign $assign
     * @param string $desktop
     * @param \stdClass|null $user
     * @return bool
     */
    protected function save(\assign $assign, string $desktop, ?\stdClass $user = null): bool {
        $user ??= $this->student;
        $this->setUser($user);
        $notices = [];
        return $assign->save_submission((object) ['userid' => $user->id, 'pupitre_desktop' => $desktop], $notices);
    }

    /**
     * Row of the last attempt of a student.
     *
     * @param \assign $assign
     * @param \stdClass|null $user
     * @return \stdClass|null
     */
    protected function row(\assign $assign, ?\stdClass $user = null): ?\stdClass {
        return delivery::get($assign->get_user_submission(($user ?? $this->student)->id, false)->id);
    }

    /**
     * Pupitre finishes with the machine that is on its way and Moodle finds out.
     *
     * @param \assign $assign
     * @return \stdClass Row.
     */
    protected function finish(\assign $assign): \stdClass {
        $row = $this->row($assign);
        $this->clock->bump(60);
        $this->pupitre->finish($row->requestid, $this->clock->time());
        delivery::update($row->id);
        return $this->row($assign);
    }

    /**
     * Runs the pending tasks that release machines.
     *
     * @return array Requests that Pupitre has been told to forget.
     */
    protected function released(): array {
        $this->pupitre->calls = [];
        $this->clock->bump(1);
        while ($task = \core\task\manager::get_next_adhoc_task($this->clock->time(), true, task\release_machines::class)) {
            $task->execute();
            \core\task\manager::adhoc_task_complete($task);
        }
        return array_merge(...array_map(fn($args) => $args[0], $this->pupitre->calls_to('release')));
    }
}
