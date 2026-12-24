//! De una identidad externa a una cuenta de aquí. El enlace es siempre proveedor + identificador fijo, nunca el correo ni el nombre.
use super::{
    ajustes_correo::imprimible,
    atribuir_externo::{Reparto, dominio, repartir},
    avisos_solos,
    claves::vacio,
    guardar_proveedor::{Proveedor, anterior},
    *,
};
use rusqlite::OptionalExtension;
use std::collections::BTreeSet;
use unicode_normalization::UnicodeNormalization;

pub(super) const EXTERNA: &str = "externa$$";

/// Un proveedor como estaba al empezar. Tras hablar con la red se comprueba que sigue igual.
pub(super) struct Externo {
    pub id: String,
    pub proveedor: Proveedor,
    pub cfg: Value,
}

impl Externo {
    pub(super) fn activo(bd: &Connection, id: &str) -> Result<Option<Self>, Error> {
        let Some(proveedor) = anterior(bd, id)?.filter(|p| p.activo) else {
            return Ok(None);
        };
        Ok(Some(Self {
            id: id.to_owned(),
            cfg: serde_json::from_str(&proveedor.ajustes)?,
            proveedor,
        }))
    }

    pub(super) fn sigue(&self, bd: &Connection) -> Result<bool, Error> {
        Ok(anterior(bd, &self.id)?.as_ref() == Some(&self.proveedor))
    }
}

#[derive(Clone)]
pub(super) struct Cuenta {
    pub persona: Persona,
    grupo: String,
    pub activa: bool,
    sin_correo: bool,
}

impl Cuenta {
    /// El texto del mantenimiento, si no la deja entrar.
    pub(super) fn bloqueo(&self, bd: &Connection) -> Result<Option<String>, Error> {
        if self.persona.rol == Rol::Admin {
            return Ok(None);
        }
        sesion::mantenimiento(bd, &self.persona.categoria)
    }
}

pub(super) fn fuera() -> Respuesta {
    error(
        StatusCode::FORBIDDEN,
        "Tu cuenta es correcta, pero no tiene permiso para entrar en este portal. Avisa a administración.",
    )
}

/// De quién es esa identidad. Ni crea ni pone al día nada.
pub(super) fn dueno(bd: &Connection, v: &Externo, ident: &Value) -> Result<Option<i64>, Error> {
    let externo = ident["externo"].as_str().unwrap_or_default();
    Ok(buscar(bd, &v.id, externo)?.map(|c| c.persona.id))
}

fn buscar(bd: &Connection, proveedor: &str, externo: &str) -> Result<Option<Cuenta>, Error> {
    let fila = bd
        .query_row(
            "SELECT p.id,p.categoria,p.grupo,p.activa,p.correo='',p.rol
             FROM identidades i JOIN personas p ON p.id=i.persona WHERE i.proveedor=? AND i.externo=?",
            [proveedor, externo],
            |r| {
                Ok((
                    Cuenta {
                        persona: Persona {
                            id: r.get(0)?,
                            categoria: r.get(1)?,
                            rol: Rol::Alumno,
                        },
                        grupo: r.get(2)?,
                        activa: r.get(3)?,
                        sin_correo: r.get(4)?,
                    },
                    r.get::<_, String>(5)?,
                ))
            },
        )
        .optional()?;
    let Some((mut c, rol)) = fila else {
        return Ok(None);
    };
    c.persona.rol = serde_json::from_value(json!(rol))?;
    Ok(Some(c))
}

fn usuario_libre(bd: &Connection, ident: &Value) -> Result<String, Error> {
    for campo in ["usuario", "correo"] {
        let base = ident[campo].as_str().unwrap_or_default();
        let base = base.split('@').next().unwrap_or_default();
        let plano: String = base.nfkd().filter(char::is_ascii).collect();
        let mut limpio = String::new();
        for c in plano.to_ascii_lowercase().chars() {
            if c.is_ascii_alphanumeric() || "._-".contains(c) {
                limpio.push(c);
            } else if !limpio.ends_with('\0') {
                limpio.push('\0'); // un tramo de caracteres que no valen es un solo punto
            }
        }
        let limpio = limpio.replace('\0', ".");
        let mut limpio = limpio
            .trim_matches(|c| matches!(c, '.' | '_' | '-'))
            .to_owned();
        limpio.truncate(27);
        if limpio.len() >= 2 {
            return preparar_clase::libre(bd, &limpio);
        }
    }
    preparar_clase::usuario(bd, ident["nombre"].as_str().unwrap_or_default())
}

/// Cuenta sin contraseña propia. Si ya hay otra con el mismo usuario o correo, no se tocan ni se juntan.
pub(super) fn crear(
    bd: &Connection,
    proveedor: &str,
    ident: &Value,
    lugar: (&str, Rol, &str),
    nombre: &str,
    t: f64,
) -> Result<i64, Error> {
    let nombre = [
        nombre,
        ident["nombre"].as_str().unwrap_or_default(),
        ident["usuario"].as_str().unwrap_or_default(),
        "Sin nombre",
    ]
    .into_iter()
    .find(|s| !s.is_empty())
    .unwrap_or_default();
    let junto = |s: &str| s.split_whitespace().collect::<Vec<_>>().join(" ");
    let nombre: String = junto(nombre)
        .chars()
        .take(60)
        .filter(|c| imprimible(*c))
        .collect();
    let nombre = match junto(&nombre) {
        s if s.is_empty() => "Sin nombre".to_owned(),
        s => s,
    };
    let usuario = usuario_libre(bd, ident)?;
    let id = personas::insertar_con(bd, &usuario, &nombre, lugar, EXTERNA, t, false)?;
    let correo = (ident["correo_fiable"] == true)
        .then_some(&ident["correo"])
        .and_then(identidades_acceso::correo)
        .unwrap_or_default();
    let mudanza = match anterior(bd, proveedor)? {
        Some(p) => !vacio(&serde_json::from_str::<Value>(&p.ajustes)?["mudanza"]),
        None => false,
    };
    bd.execute(
        "UPDATE personas SET correo=?,mudar=? WHERE id=?",
        params![correo, f64::from(mudanza), id],
    )?;
    bd.execute(
        "INSERT INTO identidades(proveedor,externo,persona,cuando) VALUES(?,?,?,?)",
        params![proveedor, ident["externo"].as_str(), id, t],
    )?;
    Ok(id)
}

/// Pone los grupos que da el proveedor y quita los que dio antes y ya no. Los puestos a mano no se tocan.
fn docencia(bd: &Connection, id: i64, rol: Rol, grupos: &[String]) -> Result<(), Error> {
    let nuevos: BTreeSet<&str> = grupos
        .iter()
        .filter(|_| rol == Rol::Docente)
        .map(String::as_str)
        .collect();
    let antes = bd
        .prepare("SELECT grupo FROM docencia_externa WHERE persona=?")?
        .query_map([id], |r| r.get(0))?
        .collect::<rusqlite::Result<BTreeSet<String>>>()?;
    for g in antes.iter().filter(|g| !nuevos.contains(g.as_str())) {
        for tabla in ["docencia", "docencia_externa"] {
            bd.execute(
                &format!("DELETE FROM {tabla} WHERE persona=? AND grupo=?"),
                params![id, g],
            )?;
        }
    }
    for g in nuevos.into_iter().filter(|g| !antes.contains(*g)) {
        if bd.execute("INSERT OR IGNORE INTO docencia VALUES(?,?)", params![id, g])? == 1 {
            bd.execute("INSERT INTO docencia_externa VALUES(?,?)", params![id, g])?;
        }
    }
    Ok(())
}

fn no<T>(m: &str) -> Result<Result<T, Respuesta>, Error> {
    Ok(Err(error(StatusCode::CONFLICT, m)))
}

/// La cuenta de esa identidad: la que ya tenía, puesta al día, o una nueva si hay alta automática. None si no hay.
/// Una negativa no deshace la transacción: antes de darla solo se ha podido apuntar el motivo.
pub(super) fn reconocer(
    bd: &Connection,
    v: &Externo,
    ident: &Value,
    t: f64,
) -> Result<Result<Option<Cuenta>, Respuesta>, Error> {
    let cfg = &v.cfg;
    let externo = ident["externo"]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or("Falta el identificador externo.")?;
    let actual = buscar(bd, &v.id, externo)?;
    if actual.as_ref().is_some_and(|p| !p.activa) {
        return Ok(Ok(actual));
    }
    let recalcular = !vacio(&cfg["recalcular"]);
    match actual {
        None if vacio(&cfg["alta"]) => {
            return Ok(if dominio(cfg, ident) {
                Ok(None)
            } else {
                Err(fuera())
            });
        }
        None => {
            let Some(r) = repartir(bd, cfg, ident)? else {
                return Ok(Err(fuera()));
            };
            if personas::baja(bd, &r.categoria)? {
                return no("Esa categoría se está eliminando.");
            }
            if let Some(m) = personas::cupo(bd, &r.categoria, &r.grupo, 1, false)? {
                return no(&m);
            }
            let id = crear(bd, &v.id, ident, (&r.grupo, r.rol, &r.categoria), "", t)?;
            avisos_solos::firmar(
                bd,
                &format!("el acceso con «{}»", v.proveedor.nombre),
                None,
                t,
            )?;
            docencia(bd, id, r.rol, &r.docencia)?;
            entrada::apuntar(
                bd,
                id,
                t,
                &format!(
                    "Cuenta creada al entrar con {} ({})",
                    v.proveedor.nombre,
                    r.rol.nombre()
                ),
            )?;
        }
        Some(p) if recalcular => {
            let Some(r) = repartir(bd, cfg, ident)? else {
                return Ok(Err(fuera()));
            };
            if let Err(m) = poner_al_dia(bd, v, &p, r, t)? {
                return Ok(Err(m));
            }
        }
        Some(_) if !dominio(cfg, ident) => return Ok(Err(fuera())),
        Some(_) => {}
    }
    let cuenta = buscar(bd, &v.id, externo)?.ok_or("Falta la cuenta reconocida.")?;
    if cuenta.sin_correo
        && ident["correo_fiable"] == true
        && let Some(correo) = identidades_acceso::correo(&ident["correo"])
    {
        bd.execute(
            "UPDATE personas SET correo=? WHERE id=?",
            params![correo, cuenta.persona.id],
        )?;
    }
    bd.execute(
        "UPDATE identidades SET visto=? WHERE proveedor=? AND externo=?",
        params![t, v.id, externo],
    )?;
    Ok(Ok(Some(cuenta)))
}

fn poner_al_dia(
    bd: &Connection,
    v: &Externo,
    p: &Cuenta,
    r: Reparto,
    t: f64,
) -> Result<Result<(), Respuesta>, Error> {
    let (yo, nombre) = (&p.persona, &v.proveedor.nombre);
    let Reparto {
        categoria,
        mut grupo,
        mut rol,
        docencia: grupos,
    } = r;
    let otra = categoria != yo.categoria;
    if otra && personas::baja(bd, &categoria)? {
        return no("Tu categoría se está eliminando. Avisa a quien gestiona las cuentas.");
    }
    let lugar = |g: &str| {
        if g.is_empty() {
            "sin grupo".to_owned()
        } else {
            g.to_owned()
        }
    };
    if (otra || grupo != p.grupo)
        && let Some(m) = personas::cupo(bd, &categoria, &grupo, 1, !otra)?
    {
        let aviso = format!(
            "{nombre} no puede pasar su cuenta a {categoria}, {}. {m}",
            lugar(&grupo)
        );
        entrada::apuntar(bd, yo.id, t, &aviso)?;
        if otra {
            return no(&m); // donde estaba ya no le toca: como a una cuenta nueva sin sitio
        }
        grupo.clone_from(&p.grupo); // sigue donde estaba hasta que haya sitio
    }
    let tope = serde_json::from_value::<Rol>(v.cfg["rol_maximo"].clone()).unwrap_or(Rol::Admin);
    if yo.rol > tope {
        rol = yo.rol; // lo ha puesto alguien a mano, por encima de lo que da este proveedor: tampoco lo quita
    }
    if yo.rol == Rol::Admin
        && rol != Rol::Admin
        && !bd
            .prepare("SELECT 1 FROM personas WHERE rol='admin' AND activa=1 AND id<>?")?
            .exists([yo.id])?
    {
        rol = Rol::Admin; // sin el último admin, nadie podría gestionar el portal
    }
    if otra || rol != yo.rol || grupo != p.grupo {
        if otra {
            editar::trasladar(bd, yo, &categoria)?;
        }
        if rol != Rol::Docente {
            bd.execute("DELETE FROM docencia WHERE persona=?", [yo.id])?;
        }
        bd.execute(
            "UPDATE personas SET rol=?,categoria=?,grupo=? WHERE id=?",
            params![rol.nombre(), categoria, grupo, yo.id],
        )?;
        bd.execute(
            "DELETE FROM secundarios WHERE persona=? AND grupo=?",
            params![yo.id, grupo],
        )?;
        avisos_solos::firmar(bd, &format!("el acceso con «{nombre}»"), None, t)?;
        entrada::apuntar(
            bd,
            yo.id,
            t,
            &format!(
                "{nombre} cambia su cuenta: {}, {categoria}, {}",
                rol.nombre(),
                lugar(&grupo)
            ),
        )?;
    }
    docencia(bd, yo.id, rol, &grupos)?;
    Ok(Ok(()))
}

/// Une una identidad a la cuenta de quien ha demostrado ser quien es.
pub(super) fn enlazar(
    bd: &Connection,
    v: &Externo,
    ident: &Value,
    persona: i64,
    t: f64,
) -> Result<Option<Respuesta>, Error> {
    if !dominio(&v.cfg, ident) {
        return Ok(Some(fuera()));
    }
    let externo = ident["externo"]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or("Falta el identificador externo.")?;
    if bd.execute(
        "INSERT OR IGNORE INTO identidades(proveedor,externo,persona,cuando) VALUES(?,?,?,?)",
        params![v.id, externo, persona, t],
    )? == 0
    {
        return Ok(Some(error(
            StatusCode::CONFLICT,
            "Esa cuenta ya está vinculada a otra persona, o ya tienes una de ese proveedor.",
        )));
    }
    let aviso = format!("Vincula su cuenta de {}", v.proveedor.nombre);
    entrada::apuntar(bd, persona, t, &aviso)?;
    Ok(None)
}
