-- Tablas que solo tiene el servidor en Rust: no entran en el esquema común con Python.
CREATE TABLE IF NOT EXISTS almacen_paquetes(
  id INTEGER PRIMARY KEY CHECK(id=1), activo INTEGER NOT NULL, tope INTEGER NOT NULL, sitios TEXT NOT NULL);
