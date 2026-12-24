-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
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
