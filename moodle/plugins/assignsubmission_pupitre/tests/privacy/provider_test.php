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

namespace assignsubmission_pupitre\privacy;

use assignsubmission_pupitre\local\delivery;
use assignsubmission_pupitre\pupitre_testcase;
use core_privacy\local\request\writer;
use mod_assign\privacy\assign_plugin_request_data;

defined('MOODLE_INTERNAL') || die();

require_once(__DIR__ . '/../pupitre_testcase.php');

/**
 * Tests of the privacy provider.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
#[\PHPUnit\Framework\Attributes\CoversClass(provider::class)]
final class provider_test extends pupitre_testcase {
    public function test_metadata(): void {
        $items = provider::get_metadata(new \core_privacy\local\metadata\collection('assignsubmission_pupitre'))->get_collection();
        $this->assertCount(2, $items);
        foreach ($items as $item) {
            foreach ([$item->get_summary(), ...array_values($item->get_privacy_fields())] as $string) {
                $this->assertTrue(get_string_manager()->string_exists($string, 'assignsubmission_pupitre'), $string);
            }
        }
    }

    public function test_export(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $hash = $this->finish($assign)->hash;
        $submission = $assign->get_user_submission($this->student->id, false);
        $context = $assign->get_context();
        provider::export_submission_user_data(new assign_plugin_request_data($context, $assign, $submission, ['Attempt 1']));
        $path = ['Attempt 1', get_string('privacy:path', 'assignsubmission_pupitre')];
        $data = writer::with_context($context)->get_data($path);
        $this->assertSame([$hash, 'Desktop pc1'], [$data->hash, $data->desktop]);
    }

    public function test_people(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $context = $assign->get_context();
        $list = new \core_privacy\local\request\contextlist();
        provider::get_context_for_userid_within_submission($this->student->id, $list);
        $this->assertEquals([$context->id], $list->get_contextids());
        $users = new \core_privacy\local\request\userlist($context, 'mod_assign');
        provider::get_userids_from_context($users);
        $this->assertEquals([$this->student->id], $users->get_userids());
        $students = new \mod_assign\privacy\useridlist($this->teacher->id, $assign->get_instance()->id);
        provider::get_student_user_ids($students);
        $this->assertEquals([$this->student->id], array_column($students->get_userids(), 'id'));
    }

    public function test_deletion_reaches_pupitre(): void {
        $other = $this->getDataGenerator()->create_and_enrol($this->course, 'student');
        $this->pupitre->give($other->id, 'pc2');
        $assign = $this->assignment();
        $this->save($assign, 'pc2', $other);
        $this->save($assign, 'pc1');
        $id = $this->finish($assign)->deliveryid;
        $submission = $assign->get_user_submission($this->student->id, false);
        provider::delete_submission_for_userid(new assign_plugin_request_data($assign->get_context(), $assign, $submission));
        $this->assertNull(delivery::get($submission->id));
        $this->assertSame([$id], $this->released());

        $rest = $this->row($assign, $other);
        $data = new assign_plugin_request_data($assign->get_context(), $assign);
        $data->set_userids([$other->id]);
        $data->populate_submissions_and_grades();
        provider::delete_submissions($data);
        $this->assertNull(delivery::get($rest->submission));
        $this->assertSame([$rest->requestid], $this->released());
    }
}
