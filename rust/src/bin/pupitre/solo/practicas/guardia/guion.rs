//! El guion que prepara el docente: la empresa, lo que se vigila y lo que va pasando. Todo se revisa aquí antes de guardarlo,
//! y los guiones de las averías solo salen por las rutas de quien da clase.
use super::*;

const MAX_SERVICIOS: usize = 8;
const MAX_SUCESOS: usize = 30;
const MAX_CHEQUEOS: usize = 5;
const MAX_GUION: usize = 8000;
pub(super) const MAX_MINUTOS: i64 = 240;
/// Los mismos nombres que en el taller de averías.
const AVERIA: [(&str, &str); 4] = [
    ("puesta", "ver si está puesta"),
    ("romper", "romper"),
    ("arreglar", "arreglar"),
    ("limpiar", "limpiar"),
];

fn entero(v: &Value, que: &str, min: i64, max: i64, defecto: i64) -> Res<i64> {
    let v = if v.is_null() {
        Some(defecto)
    } else {
        v.as_i64()
    };
    match v.filter(|n| (min..=max).contains(n)) {
        Some(n) => Ok(n),
        None => mal(&format!("Revisa {que}: entre {min} y {max}.")),
    }
}

fn guion_sh(v: &Value, que: &str) -> Res<String> {
    let g = v.as_str().unwrap_or_default().replace("\r\n", "\n");
    if g.len() > MAX_GUION || g.contains('\0') {
        return mal(&format!("Revisa {que}: hasta {MAX_GUION} caracteres."));
    }
    Ok(if g.trim().is_empty() {
        String::new()
    } else {
        g
    })
}

/// La forma de una comprobación es la de las prácticas.
fn chequeo(x: &Value, donde: &str) -> Res<Value> {
    let tiempo = entero(
        &x["tiempo"],
        &format!("el tiempo máximo en {donde}"),
        1,
        30,
        8,
    )?;
    let c = json!([{"texto":"x","puntos":1,"tiempo":tiempo,"comprobacion":x["comprobacion"]}]);
    let hecho = revisar(&c).map_err(|f| match f {
        Fallo::Aviso(s, m) => Fallo::Aviso(s, m.replace("el criterio 1", donde)),
        otro => otro,
    })?;
    Ok(json!({"tiempo":tiempo,"comprobacion":hecho[0]["comprobacion"]}))
}

/// Una clave corta. La que llega se respeta si vale y no está repetida.
fn clave(v: &Value, ya: &[Value]) -> String {
    let vale = v.as_str().filter(|i| {
        (1..=12).contains(&i.len())
            && i.bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'-' || b == b'_')
            && !ya.iter().any(|x| x["id"] == **i)
    });
    vale.map_or_else(|| crear::clave()[..8].to_owned(), str::to_owned)
}

fn la_lista<'a>(v: &'a Value, max: usize, que: &str) -> Res<&'a [Value]> {
    match v.as_array() {
        Some(l) if (1..=max).contains(&l.len()) => Ok(l),
        _ => mal(&format!("Pon entre 1 y {max} {que}.")),
    }
}

/// Lo que no se conoce se descarta; lo que está mal se dice.
pub(super) fn leer(d: &Value) -> Res<Value> {
    let titulo = linea(&d["titulo"], "el título", 60, false)?;
    let empresa = linea(&d["empresa"], "el nombre de la empresa", 60, false)?;
    let descripcion = parrafo(&o_vacio(&d["descripcion"]), "la descripción", 600, true)?;
    let montaje = guion_sh(&d["montaje"], "el guion que monta la empresa")?;
    let desmontaje = guion_sh(&d["desmontaje"], "el guion que la quita")?;
    if montaje.is_empty() != desmontaje.is_empty() {
        return mal("Si un guion monta la empresa en el equipo, hace falta otro que la quite.");
    }
    let mut servicios: Vec<Value> = vec![];
    for (n, x) in la_lista(&d["servicios"], MAX_SERVICIOS, "servicios")?
        .iter()
        .enumerate()
    {
        let donde = format!("el servicio {}", n + 1);
        let mut y = chequeo(x, &donde)?;
        y["id"] = json!(clave(&x["id"], &servicios));
        y["nombre"] = json!(linea(
            &x["nombre"],
            &format!("el nombre de {donde}"),
            40,
            false
        )?);
        servicios.push(y);
    }
    let mut sucesos: Vec<Value> = vec![];
    for (n, x) in la_lista(&d["sucesos"], MAX_SUCESOS, "sucesos")?
        .iter()
        .enumerate()
    {
        let donde = format!("el suceso {}", n + 1);
        let averia = match &x["averia"] {
            a if nada(a) => Value::Null,
            a => {
                let mut res = json!({});
                for (k, que) in AVERIA {
                    let g = guion_sh(&a[k], &format!("«{que}» en {donde}"))?;
                    if g.is_empty() {
                        return mal(&format!("Falta «{que}» en {donde}."));
                    }
                    res[k] = json!(g);
                }
                res
            }
        };
        let callada = !averia.is_null() && nada(&x["texto"]);
        let texto = parrafo(
            &o_vacio(&x["texto"]),
            &format!("el mensaje de {donde}"),
            600,
            callada,
        )?;
        let de = match x["de"].as_str().unwrap_or("jefe") {
            d @ ("jefe" | "cliente") => d,
            _ => {
                return mal(&format!(
                    "Di quién escribe en {donde}: el jefe o un cliente."
                ));
            }
        };
        let prioridad = match x["prioridad"].as_str().unwrap_or("media") {
            p @ ("alta" | "media" | "baja") => p,
            _ => return mal(&format!("Revisa la prioridad en {donde}.")),
        };
        let chequeos = x["resuelta"]
            .as_array()
            .map(Vec::as_slice)
            .unwrap_or_default();
        if chequeos.len() > MAX_CHEQUEOS {
            return mal(&format!(
                "Como mucho {MAX_CHEQUEOS} comprobaciones en {donde}."
            ));
        }
        let resuelta = chequeos
            .iter()
            .map(|c| chequeo(c, &donde))
            .collect::<Res<Vec<_>>>()?;
        if !averia.is_null() && resuelta.is_empty() {
            return mal(&format!(
                "Di cómo se sabe que está arreglada la avería de {donde}."
            ));
        }
        let asunto = linea(
            &o_vacio(&x["asunto"]),
            &format!("el asunto de {donde}"),
            80,
            false,
        )?;
        let quien = linea(
            &o_vacio(&x["quien"]),
            &format!("quién firma {donde}"),
            40,
            callada,
        )?;
        sucesos.push(json!({"id":clave(&x["id"], &sucesos),
            "minuto":entero(&x["minuto"], &format!("el minuto de {donde}"), 0, MAX_MINUTOS, 0)?,
            "de":de,"quien":quien,"asunto":asunto,"texto":texto,"prioridad":prioridad,
            "plazo":entero(&x["plazo"], &format!("el plazo de {donde}"), 0, MAX_MINUTOS, 0)?,
            "resuelta":resuelta,"averia":averia}));
    }
    sucesos.sort_by_key(|x| x["minuto"].as_i64());
    Ok(
        json!({"titulo":titulo,"empresa":empresa,"descripcion":descripcion,"montaje":montaje,"desmontaje":desmontaje,
        "servicios":servicios,"sucesos":sucesos}),
    )
}

/// Si hace falta ejecutar algo dentro del escritorio, aparte de mirar.
pub(super) fn con_guiones(f: &Value) -> bool {
    !t(f, "montaje").is_empty() || lista(&f["sucesos"]).iter().any(|s| !s["averia"].is_null())
}

pub(super) fn lista(v: &Value) -> &[Value] {
    v.as_array().map(Vec::as_slice).unwrap_or_default()
}
