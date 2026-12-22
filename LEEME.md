# Pupitre

Portal para crear y usar escritorios virtuales desde el navegador. Es una **primera versión utilizable**, no el producto definitivo. No cierra la elección de arquitectura ni la de lenguaje. «Pupitre» es un nombre provisional.

- **Portal:** http://192.168.1.220:8088, solo desde la red local. Va sin cifrar: no lo abras a internet.
- **Primer acceso:** pide el código de instalación, que está en `~/vdi/datos/codigo-instalacion` en el servidor y se borra al usarlo.

## Qué hace

- Crea, inicia, para, reinicia, restaura y elimina escritorios Debian 13 en español con Firefox, LibreOffice, Geany y Python.
- Los abre en el navegador, con teclado español, portapapeles de texto, pantalla completa y resolución ajustada a la ventana.
- Prepara una clase entera a partir de una lista de nombres. Repetir la lista no duplica cuentas.
- Guarda un escritorio como plantilla para otros, la comparte y publica versiones nuevas. Lo que ya existe pasa a la nueva al restaurarse.
- Lo eliminado va a una papelera y se borra solo a la semana. Se cambia por categoría, de nada a un año.
- Guarda puntos de recuperación de cada disco, a mano o cada cierto tiempo. Restaurar deja uno.
- Muestra todas las pantallas de la clase en «Aula en vivo». El alumnado ve un aviso de que su docente puede ver su pantalla, y otro si hay una segunda conexión.

## Límites

- Sin sonido, USB, impresión, GPU ni Windows. La imagen va por VNC: sirve para ofimática, web y programación, no para vídeo fluido.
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

## Pruebas

```sh
cd ~/vdi/portal
~/vdi/venv/bin/python -m unittest pruebas.test_portal   # motor simulado
~/vdi/venv/bin/python pruebas/real_motor.py             # tres máquinas reales y aislamiento
~/vdi/venv/bin/python pruebas/real_carga.py             # ocho escritorios a la vez con Firefox
~/vdi/venv/bin/python pruebas/real_almacenaje.py        # papelera, puntos, copias y caídas a mitad
~/vdi/venv/bin/python pruebas/real_reinicio.py          # reiniciar el portal no corta los escritorios
bash pruebas/instancia.sh nueva                         # instancia aparte en 127.0.0.1:8089
NAVEGADOR=<chromium> ~/vdi/venv-pruebas/bin/python pruebas/real_navegador.py
bash pruebas/instancia.sh quitar
```

La prueba de navegador necesita Playwright en `~/vdi/venv-pruebas`; ese entorno se borra al acabar.

## De terceros

noVNC 1.7.0 (MPL-2.0; está solo en el servidor, en `web/novnc`, y no se guarda en este repositorio), Montserrat (OFL 1.1). Sus licencias están junto a los archivos. La interfaz sigue de cerca el diseño de la de IsardVDI 3 (disposición, paleta y tipografía), escrita desde cero: no contiene su código, logotipo, iconos ni imágenes.
