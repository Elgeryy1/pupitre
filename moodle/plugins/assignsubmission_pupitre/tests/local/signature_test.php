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
 * Tests of the signature. The same values are in moodle/PUPITRE.md: both sides must get them.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
#[\PHPUnit\Framework\Attributes\CoversClass(signature::class)]
final class signature_test extends \basic_testcase {
    public function test_vectors(): void {
        $nonce = '000102030405060708090a0b0c0d0e0f';
        $this->assertSame(
            'b9cfd985864156edbcaaf2e6c51f4933dc8b3b65a54232cb907e736d212b1319',
            signature::request('secreto-de-ejemplo', 'moodle-1', '/api/moodle/v1/estado', 1800000000, $nonce, '{}'),
        );
        $this->assertSame(
            '4d9ae4778f24bd84a991e9989141bfa7971ea2a9491562c0c2d2f4d9680d67d2',
            signature::response('secreto-de-ejemplo', 'moodle-1', $nonce, 200, '{"nombre":"Aula"}'),
        );
    }
}
