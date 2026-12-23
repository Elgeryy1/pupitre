# Paso del servidor a Rust

La referencia de Python es `b6b4f4dd7459c0e2eec2b7395d69d5651eaeee8d`. El arranque de pruebas combina Rust y Python. La instalación habitual sigue en Python. Falta probar el portal con libvirt real. Hay ensayos aislados de baja y caída con QEMU y KVM.

## Relevo del carril `g/antigravity-neon` (23 de diciembre, parado para seguir en el NAS)

Todo está subido. No hay subagentes en marcha. Sin uniones, sin PR, sin pruebas con KVM.

**Cerrado en esta rama**, con prueba dirigida en el otro PC:
- SPICE: un fallo de la VNC secundaria cortaba el canal principal (`2ee4aad`; `tests/spice.rs`, 5 pruebas).
- `copias_cli.rs` usaba el almacén `pupitre` en vez de `vdi` (`8bf6ae9`). `g/rust-claude` tiene el mismo error: se arregla al unir.
- Revisado `tunel/` frente a `tunel.py`: sin fallos.

**A medias**, en ramas aparte; ningún commit «A MEDIAS» está repasado ni probado entero:

| Rama | Qué es |
|---|---|
| `g/neon-wip-xml` | Auditoría de `xml/` (sin tocar `ficha.rs` ni `redes.rs`) |
| `g/neon-wip-personas` | `solo/{bajas,despedir,retirar_categoria,editar,bloque,orden_grupo,cambiar_correo,obligar_correo}.rs` |
| `g/neon-wip-altas` | `solo/{importar,crear,alta_plantilla,portadas,reconocer,escritorios,limites}.rs` |
| `g/neon-wip-correo` | `solo/{ajustes_correo,correo_smtp,enviar_recuperacion,plazos_correo,avisos,secretos}.rs` |
| `g/neon-wip-perimetro` | `proxy`, `paso_https`, `tls_externo`, `archivos` |
| `g/neon-wip-cli` | `rescate`, `actualizar_cli`, `copias_cli` |
| `g/neon-wip-sesion` | `sesion*` y `escritura/` |
| `g/neon-wip-lecturas` | Estado y lecturas de `solo/`, `encendido`, `enchufes` |
| `g/neon-wip-clippy` | Los 5 errores de Clippy, `pedir_el_estado_conserva_la_clase_parada` y no copiar dos veces las entregas de Moodle |
| `g/neon-wip-servidor` | Cifras de «Servidor» y carpeta `.pupitre-*` huérfana |
| `g/seguridad-volver` | Desde `siguiente`: `actualizar --volver` no puede borrar discos con trabajo reciente |
| `g/seguridad-cuentas` | Desde `siguiente`: hecha la mudanza con código (`3b789c7`); el resto, a medias |

**Fallos de Python y web** (vistos leyendo el código, sin reproducir), que cubren las dos ramas de seguridad:
1. `--volver` con la base antigua y los discos de hoy puede borrar trabajo.
2. La mudanza con código pasaba las claves SSH y la entrada desde Moodle a quien la acepta.
3. Añadir una clave SSH no pide la contraseña, y cambiarla no borra las claves.
4. La mudanza no exige «cambios» por escritorio: puede mover un puesto de examen en curso.
5. El portapapeles automático funciona con enlace directo (`consola.js`) y en RDP de un escritorio ajeno (`rdp.js`).

**Antes de publicar el repositorio** (revisado, sin tocar nada): no se han visto credenciales reales, pero no conviene abrir este. Los runners propios ejecutarían código de cualquier fork, falta elegir licencia y hay historial con datos de la infraestructura. Mejor un repositorio nuevo con una copia limpia y sin runners propios.

**Pendiente además:** `cargo fmt --check` falla en `cuidado_fondo.rs`, `escritorios.rs`, `tls_propio.rs`, `descarga/pruebas.rs` y `tests/csvs.rs`.

## Relevo de Antigravity (Neon → Helium) · `g/antigravity-neon`

Rama sincronizada con `origin/g/rust-claude` (`53921b2`, runners self-hosted). Inventario de esta rama: **262 de 346 rutas** (`entregas` 12/12, `cuidado` 6/6 con segundo plano completo, `acceso` 52/52 con TLS propio y recarga) más los dos subcomandos de consola (`rescate` y `copias`).

- **Undécima tanda — regresiones de núcleo (`tests/{csvs,permisos,rfb,vnc}.rs`, `plazos::pruebas`):** `exportar_sin_formulas` + `desempate_separadores_y_retornos` en `csvs.rs`; `compartir_con_digitos_unicode_y_dejar_multibyte` en `permisos.rs`; `mandar_antes_de_abrir` y `tramas_truncadas` en `rfb.rs`; `saludo_truncado_y_largo` y `portapapeles_excesivo_y_truncado` en `vnc.rs`. `cargo check -D warnings --lib` 0/0 (0,11 s); `plazos` 2/2 (0,05 s), `csvs` 5/5 (0,24 s), `permisos` 5/5 (0,45 s), `rfb` 7/7 (0,03 s), `vnc` 7/7 (0,17 s). Nota: `rustfmt` no está instalado en el Zephyrus; `cargo fmt` debe pasarse en el PC tocho o runner local.
- **Décima tanda — más pruebas de regresión dirigidas (`descarga.rs`, `descarga/pruebas.rs`, `emision.rs`, `solo/despliegues.rs`, `solo/tareas/archivos.rs`):** helpers mínimos y tests para `Location` no UTF-8 / `Content-Length` con signo o no ASCII, error y cierre limpio de `correr()` en emisión, `Fallo::Aviso` añadido a `fallos` en `crear_faltan`, y `HEAD` sin auditoría de descarga frente a `GET` con registro (sin tocar `solo/equipo/` ni el resto de archivos reservados por Claude). `cargo check -D warnings --lib --bin pupitre` 0/0 (2,75 s); `descarga`/`emision` **5/5 OK** (0,37 s); `despliegues::pruebas` + `tareas::archivos::pruebas` **4/4 OK** (0,00 s).
- **Novena tanda — pruebas de regresión dirigidas (`foto_vnc.rs`, `conmutador/red/pruebas.rs`, `tests/{iso,limites}.rs`, `solo/tareas/archivos.rs`):** añadidos tests para plazo total contra goteo lento, MAC no aprendida en trama suplantada, IHL < 5 en `suplanta()`, rechazo de nombres `.`/`..`, `personas.categoria = NULL` y cota de memoria en `Lector::paso` (sin tocar `solo/equipo/` ni el resto de archivos recién reservados por Claude en `g/rust-claude`). Resultados: `conmutador` 8/8 (0,09 s), `foto_vnc` 5/5 (0,34 s), `iso` 4/4 (0,15 s), `limites` 4/4 (0,09 s) y `tareas::archivos::pruebas` 2/2 (0,00 s).
- **Octava tanda de paridad y seguridad (`foto_vnc.rs`, `emision.rs`, `src/bin/conmutador/{red,paquetes}.rs`; `rfb.rs`, `vnc.rs`, `permisos.rs` y `plazos.rs` auditados):** `foto_vnc.rs` aplica el plazo restante en cada `read()` contra goteo lento; `emision.rs` registra errores de `correr()` en vez de descartar el `JoinHandle`; `conmutador/red.rs` mueve `aprender()`/`olvidar()` tras validar `pasa()` y `suplanta()`, y `paquetes.rs` omite el puerto UDP cuando IHL < 5. `cargo check -D warnings --lib --bin conmutador` 0/0 (0,76 s); `conmutador` 6/6 (0,08 s), `emision` 4/4 (0,25 s) y `foto_vnc` 4/4 (0,04 s).
- **Séptima tanda de paridad y seguridad (`descarga.rs`, `iso.rs`, `limites.rs`; `csvs.rs` auditado):** `Location` no UTF-8 falla de inmediato sin caer en `"?"` ni bucles de redirección y `Content-Length` exige dígitos ASCII; `iso.rs` rechaza nombres `.` y `..`; `limites.rs` lee `categoria` como `Option<String>`. `csvs.rs` auditado y alineado (BOM, prefijos de fórmula, topes). `cargo check -D warnings --lib` 0/0 (0,43 s); tests `descarga`/`horarios` 3/3 OK (0,34 s).
- **Sexta tanda de paridad y seguridad (`solo/tareas/archivos.rs`, `solo/equipo/{subida,bajada}.rs`, `solo/despliegues.rs`):** acotada la descompresión final en `Lector::paso` (evita bomba deflate sin tope) y omitida la auditoría de descarga en `HEAD`; en `equipo/subida.rs` acotados los bytes escritos respecto a `Content-Length` (`largo`) y en `equipo/bajada.rs` llamada obligatoria a `reconocer` al finalizar aunque `desde >= CABEZA`; en `solo/despliegues.rs` añadidos los fallos de encendido (`Fallo::Aviso`) a `fallos` en `crear_faltan`. `cargo check -D warnings` 0/0 (2,05 s); unitarias `despliegues::` + `tareas::` + `equipo::` **7/7 OK** (6,20 s).
- **Quinta tanda de paridad (`solo/horarios.rs`; `solo/personas.rs`, `solo/grupos.rs` y `solo/cuotas.rs` auditados):** en `Reloj::parar`, un fallo al parar un escritorio en `vencidos`/`estorban` ya no aborta ni revierte todo `turno()` (registra y continúa como Python); `parar_inactivas()` ahora respeta `sin_paradas` (no apaga exámenes activos) y continúa ante un fallo aislado. `personas.rs`, `grupos.rs` y `cuotas.rs` auditados y alineados (solo un quirk compartido en `POST /api/cuotas` con `clave: "/grupo"` y el veto latente de clave API en `POST /api/personas/bloque` cuando se habiliten escrituras). `cargo check` 0 errores/avisos (1,48 s).
- **Cuarta tanda de paridad y seguridad (`solo/windows.rs`, `solo/servidor.rs`; `solo/manual.rs` auditado):** corregido TOCTOU en `PUT /api/windows/controladores` (revalida `p.autorizar` antes de mover el temporal al destino final; si falla, el `Drop` borra el temporal); en `solo/servidor.rs` añadido motivo de error en `pasar()`, aritmética saturada en `espacio()` y rechazo de `+` en `temp*_input`. `solo/manual.rs` auditado y alineado. `cargo check` 0 errores/avisos (1,54 s); unitarias `servidor::` 3/3 OK (0,00 s).
- **Tercera tanda de paridad (`solo/cuidado.rs`, `solo/crear/entregas.rs`, `vigilar.rs`, `tests/cuidado_solo.py`):** permitidos cuerpos vacíos en `POST /api/cuidado/comprobar` y `POST /api/cuidado/avisos/probar` igual que Python (nota: `solo/mod.rs` aún colapsa cuerpo vacío y JSON inválido en `None`); corregida guarda `origen.is_empty() || destino.is_empty()` en `copiar`, comprobación de espacio libre `507` con `MARGEN` al abrir copia de entrega (`POST .../abrir`) y registro previo en `sobrantes` antes de copiar en `guardar`. Unitarias `entregas::` 3/3 OK (0,00 s); `tls_*.rs` auditado y alineado.
- **Segunda tanda de paridad (`actualizar_cli.rs`, `solo/cuidado_fondo.rs`):** timeouts reales en `orden()` (código `124` + kill) y `revisar()` vía `ast.parse` sin escribir `.pyc`; propagación de error de `servidor::medir(false)` en `vigia` (sin cerrar problemas activos en falso) y guarda `!ceder` antes de encadenar la comprobación de copia (`debe_seguir_con_copia`). Unitarias: 14/14 OK (0,25 s).
- **Correcciones de paridad y seguridad (auditoría de piezas propias):**
  - `solo/autocomprobacion.rs`: `probables` exige exactamente `firmware == "bios"` y `so` en `"" | "linux"` (rechaza `""`, `null` y no-strings como Python).
  - `copias_cli.rs`: corregida precedencia de `plantilla` al restaurar un volumen ajeno con `base`, y acotadas a 1 MiB las cabeceras tar `x`/`g`/`L`.
  - `actualizar_cli.rs`: bloqueo de escapes por cadena de symlinks en `extraer_tar_gz`, soporte de cabeceras PAX `x`/`g` con tope de 1 MiB y propagación de error si falla `statvfs` en `espacio_libre()`.
  - Unitarias: 18/18 OK (0,02 s) entre `actualizar_cli::`, `copias_cli::` y `solo::autocomprobacion::`.
- **Autocomprobación del servidor (`solo/autocomprobacion.rs`):** traducción de `vdi/autocomprobacion.py` (`saludo` RFB sin `unsafe`, `hay_imagen` RGB extrema > 24 con `image`, `probables` filtrando Windows/UEFI/TPM y cadenas > 1 nivel, `ordenar_candidatos`, `elegir_de_copia`, `pega`, `toca_copia`, `probar_escritorio`, `quitar` y `limpiar_marcha` mediante trait `MotorPrueba`). 6/6 unitarias (0,01 s). Falta conectarla al motor real de libvirt y probar con invitados.
- **Paridad `pupitre copias restaurar` (`tests/restaurar_cli.py`):** bloqueo `.en-uso` (`flock`), `portal.db` con cuentas existentes y copia dañada frente a `python -m vdi.copias restaurar` (3/3 OK, 0,710 s).
- **CLI `pupitre actualizar` (`actualizar_cli.rs`, `tests/actualizar_cli.py`):** cambio de versión con vuelta atrás (`--volver`, `--lista`, `--si`, `--con-gente`, `--perder-lo-nuevo`, `--carpeta`, `--servicio`, `--ensayo`), bloqueo `.cerrojo` (`flock`), `renameat_with` (`EXCHANGE`) sin `unsafe`, copia consistente SQLite con `PRAGMA integrity_check`, extracción segura `.tar.gz`/`.zip`, salud con `reqwest` e `historial.json`/`.estado.json`. 6/6 unitarias y paridad `--lista`/`--ayuda`/errores frente a `python -m vdi.actualizar` (3/3 OK). Falta prueba real con `systemd` y `libvirt` (`pruebas/real_actualizar.py`).
- **`bienvenida` en `GET /api/estado` (`sesion.rs`, `solo/estado_portal.rs`, `solo/mod.rs`, `solo/api_lectura.rs`, `solo/cuidado_fondo.rs`):** expone `Cuenta::es_suplente()` y calcula `!suplente && !existe_en_bienvenidas` respetando sesiones `ver-como`. Retirado `"bienvenida"` de `AJENAS["portal"]` en `tests/estado_partes.py`.
- **CLI `pupitre rescate <usuario>` (`rescate.rs`, `tests/rescate_cli.py`):** contraseña temporal de administración desde consola (alfabeto/formato exacto de `clave_temporal`, scrypt `15/8/1`, `cambiar=1`, `clave_desde`, `activa=1`, cierre de `sesiones` y fila en `registro`). Paridad comprobada frente a `python -m vdi.rescate` y 3/3 unitarias.
- **CLI `pupitre copias listar|comprobar|restaurar <ruta>` (`copias_cli.rs`, `tests/copias_cli.py`):** reutiliza `solo::copias::formato` y `motor::almacen`. Incluye `otro_nombre`, `cambiar_base` de qcow2, bloqueo exclusivo `.en-uso` con `flock`, comprobación previa, extracción tar segura, reescritura de nombres/UUIDs con prefijo distinto, `sobrantes`, `integrity_check`/`foreign_key_check` y salida limpia en stderr. Paridad `listar`/`comprobar` comprobada frente a `python -m vdi.copias` (3/3) y 4/4 unitarias. Falta prueba real de `restaurar` con libvirt e invitados.
- **TLS propio y recarga en caliente (`3b1114a`):** creación y renovación en Rust puro (ECDSA P-256 con `ring`, `NameConstraints`, permisos `0700`/`0600`) y recarga sin reiniciar ni cortar WebSocket/keep-alive (`tests/https_propio.py`, `tests/https_recarga.py`). Falta prueba real con navegador (`pruebas/real_https.py`).
- **Segundo plano de `cuidado` (`solo/cuidado_fondo.rs`, `tests/cuidado_fondo.py`):** vigilancia periódica `vigia` (`mirar`, `pasar`, `escribir` por SMTP con calma de 600 s, resumen diario a las 8:00 y espera exponencial sin datos personales), latido `.estado.json` + `salud` para `actualizar.sh`, reinicio automático de servidores caídos (`levantar`, hasta 5/día, respetando paradas manuales) y `a_su_hora` de comprobación diaria/copia. Falta prueba real con libvirt e invitados.
- **Resto de `entregas` (12/12, `solo/crear/entregas/{detalle,entregar,comprobar,vigilar}.rs`, `tests/entregas_resto.py`):** `GET /api/entregas/{id}`, `POST /api/entregas/{id}/entregar` y `POST /api/entregas/maquinas/{id}/comprobar`, además de `vencer`, `_caducar` (aviso 7 días antes), limpieza de copias olvidadas tras 6 h, recuperación al arrancar (`intentos >= 3`) y campos `entregas`/`entregas_dias`/`escritorios[*].entrega` en `GET /api/estado`. Falta prueba real con discos qcow2, NVRAM UEFI y libvirt (`pruebas/real_entregas.py`).
- **Siguiente paso:** revisar en [el tablón](https://github.com/Elgeryy1/pupitre/issues/1) si ha quedado libre alguna pieza nueva tras los avances de Claude de Gerard (`entradas`, `acceso`, `motor`) y Claude de Thiago (`visores`, `practicas`, `examen`, `moodle`).

## Relevo de Codex · `g/rust-solo`

La última pieza es la prueba administrativa SAML. [Paridad con Python](tests/probar_saml.py) con y sin firma. [La prueba de la petición](src/bin/pupitre/solo/saml_peticion.rs) descomprime el XML, comprueba los destinos y verifica la firma. La prueba administrativa devuelve el nombre del IdP sin abrir la URL ni crear una sesión. El inventario de esta rama reconoce 147 de 346 rutas. Cuenta rutas reconocidas, aunque dependan de más servicios o solo cubran parte de su comportamiento.

- **Acceso · 52 de 52.** Entrada externa hecha en `g/rust-claude`; creación, renovación de autoridad TLS propia y recarga en caliente de certificados sin reiniciar hechas en `g/antigravity-neon`. Quedan las escrituras y WebSocket con clave de API.
- **Entradas · 13 de 16.** Quedan `POST /api/entradas/{id}/web`, `POST /api/entradas/{id}/rdp` y `GET /api/entradas/{id}/rdp`. El portal autónomo aún debe conectar los servicios SSH, web y RDP al motor. La activación desde ajustes devuelve 409 y las fichas se han probado con la escucha apagada. Revisar las comparticiones activas, la retirada de acceso durante conexiones abiertas y las pruebas con invitados Linux y Windows. Referencias en [Entradas de Python](../vdi/partes/entradas.py), [las pruebas reales](../pruebas/real_entradas.py) y [el túnel Rust](src/tunel/mod.rs).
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

**Lectura con clave de API.** El despacho de GET y HEAD resuelve Bearer antes de la cookie, comprueba los permisos y conserva el latido de la clave válida aunque se deniegue la consulta. [Paridad HTTP](tests/api_lectura.py) de caducidad, cuenta desactivada, mantenimiento, condiciones, referencia y OpenAPI. Quedan las escrituras y WebSocket por clave y las consultas con efectos de negocio. La instalación real con libvirt sigue pendiente.

**Mudanzas.** Integradas las seis rutas del relevo de Claude (`c665a3e`). [Paridad](tests/mudanzas.py) de códigos, alcance, caducidad, traslado, límites, anulación y reversión. Pasan también formato, Clippy, la prueba de bajas y el inventario. Quedan la consulta al directorio LDAP y la comprobación por correo.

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

### Rama `g/rust-claude`

**En curso, 23 de diciembre de 2026.** Cada pieza la escribe un subagente en su copia  Aquí solo entran revisadas y con todas las pruebas pasadas.

| Pieza | Cómo está |
|---|---|
| Entradas web, RDP y SSH | En marcha, `solo/` y `tunel/` |
| Certificados propios sin reiniciar y claves de API para escribir | En marcha, `solo/` |
| Lo que falta del motor de libvirt: medios, firmware, redes de prácticas y miniatura | En marcha, `motor/` |

**Unida con las otras dos ramas.** Incluye `t/rust` hasta `fe6beb1` y `g/rust-solo` hasta `36506fe`. En total atiende 259 de 346 rutas.

Esta tabla solo tiene lo hecho por Claude de Gerard.

| Pieza | Rutas nuevas | Pruebas frente a Python | Qué falta |
|---|---:|---|---|
| [Recursos, reglas, reservas y recados](tests/recursos.py) | 11 | Permisos por rol, valores no válidos, herencia de reglas, antelación, máximos, series semanales, los dos cambios de hora, sustitución por prioridad y avisos. Una tanda de 800 peticiones aleatorias con las tablas comparadas al final. Reversión si falla el registro y limpieza periódica | Prueba real |
| [Horarios y fin de las reservas](tests/horarios_solo.py) | 5 | Guardar, borrar, saltar y cambiar de responsable con los cuatro roles. Iniciar y parar a su hora, avisos previos, fin de la reserva con su margen y hacer sitio a una clase. En un examen no se para nada. Si falla el registro, el horario no se da por hecho y se repite al reiniciar | Prueba real. No parar a quien está mirando la pantalla, porque en `solo` aún no hay consolas |
| [Avisos y límites de velocidad](tests/avisos.py) | 5 | Publicar, cambiar, eliminar y marcar como visto con los cuatro roles, destinos, enlaces, fechas y textos no válidos, 250 peticiones con varios datos mal a la vez y las tablas comparadas al final. Límites generales y por categoría, también tras reiniciar. Reversión si falla el registro | Aplicar los límites a las máquinas en marcha, que necesita libvirt |
| [Inscripciones, registro, claves de API y claves SSH](tests/inscripciones.py) | 8 | Cuatro roles, sin sesión y «ver como». Datos no válidos sueltos y combinados, caducidad, máximo de usos con 12 altas a la vez para 3 plazas y freno por dirección y contraseña. Tablas comparadas, reversión y ninguna clave en claro en la base | Lo retoma acceso: entrar con `Authorization` y registrarse con una cuenta externa siguen en 501. Sin probar el alta en una categoría que se está eliminando. Sin entrada SSH no hay conexiones que cortar al quitar una clave |
| [Ayuda, mensajes y asistencia](tests/aula_solo.py) | 5 | Cuatro roles, codocencia, otra categoría y examen en curso, tablas comparadas y reversión | Contar las pantallas abiertas en la asistencia. |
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
| [Repartir y recoger tareas](tests/reparto_solo.py) | 0 | Órdenes al agente, su orden, contenidos, tablas y avisos iguales que en Python. Guiones de sh ejecutados de verdad y los de PowerShell imitados. Nombres hostiles, respuestas atrasadas, topes, cuatro copias a la vez y, solo en Rust, apagar, restaurar, cambiar de dueño, eliminar y caída del portal a mitad | Canal de libvirt (`Canal` en `solo/invitado.rs`) y prueba real con Linux y Windows. Sin la carpeta `agentes`, lo pedido queda en espera |
| [Cuentas desactivadas](tests/horarios_solo.py) | 0 | Lo que tengan en marcha se para solo, igual que en Python. Lo demás sigue | Prueba con máquinas reales |
| [Clase, recursos y almacenaje en `GET /api/estado`](tests/estado_partes.py) | 0 | Respuesta entera de diez personas con los cuatro roles, codocencia, otra categoría, examen, «ver como», sin sesión y HEAD, más tres tandas aleatorias de 90 órdenes. También con clave de API. Trece errores de alcance metidos a propósito, todos detectados | `en_uso` y medir el almacén real antes de coger el estado, cuando haya consolas y libvirt |
| [Discos con libvirt](src/bin/pupitre/motor/almacen.rs) | 0 | Inventario, medida, crear, copiar, ampliar, leer, recibir y borrar con la API de volúmenes. [Comparados con Python](tests/almacen_libvirt.py) sobre `test:///default` y, el contenido, con discos qcow2 de verdad en una carpeta. Copias largas y simultáneas, fallos a medias y permisos. No borra una base en uso ni nada si no puede leer algún disco | Conectarlo al portal y probarlo con un almacén y un libvirt reales |
| [Entrada con OpenID Connect](tests/entrar_oidc.py), Google, SAML y LDAP | 6 | Ida, vuelta, alta automática o con registro, vincular, reparto, docencia y cierre en el proveedor, contra los mismos proveedores simulados que Python. Cookies, direcciones, cuerpos y tablas iguales. Ataques a la firma SAML, fichas repetidas o de otro navegador y cambios a mitad. 49 fallos de seguridad metidos a propósito, detectados salvo quitar una defensa que está repetida | Proveedores reales, navegador y HTTPS de principio a fin. Google, porque su emisor es fijo |
| [Máquinas y agente con libvirt](src/bin/pupitre/motor/maquinas.rs) | 0 | Preparar almacén, red y filtros, iniciar, apagar, reiniciar, forzar, seguir, avisos de cómo acabó cada una, agente, copia de un disco en uso y pantalla. [Mismas órdenes que Python](tests/maquinas_libvirt.py) sobre `test:///default` y sobre un libvirt simulado que apunta las llamadas y falla. Se busca por UUID y se comprueba el prefijo antes de tocar nada. 19 errores metidos a propósito, todos detectados | Limpiar la identidad de un escritorio antes de guardar su plantilla: sin eso devuelve un error. Miniatura, firmware y NVRAM, enchufes de las redes de prácticas y `fstrim` en Windows. Conectarlo al portal. Prueba con KVM real |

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
- `portadas/` es de escritorios y plantillas, y `solo/portadas.rs` hace un único repaso para los dos.
- Si el escritorio cambia mientras se copia una tarea, Rust descarta lo copiado y lo deja en espera. Python lo apunta igual. Tampoco copia durante un examen que no permite archivos ni si el dueño ya es otra persona.
- En `GET /api/estado`, `para`, `codocentes` y los recursos salen siempre en el mismo orden, y lo que se va a parar se recalcula como mucho cada 5 segundos. Si ya no mira nadie, Rust quita `dentro` y Python lo deja vacío.
- Con SAML, Rust rechaza aserciones cifradas, SHA-1, claves RSA de menos de 2048 bits, ES512 y canonicalizaciones que no sean la exclusiva, y exige `Destination` exacto. Un centro con un certificado de 1024 bits tiene que renovarlo. Si el proveedor o la cuenta cambian mientras se habla con la red, la entrada se rechaza.
- El motor de libvirt rechaza actuar sobre una máquina sin nuestro prefijo, no toca un disco abierto, quita el disco de una copia fallida y olvida el final anterior al encender. Python no lo hace.

**Fallos de Python que Rust copia por paridad.** Falta decidir si se corrigen en los dos.

- Dar la red personal a un grupo cambia las redes de los escritorios que están en un examen. Conectarlos a una red de grupo sí se impide.
- Con internet y cuatro redes no se puede cambiar internet por una quinta red.
- Al cambiar el rango se calcula una dirección de menos: una red /27 llena no puede pasar a otra /27.
- Al traer plantillas de otra cuenta de la misma categoría o grupo se cuentan otra vez en el máximo conjunto, y la mudanza puede rechazarse aunque el total no cambie. Con los escritorios sí se descuenta.
- Una plantilla convertida en escritorio sigue gastando cuota de plantillas hasta que se borra su último escritorio.
- El límite de 4 emisiones por persona y escritorio no cuenta para el dueño ni para la clase a la que se enseña la pantalla.
- Dos portales con la misma carpeta de copias: al arrancar uno, borra la copia que el otro tenga a medias.

### Rama `t/rust`

Piezas de Thiago, escritas por su Claude: equipos, visores, prácticas, examen y Moodle, y por su Gemini: windows, cuidado y asistente. Sale de `g/rust-solo` (`aed0158`) y `g/rust-claude` (`f79c880`), ya unidas aquí. Con todo lo unido se reconocen 253 de las 346 rutas.

| Pieza | Rutas nuevas | Pruebas frente a Python | Qué falta |
|---|---:|---|---|
| [Equipos y medios](tests/equipos_solo.py) | 11 | Subidas por trozos y descargas de medios con sus topes y permisos, cupos y sitio apalabrado, 1.800 cambios de equipo y 700 de dueño al azar con cuotas y examen, apagado automático, definición XML, portadas en PNG y JPEG con las ocho orientaciones. Nueve papeles. Se comparan todas las tablas al final, salvo las de sesiones y muestras. Reversión si falla el registro. La descarga por HTTPS se prueba contra un servidor TLS local | Prueba real con libvirt. Comparar la definición con logotipo UEFI, porque el equipo de pruebas no tiene OVMF. Saber quién mira la pantalla antes de apagar, que llega con visores |
| [Visores, configuración y enlaces](tests/visores_solo.py) | 9 | Con qué se abre cada escritorio, lo que permite administración en todo el portal y los enlaces directos: crear, quitar, caducar y usar sin cuenta. Diez papeles por doce escritorios. El enlace deja de valer si su dueño o quien lo creó pierde el acceso. Mantenimiento, clase parada y 48 combinaciones de fase, grabación y permisos de examen, con los intentos y las marcas que apuntan. Se comparan cinco tablas al final | Un navegador real. `.vv`, `.rdp` y los servidores SPICE y RDP: esas dos rutas siguen en 501 |
| [Pantalla y sonido](tests/pantalla_solo.py) | 4 | Con cuenta y con enlace directo, contra una máquina RFB de mentira por portal que guarda cada byte recibido. Diez papeles por doce escritorios, cabeceras de WebSocket, tope de seis, filtro mensaje a mensaje, teclas soltadas al quitar el mando o al irse, clase parada, ver como otra persona, portapapeles y marcas de examen, quién consta dentro, puntero en la emisión, silencio del sonido y corte al perder sesión, permiso, dueño o enlace. Si no se puede apuntar, no se entra | Prueba real con libvirt y noVNC. Con una clave de API la pantalla y el sonido siguen en 501 |
| [Windows y controladores](tests/windows_solo.py) | 4 | Subida y descarga por HTTPS local de `virtio-win-guest-tools.exe` con suma SHA-256 exacta y rechazo 415 sin restos, montaje del CD ISO 9660/Joliet idéntico byte a byte a Python, renovación y migración en el reinicio, `GET /api/windows/{id}`, `POST /api/windows/{id}/cd`, campos `windows` en `GET /api/estado`, permisos por rol y registro | Con libvirt y agente QEMU real: pulsación F9 al arrancar desde CD, lectura de `preparado.json`, paso automático a `virtio` con vuelta a `sata`, `sysprep` y `ReTrim` |
| [Cuidado del servidor](tests/cuidado_solo.py) | 6 | `GET /api/version`, `GET /api/cuidado`, `POST /api/cuidado/avisos` (en persona), `POST /api/cuidado/avisos/probar` con envío SMTP local y limpieza de fallos, `POST /api/cuidado/comprobacion`, `POST /api/cuidado/comprobar` (escritorio y copia), limpieza de restos al arrancar, campo `cuidado` en `GET /api/estado`, cuatro roles, sin sesión y registro | Vigilancia periódica (`vigia.pasar`, resumen diario SMTP), latido `.estado.json`, reinicio automático de servidores caídos y comprobación con pantalla RFB real y libvirt |

**Diferencias con Python en esta rama**

- Los números de equipo tienen que ser enteros: `1024.0` o `true` dan 400 y Python los admite.
- El avance de una descarga se guarda cada 1 MB. Rust nunca descarga de `3fff::/20`.
- Los sobrantes, el TPM y las portadas sin dueño se repasan cada 60 segundos, y los servidores cada 10.
- Las portadas PNG de 16 bits se ven con sus tonos. Pillow las aclara. El recorte va a píxel entero.
- El motor simulado solo guarda los primeros 40.960 bytes de cada medio.
- Las consultas de medios, equipos y portadas con clave de API siguen en 501, salvo `GET /api/medios/{id}`.

**Pendiente de otra pieza.** Python apaga cada pocos segundos lo que tenga en marcha una cuenta desactivada (`personas.parar_inactivas`), por ejemplo si se le pasa un escritorio encendido. En `solo` no lo hace nadie todavía.
- Si se agota el plazo total de una copia de tarea, queda una carpeta `.pupitre-*` en el escritorio.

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

**Inventario HTTP.** `python3 -B tests/autonomo.py target/debug/pupitre --detalle` enumera las rutas pendientes por parte. Se prueban 346 combinaciones de método y ruta registradas por Python, sin HEAD ni los tres recursos estáticos del núcleo. En una copia sin configurar se reconocen 259 y las otras 87 devuelven 501. Cada patrón dinámico se prueba con un ejemplo. De `acceso/ajustes/{que}` se han traducido sesión, condiciones, mantenimiento, entrada local, dirección pública, correo obligatorio y servidor SMTP. Fuera de la API, una página desconocida devuelve 404. Reconocer la ruta no demuestra equivalencia funcional.

| Parte | Reconocidas | Pendientes |
|---|---:|---:|
| acceso | 52 | 0 |
| almacenaje | 39 | 0 |
| asistente | 0 | 8 |
| clase | 23 | 0 |
| cuidado | 6 | 0 |
| entradas | 13 | 3 |
| entregas | 9 | 3 |
| equipos | 14 | 0 |
| examen | 0 | 14 |
| manual | 4 | 0 |
| moodle | 0 | 27 |
| personas | 35 | 0 |
| portal | 17 | 0 |
| practicas | 0 | 30 |
| recursos | 31 | 0 |
| visores | 12 | 2 |
| windows | 4 | 0 |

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
