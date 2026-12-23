//! Mudanzas: lo de una cuenta pasa a otra de la misma categoría, con un código o con el usuario y la contraseña de antes.
use super::*;
use base64ct::{Base64UrlUnpadded, Encoding};
use claves::vacio;
use reconocer::Externo;
use rusqlite::{OptionalExtension, Transaction};
use sesion::consultas::{cuota_guardada, cuota_personal, filas, uso_cuota};

const HORA: f64 = 3600.;
/// Desde que se entra, segundos en los que una cuenta sin contraseña propia puede hacer lo delicado.
const RECIENTE: f64 = 600.;

/// Lo que consulta o anula administración. Lo demás prueba códigos y contraseñas y lo atiende `mudar`:
/// el freno debe recordar los fallos aunque la transacción se revierta.
pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["acceso", "mudanzas"]) => Ruta::nueva(Rol::Admin, lista),
        (&Method::DELETE, ["acceso", "mudanzas", n]) if numero(n) => {
            Ruta::nueva(Rol::Admin, anular).en_persona()
        }
        _ => return None,
    })
}

pub(super) enum Fallo {
    Aviso(Box<Respuesta>),
    Interno(Error),
}
impl From<Error> for Fallo {
    fn from(e: Error) -> Self {
        Self::Interno(e)
    }
}
impl From<rusqlite::Error> for Fallo {
    fn from(e: rusqlite::Error) -> Self {
        Self::Interno(e.into())
    }
}
pub(super) type Res<T> = Result<T, Fallo>;
pub(super) fn no<T>(estado: StatusCode, m: &str) -> Res<T> {
    Err(Fallo::Aviso(Box::new(error(estado, m))))
}
pub(super) fn conflicto<T>(m: &str) -> Res<T> {
    no(StatusCode::CONFLICT, m)
}
fn permitir(cambio: Option<Cambio>) -> Res<()> {
    cambio.map_or(Ok(()), |c| Err(Fallo::Aviso(Box::new(c.respuesta))))
}
pub(super) fn frenar(freno: &freno::Freno, marcas: &[&str]) -> Res<()> {
    match freno.espera(marcas) {
        0 => Ok(()),
        n => no(
            StatusCode::TOO_MANY_REQUESTS,
            &format!("Demasiados intentos. Espera {n} segundos."),
        ),
    }
}
/// Un aviso revierte todo lo escrito.
pub(super) fn escribir(
    bd: &mut Escritor,
    f: impl FnOnce(&Transaction<'_>) -> Res<Respuesta>,
) -> Res<Respuesta> {
    let mut aviso = None;
    let r = bd.a_la_vez(|t| {
        f(t).map_err(|e| match e {
            Fallo::Interno(e) => e,
            Fallo::Aviso(r) => {
                aviso = Some(r);
                "Operación denegada.".into()
            }
        })
    });
    match aviso {
        Some(r) => Err(Fallo::Aviso(r)),
        None => Ok(r?),
    }
}

pub(super) struct Fila {
    pub(super) p: Persona,
    usuario: String,
    nombre: String,
    grupo: String,
    pub(super) clave: String,
    activa: bool,
    mudar: f64,
}
fn fila(bd: &Connection, donde: &str, valor: impl rusqlite::ToSql) -> Result<Option<Fila>, Error> {
    let Some((rol, mut x)) = bd
        .query_row(
            &format!("SELECT rol,id,categoria,usuario,nombre,grupo,clave,activa,mudar FROM personas WHERE {donde}=?"),
            [valor],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    Fila {
                        p: Persona { id: r.get(1)?, rol: Rol::Alumno, categoria: r.get(2)? },
                        usuario: r.get(3)?,
                        nombre: r.get(4)?,
                        grupo: r.get(5)?,
                        clave: r.get(6)?,
                        activa: r.get(7)?,
                        mudar: r.get(8)?,
                    },
                ))
            },
        )
        .optional()?
    else {
        return Ok(None);
    };
    x.p.rol = serde_json::from_value(json!(rol))?;
    Ok(Some(x))
}
/// Quien pide, comprobado otra vez en cada paso: la cuenta puede cambiar mientras se calcula la contraseña.
pub(super) fn quien(
    portal: &PortalSolo,
    bd: &Connection,
    huella: &str,
    ahora: f64,
    previa: bool,
) -> Res<Fila> {
    match portal.autorizar(bd, huella, ahora, Rol::Alumno, previa, true)? {
        Ok((c, _)) => {
            fila(bd, "id", c.persona.id)?.ok_or_else(|| Fallo::Interno("Falta la persona.".into()))
        }
        Err(r) => Err(Fallo::Aviso(Box::new(r.unwrap_or_else(pendiente)))),
    }
}

/// De quién son un usuario y una contraseña de antes.
enum Antes {
    Local,
    /// Quien ha reconocido un directorio, con su identificador fijo.
    Directorio(Externo, String),
    Nadie,
    /// Un directorio no contesta bien: no se sabe si existe.
    Fallo(Respuesta),
}

pub(super) fn contestar(r: Res<Respuesta>) -> Result<Respuesta, Error> {
    match r {
        Ok(r) => Ok(r),
        Err(Fallo::Aviso(r)) => Ok(*r),
        Err(Fallo::Interno(e)) => Err(e),
    }
}

impl PortalSolo {
    pub(super) fn mudar(
        &self,
        que: &str,
        d: Option<Value>,
        huella: &str,
        ip: &str,
        turno: &mut Option<Turno>,
    ) -> Result<Respuesta, Error> {
        let r = match que {
            "salida" => self.salida(d, huella),
            "anterior" => self.anterior(d, huella, ip, turno),
            _ => self.con_codigo(d, huella, que == "entrada"),
        };
        contestar(r)
    }

    /// Antes de cambiar cómo se entra en la cuenta, la contraseña otra vez. Quien no la tiene acaba de entrar.
    pub(super) fn demostrar(&self, d: &Value, huella: &str) -> Res<Fila> {
        let (yo, marca) = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let t = entrada::ahora()?;
            let yo = quien(self, bd, huella, t, false)?;
            let marca = format!("clave:{}", yo.usuario);
            if yo.clave == "externa$$" {
                let abierta = bd
                    .query_row("SELECT abierta FROM plazos WHERE huella=?", [huella], |r| {
                        r.get::<_, Option<f64>>(0)
                    })
                    .optional()?
                    .flatten();
                if !abierta.is_some_and(|x| x != 0. && (0. ..=RECIENTE).contains(&(t - x))) {
                    return no(
                        StatusCode::FORBIDDEN,
                        "Para confirmar que eres tú, sal, vuelve a entrar y repítelo antes de diez minutos.",
                    );
                }
            } else {
                frenar(&e.freno, &[&marca])?;
            }
            (yo, marca)
        };
        if yo.clave != "externa$$" {
            let valida = match d["clave"].as_str() {
                Some(s) => claves::coincide(&s.chars().take(1024).collect::<String>(), &yo.clave)?,
                None => false,
            };
            let freno = &mut self.estado()?.freno;
            if !valida {
                freno.fallo(&[&marca]);
                return no(StatusCode::FORBIDDEN, "La contraseña no es correcta.");
            }
            freno.olvidar(&marca);
        }
        Ok(yo)
    }

    /// Código de una hora, tras demostrar quién se es.
    fn salida(&self, d: Option<Value>, huella: &str) -> Res<Respuesta> {
        quien(self, &self.estado()?.bd.0, huella, entrada::ahora()?, false)?;
        let yo = self.demostrar(&datos(d)?, huella)?;
        escribir(&mut self.estado()?.bd, |bd| {
            let t = entrada::ahora()?;
            let vigente = quien(self, bd, huella, t, false)?;
            if vigente.clave != yo.clave {
                return conflicto("La cuenta ha cambiado. Inténtalo de nuevo.");
            }
            let codigo = Base64UrlUnpadded::encode_string(&rand::random::<[u8; 32]>());
            let ficha = sesion::sha256(&format!("mudanza:{codigo}"));
            bd.execute("UPDATE mudanzas SET estado='anulada' WHERE estado='pedida' AND ficha IN(SELECT huella FROM fichas WHERE tipo='mudanza' AND persona=?)",[yo.p.id])?;
            bd.execute(
                "DELETE FROM fichas WHERE caduca<? OR tipo='mudanza' AND persona=?",
                params![t, yo.p.id],
            )?;
            bd.execute(
                "INSERT INTO fichas VALUES(?,'mudanza',?,'{}',?)",
                params![ficha, yo.p.id, t + HORA],
            )?;
            bd.execute(
                "INSERT INTO mudanzas(ficha,de,estado,creado,caduca) VALUES(?,?,'pedida',?,?)",
                params![ficha, vigente.usuario, t, t + HORA],
            )?;
            apuntar(
                bd,
                t,
                huella,
                yo.p.id,
                "Pide un código para pasar sus cosas a otra cuenta",
            )?;
            Ok(sesion::json_respuesta(
                StatusCode::CREATED,
                json!({"codigo":codigo}),
            ))
        })
    }

    /// Mirar qué pasaría con un código, o usarlo. Si algo lo impide, el código se conserva y no se mueve nada.
    fn con_codigo(&self, d: Option<Value>, huella: &str, usar: bool) -> Res<Respuesta> {
        let mut e = self.estado()?;
        let Estado { bd, freno, .. } = &mut *e;
        escribir(bd, |bd| {
            let t = entrada::ahora()?;
            let a = quien(self, bd, huella, t, false)?;
            let d = datos(d)?;
            let marca = format!("mudanza:{}", a.p.id);
            frenar(freno, &[&marca])?;
            let codigo = d["codigo"]
                .as_str()
                .map(|s| {
                    s.trim_matches(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c))
                })
                .filter(|s| s.chars().count() < 200);
            let mut de = None;
            if let Some(s) = codigo {
                let ficha = sesion::sha256(&format!("mudanza:{s}"));
                let persona: Option<i64> = bd
                    .query_row(
                        "SELECT persona FROM fichas WHERE huella=? AND tipo='mudanza' AND caduca>?",
                        params![ficha, t],
                        |r| r.get(0),
                    )
                    .optional()?
                    .flatten();
                if let Some(i) = persona {
                    de = fila(bd, "id", i)?.filter(|x| x.activa).map(|x| (x, ficha));
                }
            }
            let Some((de, ficha)) = de else {
                freno.fallo(&[&marca]);
                return no(
                    StatusCode::NOT_FOUND,
                    "Ese código no existe o ha caducado. Pide otro desde la otra cuenta.",
                );
            };
            let (es, ps) = de_quien(bd, &de, &a)?;
            if !usar {
                let nombres = es
                    .iter()
                    .map(|x| {
                        let fin = if x.estado == "papelera" {
                            " (en la papelera)"
                        } else {
                            ""
                        };
                        format!("{}{fin}", x.nombre)
                    })
                    .collect::<Vec<_>>();
                return Ok(sesion::json_respuesta(
                    StatusCode::OK,
                    json!({"nombre":de.nombre,"usuario":de.usuario,"escritorios":nombres,"plantillas":ps}),
                ));
            }
            bd.execute("DELETE FROM fichas WHERE huella=?", [&ficha])?;
            mover(bd, &de, &a, &es, ps.len())?;
            bd.execute(
                "UPDATE mudanzas SET estado='hecha',a=?,hecha=?,cuantos=? WHERE ficha=?",
                params![a.usuario, t, cuantos(&es, &ps), ficha],
            )?;
            hecha(
                bd,
                t,
                huella,
                &a,
                &es,
                &ps,
                &format!("la cuenta {}", de.usuario),
            )
        })
    }

    /// Primero la contraseña de aquí y después los directorios, en orden. Ni crea ni pone al día nada.
    /// Como en Python, uno caído corta la búsqueda: la cuenta podría ser suya.
    fn la_de_antes(
        &self,
        usuario: &str,
        clave: &str,
        guardada: &str,
        turno: &mut Option<Turno>,
    ) -> Result<Antes, Error> {
        if usuario.is_empty() || clave.is_empty() {
            return Ok(Antes::Nadie);
        }
        if claves::coincide(clave, guardada)? {
            return Ok(Antes::Local);
        }
        if let Some(t) = turno {
            t.soltar_cifrado(); // lo que falta es esperar al directorio
        }
        let directorios = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            bd.prepare(
                "SELECT id FROM proveedores WHERE activo=1 AND tipo='ldap' ORDER BY creado,id",
            )?
            .query_map([], |f| f.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?
            .into_iter()
            .filter_map(|id| Externo::activo(bd, &id).transpose())
            .map(|v| {
                let v = v?;
                let secreto = configuracion_acceso::secreto(bd, &v.id)?;
                Ok((v, secreto))
            })
            .collect::<Result<Vec<_>, Error>>()?
        };
        for (v, secreto) in directorios {
            let hay = {
                let _turno =
                    tokio::runtime::Handle::current().block_on(self.turno_ldap.acquire())?;
                ldap_leer::autenticar(&v.cfg, secreto.as_deref(), usuario, clave)
            };
            match hay {
                Ok(Some(ident)) => {
                    let externo = ident["externo"]
                        .as_str()
                        .ok_or("Falta el identificador externo.")?;
                    return Ok(Antes::Directorio(v, externo.to_owned()));
                }
                Ok(None) => {}
                Err(r) => {
                    eprintln!("Directorio «{}» sin respuesta válida.", v.proveedor.nombre);
                    return Ok(Antes::Fallo(r));
                }
            }
        }
        Ok(Antes::Nadie)
    }

    /// Al cambiar de forma de entrar, a la cuenta nueva se le pregunta por la de antes hasta que conteste.
    fn anterior(
        &self,
        d: Option<Value>,
        huella: &str,
        ip: &str,
        turno: &mut Option<Turno>,
    ) -> Res<Respuesta> {
        let ya =
            || conflicto("Tu cuenta ya no espera nada de otra. Para traer algo, usa «Mi cuenta».");
        let (usuario, clave, guardada, marcas, yo) = {
            let mut e = self.estado()?;
            let Estado {
                bd,
                freno,
                preguntando,
                ..
            } = &mut *e;
            let t = entrada::ahora()?;
            let a = quien(self, &bd.0, huella, t, true)?;
            let d = datos(d)?;
            if a.mudar == 0. {
                return ya();
            }
            let nunca = d["no"] == true;
            if nunca || d["luego"] == true {
                return escribir(bd, |bd| {
                    bd.execute(
                        "UPDATE personas SET mudar=? WHERE id=?",
                        params![if nunca { 0. } else { t + 43200. }, a.p.id],
                    )?;
                    if nunca {
                        apuntar(bd, t, huella, a.p.id, "Dice que no tenía otra cuenta")?;
                    }
                    Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true})))
                });
            }
            let usuario = match &d["usuario"] {
                v if vacio(v) => String::new(),
                Value::String(_) => entrada::usuario(&d),
                v => v.to_string().to_lowercase().chars().take(64).collect(),
            };
            // Los mismos frenos que en la entrada: por aquí tampoco se prueban contraseñas ajenas.
            let marcas = [
                format!("mudanza:{}", a.p.id),
                format!("t:{usuario}"),
                format!("ip:{ip}"),
            ];
            frenar(freno, &marcas.each_ref().map(String::as_str))?;
            let clave = d["clave"]
                .as_str()
                .filter(|s| s.chars().count() <= 1024)
                .unwrap_or("")
                .to_owned();
            let guardada = fila(&bd.0, "usuario", &usuario)?
                .map(|x| x.clave)
                .unwrap_or_default();
            // De una en una: si no, muchas a la vez pasarían antes del primer fallo.
            if !preguntando.insert(a.p.id) {
                return no(
                    StatusCode::TOO_MANY_REQUESTS,
                    "Espera a que acabe el intento anterior.",
                );
            }
            (usuario, clave, guardada, marcas, a.p.id)
        };
        let hallada = self.la_de_antes(&usuario, &clave, &guardada, turno);
        let mut e = self.estado()?;
        let Estado {
            bd,
            freno,
            preguntando,
            ..
        } = &mut *e;
        preguntando.remove(&yo);
        let hallada = hallada?;
        escribir(bd, |bd| {
            let t = entrada::ahora()?;
            let a = quien(self, bd, huella, t, true)?;
            if a.mudar == 0. {
                return ya();
            }
            let marcas = marcas.each_ref().map(String::as_str);
            // Las cuentas y el proveedor pueden haber cambiado mientras se comprobaba la contraseña.
            let de = match hallada {
                Antes::Local => fila(bd, "usuario", &usuario)?.filter(|x| x.clave == guardada),
                Antes::Directorio(v, externo) => {
                    if !v.sigue(bd)? {
                        return conflicto("El proveedor ha cambiado. Inténtalo de nuevo.");
                    }
                    let persona = bd
                        .query_row(
                            "SELECT persona FROM identidades WHERE proveedor=? AND externo=?",
                            [&v.id, &externo],
                            |r| r.get::<_, i64>(0),
                        )
                        .optional()?;
                    // Desactivada y conocida por un directorio, Python no la distingue de una que no existe.
                    match persona {
                        Some(i) => fila(bd, "id", i)?.filter(|x| x.activa),
                        None => None,
                    }
                }
                Antes::Nadie => None,
                // Como en la entrada, cuenta como fallo pero no frena a toda el aula:
                // si no, con el directorio caído se probarían sin límite contraseñas de aquí.
                Antes::Fallo(r) => {
                    freno.fallo(&marcas[..2]);
                    return Err(Fallo::Aviso(Box::new(r)));
                }
            };
            let Some(de) = de else {
                freno.fallo(&marcas);
                return no(
                    StatusCode::FORBIDDEN,
                    "Ese usuario y esa contraseña no son de ninguna cuenta de antes.",
                );
            };
            if !de.activa {
                return conflicto(
                    "Esa cuenta está desactivada. Pregunta a tu docente o a quien gestiona las cuentas.",
                );
            }
            if de.p.id == a.p.id {
                return conflicto("Esa es la cuenta con la que has entrado ahora.");
            }
            let (es, ps) = de_quien(bd, &de, &a)?;
            mover(bd, &de, &a, &es, ps.len())?;
            bd.execute("INSERT INTO mudanzas(de,a,estado,creado,hecha,cuantos) VALUES(?1,?2,'hecha',?3,?3,?4)",params![de.usuario,a.usuario,t,cuantos(&es,&ps)])?;
            // Vacía y sin uso: que no quede una segunda puerta. Se puede volver a activar.
            if de.p.rol != Rol::Admin {
                bd.execute("UPDATE personas SET activa=0 WHERE id=?", [de.p.id])?;
                bd.execute("DELETE FROM sesiones WHERE persona=?", [de.p.id])?;
            }
            hecha(
                bd,
                t,
                huella,
                &a,
                &es,
                &ps,
                &format!("su cuenta anterior, {}", de.usuario),
            )
        })
    }
}

pub(super) fn datos(d: Option<Value>) -> Res<Value> {
    d.map_or_else(|| no(StatusCode::BAD_REQUEST, "Petición no válida."), Ok)
}

struct Escritorio {
    nombre: String,
    estado: String,
}
/// Escritorios y nombres de las plantillas que pasarían, si se puede.
fn de_quien(bd: &Connection, de: &Fila, a: &Fila) -> Res<(Vec<Escritorio>, Vec<String>)> {
    if de.p.id == a.p.id {
        return conflicto("El código es de esta misma cuenta. Entra con la otra y escríbelo allí.");
    }
    if de.p.categoria != a.p.categoria {
        return conflicto("Las dos cuentas deben ser de la misma categoría.");
    }
    if de.p.rol == Rol::Admin && a.p.rol != Rol::Admin {
        return conflicto(
            "Lo de una cuenta de administración solo puede pasar a otra de administración.",
        );
    }
    let es = bd
        .prepare("SELECT nombre,estado FROM escritorios WHERE dueno=? ORDER BY creado")?
        .query_map([de.p.id], |r| {
            Ok(Escritorio {
                nombre: r.get(0)?,
                estado: r.get(1)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let ps = bd
        .prepare("SELECT nombre FROM plantillas WHERE dueno=? ORDER BY creado")?
        .query_map([de.p.id], |r| r.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    if !ps.is_empty() && !a.p.al_menos(Rol::Docente) {
        return conflicto("La otra cuenta tiene plantillas y esta no puede tenerlas.");
    }
    let ocupados = es
        .iter()
        .filter(|e| !matches!(e.estado.as_str(), "apagado" | "error" | "papelera"))
        .map(|e| e.nombre.as_str())
        .take(5)
        .collect::<Vec<_>>();
    if !ocupados.is_empty() {
        return conflicto(&format!(
            "Para antes los escritorios de la otra cuenta: {}.",
            ocupados.join(", ")
        ));
    }
    Ok((es, ps))
}

/// Como json.dumps de Python: la columna se compara y la lee cualquiera de los dos.
fn cuantos(es: &[Escritorio], ps: &[String]) -> String {
    format!(
        r#"{{"escritorios": {}, "plantillas": {}}}"#,
        es.len(),
        ps.len()
    )
}
fn hecha(
    bd: &Connection,
    t: f64,
    huella: &str,
    a: &Fila,
    es: &[Escritorio],
    ps: &[String],
    origen: &str,
) -> Res<Respuesta> {
    let (n, m) = (es.len(), ps.len());
    bd.execute("UPDATE personas SET mudar=0 WHERE id=?", [a.p.id])?;
    apuntar(
        bd,
        t,
        huella,
        a.p.id,
        &format!("Trae lo de {origen}: {n} escritorios y {m} plantillas"),
    )?;
    Ok(sesion::json_respuesta(
        StatusCode::OK,
        json!({"escritorios":n,"plantillas":m}),
    ))
}

/// Cada plantilla se cuenta al llegar, como si se creara.
fn cabe_plantilla(bd: &Connection, a: &Fila) -> Res<()> {
    if a.p.rol == Rol::Admin {
        return Ok(());
    }
    let mia = cuota_personal(bd, &a.p)?;
    if let Some(tope) = mia["cuota"]["plantillas"].as_i64() {
        if tope == 0 {
            return conflicto(
                "Tu cuenta no puede crear plantillas. Si lo necesitas, pídelo a quien gestiona las cuentas.",
            );
        }
        if mia["uso"]["plantillas"].as_i64().unwrap_or_default() >= tope {
            let tirados: i64 = bd.query_row("SELECT count(*) FROM plantillas WHERE dueno=? AND estado IN('papelera','desechando')",[a.p.id],|r|r.get(0))?;
            let fin = match tirados {
                0 => "Elimina alguno o pide más a quien gestiona las cuentas.".to_owned(),
                1 => "Uno está en la papelera, que también cuenta: vacíala.".to_owned(),
                n => format!("{n} están en la papelera, que también cuenta: vacíala."),
            };
            let que = if tope == 1 { "plantilla" } else { "plantillas" };
            return conflicto(&format!("Has llegado a tu máximo de {tope} {que}. {fin}"));
        }
    }
    let (cat, g) = (&a.p.categoria, a.grupo.as_str());
    for (ambito, clave, grupo, nombre) in [
        (
            "limite-grupo",
            format!("{cat}/{g}"),
            Some(g),
            format!("el grupo {g}"),
        ),
        ("limite-categoria", cat.clone(), None, "la categoría".into()),
    ] {
        if grupo != Some("")
            && let Some(tope) = cuota_guardada(bd, ambito, &clave)?["plantillas"].as_i64()
            && uso_cuota(bd, None, cat, grupo, false)?["plantillas"]
                .as_i64()
                .unwrap_or_default()
                >= tope
        {
            return conflicto(&format!(
                "No caben más plantillas: {nombre} ha llegado a su máximo de {tope}."
            ));
        }
    }
    Ok(())
}

fn mover(bd: &Connection, de: &Fila, a: &Fila, es: &[Escritorio], plantillas: usize) -> Res<()> {
    let (viejo, nuevo) = (de.p.id, a.p.id);
    if bd
        .prepare("SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?")?
        .exists([nuevo.to_string()])?
    {
        return conflicto(&format!(
            "La cuenta de {} se está eliminando. Espera un momento.",
            a.nombre
        ));
    }
    if !es.is_empty() {
        permitir(despedir::caben(bd, &de.p, nuevo, "creador IS dueno")?)?;
    }
    bd.execute(
        "DELETE FROM enlaces WHERE escritorio IN(SELECT id FROM escritorios WHERE dueno=?)",
        [viejo],
    )?;
    bd.execute("UPDATE escritorios SET dueno=?1,creador=CASE WHEN creador=?2 THEN ?1 ELSE creador END WHERE dueno=?2",[nuevo,viejo])?;
    for _ in 0..plantillas {
        cabe_plantilla(bd, a)?;
        bd.execute("UPDATE plantillas SET dueno=? WHERE id=(SELECT id FROM plantillas WHERE dueno=? ORDER BY creado LIMIT 1)",[nuevo,viejo])?;
    }
    let (con_viejo, con_nuevo) = (viejo.to_string(), nuevo.to_string());
    bd.execute("INSERT OR IGNORE INTO compartido SELECT tipo,objeto,con,? FROM compartido WHERE con='persona' AND valor=?",[&con_nuevo,&con_viejo])?;
    bd.execute(
        "DELETE FROM compartido WHERE con='persona' AND valor=?",
        [&con_viejo],
    )?;
    // Lo de cada parte del portal
    bd.execute("UPDATE tarea_para SET persona=?1,nombre=?2,usuario=?3,grupo=?4 WHERE persona=?5 AND escritorio IN(SELECT id FROM escritorios WHERE dueno=?1)",params![nuevo,a.nombre,a.usuario,a.grupo,viejo])?;
    // Su sitio en cada despliegue pasa con el escritorio: si no, a la cuenta de antes le faltaría uno.
    for (con, valor) in [("persona", &con_nuevo), ("sin", &con_viejo)] {
        bd.execute("INSERT OR IGNORE INTO despliegue_para SELECT DISTINCT despliegue,?,? FROM escritorios WHERE dueno=? AND despliegue IS NOT NULL",params![con,valor,nuevo])?;
    }
    red_personal(bd, viejo, nuevo)?;
    bd.execute("UPDATE OR IGNORE practica_alumnos SET persona=?,nombre=?,usuario=?,grupo=? WHERE persona=?",params![nuevo,a.nombre,a.usuario,a.grupo,viejo])?;
    bd.execute(
        "UPDATE examen_puestos SET persona=?,nombre=? WHERE persona=?",
        params![nuevo, a.nombre, viejo],
    )?;
    for sql in [
        "INSERT OR IGNORE INTO despliegue_ocultos SELECT pieza,?1 FROM despliegue_ocultos WHERE persona=?2",
        "UPDATE papelera SET quien=?1 WHERE quien=?2",
        "UPDATE reservas SET persona=?1 WHERE persona=?2",
        "UPDATE horarios SET persona=?1 WHERE persona=?2",
        "UPDATE recados SET persona=?1 WHERE persona=?2",
        "UPDATE OR IGNORE lti_identidades SET persona=?1 WHERE persona=?2",
        "UPDATE OR IGNORE lti_miembros SET persona=?1 WHERE persona=?2",
        "UPDATE OR IGNORE lti_puestos SET persona=?1 WHERE persona=?2",
        "UPDATE OR IGNORE lti_notas SET persona=?1 WHERE persona=?2",
        "UPDATE OR IGNORE lti_entregas SET persona=?1 WHERE persona=?2",
        "UPDATE lti_recursos SET autor=?1 WHERE autor=?2",
        "UPDATE OR IGNORE maquinas_entregadas SET persona=?1 WHERE persona=?2",
        "UPDATE OR IGNORE maquinas_turno SET persona=?1 WHERE persona=?2",
        "UPDATE maquinas_pedidas SET autor=?1 WHERE autor=?2",
        "UPDATE examenes SET autor=?1 WHERE autor=?2",
        "UPDATE examen_videos SET persona=?1 WHERE persona=?2",
        "UPDATE OR REPLACE examen_extra SET persona=?1 WHERE persona=?2",
        "UPDATE OR REPLACE examen_intentos SET persona=?1 WHERE persona=?2",
        "UPDATE claves_ssh SET persona=?1 WHERE persona=?2",
    ] {
        bd.execute(sql, [nuevo, viejo])?;
    }
    if a.p.al_menos(Rol::Docente) {
        for sql in [
            "UPDATE medios SET dueno=? WHERE dueno=?",
            "UPDATE despliegues SET dueno=? WHERE dueno=?",
            "UPDATE tareas SET autor=? WHERE autor=?",
            "UPDATE practicas SET autor=? WHERE autor=?",
            "UPDATE practica_repartos SET autor=? WHERE autor=?",
        ] {
            bd.execute(sql, [nuevo, viejo])?;
        }
    }
    Ok(())
}

/// Si las dos tenían red personal, los escritorios que llegan pasan a la de quien los recibe.
fn red_personal(bd: &Connection, de: i64, a: i64) -> Res<()> {
    let red = |i: i64| {
        bd.query_row(
            "SELECT id,rango FROM redes WHERE clase='personal' AND dueno=?",
            [i],
            |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?)),
        )
        .optional()
    };
    let mia = red(a)?;
    if let (Some((vieja, _)), Some((nueva, rango))) = (red(de)?, &mia) {
        let es = bd
            .prepare("SELECT e.id,e.uuid,CASE WHEN e.red='internet' THEN e.red_sitio ELSE 0 END FROM escritorios e JOIN tarjetas t ON t.escritorio=e.id WHERE t.red=? AND e.dueno=?")?
            .query_map([vieja, a], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?
            .collect::<rusqlite::Result<Vec<(String, String, i64)>>>()?;
        for (i, uuid, internet) in es {
            for sql in [
                "DELETE FROM tarjetas WHERE escritorio=? AND red=?",
                "DELETE FROM enchufes WHERE escritorio=? AND red=?",
            ] {
                bd.execute(sql, params![i, vieja])?;
            }
            if bd
                .prepare("SELECT 1 FROM tarjetas WHERE escritorio=? AND red=?")?
                .exists(params![i, nueva])?
            {
                continue;
            }
            let orden: i64 = bd.query_row(
                "SELECT max(coalesce(max(orden),0),?,0)+1 FROM tarjetas WHERE escritorio=?",
                params![internet, i],
                |r| r.get(0),
            )?;
            permitir(crear::conectar(bd, &i, &uuid, *nueva, rango)?)?;
            bd.execute(
                "UPDATE tarjetas SET orden=? WHERE escritorio=? AND red=?",
                params![orden, i, nueva],
            )?;
        }
    }
    bd.execute(
        "UPDATE redes SET dueno=? WHERE dueno=? AND (clase='grupo' OR ?)",
        params![a, de, mia.is_none()],
    )?;
    Ok(())
}

// Administración
fn lista(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    c.bd.execute("UPDATE mudanzas SET estado='caducada' WHERE estado='pedida' AND (caduca<? OR ficha NOT IN(SELECT huella FROM fichas))",[c.ahora])?;
    let mut l = filas(
        c.bd,
        "SELECT id,de,a,estado,creado,caduca,hecha,cuantos FROM mudanzas ORDER BY id DESC LIMIT 200",
        [],
    )?;
    for x in &mut l {
        x["cuantos"] = match x["cuantos"].as_str().unwrap_or("") {
            "" => Value::Null,
            s => serde_json::from_str(s)?,
        };
    }
    let esperan = filas(
        c.bd,
        "SELECT id,nombre,usuario FROM personas WHERE mudar>0 AND activa=1 ORDER BY nombre LIMIT 500",
        [],
    )?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"mudanzas":l,"esperan":esperan}),
        None,
    ))
}

fn anular(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id: i64 = c.camino[2].parse()?;
    let x =
        c.bd.query_row(
            "SELECT ficha,de FROM mudanzas WHERE id=? AND estado='pedida'",
            [id],
            |r| Ok((r.get::<_, Option<String>>(0)?, r.get::<_, String>(1)?)),
        )
        .optional()?;
    let Some((ficha, de)) = x else {
        return Ok(ya_no_vale());
    };
    if c.bd.execute(
        "DELETE FROM fichas WHERE huella=? AND tipo='mudanza'",
        [ficha],
    )? == 0
    {
        return Ok(ya_no_vale());
    }
    c.bd.execute("UPDATE mudanzas SET estado='anulada' WHERE id=?", [id])?;
    Ok(Cambio::bien(&format!(
        "Anula el código para pasar lo de {de} a otra cuenta"
    )))
}
fn ya_no_vale() -> Cambio {
    personas::conflicto("Ese código ya no vale: se ha usado o ha caducado.")
}
