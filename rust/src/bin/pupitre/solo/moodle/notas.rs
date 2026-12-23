//! Notas: borrador, publicación y cola hacia el aula virtual.
use super::*;
use cursos::{Curso, lleva};
use protocolo::Nota;

pub(super) const MAXIMO: i64 = 10;

/// La actividad y su curso, si quien pide pone notas en él.
fn la_actividad(c: &Contexto<'_>, id: i64) -> Bien<(Value, Curso)> {
    let a = filas(c.bd, "SELECT * FROM lti_actividades WHERE id=?", [id])?.pop();
    if let Some(a) = a
        && let Some(x) = cursos::curso(c.bd, a["curso"].as_i64().unwrap_or_default())?
        && lleva(c.bd, c.persona, &x)?
    {
        return Ok((a, x));
    }
    no(404, "Esa actividad no existe.")
}

fn los_cursos(bd: &Connection, p: &Persona) -> Bien<Vec<Curso>> {
    let ids = bd
        .prepare("SELECT id FROM lti_cursos ORDER BY nombre")?
        .query_map([], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    let mut res = vec![];
    for id in ids {
        if let Some(c) = cursos::curso(bd, id)?
            && lleva(bd, p, &c)?
        {
            res.push(c);
        }
    }
    Ok(res)
}

/// Actividades del aula virtual en las que pone notas.
pub(super) fn actividades(c: &mut Contexto<'_>) -> Bien<Cambio> {
    let mut res = vec![];
    for x in los_cursos(c.bd, c.persona)? {
        let (plataforma, alumnos): (String, i64) = c.bd.query_row(
            "SELECT nombre,(SELECT COUNT(*) FROM lti_miembros WHERE curso=?1 AND rol='alumno') FROM lti_plataformas WHERE id=?2",
            params![x.id, x.plataforma],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        let cuenta = |estado: &str, como: &str| {
            format!(
                "(SELECT COUNT(*) FROM lti_notas WHERE actividad=a.id AND estado='{estado}') {como}"
            )
        };
        let sql = format!(
            "SELECT a.id,a.titulo,a.curso curso_id,a.visto,a.columna IS NOT NULL con_nota,r.titulo recurso,{},{},{} FROM lti_actividades a LEFT JOIN lti_recursos r ON r.id=a.recurso WHERE a.curso=? ORDER BY a.titulo",
            cuenta("espera", "espera"),
            cuenta("enviada", "enviadas"),
            cuenta("fallo", "fallos")
        );
        for mut a in filas(c.bd, &sql, [x.id])? {
            a["curso"] = json!(x.nombre);
            a["grupo"] = json!(x.grupo);
            a["plataforma"] = json!(plataforma);
            a["alumnos"] = json!(alumnos);
            res.push(a);
        }
    }
    Ok(Cambio::json(StatusCode::OK, res.into(), None))
}

/// La práctica de un despliegue. Con varias en el mismo no se sabe de cuál es la columna.
fn reparto(bd: &Connection, tipo: &str, objeto: &str) -> Bien<Option<String>> {
    if tipo != "despliegue" {
        return Ok(None);
    }
    let l = bd
        .prepare("SELECT id FROM practica_repartos WHERE despliegue=? LIMIT 2")?
        .query_map([objeto], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    Ok(match l.as_slice() {
        [uno] => Some(uno.clone()),
        _ => None,
    })
}

/// Alumnado de una actividad con sus notas y cómo va cada envío.
pub(super) fn actividad(c: &mut Contexto<'_>, id: i64) -> Bien<Cambio> {
    let (a, x) = la_actividad(c, id)?;
    let rec = filas(
        c.bd,
        "SELECT tipo,objeto,titulo FROM lti_recursos WHERE id=?",
        [a["recurso"].as_str()],
    )?
    .pop()
    .unwrap_or_default();
    let (tipo, objeto) = (texto_de(&rec, "tipo"), texto_de(&rec, "objeto"));
    let alumnos = filas(
        c.bd,
        "SELECT p.id,p.nombre,n.nota,COALESCE(n.comentario,'') comentario,n.pub_nota*?1/n.pub_maximo pub_nota,n.pub_comentario,COALESCE(n.estado,'') estado,COALESCE(n.error,'') error,n.sello publicada,n.enviada,
        (SELECT id FROM escritorios WHERE dueno=p.id AND despliegue=?2 AND estado NOT IN('papelera','desechando') ORDER BY creado LIMIT 1) escritorio
        FROM lti_miembros m JOIN personas p ON p.id=m.persona LEFT JOIN lti_notas n ON n.persona=p.id AND n.actividad=?3 WHERE m.curso=?4 AND m.rol='alumno' ORDER BY p.nombre",
        params![MAXIMO, if tipo == "despliegue" { objeto } else { "" }, id, x.id],
    )?;
    let con_nota = !vacio(&a["columna"]);
    let lista = x.lista.is_some_and(|s| !s.is_empty());
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"id":id,"titulo":a["titulo"],"curso":x.nombre,"curso_id":x.id,"grupo":x.grupo,"lista":lista,"mirado":x.mirado,"fallo":x.fallo,
            "maximo":MAXIMO,"con_nota":con_nota,"recurso":rec["titulo"],"practica":reparto(c.bd, tipo, objeto)?,"alumnos":alumnos}),
        None,
    ))
}

fn con_columna(a: &Value) -> Bien<()> {
    if vacio(&a["columna"]) {
        return no(
            409,
            "El aula virtual no ha dado una columna de notas a esta actividad. En Moodle, edítala, permite que la herramienta ponga calificaciones y ábrela otra vez.",
        );
    }
    Ok(())
}

/// Guarda notas como borrador o las publica.
pub(super) fn poner(c: &mut Contexto<'_>, id: i64) -> Bien<Cambio> {
    let d = c.datos;
    let (a, x) = la_actividad(c, id)?;
    let publicar = d["publicar"] == true;
    let Some(l) = d["notas"]
        .as_array()
        .filter(|l| (1..=500).contains(&l.len()))
    else {
        return no(400, "Escribe al menos una nota.");
    };
    let mut poner = vec![];
    for y in l {
        let q = y["persona"].as_i64();
        if q.is_none()
            || !c
                .bd
                .prepare("SELECT 1 FROM lti_miembros WHERE curso=? AND persona=? AND rol='alumno'")?
                .exists(params![x.id, q])?
        {
            return no(404, "Esa persona no está en el curso.");
        }
        let nota = match &y["nota"] {
            Value::Null if !publicar => None,
            n => match n.as_f64().filter(|n| (0. ..=MAXIMO as f64).contains(n)) {
                // Dos decimales, redondeando como Python.
                Some(n) => Some(format!("{n:.2}").parse().unwrap_or(n)),
                None => return no(400, format!("La nota va de 0 a {MAXIMO}.")),
            },
        };
        let com = if vacio(&y["comentario"]) {
            Some("")
        } else {
            y["comentario"].as_str()
        };
        let com = com.filter(|s| {
            s.chars().count() <= 5000
                && s.chars()
                    .all(|c| imprimible(c) || matches!(c, '\n' | '\t' | '\r'))
        });
        let Some(com) = com else {
            return no(400, "Revisa el comentario: 5000 caracteres como mucho.");
        };
        poner.push((q.unwrap_or_default(), nota, com.trim()));
    }
    if publicar {
        con_columna(&a)?;
    }
    for (q, nota, com) in &poner {
        borrador(c.bd, id, *q, *nota, com)?;
        if publicar {
            a_la_cola(c.bd, id, *q, *nota, com, c.persona.id)?;
        }
    }
    let n = poner.len();
    let nota = publicar.then(|| {
        format!(
            "Publica {n} {} de «{}» ({})",
            if n == 1 { "nota" } else { "notas" },
            texto_de(&a, "titulo"),
            x.nombre
        )
    });
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), nota))
}

fn borrador(bd: &Connection, act: i64, q: i64, nota: Option<f64>, com: &str) -> Bien<()> {
    bd.execute(
        "INSERT INTO lti_notas(actividad,persona,nota,comentario) VALUES(?,?,?,?) ON CONFLICT(actividad,persona) DO UPDATE SET nota=excluded.nota,comentario=excluded.comentario",
        params![act, q, nota, com],
    )?;
    Ok(())
}

/// Lo publicado se copia aparte: seguir editando el borrador no cambia lo que se envía.
/// Publicar otra vez lo mismo no hace nada si ya está en camino.
fn a_la_cola(
    bd: &Connection,
    act: i64,
    q: i64,
    nota: Option<f64>,
    com: &str,
    autor: i64,
) -> Bien<()> {
    bd.execute(
        "UPDATE lti_notas SET pub_nota=?3,pub_maximo=?4,pub_comentario=?5,sello=MAX(?6,sello+1),estado='espera',intentos=0,proxima=0,error='',autor=?7
         WHERE actividad=?1 AND persona=?2 AND NOT(estado='espera' AND pub_nota IS ?3 AND pub_maximo IS ?4 AND pub_comentario IS ?5)",
        params![act, q, nota, MAXIMO as f64, com, segundos()? as i64, autor],
    )?;
    Ok(())
}

/// Lo que «Prácticas» tiene que llamar al publicar una nota (de 0 a 10) o al retirarla (None).
/// Devuelve si hay algo que enviar. Todavía no la llama nadie: esa parte se está pasando a la vez.
pub(in super::super) fn al_publicar(
    bd: &Connection,
    (cual, despliegue): (&str, &str),
    q: i64,
    nota: Option<f64>,
    com: &str,
    autor: i64,
) -> Result<bool, Error> {
    let mut l = bd.prepare(
        "SELECT a.id FROM lti_actividades a JOIN lti_recursos r ON r.id=a.recurso JOIN lti_miembros m ON m.curso=a.curso AND m.persona=?1 AND m.rol='alumno'
         WHERE r.tipo='despliegue' AND r.objeto=?2 AND a.columna IS NOT NULL
         AND (SELECT COUNT(*) FROM practica_repartos WHERE despliegue=?2)=1 AND EXISTS(SELECT 1 FROM practica_repartos WHERE despliegue=?2 AND id=?3)
         AND (?4 OR EXISTS(SELECT 1 FROM lti_notas WHERE actividad=a.id AND persona=?1 AND pub_nota IS NOT NULL))",
    )?;
    let l = l
        .query_map(params![q, despliegue, cual, nota.is_some()], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    for a in &l {
        borrador(bd, *a, q, nota, com)
            .and_then(|()| a_la_cola(bd, *a, q, nota, com, autor))
            .map_err(|_| "No se ha podido preparar la nota para el aula virtual.")?;
    }
    Ok(!l.is_empty())
}

/// Vuelve a enviar las notas que fallaron.
pub(super) fn reintentar(c: &mut Contexto<'_>, id: i64) -> Bien<Cambio> {
    let (a, _) = la_actividad(c, id)?;
    con_columna(&a)?;
    c.bd.execute("UPDATE lti_notas SET estado='espera',intentos=0,proxima=0,error='' WHERE actividad=? AND estado='fallo'", [id])?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

/// Solo para quien pone notas en algún curso: así, sin Moodle no se ve nada de esto.
/// La pantalla se vuelve a pedir cuando esto cambia: con el recuento solo, una nota enviada entre dos miradas no se notaría.
pub(in super::super) fn estado(bd: &Connection, p: &Persona) -> Result<Option<Value>, Error> {
    if !p.al_menos(Rol::Docente) {
        return Ok(None);
    }
    let l = los_cursos(bd, p).map_err(|_| "No se han podido leer los cursos.")?;
    if l.is_empty() {
        return Ok(None);
    }
    let l: Value = l.into_iter().map(|c| c.id).collect();
    let mut res = json!({});
    for x in filas(
        bd,
        "SELECT n.estado,COUNT(*) n,SUM(n.sello) s,SUM(n.intentos) i FROM lti_notas n JOIN lti_actividades a ON a.id=n.actividad WHERE n.estado<>'' AND a.curso IN(SELECT value FROM json_each(?)) GROUP BY n.estado",
        [l.to_string()],
    )? {
        res[texto_de(&x, "estado")] = json!([x["n"], x["s"], x["i"]]);
    }
    Ok(Some(res))
}

struct Envio {
    actividad: i64,
    persona: i64,
    plataforma: String,
    sub: Option<String>,
    columna: Option<String>,
    intentos: i64,
    nota: Nota,
}

impl PortalSolo {
    /// Las que se acaban de publicar en «Prácticas» no esperan a la vuelta completa.
    fn notas_nuevas(&self) -> Result<bool, Error> {
        let e = self.estado()?;
        let sql = "SELECT 1 FROM lti_notas WHERE estado='espera' AND proxima=0";
        Ok(e.bd.0.prepare(sql)?.exists([])?)
    }
    /// La cola. Si el portal cae a medias, la nota sigue en espera y se repite con el mismo sello: el aula virtual no la cuenta dos veces.
    pub(super) fn enviar_notas(&self) -> Result<(), Error> {
        let _turno = self
            .moodle
            .mandando
            .lock()
            .unwrap_or_else(|e| e.into_inner());
        let l = {
            let e = self.estado()?;
            let mut l = e.bd.0.prepare(
                "SELECT n.actividad,n.persona,c.plataforma,i.sub,a.columna,n.intentos,n.pub_nota,n.pub_maximo,n.pub_comentario,n.sello
                 FROM lti_notas n JOIN lti_actividades a ON a.id=n.actividad JOIN lti_cursos c ON c.id=a.curso JOIN lti_plataformas v ON v.id=c.plataforma AND v.activa=1
                 LEFT JOIN lti_identidades i ON i.plataforma=c.plataforma AND i.persona=n.persona WHERE n.estado='espera' AND n.proxima<=? ORDER BY n.proxima,n.sello LIMIT 100",
            )?;
            l.query_map([segundos()?], |r| {
                Ok(Envio {
                    actividad: r.get(0)?,
                    persona: r.get(1)?,
                    plataforma: r.get(2)?,
                    sub: r.get(3)?,
                    columna: r.get(4)?,
                    intentos: r.get(5)?,
                    nota: Nota {
                        nota: r.get(6)?,
                        maximo: r.get::<_, Option<f64>>(7)?.unwrap_or_default(),
                        comentario: r.get::<_, Option<String>>(8)?.unwrap_or_default(),
                        sello: r.get(9)?,
                    },
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?
        };
        for n in l {
            let intentos = n.intentos + 1;
            let (estado, fallo, proxima) = match self.enviar_nota(&n) {
                Ok(()) => ("enviada", String::new(), 0.),
                Err(Mal::Luego(m)) => (
                    if intentos < 12 { "espera" } else { "fallo" },
                    format!("No ha llegado: {m}."),
                    segundos()? + (15. * 2f64.powi(intentos as i32)).min(3600.),
                ),
                Err(Mal::No(_, m)) => ("fallo", m, 0.),
                Err(_) => {
                    eprintln!(
                        "No se ha podido enviar la nota {}/{}.",
                        n.actividad, n.persona
                    );
                    ("fallo", "Algo ha fallado al enviarla.".into(), 0.)
                }
            };
            // Si entretanto se ha publicado otra, esta fila ya no es la nuestra.
            self.estado()?.bd.0.execute(
                "UPDATE lti_notas SET estado=?,error=?,proxima=?,intentos=?,enviada=COALESCE(?,enviada) WHERE actividad=? AND persona=? AND sello=?",
                params![estado, fallo, proxima, intentos, (estado == "enviada").then(segundos).transpose()?, n.actividad, n.persona, n.nota.sello],
            )?;
        }
        Ok(())
    }

    fn enviar_nota(&self, n: &Envio) -> Bien<()> {
        let cliente = {
            let e = self.estado()?;
            match plataforma(&e.bd.0, &n.plataforma, true)? {
                Some(v) => Some(self.cliente_moodle(&e.bd.0, &v)?),
                None => None,
            }
        };
        let lleno = |s: &Option<String>| s.clone().filter(|s| !s.is_empty());
        let (Some(c), Some(sub), Some(columna)) = (cliente, lleno(&n.sub), lleno(&n.columna))
        else {
            return no(
                400,
                "Esta persona o esta actividad ya no están unidas al aula virtual.",
            );
        };
        c.poner_nota(&columna, &sub, &n.nota)
    }

    /// Lo que se hace cada poco: enviar notas, borrar entregas que ya no hacen falta y revisar un curso al día.
    fn tarea_moodle(&self) -> Result<(), Error> {
        self.estado()?
            .bd
            .0
            .execute("DELETE FROM lti_usados WHERE caduca<?", [segundos()?])?;
        self.enviar_notas()?;
        if let Err(Mal::Interno(e)) = self.apuntar_moodle(|bd| plugin::barrer(bd)) {
            return Err(e);
        }
        let c = {
            let e = self.estado()?;
            let id: Option<i64> = e.bd.0.query_row(
                "SELECT c.id FROM lti_cursos c JOIN lti_plataformas v ON v.id=c.plataforma AND v.activa=1 WHERE c.lista IS NOT NULL AND c.mirado<? AND EXISTS(SELECT 1 FROM lti_miembros WHERE curso=c.id) ORDER BY c.mirado LIMIT 1",
                [segundos()? - 86400.],
                |r| r.get(0),
            ).optional()?;
            match id.map(|id| cursos::curso(&e.bd.0, id)) {
                Some(Ok(c)) => c,
                _ => None,
            }
        };
        if let Some(c) = c
            && let Err(Mal::Interno(e)) = self.revisar_lista(&c, false)
        {
            return Err(e);
        }
        Ok(())
    }

    pub(crate) fn vigilar_moodle(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        let este = portal.clone();
        tokio::spawn(async move {
            let mut primera = true;
            while let Some(portal) = este.upgrade() {
                let copia = portal.clone();
                let r = tokio::task::spawn_blocking(move || {
                    if primera {
                        copia.repasar_guardados()?;
                    }
                    copia.guardar_de_moodle()
                });
                if !matches!(r.await, Ok(Ok(()))) {
                    eprintln!("No se han podido guardar las máquinas entregadas.");
                }
                primera = false;
                // Lo que estaba ocupado se intenta otra vez cada poco.
                let _ =
                    tokio::time::timeout(Duration::from_secs(2), portal.moodle.guardar.notified())
                        .await;
            }
        });
        tokio::spawn(async move {
            let mut reloj = tokio::time::interval(Duration::from_secs(2));
            reloj.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Delay);
            for n in (0u8..5).cycle() {
                reloj.tick().await;
                let Some(portal) = portal.upgrade() else {
                    return;
                };
                let r = tokio::task::spawn_blocking(move || match n {
                    0 => portal.tarea_moodle(),
                    _ if portal.notas_nuevas()? => portal.enviar_notas(),
                    _ => Ok(()),
                });
                let r = r.await;
                if !matches!(r, Ok(Ok(()))) {
                    eprintln!("No se ha podido revisar el aula virtual.");
                }
            }
        });
    }
}
