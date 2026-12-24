-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Lo que un despliegue borrado perdería, mientras dura su papelera.
CREATE TABLE IF NOT EXISTS despliegues_borrados(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, dueno INTEGER REFERENCES personas(id) ON DELETE SET NULL, categoria TEXT NOT NULL,
  quien TEXT NOT NULL, cuando REAL NOT NULL, caduca REAL NOT NULL, datos TEXT NOT NULL);
