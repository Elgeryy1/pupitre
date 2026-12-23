//! Lo que las partes de clase, recursos y almacenaje añaden a `GET /api/estado`.
//! Cada persona lo pide cada 1 a 3 segundos: las consultas no dependen de cuántos escritorios ni tareas haya.
use super::*;
use chrono::Local;
use directo::Aula;
use pupitre::horarios::{Orden, Servicio};
use recursos::Fallo;
use rusqlite::{Transaction, params_from_iter};
use sesion::consultas::{GOBIERNA, filas, horarios_de};
use std::{
    collections::{HashMap, HashSet},
    time::Instant,
};

/// Cada cuánto se vuelve a mirar qué se va a parar.
const REPASO: Duration = Duration::from_secs(5);
/// Con cuánto tiempo se avisa del fin de una reserva.
const AVISO: f64 = 900.;

/// Lo que se parará pronto. Es lo mismo para todo el mundo: se calcula una vez y vale unos segundos.
#[derive(Default)]
pub(super) struct Finales {
    mirado: Option<Instant>,
    /// Por escritorio: la hora, por qué y el número del horario.
    lista: HashMap<String, (f64, &'static str, i64)>,
}

/// Para los horarios, solo hace falta saber qué no se puede parar.
struct EnExamen(HashSet<String>);
impl Servicio for EnExamen {
    fn ocupado(&self, _: &str) -> bool {
        false
    }
    fn sin_paradas(&self, id: &str) -> Option<String> {
        self.0.contains(id).then(String::new)
    }
    fn ejecutar(&mut self, _: &str, _: Orden) -> Result<(), String> {
        Err("Aquí solo se consulta.".into())
    }
}

impl Finales {
    fn repasar(&mut self, bd: &Connection) {
        if self.mirado.is_some_and(|t| t.elapsed() < REPASO) {
            return;
        }
        self.mirado = Some(Instant::now());
        // Un horario estropeado no deja a nadie sin su página.
        match segundos().and_then(|ahora| finales(bd, ahora)) {
            Ok(l) => self.lista = l,
            Err(e) => eprintln!("No se ha podido mirar qué se va a parar: {e}"),
        }
    }
}

fn finales(
    bd: &Connection,
    ahora: f64,
) -> Result<HashMap<String, (f64, &'static str, i64)>, Error> {
    let dentro = EnExamen(
        bd.prepare("SELECT escritorio FROM examen_puestos WHERE fase<>'hecho'")?
            .query_map([], |f| f.get(0))?
            .collect::<rusqlite::Result<_>>()?,
    );
    let mut res: HashMap<_, _> = horarios_de(bd)
        .por_parar(&dentro, Local::now().naive_local())
        .map_err(|_| "No se han podido leer los horarios.")?
        .into_iter()
        .map(|(id, (t, h))| (id, (t as f64, "horario", h)))
        .collect();
    let mut consulta = bd.prepare(
        "SELECT u.escritorio,u.hasta FROM usa u JOIN recursos r ON r.id=u.recurso AND r.obligatoria=1 WHERE u.hasta>? AND u.hasta<?",
    )?;
    for x in consulta.query_map([ahora, ahora + AVISO], |f| Ok((f.get(0)?, f.get(1)?)))? {
        let (id, hasta): (String, f64) = x?;
        if !dentro.0.contains(&id) && res.get(&id).is_none_or(|x| x.0 > hasta) {
            res.insert(id, (hasta, "reserva", 0));
        }
    }
    let (cuando, sobran) = reservas::sobran(bd, ahora, |id| dentro.0.contains(id))?;
    if cuando > ahora {
        for id in sobran {
            res.entry(id).or_insert((cuando, "sitio", 0));
        }
    }
    Ok(res)
}

/// Lo que hace falta además de la base.
pub(super) struct Partes<'a> {
    pub aula: &'a mut Aula,
    pub finales: &'a mut Finales,
    pub motor: &'a Simulado,
    /// Si hay una copia de seguridad en marcha.
    pub copiando: bool,
}
impl Estado {
    pub(super) fn partes(
        &mut self,
        copiando: bool,
    ) -> Result<(Transaction<'_>, Partes<'_>), Error> {
        let partes = Partes {
            aula: &mut self.aula,
            finales: &mut self.finales,
            motor: &self.motor,
            copiando,
        };
        Ok((self.bd.0.transaction()?, partes))
    }
}

fn lista<'a>(res: &'a mut Value, campo: &str) -> Result<&'a mut Vec<Value>, Error> {
    Ok(res[campo].as_array_mut().ok_or("Falta una lista.")?)
}
fn texto<'a>(x: &'a Value, campo: &str) -> Result<&'a str, Error> {
    Ok(x[campo].as_str().ok_or("Falta un dato.")?)
}
/// Saca una columna que solo servía para repartir.
fn sacar(x: &mut Value, campo: &str) -> Value {
    x.as_object_mut()
        .and_then(|x| x.remove(campo))
        .unwrap_or_default()
}

impl Partes<'_> {
    /// `res` ya trae los escritorios que ve esa persona, sin los ocultos.
    pub(super) fn poner(self, bd: &Connection, p: &Persona, res: &mut Value) -> Result<(), Error> {
        self.aula.visto(p.id);
        if p.al_menos(Rol::Docente) {
            despliegues(bd, p, res)?;
            aula_docente(bd, p, self.aula, res)?;
            res["tareas"] = tareas(bd, p)?.into();
            // Con libvirt habrá que medirlo antes de coger el estado, por si el disco no contesta.
            res["recursos"]["disco_libre"] = json!(self.motor.espacio()?.1 >> 30 << 30);
        } else {
            res["mensajes"] = directo::mensajes_de(bd, p.id)?.into();
            let muestra = self.aula.muestra_de(bd, p)?;
            res["muestra"] = muestra.map_or(Value::Null, directo::Muestra::json);
            let visibles = lista(res, "escritorios")?;
            let visibles: HashSet<_> = visibles.iter().filter_map(|e| e["id"].as_str()).collect();
            let mut tareas = directo::tareas_de(bd, p.id, None)?;
            tareas.retain(|t| {
                t["escritorio"]
                    .as_str()
                    .is_some_and(|e| visibles.contains(e))
            });
            res["tareas"] = tareas.into();
        }
        self.finales.repasar(bd);
        recursos(bd, p, &self.finales.lista, res)?;
        if p.rol == Rol::Admin {
            res["copias"] = copias(bd, self.copiando, segundos()?)?;
        }
        Ok(())
    }
}

// Despliegues
/// Los que ve ?1, ?2 y ?3: rol, categoría y número.
const LLEGA: &str = "(?1='admin' OR ?1='gestor' AND d.categoria=?2
    OR ?1='docente' AND (d.dueno=?3 OR d.id IN (SELECT despliegue FROM codocentes WHERE persona=?3)))";
/// Si el responsable `q` lleva el grupo `x.valor`, como `Persona::lleva_grupo`.
const LLEVA: &str = "coalesce(x.valor LIKE '%/_%' AND (q.rol='admin' OR substr(x.valor,1,instr(x.valor,'/')-1)=q.categoria
    AND (q.rol='gestor' OR q.rol='docente' AND EXISTS(
        SELECT 1 FROM docencia WHERE persona=q.id AND grupo=substr(x.valor,instr(x.valor,'/')+1)))),0)";

fn despliegues(bd: &Connection, p: &Persona, res: &mut Value) -> Result<(), Error> {
    let yo = params![p.rol.nombre(), p.categoria, p.id];
    let mut l = filas(
        bd,
        &format!(
            "SELECT d.id,d.nombre,d.detalle,d.dueno,d.categoria,d.visible,d.restaurable,d.creado,d.borrando,
            p.nombre dueno_nombre,{GOBIERNA} mio
            FROM despliegues d LEFT JOIN personas p ON p.id=d.dueno WHERE {LLEGA} ORDER BY d.creado DESC"
        ),
        params![p.rol.nombre(), p.categoria, p.id, true],
    )?;
    let mut por = HashMap::new();
    for (n, d) in l.iter_mut().enumerate() {
        d["mio"] = json!(d["mio"] == 1);
        for campo in ["piezas", "para", "gente", "codocentes", "sin_docente"] {
            d[campo] = json!([]);
        }
        por.insert(texto(d, "id")?.to_owned(), n);
    }
    let suyos = format!("IN (SELECT d.id FROM despliegues d WHERE {LLEGA})");
    for (campo, sql) in [
        (
            "piezas",
            format!(
                "SELECT z.id,z.despliegue,z.nombre,z.plantilla,z.ram,z.cpu,z.red,t.nombre plantilla_nombre
                FROM despliegue_piezas z LEFT JOIN plantillas t ON t.id=z.plantilla WHERE z.despliegue {suyos} ORDER BY z.creado"
            ),
        ),
        (
            "para",
            format!(
                "SELECT x.despliegue,x.con,x.valor,{LLEVA} lleva FROM despliegue_para x JOIN despliegues y ON y.id=x.despliegue
                LEFT JOIN personas q ON q.id=y.dueno WHERE x.con<>'sin' AND x.despliegue {suyos} ORDER BY x.con,x.valor"
            ),
        ),
        (
            "codocentes",
            format!(
                "SELECT c.despliegue,p.id,p.nombre FROM codocentes c JOIN personas p ON p.id=c.persona
                WHERE c.despliegue {suyos} ORDER BY p.id"
            ),
        ),
        ("gente", despliegues::sql_gente(&suyos)),
    ] {
        for mut x in filas(bd, &sql, yo)? {
            let id = sacar(&mut x, "despliegue");
            let Some(d) = id.as_str().and_then(|id| por.get(id)).map(|n| &mut l[*n]) else {
                continue;
            };
            // Grupos que su responsable ya no lleva.
            if sacar(&mut x, "lleva") == 0 && x["con"] == "grupo" {
                let grupo = texto(&x, "valor")?.split_once('/').map_or("", |x| x.1);
                lista(d, "sin_docente")?.push(grupo.into());
            }
            lista(d, campo)?.push(x);
        }
    }
    for d in &mut l {
        lista(d, "sin_docente")?.sort_by(|a, b| a.as_str().cmp(&b.as_str()));
    }
    res["despliegues"] = l.into();
    res["enlaces"] = json!(despliegues::con_enlaces(bd)?);
    Ok(())
}

// Aula
/// Lo que esa persona puso o puede quitar. Quien no puede quitarlo tampoco recibe su número.
fn ve(bd: &Connection, p: &Persona, x: &directo::Puesto) -> Result<Option<Value>, Error> {
    if x.persona != p.id {
        match x.ambito.gobierna(bd, p) {
            Ok(()) => (),
            Err(Fallo::Interno(e)) => return Err(e),
            Err(_) => return Ok(None),
        }
    }
    let a = &x.ambito;
    let mut ambito = json!({"tipo":a.tipo(),"valor":a.valor,"nombre":a.nombre});
    if !a.despliegue {
        ambito["de"] = a.de.into();
    }
    Ok(Some(
        json!({"id":x.id,"persona":x.persona,"de":x.de,"ambito":ambito,"desde":x.desde}),
    ))
}

fn aula_docente(bd: &Connection, p: &Persona, aula: &Aula, res: &mut Value) -> Result<(), Error> {
    let (donde, mut args) = fichas_entradas::alcance_persona(p);
    args.insert(0, p.id.into());
    res["ayudas"] = filas(
        bd,
        &format!(
            "SELECT a.id,a.cuando,a.escritorio,p.nombre,p.grupo,e.estado FROM ayudas a JOIN escritorios e ON e.id=a.escritorio
            JOIN personas p ON p.id=a.persona WHERE a.atendida IS NULL AND a.persona<>? AND {donde} ORDER BY a.cuando"
        ),
        params_from_iter(args),
    )?
    .into();
    let (mut bloqueos, mut muestras) = (vec![], vec![]);
    for b in &aula.bloqueos {
        bloqueos.extend(ve(bd, p, b)?);
    }
    for m in &aula.muestras {
        if let Some(mut x) = ve(bd, p, &m.puesto)? {
            x["escritorio"] = json!(m.escritorio);
            x["titular"] = json!(m.titular);
            x["ajena"] = m.ajena.into();
            muestras.push(x);
        }
    }
    res["bloqueos"] = bloqueos.into();
    res["muestras"] = muestras.into();
    let mirados = aula.mirados()?;
    if !mirados.is_empty() {
        for e in lista(res, "escritorios")? {
            if let Some(id) = e["id"].as_str().filter(|id| mirados.contains(*id)) {
                e["dentro"] = aula.quien_mira(id, 0)?;
                // Lo dirá la consola de su dueño, cuando las haya.
                e["en_uso"] = false.into();
            }
        }
    }
    Ok(())
}

// Tareas de quien las manda
fn tareas(bd: &Connection, p: &Persona) -> Result<Vec<Value>, Error> {
    let (mut donde, mut args) = p.alcance("q");
    if p.rol == Rol::Docente {
        donde = format!(
            "({donde} OR t.despliegue IN (SELECT despliegue FROM codocentes WHERE persona=?))"
        );
        args.push(p.id.into());
    }
    filas(
        bd,
        &format!(
            "SELECT t.id,t.titulo,t.detalle,t.creado,t.limite,t.recoge,t.despliegue,q.nombre autor,COUNT(x.escritorio) personas,
            SUM(x.reparto='hecho') repartidas,SUM(x.reparto='error') fallos,SUM(x.lote IS NOT NULL) entregadas,
            SUM(x.entrega IN('pendiente','copiando') OR x.reparto='copiando') en_curso,
            (SELECT COUNT(*) FROM tarea_archivos f WHERE f.tarea=t.id) archivos
            FROM tareas t LEFT JOIN personas q ON q.id=t.autor LEFT JOIN tarea_para x ON x.tarea=t.id
            WHERE t.estado='activa' AND {donde} GROUP BY t.id ORDER BY t.creado DESC LIMIT 200"
        ),
        params_from_iter(args),
    )
}

// Redes, recursos y reservas
/// Filas de una consulta, agrupadas por su columna `escritorio`. Al alumnado solo le hacen falta las suyas.
fn por_escritorio(
    bd: &Connection,
    p: &Persona,
    sql: &str,
    orden: &str,
) -> Result<HashMap<String, Vec<Value>>, Error> {
    let (donde, args) = if p.al_menos(Rol::Docente) {
        ("", vec![])
    } else {
        (
            "WHERE x.escritorio IN (SELECT id FROM escritorios WHERE dueno=?)",
            vec![p.id],
        )
    };
    let mut res: HashMap<_, Vec<_>> = HashMap::new();
    for mut x in filas(
        bd,
        &format!("{sql} {donde} ORDER BY {orden}"),
        params_from_iter(args),
    )? {
        if let Value::String(id) = sacar(&mut x, "escritorio") {
            res.entry(id).or_default().push(x);
        }
    }
    Ok(res)
}

fn recursos(
    bd: &Connection,
    p: &Persona,
    finales: &HashMap<String, (f64, &'static str, i64)>,
    res: &mut Value,
) -> Result<(), Error> {
    let mut redes = por_escritorio(
        bd,
        p,
        "SELECT x.escritorio,r.id,r.nombre,r.clase FROM tarjetas x JOIN redes r ON r.id=x.red",
        "x.orden",
    )?;
    let mut usos = por_escritorio(
        bd,
        p,
        "SELECT x.escritorio,r.id,r.nombre FROM usa x JOIN recursos r ON r.id=x.recurso",
        "x.recurso",
    )?;
    let docente = p.al_menos(Rol::Docente);
    for e in lista(res, "escritorios")? {
        let id = texto(e, "id")?.to_owned();
        e["redes"] = redes.remove(&id).unwrap_or_default().into();
        e["recursos"] = usos.remove(&id).unwrap_or_default().into();
        e["fin"] = finales.get(&id).map_or(Value::Null, |(hora, por, horario)| {
            json!({"hora":hora,"por":por,"horario":if docente { *horario } else { 0 }})
        });
    }
    let admin = p.rol == Rol::Admin;
    let suyos = p.compartidos(bd, "recurso")?;
    let mut l = filas(
        bd,
        "SELECT id,nombre FROM recursos WHERE activo=1 ORDER BY creado",
        [],
    )?;
    l.retain(|r| admin || r["id"].as_str().is_some_and(|id| suyos.contains(id)));
    res["reservables"] = l.into();
    res["recados"] = filas(
        bd,
        "SELECT id,texto FROM recados WHERE persona=? ORDER BY id DESC LIMIT 5",
        [p.id],
    )?
    .into();
    // Las suyas, las compartidas y, desde docente, las de la gente a la que llega.
    let suyas = p.compartidos(bd, "red")?;
    let (donde, args) = p.alcance("p");
    let mut l = filas(
        bd,
        &format!(
            "SELECT r.id,r.nombre,r.dueno,coalesce({donde},0) llega FROM redes r LEFT JOIN personas p ON p.id=r.dueno
            WHERE r.clase='grupo' ORDER BY r.nombre"
        ),
        params_from_iter(args),
    )?;
    l.retain_mut(|r| {
        let (dueno, llega) = (sacar(r, "dueno"), sacar(r, "llega") == 1);
        admin || dueno == p.id || docente && llega || suyas.contains(&r["id"].to_string())
    });
    res["redes_usables"] = l.into();
    Ok(())
}

/// El aviso de las copias. Solo mira la base: la carpeta puede tardar.
fn copias(bd: &Connection, trabajando: bool, ahora: f64) -> Result<Value, Error> {
    let (aj, u) = (copias::ajustes(bd)?, sesion::ajuste(bd, "copias_ultima")?);
    let hay = !recursos::vacio(&u);
    let desde = if hay { &u["cuando"] } else { &aj["desde"] };
    let dias = if aj["cada"] == "dia" { 2. } else { 9. };
    let aviso = if hay && u["ok"] != true {
        format!(
            "La última copia de seguridad ha fallado: {}",
            u["texto"].as_str().unwrap_or_default()
        )
    } else if aj["activa"] == true && ahora - desde.as_f64().unwrap_or(0.) > dias * 86400. {
        "Hace días que no se completa ninguna copia de seguridad.".into()
    } else {
        String::new()
    };
    Ok(json!({"aviso":aviso,"trabajando":trabajando}))
}
