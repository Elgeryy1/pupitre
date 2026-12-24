-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS laboratorio(
  practica TEXT PRIMARY KEY REFERENCES practicas(id) ON DELETE CASCADE, ficha TEXT NOT NULL,
  escritorio TEXT NOT NULL, copia TEXT NOT NULL DEFAULT '', clave TEXT NOT NULL DEFAULT '',
  validacion TEXT, aprobado REAL, tocado REAL, creado REAL NOT NULL);
