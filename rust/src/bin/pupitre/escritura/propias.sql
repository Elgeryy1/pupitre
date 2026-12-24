-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.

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
