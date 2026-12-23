# Probar Pupitre con la entrada en Rust

Desde `rust/`, en Linux con Rust estable y el entorno de Python 3.14 de Pupitre activado. Para las comparaciones hacen falta `../requisitos.txt`, libvirt-python y Pillow. La preparación de Ubuntu está en [el flujo de Rust](../.github/workflows/rust.yml).

```bash
cargo build --release --bin pupitre --example consolas
cargo build --example consolas
cargo test --test portal
```

La prueba abre puertos locales libres y una base temporal, usa el motor simulado del repositorio y cierra los procesos al terminar. Comprueba los archivos web, la entrada con sesión, cabeceras, origen, límites, intercambio WebSocket, transferencia por trozos y vuelta de Python tras una caída.

## Probar la entrada sin el servidor de Python

Desde `rust/`, ejecuta `cargo test --locked --test solo`. Las pruebas crean sus propias copias temporales en bucle local y las eliminan al terminar. Nunca marques una base real. La prueba de primer acceso usa el código privado de la copia. Al crear la primera cuenta, el código queda invalidado y se quita el archivo. Si falla el registro, la cuenta no se crea y se puede reintentar.

El modo `solo` usa el motor simulado si no se indica `PUPITRE_LIBVIRT`. Para pruebas vale `test:///default`; nunca apuntes al libvirt de una instalación en uso. Sirve para probar por HTTP lo que ya está traducido. La interfaz completa aún necesita el modo `delante`. Consulta el [inventario de rutas](ESTADO.md#para-seguir).

## Conmutador opcional

El [parche](conmutador.patch) está preparado para la referencia `b6b4f4d` y queda sin aplicar. Desde la raíz, `git apply --check rust/conmutador.patch` comprueba si encaja sin cambiar nada. Desde `rust/`, `cargo test --test conmutador` lo aplica solo a una copia temporal y prueba las dos opciones, incluida la recuperación del puerto tras una caída.

Para probarlo en una copia desechable que ya lleve el parche, compila desde `rust/` con `cargo build --release --bin conmutador`. En el entorno de la instancia de prueba, arranca Python con `VDI_CONMUTADOR="$PWD/target/release/conmutador" bash python-local.sh`. El valor debe ser una ruta absoluta. El conmutador se ocupa de la red de prácticas. Si se quita la variable y se reinicia la instancia, vuelve a arrancar la versión de Python.

## Arranque manual

Solo en una instancia de pruebas aislada, con sus propios datos, prefijo y puertos libres. El proceso de Python usa el motor de la instancia. Conserva su configuración de pruebas. No lo arranques sobre los datos ni las redes de un portal en uso.

En la primera terminal, desde `rust/` y con el entorno de esa instancia.

```bash
PUPITRE_CONSOLAS="$PWD/target/release/examples/libconsolas.so" PUPITRE_PUERTO_PYTHON=8089 bash python-local.sh
```

En otra terminal, desde `rust/`, exporta el mismo `VDI_DATOS` absoluto que usa Python si quieres que Rust lea las sesiones. Si no está definido, delega también esas consultas.

```bash
VDI_ESCUCHA=127.0.0.1 VDI_PUERTO=8088 PUPITRE_PUERTO_PYTHON=8089 PUPITRE_WEB="$PWD/../web" target/release/pupitre
```

Abre `http://127.0.0.1:8088/`. Debe aparecer la web habitual. Si se para Python, la web sigue disponible y las rutas delegadas devuelven 502. Al arrancarlo de nuevo, la siguiente petición vuelve a pasar sin reiniciar Rust. Las conexiones WebSocket interrumpidas se tienen que abrir de nuevo.

La entrada es HTTP. No la expongas a una red sin cifrar. El puerto interno es de confianza local, solo para el proxy. Python escucha en la dirección de bucle local y acepta la IP que le pasa Rust desde ahí. Rust descarta las cabeceras de reenvío del cliente y conserva el origen y el host de la petición. El portal sigue aplicando los controles de sesión, origen y tamaño a las rutas delegadas, incluidas las excepciones para proveedores externos y subidas por trozos.

## Consolas por WebSocket

El adaptador se compila aparte para que el servidor HTTP pueda funcionar sin cargar Python. Cargo deja la biblioteca de Linux en `target/release/examples/libconsolas.so`. Compílala con el mismo Python del portal. En la primera terminal, antes de arrancar la instancia de prueba, ejecuta `export PUPITRE_CONSOLAS="$PWD/target/release/examples/libconsolas.so"`. Sin esa variable siguen las consolas de Python.

El proceso de Python conserva la autorización de cada conexión, el límite de espectadores y la revisión de permisos en directo. Carga el filtro RFB de Rust antes de importar el portal y el examen. Si el docente retira el control, se sueltan las teclas y los botones pulsados. La petición de imagen sigue pasando.

Con la misma variable, el cliente VNC de Rust recibe el canal de sonido del navegador y las órdenes de tamaño y portapapeles del visor. Al retirar la cuenta se corta el sonido en la siguiente comprobación de permisos. Los descriptores de pantalla se transfieren por un par de sockets locales sin abrir un puerto adicional.

En el aula, dos personas que miran el mismo escritorio comparten una conexión de imagen. El portal sigue revisando el permiso aunque la pantalla esté quieta. Al salir la última persona se cierra el canal.

En la ruta de miniatura, si la captura directa falla, la biblioteca obtiene una imagen por VNC. Espera a recibir toda la pantalla aunque el invitado mande dos veces el mismo recuadro.

## CSV de personas

El adaptador activado con `PUPITRE_CONSOLAS` también conecta el lector CSV de Rust a las altas y cambios. Un archivo que solo contenga la marca de codificación devuelve 400 y «El archivo está vacío.». Python conserva las comprobaciones de permisos y guarda los cambios. Sin el adaptador se usa el lector original.

## Sesiones en lectura

Con `VDI_DATOS` compartido, Rust atiende GET y HEAD de `/api/acceso/sesion` y `/api/docentes` con la cookie `vdi_sesion` y la marca del navegador. La consulta de docentes exige como mínimo el rol docente y respeta la categoría. Abre `portal.db` en modo de solo lectura y solo para el esquema 5. No prolonga sesiones. Python conserva las migraciones, las escrituras, las claves de API y los casos que requieren el estado del servicio de correo. Si la base no está disponible o cambia de versión, se vuelve a consultar a Python.

Para volver a la versión anterior, para los dos procesos de prueba y usa el arranque habitual de Python. El binario de Rust no instala servicios ni modifica el esquema.
