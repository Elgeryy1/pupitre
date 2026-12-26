//! Plantillas, sus versiones y los escritorios que salen de ellas o se eliminan con ellas.
use super::*;
use personas::{conflicto, mal};
use pupitre::permisos;
use rusqlite::OptionalExtension;
use sesion::consultas::filas;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let rol = match (m, camino) {
        (&Method::DELETE, ["plantillas", id])
        | (&Method::GET | &Method::HEAD, ["plantillas", id, "detalle"])
        | (&Method::POST, ["plantillas", id, "borrar" | "editar" | "compartir"])
            if !id.is_empty() =>
        {
            Rol::Docente
        }
        (&Method::POST, ["plantillas", id, "convertir" | "abrir"]) if !id.is_empty() => {
            Rol::Docente
        }
        (&Method::POST, ["plantillas", id, "duplicar"]) if !id.is_empty() => {
            return Some(Ruta::nueva(Rol::Docente, duplicar));
        }
        (&Method::POST, ["discos", id, "publicar"]) if !id.is_empty() => {
            return Some(Ruta::nueva(Rol::Docente, publicar));
        }
        (&Method::POST, ["plantillas", id, "dueno"]) if !id.is_empty() => Rol::Gestor,
        _ => return None,
    };
    Some(Ruta::nueva(rol, gestionar))
}

/// Editar, compartir o borrar: quien la hizo, administración o la gestión de su categoría.
pub(super) fn gobierna(
    bd: &Connection,
    p: &Persona,
    id: &str,
    dueno: Option<i64>,
) -> Result<bool, Error> {
    Ok(id != "sin-plantilla"
        && (p.rol == Rol::Admin
            || p.rol >= Rol::Docente && dueno == Some(p.id)
            || p.rol == Rol::Gestor && dueno.map_or(Ok(false), |d| p.alcanza(bd, d))?))
}

fn gestionar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let p = c.persona;
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa plantilla no está disponible.");
    let Some(t)=filas(c.bd,"SELECT t.id,t.nombre,t.detalle,t.activa,t.dueno,t.estado,t.volumen,p.nombre dueno_nombre,p.categoria
        FROM plantillas t LEFT JOIN personas p ON p.id=t.dueno WHERE t.id=? AND t.id<>'sin-plantilla' AND t.estado NOT IN('papelera','convertida')",[id])?.pop() else{return Ok(oculta())};
    if !gobierna(c.bd, p, id, t["dueno"].as_i64())? {
        return Ok(oculta());
    }
    let accion = c.camino.get(2).copied().unwrap_or("borrar");
    if accion != "detalle" && t["estado"] != "lista" {
        return Ok(conflicto(
            "La plantilla se está guardando. Espera a que termine.",
        ));
    }
    let nombre = t["nombre"].as_str().ok_or("Plantilla sin nombre")?;
    if matches!(accion, "convertir" | "abrir" | "borrar")
        && let Some(f) = cuidar_discos::plantilla_ocupada(c.bd, id)?
    {
        return Ok(f);
    }
    let cosa = quitado::Cosa {
        tipo: "plantilla",
        id,
        nombre,
        dueno: t["dueno"].as_i64(),
    };
    let antes = match accion {
        "compartir" | "dueno" => quitado::tienen(c.bd, &cosa)?,
        _ => Default::default(),
    };
    let res = match accion {
        "editar" => editar(c, &t),
        "dueno" => traspasar(c, &t, nombre),
        "convertir" | "abrir" => escritorio(c, nombre, accion == "abrir"),
        "compartir" => match permisos::compartir_en(c.bd, p, "plantilla", id, &c.datos["lista"]) {
            Ok(()) => Ok(Cambio::bien(&format!(
                "Cambia con quién se comparte la plantilla «{nombre}»"
            ))),
            Err(permisos::Error::Problema(m, s)) => Ok(Cambio::fallo(StatusCode::from_u16(s)?, m)),
            Err(permisos::Error::Base(e)) => Err(e.into()),
        },
        _ => usos(c, &t, nombre, accion == "detalle"),
    }?;
    if matches!(accion, "compartir" | "dueno") {
        let dueno =
            c.bd.query_row("SELECT dueno FROM plantillas WHERE id=?", [id], |r| {
                r.get(0)
            })?;
        let cambia = quitado::Cambia {
            antes,
            ..Default::default()
        };
        quitado::avisar(c, &quitado::Cosa { dueno, ..cosa }, cambia)?;
    }
    Ok(res)
}

fn editar(c: &Contexto<'_>, t: &Value) -> Result<Cambio, Error> {
    let d = c.datos;
    let campo =
        |k: &str, n: &str, max| claves::texto(if d.get(k).is_some() { d } else { t }, k, n, max);
    let nombre = match campo("nombre", "el nombre de la plantilla", 40) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let detalle = if d
        .get("detalle")
        .unwrap_or(&t["detalle"])
        .as_str()
        .is_some_and(|s| s.trim().is_empty())
    {
        String::new()
    } else {
        match campo("detalle", "la descripción", 140) {
            Ok(s) => s,
            Err(m) => return Ok(mal(&m)),
        }
    };
    let antes = t["activa"] == 1;
    let activa = match d.get("activa") {
        None => antes,
        Some(Value::Bool(b)) => *b,
        _ => return Ok(mal("Petición no válida.")),
    };
    if let Some(f) = redes_centro::poner_plantilla(c, c.camino[1])? {
        return Ok(f);
    }
    c.bd.execute(
        "UPDATE plantillas SET nombre=?,detalle=?,activa=? WHERE id=?",
        params![nombre, detalle, activa, c.camino[1]],
    )?;
    let verbo = if antes == activa {
        "Cambia"
    } else if activa {
        "Muestra"
    } else {
        "Oculta"
    };
    Ok(Cambio::bien(&format!("{verbo} la plantilla «{nombre}»")))
}

fn traspasar(c: &Contexto<'_>, t: &Value, nombre: &str) -> Result<Cambio, Error> {
    let error = || mal("Elige a alguien que pueda tener plantillas.");
    let Some(id) = c.datos["dueno"].as_i64() else {
        return Ok(error());
    };
    let Some((usuario,categoria))=c.bd.query_row("SELECT usuario,categoria FROM personas WHERE id=? AND rol IN('admin','gestor','docente')",[id],|r|Ok((r.get::<_,String>(0)?,r.get::<_,String>(1)?))).optional()? else{return Ok(error())};
    if !c.persona.alcanza(c.bd, id)? {
        return Ok(error());
    }
    c.bd.execute(
        "UPDATE plantillas SET dueno=? WHERE id=?",
        params![id, c.camino[1]],
    )?;
    if !t["categoria"].is_null() && t["categoria"] != categoria {
        c.bd.execute(
            "DELETE FROM compartido WHERE tipo='plantilla' AND objeto=?",
            [c.camino[1]],
        )?;
    }
    Ok(Cambio::bien(&format!(
        "Pasa la plantilla «{nombre}» a {usuario}"
    )))
}

pub(super) fn despliegues(c: &Contexto<'_>, id: &str) -> Result<(Vec<String>, usize), Error> {
    let p = c.persona;
    let mut nombres = vec![];
    let mut otros = 0;
    let mut consulta=c.bd.prepare("SELECT d.nombre,d.dueno=?2 OR EXISTS(SELECT 1 FROM codocentes WHERE despliegue=d.id AND persona=?2),
        d.categoria=?3 AND NOT EXISTS(SELECT 1 FROM escritorios e JOIN personas q ON q.id=e.dueno WHERE e.despliegue=d.id AND q.categoria<>?3)
        FROM despliegues d WHERE borrando=0 AND EXISTS(SELECT 1 FROM despliegue_piezas WHERE despliegue=d.id AND plantilla=?1) ORDER BY d.nombre")?;
    let mut filas = consulta.query(params![id, p.id, p.categoria])?;
    while let Some(r) = filas.next()? {
        if p.rol == Rol::Admin
            || r.get::<_, Option<bool>>(1)?.unwrap_or(false)
            || p.rol == Rol::Gestor && r.get::<_, bool>(2)?
        {
            nombres.push(r.get(0)?)
        } else {
            otros += 1
        }
    }
    Ok((nombres, otros))
}

/// Un despliegue sin su plantilla no puede dar más escritorios. vistos: de cuántos se ha avisado ya. Sin él, no vale con avisar.
fn sin_despliegues((lista, ajenos): (&[String], usize), vistos: Option<u64>) -> Option<Cambio> {
    if ajenos > 0 {
        return Some(conflicto(&if ajenos == 1 {
            "La necesita 1 despliegue de otra persona. Puedes ocultarla.".into()
        } else {
            format!("La necesitan {ajenos} despliegues de otras personas. Puedes ocultarla.")
        }));
    }
    if lista.len() as u64 == vistos.unwrap_or(0) {
        return None;
    }
    if lista.is_empty() {
        return Some(conflicto(
            "Ya no la usa ningún despliegue. Vuelve a intentarlo.",
        ));
    }
    let sujeto = if lista.len() == 1 {
        "La usa el despliegue"
    } else {
        "La usan los despliegues"
    };
    let nombres = lista
        .iter()
        .take(5)
        .map(|s| format!("«{s}»"))
        .collect::<Vec<_>>()
        .join(", ");
    let fin = if vistos.is_none() {
        "Quítala antes de ahí."
    } else {
        "Revisa cuáles y vuelve a intentarlo."
    };
    Some(conflicto(&format!(
        "{sujeto} {nombres}: sin ella no podrán dar más escritorios. {fin}"
    )))
}

fn usos(c: &mut Contexto<'_>, t: &Value, nombre: &str, detalle: bool) -> Result<Cambio, Error> {
    let id = c.camino[1];
    if !detalle && id == "debian13xfce" {
        return Ok(conflicto(
            "La plantilla de fábrica no se puede eliminar. Puedes ocultarla.",
        ));
    }
    let (donde, mut args) = c.persona.alcance("p");
    args.push(id.to_owned().into());
    let mut visibles = vec![];
    let (mut otros, mut tirados) = (0, 0);
    // Los soltados salieron de ella pero no dependen: se quedan como están.
    let sueltos = cuidar_discos::sueltos(c.bd, c.motor)?;
    let mut aparte = 0;
    let sql=format!("SELECT e.id,e.nombre,e.dueno,e.estado,e.version,p.nombre dueno_nombre,p.grupo,p.categoria,({donde}) visible
        FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.plantilla=? ORDER BY p.grupo,p.nombre");
    for mut e in filas(c.bd, &sql, rusqlite::params_from_iter(args))? {
        if e["id"].as_str().is_some_and(|i| sueltos.contains(i)) {
            aparte += usize::from(e["visible"] == 1);
        } else if matches!(e["estado"].as_str(), Some("papelera" | "desechando")) {
            tirados += 1
        } else if e["visible"] == 1 {
            if let Some(obj) = e.as_object_mut() {
                obj.remove("visible");
                if detalle {
                    obj.remove("categoria");
                }
            }
            visibles.push(e)
        } else {
            otros += 1
        }
    }
    let (lista, ajenos) = despliegues(c, id)?;
    let categoria = t["categoria"].as_str().unwrap_or(&c.persona.categoria);
    if detalle {
        let iguales = c
            .bd
            .prepare("SELECT nombre FROM plantillas WHERE volumen=? AND id<>? AND estado='lista'")?
            .query_map(params![t["volumen"].as_str(), id], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?;
        let discos = c.motor.inventario()?;
        let medida = t["volumen"]
            .as_str()
            .and_then(|v| discos.get(v))
            .map(|d| &d.medida);
        let mut x = json!({"compartido":permisos::compartido_con(c.bd,"plantilla",id)?,"escritorios":visibles,
            "otros":otros,"papelera":tirados,"despliegues":lista,"despliegues_otros":ajenos,"iguales":iguales,"ocupado":medida.map_or(0,|m|m.ocupado),"capacidad":medida.map_or(0,|m|m.capacidad),
            "dueno_nombre":t["dueno_nombre"],"horas":papelera::horas(c.bd,categoria)?});
        if aparte > 0 {
            x["sueltos"] = aparte.into();
        }
        return Ok(Cambio::json(StatusCode::OK, x, None));
    }
    if otros > 0 {
        return Ok(conflicto(&format!(
            "La usan {otros} escritorios de personas que no gestionas."
        )));
    }
    let n = visibles.len();
    if c.datos
        .get("arrastrar")
        .map_or(n != 0, |v| v.as_u64() != Some(n as u64))
    {
        return Ok(conflicto(
            "Hay escritorios que usan esta plantilla. Revisa cuáles y vuelve a intentarlo.",
        ));
    }
    let vistos = match c.datos.get("despliegues") {
        None => Some(0),
        Some(v) if v.is_null() => None,
        Some(v) => Some(v.as_u64().unwrap_or(u64::MAX)),
    };
    if let Some(f) = sin_despliegues((&lista, ajenos), vistos) {
        return Ok(f);
    }
    for e in &visibles {
        if let Some(f) = escritorios::ocupado(e["estado"].as_str().ok_or("Falta estado")?) {
            return Ok(f);
        }
        if let Some(f) = escritorios::examen(c, e["id"].as_str().ok_or("Falta escritorio")?)? {
            return Ok(f);
        }
    }
    let cosa = quitado::Cosa {
        tipo: "plantilla",
        id,
        nombre,
        dueno: t["dueno"].as_i64(),
    };
    let mut cambia = quitado::Cambia {
        antes: quitado::tienen(c.bd, &cosa)?,
        borrada: true,
        ..Default::default()
    };
    for e in &visibles {
        if let (Some(dueno), Some(n)) = (e["dueno"].as_i64(), e["nombre"].as_str()) {
            cambia.suyos.entry(dueno).or_default().push(n.into());
        }
    }
    papelera::tirar(
        c,
        id,
        nombre,
        t["dueno"].as_i64(),
        categoria,
        papelera::Baja::Plantilla,
    )?;
    c.bd.execute("UPDATE plantillas SET estado='papelera' WHERE id=?", [id])?;
    for e in visibles {
        let i = e["id"].as_str().ok_or("Falta escritorio")?;
        papelera::tirar(
            c,
            i,
            e["nombre"].as_str().ok_or("Falta nombre")?,
            e["dueno"].as_i64(),
            e["categoria"].as_str().ok_or("Falta categoría")?,
            papelera::Baja::ConPlantilla(id),
        )?;
        escritorios::llevar(c.bd, c.motor, i, c.ahora)?;
    }
    quitado::avisar(c, &cosa, cambia)?;
    let mas = if n == 0 {
        String::new()
    } else {
        format!(" y {n} escritorios")
    };
    Ok(Cambio::bien(&format!(
        "Elimina la plantilla «{nombre}»{mas}"
    )))
}

/// Comparten el disco, que no cambia nunca: publicar una versión en una de las dos crea otro.
fn duplicar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (bd, p, id) = (c.bd, c.persona, c.camino[1]);
    let ficha = bd
        .query_row(
            "SELECT nombre,dueno FROM plantillas WHERE id=? AND estado='lista' AND activa=1",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, Option<i64>>(1)?)),
        )
        .optional()?;
    let Some((antes, dueno)) = ficha else {
        return Ok(mal("Elige una plantilla disponible."));
    };
    if !p.accesible(bd, "plantilla", id, dueno)? {
        return Ok(mal("Elige una plantilla disponible."));
    }
    if let Some(f) = cuidar_discos::plantilla_ocupada(bd, id)? {
        return Ok(f);
    }
    let nombre = match claves::texto(c.datos, "nombre", "el nombre de la plantilla", 40) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    if p.rol != Rol::Admin {
        let grupo: String = bd.query_row("SELECT grupo FROM personas WHERE id=?", [p.id], |r| {
            r.get(0)
        })?;
        for (quien, lim, uso, _) in crear::topes(c, p, &grupo, true)? {
            let clase = ("plantillas", "plantilla", "plantillas");
            if let Some(f) = crear::agotado(c, p, (quien.as_deref(), &lim, &uso), clase)? {
                return Ok(f);
            }
        }
    }
    if espacio::lleno(c.motor)? {
        return Ok(Cambio::fallo(
            StatusCode::INSUFFICIENT_STORAGE,
            espacio::LLENO,
        ));
    }
    let nueva = crear::clave();
    bd.execute(
        "INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno,equipo,nvram,windows)
        SELECT ?1,?2,detalle,volumen,'lista',?3,?4,equipo,nvram,windows FROM plantillas WHERE id=?5",
        params![nueva, nombre, c.ahora, p.id, id],
    )?;
    if minimas::es(bd, id)? {
        minimas::marcar(bd, &nueva)?;
    }
    arbol::nacida(bd, &nueva, id)?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":nueva}),
        Some(format!("Duplica la plantilla «{antes}» como «{nombre}»")),
    ))
}

/// «Abrir» da un escritorio para preparar otra versión. «Convertir» deja el disco de la plantilla debajo del nuevo, escondido.
fn escritorio(c: &mut Contexto<'_>, nombre: &str, abrir: bool) -> Result<Cambio, Error> {
    let (bd, d, id) = (c.bd, c.datos, c.camino[1]);
    let numero = |k: &str, serie: i64| d.get(k).map_or(Some(serie), Value::as_i64);
    let serie = if minimas::es(bd, id)? { 512 } else { 2048 };
    let (Some(ram), Some(cpu @ 1..=4)) = (numero("ram", serie), numero("cpu", 2)) else {
        return Ok(mal("Revisa la memoria y los procesadores."));
    };
    if !minimas::vale(bd, id, ram)? {
        return Ok(mal("Revisa la memoria y los procesadores."));
    };
    if abrir {
        if bd.prepare("SELECT 1 FROM escritorios WHERE edita=? AND dueno=? AND estado NOT IN('papelera','desechando')")?.exists(params![id, c.persona.id])? {
            return Ok(conflicto("Ya tienes un escritorio para cambiar esta plantilla. Está en «Escritorios»."));
        }
    } else {
        if id == "debian13xfce" {
            return Ok(conflicto("La plantilla de fábrica no se puede convertir."));
        }
        let sueltos = cuidar_discos::sueltos(bd, c.motor)?;
        let suyos = filas(bd, "SELECT id FROM escritorios WHERE plantilla=?", [id])?;
        if suyos
            .iter()
            .any(|x| !x["id"].as_str().is_some_and(|i| sueltos.contains(i)))
        {
            return Ok(conflicto(
                "Hay escritorios que usan esta plantilla, quizá en la papelera. No se puede convertir.",
            ));
        }
        let (lista, ajenos) = despliegues(c, id)?;
        if let Some(f) = sin_despliegues((&lista, ajenos), None) {
            return Ok(f);
        }
    }
    let titulo = if abrir {
        format!("Cambios: {nombre}").chars().take(40).collect()
    } else {
        nombre.to_owned()
    };
    let titulo = match claves::texto(
        &json!({"nombre":titulo}),
        "nombre",
        "el nombre del escritorio",
        40,
    ) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let nuevo = crear::Nuevo {
        nombre: &titulo,
        dueno: c.persona.id,
        plantilla: id,
        ram,
        cpu,
        red: "internet",
        // Python cuenta aquí el tamaño pedido aunque el disco salga de la plantilla.
        gb: if d["so"].as_str().is_some_and(|s| !s.is_empty()) {
            d["disco_gb"].as_i64().unwrap_or(0)
        } else {
            0
        },
        encender: abrir,
    };
    let (e, _) = match crear::poner(c, &nuevo)? {
        Ok(x) => x,
        Err(f) => return Ok(f),
    };
    let que = if abrir {
        bd.execute("UPDATE escritorios SET edita=? WHERE id=?", [id, &e])?;
        format!("Abre la plantilla «{nombre}» para cambiarla")
    } else {
        bd.execute("UPDATE plantillas SET estado='convertida' WHERE id=?", [id])?;
        format!("Convierte la plantilla «{nombre}» en escritorio")
    };
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":e}),
        Some(que),
    ))
}

pub(super) const SIN_PREPARAR: &str = "Antes de guardarlo como plantilla hay que preparar este Windows: ábrelo y haz doble clic en «Preparar este Windows», en el CD.";
pub(super) const INTERRUMPIDO: &str = "Se interrumpió el guardado de la plantilla.";
pub(super) const NO_PARA: &str = "El escritorio no se ha apagado a tiempo.";
pub(super) const ELIMINADA: &str =
    "La plantilla se ha eliminado mientras tanto. La versión no se ha publicado.";

/// Lo que falta para que un escritorio pase a ser una plantilla o una versión. Los nombres se eligen al pedirlo: cada intento usa los mismos.
#[derive(Clone)]
pub struct Guardado {
    plantilla: String,
    /// La fila se ha creado para esto, en «guardando».
    nueva: bool,
    volumen: String,
    nvram: String,
}
impl Guardado {
    pub(super) fn nuevo(m: &dyn Motor, plantilla: &str, nueva: bool, vars: bool) -> Self {
        let de = format!("{}-plantilla-{plantilla}", m.prefijo());
        let azar = || format!("{:08x}", rand::random::<u32>());
        Self {
            plantilla: plantilla.into(),
            nueva,
            volumen: if nueva {
                format!("{de}.qcow2")
            } else {
                format!("{de}-{}.qcow2", azar())
            },
            nvram: if vars {
                format!("{de}-{}-vars.fd", azar())
            } else {
                String::new()
            },
        }
    }
    pub(super) fn volumen(&self) -> &str {
        &self.volumen
    }
    pub(super) fn no_para(&self) -> String {
        let que = if self.nueva {
            "La plantilla no se ha guardado."
        } else {
            "La versión no se ha publicado."
        };
        format!("{NO_PARA} {que}")
    }
    /// Una plantilla que no ha llegado a tener disco se va. Una versión no ha tocado la suya.
    pub(super) fn deshacer(&self, bd: &Connection, m: &dyn Motor) -> Result<(), Error> {
        let sigue = "SELECT 1 FROM plantillas WHERE id=? AND estado='guardando'";
        if self.nueva && bd.prepare(sigue)?.exists([&self.plantilla])? {
            papelera::quitar_plantilla(bd, m, &self.plantilla, &self.volumen, "")?;
        }
        Ok(())
    }
}

/// Lo que se va a copiar: su disco y sus variables UEFI.
pub(super) fn origen(bd: &Connection, id: &str) -> Result<(String, String), Error> {
    Ok(bd.query_row(
        "SELECT volumen,coalesce(nvram,'') FROM escritorios WHERE id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?)),
    )?)
}

/// Con el motor simulado queda hecho al momento. Con el real lo hace una faena y el estado dice que falta.
pub(super) fn guardar(c: &mut Contexto<'_>, id: &str, g: Guardado) -> Result<(), Error> {
    if !c.motor.tarda() {
        return terminar(c.bd, c.motor, id, &g, c.ahora);
    }
    c.bd.execute(
        "UPDATE escritorios SET estado='guardando',aviso='',encendido=NULL WHERE id=?",
        [id],
    )?;
    let (que, encender) = (central::Que::Plantilla(g), false);
    c.motor.encargar(id, central::Encargo { que, encender });
    Ok(())
}

/// Quita la identidad, para, copia y apunta. Con el motor real se repite entera hasta que está todo hecho.
pub(super) fn terminar(
    bd: &Connection,
    m: &mut dyn Motor,
    id: &str,
    g: &Guardado,
    ahora: f64,
) -> Result<(), Error> {
    let estado = if g.nueva { "guardando" } else { "lista" };
    let x = filas(bd, "SELECT t.volumen antes,coalesce(t.nvram,'') nvram_antes,e.uuid,e.volumen,e.so,e.firmware,e.tpm,e.disco_bus,
        e.tarjeta_red,e.video,coalesce(e.nvram,'') nvram,coalesce(e.visores,'') visores
        FROM escritorios e JOIN plantillas t ON t.id=? AND t.estado=? WHERE e.id=?", [g.plantilla.as_str(), estado, id])?.pop();
    let x = x.ok_or(ELIMINADA)?;
    let campo = |k: &str| x[k].as_str().unwrap_or_default();
    let windows = campo("so").starts_with("win");
    if windows || campo("so").is_empty() {
        m.sin_identidad(campo("uuid"), windows)?;
    }
    discos::parar(bd, m, id, ahora, false)?;
    m.copiar_disco(campo("volumen"), &g.volumen)?;
    if !g.nvram.is_empty() {
        m.copiar_vars(campo("nvram"), &g.nvram)?;
    }
    let mut equipo = json!({});
    for k in ["so", "firmware", "tpm", "disco_bus", "tarjeta_red", "video"] {
        equipo[k] = x[k].clone();
    }
    let visores = match (windows, campo("visores")) {
        (false, _) => "",
        (_, "") => {
            r#"{"navegador":true,"programa":true,"rdp":false,"pantallas":1,"rdp_usuario":""}"#
        }
        (_, v) => v,
    };
    bd.execute(
        "UPDATE plantillas SET estado='lista',volumen=?,version=version+?,equipo=?,nvram=?,windows=? WHERE id=?",
        params![g.volumen, !g.nueva, equipo.to_string(), g.nvram, visores, g.plantilla],
    )?;
    if !g.nueva {
        papelera::soltar_nvram(bd, campo("nvram_antes"))?;
        // La anterior espera en la cola hasta que no quede ningún escritorio ni punto encima.
        if m.propio(campo("antes")) {
            bd.execute(
                "INSERT OR IGNORE INTO sobrantes VALUES(?)",
                [campo("antes")],
            )?;
        }
        bd.execute("UPDATE escritorios SET tocado=NULL WHERE id=?", [id])?;
    }
    Ok(())
}

/// Lo del escritorio pasa a un disco completo y la plantilla cambia a él de una vez. Lo ya creado sigue en la versión anterior.
pub(super) fn publicar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (bd, id) = (c.bd, c.camino[1]);
    let e = match escritorios::suyo(c, id, "cambiar")? {
        Ok(e) => e,
        Err(f) => return Ok(f),
    };
    let x = filas(bd, "SELECT t.id,t.nombre,t.dueno,e.uuid,e.volumen,coalesce(e.so,'') LIKE 'win%' es_windows,coalesce(e.nvram,'')<>'' vars,coalesce(e.windows,'') windows
        FROM escritorios e JOIN plantillas t ON t.id=e.edita AND t.estado='lista' WHERE e.id=?", [id])?.pop();
    let campo = |x: &Value, k: &str| x[k].as_str().unwrap_or_default().to_owned();
    let Some(x) = x else {
        return Ok(sin_plantilla());
    };
    let t = campo(&x, "id");
    if !gobierna(bd, c.persona, &t, x["dueno"].as_i64())? {
        return Ok(sin_plantilla());
    }
    // La versión nueva es un disco completo.
    if !espacio::cabe(c.motor, &campo(&x, "volumen"), true)? {
        return Ok(conflicto(espacio::NO_QUEDA));
    }
    if let Some(f) = en_obra(c, &e.estado, &campo(&x, "uuid")) {
        return Ok(f);
    }
    if e.estado != "listo" {
        return Ok(conflicto(
            "Inicia el escritorio antes de publicar los cambios.",
        ));
    }
    let hecho = Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(format!(
            "Publica una versión nueva de la plantilla «{}»",
            campo(&x, "nombre")
        )),
    );
    let windows = x["es_windows"] == 1;
    if windows && x["windows"] != "preparado" {
        // Se acepta y falla después: el escritorio sigue encendido y dice por qué.
        bd.execute(
            "UPDATE escritorios SET aviso=?,tocado=? WHERE id=?",
            params![SIN_PREPARAR, c.ahora, id],
        )?;
        // Mientras se guardaba no contaba como encendido: es otro uso.
        bd.execute(
            "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
            params![c.ahora, id],
        )?;
        encendido::abrir_uso(bd, id, c.ahora)?;
        return Ok(hecho);
    }
    if nodos::de(c.bd, id)?.is_some() {
        return Ok(conflicto(nodos::AUN_NO));
    }
    if windows && c.motor.tarda() {
        return Ok(conflicto(central::SIN_WINDOWS));
    }
    guardar(c, id, Guardado::nuevo(c.motor, &t, false, x["vars"] == 1))?;
    Ok(hecho)
}

/// A medias de algo, o con una orden que aún no ha salido hacia libvirt.
pub(super) fn en_obra(c: &Contexto<'_>, estado: &str, uuid: &str) -> Option<Cambio> {
    if estado == "suspendido" {
        return Some(conflicto(suspender::SUSPENDIDO));
    }
    let ya = c.motor.tarda() && c.motor.ocupado(uuid);
    escritorios::ocupado(if ya { "guardando" } else { estado })
}

fn sin_plantilla() -> Cambio {
    Cambio::fallo(
        StatusCode::NOT_FOUND,
        "La plantilla que se iba a cambiar ya no está disponible.",
    )
}

/// Una caída a mitad de guardar: la plantilla sin terminar se quita y el escritorio vuelve a estar disponible.
/// El disco a medias ya estaba en la cola de sobrantes.
pub(super) fn retomar(bd: &Connection, m: &dyn Motor, ahora: f64) -> Result<(), Error> {
    quitar(bd, m, "'guardando','borrando'")?;
    let vivos = m.en_marcha()?;
    for e in filas(
        bd,
        "SELECT id,uuid FROM escritorios WHERE estado='guardando'",
        [],
    )? {
        let vivo = e["uuid"].as_str().is_some_and(|u| vivos.contains(u));
        bd.execute(
            "UPDATE escritorios SET estado=CASE WHEN ?1 THEN 'listo' ELSE 'apagado' END,tocado=CASE WHEN ?1 THEN ?2 ELSE tocado END,
            encendido=CASE WHEN ?1 THEN ?2 END,aviso=?4 WHERE id=?3",
            params![vivo, ahora, e["id"].as_str(), INTERRUMPIDO],
        )?;
        if !vivo {
            enchufes::soltar(bd, e["id"].as_str().unwrap_or_default())?;
            bd.execute(
                "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
                params![ahora, e["id"].as_str()],
            )?;
        }
    }
    Ok(())
}

/// Una plantilla convertida se va cuando ya no queda ningún escritorio hecho con ella.
pub(super) fn convertidas(bd: &Connection, m: &dyn Motor) -> Result<(), Error> {
    quitar(bd, m, "'convertida'")
}

fn quitar(bd: &Connection, m: &dyn Motor, estados: &'static str) -> Result<(), Error> {
    let sql = format!(
        "SELECT id,volumen,coalesce(nvram,'') nvram FROM plantillas t WHERE estado IN({estados}) AND NOT EXISTS(SELECT 1 FROM escritorios WHERE plantilla=t.id)"
    );
    for t in filas(bd, &sql, [])? {
        let campo = |k: &str| t[k].as_str().unwrap_or_default();
        papelera::quitar_plantilla(bd, m, campo("id"), campo("volumen"), campo("nvram"))?;
    }
    Ok(())
}
