# Pupitre con varios servidores

Un servidor (el **principal**) tiene la web y la base de datos. Los demás (**nodos**) solo cargan máquinas virtuales. El alumnado entra siempre por el principal y no sabe dónde está su escritorio.

## Qué daba por hecho que todo estaba en una máquina

- **Motor** (`solo/central.rs`, `solo/faenas.rs`, `motor/`): una sola conexión a libvirt. Una sola foto de lo que está en marcha y de los discos.
- **Discos**: rutas fijas en `/var/lib/libvirt/images/vdi` (`xml/ficha.rs`), medidos y copiados por el mismo libvirt.
- **Red**: la red `vdi` y el conmutador de prácticas, que habla con QEMU por 127.0.0.1 (`solo/enchufes.rs`).
- **Consola web**: `virDomainOpenGraphicsFD`, que solo funciona en la propia máquina (`motor/libvirt.rs`). La pantalla no escucha en ninguna red.
- **Agente del invitado y miniaturas**: por el libvirt local (`solo/puente.rs`, `solo/miniaturas.rs`).
- **Entradas web, RDP y SSH**: un `hostfwd` de QEMU en 127.0.0.1 (`motor/pasos.rs`).
- **Copias de seguridad, puntos, plantillas y entregas**: leen y escriben los discos con el motor del principal.
- **Memoria y espacio**: `/proc/meminfo` y `VDI_RAM_MAX` del principal, y la suma de todos los escritorios en marcha (`solo/encendido.rs`).

## Diseño

### Conexión: SSH y una orden fija en el nodo

El principal llama a cada nodo con `ssh`, por la dirección que se escribe al darlo de alta (la de la red entre servidores, si la hay). En el nodo, la única orden que admite esa clave es `pupitre nodo` (`command=` en `authorized_keys`, con `restrict`). Cifrado e identificación de los dos lados son los de SSH: el nodo solo admite la clave del principal y el principal solo admite la clave del nodo que administración confirmó. No se inventa nada y no se abre ningún puerto nuevo.

No se usa libvirt remoto (por TLS o SSH) porque la consola no funciona así: el descriptor de la pantalla no viaja por la red, y haría falta un segundo canal igualmente. Con una orden en el nodo, allí se usa el mismo código de motor que ya usa el principal con su libvirt local.

Cada orden es un proceso `ssh` con un tope de tiempo. Si no contesta, se corta. Cada nodo tiene su propio hilo, así que uno lento no frena al portal ni a los demás, y nunca se habla con un nodo con el estado del portal cogido.

### Identidad

Dos cosas se guardan al confirmar un nodo: la clave SSH del servidor y un identificador que el nodo genera una vez. Si cambia cualquiera (reinstalado o suplantado), el nodo no se usa hasta que administración lo confirme de nuevo. Sus copias de plantillas se dan por perdidas.

### Quién manda

La base del principal dice qué escritorios hay, en qué nodo está cada uno y qué se quiere de él (su estado). El hilo de cada nodo lee lo que hay de verdad allí y va cerrando la diferencia. Nada se apunta solo en memoria, así que reiniciar el portal no deja nada a medias.

- Un escritorio es de un nodo para siempre. Solo ese nodo puede encenderlo.
- Nodo sin conexión: sus escritorios se ven como «servidor sin conexión». No se dan por apagados ni borrados, no se limpia nada y no se admiten órdenes.
- Al volver, lo que esté en marcha allí se da por encendido. No se apaga.

### Discos y plantillas

Discos locales en cada nodo. La plantilla se copia la primera vez que hace falta, una sola vez, con su largo y su huella SHA-256 comprobados al recibirla. No se usa hasta que queda apuntada como completa; si un apagón deja medio disco, se vuelve a copiar.

El nodo apunta en `~/.pupitre-nodo/mios` los discos que ha puesto el principal, y solo esos sustituye o borra. Si en ese equipo hay otro Pupitre con un disco del mismo nombre y distinto contenido, no se toca y el escritorio queda con el motivo. Aun así, **no montes un nodo en un equipo que ya tiene un portal**: comparten red, almacén y memoria, y el otro portal no sabe nada de lo del nodo.

Los discos los escribe libvirt: la cuenta del nodo solo necesita estar en el grupo `libvirt`, sin permisos sobre la carpeta del almacén.

### Restaurar

El portal deja el escritorio en «restaurando» y el hilo de su nodo lo cumple: lo para, comprueba que la plantilla está allí y pide `rehacer`, que hace un disco **nuevo** con el nombre siguiente. Solo cuando el nodo contesta que está hecho, la base pasa a usarlo y el de antes queda apuntado para borrarlo. Cortado a media orden (nodo, red o portal), se repite con el mismo nombre: si quedó un disco a medias, se rehace, porque nadie lo usa todavía. Si el nodo dice que no puede, el escritorio queda apagado como estaba, con el aviso. Como en el principal, si en su categoría se guarda lo eliminado y el escritorio se había usado, el disco de antes queda como punto de recuperación.

### Puntos de recuperación

Los discos de los puntos están en el nodo, junto al del escritorio. Guardar y volver quedan apuntados en la base (`nodo_trabajos`) con el escritorio en «copiando»: su hilo lo apaga a las buenas (y a la fuerza si no hace caso), y pide `copiar` en segundo plano, así que los demás escritorios del nodo siguen atendidos. El punto no existe, ni el disco cambia, hasta que el nodo contesta que la copia está entera. Borrar un punto, que caduque o eliminar el escritorio deja su disco apuntado para borrarlo allí (un disparador de la base, `nodo_puntos_suelta`). Los puntos automáticos también se guardan, de uno en uno por nodo.

### Suspender y seguir

La memoria se guarda en el almacén del nodo. El escritorio queda en «suspendiendo» y su hilo pide `suspender`; solo cuando el nodo contesta que el archivo está entero pasa a «suspendido», con el sello del disco. Repetida (se cortó la respuesta), el nodo ve la máquina ya parada y la memoria entera, y no guarda nada otra vez. Al iniciarlo se pide `reanudar` con la definición; si no se puede, sigue suspendido. Descartar, eliminar o haberlo recuperado deja el archivo apuntado para borrarlo allí (disparador `nodo_memoria_suelta`). El sitio se mira en el disco del nodo.

### SSH y webs

El alumnado entra como siempre, por el principal. Para un escritorio de un nodo, el principal pide la orden `entrada <escritorio>` y habla con el SSH de Pupitre del escritorio por esa misma conexión, sin abrir ningún puerto suyo; las webs viajan por dentro de ese SSH. El nodo solo enlaza con ese SSH (quien llama no elige ni dirección ni puerto) y solo si los discos con los que está en marcha la máquina los puso este principal. Abre el puerto en su 127.0.0.1 lo justo hasta que el SSH saluda. Si el nodo no contesta, su programa es anterior o la máquina no es suya, se niega: nunca se busca en el principal.

### Copias de seguridad

La copia del centro trae también los discos de los nodos: el de cada escritorio y los de sus puntos, por la misma conexión SSH (`ficha`, `leer`), con las mismas comprobaciones que los del principal y cifrados si la copia lo está. De uno en marcha, el nodo hace antes una foto suelta (`foto`) que se borra al acabar; queda apuntada para borrarse desde antes de existir. Uno parado que no ha cambiado no se vuelve a traer. La memoria guardada de un suspendido no va en la copia.

Si un nodo no contesta, se corta o tiene un programa anterior, la copia sigue con lo demás y esos discos quedan en la lista de lo que falta, con el motivo: no cuenta como completa, no quita copias anteriores y «última copia» de esos escritorios sigue siendo la de antes.

Al restaurar en un portal limpio los nodos quedan sin confirmar, así que un escritorio de un nodo cuyos discos venían todos en la copia **pasa al principal**, apagado, con sus puntos. No se borra nada en el nodo. Si falta alguno de sus discos, sigue apuntado en su nodo y vuelve a funcionar cuando se confirme. Recuperar un solo escritorio desde una copia no se puede si ahora está en un nodo.

Un nodo con un programa anterior no anuncia la orden (`puede` en su estado) y se niega antes de tocar nada.

### Reparto y cuentas

Al crear un escritorio se elige el servidor con más memoria libre de la asignada, entre los que contestan y no están en mantenimiento. Administración puede elegirlo. La memoria se cuenta por servidor, tanto al repartir como al encender. Las cuotas por persona, grupo y categoría siguen siendo de todo Pupitre.

## Primera versión: qué no vale en un nodo

Se rechaza con un mensaje, o el escritorio se crea en el principal:

- Redes de prácticas. Todos los escritorios con red de prácticas van al principal, así que cada red vive entera en un servidor.
- Arranque UEFI, TPM, segundo disco, unidades ISO, instalar desde cero y aceleración 3D.
- Ampliar disco y liberar espacio. En «Editar» no se ofrecen CD, disquetes, segundo disco ni desde dónde arranca, y el alumnado no ve «Entregar» con esos escritorios.
- Crear una plantilla desde un escritorio, entregar la máquina y los exámenes con la red cortada.
- El escritorio remoto (RDP), «Hora punta» y los programas de escritorio (SPICE).
- Un escritorio de un nodo no entra en un examen, y la reserva de memoria del servidor solo cuenta el principal.
- La clave SSH del principal (`datos/nodos`) no va en las copias: tras restaurar hay que confirmar los nodos otra vez. Si la copia se restaura en otro equipo (o se ha perdido esa carpeta), la clave es nueva: hay que ponerla en el `authorized_keys` de cada nodo antes de confirmar.
- Cambiar de servidor un escritorio.

Volver a la versión anterior (`pupitre volver`) con escritorios en otros servidores: si la anterior no tiene nodos, no deja. Si los tiene pero no sabe restaurar, guardar puntos ni suspender en ellos, pide que no quede nada a medias ni suspendido allí, y avisa de que esos puntos no se pueden usar desde ella. Nada de lo que hace manda borrar discos en un nodo.

## Montarlo con dos equipos

El **principal** es el portal de siempre (un PC). El **nodo** (por ejemplo, un portátil) necesita Linux con KVM y libvirt, un servidor SSH y el programa `pupitre`; no necesita portal, base ni web. Probado con dos servidores virtuales en un mismo PC y, con contenedores, en dos equipos físicos.

1. En los dos, la misma versión de Pupitre. En el principal, además, el cliente SSH (`ssh` y `ssh-keygen`).
2. En el nodo: instala lo mismo que pide un portal para virtualizar (libvirt, QEMU) y `openssh-server`, crea un usuario para Pupitre en el grupo `libvirt`, copia el programa (por ejemplo a `/usr/local/bin/pupitre`) y, con ese usuario, ejecuta `pupitre nodo preparar`. Crea la red y el almacén de discos.
3. Si hay un cable o una red aparte entre los dos, ponles ahí direcciones fijas y usa la del nodo al darlo de alta.
4. En el portal: «Servidor», «Otros servidores», «Añadir servidor», con `usuario@dirección`. Al añadir el primero aparece la clave pública del portal en «Cómo preparar un servidor».
5. En el nodo, añade a `~/.ssh/authorized_keys` de ese usuario una línea: `restrict,command="/usr/local/bin/pupitre nodo" ` seguida de la clave.
6. En el portal saldrá «Falta confirmarlo» con una huella. Compárala en el nodo con `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` y confirma.
7. Crea un escritorio eligiendo ese servidor. La primera vez copia la plantilla (se ve el progreso).
8. Prueba automática: `pruebas/real_segundo_nodo.py`, con las variables que explica al principio. Con máquinas desechables, `LIMPIA_EN=nombre pruebas/montar_segundo_nodo.sh …` hace además que cada copia se restaure en otra máquina recién creada. SSH y webs de un escritorio del nodo: `pruebas/real_segundo_nodo_entradas.py`.

El mismo equipo del principal no se puede dar de alta como nodo: se reconoce y no se usa.

Para quitarlo: elimina sus escritorios (y vacía la papelera), «Quitar», y borra la línea de `authorized_keys`.

## En contenedores

`compose.nodo.yaml` es un nodo: el `motor` de siempre y `nodo` (SSH sin root ni capacidades, solo la clave del portal). La clave de máquina y la identidad quedan en su carpeta de datos, así que recrearlo no lo cambia. En otro equipo se añade `compose.nodo.fuera.yaml`; en la misma máquina que el portal, ver [probar-nodos-docker](probar-nodos-docker.md). El nodo reconoce que comparte equipo con el portal, pero no libvirt, y por eso se admite.

## Windows en un nodo: qué falta

No está hecho ni empezado. Depende de dar por buenos restaurar, los puntos, suspender y las copias con dos servidores de verdad, y le faltan estas piezas:

- **Firmware UEFI**. `motor/taller.rs` (`preparar`, `variables`, `firmware`) lee la base del portal para hacer las variables de cada escritorio y el OVMF con logotipo; el nodo no tiene base. Falta una orden del nodo que haga las variables a partir de las de la plantilla, y que la plantilla lleve allí las suyas (`plantillas.nvram`: se copian al nodo como su disco, con `recibir`, que hoy solo admite discos).
- **Definición de la máquina**. `solo/nodos/hilo.rs` hace el XML con las rutas del principal; las de `ovmf()` (`xml/ficha.rs`) y el nombre del firmware con logotipo tienen que ser las que tenga el nodo, que ha de poder decirlas en `estado`.
- **TPM**. El estado de `swtpm` vive en libvirt, junto a la máquina del nodo. Falta `olvidar_tpm` como orden del nodo al rehacer variables, restaurar o volver a un punto. Hoy tampoco se guarda memoria con TPM.
- **Variables en puntos, restaurar y copias**. Los puntos de un nodo copian solo el disco; con UEFI hay que decidir las variables igual que en el principal, borrar las viejas al restaurar y meterlas (o no) en la copia de seguridad.
- **Unidad de controladores**. El CD (`windows_cd`) es un medio del principal; el nodo no tiene medios. Falta enviarlo una vez, como una plantilla, y dejar `escritorio_medios` para ese caso.
- **Preparación y «listo»**. `windows` `probando`/`preparado` y `listo_windows` van por el agente del invitado; el hilo del nodo no lo sigue.
- **Permitirlo**. Quitar la negativa al crear (`solo/nodos.rs`, `NO_EN_NODO` y el reparto) cuando el nodo anuncie la orden nueva en `puede`.

## Sin probar

Tres servidores hasta el final, caídas en dos equipos físicos y restaurar entera una copia de seguridad con escritorios en nodos.

## Queda para después

El conmutador de prácticas en cada nodo, mudar escritorios, recuperar una copia suelta a un nodo, y un reparto que mire el procesador y no solo la memoria y el sitio.
