//! Vencimientos automáticos, congelación de máquinas en cola, caducidad y copias olvidadas.
use super::*;
use sesion::consultas::entregas::{AVISO, dias, fin, gente_lista, posibles, toca};
use std::{collections::BTreeMap, time::Instant};

const INTENTOS: i64 = 3;
const OLVIDO: f64 = 6.0 * 3600.0;

struct Turno {
    pedida: String,
    persona: i64,
    escritorio: String,
    por: String,
    solicitada: f64,
    corregida: i64,
    viva: Option<i64>,
}

struct Escritorio {
    id: String,
    dueno: i64,
    nombre: String,
    estado: String,
    volumen: String,
    disco2: String,
    nvram: String,
    plantilla: String,
    so: String,
    firmware: String,
    tpm: i64,
    disco_bus: String,
    tarjeta_red: String,
    video: String,
    ram: i64,
    cpu: i64,
    disco2_gb: i64,
}

enum FalloGuardar {
    Aviso(String),
    Interno,
}

/// Al arrancar, desbloquea turnos que fallaron demasiadas veces por caídas del portal.
pub(in crate::solo) fn retomar(bd: &Connection) -> Result<(), Error> {
    bd.execute(
        "UPDATE maquinas_turno
         SET aviso='El portal se ha interrumpido varias veces al guardarla. No se ha entregado nada.'
         WHERE aviso='' AND intentos>=?",
        [INTENTOS],
    )?;
    Ok(())
}

/// Al acabar un plazo con recogida automática, apunta a quien falta sin adivinar si tiene varios escritorios.
pub(in crate::solo) fn vencer(bd: &Connection, ahora: f64) -> Result<(), Error> {
    for q in filas(
        bd,
        "SELECT * FROM maquinas_pedidas WHERE recoger=1 AND cerrada=0 AND limite<=?",
        [ahora],
    )? {
        let qid = q["id"].as_str().ok_or("Falta la entrega.")?;
        let titulo = q["titulo"].as_str().ok_or("Falta el título.")?;
        let limite = q["limite"].as_f64().ok_or("Falta la fecha límite.")?;
        let mut n = 0usize;
        for x in gente_lista(bd, &q)? {
            let pid = x["id"].as_i64().ok_or("Falta la persona.")?;
            let ya = bd
                .prepare("SELECT 1 FROM maquinas_entregadas WHERE pedida=? AND persona=?")?
                .exists(params![qid, pid])?;
            let en_cola = bd
                .prepare("SELECT 1 FROM maquinas_turno WHERE pedida=? AND persona=? AND aviso=''")?
                .exists(params![qid, pid])?;
            if ya || en_cola {
                continue;
            }
            let l = posibles(bd, &q, pid)?;
            if l.len() == 1 {
                let eid = l[0]["id"].as_str().ok_or("Falta el escritorio.")?;
                bd.execute(
                    "INSERT OR REPLACE INTO maquinas_turno(pedida,persona,escritorio,por,solicitada,corregida,aviso)
                     VALUES(?,?,?,'limite',?,0,'')",
                    params![qid, pid, eid, limite],
                )?;
                n += 1;
            } else if !l.is_empty() {
                let aviso = format!(
                    "Tiene {} escritorios y no eligió cuál entregar. No se ha guardado ninguno.",
                    l.len()
                );
                bd.execute(
                    "INSERT OR REPLACE INTO maquinas_turno(pedida,persona,escritorio,por,solicitada,corregida,aviso)
                     VALUES(?,?,'','limite',?,0,?)",
                    params![qid, pid, limite, aviso],
                )?;
            }
        }
        bd.execute("UPDATE maquinas_pedidas SET cerrada=1 WHERE id=?", [qid])?;
        bd.execute(
            "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
            params![
                ahora,
                format!("Termina el plazo de «{titulo}»: guarda {n} máquinas de quien no ha entregado")
            ],
        )?;
    }
    Ok(())
}

/// Los turnos pendientes, por orden de petición. Los de Moodle los guarda su propia parte.
fn turnos(bd: &Connection) -> Result<Vec<Turno>, Error> {
    Ok(bd
        .prepare(
            "SELECT pedida,persona,escritorio,por,solicitada,corregida,viva
             FROM maquinas_turno WHERE aviso='' AND pedida NOT IN(SELECT id FROM maquinas_pedidas WHERE tipo='moodle')
             ORDER BY solicitada",
        )?
        .query_map([], |r| {
            Ok(Turno {
                pedida: r.get(0)?,
                persona: r.get(1)?,
                escritorio: r.get(2)?,
                por: r.get(3)?,
                solicitada: r.get(4)?,
                corregida: r.get(5)?,
                viva: r.get(6)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?)
}

/// Guarda las máquinas de los turnos pendientes.
pub(in crate::solo) fn procesar(estado: &mut Estado) -> Result<(), Error> {
    for t in turnos(&estado.bd.0)? {
        let ahora = segundos()?;
        congelar(estado, &t, ahora)?;
    }
    Ok(())
}

fn leer_escritorio(bd: &Connection, id: &str) -> Result<Option<Escritorio>, Error> {
    Ok(bd
        .query_row(
            "SELECT id,dueno,nombre,estado,volumen,disco2,nvram,plantilla,so,firmware,tpm,disco_bus,tarjeta_red,video,ram,cpu,disco2_gb
             FROM escritorios WHERE id=?",
            [id],
            |r| {
                Ok(Escritorio {
                    id: r.get(0)?,
                    dueno: r.get(1)?,
                    nombre: r.get(2)?,
                    estado: r.get(3)?,
                    volumen: r.get(4)?,
                    disco2: r.get(5)?,
                    nvram: r.get(6)?,
                    plantilla: r.get(7)?,
                    so: r.get(8)?,
                    firmware: r.get(9)?,
                    tpm: r.get(10)?,
                    disco_bus: r.get(11)?,
                    tarjeta_red: r.get(12)?,
                    video: r.get(13)?,
                    ram: r.get(14)?,
                    cpu: r.get(15)?,
                    disco2_gb: r.get(16)?,
                })
            },
        )
        .optional()?)
}

fn congelar(estado: &mut Estado, t: &Turno, ahora: f64) -> Result<(), Error> {
    let paso = estado.bd.a_la_vez(|bd| {
        let Some(e) = leer_escritorio(bd, &t.escritorio)? else {
            bd.execute(
                "UPDATE maquinas_turno
                 SET aviso='El escritorio se eliminó antes de guardarlo. No se ha entregado nada.'
                 WHERE pedida=? AND persona=?",
                params![t.pedida, t.persona],
            )?;
            return Ok(None);
        };
        if e.dueno != t.persona || matches!(e.estado.as_str(), "papelera" | "desechando" | "borrando")
        {
            bd.execute(
                "UPDATE maquinas_turno
                 SET aviso='El escritorio se eliminó antes de guardarlo. No se ha entregado nada.'
                 WHERE pedida=? AND persona=?",
                params![t.pedida, t.persona],
            )?;
            return Ok(None);
        }
        if escritorios::ocupado(&e.estado).is_some() {
            return Ok(None);
        }
        let viva = t
            .viva
            .unwrap_or_else(|| i64::from(!matches!(e.estado.as_str(), "apagado" | "error")));
        bd.execute(
            "UPDATE maquinas_turno SET viva=?,intentos=intentos+1 WHERE pedida=? AND persona=?",
            params![viva, t.pedida, t.persona],
        )?;
        bd.execute(
            "UPDATE escritorios SET estado='copiando',aviso='' WHERE id=?",
            [&e.id],
        )?;
        Ok(Some((e, viva)))
    })?;
    let Some((e, viva)) = paso else {
        return Ok(());
    };
    let resultado = guardar(estado, t, &e, viva, ahora);
    match resultado {
        Ok(habia_anterior) => {
            if habia_anterior {
                let _ = equipo::apagado::limpiar(estado);
            }
        }
        Err(fallo) => {
            let aviso = match fallo {
                FalloGuardar::Aviso(m) => m,
                FalloGuardar::Interno => {
                    "No se ha podido guardar la máquina. El escritorio está como estaba.".into()
                }
            };
            estado.bd.a_la_vez(|bd| {
                bd.execute(
                    "UPDATE maquinas_turno SET aviso=? WHERE pedida=? AND persona=?",
                    params![aviso, t.pedida, t.persona],
                )?;
                bd.execute(
                    "UPDATE escritorios SET estado='apagado',aviso=?,encendido=NULL WHERE id=?",
                    params![aviso, e.id],
                )?;
                Ok(())
            })?;
        }
    }
    if viva != 0 {
        reencender(estado, &e.id, segundos().unwrap_or(ahora));
    }
    Ok(())
}

fn guardar(
    estado: &mut Estado,
    t: &Turno,
    e: &Escritorio,
    viva: i64,
    ahora: f64,
) -> Result<bool, FalloGuardar> {
    let mut forzada = false;
    let parada = estado.bd.a_la_vez(|bd| {
        if discos::parar(bd, &mut estado.motor, &e.id, ahora, false).is_err() {
            if t.por != "limite" {
                return Err("parada".into());
            }
            discos::parar(bd, &mut estado.motor, &e.id, ahora, true)?;
            forzada = true;
        }
        Ok(())
    });
    if let Err(err) = parada {
        if err.to_string() == "parada" {
            return Err(FalloGuardar::Aviso(
                "Tu escritorio no se ha parado a tiempo y no se ha entregado nada. Apágalo desde dentro y vuelve a entregar."
                    .into(),
            ));
        }
        return Err(FalloGuardar::Interno);
    }
    let congelada = segundos().map_err(|_| FalloGuardar::Interno)?;
    if !entregar::cabe(&estado.motor, &e.volumen, &e.disco2).map_err(|_| FalloGuardar::Interno)? {
        return Err(FalloGuardar::Aviso(
            "No queda sitio en el servidor para copiar la máquina. Avisa a quien lo administra."
                .into(),
        ));
    }
    let m = clave();
    let prefijo = estado.motor.prefijo().to_owned();
    let nombres = [
        ("disco", e.volumen.as_str(), format!("{prefijo}-{}-e{m}.qcow2", e.id)),
        ("disco2", e.disco2.as_str(), format!("{prefijo}-{}-e{m}b.qcow2", e.id)),
        ("nvram", e.nvram.as_str(), format!("{prefijo}-{}-e{m}-vars.fd", e.id)),
    ];
    let mut copia = estado.motor.clone();
    let mut creados: Vec<String> = Vec::new();
    let mut son = [String::new(), String::new(), String::new()];
    let mut huellas_lista: Vec<(&str, String)> = Vec::new();
    let mut huellas_mapa = serde_json::Map::new();
    for (idx, (k, origen, destino)) in nombres.into_iter().enumerate() {
        if origen.is_empty() || (k != "disco" && !copia.existe_disco(origen)) {
            continue;
        }
        if estado
            .bd
            .a_la_vez(|bd| {
                bd.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [&destino])?;
                Ok(())
            })
            .is_err()
        {
            for v in &creados {
                let _ = copia.borrar_disco(v);
            }
            return Err(FalloGuardar::Interno);
        }
        creados.push(destino.clone());
        let res = (|| -> Result<String, Error> {
            copia.copiar_capa(origen, &destino)?;
            comprobar::huella_disco(&copia, &destino)
        })();
        match res {
            Ok(h) => {
                huellas_mapa.insert(k.into(), json!(h));
                huellas_lista.push((k, h));
                son[idx] = destino;
            }
            Err(_) => {
                for v in &creados {
                    let _ = copia.borrar_disco(v);
                }
                return Err(FalloGuardar::Interno);
            }
        }
    }
    let bytes: i64 = son.iter().map(|v| ocupado(&copia, v)).sum();
    let huella = comprobar::total(&huellas_lista);
    let huellas_json = Value::Object(huellas_mapa).to_string();
    let guardado = estado.bd.a_la_vez(|bd| {
        let (p_nombre, p_usuario, p_grupo): (String, String, String) = bd.query_row(
            "SELECT nombre,usuario,grupo FROM personas WHERE id=?",
            [t.persona],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )?;
        let plantilla: String = bd.query_row(
            "SELECT nombre FROM plantillas WHERE id=?",
            [&e.plantilla],
            |r| r.get(0),
        )?;
        let viejo: Option<(String, i64, String, Option<f64>)> = bd
            .query_row(
                "SELECT id,numero,comentario,devuelta FROM maquinas_entregadas WHERE pedida=? AND persona=?",
                params![t.pedida, t.persona],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .optional()?;
        let equipo = json!({
            "so": e.so,
            "firmware": e.firmware,
            "tpm": e.tpm,
            "disco_bus": e.disco_bus,
            "tarjeta_red": e.tarjeta_red,
            "video": e.video,
            "ram": e.ram,
            "cpu": e.cpu,
            "disco2_gb": e.disco2_gb,
            "plantilla": plantilla,
        })
        .to_string();
        let (numero, comentario, devuelta, habia) = match viejo {
            Some((vid, num, com, dev)) => {
                soltar(bd, &vid)?;
                (num + 1, com, dev, true)
            }
            None => (1, String::new(), None, false),
        };
        bd.execute(
            "DELETE FROM maquinas_entregadas WHERE pedida=? AND persona=?",
            params![t.pedida, t.persona],
        )?;
        bd.execute(
            "INSERT INTO maquinas_entregadas(
                id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,
                disco,disco2,nvram,equipo,por,solicitada,congelada,viva,forzada,corregida,
                numero,huella,huellas,bytes,comentario,devuelta
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            params![
                m,
                t.pedida,
                t.persona,
                p_nombre,
                p_usuario,
                p_grupo,
                e.id,
                e.nombre,
                son[0],
                son[1],
                son[2],
                equipo,
                t.por,
                t.solicitada,
                congelada,
                viva,
                i64::from(forzada),
                t.corregida,
                numero,
                huella,
                huellas_json,
                bytes,
                comentario,
                devuelta,
            ],
        )?;
        for v in &creados {
            bd.execute("DELETE FROM sobrantes WHERE volumen=?", [v])?;
        }
        bd.execute(
            "DELETE FROM maquinas_turno WHERE pedida=? AND persona=?",
            params![t.pedida, t.persona],
        )?;
        bd.execute(
            "UPDATE escritorios SET estado='apagado',aviso='',encendido=NULL WHERE id=?",
            [&e.id],
        )?;
        if t.por == "limite" {
            let titulo: String = bd.query_row(
                "SELECT titulo FROM maquinas_pedidas WHERE id=?",
                [&t.pedida],
                |r| r.get(0),
            )?;
            let texto = format!(
                "Ha terminado el plazo de «{titulo}» y se ha guardado tu máquina tal como estaba."
            );
            bd.execute(
                "INSERT INTO mensajes(persona,de,texto,cuando) VALUES(?,'Pupitre',?,?)",
                params![t.persona, texto, congelada],
            )?;
        }
        Ok(habia)
    });
    match guardado {
        Ok(habia) => {
            estado.motor = copia;
            Ok(habia)
        }
        Err(_) => {
            for v in &creados {
                let _ = copia.borrar_disco(v);
            }
            Err(FalloGuardar::Interno)
        }
    }
}

fn reencender(estado: &mut Estado, id: &str, ahora: f64) {
    let mut copia = estado.motor.clone();
    let mut aula = estado.aula.clone();
    let equipos = &mut estado.equipos;
    let portal = Persona {
        id: 0,
        rol: Rol::Admin,
        categoria: String::new(),
    };
    let ok = estado.bd.a_la_vez(|bd| {
        let mut c = Contexto {
            bd,
            persona: &portal,
            datos: &Value::Null,
            uri: &hyper::Uri::default(),
            camino: &["escritorios", id],
            ahora,
            huella: "",
            ip: std::net::Ipv4Addr::LOCALHOST.into(),
            seguro: false,
            ficha_https: None,
            fallo_correo: 0.,
            motor: &mut copia,
            equipos,
            aula: &mut aula,
            temporales: &[],
        };
        escritorios::intentar(&mut c, id)
    });
    if ok.is_ok() {
        estado.motor = copia;
        estado.aula = aula;
    }
}

/// Avisa una semana antes de borrar una entrega caducada y la vacía cuando vence el plazo.
pub(in crate::solo) fn caducar(estado: &mut Estado, ahora: f64) -> Result<(), Error> {
    let borro = estado.bd.a_la_vez(|bd| {
        let dias = dias(bd)?;
        let qs: BTreeMap<String, Value> = filas(bd, "SELECT * FROM maquinas_pedidas", [])?
            .into_iter()
            .filter_map(|q| Some((q["id"].as_str()?.to_owned(), q)))
            .collect();
        let mut borradas: BTreeMap<String, usize> = BTreeMap::new();
        for x in filas(
            bd,
            "SELECT * FROM maquinas_entregadas WHERE borrada IS NULL",
            [],
        )? {
            let id = x["id"].as_str().ok_or("Falta la entrega.")?;
            let pedida = x["pedida"].as_str().ok_or("Falta la petición.")?;
            let Some(q) = qs.get(pedida) else { continue };
            let avisada = x["avisada"].as_f64().filter(|n| *n != 0.0);
            if toca(&x, q, dias) - AVISO > ahora {
                if avisada.is_some() {
                    bd.execute(
                        "UPDATE maquinas_entregadas SET avisada=NULL WHERE id=?",
                        [id],
                    )?;
                }
            } else if avisada.is_none() {
                bd.execute(
                    "UPDATE maquinas_entregadas SET avisada=? WHERE id=?",
                    params![ahora, id],
                )?;
            } else if fin(&x, q, dias, ahora).is_some_and(|f| f <= ahora) {
                soltar(bd, id)?;
                bd.execute(
                    "UPDATE maquinas_entregadas SET disco='',disco2='',nvram='',borrada=? WHERE id=?",
                    params![ahora, id],
                )?;
                let titulo = q["titulo"].as_str().ok_or("Falta el título.")?;
                *borradas.entry(titulo.to_owned()).or_default() += 1;
            }
        }
        for (titulo, n) in &borradas {
            bd.execute(
                "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
                params![
                    ahora,
                    format!("Acaba el tiempo que se guarda «{titulo}»: borra {n} máquinas entregadas")
                ],
            )?;
        }
        Ok(!borradas.is_empty())
    })?;
    if borro {
        equipo::apagado::limpiar(estado)?;
    }
    Ok(())
}

/// Borra del todo copias abiertas de entregas que llevan más de seis horas paradas.
fn olvidadas(estado: &mut Estado, ahora: f64) -> Result<(), Error> {
    let marcadas = estado.bd.a_la_vez(|bd| {
        let n = bd.execute(
            "UPDATE escritorios SET estado='borrando',aviso=''
             WHERE entrega<>'' AND estado IN('apagado','error') AND creado<?",
            [ahora - OLVIDO],
        )?;
        Ok(n > 0)
    })?;
    if marcadas {
        bajas::retomar(&mut estado.bd, &mut estado.motor, ahora)?;
    }
    Ok(())
}

impl PortalSolo {
    pub(crate) fn vigilar_entregas(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            let mut barrido: Option<Instant> = None;
            loop {
                tokio::time::sleep(Duration::from_secs(2)).await;
                let Some(p) = portal.upgrade() else { break };
                let toca_barrido = barrido.is_none_or(|t| t.elapsed() > Duration::from_secs(60));
                if toca_barrido {
                    barrido = Some(Instant::now());
                }
                let hecho = tokio::task::spawn_blocking(move || -> Result<(), Error> {
                    let mut estado = p.estado()?;
                    let ahora = segundos()?;
                    estado.bd.a_la_vez(|bd| vencer(bd, ahora))?;
                    procesar(&mut estado)?;
                    if toca_barrido {
                        caducar(&mut estado, ahora)?;
                        olvidadas(&mut estado, ahora)?;
                    }
                    Ok(())
                })
                .await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se han podido revisar las entregas pendientes.");
                }
            }
        });
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use sesion::consultas::entregas::{COLA, como, pega};

    #[test]
    fn los_turnos_de_moodle_no_son_suyos() -> Result<(), Error> {
        // Sin ninguna tabla lti_*: como una base en la que Moodle aún no existe.
        let bd = Connection::open_in_memory()?;
        bd.execute_batch(
            "CREATE TABLE maquinas_pedidas(id TEXT PRIMARY KEY,tipo TEXT NOT NULL);
             CREATE TABLE maquinas_turno(pedida TEXT NOT NULL REFERENCES maquinas_pedidas(id) ON DELETE CASCADE,persona INTEGER NOT NULL,
               escritorio TEXT NOT NULL,por TEXT NOT NULL,solicitada REAL NOT NULL,corregida INTEGER NOT NULL DEFAULT 0,viva INTEGER,
               intentos INTEGER NOT NULL DEFAULT 0,aviso TEXT NOT NULL DEFAULT '',PRIMARY KEY(pedida,persona));
             INSERT INTO maquinas_pedidas VALUES('m','moodle'),('g','grupo'),('d','despliegue');
             INSERT INTO maquinas_turno(pedida,persona,escritorio,por,solicitada,aviso) VALUES
               ('m',4,'e','alumno',1,''),('g',4,'e','alumno',3,''),('d',5,'l','limite',2,''),('g',5,'l','alumno',0,'Falló.');",
        )?;
        let l: Vec<_> = turnos(&bd)?
            .into_iter()
            .map(|t| (t.pedida, t.persona))
            .collect();
        assert_eq!(l, [("d".into(), 5), ("g".into(), 4)]);
        Ok(())
    }

    #[test]
    fn clasifica_como_y_pega() {
        let base = json!({"por":"limite","viva":1,"solicitada":1000.0,"congelada":1000.0 + COLA + 1.0,"corregida":0});
        let q = json!({"limite":1000.0,"tardias":0,"repetir":1});
        let mut casos = Vec::new();
        for cambio in [
            json!({}),
            json!({"viva":0}),
            json!({"congelada":1100.0}),
            json!({"por":"alumno"}),
            json!({"por":"alumno","solicitada":1001.0}),
            json!({"por":"alumno","solicitada":1001.0,"corregida":1}),
        ] {
            let mut x = base.clone();
            if let (Some(o), Some(c)) = (x.as_object_mut(), cambio.as_object()) {
                for (k, v) in c {
                    o.insert(k.clone(), v.clone());
                }
            }
            casos.push(como(&x, &q));
        }
        assert_eq!(
            casos,
            ["tras_plazo", "al_acabar", "al_acabar", "a_tiempo", "tarde", "reabierta"]
        );

        assert_eq!(pega(&q, None, 900.0), "");
        assert!(pega(&q, None, 1100.0).contains("tardías"));
        assert_eq!(pega(&json!({"limite":1000.0,"tardias":1,"repetir":1}), None, 1100.0), "");
        let ya = json!({"reabierta":0});
        assert!(pega(&q, Some(&ya), 1100.0).contains("ya está guardada"));
        assert!(pega(&json!({"limite":1000.0,"tardias":0,"repetir":0}), Some(&ya), 900.0).contains("una vez"));
        assert_eq!(pega(&q, Some(&json!({"reabierta":1})), 1100.0), "");
    }
}
