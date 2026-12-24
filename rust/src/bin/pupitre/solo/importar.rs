use super::*;
use personas::{cupo, mal};
use pupitre::csvs::{self, llano};
use sesion::consultas::{cuentas, nombres};
use std::collections::{BTreeMap, HashMap, HashSet};
use unicode_normalization::UnicodeNormalization;

type Celdas = BTreeMap<&'static str, String>;
fn celda<'a>(d: &'a Celdas, k: &str) -> &'a str {
    d.get(k).map(String::as_str).unwrap_or_default()
}
fn secundarias(d: &Celdas, grupos: &[String]) -> Result<Vec<String>, String> {
    celda(d, "secundarios")
        .split('|')
        .filter(|x| !x.trim().is_empty())
        .map(|x| editar::grupo(&json!(x), false, grupos))
        .collect()
}
const TIPO: &str = "El tipo de cuenta debe ser alumno, docente o gestor.";
const PROHIBIDO: &str = "No puedes dar ese tipo de cuenta.";

pub(super) fn generar(
    nombre: &str,
    usuarios: &HashSet<String>,
    vistos: &HashSet<String>,
) -> String {
    let plano = nombre
        .nfkd()
        .filter(char::is_ascii)
        .collect::<String>()
        .to_ascii_lowercase();
    let mut base = plano
        .split(|c: char| !c.is_ascii_alphanumeric())
        .filter(|s| !s.is_empty())
        .take(2)
        .collect::<Vec<_>>()
        .join(".");
    base.truncate(26);
    let mut base = base.trim_matches('.');
    if base.len() < 2 {
        base = "alumno"
    }
    let mut u = base.to_owned();
    let mut n = 1;
    while usuarios.contains(&u) {
        n += 1;
        u = format!("{base}{n}")
    }
    let base = u.clone();
    n = 1;
    while vistos.contains(&u) || usuarios.contains(&u) {
        n += 1;
        u = format!("{base}.{n}")
    }
    u
}

struct Revision {
    categorias: Vec<(String, String)>,
    usuarios: HashSet<String>,
    visibles: BTreeMap<String, Value>,
    grupos: HashMap<String, Vec<String>>,
    nuevos: HashMap<(String, String), String>,
    vistos: HashSet<String>,
    suma: HashMap<(String, Option<String>), i64>,
}
impl Revision {
    fn nueva(bd: &Connection, yo: &Persona) -> Result<Self, Error> {
        let categorias = bd
            .prepare("SELECT id,nombre FROM categorias")?
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
            .collect::<rusqlite::Result<_>>()?;
        let usuarios = bd
            .prepare("SELECT usuario FROM personas")?
            .query_map([], |r| r.get(0))?
            .collect::<rusqlite::Result<_>>()?;
        let visibles = cuentas(bd, yo)?
            .as_array()
            .ok_or("Faltan las cuentas.")?
            .iter()
            .map(|p| {
                (
                    p["usuario"].as_str().unwrap_or_default().to_owned(),
                    p.clone(),
                )
            })
            .collect();
        Ok(Self {
            categorias,
            usuarios,
            visibles,
            grupos: HashMap::new(),
            nuevos: HashMap::new(),
            vistos: HashSet::new(),
            suma: HashMap::new(),
        })
    }
    fn alta(
        &mut self,
        bd: &Connection,
        yo: &Persona,
        datos: &Value,
        linea: usize,
        d: &Celdas,
    ) -> Result<Value, Error> {
        let mut f = json!({"linea":linea,"nombre":celda(d,"nombre"),"usuario":celda(d,"usuario").to_lowercase(),"error":"",
        "grupo":celda(d,"grupo"),"categoria":"","rol":"","secundarios":[],"ya":false,"de":""});
        self.validar(bd, yo, datos, d, &mut f)?;
        Ok(f)
    }
    fn validar(
        &mut self,
        bd: &Connection,
        yo: &Persona,
        datos: &Value,
        d: &Celdas,
        f: &mut Value,
    ) -> Result<(), Error> {
        let solicitada = llano(celda(d, "categoria"));
        let cat = if celda(d, "categoria").is_empty() {
            datos["categoria"]
                .as_str()
                .filter(|s| !s.is_empty())
                .unwrap_or(&yo.categoria)
        } else {
            self.categorias
                .iter()
                .find(|(id, n)| *id == solicitada || llano(n) == solicitada)
                .map(|(id, _)| id.as_str())
                .unwrap_or("")
        };
        if !self.categorias.iter().any(|(id, _)| id == cat)
            || (yo.rol != Rol::Admin && cat != yo.categoria)
        {
            f["error"] = json!("Esa categoría no existe.");
            return Ok(());
        }
        if personas::baja(bd, cat)? {
            f["error"] = json!("Esa categoría se está eliminando.");
            return Ok(());
        }
        f["categoria"] = json!(cat);
        let rol = match celda(d, "rol") {
            "" => "alumno",
            s => match csvs::cual(csvs::ROL, s) {
                Some(r) => r,
                None => {
                    f["error"] = json!(TIPO);
                    return Ok(());
                }
            },
        };
        if yo.rol != Rol::Admin && matches!(rol, "gestor" | "admin") {
            f["error"] = json!(PROHIBIDO);
            return Ok(());
        }
        f["rol"] = json!(rol);
        if rol == "admin" {
            f["error"] = json!("Las cuentas de administración se crean una a una.");
            return Ok(());
        }
        if !self.grupos.contains_key(cat) {
            self.grupos.insert(cat.to_owned(), nombres(bd, cat)?);
        }
        let grupos = &self.grupos[cat];
        let nombre = match claves::texto(f, "nombre", "el nombre", 60) {
            Ok(s) => s,
            Err(m) => {
                f["error"] = json!(m);
                return Ok(());
            }
        };
        let g = match editar::grupo(&f["grupo"], true, grupos) {
            Ok(s) => s,
            Err(m) => {
                f["error"] = json!(m);
                return Ok(());
            }
        };
        f["nombre"] = json!(nombre);
        f["grupo"] = json!(g);
        let secundarios = match secundarias(d, grupos) {
            Ok(s) => s,
            Err(m) => {
                f["error"] = json!(m);
                return Ok(());
            }
        };
        let mut normalizar = |g: String| {
            if grupos.contains(&g) {
                g
            } else {
                self.nuevos
                    .entry((cat.to_owned(), llano(&g)))
                    .or_insert(g)
                    .clone()
            }
        };
        let g = normalizar(g);
        f["grupo"] = json!(g);
        f["secundarios"] = json!(secundarios.into_iter().map(normalizar).collect::<Vec<_>>());
        let mut u = celda(d, "usuario").to_lowercase();
        if !u.is_empty() {
            if claves::usuario(f).as_ref() != Ok(&u) {
                f["error"] = json!(
                    "El usuario solo admite letras sin tilde, números, punto, guion y guion bajo (2 a 32)."
                );
                return Ok(());
            }
            if self.vistos.contains(&u) {
                f["error"] = json!("Ese usuario está repetido en el archivo.");
                return Ok(());
            }
            if self.usuarios.contains(&u) {
                let Some(p) = self.visibles.get(&u).filter(|p| p["categoria"] == cat) else {
                    f["error"] =
                        json!("Ese usuario ya es de otra cuenta. Escribe otro o déjalo vacío.");
                    return Ok(());
                };
                f["ya"] = json!(true);
                if llano(p["nombre"].as_str().unwrap_or("")) != llano(&nombre) {
                    f["de"] = p["nombre"].clone()
                }
            }
        } else {
            let plano = llano(&nombre);
            let mut s=bd.prepare("SELECT usuario,nombre FROM personas WHERE grupo=? AND categoria=? ORDER BY nombre=? DESC,id")?;
            let mut filas = s.query(params![g, cat, nombre])?;
            while let Some(r) = filas.next()? {
                if llano(&r.get::<_, String>(1)?) == plano {
                    u = r.get(0)?;
                    f["ya"] = json!(true);
                    break;
                }
            }
            if u.is_empty() {
                u = generar(&nombre, &self.usuarios, &self.vistos)
            }
            f["usuario"] = json!(u);
        }
        self.vistos.insert(u);
        if f["ya"] == false {
            let n = *self
                .suma
                .entry((cat.to_owned(), Some(g.clone())))
                .and_modify(|x| *x += 1)
                .or_insert(1);
            let total = *self
                .suma
                .entry((cat.to_owned(), None))
                .and_modify(|x| *x += 1)
                .or_insert(1);
            if let Some(m) = cupo(bd, cat, &g, n, true)?.or(cupo(bd, cat, "", total, false)?) {
                f["error"] = json!(m)
            }
        }
        Ok(())
    }
    fn cambio(&mut self, c: &Contexto<'_>, d: &Celdas, f: &mut Value) -> Result<Value, Error> {
        let u = celda(d, "usuario").to_lowercase();
        let Some(p) = self.visibles.get(&u) else {
            f["error"] = json!("Esa cuenta no existe.");
            return Ok(Value::Null);
        };
        if f["nombre"] == "" {
            f["nombre"] = p["nombre"].clone()
        }
        if !self.vistos.insert(u) {
            f["error"] = json!("Está repetida en el archivo.");
            return Ok(Value::Null);
        }
        let cat = p["categoria"].as_str().ok_or("Falta la categoría.")?;
        let categoria = llano(celda(d, "categoria"));
        if !celda(d, "categoria").is_empty()
            && !self
                .categorias
                .iter()
                .any(|(id, n)| id == cat && (categoria == cat || categoria == llano(n)))
        {
            f["error"] = json!("La categoría no se cambia con un CSV: edita la cuenta.");
            return Ok(Value::Null);
        }
        if !self.grupos.contains_key(cat) {
            self.grupos.insert(cat.to_owned(), nombres(c.bd, cat)?);
        }
        let grupos = &self.grupos[cat];
        let mut pone = json!({});
        let mut cambios = vec![];
        for k in ["nombre", "grupo", "rol", "activa", "secundarios"] {
            let s = celda(d, k);
            if s.is_empty() {
                continue;
            }
            let v = match valor(k, s, f, p, grupos, d) {
                Ok(v) => v,
                Err(m) => {
                    f["error"] = json!(m);
                    return Ok(Value::Null);
                }
            };
            let antes = if k == "activa" {
                json!(p[k] == 1)
            } else {
                p[k].clone()
            };
            if v != antes {
                cambios.push(json!([k, antes, v]));
                pone[k] = v;
            }
        }
        if cambios.is_empty() {
            return Ok(Value::Null);
        }
        f["cambios"] = json!(cambios);
        if p["mando"] != true {
            f["error"] = json!(if p["id"] == c.persona.id {
                "Es tu propia cuenta."
            } else {
                "No puedes cambiar esta cuenta."
            });
        } else if c.persona.rol != Rol::Admin && pone["rol"] == "gestor" {
            f["error"] = json!(PROHIBIDO)
        }
        Ok(pone)
    }
}

fn valor(
    k: &str,
    s: &str,
    f: &Value,
    p: &Value,
    grupos: &[String],
    d: &Celdas,
) -> Result<Value, String> {
    Ok(match k {
        "nombre" => json!(claves::texto(f, "nombre", "el nombre", 60)?),
        "grupo" => json!(editar::grupo(&json!(s), true, grupos)?),
        "rol" => {
            let r = csvs::cual(csvs::ROL, s).ok_or(TIPO)?;
            if r == "admin" && p["rol"] != "admin" {
                return Err("El tipo administración se da editando la cuenta.".into());
            }
            json!(r)
        }
        "activa" => {
            let texto = llano(s);
            let si = csvs::SI.contains(&texto.as_str());
            if !si && !csvs::NO.contains(&texto.as_str()) {
                return Err("En «activa» escribe sí o no.".into());
            }
            json!(si)
        }
        _ => {
            let mut v = secundarias(d, grupos)?;
            v.sort();
            v.dedup();
            json!(v)
        }
    })
}

pub(super) fn cantidad(bd: &Connection, yo: &Persona, datos: &Value) -> Result<usize, Error> {
    let Ok(filas) = csvs::leer(&datos["texto"], &["nombre"], 200) else {
        return Ok(0);
    };
    let mut revision = Revision::nueva(bd, yo)?;
    let mut n = 0;
    for (linea, d) in filas {
        let f = revision.alta(bd, yo, datos, linea, &d)?;
        if f["error"] == "" && f["ya"] == false {
            n += 1;
        }
    }
    Ok(n)
}

pub(super) fn procesar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let altas = c.camino.len() == 2;
    let texto = &c.datos["texto"];
    let entrada = match csvs::leer(texto, &[if altas { "nombre" } else { "usuario" }], 200) {
        Ok(f) => f,
        Err(csvs::Problema(m, cod)) => return Ok(Cambio::fallo(StatusCode::from_u16(cod)?, &m)),
    };
    let mut revision = Revision::nueva(c.bd, c.persona)?;
    let mut filas = Vec::new();
    let mut pendientes = vec![];
    let mut fallos = vec![];
    let mut ya = 0;
    let con_clave = sesion::permiso(c.bd, c.huella)?.is_some();
    for (linea, d) in entrada {
        let (f, pone) = if altas {
            (
                revision.alta(c.bd, c.persona, c.datos, linea, &d)?,
                Value::Null,
            )
        } else {
            let mut f = json!({"linea":linea,"nombre":celda(&d,"nombre"),"usuario":celda(&d,"usuario").to_lowercase(),"error":"","cambios":[]});
            let pone = revision.cambio(c, &d, &mut f)?;
            (f, pone)
        };
        let mut f = f;
        if con_clave && f["error"] == "" && f["ya"] != true {
            // Con `cambio` solo cuenta si el tipo es nuevo: a quien ya mandaba se le puede cambiar lo demás.
            let rol = if altas { &f["rol"] } else { &pone["rol"] };
            if matches!(rol.as_str(), Some("gestor" | "admin")) {
                f["error"] = json!(personas::SIN_MANDO);
            }
        }
        if f["error"] != "" {
            fallos.push(json!({"linea":linea,"error":f["error"]}))
        } else if f["ya"] == true {
            ya += 1
        } else if altas || !pone.is_null() {
            pendientes.push((filas.len(), pone))
        }
        filas.push(f);
    }
    if c.datos[if altas { "crear" } else { "aplicar" }] != true {
        let ignoradas = match csvs::ignoradas(texto.as_str().unwrap_or_default()) {
            Ok(v) => v,
            Err(e) => return Ok(mal(&e.0)),
        };
        return Ok(Cambio::json(
            StatusCode::OK,
            json!({"filas":filas,"ignoradas":ignoradas}),
            None,
        ));
    }
    let mut creadas = vec![];
    let mut hechos = 0;
    for (i, pone) in pendientes {
        let f = &filas[i];
        let u = f["usuario"].as_str().ok_or("Falta el usuario.")?;
        let lista = if altas {
            &f["secundarios"]
        } else {
            &pone["secundarios"]
        };
        let secundarios = lista.as_array().map(Vec::as_slice).unwrap_or_default();
        let error = |m: &str| json!({"linea":f["linea"],"error":m});
        if secundarios.len() > 30 {
            fallos.push(error("Revisa la lista."));
            continue;
        }
        let (id, g) = if altas {
            let Some(t) = c.temporales.get(hechos) else {
                return Ok(personas::conflicto(
                    "Han cambiado las cuentas. Vuelve a intentarlo.",
                ));
            };
            let cat = f["categoria"].as_str().ok_or("Falta la categoría.")?;
            let g = f["grupo"].as_str().ok_or("Falta el grupo.")?;
            let nombre = f["nombre"].as_str().ok_or("Falta el nombre.")?;
            let rol = serde_json::from_value(f["rol"].clone())?;
            let id =
                personas::insertar(c.bd, u, nombre, Some((g, rol, cat)), &t.guardada, c.ahora)?;
            creadas.push(json!({"nombre":nombre,"grupo":g,"usuario":u,"clave":t.clave}));
            (id, g)
        } else {
            let p = &revision.visibles[u];
            let id = p["id"].as_i64().ok_or("Falta la persona.")?;
            let cat = p["categoria"].as_str().ok_or("Falta la categoría.")?;
            if p["baja"] == 1 {
                fallos.push(error("Esa cuenta se está eliminando."));
                continue;
            }
            let campo = |k: &str| pone.get(k).unwrap_or(&p[k]).as_str().unwrap_or_default();
            let g = campo("grupo");
            if g != p["grupo"]
                && let Some(m) = cupo(c.bd, cat, g, 1, true)?
            {
                fallos.push(error(&m));
                continue;
            }
            let activa = pone["activa"].as_bool().unwrap_or(p["activa"] == 1);
            c.bd.execute(
                "UPDATE personas SET nombre=?,rol=?,grupo=?,activa=? WHERE id=?",
                params![campo("nombre"), campo("rol"), g, activa, id],
            )?;
            if !activa {
                c.bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
            }
            if campo("rol") != "docente" {
                c.bd.execute("DELETE FROM docencia WHERE persona=?", [id])?;
            }
            if lista.is_null() {
                c.bd.execute(
                    "DELETE FROM secundarios WHERE persona=? AND grupo=?",
                    params![id, g],
                )?;
            } else {
                c.bd.execute("DELETE FROM secundarios WHERE persona=?", [id])?;
            }
            (id, g)
        };
        for s in secundarios
            .iter()
            .filter_map(Value::as_str)
            .filter(|s| *s != g)
        {
            c.bd.execute(
                "INSERT OR IGNORE INTO secundarios VALUES(?,?)",
                params![id, s],
            )?;
        }
        hechos += 1;
    }
    let (estado, res, verbo) = if altas {
        (
            StatusCode::CREATED,
            json!({"creadas":creadas,"ya":ya,"fallos":fallos}),
            "Crea",
        )
    } else {
        (
            StatusCode::OK,
            json!({"hechos":hechos,"fallos":fallos}),
            "Actualiza",
        )
    };
    let cuentas = if hechos == 1 { "cuenta" } else { "cuentas" };
    Ok(Cambio::json(
        estado,
        res,
        (hechos > 0).then(|| format!("{verbo} {hechos} {cuentas} con un CSV")),
    ))
}
