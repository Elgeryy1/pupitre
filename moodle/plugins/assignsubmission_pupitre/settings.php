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
 * Settings of the plugin.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

if ($ADMIN->fulltree) {
    $name = 'assignsubmission_pupitre';
    $settings->add(new admin_setting_configcheckbox(
        "$name/default",
        new lang_string('default', $name),
        new lang_string('default_help', $name),
        0,
    ));

    $settings->add(new admin_setting_heading(
        "$name/connectionheading",
        new lang_string('connectionheading', $name),
        new lang_string('connectionheading_desc', $name),
    ));
    $settings->add(new admin_setting_configtext(
        "$name/url",
        new lang_string('url', $name),
        new lang_string('url_desc', $name),
        '',
        PARAM_URL,
    ));
    $settings->add(new admin_setting_configtext(
        "$name/publicurl",
        new lang_string('publicurl', $name),
        new lang_string('publicurl_desc', $name),
        '',
        PARAM_URL,
    ));
    $settings->add(new admin_setting_configtext(
        "$name/connection",
        new lang_string('connection', $name),
        new lang_string('connection_desc', $name),
        '',
        PARAM_ALPHANUMEXT,
    ));
    $settings->add(new admin_setting_encryptedpassword(
        "$name/secret",
        new lang_string('secret', $name),
        new lang_string('secret_desc', $name),
    ));
    $settings->add(new admin_setting_configcheckbox(
        "$name/sendname",
        new lang_string('sendname', $name),
        new lang_string('sendname_desc', $name),
        0,
    ));
    $settings->add(new admin_setting_description(
        "$name/test",
        '',
        html_writer::link(
            new moodle_url('/mod/assign/submission/pupitre/test.php', ['sesskey' => sesskey()]),
            get_string('test', $name),
            ['class' => 'btn btn-secondary'],
        ),
    ));
}
