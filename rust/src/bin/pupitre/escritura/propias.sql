-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS nube_archivos(
  id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  nombre TEXT NOT NULL, texto TEXT NOT NULL, creado REAL NOT NULL, tocado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS nube_maquinas(
  escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE,
  archivo INTEGER NOT NULL REFERENCES nube_archivos(id) ON DELETE CASCADE,
  bloque TEXT NOT NULL, numero INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS nube_ritmo(
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, cuando REAL NOT NULL);
