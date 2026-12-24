//! Maleta forense: un incidente inventado, montado en el escritorio de cada persona con sus propios datos, y unas preguntas.
//! Es un reparto de práctica: la clase, los permisos, los escritorios y el borrado son los de siempre. Las soluciones se
//! calculan aquí a partir de una semilla y no salen hacia el alumnado hasta que el docente las enseña.
use super::*;
use casos::{Caso, Tipo};
use fondo::Maquina;
use invitado::plazo;
mod casos;

/// Intentos por pregunta, envíos por minuto y pruebas que se pueden sellar.
const INTENTOS: i64 = 4;
const POR_MINUTO: usize = 10;
const MAX_SELLOS: usize = 10;
/// Minutos de margen en las horas.
const MARGEN: i64 = 2;
/// Veces que se prueba a montar en un escritorio que no contesta, y cada cuánto.
const REPETIR: i64 = 20;
const CADA: f64 = 15.;
/// Donde queda el caso dentro del escritorio. La variable solo la ponen las pruebas.
const RAIZ: &str = "R=\"${MALETA_RAIZ:-/srv/maleta}\"\n";

/// Lo que hay que hacer en un escritorio.
pub(super) enum Encargo {
    Montar(String),
    /// Ruta, el resumen que ha apuntado y el del archivo tal como se montó.
    Sellar(String, String, String),
    Custodia(Vec<String>),
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let pone = *m == Method::POST;
    let d = |f| Some(Ruta::nueva(Rol::Docente, f));
    let a = |f| Some(Ruta::nueva(Rol::Alumno, f).en_persona());
    match camino {
        ["maletas"] if lee => d(|c| resolver(lista(c))),
        ["maletas"] if pone => d(|c| resolver(nueva(c))),
        ["maletas", "casos"] if lee => d(|_| {
            let l =
                casos::CASOS.map(|(id, titulo, que)| json!({"id":id,"titulo":titulo,"que":que}));
            Ok(Cambio::json(StatusCode::OK, json!(l), None))
        }),
        ["maletas", "mias"] if lee => Some(Ruta::nueva(Rol::Alumno, |c| resolver(mias(c)))),
        ["maletas", _] if lee => d(|c| resolver(ver(c))),
        ["maletas", _, "montar"] if pone => d(|c| resolver(montar(c))),
        ["maletas", _, "comprobar"] if pone => d(|c| resolver(comprobar_clase(c))),
        ["maletas", _, "pista"] if pone => d(|c| resolver(pista(c))).map(Ruta::en_persona),
        ["maletas", _, "solucion"] if pone => d(|c| resolver(solucion(c))).map(Ruta::en_persona),
        ["maletas", _, "empezar"] if pone => a(|c| resolver(empezar(c))),
        ["maletas", _, "responder"] if pone => a(|c| resolver(responder(c))),
        ["maletas", _, "conclusiones"] if pone => a(|c| resolver(conclusiones(c))),
        ["maletas", _, "sellar"] if pone => a(|c| resolver(sellar(c))),
        ["maletas", _, "custodia"] if pone => a(|c| resolver(custodia(c))),
        _ => None,
    }
}

/// Lo repartido como maleta no se corrige como una práctica.
pub(super) fn no_se_corrige(bd: &Connection, reparto: &str) -> Res<()> {
    if bd
        .prepare("SELECT 1 FROM maletas WHERE reparto=?")?
        .exists([reparto])?
    {
        return conflicto("Es una maleta forense: se sigue desde «Maleta forense».".into());
    }
    Ok(())
}

// El caso de cada persona
fn el_caso(maleta: &Value, semilla: &str) -> Result<Caso, Error> {
    let dia = chrono::DateTime::from_timestamp(maleta["dia"].as_f64().unwrap_or(0.) as i64, 0);
    let dia = dia.ok_or("Fecha no válida.")?.date_naive();
    casos::montar(t(maleta, "caso"), semilla, dia).ok_or_else(|| "Ese caso no existe.".into())
}

/// «AAAA-MM-DD HH:MM:SS» como lo pide `touch -t`: es POSIX y en hora local en todas partes (con `-d`, algunas
/// versiones leen la hora como universal).
fn sello_touch(x: &str) -> String {
    let d = x.chars().filter(char::is_ascii_digit).collect::<String>();
    format!("{}.{}", &d[..12.min(d.len())], &d[12.min(d.len())..])
}

/// El guion que monta el caso. Va por la entrada del agente: en el diario de la máquina solo queda «sh -s».
fn guion_de(caso: &Caso) -> String {
    use base64ct::{Base64, Encoding};
    let mut g = format!("set -e\n{RAIZ}umask 022\nrm -rf -- \"$R\"\nmkdir -p \"$R\"\n");
    let mut carpetas = std::collections::BTreeMap::<String, String>::new();
    for a in &caso.archivos {
        let mut d = a.ruta.as_str();
        while let Some((padre, _)) = d.rsplit_once('/') {
            let fecha = carpetas.entry(padre.into()).or_default();
            if a.cuando > *fecha {
                fecha.clone_from(&a.cuando);
            }
            d = padre;
        }
        let b = Base64::encode_string(a.texto.as_bytes());
        if let Some((padre, _)) = a.ruta.rsplit_once('/') {
            g += &format!("mkdir -p \"$R/{padre}\"\n");
        }
        g += &format!("base64 -d >\"$R/{}\" <<'FIN'\n", a.ruta);
        for trozo in b.as_bytes().chunks(76) {
            g += &String::from_utf8_lossy(trozo);
            g.push('\n');
        }
        let t = sello_touch(&a.cuando);
        g += &format!("FIN\ntouch -t {t} \"$R/{}\"\n", a.ruta);
    }
    // Las carpetas, de dentro afuera: crear algo en ellas les cambia la fecha.
    let ultima = carpetas.values().max().cloned().unwrap_or_default();
    for (d, fecha) in carpetas.iter().rev() {
        g += &format!("touch -t {} \"$R/{d}\"\n", sello_touch(fecha));
    }
    g += &format!("touch -t {} \"$R\"\n", sello_touch(&ultima));
    g += "if [ \"$R\" = /srv/maleta ]; then\nh=$(getent passwd 1000 | cut -d: -f6) || h=\nfor d in \"$h/Desktop\" \"$h/Escritorio\"; do if [ -n \"$h\" ] && [ -d \"$d\" ]; then ln -sfn \"$R\" \"$d/Maleta\" || true; fi; done\nfi\necho LISTO\n";
    g
}

/// Las rutas salen de los casos, que son nuestros: sin comillas ni nada raro.
fn guion_resumen(rutas: &[String]) -> String {
    let l = rutas.iter().map(|r| format!(" '{r}'")).collect::<String>();
    format!(
        "{RAIZ}cd \"$R\" 2>/dev/null || exit 3\nfor f in{l}; do if [ -f \"$f\" ]; then sha256sum -- \"$f\"; else echo \"falta  $f\"; fi; done\n"
    )
}

// Respuestas
fn minutos(x: &str) -> Option<i64> {
    let b = x.as_bytes();
    (1..b.len()).find_map(|i| {
        if !matches!(b[i], b':' | b'h' | b'.') {
            return None;
        }
        let antes = b[..i]
            .iter()
            .rev()
            .take_while(|c| c.is_ascii_digit())
            .count();
        let despues = b[i + 1..].iter().take_while(|c| c.is_ascii_digit()).count();
        if !(1..=2).contains(&antes) || despues != 2 {
            return None;
        }
        let h: i64 = x.get(i - antes..i)?.parse().ok()?;
        let m: i64 = x.get(i + 1..i + 3)?.parse().ok()?;
        (h < 24 && m < 60).then_some(h * 60 + m)
    })
}

fn acierta(tipo: Tipo, buena: &str, dada: &str) -> bool {
    let limpia = dada
        .trim_matches(|c: char| c.is_whitespace() || "\"'«».,;".contains(c))
        .to_lowercase();
    let cifras = |x: &str| x.chars().filter(char::is_ascii_digit).collect::<String>();
    let buena = buena.to_lowercase();
    match tipo {
        Tipo::Texto | Tipo::Ip => limpia == buena,
        Tipo::Numero => limpia.parse::<u64>().ok() == buena.parse().ok(),
        Tipo::Telefono => {
            let d = cifras(&limpia);
            d == cifras(&buena) || d == format!("34{}", cifras(&buena))
        }
        Tipo::Hora => match (minutos(&limpia), minutos(&buena)) {
            (Some(a), Some(b)) => (a - b).abs().min(1440 - (a - b).abs()) <= MARGEN,
            _ => false,
        },
        Tipo::Archivo => limpia.rsplit(['/', '\\']).next() == Some(buena.as_str()),
    }
}

// Lo que comparten las rutas
fn la_maleta(bd: &Connection, id: &str) -> Res<Value> {
    match uno(bd, "SELECT * FROM maletas WHERE reparto=?", [id])? {
        Some(x) => Ok(x),
        None => falta("Esa maleta no existe."),
    }
}
fn la_fila(bd: &Connection, id: &str, persona: i64) -> Result<Option<Value>, Error> {
    uno(
        bd,
        "SELECT * FROM maleta_alumnos WHERE reparto=? AND persona=?",
        params![id, persona],
    )
}

/// La de quien pregunta: tiene que tener delante un escritorio en el que se ha repartido.
struct Mia {
    maleta: Value,
    suyo: Value,
    fila: Option<Value>,
    clave: fondo::Clave,
}
fn mia(c: &Contexto<'_>, id: &str) -> Res<Mia> {
    let mut suyos = repartos::suyos(c, Some(id))?;
    if suyos.is_empty() {
        return falta("Esa maleta no existe.");
    }
    let maleta = la_maleta(c.bd, id)?;
    let fila = la_fila(c.bd, id, c.persona.id)?;
    let montada = fila.as_ref().map_or("", |f| t(f, "escritorio"));
    let n = suyos.iter().position(|x| t(x, "escritorio") == montada);
    let suyo = suyos.swap_remove(n.unwrap_or(0));
    Ok(Mia {
        maleta,
        suyo,
        fila,
        clave: (id.to_owned(), c.persona.id),
    })
}

fn montaje(
    c: &Contexto<'_>,
    k: &fondo::Clave,
    fila: Option<&Value>,
    escritorio: &str,
) -> &'static str {
    if c.aula.practicas.maleta_en(k) == Some(true) {
        return "montando";
    }
    match fila {
        Some(f) if t(f, "estado") == "montado" && t(f, "escritorio") == escritorio => "listo",
        Some(f) if t(f, "estado") == "error" => "error",
        _ => "pendiente",
    }
}

/// Solo desde su propia sesión: no vale mirando el portal como otra persona.
fn en_su_cuenta(c: &Contexto<'_>) -> Res<()> {
    if c.bd
        .prepare("SELECT 1 FROM suplencias WHERE huella=?")?
        .exists([c.huella])?
    {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.".into(),
        ));
    }
    Ok(())
}

/// Para responder y lo demás: empezada y sin la solución a la vista.
fn en_juego(c: &Contexto<'_>) -> Res<(Mia, Value)> {
    en_su_cuenta(c)?;
    let m = mia(c, c.camino[1])?;
    if m.maleta["solucion"] != 0 {
        return conflicto(
            "Tu docente ya ha enseñado la solución: no se puede cambiar nada.".into(),
        );
    }
    match m.fila.clone() {
        Some(f) if !f["empezada"].is_null() => Ok((m, f)),
        _ => conflicto("Empieza antes el caso.".into()),
    }
}

fn frenar(c: &mut Contexto<'_>, id: &str) -> Res<()> {
    let clave = (format!("m:{id}"), c.persona.id);
    c.aula.practicas.frenar(clave, POR_MINUTO, "enviar")
}

fn respuestas(f: &Value) -> Result<Value, Error> {
    Ok(match leido(&f["respuestas"])? {
        v if v.is_object() => v,
        _ => json!({}),
    })
}

// Alumnado
fn para_alumno(c: &Contexto<'_>, m: &Mia) -> Result<Value, Error> {
    let f = m.fila.as_ref();
    let nulo = Value::Null;
    let de = |k: &str| f.map_or(&nulo, |f| &f[k]);
    let visible = m.maleta["solucion"] != 0;
    let mut preguntas = vec![];
    let mut explicada = Value::Null;
    if let Some(f) = f.filter(|f| !f["empezada"].is_null() || visible) {
        let caso = el_caso(&m.maleta, t(f, "semilla"))?;
        let r = respuestas(f)?;
        for p in &caso.preguntas {
            let x = &r[p.id];
            preguntas.push(json!({"id":p.id,"texto":p.texto,"ayuda":p.ayuda,
                "quedan":INTENTOS - x["usados"].as_i64().unwrap_or(0),"bien":x["bien"],"respuesta":x["texto"]}));
        }
        if visible {
            explicada = json!(
                caso.preguntas
                    .iter()
                    .map(|p| json!({"texto":p.texto,"respuesta":p.respuesta,"como":p.como}))
                    .collect::<Vec<_>>()
            );
        }
    }
    let caso = casos::ficha(t(&m.maleta, "caso"));
    let pistas = [&m.maleta["pista"], de("pista")];
    let pistas = pistas
        .iter()
        .filter_map(|x| x.as_str())
        .filter(|x| !x.is_empty());
    let sellos = match f {
        Some(f) => varios(&f["sellos"])?,
        None => vec![],
    };
    Ok(json!({
        "id":m.clave.0,"titulo":caso.map(|x| x.1),"enunciado":casos::enunciado(t(&m.maleta,"caso")),
        "escritorio":m.suyo["escritorio"],"escritorio_estado":m.suyo["escritorio_estado"],"de":m.suyo["de"],
        "montaje":montaje(c, &m.clave, f, t(&m.suyo,"escritorio")),"aviso":de("aviso"),
        "empezada":de("empezada"),"terminada":de("terminada"),"preguntas":preguntas,"sellos":sellos,
        "aviso_sello":de("aviso_sello"),"ocupado":c.aula.practicas.maleta_en(&m.clave) == Some(false),
        "conclusiones":de("conclusiones"),"pistas":pistas.collect::<Vec<_>>(),"solucion":explicada,"ahora":c.ahora,
    }))
}

fn mias(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut vistas = HashSet::new();
    let mut res = vec![];
    for x in repartos::suyos(c, None)? {
        let id = t(&x, "id");
        if !vistas.insert(id.to_owned())
            || !c
                .bd
                .prepare("SELECT 1 FROM maletas WHERE reparto=?")?
                .exists([id])?
        {
            continue;
        }
        let m = mia(c, id)?;
        res.push(para_alumno(c, &m)?);
    }
    Ok(Cambio::json(StatusCode::OK, json!(res), None))
}

fn hecho(v: Value) -> Res<Cambio> {
    Ok(Cambio::json(StatusCode::OK, v, None))
}

fn empezar(c: &mut Contexto<'_>) -> Res<Cambio> {
    en_su_cuenta(c)?;
    let m = mia(c, c.camino[1])?;
    if montaje(c, &m.clave, m.fila.as_ref(), t(&m.suyo, "escritorio")) != "listo" {
        return conflicto("El caso todavía no está montado en tu escritorio.".into());
    }
    c.bd.execute(
        "UPDATE maleta_alumnos SET empezada=coalesce(empezada,?) WHERE reparto=? AND persona=?",
        params![c.ahora, m.clave.0, m.clave.1],
    )?;
    hecho(json!({"ok":true}))
}

fn responder(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (m, f) = en_juego(c)?;
    let dada = linea(&c.datos["respuesta"], "la respuesta", 80, false)?;
    let caso = el_caso(&m.maleta, t(&f, "semilla"))?;
    let Some(p) = caso.preguntas.iter().find(|p| c.datos["pregunta"] == p.id) else {
        return falta("Esa pregunta no existe.");
    };
    let mut r = respuestas(&f)?;
    let usados = r[p.id]["usados"].as_i64().unwrap_or(0);
    if r[p.id]["bien"] == true {
        return conflicto("Esa ya la tienes bien.".into());
    }
    if usados >= INTENTOS {
        return conflicto("No te quedan intentos en esa pregunta.".into());
    }
    frenar(c, &m.clave.0)?;
    let bien = acierta(p.tipo, &p.respuesta, &dada);
    r[p.id] = json!({"usados":usados + 1,"bien":bien,"texto":dada});
    let acabada = caso
        .preguntas
        .iter()
        .all(|p| r[p.id]["bien"] == true || r[p.id]["usados"].as_i64() >= Some(INTENTOS));
    c.bd.execute(
        "UPDATE maleta_alumnos SET respuestas=?, terminada=CASE WHEN ? THEN coalesce(terminada,?) END WHERE reparto=? AND persona=?",
        params![volcar(&r, Modo::Guardar), acabada, c.ahora, m.clave.0, m.clave.1],
    )?;
    hecho(json!({"bien":bien,"quedan":INTENTOS - usados - 1}))
}

fn conclusiones(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (m, _) = en_juego(c)?;
    let texto = parrafo(&c.datos["texto"], "las conclusiones", 2000, true)?;
    frenar(c, &m.clave.0)?;
    c.bd.execute(
        "UPDATE maleta_alumnos SET conclusiones=? WHERE reparto=? AND persona=?",
        params![texto, m.clave.0, m.clave.1],
    )?;
    hecho(json!({"ok":true}))
}

/// El escritorio montado, en marcha y sin otra cosa de la maleta a medias.
fn para_mirar(c: &Contexto<'_>, k: &fondo::Clave, f: &Value) -> Res<Maquina> {
    if c.aula.practicas.maleta_en(k).is_some() {
        return conflicto("Espera a que termine lo anterior.".into());
    }
    let e = Maquina::leer(c.bd, t(f, "escritorio"))?
        .filter(|e| e.dueno == Some(k.1) && e.estado == "listo" && t(f, "estado") == "montado");
    match e {
        Some(e) => Ok(e),
        None => conflicto("Inicia tu escritorio y espera a que el caso esté montado.".into()),
    }
}

fn sellar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (m, f) = en_juego(c)?;
    let ruta = linea(&c.datos["ruta"], "el archivo", 160, false)?;
    let ruta = ruta.strip_prefix("/srv/maleta/").unwrap_or(&ruta);
    let sha = linea(&c.datos["sha"], "el resumen", 160, false)?.to_lowercase();
    // Vale pegar la línea entera de «sha256sum».
    let sha = sha.split_whitespace().next().unwrap_or_default();
    if sha.len() != 64 || !sha.bytes().all(|b| b.is_ascii_hexdigit()) {
        return mal("El resumen SHA-256 son 64 letras y números: los que escribe «sha256sum».");
    }
    let caso = el_caso(&m.maleta, t(&f, "semilla"))?;
    let Some(a) = caso.archivos.iter().find(|a| a.ruta == ruta) else {
        return mal("Escribe la ruta de un archivo del caso, por ejemplo var/log/auth.log.");
    };
    let sellos = varios(&f["sellos"])?;
    if sellos.len() >= MAX_SELLOS && !sellos.iter().any(|s| s["ruta"] == a.ruta.as_str()) {
        return conflicto(format!("Puedes sellar hasta {MAX_SELLOS} pruebas."));
    }
    let e = para_mirar(c, &m.clave, &f)?;
    frenar(c, &m.clave.0)?;
    let encargo = Encargo::Sellar(a.ruta.clone(), sha.to_owned(), sesion::sha256(&a.texto));
    c.aula.practicas.maleta(m.clave.clone(), e, encargo);
    Ok(Cambio::json(StatusCode::ACCEPTED, json!({"ok":true}), None))
}

fn selladas(f: &Value) -> Result<Vec<String>, Error> {
    let l = varios(&f["sellos"])?;
    Ok(l.iter().map(|s| t(s, "ruta").to_owned()).collect())
}

fn custodia(c: &mut Contexto<'_>) -> Res<Cambio> {
    en_su_cuenta(c)?;
    let m = mia(c, c.camino[1])?;
    let Some(f) = m.fila.clone() else {
        return conflicto("Todavía no has sellado ninguna prueba.".into());
    };
    let rutas = selladas(&f)?;
    if rutas.is_empty() {
        return conflicto("Todavía no has sellado ninguna prueba.".into());
    }
    let e = para_mirar(c, &m.clave, &f)?;
    frenar(c, &m.clave.0)?;
    c.aula
        .practicas
        .maleta(m.clave.clone(), e, Encargo::Custodia(rutas));
    Ok(Cambio::json(StatusCode::ACCEPTED, json!({"ok":true}), None))
}

// Docente
fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut res = vec![];
    for r in repartos::lista(c)? {
        let id = t(&r, "id");
        let Some(m) = uno(c.bd, "SELECT * FROM maletas WHERE reparto=?", [id])? else {
            continue;
        };
        let mut y = solo(&r, &["id", "titulo", "creado", "para", "personas"]);
        let n = uno(
            c.bd,
            "SELECT coalesce(SUM(estado='montado'),0) montadas, COUNT(empezada) empezadas, COUNT(terminada) terminadas FROM maleta_alumnos WHERE reparto=?",
            [id],
        )?;
        junta(&mut y, n.unwrap_or_default());
        junta(
            &mut y,
            json!({"caso":m["caso"],"solucion":m["solucion"] != 0}),
        );
        res.push(y);
    }
    Ok(Cambio::json(StatusCode::OK, json!(res), None))
}

fn nueva(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    let Some((caso, titulo, _)) = casos::ficha(t(d, "caso")) else {
        return mal("Elige un caso.");
    };
    let plantilla = d["plantilla"].as_str().filter(|x| !x.is_empty());
    let (mut res, despliegue, pieza) = repartos::destino(c, titulo, plantilla)?;
    let ocupada =
        "SELECT 1 FROM maletas m JOIN practica_repartos r ON r.id=m.reparto WHERE r.pieza=?";
    if c.bd.prepare(ocupada)?.exists([&pieza])? {
        return conflicto(
            "Esos escritorios ya tienen una maleta. Elimínala antes o usa otros.".into(),
        );
    }
    let windows = "SELECT 1 FROM escritorios WHERE pieza=?1 AND so LIKE 'win%' UNION SELECT 1 FROM despliegue_piezas z JOIN plantillas p ON p.id=z.plantilla WHERE z.id=?1 AND json_extract(p.equipo,'$.so') LIKE 'win%'";
    if c.bd.prepare(windows)?.exists([&pieza])? {
        return conflicto(
            "Las maletas son para Debian o Ubuntu, y esos escritorios son Windows.".into(),
        );
    }
    let n = crear::clave();
    c.bd.execute(
        "INSERT INTO practica_repartos(id,titulo,enunciado,criterios,despliegue,pieza,autor,creado,ver_criterios,comprobar,por_minuto) VALUES(?,?,?,'[]',?,?,?,?,0,0,3)",
        params![n, titulo, casos::enunciado(caso), despliegue, pieza, c.persona.id, c.ahora],
    )?;
    c.bd.execute(
        "INSERT INTO maletas(reparto,caso,dia) VALUES(?,?,?)",
        params![n, caso, c.ahora],
    )?;
    res["id"] = json!(n);
    Ok(Cambio::json(
        StatusCode::CREATED,
        res,
        Some(format!("Reparte la maleta forense «{titulo}»")),
    ))
}

/// El reparto que se gobierna y su maleta.
fn gobernada(c: &Contexto<'_>, manda: bool) -> Res<(repartos::Reparto, Value)> {
    let r = repartos::el_reparto(c, c.camino[1], manda)?;
    let m = la_maleta(c.bd, c.camino[1])?;
    Ok((r, m))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (r, m) = gobernada(c, false)?;
    let id = c.camino[1];
    let mut gente = vec![];
    let mut preguntas = Value::Null;
    for p in repartos::personas(c.bd, r.fila())? {
        let persona = p["persona"].as_i64().unwrap_or(0);
        let mut y = solo(&p, &["persona", "nombre", "usuario", "grupo"]);
        y["escritorio"] = p["maquina"].clone();
        y["escritorio_estado"] = p["maquina_estado"].clone();
        let k = (id.to_owned(), persona);
        let fila = la_fila(c.bd, id, persona)?;
        y["montaje"] = json!(montaje(c, &k, fila.as_ref(), t(&p, "maquina")));
        if let Some(f) = fila {
            let caso = el_caso(&m, t(&f, "semilla"))?;
            let resp = respuestas(&f)?;
            let bien = caso.preguntas.iter().filter(|q| resp[q.id]["bien"] == true);
            junta(
                &mut y,
                json!({"aviso":f["aviso"],"empezada":f["empezada"],"terminada":f["terminada"],"bien":bien.count(),
                    "respuestas":resp,"sellos":varios(&f["sellos"])?,"conclusiones":f["conclusiones"],"pista":f["pista"],
                    "solucion":caso.preguntas.iter().map(|q| json!({"id":q.id,"respuesta":q.respuesta,"como":q.como})).collect::<Vec<_>>()}),
            );
            if preguntas.is_null() {
                preguntas = json!(
                    caso.preguntas
                        .iter()
                        .map(|q| json!({"id":q.id,"texto":q.texto}))
                        .collect::<Vec<_>>()
                );
            }
        }
        gente.push(y);
    }
    let mut res = solo(r.fila(), &["id", "titulo", "enunciado", "creado"]);
    junta(&mut res, r.para());
    junta(
        &mut res,
        json!({"caso":m["caso"],"solucion":m["solucion"] != 0,"pista":m["pista"],"preguntas":preguntas,
            "intentos":INTENTOS,"personas":gente,"ahora":c.ahora}),
    );
    Ok(Cambio::json(StatusCode::OK, res, None))
}

/// La persona que se dice, si está en el reparto; sin decirla, todo el mundo.
fn cual(c: &Contexto<'_>, r: &repartos::Reparto) -> Res<Option<i64>> {
    let v = &c.datos["persona"];
    if v.is_null() {
        return Ok(None);
    }
    let l = repartos::personas(c.bd, r.fila())?;
    match v.as_i64().filter(|n| l.iter().any(|p| p["persona"] == *n)) {
        Some(n) => Ok(Some(n)),
        None => falta("Esa persona no tiene esta maleta."),
    }
}

fn montar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (r, _) = gobernada(c, true)?;
    let persona = cual(c, &r)?;
    let n = c.bd.execute(
        "UPDATE maleta_alumnos SET estado='pendiente', aviso='', montajes=0, reintento=0, sellos='[]', aviso_sello='' WHERE reparto=?1 AND (?2 IS NULL OR persona=?2)",
        params![c.camino[1], persona],
    )?;
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"hechos":n}),
        Some(format!("Vuelve a montar la maleta «{}»", r.titulo())),
    ))
}

fn comprobar_clase(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (r, _) = gobernada(c, true)?;
    let persona = cual(c, &r)?;
    let id = c.camino[1];
    let mut n = 0;
    for f in filas(
        c.bd,
        "SELECT * FROM maleta_alumnos WHERE reparto=?1 AND (?2 IS NULL OR persona=?2)",
        params![id, persona],
    )? {
        let k = (id.to_owned(), f["persona"].as_i64().unwrap_or(0));
        let rutas = selladas(&f)?;
        if !rutas.is_empty()
            && let Ok(e) = para_mirar(c, &k, &f)
        {
            c.aula.practicas.maleta(k, e, Encargo::Custodia(rutas));
            n += 1;
        }
    }
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"hechos":n}),
        None,
    ))
}

fn pista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (r, _) = gobernada(c, false)?;
    let texto = parrafo(&c.datos["texto"], "la pista", 300, true)?;
    match cual(c, &r)? {
        None => c.bd.execute(
            "UPDATE maletas SET pista=? WHERE reparto=?",
            params![texto, c.camino[1]],
        )?,
        Some(p) => {
            let n = c.bd.execute(
                "UPDATE maleta_alumnos SET pista=? WHERE reparto=? AND persona=?",
                params![texto, c.camino[1], p],
            )?;
            if n == 0 {
                return conflicto("Todavía no tiene el caso montado.".into());
            }
            n
        }
    };
    bien(format!("Da una pista en «{}»", r.titulo()))
}

fn solucion(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (r, _) = gobernada(c, false)?;
    let visible = c.datos["visible"] == true;
    c.bd.execute(
        "UPDATE maletas SET solucion=? WHERE reparto=?",
        params![visible, c.camino[1]],
    )?;
    let que = if visible { "Enseña" } else { "Oculta" };
    bien(format!("{que} la solución de «{}»", r.titulo()))
}

// Montar, sellar y comprobar
/// Los escritorios encendidos en los que falta el caso, o donde el que había ya no está como se dejó.
const PENDIENTES: &str = "SELECT m.reparto, m.caso, m.dia, e.id escritorio, e.dueno persona, a.semilla
    FROM maletas m JOIN practica_repartos r ON r.id=m.reparto
    JOIN escritorios e ON e.despliegue=r.despliegue AND e.pieza=r.pieza AND e.estado='listo' AND e.dueno IS NOT NULL
    LEFT JOIN maleta_alumnos a ON a.reparto=m.reparto AND a.persona=e.dueno
    WHERE m.solucion=0 AND (a.persona IS NULL OR a.estado='pendiente' AND a.reintento<=?1
        OR a.estado<>'pendiente' AND NOT EXISTS(SELECT 1 FROM escritorios z WHERE z.id=a.escritorio AND z.generacion=a.generacion AND z.dueno=a.persona AND z.estado NOT IN('papelera','desechando')))
    GROUP BY m.reparto, e.dueno";

pub(super) fn despachar(estado: &mut Estado) -> Result<(), Error> {
    if !estado.bd.0.prepare(PENDIENTES)?.exists([segundos()?])? {
        return Ok(());
    }
    estado.como_portal(pasada)
}

fn pasada(c: &mut Contexto<'_>) -> Result<(), Error> {
    for f in filas(c.bd, PENDIENTES, [c.ahora])? {
        let k = (
            t(&f, "reparto").to_owned(),
            f["persona"].as_i64().unwrap_or(0),
        );
        if c.aula.practicas.maleta_en(&k).is_some() {
            continue;
        }
        let Some(e) = Maquina::leer(c.bd, t(&f, "escritorio"))? else {
            continue;
        };
        let semilla = f["semilla"]
            .as_str()
            .map_or_else(|| format!("{:032x}", rand::random::<u128>()), str::to_owned);
        c.bd.execute(
            "INSERT INTO maleta_alumnos(reparto,persona,semilla) VALUES(?,?,?) ON CONFLICT(reparto,persona) DO UPDATE SET estado='pendiente'",
            params![k.0, k.1, semilla],
        )?;
        let guion = guion_de(&el_caso(&f, &semilla)?);
        c.aula.practicas.maleta(k, e, Encargo::Montar(guion));
    }
    Ok(())
}

impl PortalSolo {
    /// Bloquea. Lo que contesta el escritorio es texto ajeno: con tope y solo se buscan resúmenes.
    pub(super) fn hacer_maleta(&self, m: &Maquina, e: &Encargo) -> Value {
        if m.windows {
            return json!({"windows":true});
        }
        let guion = match e {
            Encargo::Montar(g) => g.clone(),
            Encargo::Sellar(ruta, ..) => guion_resumen(std::slice::from_ref(ruta)),
            Encargo::Custodia(rutas) => guion_resumen(rutas),
        };
        match m.abrir(self).and_then(|mut i| i.sh_entrada(&guion, 60.)) {
            Ok((codigo, sale)) => {
                let sale = String::from_utf8_lossy(&sale[..sale.len().min(4000)]).into_owned();
                json!({"codigo":codigo,"salida":sale})
            }
            Err(_) => json!({"mudo":true}),
        }
    }
}

/// Lo que da `sha256sum` para esa ruta: el resumen, o nada si ya no está.
fn resumen<'a>(salida: &'a str, ruta: &str) -> Option<&'a str> {
    salida.lines().find_map(|l| {
        let (h, r) = l.split_once("  ")?;
        (r == ruta && h.len() == 64 && h.bytes().all(|b| b.is_ascii_hexdigit())).then_some(h)
    })
}

pub(super) fn terminar(
    c: &mut Contexto<'_>,
    k: &fondo::Clave,
    maquina: &Maquina,
    e: &Encargo,
    hecho: Result<Vec<Value>, &str>,
) -> Result<(), Error> {
    let bd = c.bd;
    // Se ha eliminado la maleta o la persona mientras tanto.
    let Some(f) = la_fila(bd, &k.0, k.1)? else {
        return Ok(());
    };
    let r = hecho.ok().and_then(|l| l.into_iter().next());
    let r = r.unwrap_or_else(|| json!({"mudo":true}));
    let salida = t(&r, "salida");
    let bien = r["codigo"] == 0;
    let poner = |estado: &str, aviso: &str, montajes: i64, reintento: f64| {
        bd.execute(
            "UPDATE maleta_alumnos SET estado=?, aviso=?, montajes=?, reintento=?, escritorio=?, generacion=? WHERE reparto=? AND persona=?",
            params![estado, aviso, montajes, reintento, maquina.id, maquina.generacion, k.0, k.1],
        )
    };
    let aviso = |m: &str| {
        bd.execute(
            "UPDATE maleta_alumnos SET aviso_sello=? WHERE reparto=? AND persona=?",
            params![m, k.0, k.1],
        )
    };
    let guardar_sellos = |l: &[Value]| {
        bd.execute(
            "UPDATE maleta_alumnos SET sellos=?, aviso_sello='' WHERE reparto=? AND persona=?",
            params![guardar(l), k.0, k.1],
        )
    };
    match e {
        Encargo::Montar(_) => {
            let n = f["montajes"].as_i64().unwrap_or(0) + 1;
            if bien && salida.lines().last() == Some("LISTO") {
                // En un escritorio nuevo o restaurado, lo sellado en el de antes ya no dice nada.
                if t(&f, "escritorio") != maquina.id || f["generacion"] != maquina.generacion {
                    guardar_sellos(&[])?;
                }
                poner("montado", "", 0, 0.)?;
            } else if r["windows"] == true {
                poner("error", "Las maletas son para Debian o Ubuntu.", n, 0.)?;
            } else if r["mudo"] == true && n < REPETIR {
                let despues = c.ahora + plazo(CADA).as_secs_f64();
                poner(
                    "pendiente",
                    "Su escritorio no responde todavía.",
                    n,
                    despues,
                )?;
            } else if r["mudo"] == true {
                poner(
                    "error",
                    "Su escritorio no responde: no se ha podido montar el caso.",
                    n,
                    0.,
                )?;
            } else {
                let m = format!(
                    "El montaje ha fallado en su escritorio (código {}).",
                    r["codigo"].as_i64().unwrap_or(-1)
                );
                poner("error", &m, n, 0.)?;
            }
        }
        Encargo::Sellar(ruta, sha, original) => {
            if !bien {
                aviso("Tu escritorio no ha respondido. Inténtalo de nuevo.")?;
            } else {
                match resumen(salida, ruta) {
                    None => {
                        aviso("Ese archivo ya no está en tu escritorio.")?;
                    }
                    Some(h) if h != sha => {
                        aviso(
                            "Ese resumen no es el del archivo que hay ahora en tu escritorio. Cópialo entero, sin cambiar nada.",
                        )?;
                    }
                    Some(_) => {
                        let mut l = varios(&f["sellos"])?;
                        l.retain(|s| s["ruta"] != ruta.as_str());
                        l.push(json!({"ruta":ruta,"sha":sha,"cuando":c.ahora,"original":sha == original,"ahora":"intacta","comprobada":c.ahora}));
                        guardar_sellos(&l)?;
                    }
                }
            }
        }
        Encargo::Custodia(_) => {
            if !bien {
                aviso("Su escritorio no ha respondido. Inténtalo de nuevo.")?;
            } else {
                let mut l = varios(&f["sellos"])?;
                for s in &mut l {
                    let ahora = match resumen(salida, t(s, "ruta")) {
                        None => "falta",
                        Some(h) if h == t(s, "sha") => "intacta",
                        Some(_) => "cambiada",
                    };
                    s["ahora"] = json!(ahora);
                    s["comprobada"] = json!(c.ahora);
                }
                guardar_sellos(&l)?;
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn respuestas_casi_buenas() {
        assert!(acierta(Tipo::Texto, "marta", "  MARTA. "));
        assert!(!acierta(Tipo::Texto, "marta", "marta2"));
        for x in [
            "03:14",
            "3:16",
            "03h12",
            "2026-12-20 03:14:59",
            "a las 3.14",
        ] {
            assert!(acierta(Tipo::Hora, "03:14", x), "{x}");
        }
        for x in ["03:17", "15:14", "314", "", "27:14"] {
            assert!(!acierta(Tipo::Hora, "03:14", x), "{x}");
        }
        assert!(acierta(Tipo::Hora, "00:01", "23:59"));
        assert!(acierta(Tipo::Ip, "203.0.113.7", "203.0.113.7."));
        assert!(!acierta(Tipo::Ip, "203.0.113.7", "203.0.113.70"));
        assert!(acierta(Tipo::Telefono, "900 123 456", "+34 900-123-456"));
        assert!(acierta(Tipo::Archivo, "a.csv", "/srv/x/A.csv"));
        assert!(acierta(Tipo::Numero, "31", "31"));
        assert!(!acierta(Tipo::Numero, "31", "treinta"));
    }

    #[test]
    fn cada_semilla_da_otro_caso_y_siempre_el_mismo() {
        let dia = chrono::NaiveDate::from_ymd_opt(2026, 12, 20).unwrap();
        for (id, ..) in casos::CASOS {
            let todas = |s: &str| {
                let x = casos::montar(id, s, dia).unwrap();
                let r = x.preguntas.iter().map(|p| p.respuesta.clone());
                (r.collect::<Vec<_>>(), guion_de(&x))
            };
            assert_eq!(todas("a"), todas("a"));
            assert_ne!(todas("a").0, todas("b").0);
            for n in 0..200 {
                let x = casos::montar(id, &n.to_string(), dia).unwrap();
                assert!(
                    x.archivos
                        .iter()
                        .all(|a| a.texto.is_ascii() && a.ruta.is_ascii() && !a.ruta.contains('\''))
                );
                let g = guion_de(&x);
                assert!(g.is_ascii() && g.len() < 90_000, "{} {}", id, g.len());
            }
        }
    }
}
