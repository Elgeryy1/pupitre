-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- Reglas de apagado por tipo de cuenta, grupo y persona. Sin dato, manda la regla más general; 0 es sin límite.
CREATE TABLE IF NOT EXISTS apagado_reglas(
  categoria TEXT NOT NULL, ambito TEXT NOT NULL CHECK(ambito IN('rol','grupo','persona')), clave TEXT NOT NULL,
  tras INTEGER, inactivo INTEGER,
  -- Minutos que puede prorrogar quien lo usa (0, no se puede) y cuántas veces cada vez que se enciende.
  prorroga INTEGER, veces INTEGER, PRIMARY KEY(categoria,ambito,clave));
-- Cuántas prórrogas lleva un escritorio desde que se encendió.
CREATE TABLE IF NOT EXISTS apagado_prorrogadas(escritorio TEXT PRIMARY KEY, encendido REAL, veces INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS apagado_prorrogadas_fuera AFTER DELETE ON escritorios BEGIN
  DELETE FROM apagado_prorrogadas WHERE escritorio=OLD.id; END;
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
