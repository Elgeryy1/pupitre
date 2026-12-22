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
 * Small helps on the pages of an assignment. Everything works without them.
 *
 * @module     assignsubmission_pupitre/submission
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

import {call as fetchMany} from 'core/ajax';

/** @var {Number} Milliseconds between two questions. */
const PAUSE = 4000;

/** @var {Number} Questions before leaving it to the scheduled task, which also notifies the student. */
const MAXTRIES = 150;

/**
 * Waits until the machine has been stored and loads the page again, now with its receipt.
 *
 * @param {Number} submissionid
 * @param {Number} tries
 */
const wait = async(submissionid, tries = 0) => {
    await new Promise((resolve) => setTimeout(resolve, PAUSE));
    let pending = true;
    if (!document.hidden) {
        try {
            const [request] = fetchMany([{methodname: 'assignsubmission_pupitre_get_status', args: {submissionid}}]);
            pending = (await request).pending;
        } catch (error) {
            // The session may have ended. The page already says that it is being stored.
            return;
        }
    }
    if (!pending) {
        window.location.reload();
    } else if (tries < MAXTRIES) {
        wait(submissionid, document.hidden ? tries : tries + 1);
    }
};

/**
 * Page of the assignment.
 *
 * @param {String} label Text for the button that Moodle calls "Add submission" or "Edit submission", if it has to change.
 * @param {Number} submissionid Submission with a machine on its way, or zero.
 */
export const init = (label, submissionid) => {
    if (label) {
        document.querySelectorAll('form[action*="/mod/assign/view.php"]').forEach((form) => {
            const button = form.querySelector('button[type="submit"]');
            if (button && form.querySelector('input[name="action"][value="editsubmission"]')) {
                button.textContent = label;
            }
        });
    }
    if (submissionid) {
        wait(submissionid);
    }
};

/**
 * Form of the submission.
 *
 * @param {String} label Text for the button that Moodle calls "Save changes", if it has to change.
 * @param {Boolean} usable Whether there is something to hand in.
 */
export const initForm = (label, usable) => {
    const button = document.getElementById('id_submitbutton');
    if (!button) {
        return;
    }
    if (label) {
        button.value = label;
        button.textContent = label;
    }
    if (!usable) {
        button.disabled = true;
    }
};
