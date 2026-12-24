# Pasar Pupitre a Rust

**¿Puede un centro pasar ya a Rust? No.** A 24 de diciembre de 2026, sigue con la versión de Python. El servidor está casi todo escrito en Rust, pero solo una parte se ha probado con máquinas de verdad, no tiene instalador y se niega a abrir los datos de un centro. No lo fuerces.

- [Qué falta](#qué-falta-para-poder-pasar)
- [Qué cambia para el centro](#qué-cambia-para-el-centro)
- [Cómo se hará el cambio](#cómo-se-hará-el-cambio)
- [Cómo se vuelve a Python](#cómo-se-vuelve-a-python)
- [Pruebas reales pendientes](#pruebas-reales-pendientes)
- [Plan y decisiones](#plan-y-decisiones)

## Qué falta para poder pasar

El detalle técnico está en [rust/ESTADO.md](../rust/ESTADO.md). El programa tiene dos modos:

- **`delante`**, el de fábrica. Rust recibe las peticiones y Python sigue haciendo el trabajo y escribiendo los datos. Solo se usa en pruebas.
- **`solo`**. Rust trabaja sin Python. Es el que sustituirá al portal actual, y a él se refiere todo lo que sigue.

### Lo que impide arrancarlo en un centro

| Qué pasa hoy | Qué hay que hacer antes |
|---|---|
| Solo escucha en el propio servidor (`127.0.0.1` o `::1`). Con la dirección del centro en `VDI_ESCUCHA`, no arranca. | Permitir la dirección del centro cuando las pruebas reales estén pasadas. |
| Solo abre bases con una marca de pruebas. **Nunca pongas esa marca en datos reales.** | Quitar ese requisito en una versión preparada para centros. |
| Si no se indica `PUPITRE_LIBVIRT`, usa un motor simulado y no avisa. Con datos reales, apuntaría escritorios iniciados, parados o borrados sin tocar las máquinas. | Que no pueda arrancar así con datos de un centro. |
| No hay instalador ni servicio. `instalar.sh`, `actualizar.sh` y `vdi-portal.service` arrancan Python. | Un paquete y un servicio. El actualizador ya está escrito en Rust, pero no se usa ni se ha probado en un servidor. |

### Las funciones que faltan

Rust reconoce las 346 rutas del portal. Que una ruta se reconozca no significa que haga todo lo que hace en Python: los fallos encontrados el 24 de diciembre estaban en funciones ya escritas y solo se vieron con máquinas de verdad.

**Probado con KVM real:** caída y vuelta de un servidor, base del motor, entregas, prácticas, examen con corte de red, grabación, y repartir y restaurar una clase. El resultado está en [rust/ESTADO.md](../rust/ESTADO.md).

**Sin probar con KVM real:** todo lo demás de [esta lista](#pruebas-reales-pendientes). Lo más delicado: copias de seguridad, consolas, SSH y Escritorio remoto, redes de prácticas, Windows, Moodle y muchos escritorios a la vez.

## Qué cambia para el centro

Esto es lo previsto para cuando esté listo. No está comprobado en un servidor real.

| Qué | Con Python | Con Rust |
|---|---|---|
| Dirección, cuentas y contraseñas | Las de siempre | Las mismas. La web no cambia. |
| Escritorios | Los mueve libvirt | Los mismos, en el mismo almacén. Ni ocupan menos memoria ni arrancan antes. |
| Datos | `~/vdi/datos` | La misma carpeta, con el mismo número de esquema (5). Rust no crea ni migra la base. |
| Instalación | Python y sus bibliotecas | Dos programas, `pupitre` y `conmutador`, más las carpetas `web` y `ayuda`. También necesita libvirt. |
| Entrar con SAML | Admite firmas más antiguas | Rechaza SHA-1, claves RSA de menos de 2048 bits y respuestas cifradas. Habla antes con quien lleve la web de acceso del centro. |
| Autoridad HTTPS propia dañada | Crea otra, y los equipos dejan de confiar | No arranca y explica cómo recuperarla. |
| ZIP que se reparten en tareas | Más formatos | No abre los comprimidos con bzip2, LZMA o Zstandard. |

## Cómo se hará el cambio

**Esto es el plan, todavía no son instrucciones para hoy.** Se hará cuando no quede nada del apartado anterior y las pruebas reales estén pasadas. Los pasos con órdenes son para la instalación normal en `~/vdi`. Ensáyalos primero en un servidor desechable.

### 1. Antes

1. Elige un rato sin clases, exámenes, entregas ni tareas a medias.
2. En «Copias de seguridad», haz una copia en otro equipo y pulsa «Comprobar que está bien». Lleva los discos, pero no las grabaciones de examen ni el TPM. Con un Windows con BitLocker, ten a mano su clave.
3. Mira si algún escritorio aparece como no copiado.
4. Para todos los escritorios. En el primer cambio no se da por hecho que Rust reconozca los que están en marcha: falta probarlo.
5. Apunta cuántas cuentas, escritorios, plantillas y puntos hay. Guarda la configuración completa, con los cambios hechos a mano: `systemctl --user cat vdi-portal`.

### 2. Parar Python y guardar los datos

`disable` evita que Python vuelva solo si se reinicia el servidor. Comprueba con `du -sh ~/vdi/datos` y `df -h ~/vdi` que cabe otra copia.

```bash
systemctl --user disable --now vdi-portal
systemctl --user is-active vdi-portal       # tiene que decir «inactive»
mkdir -m 700 ~/vdi/antes-de-rust &&
  cp -a ~/vdi/datos ~/vdi/portal.conf ~/vdi/antes-de-rust/ &&
  systemctl --user cat vdi-portal > ~/vdi/antes-de-rust/servicio.txt &&
  echo "Copia hecha"
```

Si no sale «Copia hecha», no sigas. Si la carpeta ya existía, es la copia de otro intento: guárdala con otro nombre.

Copia la carpeta entera, no solo `portal.db`. Dentro están también las contraseñas de los proveedores, la autoridad HTTPS, la clave SSH del portal, los archivos de las tareas y las grabaciones. Es tan privada como los datos. **No contiene los discos de los escritorios**: esos solo están en la copia de seguridad.

No borres `~/vdi/portal`, `~/vdi/venv` ni `~/vdi/versiones`. Hacen falta para volver.

### 3. Arrancar Rust

Nunca pueden trabajar los dos portales con los mismos datos. Los dos usan el cerrojo `.en-uso`, y el segundo sale con un error. Si aparece ese aviso, no borres el archivo: busca qué portal sigue en marcha y páralo.

| Variable | Valor |
|---|---|
| `VDI_DATOS` | `~/vdi/datos`, con la ruta completa. Es la misma carpeta que usaba Python. |
| `PUPITRE_MODO` | `solo`. |
| `PUPITRE_LIBVIRT` | `qemu:///system`. Si falta, el motor es simulado. |
| `PUPITRE_WEB` | La carpeta `web` de la versión instalada, con noVNC e IronRDP dentro. La carpeta `ayuda` tiene que estar a su lado, o el portal no arranca. |
| Las de `~/vdi/portal.conf` | Las mismas: `VDI_ESCUCHA`, `VDI_PUERTO`, los puertos de SPICE, RDP, SSH y webs, y `VDI_RAM_MAX`. |
| Las de HTTPS | Las mismas: `VDI_TLS`, `VDI_NOMBRES`, `VDI_CERT`, `VDI_CLAVE_CERT`, `VDI_PUERTO_HTTP` y `VDI_HSTS`. No cambies `VDI_NOMBRES` ese día: puede crear otra autoridad. |
| Las que hayas añadido tú | Las mismas, si las tenías: `VDI_PREFIJO`, `VDI_FILTRO`, `VDI_RED`, `VDI_COPIAS`, `VDI_GRAFICA`, `VDI_ATAR_IP` y `VDI_WEB_NOMBRE`. `VDI_PROXY` no se lee. |

El programa `conmutador` va en la misma carpeta que `pupitre`. Sin él no hay redes de prácticas. La orden de arranque y el nombre del servicio se escribirán aquí cuando existan.

### 4. Comprobar

Hazlo antes de avisar a nadie, y en este orden:

1. El portal contesta en la dirección de siempre, con el mismo certificado.
2. Entra una cuenta de cada tipo. También una externa, si las usáis.
3. Coinciden las cuentas, los escritorios, las plantillas y los puntos que apuntaste.
4. Un alumno no ve los escritorios de otro.
5. Un escritorio de prueba nuevo se crea, se inicia, se abre y se para. En el servidor, `virsh -c qemu:///system list --all` dice lo mismo que el portal.
6. Un escritorio que ya existía se inicia y conserva sus archivos.
7. Dos escritorios no se ven entre ellos ni llegan a la red del centro. En una red de prácticas, sí se ven.
8. Se hace una copia de seguridad nueva, sin escritorios saltados, y «Comprobar que está bien» no encuentra fallos.
9. Funciona lo que uséis en clase: tareas, prácticas, exámenes, Moodle, SSH o Windows.
10. Al reiniciar el portal, los escritorios en marcha siguen en marcha.

## Cómo se vuelve a Python

### Señales que obligan a volver

- El portal no arranca, se cierra solo o deja de contestar.
- Faltan cuentas, escritorios, plantillas o puntos.
- Alguien ve o maneja algo que no es suyo.
- El portal y `virsh` no dicen lo mismo, o un escritorio se para o se restaura sin que nadie lo pida.
- Un escritorio no encuentra su disco o ha perdido archivos.
- Falla el aislamiento entre escritorios o con la red del centro.
- No se puede hacer una copia de seguridad.
- Falla algo que necesitáis en la siguiente clase.

Si faltan datos o hay discos dañados, para el portal y no crees, restaures ni borres nada más.

### Caso A: volver con los datos de ahora

Es lo normal si los datos están bien. Los dos programas usan el mismo esquema y Python puede abrir la base que deja Rust.

1. Para los escritorios y espera a que no quede ninguna copia ni borrado a medias.
2. Para el portal en Rust y desactiva su servicio. Comprueba que está parado.
3. Arranca Python:

```bash
systemctl --user enable --now vdi-portal
systemctl --user is-active vdi-portal       # tiene que decir «active»
```

4. Repite las comprobaciones de arriba.

### Caso B: volver a los datos de antes

Solo si los datos de ahora no sirven. **Lee antes la tabla de lo que se pierde.** Con los escritorios y los dos portales parados:

```bash
mv -T ~/vdi/datos ~/vdi/datos-de-rust &&
  cp -a ~/vdi/antes-de-rust/datos ~/vdi/datos &&
  systemctl --user enable --now vdi-portal
```

No borres `datos-de-rust`: puede hacer falta para rescatar algo.

Si un escritorio dice que falta su disco, hay que recuperarlo de la copia de seguridad. Si faltan muchos, la salida es rehacer el portal entero desde la copia, en una instalación sin cuentas, como explica [LEEME.md](../LEEME.md#en-el-servidor).

`actualizar.sh --volver` no sirve para ninguno de los dos casos. Solo cambia entre versiones de Python.

### Qué se pierde

| | Caso A: datos de ahora | Caso B: datos de antes |
|---|---|---|
| Cuentas, contraseñas, grupos y ajustes | Nada. | Todo lo cambiado desde el paso a Rust. |
| Tareas, entregas, mensajes, reservas y actividad | Nada. | Todo lo hecho desde entonces. |
| Archivos dentro de los escritorios que ya había | Nada. | Nada, si el escritorio no se ha restaurado, borrado ni devuelto a un punto después. |
| Escritorios restaurados o borrados con Rust | Quedan como estén ahora. | El portal puede buscar un disco que ya no existe. Se recupera de la copia de seguridad, con lo que hubiera ese día. |
| Escritorios creados con Rust | Se conservan. | Desaparecen del portal. Sus discos siguen en el almacén y ocupan sitio. No los borres sin mirar qué contienen. |
| Conexiones abiertas | Se cortan. Lo que no se haya guardado en un programa abierto se pierde al parar el escritorio. | Lo mismo. |
| HTTPS con autoridad propia | Nada. | Si Rust creó otra autoridad, vuelve la anterior y los equipos que instalaron la nueva tienen que recuperar la de antes. |

El caso A es lo que se espera por cómo están hechos los dos programas. **Falta probarlo en un servidor real, de ida y de vuelta.** Hasta entonces no se puede prometer que no se pierda nada.

## Pruebas reales pendientes

**Casi todas están pendientes para Rust.** Hechas el 24 de diciembre: `real_caida.py`, `real_base_motor.py`, `real_entregas.py`, `real_practicas.py`, `real_examen.py`, `real_examen_video.py` y `real_reparto.py`. Que pasen con Python no cuenta: sin `VDI_PRUEBA_PORTAL`, estas órdenes arrancan el portal de Python o usan directamente su motor. Antes hay que:

1. Hecho: con `VDI_PRUEBA_PORTAL=$PWD/rust/target/debug/pupitre`, `instancia.sh` y las pruebas que arrancan su propio portal usan el de Rust con libvirt ([lanzador](../pruebas/portal.sh)). Falta `real_actualizar.py`.
2. Hecho: ese programa, que tiene que ser de depuración, no guarda la base en exclusiva. Así las pruebas pueden leer `portal.db` y `PAPELERA=no` escribir en ella.
3. Rehacer contra Rust `real_motor.py`, `real_reinicio.py` y `real_carga.py`, que no pasan por el portal.

**Solo en un servidor desechable**, con KVM, la plantilla importada y sin variables `VDI_*` heredadas, desde la raíz y de una en una. `instancia.sh nueva` **borra la instancia que tenga ese nombre**, y las pruebas de almacenaje borran `almacenaje`, `almacenajeb` y sus copias. Comprueba antes que los nombres y los puertos están libres. Lee las condiciones en [AGENTS.md](../AGENTS.md#pruebas-desde-la-raíz-en-bash).

### Sin instancia

```bash
~/vdi/venv/bin/python pruebas/real_motor.py
~/vdi/venv/bin/python pruebas/real_almacenaje.py
~/vdi/venv/bin/python pruebas/real_reinicio.py
~/vdi/venv/bin/python pruebas/real_carga.py
~/vdi/venv/bin/python pruebas/real_libvirt.py
VENV=~/vdi/venv ~/vdi/venv/bin/python pruebas/real_actualizar.py
```

`real_reinicio.py` y `real_carga.py` pueden acabar sin error aunque algo falle: lee su salida.

### Con instancia

Cada bloque crea la instancia, pasa la prueba y la quita. Quítala también si la prueba falla.

```bash
# Uso diario en el navegador
RAM=8192 bash pruebas/instancia.sh nueva prueba 8089
INSTANCIA=prueba PUERTO=8089 ~/vdi/venv-pruebas/bin/python pruebas/real_navegador.py
bash pruebas/instancia.sh quitar prueba

# Todas las secciones
bash pruebas/instancia.sh nueva rmenu 8140
INSTANCIA=rmenu PUERTO=8140 ~/vdi/venv-pruebas/bin/python pruebas/real_menu.py
bash pruebas/instancia.sh quitar rmenu

# Personas, grupos y cuotas
PAPELERA=no bash pruebas/instancia.sh nueva personas 8091
INSTANCIA=personas PUERTO=8091 ~/vdi/venv-pruebas/bin/python pruebas/real_personas.py
bash pruebas/instancia.sh quitar personas

# Sesiones, contraseñas, correo y mudanzas
RAM=1024 PAPELERA=no bash pruebas/instancia.sh nueva cuentas 8155
SERVICIOS=~/vdi/venv/bin/python INSTANCIA=cuentas PUERTO=8155 ~/vdi/venv-pruebas/bin/python pruebas/real_cuentas.py
bash pruebas/instancia.sh quitar cuentas

# Entrar con otra cuenta
RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva acceso 8092
SERVICIOS=~/vdi/venv/bin/python INSTANCIA=acceso PUERTO=8092 ~/vdi/venv-pruebas/bin/python pruebas/real_acceso.py
bash pruebas/instancia.sh quitar acceso

# HTTPS
RAM=2048 VDI_TLS=propio VDI_NOMBRES=127.0.0.1,localhost VDI_PUERTO_HTTP=18092 bash pruebas/instancia.sh nueva acceso 8092
SERVICIOS=~/vdi/venv/bin/python INSTANCIA=acceso PUERTO=8092 ~/vdi/venv-pruebas/bin/python pruebas/real_https.py
bash pruebas/instancia.sh quitar acceso

# Medios y equipos. La carpeta de la ISO tiene que ser nueva
python3 pruebas/iso_minima.py ~/vdi/iso-prueba
PAPELERA=no bash pruebas/instancia.sh nueva equipos 8093
ISO=~/vdi/iso-prueba/prueba.iso INSTANCIA=equipos PUERTO=8093 ~/vdi/venv-pruebas/bin/python pruebas/real_equipos.py
bash pruebas/instancia.sh quitar equipos
PAPELERA=no bash pruebas/instancia.sh nueva equipos 8093
ISO=~/vdi/iso-prueba/prueba.iso INSTANCIA=equipos PUERTO=8093 ~/vdi/venv-pruebas/bin/python pruebas/real_equipos_web.py
bash pruebas/instancia.sh quitar equipos

# Papelera, puntos y copias en el navegador
RAM=3072 bash pruebas/instancia.sh nueva almacenaje 8094
INSTANCIA=almacenaje PUERTO=8094 ~/vdi/venv-pruebas/bin/python pruebas/real_almacenaje_web.py
bash pruebas/instancia.sh quitar almacenaje

# Sonido, SPICE, RDP y enlaces
VDI_PUERTO_SPICE=8195 VDI_PUERTO_RDP=8196 RAM=4096 bash pruebas/instancia.sh nueva visores 8095
INSTANCIA=visores PUERTO=8095 ~/vdi/venv-pruebas/bin/python pruebas/real_visores.py
bash pruebas/instancia.sh quitar visores

# Aula, despliegues y tareas
RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva clase 8096
INSTANCIA=clase PUERTO=8096 ~/vdi/venv-pruebas/bin/python pruebas/real_clase.py
bash pruebas/instancia.sh quitar clase

# Redes de prácticas, reservas, horarios y límites
RAM=3072 bash pruebas/instancia.sh nueva recursos 8097
INSTANCIA=recursos PUERTO=8097 ~/vdi/venv-pruebas/bin/python pruebas/real_recursos.py
bash pruebas/instancia.sh quitar recursos

# Avisos, comprobación diaria y copias que se desconectan
RAM=4096 PAPELERA=no bash pruebas/instancia.sh nueva servidor 8151
VENV=~/vdi/venv INSTANCIA=servidor PUERTO=8151 ~/vdi/venv-pruebas/bin/python pruebas/real_servidor.py
bash pruebas/instancia.sh quitar servidor

# Un servidor que se cae vuelve solo
RAM=4096 PAPELERA=no bash pruebas/instancia.sh nueva servidor 8151
INSTANCIA=servidor PUERTO=8151 ~/vdi/venv-pruebas/bin/python pruebas/real_caida.py
bash pruebas/instancia.sh quitar servidor

# SSH, webs y Escritorio remoto en el navegador
VDI_PUERTO_SSH=8155 VDI_PUERTOS_WEB=8160-8189 VDI_PUERTO_RDP=8156 RAM=3072 PAPELERA=no bash pruebas/instancia.sh nueva entradas 8153
INSTANCIA=entradas PUERTO=8153 ~/vdi/venv-pruebas/bin/python pruebas/real_entradas.py
bash pruebas/instancia.sh quitar entradas

# Moodle. Necesita uno de pruebas en 127.0.0.1:8150, nunca uno real
RAM=3072 PAPELERA=no VDI_TLS=propio VDI_NOMBRES=127.0.0.1,localhost bash pruebas/instancia.sh nueva lti 8148
INSTANCIA=lti PUERTO=8148 ~/vdi/venv-pruebas/bin/python pruebas/real_lti.py
bash pruebas/instancia.sh quitar lti
```

### Las que no tienen orden en AGENTS.md

También hacen falta. Su instancia y sus variables están en la cabecera de cada archivo de `pruebas/`:

- **Entregas:** `real_entregas.py` y `real_entregas_web.py`.
- **Prácticas:** `real_practicas.py`.
- **Exámenes y grabación:** `real_examen.py` y `real_examen_video.py`.
- **Plugin de Moodle:** `real_moodle_plugin.py`.
- **Windows:** `real_windows.py` y `real_windows_rdp.py`. Necesitan un Windows instalado a mano.
- **Ayuda y asistente:** `real_manual.py` y `real_asistente.py`.
- **Fallos del motor y de la consola:** `real_base_motor.py`, `real_base_entrada.py`, `real_congelado.py`, `real_final.py`, `real_consola.py` y `real_dialogos.py`.

### Las que hay que escribir

- El cambio de Python a Rust con datos y escritorios de verdad, y la vuelta por los casos A y B.
- El mismo cambio con escritorios en marcha.
- Cortar Rust a mitad de crear, restaurar, copiar y borrar.
- Medir el portal con 1, 8 y 16 escritorios reales, con Python y con Rust.

### Lo que Rust ya trae para KVM

Cuatro ensayos usan QEMU con discos de prueba, sin libvirt ni sistema invitado. Según [ESTADO.md](../rust/ESTADO.md), pasaron al hacer esa pieza, pero no se ejecutaron en la última batería completa. Hay que repetirlos. Desde `rust/`, en el servidor desechable:

```bash
cargo build --locked --bin pupitre
PUPITRE_BIN=target/debug/pupitre cargo test --locked --bin pupitre _kvm -- --ignored --test-threads=1
```

## Plan y decisiones

**Decidido el 22 de diciembre de 2026: se hace cuanto antes.** Rust es el lenguaje elegido por el autor.

**Orden acordado el 23 de diciembre:** primero se termina en Python lo que ya está escrito, después se pasa todo el servidor a Rust y por último se hacen las ideas pendientes, ya en Rust. El reparto de tareas está en [AGENTS.md](../AGENTS.md).

### Por qué

- Un solo portal para instalar, sin entorno de Python ni versiones que casar.
- El compilador detecta muchos fallos antes de que lleguen a una clase.
- Menos memoria y procesador del portal, sobre todo en la red de prácticas y las consolas, por donde pasa cada paquete y cada imagen.

**Lo que no va a cambiar:** la memoria de cada escritorio y el tiempo que tarda en arrancar dependen de QEMU y del sistema de dentro. Pasar a Rust no hará que quepan muchos más alumnos.

**Lo medido:** solo la red de prácticas, en un ensayo local y sin máquinas. Con 16 tarjetas simuladas, Rust usó 41 ms de procesador y 2,7 MB; Python, 202 ms y 13,2 MB. La tabla está en [ESTADO.md](../rust/ESTADO.md#medidas-locales-del-conmutador). El portal completo no se ha medido.

Antes, en la fase 1, se había comparado un cliente pequeño en Go y en Rust. Rust usó 22 ms de procesador y 0,7 MB; Go, 83 ms y 4,6 MB. En los peores tiempos de respuesta Rust no ganó.

### Por dónde va

No se tira todo para empezar de cero. En cada paso tiene que haber un Pupitre completo que funcione, y hoy es el de Python.

| Paso | Cómo está |
|---|---|
| 0. Unir las ocho ramas, congelar Python y medir con 1, 8 y 16 escritorios | Unidas. Falta medir con escritorios reales. |
| 1. La red de prácticas | Escrita y medida en local. Falta la prueba real. |
| 2. Las consolas | Escritas y probadas con máquinas simuladas. Falta conectarlas con libvirt. |
| 3. La puerta de entrada: sesiones, permisos, archivos web y paso a Python del resto | Escrita, en los dos modos. Falta la prueba real. |
| 4. La base de datos y el motor de máquinas. Desde aquí, un solo programa escribe en cada tabla | Base escrita. El motor está conectado a medias y sin probar con máquinas. |
| 5. Cada parte, de una en una: equipos, almacenaje, personas, recursos, clase, entregas, prácticas, visores, Moodle, asistente y acceso | Faltan prácticas, Moodle y exámenes. |
| 6. Quitar Python e instalar un solo portal | Sin empezar. |

La web se queda en JavaScript. Las pruebas que hablan con el portal desde fuera se aprovechan, con los cambios de arriba. Las que importan módulos de Python se rehacen.

### Un solo escritor y un solo cambio

**En cada base de datos escribe un único programa.** Se descartó pasar las tablas de una en una: con Python y Rust escribiendo a la vez, cada uno guarda en memoria cosas que el otro cambia (sesiones, colas, exámenes en marcha) y una caída a medias no tendría arreglo claro.

Hasta el cambio, el portal que se usa es el de Python, entero. Rust se escribe por piezas, pero se estrena completo y de una vez.

| Modo de Rust | Para qué | Quién escribe |
|---|---|---|
| Delante | Comparar con Python: Rust responde las consultas que ya tiene y pasa el resto | Solo Python |
| Solo | Desarrollar y probar sin Python, con una copia de pruebas marcada. Lo no traducido responde 501 | Solo Rust |

El modo «Solo» se niega a abrir una base sin marcar, de otra versión o en uso. **Nunca se marcan datos reales.** Cambiar las tablas sigue siendo cosa de Python, con el otro programa parado, hasta que Python se quite.

1. **Base común:** entrada, sesiones, permisos y una escritura completa con su registro.
2. **Las piezas, repartidas sin compartir archivos:** personas y cuentas; motor, escritorios y discos; aula, consolas y exámenes. Al final, Moodle, asistente, copias y actualización.
3. **Ensayo:** todas las pruebas pasan en modo solo con una copia de los datos, también con máquinas reales.
4. **El cambio**, sin clase y con aviso:
   - Se para Python y se guardan una copia de la base y la lista de máquinas, discos y redes de libvirt.
   - Rust arranca primero **sin cambiar nada**: compara la base con libvirt y enseña las diferencias. Si algo no cuadra, se vuelve a Python sin haber perdido nada.
   - Se abre a las personas. Durante los primeros días Rust no borra ningún disco: lo aparta.
   - Si hay que volver, se para Rust, se recupera la copia y se compara con la lista. Lo que Rust apartó vuelve a su sitio. Lo que creó se deja aparte, sin borrarlo, hasta decidir. **Se pierde lo que la base apuntó desde el cambio, y lo escrito dentro de los discos que ya existían se conserva.** Esta vuelta atrás se ensaya antes, en el paso 3.
5. **Quitar Python** e instalar un solo programa, cuando el cambio lleve un tiempo sin problemas.

### Cuándo se da por bueno un paso

- Pasan las mismas pruebas con máquinas reales contra las dos versiones.
- Mismas rutas, respuestas, permisos y base de datos. La web no nota el cambio.
- Se puede volver a la versión anterior sin perder datos.
- Las medidas se publican, también si salen peor.

Una pieza que solo ha pasado con el motor simulado no está terminada: se apunta «falta prueba real».

Si el paso 1 no mejora nada en el servidor real, se para y se habla antes de seguir.

### Normas

- Código sencillo: que lo entienda alguien que empieza con Rust. Sin macros propias ni trucos de tipos si una función basta.
- `unsafe` prohibido salvo en el contacto con bibliotecas de C, junto y explicado.
- Pocas dependencias y con licencia compatible.
- Los errores se devuelven y se explican a la persona. Nada de `unwrap` en datos de fuera.

### Por comprobar

| Duda | Cómo está |
|---|---|
| Biblioteca de libvirt para Rust | Se usa `virt`. Las órdenes, los sucesos, el agente y la copia de un disco en uso están escritos. Falta un libvirt real. |
| Entrar con SAML | Traducido y probado con proveedores simulados y firmas manipuladas. Falta un proveedor real. |
| LDAP, OpenID y LTI | LDAP y OpenID, probados con servidores simulados. LTI, sin traducir. |
| Escritorio remoto en el navegador | Usa IronRDP y está traducido. Falta llegar a una máquina de verdad. |

### Riesgos

- **Tiempo.** Durante la reescritura se ven pocas novedades. Por eso va por piezas.
- **Volver a tropezar.** Al hacer el plan había 42 fallos de base ya arreglados. Cada uno necesita su prueba en Rust.
- **La presentación.** El autor tiene que poder explicar el código. Se enseña una versión congelada, no una a medio cambiar.
