-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Sin fila, lo de siempre: el alumnado guarda puntos y no crea enlaces a lo que le reparte su docente.
CREATE TABLE IF NOT EXISTS despliegue_permisos(
  despliegue TEXT PRIMARY KEY REFERENCES despliegues(id) ON DELETE CASCADE,
  puntos INTEGER NOT NULL DEFAULT 1, enlaces INTEGER NOT NULL DEFAULT 0);
