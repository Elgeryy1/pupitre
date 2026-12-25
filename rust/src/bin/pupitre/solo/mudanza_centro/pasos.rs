//! Qué pasa con cada cosa de la carpeta. El ensayo y la mudanza usan lo mismo: el ensayo lo hace
//! todo en una transacción, sin discos, y la deshace.
use super::formato::{Cosa, Disco, Manifiesto, disco, numero};
use super::*;
use pupitre::csvs::llano;
use recursos::{Fallo, Res};
use rusqlite::{OptionalExtension, Transaction};
use sesion::consultas::nombres;
use std::collections::{HashMap, HashSet};
use std::path::Path;

/// Una cuenta sin contraseña: ninguna vale. Administración da las temporales desde «Personas».
const SIN_CLAVE: &str = "sin$$";

#[derive(Default)]
pub(super) struct Pedido {
    grupos: HashSet<String>,
    docentes: HashSet<String>,
    /// Número de origen → (dejar, otro o emparejar; usuario).
    personas: HashMap<String, (String, String)>,
    proveedor: String,
    /// MB por segundo al leer los discos. 0: sin tope.
    pub tope: u64,
}

pub(super) fn pedido(d: &Value) -> Result<Pedido, &'static str> {
    let error = "Revisa lo que se ha pedido traer.";
    let mut p = Pedido {
        tope: d["tope"].as_u64().unwrap_or(100).min(100_000),
        proveedor: d["proveedor"].as_str().unwrap_or_default().to_owned(),
        ..Default::default()
    };
    for (campo, a) in [("grupos", &mut p.grupos), ("docentes", &mut p.docentes)] {
        match &d["solo"][campo] {
            Value::Null => {}
            Value::Array(l) if l.len() <= 2000 => {
                for x in l {
                    a.insert(Some(numero(x)).filter(|s| !s.is_empty()).ok_or(error)?);
                }
            }
            _ => return Err(error),
        }
    }
    if let Some(o) = d["personas"].as_object() {
        for (de, x) in o {
            let que = x["que"].as_str().unwrap_or_default();
            if !matches!(que, "dejar" | "otro" | "emparejar") {
                return Err(error);
            }
            let usuario = x["usuario"].as_str().unwrap_or_default().trim();
            p.personas
                .insert(de.clone(), (que.into(), usuario.to_lowercase()));
        }
    }
    Ok(p)
}

impl Pedido {
    /// Lo que se pide, escrito siempre igual: entra en la huella del ensayo.
    pub(super) fn texto(&self) -> String {
        let orden = |s: &HashSet<String>| {
            let mut l = s.iter().cloned().collect::<Vec<_>>();
            l.sort();
            l
        };
        let mut personas = self.personas.iter().collect::<Vec<_>>();
        personas.sort();
        json!([
            orden(&self.grupos),
            orden(&self.docentes),
            personas,
            self.proveedor
        ])
        .to_string()
    }
}

#[derive(Clone, Copy)]
pub(super) enum Paso {
    Cosa(usize),
    /// Los docentes de un grupo, cuando ya están las personas.
    Docencia(usize),
}

/// Lo que se va a tratar y en qué orden: todo, o lo que toca a los grupos y docentes elegidos.
pub(super) fn pasos(m: &Manifiesto, p: &Pedido) -> Vec<Paso> {
    let todo = p.grupos.is_empty() && p.docentes.is_empty();
    let lista = |x: &Value| x.as_array().cloned().unwrap_or_default();
    let mut vale: HashSet<(&str, String)> = HashSet::new();
    if !todo {
        for g in &p.grupos {
            vale.insert(("grupo", g.clone()));
        }
        for d in &p.docentes {
            vale.insert(("persona", d.clone()));
        }
        for c in &m.cosas {
            let x = &c.x;
            match c.tipo {
                "grupo" if p.grupos.contains(&c.de) => {
                    for d in lista(&x["docentes"]) {
                        vale.insert(("persona", numero(&d)));
                    }
                }
                "persona" if p.grupos.contains(&numero(&x["grupo"])) => {
                    vale.insert(("persona", c.de.clone()));
                }
                _ => {}
            }
        }
        // Lo suyo de los elegidos, y lo que se les reparte.
        let toca = |x: &Value, campo: &str| {
            lista(&x[campo]).iter().any(|y| {
                y["con"] == "grupo" && p.grupos.contains(&numero(&y["valor"]))
                    || y["con"] == "persona" && p.docentes.contains(&numero(&y["valor"]))
            })
        };
        let de_docente = |x: &Value| p.docentes.contains(&numero(&x["dueno"]));
        for c in &m.cosas {
            let x = &c.x;
            let entra = match c.tipo {
                "plantilla" => de_docente(x) || toca(x, "compartida"),
                "despliegue" => de_docente(x) || toca(x, "para"),
                "red" => de_docente(x) || p.grupos.contains(&numero(&x["grupo"])),
                _ => false,
            };
            if !entra {
                continue;
            }
            vale.insert((c.tipo, c.de.clone()));
            vale.insert(("persona", numero(&x["dueno"])));
            vale.insert(("grupo", numero(&x["grupo"])));
            for e in lista(&x["escritorios"]) {
                vale.insert(("plantilla", numero(&e["plantilla"])));
            }
            for y in lista(&x["para"]) {
                if y["con"] == "grupo" {
                    vale.insert(("grupo", numero(&y["valor"])));
                }
            }
        }
        // Las plantillas que han entrado por un despliegue traen a su dueño.
        for c in &m.cosas {
            if c.tipo == "plantilla" && vale.contains(&("plantilla", c.de.clone())) {
                vale.insert(("persona", numero(&c.x["dueno"])));
            }
        }
        for c in &m.cosas {
            if c.tipo == "persona" && vale.contains(&("persona", c.de.clone())) {
                vale.insert(("grupo", numero(&c.x["grupo"])));
                vale.insert(("categoria", numero(&c.x["categoria"])));
            }
        }
        for c in &m.cosas {
            if c.tipo == "grupo" && vale.contains(&("grupo", c.de.clone())) {
                vale.insert(("categoria", numero(&c.x["categoria"])));
            }
        }
    }
    let entra = |c: &Cosa| todo || vale.contains(&(c.tipo, c.de.clone()));
    let mut res = vec![];
    let mut docencias = false;
    for (i, c) in m.cosas.iter().enumerate() {
        // Van detrás de la última persona.
        if !docencias && matches!(c.tipo, "plantilla" | "red" | "despliegue") {
            docencias = true;
            docencia(m, &entra, &mut res);
        }
        if entra(c) {
            res.push(Paso::Cosa(i));
        }
    }
    if !docencias {
        docencia(m, &entra, &mut res);
    }
    res
}
fn docencia(m: &Manifiesto, entra: &dyn Fn(&Cosa) -> bool, res: &mut Vec<Paso>) {
    for (i, c) in m.cosas.iter().enumerate() {
        if c.tipo == "grupo" && entra(c) && c.x["docentes"].is_array() {
            res.push(Paso::Docencia(i));
        }
    }
}

pub(super) struct Linea {
    pub tipo: &'static str,
    pub de: String,
    pub nombre: String,
    /// nuevo, ya, emparejado, conflicto o no.
    pub que: &'static str,
    pub motivo: String,
    pub avisos: Vec<String>,
    /// La cuenta que ya hay, si choca.
    pub cuenta: Value,
    pub bytes: u64,
}
impl Linea {
    fn nueva(c: &Cosa) -> Self {
        let nombre = c.x["nombre"].as_str().unwrap_or_default();
        Self {
            tipo: c.tipo,
            de: c.de.clone(),
            nombre: nombre.chars().take(80).collect(),
            que: "nuevo",
            motivo: String::new(),
            avisos: vec![],
            cuenta: Value::Null,
            bytes: 0,
        }
    }
    fn como(mut self, que: &'static str, motivo: &str) -> Self {
        (self.que, self.motivo) = (que, motivo.into());
        self
    }
    pub(super) fn json(&self) -> Value {
        json!({"tipo":self.tipo,"de":self.de,"nombre":self.nombre,"que":self.que,"motivo":self.motivo,
            "avisos":self.avisos,"cuenta":self.cuenta,"bytes":self.bytes})
    }
}

/// Una plantilla a la que solo le falta copiar su disco.
pub(super) struct Plan {
    pub linea: Linea,
    pub disco: Disco,
    nombre: String,
    detalle: String,
    equipo: String,
    dueno: i64,
    compartida: Vec<Value>,
}

pub(super) enum Salida {
    Nada,
    Linea(Linea),
    Disco(Box<Plan>),
}

pub(super) struct Marcha<'a> {
    pub m: &'a Manifiesto,
    pub p: &'a Pedido,
    pub carpeta: &'a Path,
    /// Lo que ya se han llevado los discos de antes, para saber si caben.
    pub apartado: u64,
}

/// El objeto de aquí que salió de ese número, si sigue existiendo.
fn local(bd: &Connection, origen: &str, tipo: &str, de: &str) -> Result<Option<String>, Error> {
    let Some(objeto) = bd
        .query_row(
            "SELECT objeto FROM mudanza_origen WHERE origen=? AND tipo=? AND de=?",
            [origen, tipo, de],
            |r| r.get::<_, String>(0),
        )
        .optional()?
    else {
        return Ok(None);
    };
    Ok(existe(bd, tipo, &objeto)?.then_some(objeto))
}

pub(super) fn existe(bd: &Connection, tipo: &str, objeto: &str) -> Result<bool, Error> {
    let sql = match tipo {
        "categoria" => "SELECT 1 FROM categorias WHERE id=?",
        "grupo" => {
            "SELECT 1 FROM grupos WHERE categoria||'/'||nombre=?1 UNION ALL SELECT 1 FROM personas WHERE categoria||'/'||grupo=?1"
        }
        "persona" => {
            "SELECT 1 FROM personas WHERE CAST(id AS TEXT)=?1 AND NOT EXISTS(SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?1)"
        }
        "plantilla" => "SELECT 1 FROM plantillas WHERE id=?",
        "red" => "SELECT 1 FROM redes WHERE CAST(id AS TEXT)=?",
        "despliegue" => "SELECT 1 FROM despliegues WHERE id=? AND borrando=0",
        _ => return Ok(false),
    };
    Ok(bd.prepare(sql)?.exists([objeto])?)
}

fn apuntar(
    c: &Contexto<'_>,
    origen: &str,
    tipo: &str,
    de: &str,
    objeto: &str,
    creado: bool,
) -> Result<(), Error> {
    c.bd.execute(
        "INSERT OR REPLACE INTO mudanza_origen(origen,tipo,de,objeto,creado,cuando) VALUES(?,?,?,?,?,?)",
        params![origen, tipo, de, objeto, creado, c.ahora],
    )?;
    Ok(())
}

/// Lo de una cosa. Si no se puede, sale en la lista con el motivo y no deja nada a medias.
pub(super) fn tratar(
    c: &mut Contexto<'_>,
    t: &mut Marcha<'_>,
    paso: Paso,
) -> Result<Salida, Error> {
    let m = t.m;
    let (Paso::Cosa(i) | Paso::Docencia(i)) = paso;
    let cosa = &m.cosas[i];
    c.bd.execute_batch("SAVEPOINT paso")?;
    let hecho = if matches!(paso, Paso::Docencia(_)) {
        docentes(c, t, cosa)
    } else if cosa.de.is_empty() || cosa.repetida {
        Ok(Salida::Linea(Linea::nueva(cosa).como(
            "no",
            if cosa.repetida {
                "Su «id» está repetido en el archivo."
            } else {
                "No tiene «id»."
            },
        )))
    } else {
        uno(c, t, cosa)
    };
    let motivo = match hecho {
        Ok(s) => {
            // Lo que no se trae no deja rastro.
            let fuera = matches!(&s, Salida::Linea(l) if matches!(l.que, "no" | "conflicto"));
            if fuera {
                c.bd.execute_batch("ROLLBACK TO paso")?;
            }
            c.bd.execute_batch("RELEASE paso")?;
            return Ok(s);
        }
        Err(Fallo::Aviso(_, m)) => m,
        Err(Fallo::Hecho(x)) => match despliegues::pasa(x) {
            Err(Fallo::Aviso(_, m)) => m,
            _ => "No se puede.".into(),
        },
        Err(Fallo::Interno(e)) => return Err(e),
    };
    c.bd.execute_batch("ROLLBACK TO paso; RELEASE paso")?;
    Ok(Salida::Linea(Linea::nueva(cosa).como("no", &motivo)))
}

fn uno(c: &mut Contexto<'_>, t: &mut Marcha<'_>, cosa: &Cosa) -> Res<Salida> {
    let origen = &t.m.origen;
    let linea = Linea::nueva(cosa);
    if local(c.bd, origen, cosa.tipo, &cosa.de)?.is_some() {
        return Ok(Salida::Linea(
            linea.como("ya", "Se trajo en una mudanza anterior."),
        ));
    }
    Ok(match cosa.tipo {
        "categoria" => Salida::Linea(categoria(c, origen, cosa, linea)?),
        "grupo" => Salida::Linea(grupo(c, origen, cosa, linea)?),
        "persona" => Salida::Linea(persona(c, t, cosa, linea)?),
        "plantilla" => plantilla(c, t, cosa, linea)?,
        "red" => Salida::Linea(red(c, origen, cosa, linea)?),
        _ => Salida::Linea(despliegue(c, origen, cosa, linea)?),
    })
}

fn categoria(c: &Contexto<'_>, origen: &str, cosa: &Cosa, mut l: Linea) -> Res<Linea> {
    let nombre = claves::texto(&cosa.x, "nombre", "el nombre de la categoría", 50)?;
    let plano = llano(&nombre);
    let hay =
        c.bd.prepare("SELECT id,nombre FROM categorias")?
            .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
    l.nombre.clone_from(&nombre);
    if let Some((id, _)) = hay.iter().find(|x| llano(&x.1) == plano) {
        apuntar(c, origen, "categoria", &cosa.de, id, false)?;
        return Ok(l.como("ya", "Ya hay una categoría con ese nombre: se usará."));
    }
    let detalle = claves::opcional(&cosa.x, "detalle", "la descripción", 255)?;
    let base = grupos::identificador(&nombre);
    let (mut id, mut n) = (base.clone(), 1);
    while hay.iter().any(|x| x.0 == id) {
        n += 1;
        id = format!("{base}-{n}");
    }
    c.bd.execute(
        "INSERT INTO categorias(id,nombre,detalle) VALUES(?,?,?)",
        params![id, nombre, detalle],
    )?;
    apuntar(c, origen, "categoria", &cosa.de, &id, true)?;
    Ok(l)
}

/// La categoría de aquí que corresponde; sin ninguna, la de quien trae.
fn su_categoria(c: &Contexto<'_>, origen: &str, v: &Value) -> Res<String> {
    let de = numero(v);
    let cat = if de.is_empty() {
        c.persona.categoria.clone()
    } else {
        match local(c.bd, origen, "categoria", &de)? {
            Some(x) => x,
            None => return recursos::mal("Su categoría no se ha podido traer."),
        }
    };
    if personas::baja(c.bd, &cat)? {
        return recursos::mal("Su categoría se está eliminando.");
    }
    Ok(cat)
}
fn grupo(c: &Contexto<'_>, origen: &str, cosa: &Cosa, mut l: Linea) -> Res<Linea> {
    let cat = su_categoria(c, origen, &cosa.x["categoria"])?;
    let nombre = claves::texto(&cosa.x, "nombre", "el nombre del grupo", 30)?;
    let lista = nombres(c.bd, &cat)?;
    let nombre = grupos::existente(&lista, nombre);
    let objeto = format!("{cat}/{nombre}");
    l.nombre.clone_from(&nombre);
    if lista.contains(&nombre) {
        apuntar(c, origen, "grupo", &cosa.de, &objeto, false)?;
        return Ok(l.como("ya", "Ya hay un grupo con ese nombre: se usará."));
    }
    let detalle = claves::opcional(&cosa.x, "detalle", "la descripción", 255)?;
    c.bd.execute(
        "INSERT INTO grupos VALUES(?,?,?)",
        params![cat, nombre, detalle],
    )?;
    apuntar(c, origen, "grupo", &cosa.de, &objeto, true)?;
    Ok(l)
}

/// «categoría/grupo» de aquí.
fn su_grupo(c: &Contexto<'_>, origen: &str, v: &Value) -> Result<Option<(String, String)>, Error> {
    Ok(local(c.bd, origen, "grupo", &numero(v))?
        .and_then(|x| x.split_once('/').map(|(a, b)| (a.into(), b.into()))))
}
fn su_persona(c: &Contexto<'_>, origen: &str, v: &Value) -> Result<Option<i64>, Error> {
    Ok(local(c.bd, origen, "persona", &numero(v))?.and_then(|x| x.parse().ok()))
}

/// Solo a las cuentas creadas por la mudanza: a las emparejadas no se les toca nada.
fn docentes(c: &Contexto<'_>, t: &Marcha<'_>, cosa: &Cosa) -> Res<Salida> {
    let origen = &t.m.origen;
    let Some((cat, grupo)) = su_grupo(c, origen, &cosa.x["id"])? else {
        return Ok(Salida::Nada);
    };
    let mut fuera = 0;
    for x in cosa.x["docentes"].as_array().into_iter().flatten() {
        let creada: Option<i64> =
            c.bd.query_row(
                "SELECT p.id FROM mudanza_origen o JOIN personas p ON CAST(p.id AS TEXT)=o.objeto
                WHERE o.origen=? AND o.tipo='persona' AND o.de=? AND o.creado=1 AND p.rol='docente' AND p.categoria=?",
                params![origen, numero(x), cat],
                |r| r.get(0),
            )
            .optional()?;
        match creada {
            Some(id) => {
                c.bd.execute(
                    "INSERT OR IGNORE INTO docencia VALUES(?,?)",
                    params![id, grupo],
                )?;
            }
            None => fuera += 1,
        }
    }
    if fuera == 0 {
        return Ok(Salida::Nada);
    }
    let mut l = Linea::nueva(cosa).como("no", "");
    l.tipo = "docencia";
    l.nombre = grupo;
    l.motivo = format!(
        "{fuera} de sus docentes no se han asignado (cuenta emparejada, no traída o que no es de docente). Revísalo en «Personas»."
    );
    Ok(Salida::Linea(l))
}

fn cuenta_de(c: &Contexto<'_>, campo: &str, valor: &str) -> Result<Value, Error> {
    if valor.is_empty() {
        return Ok(Value::Null);
    }
    let sql = match campo {
        "usuario" => "SELECT id,usuario,nombre,rol FROM personas WHERE usuario=? COLLATE NOCASE",
        _ => {
            "SELECT id,usuario,nombre,rol FROM personas WHERE correo<>'' AND lower(correo)=lower(?)"
        }
    };
    Ok(c.bd
        .query_row(sql, [valor], |r| {
            Ok(
                json!({"id":r.get::<_,i64>(0)?,"usuario":r.get::<_,String>(1)?,
                "nombre":r.get::<_,String>(2)?,"rol":r.get::<_,String>(3)?}),
            )
        })
        .optional()?
        .unwrap_or(Value::Null))
}

fn persona(c: &Contexto<'_>, t: &Marcha<'_>, cosa: &Cosa, mut l: Linea) -> Res<Linea> {
    let (origen, x) = (&t.m.origen, &cosa.x);
    let nombre = claves::texto(x, "nombre", "el nombre", 60)?;
    let mut usuario = claves::usuario(x)?;
    l.nombre = format!("{nombre} ({usuario})");
    let mut correo = match identidades_acceso::correo(&x["correo"]) {
        Some(s) => s.to_owned(),
        None => {
            l.avisos
                .push("Su correo no es válido: se crea sin él.".into());
            String::new()
        }
    };
    let rol = match x["rol"].as_str() {
        Some("alumno") => Rol::Alumno,
        Some("docente") => Rol::Docente,
        Some("gestor") => Rol::Gestor,
        Some("admin") => {
            l.avisos
                .push("Era de administración: entra como docente.".into());
            Rol::Docente
        }
        _ => return recursos::mal("El tipo de cuenta debe ser alumno, docente, gestor o admin."),
    };
    let (que, pedido) =
        t.p.personas
            .get(&cosa.de)
            .map_or(("", ""), |x| (x.0.as_str(), x.1.as_str()));
    let mismo = cuenta_de(c, "usuario", &usuario)?;
    let mismo_correo = cuenta_de(c, "correo", &correo)?;
    if que == "emparejar" {
        let cuenta = if !pedido.is_empty() {
            cuenta_de(c, "usuario", pedido)?
        } else if mismo.is_null() {
            mismo_correo
        } else {
            mismo
        };
        let Some(id) = cuenta["id"].as_i64() else {
            return recursos::mal("No existe la cuenta con la que emparejarla.");
        };
        apuntar(c, origen, "persona", &cosa.de, &id.to_string(), false)?;
        let con = cuenta["usuario"].as_str().unwrap_or_default();
        l.motivo = format!("Es la cuenta «{con}» que ya existe. No se cambia nada en ella.");
        l.que = "emparejado";
        l.cuenta = cuenta;
        return Ok(l);
    }
    if que == "otro" {
        if !pedido.is_empty() {
            usuario = claves::usuario(&json!({ "usuario": pedido }))?;
        } else if !mismo.is_null() {
            let hay =
                c.bd.prepare("SELECT lower(usuario) FROM personas")?
                    .query_map([], |r| r.get(0))?
                    .collect::<rusqlite::Result<HashSet<String>>>()?;
            let del_archivo =
                t.m.cosas
                    .iter()
                    .filter_map(|y| y.x["usuario"].as_str().map(str::to_lowercase))
                    .collect();
            usuario = importar::generar(&nombre, &hay, &del_archivo);
        }
        if !cuenta_de(c, "usuario", &usuario)?.is_null() {
            return recursos::mal("Ese otro usuario también está cogido.");
        }
        if !mismo_correo.is_null() {
            l.avisos
                .push("Su correo ya es de otra cuenta: se crea sin él.".into());
            correo.clear();
        }
        l.nombre = format!("{nombre} ({usuario})");
    } else if !mismo.is_null() || !mismo_correo.is_null() {
        let (cuenta, motivo) = if mismo.is_null() {
            (mismo_correo, "Ya hay una cuenta con ese correo.")
        } else {
            (mismo, "Ya hay una cuenta con ese usuario.")
        };
        l.cuenta = cuenta;
        return Ok(l.como("conflicto", motivo));
    } else if que == "dejar" {
        return Ok(l.como("no", "Has elegido dejarla."));
    }
    let (cat, grupo) = if numero(&x["grupo"]).is_empty() {
        (su_categoria(c, origen, &x["categoria"])?, String::new())
    } else {
        match su_grupo(c, origen, &x["grupo"])? {
            Some(g) => g,
            None => return recursos::mal("Su grupo no se ha podido traer."),
        }
    };
    if let Some(m) = personas::cupo(c.bd, &cat, &grupo, 1, false)? {
        return recursos::mal(&m);
    }
    let externo = x["externo"].as_str().unwrap_or_default();
    let mut enlace = false;
    if !t.p.proveedor.is_empty() {
        if externo.is_empty() || externo.len() > 255 || externo.chars().any(char::is_control) {
            l.avisos
                .push("No trae identificador del acceso del centro: no se enlaza con él.".into());
        } else if c
            .bd
            .prepare("SELECT 1 FROM identidades WHERE proveedor=? AND externo=?")?
            .exists([&t.p.proveedor, externo])?
        {
            return recursos::mal("Su identificador del acceso del centro ya es de otra cuenta.");
        } else {
            enlace = true;
        }
    }
    let clave = if enlace {
        reconocer::EXTERNA
    } else {
        SIN_CLAVE
    };
    let id = personas::insertar_con(
        c.bd,
        &usuario,
        &nombre,
        (&grupo, rol, &cat),
        clave,
        c.ahora,
        false,
    )?;
    c.bd.execute(
        "UPDATE personas SET correo=? WHERE id=?",
        params![correo, id],
    )?;
    if enlace {
        c.bd.execute(
            "INSERT INTO identidades(proveedor,externo,persona,cuando) VALUES(?,?,?,?)",
            params![t.p.proveedor, externo, id, c.ahora],
        )?;
    }
    apuntar(c, origen, "persona", &cosa.de, &id.to_string(), true)?;
    Ok(l)
}

/// Quien va a ser su dueño aquí: la persona traída si da clase; si no, quien trae.
fn dueno(
    c: &Contexto<'_>,
    origen: &str,
    v: &Value,
    l: &mut Linea,
) -> Result<(Persona, String, String), Error> {
    let fila = |id: i64| {
        c.bd.query_row(
            "SELECT rol,categoria,grupo,nombre FROM personas WHERE id=?",
            [id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                ))
            },
        )
    };
    let mut id = su_persona(c, origen, v)?;
    if let Some(i) = id
        && fila(i)?.0 == "alumno"
    {
        id = None;
    }
    let id = id.unwrap_or_else(|| {
        l.avisos
            .push("Su dueño no está aquí o no da clase: queda a tu nombre.".into());
        c.persona.id
    });
    let (rol, categoria, grupo, nombre) = fila(id)?;
    let rol = serde_json::from_value(json!(rol))?;
    Ok((Persona { id, categoria, rol }, grupo, nombre))
}

/// Un contexto como si la orden la diera su dueño: así valen las mismas reglas que a mano.
fn como<'b>(c: &'b mut Contexto<'_>, quien: &'b Persona, datos: &'b Value) -> Contexto<'b> {
    let camino = c.camino;
    let mut otro = despliegues::con(c, datos, camino);
    otro.persona = quien;
    otro
}

fn plantilla(c: &mut Contexto<'_>, t: &mut Marcha<'_>, cosa: &Cosa, mut l: Linea) -> Res<Salida> {
    let (origen, x) = (&t.m.origen, &cosa.x);
    let nombre = claves::texto(x, "nombre", "el nombre de la plantilla", 40)?;
    let detalle = claves::opcional(x, "detalle", "la descripción", 140)?;
    l.nombre.clone_from(&nombre);
    let so = x["so"].as_str().unwrap_or_default();
    if !matches!(so, "" | "linux" | "win10" | "win11" | "winserver") {
        return recursos::mal("No se reconoce su sistema.");
    }
    let windows = so.starts_with("win");
    let firmware = match x["uefi"].as_str() {
        Some("si") if so == "win11" => "segura",
        Some("si") => "uefi",
        Some("no") => "bios",
        _ => {
            l.avisos.push(
                "No se sabe si arranca con UEFI: queda con BIOS. Si no arranca, cámbialo en la plantilla."
                    .into(),
            );
            "bios"
        }
    };
    let equipo = json!({"so":so,"firmware":firmware,"tpm":i64::from(so == "win11"),
        "disco_bus":if windows {"sata"} else {"virtio"},
        "tarjeta_red":if windows {"e1000e"} else {"virtio"},
        "video":if windows {"vga"} else {"virtio"}})
    .to_string();
    if x["redes"]
        .as_array()
        .is_some_and(|r| r.iter().any(|y| y != "internet"))
    {
        l.avisos.push(
            "Las plantillas no guardan redes: conéctalas en los escritorios que salgan de ella."
                .into(),
        );
    }
    let d = disco(t.carpeta, &x["disco"])?;
    let max = sesion::ajuste(c.bd, "disco_maximo")?
        .as_i64()
        .unwrap_or(200);
    let gb = i64::try_from(d.virtual_.div_ceil(motor::GIB as u64)).unwrap_or(i64::MAX);
    if gb > max {
        return recursos::mal(&format!("Su disco no cabe en el máximo de {max} GB."));
    }
    let (quien, grupo, suyo) = dueno(c, origen, &x["dueno"], &mut l)?;
    if let Some(f) = crear::limites(c, &quien, &grupo, &suyo, gb, false, crear::Alta::Plantilla)? {
        return Err(Fallo::Hecho(f));
    }
    let libre = espacio::libre_para_plantillas(c.motor)?.max(0) as u64;
    let ocupan = t.apartado.saturating_add(d.bytes);
    if libre.saturating_sub(ocupan) < 5 * motor::GIB as u64 {
        return recursos::mal("No queda sitio en el servidor para su disco.");
    }
    let mut compartida = vec![];
    for y in x["compartida"].as_array().into_iter().flatten().take(500) {
        let v = &y["valor"];
        let valor = match y["con"].as_str() {
            Some("todos") => Some(String::new()),
            Some("rol") => v
                .as_str()
                .filter(|r| matches!(*r, "alumno" | "docente" | "gestor"))
                .map(str::to_owned),
            Some(tipo @ ("grupo" | "persona" | "categoria")) => {
                local(c.bd, origen, tipo, &numero(v))?
            }
            _ => None,
        };
        match valor {
            Some(valor) => compartida.push(json!({"con":y["con"],"valor":valor})),
            None => l
                .avisos
                .push("No se puede compartir con alguien de su lista: revísalo.".into()),
        }
    }
    l.bytes = d.bytes;
    t.apartado = ocupan;
    Ok(Salida::Disco(Box::new(Plan {
        linea: l,
        disco: d,
        nombre,
        detalle,
        equipo,
        dueno: quien.id,
        compartida,
    })))
}

/// La fila de la plantilla, con su disco ya puesto. En el ensayo el disco no existe y se deshace.
pub(super) fn apuntar_plantilla(
    t: &Transaction<'_>,
    quien: &Persona,
    origen: &str,
    plan: &Plan,
    volumen: &str,
    ahora: f64,
) -> Result<(), Error> {
    let id = crear::clave();
    t.execute(
        "INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno,equipo) VALUES(?,?,?,?,'lista',?,?,?)",
        params![id, plan.nombre, plan.detalle, volumen, ahora, plan.dueno, plan.equipo],
    )?;
    pupitre::permisos::compartir_en(t, quien, "plantilla", &id, &json!(plan.compartida))
        .map_err(|_| "No se ha podido compartir la plantilla.")?;
    t.execute(
        "INSERT OR REPLACE INTO mudanza_origen(origen,tipo,de,objeto,creado,cuando) VALUES(?,'plantilla',?,?,1,?)",
        params![origen, plan.linea.de, id, ahora],
    )?;
    Ok(())
}

fn red(c: &mut Contexto<'_>, origen: &str, cosa: &Cosa, mut l: Linea) -> Res<Linea> {
    let x = &cosa.x;
    let Some((categoria, grupo)) = su_grupo(c, origen, &x["grupo"])? else {
        return recursos::mal("Su grupo no se ha podido traer.");
    };
    let (quien, ..) = dueno(c, origen, &x["dueno"], &mut l)?;
    let datos = json!({"nombre":x["nombre"],"categoria":categoria,"grupo":grupo,
        "rango":x["rango"],"dhcp":x["dhcp"] != false});
    let id = despliegues::pasa(redes::crear(&mut como(c, &quien, &datos))?)?;
    apuntar(
        c,
        origen,
        "red",
        &cosa.de,
        &id["id"].as_i64().unwrap_or_default().to_string(),
        true,
    )?;
    Ok(l)
}

/// El despliegue, sin repartir: nadie tiene escritorio hasta que su docente pulse.
fn despliegue(c: &mut Contexto<'_>, origen: &str, cosa: &Cosa, mut l: Linea) -> Res<Linea> {
    let x = &cosa.x;
    let nombre = claves::texto(x, "nombre", "el nombre", 50)?;
    let detalle = claves::opcional(x, "detalle", "la descripción", 200)?;
    let (quien, ..) = dueno(c, origen, &x["dueno"], &mut l)?;
    let mut para = vec![];
    for y in x["para"].as_array().into_iter().flatten().take(200) {
        let valor = match y["con"].as_str() {
            Some(tipo @ ("grupo" | "persona")) => local(c.bd, origen, tipo, &numero(&y["valor"]))?,
            _ => None,
        };
        match valor {
            Some(valor) => para.push(json!({"con":y["con"],"valor":valor})),
            None => l
                .avisos
                .push("Falta alguien a quien iba dirigido: revísalo.".into()),
        }
    }
    let lista = x["escritorios"]
        .as_array()
        .filter(|l| (1..=6).contains(&l.len()));
    let Some(lista) = lista else {
        return recursos::mal("Tiene que llevar entre 1 y 6 escritorios.");
    };
    let mut piezas = vec![];
    for e in lista {
        let Some(plantilla) = local(c.bd, origen, "plantilla", &numero(&e["plantilla"]))? else {
            return recursos::mal("Falta una de sus plantillas.");
        };
        piezas.push(
            json!({"nombre":e["nombre"],"plantilla":plantilla,"ram":e["ram"],
            "cpu":e["cpu"],"red":e.get("red").cloned().unwrap_or_else(|| json!("internet"))}),
        );
    }
    let datos = json!({ "para": para });
    let id = crear::clave();
    {
        let o = como(c, &quien, &datos);
        let para = despliegues::destinatarios(&o, &datos)?;
        let piezas = piezas
            .iter()
            .map(|p| despliegues::pieza(&o, p))
            .collect::<Res<Vec<_>>>()?;
        despliegues::cupo(&o)?;
        let Some((con, valor)) = para.iter().next() else {
            return recursos::mal("No va dirigido a nadie de aquí.");
        };
        let categoria = if con == "grupo" {
            valor.split('/').next().unwrap_or_default().to_owned()
        } else {
            quien.categoria.clone()
        };
        o.bd.execute(
            "INSERT INTO despliegues(id,nombre,detalle,dueno,categoria,visible,restaurable,creado) VALUES(?,?,?,?,?,1,1,?)",
            params![id, nombre, detalle, quien.id, categoria, o.ahora],
        )?;
        for (con, valor) in &para {
            o.bd.execute(
                "INSERT INTO despliegue_para VALUES(?,?,?)",
                [&id, con, valor],
            )?;
        }
        for (n, p) in piezas.iter().enumerate() {
            despliegues::apuntar_pieza(o.bd, &id, p, o.ahora + n as f64 * 1e-6)?;
        }
    }
    apuntar(c, origen, "despliegue", &cosa.de, &id, true)?;
    l.nombre = nombre;
    l.avisos
        .push("Sin repartir: su docente tiene que repartirlo otra vez.".into());
    Ok(l)
}
