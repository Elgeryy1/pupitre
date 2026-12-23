use super::*;
use pupitre::horarios::{self, Horarios};

// Si el despliegue ya no existe, la entrega se rige por su autor y categoría.
pub(crate) fn gobierna(bd: &Connection, p: &Persona, id: &str) -> Result<Option<bool>, Error> {
    gobierna_como(bd, p, id, false)
}

/// Si el rol ?1 de la categoría ?2 con el número ?3 gobierna el despliegue `d`. ?4 es `principal`.
pub(crate) const GOBIERNA: &str = "(?1='admin' OR
        (?1='gestor' AND d.categoria=?2 AND NOT EXISTS(
            SELECT 1 FROM escritorios e JOIN personas q ON q.id=e.dueno WHERE e.despliegue=d.id AND q.categoria<>?2))
        OR (?1<>'alumno' AND (coalesce(d.dueno=?3,0) OR NOT ?4 AND EXISTS(
            SELECT 1 FROM codocentes WHERE despliegue=d.id AND persona=?3))))";

/// `principal`: borrar, cambiar de dueño y elegir codocentes. Los codocentes no pueden.
pub(crate) fn gobierna_como(
    bd: &Connection,
    p: &Persona,
    id: &str,
    principal: bool,
) -> Result<Option<bool>, Error> {
    Ok(bd
        .query_row(
            &format!("SELECT {GOBIERNA} FROM despliegues d WHERE d.id=?5"),
            params![p.rol.nombre(), p.categoria, p.id, principal, id],
            |r| r.get(0),
        )
        .optional()?)
}

pub(super) fn tarea(bd: &Connection, p: &Persona, id: &str) -> Result<Respuesta, Error> {
    let falta = || inexistente("Esa tarea no existe.");
    let Some(mut t)=filas(bd,"SELECT id,titulo,detalle,carpeta,creado,limite,recoge,estado,cerrada,despliegue,autor FROM tareas WHERE id=?",[id])?.pop() else{return Ok(falta())};
    let autor = t
        .as_object_mut()
        .and_then(|x| x.remove("autor"))
        .and_then(|v| v.as_i64());
    if p.rol != Rol::Admin
        && !autor
            .map(|i| p.alcanza(bd, i))
            .transpose()?
            .unwrap_or(false)
    {
        let d = t["despliegue"].as_str().unwrap_or_default();
        if d.is_empty() || gobierna(bd, p, d)? != Some(true) {
            return Ok(falta());
        }
    }
    t["archivos"] = Value::Array(filas(
        bd,
        "SELECT ruta,tamano FROM tarea_archivos WHERE tarea=? ORDER BY ruta",
        [id],
    )?);
    // Solo se respeta la hora solicitada si se recogió enseguida y sin reiniciar.
    t["personas"]=Value::Array(filas(bd,"WITH entregada AS (
        SELECT x.*, t.limite, x.entrega_pedida<>0 AND x.entrega_cuando-x.entrega_pedida<=300
        AND coalesce(x.entrega_encendido,0)<=x.entrega_pedida AS fiel
        FROM tarea_para x JOIN tareas t ON t.id=x.tarea WHERE x.tarea=?)
        SELECT x.escritorio,x.persona,x.nombre,x.usuario,x.grupo,x.reparto,x.reparto_aviso,x.reparto_cuando,
        x.entrega,x.entrega_aviso,x.entrega_cuando,x.entrega_por,x.n,x.bytes,e.estado,
        CASE WHEN coalesce(x.lote,'')='' THEN ''
          WHEN x.entrega_por='limite' THEN CASE WHEN fiel THEN 'al_acabar' ELSE 'tras_plazo' END
          WHEN coalesce(x.limite,0)=0 OR (CASE WHEN fiel THEN x.entrega_pedida ELSE x.entrega_cuando END)<=x.limite THEN 'a_tiempo'
          WHEN x.entrega_por='alumno' THEN 'tarde' ELSE 'tras_plazo' END AS como
        FROM entregada x LEFT JOIN escritorios e ON e.id=x.escritorio ORDER BY x.grupo,x.nombre",[id])?);
    Ok(ok(t))
}

/// Con el alcance del portal: un docente llega también a los escritorios de sus despliegues.
pub(crate) fn horarios_de(bd: &Connection) -> Horarios<'_> {
    let mut h = Horarios::nuevo(bd);
    h.alcance = |p| {
        let (mut donde, mut args) = p.alcance("p");
        if p.rol == Rol::Docente {
            donde = format!(
                "({donde} OR e.despliegue IN (SELECT id FROM despliegues WHERE dueno=? UNION SELECT despliegue FROM codocentes WHERE persona=?))"
            );
            args.extend([rusqlite::types::Value::Integer(p.id), p.id.into()]);
        }
        (donde, args)
    };
    h
}

pub(super) fn horarios(bd: &Connection, p: &Persona) -> Result<Value, horarios::Error> {
    let h = horarios_de(bd);
    let mut lista = vec![];
    for x in h.lista(p)? {
        lista.push(json!({"id":x.id,"nombre":x.nombre,"ambito":x.ambito,"objeto":x.objeto,"dias":x.dias,
            "encender":x.encender,"apagar":x.apagar,"activo":i64::from(x.activo),"saltar":x.saltar,"resultado":x.resultado,
            "cuantos":h.escritorios(&x)?.len(),"pausa":h.pausa(&x)?,"de":h.responsable(&x)?.map(|(_,n)|n).unwrap_or_default()}));
    }
    Ok(json!({"horarios":lista,"festivos":h.festivos()?}))
}
#[test]
fn temporal_despliegue_sin_dueno() {
    let bd = Connection::open_in_memory().unwrap();
    bd.execute_batch(horarios::ESQUEMA).unwrap();
    bd.execute_batch("CREATE TABLE personas(id INTEGER,nombre TEXT,rol TEXT,categoria TEXT,grupo TEXT);
        CREATE TABLE secundarios(persona,grupo);CREATE TABLE docencia(persona,grupo);CREATE TABLE codocentes(despliegue,persona);
        CREATE TABLE despliegues(id TEXT,dueno INTEGER,categoria TEXT);CREATE TABLE despliegue_para(despliegue,con,valor);
        CREATE TABLE escritorios(id TEXT,dueno INTEGER,despliegue TEXT,estado TEXT);CREATE TABLE ajustes(clave TEXT,valor TEXT);
        INSERT INTO personas VALUES(1,'Jefa','admin','general',''),(2,'Leo','docente','otra','');
        INSERT INTO despliegues VALUES('d',2,'general');
        INSERT INTO horarios(nombre,persona,ambito,objeto,dias,creado) VALUES('h',2,'despliegue','d','0',0);").unwrap();
    let p = Persona { id: 1, rol: Rol::Admin, categoria: "general".into() };
    assert!(horarios(&bd, &p).is_ok(), "con dueño");
    bd.execute_batch("UPDATE despliegues SET dueno=NULL").unwrap();
    let r = horarios(&bd, &p);
    assert!(r.is_ok(), "sin dueño: {r:?}");
}
