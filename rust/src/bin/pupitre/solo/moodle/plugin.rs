//! Lo que pide el plugin «Pupitre» de Moodle, de servidor a servidor. El trato entre los dos está en moodle/PUPITRE.md.
//! Cada petición va firmada con un secreto compartido, vale un minuto y una sola vez, y nunca sale de la categoría de su conexión.
use super::*;
use contenido::OCULTO;
use crear::entregas;
use cuentas::{Cuenta, unida};
use entrada::Motivo;
use protocolo::linea;
use ring::hmac;

const PROTOCOLO: &str = "PUPITRE-MOODLE-1";
const MARGEN: f64 = 60.;
const CADUCADO: &str = "Este enlace ya no vale. Vuelve a la tarea y pulsa «Abrir» otra vez.";
const SIN_ENTREGA: &str = "Esa entrega no existe.";
const SIN_ESCRITORIO: &str = "Ese escritorio no existe.";
const SITIO: i64 = 5 << 30;

fn texto_firmado(lineas: &[&str]) -> Vec<u8> {
    let mut t = PROTOCOLO.to_owned();
    for l in lineas {
        t.push('\n');
        t.push_str(l);
    }
    t.into_bytes()
}
fn llave(secreto: &str) -> hmac::Key {
    hmac::Key::new(hmac::HMAC_SHA256, secreto.as_bytes())
}
fn resumen(b: &[u8]) -> String {
    base16ct::lower::encode_string(ring::digest::digest(&ring::digest::SHA256, b).as_ref())
}

/// Quien llama, con lo que hace falta para firmarle la respuesta.
struct Llamada {
    v: Aula,
    secreto: String,
    unica: String,
}

/// Todo lo que falla da igual: no se dice cuál de las comprobaciones ha sido.
fn quien_habla(bd: &Connection, l: &Llega) -> Bien<Option<Llamada>> {
    let cab = |n: &str| {
        let v = l.cabeceras.get(format!("x-pupitre-{n}"));
        v.and_then(|v| v.to_str().ok()).unwrap_or_default()
    };
    let (conexion, fecha, unica) = (cab("conexion"), cab("fecha"), cab("unica"));
    let id: Option<String> = bd
        .query_row(
            "SELECT id FROM lti_plataformas WHERE conexion=? AND activa=1",
            [conexion],
            |r| r.get(0),
        )
        .optional()?;
    let secretos = secretos::leer(bd)?;
    let secreto = id
        .as_ref()
        .and_then(|id| secretos.get(&format!("plugin:{id}")))
        .filter(|s| !s.is_empty());
    let ruta = l.q.uri.path_and_query().map_or("/", |p| p.as_str());
    let cuerpo = resumen(&l.cuerpo);
    let dicho = texto_firmado(&["peticion", conexion, "POST", ruta, fecha, unica, &cuerpo]);
    let firma = base16ct::lower::decode_vec(cab("firma")).unwrap_or_default();
    let buena = hmac::verify(&llave(secreto.map_or("", String::as_str)), &dicho, &firma).is_ok();
    let (Some(id), Some(secreto)) = (id, secreto) else {
        return Ok(None);
    };
    let t = segundos()?;
    let a_tiempo = (1..=12).contains(&fecha.len())
        && fecha.bytes().all(|b| b.is_ascii_digit())
        && fecha.parse::<f64>().is_ok_and(|f| (t - f).abs() <= MARGEN);
    let bien_escrita = unica.len() == 32
        && unica
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b));
    if !buena || !a_tiempo || !bien_escrita {
        return Ok(None);
    }
    let nueva = bd.execute(
        "INSERT OR IGNORE INTO lti_usados VALUES(?,?)",
        params![
            sesion::sha256(&format!("plugin:{id}:{unica}")),
            t + 2. * MARGEN + 1.
        ],
    )?;
    let v = plataforma(bd, &id, true)?;
    Ok(v.filter(|_| nueva == 1).map(|v| Llamada {
        v,
        secreto: secreto.clone(),
        unica: unica.into(),
    }))
}

/// Las plantillas que podría usar cualquier docente de la categoría.
fn plantillas(bd: &Connection, v: &Aula) -> Bien<Vec<(String, String)>> {
    let nadie = Persona {
        id: 0,
        rol: Rol::Docente,
        categoria: v.categoria.clone(),
    };
    let l = bd
        .prepare("SELECT id,nombre,dueno FROM plantillas WHERE estado='lista' AND activa=1 AND id<>'sin-plantilla' ORDER BY nombre")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
        .collect::<rusqlite::Result<Vec<(String, String, Option<i64>)>>>()?;
    let mut res = Vec::new();
    for (id, nombre, dueno) in l {
        if nadie.accesible(bd, "plantilla", &id, dueno)? {
            res.push((id, nombre));
        }
    }
    Ok(res)
}

struct Suyo {
    id: String,
    nombre: String,
    estado: String,
    plantilla: String,
    volumen: String,
    disco2: String,
}
/// Sus escritorios, sin los que su docente tiene ocultos.
fn suyos(bd: &Connection, q: Option<&Cuenta>) -> Bien<Vec<Suyo>> {
    let Some(q) = q else {
        return Ok(Vec::new());
    };
    let sql = format!(
        "SELECT id,nombre,estado,plantilla,volumen,disco2 FROM escritorios e WHERE dueno=? AND entrega='' AND estado NOT IN('papelera','desechando','borrando') AND NOT ({OCULTO}) ORDER BY creado"
    );
    Ok(bd
        .prepare(&sql)?
        .query_map([q.p.id], |r| {
            Ok(Suyo {
                id: r.get(0)?,
                nombre: r.get(1)?,
                estado: r.get(2)?,
                plantilla: r.get(3)?,
                volumen: r.get(4)?,
                disco2: r.get(5)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?)
}
fn ocupa(c: &Contexto<'_>, e: &Suyo) -> i64 {
    [&e.volumen, &e.disco2]
        .into_iter()
        .filter(|v| !v.is_empty())
        .filter_map(|v| c.motor.medida(v).ok())
        .map(|m| m.ocupado)
        .sum()
}
fn guardando(bd: &Connection, id: &str) -> Bien<bool> {
    Ok(bd
        .prepare("SELECT 1 FROM maquinas_turno WHERE escritorio=? AND aviso=''")?
        .exists([id])?)
}

/// Lo que se le niega a otra pieza, con su mensaje: la respuesta tiene que ir firmada.
fn negado(c: Cambio) -> Mal {
    let m = c.respuesta.extensions().get::<MotivoCambio>();
    let m = m.map_or("Ahora no se puede.".into(), |m| m.0.clone());
    Mal::No(c.respuesta.status().as_u16(), m)
}

/// La entrega que hizo esta conexión con esa petición: su petición de máquina y de quién es.
fn entrega(bd: &Connection, v: &Aula, i: &Value) -> Bien<Option<(String, i64)>> {
    let Some(i) = i.as_str() else {
        return Ok(None);
    };
    Ok(bd
        .query_row(
            "SELECT pedida,persona FROM lti_entregas WHERE peticion=? AND plataforma=? AND soltada=0",
            [i, &v.id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?)
}

fn recibo(bd: &Connection, pedida: &str, persona: i64) -> Bien<Value> {
    let x = filas(
        bd,
        "SELECT * FROM maquinas_entregadas WHERE pedida=? AND persona=?",
        params![pedida, persona],
    )?
    .pop();
    if let Some(x) = x {
        let q = filas(bd, "SELECT * FROM maquinas_pedidas WHERE id=?", [pedida])?.pop();
        let entero = |v: &Value| v.as_f64().unwrap_or_default() as i64;
        let mut r = json!({
            "estado": if x["borrada"].is_null() { "guardada" } else { "borrada" },
            "congelada": entero(&x["congelada"]), "bytes": x["bytes"], "huella": x["huella"],
        });
        let dias = sesion::ajuste(bd, "entregas")?["dias"].as_i64();
        let q = q.ok_or_else(|| Error::from("Falta la entrega."))?;
        if let Some(f) = sesion::consultas::fin_entrega(&x, &q, dias.unwrap_or(90), segundos()?) {
            r["se_borra"] = json!(f as i64);
        }
        return Ok(r);
    }
    let aviso: Option<String> = bd
        .query_row(
            "SELECT aviso FROM maquinas_turno WHERE pedida=? AND persona=?",
            params![pedida, persona],
            |r| r.get(0),
        )
        .optional()?;
    Ok(match aviso.as_deref() {
        Some("") => json!({"estado":"guardando"}),
        a => {
            json!({"estado":"fallo","motivo":a.unwrap_or("No se ha podido guardar la máquina. Vuelve a entregar.")})
        }
    })
}

fn preparar(c: &mut Contexto<'_>, v: &Aula, q: &Cuenta, d: &Value) -> Bien<Value> {
    let t = plantillas(c.bd, v)?
        .into_iter()
        .find(|t| d["plantilla"] == t.0);
    let Some((plantilla, nombre)) = t else {
        return no(404, "Esa plantilla ya no existe. Avisa a tu docente.");
    };
    if !suyos(c.bd, Some(q))?
        .iter()
        .any(|e| e.plantilla == plantilla)
    {
        let corto = nombre.chars().take(40).collect::<String>();
        let nuevo = crear::Nuevo {
            nombre: &corto,
            dueno: q.p.id,
            plantilla: &plantilla,
            ram: 2048,
            cpu: 2,
            red: "internet",
            gb: 0,
            encender: false,
        };
        crear::poner(c, &nuevo)?.map_err(negado)?;
        let m = format!(
            "Recibe un escritorio de «{nombre}» para una tarea de «{}»",
            v.nombre
        );
        entrada::apuntar(c.bd, q.p.id, c.ahora, &m)?;
    }
    Ok(json!({}))
}

fn entrar(c: &mut Contexto<'_>, v: &Aula, q: Option<&Cuenta>, d: &Value) -> Bien<Value> {
    let id = if d.get("peticion").is_some() {
        // Quién puede ver esa entrega lo ha decidido Moodle: aquí, que sea de esta conexión.
        let Some((pedida, persona)) = entrega(c.bd, v, &d["peticion"])? else {
            return no(404, SIN_ENTREGA);
        };
        let x: Option<String> = c
            .bd
            .query_row(
                "SELECT id FROM maquinas_entregadas WHERE pedida=? AND persona=? AND borrada IS NULL",
                params![pedida, persona],
                |r| r.get(0),
            )
            .optional()?;
        let Some(x) = x else {
            return no(404, SIN_ENTREGA);
        };
        let id = entregas::abrir_copia(c, &x, "aislada")?.map_err(negado)?;
        // Moodle dice cómo se llama: si corrige sin ver nombres, aquí tampoco pueden salir.
        let rotulo = linea(&d["rotulo"], 60);
        let rotulo = if rotulo.is_empty() {
            "una persona"
        } else {
            &rotulo
        };
        let nombre = format!("Entrega de {rotulo}")
            .chars()
            .take(40)
            .collect::<String>();
        c.bd.execute("UPDATE escritorios SET nombre=? WHERE id=?", [&nombre, &id])?;
        id
    } else {
        let suyo = suyos(c.bd, q)?
            .into_iter()
            .find(|e| d["escritorio"] == e.id);
        let Some(e) = suyo else {
            return no(404, SIN_ESCRITORIO);
        };
        e.id
    };
    let pase = azar();
    let datos = json!({"plat":v.id,"id":id});
    nueva(c.bd, "moodle_pase", &datos, 120., q.map(|q| q.p.id), &pase)?;
    Ok(json!({"pase":pase}))
}

fn entregar(c: &mut Contexto<'_>, v: &Aula, q: Option<&Cuenta>, d: &Value) -> Bien<Value> {
    let bd = c.bd;
    let i = d["peticion"].as_str().filter(|s| {
        s.len() == 36
            && s.bytes()
                .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b) || b == b'-')
    });
    let Some(i) = i else {
        return no(400, "Petición no válida.");
    };
    if entrega(bd, v, &d["peticion"])?.is_none() {
        let e = suyos(bd, q)?.into_iter().find(|e| d["escritorio"] == e.id);
        let (Some(q), Some(e)) = (q, e) else {
            return no(404, SIN_ESCRITORIO);
        };
        if c.motor.espacio_de(&e.volumen)?.1 - ocupa(c, &e) < SITIO {
            return no(507, guardado::SIN_SITIO);
        }
        if guardando(bd, &e.id)? {
            return no(409, "Ya se está guardando esa máquina.");
        }
        if matches!(e.estado.as_str(), "suspendiendo" | "suspendido") {
            return no(
                409,
                "Está suspendida. Iníciala en Pupitre y guarda tu trabajo antes de entregar.",
            );
        }
        // Qué sitio ocupa en Moodle: una nueva sustituye a la anterior del mismo, cuando ya está guardada. Sin ese dato no sustituye a nada.
        let dato = |k: &str| match &d[k] {
            Value::String(_) => Some(linea(&d[k], 40)),
            Value::Number(n) if !n.is_f64() => Some(n.to_string()),
            _ => None,
        };
        let sitio = dato("tarea").zip(dato("intento"));
        let sitio = sitio.map_or(String::new(), |(a, b)| format!("{a}/{b}"));
        let titulo = Some(linea(&d["titulo"], 60)).filter(|s| !s.is_empty());
        let titulo = titulo.unwrap_or_else(|| "Tarea de Moodle".into());
        let hora = d["solicitada"].as_i64().map(|h| h as f64);
        let hora = hora.filter(|h| 0. < *h && *h < c.ahora).unwrap_or(c.ahora);
        let pedida = crear::clave();
        bd.execute(
            "INSERT INTO maquinas_pedidas(id,titulo,tipo,valor,para,categoria,creado,repetir) VALUES(?,?,'moodle',?,?,?,?,0)",
            params![pedida, titulo, i, v.nombre, v.categoria, c.ahora],
        )?;
        bd.execute(
            "INSERT INTO lti_entregas VALUES(?,?,?,?,?,?,0)",
            params![i, v.id, pedida, q.p.id, sitio, c.ahora],
        )?;
        bd.execute(
            "INSERT INTO maquinas_turno(pedida,persona,escritorio,por,solicitada) VALUES(?,?,?,'alumno',?)",
            params![pedida, q.p.id, e.id, hora],
        )?;
        let m = format!(
            "Entrega su máquina «{}» en «{titulo}», desde «{}»",
            e.nombre, v.nombre
        );
        entrada::apuntar(bd, q.p.id, c.ahora, &m)?;
    }
    match (entrega(bd, v, &d["peticion"])?, q) {
        (Some((pedida, persona)), Some(q)) if persona == q.p.id => recibo(bd, &pedida, persona),
        _ => no(404, SIN_ENTREGA),
    }
}

fn portal(bd: &Connection, m: &str) -> Bien<()> {
    bd.execute(
        "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
        params![segundos()?, m],
    )?;
    Ok(())
}

/// Moodle ya no las necesita.
fn soltar(bd: &Connection, v: &Aula, d: &Value) -> Bien<Value> {
    let l = d["peticiones"].as_array().into_iter().flatten();
    let l: Vec<_> = l.filter(|i| i.is_string()).take(200).collect();
    let n = bd.execute(
        "UPDATE lti_entregas SET soltada=1 WHERE plataforma=? AND soltada=0 AND peticion IN(SELECT value FROM json_each(?))",
        params![v.id, json!(l).to_string()],
    )?;
    if n > 0 {
        portal(
            bd,
            &format!("«{}» suelta {n} máquinas entregadas", v.nombre),
        )?;
        barrer(bd)?;
    }
    Ok(json!({}))
}

/// Borra las soltadas y las sustituidas. Las que se están guardando, cuando acaben: así la copia nunca se corta a medias.
pub(super) fn barrer(bd: &Connection) -> Bien<()> {
    bd.execute(
        "UPDATE lti_entregas AS x SET soltada=1 WHERE soltada=0 AND sitio<>'' AND EXISTS(SELECT 1 FROM lti_entregas y JOIN maquinas_entregadas m ON m.pedida=y.pedida
         WHERE y.plataforma=x.plataforma AND y.persona=x.persona AND y.sitio=x.sitio AND y.creada>x.creada)",
        [],
    )?;
    let l = bd
        .prepare("SELECT pedida,persona FROM lti_entregas WHERE soltada=1")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<Vec<(String, i64)>>>()?;
    for (pedida, persona) in l {
        if recibo(bd, &pedida, persona)?["estado"] == "guardando" {
            continue;
        }
        let ids = bd
            .prepare("SELECT id FROM maquinas_entregadas WHERE pedida=? AND persona=?")?
            .query_map(params![pedida, persona], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?;
        for id in ids {
            entregas::soltar(bd, &id)?;
        }
        bd.execute("DELETE FROM maquinas_entregadas WHERE pedida=?", [&pedida])?;
        bd.execute("DELETE FROM maquinas_pedidas WHERE id=?", [&pedida])?;
    }
    Ok(())
}

/// Llega alguien desde una tarea de Moodle. Detrás de «#» no queda en registros ni viaja a otras webs.
pub(in super::super) fn llega(uri: &hyper::Uri) -> Result<Respuesta, Error> {
    let f = form_urlencoded::parse(uri.query().unwrap_or_default().as_bytes())
        .find(|(k, _)| k == "pase")
        .map(|(_, v)| v.into_owned())
        .filter(|f| {
            (32..=128).contains(&f.len())
                && f.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"_-".contains(&b))
        });
    let mut r = salta(&format!("/#moodle-pase/{}", f.as_deref().unwrap_or("x")))?;
    archivos::cabeceras(&mut r, "no-cache");
    Ok(r)
}

/// De quién es un pase y por qué conexión llega.
fn del_pase(bd: &Connection, persona: Option<i64>, f: &Value) -> Bien<(Cuenta, Aula)> {
    let q = match persona {
        Some(id) => Cuenta::leer(bd, id)?.filter(|q| q.activa),
        None => None,
    };
    let (Some(q), Some(v)) = (q, plataforma(bd, texto_de(f, "plat"), true)?) else {
        return no(403, CADUCADO);
    };
    cuentas::admite(&v, &q.p)?;
    Ok((q, v))
}

impl PortalSolo {
    pub(super) fn atender_plugin(&self, l: &Llega, que: &str) -> Bien<Respuesta> {
        let marca = format!("ip:plugin:{}", l.q.ip);
        let quien = {
            let mut e = self.estado()?;
            let falta = e.freno.espera(&[&marca]);
            if falta > 0 {
                return no(
                    429,
                    format!("Demasiados intentos. Espera {falta} segundos."),
                );
            }
            let quien = quien_habla(&e.bd.0, l)?;
            if quien.is_none() {
                e.freno.fallo(&[&marca]);
            }
            quien
        };
        // Sin firma buena no se firma la respuesta.
        let Some(quien) = quien else {
            return no(401, "Petición no válida.");
        };
        let d = serde_json::from_slice::<Value>(&l.cuerpo).ok();
        let d = d.filter(Value::is_object).unwrap_or_else(|| json!({}));
        let (codigo, res) = match self.orden_plugin(l, &quien.v, que, &d) {
            Ok(v) => (200, v),
            Err(Mal::No(c, m)) => (c, json!({"error":m})),
            Err(e) => return Err(e),
        };
        if que == "entregar" {
            self.moodle.guardar.notify_one();
        }
        let res = res.to_string().into_bytes();
        let conexion = quien.v.conexion.as_deref().unwrap_or_default();
        let (n, suma) = (codigo.to_string(), resumen(&res));
        let dicho = texto_firmado(&["respuesta", conexion, &quien.unica, &n, &suma]);
        let firma = hmac::sign(&llave(&quien.secreto), &dicho);
        let mut r = texto(estado_http(codigo), "application/json", res);
        archivos::cabeceras(&mut r, "no-store");
        let firma = base16ct::lower::encode_string(firma.as_ref()).parse();
        let firma = firma.map_err(|_| Error::from("Firma no válida."))?;
        r.headers_mut().insert("x-pupitre-firma", firma);
        Ok(r)
    }

    fn orden_plugin(&self, l: &Llega, v: &Aula, que: &str, d: &Value) -> Bien<Value> {
        let rol = match que {
            "estado" | "plantillas" | "entrega" | "soltar" => None,
            "escritorios" | "preparar" | "entregar" => Some("alumno"),
            "entrada" if d.get("peticion").is_some() => Some("docente"),
            "entrada" => Some("alumno"),
            _ => return no(404, "Eso no existe."),
        };
        let q = match rol {
            Some(rol) => self.apuntar_moodle(|bd| {
                let x = &d["persona"];
                let id = x["id"].as_str().filter(|s| {
                    (1..=18).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit())
                });
                let Some(id) = id.filter(|_| x["rol"] == rol) else {
                    return no(403, "Esta conexión no puede hacer eso.");
                };
                let q = unida(bd, v, id)?;
                if q.as_ref().is_some_and(|q| !q.activa) {
                    return no(403, "Esa cuenta de Pupitre está desactivada.");
                }
                if q.is_some() || que != "preparar" && rol != "docente" {
                    return Ok(q);
                }
                // Corregir por aquí solo da copias de lo entregado: si la conexión no admite docentes, su cuenta es de alumno.
                let rol = if v.docentes { rol } else { "alumno" };
                let x = json!({"sub":id,"rol":rol,"nombre":linea(&x["nombre"], 60)});
                cuentas::crear(bd, v, &x, "").map(Some)
            })?,
            None => None,
        };
        // Lo que se crea lo hace administración; lo que se abre, quien lo pide.
        let quien = {
            let e = self.estado()?;
            let sql = "SELECT id FROM personas WHERE rol='admin' AND activa=1 ORDER BY id LIMIT 1";
            match &q {
                Some(q) if que != "preparar" => q.p.clone(),
                _ => {
                    let id = e.bd.0.query_row(sql, [], |r| r.get(0))?;
                    Cuenta::segura(&e.bd.0, id)?.p
                }
            }
        };
        self.como((l.q.ip, l.q.seguro), &quien, |c| match (que, &q) {
            ("estado", _) => {
                let sql = "SELECT nombre FROM categorias WHERE id=?";
                let n: String = c.bd.query_row(sql, [&v.categoria], |r| r.get(0))?;
                Ok(json!({"nombre":"Pupitre","categoria":n,"version":"1"}))
            }
            ("plantillas", _) => {
                let l = plantillas(c.bd, v)?.into_iter().take(200);
                let l: Vec<_> = l.map(|(id, n)| json!({"id":id,"nombre":n})).collect();
                Ok(json!({"plantillas":l}))
            }
            ("escritorios", q) => {
                let pide = Some(&d["plantilla"]).filter(|v| !vacio(v));
                let mut l = Vec::new();
                for e in suyos(c.bd, q.as_ref())? {
                    if l.len() == 200 {
                        break;
                    }
                    if pide.is_some_and(|p| *p != e.plantilla) {
                        continue;
                    }
                    let pega = if e.estado == "creando" {
                        "Todavía se está preparando."
                    } else if guardando(c.bd, &e.id)? {
                        "Ya se está guardando."
                    } else if matches!(e.estado.as_str(), "suspendiendo" | "suspendido") {
                        "Está suspendida: iníciala antes."
                    } else {
                        ""
                    };
                    let aviso = if e.estado == "listo" {
                        "Se apagará un momento para copiarla."
                    } else {
                        ""
                    };
                    let encendido = matches!(e.estado.as_str(), "listo" | "arrancando");
                    l.push(json!({"id":e.id,"nombre":e.nombre,"encendido":encendido,"bytes":ocupa(c, &e),"pega":pega,"aviso":aviso}));
                }
                Ok(json!({"escritorios":l}))
            }
            ("preparar", Some(q)) => preparar(c, v, q, d),
            ("entrada", q) => entrar(c, v, q.as_ref(), d),
            ("entregar", q) => entregar(c, v, q.as_ref(), d),
            ("entrega", _) => match entrega(c.bd, v, &d["peticion"])? {
                Some((pedida, persona)) => recibo(c.bd, &pedida, persona),
                None => no(404, SIN_ENTREGA),
            },
            _ => soltar(c.bd, v, d),
        })
    }

    pub(super) fn pase_ver(&self, l: &Llega) -> Bien<Respuesta> {
        let d = l.datos()?;
        let e = self.estado()?;
        let bd = &e.bd.0;
        let f = fichas_acceso::ver_de(bd, "moodle_pase", d["pase"].as_str().unwrap_or_default())?;
        let (persona, f) = f.unwrap_or_default();
        let (q, v) = del_pase(bd, persona, &f)?;
        let yo = sesion::identificar(bd, &l.q.huella, segundos()?, false)?;
        let dentro = yo.is_ok_and(|c| c.persona.id == q.p.id);
        Ok(sesion::json_respuesta(
            StatusCode::OK,
            json!({"nombre":q.nombre,"plataforma":v.nombre,"dentro":dentro}),
        ))
    }

    /// Entra con un pase. Se gasta en su propia transacción: aunque luego falle algo, no vuelve a valer.
    pub(super) fn pase_usar(&self, l: &Llega) -> Bien<Respuesta> {
        let d = l.datos()?;
        let pase = d["pase"].as_str().unwrap_or_default();
        let f = self.apuntar_moodle(|bd| Ok(usar(bd, "moodle_pase", pase)?))?;
        let (persona, f) = f.unwrap_or_default();
        self.apuntar_moodle(|bd| {
            let (q, v) = del_pase(bd, persona, &f)?;
            q.exigir(bd)?;
            let dentro = entrada::abrir(
                bd,
                q.p.id,
                &l.q.huella,
                &l.q.ip.to_string(),
                segundos()?,
                Motivo::Aula {
                    proveedor: format!("moodle:{}", v.id),
                    mensaje: format!("Entra desde una tarea de «{}»", v.nombre),
                },
            )?;
            let ir = format!("/consola?id={}", texto_de(&f, "id"));
            let mut r = sesion::json_respuesta(StatusCode::OK, json!({"ir":ir}));
            for g in dentro.headers().get_all(header::SET_COOKIE) {
                r.headers_mut().append(header::SET_COOKIE, g.clone());
            }
            Ok(r)
        })
    }
}
