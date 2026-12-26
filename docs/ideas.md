# Todas las ideas de Pupitre

Lista única, a 23 de diciembre de 2026. Junta lo pedido, lo hecho y lo que ha salido de las investigaciones. Las repetidas van una sola vez.

- ✅ **Hecho**: en el código, en `main` o en `siguiente`. Las ocho últimas piezas se han probado juntas, con máquinas de verdad, el 23 de diciembre.
- ⬜ **Pendiente**.
- 🔒 **Necesita algo**: permiso, equipo, dinero o una decisión.
- ❌ **Descartado**, con el motivo.

Nada de esas ocho piezas está todavía en el portal en uso.

## 1. Lo primero al volver

1. Decidir qué se instala en el portal en uso.
2. **Pasar el servidor a Rust, cuanto antes y por piezas.** [Plan](paso-a-rust.md). Mientras tanto, ninguna función nueva en Python.
3. Seguir con la base que falta (apartado 3) antes que con las ideas nuevas.

## 2. Lo que ya está escrito

- ✅ Prácticas con criterios que se comprueban solos y nota propuesta, que aprueba el docente
- ✅ Entregar la máquina entera, con recibo y copia para corregir
- ✅ Conexión con Moodle: entrar desde el curso y devolver la nota
- ✅ Asistente de IA que puede manejar el portal, con permisos por clave y aprobación de una persona
- ⬜ Prácticas de «arregla lo que está roto» preparadas por el asistente: estropea un escritorio suyo, el portal valida los criterios y el docente aprueba. Solo Linux. Está en la rama `g/laboratorio-ia`, sin unir
- ✅ Aula en vivo: ver pantallas, bloquear, enseñar una pantalla y mandar mensajes
- ✅ Despliegues, tareas, asistencia, redes de prácticas, reservas y horarios
- ⬜ Redes del centro: con nombre, aisladas o unidas a un puente o VLAN permitido, compartidas por persona, grupo o rol (hecho en Rust en `g/catalogo-redes`, sin unir)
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
- ⬜ Catalán e inglés, con idioma por cuenta. Se aprovechan los textos de VortexVDI
- ⬜ Nombre y logotipo del centro. Hecho en la rama `g/logo-centro`, sin unir
- ⬜ Pulir la interfaz actual, con su menú lateral y sus tarjetas. Decidido: no se cambia la estructura

**Escritorios**
- ⬜ Más memoria y procesadores por escritorio, según la cuota
- ✅ Iniciar, parar o eliminar varios escritorios marcados
- ⬜ Editar varios escritorios marcados. Está en la rama `g/varios-escritorios`, sin unir
- ⬜ Aviso dentro del escritorio antes de apagarlo (hecho en la rama `g/aviso-apagado`, sin unir ni probar con máquinas de verdad)
- ⬜ Apagado automático por tipo de cuenta, grupo y persona (hecho en la rama `g/apagado-personas`, sin unir; la prórroga con límites, en `g/prorroga-apagado`)
- ⬜ Traer un disco ya hecho, por ejemplo de VirtualBox (hecho en su rama `g/traer-disco`, sin unir)
- ⬜ Imágenes para elegir en cada escritorio
- ⬜ Arranque por red y orden de arranque
- ⬜ Ver la dirección IP también en la red con internet
- ⬜ Fijar la versión de máquina virtual al crear, para que Windows no vea equipo nuevo
- ⬜ Probar el equipo antes de guardar los cambios
- ⬜ Límite de procesadores repartidos en el servidor

**Abrir el escritorio**
- ⬜ Estado del Escritorio remoto a la vista antes de pulsar (hecho para todas las formas de abrir en la rama `g/visor-listo`, sin unir)
- ⬜ Enlace sin cuenta también con SPICE y Escritorio remoto
- ✅ Cifrar SPICE (en el portal en Rust, con HTTPS propio o con certificado)
- ⬜ Micrófono e impresión
- 🔒 Todo por los puertos web normales: hace falta administrar el servidor
- 🔒 VPN por persona: permiso, puerto en el router y administrar el servidor. Hay base en VortexVDI
- 🔒 Certificado público que se renueva solo: hace falta un dominio

**Plantillas y despliegues**
- ⬜ Cambiar equipo y visores de una plantilla
- ⬜ Elegir visores y medios al repartir, y cambiarlos después
- ⬜ Recuperar entero un despliegue borrado (hecho en su rama `g/recuperar-despliegue`, sin unir)
- ⬜ Árbol de lo que nace de cada plantilla y cuánto se libera al borrarla (hecho en la rama `g/arbol-plantillas`, sin unir)
- ⬜ Pasar a la versión nueva solo los escritorios atrasados (hecho en la rama `g/version-atrasados`, sin unir)
- ⬜ Enseñar cuántos se crearán, y quién no cabe, antes de empezar
- ⬜ Enseñar cuántos se crearán, y quién no cabe, antes de empezar. Hecho en la rama `g/reparto-previo`, sin unir
- ⬜ El docente decide si el alumnado puede restaurar, crear puntos o hacer enlaces (hecho en `g/permisos-alumnado`, sin unir)
- ⬜ Llevar una plantilla a otro Pupitre (hecho en su rama `g/plantilla-viajera`, probado entre dos portales con libvirt; sin unir)
- 🔒 Catálogo de plantillas para descargar: quién lo aloja y lo mantiene

**Discos y copias**
- ⬜ Comprobar, reparar y compactar discos, con repaso nocturno (hecho en la rama `g/cuidar-discos`; `g/taller-discos` añade soltar de la plantilla, hacerlo desde cada escritorio y cuidar el de las plantillas; sin unir)
- ⬜ Meter el segundo disco en los puntos de recuperación (hecho en la rama `g/disco-en-puntos`, sin unir)
- ⬜ Mandar a la papelera lo que nadie usa, con aviso: apagado de fábrica, con fecha, tope diario y sin borrar nada del todo (solo portal en Rust; hecho en la rama `g/limpieza-desuso`, sin unir)
- ⬜ Previsión: «a este ritmo se llena en 18 días» (hecha en la rama `g/prevision-disco`, sin unir)
- ⬜ Ensayo semanal: restaurar una copia y ver que arranca (empezado en `servidor`)
- ✅ Copias cifradas y que no arranquen en hora de clase (solo en el portal Rust)
- ⬜ Decir por escritorio cuándo fue su última copia buena (hecho en Rust en la rama `t/ultima-copia`, sin unir ni probar en el navegador)
- ⬜ Varios almacenes y mover discos entre ellos (hecho en `g/varios-almacenes`, sin unir)

**Reservas, uso y avisos**
- ⬜ Cambiar una reserva, reservar para un despliegue y avisar por correo si se anula (hecho en `g/cambiar-reserva`, sin unir)
- ⬜ Avisar a quien afecta quitar un recurso
- ⬜ Uso por periodos y gráficas de meses (hecho en `g/uso-periodos`, sin unir)
- ⬜ Lista de trabajos con progreso, cancelar y reintentar (en la rama `g/trabajos`, sin unir; falta probarlo con KVM)
- ⬜ Avisos que salen solos: «tu papelera se vacía mañana», «cuota casi llena» (hecho en Rust en la rama `g/avisos-solos`, sin unir)
- ⬜ Aviso cuando se crea una cuenta de administración (hecho en Rust en la rama `g/avisos-solos`, sin unir)

**Motor y servidor**
- ⬜ Colas separadas: forzar, iniciar y apagar, con «vas el 7.º» (en la rama `g/trabajos`, sin unir; falta probarlo con KVM)
- ⬜ Dar por perdida a tiempo una orden que no contesta (empezado en `servidor`)
- ⬜ Decir siempre por qué se paró un escritorio. Está en la rama `g/por-que-se-paro`, sin unir; falta prueba real
- ⬜ Borrar una cuenta en un solo paso, sin que pueda quedar a medias
- ⬜ Configurar la red interna, por si choca con la del centro
- ⬜ Pruebas automáticas al subir cambios, también de permisos y accesibilidad
- ⬜ Varios servidores a la vez: en la rama `g/segundo-nodo`, sin unir. Probada con dos servidores virtuales en un mismo PC, caídas incluidas; falta con dos equipos físicos ([diseño](nodos.md))
- 🔒 Mover máquinas encendidas: hace falta el portátil. Hay base en HyperGery
- 🔒 Encender y apagar servidores según el horario: después de lo anterior
- ⬜ Gráfica entera para un escritorio, con reserva (rama `g/grafica-reservada`, sin unir; falta prueba con una tarjeta de verdad). Solo las apartadas en `vfio-pci` al encender el servidor
- 🔒 Apagado ordenado con SAI: hace falta uno compatible

## 4. Ideas propias

### Para dar clase
- ⬜ **Taller de averías:** el alumno recibe una máquina rota y tiene que arreglarla
- ⬜ **Cuaderno que se escribe solo:** guarda capturas con hora y monta la memoria. Solo lo ve quien lo hace; captura al pulsar «Guardar prueba». Está en `g/cuaderno`, sin unir ni probar en clase
- ⬜ **Grabar una guía:** el docente hace la práctica una vez y salen los pasos
- ⬜ **Red viva:** mapa de máquinas donde se conecta, se corta y se ve el tráfico (en la rama `g/red-viva`, sin unir: mapa, cortar y conectar y resumen del tráfico; faltan varias redes por persona)
- ⬜ **Red paso a paso:** sale un paquete, se explica y se pulsa «Siguiente» (en la rama `g/red-paso-a-paso`, sin unir: detiene en el conmutador sin congelar máquinas, o graba y repasa; sin probar con máquinas reales)
- ⬜ **Sucesos en directo:** cable cortado, red lenta o un disco que muere (en la rama `g/sucesos-directo`, sin unir; el disco es uno aparte de 64 MB en memoria que da errores, así que no hace falta punto de recuperación)
- ⬜ **Grabar una guía:** el docente hace la práctica una vez y salen los pasos. Se graba desde la consola del navegador (no desde otros programas), se revisa y se publica en una práctica. Está en `g/grabar-guia`, probada con una máquina real (`pruebas/real_grabar_guia.py`), sin unir
- ⬜ **Empresa de guardia:** incidencias, un jefe con prisa y servicios que vigilar
- ⬜ **Empresa de guardia:** incidencias, un jefe con prisa y servicios que vigilar. Está hecha en la rama `g/empresa-guardia`, sin unir: falta probarla con máquinas de verdad (`pruebas/real_guardia.py`).
- ⬜ **El relevo:** heredas la máquina de un compañero y su documentación. Con alumnos, permiso del centro
- ⬜ **Retos y duelo en red cerrada:** atacar y defender sin salir del aula. En clase, permiso del centro. Los retos individuales están en la rama `g/retos`, sin unir; el duelo por equipos no está hecho
- ⬜ **¿Qué ha cambiado?** Archivos y programas distintos de la plantilla (hecho en la rama `g/que-ha-cambiado`, sin unir; solo Linux)
- ⬜ **Conductor y copiloto:** dos personas en un escritorio, por turnos (hecho en la rama `g/copiloto`, sin unir)
- ⬜ **Tinta encima:** dibujar sobre la pantalla que se enseña. Solo con el portal en Rust. Está en `g/tinta-encima`, sin unir ni probar en clase
- ⬜ **Nube de clase:** pedir máquinas con código (hecha en la rama `g/nube-clase`, sin unir)
- ⬜ **La factura:** cuánto habría costado y gastado cada máquina (hecha en la rama `g/factura`, sin unir)
- ⬜ **Hora punta:** visitas falsas para ver qué aguanta una web (hecha en Rust en la rama `g/hora-punta`, sin unir)
- ⬜ **Maleta forense:** investigar un incidente fabricado (hecha en la rama `g/maleta-forense`, sin unir)
- ⬜ **Captura para Wireshark** de una red de prácticas: hecha en la rama `g/captura-red` y probada con máquinas reales (`pruebas/real_captura_red.py`), sin unir. Quien usa su escritorio con un programa (RDP, SPICE o SSH) solo ve el aviso si mira el portal
- ⬜ **Práctica guiada de VLAN**
- ⬜ **Carrera en directo:** cuánta gente lleva cada punto, sin nombres. Con menos de 6 personas no se cuenta. Está en `g/carrera-directo`, sin unir ni probar en clase
- ⬜ **Laboratorio de timos:** abrir un correo falso sin peligro
- 🔒 **Repetición por hitos:** ver qué hizo y cuándo. Son datos de menores
- 🔒 **Fábrica en el navegador:** autómatas. Hace falta un docente del ciclo
- 🔒 **Puesto de oficio:** recepción, consulta o tienda. Hace falta quien sepa del oficio
- 🔒 **Mesa de aparatos:** placas y routers reales por turnos. Hay que comprarlos

### IA
Solo propone: decide siempre una persona.

- ⬜ Montar una práctica entera a partir de una frase
- ⬜ Que la IA la resuelva antes, vacía, bien hecha y con errores, para ver si los criterios valen
- ⬜ Máquina correctora que comprueba desde fuera, más difícil de engañar
- ⬜ Datos distintos para cada persona, para que no se pueda copiar (hecho en la rama `g/datos-distintos`, sin unir)
- ⬜ «Atascados en este paso»: a quién acercarse. Está en `g/atascados`, sin unir ni probar en clase
- ⬜ Tutor que da pistas, no la solución
- ⬜ Tres preguntas sobre su propia configuración, para defenderla en persona
- ⬜ Averías preparadas por IA
- ⬜ Explicar un fallo y proponer arreglo a quien administra
- ⬜ «Mañana no caben dos clases a las diez» (el cálculo, sin IA, está en `g/cabe-manana`, sin unir)
- ⬜ Escritorio aislado para un agente
- ⬜ Pedir las cosas escribiendo: «prepara la clase de mañana para 1.º A»
- 🔒 Elegir proveedor y gasto de la IA, y permiso del centro para datos de alumnos

### Moodle
- ✅ Reintentar solo el envío de la nota si Moodle no contesta: espera 30 s, se dobla hasta una hora y a los 12 intentos queda en fallo, con «Reintentar» (probado con un Moodle simulado; falta uno real)
- ⬜ Probar el plugin y Pupitre juntos
- ⬜ Previsión de disco al crear una tarea
- ⬜ Rúbricas y prórrogas de Moodle

### Más fácil de usar
- ✅ «Iniciar y abrir» en un solo clic (ampliado en `g/iniciar-y-abrir`: «No abrir solo» y aviso de por qué no se abre)
- ⬜ Calidad de imagen automática y aviso de si falla la red o el escritorio
- ⬜ Botón «¿por qué no me va?», que prueba la conexión (hecho en la rama `g/por-que-no-me-va`, sin unir)
- ⬜ Actualizar solo lo que cambia en la pantalla, sin cerrar menús (hecho: no repinta sin cambios ni mientras se pulsa o se elige)
- ✅ Buscador, filtros y pasar de pantalla con las flechas en el aula (ampliado en `g/aula-filtros`: estados, flechas al verlo en grande y mensaje solo a los filtrados)
- ⬜ Deshacer en vez de preguntar
- ⬜ No perder lo escrito en ningún formulario (hecho en la rama `g/no-perder-lo-escrito`, sin unir: queda en el navegador unas horas, sin contraseñas, claves, códigos ni archivos)
- ⬜ Lista de los últimos avisos y errores, con un número para pedir ayuda (hecho en `g/ultimos-avisos`, sin unir; el número, solo en la versión Rust)
- ⬜ Decir siempre por qué algo no se puede
- ⬜ Página propia para cada escritorio, para enlazarla
- ⬜ Progreso al preparar una clase: «18 de 30»
- ⬜ Enseñar u ocultar por persona y por escritorio, a media clase
- ⬜ Mover y estirar reservas con el ratón (hecho en `g/cambiar-reserva`, sin unir)
- ⬜ «Iniciar ahora» reservando el hueco
- ⬜ Buscar y mandar órdenes con el teclado (hecho en la rama `g/ordenes-teclado`, sin unir)
- ✅ Avisos del navegador: «Marta pide ayuda»
- ⬜ Vista de móvil para pasear por el aula
- ⬜ Recordar los filtros de cada persona

### Para el centro
- ⬜ **Máquina mínima** de 256 MB: medida, 256 MB bastan para servicios y red ([cifras](maquina-minima.md)). Está en su rama `g/maquina-minima`, sin unir
- ⬜ Almacén de paquetes en el servidor: 30 instalaciones sin hundir internet (hecho en la rama `g/almacen-paquetes`, sin unir)
- ⬜ Arranque de la clase por tandas y unos minutos antes (hecho en `g/arranque-tandas`, sin unir)
- ⬜ Suspender en vez de apagar, sin perder lo abierto (hecho en la rama `g/suspender`, sin unir. Medido con Xfce y 2 GB en virtualización anidada: guardar 6 a 25 s, 1,5 a 1,8 GiB en disco, volver 2 a 8 s)
- ⬜ Escritorios ya encendidos, para entrar al momento
- ⬜ «¿Cabe la clase de mañana?» (hecho en `g/cabe-manana`, sin unir)
- ⬜ Cierre de curso con un asistente. En la rama `g/cierre-curso`, sin unir
- ⬜ Ver a qué afecta un borrado antes de hacerlo (en la rama `g/efecto-borrado`, solo en el portal de Rust y sin unir: personas, grupos, plantillas, despliegues, medios, redes y prácticas)
- ⬜ Traer un centro entero desde otro portal, con ensayo previo. En la rama `g/mudanza-centro`, sin unir; probado con libvirt entre dos portales: se trae, y de otro Pupitre se saca con `pupitre centro sacar`; de otros productos falta quien lo saque (`docs/mudanza.md`)
- ⬜ Despliegues sin docente: ofrecerlos a quien lleva ahora el grupo
- ⬜ Todo lo que le ha pasado a un escritorio, en un sitio (hecho en la rama `g/historia-escritorio`, sin unir)
- ⬜ Informe mensual para dirección. En la rama `g/informe-mensual`, sin unir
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
- ⬜ Abrir Pupitre con `docker compose up -d`, en partes que fallan por separado ([cómo](docker.md)). Está en su rama `g/contenedores`, sin unir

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
