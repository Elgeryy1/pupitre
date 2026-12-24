-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Correos sobre reservas por salir. Se apuntan con el cambio y se mandan después.
CREATE TABLE IF NOT EXISTS correos_reservas(id INTEGER PRIMARY KEY AUTOINCREMENT, persona INTEGER NOT NULL, cuando REAL NOT NULL, texto TEXT NOT NULL);
