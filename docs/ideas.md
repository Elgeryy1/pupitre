# Todas las ideas de Pupitre

Lista única, a 26 de diciembre de 2026. Junta lo pedido, lo hecho y lo que ha salido de las investigaciones. Las repetidas van una sola vez.

- ✅ **Hecho**: en el código, en `main` o en `siguiente`. Las ocho últimas piezas se han probado juntas, con máquinas de verdad, el 23 de diciembre.
- ⬜ **Pendiente** de llegar a `main` o `siguiente`. Lo que ya está escrito y junto con el resto dice «unida en `g/ensayo-ideas`» y su rama: hay código, pero no está en esas dos.
- 🔒 **Necesita algo**: permiso, equipo, dinero o una decisión.
- ❌ **Descartado**, con el motivo.

Nada de esas ocho piezas está todavía en el portal en uso.

## 1. Lo primero al volver

1. Decidir qué se instala en el portal en uso.
2. **El servidor en Rust** está unido en `g/ensayo-ideas`. Falta probarlo como conjunto con máquinas de verdad y decidir cuándo pasa a `siguiente` y a `main`. [Plan](paso-a-rust.md). Mientras tanto, ninguna función nueva en Python.
3. Seguir con la base que falta (apartado 3) antes que con las ideas nuevas.

## 2. Lo que ya está escrito

- ✅ Prácticas con criterios que se comprueban solos y nota propuesta, que aprueba el docente
- ✅ Entregar la máquina entera, con recibo y copia para corregir
- ✅ Conexión con Moodle: entrar desde el curso y devolver la nota
- ✅ Asistente de IA que puede manejar el portal, con permisos por clave y aprobación de una persona
- ⬜ Prácticas de «arregla lo que está roto» preparadas por el asistente: estropea un escritorio suyo, el portal valida los criterios y el docente aprueba. Solo Linux; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/laboratorio-ia`)
- ✅ Aula en vivo: ver pantallas, bloquear, enseñar una pantalla y mandar mensajes
- ✅ Despliegues, tareas, asistencia, redes de prácticas, reservas y horarios
- ⬜ Redes del centro: con nombre, aisladas o unidas a un puente o VLAN permitido, compartidas por persona, grupo o rol; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/catalogo-redes`)
- ✅ Papelera, puntos de recuperación, versiones de plantilla y copias de seguridad
- ✅ 42 situaciones que podían fallar en la base, arregladas
- ✅ Un escritorio de usar y tirar que se cae va a la papelera (falta probarlo con el portal y máquinas reales)
- ✅ Modo examen, con límites, tiempo extra y grabación de la pantalla (`examen`). Graba 32 pantallas a la vez como mucho; se puede cambiar
- ✅ Windows 11: preparación, órdenes y prácticas (`windows`)
- ✅ SSH, web de un escritorio y Escritorio remoto en el navegador, con Linux y con Windows (`entradas`)
- ✅ Ayuda dentro del portal y primera clase en tres pasos (`manual`)
- ✅ Actualizar con vuelta atrás, avisos por correo, comprobación diaria y copias en otro equipo (`servidor`)
- ✅ Contraseñas, sesiones, cuotas, correo obligatorio y mudanza de cuentas (`cuentas`)
- ✅ Nadie puede usar la dirección de otro en la red (`redes`)
- ✅ «Pupitre Aula»: Moodle con tema propio y entrega de máquinas (`moodle`)

## 3. Base que falta

**Centro e idiomas**
- ⬜ Catalán e inglés, con idioma por cuenta. Se aprovechan textos de un proyecto anterior del autor
- ⬜ Nombre y logotipo del centro; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/logo-centro`)
- ⬜ Pulir la interfaz actual, con su menú lateral y sus tarjetas. Decidido: no se cambia la estructura

**Escritorios**
- ⬜ Más memoria y procesadores por escritorio, según la cuota
- ✅ Iniciar, parar o eliminar varios escritorios marcados
- ⬜ Editar varios escritorios marcados; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/varios-escritorios`)
- ⬜ Aviso dentro del escritorio antes de apagarlo; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/aviso-apagado`)
- ⬜ Apagado automático por tipo de cuenta, grupo y persona, y prórroga con límites; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/apagado-personas`, `g/prorroga-apagado`)
- ⬜ Traer un disco ya hecho por otro programa de máquinas virtuales; probada con máquinas reales por partes: cada formato y OVA, en dos pasadas (unida en `g/ensayo-ideas`: `g/traer-disco`)
- ⬜ Imágenes para elegir en cada escritorio
- ⬜ Arranque por red y orden de arranque
- ⬜ Ver la dirección IP también en la red con internet
- ⬜ Fijar la versión de máquina virtual al crear, para que Windows no vea equipo nuevo
- ⬜ Probar el equipo antes de guardar los cambios
- ⬜ Límite de procesadores repartidos en el servidor

**Abrir el escritorio**
- ⬜ Ver antes de pulsar si cada forma de abrir ya contesta; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/visor-listo`)
- ⬜ Enlace sin cuenta también con SPICE y Escritorio remoto
- ⬜ Cifrar SPICE, con HTTPS propio o con certificado; hay prueba real (`pruebas/real_spice_tls.py`), sin registro de su pasada (unida en `g/ensayo-ideas`)
- ⬜ Micrófono e impresión
- 🔒 Todo por los puertos web normales: hace falta administrar el servidor
- 🔒 VPN por persona: permiso, puerto en el router y administrar el servidor. Hay base en un proyecto anterior del autor
- 🔒 Certificado público que se renueva solo: hace falta un dominio

**Plantillas y despliegues**
- ⬜ Cambiar equipo y visores de una plantilla
- ⬜ Elegir visores y medios al repartir, y cambiarlos después
- ⬜ Recuperar entero un despliegue borrado; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/recuperar-despliegue`)
- ⬜ Árbol de lo que nace de cada plantilla y cuánto se libera al borrarla; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/arbol-plantillas`)
- ⬜ Pasar a la versión nueva solo los escritorios atrasados; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/version-atrasados`)
- ⬜ Enseñar cuántos se crearán, y quién no cabe, antes de empezar; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/reparto-previo`)
- ⬜ El docente decide si el alumnado puede restaurar, crear puntos o hacer enlaces; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/permisos-alumnado`)
- ⬜ Llevar una plantilla a otro Pupitre, probado entre dos portales con libvirt; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/plantilla-viajera`)
- 🔒 Catálogo de plantillas para descargar: quién lo aloja y lo mantiene

**Discos y copias**
- ⬜ Comprobar, reparar y compactar discos, con repaso nocturno, soltar de la plantilla y hacerlo desde cada escritorio o plantilla; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/cuidar-discos`, `g/taller-discos`)
- ⬜ Meter el segundo disco en los puntos de recuperación; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/disco-en-puntos`)
- ⬜ Mandar a la papelera lo que nadie usa, con aviso: apagado de fábrica, con fecha, tope diario y sin borrar nada del todo; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/limpieza-desuso`)
- ⬜ Previsión: «a este ritmo se llena en 18 días»; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/prevision-disco`)
- ✅ Ensayo semanal: recuperar un escritorio de la última copia y ver que arranca
- ⬜ Copias cifradas y que no arranquen en hora de clase; probadas con máquinas reales (unida en `g/ensayo-ideas`)
- ⬜ Decir por escritorio cuándo fue su última copia buena; sin registro de prueba con máquinas reales (unida en `g/ensayo-ideas`: `t/ultima-copia`)
- ⬜ Varios almacenes y mover discos entre ellos; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/varios-almacenes`)

**Reservas, uso y avisos**
- ⬜ Cambiar una reserva, reservar para un despliegue y avisar por correo si se anula; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/cambiar-reserva`)
- ⬜ Avisar a quien afecta quitar un recurso
- ⬜ Uso por periodos y gráficas de meses; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/uso-periodos`)
- ⬜ Lista de trabajos con progreso, cancelar y reintentar; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/trabajos`)
- ⬜ Avisos que salen solos: «tu papelera se vacía mañana», «cuota casi llena»; hay prueba real de los correos (`pruebas/real_correo.py`), sin registro de su pasada (unida en `g/ensayo-ideas`: `g/avisos-solos`)
- ⬜ Aviso cuando se crea una cuenta de administración; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/avisos-solos`)

**Motor y servidor**
- ⬜ Colas separadas: forzar, iniciar y apagar, con «vas el 7.º»; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/trabajos`)
- ⬜ Dar por perdida a tiempo una orden que no contesta (empezado en `servidor`)
- ⬜ Decir siempre por qué se paró un escritorio; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/por-que-se-paro`)
- ⬜ Borrar una cuenta en un solo paso, sin que pueda quedar a medias (lo que el servidor no puede borrar ya se vuelve a probar al arrancar y una vez al día, y administración ve qué falta, unida en `g/ensayo-ideas`)
- ⬜ Configurar la red interna, por si choca con la del centro
- ⬜ Pruebas automáticas al subir cambios: en `g/ensayo-ideas` corren las de Python y Rust; faltan las de permisos en navegador y accesibilidad
- ⬜ Varios servidores a la vez, probado con máquinas reales en servidores virtuales de un mismo PC, caídas incluidas; falta con dos equipos físicos ([diseño](nodos.md)) (unida en `g/ensayo-ideas`: `g/segundo-nodo`)
- ⬜ En un segundo servidor: restaurar, puntos de recuperación, suspender, y copiar discos y meterlos en las copias de seguridad; probado con máquinas reales en dos servidores virtuales (unida en `g/ensayo-ideas`: `g/nodo-restaurar`, `g/nodo-puntos`, `g/nodo-suspender`)
- ⬜ Volver a la versión anterior de Pupitre sin perder los datos, también con escritorios en otros servidores (`pupitre volver`); probado con máquinas reales en un solo servidor (unida en `g/ensayo-ideas`)
- ⬜ Windows en otro servidor. No está empezado: faltan el firmware UEFI, la definición de la máquina, el TPM, sus variables en puntos y copias, los controladores y seguir la preparación ([qué falta](nodos.md))
- 🔒 Mover máquinas encendidas: hace falta el portátil. Hay base en un proyecto anterior del autor
- 🔒 Encender y apagar servidores según el horario: después de lo anterior
- ⬜ Gráfica entera para un escritorio, con reserva; probada con una tarjeta de verdad antes de unirla. Solo las apartadas en `vfio-pci` al encender el servidor (unida en `g/ensayo-ideas`: `g/grafica-reservada`)
- 🔒 Apagado ordenado con SAI: hace falta uno compatible

## 4. Ideas propias

### Para dar clase
- ⬜ **Taller de averías:** el alumno recibe una máquina rota y tiene que arreglarla. Versión mínima, «servicio parado», pasada a Rust desde `t/taller-averias` (53753a5b); probada con máquinas reales (unida en `g/ensayo-ideas`)
- ⬜ **Cuaderno que se escribe solo:** guarda capturas con hora y monta la memoria. Solo lo ve quien lo hace; captura al pulsar «Guardar prueba». Sin probar en clase; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/cuaderno`)
- ⬜ **Red viva:** mapa de máquinas donde se conecta, se corta y se ve el tráfico; faltan varias redes por persona; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/red-viva`)
- ⬜ **Red paso a paso:** sale un paquete, se explica y se pulsa «Siguiente»; detiene en el conmutador sin congelar máquinas, o graba y repasa. Probada con máquinas reales (unida en `g/ensayo-ideas`: `g/red-paso-a-paso`)
- ⬜ **Sucesos en directo:** cable cortado, red lenta o un disco que muere; el disco es uno aparte de 64 MB en memoria que da errores; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/sucesos-directo`)
- ⬜ **Grabar una guía:** el docente hace la práctica una vez y salen los pasos. Se graba desde la consola del navegador, se revisa y se publica en una práctica; probada con una máquina real (`pruebas/real_grabar_guia.py`) (unida en `g/ensayo-ideas`: `g/grabar-guia`)
- ⬜ **Empresa de guardia:** incidencias, un jefe con prisa y servicios que vigilar; probada con máquinas reales (`pruebas/real_guardia.py`) (unida en `g/ensayo-ideas`: `g/empresa-guardia`)
- ⬜ **El relevo:** heredas la máquina de un compañero y su documentación. Con alumnos, permiso del centro
- ⬜ **Retos y duelo en red cerrada:** atacar y defender sin salir del aula. En clase, permiso del centro. Retos individuales probados con máquinas reales; el duelo por equipos no está hecho (unida en `g/ensayo-ideas`: `g/retos`)
- ⬜ **¿Qué ha cambiado?** Archivos y programas distintos de la plantilla. Solo Linux; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/que-ha-cambiado`)
- ⬜ **Conductor y copiloto:** dos personas en un escritorio, por turnos; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/copiloto`)
- ⬜ **Tinta encima:** dibujar sobre la pantalla que se enseña. Sin probar en clase; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/tinta-encima`)
- ⬜ **Nube de clase:** pedir máquinas con código; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/nube-clase`)
- ⬜ **La factura:** cuánto habría costado y gastado cada máquina; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/factura`)
- ⬜ **Hora punta:** visitas falsas para ver qué aguanta una web; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/hora-punta`)
- ⬜ **Maleta forense:** investigar un incidente fabricado; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/maleta-forense`)
- ⬜ **Captura del tráfico** de una red de prácticas, probada con máquinas reales (`pruebas/real_captura_red.py`). Quien usa su escritorio con un programa (RDP, SPICE o SSH) solo ve el aviso si mira el portal (unida en `g/ensayo-ideas`: `g/captura-red`)
- ⬜ **Práctica guiada de VLAN**
- ⬜ **Carrera en directo:** cuánta gente lleva cada punto, sin nombres. Con menos de 6 personas no se cuenta. Sin probar en clase; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/carrera-directo`)
- ⬜ **Laboratorio de timos:** abrir un correo falso sin peligro; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `t/laboratorio-timos`)
- 🔒 **Repetición por hitos:** ver qué hizo y cuándo. Son datos de menores
- 🔒 **Fábrica en el navegador:** autómatas. Hace falta un docente del ciclo
- 🔒 **Puesto de oficio:** recepción, consulta o tienda. Hace falta quien sepa del oficio
- 🔒 **Mesa de aparatos:** placas y routers reales por turnos. Hay que comprarlos

### IA
Solo propone: decide siempre una persona.

- ⬜ Montar una práctica entera a partir de una frase
- ⬜ Que la IA la resuelva antes, vacía, bien hecha y con errores, para ver si los criterios valen
- ⬜ Máquina correctora que comprueba desde fuera, más difícil de engañar
- ⬜ Datos distintos para cada persona, para que no se pueda copiar; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/datos-distintos`)
- ⬜ «Atascados en este paso»: a quién acercarse. Sin probar en clase; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/atascados`)
- ⬜ Tutor que da pistas, no la solución
- ⬜ Tres preguntas sobre su propia configuración, para defenderla en persona
- ⬜ Explicar un fallo y proponer arreglo a quien administra
- ⬜ Escritorio aislado para un agente
- ⬜ Pedir las cosas escribiendo: «prepara la clase de mañana para 1.º A»
- 🔒 Elegir proveedor y gasto de la IA, y permiso del centro para datos de alumnos

### Moodle
- ✅ Reintentar solo el envío de la nota si Moodle no contesta: espera 30 s, se dobla hasta una hora y a los 12 intentos queda en fallo, con «Reintentar» (probado con un Moodle simulado; falta uno real)
- ⬜ Probar el plugin y Pupitre juntos
- ⬜ Previsión de disco al crear una tarea
- ⬜ Rúbricas y prórrogas de Moodle

### Más fácil de usar
- ✅ «Iniciar y abrir» en un solo clic
- ⬜ «No abrir solo» y aviso de por qué no se abre; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/iniciar-y-abrir`)
- ⬜ Calidad de imagen automática y aviso de si falla la red o el escritorio
- ⬜ Botón «¿por qué no me va?», que prueba la conexión; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/por-que-no-me-va`)
- ✅ Actualizar solo lo que cambia en la pantalla: no repinta sin cambios ni mientras se pulsa o se elige
- ✅ Buscador, filtros y pasar de pantalla con las flechas en el aula
- ⬜ Filtrar por estado, flechas al ver en grande y mensaje solo a los filtrados; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/aula-filtros`)
- ⬜ Deshacer en vez de preguntar
- ⬜ No perder lo escrito en ningún formulario: queda en el navegador unas horas, sin contraseñas, claves, códigos ni archivos; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/no-perder-lo-escrito`)
- ⬜ Lista de los últimos avisos y errores, con un número para pedir ayuda; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/ultimos-avisos`)
- ⬜ Decir siempre por qué algo no se puede
- ⬜ Página propia para cada escritorio, para enlazarla
- ⬜ Progreso al preparar una clase: «18 de 30»
- ⬜ Enseñar u ocultar por persona y por escritorio, a media clase
- ⬜ Mover y estirar reservas con el ratón; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/cambiar-reserva`)
- ⬜ «Iniciar ahora» reservando el hueco
- ⬜ Buscar y mandar órdenes con el teclado; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/ordenes-teclado`)
- ✅ Avisos del navegador: «Marta pide ayuda»
- ⬜ Vista de móvil para pasear por el aula
- ⬜ Recordar los filtros de cada persona: en el aula ya se recuerdan el grupo y el tamaño, los filtros no

### Para el centro
- ⬜ **Máquina mínima** de 256 MB: medida en máquinas reales, bastan para servicios y red ([cifras](maquina-minima.md)) (unida en `g/ensayo-ideas`: `g/maquina-minima`)
- ⬜ Almacén de paquetes en el servidor: 30 instalaciones sin hundir internet; probado con máquinas reales (unida en `g/ensayo-ideas`: `g/almacen-paquetes`)
- ⬜ Arranque de la clase por tandas y unos minutos antes; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/arranque-tandas`)
- ⬜ Suspender en vez de apagar, sin perder lo abierto. Medido con Xfce y 2 GB en virtualización anidada: guardar 6 a 25 s, 1,5 a 1,8 GiB en disco, volver 2 a 8 s; probado con máquinas reales (unida en `g/ensayo-ideas`: `g/suspender`)
- ⬜ Escritorios ya encendidos, para entrar al momento
- ⬜ «¿Cabe la clase de mañana?»; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/cabe-manana`)
- ⬜ Cierre de curso con un asistente; probada con máquinas reales (unida en `g/ensayo-ideas`: `g/cierre-curso`)
- ⬜ Ver a qué afecta un borrado antes de hacerlo: personas, grupos, plantillas, despliegues, medios, redes y prácticas; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/efecto-borrado`)
- ⬜ Traer un centro entero desde otro portal, con ensayo previo; probado con libvirt entre dos portales antes de unirlo. De otro Pupitre se saca con `pupitre centro sacar`; de otros productos falta quien lo saque ([mudanza](mudanza.md)) (unida en `g/ensayo-ideas`: `g/mudanza-centro`)
- ⬜ Despliegues sin docente: ofrecerlos a quien lleva ahora el grupo
- ⬜ Todo lo que le ha pasado a un escritorio, en un sitio; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/historia-escritorio`)
- ⬜ Informe mensual para dirección; sin prueba propia con máquinas reales (unida en `g/ensayo-ideas`: `g/informe-mensual`)
- ⬜ Dejar llegar a una impresora o un servidor del centro por grupo
- ⬜ Copia sin datos personales, para pedir ayuda
- ⬜ Puertas abiertas: un código QR y un escritorio de diez minutos
- ⬜ Biblioteca de prácticas entre centros, como archivos de texto
- 🔒 Pupitre en un USB para PC viejos: hacen falta dos para probar
- 🔒 Llevarse la máquina a casa: en Linux se puede empezar; en Windows, mirar la licencia

## 5. Descartado o para mucho más adelante

- ❌ Cambiar el código de Moodle: habría que mantenerlo en cada versión. Se hace con un plugin y un tema
- ❌ Voz o videollamada propia: los centros ya tienen la suya
- ❌ Marcador permanente de la clase: anima a cinco y hunde a veinte
- ❌ Sincronizar en los dos sentidos la máquina de casa: dos discos cambiados no se mezclan
- ❌ Aula en 3D o realidad virtual
- ⬜ Vídeo más fluido (H.264 o WebRTC) y sonido comprimido: investigar, sin prometer
- ⬜ Reparto de tarjetas gráficas por trozos, copa entre centros, insignias y museo de sistemas
- ⬜ Abrir Pupitre en contenedores, en partes que fallan por separado ([cómo](docker.md)); probado con Docker de verdad en un solo servidor (unida en `g/ensayo-ideas`: `g/contenedores`)

## 6. Para la presentación

- ⬜ Prueba con más escritorios a la vez: hasta ahora, 8 y una sola vez
- ⬜ Congelar una versión que no se toque
- ⬜ Poder explicar cómo funciona por dentro
- ⬜ Completar los huecos del dosier y contar los dos proyectos anteriores
- 🔒 Una clase de verdad, y protección de datos con el centro

## 7. Falta probar de verdad

Programa SPICE y Escritorio remoto de Windows, USB físico, móvil real, el directorio y el correo de un centro, un NAS, un certificado propio y un asistente de IA real.

## 8. Decisiones pendientes

1. Qué se instala en el portal en uso.
2. Licencia del proyecto y contacto de seguridad.
3. VPN y dirección pública.
4. Proveedor y gasto de la IA.
5. Cuándo hay portátil para el segundo servidor.
