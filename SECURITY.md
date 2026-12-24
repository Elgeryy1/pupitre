# Avisar de un fallo de seguridad

Si puedes ver un escritorio ajeno sin permiso, acceder a entregas de otro grupo o usar una clave anulada, detén la prueba. No abras una incidencia ni una solicitud de cambios con los detalles.

**Contacto privado** · `[PENDIENTE DE DEFINIR]`

Mientras falte el contacto, pide por privado a quien coordina el proyecto un canal para enviar el aviso. Si todavía no tienes uno, guarda los detalles sin publicarlos.

En el aviso, indica qué versión usabas, con qué tipo de cuenta, qué esperabas que se impidiera y qué ocurrió. Incluye los pasos mínimos que ya conoces y el posible impacto. Distingue lo que has observado de lo que sospechas.

## Lo que ya se sabe de las entradas

«Entradas» en [LEEME.md](LEEME.md) explica qué queda abierto al enseñar webs del alumnado con el mismo nombre de servidor que el portal. No hace falta avisar de eso. Sí de esto:

- Una web de un escritorio, o cualquier otra, que lea o cambie algo del portal, reciba su galleta de sesión o use la sesión de otra persona sin que se pregunte.
- Una web que se vea sin sesión, con un billete ya usado o después de retirar el permiso.
- Una entrada por SSH, un túnel o una dirección que llegue a algo que no sea ese escritorio.
- Una contraseña o una clave privada en un registro, en una respuesta de la API o en la base de datos.

## Con Docker Compose

No hay un perfil AppArmor por máquina, como sí lo hay en la instalación normal de Ubuntu: un contenedor no puede ponerlo.
Lo que separa a un escritorio de los demás y del servidor es el usuario sin privilegios de QEMU, su filtro de llamadas y el contenedor del motor.
Quien escape de QEMU llega a los discos de los demás escritorios. Los detalles, en «Permisos» de [docs/docker.md](docs/docker.md).

## Qué evitar en el aviso

Usa ejemplos ficticios. Omite datos del alumnado, direcciones internas, claves, cookies, códigos de instalación y enlaces de acceso. Evita adjuntar registros completos, discos o copias de seguridad. No intentes reproducir el fallo en una clase en uso.
