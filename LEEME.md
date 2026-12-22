# Pupitre

Portal para crear y usar escritorios virtuales desde el navegador. Es una **primera versión utilizable**, no el producto definitivo. No cierra la elección de arquitectura ni la de lenguaje. «Pupitre» es un nombre provisional.

- **Portal:** http://192.168.1.220:8088, solo desde la red local. Va sin cifrar: no lo abras a internet.
- **Primer acceso:** pide el código de instalación, que está en `~/vdi/datos/codigo-instalacion` en el servidor y se borra al usarlo.

## Qué hace

- Crea, inicia, para, reinicia, restaura y elimina escritorios Debian 13 en español con Firefox, LibreOffice, Geany y Python.
- Los abre en el navegador, con teclado español, portapapeles de texto, pantalla completa y resolución ajustada a la ventana.
- Prepara una clase entera a partir de una lista de nombres. Repetir la lista no duplica cuentas.
- Guarda un escritorio como plantilla para otros.
- Muestra todas las pantallas de la clase en «Aula en vivo». El alumnado ve un aviso de que su docente puede ver su pantalla, y otro si hay una segunda conexión.

- Crea escritorios desde cero: en «Medios» se sube una ISO, o se descarga de una dirección https, y el asistente prepara el equipo para Linux, Windows 10, Windows 11 (arranque seguro y TPM 2.0) o Windows Server.
- Cambia el equipo de un escritorio parado, lo pasa a otra persona, lo hace de usar y tirar o lo deja como servidor, y para solos los que nadie usa.

## Límites

- Sin sonido, USB, impresión ni GPU. El perfil de Windows está preparado, pero **no se ha probado con un Windows de verdad**: hace falta su ISO. La imagen va por VNC: sirve para ofimática, web y programación, no para vídeo fluido.
- Hasta 16 GB de memoria repartidos entre los escritorios en marcha, unos 8 de 2 GB. Se cambia en `vdi-portal.service`.
- En móvil o tableta se puede mirar, pero el teclado táctil no escribe bien tildes ni símbolos.
- No hay copias de seguridad. Restaurar o eliminar borra los archivos para siempre.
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
- Quitar todo: `bash ~/vdi/portal/desinstalar.sh --borrar-todo`.

## Pruebas

```sh
cd ~/vdi/portal
~/vdi/venv/bin/python -m unittest pruebas.test_portal   # motor simulado
~/vdi/venv/bin/python pruebas/real_motor.py             # tres máquinas reales y aislamiento
~/vdi/venv/bin/python pruebas/real_carga.py             # ocho escritorios a la vez con Firefox
~/vdi/venv/bin/python pruebas/real_reinicio.py          # reiniciar el portal no corta los escritorios
bash pruebas/instancia.sh nueva                         # instancia aparte en 127.0.0.1:8089
NAVEGADOR=<chromium> ~/vdi/venv-pruebas/bin/python pruebas/real_navegador.py
bash pruebas/instancia.sh quitar
# Medios, equipos y apagado automático, cada una en una instancia nueva (unos 20 y 2 minutos)
python3 pruebas/iso_minima.py ~/vdi/iso
ISO=~/vdi/iso/prueba.iso INSTANCIA=prueba PUERTO=8089 ~/vdi/venv/bin/python pruebas/real_equipos.py
ISO=~/vdi/iso/prueba.iso INSTANCIA=prueba PUERTO=8089 ~/vdi/venv-pruebas/bin/python pruebas/real_equipos_web.py
```

La prueba de navegador necesita Playwright en `~/vdi/venv-pruebas`; ese entorno se borra al acabar.

## De terceros

noVNC 1.7.0 (MPL-2.0; está solo en el servidor, en `web/novnc`, y no se guarda en este repositorio), Montserrat (OFL 1.1). Sus licencias están junto a los archivos. La interfaz sigue de cerca el diseño de la de IsardVDI 3 (disposición, paleta y tipografía), escrita desde cero: no contiene su código, logotipo, iconos ni imágenes.
