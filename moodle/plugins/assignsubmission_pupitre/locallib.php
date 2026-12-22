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

/**
 * The submission plugin: handing in a virtual machine of Pupitre.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

use assignsubmission_pupitre\local\client;
use assignsubmission_pupitre\local\delivery;
use assignsubmission_pupitre\local\desktop;
use assignsubmission_pupitre\local\person;
use assignsubmission_pupitre\local\pupitre_exception;
use assignsubmission_pupitre\local\unreachable_exception;
use assignsubmission_pupitre\output\desktops_card;
use assignsubmission_pupitre\output\machine;
use core_external\external_value;

/**
 * Submission plugin.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class assign_submission_pupitre extends assign_submission_plugin {
    /** @var string Value of the form that leaves the stored machine as it is. */
    const KEEP = 'keep';

    /** @var array Desktops already read in this page, by person. */
    private array $desktops = [];

    #[\Override]
    public function get_name() {
        return get_string('pupitre', 'assignsubmission_pupitre');
    }

    #[\Override]
    public function get_settings(MoodleQuickForm $mform) {
        $current = $this->get_config('template') ?: '';
        $options = ['' => get_string('anydesktop', 'assignsubmission_pupitre')];
        $problem = '';
        try {
            $options += \core\di::get(client::class)->templates();
        } catch (unreachable_exception | pupitre_exception $e) {
            $problem = $e->getMessage();
        }
        if ($current !== '' && !isset($options[$current])) {
            $options[$current] = $this->get_config('templatename') ?: $current;
        }
        $label = get_string('template', 'assignsubmission_pupitre');
        $mform->addElement('select', 'assignsubmission_pupitre_template', $label, $options);
        $mform->addHelpButton('assignsubmission_pupitre_template', 'template', 'assignsubmission_pupitre');
        $mform->setDefault('assignsubmission_pupitre_template', $current);
        $mform->hideIf('assignsubmission_pupitre_template', 'assignsubmission_pupitre_enabled', 'notchecked');
        if ($problem !== '') {
            $mform->addElement(
                'static',
                'assignsubmission_pupitre_problem',
                '',
                html_writer::span($problem, 'text-danger'),
            );
            $mform->hideIf('assignsubmission_pupitre_problem', 'assignsubmission_pupitre_enabled', 'notchecked');
        }
    }

    #[\Override]
    public function save_settings(stdClass $data) {
        $template = clean_param($data->assignsubmission_pupitre_template ?? '', PARAM_ALPHANUMEXT);
        if ($template !== (string) $this->get_config('template')) {
            $name = '';
            if ($template !== '') {
                try {
                    $name = \core\di::get(client::class)->templates()[$template] ?? '';
                } catch (unreachable_exception | pupitre_exception $e) {
                    debugging($e->getMessage(), DEBUG_DEVELOPER);
                }
            }
            $this->set_config('template', $template);
            $this->set_config('templatename', $name);
        }
        return true;
    }

    /**
     * Template that the teacher asked for, or nothing.
     *
     * @return string
     */
    public function get_template(): string {
        return $this->get_config('template') ?: '';
    }

    /**
     * Whether this is the only thing that students can hand in. Then its words replace the generic ones of Moodle.
     *
     * @return bool
     */
    public function is_alone(): bool {
        foreach ($this->assignment->get_submission_plugins() as $plugin) {
            if ($plugin->get_type() === 'pupitre') {
                continue;
            }
            if ($plugin->is_enabled() && $plugin->is_visible() && $plugin->allow_submissions()) {
                return false;
            }
        }
        return true;
    }

    /**
     * Desktops with which somebody can do this assignment.
     *
     * @param int $userid
     * @return desktop[]
     */
    public function get_desktops(int $userid): array {
        return $this->desktops[$userid] ??=
            \core\di::get(client::class)->desktops(person::student($userid), $this->get_template());
    }

    /**
     * The desktop of the student, on the page of the assignment.
     *
     * @return string
     */
    #[\Override]
    public function view_header() {
        global $PAGE, $USER;
        $instance = $this->assignment->get_instance($USER->id);
        if (
            !has_capability('mod/assign:submit', $this->assignment->get_context(), null, false)
            || $instance->allowsubmissionsfromdate > \core\di::get(\core\clock::class)->time()
        ) {
            return '';
        }
        $submission = $instance->teamsubmission
            ? $this->assignment->get_group_submission($USER->id, 0, false)
            : $this->assignment->get_user_submission($USER->id, false);
        $row = $submission ? delivery::get($submission->id) : null;
        $card = new desktops_card($this->assignment, $this, $USER->id, $submission ?: null, $row);
        $PAGE->requires->js_call_amd('assignsubmission_pupitre/submission', 'init', [
            $this->is_alone() ? get_string($card->has_machine() ? 'handinagain' : 'handin', 'assignsubmission_pupitre') : '',
            delivery::is_pending($row) ? (int) $submission->id : 0,
        ]);
        return $PAGE->get_renderer('core')->render_from_template(
            'assignsubmission_pupitre/desktops_card',
            $card->export_for_template($PAGE->get_renderer('core')),
        );
    }

    #[\Override]
    public function get_form_elements_for_user($submission, MoodleQuickForm $mform, stdClass $data, $userid) {
        global $PAGE;
        $output = $PAGE->get_renderer('core');
        $row = $submission ? delivery::get($submission->id) : null;
        $stored = $row && $row->timefrozen;
        if (delivery::is_pending($row)) {
            $text = get_string('alreadyfreezing', 'assignsubmission_pupitre');
            $mform->addElement('static', 'pupitre_problem', $this->get_name(), $text);
            return true;
        }
        try {
            $desktops = $this->get_desktops($userid);
            $problem = $desktops ? '' : get_string('nodesktops', 'assignsubmission_pupitre');
        } catch (unreachable_exception | pupitre_exception $e) {
            [$desktops, $problem] = [[], $e->getMessage()];
        }

        $radios = [];
        if ($stored) {
            $label = $output->render_from_template('assignsubmission_pupitre/desktop_option', [
                'name' => get_string('keepmachine', 'assignsubmission_pupitre'),
                'detail' => get_string('storedon', 'assignsubmission_pupitre', userdate($row->timefrozen)),
            ]);
            $radios[] = $mform->createElement('radio', 'pupitre_desktop', '', $label, self::KEEP);
        }
        $usable = [];
        foreach ($desktops as $desktop) {
            $label = $output->render_from_template('assignsubmission_pupitre/desktop_option', [
                'name' => $desktop->name,
                'detail' => $desktop->size ? get_string('takesup', 'assignsubmission_pupitre', display_size($desktop->size)) : '',
                'problem' => $desktop->problem,
                'warning' => $desktop->warning,
            ]);
            $radios[] = $mform->createElement(
                'radio',
                'pupitre_desktop',
                '',
                $label,
                $desktop->id,
                $desktop->problem === '' ? [] : ['disabled' => 'disabled'],
            );
            if ($desktop->problem === '') {
                $usable[] = $desktop->id;
            }
        }
        if ($problem !== '') {
            $mform->addElement('static', 'pupitre_problem', $this->get_name(), $problem);
        }
        if ($radios) {
            $mform->addGroup($radios, 'pupitre_desktops', get_string('whichdesktop', 'assignsubmission_pupitre'), '', false);
            $mform->setType('pupitre_desktop', PARAM_ALPHANUMEXT);
        }
        if ($usable) {
            $mform->addElement(
                'html',
                $output->render_from_template('assignsubmission_pupitre/before_handin', ['again' => $stored]),
            );
        }
        // Whoever only wants to change another part of the submission must not store the machine again by accident.
        if ($stored && (!$usable || !$this->is_alone())) {
            $data->pupitre_desktop = self::KEEP;
        } else if ($row && in_array($row->desktopid, $usable, true)) {
            $data->pupitre_desktop = $row->desktopid;
        } else {
            $data->pupitre_desktop = count($usable) === 1 ? $usable[0] : null;
        }
        if ($this->is_alone()) {
            $PAGE->requires->js_call_amd('assignsubmission_pupitre/submission', 'initForm', [
                $this->assignment->get_instance()->submissiondrafts ? '' : get_string('handin', 'assignsubmission_pupitre'),
                (bool) $usable || $stored,
            ]);
        }
        return true;
    }

    #[\Override]
    public function submission_is_empty(stdClass $data) {
        return empty($data->pupitre_desktop);
    }

    #[\Override]
    public function is_empty(stdClass $submission) {
        $row = delivery::get($submission->id);
        return !$row || $row->desktopid === '' && !$row->timefrozen;
    }

    #[\Override]
    public function save(stdClass $submission, stdClass $data) {
        global $DB, $USER;
        $choice = $data->pupitre_desktop ?? '';
        $row = delivery::get($submission->id);
        if ($choice === '' || $choice === self::KEEP && $row) {
            return true;
        }
        if (delivery::is_pending($row)) {
            $this->set_error(get_string('alreadyfreezing', 'assignsubmission_pupitre'));
            return false;
        }
        $userid = (int) (!empty($data->userid) ? $data->userid : $USER->id);
        try {
            $desktop = $this->get_desktops($userid)[$choice] ?? null;
        } catch (unreachable_exception | pupitre_exception $e) {
            $this->set_error($e->getMessage());
            return false;
        }
        if (!$desktop || $desktop->problem !== '') {
            $this->set_error($desktop ? s($desktop->problem) : get_string('notyourdesktop', 'assignsubmission_pupitre'));
            return false;
        }
        [$row, $isnew] = delivery::choose($submission, $userid, $desktop);

        $group = $submission->groupid ? $DB->get_record('groups', ['id' => $submission->groupid], 'id, name') : null;
        $params = [
            'context' => $this->assignment->get_context(),
            'courseid' => $this->assignment->get_course()->id,
            'objectid' => $row->id,
            'relateduserid' => $submission->userid ?: null,
            'other' => [
                'submissionid' => $submission->id,
                'submissionattempt' => $submission->attemptnumber,
                'submissionstatus' => $submission->status,
                'groupid' => $group->id ?? 0,
                'groupname' => $group->name ?? null,
            ],
        ];
        if ($this->assignment->is_blind_marking()) {
            $params['anonymous'] = 1;
        }
        $event = $isnew
            ? \assignsubmission_pupitre\event\submission_created::create($params)
            : \assignsubmission_pupitre\event\submission_updated::create($params);
        $event->set_assign($this->assignment);
        $event->trigger();
        return true;
    }

    #[\Override]
    public function precheck_submission($submission) {
        $row = delivery::get($submission->id);
        return $row && $row->desktopid !== '' ? true : get_string('choosefirst', 'assignsubmission_pupitre');
    }

    #[\Override]
    public function view_summary(stdClass $submission, &$showviewlink) {
        $showviewlink = false;
        return $this->render_machine($submission);
    }

    #[\Override]
    public function view(stdClass $submission) {
        return $this->render_machine($submission);
    }

    /**
     * State of the machine, its receipt and, for whoever grades, the button that opens it.
     *
     * @param stdClass $submission
     * @return string
     */
    private function render_machine(stdClass $submission): string {
        global $PAGE;
        if (!$row = delivery::get($submission->id)) {
            return '';
        }
        $output = $PAGE->get_renderer('core');
        return $output->render_from_template(
            'assignsubmission_pupitre/machine',
            (new machine($this->assignment, $submission, $row))->export_for_template($output),
        );
    }

    #[\Override]
    public function submission_summary_for_messages(stdClass $submission): array {
        $row = delivery::get($submission->id);
        if (!$row || $row->desktopname === '') {
            return ['', ''];
        }
        $text = get_string('messagesummary', 'assignsubmission_pupitre');
        return [$text . "\n", html_writer::tag('p', $text)];
    }

    #[\Override]
    public function get_files(stdClass $submission, stdClass $user) {
        $row = delivery::get($submission->id);
        if (!$row || !$row->timefrozen) {
            return [];
        }
        return [get_string('receiptfilename', 'assignsubmission_pupitre') => [machine::receipt_text($row)]];
    }

    #[\Override]
    public function copy_submission(stdClass $oldsubmission, stdClass $submission) {
        delivery::copy($oldsubmission, $submission);
        return true;
    }

    #[\Override]
    public function revert_to_draft(stdClass $submission) {
        delivery::reopen($submission);
    }

    #[\Override]
    public function remove(stdClass $submission) {
        delivery::delete('submission = ?', [$submission->id]);
        return true;
    }

    #[\Override]
    public function delete_instance() {
        delivery::delete('assignment = ?', [$this->assignment->get_instance()->id], delivery::recycle_time());
        return true;
    }

    #[\Override]
    public function get_external_parameters() {
        return ['pupitre_desktop' => new external_value(PARAM_ALPHANUMEXT, 'Desktop that is handed in.', VALUE_OPTIONAL)];
    }

    #[\Override]
    public function get_config_for_external() {
        return (array) $this->get_config();
    }
}
