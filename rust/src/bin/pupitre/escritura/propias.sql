-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- El segundo disco de un punto de recuperación. Al borrar el punto, por donde sea, su disco pasa a la cola.
CREATE TABLE IF NOT EXISTS puntos_disco2(punto TEXT PRIMARY KEY, volumen TEXT NOT NULL, gb INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS puntos_disco2_suelta AFTER DELETE ON puntos BEGIN
  INSERT OR IGNORE INTO sobrantes SELECT volumen FROM puntos_disco2 WHERE punto=old.id AND volumen<>'';
  DELETE FROM puntos_disco2 WHERE punto=old.id;
END;
