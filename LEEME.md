# Pupitre

Portal para crear y usar escritorios virtuales desde el navegador. Es una **primera versión utilizable**, no el producto definitivo. No cierra la elección de arquitectura ni la de lenguaje. «Pupitre» es un nombre provisional.

- **Portal:** http://192.168.1.220:8088, solo desde la red local. Va sin cifrar si no lo activas (ver «Acceso»): no lo abras a internet.
- **Primer acceso:** pide el código de instalación, que está en `~/vdi/datos/codigo-instalacion` en el servidor y se borra al usarlo.

## Qué hace

- Crea, inicia, para, reinicia, restaura y elimina escritorios Debian 13 en español con Firefox, LibreOffice, Geany y Python.
- Los abre en el navegador, con teclado español, portapapeles de texto, pantalla completa y resolución ajustada a la ventana.
- Prepara una clase entera a partir de una lista de nombres. Repetir la lista no duplica cuentas.
- Guarda un escritorio como plantilla para otros, la comparte y publica versiones nuevas. Lo que ya existe pasa a la nueva al restaurarse.
- Lo eliminado va a una papelera y se borra solo a la semana. Se cambia por categoría, de nada a un año.
- Guarda puntos de recuperación de cada disco, a mano o cada cierto tiempo. Restaurar deja uno.
- Muestra todas las pantallas de la clase en «Aula en vivo». El alumnado ve un aviso de que su docente puede ver su pantalla, y otro si hay una segunda conexión.

- Crea escritorios desde cero: en «Medios» se sube una ISO, o se descarga de una dirección https, y el asistente prepara el equipo para Linux, Windows 10, Windows 11 (arranque seguro y TPM 2.0) o Windows Server.
- Cambia el equipo de un escritorio parado, lo pasa a otra persona, lo hace de usar y tirar o lo deja como servidor, y para solos los que nadie usa.

## Límites

- Sin sonido, USB, impresión ni GPU. El perfil de Windows está preparado, pero **no se ha probado con un Windows de verdad**: hace falta su ISO. La imagen va por VNC: sirve para ofimática, web y programación, no para vídeo fluido.
- Hasta 16 GB de memoria repartidos entre los escritorios en marcha, unos 8 de 2 GB. Se cambia en `vdi-portal.service`.
- En móvil o tableta se puede mirar, pero el teclado táctil no escribe bien tildes ni símbolos.
- Las copias de seguridad vienen desactivadas y, de fábrica, van al mismo servidor: pon otra carpeta, en otro disco, en «Copias de seguridad».
- La persona que usa un escritorio es administradora dentro de él.

## Red

Los escritorios salen a internet, pero no llegan a la red local, al servidor ni entre ellos. Lo comprueba `pruebas/real_motor.py`.

## En el servidor

| Qué | Dónde |
|---|---|
| Programa, datos y descargas | `~/vdi` |
| Servicio, sin root | `systemctl --user status vdi-portal` |
| Discos | almacén de libvirt `vdi` |
| Red y filtro | red `vdi` (10.77.0.0/24, `vdi0`) y filtro `vdi-alumno` |

- Actualizar: copiar los archivos a `~/vdi/portal` y ejecutar `bash ~/vdi/portal/instalar.sh`. No corta los escritorios en marcha.
- Copias: `cd ~/vdi/portal && ~/vdi/venv/bin/python -m vdi.copias listar|comprobar|restaurar <carpeta>`. Restaurar exige un portal parado y sin cuentas. Contienen los archivos y las cuentas de todo el mundo, sin cifrar: guárdalas en un sitio de confianza.
- Quitar todo: `bash ~/vdi/portal/desinstalar.sh --borrar-todo`.

## Acceso

Todo se configura en «Acceso», salvo el cifrado, que se pone en el servidor.

**Cifrar el portal (HTTPS).** Desactivado por defecto. Con `systemctl --user edit vdi-portal` y luego `systemctl --user restart vdi-portal`:

```ini
[Service]
# Autoridad propia: se crea en ~/vdi/datos/tls y solo vale para estos nombres
Environment=VDI_TLS=propio VDI_NOMBRES=pupitre.micentro.cat,192.168.1.220
# O un certificado que ya tengas (se vuelve a leer solo cuando lo renuevas)
#Environment=VDI_CERT=/ruta/cadena.pem VDI_CLAVE_CERT=/ruta/clave.pem
# Opcional: puerto sin cifrar que solo lleva al cifrado
#Environment=VDI_PUERTO_HTTP=8080
```

Con autoridad propia, cada equipo tiene que confiar en ella: se descarga en `/raiz.crt` y su huella está en «Acceso». Cambiar `VDI_NOMBRES` crea otra autoridad y hay que volver a instalarla. HSTS va activado con un certificado dado (`VDI_HSTS=0` lo quita) y desactivado con la autoridad propia (`VDI_HSTS=1` lo pone).

**Entrar con otra cuenta.** LDAP o Active Directory, Google, OpenID Connect y SAML 2.0. Pon antes la dirección del portal. Las contraseñas y secretos se guardan en `~/vdi/datos/secretos.json`, legible solo por la cuenta del servicio; no están en la base de datos ni salen por la API. Administración puede entrar siempre con su contraseña del portal.

**Si nadie de administración puede entrar:** `cd ~/vdi/portal && VDI_DATOS=~/vdi/datos ~/vdi/venv/bin/python -m vdi.rescate <usuario>` da una contraseña temporal.

**API.** Cada docente crea sus claves en «API», donde está también la lista de peticiones.

## Pruebas

```sh
cd ~/vdi/portal
~/vdi/venv/bin/python -m unittest pruebas.test_portal   # motor simulado
~/vdi/venv/bin/python -m unittest pruebas.test_acceso   # entrada, claves y avisos, con servidores de prueba locales
~/vdi/venv/bin/python pruebas/real_motor.py             # tres máquinas reales y aislamiento
~/vdi/venv/bin/python pruebas/real_carga.py             # ocho escritorios a la vez con Firefox
~/vdi/venv/bin/python pruebas/real_almacenaje.py        # papelera, puntos, copias y caídas a mitad
~/vdi/venv/bin/python pruebas/real_reinicio.py          # reiniciar el portal no corta los escritorios
bash pruebas/instancia.sh nueva                         # instancia aparte en 127.0.0.1:8089
NAVEGADOR=<chromium> ~/vdi/venv-pruebas/bin/python pruebas/real_navegador.py
bash pruebas/instancia.sh quitar
# Medios, equipos y apagado automático, cada una en una instancia nueva (unos 20 y 2 minutos)
python3 pruebas/iso_minima.py ~/vdi/iso
ISO=~/vdi/iso/prueba.iso INSTANCIA=prueba PUERTO=8089 ~/vdi/venv/bin/python pruebas/real_equipos.py
ISO=~/vdi/iso/prueba.iso INSTANCIA=prueba PUERTO=8089 ~/vdi/venv-pruebas/bin/python pruebas/real_equipos_web.py
```

`pruebas/real_acceso.py` y `pruebas/real_https.py` llevan al principio cómo crear su instancia.

La prueba de navegador necesita Playwright en `~/vdi/venv-pruebas`; ese entorno se borra al acabar.

## De terceros

noVNC 1.7.0 (MPL-2.0; está solo en el servidor, en `web/novnc`, y no se guarda en este repositorio), Montserrat (OFL 1.1). Sus licencias están junto a los archivos. La interfaz sigue de cerca el diseño de la de IsardVDI 3 (disposición, paleta y tipografía), escrita desde cero: no contiene su código, logotipo, iconos ni imágenes.
