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
 * Backup of the machines that have been handed in.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * The backup keeps the receipt. The machine stays in Pupitre, which has its own backups.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class backup_assignsubmission_pupitre_subplugin extends backup_subplugin {
    /**
     * Structure that hangs from each submission.
     *
     * @return backup_subplugin_element
     */
    protected function define_submission_subplugin_structure() {
        $subplugin = $this->get_subplugin_element();
        $wrapper = new backup_nested_element($this->get_recommended_name());
        $element = new backup_nested_element('submission_pupitre', null, [
            'submission', 'userid', 'desktopid', 'desktopname', 'status', 'message', 'requestid', 'timerequested', 'connection',
            'deliveryid', 'deliveryname', 'timedelivered', 'timefrozen', 'timeexpires', 'filesize', 'hash', 'timemodified',
        ]);
        $subplugin->add_child($wrapper);
        $wrapper->add_child($element);
        $element->set_source_table('assignsubmission_pupitre', ['submission' => backup::VAR_PARENTID]);
        $element->annotate_ids('user', 'userid');
        return $subplugin;
    }
}
