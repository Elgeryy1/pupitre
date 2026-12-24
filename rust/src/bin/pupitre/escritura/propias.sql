-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Desde cuándo está cada persona en el mismo criterio de una práctica. Sale solo de lo que dicen las comprobaciones.
CREATE TABLE IF NOT EXISTS practica_avances(
  reparto TEXT NOT NULL, persona INTEGER NOT NULL, criterio TEXT NOT NULL, hechos TEXT NOT NULL,
  desde REAL NOT NULL, visto REAL NOT NULL, PRIMARY KEY(reparto,persona),
  FOREIGN KEY(reparto,persona) REFERENCES practica_alumnos(reparto,persona) ON DELETE CASCADE);
