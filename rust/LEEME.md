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

## Servidor nuevo, sin Python

En modo `solo`, Rust puede empezar con una carpeta de datos que no existe. Crea la base, el código de la primera cuenta y, con `PUPITRE_LIBVIRT`, el almacén, la red y los filtros. Repetir el arranque no cambia nada. Solo se ha probado con el controlador de pruebas de libvirt y con uno simulado: **falta una máquina con KVM**.

**Aún no sirve para un centro.** Este modo solo escucha en el propio servidor (`127.0.0.1`) y no lee `VDI_PROXY`: detrás de un proxy, el freno de contraseñas y la actividad ven a todo el mundo con la misma dirección. Tampoco tiene `vdi.rescate`, que da una contraseña temporal si nadie de administración puede entrar.

### Qué hay que empaquetar

| Qué | Dónde va | Si falta |
|---|---|---|
| `target/release/pupitre` | `programa/bin/` | |
| `target/release/conmutador` | Junto a `pupitre` | Avisa. No hay redes de prácticas |
| `web/`, con `web/novnc` y `web/ironrdp` descargados y comprobados como en `instalar.sh` | `programa/web/`, en `PUPITRE_WEB` | Sin `web` no arranca. Sin los otros dos avisa, y no hay pantalla o escritorio remoto en el navegador |
| `ayuda/` | `programa/ayuda/`, junto a `web` | No arranca |

El logotipo de arranque, las tablas del firmware y el esquema de la base van dentro de `pupitre`. Compilar sigue necesitando `vdi/arranque.bmp` y `vdi/firmware.py`. Las licencias de lo empaquetado tienen que ir con ello.

Del sistema hacen falta libvirt con QEMU y KVM (la biblioteca `libvirt.so.0`, la cuenta `libvirt-qemu` y el grupo `kvm`), OVMF en `/usr/share/OVMF`, `swtpm` para Windows 11 y `openssl` para SAML. La cuenta del portal tiene que estar en el grupo `libvirt`.

### Primer arranque

1. Inicia el portal. Crea `portal.db` y `codigo-instalacion` en `VDI_DATOS`, que solo puede leer su cuenta. El código no sale en el registro.
2. Abre la web, escribe el código y crea la cuenta de administración. El archivo del código se borra.
3. Copia la plantilla de fábrica en el almacén `vdi` con el nombre `base-debian13-xfce-2.qcow2` y reinicia el portal, que la da de alta. `libvirt-qemu` tiene que poder leerla. Sin ella el portal funciona, y se puede instalar un sistema desde un ISO.

Para el paso 3, esto hace lo mismo que `instalar.sh`. **Sin probar**:

```bash
V=base-debian13-xfce-2.qcow2
virsh -c qemu:///system vol-create vdi /dev/stdin <<FIN
<volume><name>$V</name><capacity unit='GiB'>20</capacity><target><format type='qcow2'/>
<permissions><mode>0400</mode><owner>$(id -u libvirt-qemu)</owner><group>$(getent group kvm | cut -d: -f3)</group></permissions></target></volume>
FIN
virsh -c qemu:///system vol-upload --pool vdi "$V" debian13-xfce.qcow2
virsh -c qemu:///system pool-refresh vdi
```

Si falta `portal.db` pero en la carpeta hay portadas, entregas, vídeos o secretos, el portal no arranca y no toca nada. Con una base vacía se borrarían por no tener dueño. Recupera `portal.db` de una copia o elige otra carpeta.

### Ejemplo de servicio del usuario

Es un ejemplo: ningún instalador lo pone. Usa una carpeta distinta de `~/vdi`, que es la de la instalación con Python. **No lo inicies en un servidor con un Pupitre en uso**: los dos compartirían almacén, red y nombres.

```ini
# ~/.config/systemd/user/pupitre-rust.service
[Unit]
Description=Pupitre en Rust, en pruebas
StartLimitIntervalSec=0

[Service]
Environment=PUPITRE_MODO=solo PUPITRE_LIBVIRT=qemu:///system PUPITRE_WEB=%h/pupitre-rust/programa/web
Environment=VDI_DATOS=%h/pupitre-rust/datos VDI_ESCUCHA=127.0.0.1 VDI_PUERTO=8088 VDI_RAM_MAX=16384
Environment=VDI_PUERTO_SPICE=8098 VDI_PUERTO_RDP=8099 VDI_PUERTO_SSH=8100 VDI_PUERTOS_WEB=8200-8279
ExecStart=%h/pupitre-rust/programa/bin/pupitre
Restart=on-failure
RestartSec=5
RestartPreventExitStatus=78
NoNewPrivileges=yes
UMask=0077

[Install]
WantedBy=default.target
```

El código de salida 78 dice que reintentar no lo arregla: datos de otra versión, sin marca o sin base, o falta la ayuda. El 75 dice que otro portal tiene los datos. Los demás fallos salen con 1.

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
