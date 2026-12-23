//! Identidad por clave de API, separada de las sesiones del navegador.
use super::*;
use hyper::HeaderMap;
use rusqlite::OptionalExtension;
use sesion::consultas::{explicar, filas, politica};

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub(super) enum Permiso {
    Lectura,
    Asistente,
    Todo,
}

impl Permiso {
    pub(super) fn de(texto: &str) -> Option<Self> {
        match texto {
            "lectura" => Some(Self::Lectura),
            "asistente" => Some(Self::Asistente),
            "todo" => Some(Self::Todo),
            _ => None,
        }
    }

    pub(super) fn nombre(self) -> &'static str {
        match self {
            Self::Lectura => "lectura",
            Self::Asistente => "asistente",
            Self::Todo => "todo",
        }
    }
}

pub(super) struct Portador {
    pub(super) persona: Persona,
    pub(super) permiso: Permiso,
    pub(super) llave_id: i64,
    pub(super) llave_nombre: String,
    pub(super) llave_final: String,
    cambiar: i64,
    condiciones: i64,
}

impl Portador {
    pub(super) fn etiqueta(&self) -> String {
        format!("{} (…{})", self.llave_nombre, self.llave_final)
    }

    pub(super) fn pendiente(&self, bd: &Connection) -> Result<bool, Error> {
        if self.persona.rol == Rol::Admin {
            return Ok(false);
        }
        let c = sesion::ajuste(bd, "condiciones")?;
        Ok(c["activas"] == true
            && self.condiciones < c["version"].as_i64().ok_or("Versión no válida.")?)
    }

    fn bloqueo(&self, bd: &Connection) -> Result<Option<String>, Error> {
        if self.persona.rol == Rol::Admin {
            return Ok(None);
        }
        sesion::mantenimiento(bd, &self.persona.categoria)
    }
}

pub(super) fn ficha(h: &HeaderMap) -> Option<&str> {
    let valor = h.get(header::AUTHORIZATION)?.to_str().ok()?;
    valor
        .get(..7)
        .is_some_and(|s| s.eq_ignore_ascii_case("bearer "))
        .then(|| valor[7..].trim())
}

pub(super) fn resolver(
    bd: &Connection,
    ficha: &str,
    ahora: f64,
) -> Result<Option<Portador>, Error> {
    if !ficha.starts_with("pup_") || ficha.chars().count() > 100 {
        return Ok(None);
    }
    let huella = sesion::sha256(&format!("api:{ficha}"));
    let Some((
        id,
        llave_nombre,
        llave_final,
        permiso,
        persona,
        rol,
        categoria,
        cambiar,
        condiciones,
    )) = bd
        .query_row(
            "SELECT k.id,k.nombre,k.final,k.permiso,p.id,p.rol,p.categoria,p.cambiar,p.condiciones
             FROM claves_api k JOIN personas p ON p.id=k.persona
             WHERE k.huella=? AND k.caduca>? AND p.activa=1
             AND p.rol IN ('docente','gestor','admin')",
            params![huella, ahora],
            |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get(4)?,
                    r.get::<_, String>(5)?,
                    r.get(6)?,
                    r.get(7)?,
                    r.get(8)?,
                ))
            },
        )
        .optional()?
    else {
        return Ok(None);
    };
    let Some(permiso) = Permiso::de(&permiso) else {
        return Ok(None);
    };
    let persona = Persona {
        id: persona,
        rol: serde_json::from_value(json!(rol))?,
        categoria,
    };
    bd.execute(
        "UPDATE claves_api SET usada=?1 WHERE id=?2 AND COALESCE(usada,0)<?1-60",
        params![ahora, id],
    )?;
    Ok(Some(Portador {
        persona,
        permiso,
        llave_id: id,
        llave_nombre,
        llave_final,
        cambiar,
        condiciones,
    }))
}

pub(super) fn autorizar(
    bd: &Connection,
    portador: Option<&Portador>,
    rol: Rol,
    minimo: Permiso,
    previa: bool,
    personal: bool,
) -> Result<Option<Respuesta>, Error> {
    let Some(k) = portador else {
        return Ok(Some(error(
            StatusCode::UNAUTHORIZED,
            "Entra con tu cuenta.",
        )));
    };
    if let Some(aviso) = k.bloqueo(bd)? {
        return Ok(Some(error(StatusCode::SERVICE_UNAVAILABLE, &aviso)));
    }
    let aviso = if k.permiso < minimo {
        "Esta clave de API no permite hacer eso. Hazlo en el portal o usa una clave con más permiso."
    } else if k.cambiar != 0 {
        "Cambia antes tu contraseña."
    } else if !previa && k.pendiente(bd)? {
        return Ok(Some(sesion::json_respuesta(
            StatusCode::FORBIDDEN,
            json!({
                "error": "Hay algo que debes aceptar en el portal antes de seguir.",
                "pendiente": "condiciones"
            }),
        )));
    } else if !k.persona.al_menos(rol) {
        "No tienes permiso."
    } else if personal {
        "Esto solo se puede hacer desde el portal, no con una clave de API."
    } else {
        return Ok(None);
    };
    Ok(Some(error(StatusCode::FORBIDDEN, aviso)))
}

pub(super) fn yo(bd: &Connection, portador: Option<&Portador>) -> Result<Respuesta, Error> {
    let configurado: bool = bd.query_row(
        "SELECT EXISTS(SELECT 1 FROM personas WHERE rol='admin')",
        [],
        |r| r.get(0),
    )?;
    let mut res = json!({"configurado":configurado,"persona":null,"pendiente":null});
    if let Some(k) = portador
        && k.bloqueo(bd)?.is_none()
    {
        let mut p = filas(
            bd,
            "SELECT id,usuario,nombre,grupo,rol,categoria,cambiar,activa,motivo_clave
             FROM personas WHERE id=?",
            [k.persona.id],
        )?
        .pop()
        .ok_or("Falta la persona.")?;
        let pol = politica(bd, &k.persona.categoria, p["rol"].as_str())?;
        let motivo = p.as_object_mut().and_then(|o| o.remove("motivo_clave"));
        p["suplente"] = Value::Null;
        p["motivo"] = match (k.cambiar != 0, motivo.as_ref().and_then(Value::as_str)) {
            (true, Some("pedida")) => json!("Te han pedido que elijas una contraseña nueva."),
            (true, Some("caducada")) => json!(format!(
                "En tu centro la contraseña se cambia cada {} días.",
                pol["dias"]
            )),
            _ => json!(""),
        };
        res["persona"] = p;
        res["politica"] = json!(explicar(&pol));
        if k.pendiente(bd)? {
            res["pendiente"] = json!("condiciones");
        }
    }
    Ok(sesion::json_respuesta(StatusCode::OK, res))
}

#[test]
fn esquema_bearer() {
    let mut h = HeaderMap::new();
    assert_eq!(ficha(&h), None);
    for (valor, esperada) in [
        ("Bearer ", Some("")),
        ("bEaReR  pup_prueba ", Some("pup_prueba")),
        ("Basic prueba", None),
        ("Bearer", None),
    ] {
        h.insert(header::AUTHORIZATION, HeaderValue::from_static(valor));
        assert_eq!(ficha(&h), esperada);
    }
}

impl PortalSolo {
    pub(super) async fn leer_api(
        self: &Arc<Self>,
        uri: hyper::Uri,
        metodo: Method,
        ficha: String,
        ip: std::net::IpAddr,
        seguro: bool,
        raiz: bool,
    ) -> Respuesta {
        let portal = self.clone();
        match tokio::task::spawn_blocking(move || {
            portal.consulta_api(&uri, &metodo, &ficha, ip, seguro, raiz)
        })
        .await
        {
            Ok(Ok(res)) => entradas::pedir(self, res, "", seguro).await,
            _ => error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Algo ha fallado en el servidor. Inténtalo de nuevo.",
            ),
        }
    }

    fn consulta_api(
        &self,
        uri: &hyper::Uri,
        metodo: &Method,
        ficha: &str,
        ip: std::net::IpAddr,
        seguro: bool,
        raiz: bool,
    ) -> Result<Respuesta, Error> {
        use sesion::consultas::{self, Consulta};

        let copiando = self.copias.trabajando();
        let mut estado = self.estado()?;
        let ahora = entrada::ahora()?;
        let titular = estado.bd.a_la_vez(|bd| resolver(bd, ficha, ahora))?;
        let titular = titular.as_ref();
        let bd = &estado.bd.0;
        if uri.path() == "/api/yo" {
            return yo(bd, titular);
        }
        let camino = uri.path().split('/').skip(2).collect::<Vec<_>>();
        let metadatos = proveedor_metadatos(&camino);
        if camino.as_slice() == ["acceso", "entrada"] || metadatos.is_some() {
            if let Some(k) = titular
                && k.permiso < Permiso::Todo
                && k.bloqueo(bd)?.is_none()
            {
                return Ok(error(
                    StatusCode::FORBIDDEN,
                    "Esta clave de API no permite hacer eso. Hazlo en el portal o usa una clave con más permiso.",
                ));
            }
            return if let Some(id) = metadatos {
                saml_metadatos::ver(bd, &id)
            } else {
                consultas::entrada(bd, raiz)
            };
        }
        let consulta = consultas::ruta(uri);
        let previa = matches!(
            camino.as_slice(),
            ["acceso", "cuenta"] | ["acceso", "condiciones"]
        );
        let minimo = match (consulta.as_ref(), camino.as_slice()) {
            (Some(Consulta::Tarea(_)), _)
            | (
                _,
                ["estado"]
                | ["acceso", "rutas" | "openapi.json"]
                | ["discos", _]
                | ["asistente"]
                | ["escritorios", _, "captura"],
            )
            | (_, ["escritorios", _, "miniatura"] | ["plantillas", _, "detalle"]) => {
                Permiso::Lectura
            }
            (_, ["asistente", "peticiones", _]) => Permiso::Asistente,
            (_, ["entradas", id]) if *id != "companeros" => Permiso::Lectura,
            _ => Permiso::Todo,
        };
        let cambio = match camino.as_slice() {
            ["acceso", "cuenta" | "ajustes"]
            | ["ajustes", "entradas"]
            | ["entradas", _]
            | ["entradas", _, "puertos" | "rdp"]
            | ["entradas", "clase", _]
            | ["escritorios", _, "miniatura"]
            | ["escritorios", _, "captura"]
            | ["discos", _]
            | ["plantillas", _, "detalle"]
            | ["medios", _]
            | ["papelera"]
            | ["visores", _]
            | ["windows", _]
            | ["version"]
            | ["cuidado"]
            | ["asistente"]
            | ["asistente", "pupitre_mcp.py"]
            | ["asistente", "peticiones", _]
            | ["examenes", ..] => ruta(metodo, &camino),
            _ => None,
        };
        let (rol, personal) = if let Some(q) = consulta.as_ref() {
            (q.rol(), false)
        } else if let Some(r) = cambio.as_ref() {
            (r.rol, r.personal)
        } else {
            match camino.as_slice() {
                ["estado"] => (Rol::Alumno, false),
                ["acceso", "rutas" | "openapi.json"] => (Rol::Docente, false),
                _ => return Ok(pendiente()),
            }
        };
        if let Some(rechazo) = autorizar(bd, titular, rol, minimo, previa, personal)? {
            return Ok(rechazo);
        }
        let k = titular.ok_or("Falta la persona autorizada.")?;
        let p = &k.persona;
        if camino == ["estado"] {
            let (bd, partes) = estado.partes(copiando)?;
            let datos = estado_portal::ver(&bd, p, false, true, partes)?;
            return Ok(sesion::json_respuesta(StatusCode::OK, datos));
        }
        let Estado {
            bd,
            motor,
            aula,
            equipos,
            cuidado,
            asistente,
            ..
        } = &mut *estado;
        let bd = bd.0.transaction()?;
        if let Some(q) = consulta {
            if matches!(q, Consulta::Sesion) {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Una clave de API no tiene sesión que alargar.",
                ));
            }
            return sesion::consultar_persona(&bd, p, k.pendiente(&bd)?, ahora, q);
        }
        match camino.as_slice() {
            ["cuidado"] => {
                let ficha = cuidado::ficha_cuidado(&bd, ahora, cuidado.marcha.as_ref())?;
                return Ok(sesion::json_respuesta(StatusCode::OK, ficha));
            }
            ["asistente"] => return asistente::ficha(&bd, p, Some(k)),
            ["asistente", "pupitre_mcp.py"] => return Ok(asistente::programa()),
            ["asistente", "peticiones", n] => {
                return asistente::ver_peticion(&bd, asistente, p, Some(k), n, ahora);
            }
            ["escritorios", id, "captura"] => {
                let res = asistente::captura(&bd, aula, asistente, p, Some(k), id, ahora)?;
                bd.commit()?;
                return Ok(res);
            }
            ["acceso", "rutas" | "openapi.json"] => {
                return referencia_api::consultar(&bd, p, camino[1] == "rutas", |permiso| {
                    Permiso::de(permiso).is_some_and(|minimo| k.permiso >= minimo)
                });
            }
            _ => {}
        }
        let r = cambio.ok_or("Falta la consulta autorizada.")?;
        let mut motor = motor.clone();
        let ficha_https = self.ficha_https();
        let mut c = Contexto {
            bd: &bd,
            persona: p,
            datos: &Value::Null,
            uri,
            camino: &camino,
            ahora,
            huella: "",
            ip,
            seguro,
            ficha_https: ficha_https.as_ref(),
            fallo_correo: self.fallo_correo(),
            motor: &mut motor,
            temporales: &[],
            aula: &mut aula.clone(),
            equipos,
        };
        let hecho = (r.ejecutar)(&mut c)?;
        // Ver una grabación queda en Actividad.
        if camino[0] == "examenes"
            && let Some(que) = hecho.registro
        {
            apuntar_con_llave(&bd, ahora, "", p.id, &que, Some(&k.etiqueta()))?;
            bd.commit()?;
        }
        Ok(hecho.respuesta)
    }
}
