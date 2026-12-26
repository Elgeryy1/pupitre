//! Qué se pregunta a un escritorio y cómo se juzga lo que contesta. Dentro solo se recogen hechos; se comparan aquí, para no llevar
//! hasta allí lo que se espera encontrar. Quien usa el escritorio es administrador en él: puede contestar lo que quiera.
use super::*;
use fancy_regex::Regex;
use guiones::{BASE, DENTRO, ORDEN};
use invitado::{Falla, Invitado};
use std::{sync::OnceLock, time::Instant};

const MAX_CRITERIOS: usize = 30;
const MAX_TIEMPO: i64 = 60; // segundos: por criterio y entre todos
const MAX_TOTAL: i64 = 300;
const LEIDO: usize = 256 << 10; // lo que se lee, y lo que se guarda como prueba
const ENSENADO: usize = 1500;
const LINEAS: usize = 30;

/// Lo que rellena quien crea la práctica: de aquí salen el formulario y la validación.
pub(super) fn tipos() -> &'static Value {
    static TIPOS: OnceLock<Value> = OnceLock::new();
    TIPOS.get_or_init(|| serde_json::from_str(include_str!("tipos.json")).unwrap_or_default())
}
fn campos(tipo: &str) -> Option<&'static Vec<Value>> {
    let t = tipos().as_array()?.iter().find(|t| t["tipo"] == tipo)?;
    t["campos"].as_array()
}

fn casa(patron: &str, t: &str) -> bool {
    Regex::new(&format!(r"\A(?:{patron})\z")).is_ok_and(|r| r.is_match(t).unwrap_or(false))
}

// Textos, con los espacios y los invisibles de Python
fn espacio(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}
fn imprimible(c: char) -> bool {
    ajustes_correo::imprimible(c)
}
pub(super) fn llano(t: &str) -> String {
    let l = t.split(espacio).filter(|x| !x.is_empty());
    l.collect::<Vec<_>>().join(" ")
}
/// Una línea. Lo que no llega cuenta como si faltara.
pub(super) fn linea(v: &Value, campo: &str, max: usize, vacio: bool) -> Res<String> {
    let Some(t) = v.as_str().map(llano) else {
        return mal(&format!("Falta {campo}."));
    };
    if t.is_empty() && !vacio || t.chars().count() > max || !t.chars().all(imprimible) {
        return mal(&format!("Revisa {campo}: entre 1 y {max} caracteres."));
    }
    Ok(t)
}
/// Varias líneas.
pub(super) fn parrafo(v: &Value, campo: &str, max: usize, vacio: bool) -> Res<String> {
    let Some(t) = v.as_str() else {
        return mal(&format!("Falta {campo}."));
    };
    let t = t.replace("\r\n", "\n").replace('\r', "\n");
    let t = t.trim_matches(espacio);
    if t.is_empty() && !vacio || t.chars().count() > max {
        return mal(&format!("Revisa {campo}: entre 1 y {max} caracteres."));
    }
    if !t.chars().all(|c| imprimible(c) || "\n\t".contains(c)) {
        return mal(&format!("Hay caracteres no válidos en {campo}."));
    }
    Ok(t.to_owned())
}
/// Lo que Python da por vacío.
pub(super) fn nada(v: &Value) -> bool {
    match v {
        Value::Null => true,
        Value::Bool(b) => !b,
        Value::Number(n) => n.as_f64() == Some(0.),
        Value::String(s) => s.is_empty(),
        Value::Array(l) => l.is_empty(),
        Value::Object(o) => o.is_empty(),
    }
}
/// `v or ""`
pub(super) fn o_vacio(v: &Value) -> Value {
    if nada(v) { json!("") } else { v.clone() }
}

fn campo(f: &Value, d: &Value, donde: &str) -> Res<Value> {
    let clase = f["clase"].as_str().unwrap_or_default();
    let v = d.get(f["nombre"].as_str().unwrap_or_default());
    let v = v.unwrap_or(&f["defecto"]);
    let que = format!(
        "«{}» en {donde}",
        f["etiqueta"].as_str().unwrap_or_default()
    );
    let revisa = || mal(&format!("Revisa {que}."));
    if clase == "si" {
        return Ok(json!(*v == true));
    }
    if clase == "opcion" {
        let l = f["opciones"]
            .as_array()
            .ok_or_else(|| Error::from("Faltan las opciones."))?;
        let v = if nada(v) { &l[0][0] } else { v };
        return if l.iter().any(|o| o[0] == *v) {
            Ok(v.clone())
        } else {
            revisa()
        };
    }
    if v.is_null() || v == "" {
        if f["vacio"] != true {
            return mal(&format!("Falta {que}."));
        }
        return Ok(if clase == "entero" {
            Value::Null
        } else {
            json!("")
        });
    }
    if clase == "entero" {
        let (a, b) = (f["minimo"].as_i64(), f["maximo"].as_i64());
        return match v.as_i64() {
            Some(n) if a <= Some(n) && Some(n) <= b => Ok(json!(n)),
            _ => mal(&format!(
                "Revisa {que}: entre {} y {}.",
                f["minimo"], f["maximo"]
            )),
        };
    }
    if clase == "orden" {
        let max = f["maximo"].as_u64().unwrap_or(0) as usize;
        return Ok(json!(parrafo(v, &que, max, false)?));
    }
    let v = linea(v, &que, 300, false)?;
    let patron = f["patron"].as_str().or(match clase {
        "ruta" => Some(r"(/|~/|[A-Za-z]:[\\/])[^\x00-\x1f\x7f]{0,299}"),
        "nombre" => Some(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,62}\$?"),
        _ => None,
    });
    if patron.is_some_and(|p| !casa(p, &v)) {
        if clase == "ruta" {
            return mal(&format!(
                "Revisa {que}. Escribe la ruta completa: desde / o ~/ y, en Windows, desde C:\\ o ~/."
            ));
        }
        return revisa();
    }
    Ok(json!(v))
}

/// Criterios tal como se guardan. Lo que no se conoce se descarta; lo que está mal se dice.
pub(in crate::solo) fn revisar(lista: &Value) -> Res<Vec<Value>> {
    let Some(l) = lista.as_array().filter(|l| l.len() <= MAX_CRITERIOS) else {
        return mal(&format!("El máximo es {MAX_CRITERIOS} criterios."));
    };
    let mut res: Vec<Value> = vec![];
    for (n, x) in l.iter().enumerate() {
        let donde = format!("el criterio {}", n + 1);
        let c = &x["comprobacion"];
        let tipo = c["tipo"].as_str().unwrap_or_default();
        let Some(suyos) = campos(tipo) else {
            return mal(&format!("Elige qué se comprueba en {donde}."));
        };
        if !x["puntos"].as_f64().is_some_and(|p| p > 0. && p <= 100.) {
            return mal(&format!(
                "Revisa los puntos en {donde}: más de 0 y hasta 100."
            ));
        }
        let tiempo = x.get("tiempo").map_or(Some(10), Value::as_i64);
        let Some(tiempo) = tiempo.filter(|t| (1..=MAX_TIEMPO).contains(t)) else {
            return mal(&format!(
                "Revisa el tiempo máximo en {donde}: entre 1 y {MAX_TIEMPO} segundos."
            ));
        };
        let id = x["id"].as_str().filter(|i| {
            i.len() == 8
                && i.bytes()
                    .all(|b| b.is_ascii_digit() || b.is_ascii_lowercase())
                && !res.iter().any(|y| y["id"] == **i)
        });
        let id = id.map_or_else(|| crear::clave()[..8].to_owned(), str::to_owned);
        let puntos = redondo(&x["puntos"]);
        let mut hecho = json!({"id":id,"texto":linea(&x["texto"], &format!("el texto en {donde}"), 200, false)?,
            "puntos":if nada(&puntos) {json!(0.01)} else {puntos},"oculto":x["oculto"]==true,
            "pista":linea(&o_vacio(&x["pista"]), &format!("la pista en {donde}"), 300, true)?,"tiempo":tiempo});
        let mut dentro = json!({"tipo":tipo});
        for f in suyos {
            dentro[f["nombre"].as_str().unwrap_or_default()] = campo(f, c, &donde)?;
        }
        if tipo == "permisos" && ["modo", "dueno", "grupo"].iter().all(|k| nada(&dentro[*k])) {
            return mal(&format!(
                "Di qué permisos, dueño o grupo tiene que haber en {donde}."
            ));
        }
        hecho["comprobacion"] = dentro;
        res.push(hecho);
    }
    if res.iter().filter_map(|x| x["tiempo"].as_i64()).sum::<i64>() > MAX_TOTAL {
        return mal(&format!(
            "Entre todos los criterios no se puede pasar de {} minutos de tiempo máximo.",
            MAX_TOTAL / 60
        ));
    }
    Ok(res)
}

// Hablar con el escritorio
/// No se ha podido comprobar.
enum No {
    /// Lleva lo que haya llegado a escribir.
    Tarda(Vec<u8>),
    Falla(Falla),
}
impl From<Falla> for No {
    fn from(f: Falla) -> Self {
        Self::Falla(f)
    }
}

/// El código y la salida de una comprobación. Lo que se pase de tiempo se mata dentro, y aquí tampoco se espera más.
fn preguntar(inv: &mut Invitado<'_>, x: &Value) -> Result<(i64, Vec<u8>), No> {
    let (c, tope) = (&x["comprobacion"], (LEIDO + 1).to_string());
    let tiempo = x["tiempo"].as_i64().unwrap_or(10);
    let t = |k: &str| match &c[k] {
        Value::String(s) => s.clone(),
        Value::Null => String::new(),
        v => v.to_string(),
    };
    let tipo = c["tipo"].as_str().unwrap_or_default();
    let mut args = match tipo {
        "archivo" => {
            let mira = if nada(&c["contiene"]) { "" } else { "1" };
            vec![t("ruta"), mira.into(), tope]
        }
        "puerto" => vec![t("puerto"), t("protocolo").chars().take(1).collect()],
        "web" => vec![
            t("puerto"),
            t("camino"),
            t("sitio"),
            tiempo.to_string(),
            tope,
        ],
        "permisos" => vec![t("ruta")],
        "orden" => vec![t("orden"), t("como"), tiempo.to_string(), tope],
        otro => vec![t(otro)],
    };
    if !inv.windows() {
        let guion = guiones::linux(tipo).ok_or_else(|| Falla::Interno("Tipo raro.".into()))?;
        // Una orden libre ya trae dentro su límite: este es por si se escapa.
        let fuera = tiempo + if tipo == "orden" { 4 } else { 0 };
        let guion = [BASE, guion].concat();
        return match inv.sh_con_tope(&guion, &args, fuera, tiempo)? {
            Ok(r) => Ok(r),
            Err(b) => Err(No::Tarda(b)),
        };
    }
    let espera = tiempo as f64 + 8.; // PowerShell tarda en abrirse
    if tipo == "orden" {
        if c["como"] == "persona" {
            return Err(Falla::Problema(
                "En Windows, las órdenes de una práctica solo se ejecutan como administración."
                    .into(),
            )
            .into());
        }
        let dentro = invitado::codificado(&DENTRO.replacen("%s", &args[0], 1));
        let args = [dentro, args[2].clone(), args[3].clone()];
        let r = inv.powershell(ORDEN, &args, espera + 4.)?;
        return if r.0 == 124 {
            Err(No::Tarda(r.1))
        } else {
            Ok(r)
        };
    }
    let Some(guion) = guiones::windows(tipo) else {
        return Err(
            Falla::Problema("Los permisos de este tipo solo existen en Linux.".into()).into(),
        );
    };
    match tipo {
        "usuario" => args = vec![t("usuario"), t("grupo")],
        "web" => args[1] = args[1].replace('"', "%22"),
        _ => {}
    }
    Ok(inv.powershell(guion, &args, espera)?)
}

/// Prueba para personas: sin secuencias de terminal ni caracteres invisibles, y corta. Dice siempre si falta algo.
fn ensenar(b: &[u8]) -> String {
    static TERMINAL: OnceLock<Option<Regex>> = OnceLock::new();
    let t = String::from_utf8_lossy(&b[..b.len().min(12000)]);
    let r = TERMINAL.get_or_init(|| Regex::new(r"\x1b\[[0-9;?]{0,20}[A-Za-z]").ok());
    let t = match r {
        Some(r) => r.replace_all(&t, "").into_owned(),
        None => String::new(),
    };
    let t = t.replace("\r\n", "\n");
    let t = t.trim_end_matches(espacio).chars();
    let t = t
        .map(|c| {
            if imprimible(c) || "\n\t".contains(c) {
                c
            } else {
                '·'
            }
        })
        .collect::<String>();
    let l = t.split('\n').take(LINEAS).collect::<Vec<_>>().join("\n");
    let mut corto = l.chars().take(ENSENADO).collect::<String>();
    if corto.len() < t.len() || b.len() > 12000 {
        corto += "\n… (recortado)";
    }
    corto
}

/// Si pasa (nada si no se ha podido comprobar), la frase y la prueba. La frase es nuestra; la prueba, del escritorio.
type Juicio = (Option<bool>, String, Vec<u8>);

fn contiene(b: &[u8], busca: &str, que: &str) -> Juicio {
    if llano(&String::from_utf8_lossy(b)).contains(busca) {
        // La primera línea donde aparece lo buscado, si cabe en una.
        let l = b
            .split(|c| *c == b'\n')
            .find(|l| llano(&String::from_utf8_lossy(l)).contains(busca));
        let prueba = l.map_or(b, |l| &l[..l.len().min(2000)]);
        return (
            Some(true),
            format!("{que} contiene el texto."),
            prueba.into(),
        );
    }
    if b.len() > LEIDO {
        let kb = LEIDO / 1024;
        return (
            None,
            format!(
                "{que} es muy grande: el texto no está en los primeros {kb} KB y el resto no se ha mirado."
            ),
            b.into(),
        );
    }
    (
        Some(false),
        format!("{que} no contiene el texto."),
        b.into(),
    )
}

/// Todo lo que lee es texto que ha escrito el escritorio.
fn juzgar(x: &Value, codigo: i64, b: Vec<u8>) -> Juicio {
    let c = &x["comprobacion"];
    let dato = |k: &str| c[k].as_str().unwrap_or_default();
    let tipo = dato("tipo");
    if codigo == 127 && tipo != "orden" {
        let m = "A este sistema le falta el programa con el que se comprueba.";
        return (None, m.into(), b);
    }
    let t = String::from_utf8_lossy(&b).into_owned();
    let recorta = |s: &str| s.trim_matches(espacio).to_owned();
    let (pasa, dice): (Option<bool>, &str) = match tipo {
        "archivo" => match codigo {
            3 => return (Some(false), "No existe.".into(), vec![]),
            4 => {
                let m = "Es una carpeta, no un archivo.";
                return (Some(false), m.into(), vec![]);
            }
            5 => return (None, "No se puede leer.".into(), vec![]),
            0 if !dato("contiene").is_empty() => {
                return contiene(&b, dato("contiene"), "El archivo");
            }
            0 => (Some(true), "Existe."),
            _ => (None, "No se ha podido leer."),
        },
        "paquete" if codigo == 0 && t.contains(" ok installed") => (Some(true), "Está instalado."),
        "paquete" => (Some(false), "No está instalado."),
        "servicio" => {
            let mut l = t.split('\n').map(recorta);
            let marcha = l.next().is_some_and(|x| x == "active");
            let solo = l.next().unwrap_or_default();
            let solo = ["enabled", "alias", "generated"].contains(&&*solo);
            match (marcha, c["arranque"] == true) {
                (false, _) => (Some(false), "No está en marcha."),
                (_, false) => (Some(true), "Está en marcha."),
                (_, true) if solo => (Some(true), "Está en marcha y se inicia solo."),
                _ => (
                    Some(false),
                    "Está en marcha, pero no se inicia solo con el equipo.",
                ),
            }
        }
        "puerto" if codigo != 0 => (None, "No se han podido mirar los puertos."),
        "puerto" if recorta(&t).is_empty() => (Some(false), "Nadie escucha en ese puerto."),
        "puerto" => (Some(true), "Hay algo escuchando."),
        "web" => {
            let Some(cod) = respuesta_web(&t) else {
                return (Some(false), "No responde ninguna página.".into(), b);
            };
            if !cod.starts_with('2') {
                return (Some(false), format!("Responde con el código {cod}."), b);
            }
            let corte = b.windows(4).position(|x| x == b"\r\n\r\n");
            let cuerpo = corte.map_or(&[][..], |n| &b[n + 4..]);
            if dato("contiene").is_empty() {
                return (Some(true), "La página responde.".into(), cuerpo.into());
            }
            return contiene(cuerpo, dato("contiene"), "La página");
        }
        "usuario" | "grupo" if codigo != 0 => {
            return (Some(false), "No existe.".into(), vec![]);
        }
        "usuario" => {
            let l = recorta(&t);
            let grupos = l.rsplit('\n').next().unwrap_or_default();
            match dato("grupo") {
                "" => (Some(true), "Existe."),
                g if grupos.split(espacio).any(|x| x == g) => {
                    (Some(true), "Existe y pertenece al grupo.")
                }
                _ => (Some(false), "Existe, pero no pertenece al grupo."),
            }
        }
        "grupo" => (Some(true), "Existe."),
        "permisos" => {
            if codigo == 3 {
                return (Some(false), "No existe.".into(), vec![]);
            }
            let junto = llano(&t);
            let l = junto.split(' ').collect::<Vec<_>>();
            let octal = |s: &str| {
                let cifras =
                    (1..=4).contains(&s.len()) && s.bytes().all(|b| (b'0'..=b'7').contains(&b));
                cifras.then(|| i64::from_str_radix(s, 8).ok())?
            };
            let (0, [modo, dueno, grupo]) = (codigo, l.as_slice()) else {
                return (None, "No se han podido leer los permisos.".into(), b);
            };
            let Some(modo) = octal(modo) else {
                return (None, "No se han podido leer los permisos.".into(), b);
            };
            let mut mal = vec![];
            if !dato("modo").is_empty() && octal(dato("modo")) != Some(modo) {
                mal.push("los permisos");
            }
            if !["", *dueno].contains(&dato("dueno")) {
                mal.push("el dueño");
            }
            if !["", *grupo].contains(&dato("grupo")) {
                mal.push("el grupo");
            }
            if !mal.is_empty() {
                let m = format!("No coinciden: {}.", mal.join(", "));
                return (Some(false), m, b);
            }
            (Some(true), "Coincide.")
        }
        _ => {
            if codigo == 126 && b.is_empty() && dato("como") == "persona" {
                (
                    None,
                    "No se ha encontrado la cuenta de quien usa el escritorio.",
                )
            } else if let Some(n) = c["codigo"].as_i64().filter(|n| *n != codigo) {
                let m = format!("Ha salido con el código {codigo} y se esperaba {n}.");
                return (Some(false), m, b);
            } else if dato("salida").is_empty() {
                return (Some(true), format!("Ha salido con el código {codigo}."), b);
            } else if dato("compara") != "igual" {
                return contiene(&b, dato("salida"), "La salida");
            } else if llano(&t) == llano(dato("salida")) && b.len() <= LEIDO {
                (Some(true), "La salida es la esperada.")
            } else {
                (Some(false), "La salida no es la esperada.")
            }
        }
    };
    (pasa, dice.into(), b)
}
/// El código de estado, si empieza como una respuesta de HTTP.
fn respuesta_web(t: &str) -> Option<&str> {
    let t = t.strip_prefix("HTTP/")?;
    let (version, resto) = t.split_once(' ')?;
    let bien = |s: &str, punto| s.bytes().all(|b| b.is_ascii_digit() || punto && b == b'.');
    let cod = resto.get(..3).filter(|c| bien(c, false))?;
    ((1..=4).contains(&version.len()) && bien(version, true)).then_some(cod)
}

/// Corrige un escritorio: `[{id, pasa, dice, salida, ms}]`. Un criterio que falla no para a los demás. Bloquea: va en un hilo.
pub(in crate::solo) fn ejecutar<'a>(
    abrir: impl Fn() -> Result<Invitado<'a>, Falla>,
    criterios: &[Value],
) -> Vec<Value> {
    let total = criterios
        .iter()
        .filter_map(|x| x["tiempo"].as_i64())
        .sum::<i64>();
    let fin = Instant::now() + invitado::plazo(total as f64 + 30.);
    let (mut mudo, mut inv) = (0, None);
    let mut res = vec![];
    for x in criterios {
        let t = Instant::now();
        let mut intento = || -> Result<Juicio, No> {
            // No se insiste con una máquina que no contesta: hay una clase esperando.
            if mudo >= 2 || t > fin {
                return Err(Falla::Mudo("El escritorio ha dejado de responder.").into());
            }
            let i = match &mut inv {
                Some(i) => i,
                vacio => vacio.insert(abrir()?),
            };
            let (codigo, b) = preguntar(i, x)?;
            Ok(juzgar(x, codigo, b))
        };
        let (pasa, dice, b) = match intento() {
            Ok(j) => {
                mudo = 0;
                j
            }
            Err(No::Tarda(b)) => {
                let m = format!("Ha tardado más de {} segundos y se ha parado.", x["tiempo"]);
                (None, m, b)
            }
            Err(No::Falla(f)) => {
                // El agente puede contestar cualquier cosa.
                let m = match f {
                    Falla::Mudo(m) => m.to_owned(),
                    Falla::Problema(m) => m,
                    Falla::Cancelado | Falla::Interno(_) => {
                        mudo -= 1;
                        "El escritorio ha contestado algo que no se entiende.".into()
                    }
                };
                mudo += 1;
                (None, m, vec![])
            }
        };
        res.push(json!({"id":x["id"],"pasa":pasa,"dice":dice,"salida":ensenar(&b),"ms":(t.elapsed().as_secs_f64()*1000.).round_ties_even() as i64}));
    }
    res
}

// Puntos
/// `round(x, 2)`: un entero sigue siéndolo.
pub(super) fn redondo(v: &Value) -> Value {
    match v.as_f64().filter(|_| v.is_f64()) {
        Some(f) => json!(format!("{f:.2}").parse::<f64>().unwrap_or(f)),
        None => v.clone(),
    }
}
pub(super) fn suma<'a>(l: impl Iterator<Item = &'a Value>) -> Value {
    let (mut entero, mut n, mut f) = (true, 0, 0.);
    for x in l {
        entero &= x.is_i64();
        n += x.as_i64().unwrap_or(0);
        f += x.as_f64().unwrap_or(0.);
    }
    if entero { json!(n) } else { redondo(&json!(f)) }
}
/// La nota es solo una propuesta. Lo que no se ha podido comprobar no suma, pero se cuenta aparte: no es un cero.
pub(in crate::solo) fn puntuar(criterios: &[Value], resultados: &[Value]) -> Value {
    let pasa = |x: &Value| por(resultados, x);
    let maximo = suma(criterios.iter().map(|x| &x["puntos"]));
    let puntos = suma(
        criterios
            .iter()
            .filter(|x| *pasa(x) == true)
            .map(|x| &x["puntos"]),
    );
    let (p, m) = (puntos.as_f64().unwrap_or(0.), maximo.as_f64().unwrap_or(0.));
    let propuesta = if m == 0. {
        json!(0)
    } else {
        redondo(&json!(10. * p / m))
    };
    json!({"puntos":puntos,"maximo":maximo,"propuesta":propuesta,"dudas":criterios.iter().filter(|x| pasa(x).is_null()).count()})
}
/// Lo que dio un criterio.
pub(super) fn por<'a>(resultados: &'a [Value], x: &Value) -> &'a Value {
    let r = resultados.iter().rev().find(|r| r["id"] == x["id"]);
    r.map_or(&Value::Null, |r| &r["pasa"])
}

// JSON como el de Python
/// Lo que va antes que lo demás, para que un archivo exportado se lea en el mismo orden que con Python.
const ORDEN_CLAVES: &[&str] = &[
    "formato",
    "version",
    "id",
    "tipo",
    "titulo",
    "enunciado",
    "plantilla",
    "criterios",
    "texto",
    "puntos",
    "oculto",
    "pista",
    "tiempo",
    "comprobacion",
    "pasa",
    "dice",
    "puerto",
    "protocolo",
    "camino",
    "sitio",
    "ruta",
    "contiene",
    "modo",
    "dueno",
    "usuario",
    "grupo",
    "orden",
    "como",
    "codigo",
    "salida",
    "compara",
    "ms",
];
#[derive(Clone, Copy, PartialEq)]
pub(super) enum Modo {
    /// `json.dumps(v)`
    Guardar,
    /// `json.dumps(v, sort_keys=True)`
    Firmar,
    /// `json.dumps(v, ensure_ascii=False, indent=2)`
    Leer,
}
pub(super) fn volcar(v: &Value, modo: Modo) -> String {
    let mut s = String::new();
    escribir(v, modo, 0, &mut s);
    s
}
fn escribir(v: &Value, modo: Modo, hondo: usize, s: &mut String) {
    let salto = |s: &mut String, n: usize| {
        if modo == Modo::Leer {
            s.push('\n');
            s.push_str(&"  ".repeat(n));
        }
    };
    let coma = |s: &mut String, n: usize| {
        if n > 0 {
            s.push_str(if modo == Modo::Leer { "," } else { ", " });
        }
        salto(s, hondo + 1);
    };
    match v {
        Value::Array(l) if !l.is_empty() => {
            s.push('[');
            for (n, x) in l.iter().enumerate() {
                coma(s, n);
                escribir(x, modo, hondo + 1, s);
            }
            salto(s, hondo);
            s.push(']');
        }
        Value::Object(o) if !o.is_empty() => {
            let mut claves = o.iter().collect::<Vec<_>>();
            claves.sort_by_key(|x| x.0);
            if modo != Modo::Firmar {
                claves.sort_by_key(|x| {
                    let n = ORDEN_CLAVES.iter().position(|k| k == x.0);
                    n.unwrap_or(ORDEN_CLAVES.len())
                });
            }
            s.push('{');
            for (n, (k, x)) in claves.into_iter().enumerate() {
                coma(s, n);
                cadena(k, modo, s);
                s.push_str(": ");
                escribir(x, modo, hondo + 1, s);
            }
            salto(s, hondo);
            s.push('}');
        }
        Value::String(t) => cadena(t, modo, s),
        otro => s.push_str(&otro.to_string()),
    }
}
fn cadena(t: &str, modo: Modo, s: &mut String) {
    let texto = Value::from(t).to_string();
    if modo == Modo::Leer {
        return s.push_str(&texto);
    }
    for c in texto.chars() {
        if (' '..='~').contains(&c) {
            s.push(c);
        } else {
            for n in c.encode_utf16(&mut [0; 2]) {
                s.push_str(&format!("\\u{n:04x}"));
            }
        }
    }
}
/// Iguales aunque uno diga 5 y el otro 5.0.
pub(super) fn mismo(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => x.as_f64() == y.as_f64(),
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(a, b)| mismo(a, b))
        }
        (Value::Object(x), Value::Object(y)) => {
            x.len() == y.len() && x.iter().all(|(k, a)| y.get(k).is_some_and(|b| mismo(a, b)))
        }
        _ => a == b,
    }
}
