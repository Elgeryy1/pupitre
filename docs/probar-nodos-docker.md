# Probar dos nodos en una sola máquina virtual

Dentro de una máquina: el portal y dos nodos, cada uno con su libvirt, sus discos, sus claves y su red. Todo en contenedores.

## 1. La máquina

Ubuntu Server 26.04, **6 procesadores «host-passthrough»** (sin eso no hay KVM dentro), **8 GB** de memoria, **80 GB** de disco, red NAT normal. En tu PC:

```bash
wget https://cloud-images.ubuntu.com/releases/26.04/release/ubuntu-26.04-server-cloudimg-amd64.img
sudo qemu-img convert -O qcow2 ubuntu-26.04-server-cloudimg-amd64.img /var/lib/libvirt/images/pupitre-nodos.qcow2
sudo qemu-img resize /var/lib/libvirt/images/pupitre-nodos.qcow2 80G
[ -f ~/.ssh/id_ed25519.pub ] || ssh-keygen -t ed25519
printf '#cloud-config\nusers:\n  - name: pupitre\n    shell: /bin/bash\n    sudo: "ALL=(ALL) NOPASSWD:ALL"\n    ssh_authorized_keys: ["%s"]\n' "$(cat ~/.ssh/id_ed25519.pub)" > user-data
sudo virt-install --name pupitre-nodos --memory 8192 --vcpus 6 --cpu host-passthrough \
  --disk /var/lib/libvirt/images/pupitre-nodos.qcow2,bus=virtio --import --osinfo detect=on,require=off \
  --network network=default --cloud-init user-data=user-data --graphics none --noautoconsole
sleep 60; virsh -c qemu:///system domifaddr pupitre-nodos
```

A mano (virt-manager): instala Ubuntu Server 26.04 con esas medidas, marca «Copiar la configuración del procesador anfitrión», e instala OpenSSH durante la instalación.

## 2. Montarlo

Desde la carpeta del repositorio, en la rama `g/nodos-docker` (la máquina no necesita GitHub):

```bash
bash contenedores/montar-nodos.sh pupitre@DIRECCIÓN
```

Pide la contraseña de administración (10 letras o más), y al acabar dice la dirección para entrar. Si se corta, repite la orden.
Con `--un-nodo` al final monta solo uno.

## 3. Qué mirar

Entra en `https://DIRECCIÓN` con `admin`. En «Servidor», «Otros servidores», salen `nodo1` y `nodo2` conectados.
Crea tres escritorios eligiendo servidor (principal, nodo1 y nodo2), enciéndelos y abre su pantalla. En la máquina, `sudo nodos estado` enseña los tres libvirt.

## 4. La caída

| En la máquina (`sudo nodos …`) | Qué pasa |
|---|---|
| `cortar 1` | El nodo1 sigue encendido pero el portal no llega: «servidor sin conexión», no admite órdenes y no arranca copias en otro sitio |
| `volver 1` | Vuelve y se ve como está; no se ha apagado nada |
| `tirar 2` | Apagón del nodo2 entero: motor, QEMU y SSH. Al volver, sus escritorios constan apagados y no se encienden solos |
| `borrar` | Quita todo lo de Pupitre de la máquina (pide escribir «borrar») |

## En dos equipos

El principal en un equipo que esté siempre encendido y un nodo en otro. Las imágenes se construyen en uno y pasan al otro con `docker save … | ssh … docker load`: la misma versión en los dos.

1. **Principal** (`.env`): nombre de proyecto, `PUPITRE_PUERTO`, `PUPITRE_NOMBRES` con su dirección y `PUPITRE_RAM_MAX`. `docker compose up -d`.
2. **Nodo** (`.env`): `COMPOSE_FILE=compose.nodo.yaml:compose.nodo.fuera.yaml`, `PUPITRE_IP_NODO=auto`, `PUPITRE_PUERTO_NODO` libre y `PUPITRE_CPUS`. `docker network create` no hace falta. `docker compose up -d`.
3. En la web, «Añadir servidor» con `nodo@dirección:puerto`. La clave del portal se deja en `portal.pub`, en la carpeta `nodo` de sus datos, y se reinicia el contenedor `nodo`. Compara la huella (`docker compose exec nodo ssh-keygen -lf /datos/nodo/maquina.pub`) y confirma.

Si el nodo cambia de dirección (wifi), su SSH la sigue solo; en la web, «Cambiar», se escribe la nueva. Se le sigue exigiendo la misma clave e identidad. Lo mejor es reservarle la dirección en el router.

El reparto manda cada escritorio nuevo al servidor con más memoria sin asignar. No mira la que hay libre en ese momento, así que un escritorio puede caer en un servidor que luego no lo enciende. Los de un nodo apagado no están disponibles hasta que vuelva: si el nodo es un portátil, ponlo «En mantenimiento» para que los nuevos se queden en el principal.

## Qué está probado y qué no

**Probado en dos equipos físicos** (principal por cable y nodo por wifi): plantilla copiada al nodo, un escritorio en cada uno, pantalla por la web, un archivo que sigue tras apagar e iniciar, y el nodo que vuelve solo tras reiniciar su equipo.

**Probado en el laboratorio** (cada servidor en una máquina virtual, con estos contenedores y `real_segundo_nodo.py`): nodo apagado de golpe, red cortada y SSH parado, cada uno con reinicio del portal: «sin conexión» en 3 a 6 s, órdenes rechazadas, ningún duplicado en 150 s y vuelta con el estado real. Además, reiniciar el principal y cambiar la dirección de un nodo.

**Probado `montar-nodos.sh --un-nodo`** en una máquina limpia de 6 GB: acaba con un escritorio encendido en cada servidor, tarda unos 20 minutos y repetir la orden no rehace nada. `cortar` y `volver` dejan los escritorios como estaban; tras `tirar`, el del nodo consta apagado.

**Sin probar:** `montar-nodos.sh` con dos nodos (pide 7,5 GB), `sudo nodos borrar`, crear la máquina con `virt-install` (apartado 1), tres servidores hasta el final (`real_tres_servidores.py`), reiniciar el equipo principal de casa y caídas en los equipos de casa.

Memoria: la máquina de un nodo necesita 4 GB como poco. Para encender, un nodo necesita libre la memoria del escritorio y 1 GB más; el principal, la del escritorio y 3 GB más.
