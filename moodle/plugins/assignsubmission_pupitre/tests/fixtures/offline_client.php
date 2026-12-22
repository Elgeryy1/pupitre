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

use assignsubmission_pupitre\local\http_client;
use assignsubmission_pupitre\local\signature;

/**
 * The real client, but its requests do not leave the test.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class offline_client extends http_client {
    /** @var string Secret of this side. */
    const SECRET = 'a secret for the tests';

    /** @var array Last request: address, headers and body. */
    public array $sent = [];

    /**
     * Constructor.
     *
     * @param int $status Status of the answer.
     * @param array $answer Answer.
     * @param string $signer Secret of the other side.
     * @param string $connection Connection of this side.
     */
    public function __construct(
        /** @var int Status of the answer. */
        private readonly int $status,
        /** @var array Answer. */
        private readonly array $answer,
        /** @var string Secret of the other side. */
        private readonly string $signer = self::SECRET,
        string $connection = 'c1',
    ) {
        parent::__construct('http://10.0.0.2:8088', 'https://pupitre.example', $connection, self::SECRET);
    }

    #[\Override]
    protected function send(string $url, array $headers, string $body): array {
        $names = [];
        foreach ($headers as $header) {
            [$name, $value] = explode(': ', $header, 2);
            $names[$name] = $value;
        }
        $this->sent = [$url, $names, $body];
        $answer = json_encode((object) $this->answer);
        $signature = signature::response($this->signer, 'c1', $names['X-Pupitre-Unica'], $this->status, $answer);
        return [$this->status, ['x-pupitre-firma' => $signature], $answer];
    }
}
