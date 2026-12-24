-- Tablas propias de la guardia. Se crean al guardar el primer guion: una instalación que no la usa no cambia. No cambian el número de esquema.
CREATE TABLE IF NOT EXISTS guardia_guiones(
  id TEXT PRIMARY KEY, autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, ficha TEXT NOT NULL, creado REAL NOT NULL, cambiado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS guardia_turnos(
  id TEXT PRIMARY KEY, ficha TEXT NOT NULL, despliegue TEXT NOT NULL, pieza TEXT NOT NULL, autor INTEGER REFERENCES personas(id) ON DELETE SET NULL,
  creado REAL NOT NULL, minutos INTEGER NOT NULL, estado TEXT NOT NULL, corrido REAL NOT NULL, ultimo REAL NOT NULL, adelantos TEXT NOT NULL, limpiar INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS guardia_puestos(
  turno TEXT NOT NULL REFERENCES guardia_turnos(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, datos TEXT NOT NULL, mirado REAL NOT NULL, PRIMARY KEY(turno, persona));
