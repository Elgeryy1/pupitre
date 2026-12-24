-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Traer un centro de otro portal: de dónde salió cada cosa, la mudanza en curso y su informe.
CREATE TABLE IF NOT EXISTS mudanza_origen(
  origen TEXT NOT NULL, tipo TEXT NOT NULL, de TEXT NOT NULL, objeto TEXT NOT NULL,
  creado INTEGER NOT NULL, cuando REAL NOT NULL, PRIMARY KEY(origen,tipo,de));
CREATE TABLE IF NOT EXISTS mudanza_obra(
  id INTEGER PRIMARY KEY CHECK(id=1), estado TEXT NOT NULL, pedido TEXT NOT NULL, huella TEXT NOT NULL,
  hecho INTEGER NOT NULL, total INTEGER NOT NULL, actual TEXT NOT NULL, aviso TEXT NOT NULL, quien INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS mudanza_linea(n INTEGER PRIMARY KEY, datos TEXT NOT NULL);
