-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS pruebas_carga(
  id INTEGER PRIMARY KEY, escritorio TEXT NOT NULL, dueno INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  cuando REAL NOT NULL, datos TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS pruebas_carga_de ON pruebas_carga(escritorio,id);
