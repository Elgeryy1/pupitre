# Paso del servidor a Rust

La referencia de Python es `b6b4f4dd7459c0e2eec2b7395d69d5651eaeee8d`. El arranque de pruebas combina Rust y Python. La instalación habitual sigue en Python. Falta probar el portal con libvirt real. Hay ensayos aislados de baja y caída con QEMU y KVM.

| Pieza | Commit de Python | Pruebas que pasa en Ubuntu (WSL) | Qué falta |
|---|---|---|---|
| GET de clase | `b6b4f4d` | Horarios, tareas con plazos y codocencia, entregas y recibos, con y sin permiso, cuatro roles frente a Python | El detalle completo de la entrega mide discos en Python |
| GET de cuotas e historial | `b6b4f4d` | Cuotas propias, por cuenta, grupo, categoría y rol, herencia y nulos, historial con filtros, fechas y CSV frente a Python. Cuatro roles, otra categoría y sin sesión | Python sigue anotando el uso y las exportaciones de personas |
| GET de cuentas, acceso y ajustes | `b6b4f4d` | 16 rutas nuevas. Comparación HTTP directa y por Rust con cuatro roles, otra categoría y sin sesión. Cabeceras de seguridad, caché, cookies, tipo, longitud de cada cuerpo, estado y JSON | Python conserva los cambios, la autenticación por clave de API y lo que depende del correo en memoria |
| Escritura SQLite desconectada | `b6b4f4d` | Inventario del esquema real, permisos directos e indirectos, ajuste, registro, disco, lector concurrente, reversión y caída antes de confirmar | Sin escrituras en el portal de `g/rust`. El ensayo aislado vive en `g/rust-solo` |
| XML de máquinas en `pupitre xml` | `b6b4f4d` | 15.120 árboles de definición y otros 50 con filtro y red personalizados frente a Python. Siete rechazos adicionales | Vista previa sin crear máquinas. Falta resolver datos de la instancia y reservar puertos al arrancar |
| Motor de consulta en `pupitre motor` | `b6b4f4d` | Estado y uso frente a Python con `test:///default`, búsqueda por UUID, consulta de pantallas, apertura denegada, registro de avisos y ciclo de vida simulado, CPU tras reinicio y dos consultas seguidas | Sin probar con máquinas reales. Python conserva el motor del portal |
| Emisión del aula por WebSocket | `b6b4f4d` | Dos espectadores comparten una conexión VNC simulada, reciben el mismo JPEG y el cursor. Rechazo 404 para otro alumno y cierre por pérdida de acceso incluso sin imágenes nuevas | Activar `PUPITRE_CONSOLAS`. La grabación sigue en Python. Falta prueba real |
| VNC y sonido por WebSocket | `b6b4f4d` | Canal de sonido del portal. Comprueba origen, negociación de audio, bytes de la muestra y cierre al desactivar la cuenta. El adaptador también envía tamaño y portapapeles por un par de sockets | Activar `PUPITRE_CONSOLAS` y probar un invitado real con audio y texto |
| Pantalla RFB por WebSocket | `b6b4f4d` | Prueba del binario, el portal, el filtro nativo y una pantalla simulada. Origen, rechazo sin sesión, mensajes partidos, cursor, botones, teclado, bloqueo, portapapeles y cierre por mensaje roto | [Activar el adaptador](LEEME.md) con `PUPITRE_CONSOLAS`. Python conserva el motor y la vigilancia de permisos. Falta prueba real |
| Sesiones y permisos HTTP | `b6b4f4d` | Dos consultas reales sobre SQLite de Python en solo lectura. Comparación de cookies duplicadas y sin valor, marca, caducidad, cuenta desactivada, suplencia, mantenimiento, condiciones, cambio de contraseña, rol y categoría. La prueba detecta si Rust delega por error | Exportar el mismo `VDI_DATOS` en los dos procesos. Python migra, escribe y resuelve las claves de API, el estado del correo y esquemas distintos del 5 |
| Servidor HTTP y WebSocket | `b6b4f4d` | Prueba de extremo a extremo con el portal Python y motor simulado. Cinco archivos con caché, rangos y CSP, configuración, sesión, origen, IP, cookies, límite de 256 KiB, WebSocket de texto y binario, descarga de 16 MiB, subida por trozos, caída y recuperación | [Arranque de prueba](LEEME.md). Solo HTTP. Python mantiene las rutas delegadas, sus límites y las excepciones de seguridad. Falta TLS y prueba con máquinas reales |
| Horarios | `b6b4f4d` | 5 pruebas de permisos, medianoche, reinicio, aviso, festivos, ocupación y 14 entradas frente a Python. Al reintentar se vuelve a exigir permiso para parar, diferencia avisada en el tablón | Conectar recursos, el alcance ampliado del portal y el servicio real |
| ISO 9660 y Joliet | `b6b4f4d` | 3 pruebas con lectura de ambas raíces, nombres no válidos y dos imágenes idénticas byte a byte a Python | Integrar el CD de preparación y probar su lectura en Windows |
| CSV | `b6b4f4d` | 4 pruebas, 1.500 lecturas comparadas con Python, exportación, límites y protección de fórmulas | La lectura se integra en las altas y cambios de personas con `PUPITRE_CONSOLAS`. Falta conectar la exportación de personas y prácticas |
| Límites | `b6b4f4d` | 3 pruebas con SQLite, XML y dominio simulado, 84 entradas comparadas con Python. Repetidas con la biblioteca libvirt instalada | Conectar el motor, probar en caliente con libvirt y validar la ruta de recursos |
| Plazos | `b6b4f4d` | 2 pruebas de éxito, error, tiempo agotado, rechazo inmediato y recuperación sin otro hilo | Conectar las llamadas de motor y copias |
| Permisos | `b6b4f4d` | 4 pruebas con SQLite en memoria. Matriz de 8 personas, 96 cambios frente a Python, grupos secundarios y reversión al fallar la escritura | Comprobadas sesión y lista de docentes. Pendientes las demás rutas protegidas |
| Túnel SSH | `b6b4f4d` | 5 pruebas, servidor SSH local con clave admitida y rechazada, reutilización, caducidad y 300 comparaciones de puertos | Conectar el motor y el paso local de visores. El guion del invitado se ha comparado con Python sin ejecutarlo en una máquina |
| Foto VNC | `b6b4f4d` | 4 pruebas con sockets. Píxeles BGRX y órdenes comparados con Python, límites, plazo, rechazo y solapamientos. Miniatura HTTP con fallo simulado de la captura directa | Activar `PUPITRE_CONSOLAS` y probar la captura real con 3D |
| Emisión | `b6b4f4d` | 3 pruebas con pantalla simulada. Dos espectadores, recortes, cursor, cierre y JPEG decodificado con Pillow | Grabación y prueba con un aula real |
| Canales SPICE | `b6b4f4d` | 5 pruebas de teclado, ratón, USB, agente, límites y canales locales con comparación de texto y tamaño | Integración con visores, cliente gráfico y USB físico |
| Cliente VNC | `b6b4f4d` | 5 pruebas con pares de sockets, comparación de órdenes con Python y 50 millones de bytes comprimidos con límite de salida | Probar sonido y texto en una máquina |
| Filtro RFB | `b6b4f4d` | 5 pruebas de clase y examen, 512 comparaciones con Python, fragmentación y límite de teclas | Probar en una clase real |
| Conmutador | `b6b4f4d` | 6 unitarias, incluidas las dos caídas con entrada abierta, y comparación de procesos con 1.684 tramas UDP, incluidas tramas rotas. Selección y reinicio desde Redes sobre una copia temporal | [Parche opcional](conmutador.patch) sin aplicar. Prueba real de recursos, caída y recuperación |

## Consultas de solo lectura

Con la misma carpeta de datos y la misma cookie, `pupitre` abre una transacción de lectura por petición. Además de sesión y docentes atiende las siguientes rutas bajo `/api/`.

- `personas`, `personas/{pid}/borrar` (solo la consulta previa), `categorias`, `grupos`, `categorias/{cid}/arrastre`, `categorias/{cid}/politica` y la política por rol.
- `claves-ssh`, `acceso/claves`, `acceso/condiciones`, `acceso/avisos`, `acceso/inscripciones` y `acceso/personas/{pid}`.
- `reglas`, `limites` y `almacenaje/ajustes`.
- `horarios`, `tareas/{id}`, `entregas` y `entregas/maquinas/{id}`. Se mantiene el acceso al recibo del titular aunque ya no pertenezca al grupo. El recibo no incluye rutas de disco.
- `cuota`, `cuotas`, `registro` y `entradas`. En los dos historiales también se comprueban los archivos CSV byte a byte. `uso` actualiza el latido, `personas/csv` anota la exportación y `acceso/mudanzas` actualiza las caducidades. Son GET con escrituras y se delegan.

La comparación comprueba que la petición se atendió en Rust y que no se filtran claves. La longitud se verifica contra los bytes de cada respuesta porque el JSON de Rust usa menos espacios. El orden de campos puede cambiar. Se conservan el orden de las listas, los textos y los estados de error. Con una base incompatible o una consulta sin traducir el proceso local de Python sigue siendo el responsable.

## Para seguir

### Relevo a T3 Code en el NAS · rama `g/rust-solo`

**Pieza en curso.** Motor y almacenaje en `PUPITRE_MODO=solo`. Hasta `a408892` se han probado bajas, papelera, órdenes, puntos de recuperación y altas desde plantilla o medio. La rama conserva el portal experimental en bucle local con un motor simulado. La instalación habitual sigue en Python.

**A medias en este corte.** [Discos](src/bin/pupitre/solo/discos.rs) incorpora la consulta de capacidad, los POST `/api/discos/{id}/ampliar` y `/api/discos/{id}/liberar`, el cálculo de cuotas compartido con el alta y la ampliación al restaurar. El simulador estima el tamaño a partir de SQLite, usa 20 GiB como referencia y devuelve cero bytes ocupados. El motor de ensayo incorpora `qemu-img info` y `resize`. Falta comprobar las dos rutas con sesión y el cambio físico de tamaño. El inventario solo comprueba que las reconozca y exijan sesión.

**Siguiente paso exacto.** Tras leer y avisar en el [tablón](https://github.com/Elgeryy1/pupitre/issues/1), añadir a [tests/discos.py](tests/discos.py) un caso frente a Python con disco apagado de 20 GiB y cuota de 40. Rechazar al alumno, la reducción y 41 GiB, admitir 40 y verificar la capacidad tras restaurar y reiniciar. Comprobar que liberar exige el escritorio encendido. Desde `rust/` ejecutar `cargo test --locked --test solo`. Después ampliar el disco vacío de 1 a 2 GiB en `crear_kvm`, verificarlo con `qemu-img info` y comprobar el rechazo en marcha. Revisar la recuperación si SQLite falla después del cambio físico y el tamaño de puntos de discos pequeños tras reiniciar. Luego seguir con medios y apertura de entregas.

**Verificación local del relevo.** Pasan `cargo fmt --check`, `cargo clippy --locked -- -D warnings` y las 87 pruebas de `cargo test --locked`. Tras `cargo build --locked --bin pupitre`, pasan por separado los cuatro ensayos de `PUPITRE_BIN=target/debug/pupitre cargo test --locked --bin pupitre _kvm -- --ignored` (baja, alta, puntos y caída de un temporal). Son pruebas aisladas sin sistema invitado.

**Bloqueos y entorno.** Las pruebas HTTP se pueden continuar sin KVM. Para los ensayos físicos comprobar primero que el NAS disponga de KVM y QEMU compatibles o usar un servidor desechable. Falta integrar libvirt y un invitado con agente para liberar espacio de verdad. El adaptador KVM devuelve que el invitado no ha respondido. Preparar las dependencias de [LEEME](LEEME.md) y las de Python indicadas en [AGENTS.md](../AGENTS.md). Trabajar solo con copias marcadas por las pruebas. Restaurar sustituye el disco de la copia y las bajas pueden retirar sus datos.

### Rama `g/rust-claude`

**En curso, 23 de diciembre de 2026.** Cada pieza la escribe un subagente en su copia desde `cdf9771`. Aquí solo entran revisadas y con todas las pruebas pasadas.

| Pieza | Cómo está |
|---|---|
| Repartir y recoger tareas con el agente | En curso: `solo/invitado.rs`, `solo/tareas/reparto.rs` y `tests/reparto_solo.py`, con un agente de mentira |
| Traer `g/rust-solo` a esta rama | La siguiente. Hay 15 archivos en conflicto |
| Aula, tareas, despliegues, recursos y almacenaje en `GET /api/estado` | Después de traer `g/rust-solo` |

Trabajo de Claude en paralelo con `g/rust-solo`, desde `78e183f`. Las cuentas de rutas del resto del documento son de `g/rust-solo`. Aquí se suman las de esta tabla.

| Pieza | Rutas nuevas | Pruebas frente a Python | Qué falta |
|---|---:|---|---|
| [Recursos, reglas, reservas y recados](tests/recursos.py) | 11 | Permisos por rol, valores no válidos, herencia de reglas, antelación, máximos, series semanales, los dos cambios de hora, sustitución por prioridad y avisos. Una tanda de 800 peticiones aleatorias con las tablas comparadas al final. Reversión si falla el registro y limpieza periódica | Prueba real |
| [Horarios y fin de las reservas](tests/horarios_solo.py) | 5 | Guardar, borrar, saltar y cambiar de responsable con los cuatro roles. Iniciar y parar a su hora, avisos previos, fin de la reserva con su margen y hacer sitio a una clase. En un examen no se para nada. Si falla el registro, el horario no se da por hecho y se repite al reiniciar | Prueba real. Los avisos de fin de `GET /api/estado` y no parar a quien está mirando la pantalla, porque en `solo` aún no hay consolas |
| [Avisos y límites de velocidad](tests/avisos.py) | 5 | Publicar, cambiar, eliminar y marcar como visto con los cuatro roles, destinos, enlaces, fechas y textos no válidos, 250 peticiones con varios datos mal a la vez y las tablas comparadas al final. Límites generales y por categoría, también tras reiniciar. Reversión si falla el registro | Enseñar los avisos en `GET /api/estado`. Aplicar los límites a las máquinas en marcha, que necesita libvirt |
| [Inscripciones, registro, claves de API y claves SSH](tests/inscripciones.py) | 8 | Cuatro roles, sin sesión y «ver como». Datos no válidos sueltos y combinados, caducidad, máximo de usos con 12 altas a la vez para 3 plazas y freno por dirección y contraseña. Tablas comparadas, reversión y ninguna clave en claro en la base | Lo retoma acceso: entrar con `Authorization` y registrarse con una cuenta externa siguen en 501. Sin probar el alta en una categoría que se está eliminando. Sin entrada SSH no hay conexiones que cortar al quitar una clave |
| [Ayuda, mensajes y asistencia](tests/aula_solo.py) | 5 | Cuatro roles, codocencia, otra categoría y examen en curso, tablas comparadas y reversión | Contar las pantallas abiertas en la asistencia. Enseñar ayudas y mensajes en `GET /api/estado` |
| [Tareas](tests/tareas_solo.py) | 4 | Crear, repartir, editar, añadir, reintentar, recoger, borrar y entregar. 300 altas con varios datos mal a la vez, vencimiento del plazo y copias interrumpidas al arrancar | Copiar y recoger con el agente del invitado: lo pedido se queda en `pendiente` |
| [Archivos y ZIP de las tareas](tests/tareas_archivos.py) | 2 | Permisos con todos los papeles, nombres hostiles, ZIP abiertos con sus topes, disco casi lleno, subidas cortadas y simultáneas, caída a medias y limpieza al arrancar. Tablas, archivos y contenido de cada ZIP comparados. Una petición denegada no toca el disco. Tope de descargas en pausa | Prueba real con navegador. Repartir y recoger los archivos en las máquinas |
| [Redes de prácticas y ficha del escritorio](tests/redes_solo.py) | 9 | Cuatro roles, despliegues ocultos, exámenes, topes de redes, direcciones y conexiones, MAC repetidas y 900 peticiones aleatorias con las tablas comparadas. Se metieron ocho errores a propósito y la prueba los detecta | Prueba real |
| [Despliegues](tests/despliegues.py) | 3 | Crear, las doce acciones y eliminar con los cuatro roles, codocencia y otra categoría. Cupos, mantenimiento, examen, plantilla oculta y docente que ya no lleva el grupo. Tablas comparadas, reversión y borrado a medias que se termina al arrancar. Lo que vuelve de la papelera recupera su sitio o queda suelto igual que en Python | Abrir los enlaces directos, que se crean pero no se atienden en `solo`. Prueba real |
| [Mudanzas entre cuentas](tests/mudanzas.py) | 6 | Cuatro roles, código caducado o anulado, freno con peticiones simultáneas, 150 combinaciones de límites, tablas comparadas y reversión. Cinco errores metidos a propósito, todos detectados | Lo retoma acceso: preguntar al directorio LDAP y confirmar el correo siguen en 501. Espacio libre al recibir plantillas |
| [Manual y bienvenida](tests/manual.py) | 4 | Páginas por rol e idioma, ayuda sin cuenta, bienvenida y lista de lo que falta por preparar | La sigue Antigravity. Prueba con navegador y lector de pantalla |
| [Versiones de plantillas y espacio](tests/plantillas_solo.py) | 7 | Publicar, duplicar, convertir y abrir con los cuatro roles, despliegues propios y ajenos, límites y Windows sin preparar. Publicación interrumpida. Espacio por escritorio, plantilla y entrega. Un disco nombrado en cualquier tabla, en marcha o con otro encima no se borra nunca | Con libvirt: medir los discos y el sitio libre antes de copiar, copiar las variables UEFI, quitar la identidad del sistema con el agente, vaciar los sobrantes y borrar los discos sin dueño solo después de confirmar la base, porque eso no se puede revertir |
| [Estado del servidor](tests/servidor_solo.py) | 1 | Cuatro roles y sin sesión, campos fijos exactos y los vivos con tolerancia, historial con huecos, muestras viejas y futuras. Limpieza de redes sin dueño con sus tarjetas, enchufes y reparto. Umbrales de los avisos | Con libvirt: uso real por máquina, versiones y máquinas ajenas, que ahora van vacíos. Ver la pantalla en un navegador |
| [Aula en directo](tests/directo_solo.py) | 7 | Controlar, parar la clase, enseñar una pantalla, canal de avisos y emisión de solo lectura. Cuatro roles, codocencia, otra categoría, examen, origen, 40 canales a la vez, una sola conexión con la máquina para todos, sesión cerrada o caducada y latido. Si falla el registro no cambia nada, tampoco en memoria. Doce errores metidos a propósito, todos detectados | `GET /api/estado` tiene que dar los bloqueos y las muestras y apuntar que el docente sigue ahí: sin eso, si no tiene ningún canal abierto, su bloqueo se suelta a los 100 segundos. Consolas VNC, para cortar el teclado de verdad. Pantalla con libvirt y prueba real |
| [Conmutador y límites al encender](tests/enchufes_solo.py) | 0 | El portal arranca `conmutador`, lo vigila y le envía la configuración confirmada. Tablas y configuración iguales que en Python, tráfico UDP real entre tarjetas, aislamiento, MAC falsa y límites cambiados en marcha. Vuelve si muere o se atasca, y no queda ningún proceso ni con SIGKILL. Siete errores metidos a propósito, todos detectados | Con libvirt: poner en la tarjeta el puerto de `enchufes`, que ahora va a 0, reintentar si otro programa lo ocupa y aplicar en marcha los límites de internet y disco. Marcar como parado un escritorio que se apaga solo. Prueba real |
| [Copias de seguridad](tests/copias_solo.py) | 10 | Cuatro roles y sin sesión, nombres hostiles y ajustes. Cada programa comprueba y recupera la copia del otro. Proceso matado a mitad de copiar y de recuperar, un bit cambiado, manifiestos manipulados, disco lleno, carpeta sin señal, retención junto a carpetas ajenas y seis peticiones a la vez | Con libvirt: copiar escritorios en marcha, leer y subir discos reales y medir el almacén. Ahora un escritorio encendido queda en «saltados», con su motivo. Aviso en `GET /api/estado`. La restauración completa por consola sigue en Python. Sin probar: quedarse sin espacio a mitad de un archivo y un NAS o un disco externo reales |
| [Portadas de plantillas](tests/portadas_solo.py) | 3 | Permisos, examen, mantenimiento y origen. 437 imágenes de los cuatro formatos, con dañadas, enormes y bombas de píxeles, comparadas con una tolerancia. Cortes, subidas a la vez, cierre de golpe y fallo de la base: siempre queda la foto anterior. Cinco errores metidos a propósito, todos detectados | Prueba con navegador |

En `solo`, la limpieza de reservas y recados caducados va con la revisión de bajas, cada 30 segundos. Los horarios y el fin de las reservas se miran cada 5 segundos en `solo/horarios.rs`, que incluye también los festivos.

**Diferencias con Python en esta rama**

- Si falla el reparto al crear un recurso o una regla, no se crea nada. Python lo deja creado sin compartir.
- Una reserva en el año 1 devuelve 400. Python devuelve 500.
- Al acercarse una reserva de clase, Rust para lo que estorba. Python lo intenta, pero toma la hora antes de calcular a quién parar y con el reloj real no para nada. Con el reloj congelado hacen lo mismo. Falta decidir si se corrige en Python.
- El registro con clave admite 40 altas simultáneas por dirección y 3 por usuario, y responde 429 por encima. Python las pone en cola. Rust repite además el cupo y los permisos después de cifrar.
- Claves SSH: no se comprueba que un punto P-521 esté en su curva, y se rechazan los puntos comprimidos P-256 y P-384 y el base64 con caracteres extraños. Un comentario con tilde se rechaza en las dos versiones, y es un fallo.
- Los plazos de las tareas se revisan cada 30 segundos, y cada 2 en Python. En un examen no se apuntan las entregas denegadas ni la marca en la grabación.
- `serde_json` lleva `float_roundtrip` para leer los números decimales igual que Python. Sin eso podía cambiar el último decimal de una fecha.
- Si una operación de redes falla a medias, Rust la revierte entera. Python conserva la red personal recién creada y las conexiones ya hechas.
- Despliegues: si a una persona no se le puede dar su escritorio, tampoco se le deja la red personal recién creada. Un error de disco anula la petición entera y en Python queda el escritorio en `error`. El mantenimiento se mira antes que los demás límites. Los datos de tipo raro dan 400.
- La cuota de disco de Python cuenta `disco_gb` si llega `so`, aunque la plantilla traiga su disco y ese dato no se use. Rust solo lo cuenta en los escritorios sin plantilla.
- Mudanzas: 3 peticiones a la vez por sesión y 40 por dirección, con 429 por encima. Si la contraseña cambia mientras se pide el código, 409.
- El portal no arranca si falta la carpeta `ayuda`, que se busca junto a la de la web. Hay que incluirla al empaquetar. «Lo que falta por preparar» espera 2 segundos a la carpeta de copias, y 15 en Python.
- Las redes sin dueño se limpian cada 30 segundos, y cada 10 minutos en Python. Si no existe la carpeta de los escritorios, se mide el disco donde se crearía.
- Publicar una plantilla: si falla el motor, Rust responde 500 y lo revierte todo. Python responde 202 y deja el escritorio en `error`. La versión anterior espera en la cola de sobrantes, que Python vacía enseguida.
- «Abrir» y «convertir» cuentan en la cuota el `disco_gb` pedido aunque el disco salga de la plantilla, como en Python. El alta normal en Rust no lo cuenta.
- Archivos de las tareas: Rust no abre un ZIP comprimido con bzip2, LZMA o Zstandard. Admite 32 descargas de entregas a la vez y responde 429 por encima.
- Aula en directo: el canal de avisos no comprime y se corta si un envío queda parado 30 segundos. Los cambios de tareas y despliegues llegan en 2 segundos como mucho. «Fija la pantalla de…» se apunta antes de aceptar la conexión.
- Redes de prácticas: Rust suelta los puertos al llevar un escritorio a la papelera y Python los guarda hasta que se recupera o se borra. Sin puertos libres, Rust responde 409 y Python responde 200 y deja el escritorio en `error`. Si el puerto guardado está ocupado, Rust espera hasta 2 segundos antes de coger otro.
- Copias: la retención de Rust solo borra copias de este portal con el manifiesto en regla y todos sus archivos, y ordena por fecha. Python borra también las dañadas o las de otro portal que comparta carpeta. Si falla al quitar las antiguas, Rust avisa y da por buena la nueva, y Python la marca como fallida. Al recuperar, Rust se niega si la plantilla actual no mide lo mismo que la de la copia.
- Portadas: Rust rechaza un PNG incompleto o con la suma mal, y rellena de negro un GIF cuyo primer cuadro es menor que el lienzo. Se descodifica una imagen cada vez y, con más de 8 en cola, responde 429. Con menos de 100 MB libres, 507. En Python los PNG grises de 16 bits salen casi blancos.
- El repaso de portadas borra de `portadas/` los `.jpg` que no son de un escritorio ni de una plantilla con portada. La pieza de equipos debe contar con ello.

**Fallos de Python que Rust copia por paridad.** Falta decidir si se corrigen en los dos.

- Dar la red personal a un grupo cambia las redes de los escritorios que están en un examen. Conectarlos a una red de grupo sí se impide.
- Con internet y cuatro redes no se puede cambiar internet por una quinta red.
- Al cambiar el rango se calcula una dirección de menos: una red /27 llena no puede pasar a otra /27.
- Al traer plantillas de otra cuenta de la misma categoría o grupo se cuentan otra vez en el máximo conjunto, y la mudanza puede rechazarse aunque el total no cambie. Con los escritorios sí se descuenta.
- Una plantilla convertida en escritorio sigue gastando cuota de plantillas hasta que se borra su último escritorio.
- El límite de 4 emisiones por persona y escritorio no cuenta para el dueño ni para la clase a la que se enseña la pantalla.
- Dos portales con la misma carpeta de copias: al arrancar uno, borra la copia que el otro tenga a medias.

### Contexto del proyecto

**Alcance.** Las 17 entradas del [apartado 2](../docs/ideas.md#2-lo-que-ya-está-escrito) son la referencia funcional de la reescritura. Incluye la parte de servidor de prácticas y entregas, Moodle, asistente, aula, despliegues, tareas, asistencia, redes, reservas, horarios, almacenaje, examen, Windows, entradas, ayuda, mantenimiento y cuentas. Hay que conservar también las correcciones y la recuperación tras cortes. La web sigue en JavaScript y el tema y el complemento de Moodle se prueban contra el nuevo servidor. Queda la prueba de caída con un sistema invitado y libvirt. El inventario HTTP no mide los trabajos de fondo, los protocolos ni las pruebas reales.

**[Plantillas](tests/plantillas.py).** El modo solo comprueba detalle, edición, cambio de dueño, permisos compartidos y baja con confirmación de los escritorios y despliegues afectados. La baja de la plantilla y sus escritorios forma un lote recuperable. La capacidad y el espacio ocupado siguen pendientes de medición real.

Trabajo retomado en Ubuntu 26.04. La última pieza del portal integrada en `g/rust` antes del merge es `1965908` (horarios, tareas, entregas y recibos). Las 65 pruebas de Cargo, formato y clippy pasaron en Ubuntu WSL y el flujo Rust de GitHub quedó en verde. Las 26 consultas por sesión incluyen las de sesión y docentes. En esa fase aún no se habían hecho los ensayos aislados con KVM que se detallan más abajo.

| Responsable | Rama | Estado al parar |
|---|---|---|
| Coordinación | `g/rust` | Entrada HTTP y WebSocket delante de Python. Rust consulta, Python es el único escritor y el único que migra. El modo independiente todavía no se ha integrado. |
| Coordinación | `g/rust-solo` | Base común con motor simulado, entrada local, plazos, condiciones, mantenimiento, festivos y registro. Falta prueba real. |
| Agente 1 | En curso en `g/rust-solo` por coordinación | Personas, categorías, grupos, cuentas, sesiones, claves y ajustes. Luego despliegues, tareas, entregas y prácticas. |
| Agente 2 | En curso en `g/rust-solo` por coordinación | Motor, plantillas, escritorios, discos, papelera y puntos. Después redes, recursos, reservas y horarios. |
| Agente 3 | Sin iniciar. Rama prevista `g/rust-aula` | Aula, consolas y visores. Después exámenes y grabación. |
| Sin asignar | Sin rama | Al final Moodle, asistente, copias y actualización. También queda pendiente documentar la equivalencia de HTTPS. |

La [solicitud 6](https://github.com/Elgeryy1/pupitre/pull/6) ya está integrada por merge en ambas ramas con la referencia `b6b4f4d`. Pasó también `pruebas.test_examen.Examen.test_programado` en Ubuntu 26.04. No se han creado otras ramas ni directorios de trabajo para los agentes.

**Bajas y personas.** Las 35 rutas de Personas ya se reconocen en modo solo. [Bajas](tests/despedir.py) comprueba cuentas, lotes y grupos. Se desactiva la cuenta y se invalidan sus sesiones. Los escritorios se trasladan juntos o se retiran con el motor simulado. [Categorías](tests/retirar_categoria.py) comprueba el traslado de administración a General y la limpieza tras una interrupción. Se revisan las bajas al arrancar, al solicitarlas y cada 30 segundos. Faltan la retirada de archivos físicos y las pruebas reales.

**[Papelera](tests/papelera.py).** La baja directa de una cuenta exige que no le queden escritorios, tampoco en la papelera. Se comprueban los plazos por categoría, el alcance, el vaciado por selección y la recuperación de lotes de plantillas al arrancar. La simulación informa de cero bytes ocupados. Quedan la medición real, el registro de intentos en exámenes y la recogida física de sobrantes.

**Motor simulado.** Al abrir la copia se inventarían discos, puntos, medios y entregas. [La recuperación de bajas](tests/bajas.py) reintenta los escritorios en «borrando». Si falla la transacción conserva las referencias y deja un aviso. Las bases compartidas se respetan. Los discos auxiliares y TPM quedan en las colas de sobrantes. El inventario simulado no conoce la cadena real de discos qcow2. Falta prueba real.

**[Alta de escritorios](tests/crear.py).** Desde plantilla o medio con propietario, cuotas, perfil del equipo, visores, red de prácticas y licencias. Un fallo al asignar la red o el recurso revierte la operación entera. Si se deniega el inicio, el escritorio queda apagado con el aviso. El modo solo reanuda las creaciones interrumpidas sin sustituir el volumen existente. El ensayo `cargo test --locked --bin pupitre crear_kvm -- --ignored` arranca QEMU con una capa sobre una base y con un disco vacío de 1 GiB. Comprueba el tamaño y la base y repite la preparación sin modificar los volúmenes. Quedan la apertura desde una entrega y las pruebas de instalación con un invitado real.

**[Órdenes](tests/ordenes.py).** En la ruta de acciones de escritorio se prueban inicio, parada, parada forzada y los dos reinicios. El ejemplo del inventario es `apagar`. La sexta orden restaura el escritorio desde la plantilla. Se comprueban alcance, memoria, cuotas de persona, grupo y categoría, reservas incluidas las de grupos secundarios y exclusión al disputar una plaza. El motor simulado cambia de estado al momento. Quedan los plazos del invitado, el espacio físico, las miniaturas y los eventos reales. En el ensayo KVM se comprueba también el reinicio forzado por QMP.

**[Discos y puntos](tests/discos.py).** Se puede volver a la plantilla o a un punto, guardar puntos a mano o automáticamente y consultar y borrar los permitidos. Al cambiar de disco se contrasta la generación y se guarda el anterior si se ha usado y la papelera tiene plazo. Al arrancar se avisa de las copias interrumpidas y se reintentan las restauraciones. El modo solo estima la capacidad, devuelve cero bytes ocupados y mantiene los sobrantes en cola. El ensayo aislado `cargo test --locked --bin pupitre puntos_kvm -- --ignored --nocapture` requiere también `qemu-img convert -b`. Comprueba con `qemu-img compare` la vuelta a la plantilla y la recuperación de los datos del punto, arrancando QEMU con ambos discos.

**[Temporales](tests/temporales.py).** Tras un apagado confirmado se elimina la copia. Si se desconoce el motivo se esperan dos segundos para recibir el aviso y después se aplica el plazo de papelera de la categoría. Con cero horas se pierde la copia. La recuperación limpia la marca de encendido para que otro reinicio no vuelva a retirarla.

**Caída con KVM.** Desde `rust/`, ejecutar `cargo build --locked --bin pupitre` y `PUPITRE_BIN=target/debug/pupitre cargo test --locked --bin pupitre temporal_kvm -- --ignored --nocapture`. Requiere además qemu-io. Se escribe una marca de 4096 bytes en el disco temporal, se interrumpe el QEMU de prueba y se ejecuta la comprobación del portal con el plazo adelantado. Tras recuperar por HTTP y reiniciar el portal se comprueban la marca, el disco y un nuevo arranque de QEMU. El ensayo inyecta el estado del proceso en la comprobación. Falta recibir los eventos de libvirt en el servicio.

**Prueba de discos con KVM.** Desde `rust/`, ejecutar `cargo test --locked --bin pupitre baja_kvm -- --ignored --nocapture` solo en un equipo de pruebas con KVM, QEMU, qemu-img y timeout. [El ensayo](src/bin/pupitre/solo/motor_kvm.rs) crea una máquina sin red y dos discos en una carpeta temporal que se elimina al terminar. Comprueba KVM por QMP, rechaza volúmenes ajenos y bases en uso, aparta la copia, provoca un fallo de SQLite, reabre y reintenta. La base pasa `qemu-img check`. No arranca un sistema invitado ni usa el servicio libvirt del equipo. El portal sigue usando el simulador y solo retira discos del prefijo configurado.

**Personas en modo solo**

- [Cuentas](tests/personas.py) prueba altas, permisos, cupos, normas por categoría y rol, cambio de contraseña y revocación de sesiones, claves de API y fichas. En bloque se puede activar, desactivar, cambiar de grupo, añadir o quitar secundarios, cerrar sesiones y renovar contraseñas.
- [Grupos](tests/grupos.py) compara categorías, docencia, traslados y eliminación del grupo conservando las cuentas. Comprueba los avisos de reservas y la reversión. Al cambiar de categoría se conservan los escritorios y se desvinculan de los despliegues anteriores.
- [Gestión](tests/gestion.py) comprueba sesiones, petición de contraseña, cuotas, límites conjuntos y conservación del historial. [Suplencias](tests/suplencias.py) cubre «Ver como otra persona», la vuelta a administración, la caducidad y la pérdida de permisos.
- [Importación](tests/importar.py) comprueba altas, cambios, permisos y repetición del CSV. La descarga de cuentas se compara byte a byte con Python.
- [Uso](tests/uso.py) compara horas por día, permisos, simultaneidad, cambios de hora y descarga. Falta conectar la recogida de actividad al motor.

También están pendientes el estado completo de la página, la identificación por proveedores, el correo y el reparto de archivos.

El modo por defecto sigue siendo `delante`. En `g/rust-solo`, `PUPITRE_MODO=solo` requiere una IP de bucle local, `VDI_DATOS`, la marca SQLite `application_id=0x50555054`, esquema 5, WAL, el bloqueo de Python `.en-uso` y la conexión exclusiva. No arranca Python ni delega peticiones. Solo Python migra. Nunca marcar datos reales.

**Pruebas de la rama.** Desde `rust/`, ejecutar `cargo test --locked --test solo`. [La prueba de arranque](tests/autonomo.py) crea una base desechable y marca únicamente la copia sin sesiones. Cierra el portal original antes de abrir Rust. Pasan seis métodos originales sin cambios, `Caso.test_primer_acceso`, `Caso.test_freno_y_claves`, `Caso.test_cabeceras_y_estaticos`, `Reinicio.test_lo_estatico_se_comprueba_siempre`, `Claves.test_cuantos_de_cada_clase` y `Personas.test_categorias`. En los dos últimos se preparan las cuentas por HTTP porque Rust mantiene la base en exclusiva. El resto de la batería HTTP original no se ha medido.

[La prueba de entrada](tests/entrada.py) comprueba las contraseñas en ambos sentidos, los plazos, la rotación de la sesión, la firma del equipo, el reinicio y la reversión si falla el registro. También compara ajustes y permisos. [El resto de comparaciones](tests/solo.py) usa sesiones preparadas y cubre marcas, cuentas desactivadas, cierre de sesión y fallos del historial. Se usa scrypt 0.12 de RustCrypto (MIT o Apache-2.0) con los parámetros de Python. Se calculan dos contraseñas a la vez. Las demás esperan. Se admiten tres intentos simultáneos por usuario y 40 por dirección, con un máximo adicional de 80 operaciones de contraseña entre todas las rutas. En Ubuntu 26.04, con el motor simulado y el binario de pruebas, una tanda local de 1, 8 y 16 entradas simultáneas tardó 0,10, 0,29 y 0,58 segundos respectivamente. Es una ejecución aislada durante las pruebas, sin medir Python.

**Inventario HTTP.** `python3 -B tests/autonomo.py target/debug/pupitre --detalle` enumera las rutas pendientes por parte. Se prueban 346 combinaciones de método y ruta registradas por Python, sin HEAD ni los tres recursos estáticos. En una copia sin configurar se reconocen 85 y las otras 261 devuelven 501. Cada patrón dinámico se prueba con un ejemplo. De `acceso/ajustes/{que}` se han traducido sesión, condiciones, mantenimiento y entrada local. Fuera de la API, una página desconocida devuelve 404. Reconocer la ruta no demuestra equivalencia funcional.

| Parte | Reconocidas | Pendientes |
|---|---:|---:|
| acceso | 11 | 41 |
| almacenaje | 19 | 20 |
| asistente | 0 | 8 |
| clase | 2 | 21 |
| cuidado | 0 | 6 |
| entradas | 1 | 15 |
| entregas | 2 | 10 |
| equipos | 0 | 14 |
| examen | 0 | 14 |
| manual | 0 | 4 |
| moodle | 0 | 27 |
| personas | 35 | 0 |
| portal | 11 | 6 |
| practicas | 0 | 30 |
| recursos | 4 | 27 |
| visores | 0 | 14 |
| windows | 0 | 4 |

## Inventario del esquema y del estado en memoria

Se descarta el traspaso por tablas. Por cada base escribe un único programa. El modo delante deja todas las escrituras a Python. En el modo solo las hace Rust en pruebas y se rechaza lo no traducido. Python conserva las migraciones, siempre con el otro proceso parado. El inventario siguiente sirve para revisar dependencias y recuperación.

<!-- tablas -->
| Tablas | Estado en memoria que hay que revisar |
|---|---|
| `muestras` | Parar el muestreo y la purga de Python. Reiniciar los contadores anteriores de CPU y las muestras por máquina. Evitar dos relojes para la misma gráfica |
| `comprobaciones`, `problemas` | Vaciar la cola de comprobaciones y avisos, esperar al correo en curso y recalcular la siguiente revisión |
| `registro`, `usos` | Pasar también la retención del historial, cerrar o retomar intervalos abiertos. Conservar el rol y la categoría del instante del registro. |
| `examenes`, `examen_extra`, `examen_puestos`, `examen_marcas`, `examen_intentos`, `examen_videos` | Esperar a que terminen exámenes y grabaciones. Reconstruir los índices de personas y puestos, los cortes, los límites y los trozos de vídeo en curso antes de admitir conexiones |
| `maquinas_pedidas`, `maquinas_entregadas`, `maquinas_turno`, `lti_entregas` | Vaciar las colas de entrega y devolución, los turnos y los envíos pendientes. Mantener el enlace con la entrega externa en la misma transacción |
| `personas`, `categorias`, `grupos`, `docencia`, `docencia_externa`, `secundarios`, `bajas`, `cuotas`, `compartido`, `ajustes` | Reconstruir permisos, categorías, políticas y reintentos de bajas. Detener los cambios de configuración en todos los módulos y renovar las conexiones que dependen de ellos |
| `sesiones`, `plazos`, `suplencias`, `accesos`, `claves_antes`, `claves_api`, `claves_ssh`, `fichas`, `proveedores`, `identidades`, `inscripciones`, `mudanzas` | Retirar sesiones revocadas, invalidar accesos externos en curso, revisar WebSocket y claves SSH. No perder el freno de intentos ni los plazos del correo. Mantener secretos fuera de SQLite |
| `avisos`, `avisos_vistos`, `bienvenidas`, `conexiones`, `ayudas`, `mensajes` | Cerrar y reabrir conexiones de aula y asistencia, reconstruir control de teclado y espectadores, volver a consultar avisos pendientes |
| `plantillas`, `escritorios`, `medios`, `escritorio_medios`, `apagados`, `papelera`, `puntos`, `sobrantes`, `tpm_sobrantes` | Detener creación, recuperación, recogida y copias. Conciliar con el motor, reconstruir discos en obra, generaciones y plazos, vaciar miniaturas y reanudar la preparación de Windows |
| `redes`, `tarjetas`, `enchufes`, `enlaces`, `web_compartida`, `web_puertos` | Volver a enviar la configuración al conmutador, reconstruir puertos, túneles, enlaces vivos y conexiones de visores antes de aceptar tráfico |
| `recursos`, `usa`, `reglas`, `reservas`, `recados`, `horarios` | Recalcular finales de reserva, avisos y horarios en espera. Conciliar ocupación y límites en caliente |
| `despliegues`, `despliegue_para`, `despliegue_piezas`, `despliegue_ocultos`, `codocentes`, `tareas`, `tarea_para`, `tarea_archivos`, `entregas` | Drenar repartos y recogidas, rehacer las colas interrumpidas sin duplicar archivos y revisar los permisos de docentes |
| `practicas`, `practica_repartos`, `practica_alumnos`, `practica_propuestas` | Esperar a las comprobaciones y recuperar las prácticas en curso antes de volver a aceptar resultados |
| `lti_plataformas`, `lti_cursos`, `lti_actividades`, `lti_recursos`, `lti_identidades`, `lti_miembros`, `lti_notas`, `lti_puestos`, `lti_usados` | Cerrar lanzamientos pendientes, invalidar cachés de plataformas y reconstruir envíos y notas pendientes. Respetar los identificadores ya usados |
| `sqlite_sequence` | La mantiene SQLite dentro de cada inserción. No editarla directamente |
<!-- tablas -->

El borrado de una persona alcanza por cascada o SET NULL sesiones, aula, contenidos y cuentas externas. Sus disparadores también actualizan papelera y puntos. Cambiar una clave toca el historial, fichas y claves de API. Al abrir o cerrar una sesión cambian los accesos y la suplencia cierra dos sesiones. Los cambios de dueño afectan a papelera. No se divide una transacción por tabla.

## XML de las máquinas

`cargo test --test xml` ejecuta `pupitre xml` sin conectar a libvirt. Recibe una ficha JSON por línea de hasta 64 KiB y devuelve el XML como una cadena JSON. Las fichas de [la comparación](tests/comparar_xml.py) contienen las decisiones de las partes ya resueltas, como rutas de firmware y volúmenes, visores autorizados, nodo gráfico, límites y estado de examen. Esta orden local no admite peticiones HTTP ni abre las rutas de la ficha.

Se cruzan los cinco valores de sistema (incluido el antiguo sin especificar), los tres tipos de arranque de placa, TPM, dos buses, dos modelos de red, tres tarjetas de vídeo, dos órdenes de arranque y 21 disposiciones de red de cero a cinco conexiones. Se alternan imágenes de CD, disquetes, segundo disco, base, sonido, USB, pantallas, preparación de Windows, 3D y examen. Se comparan etiquetas, atributos, textos y orden de hijos. Los puertos locales de prácticas son cero como en `solo_ver`. La prueba no verifica el arranque en el hipervisor.

## Motor de consulta

Desde `rust/`, `cargo build --bin pupitre` y `target/debug/pupitre motor 1` imprimen dos muestras separadas por un segundo. Sin número se imprime una. El controlador está fijado en `test:///default`, con conexión de solo lectura y sin órdenes de cambio. La lista se obtiene del controlador, sin usar datos de personas. En el diagnóstico se consideran propios todos los dominios activos de prueba. El cálculo aparte permite separar los ajenos sin mostrar sus nombres. El portal sigue consultando a Python.

Se usa [virt 0.5](https://docs.rs/virt/0.5.0/virt/connect/struct.Connect.html) para las conexiones, los dominios y los descriptores de pantalla. Su dependencia [virt-sys 0.3.2](https://docs.rs/virt-sys/0.3.2/virt_sys/) expone la biblioteca de sistema. Ambas declaran LGPL-2.1. Hay que conservar sus avisos y prever el reenlace al distribuir. Fijan libc 0.2.183, por lo que Cargo también ajusta las versiones compatibles del bloqueo. El único permiso para `unsafe` está en `motor/libvirt.rs`, donde se liberan las referencias de C y se registra el receptor.

- **Sucesos.** Registro de ciclo de vida y bucle de libvirt con temporizador. Se comprueba la llegada al receptor con un aviso simulado sobre el dominio de prueba y se distingue apagado de caída. No se ha provocado un apagado real. El controlador de pruebas no ofrece keepalive. Para la conexión real faltan los saludos de 5 segundos con 3 intentos y la reconexión con plazo de 10 segundos.
- **Pantallas y uso.** Se conserva el orden de los gráficos del XML. `pupitre motor pantalla UUID` pide el primer descriptor y lo cierra si lo recibe. Libvirt rechaza esta operación en lectura. El dominio de prueba no tiene gráficos ni proporciona los contadores de CPU y memoria solicitados. Se prueban aparte el XML y las muestras controladas. La entrega de descriptores al portal queda en Python.
- **Agente.** La función `qemu_agent_command` de virt requiere habilitar la opción `qemu` y enlazar libvirt-qemu. Está desactivada. No se han enviado órdenes al invitado.
- **Copias en caliente.** La capa de C expone `virDomainBackupBegin`, congelación y descongelación, plazo del agente, consulta y cancelación del trabajo. Falta integrar todas esas operaciones, comprobar el resultado final y recuperar las interrupciones. No se ha iniciado ninguna copia.

## Si cae una tarea

El conmutador sale con código 1 si termina el hilo UDP por pánico o cerrojo envenenado. Redes puede volver a arrancarlo. En VNC se despierta al lector si muere el escritor, incluso con la pantalla quieta. En emisión se cierra el canal al perder al productor. En el servidor la escucha sigue en la tarea principal. Cada tarea de conexión es independiente y al terminar suelta sus sockets. Se probaron las dos caídas del conmutador, el fallo de escritura VNC, la pérdida del productor y la recuperación del proxy tras una caída de Python.

## Diferencias intencionadas

- La escritura desconectada rechaza el cambio de disco si ya no está el volumen esperado. Así se revierte también el cambio de sobrantes.

- Un CSV con solo BOM o con BOM seguido de espacios devuelve 400 y «El archivo está vacío.» en las dos rutas de importación con el adaptador de Rust. La referencia devuelve 500 en ese caso.
- La captura VNC cuenta una vez cada píxel y comprueba el plazo entre bloques de lectura. Repetir un rectángulo no completa las zonas sin recibir. La referencia puede devolverlas en negro.
- Los reintentos de horarios vuelven a comprobar si se permite parar el escritorio.
- El adaptador VNC acepta hasta 16 órdenes de escritura pendientes. Si el otro extremo se atasca, comunica un error de conexión para no acumular mensajes.
- La entrada HTTP descarta la información de reenvío enviada por el cliente y rechaza con 400 las cabeceras ambiguas. Si el proceso local no responde, devuelve un 502 con aviso en español. Las conexiones abiertas no se repiten.

## Probar

Desde `rust/`, con Rust estable, Python 3.14 en Linux y las [dependencias de prueba](LEEME.md), ejecuta `cargo fmt --check`, `cargo clippy -- -D warnings` y `cargo test`. Las pruebas de comparación leen los módulos de Python del mismo árbol.

Con Pillow instalado, `COMPARAR_PILLOW=1 cargo test --test emision` compara además el paquete inicial de 4 × 2 píxeles de ambos programas. Aquí se usó Pillow 13.0.0 con `PYTHONPATH=$PWD/target/pillow`. La cabecera coincidió y la diferencia máxima por canal tras decodificar fue cero para ese color uniforme. El codificador JPEG es distinto y los bytes comprimidos pueden variar.

### Red de prácticas

`cargo build --release --bin conmutador` produce `target/release/conmutador`. Se le pasa un puerto como a `python3 -m vdi.conmutador PUERTO`. Solo escucha UDP local. Anuncia el puerto elegido, acepta la configuración de `Redes.configuracion` y devuelve los contadores al recibir `{"cuenta":1}`. Al cerrar la entrada termina. Para volver a Python basta con arrancar el proceso original con el mismo puerto y reenviar la configuración. Los contadores y las MAC aprendidas viven solo en memoria en ambos programas.

Las pruebas de `test_recursos.Conmuta` y el límite de tramas mínimas de `test_costuras` se comprueban con un reloj controlado en Rust y con sockets en la comparación. Se cubren aislamiento, aprendizaje y caducidad de MAC, control de origen, VLAN 0, SNAP, ARP, DHCP, topes, cambio de configuración, puerto ocupado y cierre. La comparación usa órdenes con el formato del portal y datos de red simulados. Las órdenes de control mal formadas no son una interfaz pública y pueden producir mensajes de diagnóstico distintos.

### Medidas locales del conmutador

`python3 medir.py python` antes de la traducción y `python3 medir.py target/release/conmutador` después. Mediana de cinco procesos por fila, Python 3.14.4 y Rust 1.100.1. Cada ronda envía una consulta ARP por tarjeta y espera todas las respuestas. 10 rondas de calentamiento y 300 medidas, con protección de direcciones. RSS al final, CPU de todos los hilos según Linux y latencia de la ronda completa desde el cliente. No se incluyen arranque ni máquinas virtuales.

| Tarjetas simuladas | Programa | RSS (KiB) | CPU (ms) | Total (ms) | Mediana (µs) | P95 (µs) |
|---:|---|---:|---:|---:|---:|---:|
| 1 | Python | 13408 | 28,02 | 52,47 | 151,94 | 271,41 |
| 1 | Rust | 2776 | 16,37 | 38,65 | 118,36 | 179,10 |
| 8 | Python | 13508 | 134,57 | 164,21 | 535,00 | 923,97 |
| 8 | Rust | 2780 | 22,55 | 39,71 | 107,27 | 247,59 |
| 16 | Python | 13552 | 202,40 | 241,08 | 734,06 | 1413,17 |
| 16 | Rust | 2792 | 41,49 | 66,14 | 180,46 | 425,41 |

Falta medir el portal completo con 1, 8 y 16 escritorios reales. Estas cifras solo describen el ensayo local.
