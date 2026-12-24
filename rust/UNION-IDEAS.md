# Relevo: unir las ideas (24-12-2026)

Gerard ha dado el sí a unirlas en `g/union-ideas`. **Todavía no se ha unido ninguna.** Esta rama es `g/union-t-rust` (1d67f6d) y estas notas.

## Cómo seguir
1. `git fetch origin && git switch g/union-ideas`.
2. Decir en el issue #1 que se empieza (aún no está dicho).
3. Unir primero `origin/t/rust-spice-tls` (3ba5db2) si Thiago no ha subido algo más nuevo: lleva su integración, que ya dio por lista (repaso, taller y SPICE cifrado).
4. Unir las ramas de abajo de una en una con `git merge`. En cada paso: compilar, fmt, clippy, la prueba de esa idea y las de lo que choque. Subir cada unión.
5. Al final: batería entera, arreglos apuntados abajo y prueba de todo junto con máquinas reales.

No tocar `main`, `siguiente` ni `t/*`. Sin `push --force`. Sin subagentes hasta que Gerard lo diga.

## Orden
Pequeñas: varios-escritorios, por-que-se-paro, carrera-directo, factura, arbol-plantillas, aviso-apagado, prevision-disco, logo-centro, reparto-previo, tinta-encima, cuaderno, avisos-solos.
Medianas: nube-clase, trabajos, laboratorio-ia, datos-distintos, retos, empresa-guardia, maleta-forense, que-ha-cambiado, hora-punta, grabar-guia.
Con orden obligado: red-viva → red-paso-a-paso → captura-red; traer-disco → plantilla-viajera → mudanza-centro → cuidar-discos; contenedores → segundo-nodo (a segundo-nodo le faltan los últimos 10 commits de contenedores).

Fallos que ya estaban en la base, a ratos y con carga: `equipos_y_medios`, `versiones_y_espacio`, `servidor_nuevo`, `servidor_nuevo_con_libvirt`.

## Qué tener en cuenta en cada una
- empresa-guardia: quitar lo que añade al autorizador de escritura/mod.rs y pasar sus tablas a propias.sql.
- trabajos: su `Escritor::poner` (PONIENDO) también puede pasar a propias.sql, si no rompe la paridad.
- maleta-forense: tras enseñar la solución no se vuelve a responder aunque se oculte (solucion 0 nunca, 1 a la vista, 2 enseñada y oculta). `sh_entrada` sobra: ya está la entrada estándar de la base (1d67f6d).
- Agentes de mentira que leen `arg`: laboratorio_solo, retos_solo, guardia_solo, maleta_solo, cambiado_solo → aceptar `input-data` (ejemplo en practicas_solo.py).
- traer-disco: usar ae08999. plantilla-viajera copia de ahí.
- captura-red se apoya en red-viva 3315e61.
- propias.sql, puesta_solo.py, migrar.py, referencia_api.json, solo/mod.rs chocan siempre: juntar.
- docs/ideas.md: ✅ solo al estar unido. Varias quedaron marcadas antes de tiempo.
- Mirar intermitentes: examen_rutas (intentos 1/0) y servidor_nuevo_con_libvirt.
- Prueba de carga del portal: cientos de alumnos a la vez (un solo turno para el estado).
- Después: segundo nodo (portátil), solo un nodo con web.
- cuidar-discos (65587e7): revisado, sin fallos vistos. Probar de verdad: compactar, reparar y arrancar después.
- datos-distintos (2cd724e): al borrar una cuenta queda su fila en practica_valores; limpiarla al unir.
- hora-punta (b9dd3e6): revisado, sin fallos vistos. Falta KVM real; la prueba de cuarta parte del tope es por prueba (2 a la vez = 400/s).
- captura-red (a09b0ba): revisado, sin fallos vistos. Al juntarla con red-viva, `grabar` junto a cada `apuntar`.
- plantilla-viajera (23b7c30): revisado. Al unir con traer-disco: un solo disco.rs y un solo ejecutor de qemu-img; FUERA de copias/hacer.rs queda en 11.
- segundo-nodo sale de contenedores; red-paso-a-paso sale de red-viva: unir después de ellas.
- La consola reintenta el sonido cada 3 s con el escritorio parado (409). Ya pasaba; mejor esperar a que vuelva la pantalla.
- mudanza-centro (0538500): revisado. Al unir: lector qcow2 común con traer-disco/plantilla-viajera; comprobar que una caída a media copia no deja el disco en la cola para siempre. Las categorías nuevas solo por administración.
- red-paso-a-paso (514d4f5): revisado. captura-red debe engancharse en `entregar` (lo que sale de verdad). paso.rs/explica.rs nuevos; choca en conmutador/red.rs y main.rs.
- grabar-guia: revisado. Usa propias.sql como cuaderno; el indicador va en la barra de arriba (tinta-encima usa la flotante).
- contenedores: revisado; 60/60 con plantilla real antes de añadir las pantallas. Falta: repetir el guion entero, IP real de un cliente de fuera, límites de procesador y disco. Al unir, los programas nuevos que use una idea (qemu-img: traer-disco, plantilla-viajera, cuidar-discos) tienen que ir en la imagen del portal. Sin AppArmor por máquina: decirlo en la documentación de seguridad.
- segundo-nodo: revisado (corregida la escritura de NN.conocida). Antes de la prueba con dos equipos: unir lo último de contenedores; impedir dar de alta como nodo el propio principal; `recibir` borra un disco con el mismo nombre que no use nadie: peligroso si ese equipo ya tiene otro Pupitre con prefijo vdi. Decidir si la clave SSH de datos/nodos va en las copias. Las redes de prácticas solo en el principal: es lo siguiente que falta. ¿Permiso de escritura del almacén para el usuario del nodo?
- Rutas nuevas de otras ideas (guías, retos, cuidar-discos, captura, puntos…) tienen que rechazar o soportar escritorios de un nodo secundario.
- hora-punta: depende de que las webs (o SSH) estén activadas y tengan puerto en el servicio, porque solo entonces el escritorio lleva la tarjeta por la que se entra. Mejor al unir: que esa tarjeta se ponga también si Hora punta está permitida, sin abrir nada fuera.
- hora-punta: el resumen dice «aguanta bien» con el procesador al 100 % y sin contestar más de unas 25 por segundo desde la mitad (solo mira que tarden < 2 s). Que diga también que el escritorio ya iba al tope. Botón «Empezar» pegado al campo de arriba a 390 px.

### Pruebas reales (24-12)
Sin fallos en una máquina: laboratorio-ia, que-ha-cambiado, red-viva, retos, datos-distintos, empresa-guardia, traer-disco, aviso-apagado, trabajos (6 a la vez), captura-red, maleta-forense, red-paso-a-paso, grabar-guia, cuidar-discos, hora-punta.
Falta: plantilla-viajera (2 instancias y claves), mudanza-centro, segundo-nodo (PC + portátil), contenedores (repetir con las pantallas) y todo junto.
