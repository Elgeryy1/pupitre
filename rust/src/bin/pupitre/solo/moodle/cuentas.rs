//! Entrada desde el aula virtual y cuenta de cada persona.
use super::*;
use contenido::Actividad;
use entrada::Motivo;
use protocolo::{ELEGIR, origen_de};
use subtle::ConstantTimeEq;

const ALTA: &str = "vdi_lti_alta";
const CAMINO: &str = "/api/lti";

pub(super) struct Cuenta {
    pub p: Persona,
    pub nombre: String,
    pub activa: bool,
}
impl Cuenta {
    pub(super) fn leer(bd: &Connection, id: i64) -> Bien<Option<Self>> {
        let l = filas(
            bd,
            "SELECT id,rol,categoria,usuario,nombre,activa FROM personas WHERE id=?",
            [id],
        )?;
        let Some(f) = l.into_iter().next() else {
            return Ok(None);
        };
        Ok(Some(Self {
            nombre: texto_de(&f, "nombre").to_owned(),
            activa: f["activa"] != 0,
            p: serde_json::from_value(f)?,
        }))
    }
    pub(super) fn segura(bd: &Connection, id: i64) -> Bien<Self> {
        Self::leer(bd, id)?.ok_or_else(|| Mal::Interno("Falta la persona.".into()))
    }
    /// El mantenimiento, si no la deja entrar.
    pub(super) fn exigir(&self, bd: &Connection) -> Bien<()> {
        if self.p.rol != Rol::Admin
            && let Some(m) = sesion::mantenimiento(bd, &self.p.categoria)?
        {
            return no(503, m);
        }
        Ok(())
    }
}

/// El techo de la conexión. Se mira en cada entrada: a una cuenta unida pueden haberla ascendido después.
pub(super) fn admite(v: &Aula, p: &Persona) -> Bien<()> {
    if p.al_menos(Rol::Gestor) {
        return no(
            403,
            "Las cuentas de gestión y de administración no entran desde un aula virtual. Entra en Pupitre con tu contraseña.",
        );
    }
    if p.rol == Rol::Docente && !v.docentes {
        return no(403, "Esta conexión solo deja entrar al alumnado.");
    }
    if p.categoria != v.categoria {
        return no(
            403,
            "Tu cuenta de Pupitre es de otra categoría y no puede entrar por esta conexión.",
        );
    }
    Ok(())
}

/// La cuenta unida a esa identidad, si puede entrar por aquí. None si todavía no hay ninguna.
pub(super) fn unida(bd: &Connection, v: &Aula, sub: &str) -> Bien<Option<Cuenta>> {
    let fila: Option<(i64, bool)> = bd
        .query_row(
            "SELECT persona,baja FROM lti_identidades WHERE plataforma=? AND sub=?",
            [&v.id, sub],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((id, baja)) = fila else {
        return Ok(None);
    };
    let q = Cuenta::segura(bd, id)?;
    admite(v, &q.p)?;
    if !q.activa && !baja {
        return no(
            403,
            "Tu cuenta de Pupitre está desactivada. Habla con tu docente.",
        );
    }
    Ok(Some(q))
}

/// Cuenta nueva, sin contraseña propia, para quien llega por primera vez.
pub(super) fn crear(bd: &Connection, v: &Aula, x: &Value, nombre: &str) -> Bien<Cuenta> {
    let sub = texto_de(x, "sub");
    // Dos primeras entradas a la vez.
    if let Some(q) = unida(bd, v, sub)? {
        return Ok(q);
    }
    if personas::baja(bd, &v.categoria)? {
        return no(409, "Esa categoría se está eliminando.");
    }
    if let Some(m) = personas::cupo(bd, &v.categoria, "", 1, false)? {
        return no(409, m);
    }
    let anonimo = || {
        let h = sesion::sha256(&format!("{}{sub}", v.id));
        format!("Persona {}", &h[..5])
    };
    let nombre = [texto_de(x, "nombre"), nombre]
        .into_iter()
        .find(|s| !s.is_empty())
        .map_or_else(anonimo, str::to_owned);
    let docente = x["rol"] == "docente";
    let rol = if docente { Rol::Docente } else { Rol::Alumno };
    let t = segundos()?;
    let usuario = preparar_clase::usuario(bd, &nombre)?;
    let id = personas::insertar_con(
        bd,
        &usuario,
        &nombre,
        ("", rol, &v.categoria),
        EXTERNA,
        t,
        false,
    )?;
    bd.execute(
        "INSERT INTO lti_identidades(plataforma,sub,persona,creada,rol_dado,cuando) VALUES(?,?,?,1,?,?)",
        params![v.id, sub, id, docente, t],
    )?;
    entrada::apuntar(
        bd,
        id,
        t,
        &format!(
            "Cuenta creada al entrar desde «{}» ({})",
            v.nombre,
            rol.nombre()
        ),
    )?;
    Cuenta::segura(bd, id)
}

/// Una por entrada: abrir dos actividades a la vez no debe estropear ninguna.
fn galleta(state: &str) -> String {
    let h = sesion::sha256(&format!("lti_galleta:{state}"));
    format!("vdi_lti_{}", &h[..10])
}
fn poner(r: &mut Respuesta, nombre: &str, valor: &str, dura: u32, sitio: &str) -> Bien<()> {
    let v = format!("{nombre}={valor}; HttpOnly; Max-Age={dura}; Path={CAMINO}; SameSite={sitio}");
    let v = v.parse().map_err(|_| "Galleta no válida.");
    r.headers_mut()
        .append(header::SET_COOKIE, v.map_err(Error::from)?);
    Ok(())
}
fn quitar(r: &mut Respuesta, nombre: &str) -> Bien<()> {
    let v =
        format!(r#"{nombre}=""; expires=Thu, 01 Jan 1970 00:00:00 GMT; Max-Age=0; Path={CAMINO}"#);
    let v = v.parse().map_err(|_| "Galleta no válida.");
    r.headers_mut()
        .append(header::SET_COOKIE, v.map_err(Error::from)?);
    Ok(())
}

fn nuestra(bd: &Connection, url: &str) -> Bien<bool> {
    let suya = origen_de(url);
    Ok(suya.is_some() && suya == origen_de(&direccion(bd)?))
}

/// La actividad en Moodle, para que la entrada empiece de nuevo y quede atada a este navegador.
fn otra_vez(v: &Aula, x: &Value, pista: &Value) -> Option<String> {
    let pista: Value = serde_json::from_str(pista.as_str()?).ok()?;
    let n = match &pista["cmid"] {
        Value::String(s) => s.trim().parse().ok()?,
        n => n.as_i64()?,
    };
    (x["moodle"] == true && n > 0).then(|| format!("{}/mod/lti/launch.php?id={n}", v.emisor))
}

/// Cómo se contesta al navegador: con otra dirección o con datos.
#[derive(Clone, Copy)]
enum Modo {
    Salta,
    Datos,
}

impl PortalSolo {
    /// Empieza la entrada desde un aula virtual.
    pub(super) fn lti_entrar(&self, l: &Llega) -> Bien<Respuesta> {
        let campo = |k: &str| l.campo(k).filter(|s| s.chars().count() <= 4096);
        let e = self.estado()?;
        let bd = &e.bd.0;
        let cliente = campo("client_id");
        let ids = bd
            .prepare("SELECT id FROM lti_plataformas WHERE activa=1 AND emisor=?1 AND (?2 IS NULL OR cliente=?2)")?
            .query_map(params![campo("iss").unwrap_or_default(), cliente], |r| {
                r.get(0)
            })?
            .collect::<rusqlite::Result<Vec<String>>>()?;
        let v = match ids.as_slice() {
            [id] => plataforma(bd, id, true)?,
            _ => None,
        };
        let aviso = campo("login_hint").filter(|s| !s.is_empty());
        let (Some(v), Some(aviso)) = (
            v.filter(|v| campo("lti_deployment_id").is_none_or(|d| v.ajustes["despliegue"] == d)),
            aviso,
        ) else {
            return en_pagina(
                no(
                    403,
                    "Pupitre no conoce esa aula virtual. Quien administra Pupitre tiene que conectarla en «Acceso».",
                ),
                None,
            );
        };
        let vale = seguro(bd).and_then(|()| {
            if !nuestra(bd, &campo("target_link_uri").unwrap_or_default())? {
                return no(
                    403,
                    "El aula virtual pide una dirección que no es de Pupitre.",
                );
            }
            Ok(())
        });
        if let Err(e) = vale {
            return en_pagina(Err(e), Some(&v));
        }
        let (state, nonce, valor) = (azar(), azar(), azar());
        let pista = campo("lti_message_hint");
        // Este primer mensaje viene sin firmar: solo sirve para empezar. Lo que vale es lo que llegue firmado.
        nueva(
            bd,
            "lti_ida",
            &json!({"plat":v.id,"nonce":nonce,"galleta":sesion::sha256(&valor),"pista":pista}),
            600.,
            None,
            &state,
        )?;
        let mut q = form_urlencoded::Serializer::new(String::new());
        q.extend_pairs([
            ("scope", "openid"),
            ("response_type", "id_token"),
            ("response_mode", "form_post"),
            ("prompt", "none"),
            ("client_id", &v.cliente),
            (
                "redirect_uri",
                &format!("{}/api/lti/vuelta", direccion(bd)?),
            ),
            ("login_hint", &aviso),
            ("state", &state),
            ("nonce", &nonce),
        ]);
        if let Some(p) = &pista {
            q.append_pair("lti_message_hint", p);
        }
        let url = texto_de(&v.ajustes, "entrada");
        let union = if url.contains('?') { '&' } else { '?' };
        let mut r = salta(&format!("{url}{union}{}", q.finish()))?;
        poner(&mut r, &galleta(&state), &valor, 600, "Lax")?;
        Ok(r)
    }

    /// Mensaje firmado del aula virtual. Llega como formulario desde otra web, así que sin galletas:
    /// se comprueba la firma y el navegador sigue a «fin», donde ya trae la suya.
    pub(super) fn lti_vuelta(&self, l: &Llega) -> Bien<Respuesta> {
        let state = l.campo("state");
        let empezada = self.apuntar_moodle(|bd| {
            let Some((_, f)) = usar(bd, "lti_ida", state.as_deref().unwrap_or_default())? else {
                return Ok(None);
            };
            let Some(v) = plataforma(bd, texto_de(&f, "plat"), true)? else {
                return Ok(None);
            };
            Ok(Some((f, v)))
        })?;
        let (Some((f, v)), Some(state)) = (empezada, state) else {
            return en_pagina(no(403, TARDE), None);
        };
        let r = (|| {
            let Some(ficha) = l.campo("id_token") else {
                return no(
                    403,
                    "El aula virtual no te ha dejado entrar. Vuelve a abrir la actividad.",
                );
            };
            let cliente = self.cliente_moodle(&self.estado()?.bd.0, &v)?;
            let x = cliente.entrada(&ficha, texto_de(&f, "nonce"))?;
            let e = self.estado()?;
            let bd = &e.bd.0;
            if !nuestra(bd, texto_de(&x, "destino"))? {
                return no(
                    403,
                    "El aula virtual pide una dirección que no es de Pupitre.",
                );
            }
            let docente = x["rol"] == "docente";
            if docente && !v.docentes {
                return no(
                    403,
                    "Esta conexión solo deja entrar al alumnado. Quien administra Pupitre puede permitir la entrada de docentes en «Acceso».",
                );
            }
            if x["tipo"] == ELEGIR && !docente {
                return no(403, "Solo el profesorado del curso elige qué se enlaza.");
            }
            if x["tipo"] == ELEGIR {
                let hueco = azar();
                nueva(
                    bd,
                    "lti_hueco",
                    &json!({"plat":v.id,"x":x}),
                    3600.,
                    None,
                    &hueco,
                )?;
                return Pagina {
                    titulo: "Elige qué abrirá esta actividad",
                    parrafo: "Cargando…",
                    v: Some(&v),
                    ficha: Some(&hueco),
                    ..Default::default()
                }
                .hacer();
            }
            let donde = l.cabeceras.get("sec-fetch-dest");
            if donde.is_some_and(|d| {
                ["iframe", "frame", "embed", "object"]
                    .iter()
                    .any(|s| d.as_bytes() == s.as_bytes())
            }) {
                // Dentro de otra página no hay sesión posible sin aflojar la galleta: se empieza otra vez en su propia pestaña.
                return Pagina {
                    titulo: "Pupitre se abre en su propia pestaña",
                    parrafo: "Así tu sesión está protegida y el escritorio ocupa toda la pantalla. Si ves esto siempre, quien administra Moodle puede evitarlo eligiendo «Nueva ventana» en la herramienta.",
                    v: Some(&v),
                    enlace: otra_vez(&v, &x, &f["pista"]),
                    ..Default::default()
                }
                .hacer();
            }
            let llegada = azar();
            nueva(
                bd,
                "lti_llegada",
                &json!({"plat":v.id,"galleta":f["galleta"],"nombre":galleta(&state),"x":x}),
                120.,
                None,
                &llegada,
            )?;
            Ok(salta(&format!("/api/lti/fin?f={llegada}"))?)
        })();
        // Lo que tarda se cuenta igual que lo que falla, como en la web de siempre.
        let r = match r {
            Err(Mal::Luego(_)) => no(
                502,
                "No se puede hablar con el aula virtual. Inténtalo dentro de un momento.",
            ),
            r => r,
        };
        en_pagina(r, Some(&v))
    }

    /// Último paso de la entrada desde un aula virtual.
    pub(super) fn lti_fin(&self, l: &Llega) -> Bien<Respuesta> {
        let suya = self.apuntar_moodle(|bd| {
            let ficha = l.campo("f").unwrap_or_default();
            let Some((_, f)) = usar(bd, "lti_llegada", &ficha)? else {
                return Ok(None);
            };
            Ok(plataforma(bd, texto_de(&f, "plat"), true)?.map(|v| (f, v)))
        })?;
        let suya = suya.filter(|(f, _)| {
            let trae = sesion::sha256(leer_galleta(&l.cabeceras, texto_de(f, "nombre")));
            trae.as_bytes()
                .ct_eq(texto_de(f, "galleta").as_bytes())
                .into()
        });
        let Some((f, v)) = suya else {
            return en_pagina(
                no(
                    403,
                    "Esta entrada empezó en otro navegador o ha caducado. Vuelve a abrir la actividad desde tu aula virtual.",
                ),
                None,
            );
        };
        let x = &f["x"];
        let quien = unida(&self.estado()?.bd.0, &v, texto_de(x, "sub"));
        let r = match quien {
            Ok(Some(q)) => self.entra(l, &v, &q, x, Modo::Salta),
            Ok(None) => {
                let alta = azar();
                let datos = json!({"plat":v.id,"x":x});
                nueva(&self.estado()?.bd.0, "lti_alta", &datos, 900., None, &alta)?;
                let mut r = salta("/#moodle-alta")?;
                poner(&mut r, ALTA, &alta, 900, "Strict")?;
                Ok(r)
            }
            Err(e) => Err(e),
        };
        let mut r = en_pagina(r, None)?;
        quitar(&mut r, texto_de(&f, "nombre"))?;
        Ok(r)
    }

    /// Pone al día curso y papel, abre la sesión y lleva a lo enlazado.
    fn entra(&self, l: &Llega, v: &Aula, q: &Cuenta, x: &Value, modo: Modo) -> Bien<Respuesta> {
        let act = self.apuntar_moodle(|bd| Actividad::apuntar(bd, v, q.p.id, x, segundos()?))?;
        let q = Cuenta::segura(&self.estado()?.bd.0, q.p.id)?;
        q.exigir(&self.estado()?.bd.0)?;
        let donde = self.como((l.q.ip, l.q.seguro), &q.p, |c| {
            contenido::abrir(c, &act, texto_de(x, "rol"))
        })?;
        let donde = donde.unwrap_or_else(|m| format!("/#moodle-fallo/{m}"));
        let dentro = self.apuntar_moodle(|bd| {
            Ok(entrada::abrir(
                bd,
                q.p.id,
                &l.q.huella,
                &l.q.ip.to_string(),
                segundos()?,
                Motivo::Aula {
                    proveedor: format!("moodle:{}", v.id),
                    mensaje: format!("Entra desde «{}»", v.nombre),
                },
            )?)
        })?;
        let mut r = match modo {
            Modo::Salta => salta(&donde)?,
            Modo::Datos => sesion::json_respuesta(StatusCode::OK, json!({"ir":donde})),
        };
        for g in dentro.headers().get_all(header::SET_COOKIE) {
            r.headers_mut().append(header::SET_COOKIE, g.clone());
        }
        Ok(r)
    }

    /// Quién viene de un aula virtual y aún no tiene cuenta.
    fn pendiente_moodle(bd: &Connection, l: &Llega, gastar: bool) -> Bien<Option<(Aula, Value)>> {
        let ficha = leer_galleta(&l.cabeceras, ALTA);
        let f = if gastar {
            usar(bd, "lti_alta", ficha)?.map(|(_, f)| f)
        } else {
            ver(bd, "lti_alta", ficha)?
        };
        let Some(mut f) = f else {
            return Ok(None);
        };
        let v = plataforma(bd, texto_de(&f, "plat"), true)?;
        Ok(v.map(|v| (v, f["x"].take())))
    }
    /// La gasta. Va en su propia transacción: aunque luego falle algo, no vuelve a valer.
    fn gastar_pendiente(&self, l: &Llega) -> Bien<(Aula, Value)> {
        let x = self.apuntar_moodle(|bd| Self::pendiente_moodle(bd, l, true))?;
        x.map_or_else(|| no(403, TARDE), Ok)
    }

    pub(super) fn lti_alta_ver(&self, l: &Llega) -> Bien<Respuesta> {
        let x = Self::pendiente_moodle(&self.estado()?.bd.0, l, false)?;
        let v = x.map_or(Value::Null, |(v, x)| {
            json!({"plataforma":v.nombre,"nombre":x["nombre"],"rol":x["rol"],"curso":x["curso"]["nombre"]})
        });
        Ok(sesion::json_respuesta(StatusCode::OK, v))
    }

    /// Crea la cuenta de quien viene de un aula virtual por primera vez.
    pub(super) fn lti_alta(&self, l: &Llega) -> Bien<Respuesta> {
        let nombre =
            claves::opcional(&l.datos()?, "nombre", "tu nombre", 60).or_else(|m| no(400, m))?;
        let (v, x) = self.gastar_pendiente(l)?;
        let q = self.apuntar_moodle(|bd| crear(bd, &v, &x, &nombre))?;
        self.hecha(l, &v, &q, &x)
    }
    fn hecha(&self, l: &Llega, v: &Aula, q: &Cuenta, x: &Value) -> Bien<Respuesta> {
        let mut r = self.entra(l, v, q, x, Modo::Datos)?;
        quitar(&mut r, ALTA)?;
        Ok(r)
    }

    /// Une la cuenta con la que se ha entrado con la identidad del aula virtual.
    pub(super) fn lti_enlazar(&self, l: &Llega) -> Bien<Respuesta> {
        let mut quien = None;
        let r = self.con_rol(l, (Rol::Alumno, true), |c| {
            let Some((v, _)) = Self::pendiente_moodle(c.bd, l, false)? else {
                return no(403, TARDE);
            };
            admite(&v, c.persona)?;
            quien = Some(c.persona.id);
            Ok(Cambio::json(StatusCode::OK, json!({}), None))
        })?;
        let Some(id) = quien else {
            return Ok(r);
        };
        // En un equipo de aula, la sesión abierta puede ser de otra persona.
        match self.demostrar(&l.datos()?, &l.q.huella) {
            Ok(q) if q.p.id == id => {}
            Ok(_) => return no(403, TARDE),
            Err(mudanzas::Fallo::Aviso(r)) => return Err(Mal::Aviso(r)),
            Err(mudanzas::Fallo::Interno(e)) => return Err(Mal::Interno(e)),
        }
        let (v, x) = self.gastar_pendiente(l)?;
        let q = self.apuntar_moodle(|bd| {
            let t = segundos()?;
            let q = Cuenta::segura(bd, id)?;
            admite(&v, &q.p)?;
            let r = bd.execute(
                "INSERT INTO lti_identidades(plataforma,sub,persona,creada,cuando) VALUES(?,?,?,0,?)",
                params![v.id, texto_de(&x, "sub"), id, t],
            );
            if let Err(e) = r {
                if e.sqlite_error_code() == Some(rusqlite::ErrorCode::ConstraintViolation) {
                    return no(409, "Tu cuenta ya está unida a otra persona de esa aula virtual. Pide a administración que la separe.");
                }
                return Err(e.into());
            }
            entrada::apuntar(bd, id, t, &format!("Une su cuenta con «{}»", v.nombre))?;
            Ok(q)
        })?;
        self.hecha(l, &v, &q, &x)
    }
}
