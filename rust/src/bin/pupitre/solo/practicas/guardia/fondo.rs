//! El reloj del turno y el vigilante. Solo corre mientras el portal está en marcha: un hueco largo (un reinicio) no cuenta.
//! Lo que se habla con un escritorio va sin retener la base, por turnos, como en las correcciones.
use super::*;
use invitado::{Falla, Invitado, plazo};
use std::{sync::Mutex, sync::atomic::AtomicBool};

/// Escritorios a la vez. Los demás esperan su vuelta: con 30, cada uno se mira cada pocas vueltas.
const A_LA_VEZ: usize = 4;
/// Cada cuánto se mira cada escritorio, en segundos.
const INTERVALO: f64 = 15.;
/// Si pasa más entre dos vueltas, el portal ha estado parado: ese rato no corre.
const HUECO: f64 = 30.;
/// Lo que como mucho se cuenta entre dos miradas seguidas.
const TRAMO: f64 = 90.;
const TIEMPO_GUION: i64 = 90;
const INTENTOS: u32 = 3;

struct Trabajo {
    clave: (String, i64),
    uuid: String,
    windows: bool,
    montaje: Option<String>,
    averias: Vec<(String, Value)>,
    criterios: Vec<Value>,
    limpiar: Option<Vec<String>>,
    /// El reloj del turno al pedirlo.
    cuando: f64,
}

#[derive(Default)]
struct Hecho {
    montado: Option<Result<(), String>>,
    puestas: Vec<(String, Result<(), String>)>,
    resultados: Vec<Value>,
    limpio: Option<Result<(), String>>,
}

/// Si ya se ha usado la guardia: sin sus tablas no hay nada que hacer.
pub(super) fn hay(bd: &Connection) -> Result<bool, Error> {
    Ok(bd
        .prepare("SELECT 1 FROM sqlite_master WHERE name='guardia_puestos'")?
        .exists([])?)
}

/// Los escritorios de un turno.
fn destinos(bd: &Connection, turno: &Value) -> Result<Vec<Value>, Error> {
    filas(
        bd,
        "SELECT id, dueno FROM escritorios WHERE despliegue=? AND pieza=? AND dueno IS NOT NULL AND estado NOT IN('papelera','desechando')",
        [t(turno, "despliegue"), t(turno, "pieza")],
    )
}

fn toca(s: &Value, corrido: f64, adelantos: &Value) -> bool {
    s["minuto"].as_f64().unwrap_or(0.) * 60. <= corrido || !adelantos[t(s, "id")].is_null()
}

/// Adelanta el reloj, apunta a quien acaba de tener escritorio y entrega los mensajes que tocan.
fn avanzar(bd: &Connection, x: &mut Value, ahora: f64) -> Result<(), Error> {
    let id = t(x, "id").to_owned();
    let delta = ahora - x["ultimo"].as_f64().unwrap_or(ahora);
    let tope = x["minutos"].as_f64().unwrap_or(0.) * 60.;
    let mut corrido = x["corrido"].as_f64().unwrap_or(0.);
    if (0. ..=HUECO).contains(&delta) {
        corrido = f64::min(corrido + delta, tope);
    }
    let existe = bd
        .prepare("SELECT 1 FROM despliegues WHERE id=? AND borrando=0")?
        .exists([t(x, "despliegue")])?;
    let estado = if existe && corrido < tope {
        "curso"
    } else {
        "terminado"
    };
    bd.execute(
        "UPDATE guardia_turnos SET corrido=?, ultimo=?, estado=? WHERE id=?",
        params![corrido, ahora, estado, id],
    )?;
    x["corrido"] = json!(corrido);
    x["estado"] = json!(estado);
    let ficha = leido(&x["ficha"])?;
    let adelantos = leido(&x["adelantos"])?;
    for e in destinos(bd, x)? {
        let persona = e["dueno"].as_i64().unwrap_or(0);
        bd.execute(
            "INSERT OR IGNORE INTO guardia_puestos(turno,persona,escritorio,datos,mirado) SELECT ?,id,?,'{}',0 FROM personas WHERE id=?",
            params![id, t(&e, "id"), persona],
        )?;
        let Some(mut p) = puesto(bd, &id, persona)? else {
            continue;
        };
        if p.escritorio != t(&e, "id") {
            // Otro escritorio: la empresa hay que volver a montarla en él.
            p.datos.montado = false;
            p.datos.puestas.clear();
            bd.execute(
                "UPDATE guardia_puestos SET escritorio=?, datos=? WHERE turno=? AND persona=?",
                params![
                    t(&e, "id"),
                    serde_json::to_string(&p.datos)?,
                    id,
                    persona
                ],
            )?;
        }
    }
    for persona in personas_de(bd, &id)? {
        let Some(mut p) = puesto(bd, &id, persona)? else {
            continue;
        };
        let mut nuevo = false;
        for s in guion::lista(&ficha["sucesos"]) {
            let sid = t(s, "id");
            if s["averia"].is_null()
                && toca(s, corrido, &adelantos)
                && !p.datos.incidencias.contains_key(sid)
            {
                p.datos
                    .incidencias
                    .insert(sid.to_owned(), Incidencia::nueva(corrido));
                nuevo = true;
            }
        }
        if nuevo {
            guardar_datos(bd, &id, persona, &p.datos)?;
        }
    }
    Ok(())
}

/// Qué hay que hacer ahora en un escritorio. Si no se puede mirar, se apunta y no se cuenta como caída.
fn encargo(
    bd: &Connection,
    x: &Value,
    persona: i64,
    ahora: f64,
) -> Result<Option<Trabajo>, Error> {
    let id = t(x, "id");
    let Some(mut p) = puesto(bd, id, persona)? else {
        return Ok(None);
    };
    let terminado = x["estado"] == "terminado";
    if terminado && !p.datos.montado && p.datos.puestas.is_empty() {
        return Ok(None);
    }
    let ficha = leido(&x["ficha"])?;
    let adelantos = leido(&x["adelantos"])?;
    let corrido = x["corrido"].as_f64().unwrap_or(0.);
    let sucesos = guion::lista(&ficha["sucesos"]);
    let pendientes = sucesos
        .iter()
        .filter(|s| {
            let sid = t(s, "id");
            !terminado
                && !s["averia"].is_null()
                && toca(s, corrido, &adelantos)
                && !p.datos.puestas.contains(sid)
                && p.datos.intentos.get(sid).copied().unwrap_or(0) < INTENTOS
        })
        .map(|s| (t(s, "id").to_owned(), s["averia"].clone()))
        .collect::<Vec<_>>();
    // Una avería que toca no espera a la siguiente vuelta larga.
    let espera = if pendientes.is_empty() {
        plazo(INTERVALO)
    } else {
        plazo(3.)
    };
    if ahora - p.mirado < espera.as_secs_f64() {
        return Ok(None);
    }
    bd.execute(
        "UPDATE guardia_puestos SET mirado=? WHERE turno=? AND persona=?",
        params![ahora, id, persona],
    )?;
    let e = uno(
        bd,
        "SELECT uuid, estado, so FROM escritorios WHERE id=? AND dueno=? AND estado NOT IN('papelera','desechando')",
        params![p.escritorio, persona],
    )?;
    let windows = e.as_ref().is_some_and(|e| t(e, "so").starts_with("win"));
    let motivo = match &e {
        None => Some("Su escritorio ya no está."),
        Some(e) if e["estado"] != "listo" => {
            Some("El escritorio está parado: mientras tanto no se mira nada.")
        }
        _ if windows && guion::con_guiones(&ficha) => Some("Este guion solo funciona en Linux."),
        _ if examen::sin_cambios(bd, &p.escritorio, "orden")?.is_some() => {
            Some("El escritorio está en un examen.")
        }
        _ => None,
    };
    let (Some(e), None) = (e, motivo) else {
        p.datos.sin_mirar(motivo.unwrap_or_default());
        guardar_datos(bd, id, persona, &p.datos)?;
        return Ok(None);
    };
    let mut w = Trabajo {
        clave: (id.to_owned(), persona),
        uuid: t(&e, "uuid").to_owned(),
        windows,
        montaje: None,
        averias: vec![],
        criterios: vec![],
        limpiar: None,
        cuando: corrido,
    };
    if terminado {
        let mut l = sucesos
            .iter()
            .rev()
            .filter(|s| p.datos.puestas.contains(t(s, "id")))
            .map(|s| t(&s["averia"], "limpiar").to_owned())
            .collect::<Vec<_>>();
        if p.datos.montado && !t(&ficha, "desmontaje").is_empty() {
            l.push(t(&ficha, "desmontaje").to_owned());
        }
        w.limpiar = Some(l);
        return Ok(Some(w));
    }
    if !p.datos.montado {
        if p.datos.fallos >= INTENTOS {
            return Ok(None);
        }
        let m = t(&ficha, "montaje");
        w.montaje = (!m.is_empty()).then(|| m.to_owned());
    }
    w.averias = pendientes;
    for s in guion::lista(&ficha["servicios"]) {
        let mut c = s.clone();
        c["id"] = json!(format!("s:{}", t(s, "id")));
        w.criterios.push(c);
    }
    // Solo lo ya entregado y sin resolver: lo que se acaba de romper se mira en la vuelta siguiente.
    for s in sucesos {
        let sid = t(s, "id");
        if p.datos
            .incidencias
            .get(sid)
            .is_none_or(|i| i.resuelta.is_some())
        {
            continue;
        }
        for (n, c) in guion::lista(&s["resuelta"]).iter().enumerate() {
            let mut c = c.clone();
            c["id"] = json!(format!("i:{sid}:{n}"));
            w.criterios.push(c);
        }
    }
    Ok(Some(w))
}

/// Un guion entero dentro del escritorio, como administración. Devuelve su código.
fn correr(inv: &mut Invitado<'_>, guion: &str) -> Result<i64, String> {
    match inv.sh_con_tope(guion, &[], TIEMPO_GUION, TIEMPO_GUION) {
        Ok(Ok((c, _))) => Ok(c),
        Ok(Err(_)) => Err("Ha tardado demasiado.".into()),
        Err(Falla::Mudo(m)) => Err(m.into()),
        Err(Falla::Problema(m)) => Err(m),
        Err(_) => Err("El escritorio ha contestado algo que no se entiende.".into()),
    }
}

fn montar(inv: &mut Invitado<'_>, guion: &str) -> Result<(), String> {
    Err(match correr(inv, guion)? {
        0 => return Ok(()),
        3 => "Ya hay archivos o servicios con esos nombres: no se ha tocado nada.".into(),
        4 => "A este escritorio le faltan programas (python3 o systemd).".into(),
        n => format!("No se ha podido montar la empresa (código {n})."),
    })
}

/// Como en el taller: se mira si ya está, se rompe y se comprueba que de verdad está puesta.
fn romper(inv: &mut Invitado<'_>, a: &Value) -> Result<(), String> {
    if correr(inv, t(a, "puesta"))? == 0 {
        return Ok(());
    }
    let c = correr(inv, t(a, "romper"))?;
    if c != 0 || correr(inv, t(a, "puesta"))? != 0 {
        return Err(format!("La avería no ha quedado puesta (código {c})."));
    }
    Ok(())
}

impl PortalSolo {
    pub(crate) fn vigilar_guardia(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        let ocupados = Arc::new(Mutex::new(HashSet::<(String, i64)>::new()));
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(plazo(2.)).await;
                let Some(p) = portal.upgrade() else { break };
                let (yo, o) = (p.clone(), ocupados.clone());
                let hecho = tokio::task::spawn_blocking(move || {
                    let ya = o.lock().map(|o| o.clone()).unwrap_or_default();
                    yo.repasar_guardia(&ya)
                });
                let Ok(Ok(l)) = hecho.await else {
                    eprintln!("No se han podido revisar las guardias.");
                    continue;
                };
                for w in l {
                    if let Ok(mut o) = ocupados.lock() {
                        o.insert(w.clave.clone());
                    }
                    let (p, o) = (p.clone(), ocupados.clone());
                    tokio::task::spawn_blocking(move || {
                        let hecho = p.en_el_escritorio(&w);
                        if p.apuntar_guardia(&w, hecho).is_err() {
                            eprintln!("No se ha podido apuntar lo mirado en un escritorio.");
                        }
                        if let Ok(mut o) = o.lock() {
                            o.remove(&w.clave);
                        }
                    });
                }
            }
        });
    }

    fn repasar_guardia(&self, ocupados: &HashSet<(String, i64)>) -> Result<Vec<Trabajo>, Error> {
        let mut estado = self.estado()?;
        if !hay(&estado.bd.0)? {
            return Ok(vec![]);
        }
        let ahora = segundos()?;
        estado.bd.a_la_vez(|bd| {
            let turnos = filas(
                bd,
                "SELECT * FROM guardia_turnos WHERE estado='curso' OR estado='terminado' AND limpiar=1 ORDER BY creado",
                [],
            )?;
            let mut libres = A_LA_VEZ.saturating_sub(ocupados.len());
            let mut l = vec![];
            for mut x in turnos {
                if x["estado"] == "curso" {
                    avanzar(bd, &mut x, ahora)?;
                }
                if x["estado"] == "terminado" && x["limpiar"] != 1 {
                    continue;
                }
                let id = t(&x, "id").to_owned();
                // Primero quien lleva más sin que se le mire.
                for persona in personas_de(bd, &id)? {
                    if libres == 0 || ocupados.contains(&(id.clone(), persona)) {
                        continue;
                    }
                    if let Some(w) = encargo(bd, &x, persona, ahora)? {
                        l.push(w);
                        libres -= 1;
                    }
                }
            }
            Ok(l)
        })
    }

    /// Bloquea: habla con el escritorio sin retener la base.
    fn en_el_escritorio(&self, w: &Trabajo) -> Hecho {
        let sigue = AtomicBool::new(false);
        let abrir = || {
            let vivos = self.estado().and_then(|e| e.motor.en_marcha());
            if !vivos.map_err(Falla::Interno)?.contains(&w.uuid) {
                return Err(Falla::Mudo("El escritorio está parado."));
            }
            let canal = self.puente.agente(&w.uuid)?;
            Ok(Invitado::nuevo(canal, w.windows, &sigue))
        };
        let mudo = |_| "El escritorio no responde.".to_owned();
        let mut h = Hecho::default();
        if let Some(l) = &w.limpiar {
            h.limpio = Some(abrir().map_err(mudo).and_then(|mut inv| {
                for g in l {
                    let c = correr(&mut inv, g)?;
                    if c != 0 {
                        return Err(format!("No se ha podido quitar todo (código {c})."));
                    }
                }
                Ok(())
            }));
            return h;
        }
        if w.montaje.is_some() || !w.averias.is_empty() {
            match abrir() {
                Err(_) => return h,
                Ok(mut inv) => {
                    if let Some(g) = &w.montaje {
                        let r = montar(&mut inv, g);
                        let bien = r.is_ok();
                        h.montado = Some(r);
                        if !bien {
                            return h;
                        }
                    }
                    for (sid, a) in &w.averias {
                        h.puestas.push((sid.clone(), romper(&mut inv, a)));
                    }
                }
            }
        }
        h.resultados = comprobaciones::ejecutar(abrir, &w.criterios);
        h
    }

    fn apuntar_guardia(&self, w: &Trabajo, h: Hecho) -> Result<(), Error> {
        self.estado()?.bd.a_la_vez(|bd| {
            let (id, persona) = (&w.clave.0, w.clave.1);
            let Some(x) = uno(bd, "SELECT * FROM guardia_turnos WHERE id=?", [id])? else {
                return Ok(());
            };
            let Some(mut p) = puesto(bd, id, persona)? else {
                return Ok(());
            };
            let d = &mut p.datos;
            d.aviso.clear();
            if let Some(r) = h.limpio {
                match r {
                    Ok(()) => {
                        d.montado = false;
                        d.puestas.clear();
                    }
                    Err(m) => d.aviso = m,
                }
                return guardar_datos(bd, id, persona, d);
            }
            match h.montado {
                Some(Err(m)) => {
                    d.fallos += 1;
                    d.aviso = m;
                    return guardar_datos(bd, id, persona, d);
                }
                Some(Ok(())) => d.montado = true,
                None if w.montaje.is_none() => d.montado = true,
                // No se ha llegado a intentar.
                None => {
                    d.sin_mirar("El escritorio no responde.");
                    return guardar_datos(bd, id, persona, d);
                }
            }
            let corrido = x["corrido"].as_f64().unwrap_or(w.cuando);
            for (sid, r) in h.puestas {
                match r {
                    Ok(()) => {
                        d.puestas.insert(sid.clone());
                        d.incidencias
                            .entry(sid)
                            .or_insert_with(|| Incidencia::nueva(corrido));
                    }
                    Err(m) => {
                        *d.intentos.entry(sid).or_default() += 1;
                        d.aviso = m;
                    }
                }
            }
            if x["estado"] != "terminado" {
                d.mirar(&h.resultados, w.cuando);
            }
            guardar_datos(bd, id, persona, d)
        })
    }
}

impl Datos {
    /// No se puede saber cómo está nada: ni cuenta como caído ni como en marcha.
    pub(super) fn sin_mirar(&mut self, motivo: &str) {
        self.aviso = motivo.to_owned();
        for s in self.servicios.values_mut() {
            (s.bien, s.visto) = (None, None);
        }
    }

    pub(super) fn mirar(&mut self, resultados: &[Value], cuando: f64) {
        let mut incidencias = HashMap::<&str, (bool, bool)>::new();
        for r in resultados {
            let id = t(r, "id");
            let pasa = r["pasa"].as_bool();
            if let Some(sid) = id.strip_prefix("s:") {
                let s = self.servicios.entry(sid.to_owned()).or_default();
                if let (Some(_), Some(visto), Some(antes)) = (pasa, s.visto, s.bien) {
                    let tramo = (cuando - visto).clamp(0., TRAMO);
                    s.vigilado += tramo;
                    if !antes {
                        s.caido += tramo;
                    }
                }
                s.bien = pasa;
                s.visto = pasa.map(|_| cuando);
            } else if let Some((sid, _)) = id.strip_prefix("i:").and_then(|x| x.split_once(':')) {
                let v = incidencias.entry(sid).or_insert((true, false));
                v.0 &= pasa == Some(true);
                v.1 |= pasa == Some(false);
            }
        }
        for (sid, (todas, alguna_no)) in incidencias {
            let Some(i) = self.incidencias.get_mut(sid) else {
                continue;
            };
            if i.resuelta.is_some() {
                continue;
            }
            if todas {
                i.resuelta = Some(i.marcada.map_or(cuando, |m| m.min(cuando)));
                i.comprobada = true;
                i.negada = false;
            } else if alguna_no && i.marcada.is_some_and(|m| m < cuando) {
                // La había dado por resuelta y todavía no lo está.
                (i.marcada, i.negada) = (None, true);
                i.marca = "curso".into();
            }
        }
    }
}
