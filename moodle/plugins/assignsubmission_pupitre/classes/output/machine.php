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

namespace assignsubmission_pupitre\output;

use assignsubmission_pupitre\local\delivery;
use core\url;

/**
 * What was handed in: its state, its receipt and the ways to go on.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class machine implements \renderable, \templatable {
    /**
     * Constructor.
     *
     * @param \assign $assign
     * @param \stdClass $submission
     * @param \stdClass $row
     */
    public function __construct(
        /** @var \assign Assignment. */
        private readonly \assign $assign,
        /** @var \stdClass Submission. */
        private readonly \stdClass $submission,
        /** @var \stdClass Its machine. */
        private readonly \stdClass $row,
    ) {
    }

    #[\Override]
    public function export_for_template(\renderer_base $output): array {
        global $USER;
        $row = $this->row;
        $grader = $this->assign->can_grade();
        $params = ['id' => $this->assign->get_course_module()->id, 'sesskey' => sesskey()];
        $data = [
            'chosen' => $row->status === delivery::CHOSEN,
            'pending' => delivery::is_pending($row),
            'failed' => $row->status === delivery::FAILED,
            'reason' => $row->message,
            'stored' => (bool) $row->timefrozen,
            'grader' => $grader,
            'desktop' => $row->timefrozen ? $row->deliveryname : $row->desktopname,
        ];
        if ($grader && $this->assign->is_blind_marking()) {
            // The name of a desktop may give away whose it is.
            $data['desktop'] = '';
        }
        if ($row->timefrozen) {
            $data += [
                'requested' => userdate($row->timedelivered),
                'frozen' => userdate($row->timefrozen),
                'size' => display_size($row->filesize),
                'expires' => $row->timeexpires ? userdate($row->timeexpires, get_string('strftimedate', 'langconfig')) : '',
                'hash' => $row->hash,
                'shorthash' => implode(' ', str_split(substr($row->hash, 0, 16), 4)),
            ];
        }
        if ($grader && $row->timefrozen) {
            $data['canopen'] = delivery::can_open($row);
            $data['elsewhere'] = !$data['canopen'];
            $data['openurl'] = (new url(
                '/mod/assign/submission/pupitre/open.php',
                $params + ['submission' => $this->submission->id],
            ))->out(false);
        }
        if ($data['failed'] && self::can_retry($this->assign, $this->submission, $USER->id)) {
            $data['retryurl'] = (new url('/mod/assign/submission/pupitre/retry.php', $params))->out(false);
        }
        return $data;
    }

    /**
     * Whether a student can ask again for a machine that could not be stored. The deadline does not matter: the work was
     * handed in and the receipt shows when it was stored.
     *
     * @param \assign $assign
     * @param \stdClass $submission
     * @param int $userid
     * @return bool
     */
    public static function can_retry(\assign $assign, \stdClass $submission, int $userid): bool {
        if ($submission->status !== ASSIGN_SUBMISSION_STATUS_SUBMITTED || empty($submission->latest)) {
            return false;
        }
        $flags = $assign->get_user_flags($userid, false);
        if ($flags && $flags->locked || !has_capability('mod/assign:submit', $assign->get_context(), $userid, false)) {
            return false;
        }
        $row = delivery::get($submission->id);
        return $row && (int) $row->userid === $userid;
    }

    /**
     * Receipt as a text file, for whoever downloads all the submissions.
     *
     * @param \stdClass $row
     * @return string
     */
    public static function receipt_text(\stdClass $row): string {
        $lines = [
            'requestedon' => userdate($row->timedelivered),
            'frozenon' => userdate($row->timefrozen),
            'size' => display_size($row->filesize) . " ($row->filesize B)",
            'hash' => "SHA-256 $row->hash",
            'deliveryid' => $row->deliveryid ?: '-',
        ];
        $text = '';
        foreach ($lines as $string => $value) {
            $text .= get_string($string, 'assignsubmission_pupitre') . ': ' . $value . "\r\n";
        }
        return $text;
    }
}
