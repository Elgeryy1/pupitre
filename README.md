<div align="center">

<img src="web/icono.svg" width="84" alt="">

# Pupitre

**Un ordenador para cada alumno, dentro del navegador.**

Escritorios virtuales para institutos, pensados para quien menos sabe de informática.

[Qué hace](#qué-hace) · [La IA](#la-ia-ayuda-el-docente-decide) · [Ideas](docs/ideas-visual.md) · [Estado](#en-qué-punto-está) · [Instalar](#instalar) · [Participar](#participar)

</div>

![Un escritorio virtual abierto en el navegador. Al lado, el enunciado de una práctica y sus seis puntos comprobados](docs/capturas/practica.png)

*El alumno trabaja en su escritorio con la práctica al lado y comprueba él mismo cómo va. Todos los nombres de las capturas son inventados.*

## Por qué existe

En muchos centros no hay tiempo para un curso sobre cómo usar una plataforma. Pupitre parte de ahí:

- **El alumno** entra, pulsa «Abrir» y tiene un ordenador completo. No instala nada. Si lo rompe, puede volver a un punto de recuperación guardado.
- **El docente** escribe una lista de nombres, elige con qué se va a trabajar y la clase queda preparada.
- **La IA** cubre lo que resulte difícil: en lugar de buscar una opción, pides lo que necesitas con tus palabras.

## Una clase con Pupitre

1. **Preparas.** Pegas los nombres del grupo en «Preparar una clase». Pupitre crea las cuentas y un escritorio para cada persona.
2. **Acompañas.** En «Aula en vivo» ves todas las pantallas a la vez. Quien se atasca pulsa «Pedir ayuda», y puedes entrar a echarle una mano.
3. **Recoges.** Pides unos archivos, la máquina entera o una práctica que se comprueba sola.

![Aula en vivo: las pantallas de la clase, con botones para mirar, ayudar y enviar un mensaje](docs/capturas/aula.png)

## Qué hace

<table>
<tr>
<td width="50%" valign="top">

### Prácticas que se comprueban solas

Eliges qué hay que comprobar: un servicio en marcha, un archivo, un usuario, una web que responde. Pupitre lo mira en cada escritorio y propone una nota. **No la ve nadie hasta que la apruebas.**

</td>
<td width="50%"><img src="docs/capturas/correccion.png" alt="Tabla de la clase con los criterios cumplidos por cada alumno y la nota propuesta"></td>
</tr>
<tr>
<td valign="top">

### Entregar la máquina entera

El alumno pulsa un botón y su escritorio queda guardado como está, con recibo y hora. Tú abres una copia y la revisas sin miedo: lo entregado no cambia.

</td>
<td><img src="docs/capturas/maquinas.png" alt="Lista de máquinas entregadas, sin entregar y fuera de plazo"></td>
</tr>
</table>

**Para el alumnado:** abrir el escritorio en el navegador con sonido y portapapeles, puntos de recuperación, papelera y avisos cuando su docente puede verle o entra en su pantalla.

**Para el profesorado:** repartir varios escritorios de una vez, mandar y recoger archivos, mostrar una pantalla a toda la clase, pasar lista, redes de prácticas entre escritorios, reservas y horarios.

**Para quien administra:** cuentas por CSV, Google, SAML o directorio del centro (LDAP), límites de uso, apagado automático, copias de seguridad, HTTPS y registro de actividad.

## La IA ayuda, el docente decide

Conectas tu propio asistente, por ejemplo Claude, y le hablas como a un compañero:

> Prepara SMX 1A con Debian y dime quién no ha empezado.
>
> Mira por qué a Ana no le arranca el servicio.

![Ventana del portal: el asistente pide permiso para repartir una tarea a dos personas, con los botones «No permitir» y «Permitir»](docs/capturas/permiso.png)

- **Lo delicado espera tu permiso.** Borrar, repartir o entrar en el escritorio de otra persona solo ocurre si lo apruebas en el portal, donde ves a quién afecta.
- **El alumno lo sabe.** Ve un aviso mientras la IA trabaja en su escritorio.
- **Queda escrito.** Cada acción aparece en «Actividad».
- **Es opcional.** Sin asistente, Pupitre funciona igual.

Lo que lea el asistente sale hacia el servicio de IA que uses. Antes de conectarlo con datos de alumnado, consúltalo con tu centro.

## En qué punto está

Pupitre está en desarrollo y su nombre es provisional. Ya se puede usar, pero **todavía no ha pasado por una clase de verdad**.

| Estado | Qué incluye |
|---|---|
| **Funciona** | Escritorios Linux, aula en vivo, tareas, despliegues, cuentas, redes de prácticas, reservas y copias. Probado con máquinas reales en un servidor. |
| **Recién llegado** | Prácticas que se comprueban solas, entrega de máquinas, conexión con Moodle y con un asistente de IA. Probado con máquinas reales, un Moodle de pruebas y pocos alumnos ficticios. Falta usarlo con un asistente de verdad. |
| **En construcción** | Windows 11, modo examen, entregar la máquina desde una tarea de Moodle, manual dentro del portal, entrada por SSH, escritorio remoto en el navegador y actualizaciones con vuelta atrás. |
| **Previsto** | Catalán e inglés, varios servidores y VPN. |

**Antes de usarlo, ten en cuenta:**

- Sin HTTPS, la conexión va sin cifrar. Úsalo solo en la red del centro.
- Las copias de seguridad vienen apagadas: actívalas en «Copias de seguridad».
- Cada alumno administra su escritorio, así que puede falsear una comprobación. No la uses como única nota de un examen.
- La entrada con Google, SAML o LDAP se ha probado con servicios simulados, no con los de un centro real. En el móvil, solo con uno simulado.
- Cuántos escritorios caben depende sobre todo de la memoria del servidor: cada uno en marcha ocupa la que le asignes, normalmente 2 GB.

## Lo que viene

Más de setenta ideas dibujadas, todavía sin terminar. [Verlas todas](docs/ideas-visual.md).

[![Doce ideas con IA, cada una con su dibujo](docs/laminas/ia.png)](docs/ideas-visual.md)

## Instalar

Esta parte es para quien lleva el servidor. Hace falta un equipo Linux x86-64 con virtualización y una cuenta normal, sin root.

<details>
<summary><strong>Ver requisitos y pasos</strong></summary>

**Requisitos.** QEMU/KVM, `virsh`, systemd de usuario, `uv`, `curl` y acceso a `qemu:///system`. En `/usr/bin/python3`, Python 3.14 con `compression.zstd`, `libvirt`, `libvirt_qemu` y Pillow. Se ha probado en Ubuntu 26.04.

1. Coloca el repositorio en `~/vdi/portal`.
2. Prepara la plantilla. Pon `debian-13-generic-amd64.qcow2` y `SHA512SUMS`, de la [web de Debian](https://cloud.debian.org/images/cloud/trixie/latest/), en `~/vdi/descargas/`. Después, con `qemu-img`, `qemu-system-x86_64` y `xorriso` instalados:

   ```sh
   cd ~/vdi/portal
   bash plantilla/construir.sh
   ```

3. Instala y arranca el portal:

   ```sh
   bash ~/vdi/portal/instalar.sh
   ```

   La primera vez pregunta si quieres cifrar el portal (HTTPS): di que sí. La dirección, los puertos y la memoria quedan en `~/vdi/portal.conf`. Actualizar no los cambia.

4. Abre `https://DIRECCIÓN-DEL-SERVIDOR:8088` (`http://` si no lo has cifrado) y crea la cuenta de administración. El código de un solo uso está en `~/vdi/datos/codigo-instalacion`.
5. Comprueba que va [con HTTPS](LEEME.md#acceso) y activa las copias de seguridad antes de dar de alta al alumnado.

</details>

La [guía técnica](LEEME.md) explica cómo configurarlo y mantenerlo.

## Participar

No hace falta saber programar.

- **Das clase:** [propón una práctica](CONTRIBUTING.md#desde-el-aula) o cuéntanos dónde te has perdido. Es lo que más ayuda.
- **Programas:** empieza por [CONTRIBUTING.md](CONTRIBUTING.md). Si trabajas con un agente de IA, dale [AGENTS.md](AGENTS.md).
- **Has encontrado un fallo de seguridad:** [avisa en privado](SECURITY.md).

## Licencia

Pendiente de decidir. Mientras tanto, todos los derechos reservados.
