# Pasar Pupitre a Rust

**Decidido el 22 de diciembre de 2026: se hace cuanto antes.** Rust es el lenguaje elegido por el autor. El código está en la rama `g/rust`. Lo hecho, lo probado y lo que falta se apunta allí, en `rust/ESTADO.md`.

**Orden acordado el 23 de diciembre:** primero se termina en Python lo que ya está escrito, después se pasa todo el servidor a Rust y por último se hacen las ideas pendientes, ya en Rust. El reparto de tareas está en [AGENTS.md](../AGENTS.md).

## Por qué

- Un solo programa para instalar, sin entorno de Python ni versiones que casar.
- El compilador detecta muchos fallos antes de que lleguen a una clase.
- Menos memoria y procesador del portal, sobre todo en la red de prácticas y las consolas, por donde pasa cada paquete y cada imagen.

**Lo que no va a cambiar:** la memoria de cada escritorio y el tiempo que tarda en arrancar dependen de QEMU y del sistema de dentro. Pasar a Rust no hará que quepan muchos más alumnos.

**Lo medido:** en la fase 1 se comparó un cliente pequeño en Go y en Rust. Rust usó 22 ms de procesador y 0,7 MB; Go, 83 ms y 4,6 MB. En los peores tiempos de respuesta Rust no ganó. Python no se midió: hay que hacerlo antes de empezar, para poder comparar.

## Tamaño

| Parte | Líneas | Qué se hace |
|---|---:|---|
| Servidor en `siguiente` (`vdi/`) | 16.925 | Se reescribe |
| Las ocho piezas, ya unidas | unas 6.400 más | Se reescriben |
| Web (`web/`) | 3.805 | Se queda en JavaScript |
| Pruebas | 10.909 | Las que hablan con el portal desde fuera se aprovechan. Las que importan módulos de Python se rehacen |

## Cómo: un solo cambio

**En cada base de datos escribe un único programa.** Se descartó pasar las tablas de una en una: con Python y Rust escribiendo a la vez, cada uno guarda en memoria cosas que el otro cambia (sesiones, colas, exámenes en marcha) y una caída a medias no tendría arreglo claro.

Hasta el cambio, el portal que se usa es el de Python, entero. Rust se escribe por piezas, pero se estrena completo y de una vez.

| Modo de Rust | Para qué | Quién escribe |
|---|---|---|
| Delante | Comparar con Python: Rust responde las consultas que ya tiene y pasa el resto | Solo Python |
| Solo | Desarrollar y probar sin Python, con una copia de pruebas marcada. Lo no traducido responde 501 | Solo Rust |

El modo «Solo» se niega a abrir una base sin marcar, de otra versión o en uso. **Nunca se marcan datos reales.** Cambiar las tablas sigue siendo cosa de Python, con el otro programa parado, hasta que Python se quite.

1. **Base común:** entrada, sesiones, permisos y una escritura completa con su registro.
2. **Las piezas, repartidas sin compartir archivos:** personas y cuentas; motor, escritorios y discos; aula, consolas y exámenes. Al final, Moodle, asistente, copias y actualización.
3. **Ensayo:** todas las pruebas pasan en modo solo con una copia de los datos, también con máquinas reales.
4. **El cambio**, sin clase y con aviso:
   - Se para Python y se guardan una copia de la base y la lista de máquinas, discos y redes de libvirt.
   - Rust arranca primero **sin cambiar nada**: compara la base con libvirt y enseña las diferencias. Si algo no cuadra, se vuelve a Python sin haber perdido nada.
   - Se abre a las personas. Durante los primeros días Rust no borra ningún disco: lo aparta.
   - Si hay que volver, se para Rust, se recupera la copia y se compara con la lista. Lo que Rust apartó vuelve a su sitio. Lo que creó se deja aparte, sin borrarlo, hasta decidir. **Se pierde lo que la base apuntó desde el cambio, y lo escrito dentro de los discos que ya existían se conserva.** Esta vuelta atrás se ensaya antes, en el paso 3.
5. **Quitar Python** e instalar un solo programa, cuando el cambio lleve un tiempo sin problemas.

## Cuándo se da por buena una pieza

- Pasan las mismas pruebas con máquinas reales contra las dos versiones.
- Mismas rutas, respuestas, permisos y base de datos. La web no nota el cambio.
- Si falla a mitad de una escritura, no queda nada a medias.
- Las medidas se publican, también si salen peor.

Una pieza que solo ha pasado con el motor simulado no está terminada: se apunta «falta prueba real».

## Normas

- Código sencillo: que lo entienda alguien que empieza con Rust. Sin macros propias ni trucos de tipos si una función basta.
- `unsafe` prohibido salvo en el contacto con bibliotecas de C, junto y explicado.
- Pocas dependencias y con licencia compatible.
- Los errores se devuelven y se explican a la persona. Nada de `unwrap` en datos de fuera.

## Por comprobar

| Duda | Por qué importa |
|---|---|
| Biblioteca de libvirt para Rust | Tiene que cubrir sucesos, agente y copias en caliente |
| Entrar con SAML | Es lo más delicado: firmas y XML. Quizá convenga dejarlo aparte o con otra biblioteca |
| LDAP, OpenID y LTI | Que hagan las mismas comprobaciones que hoy |
| Escritorio remoto en el navegador | La rama `entradas` usa IronRDP, que ya es Rust |

## Riesgos

- **Tiempo.** Durante la reescritura se ven pocas novedades. Por eso va por piezas.
- **Volver a tropezar.** Hay 42 fallos de base ya arreglados. Cada uno necesita su prueba antes de reescribir esa parte.
- **La presentación.** El autor tiene que poder explicar el código. Se enseña una versión congelada, no una a medio cambiar.
