//! Comprobar, reparar y compactar discos, con repaso nocturno. El original nunca se escribe: se trabaja sobre una copia bajada,
//! y lo nuevo solo se pone en su sitio cuando ya está comprobado, en una transacción.
use super::{cuidado_fondo::ProblemaVigia, escritorios, personas::conflicto, personas::mal, *};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;

mod faena;
mod qemu;
use super::espacio;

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
        WHERE e.estado NOT IN('papelera','desechando') AND e.temporal=0 ORDER BY e.nombre,p.nombre,e.id,s.cual",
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
    let mut x = c
        .bd
        .query_row(
            "SELECT CASE WHEN generacion=?2 THEN resultado ELSE '' END,nota,comprobado,
                CASE WHEN generacion=?2 THEN previsto ELSE -1 END,pedido,haciendo
             FROM cuidado_discos WHERE escritorio=?1 AND cual=1",
            params![id, generacion],
            |r| {
                Ok(json!({"resultado":r.get::<_,String>(0)?,"nota":r.get::<_,String>(1)?,
                    "comprobado":r.get::<_,f64>(2)?,"previsto":r.get::<_,i64>(3)?,
                    "pedido":r.get::<_,String>(4)?,"haciendo":r.get::<_,String>(5)?}))
            },
        )
        .optional()?
        .unwrap_or_else(|| json!({"resultado":"","nota":"","comprobado":0.,"previsto":-1,"pedido":"","haciendo":""}));
    let discos = c.motor.inventario()?;
    let disco = discos.get(&volumen);
    let base = base_de(c.motor, &volumen)?.is_some();
    x["estado"] = estado.into();
    x["disponible"] = qemu::disponible().into();
    x["ocupado"] = disco.map_or(0, |d| d.medida.ocupado).into();
    x["libre"] = c.motor.espacio()?.1.into();
    x["base"] = base.into();
    // Lo que hace falta de sitio: el disco nuevo y, al soltarlo, también lo que hoy pone la plantilla.
    x["sitio"] = espacio::peso(c.motor, &volumen, false)?.into();
    x["sitio_suelto"] = espacio::peso(c.motor, &volumen, true)?.into();
    Ok(Cambio::json(StatusCode::OK, x, None))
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
    if !qemu::disponible() {
        return Ok(conflicto("Falta «qemu-img» en el servidor."));
    }
    let fila = c
        .bd
        .query_row(
            "SELECT e.nombre,p.nombre,e.estado,e.generacion,e.disco2<>'',e.volumen FROM escritorios e JOIN personas p ON p.id=e.dueno
             WHERE e.id=? AND e.estado NOT IN('papelera','desechando') AND e.temporal=0",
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
    if !matches!(estado.as_str(), "apagado" | "error") {
        return Ok(conflicto(
            "Para el escritorio antes: con la máquina encendida su disco no se toca.",
        ));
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
    if accion != "comprobar" && !espacio::cabe(c.motor, &volumen, accion == "soltar")? {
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
             WHERE c.resultado='danado' AND e.estado NOT IN('papelera','desechando') ORDER BY 1",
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
        1 => format!("El disco de un escritorio está dañado: {lista}."),
        n => format!("Hay {n} escritorios con el disco dañado: {lista}."),
    };
    Some(ProblemaVigia {
        clave: "disco_danado",
        nivel: "mal",
        texto,
        hacer: "En «Almacenamiento», «Estado de los discos», puedes repararlo.",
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
        Ok(())
    })
}
