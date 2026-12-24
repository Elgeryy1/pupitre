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

## Qué está probado y qué no

PROBADO
