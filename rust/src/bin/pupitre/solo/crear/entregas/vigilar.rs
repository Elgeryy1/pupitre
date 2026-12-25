//! Vencimientos automáticos, congelación de máquinas en cola, caducidad y copias olvidadas.
use super::*;
use horarios::Reloj;
use pupitre::horarios::Orden;
use rusqlite::Transaction;
use sesion::consultas::entregas::{AVISO, dias, fin, gente_lista, posibles, toca};
use std::{collections::BTreeMap, time::Instant};

const INTENTOS: i64 = 3;
const OLVIDO: f64 = 6.0 * 3600.0;

const ELIMINADO: &str = "El escritorio se eliminó antes de guardarlo. No se ha entregado nada.";
const FALLO: &str = "No se ha podido guardar la máquina. El escritorio está como estaba.";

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
    equipo: Value,
}

/// Una máquina ya parada, a la espera de que se copien sus discos sin retener el portal.
pub(in crate::solo) struct Pendiente {
    id: String,
    t: Turno,
    e: Escritorio,
    viva: i64,
    forzada: bool,
    congelada: f64,
    /// Qué disco es, de dónde sale y adónde va.
    discos: Vec<(&'static str, String, String)>,
    motor: Central,
    _obra: discos::Reserva,
}

struct Copiado {
    capacidad: i64,
    base: Option<String>,
    ocupado: i64,
    huella: String,
}

/// Al arrancar, desbloquea turnos que fallaron demasiadas veces por caídas del portal.
pub(in crate::solo) fn retomar(bd: &Connection) -> Result<(), Error> {
    bd.execute(
        "UPDATE maquinas_turno
         SET aviso='El portal se ha interrumpido varias veces al guardarla. No se ha entregado nada.'
         WHERE aviso='' AND intentos>=?
           AND pedida NOT IN(SELECT id FROM maquinas_pedidas WHERE tipo='moodle')",
        [INTENTOS],
    )?;
    Ok(())
}

/// Al acabar un plazo con recogida automática, apunta a quien falta sin adivinar si tiene varios escritorios.
pub(in crate::solo) fn vencer(bd: &Connection, ahora: f64) -> Result<(), Error> {
    for q in filas(
        bd,
        // Con su despliegue eliminado pero recuperable, el plazo espera.
        "SELECT * FROM maquinas_pedidas WHERE recoger=1 AND cerrada=0 AND limite<=?
            AND NOT (tipo='despliegue' AND EXISTS(SELECT 1 FROM despliegues_borrados b WHERE b.id=maquinas_pedidas.valor))",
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
                format!(
                    "Termina el plazo de «{titulo}»: guarda {n} máquinas de quien no ha entregado"
                )
            ],
        )?;
    }
    Ok(())
}

fn leer_turno(bd: &Connection, pedida: &str, persona: i64) -> Result<Option<Turno>, Error> {
    Ok(bd
        .query_row(
            "SELECT pedida,persona,escritorio,por,solicitada,corregida,viva
             FROM maquinas_turno WHERE pedida=? AND persona=? AND aviso=''",
            params![pedida, persona],
            |r| {
                Ok(Turno {
                    pedida: r.get(0)?,
                    persona: r.get(1)?,
                    escritorio: r.get(2)?,
                    por: r.get(3)?,
                    solicitada: r.get(4)?,
                    corregida: r.get(5)?,
                    viva: r.get(6)?,
                })
            },
        )
        .optional()?)
}

fn leer_escritorio(bd: &Connection, id: &str) -> Result<Option<Escritorio>, Error> {
    Ok(bd
        .query_row(
            "SELECT id,dueno,nombre,estado,volumen,disco2,nvram,plantilla,json_object('so',so,
             'firmware',firmware,'tpm',tpm,'disco_bus',disco_bus,'tarjeta_red',tarjeta_red,
             'video',video,'ram',ram,'cpu',cpu,'disco2_gb',disco2_gb) FROM escritorios WHERE id=?",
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
                    equipo: serde_json::from_str(&r.get::<_, String>(8)?).unwrap_or_default(),
                })
            },
        )
        .optional()?)
}

fn fallar(bd: &Connection, pedida: &str, persona: i64, aviso: &str) -> Result<(), Error> {
    bd.execute(
        "UPDATE maquinas_turno SET aviso=? WHERE pedida=? AND persona=?",
        params![aviso, pedida, persona],
    )?;
    Ok(())
}

/// Quién hace la transacción: el motor simulado, aquí mismo; con libvirt, `obrar`, sin el portal cogido mientras para o copia.
enum Quien<'a> {
    Aqui(&'a mut Estado),
    Obrando(&'a PortalSolo),
}

impl Quien<'_> {
    fn con<T>(&mut self, f: impl FnOnce(&mut Estado) -> Result<T, Error>) -> Result<T, Error> {
        match self {
            Self::Aqui(e) => f(e),
            Self::Obrando(p) => f(&mut *p.estado()?),
        }
    }

    fn hacer<T>(
        &mut self,
        espera: Duration,
        f: impl FnMut(&Transaction<'_>, &mut dyn Motor) -> Result<T, Error>,
    ) -> Result<T, Error> {
        match self {
            Self::Aqui(e) => e.probar(f),
            Self::Obrando(p) => p.obrar(espera, f),
        }
    }
}

fn turnos(bd: &Connection) -> Result<Vec<(String, i64)>, Error> {
    Ok(bd
        .prepare("SELECT pedida,persona FROM maquinas_turno WHERE aviso=''
             AND pedida NOT IN(SELECT id FROM maquinas_pedidas WHERE tipo='moodle') ORDER BY solicitada")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<_>>()?)
}

/// Para las máquinas que esperan y las deja en la cola de copia. Con libvirt parar tarda: lo hace `preparar_con_libvirt`. Las del aula virtual las guarda `moodle::guardado`.
pub(in crate::solo) fn preparar(estado: &mut Estado) -> Result<(), Error> {
    if estado.motor.tarda() {
        return Ok(());
    }
    for (pedida, persona) in turnos(&estado.bd.0)? {
        preparar_una(&mut Quien::Aqui(estado), &pedida, persona)?;
    }
    Ok(())
}

/// Un turno que falla no frena a los demás.
fn preparar_una(quien: &mut Quien<'_>, pedida: &str, persona: i64) -> Result<(), Error> {
    let mut sin_parar = false;
    let e = match empezar(quien, pedida, persona, &mut sin_parar) {
        Ok(Some(p)) => {
            return quien.con(|e| {
                e.entregando.push_back(p);
                Ok(())
            });
        }
        Ok(None) => return Ok(()),
        Err(e) => e,
    };
    eprintln!("No se ha podido empezar una entrega: {e}");
    let aviso = if sin_parar {
        "Tu escritorio no se ha parado a tiempo y no se ha entregado nada. Apágalo desde dentro y vuelve a entregar."
    } else {
        FALLO
    };
    // No se ha llegado a tocar: solo se explica.
    quien.con(|estado| {
        estado.bd.a_la_vez(|bd| {
            bd.execute(
                "UPDATE escritorios SET aviso=? WHERE id=(SELECT escritorio FROM maquinas_turno WHERE pedida=? AND persona=?)",
                params![aviso, pedida, persona],
            )?;
            fallar(bd, pedida, persona, aviso)
        })
    })
}

/// El turno, su escritorio, si estaba en marcha, si ha habido que forzar y los discos que se copian.
type Listo = (
    Turno,
    Escritorio,
    i64,
    bool,
    Vec<(&'static str, String, String)>,
);

/// Hasta dónde ha llegado un intento, para saber qué se le dice a la persona.
#[derive(Default)]
struct Paso {
    parando: bool,
    limite: bool,
}

fn empezar(
    quien: &mut Quien<'_>,
    pedida: &str,
    persona: i64,
    sin_parar: &mut bool,
) -> Result<Option<Pendiente>, Error> {
    let ahora = segundos()?;
    let id = clave();
    // Un sistema con agente puede tardar más en apagarse.
    let so = quien.con(|e| {
        // Si estaba en marcha se apunta antes de pararlo y aparte: la transacción que lo para no se
        // confirma hasta que está parado, y si el portal se cae entretanto se quedaría apagado.
        e.bd.0.execute(
            "UPDATE maquinas_turno SET viva=(SELECT estado NOT IN('apagado','error') FROM escritorios
                 WHERE id=maquinas_turno.escritorio)
             WHERE pedida=? AND persona=? AND aviso='' AND viva IS NULL
               AND (SELECT estado FROM escritorios WHERE id=maquinas_turno.escritorio)
                 NOT IN('creando','restaurando','borrando','guardando','copiando','desechando')",
            params![pedida, persona],
        )?;
        Ok(e.bd
            .0
            .query_row(
                "SELECT coalesce(e.so,'') FROM maquinas_turno t JOIN escritorios e ON e.id=t.escritorio WHERE t.pedida=? AND t.persona=?",
                params![pedida, persona],
                |r| r.get::<_, String>(0),
            )
            .optional()?)
    })?;
    let espera = Duration::from_secs(if so.is_none_or(|s| s.is_empty()) {
        60
    } else {
        240
    });
    let mut forzar = false;
    let listo = loop {
        let mut paso = Paso::default();
        let r = quien.hacer(espera, |bd, motor| {
            paso = Paso::default();
            congelar(bd, motor, pedida, persona, &id, ahora, forzar, &mut paso)
        });
        match r {
            Ok(x) => break x,
            // Negarse a apagar no puede servir para saltarse el plazo.
            Err(_) if paso.parando && paso.limite && !forzar => forzar = true,
            Err(e) => {
                *sin_parar = paso.parando && !paso.limite;
                return Err(e);
            }
        }
    };
    let Some((t, e, viva, forzada, discos)) = listo else {
        return Ok(None);
    };
    quien.con(|estado| {
        let obra = estado
            .en_obra
            .reservar(discos.iter().flat_map(|(_, o, d)| [o.clone(), d.clone()]));
        Ok(Some(Pendiente {
            id,
            t,
            e,
            viva,
            forzada,
            congelada: segundos()?,
            discos,
            motor: estado.motor.clone(),
            _obra: obra,
        }))
    })
}

/// Lo de dentro de la transacción. Con libvirt se repite entero hasta que la máquina está parada.
#[allow(clippy::too_many_arguments)]
fn congelar(
    bd: &Transaction<'_>,
    motor: &mut dyn Motor,
    pedida: &str,
    persona: i64,
    id: &str,
    ahora: f64,
    forzar: bool,
    paso: &mut Paso,
) -> Result<Option<Listo>, Error> {
    let Some(t) = leer_turno(bd, pedida, persona)? else {
        return Ok(None);
    };
    let Some(e) = leer_escritorio(bd, &t.escritorio)?.filter(|e| {
        e.dueno == persona && !matches!(e.estado.as_str(), "papelera" | "desechando" | "borrando")
    }) else {
        fallar(bd, pedida, persona, ELIMINADO)?;
        return Ok(None);
    };
    if escritorios::ocupado(&e.estado).is_some() {
        return Ok(None);
    }
    // Tras una caída manda lo que había al empezar.
    let viva = t
        .viva
        .unwrap_or_else(|| i64::from(!matches!(e.estado.as_str(), "apagado" | "error")));
    bd.execute(
        "UPDATE maquinas_turno SET viva=?,intentos=intentos+1 WHERE pedida=? AND persona=?",
        params![viva, pedida, persona],
    )?;
    paso.limite = t.por == "limite";
    paso.parando = true;
    paradas::pedir(bd, &e.id, "entrega", None, "")?;
    discos::parar(bd, motor, &e.id, ahora, forzar)?;
    paso.parando = false;
    bd.execute(
        "UPDATE escritorios SET estado='copiando',aviso='' WHERE id=?",
        [&e.id],
    )?;
    let raiz = format!("{}-{}-e{id}", motor.prefijo(), e.id);
    let mut son = vec![];
    for (k, origen, fin) in [
        ("disco", &e.volumen, ".qcow2"),
        ("disco2", &e.disco2, "b.qcow2"),
        ("nvram", &e.nvram, "-vars.fd"),
    ] {
        // Los dos últimos nacen con el primer encendido.
        if origen.is_empty() || k != "disco" && !motor.existe_disco(origen)? {
            continue;
        }
        let destino = format!("{raiz}{fin}");
        // Si el portal se cae a medias, de aquí se borra.
        bd.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [&destino])?;
        son.push((k, origen.clone(), destino));
    }
    Ok(Some((t, e, viva, forzar, son)))
}

impl Pendiente {
    /// Puede tardar: trabaja con su réplica del motor.
    fn copiar(&mut self) -> Result<Vec<Copiado>, String> {
        let interno = |e: Error| {
            eprintln!("No se ha podido copiar una entrega: {e}");
            FALLO.to_owned()
        };
        if !entregar::cabe(&self.motor, &self.e.volumen, &self.e.disco2).map_err(interno)? {
            return Err(entregar::SIN_SITIO.into());
        }
        let mut uno = |origen: &str, destino: &str| -> Result<Copiado, Error> {
            let m = &mut self.motor;
            m.copiar_capa(origen, destino)?;
            Ok(Copiado {
                capacidad: m.medida(destino)?.capacidad,
                base: m.inventario()?.remove(destino).and_then(|d| d.base),
                ocupado: ocupado(m, destino),
                huella: comprobar::huella_disco(m, destino)?,
            })
        };
        self.discos
            .iter()
            .map(|(_, o, d)| uno(o, d).map_err(interno))
            .collect()
    }

    /// Con libvirt: la copia es una faena y la huella se calcula después, sin el portal cogido.
    fn copiar_con_libvirt(&mut self, portal: &PortalSolo) -> Result<Vec<Copiado>, String> {
        let interno = |e: Error| {
            eprintln!("No se ha podido copiar una entrega: {e}");
            FALLO.to_owned()
        };
        if !entregar::cabe(&self.motor, &self.e.volumen, &self.e.disco2).map_err(interno)? {
            return Err(entregar::SIN_SITIO.into());
        }
        portal
            .obrar(Duration::from_secs(60), |_, m| {
                for (_, origen, destino) in &self.discos {
                    m.copiar_capa(origen, destino)?;
                }
                Ok(())
            })
            .map_err(interno)?;
        self.motor = portal.estado().map_err(interno)?.motor.clone();
        let kvm = self.motor.real().ok_or(FALLO)?.kvm.clone();
        let uno = |destino: &str| -> Result<Copiado, Error> {
            let m = &self.motor;
            Ok(Copiado {
                capacidad: m.medida(destino)?.capacidad,
                base: m.inventario()?.remove(destino).and_then(|d| d.base),
                ocupado: ocupado(m, destino),
                huella: comprobar::huella(kvm.leer_disco(destino)?)?,
            })
        };
        self.discos
            .iter()
            .map(|(_, _, d)| uno(d).map_err(interno))
            .collect()
    }

    /// Hasta aquí no hay entrega. Después, está entera. Dice si sustituye a otra.
    fn apuntar(&self, estado: &mut Estado, copiados: &[Copiado]) -> Result<bool, Error> {
        let Self { id, t, e, .. } = self;
        estado.probar(|bd, motor| {
            if leer_turno(bd, &t.pedida, t.persona)?.is_none() {
                return Err("La entrega ya no se esperaba.".into());
            }
            // Con libvirt la copia ya está en el almacén.
            if !motor.tarda() {
                for ((_, _, destino), c) in self.discos.iter().zip(copiados) {
                    motor.incorporar(destino, c.capacidad, c.base.as_deref())?;
                }
            }
            let huellas: Vec<_> = self
                .discos
                .iter()
                .zip(copiados)
                .map(|((k, ..), c)| (*k, c.huella.clone()))
                .collect();
            let son = |k: &str| {
                self.discos
                    .iter()
                    .find(|d| d.0 == k)
                    .map_or("", |d| d.2.as_str())
            };
            let (nombre, usuario, grupo): (String, String, String) = bd.query_row(
                "SELECT nombre,usuario,grupo FROM personas WHERE id=?",
                [t.persona],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )?;
            let mut equipo = e.equipo.clone();
            equipo["plantilla"] = bd.query_row(
                "SELECT nombre FROM plantillas WHERE id=?",
                [&e.plantilla],
                |r| r.get::<_, String>(0),
            )?
            .into();
            let viejo: Option<(String, i64, String, Option<f64>)> = bd
                .query_row(
                    "SELECT id,numero,comentario,devuelta FROM maquinas_entregadas WHERE pedida=? AND persona=?",
                    params![t.pedida, t.persona],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
                )
                .optional()?;
            let habia = viejo.is_some();
            // Lo que se le dijo sobre la anterior sigue a la vista: la nueva suele ser la respuesta.
            let (numero, comentario, devuelta) = match viejo {
                Some((v, n, c, d)) => {
                    soltar(bd, &v)?;
                    bd.execute("DELETE FROM maquinas_entregadas WHERE id=?", [v])?;
                    (n + 1, c, d)
                }
                None => (1, String::new(), None),
            };
            bd.execute(
                "INSERT INTO maquinas_entregadas(
                    id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,
                    disco,disco2,nvram,equipo,por,solicitada,congelada,viva,forzada,corregida,
                    numero,huella,huellas,bytes,comentario,devuelta
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                params![
                    id,
                    t.pedida,
                    t.persona,
                    nombre,
                    usuario,
                    grupo,
                    e.id,
                    e.nombre,
                    son("disco"),
                    son("disco2"),
                    son("nvram"),
                    equipo.to_string(),
                    t.por,
                    t.solicitada,
                    self.congelada,
                    self.viva,
                    self.forzada,
                    t.corregida,
                    numero,
                    comprobar::total(&huellas),
                    json!(huellas.into_iter().collect::<BTreeMap<_, _>>()).to_string(),
                    copiados.iter().map(|c| c.ocupado).sum::<i64>(),
                    comentario,
                    devuelta,
                ],
            )?;
            self.olvidar_copias(bd)?;
            bd.execute(
                "DELETE FROM maquinas_turno WHERE pedida=? AND persona=?",
                params![t.pedida, t.persona],
            )?;
            bd.execute(
                "UPDATE escritorios SET estado='apagado',aviso='' WHERE id=?",
                [&e.id],
            )?;
            if t.por == "limite" {
                bd.execute(
                    "INSERT INTO mensajes(persona,de,texto,cuando)
                     SELECT ?,'Pupitre','Ha terminado el plazo de «'||titulo||'» y se ha guardado tu máquina tal como estaba.',?
                     FROM maquinas_pedidas WHERE id=?",
                    params![t.persona, self.congelada, t.pedida],
                )?;
            }
            Ok(habia)
        })
    }

    fn olvidar_copias(&self, bd: &Connection) -> Result<(), Error> {
        for (_, _, d) in &self.discos {
            bd.execute("DELETE FROM sobrantes WHERE volumen=?", [d])?;
        }
        Ok(())
    }
}

fn reencender(estado: &mut Estado, id: &str) -> Result<(), Error> {
    let ahora = segundos()?;
    let hecho = estado.probar(|bd, motor| Reloj { bd, motor, ahora }.hacer(id, Orden::Encender));
    let aviso = match hecho {
        Ok(None) => return Ok(()),
        Ok(Some(m)) => m,
        Err(_) => "No se ha podido volver a iniciar.".into(),
    };
    estado.bd.0.execute(
        "UPDATE escritorios SET aviso=? WHERE id=? AND estado='apagado'",
        params![aviso, id],
    )?;
    Ok(())
}

/// Avisa una semana antes de borrar una entrega caducada y la vacía cuando vence el plazo.
pub(in crate::solo) fn caducar(estado: &mut Estado, ahora: f64) -> Result<(), Error> {
    let en_obra = estado.en_obra.clone();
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
            } else if fin(&x, q, dias, ahora).is_some_and(|f| f <= ahora)
                && !DISCOS.iter().any(|k| x[*k].as_str().is_some_and(|v| en_obra.tiene(v)))
            {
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
                    preparar(&mut estado)?;
                    let con_libvirt = if estado.motor.tarda() {
                        turnos(&estado.bd.0)?
                    } else {
                        vec![]
                    };
                    drop(estado);
                    for (pedida, persona) in con_libvirt {
                        preparar_una(&mut Quien::Obrando(&p), &pedida, persona)?;
                    }
                    let mut estado = p.estado()?;
                    p.entregar.notify_one();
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
        // Las copias van aparte y de una en una: una clase entera no puede parar el portal ni el reloj de los plazos.
        let (portal, turno) = (Arc::downgrade(self), self.entregar.clone());
        tokio::spawn(async move {
            loop {
                let _ = tokio::time::timeout(Duration::from_secs(5), turno.notified()).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || p.guardar_entregas()).await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se ha podido guardar una entrega.");
                }
            }
        });
    }

    fn guardar_entregas(&self) -> Result<(), Error> {
        loop {
            let Some(mut p) = self.estado()?.entregando.pop_front() else {
                return Ok(());
            };
            let copiados = {
                let _turno = self.turno_discos();
                // Pase lo que pase, el escritorio no se queda ocupado.
                std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                    if p.motor.tarda() {
                        p.copiar_con_libvirt(self)
                    } else {
                        p.copiar()
                    }
                }))
                .unwrap_or_else(|_| Err(FALLO.into()))
            };
            let mut estado = self.estado()?;
            let hecho = copiados.and_then(|l| {
                p.apuntar(&mut estado, &l).map_err(|e| {
                    eprintln!("No se ha podido apuntar una entrega: {e}");
                    FALLO.into()
                })
            });
            match hecho {
                Ok(true) => {
                    if equipo::apagado::limpiar(&mut estado).is_err() {
                        eprintln!(
                            "Quedan discos de una entrega sustituida. Se volverá a intentar."
                        );
                    }
                }
                Ok(false) => {}
                Err(aviso) => {
                    // Con libvirt lo copiado a medias se queda en «sobrantes» y lo recoge la limpieza.
                    let simulado = !estado.motor.tarda();
                    if simulado {
                        for (_, _, d) in &p.discos {
                            estado.motor.descartar(d);
                        }
                    }
                    estado.bd.a_la_vez(|bd| {
                        if simulado {
                            p.olvidar_copias(bd)?;
                        }
                        bd.execute(
                            "UPDATE escritorios SET estado='apagado',aviso=? WHERE id=? AND estado='copiando'",
                            params![aviso, p.e.id],
                        )?;
                        fallar(bd, &p.t.pedida, p.t.persona, &aviso)
                    })?;
                }
            }
            if p.viva != 0 {
                reencender(&mut estado, &p.e.id)?;
            }
        }
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use sesion::consultas::entregas::{COLA, como, pega};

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
            [
                "tras_plazo",
                "al_acabar",
                "al_acabar",
                "a_tiempo",
                "tarde",
                "reabierta"
            ]
        );

        assert_eq!(pega(&q, None, 900.0), "");
        assert!(pega(&q, None, 1100.0).contains("tardías"));
        assert_eq!(
            pega(
                &json!({"limite":1000.0,"tardias":1,"repetir":1}),
                None,
                1100.0
            ),
            ""
        );
        let ya = json!({"reabierta":0});
        assert!(pega(&q, Some(&ya), 1100.0).contains("ya está guardada"));
        assert!(
            pega(
                &json!({"limite":1000.0,"tardias":0,"repetir":0}),
                Some(&ya),
                900.0
            )
            .contains("una vez")
        );
        assert_eq!(pega(&q, Some(&json!({"reabierta":1})), 1100.0), "");
    }
}
