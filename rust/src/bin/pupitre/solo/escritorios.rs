//! Alcance y restricciones antes de cambiar un escritorio.
use super::*;
use personas::conflicto;
use rusqlite::OptionalExtension;

fn examen(c: &Contexto<'_>, id: &str) -> Result<Option<Cambio>, Error> {
    let puesto =
        c.bd.query_row(
            "SELECT x.titulo,u.fase FROM examen_puestos u JOIN examenes x ON x.id=u.examen
      WHERE u.escritorio=? AND (u.fase<>'hecho' OR u.bloqueado=1) ORDER BY u.fase='hecho' LIMIT 1",
            [id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )
        .optional()?;
    if let Some((titulo,fase))=puesto{
        if c.persona.rol==Rol::Alumno && fase!="dentro" {
            let fin=if fase=="cerrando"{"Se está guardando tu trabajo."}else{"Podrás volver a entrar cuando tu docente desbloquee el escritorio."};
            return Ok(Some(conflicto(&format!("El examen «{titulo}» ha terminado. {fin}"))));
        }
        if fase!="hecho" {
            return Ok(Some(conflicto(&format!("Este escritorio está en el examen «{titulo}». Se podrá cambiar cuando acabe."))));
        }
    }else if c.persona.rol==Rol::Alumno && let Some(titulo)=c.bd.query_row("SELECT x.titulo FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.persona=? AND u.fase<>'hecho' AND NOT coalesce(json_extract(x.permite,'$.otros'),0) LIMIT 1",[c.persona.id],|r|r.get::<_,String>(0)).optional()?{
        return Ok(Some(conflicto(&format!("Durante el examen «{titulo}» solo puedes usar el escritorio del examen."))));
    }
    Ok(None)
}

pub(super) fn borrar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let p = c.persona;
    let oculto = || Cambio::fallo(StatusCode::NOT_FOUND, "Ese escritorio no existe.");
    let dado = || {
        Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Este escritorio te lo ha dado tu docente: solo se puede eliminar desde su cuenta.",
        )
    };
    let Some((nombre,dueno,creador,estado,usuario,categoria,despliegue))=c.bd.query_row(
        "SELECT e.nombre,e.dueno,e.creador,e.estado,p.usuario,p.categoria,coalesce(e.despliegue,'') FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=? AND e.estado<>'papelera'",[id],
        |r|Ok((r.get::<_,String>(0)?,r.get::<_,i64>(1)?,r.get::<_,Option<i64>>(2)?,r.get::<_,String>(3)?,r.get::<_,String>(4)?,r.get::<_,String>(5)?,r.get::<_,String>(6)?))).optional()? else{return Ok(oculto())};
    let docente=p.rol>=Rol::Docente && !despliegue.is_empty() && c.bd.prepare("SELECT 1 FROM despliegues WHERE id=?1 AND dueno=?2 UNION ALL SELECT 1 FROM codocentes WHERE despliegue=?1 AND persona=?2")?.exists(params![despliegue,p.id])?;
    if !(p.alcanza(c.bd, dueno)? || p.rol == Rol::Docente && docente) {
        return Ok(oculto());
    }
    if dueno==p.id && !despliegue.is_empty() && !docente && p.rol!=Rol::Admin
        && let Some((visible,local))=c.bd.query_row("SELECT d.visible AND NOT EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno),
        d.categoria=?2 AND NOT EXISTS(SELECT 1 FROM escritorios b JOIN personas q ON q.id=b.dueno WHERE b.despliegue=d.id AND q.categoria<>?2)
        FROM escritorios e JOIN despliegues d ON d.id=e.despliegue WHERE e.id=?1",params![id,p.categoria],|r|Ok((r.get::<_,bool>(0)?,r.get::<_,bool>(1)?))).optional()?
        && !(p.rol==Rol::Gestor && local){
        return Ok(if visible {dado()}else{oculto()});
    }
    if let Some(fallo) = examen(c, id)? {
        return Ok(fallo);
    }
    if p.rol == Rol::Alumno && creador != Some(p.id) {
        return Ok(dado());
    }
    if matches!(
        estado.as_str(),
        "creando" | "restaurando" | "borrando" | "guardando" | "copiando" | "desechando"
    ) {
        return Ok(conflicto(
            "El escritorio está ocupado. Espera a que termine.",
        ));
    }
    let aj = sesion::ajuste(c.bd, "papelera")?;
    let horas = aj["categorias"][&categoria]
        .as_u64()
        .or_else(|| aj["horas"].as_u64())
        .unwrap_or(168);
    if horas == 0 {
        c.bd.execute(
            "UPDATE escritorios SET estado='borrando',aviso='' WHERE id=?",
            [id],
        )?;
    } else {
        c.bd.execute("INSERT OR REPLACE INTO papelera(tipo,objeto,nombre,dueno,quien,quien_nombre,cuando,caduca) SELECT 'escritorio',?1,?2,?3,id,nombre,?4,?5 FROM personas WHERE id=?6",params![id,nombre,dueno,c.ahora,c.ahora+horas as f64*3600.,p.id])?;
        llevar(c.bd, c.motor, id, c.ahora)?;
    }
    Ok(Cambio::bien(&format!("Elimina «{nombre}» de {usuario}")))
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
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![ahora, id],
    )?;
    bd.execute(
        "UPDATE escritorios SET estado='papelera',aviso='' WHERE id=?",
        [id],
    )?;
    Ok(())
}
