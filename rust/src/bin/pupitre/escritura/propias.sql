-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS foto_plantilla(
  plantilla TEXT NOT NULL REFERENCES plantillas(id) ON DELETE CASCADE, version INTEGER NOT NULL,
  cuando REAL NOT NULL, persona INTEGER NOT NULL, datos BLOB NOT NULL, PRIMARY KEY(plantilla,version));
