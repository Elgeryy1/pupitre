-- La primera versión que se instaló. No se cambia: comprueba que se puede actualizar desde ella.
CREATE TABLE IF NOT EXISTS personas(
  id INTEGER PRIMARY KEY, usuario TEXT UNIQUE NOT NULL COLLATE NOCASE, nombre TEXT NOT NULL,
  grupo TEXT NOT NULL DEFAULT '', rol TEXT NOT NULL CHECK(rol IN('admin','alumno')),
  clave TEXT NOT NULL, cambiar INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sesiones(
  huella TEXT PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, caduca REAL NOT NULL);
CREATE TABLE IF NOT EXISTS plantillas(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', volumen TEXT NOT NULL,
  estado TEXT NOT NULL, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS escritorios(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, dueno INTEGER NOT NULL REFERENCES personas(id),
  plantilla TEXT NOT NULL REFERENCES plantillas(id), uuid TEXT UNIQUE NOT NULL, volumen TEXT NOT NULL,
  ram INTEGER NOT NULL, cpu INTEGER NOT NULL, red TEXT NOT NULL CHECK(red IN('internet','aislada')),
  estado TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', generacion INTEGER NOT NULL DEFAULT 1, creado REAL NOT NULL, visto REAL);
CREATE TABLE IF NOT EXISTS sobrantes(volumen TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS registro(id INTEGER PRIMARY KEY, cuando REAL NOT NULL, quien TEXT NOT NULL, que TEXT NOT NULL);
INSERT INTO personas VALUES(1,'ana','Ana','G','alumno','x',0,1);
INSERT INTO plantillas VALUES('p','P','','base-p.qcow2','lista',1);
INSERT INTO escritorios VALUES('e1','E',1,'p','u','vdi-e1-g1.qcow2',1024,1,'internet','apagado','',1,7.0,NULL);
