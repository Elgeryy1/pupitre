-- Tablas que solo tiene Rust. El esquema de Python no cambia.
CREATE TABLE IF NOT EXISTS historia(n INTEGER PRIMARY KEY, escritorio TEXT NOT NULL, cuando REAL NOT NULL, tipo TEXT NOT NULL,
    texto TEXT NOT NULL DEFAULT '', quien INTEGER, de INTEGER, a INTEGER);
CREATE INDEX IF NOT EXISTS historia_de ON historia(escritorio,n);
CREATE TABLE IF NOT EXISTS historia_desde(cuando REAL NOT NULL);
