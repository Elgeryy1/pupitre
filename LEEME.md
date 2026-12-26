# Pupitre

Portal para crear y usar escritorios virtuales desde el navegador. Es una **primera versión utilizable**, no el producto definitivo. No cierra la elección de arquitectura ni la de lenguaje. «Pupitre» es un nombre provisional.

- **Portal:** `http://<dirección del servidor>:8088`, solo desde la red local. Con `https://` si elegiste cifrarlo al instalar; si no, va sin cifrar (ver «Acceso»): no lo abras a internet.
- **Primer acceso:** pide el código de instalación, que está en `~/vdi/datos/codigo-instalacion` en el servidor y se borra al usarlo.

## Qué hace

- Crea, inicia, para, reinicia, restaura y elimina escritorios Debian 13 en español con Firefox, LibreOffice, Geany y Python.
- Los abre en el navegador, con teclado español, portapapeles de texto, pantalla completa y resolución ajustada a la ventana.
- Prepara una clase entera a partir de una lista de nombres. Repetir la lista no duplica cuentas.
- Guarda un escritorio como plantilla para otros, la comparte y publica versiones nuevas. Lo que ya existe pasa a la nueva al restaurarse; en un despliegue, «Pasar a la versión nueva» restaura solo los atrasados y antes dice qué pierde cada uno.
- Lo eliminado va a una papelera y se borra solo a la semana. Se cambia por categoría, de nada a un año.
- «Actividad» › «Horas de uso» enseña un día, una semana, un mes, un curso (1 de septiembre a 31 de agosto) o unas fechas, frente al periodo anterior, con gráfica y tabla; cada cual ve lo que ya podía ver. Lo anterior al plazo de «Cuánto se guarda» está borrado y se dice. Solo con el servidor en Rust; con el de Python se ve como antes.
- Guarda puntos de recuperación de cada disco, a mano o cada cierto tiempo. Restaurar deja uno.
- Cada escritorio tiene su página, con sus puntos y su historia, y un enlace que se puede copiar. El enlace no da permisos: hay que identificarse, y solo la ve quien ya veía el escritorio.
- En cada despliegue, el docente decide si el alumnado puede restaurar, guardar puntos y crear enlaces directos (esto último, apagado de fábrica).
- Muestra todas las pantallas de la clase en «Aula en vivo». El alumnado ve un aviso de que su docente puede ver su pantalla, y otro si hay una segunda conexión. Desde ahí se bloquea el teclado, se enseña una pantalla a todo el grupo y se manda un mensaje. Se puede buscar y filtrar por estado y, al ver una pantalla, pasar a las demás con las flechas.
- Reparte varios escritorios a un grupo de una vez («Despliegues»), manda archivos y recoge entregas («Tareas»).
- Conductor y copiloto, si el docente lo permite en el despliegue: cada persona invita a alguien de su clase a su escritorio. Los dos ven la pantalla y solo uno tiene el teclado y el ratón; se pide, se cede o cambia solo cada pocos minutos, y su dueño lo recupera o corta en un clic. Solo en el navegador y nunca en examen.
- Comprueba prácticas dentro de cada escritorio y propone una nota («Prácticas»).
- Recoge la máquina entera («Entregas»): el alumnado pulsa «Entregar mi máquina», el escritorio se apaga un momento, se copia y vuelve. Su docente abre una copia de usar y tirar, sin red, y lo entregado no cambia. Se guardan 90 días desde el plazo, con aviso una semana antes.
- Se conecta a Moodle (LTI 1.3): el alumnado abre su escritorio desde el curso y las notas publicadas vuelven a Moodle.
- Cuatro tipos de cuenta (alumnado, docente, gestión y administración), categorías, grupos, cuotas, altas por CSV y registro de actividad.
- Redes de prácticas entre escritorios, reservas, horarios y límites de red y disco («Recursos»). La clase de un horario o una reserva puede arrancar por tandas, unos minutos antes, y se ve cuántos van.
  - Una reserva se cambia sin anularla (con «Cambiar», arrastrándola con el ratón o con Mayús y las flechas; Alt y las flechas la alargan). También se puede reservar para un despliegue entero. Si otra persona te la cambia o te la anula, sale un aviso en el portal y, con el correo configurado, un mensaje.
- En «Reservas», quien da clase ve si cabe la de mañana (u otro día): cruza reservas, horarios y despliegues y dice cuánta memoria falta y cuándo.
- Hace exámenes («Exámenes») para un grupo o un despliegue: ahora o a una hora, con tiempo extra para quien lo necesite. Se elige si hay internet, portapapeles, archivos, sonido, USB, otros programas y otros escritorios. Los límites los pone el servidor y al acabar se guarda un punto de cada escritorio.
- Puede grabar en vídeo la pantalla de cada escritorio durante un examen. Viene apagado. Cada persona lee el aviso y lo confirma antes de entrar, y lo ve todo el rato. La grabación se revisa en el portal, saltando lo quieto.
- Abre el escritorio de cuatro formas: en el navegador con sonido, con un programa (SPICE: virt-viewer), por Escritorio remoto (RDP) o con un enlace directo sin cuenta.
- Entra en un escritorio Linux por SSH con la clave de cada persona, enseña la web que sirve y abre el Escritorio remoto dentro del navegador («Entradas»).
- Crea escritorios desde cero: en «Medios» se sube una ISO, o se descarga de una dirección https, y el asistente prepara el equipo para Linux, Windows 10, Windows 11 (arranque seguro y TPM 2.0) o Windows Server.
- Cambia el equipo de un escritorio parado, lo pasa a otra persona, lo hace de usar y tirar o lo deja como servidor, y para solos los que nadie usa.
- Lleva dentro su propia ayuda, por tareas y para quien no ha usado nunca nada parecido. Hay un «?» en cada pantalla y un buscador que entiende «no va» o «se me ha ido la pantalla».
- La primera vez da la bienvenida: al alumnado, a su escritorio; a docentes, «Preparar mi primera clase» en tres pasos; a administración, la lista de lo que falta por poner, que se marca sola.

## Límites

- **Windows:** probado con un solo Windows 11, instalado a mano y preparado con el CD de Pupitre: órdenes, tareas, prácticas, captura, liberar espacio y Escritorio remoto en el navegador. Windows 10 y Windows Server no se han probado.
- En el navegador la imagen va por VNC: sirve para ofimática, web y programación, no para vídeo fluido ni juegos. No hay micrófono ni impresión.
- SPICE y RDP se han probado hasta donde llega un cliente de pruebas, no con virt-viewer ni con el Escritorio remoto de Windows. Tampoco con un aparato USB físico.
- La aceleración 3D (virgl) viene desactivada y reparte la gráfica del servidor. No hay gráfica dedicada por escritorio.
- LDAP, OpenID Connect, SAML y el correo se han probado con servidores simulados. Prueba el de tu centro con una cuenta antes de quitar otra forma de entrar.
- El Escritorio remoto dentro del navegador se ha probado con Windows 11, con xrdp y con el servidor de FreeRDP. No lleva sonido ni archivos.
- Un solo servidor. No hay VPN para entrar desde fuera, y las webs de los escritorios no se publican en internet.
- Una entrega guarda los dos discos y las variables UEFI, pero no el TPM: un Windows con BitLocker no se abre en la copia si no se le quita antes el cifrado.
- La huella del recibo demuestra que lo guardado es lo que se entregó. No demuestra quién hizo el trabajo, ni protege frente a quien administra el servidor.
- Un punto de recuperación guarda el disco principal, no el segundo. Una copia de seguridad no guarda el TPM: en un Windows con BitLocker, ten a mano su clave.
- Hasta 16 GB de memoria repartidos entre los escritorios en marcha, unos 8 de 2 GB. Se cambia en `~/vdi/portal.conf`.
- En móvil o tableta funciona con teclado táctil y teclas especiales, probado solo en un móvil simulado.
- El alumnado empieza con 3 escritorios propios, 2 en marcha, 4 procesadores, 8 GB y 200 GB de disco ampliado o añadido. Se cambia en «Personas». Ningún disco pasa de 200 GB («Almacenaje»).
- Con menos de 5 GB libres en el servidor no se enciende ni se crea nada.
- Las copias de seguridad vienen desactivadas y, de fábrica, van al mismo servidor: pulsa «Guardarlas en otro equipo» en «Copias de seguridad». No compartas la misma carpeta entre dos servidores.
- El asistente de copias da las órdenes para conectar un NAS, pero no se ha probado con uno de verdad.
- **Un examen limita el escritorio virtual, no el aula.** Pupitre no ve el móvil ni el ordenador desde el que se conecta cada persona: la vigilancia sigue siendo cosa del centro. Conviene además saber que:
  - Con Escritorio remoto (RDP) la conexión va cifrada y no se puede quitar el portapapeles, los archivos, el sonido ni los USB. Por eso solo se permite si se permiten también esas cuatro cosas.
  - Entrar por SSH y ver la web de un escritorio solo se permite si se permiten la red, el portapapeles y los archivos, y no se graba.
  - No se limita lo que ya estaba dentro del escritorio antes de empezar.
  - Cortar la red corta también las carpetas de red y los servicios que use ese escritorio.
  - Horarios, apagado automático, límites de uso y reservas de otros no lo paran a mitad. Al empezar sí hace falta sitio: si no cabe un escritorio, lo dice el panel.
  - Se guarda lo que esté en el disco. Lo que no se haya guardado en un programa abierto se pierde al parar.
- **Grabar la pantalla de un examen es tratar datos personales, a menudo de menores.** Antes de usarlo en un centro real, consúltalo con su delegado de protección de datos e informa a las familias. Sirve para revisar lo que pasó, no detecta copias. Conviene además saber que:
  - Se graba solo la imagen del escritorio virtual, desde que cada persona confirma el aviso hasta que acaba su examen, se conecte o no. No hay cámara, micrófono, sonido ni registro de teclas. El puntero del ratón no sale.
  - La ven solo quien puso el examen, gestión de su categoría y administración. Otro docente del grupo lleva el examen, pero no ve los vídeos. Abrirla, descargarla, conservarla y borrarla queda en «Actividad».
  - Se borra sola a los 30 días (de 1 a 90, en «Exámenes», «Grabaciones»), salvo que se conserve con un motivo. También se borra con el examen o con la cuenta. Lo ya descargado queda fuera de Pupitre.
  - **No entra en las copias de seguridad.** Los vídeos están en `datos/videos`, con nombres al azar y sin cifrar: quien administre el servidor puede leerlos.
  - Necesita el paquete `ffmpeg` en el servidor. Sin él, la opción sale desactivada.
  - No se puede grabar con Escritorio remoto ni con enlace directo. Con el programa de escritorio y varias pantallas, solo se graba la primera, y el aviso va en el título de la ventana.
  - Si el portal se reinicia se pierden unos segundos, que quedan marcados. Si se acaba el sitio reservado (20 GB de fábrica) o quedan menos de 5 GB libres, deja de grabar y avisa.
  - Se graban como mucho 32 pantallas a la vez (de 1 a 200, en «Exámenes», «Grabaciones»), y no se empieza otra si queda menos de 1 GB de memoria. El examen sigue, y el docente ve a quién no se está grabando. Quien espera empieza a grabarse en cuanto hay hueco.
- La persona que usa un escritorio es administradora dentro de él.

### Cuánto gasta grabar

Medido en este servidor (Ryzen 7 7700X, 16 hilos) con pantallas de 1280 × 751 en las que alguien escribe, lee y abre ventanas, un minuto por prueba. «Procesador» es la parte de **un** hilo que gasta cada escritorio, entre portal y ffmpeg.

| Escritorios | Imágenes por segundo | Procesador | Memoria de cada uno | Disco por hora de cada uno |
|---|---|---|---|---|
| 1 | 1 | 1,2 % | 75 MB | 37 MB |
| 2 | 1 | 0,9 % | 64 MB | 29 MB |
| 4 | 1 | 1,3 % | 57 MB | 31 MB |
| 1 | 2 | 1,8 % | 74 MB | 32 MB |
| 2 | 2 | 1,4 % | 63 MB | 28 MB |
| 4 | 2 | 1,2 % | 57 MB | 27 MB |

**Estimado, no medido:** una clase de 16 serían un 20 % de un hilo, alrededor de 1 GB de memoria y medio GB de disco por hora. Una pantalla quieta casi no gasta, y un vídeo a pantalla completa gasta bastante más. ffmpeg corre con la prioridad más baja: si el servidor va justo se graban menos imágenes, y se dice en el panel.

Se compararon VP8, VP9, H.264 y AV1 con las mismas imágenes. VP8 se lee igual que VP9 y gasta el mismo procesador, con unos 50 MB menos de memoria por escritorio a cambio de un 60 % más de disco. `pruebas/medir_grabacion.py` repite las medidas.

## Red

Los escritorios salen a internet, pero no llegan a la red local, al servidor ni entre ellos. Lo comprueba `pruebas/real_motor.py`.

En la tarjeta de internet cada escritorio solo puede usar la dirección que le da el servidor: una puesta a mano ahí no funciona (en las redes de prácticas, sí). El filtro que lo impide lleva en el nombre la huella de sus reglas y nunca se cambia: al actualizar, los escritorios en marcha siguen con el suyo hasta que se paran, y el viejo se quita al iniciar el portal cuando no lo usa nadie. Para volver atrás, añade `Environment=VDI_ATAR_IP=0` a `vdi-portal.service` y reinicia el portal; vale para lo que se inicie desde entonces.

Con el portal en Python, dos cosas viajan sin cifrar aunque actives HTTPS: la pantalla por SPICE (puerto 8098; su entrada sí es de un solo uso) y las redes de prácticas dentro del servidor. El portal en Rust cifra SPICE con el mismo certificado cuando lo tiene él (`VDI_TLS=propio` o `VDI_CERT`), por el mismo puerto; detrás de otro servidor que ponga el HTTPS, sigue sin cifrar. Con un certificado de fuera, su raíz tiene que estar en el servidor o al final de `VDI_CERT`: si no, SPICE va sin cifrar y el registro lo avisa. RDP (8099) cifra por su cuenta. Los dos puertos están en `~/vdi/portal.conf`: ponlos a 0 para cerrarlos.

## Entradas

Tres formas de llegar a un escritorio sin abrir su pantalla. SSH y webs vienen apagadas: se activan en «SSH y webs», donde también se elige qué grupos las usan además del profesorado. Sus puertos escuchan en la misma dirección que el portal.

| Variable en `~/vdi/portal.conf` | Para qué |
|---|---|
| `VDI_PUERTO_SSH=8100` | Entrada por SSH |
| `VDI_PUERTOS_WEB=8200-8279` | Una web de un escritorio en cada puerto |
| `VDI_WEB_NOMBRE=*.webs-micentro.cat` | Opcional: otro nombre para esas webs. Con `*.`, uno distinto para cada una |

En una instalación anterior hay que añadirlas a mano. Son para la red del centro: no las abras a internet.

**SSH.** Cada persona pone su clave pública en «Mi cuenta». En el menú del escritorio, «Entrar por SSH» da las órdenes listas para copiar: terminal, scp, sftp y túneles, que solo llegan a ese escritorio. El portal no guarda ninguna contraseña de la máquina: con el agente QEMU arranca dentro un servidor SSH aparte, que solo escucha en una tarjeta interna y solo admite una clave que vive en la memoria del portal. Hace falta `openssh-server` y `qemu-guest-agent` en la máquina, que ya van en la plantilla de fábrica. Se comprueba el permiso en cada entrada y cada pocos segundos, y se corta al parar la clase, quitar la clave, cerrar la cuenta o parar el escritorio. En «Actividad» queda quién entra y dónde, no lo que escribe.

**Webs.** «Ver mi web» enseña los puertos que escuchan. En «Entrar en la clase», el profesorado tiene la web y la orden de SSH de cada persona, el CSV para repartir y el permiso para que la clase vea las webs de sus compañeros. Esa dirección se puede guardar: pide la sesión y comprueba el permiso cada vez.

Esas webs las escribe el alumnado, así que se tratan como hostiles. Cada una va en su puerto, se entra con un billete de un solo uso y nunca recibe la sesión del portal. Aun así, **con el mismo nombre de servidor el navegador las considera del mismo sitio.** Queda esto:

- Una web puede borrar la galleta de sesión del portal o cambiarla por otra. El portal lo nota y pregunta «¿Eres tú?» en vez de seguir con la cuenta de otra persona, pero obliga a entrar de nuevo.
- Las galletas que una web deja leer a su JavaScript las ven también las webs de otras personas. Las `HttpOnly` no: se quedan en el portal.
- Puede imitar la pantalla de entrada. Por eso se avisa antes de abrir una web ajena.

Un nombre con `*.` evita lo segundo. Lo primero solo lo evita un nombre de **otro dominio**: desde `webs.micentro.cat` se pueden poner galletas para todo `micentro.cat`, también para el portal. El nombre tiene que llevar a este servidor y, con HTTPS, estar en el certificado.

**Escritorio remoto en el navegador.** Donde esté permitido el Escritorio remoto (RDP), aparece en las formas de abrirlo. Con Windows pide la cuenta de la máquina antes de entrar (NLA); con xrdp la pide la propia máquina en su pantalla. La contraseña pasa por el portal sin guardarse. Entre el navegador y el portal va tan protegida como el resto: activa HTTPS. En Linux, instala `xrdp`, `xorgxrdp` y `xauth`, y si esa persona ya tiene la sesión abierta en la pantalla, pon `exec dbus-run-session startxfce4` en su `~/.xsession`.

Los escritorios que estuvieran en marcha antes de activarlo hay que pararlos y volver a iniciarlos. La tarjeta interna usa 10.0.2.0/24: no uses ese rango en una red de prácticas de esos escritorios.

## En el servidor

| Qué | Dónde |
|---|---|
| Programa, datos y descargas | `~/vdi` |
| Servicio, sin root | `systemctl --user status vdi-portal` |
| Discos | almacén de libvirt `vdi` |
| Red y filtro | red `vdi` (10.77.0.0/24, `vdi0`) y filtro `vdi-alumno-…` |

- **Actualizar:** deja la versión nueva en el servidor, en una carpeta o en su `.tar.gz` o `.zip`, y ejecuta `bash ~/vdi/portal/actualizar.sh <carpeta o archivo>`. Está más abajo.
- La dirección, los puertos y la memoria están en `~/vdi/portal.conf` y no se tocan al actualizar. Para tener sonido, SPICE o RDP en un escritorio que ya estaba en marcha hay que pararlo y volver a iniciarlo.
- Plantilla de fábrica: `bash plantilla/construir.sh` la rehace. Una versión nueva cambia de nombre en `vdi/web.py` e `instalar.sh`; cada escritorio sigue con la suya hasta que se restaura.
- Copias: `cd ~/vdi/portal && ~/vdi/venv/bin/python -m vdi.copias listar|comprobar|restaurar <carpeta>`. Restaurar exige un portal parado y sin cuentas. Contienen los archivos y las cuentas de todo el mundo: guárdalas en un sitio de confianza.
- Copias cifradas (solo con el portal Rust): en «Copias de seguridad», «Ajustes», «Cifrar las copias». **Apunta la frase fuera del servidor: sin ella, en un servidor nuevo no hay forma de recuperarlas.** Se recuperan con `pupitre copias restaurar <copia>`, que la pide (o la lee de `VDI_CLAVE_COPIAS`); el programa de Python no sabe abrirlas y, si el portal vuelve a Python, las copias nuevas salen sin cifrar. Los nombres de personas y escritorios del índice de cada copia se leen sin la frase, y las copias hechas antes siguen sin cifrar.
- Una copia programada espera a que acaben los exámenes, las reservas de toda la memoria y los horarios que encienden y apagan un aula. «Hacer una copia ahora» no espera.
- Quitar todo: `bash ~/vdi/portal/desinstalar.sh --borrar-todo`.

### Actualizar y volver atrás

`actualizar.sh` no apaga ningún escritorio: el portal está cerrado unos segundos. Por este orden:

1. Mira que la versión nueva está entera, que hay sitio y que nadie tiene una pantalla abierta. Si la hay, pregunta.
2. Ensaya la versión nueva con una copia de tus datos. Si falla, no cambia nada.
3. Guarda el programa y la base de datos, cambia y arranca.
4. Comprueba que el portal contesta y que siguen en marcha los mismos escritorios. Si algo va mal, vuelve solo a la versión de antes con sus datos.

```sh
bash ~/vdi/portal/actualizar.sh ~/Descargas/pupitre.tar.gz
bash ~/vdi/portal/actualizar.sh --volver      # a la anterior
bash ~/vdi/portal/actualizar.sh --lista       # las guardadas y lo que se ha hecho
```

- Se guardan las tres últimas en `~/vdi/versiones`. Contienen las cuentas y las contraseñas cifradas: son privadas, como los datos.
- Al volver a mano se conserva lo creado después, si las dos versiones entienden los mismos datos. Si no, dice qué se perdería y pide permiso.
- Con contenedores es `bash contenedores/actualizar.sh volver`: está en [docs/docker.md](docs/docker.md). El portal en Rust todavía no tiene instalador propio sin contenedores.
- Si se corta la luz a la mitad, vuelve a ejecutar `actualizar.sh`: deshace lo que quedó a medias.
- La versión puesta se ve en «Servidor». El portal no busca versiones por internet.
- La primera vez, desde una versión sin número, ejecuta el `actualizar.sh` de la carpeta nueva.
- Un portal antiguo no abre los datos de uno más nuevo, y dos portales no pueden usar los mismos datos a la vez: el segundo sale con un error.

### Avisos, comprobación diaria y copias en otro equipo

- **Avisos por correo.** Configura el correo en «Acceso» y marca quién los recibe en «Servidor». Avisa si se llena el disco, falla o falta una copia, caduca el certificado, un escritorio queda en error o en pausa, falla la comprobación diaria o una copia no se puede recuperar. Un correo al empezar, otro al arreglarse y, como mucho, un resumen al día. No llevan nombres de personas ni de escritorios.
- **Comprobación diaria.** A las 6:30, o a la hora que elijas en «Servidor», crea un escritorio pequeño, lo enciende, mira que da imagen y lo borra. Si no sobra memoria lo deja para luego, y si alguien enciende un escritorio se aparta.
- **Almacén de paquetes** (solo el portal en Rust, apagado de fábrica). En «Servidor», «Almacén de paquetes»: los escritorios Debian y Ubuntu con internet bajan sus paquetes por el servidor y lo ya bajado no se vuelve a pedir a internet. Solo va a los repositorios de la lista, nunca a la red del centro; guarda los .deb con un tope de disco. En cada escritorio, los repositorios de la lista que vayan por https pasan a http mientras esté puesto (y vuelven al quitarlo); la firma la sigue comprobando apt. Escucha solo en la red de los escritorios (10.77.0.1, puerto 3142, o `VDI_PUERTO_ALMACEN`); si hay cortafuegos en el servidor, tiene que dejar entrar por ahí. No da internet a los escritorios sin red. Si el almacén no contesta al empezar, apt baja directamente.
- **Una copia que se prueba.** Una vez por semana, después de la comprobación diaria, recupera un escritorio de la última copia en una máquina aparte y sin red, mira que arranca y lo borra. El escritorio de verdad no se toca. También está el botón «Probar la última copia». Los de Windows no se prueban: de esos, «Comprobar» solo relee los archivos.
- **Última copia de cada escritorio.** En «Copias de seguridad» se ve, por escritorio, la copia más reciente que tiene su disco de ahora y si está comprobada; primero salen los que no tienen ninguna. No relee los discos: para saber que una copia está bien, compruébala. Solo está en el portal en Rust.
- **Copias en un NAS o en otro disco.** «Copias de seguridad», «Guardarlas en otro equipo» da las órdenes exactas y prueba la carpeta. El portal deja en ella un archivo de señal: si el NAS se desconecta, la copia falla y avisa, en lugar de llenar el disco del servidor.
- Un escritorio marcado como servidor que se para solo vuelve a iniciarse al minuto, hasta 5 veces al día.
- Si libvirt deja de contestar, el portal sigue abierto y las acciones fallan a los 30 segundos con un aviso.

## Acceso

Todo se configura en «Acceso», salvo el cifrado, que se pone en el servidor.

**Cifrar el portal (HTTPS).** El instalador lo pregunta la primera vez (sin terminal, `VDI_TLS=propio bash instalar.sh`). Si dijiste que sí, `VDI_TLS` está en `~/vdi/portal.conf`: añade ahí `VDI_NOMBRES` si se entra por un nombre, y reinicia el servicio. Lo que pone ese archivo manda sobre lo de abajo. Para activarlo después, con `systemctl --user edit vdi-portal` y luego `systemctl --user restart vdi-portal`:

```ini
[Service]
# Autoridad propia: se crea en ~/vdi/datos/tls y solo vale para estos nombres
Environment=VDI_TLS=propio VDI_NOMBRES=pupitre.micentro.cat,192.0.2.10
# O un certificado que ya tengas (se vuelve a leer solo cuando lo renuevas)
#Environment=VDI_CERT=/ruta/cadena.pem VDI_CLAVE_CERT=/ruta/clave.pem
# Opcional: puerto sin cifrar que solo lleva al cifrado
#Environment=VDI_PUERTO_HTTP=8080
```

Con autoridad propia, cada equipo tiene que confiar en ella: se descarga en `/raiz.crt` y su huella está en «Acceso». Cambiar `VDI_NOMBRES` crea otra autoridad y hay que volver a instalarla. HSTS va activado con un certificado dado (`VDI_HSTS=0` lo quita) y desactivado con la autoridad propia (`VDI_HSTS=1` lo pone).

**Detrás de un proxy** (nginx, Caddy…), dile al portal cuál es, con su dirección o su red: `Environment=VDI_PROXY=127.0.0.1`. Sin eso, para el freno de contraseñas y la actividad todo el centro entra desde la dirección del proxy. No lo pongas si no hay proxy: es quien dice de dónde viene cada persona.

**Entrar con otra cuenta.** LDAP o Active Directory, Google, OpenID Connect y SAML 2.0. Pon antes la dirección del portal. Las contraseñas y secretos se guardan en `~/vdi/datos/secretos.json`, legible solo por la cuenta del servicio; no están en la base de datos ni salen por la API. Administración puede entrar siempre con su contraseña del portal.

- **Tipo de cuenta máximo.** Lo más que puede dar cada forma de entrar, aunque una regla se equivoque. De fábrica, docente. Las que ya tenías siguen como estaban: revísalas.
- **Salir también de allí.** Con SAML, si esa web lo admite, salir del portal cierra también su sesión. Conviene en ordenadores compartidos.
- **Cambiar de forma de entrar.** Marca «Preguntar a las cuentas nuevas si ya tenían otra aquí»: con el usuario y la contraseña de antes, cada persona se trae sus escritorios y su cuenta de antes queda desactivada. En Acceso, «Paso de una cuenta a otra» dice quién falta y anula códigos.

**Sesiones.** Hay que volver a entrar cada 12 horas, y la sesión se cierra tras 2 horas sin tocar nada. Antes avisa, los escritorios no se paran y al entrar se vuelve a la misma pantalla. Se cambia en Acceso.

**Contraseñas.** Las normas se ponen por categoría y, si hace falta, por tipo de cuenta, en Personas > Categorías y cuotas. De fábrica, diez caracteres, sin caducidad. Para que alguien, un grupo o todo el mundo elija otra, usa «Pedir que cambien la contraseña»: entran con la que tienen y la cambian, sin repartir temporales.

**Correo obligatorio.** Desactivado de fábrica. Se pide por tipo de cuenta, nunca a administración, con siete días para ponerlo. Si el correo del centro falla, nadie se queda fuera.

**Si nadie de administración puede entrar:** `cd ~/vdi/portal && VDI_DATOS=~/vdi/datos ~/vdi/venv/bin/python -m vdi.rescate <usuario>` da una contraseña temporal.

**API.** Cada docente crea sus claves en «API», donde está también la lista de peticiones. Cada clave lleva un permiso, que comprueba el servidor: «Solo mirar», «Asistente» (lo propio, sin borrar; lo del alumnado, mirar y encender) o «Todo» (lo mismo que su cuenta; así son las creadas antes de que hubiera permisos). En Actividad se ve qué se hizo con una clave y con cuál. «Descargar en OpenAPI» da la misma lista para otras herramientas; dice los nombres de los datos, no sus tipos. Si un programa crea la clave sin decir el permiso, nace en «Solo mirar». Quien entra con una cuenta externa tiene que haber entrado hace menos de diez minutos para crear claves, vincular cuentas o llevarse sus cosas a otra.

## Conectar un asistente de IA

`asistente/pupitre_mcp.py` deja que Claude, u otro programa que hable MCP, maneje el portal con la clave de un docente: «prepara SMX 1A con Apache», «quién no ha empezado», «mira por qué a Ana no le arranca el servicio». Corre en el equipo del docente y usa su propio Claude: el portal no guarda ninguna clave de IA.

En Windows, con [uv](https://docs.astral.sh/uv/getting-started/installation/) instalado (`winget install --id=astral-sh.uv -e`):

1. En el portal, «API»: crea una clave de tipo «Asistente» y descarga `pupitre_mcp.py`.
2. En PowerShell. La clave se pide sin mostrarla y queda en tus variables de usuario de Windows:

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\pupitre" | Out-Null
   Move-Item -Force "$HOME\Downloads\pupitre_mcp.py" "$HOME\pupitre"
   $c = Read-Host "Clave de Pupitre" -AsSecureString
   $env:PUPITRE_CLAVE = [Net.NetworkCredential]::new("", $c).Password
   [Environment]::SetEnvironmentVariable("PUPITRE_CLAVE", $env:PUPITRE_CLAVE, "User")
   $env:PUPITRE_URL = "http://pupitre.local:8088"
   uv run --script "$HOME\pupitre\pupitre_mcp.py" --comprobar
   ```

3. Cuando diga «Conectado», añádelo a Claude Code, ábrelo de nuevo y mira `/mcp`:

   ```powershell
   claude mcp add --scope user pupitre --env PUPITRE_URL=http://pupitre.local:8088 '--' uv run --script "$HOME\pupitre\pupitre_mcp.py"
   ```

   La clave no se copia en la configuración: el programa la lee de tus variables de Windows. En Claude de escritorio, lo mismo en `%APPDATA%\Claude\claude_desktop_config.json`:

   ```json
   { "mcpServers": { "pupitre": { "command": "uv", "args": ["run", "--script", "C:\\Users\\TU_USUARIO\\pupitre\\pupitre_mcp.py"],
                                  "env": { "PUPITRE_URL": "http://pupitre.local:8088" } } } }
   ```

Si el portal usa su propia autoridad, descarga `/raiz.crt` y pon su ruta en `PUPITRE_CA`. Por una dirección pública solo funciona con https.

**Qué hace sin preguntar y qué no.** Mirar, encender, manejar los escritorios propios y dejar borradores va directo. Preparar una clase, repartir una tarea, borrar, restaurar, forzar, parar a otras personas, volver a un punto o ejecutar órdenes en el escritorio de otra persona se queda en una petición: el portal calcula a quién afecta, sale arriba en cualquier sección y solo se hace si lo apruebas con tu sesión. Decir que sí en la conversación no basta. Se hace la lista que se te enseñó; lo que haya cambiado después no se toca. Las contraseñas nuevas salen solo en el portal. Quien usa un escritorio ve cuándo entra o mira el asistente, y cada orden y cada captura quedan en Actividad.

**Riesgos que quedan.**

- **Instrucciones escondidas.** Un alumno puede escribir en un archivo, un nombre o su pantalla un texto que intente mandar a la IA. Lo ajeno le llega marcado y recortado, pero ningún modelo es infalible: por eso lo grave pasa por ti. Lee la lista antes de permitir y no apruebes lo que no has pedido.
- **Permiso para trabajar en un escritorio.** Mientras dura, puede hacer cualquier cosa dentro, también como administración de ese equipo. Guarda antes un punto y retíralo al acabar.
- **Tus propios escritorios** no piden aprobación para ejecutar órdenes ni para pararlos.
- **Datos del alumnado.** Nombres, salidas y pantallas viajan al servicio de IA que uses. Pregunta al centro si puedes hacerlo, sobre todo con menores.
- **La clave.** Cualquier programa de tu cuenta de Windows puede leerla, incluida la IA si le dejas usar la terminal. No uses una de tipo «Todo»: esa sí puede borrar sin pedir nada. Si dudas, anúlala en «API».
- **Navegador.** Si le dejas manejar el navegador donde tienes abierta tu sesión, podría aprobar sus propias peticiones.
- **Sin cifrar.** Con `http://` la clave viaja legible por la red del centro. Activa HTTPS si la red no es de confianza.

Es un programa aparte, y no una dirección MCP dentro del portal, porque así no hay que abrir el portal a internet ni montar un servidor de autorización OAuth, que es lo que pide el protocolo para conectarse por HTTP.

## Prácticas

1. **Escríbela.** Enunciado, plantilla y criterios con puntos. Se comprueba un archivo, un paquete, un servicio, un puerto, una página web, un usuario, un grupo, unos permisos o el resultado de una orden. «Empezar con un ejemplo» trae una completa que no necesita internet.
2. **Pruébala dos veces** en un escritorio tuyo. Recién creado no debe cumplirse nada; resuelta, todo. Pupitre avisa de lo que regala puntos.
3. **Repártela** en escritorios nuevos o en un despliegue que ya tengas. El alumnado ve el enunciado al lado de su escritorio y, si quieres, los criterios y un botón «Comprobar».
4. **Corrige a toda la clase.** Los escritorios parados se inician por turnos, si lo pides, y se vuelven a parar. «?» significa que no se ha podido comprobar: no es un cero.
5. **Aprueba las notas una a una** y publícalas. Hasta entonces nadie las ve.

Durante la clase, «Atascados en este paso» ordena a la gente por el tiempo que lleva en el mismo criterio, según lo que ya han dicho las comprobaciones: no comprueba nada por su cuenta, no puntúa y el alumnado no lo ve. Aparte salen quienes no se han comprobado y quienes no tienen el escritorio en marcha.

**No es infalible.** Quien usa el escritorio es administrador en él. Puede hacer que una comprobación conteste lo que quiera y leer las órdenes mientras se ejecutan. Mira la prueba de cada criterio y no la uses como única nota de un examen. Solo funciona en Linux.

Las prácticas se exportan a un archivo JSON con las órdenes dentro: no lo compartas con el alumnado. Al importar una, hay que leer sus órdenes antes de repartirla.

Un programa externo, con una clave de API de docente, puede leer los tipos (`GET /api/practicas/tipos`) y proponer criterios (`POST /api/practicas/{id}/propuestas`) o un comentario y una nota (`POST /api/repartos/{id}/propuestas`). Aceptar, aprobar y publicar solo se hace desde el portal.

## Taller de averías

En «Averías», cada persona estropea un escritorio suyo con Linux, busca el fallo, lo arregla y pulsa «Comprobar». De momento hay una: un servicio que no se inicia. Solo está en el portal en Rust.

- **La avería es siempre la misma.** «Empezar de nuevo» quita lo anterior y la vuelve a poner desde cero. Si ya hay archivos ajenos donde va, no toca nada.
- **La nota es una propuesta.** Se enseña y se olvida: no se guarda, no llega al docente y no hay clasificación. Tampoco se graba lo que se escribe. En Actividad solo queda que se ha puesto o quitado.
- **Qué quita.** Sus archivos, su servicio y lo que use el puerto 8085. El registro del sistema conserva sus líneas y lo que se cambie en otro sitio solo se deshace con «Restaurar».
- **No es infalible,** igual que las prácticas: quien usa el escritorio es administrador en él. No sirve de examen.

Las averías están en `rust/src/bin/pupitre/solo/taller.rs`.

## Moodle

Hace falta que el portal vaya cifrado (arriba, en «Acceso»): los navegadores no abren bien Pupitre desde Moodle sin HTTPS, y por ahí pasan sesiones y notas. Con autoridad propia, los equipos tienen que confiar en ella. Sin cifrar solo se admite `localhost`, para probar.

1. En «Acceso», «Moodle», pulsa «Conectar». La pantalla da cada dato con su botón de copiar y dice en qué casilla de Moodle va. Lo hace una vez quien administra los dos sitios.
2. En su curso, cada docente añade una actividad «Pupitre» y pulsa «Seleccionar contenido»: una plantilla, un despliegue, una práctica o una entrega de máquina.
3. Al abrirla, cada persona entra con su cuenta y recibe su escritorio. La primera vez se crea la cuenta o se une la que ya tenía, con su contraseña. Nunca se une por el correo.
4. En «Moodle» o en «Prácticas», el docente pone la nota. Solo sale hacia Moodle al publicarla.

Las cuentas que llegan de Moodle son de alumnado o docentes de la categoría elegida, nunca de gestión ni de administración. Si Pupitre no llega a Moodle, se puede pegar su clave pública y entrar igual, pero no enviar notas. Quien deja el curso pierde el grupo cuando se revisa la lista.

El plugin de Moodle para entregar la máquina en una tarea se conecta aparte: menú de la conexión, «Plugin de entregas».

## Ayuda

Cada página es un archivo de texto en `ayuda/<idioma>/<página>.txt`. Se lee al arrancar el portal.

```
titulo: Entrar y abrir mi escritorio
para: alumno
orden: 1
pantallas: inicio
palabras: no puedo entrar; no me deja; contraseña
consigue: Tener delante tu ordenador de clase.

1. En {inicio}, pulsa [Abrir] o [Más opciones|menu].

Si falla
- No arranca: mira @lento.
```

- `para` es el tipo de cuenta que la ve, y los que pueden más. Con otros detrás (`docente admin`), a esos también les sale entre las suyas. `pantallas` son las secciones cuyo «?» la abre. `palabras` son las que diría la gente al buscar, separadas por punto y coma.
- `[Botón]` nombra algo de la pantalla tal como está escrito. Si solo se ve un dibujo, se añade su nombre en `web/dibujos.js`: `[Mirar|ojo]`. `{sección}` y `@página` son enlaces. Una orden va entre comillas invertidas.
- **Al cambiar el nombre de un botón o de una sección**, `pruebas/test_manual.py` falla y dice qué página lo nombra.
- **Para traducir**, copia `ayuda/es` a `ayuda/ca`, por ejemplo. Lo que falte sale en español. Las etiquetas entre corchetes se dejan como estén en la interfaz.

## Pruebas

```sh
cd ~/vdi/portal
~/vdi/venv/bin/python -m unittest pruebas/test_*.py            # motor simulado, unos 3 minutos
~/vdi/venv/bin/python pruebas/real_motor.py             # tres máquinas reales y aislamiento
~/vdi/venv/bin/python pruebas/real_almacenaje.py        # papelera, puntos, copias y caídas a mitad
PUERTO=8142 ~/vdi/venv/bin/python pruebas/real_entregas.py   # máquinas entregadas, plazos y caídas a mitad
~/vdi/venv/bin/python pruebas/real_reinicio.py          # reiniciar el portal no corta los escritorios
```

Las demás van contra una instancia aparte, que se crea y se quita con el mismo nombre:

```sh
bash pruebas/instancia.sh nueva prueba 8089
INSTANCIA=prueba PUERTO=8089 ~/vdi/venv-pruebas/bin/python pruebas/real_navegador.py
bash pruebas/instancia.sh quitar prueba
```

| Prueba | Qué comprueba |
|---|---|
| `real_menu` | Todas las secciones en ordenador y móvil, claro y oscuro |
| `real_manual` | Sigue la ayuda paso a paso con los tres tipos de cuenta y comprueba que cada botón que nombra está en la pantalla. Su instancia, en la cabecera |
| `real_navegador`, `real_personas` | Uso diario, cuentas, grupos y cuotas |
| `real_cuentas` | Sesiones, normas de contraseña, cuotas, correo obligatorio, mudanzas y salida SAML, con proveedores y correo simulados |
| `real_acceso`, `real_https` | Directorios, claves, avisos y cifrado |
| `real_almacenaje_web` | Papelera, puntos y copias desde el navegador |
| `real_equipos`, `real_equipos_web` | Medios, equipos y apagado automático. Necesitan `ISO=`, que se crea con `python3 pruebas/iso_minima.py <carpeta>` |
| `real_clase`, `real_recursos` | Aula, despliegues, tareas, redes, reservas y límites |
| `real_practicas` | Una práctica entera: probarla, repartirla, corregir a dos personas y publicar. Con `RAM=3072 PAPELERA=no` |
| `real_taller` | La avería en una máquina de verdad, contra el portal en Rust: siempre igual, arreglos a medias, arreglada, reinicio del equipo y limpieza sin restos. Con `VDI_PRUEBA_PORTAL` y `RAM=4096 PAPELERA=no` |
| `real_entregas_web` | Pedir, entregar, abrir y devolver una máquina |
| `real_lti` | Moodle de pruebas en el mismo equipo: conectar, enlazar, entrar, notas y entregas del plugin. Su instancia, en la cabecera |
| `real_moodle_plugin` | «Pupitre Aula» con un Pupitre de verdad: el docente pide una máquina, el alumno la entrega, el docente abre la copia y la nota le llega. Necesita el Moodle de pruebas de `moodle/`; su entorno, en la cabecera |
| `real_examen` | Examen con dos alumnos: red, portapapeles, tiempo extra, reinicio del portal a mitad y punto final |
| `real_examen_video` | Grabación con dos alumnos: aviso, cortes, reinicio, reproductor, permisos y borrado |
| `real_visores` | Sonido, SPICE, RDP y enlaces |
| `real_actualizar` | Actualizar, versiones rotas que vuelven solas, corte a la mitad y volver a mano, con un escritorio en marcha. Crea su propia carpeta y su servicio |
| `real_servidor` | Avisos por correo, comprobación diaria con una máquina y con un fallo provocado, y copias en una carpeta que se desconecta. Con `RAM=2048 PAPELERA=no` |
| `real_windows_rdp` | Escritorio remoto en el navegador contra un Windows de verdad |
| `real_caida` | Un escritorio marcado como servidor vuelve solo tras caerse |
| `real_libvirt` | El portal no se queda mudo si libvirt deja de contestar |
| `real_tandas` | Arranque por tandas con seis escritorios, matando el portal a mitad. Con `VDI_PRUEBA_PORTAL` |
| `real_entradas` | SSH, scp, túneles y cortes; la web de un escritorio y los ataques de una web hostil en un navegador; Escritorio remoto en el navegador. Su instancia, en la cabecera |
| `real_asistente` | El servidor MCP con un cliente sin modelo: clase, órdenes, pantalla, puntos, tarea y lo que no se permite. Su entorno, en la cabecera |

`pruebas/real_cuentas.py`, `pruebas/real_acceso.py` y `pruebas/real_https.py` llevan al principio cómo crear su instancia.

Las de navegador necesitan Playwright en `~/vdi/venv-pruebas`; ese entorno se borra al acabar.

## De terceros

noVNC 1.7.0 (MPL-2.0) e IronRDP para la web 0.9.0 (MIT o Apache-2.0, de Devolutions): los baja `instalar.sh` a `web/novnc` y `web/ironrdp`, comprueba su suma y no se guardan en este repositorio. asyncssh 2.25.0 (EPL-2.0 o GPL-2.0-or-later), desde PyPI. El portapapeles y los pases de un solo uso del escritorio remoto en el navegador (`web/rdp.js`, `vdi/rdp_web.py`) adaptan código del autor, de su proyecto VortexVDI. Montserrat (OFL 1.1). Sus licencias están junto a los archivos. El arranque UEFI usa el OVMF de Ubuntu (edk2, BSD-2-Clause-Patent; licencia en `/usr/share/doc/ovmf-generic/copyright`), al que `vdi/firmware.py` cambia solo el logotipo en el propio servidor. El código de la interfaz está escrito desde cero.
