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
 * Catalan strings.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

$string['alreadyfreezing'] = 'Ara mateix s\'està desant la teva màquina. Espera un moment i torna a aquesta pàgina.';
$string['anydesktop'] = 'Qualsevol escriptori de l\'alumne';
$string['before'] = 'Abans de lliurar';
$string['beforeagain'] = 'La nova substitueix la màquina que vas lliurar abans.';
$string['beforeall'] = 'Es lliura el disc sencer, amb tot el que hi ha a dins. Treu-ne contrasenyes i fitxers personals.';
$string['beforeoff'] = 'El teu escriptori s\'apagarà uns minuts mentre es copia. Després el pots continuar fent servir.';
$string['beforesave'] = 'Desa el que tinguis obert a l\'escriptori.';
$string['cachedef_unreachable'] = 'Si el Pupitre acaba de no respondre';
$string['cannotretry'] = 'No es pot tornar a desar aquesta màquina. Parla amb el teu docent.';
$string['choosefirst'] = 'Tria quina màquina lliures.';
$string['connection'] = 'Identificador de la connexió';
$string['connection_desc'] = 'El dona el Pupitre en crear la connexió.';
$string['connectionheading'] = 'Connexió amb el Pupitre';
$string['connectionheading_desc'] = 'Qui administra el Pupitre crea la connexió per a aquest lloc, lligada a una categoria, i en copia aquí les dades.';
$string['default'] = 'Activat per defecte';
$string['default_help'] = 'Si es marca, les tasques noves tindran activat el lliurament d\'una màquina virtual.';
$string['deliveryid'] = 'Identificador al Pupitre';
$string['desktopoff'] = 'Apagat';
$string['desktopon'] = 'En marxa';
$string['elsewhere'] = 'Aquesta màquina es va desar amb una altra connexió del Pupitre i no es pot obrir des d\'aquí. Només en queda el rebut.';
$string['enabled'] = 'Lliurar una màquina virtual';
$string['enabled_help'] = 'L\'alumnat lliura el seu escriptori del Pupitre sencer. Se\'n desa una còpia tal com estava i tu n\'obres una altra per corregir-la. Cada alumne pot continuar treballant en el seu.';
$string['eventcopyopened'] = 'Còpia d\'una màquina oberta';
$string['eventmachinefailed'] = 'Màquina no desada';
$string['eventmachinefrozen'] = 'Màquina desada';
$string['failedhint'] = 'Mira\'n el motiu més avall i torna-ho a provar.';
$string['failedunknown'] = 'El Pupitre no ha dit per què.';
$string['freezinghint'] = 'Pots tancar aquesta pàgina. T\'avisarem quan estigui.';
$string['frozenhint'] = 'El que canviïs a partir d\'ara no afecta el que has lliurat.';
$string['frozenon'] = 'Desada';
$string['gaveup'] = 'El Pupitre porta un dia sencer sense respondre.';
$string['handedinmachine'] = 'Lliurament {$a}';
$string['handin'] = 'Lliurar la meva màquina';
$string['handinagain'] = 'Tornar a lliurar la meva màquina';
$string['hash'] = 'Empremta';
$string['hashhint'] = 'SHA-256. Si canviés un sol bit de la màquina, aquest número seria un altre.';
$string['keepmachine'] = 'Deixar la màquina que ja vaig lliurar';
$string['keptuntil'] = 'El Pupitre la desa fins al';
$string['messageprovider:failed'] = 'No s\'ha pogut desar la teva màquina';
$string['messageprovider:frozen'] = 'S\'ha desat la teva màquina';
$string['messagesummary'] = 'Una màquina virtual.';
$string['newwindow'] = 'S\'obre en una finestra nova';
$string['nodesktops'] = 'Encara no tens cap escriptori per a aquesta tasca. Demana\'l al teu docent.';
$string['notconfigured'] = 'Aquest lloc encara no està connectat al Pupitre. Ho ha de fer l\'administració a la configuració del connector.';
$string['notifyfailed'] = 'No s\'ha pogut desar la màquina que vas lliurar a «{$a->assignment}»: {$a->reason} Entra a la tasca i torna-ho a provar.';
$string['notifyfailedsubject'] = 'No s\'ha pogut desar la teva màquina de «{$a->assignment}»';
$string['notifyfrozen'] = 'La màquina que vas lliurar a «{$a->assignment}» es va desar el {$a->time}. Pots continuar fent servir l\'escriptori. Empremta: {$a->hash}';
$string['notifyfrozensubject'] = 'S\'ha desat la teva màquina de «{$a->assignment}»';
$string['notyourdesktop'] = 'Tria un dels teus escriptoris.';
$string['opendesktop'] = 'Obrir el meu escriptori';
$string['openmachine'] = 'Obrir la màquina';
$string['openmachinehint'] = 'És una còpia d\'un sol ús. El que s\'ha lliurat no canvia.';
$string['participant'] = 'Participant {$a}';
$string['pluginname'] = 'Lliurament de màquines virtuals del Pupitre';
$string['prepare'] = 'Preparar el meu escriptori';
$string['prepared'] = 'S\'està preparant el teu escriptori. Estarà en un moment.';
$string['preparehint'] = 'Aquesta tasca es fa en un escriptori propi, que encara no tens.';
$string['previouskept'] = 'La màquina anterior continua desada:';
$string['privacy:metadata:assignment'] = 'Tasca';
$string['privacy:metadata:desktopname'] = 'Nom que l\'alumne va posar al seu escriptori';
$string['privacy:metadata:filesize'] = 'Mida de la màquina';
$string['privacy:metadata:hash'] = 'Empremta de la màquina';
$string['privacy:metadata:pupitre'] = 'El Pupitre, el servidor d\'escriptoris virtuals, desa les màquines lliurades i les obre. En esborrar un lliurament també se li demana que esborri la màquina.';
$string['privacy:metadata:pupitre:assignment'] = 'Nom de la tasca';
$string['privacy:metadata:pupitre:fullname'] = 'Nom complet, només si el lloc ho permet';
$string['privacy:metadata:pupitre:machine'] = 'Disc sencer de l\'escriptori, amb tot el que l\'alumne hi hagi deixat';
$string['privacy:metadata:pupitre:role'] = 'Si a la tasca és alumne o docent';
$string['privacy:metadata:pupitre:userid'] = 'Identificador de l\'usuari en aquest lloc';
$string['privacy:metadata:submission'] = 'Lliurament';
$string['privacy:metadata:table'] = 'Rebut de la màquina virtual de cada lliurament';
$string['privacy:metadata:timefrozen'] = 'Quan es va desar la màquina';
$string['privacy:metadata:timerequested'] = 'Quan es va lliurar';
$string['privacy:metadata:userid'] = 'Qui va lliurar la màquina';
$string['privacy:path'] = 'Màquina virtual';
$string['publicurl'] = 'Adreça per als navegadors';
$string['publicurl_desc'] = 'Només si les persones arriben al Pupitre per una altra adreça.';
$string['pupitre'] = 'Màquina virtual';
$string['pupitresays'] = 'El Pupitre diu: {$a}';
$string['receipt'] = 'Rebut';
$string['receiptfilename'] = 'rebut.txt';
$string['requestedon'] = 'Lliurada';
$string['retry'] = 'Tornar-ho a provar';
$string['secret'] = 'Secret';
$string['secret_desc'] = 'El Pupitre l\'ensenya una sola vegada, en crear la connexió. Aquí es desa xifrat.';
$string['sendname'] = 'Enviar els noms al Pupitre';
$string['sendname_desc'] = 'Si no es marca, les persones surten al Pupitre amb un número. El correu no s\'envia mai.';
$string['size'] = 'Mida';
$string['statuschosen'] = 'Triada, encara sense lliurar.';
$string['statusfailed'] = 'No s\'ha pogut desar la màquina.';
$string['statusfreezing'] = 'S\'està desant la màquina…';
$string['statusfrozen'] = 'Màquina lliurada.';
$string['statuswaiting'] = 'S\'està esperant el Pupitre.';
$string['storedon'] = 'Desada el {$a}';
$string['takesup'] = 'Ocupa {$a}';
$string['taskcheckdeliveries'] = 'Seguir les màquines que s\'estan desant';
$string['taskreleasemachines'] = 'Dir al Pupitre quines màquines ja no calen';
$string['template'] = 'Escriptori';
$string['template_help'] = 'Si tries una plantilla, cada alumne rep un escriptori fet amb ella i només pot lliurar aquest. Si no, pot lliurar qualsevol dels seus.';
$string['test'] = 'Provar la connexió';
$string['testok'] = 'Connectat a «{$a->nombre}», categoria «{$a->categoria}», versió {$a->version}.';
$string['unreachable'] = 'El Pupitre no respon ara mateix. Prova-ho d\'aquí a una estona.';
$string['untrusted'] = 'El que respon a l\'adreça del Pupitre no demostra que sigui el Pupitre. L\'administració ha de revisar l\'adreça i el secret.';
$string['url'] = 'Adreça del Pupitre';
$string['url_desc'] = 'Amb https:// tret que el Pupitre sigui en aquest mateix equip o en una xarxa que només faci servir el centre: sense, qui sigui al mig pot llegir noms i entrar als escriptoris.';
$string['whichdesktop'] = 'Quina màquina lliures?';
$string['yourdesktop'] = 'El teu escriptori';
