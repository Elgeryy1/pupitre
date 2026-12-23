//! Aulas virtuales conectadas: alta, prueba, plugin y cuentas unidas.
use super::*;
use protocolo::{PONER_NOTAS, VER_LISTA, claves_pegadas, destino};

const DE_MOODLE: [(&str, &str, &str); 3] = [
    (
        "entrada",
        "/mod/lti/auth.php",
        "La dirección de autenticación",
    ),
    (
        "permisos",
        "/mod/lti/token.php",
        "La dirección de los permisos",
    ),
    (
        "claves_url",
        "/mod/lti/certs.php",
        "La dirección de las claves",
    ),
];

fn corto(d: &Value, campo: &str, que: &str, maximo: usize, falta: bool) -> Bien<String> {
    let v = d[campo].as_str().unwrap_or_default().trim();
    if (v.is_empty() && !falta) || v.chars().count() > maximo || !v.chars().all(imprimible) {
        return no(400, format!("Revisa {que}."));
    }
    Ok(v.to_owned())
}

fn autoridad(d: &Value) -> Bien<String> {
    if vacio(&d["ca"]) {
        return Ok(String::new());
    }
    match d["ca"].as_str() {
        Some(s) if s.chars().count() <= 20000 && ajustes_correo::autoridad_certificada(s) => {
            Ok(s.trim().to_owned())
        }
        _ => no(
            400,
            "El certificado de la autoridad debe estar en formato PEM.",
        ),
    }
}

fn repetida(e: &rusqlite::Error) -> bool {
    e.sqlite_error_code() == Some(rusqlite::ErrorCode::ConstraintViolation)
}

/// Conecta o cambia un aula virtual.
pub(super) fn guardar(c: &mut Contexto<'_>, id: Option<&str>) -> Bien<Cambio> {
    let (d, bd) = (c.datos, c.bd);
    let v = id.map(|i| la(bd, i)).transpose()?;
    seguro(bd)?;
    let mut emisor = corto(d, "emisor", "el ID de plataforma", 500, false)?;
    if DE_MOODLE.iter().all(|(k, ..)| vacio(&d[*k])) {
        // Así lo escribe Moodle, aunque al copiarlo del navegador lleve una barra.
        emisor.truncate(emisor.trim_end_matches('/').len());
    }
    destino(&emisor, "El ID de plataforma")?;
    let mut aj = json!({"despliegue":corto(d,"despliegue","el ID de despliegue",255,false)?,"ca":autoridad(d)?});
    for (k, camino, que) in DE_MOODLE {
        let mut url = corto(d, k, &que.replacen('L', "l", 1), 1000, true)?;
        if url.is_empty() {
            url = format!("{emisor}{camino}");
        }
        destino(&url, que)?;
        aj[k] = json!(url);
    }
    aj["claves"] = match &v {
        _ if !vacio(&d["claves"]) => claves_pegadas(&d["claves"])?.into(),
        Some(v) if d["quitar_claves"] != true => v.ajustes["claves"].clone(),
        _ => json!([]),
    };
    let cliente = corto(d, "cliente", "el ID de cliente", 255, false)?;
    let nombre = claves::texto(d, "nombre", "el nombre", 40).or_else(|m| no(400, m))?;
    let docentes = d["docentes"] == true;
    let cat = if vacio(&d["categoria"]) {
        Some("general")
    } else {
        d["categoria"].as_str()
    };
    let existe = |s: &str| {
        bd.prepare("SELECT 1 FROM categorias WHERE id=?")?
            .exists([s])
    };
    let Some(cat) = cat else {
        return no(400, "Revisa la categoría.");
    };
    if !existe(cat)? {
        return no(400, "Revisa la categoría.");
    }
    // El mismo número sería otra persona.
    if let Some(v) = &v
        && (v.emisor != emisor || v.categoria != cat)
        && bd
            .prepare("SELECT 1 FROM lti_identidades WHERE plataforma=?")?
            .exists([&v.id])?
    {
        return no(
            409,
            "Ya hay cuentas de esta conexión: no se puede cambiar de aula virtual ni de categoría. Crea otra conexión.",
        );
    }
    let i = match id {
        Some(i) => i.to_owned(),
        None => base16ct::lower::encode_string(&rand::random::<[u8; 5]>()),
    };
    let r = bd.execute(
        "INSERT INTO lti_plataformas(id,nombre,activa,emisor,cliente,ajustes,categoria,docentes,creado) VALUES(?,?,?,?,?,?,?,?,?)
         ON CONFLICT(id) DO UPDATE SET nombre=excluded.nombre,activa=excluded.activa,emisor=excluded.emisor,cliente=excluded.cliente,
         ajustes=excluded.ajustes,categoria=excluded.categoria,docentes=excluded.docentes",
        params![i, nombre, d["activa"] != false, emisor, cliente, aj.to_string(), cat, docentes, c.ahora],
    );
    match r {
        Err(e) if repetida(&e) => {
            return no(
                409,
                "Ya hay una conexión con ese ID de plataforma y ese ID de cliente.",
            );
        }
        r => r?,
    };
    let nota = format!(
        "{} la conexión con «{nombre}» ({})",
        if v.is_some() { "Cambia" } else { "Añade" },
        if docentes {
            "docentes y alumnado"
        } else {
            "solo alumnado"
        }
    );
    let estado = if v.is_some() {
        StatusCode::OK
    } else {
        StatusCode::CREATED
    };
    Ok(Cambio::json(estado, json!({"id":i}), Some(nota)))
}

fn secreto(bd: &Connection, id: &str, valor: Option<&str>) -> Bien<()> {
    let mut mapa = secretos::leer(bd)?;
    let clave = format!("plugin:{id}");
    let cambia = match valor {
        Some(v) => mapa.insert(clave, v.to_owned()).as_deref() != Some(v),
        None => mapa.remove(&clave).is_some(),
    };
    if cambia {
        secretos::guardar(bd, &mapa)?;
    }
    Ok(())
}

/// Quita un aula virtual y los grupos y papeles que dio. Las cuentas y los escritorios se quedan.
pub(super) fn borrar(c: &mut Contexto<'_>, id: &str) -> Bien<Cambio> {
    let v = la(c.bd, id)?;
    let gente =
        c.bd.prepare("SELECT persona FROM lti_identidades WHERE plataforma=?")?
            .query_map([&v.id], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<i64>>>()?;
    for q in gente {
        cursos::fuera(c.bd, &v.id, q, c.ahora)?;
    }
    c.bd.execute("DELETE FROM lti_plataformas WHERE id=?", [&v.id])?;
    secreto(c.bd, &v.id, None)?;
    Ok(Cambio::bien(&format!(
        "Quita la conexión con «{}»",
        v.nombre
    )))
}

/// Crea la conexión del plugin de Moodle, o cambia su secreto. Solo se enseña esta vez.
pub(super) fn conectar(c: &mut Contexto<'_>, id: &str) -> Bien<Cambio> {
    let v = la(c.bd, id)?;
    let clave = azar();
    let conexion = v.conexion.unwrap_or_else(|| {
        let n = base16ct::lower::encode_string(&rand::random::<[u8; 6]>());
        format!("moodle-{n}")
    });
    secreto(c.bd, &v.id, Some(&clave))?;
    c.bd.execute(
        "UPDATE lti_plataformas SET conexion=? WHERE id=?",
        [&conexion, &v.id],
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"conexion":conexion,"secreto":clave}),
        Some(format!("Crea el secreto del plugin de «{}»", v.nombre)),
    ))
}

pub(super) fn quitar(c: &mut Contexto<'_>, id: &str) -> Bien<Cambio> {
    let v = la(c.bd, id)?;
    c.bd.execute(
        "UPDATE lti_plataformas SET conexion=NULL WHERE id=?",
        [&v.id],
    )?;
    secreto(c.bd, &v.id, None)?;
    Ok(Cambio::bien(&format!("Quita el plugin de «{}»", v.nombre)))
}

/// Separa una cuenta de su identidad en el aula virtual.
pub(super) fn soltar(c: &mut Contexto<'_>, id: &str, persona: i64) -> Bien<Cambio> {
    let v = la(c.bd, id)?;
    let usuario: Option<String> = c
        .bd
        .query_row(
            "SELECT p.usuario FROM lti_identidades i JOIN personas p ON p.id=i.persona WHERE i.plataforma=? AND i.persona=?",
            params![v.id, persona],
            |r| r.get(0),
        )
        .optional()?;
    let Some(usuario) = usuario else {
        return no(404, "Esa cuenta no está unida.");
    };
    cursos::fuera(c.bd, &v.id, persona, c.ahora)?;
    Ok(Cambio::bien(&format!("Separa {usuario} de «{}»", v.nombre)))
}

impl PortalSolo {
    /// Aulas virtuales conectadas y datos que hay que copiar en ellas.
    pub(super) fn ver_plataformas(&self, bd: &Connection) -> Bien<Cambio> {
        let direccion = sesion::ajuste(bd, "direccion")?;
        let base = direccion.as_str().unwrap_or_default();
        let mut l = filas(
            bd,
            "SELECT id,nombre,activa,emisor,cliente,ajustes,categoria,docentes,conexion FROM lti_plataformas ORDER BY creado",
            [],
        )?;
        for v in &mut l {
            let aj: Value = serde_json::from_str(texto_de(v, "ajustes"))?;
            let id = texto_de(v, "id").to_owned();
            for k in ["despliegue", "entrada", "permisos", "claves_url", "ca"] {
                v[k] = aj[k].clone();
            }
            v["pegadas"] = json!(aj["claves"].as_array().map_or(0, Vec::len));
            for k in ["activa", "docentes"] {
                v[k] = json!(v[k] != 0);
            }
            v["cuentas"] = filas(bd,"SELECT p.id,p.nombre,p.usuario,p.rol,i.visto,i.creada,i.baja FROM lti_identidades i JOIN personas p ON p.id=i.persona WHERE i.plataforma=? ORDER BY p.nombre",[&id])?.into();
            v["cursos"] = filas(bd,"SELECT c.id,c.nombre,c.grupo,c.mirado,c.fallo,c.lista IS NOT NULL lista,(SELECT COUNT(*) FROM lti_miembros WHERE curso=c.id) personas FROM lti_cursos c WHERE c.plataforma=? ORDER BY c.nombre",[&id])?.into();
            if let Some(o) = v.as_object_mut() {
                o.remove("ajustes");
            }
        }
        let copiar = if base.is_empty() {
            Value::Null
        } else {
            json!({"herramienta":format!("{base}/"),"inicio":format!("{base}/api/lti/entrar"),"vuelta":format!("{base}/api/lti/vuelta"),
                "claves":format!("{base}/api/lti/claves"),"publica":self.firma_moodle(bd)?.publica.trim()})
        };
        Ok(Cambio::json(
            StatusCode::OK,
            json!({"plataformas":l,"copiar":copiar,"cifrada":base.starts_with("https://"),"local":!base.is_empty()&&en_casa(&nodo(base))}),
            None,
        ))
    }

    /// Comprueba las claves del aula virtual y que acepta la firma de Pupitre.
    pub(super) fn probar_plataforma(&self, l: &Llega, id: &str) -> Bien<Respuesta> {
        let mut c = None;
        let r = self.con_rol(l, (Rol::Admin, true), |x| {
            let v = la(x.bd, id)?;
            self.olvidar_moodle(&v.id);
            c = Some(self.cliente_moodle(x.bd, &v)?);
            Ok(Cambio::json(StatusCode::OK, json!([]), None))
        })?;
        let Some(c) = c.filter(|_| r.status().is_success()) else {
            return Ok(r);
        };
        let mut res = vec![];
        let mut prueba = |que: &str, r: Bien<()>, bien: &str| -> Bien<()> {
            let (va, t) = match r {
                Ok(()) => (true, bien.to_owned()),
                Err(Mal::No(_, m) | Mal::Luego(m)) => {
                    let mut l = m.chars();
                    let primera = l.next().into_iter().flat_map(char::to_uppercase);
                    let t: String = primera.chain(l).collect();
                    (false, format!("{}.", t.trim_end_matches('.')))
                }
                Err(e) => return Err(e),
            };
            res.push(json!({"que":que,"bien":va,"texto":t}));
            Ok(())
        };
        if vacio(&c.c["claves"]) {
            prueba(
                "Claves del aula virtual",
                c.leer_claves().map(|_| ()),
                "Pupitre puede leerlas.",
            )?;
        }
        prueba(
            "Notas",
            c.permiso(PONER_NOTAS).map(|_| ()),
            "El aula virtual acepta la firma de Pupitre y le deja enviar notas.",
        )?;
        prueba(
            "Lista del curso",
            c.permiso(VER_LISTA).map(|_| ()),
            "Pupitre puede ver quién sigue en cada curso.",
        )?;
        Ok(sesion::json_respuesta(StatusCode::OK, json!(res)))
    }
}
