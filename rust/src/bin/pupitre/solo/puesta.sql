-- PYTHONPATH=..:tests python3 tests/generar_puesta.py > src/bin/pupitre/solo/puesta.sql
CREATE TABLE personas(
  id INTEGER PRIMARY KEY, usuario TEXT UNIQUE NOT NULL COLLATE NOCASE, nombre TEXT NOT NULL,
  grupo TEXT NOT NULL DEFAULT '', rol TEXT NOT NULL CHECK(rol IN('admin','gestor','docente','alumno')),
  clave TEXT NOT NULL, cambiar INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL, categoria TEXT NOT NULL DEFAULT 'general',
  activa INTEGER NOT NULL DEFAULT 1, clave_desde REAL, motivo_clave TEXT NOT NULL DEFAULT '', correo TEXT NOT NULL DEFAULT '', condiciones INTEGER NOT NULL DEFAULT 0, condiciones_cuando REAL, correo_pedido REAL, correo_luego REAL NOT NULL DEFAULT 0, mudar REAL NOT NULL DEFAULT 0, avisos INTEGER NOT NULL DEFAULT 1);
CREATE TABLE sesiones(
  huella TEXT PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, caduca REAL NOT NULL);
CREATE TABLE suplencias(
  huella TEXT PRIMARY KEY REFERENCES sesiones(huella) ON DELETE CASCADE, admin INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, volver TEXT NOT NULL);
CREATE TABLE plazos(
  huella TEXT PRIMARY KEY REFERENCES sesiones(huella) ON DELETE CASCADE, fin REAL NOT NULL, proveedor TEXT, salida TEXT, abierta REAL);
CREATE TABLE plantillas(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', volumen TEXT NOT NULL,
  estado TEXT NOT NULL, creado REAL NOT NULL, dueno INTEGER, activa INTEGER NOT NULL DEFAULT 1, equipo TEXT NOT NULL DEFAULT '{}', nvram TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1, portada INTEGER, windows TEXT NOT NULL DEFAULT '');
CREATE TABLE escritorios(
  id TEXT PRIMARY KEY, nombre TEXT NOT NULL, dueno INTEGER NOT NULL REFERENCES personas(id),
  plantilla TEXT NOT NULL REFERENCES plantillas(id), uuid TEXT UNIQUE NOT NULL, volumen TEXT NOT NULL,
  ram INTEGER NOT NULL, cpu INTEGER NOT NULL, red TEXT NOT NULL,
  estado TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', generacion INTEGER NOT NULL DEFAULT 1, creado REAL NOT NULL, visto REAL, creador INTEGER, detalle TEXT NOT NULL DEFAULT '', so TEXT NOT NULL DEFAULT '', firmware TEXT NOT NULL DEFAULT 'bios', tpm INTEGER NOT NULL DEFAULT 0, disco_bus TEXT NOT NULL DEFAULT 'virtio', tarjeta_red TEXT NOT NULL DEFAULT 'virtio', video TEXT NOT NULL DEFAULT 'virtio', arranque TEXT NOT NULL DEFAULT 'disco', disco_gb INTEGER NOT NULL DEFAULT 0, disco2 TEXT NOT NULL DEFAULT '', disco2_gb INTEGER NOT NULL DEFAULT 0, temporal INTEGER NOT NULL DEFAULT 0, servidor INTEGER NOT NULL DEFAULT 0, apagar_tras INTEGER NOT NULL DEFAULT 0, apagar_inactivo INTEGER NOT NULL DEFAULT 0, prorroga INTEGER NOT NULL DEFAULT 0, encendido REAL, portada INTEGER NOT NULL DEFAULT 0, nvram TEXT NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1, disco INTEGER NOT NULL DEFAULT 0, edita TEXT NOT NULL DEFAULT '', tocado REAL, puntos_auto TEXT, visores TEXT NOT NULL DEFAULT '', despliegue TEXT, pieza TEXT, red_sitio INTEGER NOT NULL DEFAULT 0, limites TEXT NOT NULL DEFAULT '', entrega TEXT NOT NULL DEFAULT '', windows TEXT NOT NULL DEFAULT '');
CREATE TABLE categorias(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '');
CREATE TABLE docencia(persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, grupo TEXT NOT NULL, PRIMARY KEY(persona,grupo));
CREATE TABLE secundarios(persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, grupo TEXT NOT NULL, PRIMARY KEY(persona,grupo));
CREATE TABLE compartido(tipo TEXT NOT NULL, objeto TEXT NOT NULL, con TEXT NOT NULL, valor TEXT NOT NULL DEFAULT '', PRIMARY KEY(tipo,objeto,con,valor));
CREATE TABLE ajustes(clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE sobrantes(volumen TEXT PRIMARY KEY);
CREATE TABLE registro(id INTEGER PRIMARY KEY, cuando REAL NOT NULL, quien TEXT NOT NULL, que TEXT NOT NULL,
  persona INTEGER, rol TEXT, categoria TEXT, llave TEXT);
CREATE TABLE accesos(
  n INTEGER PRIMARY KEY, huella TEXT, persona INTEGER NOT NULL, usuario TEXT NOT NULL, nombre TEXT NOT NULL, rol TEXT NOT NULL, grupo TEXT NOT NULL,
  categoria TEXT NOT NULL, desde REAL NOT NULL, hasta REAL, direccion TEXT NOT NULL DEFAULT '', suplente TEXT);
CREATE INDEX accesos_huella ON accesos(huella);
CREATE INDEX accesos_persona ON accesos(persona, desde);
CREATE INDEX accesos_desde ON accesos(desde);
CREATE TABLE usos(
  n INTEGER PRIMARY KEY, escritorio TEXT NOT NULL, titulo TEXT NOT NULL, persona INTEGER NOT NULL, usuario TEXT NOT NULL, nombre TEXT NOT NULL, rol TEXT NOT NULL,
  grupo TEXT NOT NULL, categoria TEXT NOT NULL, ram INTEGER NOT NULL, cpu INTEGER NOT NULL, desde REAL NOT NULL, hasta REAL NOT NULL, abierto INTEGER NOT NULL DEFAULT 1);
CREATE INDEX usos_abierto ON usos(escritorio) WHERE abierto=1;
CREATE INDEX usos_hasta ON usos(hasta);
CREATE TABLE cuotas(ambito TEXT NOT NULL, clave TEXT NOT NULL, datos TEXT NOT NULL, PRIMARY KEY(ambito,clave));
CREATE TABLE grupos(categoria TEXT NOT NULL REFERENCES categorias(id) ON DELETE CASCADE, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', PRIMARY KEY(categoria,nombre));
CREATE TABLE bajas(tipo TEXT NOT NULL, clave TEXT NOT NULL, quien INTEGER, aviso TEXT NOT NULL DEFAULT '', PRIMARY KEY(tipo,clave));
CREATE TABLE claves_antes(n INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, clave TEXT NOT NULL);
CREATE INDEX claves_antes_persona ON claves_antes(persona);
CREATE TABLE avisos(
  id INTEGER PRIMARY KEY, donde TEXT NOT NULL CHECK(donde IN('entrada','portal')), titulo TEXT NOT NULL, texto TEXT NOT NULL DEFAULT '', tono TEXT NOT NULL DEFAULT 'info',
  enlace TEXT NOT NULL DEFAULT '', desde REAL, hasta REAL, autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL);
CREATE TABLE avisos_vistos(aviso INTEGER NOT NULL REFERENCES avisos(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, PRIMARY KEY(aviso,persona));
CREATE TABLE fichas(huella TEXT PRIMARY KEY, tipo TEXT NOT NULL, persona INTEGER REFERENCES personas(id) ON DELETE CASCADE, datos TEXT NOT NULL, caduca REAL NOT NULL);
CREATE INDEX fichas_tipo ON fichas(tipo, caduca);
CREATE TABLE claves_api(
  id INTEGER PRIMARY KEY, huella TEXT UNIQUE NOT NULL, nombre TEXT NOT NULL, final TEXT NOT NULL, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  creado REAL NOT NULL, caduca REAL NOT NULL, usada REAL, permiso TEXT NOT NULL DEFAULT 'todo');
CREATE TABLE inscripciones(
  id INTEGER PRIMARY KEY, clave TEXT UNIQUE NOT NULL, categoria TEXT NOT NULL, grupo TEXT NOT NULL, rol TEXT NOT NULL CHECK(rol IN('alumno','docente')),
  caduca REAL NOT NULL, maximo INTEGER NOT NULL, usos INTEGER NOT NULL DEFAULT 0, autor INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, creado REAL NOT NULL);
CREATE TABLE mudanzas(
  id INTEGER PRIMARY KEY, ficha TEXT, de TEXT NOT NULL, a TEXT NOT NULL DEFAULT '', estado TEXT NOT NULL, creado REAL NOT NULL, caduca REAL, hecha REAL, cuantos TEXT NOT NULL DEFAULT '');
CREATE TABLE proveedores(id TEXT PRIMARY KEY, tipo TEXT NOT NULL, nombre TEXT NOT NULL, activo INTEGER NOT NULL DEFAULT 0, ajustes TEXT NOT NULL, creado REAL NOT NULL);
CREATE TABLE identidades(
  proveedor TEXT NOT NULL REFERENCES proveedores(id) ON DELETE CASCADE, externo TEXT NOT NULL, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  cuando REAL NOT NULL, visto REAL, PRIMARY KEY(proveedor,externo), UNIQUE(proveedor,persona));
CREATE TABLE docencia_externa(persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, grupo TEXT NOT NULL, PRIMARY KEY(persona,grupo));
CREATE TABLE medios(
      id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', tipo TEXT NOT NULL, volumen TEXT NOT NULL, tam INTEGER NOT NULL DEFAULT 0,
      recibido INTEGER NOT NULL DEFAULT 0, estado TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '', origen TEXT NOT NULL DEFAULT '', archivo TEXT NOT NULL DEFAULT '',
      dueno INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL, tocado REAL NOT NULL);
CREATE TABLE escritorio_medios(escritorio TEXT NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE, medio TEXT NOT NULL REFERENCES medios(id) ON DELETE CASCADE,
      orden INTEGER NOT NULL, PRIMARY KEY(escritorio, medio));
CREATE TABLE apagados(categoria TEXT PRIMARY KEY, tras INTEGER NOT NULL DEFAULT 0, inactivo INTEGER NOT NULL DEFAULT 0);
CREATE TABLE tpm_sobrantes(uuid TEXT PRIMARY KEY);
CREATE TABLE papelera(
  id INTEGER PRIMARY KEY, tipo TEXT NOT NULL, objeto TEXT NOT NULL, nombre TEXT NOT NULL, dueno INTEGER, quien INTEGER,
  quien_nombre TEXT NOT NULL DEFAULT '', cuando REAL NOT NULL, caduca REAL NOT NULL, lote TEXT NOT NULL DEFAULT '', UNIQUE(tipo,objeto));
CREATE TABLE puntos(
  id TEXT PRIMARY KEY, escritorio TEXT NOT NULL, nombre TEXT NOT NULL, volumen TEXT UNIQUE NOT NULL, creado REAL NOT NULL,
  tipo TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1, disco INTEGER NOT NULL DEFAULT 0, quien INTEGER, caduca REAL);
CREATE INDEX puntos_de ON puntos(escritorio);
CREATE TABLE enlaces(escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE,
      huella TEXT UNIQUE NOT NULL, creado REAL NOT NULL, caduca REAL, quien INTEGER);
CREATE TABLE despliegues(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '',
  dueno INTEGER REFERENCES personas(id) ON DELETE SET NULL, categoria TEXT NOT NULL, visible INTEGER NOT NULL DEFAULT 1,
  restaurable INTEGER NOT NULL DEFAULT 1, creado REAL NOT NULL, borrando INTEGER NOT NULL DEFAULT 0, clase TEXT, borra INTEGER);
CREATE TABLE despliegue_piezas(id TEXT PRIMARY KEY, despliegue TEXT NOT NULL REFERENCES despliegues(id) ON DELETE CASCADE,
  nombre TEXT NOT NULL, plantilla TEXT NOT NULL, ram INTEGER NOT NULL, cpu INTEGER NOT NULL, red TEXT NOT NULL, datos TEXT NOT NULL DEFAULT '{}', creado REAL NOT NULL);
CREATE TABLE despliegue_para(despliegue TEXT NOT NULL REFERENCES despliegues(id) ON DELETE CASCADE,
  con TEXT NOT NULL CHECK(con IN('grupo','persona','sin')), valor TEXT NOT NULL, PRIMARY KEY(despliegue,con,valor));
CREATE TABLE codocentes(despliegue TEXT NOT NULL REFERENCES despliegues(id) ON DELETE CASCADE,
  persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, PRIMARY KEY(despliegue,persona));
CREATE TABLE despliegue_ocultos(pieza TEXT NOT NULL REFERENCES despliegue_piezas(id) ON DELETE CASCADE,
  persona INTEGER NOT NULL, PRIMARY KEY(pieza,persona));
CREATE TABLE conexiones(id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, inicio REAL NOT NULL, fin REAL NOT NULL);
CREATE INDEX conexiones_fin ON conexiones(fin);
CREATE TABLE ayudas(id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  escritorio TEXT NOT NULL, cuando REAL NOT NULL, atendida REAL, por TEXT);
CREATE TABLE mensajes(id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  de TEXT NOT NULL, texto TEXT NOT NULL, cuando REAL NOT NULL, leido REAL);
CREATE TABLE tareas(id TEXT PRIMARY KEY, titulo TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', carpeta TEXT NOT NULL,
  autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, despliegue TEXT, creado REAL NOT NULL, limite REAL, recoge INTEGER NOT NULL,
  estado TEXT NOT NULL DEFAULT 'borrador', cerrada INTEGER NOT NULL DEFAULT 0);
CREATE TABLE tarea_archivos(tarea TEXT NOT NULL REFERENCES tareas(id) ON DELETE CASCADE, archivo TEXT NOT NULL, ruta TEXT NOT NULL, tamano INTEGER NOT NULL);
CREATE TABLE tarea_para(tarea TEXT NOT NULL REFERENCES tareas(id) ON DELETE CASCADE, escritorio TEXT NOT NULL, persona INTEGER NOT NULL,
  nombre TEXT NOT NULL, usuario TEXT NOT NULL, grupo TEXT NOT NULL,
  reparto TEXT NOT NULL DEFAULT 'pendiente', reparto_aviso TEXT NOT NULL DEFAULT '', reparto_cuando REAL,
  entrega TEXT NOT NULL DEFAULT '', entrega_aviso TEXT NOT NULL DEFAULT '', entrega_cuando REAL, entrega_por TEXT, pide TEXT,
  n INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0, lote TEXT, pedida REAL, entrega_pedida REAL, entrega_encendido REAL, reparto_generacion INTEGER, PRIMARY KEY(tarea,escritorio));
CREATE INDEX tarea_para_escritorio ON tarea_para(escritorio);
CREATE TABLE entregas(tarea TEXT NOT NULL, escritorio TEXT NOT NULL, archivo TEXT NOT NULL, ruta TEXT NOT NULL,
  FOREIGN KEY(tarea,escritorio) REFERENCES tarea_para(tarea,escritorio) ON DELETE CASCADE);
CREATE INDEX entregas_de ON entregas(tarea,escritorio);
CREATE TABLE redes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, clase TEXT NOT NULL CHECK(clase IN('grupo','personal')), dueno INTEGER NOT NULL,
  categoria TEXT NOT NULL, grupo TEXT NOT NULL DEFAULT '', rango TEXT NOT NULL, dhcp INTEGER NOT NULL DEFAULT 1, falsear INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL, proteger INTEGER NOT NULL DEFAULT 0);
CREATE TABLE tarjetas(escritorio TEXT NOT NULL, red INTEGER NOT NULL, orden INTEGER NOT NULL, numero INTEGER NOT NULL, mac TEXT NOT NULL DEFAULT '', PRIMARY KEY(escritorio,red));
CREATE TABLE enchufes(puerto INTEGER PRIMARY KEY, escritorio TEXT NOT NULL, red INTEGER NOT NULL, mac TEXT NOT NULL);
CREATE TABLE recursos(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', unidades INTEGER NOT NULL,
  obligatoria INTEGER NOT NULL DEFAULT 1, activo INTEGER NOT NULL DEFAULT 1, creado REAL NOT NULL);
CREATE TABLE usa(escritorio TEXT NOT NULL, recurso TEXT NOT NULL, hasta REAL NOT NULL DEFAULT 0, PRIMARY KEY(escritorio,recurso));
CREATE TABLE reglas(id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, prioridad INTEGER NOT NULL, antelacion INTEGER NOT NULL,
  duracion INTEGER NOT NULL, maximo INTEGER NOT NULL);
CREATE TABLE reservas(
  id INTEGER PRIMARY KEY AUTOINCREMENT, serie TEXT NOT NULL, recurso TEXT NOT NULL, titulo TEXT NOT NULL, persona INTEGER NOT NULL, categoria TEXT NOT NULL,
  ambito TEXT NOT NULL CHECK(ambito IN('escritorio','grupo')), objeto TEXT NOT NULL, unidades INTEGER NOT NULL, inicio REAL NOT NULL, fin REAL NOT NULL,
  prioridad INTEGER NOT NULL, sitio INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL);
CREATE INDEX reservas_cuando ON reservas(recurso, fin, inicio);
CREATE TABLE recados(id INTEGER PRIMARY KEY AUTOINCREMENT, persona INTEGER NOT NULL, cuando REAL NOT NULL, texto TEXT NOT NULL);
CREATE TABLE horarios(
  id INTEGER PRIMARY KEY AUTOINCREMENT, nombre TEXT NOT NULL, persona INTEGER NOT NULL, ambito TEXT NOT NULL, objeto TEXT NOT NULL,
  dias TEXT NOT NULL, encender TEXT NOT NULL DEFAULT '', apagar TEXT NOT NULL DEFAULT '', activo INTEGER NOT NULL DEFAULT 1, saltar TEXT NOT NULL DEFAULT '',
  hecho_encender TEXT NOT NULL DEFAULT '', hecho_apagar TEXT NOT NULL DEFAULT '', resultado TEXT NOT NULL DEFAULT '', creado REAL NOT NULL);
CREATE TABLE muestras(cuando INTEGER PRIMARY KEY, cpu REAL NOT NULL, ram INTEGER NOT NULL, ram_total INTEGER NOT NULL, encendidos INTEGER NOT NULL, temp REAL, disco INTEGER NOT NULL);
CREATE TABLE lti_plataformas(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, activa INTEGER NOT NULL, emisor TEXT NOT NULL, cliente TEXT NOT NULL, ajustes TEXT NOT NULL,
  categoria TEXT NOT NULL, docentes INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL, conexion TEXT UNIQUE, UNIQUE(emisor,cliente));
CREATE TABLE lti_identidades(plataforma TEXT NOT NULL REFERENCES lti_plataformas(id) ON DELETE CASCADE, sub TEXT NOT NULL, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  creada INTEGER NOT NULL, rol_dado INTEGER NOT NULL DEFAULT 0, baja INTEGER NOT NULL DEFAULT 0, cuando REAL NOT NULL, visto REAL, PRIMARY KEY(plataforma,sub), UNIQUE(plataforma,persona));
CREATE TABLE lti_cursos(id INTEGER PRIMARY KEY, plataforma TEXT NOT NULL REFERENCES lti_plataformas(id) ON DELETE CASCADE, contexto TEXT NOT NULL, nombre TEXT NOT NULL, grupo TEXT NOT NULL,
  lista TEXT, mirado REAL NOT NULL DEFAULT 0, fallo TEXT NOT NULL DEFAULT '', UNIQUE(plataforma,contexto));
CREATE TABLE lti_miembros(curso INTEGER NOT NULL REFERENCES lti_cursos(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE, rol TEXT NOT NULL, PRIMARY KEY(curso,persona));
CREATE TABLE lti_puestos(plataforma TEXT NOT NULL REFERENCES lti_plataformas(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  tabla TEXT NOT NULL, grupo TEXT NOT NULL, PRIMARY KEY(plataforma,persona,tabla,grupo));
CREATE TABLE lti_recursos(id TEXT PRIMARY KEY, curso INTEGER NOT NULL REFERENCES lti_cursos(id) ON DELETE CASCADE, tipo TEXT NOT NULL, objeto TEXT NOT NULL, titulo TEXT NOT NULL,
  datos TEXT NOT NULL DEFAULT '{}', autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL);
CREATE TABLE lti_actividades(id INTEGER PRIMARY KEY, curso INTEGER NOT NULL REFERENCES lti_cursos(id) ON DELETE CASCADE, enlace TEXT NOT NULL, titulo TEXT NOT NULL,
  recurso TEXT REFERENCES lti_recursos(id) ON DELETE SET NULL, columna TEXT, visto REAL NOT NULL, UNIQUE(curso,enlace));
CREATE TABLE lti_notas(actividad INTEGER NOT NULL REFERENCES lti_actividades(id) ON DELETE CASCADE, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
  nota REAL, comentario TEXT NOT NULL DEFAULT '', pub_nota REAL, pub_maximo REAL, pub_comentario TEXT, sello INTEGER NOT NULL DEFAULT 0, estado TEXT NOT NULL DEFAULT '',
  intentos INTEGER NOT NULL DEFAULT 0, proxima REAL NOT NULL DEFAULT 0, enviada REAL, error TEXT NOT NULL DEFAULT '', autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, PRIMARY KEY(actividad,persona));
CREATE INDEX lti_cola ON lti_notas(estado, proxima);
CREATE TABLE lti_entregas(peticion TEXT NOT NULL, plataforma TEXT NOT NULL, pedida TEXT NOT NULL REFERENCES maquinas_pedidas(id) ON DELETE CASCADE, persona INTEGER NOT NULL,
  sitio TEXT NOT NULL, creada REAL NOT NULL, soltada INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(plataforma,peticion));
CREATE TABLE lti_usados(clave TEXT PRIMARY KEY, caduca REAL NOT NULL);
CREATE TABLE practicas(id TEXT PRIMARY KEY, titulo TEXT NOT NULL, enunciado TEXT NOT NULL DEFAULT '', plantilla TEXT, criterios TEXT NOT NULL DEFAULT '[]',
  autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL, cambiado REAL NOT NULL, revisar INTEGER NOT NULL DEFAULT 0, pasadas TEXT NOT NULL DEFAULT '{}');
CREATE TABLE practica_repartos(id TEXT PRIMARY KEY, practica TEXT REFERENCES practicas(id) ON DELETE SET NULL, titulo TEXT NOT NULL, enunciado TEXT NOT NULL, criterios TEXT NOT NULL,
  despliegue TEXT NOT NULL, pieza TEXT NOT NULL, autor INTEGER REFERENCES personas(id) ON DELETE SET NULL, creado REAL NOT NULL,
  ver_criterios INTEGER NOT NULL DEFAULT 1, comprobar INTEGER NOT NULL DEFAULT 0, por_minuto INTEGER NOT NULL DEFAULT 3);
CREATE INDEX practica_repartos_de ON practica_repartos(despliegue, pieza);
CREATE TABLE practica_alumnos(reparto TEXT NOT NULL REFERENCES practica_repartos(id) ON DELETE CASCADE, persona INTEGER NOT NULL,
  nombre TEXT NOT NULL, usuario TEXT NOT NULL, grupo TEXT NOT NULL, escritorio TEXT, estado TEXT NOT NULL DEFAULT '', aviso TEXT NOT NULL DEFAULT '', encendido INTEGER NOT NULL DEFAULT 0,
  cuando REAL, resultados TEXT, nota REAL, comentario TEXT NOT NULL DEFAULT '', aprobada REAL, publicado TEXT, propia TEXT, intentos INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(reparto,persona));
CREATE INDEX practica_alumnos_de ON practica_alumnos(persona);
CREATE TABLE practica_propuestas(id TEXT PRIMARY KEY, practica TEXT REFERENCES practicas(id) ON DELETE CASCADE, reparto TEXT REFERENCES practica_repartos(id) ON DELETE CASCADE,
  persona INTEGER, de TEXT NOT NULL, usuario TEXT NOT NULL, motivo TEXT NOT NULL DEFAULT '', datos TEXT NOT NULL, creado REAL NOT NULL);
CREATE TABLE maquinas_pedidas(
  id TEXT PRIMARY KEY, titulo TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', autor INTEGER, tipo TEXT NOT NULL, valor TEXT NOT NULL, para TEXT NOT NULL, categoria TEXT NOT NULL,
  creado REAL NOT NULL, limite REAL, tardias INTEGER NOT NULL DEFAULT 0, repetir INTEGER NOT NULL DEFAULT 1, recoger INTEGER NOT NULL DEFAULT 0,
  cerrada INTEGER NOT NULL DEFAULT 0, conservar REAL);
CREATE TABLE maquinas_entregadas(
  id TEXT PRIMARY KEY, pedida TEXT NOT NULL REFERENCES maquinas_pedidas(id), persona INTEGER NOT NULL, nombre TEXT NOT NULL, usuario TEXT NOT NULL, grupo TEXT NOT NULL,
  escritorio TEXT NOT NULL, escritorio_nombre TEXT NOT NULL, disco TEXT NOT NULL, disco2 TEXT NOT NULL DEFAULT '', nvram TEXT NOT NULL DEFAULT '', equipo TEXT NOT NULL,
  por TEXT NOT NULL, solicitada REAL NOT NULL, congelada REAL NOT NULL, viva INTEGER NOT NULL, forzada INTEGER NOT NULL DEFAULT 0, corregida INTEGER NOT NULL DEFAULT 0,
  numero INTEGER NOT NULL DEFAULT 1, huella TEXT NOT NULL, huellas TEXT NOT NULL, bytes INTEGER NOT NULL,
  comentario TEXT NOT NULL DEFAULT '', devuelta REAL, reabierta INTEGER NOT NULL DEFAULT 0, avisada REAL, borrada REAL, UNIQUE(pedida, persona));
CREATE TABLE maquinas_turno(
  pedida TEXT NOT NULL REFERENCES maquinas_pedidas(id) ON DELETE CASCADE, persona INTEGER NOT NULL, escritorio TEXT NOT NULL, por TEXT NOT NULL, solicitada REAL NOT NULL,
  corregida INTEGER NOT NULL DEFAULT 0, viva INTEGER, intentos INTEGER NOT NULL DEFAULT 0, aviso TEXT NOT NULL DEFAULT '', PRIMARY KEY(pedida, persona));
CREATE INDEX maquinas_turno_de ON maquinas_turno(escritorio);
CREATE TABLE examenes(id TEXT PRIMARY KEY, titulo TEXT NOT NULL, detalle TEXT NOT NULL DEFAULT '', autor INTEGER, autor_nombre TEXT NOT NULL,
  tipo TEXT NOT NULL, valor TEXT NOT NULL, nombre TEXT NOT NULL, plantilla TEXT NOT NULL DEFAULT '', empieza REAL NOT NULL, minutos INTEGER NOT NULL,
  permite TEXT NOT NULL, al_acabar TEXT NOT NULL, encender INTEGER NOT NULL DEFAULT 0, grabar INTEGER NOT NULL DEFAULT 0, estado TEXT NOT NULL DEFAULT 'programado',
  aviso TEXT NOT NULL DEFAULT '', nota TEXT NOT NULL DEFAULT '', creado REAL NOT NULL, acabado REAL);
CREATE TABLE examen_extra(examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, persona INTEGER NOT NULL, minutos INTEGER NOT NULL, PRIMARY KEY(examen,persona));
CREATE TABLE examen_puestos(examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, escritorio TEXT NOT NULL, persona INTEGER NOT NULL,
  nombre TEXT NOT NULL, fin REAL NOT NULL, fase TEXT NOT NULL DEFAULT 'dentro', bloqueado INTEGER NOT NULL DEFAULT 0, cortada INTEGER NOT NULL DEFAULT 0, guardado INTEGER NOT NULL DEFAULT 0,
  aviso TEXT NOT NULL DEFAULT '', entro REAL, salio REAL, cortes INTEGER NOT NULL DEFAULT 0, cerrado REAL,
  visto REAL, conservar TEXT NOT NULL DEFAULT '', conserva TEXT NOT NULL DEFAULT '', PRIMARY KEY(examen,escritorio));
CREATE INDEX examen_puestos_de ON examen_puestos(persona);
CREATE TABLE examen_intentos(examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, persona INTEGER NOT NULL, que TEXT NOT NULL,
  veces INTEGER NOT NULL DEFAULT 1, ultimo REAL NOT NULL, PRIMARY KEY(examen,persona,que));
CREATE TABLE examen_videos(id INTEGER PRIMARY KEY, examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, escritorio TEXT NOT NULL, persona INTEGER NOT NULL,
  archivo TEXT NOT NULL UNIQUE, desde REAL NOT NULL, hasta REAL NOT NULL, bytes INTEGER NOT NULL DEFAULT 0, fps REAL NOT NULL, activo TEXT NOT NULL DEFAULT '[]', cerrado INTEGER NOT NULL DEFAULT 0);
CREATE INDEX examen_videos_de ON examen_videos(examen,escritorio,desde);
CREATE TABLE examen_marcas(examen TEXT NOT NULL REFERENCES examenes(id) ON DELETE CASCADE, escritorio TEXT NOT NULL, cuando REAL NOT NULL, tipo TEXT NOT NULL, texto TEXT NOT NULL);
CREATE INDEX examen_marcas_de ON examen_marcas(examen,escritorio,cuando);
CREATE TABLE claves_ssh(id INTEGER PRIMARY KEY, persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
      nombre TEXT NOT NULL, clave TEXT NOT NULL, huella TEXT UNIQUE NOT NULL, creado REAL NOT NULL, usado REAL);
CREATE INDEX claves_ssh_de ON claves_ssh(persona);
CREATE TABLE web_puertos(escritorio TEXT NOT NULL REFERENCES escritorios(id) ON DELETE CASCADE, dentro INTEGER NOT NULL, fuera INTEGER UNIQUE NOT NULL,
      sena TEXT NOT NULL, usado REAL NOT NULL, PRIMARY KEY(escritorio,dentro));
CREATE TABLE web_compartida(escritorio TEXT PRIMARY KEY REFERENCES escritorios(id) ON DELETE CASCADE, puerto INTEGER NOT NULL, quien INTEGER, cuando REAL NOT NULL);
CREATE TABLE bienvenidas(persona INTEGER PRIMARY KEY REFERENCES personas(id) ON DELETE CASCADE, cuando REAL NOT NULL);
CREATE TABLE problemas(clave TEXT PRIMARY KEY, nivel TEXT NOT NULL, texto TEXT NOT NULL, hacer TEXT NOT NULL, espera INTEGER NOT NULL, correo INTEGER NOT NULL,
  desde REAL NOT NULL, bien REAL, avisado REAL);
CREATE TABLE comprobaciones(cuando REAL PRIMARY KEY, resultado TEXT NOT NULL CHECK(resultado IN('bien','mal','luego')), texto TEXT NOT NULL, segundos REAL NOT NULL, quien TEXT NOT NULL, que TEXT NOT NULL DEFAULT 'escritorio');
INSERT INTO plantillas VALUES('sin-plantilla','Sin plantilla','','ninguno','lista',0.0,NULL,0,'{}','',1,NULL,'');
INSERT INTO categorias VALUES('general','General','');
CREATE TRIGGER sesion_abre AFTER INSERT ON sesiones BEGIN
  INSERT INTO accesos(huella,persona,usuario,nombre,rol,grupo,categoria,desde)
  SELECT NEW.huella,id,usuario,nombre,rol,grupo,categoria,unixepoch('now','subsec') FROM personas WHERE id=NEW.persona; END;
CREATE TRIGGER sesion_cierra AFTER DELETE ON sesiones BEGIN
  UPDATE accesos SET hasta=MIN(OLD.caduca,unixepoch('now','subsec')), huella=NULL WHERE huella=OLD.huella; END;
CREATE TRIGGER suplencia_cierra AFTER DELETE ON suplencias BEGIN DELETE FROM sesiones WHERE huella IN(OLD.volver,OLD.huella); END;
CREATE TRIGGER clave_cambia AFTER UPDATE OF clave ON personas WHEN OLD.clave<>NEW.clave BEGIN
  UPDATE personas SET motivo_clave='' WHERE id=NEW.id;
  INSERT INTO claves_antes(persona,clave) SELECT NEW.id, OLD.clave WHERE OLD.clave<>'externa$$' AND EXISTS(SELECT 1 FROM ajustes WHERE clave LIKE 'politica:%' AND json_extract(valor,'$.ultimas')>0);
  DELETE FROM claves_antes WHERE persona=NEW.id AND n NOT IN(SELECT n FROM claves_antes WHERE persona=NEW.id ORDER BY n DESC LIMIT 10); END;
CREATE TRIGGER claves_api_fuera AFTER UPDATE OF clave ON personas BEGIN DELETE FROM claves_api WHERE persona=NEW.id; DELETE FROM fichas WHERE persona=NEW.id; END;
CREATE TRIGGER papelera_escritorio AFTER UPDATE OF dueno ON escritorios BEGIN UPDATE papelera SET dueno=NEW.dueno WHERE tipo='escritorio' AND objeto=NEW.id; END;
CREATE TRIGGER papelera_plantilla AFTER UPDATE OF dueno ON plantillas BEGIN UPDATE papelera SET dueno=NEW.dueno WHERE tipo='plantilla' AND objeto=NEW.id; END;
CREATE TRIGGER papelera_quien AFTER DELETE ON personas BEGIN UPDATE papelera SET quien=NULL WHERE quien=OLD.id; UPDATE puntos SET quien=NULL WHERE quien=OLD.id; END;
