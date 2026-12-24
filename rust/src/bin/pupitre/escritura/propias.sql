-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Qué escritorio tiene cada gráfica cedida. Se contrasta con su estado y con libvirt antes de darla por ocupada.
-- «reserva»: se inició con reserva y se para al acabarla.
CREATE TABLE IF NOT EXISTS graficas_puestas(
  direccion TEXT PRIMARY KEY, escritorio TEXT NOT NULL UNIQUE, reserva INTEGER NOT NULL DEFAULT 0);
