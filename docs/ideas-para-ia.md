# Ideas de Pupitre, para un agente de IA

Contexto completo para una IA que no ha visto nada del proyecto. A 22 de diciembre de 2026. Las personas tienen la [versión con dibujos](ideas-visual.md). La lista entera con su estado está en [ideas.md](ideas.md) y las normas de código en [AGENTS.md](../AGENTS.md).

## Qué se te puede pedir

Opinar, ordenar, mejorar, ampliar o construir ideas. Si no te dicen cuál de las cinco, **opina y propón, sin tocar el código**.

## El proyecto

Pupitre da a cada alumno un ordenador completo dentro del navegador. Es para institutos, sobre todo donde nadie tiene tiempo de formarse. Lo mantiene una persona.

- **Usuarios:** alumnado (parte, menor de edad), docentes que quizá saben poco de informática y quien administra el centro.
- **Tecnología hoy:** Python 3.14, aiohttp, SQLite y libvirt/KVM en **un solo servidor** Ubuntu. Web sin framework. noVNC en el navegador; SPICE y Escritorio remoto con programa aparte.
- **Roles:** alumno, docente, gestor y admin.
- **Extensiones:** cada función es una parte en `vdi/partes/` y `web/partes/`.
- **Límites de hoy:** escritorios de 1.024 a 8.192 MB; 16.384 MB repartidos por defecto, es decir, 16 máquinas de 1.024 MB como máximo teórico; 6 máquinas por persona y 200 por despliegue. Prueba de carga real: 8 escritorios a la vez, una sola vez.

## Decisiones tomadas

No las reabras salvo que te lo pidan.

1. Primero la base que un instituto espera; después, las ideas propias.
2. Tiene que poder usarse sin formación. Si algo necesita un manual, está mal planteado.
3. La interfaz actual se queda: menú lateral y tarjetas. Se pule, no se rediseña.
4. La IA propone y una persona decide. Nunca pone notas, borra ni publica por su cuenta.
5. Moodle se amplía con plugin y tema. No se modifica su código.
6. Nada de servicios de más: ni microservicios, ni PostgreSQL, ni colas aparte.
7. No entra código AGPL o GPL mientras la licencia de Pupitre esté sin decidir.
8. **El servidor se reescribe en Rust cuanto antes**, por piezas y sin dejar de funcionar. La web se queda en JavaScript. Lee el [plan](paso-a-rust.md). No propongas funciones nuevas en Python.
9. No se graban teclas. La grabación de pantalla es solo para exámenes y con aviso.

## Cómo está el código

| Rama | Qué lleva | Estado |
|---|---|---|
| `main` | Escritorios, aula, prácticas con nota propuesta, entregas, Moodle por LTI 1.3 y asistente por MCP | Pruebas unitarias completas pasadas |
| `siguiente` | Lo de `main` y arreglos del motor | Pruebas parciales |
| `examen` | Límites, tiempo extra y grabación | Sin revisar. La grabación gasta unos 134 MB por escritorio |
| `windows` | Preparación de Windows 11, órdenes y prácticas | Sin revisar |
| `entradas` | SSH, web de un escritorio y Escritorio remoto en el navegador | Sin revisar. El Escritorio remoto no se ha probado con Windows |
| `manual` | Ayuda dentro del portal y primera clase en tres pasos | Sin revisar |
| `servidor` | Actualizar con vuelta atrás, avisos, comprobación diaria y copias fuera | Sin revisar, con una parte a medias |
| `cuentas` | Contraseñas, sesiones, cuotas y mudanzas | Sin revisar |
| `redes` | Protección contra direcciones falsas y arreglos | Sin revisar |
| `moodle` | Tema «Pupitre Aula» y plugin de entrega | Sin revisar, con una parte a medias |

**Mira la rama antes de proponer algo:** puede que ya esté escrito.

## Piezas que se pueden aprovechar

| Pieza | Sirve para |
|---|---|
| `vdi/archivos.py`, `Invitado.guion` | Ejecutar órdenes dentro de un escritorio y leer el resultado |
| `vdi/comprobaciones.py` y `vdi/partes/practicas.py` | Criterios, corrección y nota propuesta. En `main`, solo Linux |
| `vdi/conmutador.py`, `tratar` | Ver, frenar o cortar el tráfico de las redes de prácticas |
| `vdi/rfb.py` | Ver clics y dar o quitar el control desde el navegador. No sirve con SPICE ni Escritorio remoto |
| `vdi/motor.py`, `miniatura` | Capturas de pantalla desde fuera |
| `vdi/despliegues.py` | Repartir varias máquinas por persona |
| `vdi/aula.py` y `vdi/emision.py` | Ver la clase, bloquear, mensajes y enseñar una pantalla |
| `vdi/partes/asistente.py` | Herramientas para una IA, con permisos y aprobación |
| Puntos de recuperación y escritorios temporales | Ensayar y volver atrás |

## Ideas

**Esfuerzo:** S, hasta un día de una persona; M, varios días; L, semanas. Es una estimación, no una medida. **Empezar:** «sí», «demo» (con datos inventados; en clase hace falta permiso) o lo que falta.

### Para dar clase

| Id | Idea | Qué hay que construir | Riesgo principal | Esf. | Empezar |
|---|---|---|---|---|---|
| C1 | Taller de averías: máquina rota que hay que arreglar | Ficha con cuatro guiones: romper, comprobar que está rota, comprobar que funciona y arreglar | Una avería sin solución | M | Sí |
| C2 | Cuaderno que se escribe solo | Botón «Guardar prueba», notas y exportación de la memoria | Datos personales en capturas | M | Sí |
| C3 | Grabar una guía: el docente hace la práctica y salen los pasos | Captura en cada clic y editor | Solo funciona en el navegador | M | Tras C2 |
| C4 | Red viva: mapa donde conectar, cortar y ver tráfico | Mapa, resumen de tramas y varias redes por persona | Memoria y frenar la red | L | Sí, por fases |
| C5 | Red paso a paso: sale un paquete y se espera | Cola en el conmutador y congelar máquinas | Puede no salir: los sistemas se cansan de esperar | L | Tras C4 |
| C6 | Sucesos en directo: cable cortado, red lenta, disco que muere | Botones con punto de recuperación previo | Romper lo que no toca | M | Sí |
| C7 | Empresa de guardia: incidencias, prisas y servicios que vigilar | Bandeja, guion con horas y vigilante de servicios | Escribir buenos guiones | M-L | Demo |
| C8 | El relevo: heredar la máquina y las notas de otra persona | Rotación, historial de manos y limpieza de identidad | Datos personales en el disco | M | Demo |
| C9 | Retos y duelo en red cerrada | Retos con código distinto por persona y marcador | Legal y de conducta; negarse si hay internet | M-L | Demo |
| C10 | ¿Qué ha cambiado? respecto a la plantilla | Comparar capas de disco y filtrar ruido | Demasiado ruido | M | Sí |
| C11 | Conductor y copiloto: dos personas por turnos | Turno entre alumnos; el control ya existe | Entrar sin permiso del dueño | S-M | Sí |
| C12 | Tinta encima: dibujar sobre la pantalla que se enseña | Capa de trazos en la emisión | Retraso del lápiz | S-M | Sí |
| C13 | Nube de clase: pedir máquinas con código | Cliente sencillo sobre la API | Bucles que creen cien máquinas | M-L | Sí |
| C14 | La factura: coste y energía | Precios ficticios sobre las horas de uso | Dar por medido lo estimado | S-M | Sí |
| C15 | Hora punta: visitas falsas a una web | Generador con tope duro | Ahogar el servidor | M | Sí |
| C16 | Laboratorio de timos | Correos de empresas inventadas en un escritorio temporal | Imitar marcas reales | M | Demo |
| C17 | Maleta forense: investigar un incidente fabricado | Copia de disco y memoria | Usar solo casos inventados | M | Sí |
| C18 | Captura para Wireshark de una red de prácticas | Exportar tramas | Ver tráfico ajeno: aviso visible | S-M | Sí |
| C19 | Práctica guiada de VLAN | Etiquetas en el conmutador y su guía | Tocar la red del centro | M | Sí |
| C20 | Carrera en directo: cuánta gente lleva cada punto | Vista sobre las prácticas | Señalar a quien va último: sin nombres | S | Sí |
| C21 | Repetición por hitos: «a las 10:14 arrancó» | Guardar hitos, nunca teclas | Vigilancia de menores | M | Permiso del centro |
| C22 | Fábrica virtual con autómatas | Plantilla y proceso simulado | El 3D va mal por VNC | M | Docente del ciclo |
| C23 | Puesto de oficio: recepción o tienda | Plantillas y datos ficticios | Contenido que envejece | M | Docente del oficio |
| C24 | Mesa de aparatos reales por turnos | Reservas y conexión a los aparatos | Aparatos colgados | L | Dinero y equipo |

### IA

Para usarla con datos de alumnos faltan proveedor, presupuesto y permiso del centro. Con datos inventados se puede empezar.

| Id | Idea | Clave |
|---|---|---|
| A1 | De una frase a la práctica | Enunciado, criterios y preparación. El docente la revisa |
| A2 | Que se examine a sí misma | Tres pasadas: vacía falla, resuelta pasa y con errores falla el criterio que toca. Quien resuelve no puede tocar los criterios |
| A3 | Máquina correctora | Comprueba desde la red. El alumno es administrador de su escritorio y puede falsear lo que este contesta |
| A4 | Datos distintos por persona | Nombres, puertos y textos. No hace falta IA |
| A5 | «Atascados en este paso» | Ordena a quién acercarse. No acusa. No hace falta IA |
| A6 | Tutor con pistas | Nunca da la solución. Apagado en exámenes |
| A7 | Tres preguntas sobre su máquina | Para defenderla en persona |
| A8 | Averías nuevas | Rellena C1 y se ensayan con A2 |
| A9 | Explicar un fallo del servidor | Propone el arreglo; lo aplica una persona |
| A10 | «Mañana no caben dos clases» | El cálculo es normal; la IA solo lo redacta |
| A11 | Escritorio aislado para un agente | Sin acceso a lo demás |
| A12 | Pedir las cosas escribiendo | Pasa por las aprobaciones que ya existen |

### Más fácil de usar

| Id | Idea |
|---|---|
| F1 | «Iniciar y abrir» en un clic |
| F2 | Calidad de imagen automática, y decir si falla la red o el escritorio |
| F3 | Botón «¿por qué no me va?» |
| F4 | Refrescar solo lo que cambia, sin cerrar menús |
| F5 | Aula con buscador y filtros |
| F6 | Deshacer en vez de preguntar |
| F7 | Marcar varios escritorios y actuar sobre todos |
| F8 | Buscar y mandar órdenes con el teclado |
| F9 | Avisos del navegador cuando alguien pide ayuda |
| F10 | Aula en el móvil |
| F11 | Progreso al preparar una clase: «18 de 30» |
| F12 | Mover y estirar reservas con el ratón |

### Para el centro

| Id | Idea | Clave |
|---|---|---|
| E1 | Máquina mínima de 256 MB, sin escritorio gráfico | Hasta cuatro veces más máquinas; hay que medirlo. Hace falta para usar C4, C7 y C9 con una clase entera |
| E2 | Almacén de paquetes en el servidor | 30 instalaciones sin hundir internet |
| E3 | Arranque por tandas antes de clase | Evita el atasco de las 8:00 |
| E4 | Suspender en vez de apagar | Ocupa disco |
| E5 | Escritorios ya encendidos | Ocupa memoria |
| E6 | «¿Cabe la clase de mañana?» | Cruza reservas, horarios y memoria |
| E7 | Cierre de curso con asistente | Copias, bajas y archivo |
| E8 | A qué afecta un borrado | Antes de confirmarlo |
| E9 | Informe mensual para dirección | Sin datos de alumnos |
| E10 | Puertas abiertas: QR y diez minutos | Red cerrada |
| E11 | Pupitre en un USB para PC viejos | Faltan dos PC para probar |
| E12 | Biblioteca de prácticas entre centros | Recetas de texto, no discos |

### Base que falta

| Id | Idea | Clave |
|---|---|---|
| B1 | Catalán e inglés | Hay textos aprovechables de un proyecto anterior del autor |
| B2 | Nombre y logotipo del centro | |
| B3 | Aviso dentro del escritorio antes de apagar | |
| B4 | Traer un disco de VirtualBox | Archivo hostil: validar y convertir aislado |
| B5 | Qué visores se pueden usar, antes de pulsar | |
| B6 | Recuperar entero un despliegue borrado | |
| B7 | Comprobar, reparar y compactar discos | Nunca con la máquina encendida |
| B8 | Previsión de disco lleno | |
| B9 | Cambiar reservas sin anularlas | |
| B10 | Lista de trabajos: progreso, cancelar y reintentar | |
| B11 | Varios servidores | Falta un segundo equipo |
| B12 | VPN y certificado público | Faltan permiso, puerto y dominio |

El resto de la base está en [ideas.md](ideas.md), apartado 3.

## Orden propuesto

1. Unir y probar las ocho ramas, de una en una.
2. Pasar el servidor a Rust, según el [plan](paso-a-rust.md). Lo que solo toque la web puede avanzar a la vez.
3. Base e interfaz: F4, F1, F7, F5, B1 y B2.
4. C1 y C2: sirven cada semana y basta una máquina por persona.
5. E1, y después C4 con C6.
6. A4 y A2, que hacen fiables las prácticas antes de generarlas con A1.

Es una propuesta. **El autor decide el orden.**

## Descartado

No lo propongas otra vez sin un motivo nuevo: modificar el código de Moodle, videollamada propia, clasificación permanente de la clase, sincronizar en los dos sentidos una máquina de casa y aula en 3D.

## Lo que no se sabe

- Cuántos escritorios aguanta de verdad el servidor con una clase usándolo.
- Si 256 MB bastan para E1 y si C5 es posible.
- Cómo van un USB físico, un móvil real, un NAS y el directorio o el correo de un centro.
- Qué dirá un centro sobre protección de datos.

## Cómo responder

- En español de España, con palabras corrientes.
- Cita los identificadores: C1, A2, E1.
- Separa lo que has comprobado en el código de lo que supones.
- Si propones algo nuevo: para quién es, qué resuelve en una clase real, qué piezas usa, la versión más pequeña que sirve, el riesgo y qué haría falta.
- No digas que algo funciona sin haberlo ejecutado. No pruebes en una instalación en uso.
