-- Tablas que solo tiene esta versión. Van aparte de la puesta y no cambian el número de esquema.
-- En qué despliegues deja el docente invitar a un copiloto.
CREATE TABLE IF NOT EXISTS copiloto_despliegues(despliegue TEXT PRIMARY KEY);
CREATE TRIGGER IF NOT EXISTS copiloto_despliegues_sin AFTER DELETE ON despliegues BEGIN DELETE FROM copiloto_despliegues WHERE despliegue=old.id; END;
