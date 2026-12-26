# Pupitre con Docker Compose

Pupitre es un portal de escritorios virtuales para un instituto: cada persona entra con el navegador y usa un ordenador
que en realidad está en el servidor. Así se abre en un servidor Linux sin instalar nada más que Docker.

**Es un primer paso.** Se ha probado en un solo servidor con Ubuntu y máquinas Debian. No lo pongas todavía con datos de un centro sin probarlo antes.

## Qué hace falta

- Linux de 64 bits con virtualización activada en la BIOS (`/dev/kvm`) y cgroup v2.
- Docker 28 o posterior con Compose.
- 8 GB de memoria o más y unos 60 GB de disco **del propio servidor** (la base de datos no puede ir en un disco de red).

## Arrancar

```bash
bash contenedores/arrancar.sh
```

Comprueba el servidor, crea `.env` con su nombre y dirección, construye, arranca y dice por dónde se entra.
A mano es `cp .env.ejemplo .env`, editarlo y `docker compose up -d`.

El código para crear la cuenta de administración no sale en los registros:

```bash
docker compose exec portal cat /datos/portal/codigo-instalacion
```

Los ajustes están en `.env` (ver `.env.ejemplo`).

### Certificado

Por defecto el portal crea su propia autoridad. Cada equipo avisará hasta que confíe en ella: se descarga en `/raiz.crt`.
Con certificado del centro, deja `cadena.pem` y `clave.pem` en `datos/certificados/centro/` y ejecuta:

```bash
docker compose run --rm preparar
docker compose up -d --force-recreate --no-deps entrada
```

### Primera plantilla

```bash
bash contenedores/plantilla.sh
```

Descarga Debian 13, instala dentro el escritorio de clase (unos diez minutos, necesita internet) y lo sube al motor.

## Las partes

| Parte | Qué hace | Cuántas |
|---|---|---|
| `entrada` | HTTPS y la web. Lo único que publica un puerto | una |
| `portal` | El programa y la base de datos. Solo él escribe la base | una |
| `red` | El conmutador de las redes de prácticas | una por servidor de escritorios |
| `motor` | libvirt, QEMU y la red de los escritorios. Lleva su libvirt: no toca el del servidor | una por servidor de escritorios |

`preparar` se ejecuta una vez al arrancar: comprueba el servidor y deja las carpetas con su dueño.

`docker compose ps` dice cuál va mal (`unhealthy` o `Restarting`) y `docker compose logs PARTE` por qué.

| Si cae | Qué deja de funcionar | Qué sigue |
|---|---|---|
| `entrada` | No se llega a la web | Portal, escritorios y redes |
| `portal` | Nadie puede entrar, iniciar ni ver pantallas (la web dice que no responde) | Escritorios, internet y redes de prácticas |
| `red` | Las redes de prácticas | Web, escritorios e internet. Al volver recupera la red sin apagar nada |
| `motor` | **Se apagan todos los escritorios** | La web responde, sin escritorios. Al volver el motor, portal y red se reinician solos para unirse a él |

Una parte que se muere sola vuelve sola. Tras `docker kill` o `docker compose stop` no vuelve: `docker compose up -d`.
Dentro del motor, si mueren libvirt o dnsmasq se vuelven a iniciar sin apagar nada.
La web de administración no tiene un estado de estas partes: el portal no puede preguntar a Docker y no se le da su socket.
Al parar el motor se pide antes a cada escritorio que se apague (espera `PUPITRE_ESPERA_APAGADO` segundos).

## Comprobarlo

`python3 pruebas/real_contenedores.py /una/carpeta/vacia --plantilla disco.qcow2` arranca todo de cero, enciende dos máquinas
y tira cada parte a propósito. **Borra lo que haya del proyecto de Compose que use** (por defecto `pupcont`) y la carpeta que se le dé:
no lo apuntes a una instalación en uso.

## Datos

Todo está en `datos/` (o donde diga `PUPITRE_DATOS`): `portal/` (la base), `discos/` (plantillas y escritorios),
`copias/`, `certificados/`, `motor/` (lo definido en libvirt) y `construccion/` (se puede borrar cuando la plantilla está subida).
Borrar contenedores o volúmenes de Docker no borra nada de eso.

## Si un almacén de discos se llena

Con el disco lleno, libvirt (visto con la versión 12) puede caerse o quedarse colgado al recibir un disco. Colgado no se
recupera solo, ni haciendo sitio: hay que reiniciarlo. Se nota porque el portal contesta «El programa que mueve los
escritorios no contesta» y no deja de hacerlo, `virsh list` no responde y `libvirtd` se queda con un procesador al 100 %.
En el registro del portal aparece `End of file while reading data` o `Connection reset by peer`.

Primero libera sitio y después reinicia: con Docker, `docker compose restart motor`; sin Docker,
`sudo systemctl restart libvirtd` (si no termina, `sudo systemctl kill -s KILL libvirtd`,
`sudo systemctl reset-failed libvirtd libvirtd.socket` y `sudo systemctl restart libvirtd`).
En los dos casos, mira antes qué escritorios hay encendidos.

## Actualizar y volver atrás

```bash
git pull
bash contenedores/actualizar.sh
```

Construye, guarda las imágenes que había, para el portal, guarda una copia de la base en `datos/portal/volver/antes` y
cambia `red`, `portal` y `entrada`. La web se corta mientras tanto; los escritorios no. Si la versión nueva no arranca,
vuelve sola la de antes. Si se corta a medias, repite la orden.

```bash
bash contenedores/actualizar.sh volver                     # la versión de antes, con lo de ahora
bash contenedores/actualizar.sh volver --datos-de-antes    # ... con los datos del día en que se actualizó
bash contenedores/actualizar.sh deshacer                   # otra vez como estaba antes de volver
```

- Antes de cambiar nada se enseña qué se va a notar y se pide confirmación (`--si` para no preguntar).
- De fábrica **no se pierde nada**: cuentas, escritorios y entregas siguen. Lo que la versión anterior no conoce (guías,
  laboratorio de timos, limpieza por desuso, reglas de apagado…) se aparta dentro de la propia base, entra en las
  copias de seguridad y vuelve al actualizar otra vez. El plazo de la limpieza por desuso empieza de cero.
- Se niega, diciendo cómo arreglarlo, si hay discos en otro almacén, escritorios en otros servidores o suspendidos,
  redes del centro o retos abiertos y la versión anterior no los entiende.
- La versión anterior no abre las copias cifradas ni cifra las nuevas: avisa antes de seguir.
- Con `--datos-de-antes` se vuelve a las cuentas y ajustes de aquel día, con los discos de hoy. Se dice qué deja de
  verse. Los discos de escritorios creados después **no se borran**: siguen en la carpeta de discos.
- Lo que había justo antes de volver queda en `datos/portal/volver/deshacer`. Se guardan las tres últimas de cada
  clase. Contienen cuentas: son privadas. No entran en las copias de seguridad.

El motor se actualiza aparte, con los escritorios parados: `docker compose build motor && docker compose up -d`.

## Permisos

- `entrada`, `portal` y `red`: sin root, sin capacidades, sistema de archivos de solo lectura y `no-new-privileges`. Ninguno ve el socket de Docker.
- `preparar`: root sin red, con `CHOWN`, `DAC_OVERRIDE` y `FOWNER`, para repartir las carpetas.
- `motor`: root **dentro del contenedor**, sin `privileged`, con `/dev/kvm`, `/dev/net/tun`, sus grupos de control
  (`writable-cgroups`) y las capacidades que `compose.yaml` justifica una a una.
- Quien controle el portal controla libvirt, y con él el contenedor del motor y los discos. Es así también en la instalación normal.
- **Diferencia con la instalación normal:** el aislamiento entre escritorios de la red de internet no lo pone libvirt
  (necesita escribir en `/sys`), sino una regla de nftables del motor (`VDI_AISLAR_PUERTOS=0` en el portal).
- **Otra diferencia:** no hay un perfil AppArmor por máquina. Las separa el usuario sin privilegios de
  QEMU, su filtro de llamadas y el contenedor.

## Procesador y disco

- Cada escritorio tiene sus límites de disco, red y procesador, los mismos que en la instalación normal (se cambian en el portal).
  El de procesador necesita los grupos de control del motor.
- `PUPITRE_CPUS` en `.env` limita cuántos procesadores usan todos los escritorios juntos.
- `entrada`, `portal` y `red` tienen preferencia de procesador sobre el motor y un tope de procesos.
- Los registros de Docker y lo que cada parte escribe en memoria tienen tope. Los discos no lo tienen aparte: son los de `datos/`.

## Dirección de quien entra

El portal apunta la dirección IPv4 de quien entra desde otro equipo, no la de Docker, y lo que ese equipo diga en
`X-Forwarded-For` no cuenta. Comprobado con un cliente en otra máquina. No se ha probado con Docker sin root ni por IPv6:
ahí Docker puede entregar la dirección de su pasarela.

## Lo que este paso no trae

- Entrar por SSH, programa SPICE, Escritorio remoto y publicar puertos web de una máquina: habría que publicarlos por la entrada.
- Aceleración 3D con la gráfica del servidor.
- Varios servidores: hay un contenedor de nodo (`compose.nodo.yaml`); ver `docs/probar-nodos-docker.md`.

## Siguiente paso: consolas y tareas largas

Hoy van dentro del portal. Se cortarían por aquí:

- **Consolas**: `solo/puente.rs` es la única puerta a pantallas, agente y puertos de una máquina (`grafico`, `agente`, `paso`).
  Un proceso aparte con esas tres operaciones serviría las pantallas; `solo/directo/pantalla.rs` y `programas.rs` irían con él.
- **Tareas largas**: `solo/faenas.rs` (guardar y publicar plantillas), las copias de `solo/copias/` y los repartos.
  Hoy escriben en la base desde el mismo proceso: antes hay que darles una cola en la base, porque solo el portal la escribe.

## Lo que hoy obliga a que portal, red y motor vayan en la misma máquina

En `compose.yaml` está junto, en `x-red-del-motor` y `x-del-motor`. En el programa (`rust/src/bin/pupitre/`):

| Qué | Dónde | Cómo se quitaría |
|---|---|---|
| QEMU manda las tramas de las redes de prácticas a `127.0.0.1` | `xml/redes.rs:141` y `:149` | Red y motor siguen juntos en cada servidor. Para una red entre servidores, el conmutador necesita un enlace entre ellos (túnel) |
| El portal reparte los puertos de esas tarjetas mirando si están libres en su `127.0.0.1` | `solo/enchufes.rs:22-29` | Puertos por servidor: que los reserve la parte `red` y conteste cuál |
| El portal inicia el conmutador como hijo suyo (aquí, el enlace por un enchufe local) | `solo/enchufes.rs:198`, `src/bin/enlace-red` | El enlace por TCP con autenticación, uno por servidor; el portal tendría uno por nodo (`solo/mod.rs:136`, `:699`) |
| Un solo libvirt, por enchufe local | `solo/mod.rs:669`, `solo/faenas.rs:189`, `motor/libvirt.rs:350` | Una conexión por nodo con `qemu+tls://` y saber en qué nodo está cada escritorio |
| La pantalla llega como descriptor de archivo, que solo pasa por un enchufe local | `motor/libvirt.rs:43-45`, `solo/puente.rs:35` | Un proceso en cada nodo que abra la pantalla y la pase por la red (el de consolas) |
| Los puertos de una máquina se abren con `hostfwd` en `127.0.0.1` | `motor/pasos.rs:159-164`; lo usan `solo/entradas/rdp.rs:103` y `solo/directo/programas.rs:696` | El mismo proceso del nodo hace el túnel |
| La carpeta de discos es una ruta fija que el portal mide | `solo/faenas.rs:197`, `motor/instalar.rs:34`, `xml/ficha.rs:8`, `solo/servidor.rs:10`, `motor/almacen.rs:458` | Preguntar el sitio libre a libvirt (datos del almacén) en vez de `statvfs` |
| Copias: compara el disco de destino con el de los escritorios | `solo/copias/sitios.rs:31` y `:145` | Que lo diga cada nodo |
| Las cuentas `libvirt-qemu` y `kvm` se leen del `/etc/passwd` del portal | `motor/almacen.rs:319-327`, `solo/puesta.rs:76` | Configurarlas por nodo, o dejar los permisos al motor |
| El firmware se lee y se rehace con los archivos OVMF del portal | `motor/taller.rs:153`, `xml/ficha.rs:27`, `xml/mod.rs:118-131` | Leerlos del nodo |
| Memoria, procesador y gráfica son los de la máquina del portal | `solo/servidor.rs:98-127`, `solo/encendido.rs:55-92`, `xml/ficha.rs:54`, `solo/recursos.rs:189` | Cada nodo informa de lo suyo y el reparto elige nodo |
| `pupitre copias` abre `qemu:///system` | `copias_cli.rs:26-72` | La misma dirección de libvirt que el portal |

El portal y la entrada solo se hablan por un enchufe local (`PUPITRE_ENCHUFE` y `PUPITRE_PORTAL`); van una vez y en la misma máquina.
