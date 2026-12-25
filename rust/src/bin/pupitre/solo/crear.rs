//! Alta completa dentro de la transacción del portal de pruebas.
use super::{
    central::{Encargo, Que},
    *,
};
pub(super) mod entregas;
use personas::{conflicto, mal};
use rusqlite::OptionalExtension;
use sesion::consultas::{cuota_guardada, cuota_personal, uso_cuota};

fn uuid() -> String {
    uuid::Builder::from_random_bytes(rand::random())
        .into_uuid()
        .to_string()
}
pub(super) fn clave() -> String {
    format!("{:012x}", rand::random::<u64>() >> 16)
}

#[derive(PartialEq, Eq, Clone, Copy)]
pub(super) enum Alta {
    Escritorio,
    Entrega,
    Medio,
    Plantilla,
    Ampliacion,
}

/// Máximos de la cuenta, su grupo y su categoría: a quién nombra, límites, uso y si los temporales van aparte.
type Tope = (Option<String>, Value, Value, bool);
pub(super) fn topes(
    c: &Contexto<'_>,
    p: &Persona,
    grupo: &str,
    propio: bool,
) -> Result<Vec<Tope>, Error> {
    let mut topes = vec![];
    if propio {
        let mut mia = cuota_personal(c.bd, p)?;
        topes.push((
            None,
            mia["cuota"].take(),
            mia["uso"].take(),
            mia["aparte"] == true,
        ));
    }
    for (ambito, clave, g, quien) in [
        (
            "limite-grupo",
            format!("{}/{grupo}", p.categoria),
            Some(grupo),
            format!("el grupo {grupo}"),
        ),
        (
            "limite-categoria",
            p.categoria.clone(),
            None,
            "la categoría".into(),
        ),
    ] {
        if g == Some("") {
            continue;
        }
        let lim = cuota_guardada(c.bd, ambito, &clave)?;
        if lim.as_object().is_none_or(|v| v.is_empty()) {
            continue;
        }
        let aparte = lim.get("temporales").is_some();
        topes.push((
            Some(quien),
            lim,
            uso_cuota(c.bd, None, &p.categoria, g, aparte)?,
            aparte,
        ));
    }
    Ok(topes)
}

/// Por qué no cabe otro de esa clase. Lo que está en la papelera también cuenta.
pub(super) fn agotado(
    c: &Contexto<'_>,
    p: &Persona,
    (ambito, lim, uso): (Option<&str>, &Value, &Value),
    (k, uno, varios): (&str, &str, &str),
) -> Result<Option<Cambio>, Error> {
    let Some(n) = lim[k].as_i64() else {
        return Ok(None);
    };
    if uso[k].as_i64().unwrap_or_default() < n {
        return Ok(None);
    }
    if let Some(quien) = ambito {
        return Ok(Some(conflicto(&format!(
            "No caben más {varios}: {quien} ha llegado a su máximo de {n}."
        ))));
    }
    if n == 0 {
        return Ok(Some(conflicto(&format!(
            "Tu cuenta no puede crear {varios}. Si lo necesitas, pídelo a quien gestiona las cuentas."
        ))));
    }
    let sql = match k {
        "escritorios" => {
            "SELECT count(*) FROM escritorios WHERE dueno=? AND creador IS dueno AND estado IN('papelera','desechando')"
        }
        "plantillas" => {
            "SELECT count(*) FROM plantillas WHERE dueno=? AND estado IN('papelera','desechando')"
        }
        _ => "SELECT 0 WHERE ? IS NOT NULL",
    };
    let fin = match c.bd.query_row(sql, [p.id], |r| r.get::<_, i64>(0))? {
        0 => "Elimina alguno o pide más a quien gestiona las cuentas.".to_owned(),
        1 => "Uno está en la papelera, que también cuenta: vacíala.".to_owned(),
        t => format!("{t} están en la papelera, que también cuenta: vacíala."),
    };
    Ok(Some(conflicto(&format!(
        "Has llegado a tu máximo de {n} {}. {fin}",
        if n == 1 { uno } else { varios }
    ))))
}

pub(super) fn limites(
    c: &Contexto<'_>,
    p: &Persona,
    grupo: &str,
    nombre: &str,
    gb: i64,
    propio: bool,
    alta: Alta,
) -> Result<Option<Cambio>, Error> {
    if p.rol == Rol::Admin {
        return Ok(None);
    }
    let topes = topes(c, p, grupo, propio)?;
    for (ambito, lim, uso, aparte) in topes.iter().filter(|_| alta != Alta::Ampliacion) {
        let (k, uno, varios) = if alta == Alta::Medio {
            ("medios", "medio", "medios")
        } else if alta == Alta::Plantilla {
            ("plantillas", "plantilla", "plantillas")
        } else if alta == Alta::Escritorio && c.datos["temporal"] == true && *aparte {
            (
                "temporales",
                "escritorio de usar y tirar",
                "escritorios de usar y tirar",
            )
        } else {
            ("escritorios", "escritorio", "escritorios")
        };
        if let Some(f) = agotado(c, p, (ambito.as_deref(), lim, uso), (k, uno, varios))? {
            return Ok(Some(f));
        }
    }
    for (ambito, lim, uso, _) in &topes {
        if gb > 0
            && let Some(n) = lim["disco"].as_i64()
            && uso["disco"].as_i64().unwrap_or_default().saturating_add(gb) > n
        {
            let m = if let Some(quien) = ambito {
                format!("No cabe más disco: {quien} tiene un máximo de {n} GB.")
            } else {
                format!(
                    "El máximo de disco para {nombre} es de {n} GB entre todos sus escritorios."
                )
            };
            return Ok(Some(conflicto(&m)));
        }
    }
    Ok(None)
}

pub(super) fn alta(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let bd = c.bd;
    let invalido = || mal("Elige a quién pertenece.");
    let Some(dueno) = d.get("dueno").map_or(Some(c.persona.id), Value::as_i64) else {
        return Ok(invalido());
    };
    if dueno <= 0 || !c.persona.alcanza(bd, dueno)? {
        return Ok(invalido());
    }
    let plantilla = if !d["medio"].is_null() {
        "sin-plantilla"
    } else {
        let t = d["plantilla"].as_str().unwrap_or("");
        let propietario = bd
            .query_row(
                "SELECT dueno FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
                [t],
                |r| r.get::<_, Option<i64>>(0),
            )
            .optional()?;
        if propietario.is_none()
            || !c
                .persona
                .accesible(bd, "plantilla", t, propietario.flatten())?
        {
            return Ok(mal("Elige una plantilla disponible."));
        }
        t
    };
    nuevo(c, dueno, plantilla)
}

/// Quién puede recibirlo y con qué plantilla se comprueba antes.
pub(super) fn nuevo(c: &mut Contexto<'_>, dueno: i64, plantilla: &str) -> Result<Cambio, Error> {
    nuevo_con(c, dueno, plantilla, None)
}

/// `traido`: el número que tendrá y lo que mide su disco, que llega hecho. No se crea ninguno vacío.
pub(super) fn nuevo_con(
    c: &mut Contexto<'_>,
    dueno: i64,
    plantilla: &str,
    traido: Option<(&str, i64)>,
) -> Result<Cambio, Error> {
    let d = c.datos;
    let bd = c.bd;
    let nombre = match claves::texto(d, "nombre", "el nombre del escritorio", 40) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let (ram, cpu, red) = match (d["ram"].as_i64(), d["cpu"].as_i64(), d["red"].as_str()) {
        (Some(r), Some(n @ 1..=4), Some(s @ ("aislada" | "internet")))
            if minimas::vale(bd, plantilla, r)? =>
        {
            (r, n, s)
        }
        _ => return Ok(mal("Revisa la memoria, los procesadores y la red.")),
    };
    let gb = if let Some((_, gb)) = traido {
        gb
    } else if plantilla == "sin-plantilla" {
        let max = sesion::ajuste(bd, "disco_maximo")?.as_i64().unwrap_or(200);
        d["disco_gb"]
            .as_i64()
            .unwrap_or_else(|| max.min(if d["so"] == "linux" { 20 } else { 64 }))
    } else {
        0
    };
    let nuevo = Nuevo {
        nombre: &nombre,
        dueno,
        plantilla,
        ram,
        cpu,
        red,
        gb,
        encender: d["encender"] == true,
    };
    let (id, usuario) = match poner_con(c, &nuevo, traido.map(|t| t.0))? {
        Ok(x) => x,
        Err(f) => return Ok(f),
    };
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id}),
        Some(format!("Crea «{nombre}» para {usuario}")),
    ))
}

/// Un escritorio con los datos ya revisados. El equipo, los visores y la red salen de la petición.
pub(super) struct Nuevo<'a> {
    pub nombre: &'a str,
    pub dueno: i64,
    pub plantilla: &'a str,
    pub ram: i64,
    pub cpu: i64,
    pub red: &'a str,
    pub gb: i64,
    pub encender: bool,
}

/// Devuelve su número y el usuario de quien lo recibe, o por qué no se puede.
pub(super) fn poner(
    c: &mut Contexto<'_>,
    n: &Nuevo<'_>,
) -> Result<Result<(String, String), Cambio>, Error> {
    poner_con(c, n, None)
}

/// Con `traido`, queda «copiando» y sin disco hasta que se lo ponga quien lo trae.
fn poner_con(
    c: &mut Contexto<'_>,
    n: &Nuevo<'_>,
    traido: Option<&str>,
) -> Result<Result<(String, String), Cambio>, Error> {
    let (d, bd) = (c.datos, c.bd);
    let Nuevo {
        nombre,
        dueno,
        plantilla,
        ram,
        cpu,
        red,
        gb,
        encender,
    } = *n;
    let (usuario, persona, categoria, rol, grupo): (String, String, String, String, String) = bd
        .query_row(
            "SELECT usuario,nombre,categoria,rol,grupo FROM personas WHERE id=?",
            [dueno],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
        )?;
    if bd
        .prepare("SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?")?
        .exists([dueno.to_string()])?
    {
        return Ok(Err(conflicto(&format!(
            "La cuenta de {persona} se está eliminando. Espera un momento."
        ))));
    }
    let p = Persona {
        id: dueno,
        categoria,
        rol: serde_json::from_value(json!(rol))?,
    };
    if let Some(f) = limites(
        c,
        &p,
        &grupo,
        &persona,
        gb,
        p.id == c.persona.id,
        Alta::Escritorio,
    )? {
        return Ok(Err(f));
    }
    if p.id != c.persona.id && sesion::permiso(c.bd, c.huella)? == Some(sesion::Permiso::Asistente)
    {
        return Ok(Err(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Con esta clave solo se crean escritorios propios. Para el alumnado, prepara la clase y apruébala en el portal.",
        )));
    }
    if let Some(m) = examen::antes_de_crear(c)? {
        return Ok(Err(conflicto(&m)));
    }
    let id = traido.map_or_else(clave, str::to_owned);
    let mut u = uuid();
    let mut ocupado = bd.prepare("SELECT 1 FROM escritorios WHERE substr(uuid,1,6)=?")?;
    while ocupado.exists([&u[..6]])? {
        u = uuid()
    }
    let volumen = format!("{}-{id}-g1.qcow2", c.motor.prefijo());
    bd.execute("INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado,creador) VALUES(?,?,?,?,?,?,?,?,?,'creando',?,?)",params![id,nombre,dueno,plantilla,u,volumen,ram,cpu,red,c.ahora,c.persona.id])?;
    if let Some(f) = equipo::configurar(c, &id, plantilla)? {
        return Ok(Err(f));
    }
    if let Some(f) = asignar(c, &id, &u, &p)? {
        return Ok(Err(f));
    }
    if d["nombres"].is_array()
        && c.persona.rol >= Rol::Docente
        && p.rol == Rol::Alumno
        && !grupo.is_empty()
        && let Some(f) = clase(c, &id, &p, &grupo, plantilla)?
    {
        return Ok(Err(f));
    }
    if let Some(f) = nodos::colocar(c, &id, &u, &volumen)? {
        return Ok(Err(f));
    }
    // El sitio de los almacenes es del principal: el que va a un nodo no lo gasta.
    if nodos::de(bd, &id)?.is_none() && espacio::lleno(c.motor)? {
        return Ok(Err(Cambio::fallo(
            StatusCode::INSUFFICIENT_STORAGE,
            espacio::LLENO,
        )));
    }
    if traido.is_some() {
        c.bd.execute(
            "UPDATE escritorios SET estado='copiando',volumen='',disco_gb=?,version=(SELECT version FROM plantillas WHERE id='sin-plantilla') WHERE id=?",
            params![gb, id],
        )?;
    } else if nodos::de(bd, &id)?.is_some() {
        // El hilo de su servidor copia la plantilla, hace el disco y lo enciende.
        bd.execute(
            "UPDATE nodo_escritorios SET encender=? WHERE escritorio=?",
            params![encender, id],
        )?;
    } else if c.motor.tarda() {
        let que = Que::Estado;
        c.motor.encargar(&id, Encargo { que, encender });
    } else {
        preparar(bd, c.motor, &id, false)?;
        if encender {
            encendido::intentar(c, &id)?
        }
    }
    Ok(Ok((id, usuario)))
}

pub(super) fn preparar(
    bd: &Connection,
    m: &mut dyn Motor,
    id: &str,
    retomar: bool,
) -> Result<(), Error> {
    let (volumen,plantilla,gb,base,version):(String,String,i64,String,i64)=bd.query_row("SELECT e.volumen,e.plantilla,e.disco_gb,t.volumen,t.version FROM escritorios e JOIN plantillas t ON t.id=e.plantilla WHERE e.id=?",[id],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?,r.get(4)?)))?;
    if !m.propio(&volumen) {
        return Err("Volumen ajeno.".into());
    }
    if !retomar || !m.existe_disco(&volumen)? {
        if plantilla == "sin-plantilla" {
            m.disco_vacio(&volumen, gb)?
        } else {
            m.disco_desde(&base, &volumen)?
        }
    }
    bd.execute(
        "UPDATE escritorios SET estado='apagado',aviso='',version=? WHERE id=?",
        params![version, id],
    )?;
    Ok(())
}

/// Acaba de crear uno que se quedó a medias.
pub(super) fn terminar(t: &Connection, m: &mut dyn Motor, id: &str) -> Result<(), Error> {
    let (vol, entrega): (String, String) = t.query_row(
        "SELECT volumen,entrega FROM escritorios WHERE id=? AND estado='creando'",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let sql = format!(
        "SELECT count(*) FROM ({}) WHERE volumen=?",
        motor::REFERENCIAS
    );
    if t.query_row(&sql, [&vol], |r| r.get::<_, i64>(0))? != 1 {
        return Err("Volumen compartido.".into());
    }
    if entrega.is_empty() {
        preparar(t, m, id, true)
    } else {
        entregas::copiar(t, m, id, true)
    }
}

pub(super) fn retomar(bd: &mut Escritor, m: &mut Central) -> Result<(), Error> {
    if m.tarda() {
        return Ok(()); // lo hacen las faenas
    }
    let ids =
        bd.0.prepare(&format!(
            "SELECT id FROM escritorios WHERE estado='creando' AND {}",
            nodos::AQUI
        ))?
        .query_map([], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for id in ids {
        let mut copia = m.clone();
        let res = bd.a_la_vez(|t| terminar(t, &mut copia, &id));
        if res.is_ok() {
            *m = copia
        } else {
            bd.a_la_vez(|t|{t.execute("UPDATE escritorios SET estado='error',aviso='No se ha podido completar la operación.' WHERE id=?",[id])?;Ok(())})?;
        }
    }
    Ok(())
}

fn asignar(c: &Contexto<'_>, id: &str, uuid: &str, p: &Persona) -> Result<Option<Cambio>, Error> {
    let bd = c.bd;
    let mut r = &c.datos["red_practicas"];
    // Sin elegir ninguna, la del centro que lleve la plantilla.
    if r.is_null() || r == "" {
        redes_centro::de_plantilla(bd, id, uuid, p.id)?;
    }
    if r == "ninguna" {
        r = &Value::Null;
    }
    if r == "personal" {
        let red = match bd
            .query_row(
                "SELECT id FROM redes WHERE clase='personal' AND dueno=?",
                [p.id],
                |r| r.get::<_, i64>(0),
            )
            .optional()?
        {
            Some(n) => n,
            None => {
                bd.execute("INSERT INTO redes(nombre,clase,dueno,categoria,rango,creado) VALUES('Red personal','personal',?,?,'',?)",params![p.id,p.categoria,c.ahora])?;
                let n = bd.last_insert_rowid();
                bd.execute(
                    "UPDATE redes SET rango=? WHERE id=?",
                    params![
                        format!("10.{}.{}.0/24", 100 + n / 250 % 100, n % 250 + 1),
                        n
                    ],
                )?;
                n
            }
        };
        if let Some(f) = conectar(bd, id, uuid, red, "/24")? {
            return Ok(Some(f));
        }
    } else if !r.is_null() && r != "" && r != false && r != 0 {
        let red = r
            .as_i64()
            .or_else(|| r.as_str()?.parse().ok())
            .unwrap_or(-1);
        let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa red no existe.");
        let Some((dueno, clase, rango)) = bd
            .query_row(
                "SELECT dueno,clase,rango FROM redes WHERE id=?",
                [red],
                |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, String>(2)?,
                    ))
                },
            )
            .optional()?
        else {
            return Ok(Some(oculta()));
        };
        let centro = redes_centro::es(bd, red)?;
        if !(c
            .persona
            .accesible(bd, "red", &red.to_string(), Some(dueno))?
            || !centro && c.persona.rol >= Rol::Docente && c.persona.alcanza(bd, dueno)?)
        {
            return Ok(Some(oculta()));
        }
        if centro && !redes_centro::puede(bd, red, p.id)? {
            let nombre: String =
                bd.query_row("SELECT nombre FROM redes WHERE id=?", [red], |r| r.get(0))?;
            return Ok(Some(mal(&redes_centro::sin_compartir(&nombre))));
        }
        if clase == "personal" && dueno != p.id {
            return Ok(Some(mal(
                "Una red personal solo sirve para los escritorios de su dueño.",
            )));
        }
        if let Some(f) = conectar(bd, id, uuid, red, &rango)? {
            return Ok(Some(f));
        }
    }
    let recurso = &c.datos["recurso"];
    if !recurso.is_null() && recurso != "" && recurso != false && recurso != 0 {
        let Some(k) = recurso.as_str() else {
            return Ok(Some(mal("Revisa los recursos.")));
        };
        let activo = bd
            .query_row("SELECT activo FROM recursos WHERE id=?", [k], |r| {
                r.get::<_, bool>(0)
            })
            .optional()?;
        if activo.is_none()
            || c.persona.rol != Rol::Admin
                && !(activo == Some(true) && c.persona.accesible(bd, "recurso", k, None)?)
        {
            return Ok(Some(Cambio::fallo(
                StatusCode::NOT_FOUND,
                "Ese recurso no existe.",
            )));
        }
        if k == "memoria" {
            return Ok(Some(mal("La memoria no hace falta marcarla.")));
        }
        bd.execute("INSERT INTO usa(escritorio,recurso) VALUES(?,?)", [id, k])?;
    }
    Ok(None)
}

pub(super) fn mac(uuid: &str, red: &str) -> String {
    let h = sesion::sha256(&format!("{uuid}/{red}"));
    format!("52:54:01:{}:{}:{}", &h[..2], &h[2..4], &h[4..6])
}

pub(super) fn conectar(
    bd: &Connection,
    id: &str,
    uuid: &str,
    red: i64,
    rango: &str,
) -> Result<Option<Cambio>, Error> {
    use std::collections::BTreeSet;
    // La de un puente no reparte direcciones.
    if rango.is_empty() {
        bd.execute(
            "INSERT INTO tarjetas(escritorio,red,orden,numero,mac) VALUES(?,?,1,0,'')",
            params![id, red],
        )?;
        return Ok(None);
    }
    let bits = rango
        .rsplit_once('/')
        .ok_or("Rango no válido.")?
        .1
        .parse::<u32>()?;
    let n = 1i64
        .checked_shl(32u32.checked_sub(bits).ok_or("Máscara no válida.")?)
        .ok_or("Máscara no válida.")?;
    let red_texto = red.to_string();
    let mut numeros = BTreeSet::new();
    let mut usadas = BTreeSet::from(["52:54:01:00:00:01".to_string()]);
    let mut consulta=bd.prepare("SELECT t.numero,t.mac,e.uuid FROM tarjetas t JOIN escritorios e ON e.id=t.escritorio WHERE t.red=?")?;
    let mut filas = consulta.query([red])?;
    while let Some(r) = filas.next()? {
        numeros.insert(r.get::<_, i64>(0)?);
        let m: String = r.get(1)?;
        usadas.insert(if m.is_empty() {
            mac(&r.get::<_, String>(2)?, &red_texto)
        } else {
            m
        });
    }
    let Some(numero) = ((n / 3).min(100)..n - 2).find(|i| !numeros.contains(i)) else {
        return Ok(Some(conflicto("No quedan direcciones en esa red.")));
    };
    let mut otra = String::new();
    if usadas.contains(&mac(uuid, &red_texto)) {
        for k in 1.. {
            otra = mac(uuid, &format!("{red}/{k}"));
            if !usadas.contains(&otra) {
                break;
            }
        }
    }
    bd.execute(
        "INSERT INTO tarjetas(escritorio,red,orden,numero,mac) VALUES(?,?,1,?,?)",
        params![id, red, numero, otra],
    )?;
    Ok(None)
}

/// Hasta dónde puede llegar un solo despliegue de quien lo hace.
pub(super) fn reparto(
    c: &Contexto<'_>,
    escritorios: i64,
    personas: i64,
) -> Result<Option<Cambio>, Error> {
    let topes = cuota_personal(c.bd, c.persona)?;
    for (k, v, uno, varios) in [
        ("en_despliegue", escritorios, "escritorio", "escritorios"),
        ("gente_despliegue", personas, "persona", "personas"),
    ] {
        if let Some(max) = topes["cuota"][k].as_i64()
            && v > max
        {
            return Ok(Some(conflicto(&format!(
                "Serían {v} {} y tu máximo en cada despliegue es de {max}. Reparte menos o pide más a quien gestiona las cuentas.",
                if v == 1 { uno } else { varios }
            ))));
        }
    }
    Ok(None)
}

fn clase(
    c: &Contexto<'_>,
    id: &str,
    p: &Persona,
    grupo: &str,
    plantilla: &str,
) -> Result<Option<Cambio>, Error> {
    let bd = c.bd;
    let destino = format!("{}/{grupo}", p.categoria);
    let clase = format!("{destino}/{plantilla}");
    let autor = c.persona.id;
    let (n,g,ya):(i64,i64,bool)=bd.query_row("SELECT count(*),count(DISTINCT e.dueno),coalesce(max(e.dueno=?),0) FROM escritorios e JOIN despliegues d ON d.id=e.despliegue WHERE d.clase=? AND d.dueno=? AND d.borrando=0 AND e.estado NOT IN('papelera','desechando')",params![p.id,clase,autor],|r|Ok((r.get(0)?,r.get(1)?,r.get(2)?)))?;
    if let Some(f) = reparto(c, n + 1, g + i64::from(!ya))? {
        return Ok(Some(f));
    }
    let despliegue = if let Some(i) = bd
        .query_row(
            "SELECT id FROM despliegues WHERE clase=? AND dueno=? AND borrando=0",
            params![clase, autor],
            |r| r.get::<_, String>(0),
        )
        .optional()?
    {
        bd.execute(
            "DELETE FROM despliegue_para WHERE despliegue=? AND con='sin' AND valor=?",
            params![i, p.id.to_string()],
        )?;
        i
    } else {
        let i = clave();
        bd.execute(
            "INSERT INTO despliegues(id,nombre,dueno,categoria,creado,clase) VALUES(?,?,?,?,?,?)",
            params![i, grupo, autor, p.categoria, c.ahora, clase],
        )?;
        bd.execute(
            "INSERT INTO despliegue_para VALUES(?,'grupo',?)",
            [&i, &destino],
        )?;
        let mut d = c.datos.clone();
        if let Some(obj) = d.as_object_mut() {
            obj.retain(|k, _| {
                !matches!(
                    k.as_str(),
                    "nombres"
                        | "lista"
                        | "grupo"
                        | "nombre"
                        | "plantilla"
                        | "ram"
                        | "cpu"
                        | "red"
                        | "encender"
                        | "dueno"
                )
            });
        }
        bd.execute("INSERT INTO despliegue_piezas(id,despliegue,nombre,plantilla,ram,cpu,red,datos,creado) SELECT ?,?,nombre,plantilla,ram,cpu,red,?,? FROM escritorios WHERE id=?",params![clave(),i,d.to_string(),c.ahora,id])?;
        i
    };
    bd.execute("UPDATE escritorios SET despliegue=?1,pieza=(SELECT id FROM despliegue_piezas WHERE despliegue=?1 ORDER BY creado LIMIT 1) WHERE id=?2",params![despliegue,id])?;
    Ok(None)
}
