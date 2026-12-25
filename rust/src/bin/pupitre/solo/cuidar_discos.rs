//! Comprobar, reparar y compactar discos, con repaso nocturno. El original nunca se escribe: se trabaja sobre una copia bajada,
//! y lo nuevo solo se pone en su sitio cuando ya está comprobado, en una transacción.
use super::{cuidado_fondo::ProblemaVigia, escritorios, personas::conflicto, personas::mal, *};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;

mod faena;
mod qemu;
use super::{espacio, plantillas};
use std::collections::HashSet;

const CLAVE: &str = "cuidado_discos";

/// Lo que se ha elegido para el repaso. De fábrica comprueba de noche y no compacta.
fn ajustes(bd: &Connection) -> Result<Value, Error> {
    let mut x = json!({"comprobar":true,"compactar":false,"hora":"01:00","horas":4});
    let puestos = sesion::ajuste(bd, CLAVE)?;
    for k in ["comprobar", "compactar", "hora", "horas"] {
        if !puestos[k].is_null() {
            x[k] = puestos[k].clone();
        }
    }
    Ok(x)
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["cuidado", "discos"]) => Ruta::nueva(Rol::Admin, ver),
        (&Method::POST, ["cuidado", "discos"]) => Ruta::nueva(Rol::Admin, guardar),
        // El papel se mira dentro, después del alcance: quien no ve el escritorio recibe 404.
        (&Method::GET | &Method::HEAD, ["cuidado", "discos", _]) => {
            Ruta::nueva(Rol::Alumno, ver_uno)
        }
        (
            &Method::POST,
            [
                "cuidado",
                "discos",
                _,
                "comprobar" | "compactar" | "reparar" | "soltar",
            ],
        ) => Ruta::nueva(Rol::Alumno, pedir),
        (&Method::GET | &Method::HEAD, ["cuidado", "plantillas", _]) => {
            Ruta::nueva(Rol::Alumno, ver_plantilla)
        }
        (
            &Method::POST,
            [
                "cuidado",
                "plantillas",
                _,
                "comprobar" | "compactar" | "reparar",
            ],
        ) => Ruta::nueva(Rol::Alumno, pedir_plantilla),
        _ => return None,
    })
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let discos = c.motor.inventario()?;
    let lista = filas(
        c.bd,
        "SELECT e.id,s.cual,e.nombre,p.nombre dueno,e.estado,CASE s.cual WHEN 1 THEN e.volumen ELSE e.disco2 END volumen,
            coalesce(CASE WHEN c.generacion=e.generacion THEN c.resultado END,'') resultado,coalesce(c.nota,'') nota,
            coalesce(c.comprobado,0) comprobado,coalesce(c.compactado,0) compactado,coalesce(c.ganado,0) ganado,
            coalesce(CASE WHEN c.generacion=e.generacion THEN c.previsto END,-1) previsto,
            coalesce(c.haciendo,'') haciendo,coalesce(c.pedido,'') pedido
        FROM (SELECT id,1 cual FROM escritorios UNION ALL SELECT id,2 FROM escritorios WHERE disco2<>'') s
        JOIN escritorios e ON e.id=s.id JOIN personas p ON p.id=e.dueno
        LEFT JOIN cuidado_discos c ON c.escritorio=e.id AND c.cual=s.cual
        WHERE e.estado NOT IN('papelera','desechando') AND e.temporal=0 AND e.id NOT IN (SELECT escritorio FROM nodo_escritorios)
        ORDER BY e.nombre,p.nombre,e.id,s.cual",
        [],
    )?;
    let lista: Vec<_> = lista
        .into_iter()
        .map(|mut x| {
            let volumen = x.as_object_mut().and_then(|x| x.remove("volumen"));
            let disco = volumen.as_ref().and_then(Value::as_str);
            x["ocupado"] = json!(
                disco
                    .and_then(|v| discos.get(v))
                    .map_or(0, |d| d.medida.ocupado)
            );
            x
        })
        .collect();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ajustes":ajustes(c.bd)?,"disponible":qemu::disponible(),"discos":lista}),
        None,
    ))
}

/// Ni mientras se mueve a otro almacén ni con el suyo (o el de su base) sin montar.
fn sin_alcance(c: &Contexto<'_>, disco: &str) -> Option<Cambio> {
    if c.moviendo.iter().any(|v| v == disco) {
        return Some(conflicto(MOVIENDOSE));
    }
    c.motor.averia(disco).map(|e| conflicto(&e))
}
const MOVIENDOSE: &str = "Se está moviendo a otro almacén. Espera a que termine.";

/// Gestión y administración, cada cual en su alcance.
fn alcance(c: &Contexto<'_>, accion: &str) -> Result<Option<Cambio>, Error> {
    Ok(match escritorios::suyo(c, c.camino[2], accion)? {
        Err(f) => Some(f),
        Ok(_) if c.persona.rol < Rol::Gestor => Some(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Solo gestión y administración cuidan los discos.",
        )),
        Ok(_) => None,
    })
}

/// El disco principal de un escritorio, para su detalle.
fn ver_uno(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(f) = alcance(c, "ver")? {
        return Ok(f);
    }
    let id = c.camino[2];
    if nodos::de(c.bd, id)?.is_some() {
        return Ok(conflicto(nodos::AUN_NO));
    }
    let fila =
        c.bd.query_row(
            "SELECT volumen,estado,generacion FROM escritorios WHERE id=? AND temporal=0",
            [id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, i64>(2)?,
                ))
            },
        )
        .optional()?;
    let Some((volumen, estado, generacion)) = fila else {
        return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Ese disco no existe."));
    };
    let mut x =
        c.bd.query_row(
            &ficha_de("cuidado_discos", "escritorio"),
            params![id, generacion],
            leer_ficha,
        )
        .optional()?
        .unwrap_or_else(sin_ficha);
    let discos = c.motor.inventario()?;
    let disco = discos.get(&volumen);
    let base = base_de(c.motor, &volumen)?.is_some();
    x["estado"] = estado.into();
    x["disponible"] = qemu::disponible().into();
    x["ocupado"] = disco.map_or(0, |d| d.medida.ocupado).into();
    x["libre"] = c.motor.espacio_de(&volumen)?.1.into();
    x["base"] = base.into();
    // Lo que hace falta de sitio al compactar. Lo que ocupará suelto se mide al comprobarlo.
    x["sitio"] = espacio::peso(c.motor, &volumen, false)?.into();
    Ok(Cambio::json(StatusCode::OK, x, None))
}

/// Lo que se sabe de un disco: el resultado y lo previsto solo valen para el disco que se miró.
fn ficha_de(tabla: &str, clave: &str) -> String {
    format!(
        "SELECT CASE WHEN generacion=?2 THEN resultado ELSE '' END,nota,comprobado,
            CASE WHEN generacion=?2 THEN previsto ELSE -1 END,pedido,haciendo,
            CASE WHEN generacion=?2 THEN suelto_previsto ELSE -1 END FROM {tabla} WHERE {clave}=?1 AND cual=1"
    )
}
fn leer_ficha(r: &rusqlite::Row<'_>) -> rusqlite::Result<Value> {
    Ok(
        json!({"resultado":r.get::<_,String>(0)?,"nota":r.get::<_,String>(1)?,"comprobado":r.get::<_,f64>(2)?,
        "previsto":r.get::<_,i64>(3)?,"pedido":r.get::<_,String>(4)?,"haciendo":r.get::<_,String>(5)?,
        "sitio_suelto":r.get::<_,i64>(6)?}),
    )
}
fn sin_ficha() -> Value {
    json!({"resultado":"","nota":"","comprobado":0.,"previsto":-1,"pedido":"","haciendo":"","sitio_suelto":-1})
}

/// Los escritorios que se han soltado de su plantilla y siguen sin nada debajo. Al restaurarlos o volver a un punto de antes
/// vuelven a depender, y dejan de estar aquí.
pub(super) fn sueltos(bd: &Connection, m: &dyn Motor) -> Result<HashSet<String>, Error> {
    let l = filas(
        bd,
        "SELECT e.id,e.volumen FROM cuidado_discos c JOIN escritorios e ON e.id=c.escritorio
         WHERE c.cual=1 AND c.suelto=1 AND e.estado NOT IN('creando','restaurando')",
        [],
    )?;
    if l.is_empty() {
        return Ok(HashSet::new());
    }
    let discos = m.inventario()?;
    Ok(l.iter()
        .filter(|x| {
            x["volumen"]
                .as_str()
                .and_then(|v| discos.get(v))
                .is_some_and(|d| d.base.is_none())
        })
        .filter_map(|x| x["id"].as_str().map(str::to_owned))
        .collect())
}

/// En el estado del portal: cuáles están sueltos, y no contarlos entre los que usan su plantilla.
pub(super) fn marcar(bd: &Connection, m: &dyn Motor, res: &mut Value) -> Result<(), Error> {
    let sueltos = sueltos(bd, m)?;
    if sueltos.is_empty() {
        return Ok(());
    }
    let mut de = vec![];
    for e in res["escritorios"].as_array_mut().into_iter().flatten() {
        if e["id"].as_str().is_some_and(|i| sueltos.contains(i)) {
            e["suelto"] = true.into();
        }
    }
    let mut consulta =
        bd.prepare("SELECT plantilla FROM escritorios WHERE id=? AND estado<>'papelera'")?;
    for id in &sueltos {
        if let Some(p) = consulta
            .query_row([id], |r| r.get::<_, String>(0))
            .optional()?
        {
            de.push(p);
        }
    }
    for t in res["plantillas"].as_array_mut().into_iter().flatten() {
        let fuera = de.iter().filter(|p| t["id"] == p.as_str()).count() as i64;
        if fuera > 0 {
            t["usos"] = (t["usos"].as_i64().unwrap_or(0) - fuera).max(0).into();
        }
    }
    Ok(())
}

/// Cuántos escritorios necesitan ese disco (el suyo o un punto cuelga de él) y si hay algo más que lo use.
fn dependientes(
    bd: &Connection,
    m: &dyn Motor,
    id: &str,
    volumen: &str,
) -> Result<(usize, bool), Error> {
    let discos = m.inventario()?;
    let cuelga = |v: &str| {
        let mut actual = discos.get(v).and_then(|d| d.base.as_deref());
        for _ in 0..8 {
            match actual {
                Some(b) if b == volumen => return true,
                Some(b) => actual = discos.get(b).and_then(|d| d.base.as_deref()),
                None => break,
            }
        }
        false
    };
    let mut quienes = HashSet::new();
    for x in filas(
        bd,
        "SELECT id,volumen FROM escritorios UNION ALL SELECT id,disco2 FROM escritorios
         UNION ALL SELECT escritorio,volumen FROM puntos",
        [],
    )? {
        if x["volumen"].as_str().is_some_and(cuelga) {
            quienes.insert(x["id"].as_str().unwrap_or_default().to_owned());
        }
    }
    // Los que se están haciendo todavía no tienen disco.
    for x in filas(
        bd,
        "SELECT id FROM escritorios WHERE plantilla=? AND estado IN('creando','restaurando')",
        [id],
    )? {
        quienes.insert(x["id"].as_str().unwrap_or_default().to_owned());
    }
    let otros = discos.keys().any(|v| cuelga(v)) || faena::referencias(bd, volumen)? != 1;
    Ok((quienes.len(), otros))
}

struct Plantilla {
    nombre: String,
    volumen: String,
    version: i64,
    estado: String,
}
/// Gestión y administración, con su alcance: quien no puede ver la plantilla recibe 404.
fn plantilla(c: &Contexto<'_>) -> Result<Result<Plantilla, Cambio>, Error> {
    let id = c.camino[2];
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa plantilla no está disponible.");
    let fila =
        c.bd.query_row(
            "SELECT nombre,volumen,version,estado,dueno FROM plantillas
             WHERE id=? AND id<>'sin-plantilla' AND estado NOT IN('papelera','convertida')",
            [id],
            |r| {
                let p = Plantilla {
                    nombre: r.get(0)?,
                    volumen: r.get(1)?,
                    version: r.get(2)?,
                    estado: r.get(3)?,
                };
                Ok((p, r.get::<_, Option<i64>>(4)?))
            },
        )
        .optional()?;
    let Some((p, dueno)) = fila else {
        return Ok(Err(oculta()));
    };
    let gobierna = plantillas::gobierna(c.bd, c.persona, id, dueno)?;
    if !gobierna && !c.persona.accesible(c.bd, "plantilla", id, dueno)? {
        return Ok(Err(oculta()));
    }
    Ok(if gobierna && c.persona.rol >= Rol::Gestor {
        Ok(p)
    } else {
        Err(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Solo gestión y administración cuidan los discos.",
        ))
    })
}

fn ver_plantilla(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let p = match plantilla(c)? {
        Ok(p) => p,
        Err(f) => return Ok(f),
    };
    let id = c.camino[2];
    let mut x =
        c.bd.query_row(
            &ficha_de("cuidado_plantillas", "plantilla"),
            params![id, p.version],
            leer_ficha,
        )
        .optional()?
        .unwrap_or_else(sin_ficha);
    let (dependen, otros) = dependientes(c.bd, c.motor, id, &p.volumen)?;
    let discos = c.motor.inventario()?;
    x["estado"] = p.estado.into();
    x["disponible"] = qemu::disponible().into();
    x["ocupado"] = discos
        .get(&p.volumen)
        .map_or(0, |d| d.medida.ocupado)
        .into();
    x["libre"] = c.motor.espacio_de(&p.volumen)?.1.into();
    x["sitio"] = espacio::peso(c.motor, &p.volumen, false)?.into();
    x["dependen"] = dependen.into();
    x["compartida"] = otros.into();
    x["fabrica"] = motor::de_fabrica(&p.volumen).into();
    Ok(Cambio::json(StatusCode::OK, x, None))
}

fn pedir_plantilla(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let p = match plantilla(c)? {
        Ok(p) => p,
        Err(f) => return Ok(f),
    };
    let (id, accion) = (c.camino[2], c.camino[3]);
    if !qemu::disponible() {
        return Ok(conflicto("Falta «qemu-img» en el servidor."));
    }
    if let Some(f) = sin_alcance(c, &p.volumen) {
        return Ok(f);
    }
    if p.estado != "lista" {
        return Ok(conflicto(
            "La plantilla se está guardando. Espera a que termine.",
        ));
    }
    let (resultado, en_curso): (String, bool) = c
        .bd
        .query_row(
            "SELECT CASE WHEN generacion=?2 THEN resultado ELSE '' END,pedido<>'' OR haciendo<>'' FROM cuidado_plantillas
             WHERE plantilla=?1 AND cual=1",
            params![id, p.version],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?
        .unwrap_or_default();
    if en_curso {
        return Ok(conflicto(
            "Ese disco ya está en la lista. Espera a que termine.",
        ));
    }
    if accion != "comprobar" {
        if motor::de_fabrica(&p.volumen) {
            return Ok(conflicto(
                "La plantilla de fábrica solo se puede comprobar.",
            ));
        }
        let (dependen, otros) = dependientes(c.bd, c.motor, id, &p.volumen)?;
        if dependen > 0 {
            return Ok(conflicto(&match dependen {
                1 => "Depende de ella 1 escritorio: su disco solo se puede comprobar.".to_owned(),
                n => format!("Dependen de ella {n} escritorios: su disco solo se puede comprobar."),
            }));
        }
        if otros {
            return Ok(conflicto(
                "Su disco lo usa también otra plantilla o copia: solo se puede comprobar.",
            ));
        }
        if accion == "reparar" {
            if resultado != "danado" {
                return Ok(conflicto(
                    "Solo se repara un disco dañado. Compruébalo antes.",
                ));
            }
            if c.datos["confirmar"] != true {
                return Ok(conflicto(
                    "Reparar puede perder archivos de dentro. Confírmalo.",
                ));
            }
        }
        if !espacio::cabe(c.motor, &p.volumen, false)? {
            return Ok(conflicto("No queda sitio para preparar el disco nuevo."));
        }
    }
    c.bd.execute(
        "INSERT INTO cuidado_plantillas(plantilla,cual,generacion,pedido) VALUES(?1,1,?2,?3)
         ON CONFLICT(plantilla,cual) DO UPDATE SET pedido=?3,nota=''",
        params![id, p.version, accion],
    )?;
    let verbo = match accion {
        "comprobar" => "Manda comprobar",
        "compactar" => "Manda compactar",
        _ => "Manda reparar",
    };
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(format!("{verbo} el disco de la plantilla «{}»", p.nombre)),
    ))
}

/// Mientras se cuida su disco no se copia, cambia ni elimina.
pub(super) fn plantilla_ocupada(bd: &Connection, id: &str) -> Result<Option<Cambio>, Error> {
    Ok(bd
        .prepare(
            "SELECT 1 FROM cuidado_plantillas WHERE plantilla=? AND (pedido<>'' OR haciendo<>'')",
        )?
        .exists([id])?
        .then(|| conflicto("Se está cuidando su disco. Espera a que termine.")))
}

/// La capa de la que cuelga. La cabecera manda; el almacén, si no se pueden leer los bytes.
fn base_de(m: &dyn Motor, volumen: &str) -> Result<Option<String>, Error> {
    Ok(match m.contenido(volumen)? {
        Some(d) => d.base,
        None => m.inventario()?.remove(volumen).and_then(|d| d.base),
    })
}

fn guardar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let hora = d["hora"]
        .as_str()
        .filter(|h| h.len() == 5 && chrono::NaiveTime::parse_from_str(h, "%H:%M").is_ok());
    let horas = d["horas"].as_u64().filter(|n| (1..=12).contains(n));
    let (Some(comprobar), Some(compactar), Some(hora), Some(horas)) = (
        d["comprobar"].as_bool(),
        d["compactar"].as_bool(),
        hora,
        horas,
    ) else {
        return Ok(mal(
            "Revisa la hora (como 01:00) y las horas seguidas, de 1 a 12.",
        ));
    };
    let x = json!({"comprobar":comprobar,"compactar":compactar,"hora":hora,"horas":horas});
    cuidado::guardar_ajuste(c.bd, CLAVE, &x)?;
    Ok(Cambio::bien("Cambia el repaso nocturno de los discos"))
}

/// Deja pedido el trabajo. Lo hace quien cuida los discos, que vuelve a mirarlo todo en ese momento.
fn pedir(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(f) = alcance(c, "cambiar")? {
        return Ok(f);
    }
    let (id, accion) = (c.camino[2], c.camino[3]);
    let cual = c.datos["cual"].as_i64().unwrap_or(1);
    if nodos::de(c.bd, id)?.is_some() {
        return Ok(conflicto(nodos::AUN_NO));
    }
    if !qemu::disponible() {
        return Ok(conflicto("Falta «qemu-img» en el servidor."));
    }
    let fila = c
        .bd
        .query_row(
            "SELECT e.nombre,p.nombre,e.estado,e.generacion,e.disco2<>'',e.volumen FROM escritorios e JOIN personas p ON p.id=e.dueno
             WHERE e.id=? AND e.estado NOT IN('papelera','desechando') AND e.temporal=0
             AND e.id NOT IN (SELECT escritorio FROM nodo_escritorios)",
            [id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, i64>(3)?,
                    r.get::<_, bool>(4)?,
                    r.get::<_, String>(5)?,
                ))
            },
        )
        .optional()?;
    let Some((nombre, dueno, estado, generacion, _, volumen)) =
        fila.filter(|f| cual == 1 || cual == 2 && f.4)
    else {
        return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Ese disco no existe."));
    };
    if let Some(f) = escritorios::ocupado(&estado) {
        return Ok(f);
    }
    // Con la memoria guardada, su disco no se toca: cargarla sobre otro lo estropearía.
    match estado.as_str() {
        "suspendido" => return Ok(conflicto(suspender::SUSPENDIDO)),
        "suspendiendo" => return Ok(conflicto(escritorios::OCUPADO)),
        _ => {}
    }
    if !matches!(estado.as_str(), "apagado" | "error") {
        return Ok(conflicto(
            "Para el escritorio antes: con la máquina encendida su disco no se toca.",
        ));
    }
    let disco = if cual == 1 {
        volumen.clone()
    } else {
        c.bd.query_row("SELECT disco2 FROM escritorios WHERE id=?", [id], |r| {
            r.get(0)
        })?
    };
    if let Some(f) = sin_alcance(c, &disco) {
        return Ok(f);
    }
    if cual != 1 && accion != "comprobar" {
        return Ok(conflicto("El segundo disco solo se puede comprobar."));
    }
    let (resultado, en_curso): (String, bool) = c
        .bd
        .query_row(
            "SELECT CASE WHEN generacion=?3 THEN resultado ELSE '' END,pedido<>'' OR haciendo<>'' FROM cuidado_discos
             WHERE escritorio=?1 AND cual=?2",
            params![id, cual, generacion],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?
        .unwrap_or_default();
    if en_curso {
        return Ok(conflicto(
            "Ese disco ya está en la lista. Espera a que termine.",
        ));
    }
    if accion == "reparar" {
        if resultado != "danado" {
            return Ok(conflicto(
                "Solo se repara un disco dañado. Compruébalo antes.",
            ));
        }
        if c.datos["confirmar"] != true {
            return Ok(conflicto(
                "Reparar puede perder archivos de dentro. Confírmalo.",
            ));
        }
    }
    if accion == "soltar" && base_de(c.motor, &volumen)?.is_none() {
        return Ok(conflicto("Este disco ya no depende de ninguna plantilla."));
    }
    // Al soltarlo se sabe lo que ocupará si se ha comprobado; si no, como poco lo que ocupa toda la cadena.
    let cabe = match accion {
        "comprobar" => true,
        "soltar" => {
            let medido: i64 = c
                .bd
                .query_row(
                    "SELECT suelto_previsto FROM cuidado_discos WHERE escritorio=? AND cual=1 AND generacion=?",
                    params![id, generacion],
                    |r| r.get(0),
                )
                .optional()?
                .unwrap_or(-1);
            let falta = if medido >= 0 {
                medido
            } else {
                let discos = c.motor.inventario()?;
                let mut suma = 0i64;
                let mut actual = Some(volumen.clone());
                for _ in 0..8 {
                    let Some(d) = actual.and_then(|v| discos.get(&v)) else {
                        break;
                    };
                    suma = suma.saturating_add(d.medida.ocupado);
                    actual = d.base.clone();
                }
                suma
            };
            espacio::caben_bytes(c.motor, &volumen, falta)?
        }
        _ => espacio::cabe(c.motor, &volumen, false)?,
    };
    if !cabe {
        return Ok(conflicto("No queda sitio para preparar el disco nuevo."));
    }
    c.bd.execute(
        "INSERT INTO cuidado_discos(escritorio,cual,generacion,pedido) VALUES(?1,?2,?3,?4)
         ON CONFLICT(escritorio,cual) DO UPDATE SET pedido=?4,nota=''",
        params![id, cual, generacion, accion],
    )?;
    let verbo = match accion {
        "comprobar" => "Manda comprobar",
        "compactar" => "Manda compactar",
        "soltar" => "Manda soltar de su plantilla",
        _ => "Manda reparar",
    };
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"ok":true}),
        Some(format!("{verbo} el disco de «{nombre}» de {dueno}")),
    ))
}

/// Un solo problema para todos los dañados: así llega un solo correo.
pub(super) fn problema(bd: &Connection) -> Option<ProblemaVigia> {
    let nombres = bd
        .prepare(
            "SELECT DISTINCT '«'||e.nombre||'» de '||p.nombre FROM cuidado_discos c
             JOIN escritorios e ON e.id=c.escritorio AND e.generacion=c.generacion JOIN personas p ON p.id=e.dueno
             WHERE c.resultado='danado' AND e.estado NOT IN('papelera','desechando')
             UNION SELECT 'la plantilla «'||t.nombre||'»' FROM cuidado_plantillas c
             JOIN plantillas t ON t.id=c.plantilla AND t.version=c.generacion
             WHERE c.resultado='danado' AND t.estado='lista' ORDER BY 1",
        )
        .and_then(|mut s| {
            s.query_map([], |r| r.get::<_, String>(0))?
                .collect::<rusqlite::Result<Vec<_>>>()
        })
        .ok()?;
    let mut lista = nombres
        .iter()
        .take(5)
        .cloned()
        .collect::<Vec<_>>()
        .join(", ");
    if nombres.len() > 5 {
        lista.push('…');
    }
    let texto = match nombres.len() {
        0 => return None,
        1 => format!("Hay un disco dañado: {lista}."),
        n => format!("Hay {n} discos dañados: {lista}."),
    };
    Some(ProblemaVigia {
        clave: "disco_danado",
        nivel: "mal",
        texto,
        hacer: "Repáralo en «Cuidar el disco», en el escritorio o en la plantilla.",
        espera: 0,
        correo: true,
    })
}

/// Al arrancar no hay nada a medias: se quitan las copias de trabajo y lo que quedó pedido.
pub(super) fn preparar(bd: &mut Escritor, datos: &Path) -> Result<(), Error> {
    let _ = std::fs::remove_dir_all(datos.join(faena::CARPETA));
    bd.a_la_vez(|t| {
        t.execute(
            "UPDATE cuidado_discos SET nota='Se interrumpió. El disco no se ha perdido.' WHERE haciendo<>''",
            [],
        )?;
        t.execute("UPDATE cuidado_discos SET pedido='',haciendo=''", [])?;
        t.execute(
            "UPDATE cuidado_plantillas SET nota='Se interrumpió. El disco no se ha perdido.' WHERE haciendo<>''",
            [],
        )?;
        t.execute("UPDATE cuidado_plantillas SET pedido='',haciendo=''", [])?;
        Ok(())
    })
}
