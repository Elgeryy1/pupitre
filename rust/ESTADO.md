# Paso del servidor a Rust

La referencia de partida es `a21374949d8f921fbcebc0c24b6c4bf640ce35c0`. La instalación sigue usando Python. Todo lo que depende de libvirt está **sin probar con máquinas reales**.

| Pieza | Commit de Python | Pruebas que pasa en Ubuntu (WSL) | Qué falta |
|---|---|---|---|
| Horarios | `a213749` | 5 pruebas de permisos, medianoche, reinicio, aviso, festivos, ocupación y 14 entradas frente a Python. Al reintentar se vuelve a exigir permiso para parar, diferencia avisada en el tablón | Conectar recursos, el alcance ampliado del portal y el servicio real |
| ISO 9660 y Joliet | `a213749` | 3 pruebas con lectura de ambas raíces, nombres no válidos y dos imágenes idénticas byte a byte a Python | Integrar el CD de preparación y probar su lectura en Windows |
| CSV | `a213749` | 4 pruebas, 1.500 lecturas comparadas con Python, exportación, límites y protección de fórmulas | Integrar personas y prácticas. Se conserva el error 500 de la referencia cuando solo hay BOM, avisado en el tablón |
| Límites | `a213749` | 3 pruebas con SQLite, XML y dominio simulado, 84 entradas comparadas con Python. Repetidas con la biblioteca libvirt instalada | Conectar el motor, probar en caliente con libvirt y validar la ruta de recursos |
| Plazos | `a213749` | 2 pruebas de éxito, error, tiempo agotado, rechazo inmediato y recuperación sin otro hilo | Conectar las llamadas de motor y copias |
| Permisos | `a213749` | 4 pruebas con SQLite en memoria. Matriz de 8 personas, 96 cambios frente a Python, grupos secundarios y reversión al fallar la escritura | Integrar rutas y comprobar las respuestas HTTP con las sesiones del portal |
| Túnel SSH | `a213749` | 5 pruebas, servidor SSH local con clave admitida y rechazada, reutilización, caducidad y 300 comparaciones de puertos | Conectar el motor y el paso local de visores. El guion del invitado se ha comparado con Python sin ejecutarlo en una máquina |
| Foto VNC | `a213749` | 3 pruebas con sockets. Píxeles BGRX y órdenes idénticos a Python, límites, plazo y rechazo | Motor y captura real con 3D. Si se solapan rectángulos se cuenta su área dos veces, como en Python. Avisado en el tablón |
| Emisión | `a213749` | 3 pruebas con pantalla simulada. Dos espectadores, recortes, cursor, cierre y JPEG decodificado con Pillow | WebSocket, permisos de aula, grabación e integración real |
| Canales SPICE | `a213749` | 5 pruebas de teclado, ratón, USB, agente, límites y canales locales con comparación de texto y tamaño | Integración con visores, cliente gráfico y USB físico |
| Cliente VNC | `a213749` | 5 pruebas con pares de sockets, comparación de órdenes con Python y 50 millones de bytes comprimidos con límite de salida | Conectar a visores y probar sonido y texto en una máquina |
| Filtro RFB | `a213749` | 5 pruebas de clase y examen, 512 comparaciones con Python, fragmentación y límite de teclas | Conectar al WebSocket del portal y probar en clase |
| Conmutador | `a213749` | 5 unitarias y comparación de procesos con 1.684 tramas UDP, incluidas tramas rotas | Integración al traducir redes y prueba real de recursos, caída y recuperación |

## Probar

Desde `rust/`, con Rust estable y Python 3.14 en Linux, ejecuta `cargo fmt --check`, `cargo clippy -- -D warnings` y `cargo test`. Las pruebas de comparación leen los módulos de Python del mismo árbol.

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
