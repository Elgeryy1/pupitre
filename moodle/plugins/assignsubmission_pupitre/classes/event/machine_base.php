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

namespace assignsubmission_pupitre\event;

/**
 * Something happened to the machine of a submission.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
abstract class machine_base extends \core\event\base {
    /**
     * Creates the event.
     *
     * @param \assign $assign
     * @param \stdClass $row Row of assignsubmission_pupitre.
     * @param \stdClass $submission
     * @return static
     */
    public static function create_from_delivery(\assign $assign, \stdClass $row, \stdClass $submission): static {
        $event = static::create([
            'context' => $assign->get_context(),
            'objectid' => $row->id,
            'relateduserid' => $row->userid,
            'anonymous' => (int) $assign->is_blind_marking(),
            'other' => [
                'submissionid' => $submission->id,
                'submissionattempt' => $submission->attemptnumber,
                'machine' => $row->deliveryid ?: $row->requestid,
            ],
        ]);
        $event->add_record_snapshot('assign_submission', $submission);
        return $event;
    }

    #[\Override]
    protected function init() {
        $this->data['objecttable'] = 'assignsubmission_pupitre';
        $this->data['crud'] = 'u';
        $this->data['edulevel'] = self::LEVEL_PARTICIPATING;
    }

    #[\Override]
    public function get_url() {
        return new \core\url('/mod/assign/view.php', ['id' => $this->contextinstanceid]);
    }

    #[\Override]
    protected function validate_data() {
        parent::validate_data();
        if (!isset($this->other['submissionid'], $this->relateduserid)) {
            throw new \coding_exception('The \'submissionid\' and \'relateduserid\' values must be set.');
        }
    }

    /**
     * Machines are not mapped when a log is restored.
     *
     * @return array
     */
    public static function get_objectid_mapping() {
        return ['db' => 'assignsubmission_pupitre', 'restore' => \core\event\base::NOT_MAPPED];
    }

    /**
     * Mapping of the rest of the data.
     *
     * @return array
     */
    public static function get_other_mapping() {
        return ['submissionid' => ['db' => 'assign_submission', 'restore' => 'submission']];
    }
}
