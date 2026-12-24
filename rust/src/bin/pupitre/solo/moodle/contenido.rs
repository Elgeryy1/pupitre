//! Lo que se enlaza desde el aula virtual y lo que abre cada persona al entrar.
use super::*;
use cuentas::{Cuenta, unida};
use despliegues as desp;

const VENTANA: &str =
    "Ha pasado demasiado tiempo. Cierra esta ventana y vuelve a pulsar «Seleccionar contenido».";

pub(super) const OCULTO: &str = "(EXISTS(SELECT 1 FROM despliegues d WHERE d.id=e.despliegue AND d.visible=0) OR EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno))";

pub(super) struct Actividad {
    pub id: i64,
    curso: i64,
    recurso: Option<String>,
    /// Lo enlazado se eligió para otro curso.
    ajeno: bool,
}
impl Actividad {
    pub(super) fn apuntar(bd: &Connection, v: &Aula, q: i64, x: &Value, t: f64) -> Bien<Self> {
        let c = cursos::miembro(bd, v, q, x, t)?;
        // El dato lo puede cambiar quien edita la actividad en Moodle: solo vale lo que se eligió para este mismo curso.
        let pide = x["pupitre"].as_str().filter(|s| !s.is_empty());
        let recurso: Option<String> = bd
            .query_row(
                "SELECT id FROM lti_recursos WHERE id=? AND curso=?",
                params![pide, c.id],
                |r| r.get(0),
            )
            .optional()?;
        let titulo = Some(texto_de(x, "titulo"))
            .filter(|s| !s.is_empty())
            .unwrap_or("Actividad");
        bd.execute(
            "INSERT INTO lti_actividades(curso,enlace,titulo,recurso,columna,visto) VALUES(?,?,?,?,?,?) ON CONFLICT(curso,enlace) DO UPDATE SET titulo=excluded.titulo,recurso=excluded.recurso,columna=excluded.columna,visto=excluded.visto",
            params![c.id, texto_de(x, "enlace"), titulo, recurso, x["columna"].as_str(), t],
        )?;
        let id = bd.query_row(
            "SELECT id FROM lti_actividades WHERE curso=? AND enlace=?",
            params![c.id, texto_de(x, "enlace")],
            |r| r.get(0),
        )?;
        Ok(Self {
            id,
            curso: c.id,
            ajeno: pide.is_some() && recurso.is_none(),
            recurso,
        })
    }
}

struct Recurso {
    id: String,
    tipo: String,
    objeto: String,
    titulo: String,
    datos: String,
    autor: Option<i64>,
}

/// La dirección que se abre, o por qué no se puede. El texto de cada motivo está en web/partes/moodle.js.
/// Aunque no se pueda, la persona entra y lo que ya se haya creado se queda.
pub(super) fn abrir(
    c: &mut Contexto<'_>,
    act: &Actividad,
    rol: &str,
) -> Bien<Result<String, &'static str>> {
    let suya = (rol == "docente").then(|| format!("/#moodle/{}", act.id));
    let rec =
        c.bd.query_row(
            "SELECT id,tipo,objeto,titulo,datos,autor FROM lti_recursos WHERE id=?",
            [&act.recurso],
            |r| {
                Ok(Recurso {
                    id: r.get(0)?,
                    tipo: r.get(1)?,
                    objeto: r.get(2)?,
                    titulo: r.get(3)?,
                    datos: r.get(4)?,
                    autor: r.get(5)?,
                })
            },
        )
        .optional()?;
    let Some(rec) = rec else {
        if act.ajeno {
            return Ok(Err("ajeno"));
        }
        return Ok(Ok(suya.unwrap_or_else(|| "/".into())));
    };
    let donde = match rec.tipo.as_str() {
        "plantilla" | "practica" | "despliegue" => escritorio(c, act, &rec, rol),
        "entrega" => entrega(c, &rec.objeto),
        _ => Ok(Err("sin")),
    };
    match donde {
        Ok(Ok(u)) => Ok(Ok(suya.unwrap_or(u))),
        Err(Mal::No(_, m)) => {
            eprintln!("Abrir «{}» desde el aula virtual: {m}", rec.titulo);
            Ok(Err("sin"))
        }
        r => r,
    }
}

fn entrega(c: &Contexto<'_>, id: &str) -> Bien<Result<String, &'static str>> {
    use sesion::consultas::{gente_entrega, ve_entrega};
    let q = filas(c.bd, "SELECT * FROM maquinas_pedidas WHERE id=?", [id])?.pop();
    let Some(q) = q else {
        return Ok(Err("sin"));
    };
    let suya =
        c.bd.prepare("SELECT 1 FROM maquinas_entregadas WHERE pedida=? AND persona=?")?
            .exists(params![id, c.persona.id])?;
    let vale = suya
        || ve_entrega(c.bd, c.persona, &q)?
        || gente_entrega(c.bd, &q)?.contains(&c.persona.id);
    Ok(if vale {
        Ok("/#entregas".into())
    } else {
        Err("sin")
    })
}

/// El mismo contexto, a nombre de otra persona.
fn a_nombre<'b>(c: &'b mut Contexto<'_>, persona: &'b Persona) -> Contexto<'b> {
    let datos = c.datos;
    let mut x = desp::con(c, datos, &[]);
    x.persona = persona;
    x
}

fn activa(bd: &Connection, id: Option<i64>) -> Bien<Option<Cuenta>> {
    Ok(match id {
        Some(id) => Cuenta::leer(bd, id)?.filter(|q| q.activa),
        None => None,
    })
}

fn escritorio(
    c: &mut Contexto<'_>,
    act: &Actividad,
    rec: &Recurso,
    rol: &str,
) -> Bien<Result<String, &'static str>> {
    let mut id = rec.objeto.clone();
    let yo = c.persona.id;
    if rec.tipo != "despliegue" {
        let Some(autor) = activa(c.bd, rec.autor)? else {
            return Ok(Err("sin"));
        };
        let practica = match rec.tipo.as_str() {
            "practica" => Some(practica(c.bd, &autor.p, &id)?),
            _ => None,
        };
        let mut pieza: Value = serde_json::from_str(&rec.datos)?;
        pieza["plantilla"] = match &practica {
            Some(x) => x["plantilla"].clone(),
            None => json!(id),
        };
        let suya;
        (id, suya) = desp::enlazado(&mut a_nombre(c, &autor.p), &rec.titulo, &pieza)?;
        if let Some(x) = practica {
            // Lo mismo que «Repartir», con los criterios a la vista y la comprobación permitida.
            let reparto = crear::clave();
            c.bd.execute(
                "INSERT INTO practica_repartos(id,practica,titulo,enunciado,criterios,despliegue,pieza,autor,creado,ver_criterios,comprobar,por_minuto) VALUES(?,?,?,?,?,?,?,?,?,1,1,3)",
                params![reparto, texto_de(&x, "id"), texto_de(&x, "titulo"), texto_de(&x, "enunciado"), texto_de(&x, "criterios"), id, suya, autor.p.id, c.ahora],
            )?;
            practicas::huecos::repartido(c.bd, &reparto, texto_de(&x, "id"))?;
        }
        c.bd.execute(
            "UPDATE lti_recursos SET tipo='despliegue',objeto=? WHERE id=?",
            [&id, &rec.id],
        )?;
    }
    let x: Option<(Option<i64>, bool)> =
        c.bd.query_row(
            "SELECT dueno,visible FROM despliegues WHERE id=? AND borrando=0",
            [&id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((dueno, visible)) = x else {
        return Ok(Err("sin"));
    };
    let Some(autor) = activa(c.bd, dueno)? else {
        return Ok(Err("sin"));
    };
    if rol == "docente" {
        // Quien da clase en el mismo curso puede ayudar con sus escritorios, no borrar el despliegue.
        if sesion::consultas::gobierna_como(c.bd, c.persona, &id, false)? != Some(true) {
            c.bd.execute(
                "INSERT OR IGNORE INTO codocentes VALUES(?,?)",
                params![id, yo],
            )?;
        }
        return Ok(Ok("/".into()));
    }
    let fuera =
        c.bd.prepare("SELECT 1 FROM despliegue_para WHERE despliegue=? AND con='sin' AND valor=?")?
            .exists([&id, &yo.to_string()])?;
    if !visible || fuera {
        return Ok(Err("oculto"));
    }
    c.bd.execute(
        "INSERT OR IGNORE INTO despliegue_para VALUES(?,'persona',?)",
        [&id, &yo.to_string()],
    )?;
    let grupo: Option<String> = c
        .bd
        .query_row(
            "SELECT v.categoria||'/'||c.grupo FROM lti_cursos c JOIN lti_plataformas v ON v.id=c.plataforma WHERE c.id=?",
            [act.curso],
            |r| r.get(0),
        )
        .optional()?;
    // La primera vez se inicia solo: viene a usarlo.
    let res = desp::dar_a(&mut a_nombre(c, &autor.p), &id, yo, grupo.as_deref())?;
    let l = c
        .bd
        .prepare(&format!("SELECT id FROM escritorios e WHERE despliegue=? AND dueno=? AND estado NOT IN('papelera','desechando') AND NOT ({}) ORDER BY creado", OCULTO))?
        .query_map(params![id, yo], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    Ok(match l.as_slice() {
        [] if vacio(&res["fallos"]) => Err("oculto"),
        [] => Err("lleno"),
        [e] => Ok(format!("/consola?id={e}")),
        _ => Ok("/".into()),
    })
}

/// La práctica, si se puede repartir ahora.
fn practica(bd: &Connection, p: &Persona, id: &str) -> Bien<Value> {
    let x = filas(bd, "SELECT * FROM practicas WHERE id=?", [id])?.pop();
    let suya = |x: &Value| -> Bien<bool> {
        Ok(p.rol == Rol::Admin
            || match x["autor"].as_i64() {
                Some(a) => p.alcanza(bd, a)?,
                None => false,
            })
    };
    let Some(x) = x else {
        return no(404, "Esa práctica no existe.");
    };
    if !suya(&x)? {
        return no(404, "Esa práctica no existe.");
    }
    let criterios: Value = serde_json::from_str(texto_de(&x, "criterios"))?;
    if vacio(&criterios) || vacio(&x["plantilla"]) {
        return no(
            409,
            "A esta práctica le falta la plantilla o algún criterio.",
        );
    }
    if !vacio(&x["revisar"]) {
        return no(
            409,
            "Esta práctica trae órdenes que nadie ha revisado. Ábrela en el portal, léelas y confírmalo antes de usarla con la clase.",
        );
    }
    Ok(x)
}

/// Lo que esa persona docente puede enlazar en esta conexión.
fn ofrece(bd: &Connection, p: &Persona, v: &Aula) -> Bien<Vec<Value>> {
    let mut res = vec![];
    let mut poner = |tipo: &str, clase: &str, x: &Value, titulo: &str, detalle: Value| {
        res.push(
            json!({"tipo":tipo,"clase":clase,"id":x["id"],"titulo":x[titulo],"detalle":detalle}),
        );
    };
    for x in filas(
        bd,
        "SELECT id,nombre,detalle,dueno FROM plantillas WHERE estado='lista' AND activa=1 AND id<>'sin-plantilla' ORDER BY nombre",
        [],
    )? {
        if p.accesible(bd, "plantilla", texto_de(&x, "id"), x["dueno"].as_i64())? {
            poner(
                "plantilla",
                "Un escritorio nuevo para cada persona",
                &x,
                "nombre",
                x["detalle"].clone(),
            );
        }
    }
    for x in filas(
        bd,
        "SELECT id,nombre,detalle FROM despliegues WHERE borrando=0 AND categoria=? ORDER BY creado DESC LIMIT 500",
        [&v.categoria],
    )? {
        if sesion::consultas::gobierna_como(bd, p, texto_de(&x, "id"), false)? == Some(true) {
            poner(
                "despliegue",
                "Un despliegue que ya tienes",
                &x,
                "nombre",
                x["detalle"].clone(),
            );
        }
    }
    let (donde, args) = p.alcance("q");
    let sql = format!(
        "SELECT x.id,x.titulo,t.nombre t FROM practicas x JOIN personas q ON q.id=x.autor JOIN plantillas t ON t.id=x.plantilla AND t.estado='lista' WHERE x.revisar=0 AND x.criterios<>'[]' AND {donde} ORDER BY x.cambiado DESC LIMIT 300"
    );
    for x in filas(bd, &sql, rusqlite::params_from_iter(args))? {
        let detalle = json!(format!("Con {}", texto_de(&x, "t")));
        poner(
            "practica",
            "Una práctica, con su corrección",
            &x,
            "titulo",
            detalle,
        );
    }
    for x in filas(
        bd,
        "SELECT * FROM maquinas_pedidas WHERE tipo<>'moodle' ORDER BY creado DESC LIMIT 200",
        [],
    )? {
        if sesion::consultas::ve_entrega(bd, p, &x)? {
            let detalle = json!(format!("Para {}", texto_de(&x, "para")));
            poner(
                "entrega",
                "Una entrega de máquina que ya has pedido",
                &x,
                "titulo",
                detalle,
            );
        }
    }
    Ok(res)
}

impl PortalSolo {
    /// Página de elegir contenido, dentro del aula virtual. Vale la ficha, no la sesión.
    pub(super) fn lti_hueco(&self, l: &Llega, que: &str) -> Bien<Respuesta> {
        let d = l.datos()?;
        let ficha = texto_de(&d, "ficha");
        let (v, x, cliente) = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let f = ver(bd, "lti_hueco", ficha)?;
            let v = match &f {
                Some(f) => plataforma(bd, texto_de(f, "plat"), true)?,
                None => None,
            };
            let (Some(mut f), Some(v)) = (f, v.filter(|v| v.docentes)) else {
                return no(403, VENTANA);
            };
            let cliente = self.cliente_moodle(bd, &v)?;
            (v, f["x"].take(), cliente)
        };
        let sub = texto_de(&x, "sub");
        let devolver = |bd: &Connection, elementos: Value| -> Bien<Value> {
            if usar(bd, "lti_hueco", ficha)?.is_none() {
                return no(403, VENTANA);
            }
            Ok(json!({"destino":x["volver"],"jwt":cliente.elegido(&x, elementos)?}))
        };
        let r = |v: Value| Ok(sesion::json_respuesta(StatusCode::OK, v));
        if que == "nada" {
            return r(self.apuntar_moodle(|bd| devolver(bd, json!([])))?);
        }
        let q = self.apuntar_moodle(|bd| match unida(bd, &v, sub)? {
            None if que == "cuenta" => Ok(Some(cuentas::crear(bd, &v, &x, "")?)),
            q => Ok(q),
        })?;
        let q = match q {
            None if que == "ver" => {
                return r(json!({"falta":true,"plataforma":v.nombre,"nombre":x["nombre"]}));
            }
            Some(q) if matches!(que, "ver" | "cuenta" | "elegir") => q,
            _ => return no(400, "Petición no válida."),
        };
        let c = self.apuntar_moodle(|bd| cursos::miembro(bd, &v, q.p.id, &x, segundos()?))?;
        let (q, lista) = {
            let e = self.estado()?;
            let q = Cuenta::segura(&e.bd.0, q.p.id)?;
            q.exigir(&e.bd.0)?;
            let lista = ofrece(&e.bd.0, &q.p, &v)?;
            (q, lista)
        };
        if que != "elegir" {
            return r(
                json!({"nombre":q.nombre,"curso":c.nombre,"grupo":c.grupo,"lista":lista,"con_nota":x["con_nota"],
                "rams":[1024,1536,2048,3072,4096,6144,8192],"cpus":[1,2,3,4]}),
            );
        }
        let elegido = lista
            .iter()
            .find(|y| y["tipo"] == d["tipo"] && y["id"] == d["id"]);
        let Some(y) = elegido else {
            return no(400, "Elige algo de la lista.");
        };
        let titulo = if vacio(&d["titulo"]) { y } else { &d };
        let titulo = claves::texto(titulo, "titulo", "el título", 100).or_else(|m| no(400, m))?;
        let (tipo, objeto) = (texto_de(y, "tipo"), texto_de(y, "id"));
        self.como((l.q.ip, l.q.seguro), &q.p, |cx| {
            let mut datos = json!({});
            // El despliegue se crea con la primera entrada: si se cancela en Moodle, no queda nada.
            if matches!(tipo, "plantilla" | "practica") {
                for k in ["ram", "cpu", "red"] {
                    datos[k] = d[k].clone();
                }
                let mut pieza = datos.clone();
                pieza["plantilla"] = match tipo {
                    "practica" => practica(cx.bd, &q.p, objeto)?["plantilla"].take(),
                    _ => json!(objeto),
                };
                desp::vale(cx, &pieza)?;
            }
            let id = base16ct::lower::encode_string(&rand::random::<[u8; 12]>());
            let mut nuevo = json!({"type":"ltiResourceLink","title":titulo,"custom":{"pupitre":id},"window":{"targetName":"_blank"}});
            if !vacio(&x["con_nota"]) && d["con_nota"] == true {
                nuevo["lineItem"] = json!({"scoreMaximum":notas::MAXIMO,"label":titulo,"resourceId":id});
            }
            let res = devolver(cx.bd, json!([nuevo]))?;
            cx.bd.execute(
                "INSERT INTO lti_recursos VALUES(?,?,?,?,?,?,?,?)",
                params![id, c.id, tipo, objeto, titulo, datos.to_string(), q.p.id, cx.ahora],
            )?;
            entrada::apuntar(cx.bd, q.p.id, cx.ahora, &format!("Enlaza «{titulo}» en el curso «{}» de «{}»", c.nombre, v.nombre))?;
            Ok(sesion::json_respuesta(StatusCode::OK, res))
        })
    }
}
