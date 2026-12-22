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

use assignsubmission_pupitre\offline_client;

defined('MOODLE_INTERNAL') || die();

require_once(__DIR__ . '/../fixtures/offline_client.php');

/**
 * Tests of the conversation with Pupitre.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
#[\PHPUnit\Framework\Attributes\CoversClass(http_client::class)]
#[\PHPUnit\Framework\Attributes\CoversClass(person::class)]
final class http_client_test extends \advanced_testcase {
    public function test_request_is_signed(): void {
        $this->mock_clock_with_frozen(1800000000);
        $client = new offline_client(200, ['nombre' => 'Aula', 'categoria' => 'smx', 'version' => '3']);
        $this->assertSame(['nombre' => 'Aula', 'categoria' => 'smx', 'version' => '3'], $client->info());
        [$url, $headers, $body] = $client->sent;
        $nonce = $headers['X-Pupitre-Unica'];
        $this->assertSame('http://10.0.0.2:8088/api/moodle/v1/estado', $url);
        $this->assertSame('{}', $body);
        $this->assertSame('1800000000', $headers['X-Pupitre-Fecha']);
        $this->assertMatchesRegularExpression('/^[0-9a-f]{32}$/', $nonce);
        $this->assertSame(
            signature::request(offline_client::SECRET, 'c1', '/api/moodle/v1/estado', 1800000000, $nonce, '{}'),
            $headers['X-Pupitre-Firma'],
        );
        $this->assertStringNotContainsString(offline_client::SECRET, json_encode($client->sent));
        $client->info();
        $this->assertNotSame($nonce, $client->sent[1]['X-Pupitre-Unica']);
    }

    public function test_answer_with_another_secret_is_refused(): void {
        $this->expectException(unreachable_exception::class);
        (new offline_client(200, ['nombre' => 'Impostor'], 'another secret'))->info();
    }

    public function test_answer_for_another_connection_is_refused(): void {
        $this->expectException(unreachable_exception::class);
        (new offline_client(200, ['nombre' => 'Aula'], offline_client::SECRET, 'c2'))->info();
    }

    public function test_errors(): void {
        try {
            (new offline_client(409, ['error' => 'No <b>queda</b> sitio.']))->status('x');
            $this->fail('An exception was expected.');
        } catch (pupitre_exception $e) {
            $this->assertSame('No <b>queda</b> sitio.', $e->reason);
            $this->assertStringNotContainsString('<b>', $e->getMessage());
        }
        $this->assertNull((new offline_client(404, ['error' => 'No existe.']))->status('x'));
        $this->expectException(unreachable_exception::class);
        (new offline_client(503, ['error' => 'Arrancando']))->status('x');
    }

    public function test_full_disk_is_said_at_once(): void {
        $this->expectException(pupitre_exception::class);
        $this->expectExceptionMessage('No queda sitio');
        (new offline_client(507, ['error' => 'No queda sitio en el servidor.']))->status('x');
    }

    public function test_maintenance_is_tried_again_and_says_why(): void {
        $this->expectException(unreachable_exception::class);
        $this->expectExceptionMessage('mantenimiento');
        (new offline_client(503, ['error' => 'Pupitre está en mantenimiento.']))->status('x');
    }

    /**
     * Receipts that say nothing useful.
     *
     * @return array
     */
    public static function wrong_receipts(): array {
        $good = ['estado' => 'guardada', 'congelada' => 1800000000, 'bytes' => 5, 'huella' => str_repeat('a', 64)];
        return [
            'unknown status' => [['estado' => 'otra cosa']],
            'no status' => [[]],
            'no hash' => [['huella' => ''] + $good],
            'hash that is not one' => [['huella' => '<script>'] + $good],
            'no time' => [['congelada' => 0] + $good],
        ];
    }

    /**
     * A receipt that is not complete does not count as stored.
     *
     * @param array $answer
     */
    #[\PHPUnit\Framework\Attributes\DataProvider('wrong_receipts')]
    public function test_wrong_receipts(array $answer): void {
        $this->expectException(unreachable_exception::class);
        (new offline_client(200, $answer))->status('x');
    }

    public function test_receipt(): void {
        $receipt = (new offline_client(200, [
            'estado' => 'guardada', 'congelada' => 1800000000, 'bytes' => 5, 'huella' => str_repeat('a', 64),
        ]))->status('x');
        $this->assertSame([receipt::FROZEN, 1800000000, 5], [$receipt->status, $receipt->timefrozen, $receipt->size]);
    }

    public function test_entry(): void {
        $this->resetAfterTest();
        set_config('sendname', 0, 'assignsubmission_pupitre');
        $user = $this->getDataGenerator()->create_user();
        $pass = str_repeat('Ab-_', 10);
        $client = new offline_client(200, ['pase' => $pass]);
        $url = $client->open_copy(person::teacher($user->id), 'r1', 'Participante 3');
        // The browser goes to the public address, not to the one between servers.
        $this->assertSame("https://pupitre.example/moodle/entrar?pase=$pass", $url->out(false));
        $sent = json_decode($client->sent[2], true);
        $this->assertSame(['id' => (string) $user->id, 'rol' => 'docente'], $sent['persona']);
        $this->expectException(unreachable_exception::class);
        (new offline_client(200, ['pase' => 'x&otro=1']))->open_desktop(person::student($user->id), 'pc1');
    }

    public function test_name_is_sent_only_if_allowed(): void {
        $this->resetAfterTest();
        $user = $this->getDataGenerator()->create_user(['firstname' => 'Jan', 'lastname' => 'Serra']);
        set_config('sendname', 0, 'assignsubmission_pupitre');
        $this->assertSame(['id' => (string) $user->id, 'rol' => 'alumno'], person::student($user->id)->export());
        set_config('sendname', 1, 'assignsubmission_pupitre');
        $this->assertSame('Jan Serra', person::student($user->id)->export()['nombre']);
    }

    public function test_not_configured(): void {
        $client = http_client::from_settings();
        $this->assertFalse($client->is_configured());
        $this->expectException(unreachable_exception::class);
        $client->info();
    }

    public function test_secret_is_stored_encrypted(): void {
        $this->resetAfterTest();
        set_config('url', 'http://10.0.0.2:8088/', 'assignsubmission_pupitre');
        set_config('connection', 'c1', 'assignsubmission_pupitre');
        set_config('secret', \core\encryption::encrypt(offline_client::SECRET), 'assignsubmission_pupitre');
        $this->assertStringNotContainsString(offline_client::SECRET, get_config('assignsubmission_pupitre', 'secret'));
        $this->assertTrue(http_client::from_settings()->is_configured());
    }
}
