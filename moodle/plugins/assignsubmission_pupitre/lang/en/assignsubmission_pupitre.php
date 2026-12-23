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
 * English strings.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

$string['alreadyfreezing'] = 'Your machine is being stored right now. Wait a moment and come back to this page.';
$string['anydesktop'] = 'Any desktop of the student';
$string['before'] = 'Before handing it in';
$string['beforeagain'] = 'The new one replaces the machine that you handed in before.';
$string['beforeall'] = 'The whole disk is handed in, with everything inside. Take out passwords and personal files.';
$string['beforeoff'] = 'Your desktop will be switched off for a few minutes while it is copied. Then you can go on using it.';
$string['beforesave'] = 'Save what you have open in your desktop.';
$string['cachedef_unreachable'] = 'Whether Pupitre has just failed to answer';
$string['cannotretry'] = 'This machine cannot be stored again. Talk to your teacher.';
$string['choosefirst'] = 'Choose which machine you hand in.';
$string['connection'] = 'Connection identifier';
$string['connection_desc'] = 'Pupitre shows it when the connection is created.';
$string['connectionheading'] = 'Connection with Pupitre';
$string['connectionheading_desc'] = 'An administrator of Pupitre creates the connection for this site, tied to one category, and copies these details here.';
$string['default'] = 'Enabled by default';
$string['default_help'] = 'If set, handing in a virtual machine will be enabled in all new assignments.';
$string['deliveryid'] = 'Identifier in Pupitre';
$string['desktopoff'] = 'Off';
$string['desktopon'] = 'On';
$string['elsewhere'] = 'This machine was stored through another connection with Pupitre, so it cannot be opened from here. Only its receipt is left.';
$string['enabled'] = 'Hand in a virtual machine';
$string['enabled_help'] = 'Students hand in their whole Pupitre desktop. A copy is kept just as it was, and you open another copy to mark it. The student can go on working.';
$string['eventcopyopened'] = 'Copy of a machine opened';
$string['eventmachinefailed'] = 'Machine not stored';
$string['eventmachinefrozen'] = 'Machine stored';
$string['failedhint'] = 'Look at the reason below and try again.';
$string['failedunknown'] = 'Pupitre did not say why.';
$string['freezinghint'] = 'You can close this page. We will let you know when it is ready.';
$string['frozenhint'] = 'What you change from now on does not affect what you handed in.';
$string['frozenon'] = 'Stored';
$string['gaveup'] = 'Pupitre has not answered for a whole day.';
$string['handedinmachine'] = 'Submission {$a}';
$string['handin'] = 'Hand in my machine';
$string['handinagain'] = 'Hand in my machine again';
$string['hash'] = 'Fingerprint';
$string['hashhint'] = 'SHA-256. If a single bit of the machine changed, this number would be different.';
$string['keepmachine'] = 'Leave the machine that I already handed in';
$string['keptuntil'] = 'Pupitre keeps it until';
$string['messageprovider:failed'] = 'Your machine could not be stored';
$string['messageprovider:frozen'] = 'Your machine has been stored';
$string['messagesummary'] = 'A virtual machine.';
$string['newwindow'] = 'Opens in a new window';
$string['nodesktops'] = 'You do not have any desktop for this assignment yet. Ask your teacher for one.';
$string['notconfigured'] = 'This site is not connected to Pupitre yet. An administrator has to do it in the settings of the plugin.';
$string['notifyfailed'] = 'The machine that you handed in for «{$a->assignment}» could not be stored: {$a->reason} Go to the assignment and try again.';
$string['notifyfailedsubject'] = 'Your machine for «{$a->assignment}» could not be stored';
$string['notifyfrozen'] = 'The machine that you handed in for «{$a->assignment}» was stored on {$a->time}. You can go on using your desktop. Fingerprint: {$a->hash}';
$string['notifyfrozensubject'] = 'Your machine for «{$a->assignment}» has been stored';
$string['notyourdesktop'] = 'Choose one of your desktops.';
$string['opendesktop'] = 'Open my desktop';
$string['openmachine'] = 'Open the machine';
$string['openmachinehint'] = 'A copy to use and throw away. What was handed in does not change.';
$string['participant'] = 'Participant {$a}';
$string['pluginname'] = 'Pupitre virtual machine submissions';
$string['prepare'] = 'Prepare my desktop';
$string['prepared'] = 'Your desktop is being prepared. It will be ready in a moment.';
$string['preparehint'] = 'This assignment is done in its own desktop, which you do not have yet.';
$string['previouskept'] = 'The machine that you handed in before is still stored:';
$string['privacy:metadata:assignment'] = 'Assignment';
$string['privacy:metadata:desktopname'] = 'Name that the student gave to the desktop';
$string['privacy:metadata:filesize'] = 'Size of the machine';
$string['privacy:metadata:hash'] = 'Fingerprint of the machine';
$string['privacy:metadata:pupitre'] = 'Pupitre, the server of virtual desktops, keeps the machines that are handed in and opens them. Deleting a submission also asks it to delete the machine.';
$string['privacy:metadata:pupitre:assignment'] = 'Name of the assignment';
$string['privacy:metadata:pupitre:fullname'] = 'Full name, only if the site allows it';
$string['privacy:metadata:pupitre:machine'] = 'Whole disk of the desktop, with everything that the student left inside';
$string['privacy:metadata:pupitre:role'] = 'Whether they are a student or a teacher in the assignment';
$string['privacy:metadata:pupitre:userid'] = 'Identifier of the user in this site';
$string['privacy:metadata:submission'] = 'Submission';
$string['privacy:metadata:table'] = 'Receipt of the virtual machine of each submission';
$string['privacy:metadata:timefrozen'] = 'When the machine was stored';
$string['privacy:metadata:timerequested'] = 'When it was handed in';
$string['privacy:metadata:userid'] = 'Who handed in the machine';
$string['privacy:path'] = 'Virtual machine';
$string['publicurl'] = 'Address for browsers';
$string['publicurl_desc'] = 'Only if people reach Pupitre through a different address.';
$string['pupitre'] = 'Virtual machine';
$string['pupitresays'] = 'Pupitre says: {$a}';
$string['receipt'] = 'Receipt';
$string['receiptfilename'] = 'receipt.txt';
$string['requestedon'] = 'Handed in';
$string['retry'] = 'Try again';
$string['secret'] = 'Secret';
$string['secret_desc'] = 'Pupitre shows it only once, when the connection is created. Here it is kept encrypted.';
$string['sendname'] = 'Send names to Pupitre';
$string['sendname_desc'] = 'If not set, people appear in Pupitre with a number. The email is never sent.';
$string['size'] = 'Size';
$string['statuschosen'] = 'Chosen, not handed in yet.';
$string['statusfailed'] = 'The machine could not be stored.';
$string['statusfreezing'] = 'Storing the machine…';
$string['statusfrozen'] = 'Machine handed in.';
$string['statuswaiting'] = 'Waiting for Pupitre.';
$string['storedon'] = 'Stored on {$a}';
$string['takesup'] = 'Takes up {$a}';
$string['taskcheckdeliveries'] = 'Follow the machines that are being stored';
$string['taskreleasemachines'] = 'Tell Pupitre which machines are no longer needed';
$string['template'] = 'Desktop';
$string['template_help'] = 'If you choose a template, each student gets a desktop made from it and can only hand in that one. Otherwise they can hand in any of theirs.';
$string['test'] = 'Test the connection';
$string['testok'] = 'Connected to «{$a->nombre}», category «{$a->categoria}», version {$a->version}.';
$string['unreachable'] = 'Pupitre does not answer right now. Try again in a while.';
$string['untrusted'] = 'What answers in the address of Pupitre cannot prove that it is Pupitre. An administrator has to check the address and the secret.';
$string['url'] = 'Address of Pupitre';
$string['url_desc'] = 'With https:// unless Pupitre is on this same machine or in a network that only the centre uses: without it, whoever is in the middle can read names and get into desktops.';
$string['whichdesktop'] = 'Which machine do you hand in?';
$string['yourdesktop'] = 'Your desktop';
