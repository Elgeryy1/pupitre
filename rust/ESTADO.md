# Paso del servidor a Rust

La referencia de Python es `c9c44ef36e55b9b8675e9c9f4f2b340b3ca758b7`. El arranque de pruebas combina Rust y Python. La instalación habitual sigue en Python. Todo lo que depende de libvirt está **sin probar con máquinas reales**.

| Pieza | Commit de Python | Pruebas que pasa en Ubuntu (WSL) | Qué falta |
|---|---|---|---|
| GET de clase | `c9c44ef` | Horarios, tareas con plazos y codocencia, entregas y recibos, con y sin permiso, cuatro roles frente a Python | El detalle completo de la entrega mide discos en Python |
| GET de cuotas e historial | `c9c44ef` | Cuotas propias, por cuenta, grupo, categoría y rol, herencia y nulos, historial con filtros, fechas y CSV frente a Python. Cuatro roles, otra categoría y sin sesión | Python sigue anotando el uso y las exportaciones de personas |
| GET de cuentas, acceso y ajustes | `c9c44ef` | 16 rutas nuevas. Comparación HTTP directa y por Rust con cuatro roles, otra categoría y sin sesión. Cabeceras de seguridad, caché, cookies, tipo, longitud de cada cuerpo, estado y JSON | Python conserva los cambios, la autenticación por clave de API y lo que depende del correo en memoria |
| Escritura SQLite desconectada | `c9c44ef` | Inventario del esquema real, permisos directos e indirectos, ajuste, registro, disco, lector concurrente, reversión y caída antes de confirmar | Propuesta pendiente de aprobación. Sin escrituras en el portal |
| XML de máquinas en `pupitre xml` | `c9c44ef` | 15.120 árboles de definición y otros 50 con filtro y red personalizados frente a Python. Siete rechazos adicionales | Vista previa sin crear máquinas. Falta resolver datos de la instancia y reservar puertos al arrancar |
| Motor de consulta en `pupitre motor` | `c9c44ef` | Estado y uso frente a Python con `test:///default`, búsqueda por UUID, consulta de pantallas, apertura denegada, registro de avisos y ciclo de vida simulado, CPU tras reinicio y dos consultas seguidas | Sin probar con máquinas reales. Python conserva el motor del portal |
| Emisión del aula por WebSocket | `c9c44ef` | Dos espectadores comparten una conexión VNC simulada, reciben el mismo JPEG y el cursor. Rechazo 404 para otro alumno y cierre por pérdida de acceso incluso sin imágenes nuevas | Activar `PUPITRE_CONSOLAS`. La grabación sigue en Python. Falta prueba real |
| VNC y sonido por WebSocket | `c9c44ef` | Canal de sonido del portal. Comprueba origen, negociación de audio, bytes de la muestra y cierre al desactivar la cuenta. El adaptador también envía tamaño y portapapeles por un par de sockets | Activar `PUPITRE_CONSOLAS` y probar un invitado real con audio y texto |
| Pantalla RFB por WebSocket | `c9c44ef` | Prueba del binario, el portal, el filtro nativo y una pantalla simulada. Origen, rechazo sin sesión, mensajes partidos, cursor, botones, teclado, bloqueo, portapapeles y cierre por mensaje roto | [Activar el adaptador](LEEME.md) con `PUPITRE_CONSOLAS`. Python conserva el motor y la vigilancia de permisos. Falta prueba real |
| Sesiones y permisos HTTP | `c9c44ef` | Dos consultas reales sobre SQLite de Python en solo lectura. Comparación de cookies duplicadas y sin valor, marca, caducidad, cuenta desactivada, suplencia, mantenimiento, condiciones, cambio de contraseña, rol y categoría. La prueba detecta si Rust delega por error | Exportar el mismo `VDI_DATOS` en los dos procesos. Python migra, escribe y resuelve las claves de API, el estado del correo y esquemas distintos del 5 |
| Servidor HTTP y WebSocket | `c9c44ef` | Prueba de extremo a extremo con el portal Python y motor simulado. Cinco archivos con caché, rangos y CSP, configuración, sesión, origen, IP, cookies, límite de 256 KiB, WebSocket de texto y binario, descarga de 16 MiB, subida por trozos, caída y recuperación | [Arranque de prueba](LEEME.md). Solo HTTP. Python mantiene las rutas delegadas, sus límites y las excepciones de seguridad. Falta TLS y prueba con máquinas reales |
| Horarios | `c9c44ef` | 5 pruebas de permisos, medianoche, reinicio, aviso, festivos, ocupación y 14 entradas frente a Python. Al reintentar se vuelve a exigir permiso para parar, diferencia avisada en el tablón | Conectar recursos, el alcance ampliado del portal y el servicio real |
| ISO 9660 y Joliet | `c9c44ef` | 3 pruebas con lectura de ambas raíces, nombres no válidos y dos imágenes idénticas byte a byte a Python | Integrar el CD de preparación y probar su lectura en Windows |
| CSV | `c9c44ef` | 4 pruebas, 1.500 lecturas comparadas con Python, exportación, límites y protección de fórmulas | La lectura se integra en las altas y cambios de personas con `PUPITRE_CONSOLAS`. Falta conectar la exportación de personas y prácticas |
| Límites | `c9c44ef` | 3 pruebas con SQLite, XML y dominio simulado, 84 entradas comparadas con Python. Repetidas con la biblioteca libvirt instalada | Conectar el motor, probar en caliente con libvirt y validar la ruta de recursos |
| Plazos | `c9c44ef` | 2 pruebas de éxito, error, tiempo agotado, rechazo inmediato y recuperación sin otro hilo | Conectar las llamadas de motor y copias |
| Permisos | `c9c44ef` | 4 pruebas con SQLite en memoria. Matriz de 8 personas, 96 cambios frente a Python, grupos secundarios y reversión al fallar la escritura | Comprobadas sesión y lista de docentes. Pendientes las demás rutas protegidas |
| Túnel SSH | `c9c44ef` | 5 pruebas, servidor SSH local con clave admitida y rechazada, reutilización, caducidad y 300 comparaciones de puertos | Conectar el motor y el paso local de visores. El guion del invitado se ha comparado con Python sin ejecutarlo en una máquina |
| Foto VNC | `c9c44ef` | 4 pruebas con sockets. Píxeles BGRX y órdenes comparados con Python, límites, plazo, rechazo y solapamientos. Miniatura HTTP con fallo simulado de la captura directa | Activar `PUPITRE_CONSOLAS` y probar la captura real con 3D |
| Emisión | `c9c44ef` | 3 pruebas con pantalla simulada. Dos espectadores, recortes, cursor, cierre y JPEG decodificado con Pillow | Grabación y prueba con un aula real |
| Canales SPICE | `c9c44ef` | 5 pruebas de teclado, ratón, USB, agente, límites y canales locales con comparación de texto y tamaño | Integración con visores, cliente gráfico y USB físico |
| Cliente VNC | `c9c44ef` | 5 pruebas con pares de sockets, comparación de órdenes con Python y 50 millones de bytes comprimidos con límite de salida | Probar sonido y texto en una máquina |
| Filtro RFB | `c9c44ef` | 5 pruebas de clase y examen, 512 comparaciones con Python, fragmentación y límite de teclas | Probar en una clase real |
| Conmutador | `c9c44ef` | 6 unitarias, incluidas las dos caídas con entrada abierta, y comparación de procesos con 1.684 tramas UDP, incluidas tramas rotas. Selección y reinicio desde Redes sobre una copia temporal | [Parche opcional](conmutador.patch) sin aplicar. Prueba real de recursos, caída y recuperación |

## Consultas de solo lectura

Con la misma carpeta de datos y la misma cookie, `pupitre` abre una transacción de lectura por petición. Además de sesión y docentes atiende las siguientes rutas bajo `/api/`.

- `personas`, `personas/{pid}/borrar` (solo la consulta previa), `categorias`, `grupos`, `categorias/{cid}/arrastre`, `categorias/{cid}/politica` y la política por rol.
- `claves-ssh`, `acceso/claves`, `acceso/condiciones`, `acceso/avisos`, `acceso/inscripciones` y `acceso/personas/{pid}`.
- `reglas`, `limites` y `almacenaje/ajustes`.
- `horarios`, `tareas/{id}`, `entregas` y `entregas/maquinas/{id}`. Se mantiene el acceso al recibo del titular aunque ya no pertenezca al grupo. El recibo no incluye rutas de disco.
- `cuota`, `cuotas`, `registro` y `entradas`. En los dos historiales también se comprueban los archivos CSV byte a byte. `uso` actualiza el latido, `personas/csv` anota la exportación y `acceso/mudanzas` actualiza las caducidades. Son GET con escrituras y se delegan.

La comparación comprueba que la petición se atendió en Rust y que no se filtran claves. La longitud se verifica contra los bytes de cada respuesta porque el JSON de Rust usa menos espacios. El orden de campos puede cambiar. Se conservan el orden de las listas, los textos y los estados de error. Con una base incompatible o una consulta sin traducir el proceso local de Python sigue siendo el responsable.

## Propuesta de escritura pendiente de revisión

**Hoy Python escribe todas las tablas de la aplicación y es el único que migra.** Rust abre el portal en lectura. La capa de escritura de `pupitre` solo se compila para las pruebas. No hay variable ni ruta para habilitarla. El autorizador de SQLite comprueba la lista cerrada de tablas y también las escrituras indirectas de disparadores y claves ajenas. La lista vacía rechaza todo cambio. Se exige el diario WAL ya existente, sincronización FULL, claves ajenas activas y esquema 5 bajo BEGIN IMMEDIATE. No se crea ninguna base ni se ejecutan migraciones.

La tabla describe quién leería y escribiría **después de traspasar cada grupo**. Hasta su turno conserva la escritura Python. Ambos pueden seguir leyendo con los permisos de cada ruta. Cada paso exige haber trasladado todos los productores, incluido el mantenimiento, o que Python pida la operación completa al único escritor. Antes de activar la primera tabla hay que instalar también el bloqueo inverso en Python. El control de Rust por sí solo no impide que otro proceso escriba.

<!-- tablas -->
| Paso y tablas | Leen | Escribe tras el paso | Estado de Python que hay que renovar o retirar |
|---|---|---|---|
| 1 · `muestras` | Python y Rust | Rust | Parar el muestreo y la purga de Python. Reiniciar los contadores anteriores de CPU y las muestras por máquina. Evitar dos relojes para la misma gráfica |
| 2 · `comprobaciones`, `problemas` | Python y Rust | Rust | Vaciar la cola de comprobaciones y avisos, esperar al correo en curso y recalcular la siguiente revisión |
| 3 · `registro`, `usos` | Python y Rust | Rust | Pasar también la retención del historial, cerrar o retomar intervalos abiertos. Conservar el rol y la categoría del instante del registro. Si forman parte de otra transacción, esperar al paso 6 |
| 4 · `examenes`, `examen_extra`, `examen_puestos`, `examen_marcas`, `examen_intentos`, `examen_videos` | Python y Rust | Rust | Esperar a que terminen exámenes y grabaciones. Reconstruir los índices de personas y puestos, los cortes, los límites y los trozos de vídeo en curso antes de admitir conexiones |
| 5 · `maquinas_pedidas`, `maquinas_entregadas`, `maquinas_turno`, `lti_entregas` | Python y Rust | Rust | Vaciar las colas de entrega y devolución, los turnos y los envíos pendientes. Mantener el enlace con la entrega externa en la misma transacción |
| 6a · `personas`, `categorias`, `grupos`, `docencia`, `docencia_externa`, `secundarios`, `bajas`, `cuotas`, `compartido`, `ajustes` | Python y Rust | Rust | Reconstruir permisos, categorías, políticas y reintentos de bajas. Detener los cambios de configuración en todos los módulos y renovar las conexiones que dependen de ellos |
| 6b · `sesiones`, `plazos`, `suplencias`, `accesos`, `claves_antes`, `claves_api`, `claves_ssh`, `fichas`, `proveedores`, `identidades`, `inscripciones`, `mudanzas` | Python y Rust | Rust | Retirar sesiones revocadas, invalidar accesos externos en curso, revisar WebSocket y claves SSH. No perder el freno de intentos ni los plazos del correo. Mantener secretos fuera de SQLite |
| 6c · `avisos`, `avisos_vistos`, `bienvenidas`, `conexiones`, `ayudas`, `mensajes` | Python y Rust | Rust | Cerrar y reabrir conexiones de aula y asistencia, reconstruir control de teclado y espectadores, volver a consultar avisos pendientes |
| 6d · `plantillas`, `escritorios`, `medios`, `escritorio_medios`, `apagados`, `papelera`, `puntos`, `sobrantes`, `tpm_sobrantes` | Python y Rust | Rust | Detener creación, recuperación, recogida y copias. Conciliar con el motor, reconstruir discos en obra, generaciones y plazos, vaciar miniaturas y reanudar la preparación de Windows |
| 6e · `redes`, `tarjetas`, `enchufes`, `enlaces`, `web_compartida`, `web_puertos` | Python y Rust | Rust | Volver a enviar la configuración al conmutador, reconstruir puertos, túneles, enlaces vivos y conexiones de visores antes de aceptar tráfico |
| 6f · `recursos`, `usa`, `reglas`, `reservas`, `recados`, `horarios` | Python y Rust | Rust | Recalcular finales de reserva, avisos y horarios en espera. Conciliar ocupación y límites en caliente |
| 6g · `despliegues`, `despliegue_para`, `despliegue_piezas`, `despliegue_ocultos`, `codocentes`, `tareas`, `tarea_para`, `tarea_archivos`, `entregas` | Python y Rust | Rust | Drenar repartos y recogidas, rehacer las colas interrumpidas sin duplicar archivos y revisar los permisos de docentes |
| 6h · `practicas`, `practica_repartos`, `practica_alumnos`, `practica_propuestas` | Python y Rust | Rust | Esperar a las comprobaciones y recuperar las prácticas en curso antes de volver a aceptar resultados |
| 6i · `lti_plataformas`, `lti_cursos`, `lti_actividades`, `lti_recursos`, `lti_identidades`, `lti_miembros`, `lti_notas`, `lti_puestos`, `lti_usados` | Python y Rust | Rust | Cerrar lanzamientos pendientes, invalidar cachés de plataformas y reconstruir envíos y notas pendientes. Respetar los identificadores ya usados |
| Interna · `sqlite_sequence` | SQLite | SQLite | La mantiene SQLite dentro de cada inserción. No editarla directamente |
<!-- tablas -->

**El paso 6 se activa junto.** Las letras sirven para repartir la revisión. El borrado de una persona alcanza por cascada o SET NULL sesiones, aula, contenidos y cuentas externas. Sus disparadores también actualizan papelera y puntos. Cambiar una clave toca el historial, fichas y claves de API. Al abrir o cerrar una sesión cambian los accesos y la suplencia cierra dos sesiones. Los cambios de dueño afectan a papelera. No se divide una transacción por tabla. Si una operación cruza dos pasos se aplaza el grupo anterior o se agrupan los dos.

En cada traspaso se detienen los productores y las peticiones de cambio, se espera a las transacciones y se comprueba la base en una copia. Se activa el bloqueo en el escritor que sale antes de admitir al nuevo. Se cotejan las lecturas, la recuperación tras una interrupción y las claves ajenas. Para volver atrás se para primero el nuevo escritor, se comprueba que Python entiende la misma versión y se reconstruyen sus datos en memoria. Las migraciones seguirán siendo exclusivas de Python con ambos servidores parados.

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
