//! Alcance y restricciones antes de cambiar un escritorio.
use super::*;
use personas::conflicto;
use rusqlite::OptionalExtension;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::POST, ["entregas", "maquinas", id, "devolver"])
            if sesion::consultas::codigo(id) =>
        {
            Some(Ruta::nueva(
                Rol::Docente,
                crear::entregas::devolver::devolver,
            ))
        }
        (&Method::POST, ["entregas"]) => Some(Ruta::nueva(
            Rol::Docente,
            crear::entregas::peticiones::guardar,
        )),
        (&Method::POST, ["entregas", id, "editar"]) if sesion::consultas::codigo(id) => Some(
            Ruta::nueva(Rol::Docente, crear::entregas::peticiones::guardar),
        ),
        (&Method::POST, ["entregas", "ajustes"]) => {
            Some(Ruta::nueva(Rol::Admin, crear::entregas::ajustes))
        }
        (&Method::DELETE, ["entregas", id]) if sesion::consultas::codigo(id) => {
            Some(Ruta::nueva(Rol::Docente, crear::entregas::quitar))
        }
        (&Method::DELETE, ["entregas", "maquinas", id])
        | (&Method::POST, ["entregas", "maquinas", id, "abrir"])
            if sesion::consultas::codigo(id) =>
        {
            Some(Ruta::nueva(Rol::Docente, crear::entregas::maquina))
        }
        (&Method::GET | &Method::HEAD, ["medios", id]) | (&Method::POST, ["medios", id, _])
            if !id.is_empty() =>
        {
            Some(Ruta::nueva(Rol::Docente, |c| {
                equipo::medios::gestionar(c, false)
            }))
        }
        (&Method::DELETE, ["medios", id]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Docente, |c| {
                equipo::medios::gestionar(c, true)
            }))
        }
        (&Method::POST, ["escritorios"]) => Some(Ruta::nueva(Rol::Alumno, crear::alta)),
        (&Method::POST, ["discos", id, "ampliar"]) if !id.is_empty() => {
            Some(Ruta::nueva(Rol::Docente, gestionar))
        }
        (&Method::GET | &Method::HEAD, ["discos", id])
        | (&Method::POST, ["discos", id, "puntos" | "automaticos" | "liberar"])
        | (&Method::DELETE, ["discos", id, "puntos", _])
        | (&Method::POST, ["discos", id, "puntos", _, "volver"])
        | (&Method::DELETE, ["escritorios", id])
        | (
            &Method::POST,
            [
                "escritorios",
                id,
                "apagar" | "forzar" | "reiniciar" | "reset" | "encender" | "restaurar",
            ],
        ) if !id.is_empty() => Some(Ruta::nueva(Rol::Alumno, gestionar)),
        _ => None,
    }
}

pub(super) fn examen(c: &Contexto<'_>, id: &str) -> Result<Option<Cambio>, Error> {
    limite_examen(c, id, true, false)
}

pub(super) fn limite_examen(
    c: &Contexto<'_>,
    id: &str,
    cambia: bool,
    ver: bool,
) -> Result<Option<Cambio>, Error> {
    let puesto =
        c.bd.query_row(
            "SELECT x.titulo,u.fase FROM examen_puestos u JOIN examenes x ON x.id=u.examen
      WHERE u.escritorio=? AND (u.fase<>'hecho' OR u.bloqueado=1) ORDER BY u.fase='hecho' LIMIT 1",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )
        .optional()?;
    if let Some((titulo,fase))=puesto{
        if !ver && c.persona.rol==Rol::Alumno && fase!="dentro" {
            let fin=if fase=="cerrando"{"Se está guardando tu trabajo."}else{"Podrás volver a entrar cuando tu docente desbloquee el escritorio."};
            return Ok(Some(conflicto(&format!("El examen «{titulo}» ha terminado. {fin}"))));
        }
        if cambia && fase!="hecho" {
            return Ok(Some(conflicto(&format!("Este escritorio está en el examen «{titulo}». Se podrá cambiar cuando acabe."))));
        }
    }else if c.persona.rol==Rol::Alumno && let Some(titulo)=c.bd.query_row("SELECT x.titulo FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.persona=? AND u.fase<>'hecho' AND NOT coalesce(json_extract(x.permite,'$.otros'),0) LIMIT 1",[c.persona.id],|r|r.get::<_,String>(0)).optional()?{
        return Ok(Some(conflicto(&format!("Durante el examen «{titulo}» solo puedes usar el escritorio del examen."))));
    }
    Ok(None)
}

fn dado() -> Cambio {
    Cambio::fallo(
        StatusCode::FORBIDDEN,
        "Este escritorio te lo ha dado tu docente: solo se puede eliminar desde su cuenta.",
    )
}

pub(super) struct Ficha {
    pub nombre: String,
    pub dueno: i64,
    pub creador: Option<i64>,
    pub estado: String,
    pub usuario: String,
    pub categoria: String,
}

/// El escritorio, si esa persona puede hacer «accion» con él.
pub(super) fn suyo(
    c: &Contexto<'_>,
    id: &str,
    accion: &str,
) -> Result<Result<Ficha, Cambio>, Error> {
    let p = c.persona;
    let oculto = || Cambio::fallo(StatusCode::NOT_FOUND, "Ese escritorio no existe.");
    let Some((nombre,dueno,creador,estado,usuario,categoria,despliegue))=c.bd.query_row(
        "SELECT e.nombre,e.dueno,e.creador,e.estado,p.usuario,p.categoria,coalesce(e.despliegue,'') FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND e.estado<>'papelera'",[id],
        |r|Ok((r.get::<_,String>(0)?,r.get::<_,i64>(1)?,r.get::<_,Option<i64>>(2)?,r.get::<_,String>(3)?,r.get::<_,String>(4)?,r.get::<_,String>(5)?,r.get::<_,String>(6)?))).optional()? else{return Ok(Err(oculto()))};
    let docente=p.rol>=Rol::Docente && !despliegue.is_empty() && c.bd.prepare("SELECT 1 FROM despliegues WHERE id=?1 AND dueno=?2 UNION ALL SELECT 1 FROM codocentes WHERE despliegue=?1 AND persona=?2")?.exists(params![despliegue,p.id])?;
    if !(p.alcanza(c.bd, dueno)? || p.rol == Rol::Docente && docente) {
        return Ok(Err(oculto()));
    }
    if dueno==p.id && !despliegue.is_empty() && !docente && p.rol!=Rol::Admin
        && let Some((visible,local,restaurable))=c.bd.query_row("SELECT d.visible AND NOT EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno),
        d.categoria=?2 AND NOT EXISTS(SELECT 1 FROM escritorios b JOIN personas q ON q.id=b.dueno WHERE b.despliegue=d.id AND q.categoria<>?2),d.restaurable
        FROM escritorios e JOIN despliegues d ON d.id=e.despliegue WHERE e.id=?1",params![id,p.categoria],|r|Ok((r.get::<_,bool>(0)?,r.get::<_,bool>(1)?,r.get::<_,bool>(2)?))).optional()?
        && !(p.rol==Rol::Gestor && local){
        if !visible{return Ok(Err(oculto()))}
        if accion=="borrar"{return Ok(Err(dado()))}
        if accion=="restaurar" && !restaurable{return Ok(Err(Cambio::fallo(StatusCode::FORBIDDEN,"Tu docente no permite restaurar este escritorio.")))}
    }
    if let Some(fallo) = limite_examen(
        c,
        id,
        matches!(accion, "borrar" | "restaurar" | "cambiar"),
        accion == "ver",
    )? {
        return Ok(Err(fallo));
    }
    Ok(Ok(Ficha {
        nombre,
        dueno,
        creador,
        estado,
        usuario,
        categoria,
    }))
}

fn gestionar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let p = c.persona;
    let disco = c.camino[0] == "discos";
    let accion = if disco {
        match c.camino.len() {
            2 => "ver",
            5 => "restaurar",
            _ => "cambiar",
        }
    } else {
        c.camino.get(2).copied().unwrap_or("borrar")
    };
    let Ficha {
        nombre,
        dueno,
        creador,
        estado,
        usuario,
        categoria,
    } = match suyo(c, id, accion)? {
        Ok(x) => x,
        Err(f) => return Ok(f),
    };
    if accion == "borrar" && p.rol == Rol::Alumno && creador != Some(p.id) {
        return Ok(dado());
    }
    if disco || accion == "restaurar" {
        return discos::gestionar(c, &estado, &nombre, &usuario);
    }
    if let Some(fallo) = ocupado(&estado) {
        return Ok(fallo);
    }
    if accion != "borrar" {
        return ordenar(c, accion, &estado, &nombre, &usuario);
    }
    borrar(c, id, &nombre, dueno, &categoria)?;
    Ok(Cambio::bien(&format!("Elimina «{nombre}» de {usuario}")))
}

/// A la papelera, si en su categoría se conserva algo. Si no, para siempre.
pub(super) fn borrar(
    c: &mut Contexto<'_>,
    id: &str,
    nombre: &str,
    dueno: i64,
    categoria: &str,
) -> Result<(), Error> {
    if papelera::tirar(
        c,
        id,
        nombre,
        Some(dueno),
        categoria,
        papelera::Baja::Escritorio,
    )? {
        llevar(c.bd, c.motor, id, c.ahora)?;
    } else {
        c.bd.execute(
            "UPDATE escritorios SET estado='borrando',aviso='' WHERE id=?",
            [id],
        )?;
    }
    Ok(())
}

pub(super) fn llevar(
    bd: &Connection,
    m: &mut dyn Motor,
    id: &str,
    ahora: f64,
) -> Result<(), Error> {
    let uuid: String = bd.query_row("SELECT uuid FROM escritorios WHERE id=?", [id], |r| {
        r.get(0)
    })?;
    m.apagar(&uuid)?;
    bajas::soltar_reservas(bd, id, ahora)?;
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![ahora, id],
    )?;
    bd.execute(
        "UPDATE escritorios SET estado='papelera',encendido=NULL,aviso='' WHERE id=?",
        [id],
    )?;
    enchufes::soltar(bd, id)?;
    Ok(())
}

pub(super) fn ocupado(estado: &str) -> Option<Cambio> {
    matches!(
        estado,
        "creando" | "restaurando" | "borrando" | "guardando" | "copiando" | "desechando"
    )
    .then(|| conflicto("El escritorio está ocupado. Espera a que termine."))
}

// En mantenimiento por categoría cuenta el dueño, no quien pulsa «Iniciar».
fn mantenimiento(bd: &Connection, id: &str) -> Result<Option<&'static str>, Error> {
    let ajuste = sesion::ajuste(bd, "mantenimiento")?;
    if ajuste["global"] == true {
        return Ok(Some(
            "Pupitre está en mantenimiento: ahora no se pueden iniciar escritorios.",
        ));
    }
    if let Some(categorias) = ajuste["categorias"].as_array().filter(|v| !v.is_empty()) {
        let (admin,categoria):(bool,String)=bd.query_row(
            "SELECT p.rol='admin',p.categoria FROM escritorios e JOIN personas p ON e.dueno=p.id WHERE e.id=?",
            [id],|r|Ok((r.get(0)?,r.get(1)?)))?;
        if !admin && categorias.iter().any(|v| v == &categoria) {
            return Ok(Some(
                "Su categoría está en mantenimiento: ahora no se pueden iniciar sus escritorios.",
            ));
        }
    }
    Ok(None)
}

pub(super) fn intentar(c: &mut Contexto<'_>, id: &str) -> Result<(), Error> {
    if let Some(aviso) = mantenimiento(c.bd, id)? {
        let mensaje = encendido::permitir(c, id)?.unwrap_or_else(|| aviso.to_owned());
        c.bd.execute(
            "UPDATE escritorios SET aviso=? WHERE id=?",
            params![mensaje, id],
        )?;
        Ok(())
    } else {
        encendido::intentar(c, id)
    }
}

pub(super) fn ordenar(
    c: &mut Contexto<'_>,
    accion: &str,
    estado: &str,
    nombre: &str,
    usuario: &str,
) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let (uuid, temporal): (String, bool) = c.bd.query_row(
        "SELECT uuid,temporal FROM escritorios WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let verbo = match accion {
        "encender" => {
            if estado == "apagando" {
                return Ok(conflicto(
                    "El escritorio se está parando. Espera a que termine para iniciarlo.",
                ));
            }
            if !matches!(estado, "listo" | "arrancando") {
                if let Some(aviso) = mantenimiento(c.bd, id)? {
                    if let Some(m) = encendido::permitir(c, id)? {
                        return Ok(conflicto(&m));
                    }
                    return Ok(Cambio::fallo(StatusCode::SERVICE_UNAVAILABLE, aviso));
                }
                if let Some(m) = encendido::iniciar(c, id)? {
                    return Ok(conflicto(&m));
                }
            }
            "Inicia"
        }
        "apagar" | "forzar" => {
            let forzar = accion == "forzar";
            if estado != "apagado" {
                if forzar {
                    c.motor.forzar(&uuid)?
                } else {
                    c.motor.apagar(&uuid)?
                }
                if temporal {
                    c.bd.execute(
                        "UPDATE escritorios SET estado='apagando',aviso='' WHERE id=?",
                        [id],
                    )?;
                    temporales::revisar(c.bd, c.motor, c.ahora, temporales::Paso::Aviso)?;
                } else if c.motor.en_marcha().contains(&uuid) {
                    c.bd.execute(
                        "UPDATE escritorios SET estado='apagando',aviso='' WHERE id=?",
                        [id],
                    )?;
                } else {
                    c.bd.execute(
                        "UPDATE escritorios SET estado='apagado',aviso='' WHERE id=?",
                        [id],
                    )?;
                    enchufes::soltar(c.bd, id)?;
                    c.bd.execute(
                        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
                        params![c.ahora, id],
                    )?;
                }
            }
            if forzar {
                "Fuerza la parada de"
            } else {
                "Para"
            }
        }
        "reiniciar" | "reset" => {
            if estado != "listo" {
                return Ok(conflicto(
                    "Solo se puede reiniciar un escritorio encendido.",
                ));
            }
            c.motor.reiniciar(&uuid, accion == "reset")?;
            c.bd.execute(
                "UPDATE escritorios SET aviso='',tocado=? WHERE id=?",
                params![c.ahora, id],
            )?;
            if accion == "reset" {
                "Fuerza el reinicio de"
            } else {
                "Reinicia"
            }
        }
        _ => return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Acción desconocida.")),
    };
    Ok(Cambio::bien(&format!("{verbo} «{nombre}» de {usuario}")))
}
