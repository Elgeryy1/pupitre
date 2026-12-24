//! Datos distintos para cada persona. El docente escribe huecos como `{{puerto}}` y cada cual recibe el suyo, sacado de una semilla
//! secreta del reparto y de quién es. Los tipos son cerrados: un valor solo lleva letras, números, puntos y guiones, así que no puede
//! romper una orden, y ya puesto pasa por la misma validación que si lo hubiera escrito el docente.
use super::comprobaciones::{llano, revisar};
use super::*;
use ring::hmac;
use serde_json::Map;

const MAXIMO: usize = 10;
const PALABRAS: usize = 200;
/// Puertos que ya suelen estar cogidos: no se reparten.
const COGIDOS: &[u64] = &[
    1080, 1433, 1521, 1723, 1883, 2049, 2222, 3000, 3128, 3306, 3389, 4369, 5000, 5060, 5173, 5222,
    5353, 5432, 5672, 5900, 5901, 6000, 6379, 6443, 8000, 8008, 8080, 8081, 8086, 8088, 8089, 8443,
    8888, 9000, 9090, 9092, 9200, 9418,
];
const LISTAS: &[(&str, &str, &str)] = &[
    (
        "arboles",
        "Árboles",
        "pino roble olmo haya abeto cedro fresno sauce chopo alamo encina olivo almendro nogal castano abedul arce tilo \
         cipres laurel enebro tejo aliso acebo madrono algarrobo higuera cerezo manzano peral ciruelo granado limonero \
         naranjo palmera eucalipto magnolio secuoya baobab ceibo",
    ),
    (
        "animales",
        "Animales",
        "lobo zorro oso lince tejon nutria erizo ardilla ciervo corzo jabali liebre conejo buho lechuza halcon aguila \
         milano cigueña grulla garza pato ganso cisne delfin ballena foca pulpo calamar tortuga lagarto salamandra \
         rana sapo trucha salmon atun mariposa abeja hormiga",
    ),
    (
        "rios",
        "Ríos",
        "ebro duero tajo guadiana guadalquivir mino sil segura jucar turia ter llobregat segre cinca gallego jalon \
         jiloca henares jarama manzanares alberche tietar esla orbigo pisuerga arlanza carrion adaja tormes agueda \
         zujar genil guadalete odiel tinto nalon navia deva nervion bidasoa",
    ),
];
const PERSONAS: &str = "ana bruno carla dario elena fabio gala hugo irene javier karim lara mario nadia oscar paula \
    quim rosa saul teresa unai vera walter ximena yago zoe adrian berta cesar diana eric fatima gael helena ivan \
    julia kevin lucia mateo noa olga pablo rita sergio tania ulises victor wendy xavier yasmin zacarias aitana biel \
    clara david emma ferran gloria hector ines jordi laia marc nil ona pol raul sara toni uri valeria alba blanca \
    dani eva iker lola";
const LETRAS: &[u8] = b"abcdefghjkmnpqrstuvwxyz";
const SIGNOS: &[u8] = b"abcdefghjkmnpqrstuvwxyz23456789";

pub(in super::super) fn catalogo() -> Value {
    let listas = LISTAS
        .iter()
        .map(|(k, n, l)| json!([k, n, palabras_de(l).len()]));
    json!({"maximo":MAXIMO,"listas":listas.collect::<Vec<_>>(),"tipos":[["numero","Número entre dos valores"],["puerto","Puerto libre"],
        ["palabra","Palabra de una lista"],["usuario","Nombre de usuario"],["direccion","Dirección de una red privada"],["codigo","Código corto"]]})
}
fn palabras_de(l: &str) -> Vec<&str> {
    // Sin eñes ni acentos: valen como nombre de usuario, carpeta o archivo en cualquier sistema.
    l.split_whitespace().filter(|p| p.is_ascii()).collect()
}
fn es_nombre(n: &str) -> bool {
    let mut l = n.bytes();
    (1..=20).contains(&n.len())
        && l.next().is_some_and(|c| c.is_ascii_lowercase())
        && l.all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'_')
}
fn es_palabra(p: &str) -> bool {
    let mut l = p.bytes();
    (1..=31).contains(&p.len())
        && l.next().is_some_and(|c| c.is_ascii_alphanumeric())
        && l.all(|c| c.is_ascii_alphanumeric() || c == b'.' || c == b'-')
}

/// Las definiciones que llegan, tal como se guardan.
pub(super) fn definir(v: &Value) -> Res<Vec<Value>> {
    if nada(v) {
        return Ok(vec![]);
    }
    let Some(l) = v.as_array().filter(|l| l.len() <= MAXIMO) else {
        return mal(&format!("El máximo es {MAXIMO} huecos."));
    };
    let mut res: Vec<Value> = vec![];
    for (n, x) in l.iter().enumerate() {
        let nombre = x["nombre"].as_str().unwrap_or_default();
        if !es_nombre(nombre) {
            return mal(&format!(
                "Revisa el nombre del hueco {}: hasta 20 letras minúsculas sin acentos, números o _, empezando por letra.",
                n + 1
            ));
        }
        if res.iter().any(|y| y["nombre"] == nombre) {
            return mal(&format!("Hay dos huecos que se llaman «{nombre}»."));
        }
        let entre = |k: &str, defecto: u64, a: u64, b: u64| -> Res<u64> {
            let v = &x[k];
            match if v.is_null() {
                Some(defecto)
            } else {
                v.as_u64()
            } {
                Some(n) if (a..=b).contains(&n) => Ok(n),
                _ => mal(&format!(
                    "Revisa «{k}» del hueco «{nombre}»: entre {a} y {b}."
                )),
            }
        };
        let tipo = x["tipo"].as_str().unwrap_or_default();
        let mut d = json!({"nombre":nombre,"tipo":tipo});
        match tipo {
            "numero" | "puerto" => {
                let (a, b, defecto) = if tipo == "puerto" {
                    (1024, 65535, (8100, 8999))
                } else {
                    (0, 1_000_000, (1, 100))
                };
                let desde = entre("desde", defecto.0, a, b)?;
                let hasta = entre("hasta", defecto.1, a, b)?;
                d["desde"] = json!(desde);
                d["hasta"] = json!(hasta);
                if desde > hasta || cuantos_hay(&d) == 0 {
                    return mal(&format!("En el hueco «{nombre}» no queda ningún valor."));
                }
            }
            "palabra" => {
                let lista = x["lista"].as_str().unwrap_or("propia");
                d["lista"] = json!(lista);
                if lista == "propia" {
                    let mut suyas: Vec<&str> = vec![];
                    for p in x["palabras"].as_array().into_iter().flatten() {
                        let p = p.as_str().unwrap_or_default();
                        if !es_palabra(p) {
                            let p = p.chars().take(40).collect::<String>();
                            return mal(&format!(
                                "En el hueco «{nombre}», «{p}» no vale: solo letras sin acentos, números, puntos y guiones, hasta 31, empezando por letra o número."
                            ));
                        }
                        if !suyas.contains(&p) {
                            suyas.push(p);
                        }
                    }
                    if !(2..=PALABRAS).contains(&suyas.len()) {
                        return mal(&format!(
                            "El hueco «{nombre}» necesita entre 2 y {PALABRAS} palabras distintas."
                        ));
                    }
                    d["palabras"] = json!(suyas);
                } else if !LISTAS.iter().any(|l| l.0 == lista) {
                    return mal(&format!("Elige la lista del hueco «{nombre}»."));
                }
            }
            "usuario" => {}
            "direccion" => {
                let red = x["red"].as_str().unwrap_or("192.168");
                if !["192.168", "10", "172.16"].contains(&red) {
                    return mal(&format!("Elige la red del hueco «{nombre}»."));
                }
                d["red"] = json!(red);
            }
            "codigo" => d["largo"] = json!(entre("largo", 6, 4, 10)?),
            _ => return mal(&format!("Elige el tipo del hueco «{nombre}».")),
        }
        res.push(d);
    }
    Ok(res)
}

fn texto_de<'a>(d: &'a Value, k: &str) -> &'a str {
    d[k].as_str().unwrap_or_default()
}
fn numero_de(d: &Value, k: &str) -> u64 {
    d[k].as_u64().unwrap_or(0)
}
fn lista_de(d: &Value) -> Vec<&str> {
    let lista = texto_de(d, "lista");
    match LISTAS.iter().find(|l| l.0 == lista) {
        Some(l) => palabras_de(l.2),
        None => d["palabras"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .collect(),
    }
}
/// Cuántos valores distintos puede dar.
pub(super) fn cuantos_hay(d: &Value) -> u64 {
    let (a, b) = (numero_de(d, "desde"), numero_de(d, "hasta"));
    match texto_de(d, "tipo") {
        "numero" => (b + 1).saturating_sub(a),
        "puerto" => {
            (b + 1).saturating_sub(a)
                - COGIDOS.iter().filter(|p| (a..=b).contains(p)).count() as u64
        }
        "palabra" => lista_de(d).len() as u64,
        "usuario" => palabras_de(PERSONAS).len() as u64 * 10,
        "direccion" => match texto_de(d, "red") {
            "10" => 256 * 256 * 253,
            "172.16" => 16 * 256 * 253,
            _ => 254 * 253,
        },
        _ => {
            let n = numero_de(d, "largo").saturating_sub(1) as u32;
            LETRAS.len() as u64 * (SIGNOS.len() as u64).pow(n)
        }
    }
}
/// El valor número `i`, con `i` menor que [`cuantos_hay`].
fn valor(d: &Value, mut i: u64) -> String {
    match texto_de(d, "tipo") {
        "numero" => (numero_de(d, "desde") + i).to_string(),
        "puerto" => {
            let desde = numero_de(d, "desde");
            let mut p = desde + i;
            for c in COGIDOS.iter().filter(|c| **c >= desde) {
                if *c <= p {
                    p += 1;
                }
            }
            p.to_string()
        }
        "palabra" => lista_de(d)
            .get(i as usize)
            .copied()
            .unwrap_or_default()
            .to_owned(),
        "usuario" => {
            let l = palabras_de(PERSONAS);
            let (n, vuelta) = (l[i as usize % l.len()], i / l.len() as u64);
            if vuelta == 0 {
                n.to_owned()
            } else {
                format!("{n}{}", vuelta + 1)
            }
        }
        "direccion" => {
            let fin = 2 + i % 253;
            i /= 253;
            match texto_de(d, "red") {
                "10" => format!("10.{}.{}.{fin}", i / 256, i % 256),
                "172.16" => format!("172.{}.{}.{fin}", 16 + i / 256, i % 256),
                _ => format!("192.168.{}.{fin}", 1 + i),
            }
        }
        _ => {
            let mut s = String::new();
            for _ in 1..numero_de(d, "largo") {
                s.push(SIGNOS[(i % SIGNOS.len() as u64) as usize] as char);
                i /= SIGNOS.len() as u64;
            }
            format!("{}{s}", LETRAS[(i % LETRAS.len() as u64) as usize] as char)
        }
    }
}

/// Los datos con los que prueba el docente: claros y siempre los mismos.
pub(super) fn ejemplo(defs: &[Value]) -> Map<String, Value> {
    let mut res = Map::new();
    for (n, d) in defs.iter().enumerate() {
        let tipo = texto_de(d, "tipo");
        let k = defs[..n].iter().filter(|y| y["tipo"] == tipo).count() as u64;
        let v = match tipo {
            "usuario" if k == 0 => "ejemplo".to_owned(),
            "usuario" => format!("ejemplo{}", k + 1),
            "direccion" => {
                let red = match texto_de(d, "red") {
                    "10" => "10.0",
                    "172.16" => "172.16",
                    _ => "192.168",
                };
                format!("{red}.50.{}", 10 + k)
            }
            "codigo" => format!("ejemplo{k}23")
                .chars()
                .take(numero_de(d, "largo") as usize)
                .collect(),
            _ => valor(d, k % cuantos_hay(d).max(1)),
        };
        res.insert(texto_de(d, "nombre").into(), json!(v));
    }
    res
}

/// Los huecos de un texto: la línea y el nombre si está bien escrito, o lo que está mal.
fn en_texto(t: &str, defs: &[Value]) -> Vec<(usize, Result<String, String>)> {
    let definido = |n: &str| defs.iter().any(|d| d["nombre"] == n);
    let mut res = vec![];
    for (n, linea) in t.split('\n').enumerate() {
        let mut resto = linea;
        while let Some(i) = resto.find("{{") {
            resto = &resto[i + 2..];
            let dentro = resto.trim_start();
            if !dentro.starts_with(|c: char| c.is_alphabetic() || c == '_') {
                continue;
            }
            let fin = dentro
                .find(|c: char| !(c.is_alphanumeric() || c == '_' || c == '-'))
                .unwrap_or(dentro.len());
            let (palabra, cola) = dentro.split_at(fin);
            let cerrado = cola.trim_start().starts_with("}}");
            // `{{json .Config}}` y parecidos son de otros programas, salvo que nombren un hueco.
            if !cerrado && !definido(palabra) && !(cola.trim().is_empty() || cola.starts_with('}'))
            {
                continue;
            }
            let bien = dentro.len() == resto.len() && cola.starts_with("}}");
            let que = if !bien {
                Err(format!(
                    "«{{{{{palabra}» está mal escrito: es {{{{nombre}}}}, sin espacios"
                ))
            } else if !definido(palabra) {
                Err(format!("{{{{{palabra}}}}} no está definido"))
            } else {
                Ok(palabra.to_owned())
            };
            res.push((n + 1, que));
        }
        // Con una llave de menos también se nota.
        for d in defs {
            let nombre = texto_de(d, "nombre");
            let suelto = format!("{{{nombre}}}");
            for (i, _) in linea.match_indices(&suelto) {
                let antes = linea[..i].chars().next_back();
                let doble = antes == Some('{') && linea[i + suelto.len()..].starts_with('}');
                if !doble && antes != Some('$') {
                    res.push((n + 1, Err(format!("a «{suelto}» le falta una llave"))));
                }
            }
        }
    }
    res
}
pub(super) fn revisar_texto(t: &str, defs: &[Value], donde: &str) -> Res<()> {
    if defs.is_empty() {
        return Ok(());
    }
    for (linea, que) in en_texto(t, defs) {
        if let Err(m) = que {
            let linea = if t.contains('\n') {
                format!(", línea {linea}")
            } else {
                String::new()
            };
            return mal(&format!("Revisa {donde}{linea}: {m}."));
        }
    }
    Ok(())
}

/// Pone los valores donde están sus huecos, de una sola pasada.
pub(super) fn poner(t: &str, valores: &Map<String, Value>) -> String {
    let mut res = String::new();
    let mut resto = t;
    while let Some(i) = resto.find("{{") {
        res.push_str(&resto[..i]);
        resto = &resto[i..];
        let hueco = resto[2..].find("}}").and_then(|f| {
            let v = valores.get(&resto[2..2 + f])?.as_str()?;
            Some((v, f + 4))
        });
        match hueco {
            Some((v, largo)) => {
                res.push_str(v);
                resto = &resto[largo..];
            }
            None => {
                res.push('{');
                resto = &resto[1..];
            }
        }
    }
    res + resto
}

/// Las partes de un criterio donde caben huecos: dónde está, cómo se llama y su clase.
fn sitios(x: &Value) -> Vec<(&'static str, String, String, String)> {
    let mut res = vec![
        ("", "texto".into(), "el texto".into(), "linea".into()),
        ("", "pista".into(), "la pista".into(), "linea".into()),
    ];
    let tipo = x["comprobacion"]["tipo"].as_str().unwrap_or_default();
    let tipos = comprobaciones::tipos().as_array().into_iter().flatten();
    for f in tipos
        .filter(|t| t["tipo"] == tipo)
        .flat_map(|t| t["campos"].as_array().into_iter().flatten())
    {
        let clase = texto_de(f, "clase");
        if !["si", "opcion"].contains(&clase) {
            res.push((
                "comprobacion",
                texto_de(f, "nombre").into(),
                format!("«{}»", texto_de(f, "etiqueta")),
                clase.into(),
            ));
        }
    }
    res
}
fn en<'a>(x: &'a Value, grupo: &str, k: &str) -> &'a Value {
    if grupo.is_empty() {
        &x[k]
    } else {
        &x[grupo][k]
    }
}
fn en_mut<'a>(x: &'a mut Value, grupo: &str, k: &str) -> &'a mut Value {
    if grupo.is_empty() {
        &mut x[k]
    } else {
        &mut x[grupo][k]
    }
}
/// Los criterios con los valores puestos. Un campo de número que era un hueco vuelve a ser un número.
fn sustituir(l: &[Value], valores: &Map<String, Value>) -> Vec<Value> {
    let mut l = l.to_vec();
    for x in &mut l {
        for (grupo, k, _, clase) in sitios(x) {
            let Some(t) = en(x, grupo, &k).as_str() else {
                continue;
            };
            if !t.contains("{{") {
                continue;
            }
            let puesto = poner(t, valores);
            let numero = puesto.parse::<i64>().ok().filter(|_| clase == "entero");
            *en_mut(x, grupo, &k) = numero.map_or_else(|| json!(puesto), |n| json!(n));
        }
    }
    l
}

/// Como `revisar`, con huecos: se valida con los valores más cortos y los más largos, y se guarda con los huecos.
pub(super) fn revisar_con(lista: &Value, defs: &[Value]) -> Res<Vec<Value>> {
    let Some(l) = lista.as_array().filter(|_| !defs.is_empty()) else {
        return revisar(lista);
    };
    for (n, x) in l.iter().enumerate() {
        for (grupo, k, etiqueta, clase) in sitios(x) {
            let Some(t) = en(x, grupo, &k).as_str() else {
                continue;
            };
            let donde = format!("{etiqueta} del criterio {}", n + 1);
            revisar_texto(t, defs, &donde)?;
            let suyos = en_texto(t, defs);
            if suyos.is_empty() {
                continue;
            }
            // Los permisos son cifras de 0 a 7: ningún tipo de hueco lo asegura.
            if k == "modo" {
                return mal(&format!("En {donde} no se pueden poner huecos."));
            }
            if clase == "entero" {
                let numero = suyos.len() == 1
                    && defs.iter().any(|d| {
                        ["numero", "puerto"].contains(&texto_de(d, "tipo"))
                            && t.trim() == format!("{{{{{}}}}}", texto_de(d, "nombre"))
                    });
                if !numero {
                    return mal(&format!(
                        "En {donde} solo cabe un número o un hueco de número o de puerto."
                    ));
                }
            }
        }
    }
    let extremo = |largo: bool| {
        let mut res = Map::new();
        for d in defs {
            let n = cuantos_hay(d);
            let v = match texto_de(d, "tipo") {
                "palabra" => {
                    let l = lista_de(d);
                    let l = l.iter();
                    let v = if largo {
                        l.max_by_key(|p| p.len())
                    } else {
                        l.min_by_key(|p| p.len())
                    };
                    v.copied().unwrap_or_default().to_owned()
                }
                "usuario" if largo => "zacarias10".into(),
                "direccion" if largo => "192.168.254.254".into(),
                _ => valor(d, if largo { n.saturating_sub(1) } else { 0 }),
            };
            res.insert(texto_de(d, "nombre").into(), json!(v));
        }
        res
    };
    revisar(&json!(sustituir(l, &extremo(true))))?;
    let mut res = revisar(&json!(sustituir(l, &extremo(false))))?;
    for (x, antes) in res.iter_mut().zip(l) {
        for (grupo, k, _, clase) in sitios(antes) {
            let Some(t) = en(antes, grupo, &k).as_str() else {
                continue;
            };
            if en_texto(t, defs).is_empty() {
                continue;
            }
            let t = match clase.as_str() {
                "orden" => t
                    .replace("\r\n", "\n")
                    .replace('\r', "\n")
                    .trim()
                    .to_owned(),
                "entero" => t.trim().to_owned(),
                _ => llano(t),
            };
            *en_mut(x, grupo, &k) = json!(t);
        }
    }
    Ok(res)
}

/// Los criterios de una persona, ya rellenos y validados.
pub(super) fn rellenar(criterios: &[Value], valores: &Map<String, Value>) -> Res<Vec<Value>> {
    revisar(&json!(sustituir(criterios, valores)))
}

// Lo guardado. Sin huecos no hay filas, y todo sigue como antes.
pub(super) fn de_practica(bd: &Connection, id: &str) -> Result<Vec<Value>, Error> {
    let x = uno(
        bd,
        "SELECT huecos FROM practica_huecos WHERE practica=?",
        [id],
    )?;
    match x {
        Some(x) => varios(&x["huecos"]),
        None => Ok(vec![]),
    }
}
pub(super) fn guardar_de(bd: &Connection, id: &str, defs: &[Value]) -> Result<(), Error> {
    if defs.is_empty() {
        bd.execute("DELETE FROM practica_huecos WHERE practica=?", [id])?;
    } else {
        bd.execute(
            "INSERT OR REPLACE INTO practica_huecos VALUES(?,?)",
            [id, &guardar(defs)],
        )?;
    }
    Ok(())
}
/// Lo que se quedó el reparto: las definiciones y la semilla.
pub(super) fn de_reparto(bd: &Connection, id: &str) -> Result<(Vec<Value>, String), Error> {
    let x = uno(
        bd,
        "SELECT huecos, semilla FROM practica_reparto_huecos WHERE reparto=?",
        [id],
    )?;
    Ok(match x {
        Some(x) => (varios(&x["huecos"])?, t(&x, "semilla").to_owned()),
        None => (vec![], String::new()),
    })
}
/// Al repartir, o al actualizar lo repartido. La semilla no cambia, y los huecos que siguen igual conservan su valor.
pub(in super::super) fn repartido(
    bd: &Connection,
    reparto: &str,
    practica: &str,
) -> Result<(), Error> {
    let (antes, semilla) = de_reparto(bd, reparto)?;
    let defs = de_practica(bd, practica)?;
    if antes == defs {
        return Ok(());
    }
    let cambiados = antes
        .iter()
        .filter(|d| !defs.contains(d))
        .map(|d| texto_de(d, "nombre"))
        .collect::<Vec<_>>();
    for f in filas(
        bd,
        "SELECT persona, valores FROM practica_valores WHERE reparto=?",
        [reparto],
    )? {
        let mut v = leido(&f["valores"])?;
        if let Some(o) = v.as_object_mut() {
            o.retain(|k, _| !cambiados.contains(&k.as_str()));
        }
        bd.execute(
            "UPDATE practica_valores SET valores=? WHERE reparto=? AND persona=?",
            params![v.to_string(), reparto, f["persona"].as_i64()],
        )?;
    }
    if defs.is_empty() {
        bd.execute(
            "DELETE FROM practica_reparto_huecos WHERE reparto=?",
            [reparto],
        )?;
    } else {
        let semilla = if semilla.is_empty() {
            format!("{:032x}", rand::random::<u128>())
        } else {
            semilla
        };
        bd.execute(
            "INSERT OR REPLACE INTO practica_reparto_huecos VALUES(?,?,?)",
            [reparto, &guardar(&defs), &semilla],
        )?;
    }
    Ok(())
}

fn sorteo(llave: &hmac::Key, persona: i64, nombre: &str) -> u64 {
    let firma = hmac::sign(llave, format!("{persona}/{nombre}").as_bytes());
    firma.as_ref()[..8]
        .iter()
        .fold(0, |n, b| (n << 8) | u64::from(*b))
}

/// Los valores de cada persona del reparto que los tenga, poniendo los que falten a `quienes`. Lo dado se guarda: así no cambia
/// aunque llegue más gente, y no se repite mientras queden.
pub(super) fn datos(
    bd: &Connection,
    reparto: &str,
    quienes: &[i64],
) -> Result<HashMap<i64, Map<String, Value>>, Error> {
    let (defs, semilla) = de_reparto(bd, reparto)?;
    let mut res = HashMap::new();
    if defs.is_empty() {
        return Ok(res);
    }
    for f in filas(
        bd,
        "SELECT persona, valores FROM practica_valores WHERE reparto=?",
        [reparto],
    )? {
        if let (Some(p), Value::Object(v)) = (f["persona"].as_i64(), leido(&f["valores"])?) {
            res.insert(p, v);
        }
    }
    let llave = hmac::Key::new(hmac::HMAC_SHA256, semilla.as_bytes());
    let mut cogidos = HashMap::<&str, HashSet<String>>::new();
    for d in &defs {
        let n = texto_de(d, "nombre");
        let l = res.values().filter_map(|v| v.get(n)?.as_str());
        cogidos.insert(n, l.map(str::to_owned).collect());
    }
    let mut quienes = quienes.to_vec();
    quienes.sort_unstable();
    for p in quienes {
        let mut suyos = res.get(&p).cloned().unwrap_or_default();
        if defs
            .iter()
            .all(|d| suyos.contains_key(texto_de(d, "nombre")))
        {
            continue;
        }
        for d in &defs {
            let nombre = texto_de(d, "nombre");
            if suyos.contains_key(nombre) {
                continue;
            }
            let total = cuantos_hay(d).max(1);
            let primero = sorteo(&llave, p, nombre) % total;
            let usados = cogidos.entry(nombre).or_default();
            // Ni el de otra persona ni el que ya tiene en otro hueco.
            let libre = (0..total.min(5000))
                .map(|k| valor(d, (primero + k) % total))
                .find(|v| !usados.contains(v) && !suyos.values().any(|y| y == v.as_str()));
            let v = libre.unwrap_or_else(|| valor(d, primero));
            usados.insert(v.clone());
            suyos.insert(nombre.to_owned(), json!(v));
        }
        bd.execute(
            "INSERT OR REPLACE INTO practica_valores VALUES(?,?,?)",
            params![reparto, p, Value::Object(suyos.clone()).to_string()],
        )?;
        res.insert(p, suyos);
    }
    Ok(res)
}

/// Los criterios de una persona del reparto. Sin huecos, los mismos.
pub(super) fn para(
    bd: &Connection,
    reparto: &str,
    persona: i64,
    criterios: Vec<Value>,
) -> Res<Vec<Value>> {
    match datos(bd, reparto, &[persona])?.get(&persona) {
        Some(v) => rellenar(&criterios, v),
        None => Ok(criterios),
    }
}

/// El primer hueco que no da para tanta gente, dicho para el docente.
pub(super) fn faltan(
    bd: &Connection,
    reparto: &str,
    personas: usize,
) -> Result<Option<String>, Error> {
    let (defs, _) = de_reparto(bd, reparto)?;
    let corto = defs.iter().find(|d| cuantos_hay(d) < personas as u64);
    Ok(corto.map(|d| {
        format!(
            "El hueco «{}» solo tiene {} valores distintos y sois {personas}: algunos se repetirán. Amplíalo o marca «Repartir aunque se repitan».",
            texto_de(d, "nombre"),
            cuantos_hay(d)
        )
    }))
}

/// Pista para el docente, sin lanzar nada más: en lo que ya se comprobó sale el texto que le tocaba a otra persona.
/// No prueba nada: solo se ve en lo que compara texto (el contenido de un archivo o una página, o la salida de una orden).
pub(super) fn coincidencias(
    criterios: &[Value],
    resultados: &[Value],
    mios: &Map<String, Value>,
    otros: &[(String, &Map<String, Value>)],
) -> Vec<Value> {
    let mut res = vec![];
    for (n, x) in criterios.iter().enumerate() {
        let Some(r) = resultados.iter().find(|r| r["id"] == x["id"]) else {
            continue;
        };
        if r["pasa"] != false {
            continue;
        }
        let salida = llano(t(r, "salida"));
        let sale = |v: &str| {
            salida.match_indices(v).any(|(i, _)| {
                let suelto = |c: Option<char>| !c.is_some_and(char::is_alphanumeric);
                suelto(salida[..i].chars().next_back())
                    && suelto(salida[i + v.len()..].chars().next())
            })
        };
        for k in ["contiene", "salida"] {
            let patron = texto_de(&x["comprobacion"], k);
            let mio = llano(&poner(patron, mios));
            if !patron.contains("{{") || mio.chars().count() < 3 || sale(&mio) {
                continue;
            }
            let quien = otros.iter().find(|(_, v)| {
                let suyo = llano(&poner(patron, v));
                suyo != mio && suyo.chars().count() >= 3 && sale(&suyo)
            });
            if let Some((nombre, _)) = quien {
                res.push(json!({"criterio":n + 1,"de":nombre}));
            }
        }
    }
    res
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn defs(x: Value) -> Vec<Value> {
        definir(&x).unwrap_or_else(|_| panic!("definiciones"))
    }

    #[test]
    fn los_valores_solo_llevan_caracteres_inofensivos() {
        let l = defs(json!([
            {"nombre":"n","tipo":"numero"},{"nombre":"p","tipo":"puerto"},{"nombre":"a","tipo":"palabra","lista":"arboles"},
            {"nombre":"b","tipo":"palabra","lista":"animales"},{"nombre":"r","tipo":"palabra","lista":"rios"},
            {"nombre":"u","tipo":"usuario"},{"nombre":"d","tipo":"direccion","red":"10"},{"nombre":"e","tipo":"direccion","red":"172.16"},
            {"nombre":"f","tipo":"direccion"},{"nombre":"c","tipo":"codigo"}
        ]));
        for d in &l {
            let total = cuantos_hay(d);
            assert!(total >= 30, "{d}");
            for i in (0..total.min(3000)).chain([total - 1]) {
                assert!(es_palabra(&valor(d, i)), "{d} {i} {}", valor(d, i));
            }
        }
    }

    #[test]
    fn los_puertos_cogidos_no_salen() {
        let d = &defs(json!([{"nombre":"p","tipo":"puerto","desde":8078,"hasta":8083}]))[0];
        let l = (0..cuantos_hay(d)).map(|i| valor(d, i)).collect::<Vec<_>>();
        assert_eq!(l, ["8078", "8079", "8082", "8083"]);
    }

    #[test]
    fn huecos_mal_escritos_y_de_otros_programas() {
        let l = defs(json!([{"nombre":"puerto","tipo":"puerto"}]));
        let malos = |t: &str| en_texto(t, &l).iter().filter(|x| x.1.is_err()).count();
        for t in [
            "{{ puerto }}",
            "{{puerto}",
            "{puerto}}",
            "{puerto}",
            "{{puertos}}",
            "a\n{{Puerto}}",
            "{{puerto",
        ] {
            assert_eq!(malos(t), 1, "{t}");
        }
        for t in [
            "{{puerto}}",
            "${puerto}",
            "docker inspect -f '{{.State}}'",
            "{{json .Config}}",
            "{ puerto }",
            "{{ $x }}",
        ] {
            assert_eq!(malos(t), 0, "{t}");
        }
    }

    #[test]
    fn se_guarda_con_huecos_y_se_rellena_validado() {
        let l = defs(
            json!([{"nombre":"puerto","tipo":"puerto"},{"nombre":"sitio","tipo":"palabra","lista":"arboles"}]),
        );
        let c = json!([{"texto":"Web en {{puerto}}","puntos":1,"comprobacion":{"tipo":"web","puerto":"{{puerto}}","camino":"/{{sitio}}"}},
            {"texto":"x","puntos":1,"comprobacion":{"tipo":"orden","orden":"ls /srv/{{sitio}}\ndocker ps --format '{{.ID}}'"}}]);
        let g = revisar_con(&c, &l).unwrap_or_else(|_| panic!("revisar"));
        assert_eq!(g[0]["comprobacion"]["puerto"], "{{puerto}}");
        assert_eq!(g[0]["texto"], "Web en {{puerto}}");
        let v = json!({"puerto":"8412","sitio":"pino"});
        let r =
            rellenar(&g, v.as_object().unwrap_or_else(|| panic!())).unwrap_or_else(|_| panic!());
        assert_eq!(r[0]["comprobacion"]["puerto"], 8412);
        assert_eq!(
            r[1]["comprobacion"]["orden"],
            "ls /srv/pino\ndocker ps --format '{{.ID}}'"
        );
        for mala in [
            json!({"tipo":"puerto","puerto":"{{sitio}}"}),
            json!({"tipo":"puerto","puerto":"8{{puerto}}"}),
            json!({"tipo":"permisos","ruta":"/a","modo":"{{puerto}}"}),
            json!({"tipo":"archivo","ruta":"{{sitio}}"}),
            json!({"tipo":"usuario","usuario":"{{quien}}"}),
        ] {
            let c = json!([{"texto":"x","puntos":1,"comprobacion":mala}]);
            assert!(revisar_con(&c, &l).is_err(), "{c}");
        }
    }

    #[test]
    fn una_lista_propia_no_admite_nada_de_la_terminal() {
        for p in [
            "a b", "a;id", "$(id)", "a'", "a`", "-rf", ".oculto", "a/b", "ñu", "",
        ] {
            let x = json!([{"nombre":"x","tipo":"palabra","palabras":["bien",p]}]);
            assert!(definir(&x).is_err(), "{p}");
        }
    }
}
