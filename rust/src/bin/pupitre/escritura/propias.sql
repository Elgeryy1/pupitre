-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Lo que se borra se sobrescribe: una captura tapada o eliminada no se queda en los huecos de la base ni en sus copias.
PRAGMA secure_delete=ON;
CREATE TABLE IF NOT EXISTS guias(
  id TEXT PRIMARY KEY, autor INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, titulo TEXT NOT NULL,
  plantilla TEXT, practica TEXT REFERENCES practicas(id) ON DELETE SET NULL, publicada REAL, creado REAL NOT NULL, cambiado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS guia_pasos(
  id TEXT PRIMARY KEY, guia TEXT NOT NULL REFERENCES guias(id) ON DELETE CASCADE, orden INTEGER NOT NULL, texto TEXT NOT NULL,
  ancho INTEGER NOT NULL, alto INTEGER NOT NULL, version INTEGER NOT NULL, bytes INTEGER NOT NULL, foto BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS guia_publicada(
  practica TEXT NOT NULL REFERENCES practicas(id) ON DELETE CASCADE, orden INTEGER NOT NULL, texto TEXT NOT NULL,
  ancho INTEGER NOT NULL, alto INTEGER NOT NULL, bytes INTEGER NOT NULL, foto BLOB NOT NULL, PRIMARY KEY(practica,orden));
CREATE INDEX IF NOT EXISTS guia_pasos_de ON guia_pasos(guia,orden);
