//! Prácticas que prepara un asistente: se estropea un escritorio propio y el servidor comprueba en él, y en una copia, que los
//! criterios fallan y pasan cuando deben. Queda en borrador hasta que el docente lo aprueba con su sesión. Los guiones y la solución
//! solo salen por estas rutas, que son de quien da clase: nunca llegan al alumnado.
use super::*;
use fondo::Maquina;
use invitado::Falla;

const PENDIENTES: i64 = 10;
const A_LA_VEZ: usize = 2;
const MAX_GUION: usize = 8000;
/// Segundos que puede tardar cada guion dentro del escritorio.
const TIEMPO: i64 = 60;
/// Los mismos nombres que en el taller de averías, más el arreglo a medias.
const GUIONES: [(&str, &str); 5] = [
    ("puesta", "ver si está puesta"),
    ("romper", "romper"),
    ("arreglar", "arreglar"),
    ("medias", "arreglar a medias"),
    ("limpiar", "limpiar"),
];

/// Lo que hace falta para validar sin tener el portal parado.
pub(super) struct Encargo {
    copia: Maquina,
    copia_id: String,
    guiones: Value,
    fallan: Vec<String>,
    medias: Vec<String>,
    firma: String,
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let lee = matches!(*m, Method::GET | Method::HEAD);
    let pone = *m == Method::POST;
    let d = |f| Some(Ruta::nueva(Rol::Docente, f));
    match camino {
        ["laboratorio"] if lee => d(|c| resolver(lista(c))),
        ["laboratorio"] if pone => d(|c| resolver(nuevo(c))),
        ["laboratorio", "ejemplo"] if lee => {
            d(|_| Ok(Cambio::json(StatusCode::OK, ejemplo(), None)))
        }
        ["laboratorio", _] if lee => d(|c| resolver(ver(c))),
        ["laboratorio", _] if pone => d(|c| resolver(cambiar(c))),
        ["laboratorio", _, "validar"] if pone => d(|c| resolver(validar(c))),
        // Solo con la sesión del portal: una clave de API no aprueba nada.
        ["laboratorio", _, "aprobar"] if pone => d(|c| resolver(aprobar(c))).map(Ruta::en_persona),
        _ => None,
    }
}

/// El primer caso: la red sin DHCP. Los guiones están pensados para netplan, NetworkManager y systemd-networkd.
fn ejemplo() -> Value {
    let con_base = |g: &str| format!("{}{g}", include_str!("laboratorio/red_base.sh"));
    let orden = |texto: &str, orden: &str, pista: &str| {
        json!({"texto":texto,"puntos":2.5,"pista":pista,"tiempo":20,
            "comprobacion":{"tipo":"orden","orden":orden.trim_end(),"como":"admin","codigo":0,"salida":"","compara":"contiene"}})
    };
    json!({
        "averia":"red-sin-dhcp",
        "titulo":"Arregla la red y publica tu web",
        "enunciado":"Este equipo ha dejado de recibir la dirección IP automáticamente.\n\n1. Arréglalo para que la reciba por DHCP y siga así después de reiniciar.\n2. Con la red arreglada, publica una página web en el puerto 80 que contenga el texto «Mi primera web».\n3. El servidor web tiene que iniciarse solo con el equipo.",
        "criterios":[
            orden("El equipo recibe la dirección IP por DHCP", include_str!("laboratorio/c_dhcp.sh"), "Mira ip -4 addr: ¿de dónde sale esa dirección?"),
            orden("La red sigue bien después de reiniciar", include_str!("laboratorio/c_guardado.sh"), "Cambiar la dirección a mano no dura: busca dónde está guardada la configuración."),
            orden("Hay un servidor web en el puerto 80 que se inicia solo", include_str!("laboratorio/c_web.sh"), "Repasa systemctl enable."),
            {"texto":"La página responde y contiene «Mi primera web»","puntos":2.5,"pista":"Ábrela en el navegador de este equipo.","tiempo":10,
                "comprobacion":{"tipo":"web","puerto":80,"camino":"/","sitio":"","contiene":"Mi primera web"}},
        ],
        "fallan":[1,2,3,4],
        "medias_fallan":[2,3],
        "guiones":{
            "puesta":con_base(include_str!("laboratorio/red_puesta.sh")),
            "romper":con_base(include_str!("laboratorio/red_romper.sh")),
            "arreglar":con_base(include_str!("laboratorio/red_arreglar.sh")),
            "medias":con_base(include_str!("laboratorio/red_medias.sh")),
            "limpiar":con_base(include_str!("laboratorio/red_limpiar.sh")),
        },
    })
}

/// Si es un borrador que el docente aún no ha aprobado.
pub(super) fn pendiente(bd: &Connection, practica: &str) -> Result<bool, Error> {
    Ok(bd
        .prepare("SELECT 1 FROM laboratorio WHERE practica=? AND aprobado IS NULL")?
        .exists([practica])?)
}

/// Lo preparado por un asistente solo lo reparte una persona, con su sesión y después de aprobarlo.
pub(super) fn repartible(c: &Contexto<'_>, practica: &str) -> Res<()> {
    let es =
        c.bd.prepare("SELECT 1 FROM laboratorio WHERE practica=?")?
            .exists([practica])?;
    if es && pendiente(c.bd, practica)? {
        return conflicto(
            "Es un borrador que ha preparado un asistente: apruébalo antes de repartirlo.".into(),
        );
    }
    if es && por_api(c) {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Una práctica preparada por un asistente se reparte desde el portal, no con una clave de API.".into(),
        ));
    }
    Ok(())
}

/// Alguien va a ejecutar una orden en ese escritorio. Mientras se valida no se deja y, si es una máquina por repartir, la
/// validación deja de valer: ya no es la que se comprobó.
pub(in super::super) fn al_ordenar(
    bd: &Connection,
    aula: &directo::Aula,
    escritorio: &str,
    ahora: f64,
) -> Result<Option<&'static str>, Error> {
    if aula.practicas.validando_en(escritorio) {
        return Ok(Some(
            "Se está validando una práctica en ese escritorio. Espera a que termine.",
        ));
    }
    bd.execute(
        "UPDATE laboratorio SET tocado=? WHERE escritorio=? AND aprobado IS NULL",
        params![ahora, escritorio],
    )?;
    Ok(None)
}

/// Un escritorio con el que se puede preparar una práctica: propio, suelto, Linux y sin examen.
fn apto(c: &Contexto<'_>, id: &str) -> Res<Maquina> {
    let x = uno(
        c.bd,
        "SELECT dueno, so, despliegue, coalesce(edita,'') edita FROM escritorios WHERE id=? AND estado NOT IN('papelera','desechando')",
        [id],
    )?;
    let Some(x) = x.filter(|x| x["dueno"].as_i64() == Some(c.persona.id)) else {
        return falta("Elige un escritorio tuyo.");
    };
    if t(&x, "so").starts_with("win") {
        return conflicto("Las prácticas que se estropean y se validan solas son solo para Linux, y ese escritorio es Windows.".into());
    }
    if !x["despliegue"].is_null() {
        return conflicto(
            "Ese escritorio es de un despliegue. Usa uno que hayas creado suelto.".into(),
        );
    }
    if !t(&x, "edita").is_empty() {
        return conflicto("Con ese escritorio se cambia una plantilla. Usa otro.".into());
    }
    aula::puede(c, id, false)?;
    if let Some(m) = examen::sin_cambios(c.bd, id, "orden")? {
        return conflicto(m);
    }
    match Maquina::leer(c.bd, id)? {
        Some(m) => Ok(m),
        None => falta("Elige un escritorio tuyo."),
    }
}

/// La máquina que se va a repartir no puede haber servido para probar la solución.
fn sin_solucion(c: &Contexto<'_>, id: &str) -> Res<()> {
    if c.bd
        .prepare("SELECT 1 FROM laboratorio WHERE copia=?")?
        .exists([id])?
    {
        return conflicto("En ese escritorio se ha probado una solución: no se puede repartir. Crea uno nuevo desde la plantilla.".into());
    }
    Ok(())
}

/// El borrador, su práctica y sus criterios. Solo para quien lo preparó.
fn el_borrador(c: &Contexto<'_>) -> Res<(Value, Value, Vec<Value>)> {
    let no = "Ese borrador no existe.";
    let id = c.camino[1];
    let Some(b) = uno(c.bd, "SELECT * FROM laboratorio WHERE practica=?", [id])? else {
        return falta(no);
    };
    match uno(c.bd, "SELECT * FROM practicas WHERE id=?", [id])? {
        Some(x) if x["autor"].as_i64() == Some(c.persona.id) => {
            let criterios = varios(&x["criterios"])?;
            Ok((b, x, criterios))
        }
        _ => falta(no),
    }
}

/// Cambia si cambia algo de lo que se ha validado: criterios, guiones, lo que se esperaba o la máquina. Volver a un punto o
/// restaurarla obliga a pararla, así que cuenta también cuándo se inició.
fn firma(criterios: &[Value], ficha: &Value, maquina: Option<&Maquina>) -> String {
    let disco = maquina.map(|m| (m.id.clone(), m.generacion, m.encendido));
    let todo = json!([criterios, ficha, disco]);
    sesion::sha256(&volcar(&todo, Modo::Firmar))[..16].to_owned()
}

fn guiones(d: &Value, antes: &Value) -> Res<Value> {
    let mut res = json!({});
    for (k, nombre) in GUIONES {
        let v = d.get(k).filter(|v| !v.is_null()).unwrap_or(&antes[k]);
        let Some(g) = v
            .as_str()
            .map(|g| g.replace("\r\n", "\n"))
            .filter(|g| !g.trim().is_empty() && g.len() <= MAX_GUION && !g.contains('\0'))
        else {
            return mal(&format!(
                "Falta el guion de {nombre}, de hasta {MAX_GUION} bytes."
            ));
        };
        res[k] = json!(g);
    }
    Ok(res)
}

/// Los números de criterio, desde 1, como los identificadores que tienen.
fn cuales(v: &Value, criterios: &[Value], antes: &Value, todos: bool) -> Res<Value> {
    if v.is_null() {
        if !antes.is_null() {
            return Ok(antes.clone());
        }
        if todos {
            return Ok(json!(
                criterios
                    .iter()
                    .map(|x| x["id"].clone())
                    .collect::<Vec<_>>()
            ));
        }
    }
    let ids = v.as_array().and_then(|l| {
        l.iter()
            .map(|n| {
                let n = usize::try_from(n.as_u64()?).ok()?.checked_sub(1)?;
                Some(criterios.get(n)?["id"].clone())
            })
            .collect::<Option<Vec<_>>>()
    });
    match ids.filter(|l| !l.is_empty()) {
        Some(l) => Ok(json!(l)),
        None => mal(
            "Di qué criterios tienen que fallar con el escritorio estropeado («fallan») y cuáles con el arreglo a medias («medias_fallan»), por su número.",
        ),
    }
}

fn nombre_clave(c: &Contexto<'_>) -> Result<String, Error> {
    Ok(sesion::llave(c.bd, c.huella)?.map_or_else(String::new, |k| k.nombre))
}

fn nuevo(c: &mut Contexto<'_>) -> Res<Cambio> {
    let hay: i64 = c.bd.query_row(
        "SELECT COUNT(*) FROM laboratorio l JOIN practicas p ON p.id=l.practica WHERE p.autor=? AND l.aprobado IS NULL",
        [c.persona.id],
        |r| r.get(0),
    )?;
    if hay >= PENDIENTES {
        return Err(Fallo::Aviso(
            StatusCode::TOO_MANY_REQUESTS,
            format!("Ya hay {PENDIENTES} borradores sin aprobar. Aprueba o descarta alguno."),
        ));
    }
    let d = c.datos;
    let escritorio = t(d, "escritorio");
    apto(c, escritorio)?;
    sin_solucion(c, escritorio)?;
    let x = leer(
        c,
        &json!({"titulo":d["titulo"],"enunciado":d["enunciado"],"criterios":d["criterios"]}),
        None,
    )?;
    if x.criterios.is_empty() {
        return mal("Escribe al menos un criterio.");
    }
    let averia = linea(&o_vacio(&d["averia"]), "el nombre de la avería", 60, true)?;
    let ficha = json!({"averia":averia,"guiones":guiones(&d["guiones"], &Value::Null)?,
        "fallan":cuales(&d["fallan"], &x.criterios, &Value::Null, true)?,
        "medias_fallan":cuales(&d["medias_fallan"], &x.criterios, &Value::Null, false)?});
    // Pendiente de revisar: así tampoco se reparte ni se enlaza por otro camino.
    let id = apuntar(c, &x, true)?;
    c.bd.execute("UPDATE practicas SET revisar=1 WHERE id=?", [&id])?;
    c.bd.execute(
        "INSERT INTO laboratorio(practica,ficha,escritorio,clave,creado) VALUES(?,?,?,?,?)",
        params![
            id,
            volcar(&ficha, Modo::Guardar),
            escritorio,
            nombre_clave(c)?,
            c.ahora
        ],
    )?;
    let nota = format!("Deja en borrador la práctica «{}»", x.titulo);
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id}),
        Some(nota),
    ))
}

/// Solo lo que llegue; lo demás se queda como estaba.
fn cambiar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (b, x, viejos) = el_borrador(c)?;
    if !b["aprobado"].is_null() {
        return conflicto("Ese borrador ya está aprobado: cámbialo desde el portal.".into());
    }
    let id = t(&x, "id");
    if c.aula.practicas.validando(id) {
        return conflicto("Se está validando. Espera a que termine.".into());
    }
    let d = c.datos;
    let o = |k: &str, antes: &Value| d.get(k).filter(|v| !v.is_null()).unwrap_or(antes).clone();
    let escritorio = o("escritorio", &b["escritorio"]);
    let escritorio = escritorio.as_str().unwrap_or_default();
    apto(c, escritorio)?;
    sin_solucion(c, escritorio)?;
    let leida = leer(
        c,
        &json!({"titulo":o("titulo",&x["titulo"]),"enunciado":o("enunciado",&x["enunciado"]),"criterios":o("criterios",&json!(viejos))}),
        None,
    )?;
    if leida.criterios.is_empty() {
        return mal("Escribe al menos un criterio.");
    }
    let antes = leido(&b["ficha"])?;
    // Con criterios nuevos hay que volver a decir cuáles fallan: los de antes ya no están.
    let quedan = |k: &str| {
        let l = antes[k]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|i| leida.criterios.iter().any(|y| y["id"] == **i))
            .cloned()
            .collect::<Vec<_>>();
        if l.is_empty() { Value::Null } else { json!(l) }
    };
    let averia = o("averia", &antes["averia"]);
    let ficha = json!({"averia":linea(&o_vacio(&averia), "el nombre de la avería", 60, true)?,
        "guiones":guiones(&d["guiones"], &antes["guiones"])?,
        "fallan":cuales(&d["fallan"], &leida.criterios, &quedan("fallan"), true)?,
        "medias_fallan":cuales(&d["medias_fallan"], &leida.criterios, &quedan("medias_fallan"), false)?});
    c.bd.execute(
        "UPDATE practicas SET titulo=?, enunciado=?, criterios=?, cambiado=?, revisar=1 WHERE id=?",
        params![
            leida.titulo,
            leida.enunciado,
            guardar(&leida.criterios),
            c.ahora,
            id
        ],
    )?;
    c.bd.execute(
        "UPDATE laboratorio SET ficha=?, escritorio=?, tocado=CASE WHEN escritorio=?2 THEN tocado END WHERE practica=?",
        params![volcar(&ficha, Modo::Guardar), escritorio, id],
    )?;
    bien(format!("Cambia el borrador «{}»", leida.titulo))
}

/// Si la validación sigue hablando de lo que hay ahora.
fn vigente(c: &Contexto<'_>, b: &Value, criterios: &[Value]) -> Result<(Value, bool), Error> {
    let v = leido(&b["validacion"])?;
    let maquina = Maquina::leer(c.bd, t(b, "escritorio"))?;
    let tocada = b["tocado"]
        .as_f64()
        .is_some_and(|x| x >= v["cuando"].as_f64().unwrap_or(0.));
    let si = !v.is_null()
        && !tocada
        && maquina.is_some()
        && t(&v, "firma") == firma(criterios, &leido(&b["ficha"])?, maquina.as_ref());
    Ok((v, si))
}

/// Lo que se enseña de un borrador en la lista.
fn resumen(c: &Contexto<'_>, b: &Value, x: &Value) -> Result<Value, Error> {
    let criterios = varios(&x["criterios"])?;
    let (v, vigente) = vigente(c, b, &criterios)?;
    let id = t(x, "id");
    let lista_o_en_marcha = match x["plantilla"].as_str() {
        Some(p) => {
            c.bd.prepare("SELECT 1 FROM plantillas WHERE id=?")?
                .exists([p])?
        }
        None => false,
    };
    Ok(
        json!({"id":id,"titulo":x["titulo"],"clave":b["clave"],"creado":b["creado"],
        "averia":leido(&b["ficha"])?["averia"],"aprobado":b["aprobado"],
        // Si la plantilla no llegó a guardarse, se puede volver a aprobar.
        "pendiente":b["aprobado"].is_null() || !lista_o_en_marcha,
        "validando":c.aula.practicas.validando(id),"validada":vigente && v["bien"] == true,"vigente":vigente}),
    )
}

fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut l = vec![];
    for x in filas(
        c.bd,
        "SELECT p.* FROM laboratorio l JOIN practicas p ON p.id=l.practica WHERE p.autor=? ORDER BY l.creado DESC LIMIT 100",
        [c.persona.id],
    )? {
        let b = uno(
            c.bd,
            "SELECT * FROM laboratorio WHERE practica=?",
            [t(&x, "id")],
        )?;
        l.push(resumen(c, &b.unwrap_or_default(), &x)?);
    }
    Ok(Cambio::json(StatusCode::OK, json!({"borradores":l}), None))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (b, x, criterios) = el_borrador(c)?;
    let ficha = leido(&b["ficha"])?;
    let numeros = |k: &str| {
        let es = |id: &Value| ficha[k].as_array().is_some_and(|l| l.contains(id));
        criterios
            .iter()
            .enumerate()
            .filter(|(_, y)| es(&y["id"]))
            .map(|(n, _)| n + 1)
            .collect::<Vec<_>>()
    };
    let mut res = resumen(c, &b, &x)?;
    let nombre = |id: &str| -> Result<Value, Error> {
        Ok(Maquina::leer(c.bd, id)?.map_or(Value::Null, |m| json!(m.nombre)))
    };
    junta(
        &mut res,
        json!({"enunciado":x["enunciado"],"criterios":criterios,"plantilla":x["plantilla"],
            "guiones":ficha["guiones"],"fallan":numeros("fallan"),"medias_fallan":numeros("medias_fallan"),
            "escritorio":b["escritorio"],"escritorio_nombre":nombre(t(&b,"escritorio"))?,
            "copia":b["copia"],"copia_nombre":nombre(t(&b,"copia"))?,
            "validacion":leido(&b["validacion"])?}),
    );
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn validar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (b, x, criterios) = el_borrador(c)?;
    let id = t(&x, "id");
    let escritorio = t(&b, "escritorio");
    let copia_id = match t(c.datos, "copia") {
        "" => t(&b, "copia"),
        x => x,
    };
    if copia_id.is_empty() {
        return mal("Di en qué otro escritorio se prueba la solución («copia»).");
    }
    if copia_id == escritorio {
        return conflicto(
            "La solución se prueba en otro escritorio, nunca en la máquina que se va a repartir."
                .into(),
        );
    }
    let origen = apto(c, escritorio)?;
    let copia = apto(c, copia_id)?;
    sin_solucion(c, escritorio)?;
    if c.bd
        .prepare("SELECT 1 FROM laboratorio WHERE escritorio=? AND aprobado IS NULL")?
        .exists([copia_id])?
    {
        return conflicto("Ese escritorio es la máquina por repartir de un borrador.".into());
    }
    let plantilla = |i: &str| {
        uno(c.bd, "SELECT plantilla FROM escritorios WHERE id=?", [i])
            .map(|x| x.map(|x| x["plantilla"].clone()))
    };
    if plantilla(escritorio)? != plantilla(copia_id)? {
        return conflicto("Los dos escritorios tienen que salir de la misma plantilla.".into());
    }
    if origen.estado != "listo" || copia.estado != "listo" {
        return conflicto("Inicia los dos escritorios y espera a que estén listos.".into());
    }
    if c.aula.practicas.validando(id)
        || c.aula.practicas.validando_en(escritorio)
        || c.aula.practicas.validando_en(copia_id)
    {
        return conflicto("Ya se está validando.".into());
    }
    if c.aula.practicas.validaciones() >= A_LA_VEZ {
        return Err(Fallo::Aviso(
            StatusCode::TOO_MANY_REQUESTS,
            "Se están validando otras prácticas. Espera un momento.".into(),
        ));
    }
    let ficha = leido(&b["ficha"])?;
    let ids = |k: &str| {
        let l = ficha[k].as_array().into_iter().flatten();
        l.filter(|i| criterios.iter().any(|y| y["id"] == **i))
            .filter_map(|i| i.as_str().map(str::to_owned))
            .collect::<Vec<_>>()
    };
    let (fallan, medias) = (ids("fallan"), ids("medias_fallan"));
    if fallan.is_empty() || medias.is_empty() {
        return conflicto(
            "Los criterios han cambiado: di otra vez cuáles tienen que fallar en cada pasada."
                .into(),
        );
    }
    let nota = format!(
        "Valida el borrador «{}»: estropea «{}» y prueba la solución en «{}»",
        t(&x, "titulo"),
        origen.nombre,
        copia.nombre
    );
    c.bd.execute(
        "UPDATE laboratorio SET copia=?, validacion=NULL, tocado=NULL WHERE practica=?",
        params![copia_id, id],
    )?;
    let encargo = Encargo {
        copia,
        copia_id: copia_id.to_owned(),
        guiones: ficha["guiones"].clone(),
        fallan,
        medias,
        firma: firma(&criterios, &ficha, Some(&origen)),
    };
    c.aula
        .practicas
        .validar((id.to_owned(), c.persona.id), origen, criterios, encargo);
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(nota),
    ))
}

impl Encargo {
    pub(super) fn copia(&self) -> &str {
        &self.copia_id
    }
    pub(super) fn firma(&self) -> &str {
        &self.firma
    }
}

impl PortalSolo {
    /// Bloquea: estropea, comprueba, arregla y vuelve a comprobar. Lo que contesta el escritorio es texto ajeno: el juicio es
    /// del servidor y solo mira códigos y comprobaciones.
    pub(super) fn validar_borrador(
        &self,
        origen: &Maquina,
        x: &Encargo,
        criterios: &[Value],
    ) -> Value {
        let mut pasadas = vec![];
        let mut pasada = |nombre: &str, m: &Maquina, fallan: Option<&[String]>| {
            let r = comprobaciones::ejecutar(|| m.abrir(self), criterios);
            let filas = r
                .iter()
                .map(|y| {
                    let id = t(y, "id");
                    // Sin lista, tienen que pasar todos. Con ella, esos fallan y, a medias, los demás pasan.
                    let espera = match fallan {
                        None => Some(true),
                        Some(l) if l.iter().any(|i| i == id) => Some(false),
                        Some(_) => (nombre == "medias").then_some(true),
                    };
                    json!({"id":id,"pasa":y["pasa"],"espera":espera,"dice":y["dice"]})
                })
                .collect::<Vec<_>>();
            let bien = filas
                .iter()
                .all(|y| y["espera"].is_null() || y["pasa"] == y["espera"]);
            pasadas.push(json!({"nombre":nombre,"bien":bien,"criterios":filas}));
        };
        let corre = |m: &Maquina, cual: &str| -> Result<(), String> {
            let nombre = GUIONES.iter().find(|x| x.0 == cual).map_or(cual, |x| x.1);
            let de = format!("En «{}», el guion de {nombre}", m.nombre);
            let fallo = |e: Falla| {
                let por = match e {
                    Falla::Mudo(m) => m.to_owned(),
                    Falla::Problema(m) => m,
                    Falla::Cancelado => "Se ha cancelado.".into(),
                    Falla::Interno(e) => {
                        eprintln!("{de}: {e}");
                        "El portal ha fallado al hablar con él.".into()
                    }
                };
                format!("{de} no se ha podido ejecutar. {por}")
            };
            let mut inv = m.abrir(self).map_err(fallo)?;
            let guion = x.guiones[cual].as_str().unwrap_or_default();
            match inv.sh_con_tope(guion, &[], TIEMPO, TIEMPO).map_err(fallo)? {
                Ok((0, _)) => Ok(()),
                Ok((codigo, b)) => {
                    let dice = String::from_utf8_lossy(&b[..b.len().min(400)]).into_owned();
                    Err(format!(
                        "{de} ha salido con el código {codigo}. {}",
                        dice.trim()
                    ))
                }
                Err(_) => Err(format!("{de} ha tardado más de {TIEMPO} segundos.")),
            }
        };
        let hecho = (|| -> Result<(), String> {
            corre(origen, "romper")?;
            corre(origen, "puesta")?;
            pasada("maquina", origen, Some(&x.fallan));
            corre(&x.copia, "romper")?;
            corre(&x.copia, "puesta")?;
            pasada("rota", &x.copia, Some(&x.fallan));
            corre(&x.copia, "arreglar")?;
            pasada("resuelta", &x.copia, None);
            corre(&x.copia, "medias")?;
            pasada("medias", &x.copia, Some(&x.medias));
            Ok(())
        })();
        let bien = hecho.is_ok() && pasadas.iter().all(|p| p["bien"] == true);
        let aviso = match hecho {
            Err(m) => m,
            Ok(()) if !bien => "Algún criterio no ha dado lo que tenía que dar.".into(),
            Ok(()) => String::new(),
        };
        json!({"bien":bien,"aviso":aviso,"pasadas":pasadas})
    }
}

/// Aprobar guarda la máquina estropeada como plantilla y deja la práctica lista para que el docente la reparta.
fn aprobar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (b, x, criterios) = el_borrador(c)?;
    let id = t(&x, "id");
    if resumen(c, &b, &x)?["pendiente"] != true {
        return conflicto("Ese borrador ya está aprobado.".into());
    }
    if c.aula.practicas.validando(id) {
        return conflicto("Se está validando. Espera a que termine.".into());
    }
    let (v, vale) = vigente(c, &b, &criterios)?;
    if !vale {
        return conflicto("No hay una validación de lo que hay ahora. Vuelve a validarlo.".into());
    }
    if v["bien"] != true {
        return conflicto(
            "La validación no ha salido bien: corrígelo y vuelve a validarlo.".into(),
        );
    }
    let escritorio = t(&b, "escritorio");
    apto(c, escritorio)?;
    sin_solucion(c, escritorio)?;
    let titulo = t(&x, "titulo");
    let nombre = titulo.chars().take(40).collect::<String>();
    let datos = json!({"escritorio":escritorio,"nombre":nombre,"detalle":"Para una práctica preparada por un asistente"});
    let hecho = alta_plantilla::guardar(&mut despliegues::con(c, &datos, &["plantillas"]))?;
    if !hecho.respuesta.status().is_success() {
        return Ok(hecho);
    }
    let plantilla: String = c.bd.query_row(
        "SELECT id FROM plantillas WHERE dueno=? AND creado=? ORDER BY rowid DESC LIMIT 1",
        params![c.persona.id, c.ahora],
        |r| r.get(0),
    )?;
    c.bd.execute(
        "UPDATE practicas SET plantilla=?, revisar=0, cambiado=? WHERE id=?",
        params![plantilla, c.ahora, id],
    )?;
    c.bd.execute(
        "UPDATE laboratorio SET aprobado=? WHERE practica=?",
        params![c.ahora, id],
    )?;
    bien(format!(
        "Aprueba la práctica «{titulo}» que preparó su asistente y guarda su plantilla"
    ))
}
