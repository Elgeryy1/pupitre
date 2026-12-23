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
require_once($CFG->dirroot . '/mod/assign/locallib.php');

/**
 * The machine of a submission: the row of assignsubmission_pupitre and what happens to it.
 *
 * A row keeps two things apart. "status" and "requestid" follow the last machine that was requested. "deliveryid" and
 * the columns of the receipt belong to the last one that was really stored, so that a second delivery that goes wrong
 * does not lose the first one.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class delivery {
    /** @var string Table. */
    const TABLE = 'assignsubmission_pupitre';

    /** @var string Desktop chosen, but the work has not been submitted for grading. */
    const CHOSEN = 'chosen';

    /** @var string Submitted. Pupitre does not know yet. */
    const WAITING = 'waiting';

    /** @var string Pupitre is storing it. */
    const FREEZING = 'freezing';

    /** @var string Stored. */
    const FROZEN = 'frozen';

    /** @var string It could not be stored. */
    const FAILED = 'failed';

    /** @var int Seconds without being able to reach Pupitre before giving up. */
    const GIVEUP = DAYSECS;

    /** @var int Seconds between two questions about the same machine. */
    const PAUSE = 3;

    /**
     * Row of a submission.
     *
     * @param int $submissionid
     * @return \stdClass|null
     */
    public static function get(int $submissionid): ?\stdClass {
        global $DB;
        return $DB->get_record(self::TABLE, ['submission' => $submissionid]) ?: null;
    }

    /**
     * Whether a machine is on its way.
     *
     * @param \stdClass|null $row
     * @return bool
     */
    public static function is_pending(?\stdClass $row): bool {
        return $row && in_array($row->status, [self::WAITING, self::FREEZING], true);
    }

    /**
     * Whether there is a stored machine that this Moodle can open.
     *
     * @param \stdClass|null $row
     * @return bool
     */
    public static function can_open(?\stdClass $row): bool {
        return $row && $row->deliveryid !== '' && $row->connection === \core\di::get(client::class)->connection();
    }

    /**
     * Notes down the desktop with which somebody wants to do their delivery.
     *
     * @param \stdClass $submission
     * @param int $userid Owner of the desktop.
     * @param desktop $desktop
     * @return array The row and whether it is new.
     */
    public static function choose(\stdClass $submission, int $userid, desktop $desktop): array {
        global $DB;
        $row = self::get($submission->id);
        $isnew = !$row;
        $row = $row ?? (object) ['assignment' => $submission->assignment, 'submission' => $submission->id];
        $row->userid = $userid;
        $row->desktopid = $desktop->id;
        $row->desktopname = $desktop->name;
        $row->status = self::CHOSEN;
        $row->message = '';
        $row->timemodified = self::now();
        if ($isnew) {
            $row->id = $DB->insert_record(self::TABLE, $row);
            $row = self::get($submission->id);
        } else {
            $DB->update_record(self::TABLE, $row);
        }
        return [$row, $isnew];
    }

    /**
     * The submission has been sent for grading: requests its machine if there is one chosen.
     *
     * @param \assign $assign
     * @param int $submissionid
     * @param bool $retry Also if the last one failed.
     * @return bool Whether something was requested.
     */
    public static function request(\assign $assign, int $submissionid, bool $retry = false): bool {
        global $DB;
        $row = self::get($submissionid);
        if (!$row || $row->desktopid === '' || !($row->status === self::CHOSEN || $retry && $row->status === self::FAILED)) {
            return false;
        }
        $submission = $DB->get_record('assign_submission', ['id' => $submissionid], '*', MUST_EXIST);
        if ($submission->status !== ASSIGN_SUBMISSION_STATUS_SUBMITTED) {
            // A team in which everybody has to submit: the machine is stored when the last one does.
            return false;
        }
        $row->requestid = \core\uuid::generate();
        $row->status = self::WAITING;
        $row->message = '';
        // Being on time depends on when it was handed in, not on how long Pupitre takes.
        $row->timerequested = $retry ? self::now() : $submission->timemodified;
        $row->timechecked = 0;
        $row->timemodified = self::now();
        $DB->update_record(self::TABLE, $row);
        self::update($row->id, $assign);
        return true;
    }

    /**
     * Moves a pending machine forward: tells Pupitre about it or asks how it is doing.
     *
     * @param int $id Row.
     * @param \assign|null $assign
     * @return \stdClass|null The row as it is now.
     */
    public static function update(int $id, ?\assign $assign = null): ?\stdClass {
        global $DB;
        // The page of the student and the scheduled task may ask at once: only one of them must notify.
        $lock = \core\lock\lock_config::get_lock_factory('assignsubmission_pupitre')->get_lock("delivery$id", 0);
        $row = $DB->get_record(self::TABLE, ['id' => $id]) ?: null;
        if (!$lock) {
            return $row;
        }
        try {
            if (!self::is_pending($row) || $row->timechecked > self::now() - self::PAUSE) {
                return $row;
            }
            $row->timechecked = self::now();
            $DB->set_field(self::TABLE, 'timechecked', $row->timechecked, ['id' => $id]);
            try {
                $receipt = self::ask($row, $assign);
            } catch (unreachable_exception $e) {
                if ($row->timerequested > self::now() - self::GIVEUP) {
                    return $row;
                }
                $receipt = new receipt(receipt::FAILED, reason: get_string('gaveup', 'assignsubmission_pupitre'));
            } catch (pupitre_exception $e) {
                $receipt = new receipt(receipt::FAILED, reason: $e->reason);
            }
            self::note($row, $receipt, $assign ?? self::assign_of($row));
            return $row;
        } finally {
            $lock->release();
        }
    }

    /**
     * Asks Pupitre about a pending machine.
     *
     * @param \stdClass $row
     * @param \assign|null $assign
     * @return receipt
     */
    private static function ask(\stdClass $row, ?\assign $assign): receipt {
        global $DB;
        $client = \core\di::get(client::class);
        $receipt = $row->status === self::FREEZING ? $client->status($row->requestid) : null;
        // The first time, or Pupitre has been restored to an earlier moment and does not remember it.
        return $receipt ?? $client->deliver(
            $row->requestid,
            person::student($row->userid),
            $row->desktopid,
            format_string(
                ($assign ?? self::assign_of($row))->get_instance()->name,
                true,
                ['context' => \context_system::instance(), 'escape' => false],
            ),
            (int) $row->timerequested,
            (int) $row->assignment,
            1 + (int) $DB->get_field('assign_submission', 'attemptnumber', ['id' => $row->submission], MUST_EXIST),
        );
    }

    /**
     * Writes down what Pupitre says and tells the student how it ended.
     *
     * @param \stdClass $row
     * @param receipt $receipt
     * @param \assign $assign
     */
    private static function note(\stdClass $row, receipt $receipt, \assign $assign): void {
        global $DB;
        $old = clone $row;
        if ($receipt->status === receipt::FREEZING) {
            $row->status = self::FREEZING;
        } else if ($receipt->status === receipt::FROZEN) {
            $row->status = self::FROZEN;
            $row->message = '';
            $row->connection = \core\di::get(client::class)->connection();
            $row->deliveryid = $row->requestid;
            $row->deliveryname = $row->desktopname;
            $row->timedelivered = $row->timerequested;
            $row->timefrozen = $receipt->timefrozen;
            $row->timeexpires = $receipt->timeexpires;
            $row->filesize = $receipt->size;
            $row->hash = $receipt->hash;
        } else {
            $row->status = self::FAILED;
            $row->message = $receipt->reason ?: get_string('failedunknown', 'assignsubmission_pupitre');
        }
        $row->timemodified = self::now();
        $DB->update_record(self::TABLE, $row);
        if ($row->status === self::FREEZING) {
            return;
        }

        $submission = $DB->get_record('assign_submission', ['id' => $row->submission], '*', MUST_EXIST);
        $class = '\assignsubmission_pupitre\event\machine_' . $row->status;
        $class::create_from_delivery($assign, $row, $submission)->trigger();
        if ($row->status === self::FROZEN && $old->deliveryid !== '') {
            self::release([$old]);
        }
        self::notify($row, $assign);
    }

    /**
     * Tells the student how it ended.
     *
     * @param \stdClass $row
     * @param \assign $assign
     */
    private static function notify(\stdClass $row, \assign $assign): void {
        $user = \core_user::get_user($row->userid);
        if (!$user || $user->deleted || $user->suspended) {
            return;
        }
        $cm = $assign->get_course_module();
        $a = (object) [
            'assignment' => format_string($assign->get_instance()->name, true, ['context' => $assign->get_context()]),
            'time' => userdate($row->timefrozen, '', \core_date::get_user_timezone($user)),
            'hash' => $row->hash,
            'reason' => s($row->message),
        ];
        $lang = $user->lang ?: null;
        $string = fn(string $id): string => get_string_manager()->get_string($id, 'assignsubmission_pupitre', $a, $lang);
        $message = new \core\message\message();
        $message->component = 'assignsubmission_pupitre';
        $message->name = $row->status;
        $message->courseid = $assign->get_course()->id;
        $message->userfrom = \core_user::get_noreply_user();
        $message->userto = $user;
        $message->notification = 1;
        $message->subject = html_to_text($string("notify{$row->status}subject"), 0, false);
        $message->fullmessagehtml = \html_writer::tag('p', $string("notify{$row->status}"));
        $message->fullmessage = html_to_text($message->fullmessagehtml);
        $message->fullmessageformat = FORMAT_PLAIN;
        $message->smallmessage = $message->subject;
        $message->contexturl = (new \moodle_url('/mod/assign/view.php', ['id' => $cm->id]))->out(false);
        $message->contexturlname = $a->assignment;
        message_send($message);
    }

    /**
     * Goes back to having just a desktop chosen. What was already stored is kept until there is something newer.
     *
     * @param \stdClass $submission
     */
    public static function reopen(\stdClass $submission): void {
        global $DB;
        if (!$row = self::get($submission->id)) {
            return;
        }
        if (self::is_pending($row)) {
            self::release_requests([$row->requestid]);
        }
        $DB->update_record(self::TABLE, (object) [
            'id' => $row->id, 'status' => self::CHOSEN, 'requestid' => '', 'message' => '', 'timemodified' => self::now(),
        ]);
    }

    /**
     * Copies the choice of desktop to a new attempt. The machine belongs to the old one: it has to be handed in again.
     *
     * @param \stdClass $from Submission.
     * @param \stdClass $to Submission.
     */
    public static function copy(\stdClass $from, \stdClass $to): void {
        global $DB;
        $row = self::get($from->id);
        if (!$row || $row->desktopid === '') {
            return;
        }
        $DB->delete_records(self::TABLE, ['submission' => $to->id]);
        $DB->insert_record(self::TABLE, (object) [
            'assignment' => $to->assignment, 'submission' => $to->id, 'userid' => $row->userid, 'desktopid' => $row->desktopid,
            'desktopname' => $row->desktopname, 'status' => self::CHOSEN, 'timemodified' => self::now(),
        ]);
    }

    /**
     * Deletes rows and tells Pupitre that their machines are no longer needed.
     *
     * @param string $select
     * @param array $params
     * @param int $delay Seconds that Pupitre keeps them, in case somebody brings the rows back.
     */
    public static function delete(string $select, array $params, int $delay = 0): void {
        global $DB;
        $rows = $DB->get_records_select(self::TABLE, $select, $params);
        $DB->delete_records_select(self::TABLE, $select, $params);
        self::release($rows, $delay);
    }

    /**
     * How long a deleted activity can come back from the recycle bin.
     *
     * @return int Seconds.
     */
    public static function recycle_time(): int {
        $config = get_config('tool_recyclebin');
        $time = max(
            empty($config->coursebinenable) ? 0 : (int) $config->coursebinexpiry,
            empty($config->categorybinenable) ? 0 : (int) $config->categorybinexpiry,
        );
        // The bin is emptied by another task, a while later.
        return $time ? $time + DAYSECS : 0;
    }

    /**
     * Tells Pupitre that the machines of some rows are no longer needed.
     *
     * @param \stdClass[] $rows
     * @param int $delay
     */
    private static function release(array $rows, int $delay = 0): void {
        $connection = \core\di::get(client::class)->connection();
        $requests = [];
        foreach ($rows as $row) {
            if ($row->deliveryid !== '' && $row->connection === $connection) {
                $requests[] = $row->deliveryid;
            }
            if (self::is_pending($row)) {
                $requests[] = $row->requestid;
            }
        }
        self::release_requests(self::unused($requests), $delay);
    }

    /**
     * Leaves out the machines to which some row still points: a course that is copied shares them with the original one.
     *
     * @param string[] $requests
     * @return string[]
     */
    public static function unused(array $requests): array {
        global $DB;
        return array_values(array_filter(array_unique($requests), fn(string $id): bool =>
            !$DB->record_exists_select(self::TABLE, 'deliveryid = :a OR (requestid = :b AND status <> :c)', [
                'a' => $id, 'b' => $id, 'c' => self::FAILED,
            ])));
    }

    /**
     * Leaves it for later: whoever deletes a course must not wait for Pupitre, and if it is down it will be tried again.
     *
     * @param string[] $requests
     * @param int $delay
     */
    private static function release_requests(array $requests, int $delay = 0): void {
        foreach (array_chunk($requests, 100) as $chunk) {
            $task = new \assignsubmission_pupitre\task\release_machines();
            $task->set_custom_data(['requests' => $chunk]);
            $task->set_next_run_time(self::now() + $delay);
            \core\task\manager::queue_adhoc_task($task);
        }
    }

    /**
     * Assignment of a row.
     *
     * @param \stdClass $row
     * @return \assign
     */
    public static function assign_of(\stdClass $row): \assign {
        [$course, $cm] = get_course_and_cm_from_instance($row->assignment, 'assign');
        return new \assign(\context_module::instance($cm->id), $cm, $course);
    }

    /**
     * Current time.
     *
     * @return int
     */
    private static function now(): int {
        return \core\di::get(\core\clock::class)->time();
    }
}
