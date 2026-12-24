-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS nodos(
  id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL UNIQUE, direccion TEXT NOT NULL,
  identidad TEXT NOT NULL DEFAULT '', clave TEXT NOT NULL DEFAULT '', mantenimiento INTEGER NOT NULL DEFAULT 0,
  ram INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS nodo_escritorios(
  escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE, nodo INTEGER NOT NULL REFERENCES nodos(id),
  uuid TEXT NOT NULL, volumen TEXT NOT NULL, encender INTEGER NOT NULL DEFAULT 0, forzar INTEGER NOT NULL DEFAULT 0,
  reiniciar TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS nodo_plantillas(
  nodo INTEGER NOT NULL REFERENCES nodos(id) ON DELETE CASCADE, volumen TEXT NOT NULL, PRIMARY KEY(nodo,volumen));
CREATE TABLE IF NOT EXISTS nodo_borrar(
  nodo INTEGER NOT NULL REFERENCES nodos(id) ON DELETE CASCADE, volumen TEXT NOT NULL, PRIMARY KEY(nodo,volumen));
