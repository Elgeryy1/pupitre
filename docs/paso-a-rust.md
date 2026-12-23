# Pasar Pupitre a Rust

**Decidido el 22 de diciembre de 2026: se hace cuanto antes.** Rust es el lenguaje elegido por el autor. Todavía no hay nada escrito.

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

## Cómo, sin quedarse sin portal

No se tira todo para empezar de cero. El portal en Rust se pone delante y pasa a Python lo que aún no tenga. En cada paso hay un Pupitre completo que funciona.

0. **Preparar.** Unir las ocho ramas y congelar Python: solo arreglos, ninguna función nueva. Medir memoria, procesador y tiempos con 1, 8 y 16 escritorios.
1. **La red de prácticas** (`conmutador.py`, 200 líneas). Es pequeña, está aislada y trata cada paquete. Sirve para comprobar si Rust compensa aquí.
2. **Las consolas** (`rfb.py`, `vnc.py`, `spice.py`, unas 480 líneas). Reciben datos que no son de fiar.
3. **La puerta de entrada:** sesiones, permisos, archivos web y paso a Python del resto.
4. **La base de datos y el motor de máquinas.** Desde aquí, un solo programa escribe en cada tabla.
5. **Cada parte, de una en una:** equipos, almacenaje, personas, recursos, clase, entregas, prácticas, visores, Moodle, asistente y acceso.
6. **Quitar Python** e instalar un solo programa.

## Cuándo se da por bueno un paso

- Pasan las mismas pruebas con máquinas reales contra las dos versiones.
- Mismas rutas, respuestas, permisos y base de datos. La web no nota el cambio.
- Se puede volver a la versión anterior sin perder datos.
- Las medidas se publican, también si salen peor.

Si el paso 1 no mejora nada, se para y se habla antes de seguir.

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
