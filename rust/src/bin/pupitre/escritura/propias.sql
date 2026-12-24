-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS maletas(
  reparto TEXT PRIMARY KEY REFERENCES practica_repartos(id) ON DELETE CASCADE, caso TEXT NOT NULL, dia REAL NOT NULL,
  solucion INTEGER NOT NULL DEFAULT 0, pista TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS maleta_alumnos(
  reparto TEXT NOT NULL REFERENCES maletas(reparto) ON DELETE CASCADE,
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  semilla TEXT NOT NULL, escritorio TEXT NOT NULL DEFAULT '', generacion INTEGER NOT NULL DEFAULT 0,
  estado TEXT NOT NULL DEFAULT 'pendiente', aviso TEXT NOT NULL DEFAULT '', montajes INTEGER NOT NULL DEFAULT 0,
  reintento REAL NOT NULL DEFAULT 0, respuestas TEXT NOT NULL DEFAULT '{}', sellos TEXT NOT NULL DEFAULT '[]',
  aviso_sello TEXT NOT NULL DEFAULT '', conclusiones TEXT NOT NULL DEFAULT '', pista TEXT NOT NULL DEFAULT '',
  empezada REAL, terminada REAL, PRIMARY KEY(reparto,persona));
