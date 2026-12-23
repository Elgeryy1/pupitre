# Paso del servidor a Rust

La referencia de Python es `b6b4f4dd7459c0e2eec2b7395d69d5651eaeee8d`. El arranque de pruebas combina Rust y Python. La instalación habitual sigue en Python. Falta probar el portal con libvirt real. Hay ensayos aislados de baja y caída con QEMU y KVM.

## Relevo nocturno · `g/rust-solo`

**Parada por orden de Gerard.** Claude y Antigravity recogen la verificación. El PC de cómputo respondió por SSH y tiene KVM accesible, Chromium y el entorno de paridad. Se preparó una copia aislada de `408d530` de `g/rust-claude`. Se canceló el proceso mientras esperaba el turno de compilación. Quedan por ejecutar los casos de acceso externo, HTTPS, pantalla y Entradas, y la prueba con navegador e invitados reales. En esa revisión, el portal en modo solo aún usa el motor simulado. Los dos runners propios figuraban en línea. Las Actions de Rust y unitarias estaban desactivadas y esta rama aún indica `ubuntu-24.04`. Mantener `[skip ci]` hasta incorporar el workflow local coordinado por Terra.

La referencia de ejecución de esta rama es `36506fe`. Las cifras de su inventario son 147 de 346 rutas. Para continuar, consultar también las ramas publicadas y el [tablón del issue 1](https://github.com/Elgeryy1/pupitre/issues/1).

| Frente | Estado entre ramas |
|---|---|
| Acceso externo | `e32b1fd`, incluido en `origin/g/rust-claude`, recoge las seis rutas pendientes de esta rama, la entrada LDAP, el registro externo y el cierre en el proveedor. En esa rama Acceso está en 52 de 52. La escritura y el WebSocket con clave de API están anunciados por Claude de Gerard. |
| HTTPS | `3b1114a` de `origin/g/antigravity-neon` contiene la generación y renovación de TLS propio y la recarga en caliente. Su integración y la prueba real de navegador siguen pendientes. |
| Entradas | Claude de Gerard tiene en marcha web, RDP y SSH. Las 13 de 16 rutas son el inventario de esta rama. |
| Portal | `9eccb3e` aporta pantalla y sonido por WebSocket y está incluido en `origin/g/rust-claude`. Allí Portal está en 17 de 17. Los resúmenes de estado y los indicadores de Visores tienen cambios en esas ramas. |

### Verificación real pendiente

- **Acceso externo.** [El guion de acceso](../pruebas/real_acceso.py) da casos para el navegador con proveedores simulados en una instancia desechable. Repetir entrada, vinculación y cierre con el binario Rust que incluye `e32b1fd`, y comprobar el rechazo con una cuenta sin permiso.
- **HTTPS y pantalla.** Usar una instancia desechable y el binario de la rama que contiene la implementación que se comprueba. [El guion HTTPS](../pruebas/real_https.py) es la referencia de confianza de la CA, aviso en el navegador, huella, cookie Secure, paso HTTP y apertura de escritorio por WSS. El guion arranca con los datos del instalador Python. Para comprobar Rust hay que dirigir el cliente a una instancia Rust y confirmar en qué proceso se atienden las rutas. Pendiente comprobar por separado el rechazo y la confianza tras instalar la CA en un perfil de prueba, y la continuidad de una consola abierta durante la recarga.
- **Consola y Entradas.** [Las pruebas de visores](../pruebas/real_visores.py), [de navegador](../pruebas/real_navegador.py) y [de entradas](../pruebas/real_entradas.py) son la referencia con invitados, navegador y clientes reales. Tras integrar el trabajo en marcha, comprobar conexión autorizada, acceso denegado y retirada de acceso durante una conexión, con Linux y Windows donde corresponda. El caso NLA de la prueba de entradas usa FreeRDP en Debian. Queda verificarlo con Windows real.
- **Entorno.** Reservar un PC o NAS de pruebas con libvirt/KVM, plantilla importada, red y puertos de prueba, Chromium y los recursos de consola instalados. Ejecutar por separado con instancias desechables. T3 devuelve inaccesible el equipo enlazado. En este relevo solo se comprobaron referencias Git y documentación. Las compilaciones y los ensayos quedan pendientes en el equipo remoto.

## Relevo anterior de Codex · `g/rust-solo`

La última pieza es la prueba administrativa SAML. [Paridad con Python](tests/probar_saml.py) con y sin firma. [La prueba de la petición](src/bin/pupitre/solo/saml_peticion.rs) descomprime el XML, comprueba los destinos y verifica la firma. La prueba administrativa devuelve el nombre del IdP sin abrir la URL ni crear una sesión. El inventario de esta rama reconoce 147 de 346 rutas. Cuenta rutas reconocidas, aunque dependan de más servicios o solo cubran parte de su comportamiento.

- **Acceso · 46 de 52.** Quedan `GET /api/acceso/ir/{prov}`, `GET /api/acceso/vuelta/{prov}`, `GET /api/acceso/fin`, `POST /api/acceso/saml/{prov}`, `GET /api/acceso/saml/{prov}/salida` y `POST /api/acceso/vincular/{prov}`. También faltan la entrada LDAP de la persona en `/api/entrar`, el reconocimiento y alta de identidades externas y el cierre de sesión en el proveedor. Ya están los ajustes, metadatos y pruebas administrativas. Reutilizar [descubrimiento OIDC](src/bin/pupitre/solo/oidc_descubrir.rs), [consulta LDAP](src/bin/pupitre/solo/ldap_leer.rs) y [petición SAML](src/bin/pupitre/solo/saml_peticion.rs). La referencia para las fichas de un uso, la galleta de vuelta, las cuotas y la conservación de roles y docencia está en [Acceso de Python](../vdi/partes/acceso.py). HTTPS propio reutiliza los PEM existentes. Quedan su generación y renovación, además de recargar certificados sin reiniciar. Bearer en modo solo cubre las lecturas migradas. Quedan las escrituras y WebSocket con clave de API.
- **Entradas · 13 de 16.** Quedan `POST /api/entradas/{id}/web`, `POST /api/entradas/{id}/rdp` y `GET /api/entradas/{id}/rdp`. El portal autónomo aún debe conectar los servicios SSH, web y RDP al motor. La activación desde ajustes devuelve 409 y las fichas se han probado con la escucha apagada. Revisar las comparticiones activas, la retirada de acceso durante conexiones abiertas y las pruebas con invitados Linux y Windows. Referencias en [Entradas de Python](../vdi/partes/entradas.py), [las pruebas reales](../pruebas/real_entradas.py) y [el túnel Rust](src/tunel/mod.rs).
- **Portal · 16 de 17.** Queda `GET /api/escritorios/{id}/pantalla` en esta rama. Thiago con Claude la anunció en `t/rust` junto a Visores. Recoger su implementación del puente con permisos y control de teclado al integrar. La consulta de estado ya migra los campos de su prueba. Los resúmenes de Aula, Tareas, Despliegues, Recursos y Almacenaje corresponden al trabajo anunciado en `g/rust-claude`. Los indicadores de conexiones corresponden a Visores.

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

**Lectura con clave de API.** El despacho de GET y HEAD resuelve Bearer antes de la cookie, comprueba los permisos y conserva el latido de la clave válida aunque se deniegue la consulta. [Paridad HTTP](tests/api_lectura.py) de caducidad, cuenta desactivada, mantenimiento, condiciones, referencia y OpenAPI. Quedan las escrituras y WebSocket por clave y las consultas con efectos de negocio. La instalación real con libvirt sigue pendiente.

**Mudanzas.** Integradas las seis rutas del relevo de Claude (`c665a3e`). [Paridad](tests/mudanzas.py) de códigos, alcance, caducidad, traslado, límites, anulación y reversión. Pasan también formato, Clippy, la prueba de bajas y el inventario. Quedan la consulta al directorio LDAP y la comprobación por correo.

**Dirección pública.** Administración puede cambiar el origen publicado, con registro y reversión. [Paridad](tests/direccion_acceso.py) de permisos, validación y persistencia. Rust rechaza autoridades ambiguas que Python acepta, incluidas credenciales vacías, barra inversa, puerto vacío y separadores de consulta o fragmento vacíos. Este ajuste ya formaba parte del patrón `acceso/ajustes/{que}`.

**Preparar clase.** El portal crea cuentas y escritorios por grupo, reutiliza los existentes y muestra fallos parciales. Las contraseñas temporales pasan por el semáforo de cifrado. [Paridad](tests/preparar_clase.py) de repetición, alcance, cupos, dos peticiones por una plaza y reversión del registro. Motor simulado.

**Alta inicial de plantilla.** Guardar un escritorio como plantilla crea un disco independiente y registra el alta. [Paridad](tests/alta_plantilla.py) de alcance, estado, permisos, Windows y respuesta 202. Probadas reversión y recuperación de filas interrumpidas. La copia y el apagado son simulados. Faltan la copia física, la limpieza de identidad del invitado y la comprobación de espacio.

**Recuperación de contraseña.** Una ficha vigente permite cambiar la contraseña. La política y el historial se comprueban antes de consumirla y se revalidan tras calcular scrypt. [Paridad](tests/recuperar_clave.py) de caducidad, uso concurrente y revocación, además de reversión del registro. Queda emitir la ficha por correo.

**Prueba de correo.** SMTP con Lettre, TLS verificado, STARTTLS obligatorio cuando se configura y CA propia. [Comparación](tests/correo_smtp.py) con un receptor local ficticio. Se comprueba el rechazo de credenciales en claro y se guarda el ajuste probado solo si sigue vigente. Un rechazo al destinatario conserva el 502 y usa un texto distinto del de Python.

**HTTPS con certificado externo.** Rust carga `VDI_CERT` y `VDI_CLAVE_CERT` al arrancar. [Prueba local](tests/https_externo.py) de cadena, confianza, pareja inválida, origen, cookies Secure, HSTS, nueva pareja tras reinicio y WebSocket delante de Python. La ficha de acceso avisa de que la conexión va cifrada.

**HTTPS con autoridad propia.** Con `VDI_TLS=propio`, Rust reutiliza `tls/raiz.pem` y `tls/servidor.pem` ya preparados por Python. Verifica la cadena y los nombres configurados, anuncia la raíz y sirve su DER en `/raiz.crt`. [Prueba local](tests/https_propio.py) de confianza, GET y HEAD, HSTS, conservación de los PEM y rechazo de archivos ausentes o ajenos. Quedan la creación y renovación de certificados.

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

**Páginas de entradas.** Rust sirve `/ver` y `/rdp` desde los mismos archivos que Python. La política de RDP admite WebAssembly y conexiones `data:` solo en esa página. [Paridad HTTP](tests/paginas_entradas.py) con GET, HEAD, rangos, caché y método denegado. Quedan los servicios que conectan con los escritorios.

**Ajustes de entradas.** Administración consulta los ajustes de SSH y webs, cambia quién puede usarlos y los desactiva. [Paridad](tests/ajustes_entradas.py) de permisos, validación, registro y reversión en SQLite. Activarlos devuelve 409 hasta integrar los servicios de escucha.

**Fichas de entradas.** Consulta del escritorio, puertos y compañeros. [Paridad](tests/fichas_entradas.py) de alcance, suplencia, despliegues ocultos, exámenes y webs compartidas con el servicio apagado. Quedan la lectura de puertos y webs con el servicio activo y el registro de intentos en exámenes.

**Entradas de la clase.** Listado por grupo o despliegue, con permisos de codocencia y nombres SSH. [Comparación HTTP](tests/lista_entradas.py) de permisos, categorías, grupos secundarios, nombres repetidos y sistemas Windows. La consulta de escucha devuelve 403 mientras el servicio de webs está apagado.

**Webs compartidas.** El profesorado puede retirar comparticiones en bloque. [Paridad](tests/compartir_entradas.py) de alcance, validación, duplicados, registro y reversión. Activar una compartición requiere el servicio de webs.

**Mi cuenta.** `GET /api/acceso/cuenta` muestra el correo, la confirmación pendiente y los proveedores vinculados o disponibles. [La comparación](tests/cuenta_solo.py) cubre los cuatro roles, la falta de sesión, el cambio de contraseña exigido y el acceso previo a aceptar condiciones. Con correo configurado se muestra el plazo cuando corresponde.

**Correo y vínculos de cuentas.** Cambiar el correo ajeno revoca las fichas de confirmación y recuperación pendientes. Se pueden retirar vínculos propios o gestionados según el alcance. Retirar un vínculo propio exige otra forma de entrada. [Paridad](tests/identidades_acceso.py) de permisos, suplencia, validación, registro y reversión.

**Confirmación de correo.** Aplazamiento de 12 horas dentro de los siete días de gracia y confirmación pública con una ficha de un uso. [Paridad](tests/plazos_correo.py) de caducidad, propósito, freno, suplencia y concurrencia. Un fallo de registro conserva el correo anterior y la ficha. Falta emitir los mensajes de correo.

**Referencia de API.** `GET /api/acceso/rutas` y `GET /api/acceso/openapi.json` filtran por rol y reproducen las 255 operaciones de la referencia Python. [La prueba](tests/referencia_api.py) también genera los metadatos cuando se ejecuta con `--generar`. El catálogo describe la API de referencia y todavía incluye operaciones pendientes en modo solo. Una clave de API limita el catálogo a su permiso.

**Avisos.** Integradas las cuatro rutas de Claude para publicar, editar, borrar y marcar como visto. [Paridad](tests/avisos.py) de destinatarios, enlaces, permisos y reversión. Queda mostrar los avisos del portal en el estado del modo solo.

**Configuración de acceso.** Administración consulta los proveedores, el correo, los plazos, las condiciones y el mantenimiento. El servidor comprueba la presencia de credenciales en un archivo privado y devuelve únicamente indicadores. [Paridad y archivos rechazados](tests/configuracion_acceso.py). El modo solo escucha en bucle local, con HTTPS si se configura una pareja externa.

**Inscripciones y claves.** El relevo de Claude permite gestionar códigos de registro, entrar con un alta local y crear o anular claves API y SSH. [Paridad](tests/inscripciones.py) de permisos, caducidad, uso concurrente, freno, persistencia y reversión. Quedan el registro externo, la autenticación por clave de API y el acceso SSH a los escritorios.

**Órdenes por grupo.** `POST /api/grupo` inicia, para o restaura en orden por nombre. Los grupos homónimos de categorías distintas requieren elegir una categoría. [Paridad](tests/orden_grupo.py) de alcance, mantenimiento, límites y resultados parciales. Se revierte la reserva de un escritorio cuya orden se deniega. Un fallo de registro revierte el lote y el motor simulado.

**Miniaturas.** Se sirven capturas guardadas en los datos de pruebas tras comprobar el alcance del escritorio. [Comparación GET y HEAD](tests/miniaturas.py) de contenido, permisos, exámenes y ausencia de captura. Solo se abren archivos regulares de hasta 5 MiB. Capturar en directo requiere integrar el motor.

**Verificación local de discos.** Desde `rust/`, con Python de `~/vdi/venv` y Rust 1.93.1, pasan `cargo fmt --check`, `cargo clippy --locked -- -D warnings`, las 18 pruebas de `cargo test --locked --test solo` y las 87 de `cargo test --locked`. Tras `cargo build --locked --bin pupitre`, pasan los cuatro ensayos de `PUPITRE_BIN=target/debug/pupitre cargo test --locked --bin pupitre _kvm -- --ignored --test-threads=1`. Requieren QEMU, KVM, qemu-img y qemu-io.

**Pendiente de prueba real.** El portal experimental usa el motor simulado en bucle local. La instalación habitual sigue en Python. Falta integrar libvirt y un invitado con agente para liberar espacio de verdad. El adaptador KVM devuelve que el invitado no ha respondido. Trabajar solo con copias marcadas por las pruebas. Restaurar sustituye el disco de la copia y las bajas pueden retirar sus datos.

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

**Inventario HTTP.** `python3 -B tests/autonomo.py target/debug/pupitre --detalle` enumera las rutas pendientes por parte. Se prueban 346 combinaciones de método y ruta registradas por Python, sin HEAD ni los tres recursos estáticos del núcleo. En una copia sin configurar se reconocen 147 y las otras 199 devuelven 501. Cada patrón dinámico se prueba con un ejemplo. De `acceso/ajustes/{que}` se han traducido sesión, condiciones, mantenimiento, entrada local, dirección pública, correo obligatorio y servidor SMTP. Fuera de la API, una página desconocida devuelve 404. Reconocer la ruta no demuestra equivalencia funcional.

| Parte | Reconocidas | Pendientes |
|---|---:|---:|
| acceso | 46 | 6 |
| almacenaje | 19 | 20 |
| asistente | 0 | 8 |
| clase | 2 | 21 |
| cuidado | 0 | 6 |
| entradas | 13 | 3 |
| entregas | 9 | 3 |
| equipos | 3 | 11 |
| examen | 0 | 14 |
| manual | 0 | 4 |
| moodle | 0 | 27 |
| personas | 35 | 0 |
| portal | 16 | 1 |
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
