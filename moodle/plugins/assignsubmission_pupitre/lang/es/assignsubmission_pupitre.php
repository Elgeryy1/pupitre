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
 * Spanish strings.
 *
 * @package    assignsubmission_pupitre
 * @copyright  2026 Pupitre
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

defined('MOODLE_INTERNAL') || die();

$string['alreadyfreezing'] = 'Ahora mismo se está guardando tu máquina. Espera un momento y vuelve a esta página.';
$string['anydesktop'] = 'Cualquier escritorio del alumno';
$string['before'] = 'Antes de entregar';
$string['beforeagain'] = 'La nueva sustituye a la máquina que entregaste antes.';
$string['beforeall'] = 'Se entrega el disco entero, con todo lo que tiene dentro. Quita contraseñas y archivos personales.';
$string['beforeoff'] = 'Tu escritorio se apagará unos minutos mientras se copia. Después puedes seguir usándolo.';
$string['beforesave'] = 'Guarda lo que tengas abierto en tu escritorio.';
$string['cachedef_unreachable'] = 'Si Pupitre acaba de no responder';
$string['cannotretry'] = 'No se puede volver a guardar esta máquina. Habla con tu docente.';
$string['choosefirst'] = 'Elige qué máquina entregas.';
$string['connection'] = 'Identificador de la conexión';
$string['connection_desc'] = 'Lo da Pupitre al crear la conexión.';
$string['connectionheading'] = 'Conexión con Pupitre';
$string['connectionheading_desc'] = 'Quien administra Pupitre crea la conexión para este sitio, atada a una categoría, y copia aquí sus datos.';
$string['default'] = 'Activado de serie';
$string['default_help'] = 'Si se marca, las tareas nuevas tendrán activada la entrega de una máquina virtual.';
$string['deliveryid'] = 'Identificador en Pupitre';
$string['desktopoff'] = 'Apagado';
$string['desktopon'] = 'En marcha';
$string['elsewhere'] = 'Esta máquina se guardó con otra conexión de Pupitre y no se puede abrir desde aquí. Solo queda el recibo.';
$string['enabled'] = 'Entregar una máquina virtual';
$string['enabled_help'] = 'El alumnado entrega su escritorio de Pupitre entero. Se guarda una copia tal como estaba y tú abres otra para corregirla. Cada alumno puede seguir trabajando en el suyo.';
$string['eventcopyopened'] = 'Copia de una máquina abierta';
$string['eventmachinefailed'] = 'Máquina no guardada';
$string['eventmachinefrozen'] = 'Máquina guardada';
$string['failedhint'] = 'Mira el motivo más abajo y vuelve a intentarlo.';
$string['failedunknown'] = 'Pupitre no ha dicho por qué.';
$string['freezinghint'] = 'Puedes cerrar esta página. Te avisaremos cuando esté.';
$string['frozenhint'] = 'Lo que cambies a partir de ahora no afecta a lo entregado.';
$string['frozenon'] = 'Guardada';
$string['gaveup'] = 'Pupitre lleva un día entero sin responder.';
$string['handedinmachine'] = 'Entrega {$a}';
$string['handin'] = 'Entregar mi máquina';
$string['handinagain'] = 'Volver a entregar mi máquina';
$string['hash'] = 'Huella';
$string['hashhint'] = 'SHA-256. Si cambiara un solo bit de la máquina, este número sería otro.';
$string['keepmachine'] = 'Dejar la máquina que ya entregué';
$string['keptuntil'] = 'Pupitre la guarda hasta';
$string['messageprovider:failed'] = 'No se ha podido guardar tu máquina';
$string['messageprovider:frozen'] = 'Se ha guardado tu máquina';
$string['messagesummary'] = 'Una máquina virtual.';
$string['newwindow'] = 'Se abre en una ventana nueva';
$string['nodesktops'] = 'Todavía no tienes ningún escritorio para esta tarea. Pídeselo a tu docente.';
$string['notconfigured'] = 'Este sitio aún no está conectado a Pupitre. Tiene que hacerlo administración en los ajustes del plugin.';
$string['notifyfailed'] = 'No se ha podido guardar la máquina que entregaste en «{$a->assignment}»: {$a->reason} Entra en la tarea y vuelve a intentarlo.';
$string['notifyfailedsubject'] = 'No se ha podido guardar tu máquina de «{$a->assignment}»';
$string['notifyfrozen'] = 'La máquina que entregaste en «{$a->assignment}» se guardó el {$a->time}. Puedes seguir usando tu escritorio. Huella: {$a->hash}';
$string['notifyfrozensubject'] = 'Se ha guardado tu máquina de «{$a->assignment}»';
$string['notyourdesktop'] = 'Elige uno de tus escritorios.';
$string['opendesktop'] = 'Abrir mi escritorio';
$string['openmachine'] = 'Abrir la máquina';
$string['openmachinehint'] = 'Es una copia de usar y tirar. Lo entregado no cambia.';
$string['participant'] = 'Participante {$a}';
$string['pluginname'] = 'Entrega de máquinas virtuales de Pupitre';
$string['prepare'] = 'Preparar mi escritorio';
$string['prepared'] = 'Se está preparando tu escritorio. Estará en un momento.';
$string['preparehint'] = 'Esta tarea se hace en un escritorio propio, que aún no tienes.';
$string['previouskept'] = 'La máquina anterior sigue guardada:';
$string['privacy:metadata:assignment'] = 'Tarea';
$string['privacy:metadata:desktopname'] = 'Nombre que el alumno puso a su escritorio';
$string['privacy:metadata:filesize'] = 'Tamaño de la máquina';
$string['privacy:metadata:hash'] = 'Huella de la máquina';
$string['privacy:metadata:pupitre'] = 'Pupitre, el servidor de escritorios virtuales, guarda las máquinas entregadas y las abre. Al borrar una entrega también se le pide que borre la máquina.';
$string['privacy:metadata:pupitre:assignment'] = 'Nombre de la tarea';
$string['privacy:metadata:pupitre:fullname'] = 'Nombre completo, solo si el sitio lo permite';
$string['privacy:metadata:pupitre:machine'] = 'Disco entero del escritorio, con todo lo que el alumno haya dejado dentro';
$string['privacy:metadata:pupitre:role'] = 'Si en la tarea es alumno o docente';
$string['privacy:metadata:pupitre:userid'] = 'Identificador del usuario en este sitio';
$string['privacy:metadata:submission'] = 'Entrega';
$string['privacy:metadata:table'] = 'Recibo de la máquina virtual de cada entrega';
$string['privacy:metadata:timefrozen'] = 'Cuándo se guardó la máquina';
$string['privacy:metadata:timerequested'] = 'Cuándo se entregó';
$string['privacy:metadata:userid'] = 'Quién entregó la máquina';
$string['privacy:path'] = 'Máquina virtual';
$string['publicurl'] = 'Dirección para los navegadores';
$string['publicurl_desc'] = 'Solo si las personas llegan a Pupitre por otra dirección.';
$string['pupitre'] = 'Máquina virtual';
$string['pupitresays'] = 'Pupitre dice: {$a}';
$string['receipt'] = 'Recibo';
$string['receiptfilename'] = 'recibo.txt';
$string['requestedon'] = 'Entregada';
$string['retry'] = 'Volver a intentarlo';
$string['secret'] = 'Secreto';
$string['secret_desc'] = 'Pupitre lo enseña una sola vez, al crear la conexión. Aquí se guarda cifrado.';
$string['sendname'] = 'Enviar los nombres a Pupitre';
$string['sendname_desc'] = 'Si no se marca, las personas aparecen en Pupitre con un número. El correo no se envía nunca.';
$string['size'] = 'Tamaño';
$string['statuschosen'] = 'Elegida, aún sin entregar.';
$string['statusfailed'] = 'No se ha podido guardar la máquina.';
$string['statusfreezing'] = 'Guardando la máquina…';
$string['statusfrozen'] = 'Máquina entregada.';
$string['statuswaiting'] = 'Esperando a Pupitre.';
$string['storedon'] = 'Guardada el {$a}';
$string['takesup'] = 'Ocupa {$a}';
$string['taskcheckdeliveries'] = 'Seguir las máquinas que se están guardando';
$string['taskreleasemachines'] = 'Decir a Pupitre qué máquinas ya no hacen falta';
$string['template'] = 'Escritorio';
$string['template_help'] = 'Si eliges una plantilla, cada alumno recibe un escritorio hecho con ella y solo puede entregar ese. Si no, puede entregar cualquiera de los suyos.';
$string['test'] = 'Probar la conexión';
$string['testok'] = 'Conectado a «{$a->nombre}», categoría «{$a->categoria}», versión {$a->version}.';
$string['unreachable'] = 'Pupitre no responde ahora mismo. Inténtalo dentro de un rato.';
$string['untrusted'] = 'Lo que responde en la dirección de Pupitre no demuestra que sea Pupitre. Administración tiene que revisar la dirección y el secreto.';
$string['url'] = 'Dirección de Pupitre';
$string['url_desc'] = 'Con https:// salvo que Pupitre esté en este mismo equipo o en una red que solo use el centro: sin él, quien esté en medio puede leer nombres y entrar en escritorios.';
$string['whichdesktop'] = '¿Qué máquina entregas?';
$string['yourdesktop'] = 'Tu escritorio';
