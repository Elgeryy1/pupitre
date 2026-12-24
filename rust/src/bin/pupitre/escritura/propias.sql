-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
CREATE TABLE IF NOT EXISTS sucesos(
  n INTEGER PRIMARY KEY, lote TEXT NOT NULL, escritorio TEXT NOT NULL, tipo TEXT NOT NULL, despliegue INTEGER NOT NULL,
  valor TEXT NOT NULL, clase TEXT NOT NULL, por INTEGER NOT NULL, creado REAL NOT NULL, empieza REAL NOT NULL, acaba REAL NOT NULL,
  fase TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', retardo INTEGER NOT NULL DEFAULT 0, perdida INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS sucesos_de ON sucesos(escritorio,fase);
