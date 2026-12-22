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
 * Signature of what Moodle and Pupitre say to each other.
 *
 * HMAC-SHA256 over the lines that identify a message. The secret never travels. Pupitre rejects a request whose time
 * is more than MAXAGE seconds away from its own or whose nonce it has already seen, and answers with its own signature
 * over the same nonce, so that an answer cannot be forged or taken from another request.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class signature {
    /** @var string First line of every signed message: the version of the protocol. */
    const PROTOCOL = 'PUPITRE-MOODLE-1';

    /** @var int Seconds of difference that Pupitre admits between both clocks. */
    const MAXAGE = 60;

    /**
     * Signs a request.
     *
     * @param string $secret
     * @param string $connection
     * @param string $path Path of the request, from the root of the server. Never carries a query.
     * @param int $time
     * @param string $nonce
     * @param string $body
     * @return string 64 hexadecimal digits.
     */
    public static function request(
        #[\SensitiveParameter] string $secret,
        string $connection,
        string $path,
        int $time,
        string $nonce,
        string $body,
    ): string {
        return self::sign($secret, ['peticion', $connection, 'POST', $path, $time, $nonce, hash('sha256', $body)]);
    }

    /**
     * Signs an answer.
     *
     * @param string $secret
     * @param string $connection
     * @param string $nonce The one of the request.
     * @param int $status HTTP status.
     * @param string $body
     * @return string 64 hexadecimal digits.
     */
    public static function response(
        #[\SensitiveParameter] string $secret,
        string $connection,
        string $nonce,
        int $status,
        string $body,
    ): string {
        return self::sign($secret, ['respuesta', $connection, $nonce, $status, hash('sha256', $body)]);
    }

    /**
     * Signs some lines.
     *
     * @param string $secret
     * @param array $lines
     * @return string
     */
    private static function sign(#[\SensitiveParameter] string $secret, array $lines): string {
        return hash_hmac('sha256', implode("\n", [self::PROTOCOL, ...$lines]), $secret);
    }
}
