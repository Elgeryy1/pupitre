# Pupitre

Pupitre es un portal de escritorios virtuales para institutos. El alumnado abre un ordenador completo en el navegador. El profesorado reparte los escritorios, ayuda en clase y recoge el trabajo.

**Está hecho para quien menos sabe de informática.** Un docente de cualquier materia debería poder dar su primera clase sin hacer antes un curso, y el alumnado, entrar y ponerse a trabajar. Otras plataformas, como IsardVDI, ofrecen mucho más detalle de configuración y encajan mejor en centros que pueden dedicar tiempo a formarse.

Para lo que aún resulte difícil están los agentes de IA: en lugar de aprender dónde está cada opción, pides lo que necesitas con tus palabras.

![Aula en vivo con dos escritorios en marcha y los controles para mirar, ayudar y enviar mensajes](docs/capturas/aula.png)

*Vista del profesorado en «Aula en vivo». Los nombres son ficticios.*

## Qué puede hacer cada persona

- El **alumnado** puede pedir ayuda y entregar archivos desde su escritorio. Recibe un aviso cuando su docente entra a mirar.
- Los **docentes** preparan la clase con una lista de nombres y una plantilla. Pueden ver las pantallas de sus grupos, tomar el control para ayudar, mostrar la suya y recoger archivos.
- Quien lleva la **gestión** organiza las cuentas y los grupos de su categoría, asigna docentes y fija límites de uso.
- **Administración** configura el acceso al portal, gestiona todas las categorías y programa las copias de seguridad.

## Qué papel tendrá la IA

«Prepárame una práctica de Apache para SMX 1A». La idea es escribirle eso a un agente y que monte la actividad, ayude durante la clase y proponga la corrección. **El docente siempre decide**, también la nota.

| Estado | Qué incluye |
|---|---|
| **Ya disponible** | En «API», el profesorado crea claves para automatizar acciones con los permisos de su cuenta. Las claves caducan y se pueden anular. Todavía no hay asistente de IA. |
| **En construcción** | Prácticas con corrección automática, entrega de la máquina virtual completa, servidor MCP para conectar agentes y modo examen. |
| **Previsto** | Tutor y corrección con IA bajo supervisión docente, y conexión con Moodle. |

## Estado y límites

Es una primera versión utilizable. «Pupitre» es un nombre provisional.

- Funciona en un solo servidor. No hay VPN ni reparto entre varios servidores. El escritorio de Windows está preparado, pero falta probarlo a fondo.
- **Sin HTTPS, la conexión al portal va sin cifrar.** Úsalo solo en la red local. La pantalla por SPICE y las redes de prácticas siguen sin cifrar incluso con HTTPS.
- Las copias de seguridad vienen desactivadas. Cada estudiante puede administrar su máquina. Pupitre no es un sistema antitrampas.

<details>
<summary><strong>Requisitos e instalación para el equipo técnico</strong></summary>

En un servidor Linux x86-64 necesitas QEMU/KVM, `virsh`, systemd de usuario, `uv` y `curl`. Usa una cuenta normal con acceso a `qemu:///system`. El instalador rechaza a root y usa `/usr/bin/python3`. Prepara Python 3.14 con `compression.zstd`, `libvirt`, `libvirt_qemu` y Pillow.

1. Coloca el repositorio en `~/vdi/portal`.
2. Pon `debian-13-generic-amd64.qcow2` y `SHA512SUMS` en `~/vdi/descargas/`. Desde `~/vdi/portal`, ejecuta `bash plantilla/construir.sh` con `qemu-img`, `qemu-system-x86_64` y `xorriso` para generar `~/vdi/construir/debian13-xfce.qcow2`.
3. Ejecuta `bash ~/vdi/portal/instalar.sh`. Instala las [dependencias](requisitos.txt) y el visor noVNC, importa la plantilla y arranca el servicio. La dirección, los puertos y la memoria quedan en `~/vdi/portal.conf`, y actualizar no los cambia.
4. [Activa HTTPS](LEEME.md#acceso). En el primer acceso al puerto 8088, crea la cuenta de administración con el código de un solo uso de `~/vdi/datos/codigo-instalacion`.

</details>

Consulta la [guía técnica completa](LEEME.md) para configurar y mantener el portal.

## Cómo participar

Puedes [proponer una práctica, contar un problema o probar un cambio](CONTRIBUTING.md). Si detectas un fallo de seguridad, [avisa en privado](SECURITY.md).

Licencia: pendiente de decidir. Mientras tanto, todos los derechos reservados.
