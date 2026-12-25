# Paso del servidor a Rust

La referencia de Python es `b6b4f4dd7459c0e2eec2b7395d69d5651eaeee8d`. El arranque de pruebas combina Rust y Python. La instalación habitual sigue en Python. Falta probar el portal con libvirt real. Hay ensayos aislados de baja y caída con QEMU y KVM.

## Límites de velocidad en máquinas en marcha

Cambiar los generales, los de una categoría o los de un escritorio los aplica ya a los que están en marcha ([código](src/bin/pupitre/solo/limites_vivos.rs), con su prueba sobre el libvirt de mentira). Se leen de la base al cumplir la orden. Si libvirt falla, quedan para el siguiente encendido, como en Python. Falta prueba real con KVM: el controlador de pruebas de libvirt no admite estos cambios.

## Entregas, cuidado y órdenes de consola

Escrito por Antigravity en `g/antigravity-neon` (hasta `783fa27`) y revisado después contra Python. Se reconocen **273 de 346 rutas**. Última batería, en el otro PC: 259 pasan y 6 omitidas (4 de KVM, sin ejecutar). Todo con el motor simulado, y `systemd`, `virsh` y el portal de mentira en las órdenes de consola.

- **Entregas de máquinas** ([código](src/bin/pupitre/solo/crear/entregas/vigilar.rs), [pruebas](tests/entregas_resto.py)): detalle, entregar, comprobar la huella, recogida al acabar el plazo, caducidad con aviso de una semana y copias olvidadas. El escritorio se para en una transacción corta y los discos se copian después, de uno en uno y sin parar el portal. Lo que se está copiando no lo borra la limpieza. Si se corta, se repite, y a la tercera se avisa. Falta prueba real (`pruebas/real_entregas.py`).
- **Cuidado en segundo plano** ([código](src/bin/pupitre/solo/cuidado_fondo.rs), [pruebas](tests/cuidado_fondo.py)): avisos por correo con calma de diez minutos y resumen diario, `.estado.json` para `actualizar.sh`, servidores que vuelven a iniciarse hasta cinco veces al día y comprobación diaria. Falta prueba real con libvirt e invitados.
- **`pupitre rescate <usuario>`** ([pruebas](tests/rescate_cli.py)): contraseña temporal de administración, igual que `python -m vdi.rescate`.
- **`pupitre copias listar|comprobar|restaurar`** ([pruebas](tests/copias_cli.py), [copias dañadas](tests/restaurar_cli.py) y las de `copias_cli.rs`): `restaurar` se niega con el portal en marcha, con cuentas, con una base que no se puede leer o con discos que ya están, y se puede repetir tras un corte. Usa `qemu:///system`, así que las pruebas van con un almacén en memoria. Falta prueba real. Rust no crea el filtro ni la red de libvirt, que los pone el portal al arrancar.
- **`pupitre actualizar`** ([cambio entero](tests/actualizar_cambio.py), [lista y errores](tests/actualizar_cli.py)): sigue actualizando la instalación de Python. Abre y revisa la versión nueva, y la ensaya, con Python. Si algo falla al volver atrás, no borra ni lo guardado ni lo apuntado, y se puede repetir. Falta prueba real con `systemd` y libvirt (`pruebas/real_actualizar.py`).

**Diferencias con Python**

- Sin decir de dónde, `pupitre actualizar` toma la carpeta actual, y Python la de su guion. Si `systemd` no contesta, Rust no sigue. Python lo toma por un portal parado.
- Si una marca de actualización a medias no se entiende, Rust lo dice y no toca nada. Python la ignora y vacía la carpeta de obra.
- Si el escritorio no se para a tiempo al entregar, Rust lo deja como estaba. Python lo marca apagado y lo vuelve a iniciar.
- «Probar la última copia» lee enteros los discos de un escritorio cada vez y lo dice. No lo enciende, porque el motor simulado no puede.
- Con el motor simulado, un servidor que se apaga bien desde dentro cuenta como parado a propósito. Python lo volvería a iniciar. Con libvirt harán falta sus eventos.
- Abrir una copia de una entrega todavía copia los discos con el portal retenido.
- El conmutador aprende la dirección de un equipo solo si su trama pasa los filtros. En Python, una trama suplantada también cuenta.
- Si un horario no puede parar un escritorio, lo apunta y sigue con los demás. Lo que falla no deja nada a medias en la base.

**Sin unir:** `autocomprobacion.rs`, de Antigravity. Retiene la base mientras espera a la máquina y no está conectado al portal. Con el motor real, encender y mirar la pantalla tendrá que ir fuera de la transacción.

## Relevo de Codex · `g/rust-solo`

La última pieza es la prueba administrativa SAML. [Paridad con Python](tests/probar_saml.py) con y sin firma. [La prueba de la petición](src/bin/pupitre/solo/saml_peticion.rs) descomprime el XML, comprueba los destinos y verifica la firma. La prueba administrativa devuelve el nombre del IdP sin abrir la URL ni crear una sesión. El inventario de esta rama reconoce 147 de 346 rutas. Cuenta rutas reconocidas, aunque dependan de más servicios o solo cubran parte de su comportamiento.

- **Acceso · 52 de 52.** Entrada externa hecha en `g/rust-claude`; creación, renovación de autoridad TLS propia y recarga en caliente de certificados sin reiniciar hechas en `g/antigravity-neon` (`3b1114a`) y ya unidas en `g/rust-claude`. Las claves de API sirven ya para todo lo que admite Python, también para escribir y para los WebSocket.
- **Entradas · 16 de 16.** SSH, webs y escritorio remoto en el navegador hechos en `g/rust-claude`. Faltan el camino hasta una máquina de verdad ([`paso.rs`](src/bin/pupitre/solo/entradas/paso.rs) aún usa el motor simulado) y las pruebas reales con invitados Linux y Windows y con navegador.
- **Portal · 17 de 17.** `GET /api/escritorios/{id}/pantalla` la ha escrito Thiago con Claude en `t/rust`, junto a Visores. La consulta de estado ya migra los campos de su prueba. Los resúmenes de Aula, Tareas, Despliegues, Recursos y Almacenaje también están.

El trabajo y las verificaciones de este relevo están en [el tablón](https://github.com/Elgeryy1/pupitre/issues/1). La instalación habitual sigue en Python. Los ensayos de este tramo se hicieron con servicios locales, bases desechables y motor simulado. Falta prueba real con KVM e invitados.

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

**Estado del portal.** GET y HEAD de modo solo consultan SQLite en lectura. [Paridad HTTP de los campos migrados](tests/estado_portal.py) con los cuatro roles, alcance, codocencia, despliegues ocultos, avisos pendientes y denegación. El modo delante delega en Python. Quedan los resúmenes de partes todavía pendientes y las métricas físicas. Pasan formato, Clippy, paridad de estado y avisos e inventario.

**Claves de API.** Una clave se comprueba en el mismo sitio que una sesión (`sesion::cuenta`), antes que la cookie y sin mezclarse con ella. [Todas las rutas con cada permiso](tests/api_claves.py), el estado de la cuenta, lo que cambia cada una, el permiso temporal que se da al asistente desde el portal y los WebSocket, que se cortan si la clave deja de valer. En lectura, comprueba los permisos y conserva el latido de la clave válida aunque se deniegue la consulta. [Paridad HTTP](tests/api_lectura.py) de caducidad, cuenta desactivada, mantenimiento, condiciones, referencia y OpenAPI.  La instalación real con libvirt sigue pendiente.

**Mudanzas.** Integradas las seis rutas del relevo de Claude (`c665a3e`). [Paridad](tests/mudanzas.py) de códigos, alcance, caducidad, traslado, límites, anulación y reversión. Pasan también formato, Clippy, la prueba de bajas y el inventario. La cuenta de antes puede ser [de un directorio LDAP](tests/mudanzas_ldap.py): si no contesta, da 502 o 503 y no cuenta como fallo. Si falla el primero, Rust prueba el siguiente y Python no. Queda la comprobación por correo.

**Dirección pública.** Administración puede cambiar el origen publicado, con registro y reversión. [Paridad](tests/direccion_acceso.py) de permisos, validación y persistencia. Rust rechaza autoridades ambiguas que Python acepta, incluidas credenciales vacías, barra inversa, puerto vacío y separadores de consulta o fragmento vacíos. Este ajuste ya formaba parte del patrón `acceso/ajustes/{que}`.

**Preparar clase.** El portal crea cuentas y escritorios por grupo, reutiliza los existentes y muestra fallos parciales. Las contraseñas temporales pasan por el semáforo de cifrado. [Paridad](tests/preparar_clase.py) de repetición, alcance, cupos, dos peticiones por una plaza y reversión del registro. Motor simulado.

**Alta inicial de plantilla.** Guardar un escritorio como plantilla crea un disco independiente y registra el alta. [Paridad](tests/alta_plantilla.py) de alcance, estado, permisos, Windows y respuesta 202. Probadas reversión y recuperación de filas interrumpidas. La copia y el apagado son simulados. Faltan la copia física, la limpieza de identidad del invitado y la comprobación de espacio.

**Recuperación de contraseña.** Una ficha vigente permite cambiar la contraseña. La política y el historial se comprueban antes de consumirla y se revalidan tras calcular scrypt. [Paridad](tests/recuperar_clave.py) de caducidad, uso concurrente y revocación, además de reversión del registro. Queda emitir la ficha por correo.

**Prueba de correo.** SMTP con Lettre, TLS verificado, STARTTLS obligatorio cuando se configura y CA propia. [Comparación](tests/correo_smtp.py) con un receptor local ficticio. Se comprueba el rechazo de credenciales en claro y se guarda el ajuste probado solo si sigue vigente. Un rechazo al destinatario conserva el 502 y usa un texto distinto del de Python.

**HTTPS con certificado externo.** Rust carga `VDI_CERT` y `VDI_CLAVE_CERT` al arrancar. [Prueba local](tests/https_externo.py) de cadena, confianza, pareja inválida, origen, cookies Secure, HSTS, nueva pareja tras reinicio y WebSocket delante de Python. El aula en directo del modo solo también exige el mismo origen por HTTPS. La ficha de acceso avisa de que la conexión va cifrada.

**HTTPS con autoridad propia y recarga en caliente (`g/antigravity-neon`).** Con `VDI_TLS=propio`, Rust crea en `datos/tls` (modo `0700`) la autoridad propia (`raiz.pem`, `0600`) con `NameConstraints` (y exclusión de todas las IP cuando solo hay nombres DNS) y el certificado del servidor (`servidor.pem`, `0600`) en Rust puro (ECDSA P-256 con `ring`, sin dependencias nuevas ni `unsafe`). Reutiliza los PEM de Python sin tocarlos, renueva solo `servidor.pem` cuando caduca en menos de 30 días o está dañado, y rota la CA si cambia `VDI_NOMBRES` o caduca en menos de 60 días. Tanto con certificado externo como con autoridad propia, una tarea en segundo plano recarga en caliente sin reiniciar ni cortar conexiones abiertas (WebSocket o keep-alive), actualizando `/raiz.crt`, el puerto HTTP auxiliar y la ficha de `/api/acceso/ajustes` (sesión y Bearer), y conserva el certificado anterior si los archivos nuevos están a medias o no casan. [Paridad con Python](tests/https_propio.py) y [recarga en caliente](tests/https_recarga.py) en bucle local. Falta prueba real con navegador e instalación del certificado raíz (`pruebas/real_https.py`).

**Puerto HTTP auxiliar.** Con TLS y `VDI_PUERTO_HTTP`, Rust redirige GET al puerto HTTPS con un nombre DNS o una IP del certificado. Conserva el camino, descarta la consulta y también permite descargar la raíz propia. Usa `x509-cert` 0.3 (Apache-2.0 o MIT) para leer los nombres. [Paridad local](tests/https_paso.py) con Python para IPv4, IPv6, comodines, métodos denegados, descarga en DER y arranque sin TLS.

**Ficha administrativa HTTPS.** En modo solo, `/api/acceso/ajustes` indica si la autoridad es propia, los nombres DNS e IP, la caducidad, HSTS y la huella de la raíz, si procede. [Paridad local](tests/https_ficha.py) de HTTP, certificados propio y externo, GET y HEAD, sesión y clave de API, y acceso denegado sin permiso.

**Metadatos SAML.** El descriptor público usa la dirección configurada y el certificado público del proveedor guardado. [Paridad local](tests/saml_metadatos.py) de GET y HEAD, proveedor inactivo, firma requerida u opcional, certificado, destinos y errores. Quedan la autenticación SAML y la gestión de proveedores.

**Emisión de enlaces de recuperación.** Respuesta pública uniforme con freno. La búsqueda y el correo se hacen en segundo plano y el envío no retiene SQLite. Las fichas caducan a los 30 minutos y una nueva sustituye la anterior. [Paridad con SMTP ficticio](tests/enviar_recuperacion.py) de respuesta, unicidad, caducidad, límite, freno y concurrencia.

**Cambiar el correo propio.** Se comprueba la identidad, se emite una ficha de confirmación de un uso y se envía el enlace fuera del bloqueo de SQLite. [Paridad](tests/cambiar_correo.py) con SMTP ficticio de permisos, suplencia, sesión externa reciente, freno, fallos y baja de la dirección. Un fallo de SQLite conserva la ficha anterior. Mi cuenta muestra si se puede enviar correo y el plazo aplicable.

**Correo obligatorio por rol.** Administración activa el ajuste tras recibir un mensaje de prueba. El aviso empieza con la siguiente sesión, admite aplazamiento durante siete días y se suspende temporalmente si falla SMTP. [Paridad local](tests/obligar_correo.py) de permisos, caída y recuperación del correo, plazos y limpieza al desactivar el ajuste.

**Guardar ajustes SMTP.** Administración puede cambiar el envío de correo y retirar su credencial. Se conserva `secretos.json` con modo `0600`. Al cambiar el destino se separan las credenciales de ambos servidores. Si se interrumpe el cambio después de confirmar el ajuste y antes de publicar la nueva credencial, hay que introducirla otra vez. [Paridad local](tests/ajustes_correo.py) de permiso, validación, cambio de destino, envío y reversión del registro.

**Baja de proveedores.** Quitar un proveedor retira sus vínculos y secretos. Se protege el último proveedor activo cuando el portal exige acceso externo. [Paridad local](tests/baja_proveedor.py) de permisos, alcance de la baja y reversión de SQLite.

**Alta y edición de proveedores LDAP, Google y OIDC.** [Paridad local](tests/guardar_proveedor.py) de permisos, tipos, reglas de reparto, topes, direcciones y sustitución de secretos cuando cambia el destino. Los patrones se validan con `fancy-regex` (MIT) y los emisores con `url` (MIT o Apache-2.0).

**Alta y edición SAML.** Rust comprueba los metadatos pegados o descargados con `reqwest`. Para altas usa OpenSSL para generar la clave RSA y el certificado del portal. Al editar conserva el par guardado y la clave queda en el archivo privado. [Paridad local](tests/guardar_saml.py) de ambas entradas de metadatos, rechazo de XML y direcciones inválidas, redirección denegada, certificado publicado y conservación de la clave. Para identificar al proveedor se requieren certificados de firma. Quedan las pruebas de conexión y los flujos de entrada externa.

**Prueba de proveedores OIDC y Google.** Consulta el documento de descubrimiento sin credenciales, exige el emisor exacto y valida sus direcciones. Conserva durante una hora una comprobación válida de la configuración guardada. [Paridad local](tests/probar_oidc.py) de permisos, emisor y direcciones incorrectos, errores del proveedor y reutilización del resultado.

**Prueba de proveedores LDAP.** Consulta el directorio con la cuenta de servicio y muestra la identidad y el reparto que correspondería. Usa `ldap3` 0.12 (MIT o Apache-2.0) y comprueba LDAPS y StartTLS con la CA configurada. [Paridad local](tests/probar_ldap.py) de cifrado, búsqueda, atributos, reparto y denegaciones. Se verificó aparte IPv6 con certificado válido y con nombre ajeno.

**Motor y almacenaje en modo solo.** Tras las bajas, la papelera, las órdenes, los puntos y las altas, se han probado [ampliación y liberación](tests/discos.py) con sesión frente a Python. Un disco de 20 GiB admite 40 con cuota de 40 y conserva esa capacidad tras restaurar y reiniciar el portal. Se rechazan el alumno al ampliar, la reducción, 41 GiB y la ampliación en marcha. Liberar exige el escritorio encendido. El simulador devuelve cero bytes liberados.

**Recuperación.** En `crear_kvm`, SQLite falla después de ampliar de 1 a 2 GiB. Repetir la petición comprueba la cuota y actualiza la base sin repetir el cambio físico. Se verifican el tamaño con `qemu-img info`, 4096 bytes con `qemu-io` y el rechazo en marcha. No hay conciliación automática al arrancar. Los puntos nuevos guardan también el tamaño inicial de los discos sin plantilla. Se ha probado volver a un punto de 1 GiB tras ampliar a 2 y reiniciar dos veces. Si un punto antiguo carece de tamaño, el simulador sigue estimando 20 GiB.

**[Medios](src/bin/pupitre/solo/equipo/medios.rs).** Detalle, edición, compartición, cambio de dueño y baja con los cuatro roles frente a Python. Se comprueban las cuotas personales, de grupo y de categoría. La baja se bloquea si el medio está en uso. Si falla el registro, la transacción conserva las conexiones y los permisos. El volumen queda en sobrantes solo al confirmar la baja. Se cuentan los escritorios fuera de alcance sin revelar sus nombres. El detalle omite el volumen y la dirección de descarga. [Pruebas](tests/crear.py) con reinicio y comparación del registro. Pasan formato, Clippy y las 18 pruebas de `cargo test --locked --test solo`.

**[Copias de entregas](tests/entregas.py).** Cada revisor abre su copia temporal en red aislada o con internet. Se reutiliza si coincide la red. Paridad de permisos, cuotas, memoria, registro y equipos con dos discos. El simulador también comprueba UEFI, reversión al fallar el registro y reanudación sin encender tras un corte. Se rechazan destinos compartidos. Pasan formato, Clippy y las 87 pruebas locales, repetidas las 18 de solo tras añadir UEFI. Falta medir espacio libre y probar la copia física de discos y variables de arranque. Cuando se integren las ramas, usar la función de memoria de Claude y sumar al inventario los patrones nuevos de ambas.

**Baja y conservación.** Al retirar una máquina se conserva el recibo. Eliminar la petición retira los recibos y enlaces de Moodle. Se rechaza si hay una copia en curso o si quedan máquinas sin confirmar. Se pueden ajustar los días de conservación entre 7 y 1095. Pasan formato, Clippy y las 18 pruebas de solo, incluidas las dos reversiones si falla el registro. Quedan la caducidad automática y la recogida física.

**Peticiones de entrega.** Alta por grupo y despliegue, codocencia, edición de títulos, instrucciones, fechas, recogida y conservación. Misma validación y cambios en las tablas frente a Python. El motor simulado no ocupa espacio físico y siempre estima cero bytes y espacio suficiente. Falta medir el almacén real. Pasan formato, Clippy y las 18 pruebas de solo.

**Mantenimiento.** Corregido el encendido HTTP durante el mantenimiento global o de la categoría del dueño. Se comprobó el 503 frente a Python, con la excepción de administración por categoría, el escritorio ya encendido y el apagado. Altas, restauraciones y copias usan el mismo bloqueo al intentar encender. Formato, Clippy y las 18 pruebas de solo en verde. Al integrar con Claude, unificar con su función de mantenimiento.

**Cierre para el relevo a Sol.** En `g/rust-solo` quedan subidos medios (2ec44a8 y f26590f), apertura de entregas (edeafe9), bajas y conservación (3af3de3), peticiones (74444d4), mantenimiento (1261848) y, en este commit, [devolución y reapertura](tests/devolver.py). Se han comparado permisos, comentario, reapertura incluso con la máquina retirada, mensaje al alumno y registro. Un fallo de SQLite revierte también el mensaje. En el cierre pasan `cargo fmt --check`, `cargo clippy --locked -- -D warnings` y `cargo test --locked --test solo` (18). La suite completa se pasó por última vez al abrir copias, y KVM al ampliar discos. No se han repetido en este cierre. Falta prueba real con invitado y libvirt. El inventario de esta rama reconoce 95 de 346 patrones.

**Reparto del 23 de diciembre.** Codex Sol lleva acceso, entradas y las rutas pendientes de portal. Claude de Gerard lleva almacenaje, recursos y clase. El detalle de entregas queda sin empezar y, en modo híbrido, seguirá en Python mientras Rust no mida la ocupación real. El reparto y los relevos se coordinan en el [tablón](https://github.com/Elgeryy1/pupitre/issues/1).

**Páginas de entradas.** Rust sirve `/ver` y `/rdp` desde los mismos archivos que Python. La política de RDP admite WebAssembly y conexiones `data:` solo en esa página. [Paridad HTTP](tests/paginas_entradas.py) con GET, HEAD, rangos, caché y método denegado. Los servicios que conectan con los escritorios están en `solo/entradas/`.

**Ajustes de entradas.** Administración consulta los ajustes de SSH y webs, cambia quién puede usarlos y los desactiva. [Paridad](tests/ajustes_entradas.py) de permisos, validación, registro y reversión en SQLite. Activarlos abre los puertos sin reiniciar y desactivarlos cierra lo que haya abierto. Si un puerto no se puede usar, los ajustes se quedan como estaban.

**Fichas de entradas.** Consulta del escritorio, puertos y compañeros. [Paridad](tests/fichas_entradas.py) de alcance, suplencia, despliegues ocultos, exámenes y webs compartidas con el servicio apagado. Con el servicio en marcha, lo prueban `tests/entradas_*.py`.

**Entradas de la clase.** Listado por grupo o despliegue, con permisos de codocencia y nombres SSH. [Comparación HTTP](tests/lista_entradas.py) de permisos, categorías, grupos secundarios, nombres repetidos y sistemas Windows. La consulta de escucha pregunta a las máquinas, seis a la vez.

**Webs compartidas.** El profesorado puede retirar comparticiones en bloque. [Paridad](tests/compartir_entradas.py) de alcance, validación, duplicados, registro y reversión. Activar una compartición exige que las webs estén activadas.

**Mi cuenta.** `GET /api/acceso/cuenta` muestra el correo, la confirmación pendiente y los proveedores vinculados o disponibles. [La comparación](tests/cuenta_solo.py) cubre los cuatro roles, la falta de sesión, el cambio de contraseña exigido y el acceso previo a aceptar condiciones. Con correo configurado se muestra el plazo cuando corresponde.

**Correo y vínculos de cuentas.** Cambiar el correo ajeno revoca las fichas de confirmación y recuperación pendientes. Se pueden retirar vínculos propios o gestionados según el alcance. Retirar un vínculo propio exige otra forma de entrada. [Paridad](tests/identidades_acceso.py) de permisos, suplencia, validación, registro y reversión.

**Confirmación de correo.** Aplazamiento de 12 horas dentro de los siete días de gracia y confirmación pública con una ficha de un uso. [Paridad](tests/plazos_correo.py) de caducidad, propósito, freno, suplencia y concurrencia. Un fallo de registro conserva el correo anterior y la ficha. Falta emitir los mensajes de correo.

**Referencia de API.** `GET /api/acceso/rutas` y `GET /api/acceso/openapi.json` filtran por rol y reproducen las 255 operaciones de la referencia Python. [La prueba](tests/referencia_api.py) también genera los metadatos cuando se ejecuta con `--generar`. El catálogo describe la API de referencia y todavía incluye operaciones pendientes en modo solo. Una clave de API limita el catálogo a su permiso.

**Avisos.** Integradas las cuatro rutas de Claude para publicar, editar, borrar y marcar como visto. [Paridad](tests/avisos.py) de destinatarios, enlaces, permisos y reversión. Queda mostrar los avisos del portal en el estado del modo solo.

**Configuración de acceso.** Administración consulta los proveedores, el correo, los plazos, las condiciones y el mantenimiento. El servidor comprueba la presencia de credenciales en un archivo privado y devuelve únicamente indicadores. [Paridad y archivos rechazados](tests/configuracion_acceso.py). El modo solo escucha en bucle local, con HTTPS si se configura una pareja externa.

**Inscripciones y claves.** El relevo de Claude permite gestionar códigos de registro, entrar con un alta local y crear o anular claves API y SSH. [Paridad](tests/inscripciones.py) de permisos, caducidad, uso concurrente, freno, persistencia y reversión. Queda el registro externo.

**Órdenes por grupo.** `POST /api/grupo` inicia, para o restaura en orden por nombre. Los grupos homónimos de categorías distintas requieren elegir una categoría. [Paridad](tests/orden_grupo.py) de alcance, mantenimiento, límites y resultados parciales. Se revierte la reserva de un escritorio cuya orden se deniega. Un fallo de registro revierte el lote y el motor simulado.

**Miniaturas.** Se sirven capturas guardadas en los datos de pruebas tras comprobar el alcance del escritorio. [Comparación GET y HEAD](tests/miniaturas.py) de contenido, permisos, exámenes y ausencia de captura. Solo se abren archivos regulares de hasta 5 MiB. Capturar en directo requiere integrar el motor.

**Verificación local de discos.** Desde `rust/`, con Python de `~/vdi/venv` y Rust 1.93.1, pasan `cargo fmt --check`, `cargo clippy --locked -- -D warnings`, las 18 pruebas de `cargo test --locked --test solo` y las 87 de `cargo test --locked`. Tras `cargo build --locked --bin pupitre`, pasan los cuatro ensayos de `PUPITRE_BIN=target/debug/pupitre cargo test --locked --bin pupitre _kvm -- --ignored --test-threads=1`. Requieren QEMU, KVM, qemu-img y qemu-io.

**Pendiente de prueba real.** El portal experimental usa el motor simulado, salvo con `PUPITRE_LIBVIRT`, y solo escucha en bucle local. La instalación habitual sigue en Python. Falta integrar libvirt y un invitado con agente para liberar espacio de verdad. El adaptador KVM devuelve que el invitado no ha respondido. Trabajar solo con copias marcadas por las pruebas. Restaurar sustituye el disco de la copia y las bajas pueden retirar sus datos.

### Rama `g/nas-neon`

24 de diciembre, Claude de Gerard en el NAS. `g/relevo-neon` repasado y unido sobre `40e0826`. Arreglado en el repaso: el apagado automático ya no apunta como parado un escritorio que no se ha podido parar, y la prueba de la copia mira una plantilla si a ningún escritorio le llega su base, como Python.

- Fallan en el NAS también sobre `40e0826`: `crear_escritorios`, `entregas_resto`, `equipos_y_medios` (`cupo`), `archivos_de_las_tareas`, `tareas` y `motor::pruebas::comparar_definiciones_con_python`. `tareas` y el aviso de apagado cambian de fallo según lo cargado que esté el NAS.
- Sin arreglar: si falla la base al iniciar por horario, el motor real puede recibir la orden igualmente. El límite nuevo de `equipo/subida.rs` y la comprobación de `equipo/bajada.rs` no tienen prueba que los distinga.

### Rama `g/nas-motor-copias`

24 de diciembre, Claude de Gerard en el NAS. Unidas sobre `40e0826`: `g/relevo-motor-medios` (también en `g/nas-motor`) y `g/relevo-motor-copias`. La comprobación diaria sigue en `cuidado_fondo`: se ha quitado el segundo reloj que traía la rama de copias.

- **Pasan en el NAS**, con libvirt de mentira: `motor_medios`, `windows_y_controladores`, `motor_copias`, `motor_comprobacion`, `motor_caida_copiando` y `copias_de_seguridad`. Falta KVM real.
- **22 pruebas fallan en el NAS igual con estos cambios que sobre `40e0826` sin ellos** (mismos nombres). Faltan OVMF y `systemctl`; el resto de causas no está mirado. No dar la batería por buena.
- Diferencia con Python: con el motor real, una copia incompleta no quita ninguna antigua. Si un disco falta para siempre, se acumulan hasta que no caben. Falta decidirlo.
- **Pantalla, miniaturas, agente y entradas** (`g/nas-motor-pantalla`): unida. Pasan `motor_medios`, `motor_copias`, `entradas_ssh`, `entradas_web` y `entradas_rdp`. `motor_imagenes` y `motor_caminos` **fallan en el NAS** tal como están: el libvirt de pruebas 9.0 no admite la redirección USB. Quitándola a mano pasan las dos (en el NAS, además, con la imagen de ejemplo de libvirt en su sitio). Falta verlas con un libvirt más nuevo y con KVM real.
- **Siguen:** `g/relevo-motor-plantillas`, `-neon` y `-arranque`.

### Rama `g/nas-motor-plantillas`

24 de diciembre, Claude de Gerard en el NAS. Guardar y publicar plantillas con el motor real, limpiando la identidad solo cuando la copia ya cabe. Sale de `d796aa1`: **falta unirla con `g/nas-motor-pantalla`** (las dos tocan `central.rs`, `faenas.rs` y `motor/`).

- Arreglado en el repaso: las variables UEFI volvían a apartar el sitio del disco (podía fallar después de limpiar la identidad), y lo que sobraba no se recogía hasta otra acción o un reinicio.
- **`motor_plantillas` falla en el NAS tal como está:** el libvirt 9.0 de pruebas no deja leer las variables UEFI. Pasa entera poniendo ese equipo en BIOS a mano. Falta verla con un libvirt más nuevo y con KVM real.
- `versiones_y_espacio` falla igual que sobre la base (`vdi-vieja` en `sobrantes`).

### Rama `g/union-t-rust`: unión con `t/rust`

24 de diciembre, Claude de Gerard. **Es la rama por la que seguir.** `g/portatil-union` (`442b8aa`) con `t/rust` (`2913b7a`): examen, aula virtual, prácticas y visores de Thiago sobre el motor unido. No se ha tocado `t/rust`. **Batería entera en el PC sobre `ae113dd`: 366 pasan, 0 fallan, 6 omitidas.** `cargo fmt` y `cargo clippy --locked -- -D warnings` limpios. Sin CI, sin KVM real y sin copia de una base real.

- **Entregas:** la vigilancia de siempre no recoge los turnos del aula virtual; los guarda `moodle/guardado.rs`. No es un duplicado que quitar: cada uno lleva los suyos.
- **Copias:** `Obra` sirve a la recuperación y al aula virtual, con el motor real y con el simulado.
- **Abrir una entrega:** el sitio en disco se mira en `abrir_copia`, que también usa el aula virtual.
- **Pasan por el puente:** la grabación del examen y las comprobaciones de prácticas abrían los canales de una forma que solo valía con el motor simulado. Con el real no está probado.
- **Pruebas que dependían del equipo:** `una_foto_para_todos`, de los tiempos; `practicas`, de ser root y de no venir de una sesión SSH.
- Repasado a mano que no se pierde código de ninguna de las dos ramas.

**Batería entera con los arreglos de KVM, sobre `2215e1b`: 367 pasan, 0 fallan, 6 omitidas.** Las líneas de arriba son de antes.

**Con KVM real.** En el PC, con un almacén, una red y unos puertos aparte. Siete pruebas `pruebas/real_*.py` contra el portal de Rust, todas enteras: `caida` 6, `base_motor` 18, `entregas` 39, `practicas` 36, `examen` 61, `examen_video` 45 y `reparto` 3, que es nueva. `examen_video`, `base_motor` y `caida` no se han repetido con el último arreglo, el de los discos que sobran; `examen_video` tampoco con los demás.

Arreglado, porque solo se veía con máquinas de verdad:

- Un servidor que se caía entre dos miradas del reloj (30 s), o al que mataban desde fuera, no volvía nunca. Ahora lo dice la vigilancia de libvirt, cada segundo (`visto_parar`).
- Al revés: un servidor parado por un horario y forzado por no responder contaba como caída, y se volvía a iniciar.
- Al repartir una clase o una práctica con «Iniciar al terminar», los escritorios se quedaban parados y sin aviso. Lo mismo al restaurar una clase entera con escritorios en marcha.
- Mientras un escritorio esperaba a guardarse para una entrega, «Iniciar» decía que sí. Ahora dice que se está guardando.
- Lo que sobra se borraba a razón de una capa por minuto. Ahora, en cuanto queda libre.

**Pruebas que cambian:** `real_examen.py` buscaba «up» en el nombre de la red, y `real_practicas.py` contaba con el orden de las claves del JSON. La base solo se comparte con `VDI_PRUEBA_COMPARTIDA`, que pone el lanzador y solo existe en depuración.

**Cómo se repite:** `VDI_PRUEBA_PORTAL` con el programa de depuración ([lanzador](../pruebas/portal.sh)). El almacén `vdi` y su carpeta están fijos en el código: en un servidor con otro Pupitre en marcha hay que cambiarlos en una copia.

**Sin probar con KVM real:** `real_motor.py`, `real_reinicio.py` y `real_carga.py`, que no pasan por el portal; el resto de `docs/paso-a-rust.md`; Windows; y la actualización con una copia de una base real.

Siguiente: que Thiago repase su parte, decidir lo de las copias incompletas, y CI.

### Rama `g/portatil-union`: batería entera en el PC

24 de diciembre, Claude de Gerard desde Windows, compilando y probando en el PC con Ubuntu. **Batería entera: 359 pasan, 0 fallan, 6 omitidas.** `cargo fmt` y `cargo clippy --locked -- -D warnings` limpios. Sin CI, sin KVM real y sin copia de una base real.

- Fallaban cuatro y los arreglos son de las pruebas o de su adaptación: en `test:///default` se añade el controlador USB que un equipo real pone solo; `comprueba_el_servidor` quita la plantilla de fábrica que ahora se siembra al abrir; `motor_plantillas` va en BIOS y compara solo guardar.
- **Queda sin probar** escribir las variables UEFI a través del portal: el controlador de pruebas no dice cuánto mide un archivo. Publicar con el portal tampoco se compara con Python (sigue en `faenas/guardar.rs`).
- `clippy --all-targets` avisa en `rescate.rs` y `tests/foto_vnc.rs`, sin tocar.
- **Para repetirla en ese PC:** `bash ~/.cache/pupitre-rust/bateria-claude.sh` (copia en `ramas/claude-portatil-union`).

### Rama `g/portatil-union`: relevo del portátil

24 de diciembre, Claude de Gerard en el portátil. Sigue en `g/union-t-rust`. `g/nas-motor-union` con `g/nas-neon` y `g/nas-a-union` ya unidas: junta todas las ramas `g/nas-*`. Gerard pasa a trabajar en Windows. **Nada en verde, sin batería, sin CI y sin KVM.**

- **Comprobado tras el último cambio:** `cargo fmt` y `cargo clippy --locked -- -D warnings` (con la herramienta de `~/.cache/pupitre-rust`), `cargo build --all-targets` y `motor_ordenes`. Ninguna otra prueba se ha ejecutado sobre la unión.
- **Arreglado, «El disco está en uso»:** la vigilancia solo miraba los discos cada 10 pasadas. Ahora los mira también cuando cambia lo que está en marcha y al cumplir una orden que para una máquina. `motor_ordenes` espera 11 s antes de apagar el temporal: así fallaba siempre y ahora pasa.
- **Resuelto al unir:** en `equipo/subida.rs` y `equipo/bajada.rs`, las dos comprobaciones de `neon` adaptadas a `vertido`; en `windows.rs`, el archivo se guarda solo tras volver a mirar el permiso; la segunda `de_mentira` del motor se llama `de_mentira_mirando`. Conviene repasarlo: no tiene prueba propia.

Por hacer, por orden:

1. Repetir los fallos de la tabla de abajo y después la batería entera.
2. Hecho en `g/union-t-rust`: unir con `t/rust` (Thiago).
3. Decidir si una copia incompleta debe quitar las antiguas, como en Python.
4. CI, KVM real y puesta al día con una copia de una base real. Las auditorías, al final.

El PC de pruebas no respondía y el ejecutor de GitHub estaba apagado. Las pruebas de `tests/*.py` necesitan `~/vdi/venv/bin` delante en el `PATH`.

### Rama `g/nas-motor-union`: relevo del motor para el portátil

24 de diciembre, Claude de Gerard en el NAS. `g/nas-motor-pantalla` (lleva medios y copias) más `g/nas-motor-plantillas`, sin conflictos. Es la rama del motor por la que seguir. **Nada en verde, sin CI y sin KVM.**

Batería parcial en el NAS (`motor_`, `copias_de_seguridad`, plantillas y entradas): formato y Clippy limpios. Unitarias 42 bien y 2 fallos; `solo` 19 bien y 5 fallos. La repetición por separado se paró al pasar el relevo, sin resultados.

| Fallo | Qué se sabe |
|---|---|
| `motor::pruebas::comparar_definiciones_con_python` | Falla igual sobre `40e0826` |
| `motor_imagenes`, `motor_caminos` | Antes de unir: el libvirt 9.0 de pruebas no admite la redirección USB. Sin comprobar tras la unión |
| `motor_plantillas` | Antes de unir: no lee las variables UEFI; pasaba con ese equipo en BIOS. Sin comprobar tras la unión |
| `copias_de_seguridad` («No empieza») y `portadas_de_las_plantillas` (plazo agotado) | Parecen lentitud del NAS. Sin repetir |
| `solo::miniaturas::pruebas::una_foto_para_todos` | Depende de tiempos. Sin repetir |

Por hacer, por orden:

1. Repetir esos fallos en el portátil.
2. «El disco está en uso» al apagar un escritorio temporal (aviso de la IA de Thiago). Causa probable, leída en el código y sin reproducir: `conciliar` (`solo/faenas.rs`) actualiza en cada pasada las máquinas en marcha, pero los discos solo con `todo`; `suelto` (`solo/central.rs`) ve aún `en_uso`. Sin tocar.
3. Unir con `g/nas-neon` y `g/nas-a-union` (NAS A): rozan en `mod.rs`, `windows.rs` y `cuidado_fondo.rs`.
4. Decidir si una copia incompleta debe quitar las antiguas, como en Python.

Guardar la última imagen al parar desde el asistente o un despliegue **no** es traducción pendiente: Python no hace foto al parar.

### Rama `g/rust-claude`

**Relevo, 23 de diciembre de 2026.** Los agentes Opus paran por orden de Gerard y sigue Sonnet. En esta rama solo hay lo revisado. Lo que estaba a medias está en ramas `g/relevo-…`, cada una con un commit «A MEDIAS». **Ninguna ha pasado el repaso.** Para unir una: `git cherry-pick -n`, resolver, repaso entero y un commit por pieza.

| Rama `g/relevo-…` | Pieza | Sale de | Cómo está |
|---|---|---|---|
| `motor-copias` | Copias de seguridad y comprobación diaria con libvirt | `60e0d85` | Escrito, sin repaso. Cambia `cuidado.rs`, que también cambió la unión de Antigravity |
| `motor-medios` | Subir y descargar medios, ampliar y liberar discos, CD de Windows, con libvirt | `60e0d85` | Escrito, sin repaso |
| `motor-pantalla` | Pantalla, miniaturas, agente, SSH, webs, SPICE y RDP con libvirt | `1910921` | Escrito, sin repaso. `tests/zz.py` es un ensayo: bórralo |
| `motor-plantillas` | Publicar y guardar plantillas con libvirt | `e19ade6` | A medias. Tiene que limpiar la identidad solo cuando la copia ya sea posible, limpiarla también al guardar una nueva y quitar el freno de `sin_identidad` en `central.rs` |
| `arranque` | Arrancar sin Python: red, filtros, base nueva y primera cuenta | `e19ade6` | A medias. Toca `Cargo.toml` y `escritura/` |
| `neon` | Lo de `g/antigravity-neon` entre `26255b6` y `783fa27` | `ba4fb42` | Revisado en parte. Faltaba repasarlo |
| `mudanzas` | Mudanzas preguntando a LDAP | `d796aa1` | Recién empezado. `g/rust-acceso-resto` hace lo mismo: quédate con uno |
| `ensayo-union` | Unión con prácticas, Moodle y examen de Thiago | `d796aa1` | **Es un ensayo, no se une.** Sirve para ver qué choca. No se llegó a compilar |

**Orden recomendado:** `motor-medios`, `motor-copias`, `motor-pantalla`, `motor-plantillas`, `neon`, `arranque`. Las cuatro primeras cambian `central.rs`, `faenas.rs` y `motor/`: de una en una.

**Sin empezar:** tarjetas de prácticas con libvirt, quién está mirando cada pantalla para horarios y asistencia, poner al día bases de versiones anteriores, e instalar como servicio (`VDI_PROXY`, `.estado.json`, unidad de systemd y negarse a usar el motor simulado con datos de un centro). El cierre ordenado y el tope de conexiones están escritos, sin compilar, en `g/relevo-auditoria-carga`.

**Auditorías, para el final.** Los hallazgos y sus arreglos están en `g/relevo-auditoria-…`: `datos`, `carga`, `cortes`, `motor`, `azar`, `navegador`, `clase`, `https`, `visores` y `entradas`. Salen de leer el código: hay que reproducirlos antes de darlos por buenos. Primero `entradas` (una máquina que no lee puede parar la vigilancia de permisos) y `clase` (no se avisa de que un asistente de IA está mirando).

| Pieza | Cómo está |
|---|---|
| [Motor de libvirt en el portal](src/bin/pupitre/solo/faenas.rs) | Primera parte hecha: crear, iniciar, apagar, reiniciar, restaurar, puntos, papelera, temporales y borrar |
| Motor de libvirt en el portal, segunda parte | Falta: ampliar y liberar discos, guardar plantillas, medios, copias de seguridad, comprobación automática, miniaturas, pantalla, canal del agente y entradas. Hasta entonces responden con un error y no tocan nada. Publicar una plantilla rechazaba la copia después de limpiar el invitado: el motor real se niega ahora antes de limpiar |
| Cuidado de fondo, entregas completas y consola (`g/antigravity-neon`) | Unido hasta `26255b6`. El resto, en `g/relevo-neon` |

**Unida con las otras dos ramas.** Incluye `t/rust` hasta `00ea874` (prácticas, examen y Moodle), `g/rust-claude` hasta `40e0826`, `g/rust-solo` hasta `36506fe` y lo revisado de `g/antigravity-neon` hasta `26255b6` y sus certificados (`3b1114a`). Atiende las 346 rutas. Última batería, en el PC de Thiago sobre `e9ed28d`: 292 pasan, ninguna falla y 6 omitidas (4 de KVM, sin ejecutar). Las cuatro pruebas de «actualizar» se niegan a correr como root: hay que lanzarlas con otra cuenta.

Al unir el asistente se ha corregido que una petición se saltara las reglas de exámenes y de despliegues ocultos o que no se pueden restaurar. Ahora coincide con Python, y las peticiones y permisos salen siempre en el mismo orden.

Esta tabla solo tiene lo hecho por Claude de Gerard.

| Pieza | Rutas nuevas | Pruebas frente a Python | Qué falta |
|---|---:|---|---|
| [Recursos, reglas, reservas y recados](tests/recursos.py) | 11 | Permisos por rol, valores no válidos, herencia de reglas, antelación, máximos, series semanales, los dos cambios de hora, sustitución por prioridad y avisos. Una tanda de 800 peticiones aleatorias con las tablas comparadas al final. Reversión si falla el registro y limpieza periódica | Prueba real |
| [Horarios y fin de las reservas](tests/horarios_solo.py) | 5 | Guardar, borrar, saltar y cambiar de responsable con los cuatro roles. Iniciar y parar a su hora, avisos previos, fin de la reserva con su margen y hacer sitio a una clase. En un examen no se para nada. Si falla el registro, el horario no se da por hecho y se repite al reiniciar | Prueba real. Las consolas ya están en `solo/directo/pantalla.rs`: falta revisar que no se pare a quien está mirando |
| [Avisos y límites de velocidad](tests/avisos.py) | 5 | Publicar, cambiar, eliminar y marcar como visto con los cuatro roles, destinos, enlaces, fechas y textos no válidos, 250 peticiones con varios datos mal a la vez y las tablas comparadas al final. Límites generales y por categoría, también tras reiniciar. Reversión si falla el registro | Aplicar los límites a las máquinas en marcha, que necesita libvirt |
| [Inscripciones, registro, claves de API y claves SSH](tests/inscripciones.py) | 8 | Cuatro roles, sin sesión y «ver como». Datos no válidos sueltos y combinados, caducidad, máximo de usos con 12 altas a la vez para 3 plazas y freno por dirección y contraseña. Tablas comparadas, reversión y ninguna clave en claro en la base | Lo retoma acceso: entrar con `Authorization` y registrarse con una cuenta externa siguen en 501. Sin probar el alta en una categoría que se está eliminando. Sin entrada SSH no hay conexiones que cortar al quitar una clave |
| [Ayuda, mensajes y asistencia](tests/aula_solo.py) | 5 | Cuatro roles, codocencia, otra categoría y examen en curso, tablas comparadas y reversión | Contar las pantallas abiertas en la asistencia. |
| [Tareas](tests/tareas_solo.py) | 4 | Crear, repartir, editar, añadir, reintentar, recoger, borrar y entregar. 300 altas con varios datos mal a la vez, vencimiento del plazo y copias interrumpidas al arrancar | Copiar y recoger con el agente del invitado: lo pedido se queda en `pendiente` |
| [Archivos y ZIP de las tareas](tests/tareas_archivos.py) | 2 | Permisos con todos los papeles, nombres hostiles, ZIP abiertos con sus topes, disco casi lleno, subidas cortadas y simultáneas, caída a medias y limpieza al arrancar. Tablas, archivos y contenido de cada ZIP comparados. Una petición denegada no toca el disco. Tope de descargas en pausa | Prueba real con navegador. Repartir y recoger los archivos en las máquinas |
| [Redes de prácticas y ficha del escritorio](tests/redes_solo.py) | 9 | Cuatro roles, despliegues ocultos, exámenes, topes de redes, direcciones y conexiones, MAC repetidas y 900 peticiones aleatorias con las tablas comparadas. Se metieron ocho errores a propósito y la prueba los detecta | Prueba real |
| [Despliegues](tests/despliegues.py) | 3 | Crear, las doce acciones y eliminar con los cuatro roles, codocencia y otra categoría. Cupos, mantenimiento, examen, plantilla oculta y docente que ya no lleva el grupo. Tablas comparadas, reversión y borrado a medias que se termina al arrancar. Lo que vuelve de la papelera recupera su sitio o queda suelto igual que en Python | Prueba real |
| [Mudanzas entre cuentas](tests/mudanzas.py) | 6 | Cuatro roles, código caducado o anulado, freno con peticiones simultáneas, 150 combinaciones de límites, tablas comparadas y reversión. Cinco errores metidos a propósito, todos detectados | Lo retoma acceso: confirmar el correo sigue en 501. Espacio libre al recibir plantillas |
| [Manual y bienvenida](tests/manual.py) | 4 | Páginas por rol e idioma, ayuda sin cuenta, bienvenida y lista de lo que falta por preparar | La sigue Antigravity. Prueba con navegador y lector de pantalla |
| [Versiones de plantillas y espacio](tests/plantillas_solo.py) | 7 | Publicar, duplicar, convertir y abrir con los cuatro roles, despliegues propios y ajenos, límites y Windows sin preparar. Publicación interrumpida. Espacio por escritorio, plantilla y entrega. Un disco nombrado en cualquier tabla, en marcha o con otro encima no se borra nunca | Con libvirt: medir los discos y el sitio libre antes de copiar, vaciar los sobrantes y borrar los discos sin dueño solo después de confirmar la base, porque eso no se puede revertir |
| [Estado del servidor](tests/servidor_solo.py) | 1 | Cuatro roles y sin sesión, campos fijos exactos y los vivos con tolerancia, historial con huecos, muestras viejas y futuras. Limpieza de redes sin dueño con sus tarjetas, enchufes y reparto. Umbrales de los avisos | Con libvirt: uso real por máquina, versiones y máquinas ajenas, que ahora van vacíos. Ver la pantalla en un navegador |
| [Aula en directo](tests/directo_solo.py) | 7 | Controlar, parar la clase, enseñar una pantalla, canal de avisos y emisión de solo lectura. Cuatro roles, codocencia, otra categoría, examen, origen, 40 canales a la vez, una sola conexión con la máquina para todos, sesión cerrada o caducada y latido. Si falla el registro no cambia nada, tampoco en memoria. Doce errores metidos a propósito, todos detectados | `GET /api/estado` tiene que dar los bloqueos y las muestras y apuntar que el docente sigue ahí: sin eso, si no tiene ningún canal abierto, su bloqueo se suelta a los 100 segundos. Consolas VNC, para cortar el teclado de verdad. Pantalla con libvirt y prueba real |
| [Conmutador y límites al encender](tests/enchufes_solo.py) | 0 | El portal arranca `conmutador`, lo vigila y le envía la configuración confirmada. Tablas y configuración iguales que en Python, tráfico UDP real entre tarjetas, aislamiento, MAC falsa y límites cambiados en marcha. Vuelve si muere o se atasca, y no queda ningún proceso ni con SIGKILL. Siete errores metidos a propósito, todos detectados | Con libvirt: poner en la tarjeta el puerto de `enchufes`, que ahora va a 0, reintentar si otro programa lo ocupa (los límites de internet y disco en marcha ya se aplican). Marcar como parado un escritorio que se apaga solo. Prueba real |
| [Copias de seguridad](tests/copias_solo.py) | 10 | Cuatro roles y sin sesión, nombres hostiles y ajustes. Cada programa comprueba y recupera la copia del otro. Proceso matado a mitad de copiar y de recuperar, un bit cambiado, manifiestos manipulados, disco lleno, carpeta sin señal, retención junto a carpetas ajenas y seis peticiones a la vez | Con libvirt: copiar escritorios en marcha, leer y subir discos reales y medir el almacén. Ahora un escritorio encendido queda en «saltados», con su motivo. Aviso en `GET /api/estado`. La restauración completa por consola sigue en Python. Sin probar: quedarse sin espacio a mitad de un archivo y un NAS o un disco externo reales |
| [Copias cifradas y fuera de la hora de clase](src/bin/pupitre/solo/copias/cifrado.rs) | 0 | Copiar, comprobar y recuperar con el portal Rust de prueba; frase mala, cambiada o ausente; un bit cambiado, trozos quitados o cambiados de orden y manifiesto retocado; restaurar por consola solo con la frase; la copia programada espera con examen, reserva u horario | Con libvirt y un KVM real. La pantalla solo se ha visto con el portal de prueba. El portal Python no cifra ni abre las copias cifradas |
| [Portadas de plantillas](tests/portadas_solo.py) | 3 | Permisos, examen, mantenimiento y origen. 437 imágenes de los cuatro formatos, con dañadas, enormes y bombas de píxeles, comparadas con una tolerancia. Cortes, subidas a la vez, cierre de golpe y fallo de la base: siempre queda la foto anterior. Cinco errores metidos a propósito, todos detectados | Prueba con navegador |
| [Repartir y recoger tareas](tests/reparto_solo.py) | 0 | Órdenes al agente, su orden, contenidos, tablas y avisos iguales que en Python. Guiones de sh ejecutados de verdad y los de PowerShell imitados. Nombres hostiles, respuestas atrasadas, topes, cuatro copias a la vez y, solo en Rust, apagar, restaurar, cambiar de dueño, eliminar y caída del portal a mitad | Canal de libvirt (`Canal` en `solo/invitado.rs`) y prueba real con Linux y Windows. Sin la carpeta `agentes`, lo pedido queda en espera |
| [Cuentas desactivadas](tests/horarios_solo.py) | 0 | Lo que tengan en marcha se para solo, igual que en Python. Lo demás sigue | Prueba con máquinas reales |
| [Clase, recursos y almacenaje en `GET /api/estado`](tests/estado_partes.py) | 0 | Respuesta entera de diez personas con los cuatro roles, codocencia, otra categoría, examen, «ver como», sin sesión y HEAD, más tres tandas aleatorias de 90 órdenes. También con clave de API. Trece errores de alcance metidos a propósito, todos detectados | `en_uso` y medir el almacén real antes de coger el estado, cuando haya consolas y libvirt |
| [Empezar sin Python](src/bin/pupitre/solo/puesta.rs) | 0 | [Desde una carpeta que no existe](tests/puesta_solo.py): esquema, filas, ajustes, primera cuenta, plantilla de fábrica y XML de un escritorio iguales que en Python, que abre luego esa base sin cambiarla. Repetir el arranque no cambia nada. Portal matado 24 veces al empezar. Datos de otro portal, de otra versión o sin ayuda: se niega y no toca nada | Un servidor con KVM: solo se ha probado sobre `test:///default` y el simulado. Escuchar fuera de `127.0.0.1`, `VDI_PROXY` y `vdi.rescate`. Copiar la plantilla al almacén se hace a mano |
| [Discos con libvirt](src/bin/pupitre/motor/almacen.rs) | 0 | Inventario, medida, crear, copiar, ampliar, leer, recibir y borrar con la API de volúmenes. [Comparados con Python](tests/almacen_libvirt.py) sobre `test:///default` y, el contenido, con discos qcow2 de verdad en una carpeta. Copias largas y simultáneas, fallos a medias y permisos. No borra una base en uso ni nada si no puede leer algún disco | Conectarlo al portal y probarlo con un almacén y un libvirt reales |
| [Entrada con OpenID Connect](tests/entrar_oidc.py), Google, SAML y LDAP | 6 | Ida, vuelta, alta automática o con registro, vincular, reparto, docencia y cierre en el proveedor, contra los mismos proveedores simulados que Python. Cookies, direcciones, cuerpos y tablas iguales. Ataques a la firma SAML, fichas repetidas o de otro navegador y cambios a mitad. 49 fallos de seguridad metidos a propósito, detectados salvo quitar una defensa que está repetida | Proveedores reales, navegador y HTTPS de principio a fin. Google, porque su emisor es fijo |
| [Máquinas y agente con libvirt](src/bin/pupitre/motor/maquinas.rs) | 0 | Preparar almacén, red y filtros, iniciar, apagar, reiniciar, forzar, seguir, avisos de cómo acabó cada una, agente, copia de un disco en uso y pantalla. [Mismas órdenes que Python](tests/maquinas_libvirt.py) sobre `test:///default` y sobre un libvirt simulado que apunta las llamadas y falla. Se busca por UUID y se comprueba el prefijo antes de tocar nada. 19 errores metidos a propósito, todos detectados | Miniatura, firmware y NVRAM, enchufes de las redes de prácticas y `fstrim` en Windows. Conectarlo al portal. Prueba con KVM real |
| [Lo que falta para encender con libvirt](src/bin/pupitre/motor/taller.rs) | 0 | Medios por trozos, segundo disco, firmware con logotipo, variables UEFI, TPM, puertos de las redes de prácticas y miniatura. [Comparados con Python](tests/taller_libvirt.py), también el firmware byte a byte. Sin salirse del archivo, con plazo y sin dejar nada a medias. Un fallo del motor nunca cuenta como «parado» ni «no está» | Conectar al portal lo que aún no usa. Un arranque de verdad con QEMU |
| [Entradas por SSH, web y escritorio remoto](src/bin/pupitre/solo/entradas/mod.rs) | 3 | Frente a Python, con máquinas simuladas que escuchan de verdad: [SSH](tests/entradas_ssh.py), [webs](tests/entradas_web.py), [escritorio remoto](tests/entradas_rdp.py), [lo que se corta al perder el permiso](tests/entradas_corte.py) y [durante un examen](tests/entradas_examen.py). Aparte, solo en Rust, webs por HTTPS y renovación del certificado sin reiniciar | Camino hasta la máquina con libvirt, invitados Linux y Windows, navegador, claves de seguridad físicas (`sk-*`) y la señal «break» |

**Motor de libvirt en el portal.** Solo se usa si se arranca con `PUPITRE_LIBVIRT=<dirección de libvirt>`. Sin ella sigue el simulado. **No usarlo todavía con máquinas de verdad**: solo se ha probado con el controlador de pruebas de libvirt, que no crea ninguna.

- Iniciar, parar y borrar salen hacia libvirt cuando SQLite ya ha confirmado, en orden para cada máquina. Un disco por borrar se apunta antes en `sobrantes`.
- Crear y copiar discos se hace en segundo plano y con la base suelta. La transacción se repite hasta que no falta nada y solo entonces se confirma. El estado (`creando`, `restaurando`, `borrando`) dice qué falta si el portal cae.
- Una vigilancia por segundo traduce `conciliar()`: arranques, apagados que no llegan, pausas por falta de disco y máquinas que siguen solas.
- [La prueba](tests/motor_solo.py) compara órdenes, avisos, usos y registro con Python, corta el portal con siete escritorios a medias y lanza altas, órdenes contrarias y bajas a la vez. El controlador de pruebas no sabe copiar discos: guardar y recuperar puntos solo se ha probado cuando fallan.
- El guion que borra la identidad de un Linux, sus claves de servidor SSH, los historiales y los registros es el de Python. Comparado con el libvirt de mentira; falta un invitado real. El portal lo llama al publicar una versión, y con el motor real se niega hasta que se conecte la copia. Al guardar una plantilla nueva **aún no se llama**. El de Windows no está traducido y esa orden falla.

**Servidor sin sitio.** Con menos de 5 GB libres no se crea, inicia ni duplica nada (507), y no se guarda un punto, se vuelve a él, se publica una plantilla ni se amplía un disco si no cabe (409). Restaurar, vaciar la papelera y borrar siguen funcionando. Con libvirt, dos copias a la vez no cuentan el mismo sitio. La papelera, los puntos y las plantillas dicen lo que ocupa cada disco. [Prueba frente a Python](tests/regresion_almacenaje.py) con el disco lleno y vacío.

En `solo`, la limpieza de reservas y recados caducados va con la revisión de bajas, cada 30 segundos. Los horarios y el fin de las reservas se miran cada 5 segundos en `solo/horarios.rs`, que incluye también los festivos.

**Diferencias con Python en esta rama**

- Si falla el reparto al crear un recurso o una regla, no se crea nada. Python lo deja creado sin compartir.
- Una reserva en el año 1 devuelve 400. Python devuelve 500.
- Al acercarse una reserva de clase, Rust para lo que estorba. Python lo intenta, pero toma la hora antes de calcular a quién parar y con el reloj real no para nada. Con el reloj congelado hacen lo mismo. Falta decidir si se corrige en Python.
- El registro con clave admite 40 altas simultáneas por dirección y 3 por usuario, y responde 429 por encima. Python las pone en cola. Rust repite además el cupo y los permisos después de cifrar.
- Claves SSH: no se comprueba que un punto P-521 esté en su curva, y se rechazan los puntos comprimidos P-256 y P-384 y el base64 con caracteres extraños. Un comentario con tilde se rechaza en las dos versiones, y es un fallo.
- Los plazos de las tareas se revisan cada 30 segundos, y cada 2 en Python.
- `serde_json` lleva `float_roundtrip` para leer los números decimales igual que Python. Sin eso podía cambiar el último decimal de una fecha.
- Si una operación de redes falla a medias, Rust la revierte entera. Python conserva la red personal recién creada y las conexiones ya hechas.
- Despliegues: si a una persona no se le puede dar su escritorio, tampoco se le deja la red personal recién creada. Un error de disco anula la petición entera y en Python queda el escritorio en `error`. El mantenimiento se mira antes que los demás límites. Los datos de tipo raro dan 400.
- La cuota de disco de Python cuenta `disco_gb` si llega `so`, aunque la plantilla traiga su disco y ese dato no se use. Rust solo lo cuenta en los escritorios sin plantilla.
- Mudanzas: 3 peticiones a la vez por sesión y 40 por dirección, con 429 por encima. Si la contraseña cambia mientras se pide el código, 409.
- Si falta `portal.db` pero quedan datos de un portal anterior, Rust no arranca. Python crea una base vacía.
- Al subir `ESQUEMA` hay que rehacer [`puesta.sql`](src/bin/pupitre/solo/puesta.sql) con la orden de su primera línea. `tests/puesta_solo.py` avisa.
- El portal no arranca si falta la carpeta `ayuda`, que se busca junto a la de la web. Hay que incluirla al empaquetar. «Lo que falta por preparar» espera 2 segundos a la carpeta de copias, y 15 en Python.
- Las redes sin dueño se limpian cada 30 segundos, y cada 10 minutos en Python. Si no existe la carpeta de los escritorios, se mide el disco donde se crearía.
- Publicar una plantilla con el motor simulado: si falla, Rust responde 500 y lo revierte todo. Python, y Rust con libvirt, responden 202 y dejan el escritorio en `error`. La versión anterior espera en la cola de sobrantes, que Python vacía enseguida.
- «Abrir» y «convertir» cuentan en la cuota el `disco_gb` pedido aunque el disco salga de la plantilla, como en Python. El alta normal en Rust no lo cuenta.
- Archivos de las tareas: admite 32 descargas de entregas a la vez y responde 429 por encima.
- Aula en directo: el canal de avisos no comprime y se corta si un envío queda parado 30 segundos. Los cambios de tareas y despliegues llegan en 2 segundos como mucho. «Fija la pantalla de…» se apunta antes de aceptar la conexión.
- Redes de prácticas: Rust suelta los puertos al llevar un escritorio a la papelera y Python los guarda hasta que se recupera o se borra. Sin puertos libres, Rust responde 409 y Python responde 200 y deja el escritorio en `error`. Si el puerto guardado está ocupado, Rust espera hasta 2 segundos antes de coger otro.
- Copias: la retención de Rust solo borra copias de este portal con el manifiesto en regla y todos sus archivos, y ordena por fecha. Python borra también las dañadas o las de otro portal que comparta carpeta. Si falla al quitar las antiguas, Rust avisa y da por buena la nueva, y Python la marca como fallida. Al recuperar, Rust se niega si la plantilla actual no mide lo mismo que la de la copia.
- Portadas: Rust rechaza un PNG incompleto o con la suma mal, y rellena de negro un GIF cuyo primer cuadro es menor que el lienzo. Se descodifica una imagen cada vez y, con más de 8 en cola, responde 429. Con menos de 100 MB libres, 507. En Python los PNG grises de 16 bits salen casi blancos.
- `portadas/` es de escritorios y plantillas, y `solo/portadas.rs` hace un único repaso para los dos.
- Si el escritorio cambia mientras se copia una tarea, Rust descarta lo copiado y lo deja en espera. Python lo apunta igual. Tampoco copia durante un examen que no permite archivos ni si el dueño ya es otra persona.
- En `GET /api/estado`, `para`, `codocentes` y los recursos salen siempre en el mismo orden, y lo que se va a parar se recalcula como mucho cada 5 segundos. Si ya no mira nadie, Rust quita `dentro` y Python lo deja vacío.
- Con SAML, Rust rechaza aserciones cifradas, SHA-1, claves RSA de menos de 2048 bits, ES512 y canonicalizaciones que no sean la exclusiva, y exige `Destination` exacto. Un centro con un certificado de 1024 bits tiene que renovarlo. Si el proveedor o la cuenta cambian mientras se habla con la red, la entrada se rechaza.
- El motor de libvirt rechaza actuar sobre una máquina sin nuestro prefijo, no toca un disco abierto, quita el disco de una copia fallida y olvida el final anterior al encender. Python no lo hace. Tampoco borra un firmware si no sabe si se usa, ni enciende un escritorio que cambió mientras se preparaba.

**Entradas, diferencias con Python.** Una respuesta con longitud y a trozos a la vez se rehace. Un 204 con cuerpo sale sin cuerpo. Las cabeceras raras se rechazan antes. Si falla un canal SSH el texto es fijo. Al apagar el portal se corta también el escritorio remoto. En Python, volver a mirar una entrada ya abierta puede sumar un intento de examen que la persona no ha hecho; en Rust solo cuenta lo que se pide.

**Claves de API, diferencias con Python.** Cambiar la contraseña propia o ver como otra persona da 403. Salir con una clave no cierra la sesión de la cookie que llegue al lado. Sin cuerpo y con un objeto que no existe, algunas rutas dan 400 donde Python da 404.

**Corregido en Python y en Rust.** Gerard lo aprobó el 23 de diciembre.

- Con una clave de API no se asciende a nadie a gestor ni a administración, ni cuenta a cuenta ni con un CSV. Con una clave de administración robada se podía crear un docente y ascenderlo.
- En un examen que permite el escritorio remoto, el botón de abrirlo en el navegador funciona y ya no apunta un intento de cambiar el escritorio. Si el examen no lo permite, da 409 y apunta «escritorio remoto».

**HTTPS propio, diferencias con Python.** Si la autoridad está dañada, incompleta o perdida, el portal no arranca, dice cómo recuperarla y no toca nada. Python crea otra encima y los equipos que confiaban en la de antes dejan de entrar. Los certificados se preparan con los datos ya reservados: un segundo portal se va sin cambiarlos. Lo que cambie mientras se leen se vuelve a cargar. En Python siguen los tres fallos.

**Fallos de Python que Rust copia por paridad.** Falta decidir si se corrigen en los dos.

- Dar la red personal a un grupo cambia las redes de los escritorios que están en un examen. Conectarlos a una red de grupo sí se impide.
- Con internet y cuatro redes no se puede cambiar internet por una quinta red.
- Al cambiar el rango se calcula una dirección de menos: una red /27 llena no puede pasar a otra /27.
- Al traer plantillas de otra cuenta de la misma categoría o grupo se cuentan otra vez en el máximo conjunto, y la mudanza puede rechazarse aunque el total no cambie. Con los escritorios sí se descuenta.
- Una plantilla convertida en escritorio sigue gastando cuota de plantillas hasta que se borra su último escritorio.
- El límite de 4 emisiones por persona y escritorio no cuenta para el dueño ni para la clase a la que se enseña la pantalla.
- Con `VDI_WEB_NOMBRE` fijo, sin `*`, las webs de escritorios distintos comparten galletas.
- Dos portales con la misma carpeta de copias: al arrancar uno, borra la copia que el otro tenga a medias.

### Rama `t/rust`

Piezas de Thiago, escritas por su Claude: equipos, visores, prácticas, examen y Moodle, y por su Gemini: windows, cuidado y asistente. Sale de `g/rust-solo` (`aed0158`) y `g/rust-claude` (`40e0826`), ya unidas aquí. Con todo lo unido se reconocen las 346 rutas. Con una dirección del portal que no vale, Python apunta la apertura en el registro y crea la ficha antes de rechazarla. Rust la rechaza antes y no apunta nada.

| Pieza | Rutas nuevas | Pruebas frente a Python | Qué falta |
|---|---:|---|---|
| [Equipos y medios](tests/equipos_solo.py) | 11 | Subidas por trozos y descargas de medios con sus topes y permisos, cupos y sitio apalabrado, 1.800 cambios de equipo y 700 de dueño al azar con cuotas y examen, apagado automático, definición XML, portadas en PNG y JPEG con las ocho orientaciones. Nueve papeles. Se comparan todas las tablas al final, salvo las de sesiones y muestras. Reversión si falla el registro. La descarga por HTTPS se prueba contra un servidor TLS local | Prueba real con libvirt. Comparar la definición con logotipo UEFI, porque el equipo de pruebas no tiene OVMF. Saber quién mira la pantalla antes de apagar, que llega con visores |
| [Visores, configuración y enlaces](tests/visores_solo.py) | 9 | Con qué se abre cada escritorio, lo que permite administración en todo el portal y los enlaces directos: crear, quitar, caducar y usar sin cuenta. Diez papeles por doce escritorios. El enlace deja de valer si su dueño o quien lo creó pierde el acceso. Mantenimiento, clase parada y 48 combinaciones de fase, grabación y permisos de examen, con los intentos y las marcas que apuntan. Se comparan cinco tablas al final | Un navegador real |
| [Taller de averías](tests/taller_solo.py) | 1 | «Servicio parado», nuevo y solo en Rust: en Python no hay taller. La lista no enseña pistas ni guiones, un intento entero con sus cuatro notas, lo que no queda bien roto se quita, lo ajeno no se toca, permisos, Windows, edición de plantilla, apagado y examen, una cosa cada vez y nada guardado salvo quién pone y quita. Suma cinco rutas fuera de las 346 que se comparan | `pruebas/real_taller.py` con KVM pasa (44 comprobaciones). Falta ver la vista en un navegador real |
| [Programas de escritorio: SPICE y RDP](tests/programas_solo.py) | 2 | El archivo `.vv` y `.rdp` que recibe cada papel en cada escritorio, y los dos servidores que los atienden, contra máquinas SPICE y RDP de mentira que guardan cada byte. Fichas caducadas, gastadas, de otro visor o desde otra dirección. Topes de conexiones y canales. Teclas soltadas y USB cerrado al perder el mando, pantallas de más por el agente, portapapeles, clase parada, sesión cerrada, cuenta desactivada, despliegue oculto, cambio de ajustes y permisos de examen. Si el puerto está ocupado, no se ofrece | virt-viewer y el Escritorio remoto de Windows de verdad, con libvirt y KVM |
| [Pantalla y sonido](tests/pantalla_solo.py) | 4 | Con cuenta y con enlace directo, contra una máquina RFB de mentira por portal que guarda cada byte recibido. Diez papeles por doce escritorios, cabeceras de WebSocket, tope de seis, filtro mensaje a mensaje, teclas soltadas al quitar el mando o al irse, clase parada, ver como otra persona, portapapeles y marcas de examen, quién consta dentro, puntero en la emisión, silencio del sonido y corte al perder sesión, permiso, dueño o enlace. Si no se puede apuntar, no se entra | Prueba real con libvirt y noVNC |
| [Windows y controladores](tests/windows_solo.py) | 4 | Subida y descarga por HTTPS local de `virtio-win-guest-tools.exe` con suma SHA-256 exacta y rechazo 415 sin restos, montaje del CD ISO 9660/Joliet idéntico byte a byte a Python, renovación y migración en el reinicio, `GET /api/windows/{id}`, `POST /api/windows/{id}/cd`, campos `windows` en `GET /api/estado`, permisos por rol y registro | Con libvirt y agente QEMU real: pulsación F9 al arrancar desde CD, lectura de `preparado.json`, paso automático a `virtio` con vuelta a `sata`, `sysprep` y `ReTrim` |
| [Cuidado del servidor](tests/cuidado_solo.py) | 6 | `GET /api/version`, `GET /api/cuidado`, `POST /api/cuidado/avisos` (en persona), `POST /api/cuidado/avisos/probar` con envío SMTP local y limpieza de fallos, `POST /api/cuidado/comprobacion`, `POST /api/cuidado/comprobar` (escritorio y copia), limpieza de restos al arrancar, campo `cuidado` en `GET /api/estado`, cuatro roles, sin sesión y registro | Comprobación con pantalla RFB real y libvirt |
| [Asistente de IA](tests/asistente_solo.py) | 8 | `GET /api/asistente`, `GET /api/asistente/pupitre_mcp.py` (byte a byte), `GET /api/escritorios/{id}/captura`, `POST /api/ordenes/{id}` con agente QEMU simulado (`guest-sync`/`guest-exec`), `POST /api/asistente/peticiones` y `GET /api/asistente/peticiones/{n}` (varios, volver, ordenes, repartir, clase, tope de 5, caducidad y revocación), `POST /api/asistente/peticiones/{n}/{respuesta}` y `DELETE /api/asistente/permisos/{escritorio}` (en persona), soporte Bearer (`lectura`/`asistente`/`todo`, `falta_permiso`), `peticiones_ia`/`permisos_ia` en `GET /api/estado`, avisos al alumno y `llave` en el registro sin filtrar contraseñas | Captura en vivo desde VNC/libvirt, presencia del asistente en la emisión del aula (`quien_mira`) y ejecución real de órdenes sobre invitados Linux/Windows |
| [Prácticas y correcciones](tests/practicas_solo.py) | 30 | Plantillas, propuestas y su revisión, duplicar, exportar e importar, repartos, correcciones en segundo plano, notas, publicación y ventanas. Permisos por papel y con clave de API. Los criterios se comprueban por el agente con máquinas de mentira: en las de Linux se ejecutan los guiones de verdad y en las de Windows se compara byte a byte lo que se manda. Turnos, parar, recuperación al arrancar, respuestas hostiles y reversión si falla el registro | Prueba real con libvirt y agente en Linux y Windows, también `runuser` con una persona real. Sin probar: el aviso por tardar 240 segundos en arrancar y la falta de memoria al encender. |
| [Examen y grabación](tests/examen_solo.py) | 14 | Crear, cambiar, empezar, dar más tiempo, terminar, anular y desbloquear, con once papeles y datos hostiles. El reloj de cada examen: entrar, cerrar a la hora, guardar el punto, bloquear, cortes, quien viene de otro examen, llegar tarde, fallos al guardar y reinicio del portal a la mitad. Entregas e intentos negados. Prácticas durante un examen. Grabación con ffmpeg de una pantalla RFB de mentira, trozos, marcas, pases, descarga unida, ajustes y limpieza. Se comparan las tablas y se deshace todo si falla el registro. Quince errores metidos a propósito y otro más tras reforzar la prueba, todos detectados. Cortar la red se compara con Python sobre [un libvirt de mentira](tests/maquinas_libvirt.py), y [un examen entero](tests/motor_solo.py) con el controlador de pruebas de libvirt, que no sabe cortar ni copiar: el panel lo dice y nunca da el trabajo por guardado | **Falta prueba real** con libvirt y KVM: que la red se corte y vuelva de verdad, y guardar el punto con un disco real. Grabar una pantalla de QEMU. Un navegador real |
| [Moodle](tests/moodle_solo.py) | 27 | Plataformas LTI 1.3, entrada, cuentas, cursos, contenido, notas, plugin, entregas y recuperación tras un corte, con un Moodle de mentira local. Entradas repetidas, caducadas, con otra firma, audiencia o destino. Las claves guardadas no salen en respuestas ni en el registro. Con el motor real de pruebas (`test:///default`), una entrega que no se puede copiar no deja nada a medias y vuelve a encender la máquina | Moodle, navegador y KVM reales, sobre todo la copia de discos de una entrega. Son de «entregas»: `POST /api/entregas/{id}/entregar`, el cierre al vencer y los avisos por límite |

**Diferencias con Python en esta rama**

- Moodle: Rust rechaza más direcciones IPv6 reservadas y es algo más estricto con los certificados. Un cuerpo demasiado grande recibe un error JSON en español. Si el aula virtual no responde al volver del contenido, sale una página 502.
- Moodle: las notas publicadas en Prácticas salen en unos 2 segundos. Los discos de lo borrado se quitan en el repaso de cada minuto. Un identificador no numérico o un método no previsto recibe la respuesta general de Rust (404 o 501).
- Moodle: `rsa` 0.10.0 (MIT o Apache-2.0) solo crea y convierte claves. Firma y verifica `ring`. No se ha pasado una auditoría de dependencias.
- Los números de equipo tienen que ser enteros: `1024.0` o `true` dan 400 y Python los admite.
- El avance de una descarga se guarda cada 1 MB. Rust nunca descarga de `3fff::/20`.
- Los sobrantes, el TPM y las portadas sin dueño se repasan cada 60 segundos, y los servidores cada 10.
- Las portadas PNG de 16 bits se ven con sus tonos. Pillow las aclara. El recorte va a píxel entero.
- El motor simulado solo guarda los primeros 40.960 bytes de cada medio.
- Si se para una corrección mientras se está encendiendo un escritorio, Rust lo vuelve a apagar. Python lo deja encendido.
- En `/api/repartos/{id}/personas/{persona}`, una persona que no es un número da 501 y en Python 404.
- Un `Infinity` en el JSON de una práctica da «Petición no válida.».
- La práctica exportada lleva los mismos datos con las claves en otro orden.
- Una corrección mira cada 2 segundos si el escritorio ya está listo. Python se entera al momento.
- Si se agota el plazo total de una copia de tarea, queda una carpeta `.pupitre-*` en el escritorio.
- Si alguien acaba el examen antes de hora, Python apunta que su último trozo de vídeo acabó en 1970 (`min(time.time(), self.limite())` con límite 0 en `vdi/grabacion.py`) y la siguiente limpieza lo borra, salvo que se conserve. Rust apunta la hora real. **Es un fallo de Python que pierde grabaciones.**
- Al cortar la red, si una tarjeta falla Rust sigue con las demás. Python lo deja en la primera y las otras siguen con red hasta el siguiente repaso.
- Con libvirt, la red se repasa cada 2 segundos aparte del reloj del examen. El motor simulado no tiene cables.
- Los archivos de una grabación se borran cuando la base ya está confirmada. La limpieza pasa cada 30 segundos y tras cada cambio. En Python, cada hora.
- La descarga unida de una grabación se envía entera: no admite `Range`.
- Al apagar el portal no se descuenta el corte a quien estaba dentro. Queda apuntado al volver a arrancar.

**Repetido al unir, a la espera de que decidan Paco y Gery.** Conviven sin pisarse:

- Guardar la máquina entregada: `solo/crear/entregas/vigilar.rs` (Gerard) y `solo/moodle/guardado.rs` (Thiago). Python lo hace en un solo sitio. Aquí el primero se salta las peticiones de tipo `moodle` y el segundo solo coge esas. El segundo ya pasa por `PortalSolo::obrar`, que es lo que pide el motor real. El primero no: con libvirt no puede copiar, según el relevo de `g/rust-entregas-real`. No se ha ejecutado con KVM ninguno de los dos.
- La huella total de una entrega y el aviso de falta de sitio están escritos en los dos.
- Discos apartados mientras se copian: `discos::EnObra`, que respeta la limpieza, y `faenas::Reserva`, solo del motor real. `copias::Obra` usa los dos.

**Fallo conocido, de la cadena del motor.** Con libvirt, al apagar un escritorio temporal el borrado puede dar «El disco está en uso» y no se repite hasta 30 segundos después. Lo más probable es que `suelto`, en `solo/central.rs`, mire los discos de antes de la parada. Ya pasaba en `00ea874`. Con carga hace fallar a veces `motor_ordenes`. Sin arreglar.

**Cuentas desactivadas.** Lo que tengan en marcha lo para `solo/horarios.rs`, como `personas.parar_inactivas` en Python.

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
| Sin asignar | Sin rama | Al final asistente, copias y actualización. También queda pendiente documentar la equivalencia de HTTPS. |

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

**Inventario HTTP.** `python3 -B tests/autonomo.py target/debug/pupitre --detalle` enumera las rutas pendientes por parte. Se prueban 346 combinaciones de método y ruta registradas por Python, sin HEAD ni los tres recursos estáticos del núcleo. En una copia sin configurar se reconocen las 346. Cada patrón dinámico se prueba con un ejemplo. De `acceso/ajustes/{que}` se han traducido sesión, condiciones, mantenimiento, entrada local, dirección pública, correo obligatorio y servidor SMTP. Fuera de la API, una página desconocida devuelve 404. Reconocer la ruta no demuestra equivalencia funcional.

| Parte | Reconocidas | Pendientes |
|---|---:|---:|
| acceso | 52 | 0 |
| almacenaje | 39 | 0 |
| asistente | 8 | 0 |
| clase | 23 | 0 |
| cuidado | 6 | 0 |
| entradas | 16 | 0 |
| entregas | 12 | 0 |
| equipos | 14 | 0 |
| examen | 14 | 0 |
| manual | 4 | 0 |
| moodle | 27 | 0 |
| personas | 35 | 0 |
| portal | 17 | 0 |
| practicas | 30 | 0 |
| recursos | 31 | 0 |
| visores | 14 | 0 |
| windows | 4 | 0 |

## Inventario del esquema y del estado en memoria

Se descarta el traspaso por tablas. Por cada base escribe un único programa. El modo delante deja todas las escrituras a Python. En el modo solo las hace Rust en pruebas y se rechaza lo no traducido. Python conserva las migraciones, siempre con el otro proceso parado. El inventario siguiente sirve para revisar dependencias y recuperación.

<!-- tablas -->
| Tablas | Estado en memoria que hay que revisar |
|---|---|
| `muestras` | Parar el muestreo y la purga de Python. Reiniciar los contadores anteriores de CPU y las muestras por máquina. Evitar dos relojes para la misma gráfica |
| `comprobaciones`, `problemas` | Vaciar la cola de comprobaciones y avisos, esperar al correo en curso y recalcular la siguiente revisión |
| `registro`, `usos` | Pasar también la retención del historial, cerrar o retomar intervalos abiertos. Conservar el rol y la categoría del instante del registro. |
| `examenes`, `examen_extra`, `examen_puestos`, `examen_marcas`, `examen_intentos`, `examen_videos` | Rust ya lo hace al arrancar: cierra las entradas abiertas, marca el reinicio en la grabación, rehace los trozos a medias y sigue cada examen por la hora de la base. Los límites y los cortes se leen siempre de la base. Al cambiar de Python a Rust conviene esperar a que terminen exámenes y grabaciones |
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

## Relevo: carril de CLI y utilidades (Claude Sonnet, 23 de diciembre)

**Terminado**, en `g/rust-mcp` (`380dbe9`): `pupitre-mcp` en `rust/asistente/`. 85 comparaciones iguales con `pupitre_mcp.py` y 0 distintas. Falta compilarlo y probarlo en Windows. Su base, `d796aa1`, no compila el portal: el paquete es aparte y se puede llevar su único commit sobre cualquier punta.

**Instalar como servicio** (NAS A, `g/nas-servicio`): `VDI_PROXY`, negativa a simular sobre una instalación y [la unidad de systemd](instalar/LEEME.md). Falta una orden que instale y la prueba con systemd y un proxy de verdad.
## Relevo: motor de Windows e historial (`g/rust-ciclos`)

**Hecho.** [`motor/windows.rs`](src/bin/pupitre/motor/windows.rs): `tecla`, `marca` y `generalizar`, y `Kvm::sin_identidad(uuid, true)` ya llama ahí. [`solo/historial_fondo.rs`](src/bin/pupitre/solo/historial_fondo.rs): `limpiar` (ya la usa `POST /api/conservacion`), `repasar`, `latido` y `retomar`. Se copia de `g/rust-claude` el arreglo de compilación de `40e0826`, porque `d796aa1` no compilaba.

**Pasado en el otro PC:** `--bin pupitre` 106 (6 omitidas), `--test solo` 116, `--test maquinas` y la comparación `maquinas_libvirt.py mentira`. `clippy` solo avisa de `rescate.rs:177`, que no es de esta rama. Sin probar con un Windows real.

**Ciclo de Windows** (NAS A, `g/nas-windows-ciclo`): [`solo/windows_ciclo.rs`](src/bin/pupitre/solo/windows_ciclo.rs) pulsa la tecla del CD y hace el paso a `virtio` y la vuelta, solo con el motor de libvirt. [Prueba](tests/windows_ciclo.py) con agente fingido; la tecla no está probada (el libvirt de pruebas no tiene discos) y falta un Windows real. `Real::sin_identidad` sigue respondiendo que aún no se puede: es de la pieza de plantillas.

**Historial** (NAS A, `g/nas-historial`): al arrancar cierra las horas de uso de lo que se apagó, y después latido cada minuto y limpieza cada hora ([prueba](tests/historial_fondo.py)). No hay latido al parar el portal: se pierde como mucho un minuto.
## Relevo: órdenes de instalación (`g/rust-instalar-cli`)

Escrito por Claude Opus y cerrado el 23 de diciembre de 2026 por orden de Gerard. Lo sigue Sonnet. [Código](src/bin/pupitre/motor/instalar.rs), [pruebas con libvirt simulado](src/bin/pupitre/motor/pruebas/instalar.rs) y [de la orden](tests/instalar_cli.py).

| Orden | Sustituye a |
|---|---|
| `pupitre instalar preparar` | `Motor().preparar()` |
| `pupitre instalar plantilla <archivo.qcow2>` | `Motor().importar_plantilla()`. Sube el disco, lo relee entero y lo compara |
| `pupitre instalar firmware` | `Taller(Motor()).renovar_firmware()` |
| `pupitre instalar olvidar-tpm <prefijo> <portal.db>` | `python -m vdi.hardware <prefijo> <base>` |

La conexión se da en `PUPITRE_LIBVIRT` y nunca se deduce. Una plantilla que ya está no se toca. Si es más corta que el archivo, la orden falla y lo dice, sin borrarla.

- **La rama no compila sola.** Su base, `d796aa1`, da cuatro errores en `solo/crear/entregas/{comprobar,vigilar}.rs` y `solo/cuidado_fondo.rs`. El arreglo está en `g/relevo-ensayo-union`. Aquí no se ha incluido, porque esos archivos son de otro carril.
- **Probado** en el otro PC con ese arreglo puesto solo para la prueba: las dos pruebas de `motor::pruebas::instalar`, las de `motor::almacen` (una omitida, la que llama la comparación con Python), `ordenes_de_instalacion` y `cargo fmt --check`. Clippy pasa sin contar un aviso `chunks_exact_to_as_chunks` de `rescate.rs:177`, que ya estaba.
- **Sin probar:** la batería completa y libvirt real. `preparar` no tiene prueba de la orden que salga bien, solo las de `Maquinas::preparar`. El firmware solo se ha visto fallar y caer al de Ubuntu.
- **Falta:** unir la rama cuando su base compile, pasar el repaso completo y la prueba real. `instalar.sh` y `desinstalar.sh` siguen llamando a Python y no se han tocado.
- **Error en otro carril, sin arreglar:** `copias_cli.rs:27-28` usa el almacén `pupitre` y `/var/lib/libvirt/images/pupitre`. El portal y Python usan `vdi` y `/var/lib/libvirt/images/vdi`, así que `pupitre copias restaurar` dejaría los discos donde el portal no los busca.
## Recogida de entregas con libvirt (`g/nas-entregas-real`, 24 de diciembre de 2026)

Con el motor real, parar y copiar pasan por `obrar`, sin el portal cogido, y la huella se calcula después. «Comprobar» una entrega lee el contenido del almacén (antes daba siempre un error con libvirt; sin prueba, porque el controlador de pruebas no deja leer discos). Un fallo deja el escritorio como estaba y lo copiado a medias en «sobrantes». Un servidor vuelto a iniciar se apunta con su estado de verdad.

Probado con `test:///default`: entregar una máquina en marcha hasta el fallo de la copia, y denegar la de otro (`tests/motor_solo.py entrega`). Ese controlador no sabe copiar: **falta prueba real** del camino bueno, del apagado forzado al vencer y de un corte a mitad de copia. `vencimiento_automatico` de `tests/entregas_resto.py` falla igual sin este cambio en el NAS.
## Relevo de Sonnet 1 · `g/rust-huecos` y `g/rust-migrar`

Las dos salen de `40e0826`, están subidas y sin unir. No queda nada a medias en este carril.

- **`g/rust-huecos`:** los ZIP de tareas se abren también con bzip2, LZMA y Zstandard. Pasan `archivos_de_las_tareas` y Clippy.
- **`g/rust-migrar`:** el modo solo pone al día al arrancar las bases de versiones anteriores, en una sola transacción, y no toca las más nuevas. [`esquema.json`](src/bin/pupitre/escritura/esquema.json) sale de Python: si cambian las tablas, `python3 tests/migrar.py x --generar`. Pasan `bases_anteriores`, las unitarias de `escritura` y Clippy.

**Falta:** unirlas, el repaso entero y probarlo con una base real de un centro (copiada). La prueba parte de `pruebas/esquema_primero.sql`, con las tablas vacías.

## Relevo de la unión `g/nas-a-union` (NAS A, 24 de diciembre de 2026)

**Nada de esto está en verde:** sin CI, sin KVM y sin la batería entera sobre la unión.

**Contiene**, sobre `g/rust-claude` (`40e0826`): `g/nas-servicio`, `g/nas-mudanzas-ldap`, `g/nas-windows-ciclo`, `g/nas-historial`, `g/nas-limites`, `g/nas-arranque`, `g/nas-instalar-cli`, `g/nas-entregas-real` y `g/nas-union-migrar` (`g/rust-migrar` + `g/rust-huecos`). No contiene `g/nas-motor*`, `g/nas-neon` ni `t/*`. El árbol quedó limpio y subido; `main` y `siguiente`, sin tocar.

**Inventario.** `tests/autonomo.py` sobre el binario de la unión (código de `ac6d92e`): 8 pruebas, OK; reconoce 275 de 346 rutas. Las 71 que faltan son de examen (14), Moodle (27) y prácticas (30), de Thiago, que no están unidas aquí. Las tareas de fondo de Python fuera de esas tres partes se han repasado leyendo el código y tienen equivalente en Rust. Contar rutas no prueba que respondan igual.

**Pasado en el NAS:** compilar, fmt y Clippy (salvo el aviso previo de `rescate.rs`); unitarias de librería 15/15 y del conmutador 6/6; `solo.py`, `puesta_solo esquema`, `servicio_solo.py`, `https_externo.py`, `historial_fondo.py`, `entregas.py`, `motor_solo entrega` y `migrar.py`.

**Fallado:** unitarias del portal, 108 pasan, 2 fallan y 6 omitidas. `comparar_definiciones_con_python` no encuentra el firmware OVMF en el NAS; `un_medio_colgado_no_para_a_los_demas` falló una vez y pasa sola.

**Falta:** la batería entera sobre la unión (las de sus partes tuvieron fallos; muchos también salen en la base), CI, KVM (incluidas la copia real de entregas, los límites en marcha y la tecla de Windows), systemd y proxy de verdad, y la puesta al día con una copia de una base real. El arreglo de Clippy en la prueba de `limites_vivos.rs` solo está en la unión, no en `g/nas-limites`.

### Rama `t/repaso-union`: repaso de examen, Moodle, prácticas y visores

Sobre `g/union-t-rust` (`1d67f6d`), en WSL.

**Arreglado:** un examen que empieza corta las sesiones abiertas con un programa (como en Python) y ya no las apunta como entrada al examen; sin sitio para la entrega de Moodle, el escritorio encendido vuelve a encenderse (este caso no tiene prueba); `real_visores.py permiso` esperaba menos que el repaso del sonido.

**Probado:** fmt y Clippy; batería entera con `equipos_y_medios` y `versiones_y_espacio` en rojo bajo carga (`equipos_solo.py` y `plantillas_solo.py` pasan solas); las 7 partes de `real_visores.py` con KVM, **fingiendo `ebtables`** (el núcleo de WSL no tiene su tabla nat: el antisuplantado de red no está probado).

**Visto y sin arreglar:**
- Plugin de Moodle: `assignsubmission_pupitre/locallib.php` mete nombres de plantilla en las opciones sin `s()`; posible XSS, sin comprobar con un Moodle real.
- Plugin de Moodle: `delivery.php` enseña el estado «borrada» como fallido.
- Prácticas en Windows: la orden de corrección va en `-EncodedCommand` y puede quedar en el registro (igual en Python).
- Prácticas: «revisada» no comprueba la versión `cambiado` (igual en Python).

## Integración del repaso y el Taller (`t/rust-integracion`)

`g/union-t-rust` `1d67f6d` + `t/repaso-union` `b99407a` + `t/rust-taller` `6e531ac`, sin conflictos. Probado en WSL (motor simulado): fmt y Clippy limpios; batería entera con 137 pruebas de paridad bien y 2 mal (`equipos_y_medios`, `versiones_y_espacio`), el resto de binarios en verde.

Las dos vienen de la base: `1d67f6d` sola, con la misma batería, da 133 bien y 5 mal (esas dos y `ordenes_de_instalacion`, `servidor_nuevo`, `sesiones_y_cuotas`, que en la unión pasan). Son intermitentes: en cinco pasadas seguidas `equipos_solo.py` falla 2 en la base y 2 en la unión, y `plantillas_solo.py` 3 en la base y 0 en la unión. No hay fallos nuevos. Sin arreglar.

Sobre la unión no se ha repetido ninguna prueba con KVM, Moodle, Windows ni navegador.

## SPICE cifrado (`t/rust-spice-tls`)

Si el portal tiene el certificado (`VDI_TLS=propio` o `VDI_CERT`), el `.vv` lleva `tls-port`, `host-subject` y `ca` en vez de `port`, y dentro del túnel `CONNECT` del puerto de siempre se habla TLS. Lo que no llegue cifrado se corta. No existe en Python: es una diferencia a propósito. Sin certificado (o detrás de un HTTPS externo) todo queda como antes.

- `remote-viewer` no mira las raíces del sistema: `ca` tiene que acabar en la raíz. Si la cadena de `VDI_CERT` no la trae, se busca en `SSL_CERT_FILE` o `/etc/ssl/certs/ca-certificates.crt`; si no aparece, SPICE va sin cifrar y se avisa en el registro.
- La línea `CONNECT`, con la ficha, sigue en claro. La ficha se la queda el primero que la usa y después solo vale desde su dirección.

Probado con KVM en WSL (`pruebas/real_spice_tls.py`, `remote-viewer` 11.0, `ebtables` fingido): con autoridad propia y con raíz e intermedia propias entran los canales y la imagen, por el cable no pasa SPICE en claro, y se rechazan otro nombre de certificado y un cliente sin cifrar. Sin la raíz en el servidor, vuelve a SPICE sin cifrar con su aviso. Falta: virt-viewer en Windows, un certificado público de verdad, USB físico y sonido oído por una persona.

Batería entera sobre la rama: fmt y Clippy limpios; 135 pruebas de paridad bien y 4 mal. `equipos_y_medios` y `versiones_y_espacio` son las heredadas de arriba. `servidor_nuevo` también falló en la base y pasa sola (3 de 3). `servidor_nuevo_con_libvirt` falló porque la copia tenía `web/novnc` de las pruebas con KVM (la prueba espera el aviso de que falta); sin ella pasa 3 de 3. La batería entera no se ha repetido después de quitarla. `programas_solo.py` pasa sola.
