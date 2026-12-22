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

namespace assignsubmission_pupitre\privacy;

use assignsubmission_pupitre\local\delivery;
use core_privacy\local\metadata\collection;
use core_privacy\local\request\contextlist;
use core_privacy\local\request\transform;
use core_privacy\local\request\userlist;
use core_privacy\local\request\writer;
use mod_assign\privacy\assign_plugin_request_data;
use mod_assign\privacy\useridlist;

/**
 * What this plugin knows about people and what it tells Pupitre.
 *
 * Deleting a submission here also asks Pupitre to delete its machine, which is where the work of the student is.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class provider implements
    \core_privacy\local\metadata\provider,
    \mod_assign\privacy\assignsubmission_provider,
    \mod_assign\privacy\assignsubmission_user_provider {
    #[\Override]
    public static function get_metadata(collection $collection): collection {
        $collection->add_database_table('assignsubmission_pupitre', [
            'assignment' => 'privacy:metadata:assignment',
            'submission' => 'privacy:metadata:submission',
            'userid' => 'privacy:metadata:userid',
            'desktopname' => 'privacy:metadata:desktopname',
            'timerequested' => 'privacy:metadata:timerequested',
            'timefrozen' => 'privacy:metadata:timefrozen',
            'filesize' => 'privacy:metadata:filesize',
            'hash' => 'privacy:metadata:hash',
        ], 'privacy:metadata:table');
        $collection->add_external_location_link('pupitre', [
            'userid' => 'privacy:metadata:pupitre:userid',
            'fullname' => 'privacy:metadata:pupitre:fullname',
            'role' => 'privacy:metadata:pupitre:role',
            'assignment' => 'privacy:metadata:pupitre:assignment',
            'machine' => 'privacy:metadata:pupitre:machine',
        ], 'privacy:metadata:pupitre');
        return $collection;
    }

    #[\Override]
    public static function get_context_for_userid_within_submission(int $userid, contextlist $contextlist) {
        // In a team, whoever handed in the machine is not the owner of the submission.
        $contextlist->add_from_sql(
            "SELECT ctx.id
               FROM {assignsubmission_pupitre} p
               JOIN {course_modules} cm ON cm.instance = p.assignment
               JOIN {modules} m ON m.id = cm.module AND m.name = :modname
               JOIN {context} ctx ON ctx.instanceid = cm.id AND ctx.contextlevel = :level
              WHERE p.userid = :userid",
            ['modname' => 'assign', 'level' => CONTEXT_MODULE, 'userid' => $userid],
        );
    }

    #[\Override]
    public static function get_student_user_ids(useridlist $useridlist) {
        $useridlist->add_from_sql(
            "SELECT p.userid AS id FROM {assignsubmission_pupitre} p WHERE p.assignment = :assignment AND p.userid > 0",
            ['assignment' => $useridlist->get_assignid()],
        );
    }

    #[\Override]
    public static function get_userids_from_context(userlist $userlist) {
        $userlist->add_from_sql(
            'userid',
            "SELECT p.userid
               FROM {assignsubmission_pupitre} p
               JOIN {course_modules} cm ON cm.instance = p.assignment
               JOIN {modules} m ON m.id = cm.module AND m.name = :modname
              WHERE cm.id = :cmid AND p.userid > 0",
            ['modname' => 'assign', 'cmid' => $userlist->get_context()->instanceid],
        );
    }

    #[\Override]
    public static function export_submission_user_data(assign_plugin_request_data $exportdata) {
        // Submissions are not shown to teachers when they export their own data.
        if ($exportdata->get_user() != null) {
            return;
        }
        if (!$row = delivery::get($exportdata->get_pluginobject()->id)) {
            return;
        }
        $data = (object) [
            'desktop' => $row->desktopname,
            'status' => get_string("status{$row->status}", 'assignsubmission_pupitre'),
        ];
        if ($row->timefrozen) {
            $data->requested = transform::datetime($row->timedelivered);
            $data->stored = transform::datetime($row->timefrozen);
            $data->size = display_size($row->filesize);
            $data->hash = $row->hash;
        }
        writer::with_context($exportdata->get_context())->export_data(
            array_merge($exportdata->get_subcontext(), [get_string('privacy:path', 'assignsubmission_pupitre')]),
            $data,
        );
    }

    #[\Override]
    public static function delete_submission_for_context(assign_plugin_request_data $requestdata) {
        delivery::delete('assignment = ?', [$requestdata->get_assignid()]);
    }

    #[\Override]
    public static function delete_submission_for_userid(assign_plugin_request_data $deletedata) {
        delivery::delete('assignment = ? AND submission = ?', [
            $deletedata->get_assignid(),
            $deletedata->get_pluginobject()->id,
        ]);
    }

    #[\Override]
    public static function delete_submissions(assign_plugin_request_data $deletedata) {
        global $DB;
        if (!$deletedata->get_submissionids()) {
            return;
        }
        [$sql, $params] = $DB->get_in_or_equal($deletedata->get_submissionids(), SQL_PARAMS_NAMED);
        delivery::delete("assignment = :assignid AND submission $sql", $params + ['assignid' => $deletedata->get_assignid()]);
    }
}
