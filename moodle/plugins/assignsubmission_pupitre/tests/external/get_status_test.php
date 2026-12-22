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

namespace assignsubmission_pupitre\external;

use assignsubmission_pupitre\pupitre_testcase;

defined('MOODLE_INTERNAL') || die();

require_once(__DIR__ . '/../pupitre_testcase.php');

/**
 * Tests of the question that the page of the student repeats.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
#[\PHPUnit\Framework\Attributes\CoversClass(get_status::class)]
final class get_status_test extends pupitre_testcase {
    public function test_execute(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $row = $this->row($assign);
        $this->clock->bump(10);
        $this->assertSame(['pending' => true], get_status::execute($row->submission));
        $this->finish($assign);
        $this->assertSame(['pending' => false], get_status::execute($row->submission));
    }

    public function test_others_cannot_ask(): void {
        $assign = $this->assignment();
        $this->save($assign, 'pc1');
        $id = $this->row($assign)->submission;
        $this->setUser($this->getDataGenerator()->create_and_enrol($this->course, 'student'));
        $this->expectException(\required_capability_exception::class);
        get_status::execute($id);
    }
}
