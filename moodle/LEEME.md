# Pupitre Aula

El Moodle oficial, sin tocar su núcleo, con dos piezas nuestras:

- `theme_pupitre`: el aspecto de Pupitre, con menos cosas a la vista.
- `assignsubmission_pupitre`: en una Tarea, el alumnado entrega su máquina virtual entera y el docente la abre desde la pantalla de calificar.

«Pupitre Aula» es un nombre provisional. Funciona con el software Moodle, pero no es un producto de Moodle ni está avalado por Moodle. Moodle es una marca registrada y no puede ir en el nombre del producto.

## Probarlo

Hace falta Docker con compose, `git`, 1,5 GB de memoria libre y unos 3 GB de disco.

    ./aula.sh demo

Monta Moodle, una clase inventada y un Pupitre de mentira que guarda «máquinas» sin crear ninguna. Tarda unos minutos la primera vez. Entra en http://127.0.0.1:8150 como `admin`, `docente`, `alumno1`, `alumno2` o `alumno3`.

Las contraseñas se generan solas y quedan en `~/.config/pupitre-aula/aula.env`, que solo puede leer quien lo instaló. No lo copies dentro del repositorio.

Solo escucha en el propio equipo. Desde otro:

    ssh -L 8150:127.0.0.1:8150 -L 8147:127.0.0.1:8147 servidor

## Instalarlo de verdad

    AULA_URL=https://aula.tucentro.cat AULA_PROXY=1 ./aula.sh levantar

- La dirección se guarda la primera vez. Para cambiarla después, edita `aula.env` y repite la orden.
- Pon delante tu servidor web con HTTPS, que pase las peticiones a `127.0.0.1:8150`. `AULA_PROXY=1` le dice a Moodle que el HTTPS lo pone otro.
- La memoria está puesta para una prueba o un grupo pequeño. Para un centro entero, sube los `mem_limit` de `compose.yml`.
- El correo no está configurado: se pone en Administración, Servidor, Correo electrónico.

El código de Moodle se descarga de su sitio oficial al construir la imagen y se comprueba su suma. No está en este repositorio.

## Conectarlo con Pupitre

1. En Pupitre, administración conecta este Moodle en «Acceso», le pone una categoría y elige «Plugin de entregas» en el menú de la conexión. El secreto se enseña una vez.
2. En Moodle: Administración del sitio, Extensiones, Tarea, Extensiones de entrega, «Entrega de máquinas virtuales de Pupitre». Copia allí la dirección, el identificador y el secreto.
3. En los ajustes de una Tarea, en «Tipos de entrega», marca «Máquina virtual». En Pupitre Aula las tareas nuevas ya la traen marcada.

El servidor de Moodle tiene que poder llegar al de Pupitre y los dos relojes tienen que ir en hora. Si el Moodle lo lleva otra entidad y no deja instalar plugins, como suele pasar con los alojados, este plugin no sirve: usa la conexión LTI de Pupitre.

El Pupitre tiene que llevar la parte «moodle» con el plugin de entregas (Acceso, Moodle, menú de la conexión, «Plugin de entregas»). El trato entre los dos está en `PUPITRE.md`.

## Solo los plugins, en el Moodle de otro centro

    ./aula.sh paquetes

Deja dos ZIP en `paquetes/`, hechos con lo último confirmado en Git. En ese Moodle: Administración del sitio, Extensiones, Instalar extensiones. Son independientes: se puede poner la entrega sin el tema. Piden Moodle 4.5 o posterior; **solo se han probado en 5.3**.

## Actualizar

    git pull
    ./aula.sh actualizar

**Sin probar todavía, igual que `copia` y `paquetes`.** Pone Moodle en mantenimiento, hace una copia, construye la versión nueva y la aplica. Si algo falla, se queda en mantenimiento con la copia hecha. Para cambiar de versión de Moodle se tocan la versión y la suma en `Dockerfile`; usa las LTS.

## Copias

`./aula.sh copia` guarda la base de datos y los archivos en `~/.config/pupitre-aula/copias/`. Llévatelas a otro equipo.

Las máquinas entregadas no van en ninguna copia de Moodle, tampoco en las de un curso: están en Pupitre. Una copia de curso lleva los recibos.

## Lo que conviene saber

- **Cuánto se guardan.** Pupitre borra las máquinas a los 90 días si no se cambia. El recibo dice la fecha. Mira el plazo de reclamación de notas de tu centro.
- **Al borrar una tarea**, sus máquinas se borran cuando pasa el plazo de la papelera de Moodle. Al borrar una entrega suelta, enseguida.
- **Hora de entrega.** Cuenta la de Moodle. El recibo enseña también cuándo terminó de guardarse, que puede ser más tarde.
- **Volver a entregar** sustituye a la anterior solo cuando la nueva ya está guardada.
- **Nombres.** Pupitre recibe un número por persona. El nombre también va en Pupitre Aula; en otro Moodle, solo si administración lo marca. El correo, nunca.
- **Notas.** Se ponen en Moodle, como en cualquier Tarea.

## Comprobaciones

    pruebas/comprobar.sh todo

Pasa las normas de código de Moodle, los comprobadores de JavaScript y estilos y las pruebas PHPUnit, en contenedores temporales. `pruebas/navegador.py` hace el recorrido de docente y alumnado sobre un `demo` recién hecho. `pruebas/contrato.py` comprueba que un Pupitre cumple `PUPITRE.md`.

## Quitarlo

`./aula.sh parar` lo detiene. `./aula.sh quitar --borrar-datos` borra cursos, notas y personas, sin vuelta atrás.

## Licencia

Los dos plugins son GPL-3 o posterior, como Moodle; cada uno lleva su `COPYING.txt`. La letra Montserrat lleva la suya, OFL 1.1.
