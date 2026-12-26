-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Vacías a propósito: dicen a «pupitre volver» qué entiende la versión que dejó la base (ver `volver.rs`).
CREATE TABLE IF NOT EXISTS entiende_almacenes(n INTEGER);
CREATE TABLE IF NOT EXISTS entiende_cifrado(n INTEGER);
-- Desde cuándo está cada persona en el mismo criterio de una práctica. Sale solo de lo que dicen las comprobaciones.
CREATE TABLE IF NOT EXISTS practica_avances(
  reparto TEXT NOT NULL, persona INTEGER NOT NULL, criterio TEXT NOT NULL, hechos TEXT NOT NULL,
  desde REAL NOT NULL, visto REAL NOT NULL, PRIMARY KEY(reparto,persona),
  FOREIGN KEY(reparto,persona) REFERENCES practica_alumnos(reparto,persona) ON DELETE CASCADE);
-- Errores propios del portal, para buscarlos por el número que ve quien los sufre.
CREATE TABLE IF NOT EXISTS averias(
  numero TEXT PRIMARY KEY, cuando REAL NOT NULL, persona INTEGER REFERENCES personas(id) ON DELETE CASCADE,
  metodo TEXT NOT NULL, camino TEXT NOT NULL, detalle TEXT NOT NULL);
-- Lo que un despliegue borrado perdería, mientras dura su papelera.
CREATE TABLE IF NOT EXISTS despliegues_borrados(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, dueno INTEGER REFERENCES personas(id) ON DELETE SET NULL, categoria TEXT NOT NULL,
  quien TEXT NOT NULL, cuando REAL NOT NULL, caduca REAL NOT NULL, datos TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sucesos(
  n INTEGER PRIMARY KEY, lote TEXT NOT NULL, escritorio TEXT NOT NULL, tipo TEXT NOT NULL, despliegue INTEGER NOT NULL,
  valor TEXT NOT NULL, clase TEXT NOT NULL, por INTEGER NOT NULL, creado REAL NOT NULL, empieza REAL NOT NULL, acaba REAL NOT NULL,
  fase TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', retardo INTEGER NOT NULL DEFAULT 0, perdida INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS sucesos_de ON sucesos(escritorio,fase);
-- Traer un centro de otro portal: de dónde salió cada cosa, la mudanza en curso y su informe.
CREATE TABLE IF NOT EXISTS mudanza_origen(
  origen TEXT NOT NULL, tipo TEXT NOT NULL, de TEXT NOT NULL, objeto TEXT NOT NULL,
  creado INTEGER NOT NULL, cuando REAL NOT NULL, PRIMARY KEY(origen,tipo,de));
CREATE TABLE IF NOT EXISTS mudanza_obra(
  id INTEGER PRIMARY KEY CHECK(id=1), estado TEXT NOT NULL, pedido TEXT NOT NULL, huella TEXT NOT NULL,
  hecho INTEGER NOT NULL, total INTEGER NOT NULL, actual TEXT NOT NULL, aviso TEXT NOT NULL, quien INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS mudanza_linea(n INTEGER PRIMARY KEY, datos TEXT NOT NULL);
-- Sin nombres de discos: la búsqueda de discos sueltos mira todas las tablas y los daría por usados.
CREATE TABLE IF NOT EXISTS cuidado_discos(
  escritorio TEXT NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE, cual INTEGER NOT NULL,
  generacion INTEGER NOT NULL, resultado TEXT NOT NULL DEFAULT '', nota TEXT NOT NULL DEFAULT '',
  comprobado REAL NOT NULL DEFAULT 0, compactado REAL NOT NULL DEFAULT 0, ganado INTEGER NOT NULL DEFAULT 0,
  pedido TEXT NOT NULL DEFAULT '', haciendo TEXT NOT NULL DEFAULT '', previsto INTEGER NOT NULL DEFAULT -1,
  suelto INTEGER NOT NULL DEFAULT 0, suelto_previsto INTEGER NOT NULL DEFAULT -1, PRIMARY KEY(escritorio,cual));
-- Lo mismo para las plantillas; «generacion» es su versión.
CREATE TABLE IF NOT EXISTS cuidado_plantillas(
  plantilla TEXT NOT NULL REFERENCES plantillas(id) ON DELETE CASCADE, cual INTEGER NOT NULL,
  generacion INTEGER NOT NULL, resultado TEXT NOT NULL DEFAULT '', nota TEXT NOT NULL DEFAULT '',
  comprobado REAL NOT NULL DEFAULT 0, compactado REAL NOT NULL DEFAULT 0, ganado INTEGER NOT NULL DEFAULT 0,
  pedido TEXT NOT NULL DEFAULT '', haciendo TEXT NOT NULL DEFAULT '', previsto INTEGER NOT NULL DEFAULT -1,
  suelto INTEGER NOT NULL DEFAULT 0, suelto_previsto INTEGER NOT NULL DEFAULT -1, PRIMARY KEY(plantilla,cual));
CREATE TABLE IF NOT EXISTS cuaderno(
  id TEXT PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, nombre TEXT NOT NULL, cuando REAL NOT NULL, orden INTEGER NOT NULL,
  nota TEXT NOT NULL DEFAULT '', bytes INTEGER NOT NULL, foto BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS cuaderno_de ON cuaderno(persona,escritorio,orden);
CREATE TABLE IF NOT EXISTS nube_archivos(
  id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  nombre TEXT NOT NULL, texto TEXT NOT NULL, creado REAL NOT NULL, tocado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS nube_maquinas(
  escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE,
  archivo INTEGER NOT NULL REFERENCES nube_archivos(id) ON DELETE CASCADE,
  bloque TEXT NOT NULL, numero INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS nube_ritmo(
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, cuando REAL NOT NULL);
CREATE TABLE IF NOT EXISTS laboratorio(
  practica TEXT PRIMARY KEY REFERENCES practicas(id) ON DELETE CASCADE, ficha TEXT NOT NULL,
  escritorio TEXT NOT NULL, copia TEXT NOT NULL DEFAULT '', clave TEXT NOT NULL DEFAULT '',
  validacion TEXT, aprobado REAL, tocado REAL, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS practica_huecos(
  practica TEXT PRIMARY KEY REFERENCES practicas(id) ON DELETE CASCADE, huecos TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS practica_reparto_huecos(
  reparto TEXT PRIMARY KEY REFERENCES practica_repartos(id) ON DELETE CASCADE, huecos TEXT NOT NULL, semilla TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS practica_valores(
  reparto TEXT NOT NULL REFERENCES practica_repartos(id) ON DELETE CASCADE, persona INTEGER NOT NULL, valores TEXT NOT NULL,
  PRIMARY KEY(reparto,persona));

-- Retos de seguridad. Ver `solo/retos.rs`.
CREATE TABLE IF NOT EXISTS reto_ajustes(clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS retos(
  id TEXT PRIMARY KEY, titulo TEXT NOT NULL, enunciado TEXT NOT NULL, tipo TEXT NOT NULL, puntos INTEGER NOT NULL,
  pistas TEXT NOT NULL, preparar TEXT NOT NULL, solucion TEXT NOT NULL, plantilla TEXT, practica TEXT,
  autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL);
-- Un reto abierto en un despliegue. «foto» es el reto tal como estaba al abrirlo.
CREATE TABLE IF NOT EXISTS reto_aperturas(
  id TEXT PRIMARY KEY, reto TEXT NOT NULL, foto TEXT NOT NULL, despliegue TEXT NOT NULL,
  autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, marcador INTEGER NOT NULL DEFAULT 0,
  publicado TEXT NOT NULL DEFAULT '[]', abierta INTEGER NOT NULL, creado REAL NOT NULL, cerrado REAL);
CREATE TABLE IF NOT EXISTS reto_maquinas(
  apertura TEXT NOT NULL REFERENCES reto_aperturas(id) ON DELETE CASCADE, escritorio TEXT NOT NULL,
  PRIMARY KEY(apertura,escritorio));
CREATE TABLE IF NOT EXISTS reto_redes(
  apertura TEXT NOT NULL REFERENCES reto_aperturas(id) ON DELETE CASCADE, red INTEGER NOT NULL, PRIMARY KEY(apertura,red));
CREATE TABLE IF NOT EXISTS reto_jugadores(
  apertura TEXT NOT NULL REFERENCES reto_aperturas(id) ON DELETE CASCADE,
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, escritorio TEXT NOT NULL,
  normas REAL, apodo TEXT, desde REAL NOT NULL DEFAULT 0, intentos INTEGER NOT NULL DEFAULT 0,
  total INTEGER NOT NULL DEFAULT 0, acertado REAL, pistas INTEGER NOT NULL DEFAULT 0,
  colocado REAL, generacion INTEGER NOT NULL DEFAULT 0, probado REAL NOT NULL DEFAULT 0, aviso TEXT NOT NULL DEFAULT '',
  PRIMARY KEY(apertura,persona));
-- Quién ha enviado el código de otra persona. Es un dato para quien da clase, no una acusación.
CREATE TABLE IF NOT EXISTS reto_ajenos(
  apertura TEXT NOT NULL REFERENCES reto_aperturas(id) ON DELETE CASCADE,
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, de INTEGER NOT NULL, cuando REAL NOT NULL);

-- Con un reto abierto, la red de sus máquinas no se cambia, venga de donde venga el cambio.
CREATE TRIGGER IF NOT EXISTS retos_red_escritorio BEFORE UPDATE OF red, dueno ON escritorios
WHEN (NEW.red IS NOT OLD.red OR NEW.dueno IS NOT OLD.dueno) AND EXISTS(SELECT 1 FROM reto_maquinas m JOIN reto_aperturas a ON a.id=m.apertura
  WHERE a.abierta AND m.escritorio=OLD.id)
BEGIN SELECT RAISE(ABORT,'reto: Ese escritorio está en un reto abierto: su red y su dueño no se cambian hasta que se pare.'); END;
CREATE TRIGGER IF NOT EXISTS retos_tarjeta_nueva BEFORE INSERT ON tarjetas
WHEN EXISTS(SELECT 1 FROM reto_maquinas m JOIN reto_aperturas a ON a.id=m.apertura WHERE a.abierta AND m.escritorio=NEW.escritorio)
  OR EXISTS(SELECT 1 FROM reto_redes r JOIN reto_aperturas a ON a.id=r.apertura WHERE a.abierta AND r.red=NEW.red)
BEGIN SELECT RAISE(ABORT,'reto: Hay un reto abierto en esa máquina o en esa red: no se puede conectar nada hasta que se pare.'); END;
CREATE TRIGGER IF NOT EXISTS retos_tarjeta_cambia BEFORE UPDATE ON tarjetas
WHEN EXISTS(SELECT 1 FROM reto_maquinas m JOIN reto_aperturas a ON a.id=m.apertura WHERE a.abierta AND m.escritorio IN(OLD.escritorio,NEW.escritorio))
  OR EXISTS(SELECT 1 FROM reto_redes r JOIN reto_aperturas a ON a.id=r.apertura WHERE a.abierta AND r.red IN(OLD.red,NEW.red))
BEGIN SELECT RAISE(ABORT,'reto: Hay un reto abierto en esa máquina o en esa red: no se puede cambiar hasta que se pare.'); END;
-- Quitar las tarjetas de una máquina que se está eliminando sí: no abre ninguna salida.
CREATE TRIGGER IF NOT EXISTS retos_tarjeta_fuera BEFORE DELETE ON tarjetas
WHEN (EXISTS(SELECT 1 FROM reto_maquinas m JOIN reto_aperturas a ON a.id=m.apertura WHERE a.abierta AND m.escritorio=OLD.escritorio)
    OR EXISTS(SELECT 1 FROM reto_redes r JOIN reto_aperturas a ON a.id=r.apertura WHERE a.abierta AND r.red=OLD.red))
  AND EXISTS(SELECT 1 FROM escritorios e WHERE e.id=OLD.escritorio AND e.estado NOT IN('borrando','desechando','papelera'))
BEGIN SELECT RAISE(ABORT,'reto: Hay un reto abierto en esa máquina o en esa red: no se puede desconectar hasta que se pare.'); END;
CREATE TRIGGER IF NOT EXISTS retos_red_cambia BEFORE UPDATE ON redes
WHEN EXISTS(SELECT 1 FROM reto_redes r JOIN reto_aperturas a ON a.id=r.apertura WHERE a.abierta AND r.red=OLD.id)
BEGIN SELECT RAISE(ABORT,'reto: Esa red está en un reto abierto: no se cambia hasta que se pare.'); END;
CREATE TRIGGER IF NOT EXISTS retos_red_fuera BEFORE DELETE ON redes
WHEN EXISTS(SELECT 1 FROM reto_redes r JOIN reto_aperturas a ON a.id=r.apertura WHERE a.abierta AND r.red=OLD.id)
BEGIN SELECT RAISE(ABORT,'reto: Esa red está en un reto abierto: no se elimina hasta que se pare.'); END;
-- Guiones y turnos de la guardia.
CREATE TABLE IF NOT EXISTS guardia_guiones(
  id TEXT PRIMARY KEY, autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, ficha TEXT NOT NULL, creado REAL NOT NULL, cambiado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS guardia_turnos(
  id TEXT PRIMARY KEY, ficha TEXT NOT NULL, despliegue TEXT NOT NULL, pieza TEXT NOT NULL, autor INTEGER REFERENCES personas(id) ON DELETE SET NULL,
  creado REAL NOT NULL, minutos INTEGER NOT NULL, estado TEXT NOT NULL, corrido REAL NOT NULL, ultimo REAL NOT NULL, adelantos TEXT NOT NULL, limpiar INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS guardia_puestos(
  turno TEXT NOT NULL REFERENCES guardia_turnos(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, datos TEXT NOT NULL, mirado REAL NOT NULL, PRIMARY KEY(turno, persona));
CREATE TABLE IF NOT EXISTS maletas(
  reparto TEXT PRIMARY KEY REFERENCES practica_repartos(id) ON DELETE CASCADE, caso TEXT NOT NULL, dia REAL NOT NULL,
  solucion INTEGER NOT NULL DEFAULT 0, pista TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS maleta_alumnos(
  reparto TEXT NOT NULL REFERENCES maletas(reparto) ON DELETE CASCADE,
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  semilla TEXT NOT NULL, escritorio TEXT NOT NULL DEFAULT '', generacion INTEGER NOT NULL DEFAULT 0,
  estado TEXT NOT NULL DEFAULT 'pendiente', aviso TEXT NOT NULL DEFAULT '', montajes INTEGER NOT NULL DEFAULT 0,
  reintento REAL NOT NULL DEFAULT 0, respuestas TEXT NOT NULL DEFAULT '{}', sellos TEXT NOT NULL DEFAULT '[]',
  aviso_sello TEXT NOT NULL DEFAULT '', conclusiones TEXT NOT NULL DEFAULT '', pista TEXT NOT NULL DEFAULT '',
  empezada REAL, terminada REAL, PRIMARY KEY(reparto,persona));
CREATE TABLE IF NOT EXISTS foto_plantilla(
  plantilla TEXT NOT NULL REFERENCES plantillas(id) ON DELETE CASCADE, version INTEGER NOT NULL,
  cuando REAL NOT NULL, persona INTEGER NOT NULL, datos BLOB NOT NULL, PRIMARY KEY(plantilla,version));
CREATE TABLE IF NOT EXISTS pruebas_carga(
  id INTEGER PRIMARY KEY, escritorio TEXT NOT NULL, dueno INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  cuando REAL NOT NULL, datos TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS pruebas_carga_de ON pruebas_carga(escritorio,id);
-- Lo que se borra se sobrescribe: una captura tapada o eliminada no se queda en los huecos de la base ni en sus copias.
PRAGMA secure_delete=ON;
CREATE TABLE IF NOT EXISTS guias(
  id TEXT PRIMARY KEY, autor INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, titulo TEXT NOT NULL,
  plantilla TEXT, practica TEXT REFERENCES practicas(id) ON DELETE SET NULL, publicada REAL, creado REAL NOT NULL, cambiado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS guia_pasos(
  id TEXT PRIMARY KEY, guia TEXT NOT NULL REFERENCES guias(id) ON DELETE CASCADE, orden INTEGER NOT NULL, texto TEXT NOT NULL,
  ancho INTEGER NOT NULL, alto INTEGER NOT NULL, version INTEGER NOT NULL, bytes INTEGER NOT NULL, foto BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS guia_publicada(
  practica TEXT NOT NULL REFERENCES practicas(id) ON DELETE CASCADE, orden INTEGER NOT NULL, texto TEXT NOT NULL,
  ancho INTEGER NOT NULL, alto INTEGER NOT NULL, bytes INTEGER NOT NULL, foto BLOB NOT NULL, PRIMARY KEY(practica,orden));
CREATE INDEX IF NOT EXISTS guia_pasos_de ON guia_pasos(guia,orden);
-- Reglas de apagado por tipo de cuenta, grupo y persona. Sin dato, manda la regla más general; 0 es sin límite.
CREATE TABLE IF NOT EXISTS apagado_reglas(
  categoria TEXT NOT NULL, ambito TEXT NOT NULL CHECK(ambito IN('rol','grupo','persona')), clave TEXT NOT NULL,
  tras INTEGER, inactivo INTEGER,
  -- Minutos que puede prorrogar quien lo usa (0, no se puede) y cuántas veces cada vez que se enciende.
  prorroga INTEGER, veces INTEGER, PRIMARY KEY(categoria,ambito,clave));
-- Cuántas prórrogas lleva un escritorio desde que se encendió.
CREATE TABLE IF NOT EXISTS apagado_prorrogadas(escritorio TEXT PRIMARY KEY, encendido REAL, veces INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS apagado_prorrogadas_fuera AFTER DELETE ON escritorios BEGIN
  DELETE FROM apagado_prorrogadas WHERE escritorio=OLD.id; END;
-- Cuándo cambió una regla: lo que ya estaba en marcha tiene un margen desde entonces.
CREATE TABLE IF NOT EXISTS apagado_cambio(n INTEGER PRIMARY KEY CHECK(n=1), cuando REAL NOT NULL);
CREATE TRIGGER IF NOT EXISTS apagado_reglas_persona AFTER DELETE ON personas BEGIN
  DELETE FROM apagado_reglas WHERE ambito='persona' AND clave=CAST(OLD.id AS TEXT); END;
CREATE TRIGGER IF NOT EXISTS apagado_reglas_mudanza AFTER UPDATE OF categoria ON personas WHEN OLD.categoria<>NEW.categoria BEGIN
  DELETE FROM apagado_reglas WHERE ambito='persona' AND clave=CAST(OLD.id AS TEXT); END;
CREATE TRIGGER IF NOT EXISTS apagado_reglas_renombra AFTER UPDATE OF nombre ON grupos BEGIN
  UPDATE OR REPLACE apagado_reglas SET clave=NEW.nombre WHERE ambito='grupo' AND categoria=OLD.categoria AND clave=OLD.nombre; END;
CREATE TRIGGER IF NOT EXISTS apagado_reglas_sin_grupo AFTER DELETE ON grupos BEGIN
  DELETE FROM apagado_reglas WHERE ambito='grupo' AND categoria=OLD.categoria AND clave=OLD.nombre; END;
CREATE TRIGGER IF NOT EXISTS apagado_reglas_sin_categoria AFTER DELETE ON categorias BEGIN
  DELETE FROM apagado_reglas WHERE categoria=OLD.id; END;
-- Tablas que solo tiene Rust. El esquema de Python no cambia.
CREATE TABLE IF NOT EXISTS historia(n INTEGER PRIMARY KEY, escritorio TEXT NOT NULL, cuando REAL NOT NULL, tipo TEXT NOT NULL,
    texto TEXT NOT NULL DEFAULT '', quien INTEGER, de INTEGER, a INTEGER);
CREATE INDEX IF NOT EXISTS historia_de ON historia(escritorio,n);
CREATE TABLE IF NOT EXISTS historia_desde(cuando REAL NOT NULL);
-- El segundo disco de un punto de recuperación. Al borrar el punto, por donde sea, su disco pasa a la cola.
CREATE TABLE IF NOT EXISTS puntos_disco2(punto TEXT PRIMARY KEY, volumen TEXT NOT NULL, gb INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS puntos_disco2_suelta AFTER DELETE ON puntos BEGIN
  INSERT OR IGNORE INTO sobrantes SELECT volumen FROM puntos_disco2 WHERE punto=old.id AND volumen<>'';
  DELETE FROM puntos_disco2 WHERE punto=old.id;
END;
-- Sin fila, lo de siempre: el alumnado guarda puntos y no crea enlaces a lo que le reparte su docente.
CREATE TABLE IF NOT EXISTS despliegue_permisos(
  despliegue TEXT PRIMARY KEY REFERENCES despliegues(id) ON DELETE CASCADE,
  puntos INTEGER NOT NULL DEFAULT 1, enlaces INTEGER NOT NULL DEFAULT 0);
-- Arranque por tandas: quién lo pide (un horario o una reserva), cada arranque y lo que le queda.
CREATE TABLE IF NOT EXISTS arranques(origen TEXT NOT NULL, de INTEGER NOT NULL, minutos INTEGER NOT NULL, PRIMARY KEY(origen,de));
CREATE TABLE IF NOT EXISTS tandas(
  id INTEGER PRIMARY KEY AUTOINCREMENT, origen TEXT NOT NULL, de INTEGER NOT NULL, hora REAL NOT NULL, creado REAL NOT NULL,
  parada INTEGER NOT NULL DEFAULT 0, cerrada INTEGER NOT NULL DEFAULT 0, UNIQUE(origen,de,hora));
-- Lo pedido se va con su horario o su reserva: los números se vuelven a usar.
CREATE TRIGGER IF NOT EXISTS arranques_sin_horario AFTER DELETE ON horarios BEGIN DELETE FROM arranques WHERE origen='horario' AND de=old.id; END;
CREATE TRIGGER IF NOT EXISTS arranques_sin_reserva AFTER DELETE ON reservas BEGIN DELETE FROM arranques WHERE origen='reserva' AND de=old.id; END;
-- hecho: 0 espera su turno, 1 en marcha, 2 no se inicia.
CREATE TABLE IF NOT EXISTS tanda_puestos(
  tanda INTEGER NOT NULL REFERENCES tandas(id) ON DELETE CASCADE, escritorio TEXT NOT NULL,
  hecho INTEGER NOT NULL DEFAULT 0, motivo TEXT NOT NULL DEFAULT '', PRIMARY KEY(tanda,escritorio));
CREATE TABLE IF NOT EXISTS suspendidos(
  escritorio TEXT PRIMARY KEY, archivo TEXT NOT NULL, sello TEXT NOT NULL DEFAULT '',
  bytes INTEGER NOT NULL, desde REAL NOT NULL);
CREATE TABLE IF NOT EXISTS suspender_inactivos(escritorio TEXT PRIMARY KEY);
-- La memoria guardada de uno de otro servidor está allí, y allí se borra. Como los puntos (ver arriba).
CREATE TRIGGER IF NOT EXISTS nodo_memoria_suelta AFTER DELETE ON suspendidos
WHEN old.escritorio IN (SELECT escritorio FROM nodo_escritorios) BEGIN
  INSERT OR IGNORE INTO nodo_borrar SELECT nodo,old.archivo FROM nodo_escritorios WHERE escritorio=old.escritorio;
  DELETE FROM sobrantes WHERE volumen=old.archivo;
END;
-- Tablas que solo tiene el servidor en Rust: no entran en el esquema común con Python.
CREATE TABLE IF NOT EXISTS almacen_paquetes(
  id INTEGER PRIMARY KEY CHECK(id=1), activo INTEGER NOT NULL, tope INTEGER NOT NULL, sitios TEXT NOT NULL);
-- En qué despliegues deja el docente invitar a un copiloto.
CREATE TABLE IF NOT EXISTS copiloto_despliegues(despliegue TEXT PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS copiloto_despliegues_sin AFTER DELETE ON despliegues BEGIN DELETE FROM copiloto_despliegues WHERE despliegue=old.id; END;
-- Correos sobre reservas por salir. Se apuntan con el cambio y se mandan después.
CREATE TABLE IF NOT EXISTS correos_reservas(id INTEGER PRIMARY KEY AUTOINCREMENT, persona INTEGER NOT NULL, cuando REAL NOT NULL, texto TEXT NOT NULL);
-- Y los de «algo que tenías ya no está». Ver `solo/quitado.rs`.
CREATE TABLE IF NOT EXISTS correos_quitado(id INTEGER PRIMARY KEY AUTOINCREMENT, persona INTEGER NOT NULL, cuando REAL NOT NULL, texto TEXT NOT NULL);
-- Redes del centro: su fila de «redes» (sin dueño ni grupo) y lo que la distingue. Con «puente» vacío es aislada.
CREATE TABLE IF NOT EXISTS redes_centro(
  red INTEGER PRIMARY KEY, detalle TEXT NOT NULL DEFAULT '', puente TEXT NOT NULL DEFAULT '', vlan INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS puentes_permitidos(puente TEXT NOT NULL, vlan INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(puente,vlan));
CREATE TABLE IF NOT EXISTS plantilla_redes(plantilla TEXT PRIMARY KEY, red INTEGER NOT NULL);
-- Qué escritorio tiene cada gráfica cedida. Se contrasta con su estado y con libvirt antes de darla por ocupada.
-- «reserva»: se inició con reserva y se para al acabarla.
CREATE TABLE IF NOT EXISTS graficas_puestas(
  direccion TEXT PRIMARY KEY, escritorio TEXT NOT NULL UNIQUE, reserva INTEGER NOT NULL DEFAULT 0);
-- Varios servidores. Ver `solo/nodos.rs`.
CREATE TABLE IF NOT EXISTS nodos(
  id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL UNIQUE, direccion TEXT NOT NULL,
  identidad TEXT NOT NULL DEFAULT '', clave TEXT NOT NULL DEFAULT '', mantenimiento INTEGER NOT NULL DEFAULT 0,
  ram INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS nodo_escritorios(
  escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE, nodo INTEGER NOT NULL REFERENCES nodos(id),
  uuid TEXT NOT NULL, volumen TEXT NOT NULL, encender INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS nodo_plantillas(
  nodo INTEGER NOT NULL REFERENCES nodos(id) ON DELETE CASCADE, volumen TEXT NOT NULL, PRIMARY KEY(nodo,volumen));
CREATE TABLE IF NOT EXISTS nodo_borrar(
  nodo INTEGER NOT NULL REFERENCES nodos(id) ON DELETE CASCADE, volumen TEXT NOT NULL, PRIMARY KEY(nodo,volumen));
-- Lo que se ha pedido guardar o recuperar en otro servidor y su hilo aún no ha terminado.
CREATE TABLE IF NOT EXISTS nodo_trabajos(
  escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE, punto TEXT NOT NULL, volver INTEGER NOT NULL,
  nombre TEXT NOT NULL DEFAULT '', quien INTEGER, tipo TEXT NOT NULL DEFAULT '');
-- Fin de varios servidores.
-- El disco de un punto de otro servidor se borra allí, no en este. Quien borre el punto no tiene que acordarse.
CREATE TRIGGER IF NOT EXISTS nodo_puntos_suelta AFTER DELETE ON puntos
WHEN old.escritorio IN (SELECT escritorio FROM nodo_escritorios) BEGIN
  INSERT OR IGNORE INTO nodo_borrar SELECT nodo,old.volumen FROM nodo_escritorios WHERE escritorio=old.escritorio;
  DELETE FROM sobrantes WHERE volumen=old.volumen;
END;
-- Limpieza de lo que nadie usa. Apagada hasta que administración la active.
CREATE TABLE IF NOT EXISTS desuso(n INTEGER PRIMARY KEY CHECK(n=1), activo INTEGER NOT NULL, dias INTEGER NOT NULL, aviso INTEGER NOT NULL,
  tope INTEGER NOT NULL, reloj REAL NOT NULL, desde REAL NOT NULL, pasada REAL NOT NULL);
INSERT OR IGNORE INTO desuso VALUES(1,0,180,14,5,CAST(strftime('%s','now') AS REAL),CAST(strftime('%s','now') AS REAL),0);
CREATE TABLE IF NOT EXISTS desuso_usos(escritorio TEXT PRIMARY KEY, cuando REAL NOT NULL);
CREATE TABLE IF NOT EXISTS desuso_avisos(escritorio TEXT PRIMARY KEY, avisado REAL NOT NULL, fecha REAL NOT NULL, correo INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS desuso_protegidos(escritorio TEXT PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS desuso_fuera AFTER DELETE ON escritorios BEGIN
  DELETE FROM desuso_usos WHERE escritorio=OLD.id;
  DELETE FROM desuso_avisos WHERE escritorio=OLD.id;
  DELETE FROM desuso_protegidos WHERE escritorio=OLD.id; END;
CREATE TABLE IF NOT EXISTS timos_sesiones(
  id TEXT PRIMARY KEY,
  titulo TEXT NOT NULL,
  escenario TEXT NOT NULL,
  creada_por INTEGER REFERENCES personas(id) ON DELETE SET NULL,
  categoria TEXT NOT NULL DEFAULT '',
  anonimo INTEGER NOT NULL DEFAULT 0,
  solucion INTEGER NOT NULL DEFAULT 0,
  nota TEXT NOT NULL DEFAULT '',
  creada REAL NOT NULL);
CREATE TABLE IF NOT EXISTS timos_alumnos(
  sesion TEXT NOT NULL REFERENCES timos_sesiones(id) ON DELETE CASCADE,
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  asignada REAL NOT NULL,
  PRIMARY KEY(sesion,persona));
CREATE TABLE IF NOT EXISTS timos_respuestas(
  sesion TEXT NOT NULL REFERENCES timos_sesiones(id) ON DELETE CASCADE,
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  correo TEXT NOT NULL,
  veredicto TEXT NOT NULL DEFAULT '',
  senales TEXT NOT NULL DEFAULT '[]',
  explicacion TEXT NOT NULL DEFAULT '',
  pista INTEGER NOT NULL DEFAULT 0,
  cuando REAL NOT NULL,
  PRIMARY KEY(sesion,persona,correo));
