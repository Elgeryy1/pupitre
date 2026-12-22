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

namespace assignsubmission_pupitre\backup;

use assignsubmission_pupitre\local\delivery;
use assignsubmission_pupitre\pupitre_testcase;

defined('MOODLE_INTERNAL') || die();

global $CFG;
require_once(__DIR__ . '/../pupitre_testcase.php');
require_once($CFG->dirroot . '/backup/util/includes/backup_includes.php');
require_once($CFG->dirroot . '/backup/util/includes/restore_includes.php');

/**
 * Tests of the backup.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
#[\PHPUnit\Framework\Attributes\CoversClass(\backup_assignsubmission_pupitre_subplugin::class)]
#[\PHPUnit\Framework\Attributes\CoversClass(\restore_assignsubmission_pupitre_subplugin::class)]
final class backup_restore_test extends pupitre_testcase {
    /**
     * Backs up the course with its people and restores it in a new one.
     *
     * @param callable|null $between Something to do before restoring.
     * @return \stdClass|null Row of the restored submission.
     */
    private function copy_course(?callable $between = null): ?\stdClass {
        global $CFG, $DB, $USER;
        $this->setAdminUser();
        $CFG->keeptempdirectoriesonbackup = true;
        $backup = new \backup_controller(
            \backup::TYPE_1COURSE,
            $this->course->id,
            \backup::FORMAT_MOODLE,
            \backup::INTERACTIVE_NO,
            \backup::MODE_SAMESITE,
            $USER->id,
        );
        $backup->get_plan()->get_setting('users')->set_value(true);
        $id = $backup->get_backupid();
        $backup->execute_plan();
        $backup->destroy();
        if ($between) {
            $between();
        }
        $course = \restore_dbops::create_new_course('Copy', 'COPY', $this->course->category);
        $restore = new \restore_controller(
            $id,
            $course,
            \backup::INTERACTIVE_NO,
            \backup::MODE_SAMESITE,
            $USER->id,
            \backup::TARGET_NEW_COURSE,
        );
        $this->assertTrue($restore->execute_precheck());
        $restore->execute_plan();
        $restore->destroy();
        $row = $DB->get_record_sql(
            'SELECT p.* FROM {assignsubmission_pupitre} p JOIN {assign} a ON a.id = p.assignment WHERE a.course = ?',
            [$course],
        );
        return $row ?: null;
    }

    public function test_same_site(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $old = $this->finish($assign);
        $new = $this->copy_course();
        $this->assertSame([$old->deliveryid, $old->hash, $old->userid], [$new->deliveryid, $new->hash, $new->userid]);
        $this->assertTrue(delivery::can_open($new));
        // Two courses share the machine: it is not forgotten until both let it go.
        $assign->remove_submission($this->student->id);
        $this->assertSame([], $this->released());
        delivery::delete('id = ?', [$new->id]);
        $this->assertSame([$old->deliveryid], $this->released());
    }

    public function test_another_connection_only_gets_the_receipt(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $old = $this->finish($assign);
        $new = $this->copy_course(function () {
            $this->pupitre->connection = 'another';
        });
        $this->assertSame(['', ''], [$new->deliveryid, $new->desktopid]);
        $this->assertSame([$old->hash, $old->timefrozen], [$new->hash, $new->timefrozen]);
        $this->assertFalse(delivery::can_open($new));
    }

    public function test_machine_on_its_way(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $new = $this->copy_course();
        $this->assertSame([delivery::CHOSEN, ''], [$new->status, $new->requestid]);
        $this->assertSame(delivery::FREEZING, $this->row($assign)->status);
    }
}
