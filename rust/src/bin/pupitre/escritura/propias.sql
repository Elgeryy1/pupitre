-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Arranque por tandas: quién lo pide (un horario o una reserva), cada arranque y lo que le queda.
CREATE TABLE IF NOT EXISTS arranques(origen TEXT NOT NULL, de INTEGER NOT NULL, minutos INTEGER NOT NULL, PRIMARY KEY(origen,de));
CREATE TABLE IF NOT EXISTS tandas(
  id INTEGER PRIMARY KEY AUTOINCREMENT, origen TEXT NOT NULL, de INTEGER NOT NULL, hora REAL NOT NULL, creado REAL NOT NULL,
  parada INTEGER NOT NULL DEFAULT 0, cerrada INTEGER NOT NULL DEFAULT 0, UNIQUE(origen,de,hora));
-- Lo pedido se va con su horario o su reserva: los números se vuelven a usar.
CREATE TRIGGER IF NOT EXISTS arranques_sin_horario AFTER DELETE ON horarios BEGIN DELETE FROM arranques WHERE origen='horario' AND de=old.id; END;
CREATE TRIGGER IF NOT EXISTS arranques_sin_reserva AFTER DELETE ON reservas BEGIN DELETE FROM arranques WHERE origen='reserva' AND de=old.id; END;
-- hecho: 0 espera su turno, 1 en marcha, 2 no se inicia.
CREATE TABLE IF NOT EXISTS tanda_puestos(
  tanda INTEGER NOT NULL REFERENCES tandas(id) ON DELETE CASCADE, escritorio TEXT NOT NULL,
  hecho INTEGER NOT NULL DEFAULT 0, motivo TEXT NOT NULL DEFAULT '', PRIMARY KEY(tanda,escritorio));
