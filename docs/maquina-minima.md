# La máquina mínima

Una Debian 13 sin escritorio gráfico: consola de texto, agente de QEMU, red y, instalados pero parados, SSH, nginx y las
herramientas de red (`tcpdump`, `nmap`, `dig`, `traceroute`, `nc`, `curl`). Para dar redes, servicios y retos a una clase entera.

## Ponerla

Hace falta internet, `qemu`, `xorriso` y `curl`. No necesita root.

```bash
bash plantilla/minima.sh
PUPITRE_LIBVIRT=qemu:///system pupitre instalar minima ~/vdi/construir/debian13-minima.qcow2
```

Al reiniciar el portal aparece «Debian 13 mínima», compartida con el profesorado. `minima.sh` baja una compilación fechada de la
imagen oficial `genericcloud` y la rechaza si su SHA256 no es el que lleva escrito (tomado de esa imagen después de
comprobarla contra el `SHA512SUMS` de Debian, que no publica SHA256). Tarda unos dos minutos y deja 288 MB.

## Qué cambia en el portal

- Solo las plantillas marcadas como mínimas admiten 256, 384, 512 o 768 MB. La marca pasa a lo que sale de ellas: un duplicado
  o un escritorio guardado como plantilla. Lo comprueba el servidor.
- En cuotas, reservas y al encender, una máquina de menos de 1 GB cuenta su memoria **más 64 MB**, que es lo que gasta QEMU
  aparte (medido: 44 MB como mucho). Los escritorios normales se cuentan como antes.
- No ofrecen todavía menos de 1 GB: el asistente de IA, la actividad de Moodle y la primera clase guiada.

## Medidas (24-12-2026)

En una máquina virtual de 8 GB y 6 procesadores con KVM anidado, no en un servidor de verdad. Sin intercambio ni KSM.
En MB; «QEMU» es la memoria real (PSS) del proceso en el anfitrión.

| Asignada | Dentro: total | Libre recién iniciada | Libre con nginx, SSH, tcpdump y nmap | QEMU recién iniciada | QEMU con eso | QEMU tras `apt install` | Iniciar (agente / consola) |
|---|---|---|---|---|---|---|---|
| 256 | 213 | 127 | 120 | 272 | 293 | 299 | 10,1 s / 11,7 s |
| 384 | 338 | 249 | 241 | 273 | 303 | 428 | 8,3 s / 9,4 s |
| 512 | 464 | 372 | 364 | 279 | 304 | 555 | 7,1 s / 8,1 s |

**256 MB bastan** para estos servicios, `apt update` e instalar un paquete pequeño, sin que el núcleo matara ningún proceso.
No se ha probado con bases de datos, compiladores ni contenedores dentro.

Un escritorio XFCE de 2 GB recién iniciado y sin abrir nada ocupaba 735 MB.

**Cuántas a la vez**, en reposo y hasta quedar menos de 700 MB libres de unos 7,2 GB: 24 de 256 MB, 25 de 384 y 25 de 512
(unos 270 MB cada una; todas contestaban). En reposo da casi igual lo asignado. Cuando se usa la memoria cada una llega a lo
asignado más 44 MB, así que la cuenta segura en ese hueco es de unas 24, 17 y 13.
