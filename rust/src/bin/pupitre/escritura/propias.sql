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
-- Traer un centro de otro portal: de dónde salió cada cosa, la mudanza en curso y su informe.
CREATE TABLE IF NOT EXISTS mudanza_origen(
  origen TEXT NOT NULL, tipo TEXT NOT NULL, de TEXT NOT NULL, objeto TEXT NOT NULL,
  creado INTEGER NOT NULL, cuando REAL NOT NULL, PRIMARY KEY(origen,tipo,de));
CREATE TABLE IF NOT EXISTS mudanza_obra(
  id INTEGER PRIMARY KEY CHECK(id=1), estado TEXT NOT NULL, pedido TEXT NOT NULL, huella TEXT NOT NULL,
  hecho INTEGER NOT NULL, total INTEGER NOT NULL, actual TEXT NOT NULL, aviso TEXT NOT NULL, quien INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS mudanza_linea(n INTEGER PRIMARY KEY, datos TEXT NOT NULL);
-- Sin nombres de discos: la búsqueda de discos sueltos mira todas las tablas y los daría por usados.
CREATE TABLE IF NOT EXISTS cuidado_discos(
  escritorio TEXT NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE, cual INTEGER NOT NULL,
  generacion INTEGER NOT NULL, resultado TEXT NOT NULL DEFAULT '', nota TEXT NOT NULL DEFAULT '',
  comprobado REAL NOT NULL DEFAULT 0, compactado REAL NOT NULL DEFAULT 0, ganado INTEGER NOT NULL DEFAULT 0,
  pedido TEXT NOT NULL DEFAULT '', haciendo TEXT NOT NULL DEFAULT '', PRIMARY KEY(escritorio,cual));
CREATE TABLE IF NOT EXISTS cuaderno(
  id TEXT PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, nombre TEXT NOT NULL, cuando REAL NOT NULL, orden INTEGER NOT NULL,
  nota TEXT NOT NULL DEFAULT '', bytes INTEGER NOT NULL, foto BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS cuaderno_de ON cuaderno(persona,escritorio,orden);
CREATE TABLE IF NOT EXISTS nube_archivos(
  id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  nombre TEXT NOT NULL, texto TEXT NOT NULL, creado REAL NOT NULL, tocado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS nube_maquinas(
  escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE,
  archivo INTEGER NOT NULL REFERENCES nube_archivos(id) ON DELETE CASCADE,
  bloque TEXT NOT NULL, numero INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS nube_ritmo(
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, cuando REAL NOT NULL);
CREATE TABLE IF NOT EXISTS laboratorio(
  practica TEXT PRIMARY KEY REFERENCES practicas(id) ON DELETE CASCADE, ficha TEXT NOT NULL,
  escritorio TEXT NOT NULL, copia TEXT NOT NULL DEFAULT '', clave TEXT NOT NULL DEFAULT '',
  validacion TEXT, aprobado REAL, tocado REAL, creado REAL NOT NULL);
CREATE TABLE IF NOT EXISTS practica_huecos(
  practica TEXT PRIMARY KEY REFERENCES practicas(id) ON DELETE CASCADE, huecos TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS practica_reparto_huecos(
  reparto TEXT PRIMARY KEY REFERENCES practica_repartos(id) ON DELETE CASCADE, huecos TEXT NOT NULL, semilla TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS practica_valores(
  reparto TEXT NOT NULL REFERENCES practica_repartos(id) ON DELETE CASCADE, persona INTEGER NOT NULL, valores TEXT NOT NULL,
  PRIMARY KEY(reparto,persona));
