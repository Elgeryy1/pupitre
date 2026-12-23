//! Darse de alta con una clave de registro. Es público: se frena por dirección y scrypt se calcula sin retener la base.
use super::*;
use sesion::consultas::{explicar, politica, vigente};

struct Alta {
    clave: i64,
    grupo: String,
    rol: Rol,
    categoria: String,
    autor: String,
    quien: Alguien,
}

enum Alguien {
    Local {
        usuario: String,
        nombre: String,
    },
    /// Ya identificado por un proveedor. `ficha` es la que se gasta al crear la cuenta.
    Externo {
        ficha: String,
        alta: Value,
    },
}

fn gastada() -> Respuesta {
    error(
        StatusCode::CONFLICT,
        "Esa clave de registro ya no admite más cuentas. Pide otra a tu docente.",
    )
}

/// Ficha de quien acaba de identificarse con una cuenta externa y aún no tiene cuenta aquí.
fn externa(
    bd: &Connection,
    h: &hyper::HeaderMap,
    t: f64,
) -> Result<Option<(String, Value)>, Error> {
    let ficha = h
        .get_all(header::COOKIE)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|s| s.split(';'))
        .filter_map(|v| v.trim().strip_prefix("vdi_alta="))
        .next_back()
        .map(|v| v.trim_matches('"'))
        .filter(|v| v.len() < 200);
    let Some(ficha) = ficha else { return Ok(None) };
    let huella = sesion::sha256(&format!("alta:{ficha}"));
    let datos: Option<String> = bd
        .query_row(
            "SELECT datos FROM fichas WHERE huella=? AND tipo='alta' AND caduca>?",
            params![huella, t],
            |r| r.get(0),
        )
        .optional()?;
    Ok(match datos {
        Some(d) => Some((huella, serde_json::from_str(&d)?)),
        None => None,
    })
}

/// Todo lo que se puede comprobar sin cifrar. Se repite dentro de la transacción que crea la cuenta.
fn comprobar(
    bd: &Connection,
    x: &Value,
    d: &Value,
    h: &hyper::HeaderMap,
    t: f64,
) -> Result<Result<Alta, Respuesta>, Error> {
    let no = |estado, m: &str| Ok(Err(error(estado, m)));
    let (malo, choca) = (StatusCode::BAD_REQUEST, StatusCode::CONFLICT);
    let campo = |k: &str| x[k].as_str().map(str::to_owned).ok_or("Clave no válida.");
    let (grupo, categoria) = (campo("grupo")?, campo("destino")?);
    let rol: Rol = serde_json::from_value(x["tipo"].clone())?;
    if let Some(m) = sesion::mantenimiento(bd, &categoria)? {
        return no(StatusCode::SERVICE_UNAVAILABLE, &m);
    }
    if personas::baja(bd, &categoria)? {
        return no(choca, "Esa categoría se está eliminando.");
    }
    if let Some(m) = personas::cupo(bd, &categoria, &grupo, 1, false)? {
        return no(choca, &m);
    }
    if d["externo"] == true {
        if let Some((huella, alta)) = externa(bd, h, t)? {
            let dato = |v: &Value| v.as_str().unwrap_or_default().to_owned();
            if bd
                .prepare("SELECT 1 FROM identidades WHERE proveedor=? AND externo=?")?
                .exists([dato(&alta["prov"]), dato(&alta["ident"]["externo"])])?
            {
                return no(
                    choca,
                    "Esa cuenta externa ya está registrada. Entra con ella.",
                );
            }
            if bd
                .prepare("SELECT 1 FROM proveedores WHERE id=? AND activo=1")?
                .exists([alta["prov"].as_str().unwrap_or_default()])?
            {
                return Ok(Ok(Alta {
                    clave: x["clave"].as_i64().ok_or("Clave no válida.")?,
                    autor: campo("autor")?,
                    grupo,
                    rol,
                    categoria,
                    quien: Alguien::Externo {
                        ficha: huella,
                        alta,
                    },
                }));
            }
            bd.execute("DELETE FROM fichas WHERE huella=?", [huella])?;
        }
        return no(
            choca,
            "Ha pasado demasiado tiempo. Vuelve a entrar con tu cuenta externa.",
        );
    }
    if !vacio(&sesion::ajuste(bd, "solo_externos")?) {
        return no(
            choca,
            "Aquí se entra con una cuenta externa. Pulsa su botón en la página de entrada y luego escribe la clave de registro.",
        );
    }
    let nueva = d["nueva"].as_str().unwrap_or("");
    if !(10..=200).contains(&nueva.chars().count()) {
        return no(malo, "La contraseña debe tener al menos 10 caracteres.");
    }
    let normas = politica(bd, &categoria, Some(rol.nombre()))?;
    if !claves::cumple(&normas, escrito(&d["usuario"]).trim(), nueva) {
        return no(
            malo,
            &format!("Esa contraseña no vale. {}", explicar(&normas)),
        );
    }
    let cuenta = claves::usuario(d).and_then(|u| Ok((u, texto(d, "nombre", "el nombre", 60)?)));
    let (usuario, nombre) = match cuenta {
        Ok(v) => v,
        Err(m) => return no(malo, &m),
    };
    if bd
        .prepare("SELECT 1 FROM personas WHERE usuario=?")?
        .exists([&usuario])?
    {
        return no(choca, &format!("Ya existe el usuario «{usuario}»."));
    }
    Ok(Ok(Alta {
        clave: x["clave"].as_i64().ok_or("Clave no válida.")?,
        autor: campo("autor")?,
        grupo,
        rol,
        categoria,
        quien: Alguien::Local { usuario, nombre },
    }))
}

impl PortalSolo {
    pub(in super::super) fn mirar_registro(
        &self,
        d: &Value,
        h: &hyper::HeaderMap,
        ip: &str,
    ) -> Result<Respuesta, Error> {
        let mut e = self.estado()?;
        let t = entrada::ahora()?;
        let x = match e.pedir_inscripcion(d, ip, t)? {
            Ok(x) => x,
            Err(r) => return Ok(r),
        };
        let bd = &e.bd.0;
        let cat = x["destino"].as_str().ok_or("Clave no válida.")?;
        let nombre: String =
            bd.query_row("SELECT nombre FROM categorias WHERE id=?", [cat], |r| {
                r.get(0)
            })?;
        let alta = externa(bd, h, t)?
            .map(|(_, a)| json!({"nombre":a["ident"]["nombre"],"correo":a["ident"]["correo"]}));
        Ok(sesion::json_respuesta(
            StatusCode::OK,
            json!({"grupo":x["grupo"],"rol":x["tipo"],"politica":explicar(&politica(bd,cat,x["tipo"].as_str())?),
                "categoria":nombre,"externo":alta}),
        ))
    }

    pub(in super::super) fn registrar(
        &self,
        d: &Value,
        h: &hyper::HeaderMap,
        anterior: &str,
        ip: &str,
    ) -> Result<Respuesta, Error> {
        {
            let mut e = self.estado()?;
            let t = entrada::ahora()?;
            let x = match e.pedir_inscripcion(d, ip, t)? {
                Ok(x) => x,
                Err(r) => return Ok(r),
            };
            if let Err(r) = comprobar(&e.bd.0, &x, d, h, t)? {
                return Ok(r);
            }
        }
        let guardada = if d["externo"] == true {
            None // no tendrá contraseña propia
        } else {
            let nueva = d["nueva"].as_str().ok_or("Falta la contraseña.")?;
            Some(claves::cifrar(nueva)?)
        };
        self.estado()?.bd.a_la_vez(|bd| {
            let t = entrada::ahora()?;
            // Mientras se cifraba, otra persona puede haber gastado el último uso o el usuario.
            let Some(x) = vigente(bd, d["clave"].as_str().unwrap_or(""), t)? else {
                return Ok(gastada());
            };
            let a = match comprobar(bd, &x, d, h, t)? {
                Ok(a) => a,
                Err(r) => return Ok(r),
            };
            bd.execute(
                "UPDATE inscripciones SET usos=usos+1 WHERE id=?",
                [a.clave],
            )?;
            let lugar = (a.grupo.as_str(), a.rol, a.categoria.as_str());
            let id = match &a.quien {
                Alguien::Local { usuario, nombre } => {
                    let clave = guardada.as_deref().ok_or("Falta la contraseña.")?;
                    personas::insertar_con(bd, usuario, nombre, lugar, clave, t, false)?
                }
                Alguien::Externo { ficha, alta } => {
                    bd.execute("DELETE FROM fichas WHERE huella=?", [ficha])?;
                    let prov = alta["prov"].as_str().ok_or("Falta el proveedor.")?;
                    reconocer::crear(bd, prov, &alta["ident"], lugar, &escrito(&d["nombre"]), t)?
                }
            };
            if a.rol == Rol::Docente {
                bd.execute(
                    "INSERT OR IGNORE INTO docencia VALUES(?,?)",
                    params![id, a.grupo],
                )?;
            }
            let mensaje = format!("Se registra en {} con una clave de {}", a.grupo, a.autor);
            let mut res = entrada::abrir(
                bd,
                id,
                anterior,
                ip,
                t,
                entrada::Motivo::Registro(mensaje),
            )?;
            res.headers_mut().append(
                header::SET_COOKIE,
                HeaderValue::from_static(
                    r#"vdi_alta=""; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path=/api/acceso"#,
                ),
            );
            Ok(res)
        })
    }
}

impl Estado {
    fn pedir_inscripcion(
        &mut self,
        d: &Value,
        ip: &str,
        t: f64,
    ) -> Result<Result<Value, Respuesta>, Error> {
        let marca = format!("ip:registro:{ip}");
        let falta = self.freno.espera(&[&marca]);
        if falta > 0 {
            return Ok(Err(error(
                StatusCode::TOO_MANY_REQUESTS,
                &format!("Demasiados intentos. Espera {falta} segundos."),
            )));
        }
        if let Some(x) = vigente(&self.bd.0, d["clave"].as_str().unwrap_or(""), t)? {
            return Ok(Ok(x));
        }
        self.freno.fallo(&[&marca]);
        Ok(Err(error(
            StatusCode::NOT_FOUND,
            "Esa clave de registro no existe o ya no vale. Pide otra a tu docente.",
        )))
    }
}
