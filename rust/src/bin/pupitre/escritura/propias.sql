-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Desde cuándo está cada persona en el mismo criterio de una práctica. Sale solo de lo que dicen las comprobaciones.
CREATE TABLE IF NOT EXISTS practica_avances(
  reparto TEXT NOT NULL, persona INTEGER NOT NULL, criterio TEXT NOT NULL, hechos TEXT NOT NULL,
  desde REAL NOT NULL, visto REAL NOT NULL, PRIMARY KEY(reparto,persona),
  FOREIGN KEY(reparto,persona) REFERENCES practica_alumnos(reparto,persona) ON DELETE CASCADE);
-- Errores propios del portal, para buscarlos por el número que ve quien los sufre.
CREATE TABLE IF NOT EXISTS averias(
  numero TEXT PRIMARY KEY, cuando REAL NOT NULL, persona INTEGER REFERENCES personas(id) ON DELETE CASCADE,
  metodo TEXT NOT NULL, camino TEXT NOT NULL, detalle TEXT NOT NULL);
-- Lo que un despliegue borrado perdería, mientras dura su papelera.
CREATE TABLE IF NOT EXISTS despliegues_borrados(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, dueno INTEGER REFERENCES personas(id) ON DELETE SET NULL, categoria TEXT NOT NULL,
  quien TEXT NOT NULL, cuando REAL NOT NULL, caduca REAL NOT NULL, datos TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sucesos(
  n INTEGER PRIMARY KEY, lote TEXT NOT NULL, escritorio TEXT NOT NULL, tipo TEXT NOT NULL, despliegue INTEGER NOT NULL,
  valor TEXT NOT NULL, clase TEXT NOT NULL, por INTEGER NOT NULL, creado REAL NOT NULL, empieza REAL NOT NULL, acaba REAL NOT NULL,
  fase TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', retardo INTEGER NOT NULL DEFAULT 0, perdida INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS sucesos_de ON sucesos(escritorio,fase);
