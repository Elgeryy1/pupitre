//! Las quince herramientas. Sus nombres, textos y argumentos están en `herramientas.json`.
use crate::{
    Fallo, LEYENDA,
    portal::{Dato, Portal},
};
use base64ct::{Base64, Encoding};
use chrono::{Local, NaiveDateTime, TimeZone};
use reqwest::Method;
use ring::rand::{SecureRandom, SystemRandom};
use serde_json::{Map, Value, json};
use std::{
    collections::HashSet,
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};
use unicode_normalization::{UnicodeNormalization, char::is_combining_mark};

type Args = Map<String, Value>;

fn lista(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
fn txt(v: &Value) -> &str {
    v.as_str().unwrap_or_default()
}
/// Un dato del portal dentro de una frase: el texto sin comillas y lo demás como está escrito.
fn suelto(p: &Portal, v: &Value) -> String {
    match v {
        Value::String(t) => p.limpio(t, 120),
        v => p.limpio(&v.to_string(), 120),
    }
}
fn cierto(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64() != Some(0.0),
        Value::String(t) => !t.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

fn limpia(p: &Portal, x: &Value, largo: usize) -> Value {
    match x {
        Value::Object(o) => o
            .iter()
            .map(|(k, v)| (k.clone(), limpia(p, v, largo)))
            .collect::<Map<_, _>>()
            .into(),
        Value::Array(a) => a
            .iter()
            .map(|v| limpia(p, v, largo))
            .collect::<Vec<_>>()
            .into(),
        Value::String(t) => p.limpio(t, largo).into(),
        v => v.clone(),
    }
}

/// Datos de fuera, entre marcas que cambian cada vez: quien escribe dentro no puede fingir que ya se han cerrado.
fn ajeno(p: &Portal, x: &Value, largo: usize) -> Result<String, Fallo> {
    let mut azar = [0u8; 6];
    SystemRandom::new()
        .fill(&mut azar)
        .map_err(|_| "No se puede generar la marca de los datos.")?;
    let marca: String = azar.iter().map(|b| format!("{b:02x}")).collect();
    let dentro = match x {
        Value::String(t) => p.limpio(t, largo),
        v => limpia(p, v, largo).to_string(),
    };
    Ok(format!(
        "{LEYENDA}\n<datos-ajenos-{marca}>\n{dentro}\n</datos-ajenos-{marca}>"
    ))
}

fn uno<'a>(i: &'a str, que: &str) -> Result<&'a str, Fallo> {
    let n = i.chars().count();
    if (1..=40).contains(&n)
        && i.chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
    {
        return Ok(i);
    }
    Err(format!(
        "Ese identificador de {que} no es válido. Sale en «ver_portal» o en «ver_escritorios»."
    )
    .into())
}

fn estado_llano(v: &Value) -> Value {
    match txt(v) {
        "creando" => "preparándose",
        "apagado" => "parado",
        "arrancando" => "arrancando",
        "listo" => "en marcha",
        "apagando" => "parando",
        "restaurando" => "restaurándose",
        "guardando" => "guardando plantilla",
        "copiando" => "copiando su disco",
        "error" => "con un error",
        _ => return v.clone(),
    }
    .into()
}

fn cuando(t: &Value) -> Value {
    t.as_f64()
        .filter(|t| *t != 0.0)
        .and_then(|t| Local.timestamp_opt(t.floor() as i64, 0).single())
        .map(|d| d.format("%Y-%m-%d %H:%M").to_string())
        .into()
}

fn ficha(e: &Value) -> Value {
    let mut f = json!({"id": e["id"], "nombre": e["nombre"], "de": e["dueno_nombre"], "grupo": e["grupo"], "estado": estado_llano(&e["estado"]),
        "plantilla": e["plantilla_nombre"], "abierto_por_ultima_vez": cuando(&e["visto"])});
    if cierto(&e["aviso"]) {
        f["aviso"] = e["aviso"].clone();
    }
    f
}

fn su_grupo(x: &Value) -> String {
    format!(
        "{}/{}",
        suelto_llano(&x["categoria"]),
        suelto_llano(&x["grupo"])
    )
}
fn suelto_llano(v: &Value) -> String {
    v.as_str().map_or_else(|| v.to_string(), str::to_string)
}

/// El alumnado activo, por «categoría/grupo» y en el orden en que llega.
fn grupos(d: &Value) -> Vec<(String, Vec<&Value>)> {
    let mut g: Vec<(String, Vec<&Value>)> = Vec::new();
    for p in lista(&d["personas"]) {
        if p["rol"] == "alumno" && cierto(&p["grupo"]) && cierto(&p["activa"]) {
            let k = su_grupo(p);
            match g.iter_mut().find(|x| x.0 == k) {
                Some(x) => x.1.push(p),
                None => g.push((k, vec![p])),
            }
        }
    }
    g
}

/// Vale el identificador («categoría/grupo») o, si no hay dos iguales, solo el nombre.
fn el_grupo<'a>(d: &'a Value, grupo: &str) -> Result<(String, Vec<&'a Value>), Fallo> {
    let mut g = grupos(d);
    let nombre = |k: &str| k.split_once('/').map_or("", |x| x.1).to_string();
    let plegado = |t: &str| caseless::default_case_fold_str(t);
    let mut l: Vec<usize> = (0..g.len())
        .filter(|&i| grupo == g[i].0 || grupo == nombre(&g[i].0))
        .collect();
    if l.is_empty() {
        let buscado = plegado(grupo.trim());
        l = (0..g.len())
            .filter(|&i| plegado(&nombre(&g[i].0)) == buscado)
            .collect();
    }
    match l[..] {
        [i] => Ok(g.swap_remove(i)),
        [] => Err(
            "No hay ningún grupo con ese nombre a tu alcance. Mira los que hay en «ver_portal»."
                .into(),
        ),
        _ => {
            Err("Hay más de un grupo con ese nombre: usa su identificador de «ver_portal».".into())
        }
    }
}

/// Lo que contesta el portal al dejar una petición. El resumen lo ha calculado él, con nombres que ponen otras personas.
fn peticion(p: &Portal, x: &Value) -> Result<String, Fallo> {
    let a = lista(&x["afecta"]);
    let que = json!({"que": x["titulo"], "que_pasa": x["consecuencia"], "afecta_a": a[..a.len().min(60)], "cuantos": a.len()});
    Ok(format!(
        "Petición {} creada. Todavía NO se ha hecho nada: falta que la persona la apruebe en {} (le sale arriba, en cualquier sección, durante 15 minutos). Dile qué has pedido y espera con «ver_peticion».\n{}",
        suelto(p, &x["id"]),
        p.url,
        ajeno(p, &que, 700)?
    ))
}

fn texto(t: impl Into<String>) -> Vec<Value> {
    vec![json!({"type": "text", "text": t.into()})]
}

fn ver_portal(p: &Portal) -> Result<String, Fallo> {
    let (yo, d) = (p.get("asistente")?, p.estado()?);
    let puede = match yo["clave"]["permiso"].as_str().unwrap_or("todo") {
        "lectura" => "solo mirar",
        "asistente" => "mirar y manejar; lo delicado lo aprueba la persona en el portal",
        "todo" => "todo lo que puede la persona, sin limitar",
        _ => return Err(
            "Esta clave tiene un permiso que este programa no conoce: descarga la versión nueva."
                .into(),
        ),
    };
    let escritorios = lista(&d["escritorios"]);
    let grupos: Vec<Value> = grupos(&d)
        .into_iter()
        .map(|(k, l)| {
            let vivos = escritorios
                .iter()
                .filter(|e| e["estado"] == "listo" && su_grupo(e) == k)
                .count();
            json!({"id": k, "alumnado": l.len(), "escritorios_en_marcha": vivos})
        })
        .collect();
    let libre = (d["recursos"]["ram_max"].as_f64().unwrap_or_default()
        - d["recursos"]["ram_uso"].as_f64().unwrap_or_default())
        / 1024.0;
    // Un decimal, redondeando como Python.
    let libre: f64 = format!("{libre:.1}").parse().unwrap_or_default();
    let plantillas: Vec<Value> = lista(&d["plantillas"])
        .iter()
        .filter(|t| t["estado"] == "lista" && cierto(&t["activa"]) && t["id"] != "sin")
        .map(|t| json!({"id": t["id"], "nombre": t["nombre"], "descripcion": t["detalle"]}))
        .collect();
    let tareas: Vec<Value> = lista(&d["tareas"])
        .iter()
        .take(20)
        .map(|t| json!({"id": t["id"], "titulo": t["titulo"], "para": t["personas"], "repartida_a": t["repartidas"], "entregadas": t["entregadas"], "limite": cuando(&t["limite"])}))
        .collect();
    let todo = json!({
        "persona": yo["nombre"], "tipo_de_cuenta": yo["rol"],
        "grupos": if grupos.is_empty() { json!("ninguno todavía: se crean al preparar una clase") } else { json!(grupos) },
        "plantillas": plantillas, "tareas": tareas,
        "mis_escritorios": escritorios.iter().filter(|e| e["dueno"] == yo["id"]).map(ficha).collect::<Vec<_>>(),
        "memoria_libre_gb": libre,
    });
    Ok(format!(
        "Esta clave permite: {puede}.\n{}",
        ajeno(p, &todo, 160)?
    ))
}

fn llano(t: &str) -> String {
    caseless::default_case_fold_str(
        &t.nfd()
            .filter(|&c| !is_combining_mark(c))
            .collect::<String>(),
    )
}

fn ver_escritorios(p: &Portal, grupo: &str, busca: &str) -> Result<String, Fallo> {
    let d = p.estado()?;
    let k = if grupo.is_empty() {
        None
    } else {
        Some(el_grupo(&d, grupo)?.0)
    };
    let busca = llano(busca);
    let l: Vec<Value> = lista(&d["escritorios"])
        .iter()
        .filter(|e| {
            k.as_ref().is_none_or(|k| su_grupo(e) == *k)
                && llano(&format!(
                    "{}\n{}",
                    txt(&e["nombre"]),
                    txt(&e["dueno_nombre"])
                ))
                .contains(&busca)
        })
        .map(ficha)
        .collect();
    if l.is_empty() {
        return Ok("No hay ningún escritorio así.".into());
    }
    let mas = if l.len() > 100 {
        ", se muestran 100"
    } else {
        ""
    };
    let n = l.len();
    Ok(format!(
        "{n} escritorio(s){mas}.\n{}",
        ajeno(
            p,
            &Value::from(l.into_iter().take(100).collect::<Vec<_>>()),
            120
        )?
    ))
}

fn estado_clase(p: &Portal, grupo: &str, tarea: &str) -> Result<String, Fallo> {
    let d = p.estado()?;
    let (k, gente) = el_grupo(&d, grupo)?;
    let ayuda: HashSet<&str> = lista(&d["ayudas"])
        .iter()
        .map(|a| txt(&a["escritorio"]))
        .collect();
    let tarea = if tarea.is_empty() {
        Value::Null
    } else {
        p.get(&format!("tareas/{}", uno(tarea, "tarea")?))?
    };
    let (mut filas, mut sin_empezar) = (Vec::new(), Vec::new());
    for persona in &gente {
        let l: Vec<&Value> = lista(&d["escritorios"])
            .iter()
            .filter(|e| e["dueno"] == persona["id"])
            .collect();
        let escritorios: Vec<Value> = l
            .iter()
            .map(|e| {
                let mut f = json!({"id": e["id"], "nombre": e["nombre"], "estado": estado_llano(&e["estado"]), "lo_tiene_abierto_ahora": cierto(&e["en_uso"]), "abierto_por_ultima_vez": cuando(&e["visto"])});
                if ayuda.contains(txt(&e["id"])) {
                    f["pide_ayuda"] = true.into();
                }
                f
            })
            .collect();
        let mut fila = json!({"nombre": persona["nombre"], "escritorios": escritorios});
        if let Some(x) = lista(&tarea["personas"])
            .iter()
            .rev()
            .find(|x| x["persona"] == persona["id"])
        {
            fila["tarea_recibida"] = (x["reparto"] == "hecho").into();
            fila["entregada"] = cuando(&x["entrega_cuando"]);
        }
        filas.push(fila);
        if !l.iter().any(|e| cierto(&e["visto"])) {
            sin_empezar.push(persona["nombre"].clone());
        }
    }
    let n = sin_empezar.len();
    let todo = json!({"grupo": k, "sin_empezar": sin_empezar, "personas": filas});
    Ok(format!(
        "{} persona(s), {n} sin empezar (nunca han abierto un escritorio).\n{}",
        gente.len(),
        ajeno(p, &todo, 120)?
    ))
}

fn repartir_tarea(p: &Portal, a: &Args) -> Result<String, Fallo> {
    let d = p.estado()?;
    let (_, gente) = el_grupo(&d, txt(&a["grupo"]))?;
    let ids: HashSet<String> = gente.iter().map(|x| x["id"].to_string()).collect();
    // Quien tiene varios la recibe en el último que ha abierto.
    let mut por: Vec<(&Value, &Value)> = Vec::new();
    let visto = |e: &Value| e["visto"].as_f64().unwrap_or_default();
    for e in lista(&d["escritorios"]) {
        if ids.contains(&e["dueno"].to_string()) {
            match por.iter_mut().find(|x| *x.0 == e["dueno"]) {
                Some(x) if visto(e) > visto(x.1) => x.1 = e,
                Some(_) => {}
                None => por.push((&e["dueno"], e)),
            }
        }
    }
    if por.is_empty() {
        return Err("Nadie de ese grupo tiene escritorio. Prepara antes la clase.".into());
    }
    let archivos = a["archivos"].as_object().cloned().unwrap_or_default();
    if archivos.values().map(|t| txt(t).len()).sum::<usize>() > 1 << 20 {
        return Err(
            "Los archivos pasan de 1 MB. Los grandes se añaden en el portal, en «Tareas».".into(),
        );
    }
    let limite = txt(&a["limite"]);
    let fin = if limite.is_empty() {
        Value::Null
    } else {
        NaiveDateTime::parse_from_str(limite, "%Y-%m-%d %H:%M")
            .ok()
            .and_then(|f| Local.from_local_datetime(&f).earliest())
            .map(|f| json!(f.timestamp() as f64))
            .ok_or("La fecha límite tiene esta forma: 2026-05-20 14:30")?
    };
    let escritorios: Vec<&Value> = por.iter().map(|x| &x.1["id"]).collect();
    let t = p.post("tareas", json!({"titulo": a["titulo"], "detalle": a["instrucciones"], "recoge": a["recoger_entregas"], "limite": fin, "escritorios": escritorios}))?;
    let t = t["id"].clone();
    let id = suelto_llano(&t);
    let id = uno(&id, "tarea")?;
    for (nombre, contenido) in &archivos {
        let consulta = url::form_urlencoded::Serializer::new(String::new())
            .append_pair("nombre", nombre)
            .finish();
        p.pide_con(
            Method::PUT,
            &format!("tareas/{id}/archivos?{consulta}"),
            None,
            Some(txt(contenido).into()),
            30,
        )?;
    }
    let faltan = gente.len().saturating_sub(por.len());
    let antes = if faltan > 0 {
        format!("{faltan} persona(s) del grupo no tienen escritorio y no la recibirán.\n")
    } else {
        String::new()
    };
    Ok(antes
        + &peticion(
            p,
            &p.post(
                "asistente/peticiones",
                json!({"accion": "repartir", "tarea": t}),
            )?,
        )?)
}

fn pedir_accion(p: &Portal, a: &Args) -> Result<String, Fallo> {
    let que = match txt(&a["accion"]) {
        "iniciar" => "encender",
        "parar" => "apagar",
        "forzar_parada" => "forzar",
        "restaurar" => "restaurar",
        "eliminar" => "eliminar",
        "volver_a_punto" => "volver",
        _ => "ordenes",
    };
    let (escritorios, grupo) = (lista(&a["escritorios"]), txt(&a["grupo"]));
    let mut d = json!({"accion": que});
    if que == "volver" || que == "ordenes" {
        if escritorios.len() != 1 || !grupo.is_empty() {
            return Err("Aquí va un solo escritorio, en «escritorios».".into());
        }
        d["escritorio"] = uno(txt(&escritorios[0]), "escritorio")?.into();
        if que == "volver" {
            d["punto"] = uno(txt(&a["punto"]), "punto")?.into();
        } else {
            d["minutos"] = a["minutos"].clone();
        }
    } else if escritorios.is_empty() == grupo.is_empty() {
        return Err("Di qué escritorios, o qué grupo: una de las dos cosas.".into());
    } else if grupo.is_empty() {
        let ids: Result<Vec<&str>, Fallo> = escritorios
            .iter()
            .map(|i| uno(txt(i), "escritorio"))
            .collect();
        d["escritorios"] = json!(ids?);
    } else {
        d["grupo"] = el_grupo(&p.estado()?, grupo)?.0.into();
    }
    peticion(p, &p.post("asistente/peticiones", d)?)
}

fn ver_peticion(p: &Portal, id: &str, esperar: u64, basta: &AtomicBool) -> Result<String, Fallo> {
    let fin = Instant::now() + Duration::from_secs(esperar);
    let x = loop {
        let x = p.get(&format!("asistente/peticiones/{}", uno(id, "petición")?))?;
        if !(x["estado"] == "pendiente" || x["estado"] == "haciendo")
            || Instant::now() >= fin
            || basta.load(Ordering::Relaxed)
        {
            break x;
        }
        // Se duerme a trozos para soltar pronto una petición cancelada.
        for _ in 0..15 {
            if !basta.load(Ordering::Relaxed) {
                std::thread::sleep(Duration::from_millis(100));
            }
        }
    };
    p.olvidar_estado();
    let que = match txt(&x["estado"]) {
        "pendiente" => "Sigue pendiente: la persona aún no ha contestado en el portal. No se ha hecho nada.",
        "haciendo" => "Aprobada: se está haciendo.",
        "hecha" => "Aprobada y en marcha. Lo que tarda (crear, iniciar, copiar) sigue por detrás: compruébalo con «ver_escritorios».",
        "fallida" => "Aprobada, pero no se ha podido hacer.",
        "rechazada" => "La persona ha dicho que no. No insistas ni lo intentes de otra forma.",
        "caducada" => "Ha caducado sin respuesta. No se ha hecho nada.",
        _ => return Err("El portal dice que la petición está en un estado que este programa no conoce: descarga la versión nueva.".into()),
    };
    let mut r = x["resultado"].clone();
    if r.is_object() && cierto(&r["hasta"]) {
        r = json!({"permiso_hasta": cuando(&r["hasta"])});
    }
    if !cierto(&r) {
        return Ok(que.into());
    }
    Ok(format!("{que}\n{}", ajeno(p, &r, 400)?))
}

/// Ejecuta una herramienta con los argumentos ya comprobados contra su esquema.
pub fn llamar(p: &Portal, nombre: &str, a: &Args, basta: &AtomicBool) -> Result<Vec<Value>, Fallo> {
    // Los argumentos opcionales ya vienen con su valor por defecto.
    let s = |k: &str| a.get(k).and_then(Value::as_str).unwrap_or_default();
    let n = |k: &str| a.get(k).and_then(Value::as_u64).unwrap_or_default();
    let escritorio = || uno(s("escritorio"), "escritorio");
    let red = || {
        if a["con_internet"] == true {
            "internet"
        } else {
            "aislada"
        }
    };
    Ok(match nombre {
        "ver_portal" => texto(ver_portal(p)?),
        "ver_escritorios" => texto(ver_escritorios(p, s("grupo"), s("texto"))?),
        "estado_clase" => texto(estado_clase(p, s("grupo"), s("tarea"))?),
        "crear_escritorio" => {
            let x = p.post("escritorios", json!({"nombre": a["nombre"], "plantilla": a["plantilla"], "ram": n("memoria_gb") * 1024, "cpu": a["procesadores"], "red": red(), "encender": a["encender"]}))?;
            let luego = if a["encender"] == true {
                "Se está iniciando: tarda alrededor de un minuto."
            } else {
                "Se queda parado."
            };
            texto(format!(
                "Creado, con el identificador {}. {luego}",
                suelto(p, &x["id"])
            ))
        }
        "iniciar_escritorio" => {
            p.post(
                &format!("escritorios/{}/encender", escritorio()?),
                json!({}),
            )?;
            texto("Se está iniciando: tarda alrededor de un minuto.")
        }
        "parar_escritorio" => {
            p.post(&format!("escritorios/{}/apagar", escritorio()?), json!({}))?;
            texto("Se está parando.")
        }
        "guardar_plantilla" => {
            p.post("plantillas", json!({"escritorio": escritorio()?, "nombre": a["nombre"], "detalle": a["descripcion"]}))?;
            texto("Guardando la plantilla. Aparecerá en «ver_portal» cuando esté lista.")
        }
        "preparar_clase" => {
            let x = p.post("asistente/peticiones", json!({"accion": "clase", "grupo": a["grupo"], "nombres": a["nombres"], "plantilla": a["plantilla"], "ram": n("memoria_gb") * 1024, "cpu": a["procesadores"], "red": red(), "encender": a["encender"]}))?;
            texto(peticion(p, &x)?)
        }
        "repartir_tarea" => texto(repartir_tarea(p, a)?),
        "ver_pantalla" => {
            let foto = p.pide_con(
                Method::GET,
                &format!("escritorios/{}/captura", escritorio()?),
                None,
                None,
                30,
            )?;
            let Dato::Bytes(foto) = foto else {
                return Err("El portal no ha devuelto una imagen.".into());
            };
            if !foto.starts_with(b"\xff\xd8\xff") {
                return Err("El portal no ha devuelto una imagen.".into());
            }
            let aviso = format!(
                "Pantalla de un escritorio. {}",
                LEYENDA.replace("entre las marcas", "en la imagen")
            );
            vec![
                json!({"type": "text", "text": aviso}),
                json!({"type": "image", "data": Base64::encode_string(&foto), "mimeType": "image/jpeg"}),
            ]
        }
        "ejecutar_orden" => {
            let segundos = n("segundos");
            let ruta = format!("ordenes/{}", escritorio()?);
            let cuerpo = json!({"orden": a["orden"], "root": a["como_root"], "segundos": segundos});
            let Dato::Json(x) =
                p.pide_con(Method::POST, &ruta, Some(cuerpo), None, segundos + 25)?
            else {
                return Err("El portal no ha contestado lo que se esperaba.".into());
            };
            let mut nota = format!("Código de salida {}.", suelto(p, &x["codigo"]));
            if cierto(&x["a_medias"]) {
                nota += &format!(" Se ha cortado a los {segundos} segundos.");
            }
            if cierto(&x["recortada"]) {
                nota += " La salida es larga: solo están el principio y el final.";
            }
            let salida = txt(&x["salida"]);
            if salida.trim().is_empty() {
                nota += " No ha escrito nada.";
            } else {
                nota += &format!("\n{}", ajeno(p, &salida.trim_end().into(), 16500)?);
            }
            texto(nota)
        }
        "ver_puntos" => {
            let x = p.get(&format!("discos/{}", escritorio()?))?;
            let l: Vec<Value> = lista(&x["puntos"]).iter().map(|q| json!({"id": q["id"], "nombre": q["nombre"], "guardado": cuando(&q["creado"]), "se_borra_solo": cuando(&q["caduca"])})).collect();
            let mut t = format!("Escritorio {}. ", suelto(p, &estado_llano(&x["estado"])));
            if l.is_empty() {
                t += "No tiene ningún punto guardado.";
            } else {
                t += &format!("{} punto(s).\n{}", l.len(), ajeno(p, &l.into(), 120)?);
            }
            if cierto(&x["aviso"]) {
                t += &format!(
                    "\nAviso del portal: {}",
                    p.limpio(&suelto_llano(&x["aviso"]), 200)
                );
            }
            texto(t)
        }
        "guardar_punto" => {
            p.post(
                &format!("discos/{}/puntos", escritorio()?),
                json!({"nombre": a["nombre"], "parar": a["parar"]}),
            )?;
            texto(
                "Guardando el punto. Antes de seguir, comprueba con «ver_puntos» que está en la lista y que el escritorio ha vuelto a estar en marcha.",
            )
        }
        "pedir_accion" => texto(pedir_accion(p, a)?),
        "ver_peticion" => texto(ver_peticion(p, s("identificador"), n("esperar"), basta)?),
        _ => return Err("Esa herramienta no existe.".into()),
    })
}
