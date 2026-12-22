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

defined('MOODLE_INTERNAL') || die();

global $CFG;
require_once($CFG->libdir . '/filelib.php');

/**
 * Talks to a real Pupitre. The other side is described in moodle/PUPITRE.md.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class http_client implements client {
    /** @var string Where the operations hang from. */
    const BASE = '/api/moodle/v1/';

    /** @var int Bytes that are read of an answer. */
    const MAXBYTES = 1048576;

    /**
     * Constructor.
     *
     * @param string $url Address of Pupitre for this server.
     * @param string $publicurl Address of Pupitre for browsers.
     * @param string $connection
     * @param string $secret
     */
    public function __construct(
        /** @var string Address of Pupitre for this server. */
        private readonly string $url,
        /** @var string Address of Pupitre for browsers. */
        private readonly string $publicurl,
        /** @var string Identifier of this Moodle in Pupitre. */
        private readonly string $connection,
        /** @var string Shared secret. */
        #[\SensitiveParameter] private readonly string $secret,
    ) {
    }

    /**
     * Client with what the administrator has written.
     *
     * @return self
     */
    public static function from_settings(): self {
        $config = get_config('assignsubmission_pupitre');
        $secret = '';
        if (!empty($config->secret)) {
            try {
                $secret = \core\encryption::decrypt($config->secret);
            } catch (\moodle_exception $e) {
                // The site was moved without its key: the secret has to be written again.
                debugging('assignsubmission_pupitre: the secret cannot be read', DEBUG_DEVELOPER);
            }
        }
        $url = rtrim($config->url ?? '', '/');
        return new self($url, rtrim($config->publicurl ?? '', '/') ?: $url, trim($config->connection ?? ''), trim($secret));
    }

    #[\Override]
    public function is_configured(): bool {
        return $this->url !== '' && $this->connection !== '' && $this->secret !== '';
    }

    #[\Override]
    public function connection(): string {
        return $this->connection;
    }

    #[\Override]
    public function info(): array {
        $data = $this->call('estado', []);
        return [
            'nombre' => self::text($data['nombre'] ?? ''),
            'categoria' => self::text($data['categoria'] ?? ''),
            'version' => self::text($data['version'] ?? ''),
        ];
    }

    #[\Override]
    public function templates(): array {
        $templates = [];
        foreach (self::rows($this->call('plantillas', []), 'plantillas') as $row) {
            $templates[self::id($row['id'] ?? '')] = self::text($row['nombre'] ?? '');
        }
        return $templates;
    }

    #[\Override]
    public function desktops(person $person, string $template): array {
        $desktops = [];
        $data = $this->call('escritorios', ['persona' => $person->export(), 'plantilla' => $template]);
        foreach (self::rows($data, 'escritorios') as $row) {
            $id = self::id($row['id'] ?? '');
            $desktops[$id] = new desktop(
                $id,
                self::text($row['nombre'] ?? ''),
                ($row['encendido'] ?? false) === true,
                self::number($row['bytes'] ?? 0),
                self::text($row['pega'] ?? ''),
                self::text($row['aviso'] ?? ''),
            );
        }
        return $desktops;
    }

    #[\Override]
    public function prepare(person $person, string $template): void {
        $this->call('preparar', ['persona' => $person->export(), 'plantilla' => $template]);
    }

    #[\Override]
    public function open_desktop(person $person, string $desktop): \moodle_url {
        return $this->entry(['persona' => $person->export(), 'escritorio' => $desktop]);
    }

    #[\Override]
    public function open_copy(person $person, string $request, string $label): \moodle_url {
        return $this->entry(['persona' => $person->export(), 'peticion' => $request, 'rotulo' => $label]);
    }

    /**
     * Asks for a pass and builds the address with it. Pupitre never chooses where the browser goes.
     *
     * @param array $data
     * @return \moodle_url
     */
    private function entry(array $data): \moodle_url {
        $pass = $this->call('entrada', $data)['pase'] ?? '';
        if (!is_string($pass) || !preg_match('/^[A-Za-z0-9_-]{32,128}$/', $pass)) {
            throw new unreachable_exception('entrada: no pass');
        }
        return new \moodle_url($this->publicurl . '/moodle/entrar', ['pase' => $pass]);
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
        return self::receipt($this->call('entregar', [
            'peticion' => $request,
            'persona' => $person->export(),
            'escritorio' => $desktop,
            'titulo' => $title,
            'solicitada' => $time,
            'tarea' => (string) $assignment,
            'intento' => $attempt,
        ]));
    }

    #[\Override]
    public function status(string $request): ?receipt {
        try {
            return self::receipt($this->call('entrega', ['peticion' => $request]));
        } catch (pupitre_exception $e) {
            if ($e->status === 404) {
                return null;
            }
            throw $e;
        }
    }

    #[\Override]
    public function release(array $requests): void {
        $this->call('soltar', ['peticiones' => array_values($requests)]);
    }

    /**
     * Reads a receipt.
     *
     * @param array $data
     * @return receipt
     */
    private static function receipt(array $data): receipt {
        $status = $data['estado'] ?? '';
        if (!in_array($status, [receipt::FREEZING, receipt::FROZEN, receipt::FAILED, receipt::DELETED], true)) {
            throw new unreachable_exception('unknown status');
        }
        $hash = $data['huella'] ?? '';
        $time = self::number($data['congelada'] ?? 0);
        if ($status === receipt::FROZEN && (!$time || !is_string($hash) || !preg_match('/^[0-9a-f]{64}$/', $hash))) {
            throw new unreachable_exception('incomplete receipt');
        }
        return new receipt(
            $status,
            $time,
            self::number($data['bytes'] ?? 0),
            $status === receipt::FROZEN ? $hash : '',
            self::text($data['motivo'] ?? ''),
            self::number($data['se_borra'] ?? 0),
        );
    }

    /**
     * Makes a signed request and checks that the answer is signed too.
     *
     * @param string $operation
     * @param array $data
     * @return array
     */
    private function call(string $operation, array $data): array {
        if (!$this->is_configured()) {
            throw new unreachable_exception('', 'notconfigured');
        }
        $url = $this->url . self::BASE . $operation;
        $path = parse_url($url, PHP_URL_PATH);
        $body = json_encode((object) $data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
        $time = \core\di::get(\core\clock::class)->time();
        $nonce = bin2hex(random_bytes(16));
        [$status, $headers, $answer] = $this->send($url, [
            'Content-Type: application/json',
            'X-Pupitre-Conexion: ' . $this->connection,
            'X-Pupitre-Fecha: ' . $time,
            'X-Pupitre-Unica: ' . $nonce,
            'X-Pupitre-Firma: ' . signature::request($this->secret, $this->connection, $path, $time, $nonce, $body),
        ], $body);

        $expected = signature::response($this->secret, $this->connection, $nonce, $status, $answer);
        if (!hash_equals($expected, $headers['x-pupitre-firma'] ?? '')) {
            // Without a signature it may be a proxy, another program in the same port or a wrong secret.
            throw new unreachable_exception("$operation: HTTP $status without a valid signature", 'untrusted');
        }
        $answer = json_decode($answer, true);
        if (!is_array($answer)) {
            throw new unreachable_exception("$operation: HTTP $status");
        }
        $reason = self::text($answer['error'] ?? '');
        // A full disk does not get better by itself: whoever hands in has to know now.
        if ($status >= 500 && $status !== 507) {
            throw new unreachable_exception("$operation: HTTP $status", $reason === '' ? 'unreachable' : 'pupitresays', $reason);
        }
        if ($status >= 400) {
            throw new pupitre_exception($reason ?: "HTTP $status", $status);
        }
        return $answer;
    }

    /**
     * Sends a request. Apart so that it can be tested without a network.
     *
     * @param string $url
     * @param string[] $headers
     * @param string $body
     * @return array Status, headers (names in lower case) and body.
     */
    protected function send(string $url, array $headers, string $body): array {
        $cache = \cache::make('assignsubmission_pupitre', 'unreachable');
        if ($cache->get('down')) {
            throw new unreachable_exception('it did not answer a moment ago');
        }
        // Pupitre usually lives in the local network, which Moodle blocks. Only administrators can write this address.
        $curl = new \curl(['ignoresecurity' => true]);
        $curl->setHeader($headers);
        $answer = $curl->post($url, $body, [
            'CURLOPT_CONNECTTIMEOUT' => 3,
            'CURLOPT_TIMEOUT' => 10,
            'CURLOPT_FOLLOWLOCATION' => 0,
            'CURLOPT_NOPROGRESS' => false,
            'CURLOPT_PROGRESSFUNCTION' => fn($handle, $total, $done): int => $done > self::MAXBYTES ? 1 : 0,
        ]);
        if ($curl->get_errno()) {
            $cache->set('down', 1);
            throw new unreachable_exception($curl->error);
        }
        $names = [];
        foreach ($curl->getResponse() as $name => $value) {
            $names[strtolower($name)] = is_array($value) ? end($value) : $value;
        }
        return [(int) ($curl->get_info()['http_code'] ?? 0), $names, (string) $answer];
    }

    /**
     * A list of rows inside an answer.
     *
     * @param array $data
     * @param string $key
     * @return array[]
     */
    private static function rows(array $data, string $key): array {
        return array_slice(array_filter((array) ($data[$key] ?? []), 'is_array'), 0, 200);
    }

    /**
     * An identifier given by Pupitre.
     *
     * @param mixed $value
     * @return string
     */
    private static function id(mixed $value): string {
        if (!is_string($value) || !preg_match('/^[A-Za-z0-9_-]{1,64}$/', $value)) {
            throw new unreachable_exception('wrong identifier');
        }
        return $value;
    }

    /**
     * A number that is not negative.
     *
     * @param mixed $value
     * @return int
     */
    private static function number(mixed $value): int {
        return is_int($value) || is_float($value) ? max(0, (int) $value) : 0;
    }

    /**
     * Plain text to show. Whoever prints it has to escape it.
     *
     * @param mixed $value
     * @return string
     */
    private static function text(mixed $value): string {
        return is_string($value) ? \core_text::substr(trim(fix_utf8($value)), 0, 255) : '';
    }
}
