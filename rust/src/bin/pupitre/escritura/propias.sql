-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Redes del centro: su fila de «redes» (sin dueño ni grupo) y lo que la distingue. Con «puente» vacío es aislada.
CREATE TABLE IF NOT EXISTS redes_centro(
  red INTEGER PRIMARY KEY, detalle TEXT NOT NULL DEFAULT '', puente TEXT NOT NULL DEFAULT '', vlan INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS puentes_permitidos(puente TEXT NOT NULL, vlan INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(puente,vlan));
CREATE TABLE IF NOT EXISTS plantilla_redes(plantilla TEXT PRIMARY KEY, red INTEGER NOT NULL);
