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
use assignsubmission_pupitre\local\pupitre_exception;
use assignsubmission_pupitre\local\unreachable_exception;
use core\url;

/**
 * The desktops of a student, on the page of the assignment.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class desktops_card implements \renderable, \templatable {
    /**
     * Constructor.
     *
     * @param \assign $assign
     * @param \assign_submission_pupitre $plugin
     * @param int $userid
     * @param \stdClass|null $submission
     * @param \stdClass|null $row
     */
    public function __construct(
        /** @var \assign Assignment. */
        private readonly \assign $assign,
        /** @var \assign_submission_pupitre Plugin. */
        private readonly \assign_submission_pupitre $plugin,
        /** @var int Student. */
        private readonly int $userid,
        /** @var \stdClass|null Submission. */
        private readonly ?\stdClass $submission,
        /** @var \stdClass|null Its machine. */
        private readonly ?\stdClass $row,
    ) {
    }

    /**
     * Whether there is already something handed in, or on its way.
     *
     * @return bool
     */
    public function has_machine(): bool {
        return $this->row && ($this->row->timefrozen || delivery::is_pending($this->row));
    }

    #[\Override]
    public function export_for_template(\renderer_base $output): array {
        $data = ['desktops' => [], 'problem' => '', 'canprepare' => false];
        $params = ['id' => $this->assign->get_course_module()->id, 'sesskey' => sesskey()];
        $page = '/mod/assign/submission/pupitre/open.php';
        try {
            foreach ($this->plugin->get_desktops($this->userid) as $desktop) {
                $data['desktops'][] = [
                    'name' => $desktop->name,
                    'running' => $desktop->running,
                    'url' => (new url($page, $params + ['desktop' => $desktop->id]))->out(false),
                ];
            }
            if (!$data['desktops']) {
                $data['canprepare'] = $this->plugin->get_template() !== '';
                $data['prepareurl'] = (new url('/mod/assign/submission/pupitre/prepare.php', $params))->out(false);
                $data['problem'] = $data['canprepare'] ? '' : get_string('nodesktops', 'assignsubmission_pupitre');
            }
        } catch (unreachable_exception | pupitre_exception $e) {
            $data['problem'] = html_entity_decode($e->getMessage(), ENT_QUOTES);
        }
        $data['pending'] = delivery::is_pending($this->row);
        $data['stored'] = $this->row && $this->row->status === delivery::FROZEN;
        $data['failed'] = $this->row && $this->row->status === delivery::FAILED;
        return $data;
    }
}
