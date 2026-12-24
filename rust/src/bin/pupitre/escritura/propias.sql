-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Reglas de apagado por tipo de cuenta, grupo y persona. Sin dato, manda la regla más general; 0 es sin límite.
CREATE TABLE IF NOT EXISTS apagado_reglas(
  categoria TEXT NOT NULL, ambito TEXT NOT NULL CHECK(ambito IN('rol','grupo','persona')), clave TEXT NOT NULL,
  tras INTEGER, inactivo INTEGER, PRIMARY KEY(categoria,ambito,clave));
-- Cuándo cambió una regla: lo que ya estaba en marcha tiene un margen desde entonces.
CREATE TABLE IF NOT EXISTS apagado_cambio(n INTEGER PRIMARY KEY CHECK(n=1), cuando REAL NOT NULL);
CREATE TRIGGER IF NOT EXISTS apagado_reglas_persona AFTER DELETE ON personas BEGIN
  DELETE FROM apagado_reglas WHERE ambito='persona' AND clave=CAST(OLD.id AS TEXT); END;
CREATE TRIGGER IF NOT EXISTS apagado_reglas_mudanza AFTER UPDATE OF categoria ON personas WHEN OLD.categoria<>NEW.categoria BEGIN
  DELETE FROM apagado_reglas WHERE ambito='persona' AND clave=CAST(OLD.id AS TEXT); END;
CREATE TRIGGER IF NOT EXISTS apagado_reglas_renombra AFTER UPDATE OF nombre ON grupos BEGIN
  UPDATE OR REPLACE apagado_reglas SET clave=NEW.nombre WHERE ambito='grupo' AND categoria=OLD.categoria AND clave=OLD.nombre; END;
CREATE TRIGGER IF NOT EXISTS apagado_reglas_sin_grupo AFTER DELETE ON grupos BEGIN
  DELETE FROM apagado_reglas WHERE ambito='grupo' AND categoria=OLD.categoria AND clave=OLD.nombre; END;
CREATE TRIGGER IF NOT EXISTS apagado_reglas_sin_categoria AFTER DELETE ON categorias BEGIN
  DELETE FROM apagado_reglas WHERE categoria=OLD.id; END;
-- Limpieza de lo que nadie usa. Apagada hasta que administración la active.
CREATE TABLE IF NOT EXISTS desuso(n INTEGER PRIMARY KEY CHECK(n=1), activo INTEGER NOT NULL, dias INTEGER NOT NULL, aviso INTEGER NOT NULL,
  tope INTEGER NOT NULL, reloj REAL NOT NULL, desde REAL NOT NULL, pasada REAL NOT NULL);
INSERT OR IGNORE INTO desuso VALUES(1,0,180,14,5,CAST(strftime('%s','now') AS REAL),CAST(strftime('%s','now') AS REAL),0);
CREATE TABLE IF NOT EXISTS desuso_usos(escritorio TEXT PRIMARY KEY, cuando REAL NOT NULL);
CREATE TABLE IF NOT EXISTS desuso_avisos(escritorio TEXT PRIMARY KEY, avisado REAL NOT NULL, fecha REAL NOT NULL, correo INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS desuso_protegidos(escritorio TEXT PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS desuso_fuera AFTER DELETE ON escritorios BEGIN
  DELETE FROM desuso_usos WHERE escritorio=OLD.id;
  DELETE FROM desuso_avisos WHERE escritorio=OLD.id;
  DELETE FROM desuso_protegidos WHERE escritorio=OLD.id; END;
