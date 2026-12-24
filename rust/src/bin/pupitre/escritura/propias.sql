-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS suspendidos(
  escritorio TEXT PRIMARY KEY, archivo TEXT NOT NULL, sello TEXT NOT NULL DEFAULT '',
  bytes INTEGER NOT NULL, desde REAL NOT NULL);
CREATE TABLE IF NOT EXISTS suspender_inactivos(escritorio TEXT PRIMARY KEY);
