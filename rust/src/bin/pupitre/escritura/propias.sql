-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Errores propios del portal, para buscarlos por el número que ve quien los sufre.
CREATE TABLE IF NOT EXISTS averias(
  numero TEXT PRIMARY KEY, cuando REAL NOT NULL, persona INTEGER REFERENCES personas(id) ON DELETE CASCADE,
  metodo TEXT NOT NULL, camino TEXT NOT NULL, detalle TEXT NOT NULL);
