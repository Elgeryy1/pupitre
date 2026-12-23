//! Peticiones de ayuda, mensajes y asistencia. Lo que se ve en una consola abierta queda para cuando las haya.
use super::*;
use pupitre::permisos::{en_grupo, valor};
use recursos::{Res, falta, mal, resolver, vacio};
use rusqlite::{OptionalExtension, params_from_iter, types::Value as Dato};
use sesion::consultas::{filas, gobierna, horarios_de, parametros};
use std::collections::HashMap;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=15).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    Some(match (m, camino) {
        (&Method::POST, ["ayuda"]) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(pedir_ayuda(c))).en_persona()
        }
        (&Method::POST, ["ayuda", n, "atendida"]) if numero(n) => {
            Ruta::nueva(Rol::Docente, |c| resolver(atendida(c)))
        }
        (&Method::POST, ["mensajes"]) => Ruta::nueva(Rol::Docente, |c| resolver(mensaje(c))),
        (&Method::POST, ["mensajes", "leidos"]) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(leidos(c))).en_persona()
        }
        (&Method::GET | &Method::HEAD, ["asistencia"]) => {
            Ruta::nueva(Rol::Docente, |c| resolver(asistencia(c)))
        }
        _ => return None,
    })
}

// Escritorios y ámbitos, también para las tareas
pub(super) struct Escritorio {
    pub id: String,
    pub dueno: i64,
    pub usuario: String,
    pub estado: String,
    pub generacion: i64,
}

/// El escritorio, si esa persona llega a él. No mira despliegues ocultos ni exámenes.
pub(super) fn alcanza(bd: &Connection, p: &Persona, id: &str) -> Result<Option<Escritorio>, Error> {
    let (donde, mut args) = (horarios_de(bd).alcance)(p);
    args.insert(0, id.to_owned().into());
    Ok(bd
        .query_row(
            &format!("SELECT e.id,e.dueno,p.usuario,e.estado,e.generacion FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND e.estado<>'papelera' AND {donde}"),
            params_from_iter(args),
            |f| {
                Ok(Escritorio {
                    id: f.get(0)?,
                    dueno: f.get(1)?,
                    usuario: f.get(2)?,
                    estado: f.get(3)?,
                    generacion: f.get(4)?,
                })
            },
        )
        .optional()?)
}

#[derive(Clone, Copy, PartialEq)]
pub(super) enum Uso {
    Ver,
    /// Estar dentro, o entregar.
    Seguir,
    Cambiar,
    Borrar,
}

/// Como `Portal.puede`.
pub(super) fn usar(c: &Contexto<'_>, id: &str, uso: Uso) -> Res<Escritorio> {
    let oculto = "Ese escritorio no existe.";
    let Some(e) = alcanza(c.bd, c.persona, id)? else {
        return falta(oculto);
    };
    if e.dueno == c.persona.id {
        let suyo: Option<(String, bool)> = c.bd.query_row(
            "SELECT d.id,d.visible=0 OR EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno)
            FROM escritorios e JOIN despliegues d ON d.id=e.despliegue WHERE e.id=?",
            [id],
            |f| Ok((f.get(0)?, f.get(1)?)),
        ).optional()?;
        if let Some((d, escondido)) = suyo
            && (escondido || uso == Uso::Borrar)
            && gobierna(c.bd, c.persona, &d)? != Some(true)
        {
            if escondido {
                return falta(oculto);
            }
            return Err(recursos::Fallo::Aviso(
                StatusCode::FORBIDDEN,
                "Este escritorio te lo ha dado tu docente: solo se puede eliminar desde su cuenta."
                    .into(),
            ));
        }
    }
    if let Some(no) = escritorios::limite_examen(
        c,
        id,
        matches!(uso, Uso::Cambiar | Uso::Borrar),
        uso == Uso::Ver,
    )? {
        return Err(recursos::Fallo::Hecho(no));
    }
    Ok(e)
}

/// Como `Portal.puede`, para ver o para entregar.
pub(super) fn puede(c: &Contexto<'_>, id: &str, entregar: bool) -> Res<Escritorio> {
    let e = usar(c, id, if entregar { Uso::Seguir } else { Uso::Ver })?;
    if entregar && c.persona.rol == Rol::Alumno {
        let examen: Option<String> = c.bd.query_row(
            "SELECT x.titulo FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.escritorio=? AND u.fase='dentro' AND NOT coalesce(json_extract(x.permite,'$.archivos'),0)",
            [id],
            |f| f.get(0),
        ).optional()?;
        if let Some(t) = examen {
            return recursos::conflicto(format!(
                "Durante el examen «{t}» no se permite recibir ni entregar archivos."
            ));
        }
    }
    Ok(e)
}

pub(super) fn es_suyo(c: &Contexto<'_>, id: &str) -> Result<bool, Error> {
    Ok(c.bd
        .prepare("SELECT 1 FROM escritorios WHERE id=? AND dueno=?")?
        .exists(params![id, c.persona.id])?)
}

/// Un despliegue que gobierna y no se está eliminando: su nombre.
pub(super) fn el_despliegue(bd: &Connection, p: &Persona, id: &str) -> Res<String> {
    if gobierna(bd, p, id)? != Some(true) {
        return falta("Ese despliegue no existe.");
    }
    let (nombre, borrando): (String, bool) = bd.query_row(
        "SELECT nombre,borrando FROM despliegues WHERE id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?;
    if borrando {
        return recursos::conflicto("Ese despliegue se está eliminando.".into());
    }
    Ok(nombre)
}

#[derive(Clone)]
pub(super) struct Ambito {
    pub despliegue: bool,
    pub valor: String,
    pub nombre: String,
    /// Quien lo eligió: en un grupo decide a quién se llega.
    pub de: i64,
}
impl Ambito {
    pub fn leer(c: &Contexto<'_>, x: &Value) -> Res<Self> {
        Self::elegir(c.bd, c.persona, x)
    }
    fn elegir(bd: &Connection, p: &Persona, x: &Value) -> Res<Self> {
        let valor = valor(x.get("valor"));
        let despliegue = x["tipo"] == "despliegue";
        let nombre = if despliegue {
            el_despliegue(bd, p, &valor)?
        } else if x["tipo"] == "grupo" && !valor.ends_with('/') && p.lleva_grupo(bd, &valor)? {
            valor.split_once('/').map_or("", |x| x.1).to_owned()
        } else {
            return mal("Elige un grupo o un despliegue.");
        };
        Ok(Self {
            despliegue,
            valor,
            nombre,
            de: p.id,
        })
    }
    pub fn tipo(&self) -> &'static str {
        if self.despliegue {
            "despliegue"
        } else {
            "grupo"
        }
    }
    pub fn gobierna(&self, bd: &Connection, p: &Persona) -> Res<()> {
        Self::elegir(bd, p, &json!({"tipo":self.tipo(),"valor":self.valor})).map(|_| ())
    }
    /// Condición sobre «e» y «p». De un grupo, también quien lo tiene como adicional si quien pregunta llega a esa persona.
    pub fn dentro(&self, p: Option<&Persona>) -> (String, Vec<Dato>) {
        let v = Dato::Text(self.valor.clone());
        if self.despliegue {
            return ("e.despliegue=?".into(), vec![v]);
        }
        let (donde, args) = p.map_or_else(|| ("0".into(), vec![]), |p| p.alcance("p"));
        let sql = format!(
            "p.rol='alumno' AND (p.categoria||'/'||p.grupo=? AND p.grupo<>'' OR {} AND {donde})",
            en_grupo("?", "p")
        );
        (sql, [v.clone(), v].into_iter().chain(args).collect())
    }
}

pub(super) fn hecho(registro: Option<String>) -> Res<Cambio> {
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), registro))
}

fn pedir_ayuda(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = valor(c.datos.get("escritorio"));
    if !es_suyo(c, &id)? {
        return falta("Ese escritorio no existe.");
    }
    let (e, yo) = (puede(c, &id, false)?, c.persona.id);
    c.aula.cambio();
    if c.datos["pedir"] == false {
        c.bd.execute(
            "DELETE FROM ayudas WHERE persona=? AND atendida IS NULL",
            [yo],
        )?;
        return hecho(None);
    }
    if c.bd.execute("UPDATE ayudas SET escritorio=? WHERE id=(SELECT id FROM ayudas WHERE persona=? AND atendida IS NULL LIMIT 1)", params![e.id, yo])? > 0 {
        return hecho(None);
    }
    c.bd.execute(
        "INSERT INTO ayudas(persona,escritorio,cuando) VALUES(?,?,?)",
        params![yo, e.id, c.ahora],
    )?;
    hecho(Some("Pide ayuda".into()))
}

fn atendida(c: &mut Contexto<'_>) -> Res<Cambio> {
    let n = c.camino[1].parse::<i64>().map_err(Error::from)?;
    let Some((escritorio, ya, usuario)) = c
        .bd
        .query_row(
            "SELECT a.escritorio,coalesce(a.atendida,0)<>0,p.usuario FROM ayudas a JOIN personas p ON p.id=a.persona WHERE a.id=?",
            [n],
            |f| Ok((f.get::<_, String>(0)?, f.get::<_, bool>(1)?, f.get::<_, String>(2)?)),
        )
        .optional()?
    else {
        return falta("Esa petición ya no está.");
    };
    puede(c, &escritorio, false)?;
    if ya {
        return hecho(None);
    }
    c.aula.cambio();
    c.bd.execute(
        "UPDATE ayudas SET atendida=?,por=(SELECT usuario FROM personas WHERE id=?) WHERE id=?",
        params![c.ahora, c.persona.id, n],
    )?;
    hecho(Some(format!("Atiende a {usuario}")))
}

fn mensaje(c: &mut Contexto<'_>) -> Res<Cambio> {
    let texto = claves::texto(c.datos, "texto", "el mensaje", 300)?;
    let (para, nombre) = if !vacio(&c.datos["escritorio"]) {
        let e = puede(c, &valor(c.datos.get("escritorio")), false)?;
        (vec![e.dueno], e.usuario)
    } else {
        let a = Ambito::leer(c, &c.datos["ambito"])?;
        let (donde, args) = a.dentro(Some(c.persona));
        let para = c
            .bd
            .prepare(&format!("SELECT DISTINCT p.id FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {donde}"))?
            .query_map(params_from_iter(args), |f| f.get(0))?
            .collect::<rusqlite::Result<Vec<i64>>>()?;
        (para, format!("«{}»", a.nombre))
    };
    for i in para.iter().filter(|i| **i != c.persona.id) {
        c.bd.execute(
            "INSERT INTO mensajes(persona,de,texto,cuando) SELECT ?,nombre,?,? FROM personas WHERE id=?",
            params![i, texto, c.ahora, c.persona.id],
        )?;
    }
    c.aula.cambio();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":para.len()}),
        Some(format!("Envía un mensaje a {nombre}")),
    ))
}

fn leidos(c: &mut Contexto<'_>) -> Res<Cambio> {
    let ids = c.datos["ids"]
        .as_array()
        .filter(|l| l.len() <= 100)
        .and_then(|l| {
            l.iter()
                .map(|x| x.as_i64().filter(|n| (1..1 << 53).contains(n)))
                .collect::<Option<Vec<_>>>()
        });
    let Some(ids) = ids else {
        return mal("Petición no válida.");
    };
    c.aula.cambio();
    for i in ids {
        c.bd.execute(
            "UPDATE mensajes SET leido=? WHERE id=? AND persona=? AND leido IS NULL",
            params![c.ahora, i, c.persona.id],
        )?;
    }
    hecho(None)
}

/// Las pantallas abiertas alargan su tramo hasta ahora. En `solo` no hay ninguna: cuenta lo guardado.
fn asistencia(c: &mut Contexto<'_>) -> Res<Cambio> {
    let q = parametros(c.uri).unwrap_or_default();
    let hora = |k: &str| q.get(k)?.trim().parse::<f64>().ok();
    let (Some(desde), Some(hasta)) = (hora("desde"), hora("hasta")) else {
        return mal("Revisa la fecha y las horas.");
    };
    if !(0. < desde && desde < hasta && hasta <= desde + 366. * 86400.) {
        return mal("La hora de fin tiene que ser posterior a la de inicio.");
    }
    let a = Ambito::leer(c, &json!({"tipo":q.get("tipo"),"valor":q.get("valor")}))?;
    let mut gente = if a.despliegue {
        filas(
            c.bd,
            &format!(
                "SELECT DISTINCT p.id,p.nombre,p.usuario,p.grupo FROM despliegue_para x JOIN personas p ON p.activa=1 AND
                (x.con='persona' AND CAST(p.id AS TEXT)=x.valor OR x.con='grupo' AND p.rol='alumno' AND {})
                WHERE NOT EXISTS(SELECT 1 FROM despliegue_para s WHERE s.despliegue=x.despliegue AND s.con='sin' AND s.valor=CAST(p.id AS TEXT))
                AND x.despliegue=? ORDER BY p.grupo,p.nombre",
                en_grupo("x.valor", "p")
            ),
            [&a.valor],
        )?
    } else {
        let (donde, args) = a.dentro(Some(c.persona));
        filas(
            c.bd,
            &format!(
                "SELECT p.id,p.nombre,p.usuario,p.grupo FROM personas p WHERE p.activa=1 AND {donde} ORDER BY p.nombre"
            ),
            params_from_iter(args),
        )?
    };
    let mut tramos: HashMap<i64, Vec<(f64, f64)>> = HashMap::new();
    let mut s = c.bd.prepare(
        "SELECT persona,inicio,fin FROM conexiones WHERE fin>=? AND inicio<=? ORDER BY inicio",
    )?;
    let mut lista = s.query([desde, hasta])?;
    while let Some(f) = lista.next()? {
        let tramo = (
            desde.max(f.get::<_, f64>(1)?),
            hasta.min(f.get::<_, f64>(2)?),
        );
        tramos.entry(f.get(0)?).or_default().push(tramo);
    }
    for x in &mut gente {
        let l = x["id"].as_i64().and_then(|i| tramos.get(&i));
        let (mut total, mut fin) = (0f64, 0f64);
        for &(a, b) in l.into_iter().flatten() {
            // Dos pestañas a la vez no cuentan doble.
            total += (b - a.max(fin)).max(0.);
            fin = fin.max(b);
        }
        x["entrada"] = json!(l.and_then(|l| l.first()).map(|t| t.0));
        x["salida"] = json!((fin != 0.).then_some(fin));
        x["segundos"] = json!(total.round_ties_even() as i64);
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"nombre":a.nombre,"filas":gente}),
        None,
    ))
}

pub(super) fn limpiar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM conexiones WHERE fin<?",
        [ahora - 365. * 86400.],
    )?;
    bd.execute(
        "DELETE FROM mensajes WHERE cuando<?",
        [ahora - 30. * 86400.],
    )?;
    bd.execute(
        "UPDATE ayudas SET atendida=?,por='portal' WHERE atendida IS NULL AND cuando<?",
        [ahora, ahora - 6. * 3600.],
    )?;
    Ok(())
}
