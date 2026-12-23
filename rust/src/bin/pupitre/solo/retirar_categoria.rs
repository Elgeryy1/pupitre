use super::*;
use personas::{conflicto, mal};

pub(super) fn solicitar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let cat = c.camino[1];
    if let Some(f) = grupos::comprobar(c, cat)? {
        return Ok(f);
    }
    if cat == "general" {
        return Ok(conflicto("La categoría inicial no se puede eliminar."));
    }
    if c.persona.categoria == cat {
        return Ok(conflicto(
            "Tu propia cuenta está en esa categoría. Pide a otra persona de administración que la elimine.",
        ));
    }
    let bd = c.bd;
    let nombre: String = bd.query_row("SELECT nombre FROM categorias WHERE id=?", [cat], |r| {
        r.get(0)
    })?;
    if c.datos["confirma"] != nombre {
        return Ok(mal("Escribe el nombre de la categoría para confirmar."));
    }
    let van = sesion::consultas::arrastre(bd, cat)?;
    bd.execute(
        "INSERT INTO bajas(tipo,clave,quien) VALUES('categoria',?,?)",
        params![cat, c.persona.id],
    )?;
    let ids = bd
        .prepare("SELECT id,rol='admin' FROM personas WHERE categoria=?")?
        .query_map([cat], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, bool>(1)?)))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    for (id, admin) in ids {
        if admin {
            bd.execute(
                "UPDATE personas SET categoria='general',grupo='' WHERE id=?",
                [id],
            )?;
            editar::trasladar(
                bd,
                &Persona {
                    id,
                    rol: Rol::Admin,
                    categoria: cat.to_owned(),
                },
                "general",
            )?;
        } else {
            despedir::marcar(bd, id, c.persona.id)?;
        }
    }
    let cuentas = if van["personas"] == 1 {
        "cuenta"
    } else {
        "cuentas"
    };
    let escritorios = if van["escritorios"] == 1 {
        "escritorio"
    } else {
        "escritorios"
    };
    let mensaje = format!(
        "Elimina la categoría «{nombre}» con {} {cuentas} y {} {escritorios}",
        van["personas"], van["escritorios"]
    );
    Ok(Cambio::json(StatusCode::ACCEPTED, van, Some(mensaje)))
}

pub(super) fn pendientes(bd: &mut Escritor) -> Result<(), Error> {
    let lista=bd.0.prepare("SELECT clave FROM bajas b WHERE tipo='categoria' AND NOT EXISTS(SELECT 1 FROM personas WHERE categoria=b.clave)")?
        .query_map([],|r|r.get(0))?.collect::<rusqlite::Result<Vec<String>>>()?;
    for cat in lista {
        if bd.a_la_vez(|bd| retirar(bd, &cat)).is_err() {
            bd.a_la_vez(|bd|{
                bd.execute("UPDATE bajas SET aviso='No se ha podido eliminar.' WHERE tipo='categoria' AND clave=?",[&cat])?;
                Ok(())
            })?;
        }
    }
    Ok(())
}

fn retirar(bd: &Connection, cat: &str) -> Result<(), Error> {
    if cat == "general" || cat.is_empty() {
        return Err("Revisa la categoría.".into());
    }
    // La red personal de quien ya está en otra categoría se va con su dueño. Python la borra.
    bd.execute(
        "UPDATE redes SET categoria=(SELECT categoria FROM personas WHERE id=redes.dueno)
         WHERE categoria=? AND clase='personal' AND dueno IN(SELECT id FROM personas)",
        [cat],
    )?;
    let redes = bd
        .prepare("SELECT id FROM redes WHERE categoria=?")?
        .query_map([cat], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    for id in redes {
        despedir::quitar_red(bd, id)?;
    }
    for k in ["mantenimiento", "papelera"] {
        let mut v = sesion::ajuste(bd, k)?;
        let cambia = match v.get_mut("categorias") {
            Some(Value::Array(a)) if k == "mantenimiento" => {
                let n = a.len();
                a.retain(|x| x != cat);
                a.len() != n
            }
            Some(Value::Object(o)) if k == "papelera" => o.remove(cat).is_some(),
            _ => false,
        };
        if cambia {
            bd.execute(
                "UPDATE ajustes SET valor=? WHERE clave=?",
                params![v.to_string(), k],
            )?;
        }
    }
    for sql in [
        "DELETE FROM inscripciones WHERE categoria=?",
        "DELETE FROM apagados WHERE categoria=?",
        "UPDATE lti_plataformas SET activa=0,categoria='' WHERE categoria=?",
        "DELETE FROM reservas WHERE ambito='grupo' AND substr(objeto,1,length(?1)+1)=?1||'/'",
        "DELETE FROM horarios WHERE ambito='grupo' AND substr(objeto,1,length(?1)+1)=?1||'/'",
        "DELETE FROM examenes WHERE tipo='grupo' AND substr(valor,1,length(?1)+1)=?1||'/' AND estado IN('programado','acabado')",
        "UPDATE despliegues SET categoria=COALESCE((SELECT categoria FROM personas WHERE id=despliegues.dueno),'general') WHERE categoria=? AND EXISTS(SELECT 1 FROM escritorios WHERE despliegue=despliegues.id)",
        "UPDATE despliegues SET borrando=1 WHERE categoria=?",
        "DELETE FROM compartido WHERE con='categoria' AND valor=?1 OR con='grupo' AND substr(valor,1,length(?1)+1)=?1||'/'",
        "DELETE FROM cuotas WHERE ambito IN('categoria','limite-categoria') AND clave=?1 OR ambito IN('grupo','limite-grupo') AND substr(clave,1,length(?1)+1)=?1||'/'",
        "DELETE FROM ajustes WHERE clave='politica:'||?1 OR substr(clave,1,length(?1)+10)='politica:'||?1||':'",
        "DELETE FROM categorias WHERE id=?",
        "DELETE FROM bajas WHERE tipo='categoria' AND clave=?",
    ] {
        bd.execute(sql, [cat])?;
    }
    Ok(())
}
