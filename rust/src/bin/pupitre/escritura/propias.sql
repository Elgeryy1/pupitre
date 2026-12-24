-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS cuaderno(
  id TEXT PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, nombre TEXT NOT NULL, cuando REAL NOT NULL, orden INTEGER NOT NULL,
  nota TEXT NOT NULL DEFAULT '', bytes INTEGER NOT NULL, foto BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS cuaderno_de ON cuaderno(persona,escritorio,orden);
