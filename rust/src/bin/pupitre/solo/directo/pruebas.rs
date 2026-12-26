//! Lo que no se ve por HTTP, o tardaría minutos en verse.
use super::*;

const BASE: &str = "
CREATE TABLE copiloto_despliegues(despliegue TEXT PRIMARY KEY);
CREATE TABLE personas(id INTEGER PRIMARY KEY,usuario TEXT,nombre TEXT,grupo TEXT,rol TEXT,categoria TEXT);
CREATE TABLE escritorios(id TEXT PRIMARY KEY,dueno INTEGER,estado TEXT,generacion INTEGER DEFAULT 1,despliegue TEXT,pieza TEXT);
CREATE TABLE docencia(persona INTEGER,grupo TEXT);
CREATE TABLE secundarios(persona INTEGER,grupo TEXT);
CREATE TABLE despliegues(id TEXT,nombre TEXT,dueno INTEGER,categoria TEXT,visible INTEGER DEFAULT 1,borrando INTEGER DEFAULT 0);
CREATE TABLE codocentes(despliegue TEXT,persona INTEGER);
CREATE TABLE despliegue_para(despliegue TEXT,con TEXT,valor TEXT);
CREATE TABLE despliegue_ocultos(pieza TEXT,persona INTEGER);
CREATE TABLE examenes(id TEXT,titulo TEXT,permite TEXT,grabar INTEGER DEFAULT 0);
CREATE TABLE examen_puestos(examen TEXT,escritorio TEXT,persona INTEGER,fase TEXT,bloqueado INTEGER,visto REAL);
CREATE TABLE ayudas(id INTEGER,persona INTEGER,escritorio TEXT,cuando REAL,atendida REAL);
CREATE TABLE mensajes(id INTEGER,persona INTEGER,de TEXT,texto TEXT,cuando REAL,leido REAL);
CREATE TABLE tareas(id TEXT,titulo TEXT,detalle TEXT,carpeta TEXT,limite REAL,recoge INTEGER,creado REAL,autor INTEGER,estado TEXT);
CREATE TABLE tarea_para(tarea TEXT,escritorio TEXT,persona INTEGER,reparto TEXT,entrega TEXT,entrega_aviso TEXT,entrega_cuando REAL,entrega_por TEXT,n INTEGER);
CREATE TABLE lti_cursos(id INTEGER PRIMARY KEY,nombre TEXT);
CREATE TABLE registro(cuando REAL,quien TEXT,que TEXT);
INSERT INTO personas VALUES(1,'admin','Admin','','admin','general'),(3,'doc','Doc','','docente','general'),(4,'ana','Ana','A','alumno','general'),
  (5,'luis','Luis','A','alumno','general'),(7,'codo','Codo','','docente','general'),(9,'otro','Otro','','docente','general');
INSERT INTO docencia VALUES(3,'A'),(9,'A');
INSERT INTO escritorios(id,dueno,estado,despliegue) VALUES('e',4,'listo','d'),('l',5,'listo','d'),('m',3,'listo',NULL);
INSERT INTO despliegues(id,nombre,dueno,categoria) VALUES('d','Taller',3,'general');
INSERT INTO codocentes VALUES('d',7);
INSERT INTO tareas VALUES('t','Memoria','','c',NULL,1,1,3,'activa');
INSERT INTO tarea_para VALUES('t','e',4,'hecho','copiando','',NULL,NULL,0);";

struct Banco {
    bd: Escritor,
    motor: Central,
    aula: Aula,
}
impl Banco {
    fn nuevo() -> Result<Self, Error> {
        let bd = Connection::open_in_memory()?;
        bd.execute_batch(BASE)?;
        bd.pragma_update(None, "user_version", sesion::ESQUEMA)?;
        Ok(Self {
            bd: Escritor(bd),
            motor: Central::Simulado(Simulado::nuevo([])),
            aula: Aula::default(),
        })
    }
    fn persona(&self, id: i64) -> Result<Persona, Error> {
        Ok(persona(&self.bd.0, id)?.ok_or("Falta la persona.")?)
    }
    /// Código y registro de una petición de esa persona.
    fn pide(&mut self, quien: i64, que: &str, datos: Value) -> Result<(u16, String), Error> {
        let persona = self.persona(quien)?;
        let camino = ["aula", que];
        let ruta = ruta(&Method::POST, &camino).ok_or("Falta la ruta.")?;
        assert!(ruta.rol == Rol::Docente && !ruta.personal);
        let bd = self.bd.0.transaction()?;
        let r = (ruta.ejecutar)(&mut Contexto {
            bd: &bd,
            persona: &persona,
            datos: &datos,
            uri: &hyper::Uri::default(),
            camino: &camino,
            ahora: 1.,
            huella: "",
            ip: std::net::Ipv4Addr::LOCALHOST.into(),
            seguro: false,
            ficha_https: None,
            fallo_correo: 0.,
            motor: &mut self.motor,
            aula: &mut self.aula,
            equipos: &mut Default::default(),
            temporales: &[],
            moviendo: &[],
        })?;
        Ok((
            r.respuesta.status().as_u16(),
            r.registro.unwrap_or_default(),
        ))
    }
    fn situacion(&self, quien: i64, id: &str, dueno: i64) -> Result<Value, Error> {
        self.aula
            .situacion(&self.bd.0, &self.persona(quien)?, id, dueno)
    }
}
fn grupo() -> Value {
    json!({"ambito":{"tipo":"grupo","valor":"general/A"},"escritorio":"e"})
}
fn taller() -> Value {
    json!({"ambito":{"tipo":"despliegue","valor":"d"},"escritorio":"l"})
}

#[test]
fn suelta_quien_lo_puso_o_quien_gobierna() -> Result<(), Error> {
    let mut b = Banco::nuevo()?;
    b.pide(3, "bloquear", grupo())?;
    b.pide(7, "bloquear", taller())?;
    b.pide(3, "mostrar", grupo())?;
    b.pide(7, "mostrar", taller())?;
    let ids = |b: &Banco| -> Vec<Value> {
        let l = b.aula.bloqueos.iter();
        l.chain(b.aula.muestras.iter().map(|m| &m.puesto))
            .map(|x| json!({"id":x.id}))
            .collect()
    };
    let l = ids(&b);
    assert!(
        l.len() == 4
            && l.iter()
                .all(|x| x["id"].as_str().is_some_and(|s| s.len() == 8))
    );
    // Codo no lleva el grupo. Otro lleva el grupo, pero no el despliegue.
    assert_eq!(b.pide(7, "soltar", l[0].clone())?.0, 400);
    assert_eq!(b.pide(7, "no-mostrar", l[2].clone())?.0, 400);
    assert_eq!(b.pide(9, "soltar", l[1].clone())?.0, 404);
    assert_eq!(b.pide(9, "no-mostrar", l[3].clone())?.0, 404);
    // Cada lista tiene los suyos.
    assert_eq!(b.pide(3, "soltar", l[2].clone())?, (200, String::new()));
    assert_eq!(b.pide(3, "no-mostrar", l[0].clone())?, (200, String::new()));
    assert_eq!(ids(&b), l);
    assert_eq!(b.situacion(4, "e", 4)?["bloqueo"], json!({"de":"Doc"}));
    let bien = |s: &str| (200, s.to_owned());
    assert_eq!(
        b.pide(9, "soltar", l[0].clone())?,
        bien("Suelta la clase «A»")
    );
    assert_eq!(b.pide(9, "soltar", l[0].clone())?, bien(""));
    assert_eq!(b.situacion(4, "e", 4)?["bloqueo"], json!({"de":"Codo"}));
    assert_eq!(
        b.pide(7, "soltar", l[1].clone())?,
        bien("Suelta la clase «Taller»")
    );
    assert_eq!(b.situacion(4, "e", 4)?["bloqueo"], Value::Null);
    assert_eq!(
        b.pide(3, "no-mostrar", l[3].clone())?,
        bien("Deja de mostrar una pantalla a «Taller»")
    );
    assert_eq!(b.situacion(5, "l", 5)?["muestra"]["escritorio"], "e");
    assert_eq!(
        b.pide(3, "no-mostrar", l[2].clone())?,
        bien("Deja de mostrar una pantalla a «A»")
    );
    assert_eq!(b.situacion(5, "l", 5)?["muestra"], Value::Null);
    // Quien lo puso puede quitarlo aunque ya no lleve el grupo.
    b.pide(3, "bloquear", grupo())?;
    let suyo = ids(&b).remove(0);
    b.bd.0.execute("DELETE FROM docencia WHERE persona=3", [])?;
    assert_eq!(b.pide(3, "soltar", suyo)?, bien("Suelta la clase «A»"));
    Ok(())
}

#[test]
fn vence_lo_de_quien_se_va() -> Result<(), Error> {
    let mut b = Banco::nuevo()?;
    b.pide(3, "bloquear", grupo())?;
    b.pide(7, "mostrar", taller())?;
    b.pide(3, "modo", json!({"escritorio":"e","modo":"controlar"}))?;
    let t = Instant::now();
    let en = |s| t + Duration::from_secs(s);
    let modo = |b: &Banco| b.situacion(3, "e", 4).map(|x| x["modo"].clone());
    revisar(&mut b.bd, &mut b.aula, en(19))?;
    assert_eq!(modo(&b)?, "controlar");
    revisar(&mut b.bd, &mut b.aula, en(21))?;
    assert_eq!(modo(&b)?, "mirar");
    b.aula.vistos.insert(7, en(60));
    revisar(&mut b.bd, &mut b.aula, en(99))?;
    assert_eq!((b.aula.bloqueos.len(), b.aula.muestras.len()), (1, 1));
    // Si no se puede apuntar, sigue bloqueado y se vuelve a intentar.
    b.bd.0.execute_batch(
        "CREATE TRIGGER no BEFORE INSERT ON registro BEGIN SELECT RAISE(ABORT,'fallo'); END",
    )?;
    assert!(revisar(&mut b.bd, &mut b.aula, en(101)).is_err());
    assert_eq!(b.aula.bloqueos.len(), 1);
    b.bd.0.execute_batch("DROP TRIGGER no")?;
    let mut pulso = b.aula.pulso.subscribe();
    pulso.borrow_and_update();
    revisar(&mut b.bd, &mut b.aula, en(101))?;
    assert!(pulso.has_changed()?);
    assert_eq!((b.aula.bloqueos.len(), b.aula.muestras.len()), (0, 1));
    let que: (String, String) =
        b.bd.0
            .query_row("SELECT quien,que FROM registro", [], |f| {
                Ok((f.get(0)?, f.get(1)?))
            })?;
    assert_eq!(
        que,
        (
            "portal".into(),
            "Suelta la clase «A»: Doc ya no está".into()
        )
    );
    // Lo que se enseña se retira sin apuntarlo.
    revisar(&mut b.bd, &mut b.aula, en(161))?;
    assert!(b.aula.ocioso());
    assert_eq!(
        b.bd.0
            .query_row("SELECT count(*) FROM registro", [], |f| f.get::<_, i64>(0))?,
        1
    );
    Ok(())
}

#[test]
fn quien_esta_dentro() -> Result<(), Error> {
    let b = Banco::nuevo()?;
    let entra = |persona, nombre: &str, suplente| {
        b.aula.entrar(Dentro {
            escritorio: "e".into(),
            persona,
            nombre: nombre.into(),
            suplente,
        })
    };
    let abre = |persona, nombre: &str, manda, enlace| -> Result<_, Error> {
        let deja = consolas::Deja {
            manda,
            comparte: true,
        };
        let c = Arc::new(consolas::Consola {
            control: None,
            escritorio: "e".into(),
            persona,
            nombre: nombre.into(),
            dueno: 4,
            propia: persona == 4,
            suplente: false,
            enlace,
            invitado: false,
            visor: "navegador",
            deja: watch::channel(deja).0,
            raton: Default::default(),
            conexion: None,
        });
        b.aula.abiertas.lista()?.push(c.clone());
        Ok(c)
    };
    let mira = |n: &str, modo: &str| json!({"nombre":n,"modo":modo});
    let ve = |quien| b.aula.quien_mira("e", Some(quien));
    let zoe = entra(3, "Zoe", false)?;
    let bea = entra(7, "Bea", false)?;
    assert_eq!(ve(4)?, json!([mira("Bea", "mirar"), mira("Zoe", "mirar")]));
    assert_eq!(ve(3)?, json!([mira("Bea", "mirar")]));
    abre(3, "Zoe", false, false)?;
    let consola = abre(3, "Zoe", true, false)?;
    abre(4, "Ana", true, false)?;
    assert_eq!(ve(7)?, json!([mira("Zoe", "controlar")]));
    assert_eq!((b.aula.cuantas("e", 3)?, b.aula.mirando("e")?), (1, 3));
    assert_eq!(b.aula.abiertas.puntero("e"), None);
    consola.mover(5, 700);
    assert_eq!(b.aula.abiertas.puntero("e"), Some((5, 700)));
    consola.deja.send_modify(|d| d.manda = false);
    assert_eq!(b.aula.abiertas.puntero("e"), None);
    abre(4, "Ana", true, true)?;
    let enlace = mira("Alguien con el enlace directo", "controlar");
    assert_eq!(
        ve(4)?,
        json!([enlace, mira("Bea", "mirar"), mira("Zoe", "mirar")])
    );
    b.aula.abiertas.lista()?.clear();
    drop((bea, zoe));
    // Administración viendo el portal como Ana: a Ana sí se le dice.
    let _suplente = entra(4, "Ana", true)?;
    assert_eq!(ve(4)?, json!([mira("Administración", "mirar")]));
    // Los asistentes de IA, aparte de su persona y solo mientras dure su rastro. La copia de cada petición ve lo mismo.
    assert_eq!(b.aula.quien_mira("l", None)?, json!([]));
    let mut pulso = b.aula.pulso.subscribe();
    pulso.borrow_and_update();
    let copia = b.aula.clone();
    for (quien, nombre, modo, seg) in [
        (3, "Zoe", "asistente", 60.),
        (3, "Zoe", "asistente-mira", 60.),
        (7, "Bea", "asistente", 0.),
    ] {
        copia.presentes.entra("l", quien, nombre.into(), modo, seg);
    }
    assert!(pulso.has_changed()?);
    assert_eq!(
        b.aula.quien_mira("l", Some(5))?,
        json!([mira("Zoe", "asistente"), mira("Zoe", "asistente-mira")])
    );
    assert_eq!(b.aula.quien_mira("l", Some(3))?, json!([]));
    assert_eq!(b.situacion(5, "l", 5)?["dentro"][0]["modo"], "asistente");
    assert_eq!(b.situacion(4, "e", 4)?["recogiendo"], "Memoria");
    assert_eq!(b.situacion(5, "l", 5)?["recogiendo"], Value::Null);
    Ok(())
}

/// Lo que lee `GET /api/estado` de las demás partes.
const PARTES: &str = "
    CREATE TABLE arranques(origen TEXT,de INTEGER,minutos INTEGER);
    CREATE TABLE tandas(id INTEGER PRIMARY KEY,origen TEXT,de INTEGER,hora REAL,creado REAL,parada INTEGER,cerrada INTEGER);
    CREATE TABLE tanda_puestos(tanda INTEGER,escritorio TEXT,hecho INTEGER,motivo TEXT);
ALTER TABLE personas ADD activa INTEGER DEFAULT 1;
ALTER TABLE despliegues ADD detalle TEXT;
ALTER TABLE despliegues ADD restaurable INTEGER;
ALTER TABLE despliegues ADD creado REAL;
CREATE TABLE despliegue_permisos(despliegue TEXT,puntos INTEGER,enlaces INTEGER);
CREATE TABLE enlaces(escritorio TEXT,quien INTEGER,caduca REAL);
ALTER TABLE tareas ADD despliegue TEXT;
ALTER TABLE tarea_para ADD lote TEXT;
CREATE TABLE tarea_archivos(tarea TEXT);
CREATE TABLE plantillas(id TEXT,nombre TEXT);
CREATE TABLE ajustes(clave TEXT,valor TEXT);
CREATE TABLE compartido(tipo TEXT,objeto TEXT,con TEXT,valor TEXT);
CREATE TABLE despliegue_piezas(id TEXT,despliegue TEXT,nombre TEXT,plantilla TEXT,ram INTEGER,cpu INTEGER,red TEXT,creado REAL);
CREATE TABLE redes(id INTEGER,nombre TEXT,clase TEXT,dueno INTEGER);
CREATE TABLE tarjetas(escritorio TEXT,red INTEGER,orden INTEGER);
CREATE TABLE recursos(id TEXT,nombre TEXT,activo INTEGER,obligatoria INTEGER,creado REAL);
CREATE TABLE usa(escritorio TEXT,recurso TEXT,hasta REAL);
CREATE TABLE recados(id INTEGER,persona INTEGER,texto TEXT);
CREATE TABLE reservas(id INTEGER,recurso TEXT,persona INTEGER,ambito TEXT,objeto TEXT,inicio REAL,fin REAL,unidades INTEGER,sitio INTEGER);
CREATE TABLE horarios(id INTEGER,activo INTEGER);
ALTER TABLE escritorios ADD entrega TEXT DEFAULT '';
CREATE TABLE maquinas_pedidas(id TEXT,titulo TEXT,autor INTEGER,tipo TEXT,valor TEXT,creado REAL);
CREATE TABLE maquinas_entregadas(id TEXT,pedida TEXT,persona INTEGER);
CREATE TABLE maquinas_turno(pedida TEXT,persona INTEGER,aviso TEXT);";

impl Banco {
    fn estado(&mut self, quien: i64) -> Result<Value, Error> {
        let p = self.persona(quien)?;
        let mut res = json!({"escritorios":[],"recursos":{}});
        self.aula.estado(&self.bd.0, &p, &mut res)?;
        let partes = estado_partes::Partes {
            aula: &mut self.aula,
            finales: &mut Default::default(),
            motor: &self.motor,
            windows: &Default::default(),
            asistente: &mut Default::default(),
            equipos: &Default::default(),
            copiando: false,
        };
        partes.poner(&self.bd.0, &p, &mut res)?;
        Ok(res)
    }
}

#[test]
fn pedir_el_estado_conserva_la_clase_parada() -> Result<(), Error> {
    let mut b = Banco::nuevo()?;
    b.bd.0.execute_batch(PARTES)?;
    b.pide(3, "bloquear", grupo())?;
    b.pide(3, "mostrar", grupo())?;
    let escrito = |b: &Banco| -> Result<i64, Error> {
        Ok(b.bd
            .0
            .query_row("SELECT total_changes()", [], |f| f.get(0))?)
    };
    let antes = escrito(&b)?;
    // Lleva rato sin decir nada y no tiene ningún canal abierto.
    let hace = |s| Instant::now().checked_sub(Duration::from_secs(s));
    for _ in 0..3 {
        b.aula
            .vistos
            .insert(3, hace(95).ok_or("Falta tiempo en marcha.")?);
        let e = b.estado(3)?;
        assert_eq!(
            (&e["bloqueos"][0]["de"], &e["muestras"][0]["escritorio"]),
            (&json!("Doc"), &json!("e"))
        );
        let luego = Instant::now() + Duration::from_secs(95);
        revisar(&mut b.bd, &mut b.aula, luego)?;
        assert_eq!((b.aula.bloqueos.len(), b.aula.muestras.len()), (1, 1));
    }
    assert_eq!(escrito(&b)?, antes);
    // Que lo pida otra persona no cuenta. Codo ni lo ve, porque no lleva el grupo.
    let luego = Instant::now() + Duration::from_secs(101);
    for (quien, n) in [(9, 1), (7, 0), (1, 1)] {
        let e = b.estado(quien)?;
        assert_eq!(e["bloqueos"].as_array().map(Vec::len), Some(n), "{quien}");
    }
    assert!(b.estado(4)?.get("bloqueos").is_none());
    revisar(&mut b.bd, &mut b.aula, luego)?;
    assert_eq!((b.aula.bloqueos.len(), b.aula.muestras.len()), (0, 0));
    assert_eq!(b.estado(3)?["bloqueos"], json!([]));
    Ok(())
}
