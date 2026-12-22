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

use assignsubmission_pupitre\pupitre_testcase;

defined('MOODLE_INTERNAL') || die();

require_once(__DIR__ . '/../pupitre_testcase.php');

/**
 * Tests of what happens to a machine from the moment it is handed in.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
#[\PHPUnit\Framework\Attributes\CoversClass(delivery::class)]
#[\PHPUnit\Framework\Attributes\CoversClass(\assignsubmission_pupitre\observer::class)]
#[\PHPUnit\Framework\Attributes\CoversClass(\assign_submission_pupitre::class)]
final class delivery_test extends pupitre_testcase {
    public function test_hand_in_and_receipt(): void {
        $assign = $this->assignment(['name' => 'Web & more']);
        $this->assertTrue($this->save($assign, 'pc1'));
        $row = $this->row($assign);
        $this->assertSame(delivery::FREEZING, $row->status);
        [$request, $person, $desktop, $title, $time] = $this->pupitre->calls_to('deliver')[0];
        $this->assertSame([$row->requestid, 'pc1', 'Web & more'], [$request, $desktop, $title]);
        $this->assertSame([(int) $this->student->id, 'alumno'], [$person->id, $person->role]);
        $this->assertEquals($assign->get_user_submission($this->student->id, false)->timemodified, $time);

        $events = $this->redirectEvents();
        $messages = $this->redirectMessages();
        $row = $this->finish($assign);
        $this->assertSame(delivery::FROZEN, $row->status);
        $this->assertEquals($this->clock->time(), $row->timefrozen);
        $this->assertEquals($this->clock->time() + 90 * DAYSECS, $row->timeexpires);
        $this->assertSame(hash('sha256', $row->requestid), $row->hash);
        $this->assertCount(1, $messages->get_messages());
        $frozen = array_filter($events->get_events(), fn($e) => $e instanceof \assignsubmission_pupitre\event\machine_frozen);
        $this->assertCount(1, $frozen);

        // Asking again changes nothing and nobody is told twice.
        $this->clock->bump(60);
        delivery::update($row->id);
        $this->assertCount(1, $messages->get_messages());
        $this->assertCount(1, $this->pupitre->calls_to('deliver'));
    }

    public function test_draft_is_not_stored_until_it_is_submitted(): void {
        $assign = $this->assignment(['submissiondrafts' => 1]);
        $this->save($assign, 'pc1');
        $this->assertSame(delivery::CHOSEN, $this->row($assign)->status);
        $this->assertSame([], $this->pupitre->calls_to('deliver'));
        $this->submit_for_grading($this->student, $assign);
        $this->assertSame(delivery::FREEZING, $this->row($assign)->status);
    }

    public function test_only_own_desktops(): void {
        $assign = $this->assignment();
        $other = $this->getDataGenerator()->create_and_enrol($this->course, 'student');
        $this->pupitre->give($other->id, 'pc2');
        $this->pupitre->give($this->student->id, 'full', 'No space left.');
        $this->assertFalse($this->save($assign, 'pc2'));
        $this->assertFalse($this->save($assign, 'full'));
        $this->assertFalse($this->save($assign, ''));
        $this->assertSame([], $this->pupitre->calls_to('deliver'));
    }

    public function test_second_delivery_replaces_the_first_one_only_when_it_is_stored(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        // While it is being stored, another one cannot be handed in.
        $this->assertFalse($this->save($assign, 'pc1'));
        $first = $this->finish($assign);

        $this->pupitre->refuse = 'No space left.';
        $this->save($assign, 'pc1');
        $row = $this->row($assign);
        $this->assertSame([delivery::FAILED, 'No space left.'], [$row->status, $row->message]);
        $this->assertSame([$first->deliveryid, $first->hash], [$row->deliveryid, $row->hash]);
        $this->assertTrue(delivery::can_open($row));
        $this->assertSame([], $this->released());

        $this->pupitre->refuse = '';
        $this->assertTrue(delivery::request($assign, $row->submission, true));
        $second = $this->finish($assign);
        $this->assertNotSame($first->deliveryid, $second->deliveryid);
        $this->assertSame([$first->deliveryid], $this->released());
    }

    public function test_keeping_the_machine_does_not_store_it_again(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $first = $this->finish($assign);
        $this->save($assign, \assign_submission_pupitre::KEEP);
        $this->assertCount(1, $this->pupitre->calls_to('deliver'));
        $this->assertSame($first->deliveryid, $this->row($assign)->deliveryid);
    }

    public function test_pupitre_down(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $row = $this->row($assign);
        $this->pupitre->down = true;
        $this->clock->bump(HOURSECS);
        $this->assertSame(delivery::FREEZING, delivery::update($row->id)->status);
        // Pupitre comes back without memory: it is asked again with the same identifier and the original time.
        $this->pupitre->down = false;
        $this->pupitre->receipts = [];
        $this->clock->bump(HOURSECS);
        $this->assertSame(delivery::FREEZING, delivery::update($row->id)->status);
        $calls = $this->pupitre->calls_to('deliver');
        $this->assertCount(2, $calls);
        $this->assertSame([$calls[0][0], $calls[0][4]], [$calls[1][0], $calls[1][4]]);
        $this->pupitre->down = true;
        $this->clock->bump(DAYSECS);
        $messages = $this->redirectMessages();
        $this->assertSame(delivery::FAILED, delivery::update($row->id)->status);
        $this->assertCount(1, $messages->get_messages());
    }

    public function test_scheduled_task(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $row = $this->row($assign);
        $this->clock->bump(60);
        $this->pupitre->finish($row->requestid, $this->clock->time());
        (new \assignsubmission_pupitre\task\check_deliveries())->execute();
        $this->assertSame(delivery::FROZEN, $this->row($assign)->status);
    }

    public function test_back_to_draft(): void {
        $assign = $this->assignment(['submissiondrafts' => 1]);
        $this->save($assign, 'pc1');
        $this->submit_for_grading($this->student, $assign);
        $request = $this->row($assign)->requestid;
        $this->setUser($this->teacher);
        $assign->revert_to_draft($this->student->id);
        $this->assertSame(delivery::CHOSEN, $this->row($assign)->status);
        $this->assertSame([$request], $this->released());
    }

    public function test_new_attempt_keeps_the_old_machine(): void {
        $assign = $this->assignment(['attemptreopenmethod' => 'manual', 'maxattempts' => 3]);
        $this->save($assign, 'pc1');
        $first = $this->finish($assign);
        $this->grade_submission($this->teacher, $assign, $this->student, 40);
        $this->setUser($this->teacher);
        $_POST['sesskey'] = sesskey();
        $this->assertTrue($assign->testable_process_add_attempt($this->student->id));
        $this->assertTrue($this->save($assign, 'pc1'));
        $this->finish($assign);
        // Another attempt does not replace the machine of the first one in Pupitre.
        $this->assertSame([1, 2], array_column($this->pupitre->calls_to('deliver'), 6));
        $this->assertSame($first->deliveryid, delivery::get($first->submission)->deliveryid);
        $this->assertSame([], $this->released());
    }

    public function test_team_waits_for_everybody(): void {
        $mate = $this->getDataGenerator()->create_and_enrol($this->course, 'student');
        $this->pupitre->give($mate->id, 'pc2');
        $group = $this->getDataGenerator()->create_group(['courseid' => $this->course->id]);
        groups_add_member($group, $this->student);
        groups_add_member($group, $mate);
        $assign = $this->assignment([
            'teamsubmission' => 1, 'submissiondrafts' => 1, 'requireallteammemberssubmit' => 1,
        ]);
        $this->save($assign, 'pc1');
        $this->submit_for_grading($this->student, $assign);
        $this->assertSame([], $this->pupitre->calls_to('deliver'));
        $this->submit_for_grading($mate, $assign);
        // The desktop belongs to whoever chose it, not to the last one who pressed the button.
        $this->assertSame((int) $this->student->id, $this->pupitre->calls_to('deliver')[0][1]->id);
    }

    public function test_deleting(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $id = $this->finish($assign)->deliveryid;
        $this->setAdminUser();
        $assign->remove_submission($this->student->id);
        $this->assertNull($this->row($assign));
        $this->assertSame([$id], $this->released());
    }

    public function test_deleted_activity_can_come_back_from_the_bin(): void {
        set_config('coursebinenable', 1, 'tool_recyclebin');
        set_config('categorybinenable', 0, 'tool_recyclebin');
        set_config('coursebinexpiry', WEEKSECS, 'tool_recyclebin');
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $id = $this->finish($assign)->deliveryid;
        $this->setAdminUser();
        $assign->delete_instance();
        $this->assertSame([], $this->released());
        $this->clock->bump(WEEKSECS + 2 * DAYSECS);
        $this->assertSame([$id], $this->released());
    }

    public function test_machine_of_another_connection_cannot_be_opened(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $row = $this->finish($assign);
        $this->assertTrue(delivery::can_open($row));
        $this->pupitre->connection = 'another';
        $this->assertFalse(delivery::can_open($row));
    }

    public function test_blind_marking_hides_the_name_of_the_desktop(): void {
        global $PAGE;
        $PAGE->set_url('/');
        $assign = $this->assignment(['blindmarking' => 1]);
        $this->save($assign, 'pc1');
        $row = $this->finish($assign);
        $submission = $assign->get_user_submission($this->student->id, false);
        $output = $PAGE->get_renderer('core');
        $machine = new \assignsubmission_pupitre\output\machine($assign, $submission, $row);
        $student = $machine->export_for_template($output);
        $this->assertSame('Desktop pc1', $student['desktop']);
        $this->assertArrayNotHasKey('openurl', $student);
        $this->setUser($this->teacher);
        $teacher = $machine->export_for_template($output);
        $this->assertSame('', $teacher['desktop']);
        $this->assertArrayHasKey('openurl', $teacher);
    }
}
