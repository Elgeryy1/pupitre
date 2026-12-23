//! Cursos del aula virtual: grupo, papel de cada persona y bajas.
//! Solo se quita lo que se puso desde aquí; lo puesto a mano en Pupitre no se toca.
use super::*;
use caseless::default_case_fold_str;
use cuentas::Cuenta;
use unicode_normalization::UnicodeNormalization;

/// Un grupo que no exista. Si se reutilizara uno con el mismo nombre, bastaría llamar igual a un curso para mandar sobre sus alumnos.
fn grupo_nuevo(bd: &Connection, categoria: &str, nombre: &str) -> Bien<String> {
    let base: String = nombre.nfc().filter(|c| imprimible(*c)).collect();
    let base: String = base.trim().chars().take(26).collect();
    let base = Some(base.trim())
        .filter(|s| !s.is_empty())
        .unwrap_or("Moodle");
    let tras =
        |t: &str| format!("SELECT substr(valor,instr(valor,'/')+1) FROM {t} WHERE con='grupo'");
    let tablas = ["docencia", "secundarios", "lti_cursos", "inscripciones"];
    let mut l = vec!["SELECT grupo FROM personas WHERE categoria=?".to_owned()];
    l.extend(tablas.map(|t| format!("SELECT grupo FROM {t}")));
    l.extend(["despliegue_para", "compartido"].map(tras));
    let usados = bd
        .prepare(&l.join(" UNION "))?
        .query_map([categoria], |r| {
            Ok(default_case_fold_str(
                &r.get::<_, Option<String>>(0)?.unwrap_or_default(),
            ))
        })?
        .collect::<rusqlite::Result<BTreeSet<_>>>()?;
    let (mut n, mut g) = (1, base.to_owned());
    while usados.contains(&default_case_fold_str(&g)) {
        n += 1;
        g = format!("{base} {n}");
    }
    Ok(g)
}

pub(super) struct Curso {
    pub id: i64,
    pub plataforma: String,
    pub nombre: String,
    pub grupo: String,
    pub lista: Option<String>,
    pub mirado: f64,
    pub fallo: String,
}
pub(super) fn curso(bd: &Connection, id: i64) -> Bien<Option<Curso>> {
    Ok(bd
        .query_row(
            "SELECT id,plataforma,nombre,grupo,lista,mirado,fallo FROM lti_cursos WHERE id=?",
            [id],
            |r| {
                Ok(Curso {
                    id: r.get(0)?,
                    plataforma: r.get(1)?,
                    nombre: r.get(2)?,
                    grupo: r.get(3)?,
                    lista: r.get(4)?,
                    mirado: r.get(5)?,
                    fallo: r.get(6)?,
                })
            },
        )
        .optional()?)
}

/// La persona queda en el curso, con su papel y sus grupos.
pub(super) fn miembro(bd: &Connection, v: &Aula, persona: i64, x: &Value, t: f64) -> Bien<Curso> {
    let (contexto, nombre) = (texto_de(&x["curso"], "id"), texto_de(&x["curso"], "nombre"));
    let hay: Option<(i64, String)> = bd
        .query_row(
            "SELECT id,grupo FROM lti_cursos WHERE plataforma=? AND contexto=?",
            [&v.id, contexto],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let id = match hay {
        None => {
            let nombre = if nombre.is_empty() { "Curso" } else { nombre };
            let grupo = grupo_nuevo(bd, &v.categoria, texto_de(&x["curso"], "nombre"))?;
            bd.execute(
                "INSERT INTO lti_cursos(plataforma,contexto,nombre,grupo) VALUES(?,?,?,?)",
                [&v.id, contexto, nombre, &grupo],
            )?;
            bd.last_insert_rowid()
        }
        Some((id, grupo)) => {
            // Se eliminó el grupo en Pupitre, pero el curso sigue en marcha.
            if grupo.is_empty() {
                let grupo = grupo_nuevo(bd, &v.categoria, nombre)?;
                bd.execute(
                    "UPDATE lti_cursos SET grupo=? WHERE id=?",
                    params![grupo, id],
                )?;
            }
            id
        }
    };
    bd.execute(
        "UPDATE lti_cursos SET lista=COALESCE(?,lista),nombre=COALESCE(NULLIF(?,''),nombre) WHERE id=?",
        params![x["lista"].as_str(), texto_de(&x["curso"], "titulo"), id],
    )?;
    bd.execute(
        "INSERT INTO lti_miembros VALUES(?,?,?) ON CONFLICT(curso,persona) DO UPDATE SET rol=excluded.rol",
        params![id, persona, texto_de(x, "rol")],
    )?;
    let suya = params![v.id, persona];
    if bd.execute(
        "UPDATE lti_identidades SET baja=0 WHERE plataforma=? AND persona=? AND baja=1",
        suya,
    )? > 0
    {
        bd.execute("UPDATE personas SET activa=1 WHERE id=?", [persona])?;
    }
    bd.execute(
        "UPDATE lti_identidades SET visto=?3 WHERE plataforma=?1 AND persona=?2",
        params![v.id, persona, t],
    )?;
    colocar(bd, &v.id, persona, t)?;
    curso(bd, id)?.ok_or_else(|| Mal::Interno("Falta el curso.".into()))
}

/// Rol y grupos según sus cursos.
pub(super) fn colocar(bd: &Connection, plat: &str, id: i64, t: f64) -> Bien<()> {
    let suya = params![plat, id];
    let (creada, dado): (bool, bool) = bd.query_row(
        "SELECT creada,rol_dado FROM lti_identidades WHERE plataforma=? AND persona=?",
        suya,
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let (mut rol, grupo): (String, String) =
        bd.query_row("SELECT rol,grupo FROM personas WHERE id=?", [id], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })?;
    let (mut lleva, mut va) = (vec![], vec![]);
    let mut l = bd.prepare("SELECT m.rol,c.grupo FROM lti_miembros m JOIN lti_cursos c ON c.id=m.curso WHERE c.plataforma=? AND m.persona=? AND c.grupo<>'' ORDER BY c.id")?;
    let mut l = l.query(suya)?;
    while let Some(r) = l.next()? {
        match r.get::<_, String>(0)?.as_str() {
            "docente" => lleva.push(r.get::<_, String>(1)?),
            "alumno" => va.push(r.get(1)?),
            _ => {}
        }
    }
    let nuevo = match rol.as_str() {
        "alumno" if !lleva.is_empty() => Some("docente"),
        "docente" if lleva.is_empty() && dado => Some("alumno"),
        _ => None,
    };
    if let Some(nuevo) = nuevo {
        rol = nuevo.to_owned();
        bd.execute("UPDATE personas SET rol=? WHERE id=?", params![rol, id])?;
        bd.execute(
            "UPDATE lti_identidades SET rol_dado=?3 WHERE plataforma=?1 AND persona=?2",
            params![plat, id, rol == "docente"],
        )?;
        entrada::apuntar(
            bd,
            id,
            t,
            &format!("Pasa a {rol} por su papel en los cursos del aula virtual"),
        )?;
        if rol == "alumno" {
            bd.execute("DELETE FROM docencia WHERE persona=?", [id])?;
        }
    }
    let puestos = bd
        .prepare("SELECT tabla,grupo FROM lti_puestos WHERE plataforma=? AND persona=?")?
        .query_map(suya, |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<BTreeSet<(String, String)>>>()?;
    let mut principal = grupo;
    if creada
        && !va.contains(&principal)
        && (principal.is_empty() || puestos.contains(&("principal".to_owned(), principal.clone())))
    {
        principal = va
            .first()
            .filter(|_| rol == "alumno")
            .cloned()
            .unwrap_or_default();
        bd.execute(
            "UPDATE personas SET grupo=? WHERE id=?",
            params![principal, id],
        )?;
    }
    let mut quiere = BTreeSet::new();
    if rol == "docente" {
        quiere.extend(lleva.into_iter().map(|g| ("docencia".to_owned(), g)));
    }
    if creada && va.contains(&principal) {
        quiere.insert(("principal".to_owned(), principal.clone()));
    }
    va.retain(|g| *g != principal);
    quiere.extend(va.into_iter().map(|g| ("secundarios".to_owned(), g)));
    for (tabla, g) in puestos.difference(&quiere) {
        // El nombre de la tabla sale de la base: solo valen estas dos.
        if matches!(tabla.as_str(), "docencia" | "secundarios") {
            bd.execute(
                &format!("DELETE FROM {tabla} WHERE persona=? AND grupo=?"),
                params![id, g],
            )?;
        }
        bd.execute(
            "DELETE FROM lti_puestos WHERE plataforma=? AND persona=? AND tabla=? AND grupo=?",
            params![plat, id, tabla, g],
        )?;
    }
    for (tabla, g) in quiere.difference(&puestos) {
        if tabla == "principal"
            || bd.execute(
                &format!("INSERT OR IGNORE INTO {tabla} VALUES(?,?)"),
                params![id, g],
            )? == 1
        {
            bd.execute(
                "INSERT INTO lti_puestos VALUES(?,?,?,?)",
                params![plat, id, tabla, g],
            )?;
        }
    }
    Ok(())
}

/// Deja de estar unida a la plataforma.
pub(super) fn fuera(bd: &Connection, plat: &str, id: i64, t: f64) -> Bien<()> {
    bd.execute(
        "DELETE FROM lti_miembros WHERE persona=?2 AND curso IN(SELECT id FROM lti_cursos WHERE plataforma=?1)",
        params![plat, id],
    )?;
    colocar(bd, plat, id, t)?;
    bd.execute(
        "DELETE FROM lti_identidades WHERE plataforma=? AND persona=?",
        params![plat, id],
    )?;
    Ok(())
}

/// ¿Pone notas en ese curso? Quien es docente de él, gestión de su categoría o administración.
pub(super) fn lleva(bd: &Connection, p: &Persona, c: &Curso) -> Bien<bool> {
    let hay = match p.rol {
        Rol::Admin => true,
        Rol::Gestor => bd
            .prepare("SELECT 1 FROM lti_plataformas WHERE id=? AND categoria=?")?
            .exists([&c.plataforma, &p.categoria])?,
        Rol::Docente => bd
            .prepare("SELECT 1 FROM lti_miembros WHERE curso=? AND persona=? AND rol='docente'")?
            .exists([c.id, p.id])?,
        _ => false,
    };
    Ok(hay)
}

const NO_CURSO: &str = "Ese curso no existe.";

/// Cambia el grupo de Pupitre que corresponde a un curso.
pub(super) fn grupo(c: &mut Contexto<'_>, id: i64) -> Bien<Cambio> {
    let grupo = claves::texto(c.datos, "grupo", "el grupo", 30).or_else(|m| no(400, m))?;
    let Some(x) = curso(c.bd, id)? else {
        return no(404, NO_CURSO);
    };
    c.bd.execute(
        "UPDATE lti_cursos SET grupo=? WHERE id=?",
        params![grupo, id],
    )?;
    let gente =
        c.bd.prepare("SELECT persona FROM lti_miembros WHERE curso=?")?
            .query_map([id], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<i64>>>()?;
    for q in gente {
        colocar(c.bd, &x.plataforma, q, c.ahora)?;
    }
    Ok(Cambio::bien(&format!(
        "El curso «{}» pasa al grupo {grupo}",
        x.nombre
    )))
}

struct Sigue {
    cuenta: Cuenta,
    sub: String,
    rol: String,
    creada: bool,
}

impl PortalSolo {
    /// Bajas y cambios de papel según la lista del curso. No crea cuentas: cada persona llega cuando entra.
    pub(super) fn revisar_lista(&self, c: &Curso, forzar: bool) -> Bien<(usize, usize)> {
        let (v, cliente, lista) = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let v = plataforma(bd, &c.plataforma, true)?;
            let (Some(v), Some(lista)) = (v, c.lista.as_ref().filter(|s| !s.is_empty())) else {
                return no(
                    409,
                    "El aula virtual no comparte la lista de este curso. Actívalo en la herramienta: «Aprovisionamiento de roles y nombres de IMS LTI».",
                );
            };
            bd.execute(
                "UPDATE lti_cursos SET mirado=? WHERE id=?",
                params![segundos()?, c.id],
            )?;
            let cliente = self.cliente_moodle(bd, &v)?;
            (v, cliente, lista)
        };
        let hay = cliente.miembros(lista).and_then(|hay| {
            if hay.is_empty() {
                return no(
                    502,
                    "El aula virtual ha devuelto una lista vacía. No se ha cambiado nada.",
                );
            }
            Ok(hay)
        });
        let r = hay.and_then(|hay| {
            self.apuntar_moodle(|bd| aplicar(bd, &v, c, &hay, forzar, segundos()?))
        });
        match r {
            Err(Mal::No(..) | Mal::Luego(_)) => {
                let (m, r) = match r {
                    Err(Mal::Luego(m)) => (
                        m,
                        no(
                            502,
                            "No se puede hablar con el aula virtual. Inténtalo dentro de un momento.",
                        ),
                    ),
                    Err(Mal::No(n, m)) => (m.clone(), no(n, m)),
                    _ => return r,
                };
                self.estado()?.bd.0.execute(
                    "UPDATE lti_cursos SET fallo=? WHERE id=?",
                    params![m.chars().take(200).collect::<String>(), c.id],
                )?;
                r
            }
            r => r,
        }
    }

    pub(super) fn revisar_curso(&self, l: &Llega, id: i64) -> Bien<Respuesta> {
        let mut cual = None;
        let mio = |x: &mut Contexto<'_>| match curso(x.bd, id)? {
            Some(c) if lleva(x.bd, x.persona, &c)? => Ok(c),
            _ => no(404, NO_CURSO),
        };
        let r = self.con_rol(l, (Rol::Docente, false), |x| {
            cual = Some(mio(x)?);
            Ok(Cambio::json(StatusCode::OK, json!({}), None))
        })?;
        let Some(c) = cual else {
            return Ok(r);
        };
        let (bajas, cambios) = self.revisar_lista(&c, true)?;
        let nota = format!(
            "Revisa el curso «{}»: {bajas} bajas y {cambios} cambios",
            c.nombre
        );
        // El papel de quien lo pide puede haber cambiado con la revisión; lo hecho, hecho está.
        self.con_rol(l, (Rol::Alumno, false), |_| {
            Ok(Cambio::json(
                StatusCode::OK,
                json!({"bajas":bajas,"cambios":cambios}),
                Some(nota),
            ))
        })
    }
}

fn aplicar(
    bd: &Connection,
    v: &Aula,
    c: &Curso,
    hay: &HashMap<String, &'static str>,
    forzar: bool,
    t: f64,
) -> Bien<(usize, usize)> {
    let l = bd
        .prepare("SELECT m.persona,m.rol,i.sub,i.creada FROM lti_miembros m JOIN lti_identidades i ON i.persona=m.persona AND i.plataforma=? WHERE m.curso=?")?
        .query_map(params![v.id, c.id], |r| {
            Ok((r.get::<_, i64>(0)?, r.get(1)?, r.get(2)?, r.get(3)?))
        })?
        .collect::<rusqlite::Result<Vec<(i64, String, String, bool)>>>()?;
    let total = l.len();
    let (mut bajas, mut cambios) = (vec![], vec![]);
    for (id, rol, sub, creada) in l {
        let Some(cuenta) = Cuenta::leer(bd, id)? else {
            continue;
        };
        let x = Sigue {
            cuenta,
            sub,
            rol,
            creada,
        };
        match hay.get(&x.sub).copied() {
            None => bajas.push(x),
            Some("docente") if !v.docentes => bajas.push(x),
            Some(r) if r != x.rol => cambios.push((x, r)),
            _ => {}
        }
    }
    if !forzar && bajas.len() >= 5 && bajas.len() * 2 > total {
        return no(
            409,
            format!(
                "De repente faltan {} de {total} personas. No se ha cambiado nada: pulsa «Revisar» si es correcto.",
                bajas.len()
            ),
        );
    }
    for x in &bajas {
        bd.execute(
            "DELETE FROM lti_miembros WHERE curso=? AND persona=?",
            [c.id, x.cuenta.p.id],
        )?;
    }
    for (x, rol) in &cambios {
        bd.execute(
            "UPDATE lti_miembros SET rol=? WHERE curso=? AND persona=?",
            params![rol, c.id, x.cuenta.p.id],
        )?;
    }
    for x in bajas.iter().chain(cambios.iter().map(|(x, _)| x)) {
        colocar(bd, &v.id, x.cuenta.p.id, t)?;
    }
    // Solo las cuentas que nacieron aquí y no tienen otra forma de entrar.
    for x in bajas.iter().filter(|x| x.creada) {
        let id = x.cuenta.p.id;
        let otro = bd
            .prepare("SELECT 1 FROM lti_miembros m JOIN lti_cursos k ON k.id=m.curso WHERE m.persona=? AND k.plataforma=?")?
            .exists(params![id, v.id])?;
        if !otro
            && bd.execute(
                "UPDATE personas SET activa=0 WHERE id=? AND activa=1 AND clave=? AND rol IN('alumno','docente') AND NOT EXISTS(SELECT 1 FROM identidades WHERE persona=personas.id)",
                params![id, EXTERNA],
            )? > 0
        {
            bd.execute(
                "UPDATE lti_identidades SET baja=1 WHERE plataforma=? AND persona=?",
                params![v.id, id],
            )?;
            entrada::apuntar(bd, id, t, &format!("Cuenta desactivada: ya no está en ningún curso de «{}». Sus escritorios se conservan", v.nombre))?;
        }
    }
    bd.execute("UPDATE lti_cursos SET fallo='' WHERE id=?", [c.id])?;
    Ok((bajas.len(), cambios.len()))
}
