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
 * First page of the site: what a person sees before logging in.
 *
 * @package    theme_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

if (isloggedin() && !isguestuser()) {
    // Whoever is already inside gets the same page as everywhere else.
    require($CFG->dirroot . '/theme/boost/layout/drawers.php');
    return;
}

$primary = new core\navigation\output\primary($PAGE);
$primarymenu = $primary->export_for_template($PAGE->get_renderer('core'));
$context = context_course::instance(SITEID);
$summary = format_text($SITE->summary, $SITE->summaryformat, ['context' => $context]);

echo $OUTPUT->render_from_template('theme_pupitre/frontpage', [
    'sitename' => format_string($SITE->fullname, true, ['context' => $context, 'escape' => false]),
    'summary' => trim(strip_tags($summary)) === '' ? '' : $summary,
    'output' => $OUTPUT,
    'bodyattributes' => $OUTPUT->body_attributes(['theme-pupitre-welcome']),
    'langmenu' => $primarymenu['lang'],
    'loginurl' => get_login_url(),
    'logourl' => $OUTPUT->get_compact_logo_url(),
    'pictureurl' => $OUTPUT->image_url('aula', 'theme')->out(false),
]);
