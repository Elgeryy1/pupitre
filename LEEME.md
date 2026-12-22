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
- Muestra todas las pantallas de la clase en «Aula en vivo». El alumnado ve un aviso de que su docente puede ver su pantalla, y otro si hay una segunda conexión. Desde ahí se bloquea el teclado, se enseña una pantalla a todo el grupo y se manda un mensaje.
- Reparte varios escritorios a un grupo de una vez («Despliegues»), manda archivos y recoge entregas («Tareas»).
- Cuatro tipos de cuenta (alumnado, docente, gestión y administración), categorías, grupos, cuotas, altas por CSV y registro de actividad.
- Redes de prácticas entre escritorios, reservas, horarios y límites de red y disco («Recursos»).
- Hace exámenes («Exámenes») para un grupo o un despliegue: ahora o a una hora, con tiempo extra para quien lo necesite. Se elige si hay internet, portapapeles, archivos, sonido, USB, otros programas y otros escritorios. Los límites los pone el servidor y al acabar se guarda un punto de cada escritorio.
- Puede grabar en vídeo la pantalla de cada escritorio durante un examen. Viene apagado. Cada persona lee el aviso y lo confirma antes de entrar, y lo ve todo el rato. La grabación se revisa en el portal, saltando lo quieto.
- Abre el escritorio de cuatro formas: en el navegador con sonido, con un programa (SPICE: virt-viewer), por Escritorio remoto (RDP) o con un enlace directo sin cuenta.
- Crea escritorios desde cero: en «Medios» se sube una ISO, o se descarga de una dirección https, y el asistente prepara el equipo para Linux, Windows 10, Windows 11 (arranque seguro y TPM 2.0) o Windows Server.
- Cambia el equipo de un escritorio parado, lo pasa a otra persona, lo hace de usar y tirar o lo deja como servidor, y para solos los que nadie usa.

## Límites

- **Windows no se ha probado:** el perfil está preparado, pero hace falta su ISO.
- En el navegador la imagen va por VNC: sirve para ofimática, web y programación, no para vídeo fluido ni juegos. No hay micrófono ni impresión.
- SPICE y RDP se han probado hasta donde llega un cliente de pruebas, no con virt-viewer ni con el Escritorio remoto de Windows. Tampoco con un aparato USB físico.
- La aceleración 3D (virgl) viene desactivada y reparte la gráfica del servidor. No hay gráfica dedicada por escritorio.
- Un solo servidor. No hay VPN para entrar desde fuera.
- Un punto de recuperación guarda el disco principal, no el segundo. Una copia de seguridad no guarda el TPM: en un Windows con BitLocker, ten a mano su clave.
- Hasta 16 GB de memoria repartidos entre los escritorios en marcha, unos 8 de 2 GB. Se cambia en `vdi-portal.service`.
- En móvil o tableta funciona con teclado táctil y teclas especiales, probado solo en un móvil simulado.
- El alumnado empieza con 3 escritorios propios, 2 en marcha, 4 procesadores, 8 GB y 200 GB de disco ampliado o añadido. Se cambia en «Personas». Ningún disco pasa de 200 GB («Almacenaje»).
- Con menos de 5 GB libres en el servidor no se enciende ni se crea nada.
- Las copias de seguridad vienen desactivadas y, de fábrica, van al mismo servidor: pon otra carpeta, en otro disco, en «Copias de seguridad».
- **Un examen limita el escritorio virtual, no el aula.** Pupitre no ve el móvil ni el ordenador desde el que se conecta cada persona: la vigilancia sigue siendo cosa del centro. Conviene además saber que:
  - Con Escritorio remoto (RDP) la conexión va cifrada y no se puede quitar el portapapeles, los archivos, el sonido ni los USB. Por eso solo se permite si se permiten también esas cuatro cosas.
  - No se limita lo que ya estaba dentro del escritorio antes de empezar.
  - Cortar la red corta también las carpetas de red y los servicios que use ese escritorio.
  - Horarios, apagado automático, límites de uso y reservas de otros no lo paran a mitad. Al empezar sí hace falta sitio: si no cabe un escritorio, lo dice el panel.
  - Se guarda lo que esté en el disco. Lo que no se haya guardado en un programa abierto se pierde al parar.
- **Grabar la pantalla de un examen es tratar datos personales, a menudo de menores.** Antes de usarlo en un centro real, consúltalo con su delegado de protección de datos e informa a las familias. Sirve para revisar lo que pasó, no detecta copias. Conviene además saber que:
  - Se graba solo la imagen del escritorio virtual, desde que cada persona confirma el aviso hasta que acaba su examen, se conecte o no. No hay cámara, micrófono, sonido ni registro de teclas. El puntero del ratón no sale.
  - La ven solo quien puso el examen, gestión de su categoría y administración. Otro docente del grupo lleva el examen, pero no ve los vídeos. Abrirla, descargarla, conservarla y borrarla queda en «Actividad».
  - Se borra sola a los 30 días (de 1 a 90, en «Exámenes», «Grabaciones»), salvo que se conserve con un motivo. También se borra con el examen o con la cuenta. Lo ya descargado queda fuera de Pupitre.
  - **No entra en las copias de seguridad.** Los vídeos están en `datos/videos`, con nombres al azar y sin cifrar: quien administre el servidor puede leerlos.
  - Necesita el paquete `ffmpeg` en el servidor. Sin él, la opción sale desactivada.
  - No se puede grabar con Escritorio remoto ni con enlace directo. Con el programa de escritorio y varias pantallas, solo se graba la primera, y el aviso va en el título de la ventana.
  - Si el portal se reinicia se pierden unos segundos, que quedan marcados. Si se acaba el sitio reservado (20 GB de fábrica) o quedan menos de 5 GB libres, deja de grabar y avisa.
- La persona que usa un escritorio es administradora dentro de él.

### Cuánto gasta grabar

Medido en este servidor (Ryzen 7 7700X, 16 hilos) con pantallas de 1280 × 751 en las que alguien escribe, lee y abre ventanas, un minuto por prueba. «Procesador» es la parte de **un** hilo que gasta cada escritorio, entre portal y ffmpeg.

| Escritorios | Imágenes por segundo | Procesador | Memoria de cada uno | Disco por hora de cada uno |
|---|---|---|---|---|
| 1 | 1 | 1,2 % | 75 MB | 37 MB |
| 2 | 1 | 0,9 % | 64 MB | 29 MB |
| 4 | 1 | 1,3 % | 57 MB | 31 MB |
| 1 | 2 | 1,8 % | 74 MB | 32 MB |
| 2 | 2 | 1,4 % | 63 MB | 28 MB |
| 4 | 2 | 1,2 % | 57 MB | 27 MB |

**Estimado, no medido:** una clase de 16 serían un 20 % de un hilo, alrededor de 1 GB de memoria y medio GB de disco por hora. Una pantalla quieta casi no gasta, y un vídeo a pantalla completa gasta bastante más. ffmpeg corre con la prioridad más baja: si el servidor va justo se graban menos imágenes, y se dice en el panel.

Se compararon VP8, VP9, H.264 y AV1 con las mismas imágenes. VP8 se lee igual que VP9 y gasta el mismo procesador, con unos 50 MB menos de memoria por escritorio a cambio de un 60 % más de disco. `pruebas/medir_grabacion.py` repite las medidas.

## Red

Los escritorios salen a internet, pero no llegan a la red local, al servidor ni entre ellos. Lo comprueba `pruebas/real_motor.py`.

Dos cosas viajan sin cifrar aunque actives HTTPS: la pantalla por SPICE (puerto 8098; su entrada sí es de un solo uso) y las redes de prácticas dentro del servidor. RDP (8099) cifra por su cuenta. Los dos puertos están en `vdi-portal.service`: quita las variables para cerrarlos.

## En el servidor

| Qué | Dónde |
|---|---|
| Programa, datos y descargas | `~/vdi` |
| Servicio, sin root | `systemctl --user status vdi-portal` |
| Discos | almacén de libvirt `vdi` |
| Red y filtro | red `vdi` (10.77.0.0/24, `vdi0`) y filtro `vdi-alumno` |

- Actualizar: copiar los archivos a `~/vdi/portal` y ejecutar `bash ~/vdi/portal/instalar.sh`. No corta los escritorios en marcha, pero para tener sonido, SPICE o RDP hay que pararlos y volver a iniciarlos.
- Plantilla de fábrica: `bash plantilla/construir.sh` la rehace. Una versión nueva cambia de nombre en `vdi/web.py` e `instalar.sh`; cada escritorio sigue con la suya hasta que se restaura.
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
~/vdi/venv/bin/python -m unittest discover -s pruebas -t . -p "test_*.py"   # motor simulado, unos 2 minutos
~/vdi/venv/bin/python pruebas/real_motor.py             # tres máquinas reales y aislamiento
~/vdi/venv/bin/python pruebas/real_almacenaje.py        # papelera, puntos, copias y caídas a mitad
~/vdi/venv/bin/python pruebas/real_reinicio.py          # reiniciar el portal no corta los escritorios
```

Las demás van contra una instancia aparte, que se crea y se quita con el mismo nombre:

```sh
bash pruebas/instancia.sh nueva prueba 8089
INSTANCIA=prueba PUERTO=8089 ~/vdi/venv-pruebas/bin/python pruebas/real_navegador.py
bash pruebas/instancia.sh quitar prueba
```

| Prueba | Qué comprueba |
|---|---|
| `real_menu` | Las 23 secciones en ordenador y móvil, claro y oscuro |
| `real_navegador`, `real_personas` | Uso diario, cuentas, grupos y cuotas |
| `real_acceso`, `real_https` | Directorios, claves, avisos y cifrado |
| `real_almacenaje_web` | Papelera, puntos y copias desde el navegador |
| `real_equipos`, `real_equipos_web` | Medios, equipos y apagado automático. Necesitan `ISO=`, que se crea con `python3 pruebas/iso_minima.py <carpeta>` |
| `real_clase`, `real_recursos` | Aula, despliegues, tareas, redes, reservas y límites |
| `real_examen` | Examen con dos alumnos: red, portapapeles, tiempo extra, reinicio del portal a mitad y punto final |
| `real_examen_video` | Grabación con dos alumnos: aviso, cortes, reinicio, reproductor, permisos y borrado |
| `real_visores` | Sonido, SPICE, RDP y enlaces |

`pruebas/real_acceso.py` y `pruebas/real_https.py` llevan al principio cómo crear su instancia.

Las de navegador necesitan Playwright en `~/vdi/venv-pruebas`; ese entorno se borra al acabar.

## De terceros

noVNC 1.7.0 (MPL-2.0; está solo en el servidor, en `web/novnc`, y no se guarda en este repositorio), Montserrat (OFL 1.1). Sus licencias están junto a los archivos. La interfaz sigue de cerca el diseño de la de IsardVDI 3 (disposición, paleta y tipografía), escrita desde cero: no contiene su código, logotipo, iconos ni imágenes.
