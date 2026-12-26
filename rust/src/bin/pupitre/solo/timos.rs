//! Laboratorio de timos: análisis seguro de correos ficticios de empresas inventadas.
//! Nunca envía correo, no carga recursos externos, no interpreta HTML ni incluye enlaces activos.
use super::{
    claves,
    recursos::{Res, conflicto, falta, mal, resolver},
    *,
};
use rand::Rng;
use rusqlite::{OptionalExtension, params, params_from_iter};
use std::collections::{BTreeMap, BTreeSet};

mod casos;

const MAX_TITULO: usize = 120;
const MAX_NOTA: usize = 500;
const MAX_GRUPO: usize = 80;
const MAX_PERSONAS: usize = 200;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let a = |f| Some(Ruta::nueva(Rol::Alumno, f));
    let d = |f| Some(Ruta::nueva(Rol::Docente, f));
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["timos", "escenarios"]) => d(|c| resolver(escenarios(c))),
        (&Method::GET | &Method::HEAD, ["timos", "sesiones"]) => a(|c| resolver(listar(c))),
        (&Method::POST, ["timos", "sesiones"]) => d(|c| resolver(crear(c))),
        (&Method::GET | &Method::HEAD, ["timos", "sesiones", _]) => a(|c| resolver(ver(c))),
        (&Method::DELETE, ["timos", "sesiones", _]) => d(|c| resolver(borrar(c))),
        (&Method::POST, ["timos", "sesiones", _, "solucion"]) => d(|c| resolver(solucion(c))),
        (&Method::GET | &Method::HEAD, ["timos", "sesiones", _, "resultados"]) => {
            d(|c| resolver(resultados(c)))
        }
        (&Method::POST, ["timos", "sesiones", _, "correos", _, "responder"]) => {
            a(|c| resolver(responder(c)))
        }
        (&Method::POST, ["timos", "sesiones", _, "correos", _, "pista"]) => {
            a(|c| resolver(pedir_pista(c)))
        }
        (&Method::GET | &Method::HEAD, ["timos", "sesiones", _, "correos", _, "archivo"]) => {
            a(|c| resolver(descargar(c)))
        }
        _ => None,
    }
}

struct Sesion {
    id: String,
    titulo: String,
    escenario: String,
    creada_por: Option<i64>,
    categoria: String,
    anonimo: bool,
    solucion: i64,
    nota: String,
    creada: f64,
}

fn id_nuevo() -> String {
    let mut b = [0u8; 8];
    rand::rng().fill_bytes(&mut b);
    let mut s = String::with_capacity(18);
    s.push_str("tm");
    for x in b {
        s.push_str(&format!("{x:02x}"));
    }
    s
}

fn leer_sesion(bd: &Connection, id: &str) -> Result<Option<Sesion>, Error> {
    Ok(bd
        .query_row(
            "SELECT id,titulo,escenario,creada_por,categoria,anonimo,solucion,nota,creada
             FROM timos_sesiones WHERE id=?",
            [id],
            |r| {
                Ok(Sesion {
                    id: r.get(0)?,
                    titulo: r.get(1)?,
                    escenario: r.get(2)?,
                    creada_por: r.get(3)?,
                    categoria: r.get(4)?,
                    anonimo: r.get::<_, i64>(5)? != 0,
                    solucion: r.get(6)?,
                    nota: r.get(7)?,
                    creada: r.get(8)?,
                })
            },
        )
        .optional()?)
}

fn es_docente(p: &Persona) -> bool {
    p.rol >= Rol::Docente
}

fn gobierna(bd: &Connection, p: &Persona, s: &Sesion) -> Result<bool, Error> {
    if p.rol == Rol::Admin {
        return Ok(true);
    }
    if p.rol < Rol::Docente {
        return Ok(false);
    }
    if s.creada_por == Some(p.id) {
        return Ok(true);
    }
    if p.rol == Rol::Gestor {
        // Los resultados nombran a todos los apuntados: con alguien de otro centro, no es suya.
        let de_otro = bd
            .prepare("SELECT 1 FROM timos_alumnos a JOIN personas q ON q.id=a.persona WHERE a.sesion=? AND q.categoria<>?")?
            .exists(params![s.id, p.categoria])?;
        if de_otro {
            return Ok(false);
        }
        if !s.categoria.is_empty() && s.categoria == p.categoria {
            return Ok(true);
        }
    }
    if let Some(autor) = s.creada_por
        && p.alcanza(bd, autor)?
    {
        return Ok(true);
    }
    Ok(false)
}

fn matriculado(bd: &Connection, sesion: &str, persona: i64) -> Result<bool, Error> {
    Ok(bd
        .query_row(
            "SELECT 1 FROM timos_alumnos WHERE sesion=? AND persona=?",
            params![sesion, persona],
            |_| Ok(()),
        )
        .optional()?
        .is_some())
}

fn obtener_sesion(c: &Contexto<'_>, id: &str, solo_gestor: bool) -> Res<(Sesion, bool, bool)> {
    let Some(s) = leer_sesion(c.bd, id)? else {
        return falta("No existe esa sesión.");
    };
    let gestor = gobierna(c.bd, c.persona, &s)?;
    let inscrito = matriculado(c.bd, &s.id, c.persona.id)?;
    if solo_gestor && !gestor {
        return falta("No existe esa sesión.");
    }
    if !gestor && !inscrito {
        return falta("No existe esa sesión.");
    }
    Ok((s, gestor, inscrito))
}

fn escenarios(_c: &mut Contexto<'_>) -> Res<Cambio> {
    Ok(Cambio::json(
        StatusCode::OK,
        json!({
            "escenarios": casos::escenarios(),
            "senales": casos::senales(),
        }),
        None,
    ))
}

fn listar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let docente = es_docente(c.persona);
    let mut filas = Vec::new();
    let mut st = c.bd.prepare(
        "SELECT id,titulo,escenario,creada_por,categoria,anonimo,solucion,nota,creada
         FROM timos_sesiones ORDER BY creada DESC, id DESC",
    )?;
    let sesiones: Vec<Sesion> = st
        .query_map([], |r| {
            Ok(Sesion {
                id: r.get(0)?,
                titulo: r.get(1)?,
                escenario: r.get(2)?,
                creada_por: r.get(3)?,
                categoria: r.get(4)?,
                anonimo: r.get::<_, i64>(5)? != 0,
                solucion: r.get(6)?,
                nota: r.get(7)?,
                creada: r.get(8)?,
            })
        })?
        .collect::<Result<_, _>>()?;
    drop(st);

    for s in sesiones {
        let gestor = gobierna(c.bd, c.persona, &s)?;
        let inscrito = matriculado(c.bd, &s.id, c.persona.id)?;
        if !gestor && !inscrito {
            continue;
        }
        let Some(esc) = casos::buscar_escenario(&s.escenario) else {
            continue;
        };
        let total_correos = esc.correos.len() as i64;
        let respondidos: i64 = c.bd.query_row(
            "SELECT count(*) FROM timos_respuestas WHERE sesion=? AND persona=? AND veredicto<>''",
            params![s.id, c.persona.id],
            |r| r.get(0),
        )?;
        let mut fila = json!({
            "id": s.id,
            "titulo": s.titulo,
            "escenario": s.escenario,
            "escenario_titulo": esc.titulo,
            "anonimo": s.anonimo,
            "solucion": s.solucion,
            "creada": s.creada,
            "total_correos": total_correos,
            "respondidos": respondidos,
            "matriculado": inscrito,
        });
        if docente && gestor {
            let alumnos: i64 = c.bd.query_row(
                "SELECT count(*) FROM timos_alumnos WHERE sesion=?",
                [&s.id],
                |r| r.get(0),
            )?;
            let completados: i64 = c.bd.query_row(
                "SELECT count(*) FROM (
                    SELECT persona FROM timos_respuestas
                    WHERE sesion=? AND veredicto<>''
                    GROUP BY persona HAVING count(*) >= ?
                )",
                params![s.id, total_correos],
                |r| r.get(0),
            )?;
            fila["alumnos"] = json!(alumnos);
            fila["completados"] = json!(completados);
        }
        filas.push(fila);
    }
    Ok(Cambio::json(StatusCode::OK, Value::Array(filas), None))
}

fn elegir_alumnos(c: &Contexto<'_>, grupo: &str, personas_val: Option<&Value>) -> Res<Vec<i64>> {
    let (donde, mut args) = c.persona.alcance("p");
    if let Some(arr) = personas_val.and_then(Value::as_array) {
        if arr.is_empty() {
            return mal("Elige al menos una persona o un grupo.");
        }
        if arr.len() > MAX_PERSONAS {
            return mal("Demasiadas personas en una misma sesión.");
        }
        let mut ids = BTreeSet::new();
        for item in arr {
            let Some(pid) = item.as_i64() else {
                return mal("Identificador de persona no válido.");
            };
            if pid <= 0 {
                return mal("Identificador de persona no válido.");
            }
            ids.insert(pid);
        }
        let mut elegidos = Vec::with_capacity(ids.len());
        for pid in ids {
            let mut a = args.clone();
            a.insert(0, pid.into());
            let ok =
                c.bd.prepare(&format!(
                    "SELECT 1 FROM personas p WHERE p.id=? AND p.rol='alumno' AND {donde}"
                ))?
                .exists(params_from_iter(a))?;
            if !ok {
                return falta("Alguna de las personas no existe o está fuera de tu alcance.");
            }
            elegidos.push(pid);
        }
        return Ok(elegidos);
    }
    if personas_val.is_some_and(|v| !v.is_null()) {
        return mal("La lista de personas no es válida.");
    }
    let sql = if !grupo.is_empty() {
        args.push(grupo.to_owned().into());
        format!(
            "SELECT p.id FROM personas p WHERE p.rol='alumno' AND {donde} AND p.grupo=? ORDER BY p.id"
        )
    } else {
        format!("SELECT p.id FROM personas p WHERE p.rol='alumno' AND {donde} ORDER BY p.id")
    };
    let mut st = c.bd.prepare(&sql)?;
    let ids: Vec<i64> = st
        .query_map(params_from_iter(args), |r| r.get(0))?
        .collect::<Result<_, _>>()?;
    if ids.is_empty() {
        return mal("No hay alumnado en ese ámbito para asignar la sesión.");
    }
    if ids.len() > MAX_PERSONAS {
        return mal("Hay más de 200 alumnos en ese ámbito; selecciona un grupo o una lista.");
    }
    Ok(ids)
}

fn crear(c: &mut Contexto<'_>) -> Res<Cambio> {
    let titulo = claves::texto(c.datos, "titulo", "título", MAX_TITULO)?;
    let esc_id = claves::texto(c.datos, "escenario", "escenario", 60)?;
    let Some(esc) = casos::buscar_escenario(&esc_id) else {
        return mal("El escenario elegido no existe.");
    };
    let grupo = claves::opcional(c.datos, "grupo", "grupo", MAX_GRUPO)?;
    let nota = claves::opcional(c.datos, "nota", "nota", MAX_NOTA)?;
    let anonimo = match c.datos.get("anonimo") {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        _ => return mal("El campo «anonimo» debe ser verdadero o falso."),
    };
    let alumnos = elegir_alumnos(c, &grupo, c.datos.get("personas"))?;
    let id = id_nuevo();
    c.bd.execute(
        "INSERT INTO timos_sesiones(id,titulo,escenario,creada_por,categoria,anonimo,solucion,nota,creada)
         VALUES(?,?,?,?,?,?,0,?,?)",
        params![
            id,
            titulo,
            esc.id,
            c.persona.id,
            c.persona.categoria,
            i64::from(anonimo),
            nota,
            c.ahora
        ],
    )?;
    for pid in &alumnos {
        c.bd.execute(
            "INSERT INTO timos_alumnos(sesion,persona,asignada) VALUES(?,?,?)",
            params![id, pid, c.ahora],
        )?;
    }
    anotar(
        c,
        &format!(
            "Crea sesión de laboratorio de timos «{titulo}» ({}, {} personas)",
            esc.id,
            alumnos.len()
        ),
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({
            "ok": true,
            "id": id,
            "escenario": esc.id,
            "alumnos": alumnos.len(),
            "anonimo": anonimo,
        }),
        None,
    ))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    let (s, gestor, inscrito) = obtener_sesion(c, id, false)?;
    let Some(esc) = casos::buscar_escenario(&s.escenario) else {
        return falta("El escenario de esta sesión no está disponible.");
    };
    let ver_solucion = gestor || s.solucion == 1;

    let mut respuestas: BTreeMap<String, (String, Value, String, bool)> = BTreeMap::new();
    let mut st = c.bd.prepare(
        "SELECT correo,veredicto,senales,explicacion,pista
         FROM timos_respuestas WHERE sesion=? AND persona=?",
    )?;
    let rows = st.query_map(params![s.id, c.persona.id], |r| {
        let correo: String = r.get(0)?;
        let veredicto: String = r.get(1)?;
        let sen_raw: String = r.get(2)?;
        let expl: String = r.get(3)?;
        let pista: bool = r.get::<_, i64>(4)? != 0;
        let sen = serde_json::from_str::<Value>(&sen_raw).unwrap_or_else(|_| json!([]));
        Ok((correo, (veredicto, sen, expl, pista)))
    })?;
    for row in rows {
        let (k, v) = row?;
        respuestas.insert(k, v);
    }
    drop(st);

    let correos: Vec<Value> = esc
        .correos
        .iter()
        .map(|correo| {
            let mut v = casos::correo_json(correo, ver_solucion);
            if let Some((veredicto, sen, expl, pista)) = respuestas.get(correo.id) {
                if !veredicto.is_empty() {
                    v["respuesta"] = json!({
                        "veredicto": veredicto,
                        "senales": sen,
                        "explicacion": expl,
                    });
                }
                if *pista || ver_solucion {
                    v["pista"] = json!(correo.pista);
                }
            } else if ver_solucion {
                v["pista"] = json!(correo.pista);
            }
            v
        })
        .collect();

    Ok(Cambio::json(
        StatusCode::OK,
        json!({
            "id": s.id,
            "titulo": s.titulo,
            "escenario": s.escenario,
            "escenario_titulo": esc.titulo,
            "anonimo": s.anonimo,
            "solucion": s.solucion,
            "nota": s.nota,
            "creada": s.creada,
            "matriculado": inscrito,
            "gestor": gestor,
            "senales": casos::senales(),
            "correos": correos,
        }),
        None,
    ))
}

fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    let (s, _, _) = obtener_sesion(c, id, true)?;
    c.bd.execute("DELETE FROM timos_sesiones WHERE id=?", [&s.id])?;
    anotar(
        c,
        &format!("Borra sesión de laboratorio de timos «{}»", s.titulo),
    )?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok": true}), None))
}

fn solucion(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    let (s, _, _) = obtener_sesion(c, id, true)?;
    let Some(mostrar) = c.datos.get("mostrar").and_then(Value::as_bool) else {
        return mal("Indica «mostrar» (verdadero o falso).");
    };
    let nuevo = match (s.solucion, mostrar) {
        (_, true) => 1,
        (0, false) => 0,
        (1 | 2, false) => 2,
        _ => 2,
    };
    c.bd.execute(
        "UPDATE timos_sesiones SET solucion=? WHERE id=?",
        params![nuevo, s.id],
    )?;
    let accion = match nuevo {
        1 => "Muestra la solución",
        2 => "Oculta la solución",
        _ => "Mantiene oculta la solución",
    };
    anotar(c, &format!("{accion} de la sesión de timos «{}»", s.titulo))?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok": true, "solucion": nuevo}),
        None,
    ))
}

fn responder(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    let correo_id = c.camino[4];
    let (s, _, inscrito) = obtener_sesion(c, id, false)?;
    if !inscrito {
        return falta("No estás asignado a esta sesión.");
    }
    if s.solucion != 0 {
        return conflicto("La sesión está cerrada porque ya se mostró la solución.".into());
    }
    let Some(esc) = casos::buscar_escenario(&s.escenario) else {
        return falta("El escenario no está disponible.");
    };
    let Some(correo) = casos::buscar_correo(esc, correo_id) else {
        return falta("Ese correo no pertenece a esta sesión.");
    };
    let veredicto = claves::texto(c.datos, "veredicto", "veredicto", 16)?;
    if veredicto != "timo" && veredicto != "legitimo" {
        return mal("El veredicto debe ser «timo» o «legitimo».");
    }
    let mut senales = BTreeSet::new();
    match c.datos.get("senales") {
        None | Some(Value::Null) => {}
        Some(Value::Array(arr)) => {
            if arr.len() > casos::SENALES.len() {
                return mal("Demasiadas señales seleccionadas.");
            }
            for item in arr {
                let Some(sid) = item.as_str() else {
                    return mal("Señal no válida.");
                };
                if !casos::senal_valida(sid) {
                    return mal("Señal desconocida.");
                }
                senales.insert(sid);
            }
        }
        _ => return mal("El campo «senales» debe ser una lista."),
    }
    let explicacion = claves::opcional(c.datos, "explicacion", "justificación", MAX_NOTA)?;
    let sen_vec: Vec<&str> = senales.into_iter().collect();
    let sen_json = serde_json::to_string(&sen_vec).map_err(Error::from)?;
    c.bd.execute(
        "INSERT INTO timos_respuestas(sesion,persona,correo,veredicto,senales,explicacion,pista,cuando)
         VALUES(?,?,?,?,?,?,0,?)
         ON CONFLICT(sesion,persona,correo) DO UPDATE SET
           veredicto=excluded.veredicto,
           senales=excluded.senales,
           explicacion=excluded.explicacion,
           cuando=excluded.cuando",
        params![
            s.id,
            c.persona.id,
            correo.id,
            veredicto,
            sen_json,
            explicacion,
            c.ahora
        ],
    )?;
    anotar(
        c,
        &format!(
            "Responde al correo «{}» en la sesión de timos «{}»",
            correo.id, s.titulo
        ),
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok": true, "correo": correo.id, "veredicto": veredicto}),
        None,
    ))
}

fn pedir_pista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    let correo_id = c.camino[4];
    let (s, _, inscrito) = obtener_sesion(c, id, false)?;
    if !inscrito {
        return falta("No estás asignado a esta sesión.");
    }
    let Some(esc) = casos::buscar_escenario(&s.escenario) else {
        return falta("El escenario no está disponible.");
    };
    let Some(correo) = casos::buscar_correo(esc, correo_id) else {
        return falta("Ese correo no pertenece a esta sesión.");
    };
    c.bd.execute(
        "INSERT INTO timos_respuestas(sesion,persona,correo,veredicto,senales,explicacion,pista,cuando)
         VALUES(?,?,?,'','[]','',1,?)
         ON CONFLICT(sesion,persona,correo) DO UPDATE SET pista=1",
        params![s.id, c.persona.id, correo.id, c.ahora],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok": true, "pista": correo.pista}),
        None,
    ))
}

fn descargar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    let correo_id = c.camino[4];
    let (s, _, _) = obtener_sesion(c, id, false)?;
    let Some(esc) = casos::buscar_escenario(&s.escenario) else {
        return falta("El escenario no está disponible.");
    };
    let Some(correo) = casos::buscar_correo(esc, correo_id) else {
        return falta("Ese correo no pertenece a esta sesión.");
    };
    let contenido = casos::exportar_texto(esc, correo);
    let mut r = texto(StatusCode::OK, "text/plain; charset=utf-8", contenido);
    archivos::cabeceras(&mut r, "no-store");
    r.headers_mut().insert(
        header::CONTENT_DISPOSITION,
        HeaderValue::from_str(&format!(
            "attachment; filename=\"correo-ficticio-{}.txt\"",
            correo.id
        ))
        .map_err(Error::from)?,
    );
    Ok(Cambio {
        respuesta: r,
        registro: None,
    })
}

fn resultados(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[2];
    let (s, _, _) = obtener_sesion(c, id, true)?;
    let Some(esc) = casos::buscar_escenario(&s.escenario) else {
        return falta("El escenario no está disponible.");
    };
    let total_alumnos: i64 = c.bd.query_row(
        "SELECT count(*) FROM timos_alumnos WHERE sesion=?",
        [&s.id],
        |r| r.get(0),
    )?;
    let con_respuestas: i64 = c.bd.query_row(
        "SELECT count(DISTINCT persona) FROM timos_respuestas WHERE sesion=? AND veredicto<>''",
        [&s.id],
        |r| r.get(0),
    )?;

    let mut por_correo = Vec::with_capacity(esc.correos.len());
    for correo in esc.correos {
        let mut respuestas = 0i64;
        let mut aciertos = 0i64;
        let mut falsos_positivos = 0i64;
        let mut falsos_negativos = 0i64;
        let mut pistas = 0i64;
        let mut conteo_senales: BTreeMap<String, i64> = BTreeMap::new();
        let mut st = c.bd.prepare(
            "SELECT veredicto,senales,pista FROM timos_respuestas WHERE sesion=? AND correo=?",
        )?;
        let rows = st.query_map(params![s.id, correo.id], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, i64>(2)?,
            ))
        })?;
        for row in rows {
            let (v, sen_raw, p) = row?;
            if p != 0 {
                pistas += 1;
            }
            if v.is_empty() {
                continue;
            }
            respuestas += 1;
            match (correo.es_timo, v.as_str()) {
                (true, "timo") | (false, "legitimo") => aciertos += 1,
                (false, "timo") => falsos_positivos += 1,
                (true, "legitimo") => falsos_negativos += 1,
                _ => {}
            }
            if let Ok(Value::Array(arr)) = serde_json::from_str::<Value>(&sen_raw) {
                for item in arr {
                    if let Some(sid) = item.as_str() {
                        *conteo_senales.entry(sid.to_owned()).or_insert(0) += 1;
                    }
                }
            }
        }
        por_correo.push(json!({
            "id": correo.id,
            "asunto": correo.asunto,
            "es_timo": correo.es_timo,
            "respuestas": respuestas,
            "aciertos": aciertos,
            "falsos_positivos": falsos_positivos,
            "falsos_negativos": falsos_negativos,
            "pistas": pistas,
            "senales_marcadas": conteo_senales,
        }));
    }

    let mut out = json!({
        "id": s.id,
        "titulo": s.titulo,
        "anonimo": s.anonimo,
        "solucion": s.solucion,
        "participacion": {
            "total": total_alumnos,
            "con_respuestas": con_respuestas,
        },
        "por_correo": por_correo,
    });
    if !s.anonimo {
        let mut st = c.bd.prepare(
            "SELECT p.id, p.nombre, p.usuario, p.grupo,
                    (SELECT count(*) FROM timos_respuestas r WHERE r.sesion=?1 AND r.persona=p.id AND r.veredicto<>''),
                    (SELECT count(*) FROM timos_respuestas r WHERE r.sesion=?1 AND r.persona=p.id AND r.pista<>0)
             FROM timos_alumnos a
             JOIN personas p ON p.id=a.persona
             WHERE a.sesion=?1
             ORDER BY p.nombre, p.usuario",
        )?;
        let personas: Vec<Value> = st
            .query_map([&s.id], |r| {
                let pid: i64 = r.get(0)?;
                let nombre: String = r.get(1)?;
                let usuario: String = r.get(2)?;
                let grupo: String = r.get(3)?;
                let resp: i64 = r.get(4)?;
                let pistas: i64 = r.get(5)?;
                Ok((pid, nombre, usuario, grupo, resp, pistas))
            })?
            .collect::<Result<Vec<_>, _>>()?
            .into_iter()
            .map(|(pid, nombre, usuario, grupo, resp, pistas)| {
                let mut ok = 0i64;
                if let Ok(mut rs) = c.bd.prepare(
                    "SELECT correo,veredicto FROM timos_respuestas WHERE sesion=? AND persona=? AND veredicto<>''",
                ) && let Ok(iter) = rs.query_map(params![s.id, pid], |r| {
                    Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?))
                }) {
                    for pair in iter.flatten() {
                        if let Some(correo) = casos::buscar_correo(esc, &pair.0)
                            && ((correo.es_timo && pair.1 == "timo")
                                || (!correo.es_timo && pair.1 == "legitimo"))
                        {
                            ok += 1;
                        }
                    }
                }
                json!({
                    "id": pid,
                    "nombre": nombre,
                    "usuario": usuario,
                    "grupo": grupo,
                    "respondidos": resp,
                    "aciertos": ok,
                    "pistas": pistas,
                })
            })
            .collect();
        out["personas"] = Value::Array(personas);
    }
    Ok(Cambio::json(StatusCode::OK, out, None))
}
