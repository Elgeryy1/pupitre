//! Sucesos en directo: quien da clase provoca un cable cortado, una red lenta o un disco que da errores, y lo deshace.
//! Solo redes de prácticas (lo hace el conmutador) y un disco aparte que vive en memoria: ni la red del centro ni sus discos.
//! Ninguno puede dañar datos, así que no se guarda punto de recuperación. Todo se quita solo, también al volver el portal.
use super::*;
use aula::{Ambito, alcanza};
use directo::persona;
use pupitre::permisos::valor;
use recursos::{Fallo, Res, conflicto, falta, mal, resolver};
use rusqlite::{OptionalExtension, params, params_from_iter, types::Value as Dato};
use std::collections::BTreeMap;

/// Sin noticias de quien lo lanzó, se da la clase por acabada. Como al parar la clase.
const AUSENTE: f64 = 100.;
/// Lo acabado se sigue enseñando este rato, con el porqué.
const RECIENTE: f64 = 900.;
const SIN_RED: &str = "No está en ninguna red de prácticas.";
const APAGADO: &str = "El escritorio no está encendido.";

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match camino {
        ["sucesos"] if matches!(*m, Method::GET | Method::HEAD) => {
            Ruta::nueva(Rol::Alumno, |c| resolver(lista(c)))
        }
        ["sucesos"] if m == Method::POST => Ruta::nueva(Rol::Docente, |c| resolver(lanzar(c))),
        ["sucesos", l, "deshacer"] if m == Method::POST && !l.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(deshacer(c)))
        }
        _ => return None,
    })
}

fn nombre_de(tipo: &str) -> &'static str {
    match tipo {
        "cable" => "cable cortado",
        "lenta" => "red lenta",
        _ => "disco que falla",
    }
}

/// Los da por acabados. Un disco puesto, o a medio poner, queda pendiente de quitar.
fn terminar(
    bd: &Connection,
    donde: &str,
    valor: &dyn rusqlite::ToSql,
    motivo: &str,
    ahora: f64,
) -> rusqlite::Result<usize> {
    bd.execute(
        &format!(
            "UPDATE sucesos SET fase=CASE WHEN tipo='disco' AND fase IN('poniendo','puesto') THEN 'quitando' ELSE 'fin' END,
            aviso=?1,acaba=min(acaba,?2) WHERE fase IN('preparado','poniendo','puesto') AND {donde}=?3"
        ),
        params![motivo, ahora, valor],
    )
}

/// Al arrancar el portal no queda nada en marcha ni preparado.
pub(super) fn retomar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    terminar(bd, "1", &1, "El portal se reinició.", ahora)?;
    bd.execute(
        "DELETE FROM sucesos WHERE fase='fin' AND acaba<?",
        [ahora - 86400.],
    )?;
    Ok(())
}

/// Por qué no se le puede provocar nada: examen o entrega.
fn ocupado(bd: &Connection, id: &str) -> rusqlite::Result<Option<&'static str>> {
    let hay = |sql: &str| bd.prepare(sql)?.exists([id]);
    if hay(
        "SELECT 1 FROM examen_puestos WHERE fase='dentro' AND (escritorio=?1 OR persona=(SELECT dueno FROM escritorios WHERE id=?1))",
    )? {
        return Ok(Some("Está en un examen."));
    }
    if hay(
        "SELECT 1 FROM tarea_para WHERE escritorio=?1 AND entrega IN('pendiente','copiando')
        UNION ALL SELECT 1 FROM maquinas_turno WHERE escritorio=?1",
    )? {
        return Ok(Some("Tiene una entrega en curso."));
    }
    Ok(None)
}

/// Lo que hace falta para que se note ahora mismo.
fn falta_para(bd: &Connection, id: &str, tipo: &str) -> rusqlite::Result<Option<&'static str>> {
    let estado: Option<String> = bd
        .query_row("SELECT estado FROM escritorios WHERE id=?", [id], |f| {
            f.get(0)
        })
        .optional()?;
    if estado.as_deref() != Some("listo") {
        return Ok(Some(APAGADO));
    }
    let unido = tipo == "disco"
        || bd
            .prepare("SELECT 1 FROM enchufes WHERE escritorio=?")?
            .exists([id])?;
    Ok((!unido).then_some(SIN_RED))
}

fn entero(v: &Value, min: i64, max: i64, defecto: i64) -> Option<i64> {
    if v.is_null() {
        return Some(defecto);
    }
    v.as_i64().filter(|n| (min..=max).contains(n))
}

/// La clase elegida, si la lleva.
fn clase(c: &Contexto<'_>, x: &Value) -> Res<Ambito> {
    Ambito::leer(c.bd, c.persona, x).or_else(|e| match e {
        Fallo::Interno(e) => Err(Fallo::Interno(e)),
        _ => falta("Esa clase no existe."),
    })
}

fn lanzar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let a = clase(c, &c.datos["ambito"])?;
    let Some(tipo @ ("cable" | "lenta" | "disco")) = c.datos["tipo"].as_str() else {
        return mal("Elige qué provocar.");
    };
    let (Some(en), Some(minutos)) = (
        entero(&c.datos["en"], 0, 120, 0),
        entero(&c.datos["minutos"], 1, 60, 10),
    ) else {
        return mal("Elige cuándo (hasta 120 minutos) y cuánto dura (de 1 a 60).");
    };
    let (mut retardo, mut perdida) = (0, 0);
    if tipo == "lenta" {
        let (Some(r), Some(p)) = (
            entero(&c.datos["retardo"], 0, 3000, 300),
            entero(&c.datos["perdida"], 0, 60, 5),
        ) else {
            return mal("El retraso va de 0 a 3000 ms y la pérdida de 0 a 60 %.");
        };
        if r == 0 && p == 0 {
            return mal("Pon retraso o pérdida.");
        }
        (retardo, perdida) = (r, p);
    }
    let (donde, mut args) = a.dentro(Some(c.persona));
    args.insert(0, c.persona.id.into());
    let suyos = c
        .bd
        .prepare(&format!(
            "SELECT e.id,e.nombre,p.nombre,e.dueno<>? FROM escritorios e JOIN personas p ON p.id=e.dueno
            WHERE e.estado NOT IN('papelera','desechando','borrando') AND ({donde}) ORDER BY p.nombre,e.nombre,e.id"
        ))?
        .query_map(params_from_iter(args), |f| {
            Ok((
                f.get::<_, String>(0)?,
                f.get::<_, String>(1)?,
                f.get::<_, String>(2)?,
                f.get::<_, bool>(3)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut alcanzables = vec![];
    for x in suyos {
        if alcanza(c.bd, c.persona, &x.0)?.is_some() {
            alcanzables.push(x);
        }
    }
    let elegidos = match &c.datos["escritorios"] {
        // Con «todos» no entran los escritorios de quien lo lanza.
        Value::String(s) if s == "todos" => alcanzables.into_iter().filter(|x| x.3).collect(),
        Value::Array(l) if !l.is_empty() && l.len() <= 500 => {
            let mut res: Vec<(String, String, String, bool)> = vec![];
            for id in l {
                let id = valor(Some(id));
                let Some(x) = alcanzables.iter().find(|x| x.0 == id) else {
                    return falta("Ese escritorio no existe.");
                };
                if !res.iter().any(|y| y.0 == id) {
                    res.push(x.clone());
                }
            }
            res
        }
        _ => return mal("Elige a quién."),
    };
    let (lote, empieza) = (discos::clave(), c.ahora + 60. * en as f64);
    let (mut hechos, mut saltados) = (0, vec![]);
    for (id, nombre, dueno, _) in elegidos {
        let repetido =
            c.bd.prepare("SELECT 1 FROM sucesos WHERE escritorio=? AND tipo=? AND fase<>'fin'")?
                .exists([&id, tipo])?;
        let red = tipo == "disco"
            || c.bd
                .prepare("SELECT 1 FROM tarjetas WHERE escritorio=?")?
                .exists([&id])?;
        let motivo = if repetido {
            Some("Ya tiene uno de ese tipo.")
        } else if let Some(m) = ocupado(c.bd, &id)? {
            Some(m)
        } else if !red {
            Some(SIN_RED)
        } else if en == 0 {
            falta_para(c.bd, &id, tipo)?
        } else {
            None
        };
        if let Some(motivo) = motivo {
            saltados.push(json!({"escritorio":id,"nombre":nombre,"dueno":dueno,"motivo":motivo}));
            continue;
        }
        let fase = match (en, tipo) {
            (0, "disco") => "poniendo",
            (0, _) => "puesto",
            _ => "preparado",
        };
        c.bd.execute(
            "INSERT INTO sucesos(lote,escritorio,tipo,despliegue,valor,clase,por,creado,empieza,acaba,fase,retardo,perdida)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            params![
                lote,
                id,
                tipo,
                a.despliegue,
                a.valor,
                a.nombre,
                c.persona.id,
                c.ahora,
                empieza,
                empieza + 60. * minutos as f64,
                fase,
                retardo,
                perdida
            ],
        )?;
        hechos += 1;
    }
    if hechos == 0 {
        let motivo = saltados
            .first()
            .and_then(|x| x["motivo"].as_str())
            .unwrap_or("No hay escritorios en esa clase.");
        return conflicto(format!("No se ha lanzado nada. {motivo}"));
    }
    c.aula.visto(c.persona.id);
    let cuando = if en > 0 {
        format!("Prepara para dentro de {en} min")
    } else {
        "Provoca".into()
    };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"lote":lote,"hechos":hechos,"saltados":saltados}),
        Some(format!(
            "{cuando} «{}» en {hechos} escritorios de «{}»",
            nombre_de(tipo),
            a.nombre
        )),
    ))
}

/// Lo ve y lo deshace quien lo lanzó o quien lleva esa clase.
fn lo_lleva(c: &Contexto<'_>, a: &Ambito) -> Result<bool, Error> {
    if a.de == c.persona.id {
        return Ok(true);
    }
    match a.gobierna(c.bd, c.persona) {
        Ok(()) => Ok(true),
        Err(Fallo::Interno(e)) => Err(e),
        Err(_) => Ok(false),
    }
}

fn leer_ambito(f: &rusqlite::Row<'_>, desde: usize) -> rusqlite::Result<Ambito> {
    Ok(Ambito {
        despliegue: f.get(desde)?,
        valor: f.get(desde + 1)?,
        nombre: f.get(desde + 2)?,
        de: f.get(desde + 3)?,
    })
}

fn deshacer(c: &mut Contexto<'_>) -> Res<Cambio> {
    let lote = c.camino[1];
    let x =
        c.bd.query_row(
            "SELECT tipo,despliegue,valor,clase,por FROM sucesos WHERE lote=? LIMIT 1",
            [lote],
            |f| Ok((f.get::<_, String>(0)?, leer_ambito(f, 1)?)),
        )
        .optional()?;
    let Some((tipo, a)) = x else {
        return falta("Ese suceso no existe.");
    };
    if !lo_lleva(c, &a)? {
        return falta("Ese suceso no existe.");
    }
    let n = terminar(c.bd, "lote", &lote, "Se deshizo.", c.ahora)?;
    let registro = format!("Deshace «{}» de «{}»", nombre_de(&tipo), a.nombre);
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"ok":true}),
        (n > 0).then_some(registro),
    ))
}

/// El alumnado solo sabe que en su clase puede haber sucesos preparados: ni cuáles, ni cuándo, ni en quién.
fn preparados(c: &Contexto<'_>) -> Result<bool, Error> {
    let l =
        c.bd.prepare("SELECT DISTINCT despliegue,valor,clase,por FROM sucesos WHERE fase<>'fin'")?
            .query_map([], |f| leer_ambito(f, 0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
    for a in l {
        let (donde, mut args) = a.dentro(persona(c.bd, a.de)?.as_ref());
        args.insert(0, Dato::Integer(c.persona.id));
        if c.bd
            .prepare(&format!(
                "SELECT 1 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.dueno=? AND ({donde})"
            ))?
            .exists(params_from_iter(args))?
        {
            return Ok(true);
        }
    }
    Ok(false)
}

fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    if !c.persona.al_menos(Rol::Docente) {
        let v = json!({"preparados":preparados(c)?});
        return Ok(Cambio::json(StatusCode::OK, v, None));
    }
    let mut lotes = BTreeMap::<(i64, String), Value>::new();
    let mut s = c.bd.prepare(
        "SELECT s.lote,s.tipo,s.despliegue,s.valor,s.clase,s.por,s.creado,s.empieza,s.acaba,s.fase,s.aviso,s.retardo,s.perdida,
        s.escritorio,e.nombre,p.nombre,q.nombre FROM sucesos s JOIN escritorios e ON e.id=s.escritorio
        JOIN personas p ON p.id=e.dueno LEFT JOIN personas q ON q.id=s.por
        WHERE s.fase<>'fin' OR s.acaba>? ORDER BY s.creado,p.nombre,e.nombre",
    )?;
    let mut filas = s.query([c.ahora - RECIENTE])?;
    while let Some(f) = filas.next()? {
        let a = leer_ambito(f, 2)?;
        let id: String = f.get(13)?;
        if !lo_lleva(c, &a)? || alcanza(c.bd, c.persona, &id)?.is_none() {
            continue;
        }
        let (lote, creado): (String, f64) = (f.get(0)?, f.get(6)?);
        // Primero lo último lanzado.
        let clave = (-(creado * 1000.) as i64, lote.clone());
        let x = match lotes.entry(clave) {
            std::collections::btree_map::Entry::Occupied(x) => x.into_mut(),
            std::collections::btree_map::Entry::Vacant(x) => x.insert(json!({
                "lote":lote,"tipo":f.get::<_, String>(1)?,"clase":a.nombre,
                "de":f.get::<_, Option<String>>(16)?.unwrap_or_default(),"mio":a.de == c.persona.id,
                "empieza":f.get::<_, f64>(7)?,"acaba":f.get::<_, f64>(8)?,
                "retardo":f.get::<_, i64>(11)?,"perdida":f.get::<_, i64>(12)?,"puestos":[]})),
        };
        if let Some(l) = x["puestos"].as_array_mut() {
            l.push(json!({"escritorio":id,"nombre":f.get::<_, String>(14)?,"dueno":f.get::<_, String>(15)?,
                "fase":f.get::<_, String>(9)?,"aviso":f.get::<_, String>(10)?}));
        }
    }
    let lotes: Vec<_> = lotes.into_values().collect();
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"sucesos":lotes,"ahora":c.ahora}),
        None,
    ))
}

/// Un disco que hay que poner o quitar, con la base ya suelta.
struct Disco {
    n: i64,
    uuid: String,
    poner: bool,
}

impl Estado {
    /// Acaba lo que toca, empieza lo preparado y dice qué discos hay que poner o quitar.
    fn repasar_sucesos(&mut self, ahora: f64) -> Result<Vec<Disco>, Error> {
        let aula = &self.aula;
        let filas = self
            .bd
            .0
            .prepare(
                "SELECT s.n,s.tipo,s.fase,s.empieza,s.acaba,s.por,s.escritorio,e.estado,e.uuid FROM sucesos s
                LEFT JOIN escritorios e ON e.id=s.escritorio WHERE s.fase<>'fin'",
            )?
            .query_map([], |f| {
                Ok((
                    f.get::<_, i64>(0)?,
                    f.get::<_, String>(1)?,
                    f.get::<_, String>(2)?,
                    f.get::<_, f64>(3)?,
                    f.get::<_, f64>(4)?,
                    f.get::<_, i64>(5)?,
                    f.get::<_, String>(6)?,
                    f.get::<_, Option<String>>(7)?,
                    f.get::<_, Option<String>>(8)?,
                ))
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        if filas.is_empty() {
            return Ok(vec![]);
        }
        let ausente = invitado::plazo(AUSENTE);
        let (mut cambios, mut discos) = (vec![], vec![]);
        for (n, tipo, fase, empieza, acaba, por, id, estado, uuid) in filas {
            let en_marcha = matches!(estado.as_deref(), Some("listo" | "arrancando"));
            if fase == "quitando" {
                match uuid.filter(|_| en_marcha) {
                    Some(uuid) => discos.push(Disco {
                        n,
                        uuid,
                        poner: false,
                    }),
                    None => cambios.push((n, "fin", None)),
                }
                continue;
            }
            let motivo = if acaba <= ahora {
                Some("Cumplió su tiempo.")
            } else if let Some(m) = ocupado(&self.bd.0, &id)? {
                Some(m)
            } else if aula.ausente(por, ausente) {
                Some("La clase ha terminado.")
            } else if fase != "preparado" && !en_marcha {
                Some("El escritorio se ha parado.")
            } else if fase == "preparado" && empieza <= ahora {
                falta_para(&self.bd.0, &id, &tipo)?
            } else {
                None
            };
            if let Some(motivo) = motivo {
                let sigue = tipo == "disco" && fase != "preparado";
                let queda = if sigue { "quitando" } else { "fin" };
                cambios.push((n, queda, Some(motivo)));
            } else if fase == "preparado" && empieza <= ahora {
                let pasa = if tipo == "disco" {
                    "poniendo"
                } else {
                    "puesto"
                };
                cambios.push((n, pasa, None));
            } else if fase == "poniendo" {
                discos.extend(uuid.map(|uuid| Disco {
                    n,
                    uuid,
                    poner: true,
                }));
            }
        }
        if !cambios.is_empty() {
            self.bd.a_la_vez(|bd| {
                for (n, fase, motivo) in &cambios {
                    bd.execute(
                        "UPDATE sucesos SET fase=?1,aviso=coalesce(?2,aviso),acaba=CASE WHEN ?2 IS NULL THEN acaba ELSE min(acaba,?3) END WHERE n=?4",
                        params![fase, motivo, ahora, n],
                    )?;
                }
                Ok(())
            })?;
        }
        Ok(discos)
    }

    fn disco_hecho(
        &mut self,
        d: &Disco,
        hecho: Result<(), String>,
        ahora: f64,
    ) -> Result<(), Error> {
        self.bd.a_la_vez(|bd| {
            match (d.poner, &hecho) {
                // Si mientras tanto se ha deshecho, queda «quitando» y sale en la vuelta siguiente.
                (true, Ok(())) => bd.execute(
                    "UPDATE sucesos SET fase='puesto' WHERE n=? AND fase='poniendo'",
                    [d.n],
                )?,
                (true, Err(e)) => bd.execute(
                    "UPDATE sucesos SET fase='quitando',aviso=?,acaba=min(acaba,?) WHERE n=? AND fase='poniendo'",
                    params![format!("No se ha podido: {e}"), ahora, d.n],
                )?,
                (false, Ok(())) => bd.execute("UPDATE sucesos SET fase='fin' WHERE n=?", [d.n])?,
                // Se vuelve a intentar.
                (false, Err(_)) => 0,
            };
            Ok(())
        })
    }
}

impl PortalSolo {
    fn mover_sucesos(&self) -> Result<(), Error> {
        let discos = self.estado()?.repasar_sucesos(segundos()?)?;
        for d in discos {
            // Con un motor de verdad, la orden va con la base suelta.
            let real = self.estado()?.motor.real().map(|r| r.kvm.clone());
            let hecho = match real {
                Some(k) => k.averiar_disco(&d.uuid, d.poner),
                None => self.estado()?.motor.averiar_disco(&d.uuid, d.poner),
            };
            let hecho = hecho.map_err(|e| e.to_string());
            self.estado()?.disco_hecho(&d, hecho, segundos()?)?;
        }
        Ok(())
    }
    pub(crate) fn vigilar_sucesos(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(1)).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || p.mover_sucesos()).await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se han podido revisar los sucesos.");
                }
            }
        });
    }
}
