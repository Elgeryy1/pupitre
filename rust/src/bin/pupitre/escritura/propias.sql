-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS practica_huecos(
  practica TEXT PRIMARY KEY REFERENCES practicas(id) ON DELETE CASCADE, huecos TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS practica_reparto_huecos(
  reparto TEXT PRIMARY KEY REFERENCES practica_repartos(id) ON DELETE CASCADE, huecos TEXT NOT NULL, semilla TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS practica_valores(
  reparto TEXT NOT NULL REFERENCES practica_repartos(id) ON DELETE CASCADE, persona INTEGER NOT NULL, valores TEXT NOT NULL,
  PRIMARY KEY(reparto,persona));
