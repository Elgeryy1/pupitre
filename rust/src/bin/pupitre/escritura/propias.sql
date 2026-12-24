-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Sin nombres de discos: la búsqueda de discos sueltos mira todas las tablas y los daría por usados.
CREATE TABLE IF NOT EXISTS cuidado_discos(
  escritorio TEXT NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE, cual INTEGER NOT NULL,
  generacion INTEGER NOT NULL, resultado TEXT NOT NULL DEFAULT '', nota TEXT NOT NULL DEFAULT '',
  comprobado REAL NOT NULL DEFAULT 0, compactado REAL NOT NULL DEFAULT 0, ganado INTEGER NOT NULL DEFAULT 0,
  pedido TEXT NOT NULL DEFAULT '', haciendo TEXT NOT NULL DEFAULT '', previsto INTEGER NOT NULL DEFAULT -1,
  suelto INTEGER NOT NULL DEFAULT 0, suelto_previsto INTEGER NOT NULL DEFAULT -1, PRIMARY KEY(escritorio,cual));
-- Lo mismo para las plantillas; «generacion» es su versión.
CREATE TABLE IF NOT EXISTS cuidado_plantillas(
  plantilla TEXT NOT NULL REFERENCES plantillas(id) ON DELETE CASCADE, cual INTEGER NOT NULL,
  generacion INTEGER NOT NULL, resultado TEXT NOT NULL DEFAULT '', nota TEXT NOT NULL DEFAULT '',
  comprobado REAL NOT NULL DEFAULT 0, compactado REAL NOT NULL DEFAULT 0, ganado INTEGER NOT NULL DEFAULT 0,
  pedido TEXT NOT NULL DEFAULT '', haciendo TEXT NOT NULL DEFAULT '', previsto INTEGER NOT NULL DEFAULT -1,
  suelto INTEGER NOT NULL DEFAULT 0, suelto_previsto INTEGER NOT NULL DEFAULT -1, PRIMARY KEY(plantilla,cual));
