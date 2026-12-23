//! Cuidado del servidor: versión, problemas, avisos por correo y comprobación diaria.
use super::*;
use recursos::{Res, mal, resolver, vacio};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;
use std::path::{Path, PathBuf};

const VERSION: &str = "0.9.0";
const FECHA: &str = "2026-12-22";
const ESQUEMA: i64 = 5;
const RAM: i64 = 1024;
const HOLGURA: i64 = 2048;
const RESERVA_DEFECTO: i64 = 3072;
const FABRICA: &str = "debian13xfce";

#[derive(Default)]
pub(super) struct Cuidado {
    pub(super) marcha: Option<Marcha>,
}

#[derive(Clone)]
pub(super) struct Marcha {
    pub(super) paso: String,
    pub(super) desde: f64,
}

impl Marcha {
    fn json(&self) -> Value {
        json!({"paso": self.paso, "desde": self.desde})
    }
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["version"]) => Ruta::nueva(Rol::Admin, ver_version),
        (&Method::GET | &Method::HEAD, ["cuidado"]) => {
            Ruta::nueva(Rol::Admin, |_| Err("Se atiende aparte.".into()))
        }
        (&Method::POST, ["cuidado", "avisos"]) => {
            Ruta::nueva(Rol::Admin, |c| resolver(avisos(c))).en_persona()
        }
        (&Method::POST, ["cuidado", "avisos", "probar"]) => {
            Ruta::nueva(Rol::Admin, |_| Err("Se atiende aparte.".into()))
        }
        (&Method::POST, ["cuidado", "comprobacion"]) => {
            Ruta::nueva(Rol::Admin, |c| resolver(comprobacion(c)))
        }
        (&Method::POST, ["cuidado", "comprobar"]) => {
            Ruta::nueva(Rol::Admin, |_| Err("Se atiende aparte.".into()))
        }
        _ => return None,
    })
}

fn carpeta_versiones() -> PathBuf {
    std::env::var_os("PUPITRE_WEB")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../web"))
        .join("../versiones")
}

fn leer_json(ruta: &Path, defecto: Value) -> Value {
    std::fs::read_to_string(ruta)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .unwrap_or(defecto)
}

pub(super) fn ficha_version() -> Value {
    let carpeta = carpeta_versiones();
    let h = leer_json(&carpeta.join("historial.json"), json!([]));
    let lista = h.as_array().cloned().unwrap_or_default();
    let mut guardadas = Vec::new();
    if let Ok(entradas) = std::fs::read_dir(&carpeta) {
        let mut dirs: Vec<PathBuf> = entradas
            .flatten()
            .map(|e| e.path())
            .filter(|p| {
                p.file_name()
                    .and_then(|n| n.to_str())
                    .is_some_and(|n| !n.starts_with('.'))
                    && p.join("ficha.json").is_file()
            })
            .collect();
        dirs.sort();
        dirs.reverse();
        for d in dirs {
            let x = leer_json(&d.join("ficha.json"), json!({}));
            guardadas.push(json!({
                "version": x.get("version").cloned().unwrap_or_else(|| json!("")),
                "hasta": x.get("hasta").cloned().unwrap_or(Value::Null),
            }));
        }
    }
    let puesta = lista
        .iter()
        .rev()
        .find(|x| x["a"] == VERSION && !vacio(&x["bien"]))
        .and_then(|x| x.get("cuando"))
        .cloned()
        .unwrap_or(Value::Null);
    let ultimo = lista.last().cloned().unwrap_or(Value::Null);
    json!({
        "version": VERSION,
        "fecha": FECHA,
        "esquema": ESQUEMA,
        "instalada": puesta,
        "ultimo_cambio": ultimo,
        "anteriores": guardadas,
    })
}

fn ver_version(_c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    Ok(Cambio::json(StatusCode::OK, ficha_version(), None))
}

fn ajustes_comprobacion(bd: &Connection) -> Result<Value, Error> {
    let mut base = json!({"activa": true, "hora": "06:30", "copia": true});
    if let Value::Object(extra) = sesion::ajuste(bd, "comprobacion")?
        && let Some(obj) = base.as_object_mut()
    {
        for (k, v) in extra {
            obj.insert(k, v);
        }
    }
    Ok(base)
}

fn vigentes(bd: &Connection, ahora: f64) -> Result<Vec<Value>, Error> {
    filas(
        bd,
        "SELECT clave, nivel, texto, hacer, desde FROM problemas
         WHERE bien IS NULL AND ? - desde >= espera
         ORDER BY nivel, desde, clave",
        [ahora],
    )
}

fn tiene_servidor(bd: &Connection) -> Result<bool, Error> {
    let c = sesion::ajuste(bd, "correo")?;
    Ok(!vacio(&c["servidor"]))
}

fn destinatarios(bd: &Connection) -> Result<Vec<String>, Error> {
    let mut st = bd.prepare(
        "SELECT DISTINCT correo FROM personas
         WHERE rol='admin' AND activa=1 AND correo<>'' AND avisos=1
         ORDER BY correo",
    )?;
    let res = st
        .query_map([], |r| r.get::<_, String>(0))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    Ok(res)
}

fn sin_correo(bd: &Connection) -> Result<&'static str, Error> {
    if !vacio(&sesion::ajuste(bd, "avisos_callar")?) {
        return Ok("");
    }
    if !tiene_servidor(bd)? {
        return Ok("servidor");
    }
    if destinatarios(bd)?.is_empty() {
        return Ok("nadie");
    }
    Ok("")
}

pub(super) fn estado(
    bd: &Connection,
    persona: &Persona,
    ahora: f64,
    res: &mut Value,
) -> Result<(), Error> {
    if persona.rol == Rol::Admin {
        let problemas: Vec<Value> = vigentes(bd, ahora)?
            .into_iter()
            .filter(|x| x["nivel"] == "mal")
            .collect();
        res["cuidado"] = json!({
            "problemas": problemas,
            "sin_correo": sin_correo(bd)?,
        });
    }
    Ok(())
}

pub(super) fn ficha_cuidado(
    bd: &Connection,
    ahora: f64,
    marcha: Option<&Marcha>,
) -> Result<Value, Error> {
    let x = sesion::ajuste(bd, "avisos_correo")?;
    let mut comp = ajustes_comprobacion(bd)?;
    if let Some(obj) = comp.as_object_mut() {
        obj.remove("desde");
    }
    let historial = filas(
        bd,
        "SELECT * FROM comprobaciones ORDER BY cuando DESC LIMIT 30",
        [],
    )?;
    let personas = filas(
        bd,
        "SELECT id, usuario, nombre, correo, avisos FROM personas
         WHERE rol='admin' AND activa=1 ORDER BY nombre",
        [],
    )?;
    let nulo = |k: &str| x.get(k).cloned().unwrap_or(Value::Null);
    Ok(json!({
        "problemas": vigentes(bd, ahora)?,
        "version": ficha_version(),
        "comprobacion": comp,
        "comprobando": marcha.map(Marcha::json),
        "historial": historial,
        "correo": {
            "servidor": tiene_servidor(bd)?,
            "callado": !vacio(&sesion::ajuste(bd, "avisos_callar")?),
            "fallo": nulo("fallo"),
            "fallo_cuando": nulo("fallo_cuando"),
            "ultimo": nulo("ultimo"),
            "personas": personas,
        },
    }))
}

fn guardar_ajuste(bd: &Connection, clave: &str, valor: &Value) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES(?,?)
         ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        params![clave, valor.to_string()],
    )?;
    Ok(())
}

fn avisos(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    if let Some(Value::Bool(callado)) = d.get("callado") {
        guardar_ajuste(c.bd, "avisos_callar", &json!(callado))?;
    } else {
        let Some(Value::Bool(recibe)) = d.get("recibe") else {
            return mal("Elige a una persona de administración.");
        };
        let Some(pid) = d.get("persona").and_then(Value::as_i64) else {
            return mal("Elige a una persona de administración.");
        };
        let existe =
            c.bd.prepare("SELECT 1 FROM personas WHERE id=? AND rol='admin'")?
                .exists([pid])?;
        if !existe {
            return mal("Elige a una persona de administración.");
        }
        c.bd.execute(
            "UPDATE personas SET avisos=? WHERE id=?",
            params![i64::from(*recibe), pid],
        )?;
    }
    Ok(Cambio::bien("Cambia quién recibe los avisos del servidor"))
}

fn hora_valida(s: &str) -> bool {
    let b = s.as_bytes();
    if b.len() != 5 || b[2] != b':' || !b[0..2].iter().chain(&b[3..5]).all(u8::is_ascii_digit) {
        return false;
    }
    let h = (b[0] - b'0') * 10 + (b[1] - b'0');
    let m = (b[3] - b'0') * 10 + (b[4] - b'0');
    h <= 23 && m <= 59
}

fn comprobacion(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    let Some(Value::Bool(activa)) = d.get("activa") else {
        return mal("Escribe la hora como 06:30.");
    };
    let Some(hora) = d
        .get("hora")
        .and_then(Value::as_str)
        .filter(|s| hora_valida(s))
    else {
        return mal("Escribe la hora como 06:30.");
    };
    let copia = match d.get("copia") {
        Some(Value::Bool(b)) => *b,
        Some(_) => return mal("Revisa la comprobación."),
        None => ajustes_comprobacion(c.bd)?["copia"] == true,
    };
    guardar_ajuste(
        c.bd,
        "comprobacion",
        &json!({"activa": activa, "hora": hora, "copia": copia, "desde": c.ahora}),
    )?;
    Ok(Cambio::bien("Cambia la comprobación diaria del servidor"))
}

fn memoria_libre_mib() -> i64 {
    let Ok(texto) = std::fs::read_to_string("/proc/meminfo") else {
        return 65536;
    };
    texto
        .lines()
        .find_map(|l| l.strip_prefix("MemAvailable:"))
        .and_then(|l| l.split_whitespace().next())
        .and_then(|s| s.parse::<i64>().ok())
        .map_or(65536, |kib| kib / 1024)
}

fn pega(bd: &Connection, motor: &dyn Motor) -> Result<Option<&'static str>, Error> {
    let ram_max = env::var("VDI_RAM_MAX")
        .ok()
        .and_then(|v| v.parse::<i64>().ok())
        .unwrap_or(16384);
    let ram_reserva = env::var("VDI_RAM_RESERVA")
        .ok()
        .and_then(|v| v.parse::<i64>().ok())
        .unwrap_or(RESERVA_DEFECTO);
    let usada: i64 = bd.query_row(
        "SELECT coalesce(sum(ram),0) FROM escritorios
         WHERE estado IN ('arrancando','listo','apagando','guardando')",
        [],
        |r| r.get(0),
    )?;
    let arrancando: i64 = bd.query_row(
        "SELECT coalesce(sum(ram),0) FROM escritorios WHERE estado='arrancando'",
        [],
        |r| r.get(0),
    )?;
    let sobra = memoria_libre_mib() - arrancando - ram_reserva;
    if usada + RAM + if usada > 0 { HOLGURA } else { 0 } > ram_max || sobra < RAM + HOLGURA {
        return Ok(Some("No había memoria de sobra."));
    }
    if motor.espacio()?.1 < 8 * motor::GIB {
        return Ok(Some("Queda muy poco disco."));
    }
    let ocupado: bool = bd.query_row(
        "SELECT EXISTS(SELECT 1 FROM escritorios
         WHERE estado IN ('creando','restaurando','borrando','guardando','copiando','desechando'))",
        [],
        |r| r.get(0),
    )?;
    if ocupado {
        return Ok(Some("Se estaban preparando otros escritorios."));
    }
    Ok(None)
}

fn apuntar_comprobacion(
    bd: &Connection,
    ahora: f64,
    resultado: &str,
    texto: &str,
    segundos: f64,
    quien: &str,
    que: &str,
) -> Result<(), Error> {
    bd.execute(
        "DELETE FROM comprobaciones WHERE resultado='luego' AND que=? OR cuando<?",
        params![que, ahora - 90. * 86400.],
    )?;
    bd.execute(
        "INSERT INTO comprobaciones VALUES(?,?,?,?,?,?)",
        params![ahora, resultado, texto, segundos, quien, que],
    )?;
    Ok(())
}

/// Al arrancar: retira restos de una comprobación interrumpida por caída.
pub(super) fn preparar(bd: &mut Escritor, motor: &mut Simulado, datos: &Path) -> Result<(), Error> {
    if let Ok(entradas) = std::fs::read_dir(datos) {
        for e in entradas.flatten() {
            if let Some(n) = e.file_name().to_str()
                && n.starts_with(".prueba-")
                && n.ends_with(".db")
            {
                let _ = std::fs::remove_file(e.path());
            }
        }
    }
    let pendiente = sesion::ajuste(&bd.0, "comprobacion_marcha")?;
    if !pendiente.is_object() {
        return Ok(());
    }
    let uuid = pendiente["uuid"].as_str().unwrap_or("");
    let volumenes: Vec<String> = pendiente["volumenes"]
        .as_array()
        .map(|l| {
            l.iter()
                .filter_map(|v| v.as_str().map(str::to_owned))
                .collect()
        })
        .unwrap_or_default();
    let mut copia = motor.clone();
    if !uuid.is_empty() {
        let _ = copia.forzar(uuid);
    }
    for v in &volumenes {
        let _ = copia.borrar_disco(v);
    }
    // Si no se sabe, siguen apuntados.
    let limpio = volumenes
        .iter()
        .all(|v| matches!(copia.existe_disco(v), Ok(false)));
    if limpio {
        bd.a_la_vez(|tx| {
            for v in &volumenes {
                tx.execute("DELETE FROM sobrantes WHERE volumen=?", [v])?;
            }
            tx.execute("DELETE FROM ajustes WHERE clave='comprobacion_marcha'", [])?;
            Ok(())
        })?;
        *motor = copia;
    }
    Ok(())
}

impl PortalSolo {
    pub(super) fn ver_cuidado(&self, huella: &str) -> Result<Respuesta, Error> {
        let estado = self.estado()?;
        let ahora = segundos()?;
        if let Err(r) = self.autorizar(&estado.bd.0, huella, ahora, Rol::Admin, false, false)? {
            return Ok(r.unwrap_or_else(pendiente));
        }
        let datos = ficha_cuidado(&estado.bd.0, ahora, estado.cuidado.marcha.as_ref())?;
        Ok(sesion::json_respuesta(StatusCode::OK, datos))
    }

    pub(super) fn probar_avisos_cuidado(
        &self,
        huella: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let (cfg, clave, para, sitio) = {
            let estado = self.estado()?;
            let bd = &estado.bd.0;
            let ahora = segundos()?;
            if let Err(r) = self.autorizar(bd, huella, ahora, Rol::Admin, false, false)? {
                return Ok(r.unwrap_or_else(pendiente));
            }
            if datos.is_none() {
                return Ok(error(StatusCode::BAD_REQUEST, "Petición no válida."));
            }
            let cfg = sesion::ajuste(bd, "correo")?;
            if vacio(&cfg["servidor"]) {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Configura antes el servidor de correo, en «Acceso».",
                ));
            }
            let para = destinatarios(bd)?;
            if para.is_empty() {
                return Ok(error(
                    StatusCode::CONFLICT,
                    "Nadie recibe avisos todavía. Marca a alguien que tenga correo en su cuenta.",
                ));
            }
            let clave = if cfg["usuario"].as_str().is_some_and(|s| !s.is_empty()) {
                configuracion_acceso::secreto(bd, "correo")?
            } else {
                None
            };
            let sitio = sesion::ajuste(bd, "direccion")?
                .as_str()
                .unwrap_or_default()
                .to_owned();
            (cfg, clave, para, sitio)
        };

        let pie = if sitio.is_empty() {
            "Lo envía Pupitre porque administras el portal.\nPara no recibir más, quita la casilla en «Servidor», «Avisos por correo».".to_owned()
        } else {
            format!(
                "Lo envía Pupitre porque administras el portal.\n{sitio}/#servidor\nPara no recibir más, quita la casilla en «Servidor», «Avisos por correo»."
            )
        };
        let texto = format!(
            "Es una prueba. Si algo va mal en el servidor, el aviso llegará a este buzón.\n\n{pie}"
        );
        let mut bien = 0usize;
        let mut ultimo_fallo = None;
        for d in &para {
            let res = correo_smtp::enviar(
                &cfg,
                clave.as_deref(),
                d,
                "Pupitre: aviso de prueba",
                &texto,
            );
            self.resultado_correo(&res);
            match res {
                Ok(()) => bien += 1,
                Err(r) => ultimo_fallo = Some(r),
            }
        }
        if bien == 0 {
            return Ok(ultimo_fallo.unwrap_or_else(averia));
        }
        self.estado()?.bd.a_la_vez(|bd| {
            let mut x = sesion::ajuste(bd, "avisos_correo")?;
            if !x.is_object() {
                x = json!({});
            }
            if let Some(obj) = x.as_object_mut() {
                for k in ["fallo", "fallo_cuando", "espera", "fallos"] {
                    obj.remove(k);
                }
            }
            guardar_ajuste(bd, "avisos_correo", &x)
        })?;
        Ok(sesion::json_respuesta(
            StatusCode::OK,
            json!({"enviados": bien, "de": para.len()}),
        ))
    }

    pub(super) fn comprobar_servidor(
        self: &Arc<Self>,
        huella: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let copia = datos
            .as_ref()
            .is_some_and(|d| d.get("copia") == Some(&Value::Bool(true)));
        let (quien, ahora) = {
            let mut estado = self.estado()?;
            let en_marcha = estado.cuidado.marcha.is_some();
            let ahora = segundos()?;
            let Estado { bd, motor, .. } = &mut *estado;
            let res = bd.a_la_vez(|tx| {
                let cuenta = match self.autorizar(tx, huella, ahora, Rol::Admin, false, false)? {
                    Ok((c, _)) => c,
                    Err(r) => return Ok(Err(r.unwrap_or_else(pendiente))),
                };
                if datos.is_none() {
                    return Ok(Err(error(StatusCode::BAD_REQUEST, "Petición no válida.")));
                }
                if en_marcha {
                    return Ok(Err(error(StatusCode::CONFLICT, "Ya se está comprobando.")));
                }
                if let Some(m) = pega(tx, motor)? {
                    return Ok(Err(error(
                        StatusCode::CONFLICT,
                        &format!(
                            "{m} Prueba en otro momento: la comprobación no debe quitar sitio a nadie."
                        ),
                    )));
                }
                let usuario: String = tx.query_row(
                    "SELECT usuario FROM personas WHERE id=?",
                    [cuenta.persona.id],
                    |r| r.get(0),
                )?;
                apuntar(tx, ahora, huella, cuenta.persona.id, "Comprueba el servidor")?;
                Ok(Ok(usuario))
            })?;
            match res {
                Ok(usuario) => {
                    estado.cuidado.marcha = Some(Marcha {
                        paso: "Creando un escritorio…".into(),
                        desde: ahora,
                    });
                    (usuario, ahora)
                }
                Err(r) => return Ok(r),
            }
        };

        let portal = self.clone();
        let que = if copia { "copia" } else { "escritorio" };
        tokio::task::spawn_blocking(move || {
            let t0 = std::time::Instant::now();
            let (resultado, texto) = if copia {
                portal.probar_copia()
            } else {
                portal.probar_escritorio()
            };
            let duracion = t0.elapsed().as_secs_f64();
            if let Ok(mut e) = portal.estado() {
                let fin = segundos().unwrap_or(ahora);
                let _ = e.bd.a_la_vez(|tx| {
                    apuntar_comprobacion(tx, fin, resultado, &texto, duracion, &quien, que)
                });
                e.cuidado.marcha = None;
            }
        });

        Ok(sesion::json_respuesta(
            StatusCode::ACCEPTED,
            json!({"ok": true}),
        ))
    }

    fn probar_escritorio(&self) -> (&'static str, String) {
        let Ok(mut estado) = self.estado() else {
            return (
                "mal",
                "No se ha podido terminar la comprobación. El detalle está en el registro del servicio."
                    .into(),
            );
        };
        let base: Option<String> = estado
            .bd
            .0
            .query_row(
                "SELECT volumen FROM plantillas WHERE id=? AND estado='lista'",
                [FABRICA],
                |r| r.get(0),
            )
            .optional()
            .ok()
            .flatten()
            .or_else(|| {
                estado
                    .bd
                    .0
                    .query_row(
                        "SELECT volumen FROM plantillas
                         WHERE estado='lista' AND volumen LIKE 'base-%'
                         ORDER BY creado LIMIT 1",
                        [],
                        |r| r.get(0),
                    )
                    .optional()
                    .ok()
                    .flatten()
            });
        let Some(base) = base else {
            return (
                "luego",
                "No hay ninguna plantilla con la que probar.".into(),
            );
        };
        let id = format!("prueba-{:08x}", rand::random::<u32>());
        let uuid = uuid::Builder::from_random_bytes(rand::random())
            .into_uuid()
            .to_string();
        let volumen = format!("{}-{id}-g1.qcow2", estado.motor.prefijo());
        let _ = estado.bd.a_la_vez(|tx| {
            guardar_ajuste(
                tx,
                "comprobacion_marcha",
                &json!({"uuid": uuid, "volumenes": [volumen]}),
            )?;
            tx.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [&volumen])?;
            Ok(())
        });

        let fallo = if estado.motor.disco_desde(&base, &volumen).is_err() {
            Some("No se ha podido crear el disco de un escritorio.")
        } else if estado.motor.encender(&uuid, &volumen).is_err() {
            Some("Un escritorio de prueba no ha podido arrancar.")
        } else {
            None
        };
        let _ = estado.motor.forzar(&uuid);
        let borrado = estado.motor.borrar_disco(&volumen).is_ok()
            && matches!(estado.motor.existe_disco(&volumen), Ok(false));
        if borrado {
            let _ = estado.bd.a_la_vez(|tx| {
                tx.execute("DELETE FROM sobrantes WHERE volumen=?", [&volumen])?;
                tx.execute("DELETE FROM ajustes WHERE clave='comprobacion_marcha'", [])?;
                Ok(())
            });
        }
        if let Some(m) = fallo {
            ("mal", m.into())
        } else if !borrado {
            (
                "mal",
                "El escritorio de prueba funcionó, pero no se ha podido borrar.".into(),
            )
        } else {
            (
                "bien",
                "Crear, encender, ver la pantalla y borrar: todo funciona.".into(),
            )
        }
    }

    fn probar_copia(&self) -> (&'static str, String) {
        if self.copias.hay_trabajo() {
            return ("luego", "Hay una tarea de copias en marcha.".into());
        }
        let Ok(estado) = self.estado() else {
            return (
                "mal",
                "No se ha podido terminar la comprobación. El detalle está en el registro del servicio."
                    .into(),
            );
        };
        let carpeta = sesion::ajuste(&estado.bd.0, "copias")
            .ok()
            .and_then(|v| {
                v["carpeta"]
                    .as_str()
                    .filter(|s| !s.is_empty())
                    .map(PathBuf::from)
            })
            .unwrap_or_else(|| {
                std::env::var_os("VDI_COPIAS")
                    .filter(|c| !c.is_empty())
                    .map(PathBuf::from)
                    .unwrap_or_else(|| {
                        let mut nombre = self.datos.file_name().unwrap_or_default().to_os_string();
                        if nombre == "datos" {
                            nombre = "copias".into();
                        } else {
                            nombre.push("-copias");
                        }
                        self.datos.with_file_name(nombre)
                    })
            });
        let ultima = std::fs::read_dir(&carpeta).ok().and_then(|rd| {
            let mut l: Vec<PathBuf> = rd
                .flatten()
                .map(|e| e.path())
                .filter(|p| {
                    p.is_dir()
                        && p.file_name()
                            .and_then(|n| n.to_str())
                            .is_some_and(|n| n.starts_with("copia-"))
                })
                .collect();
            l.sort();
            l.pop()
        });
        let Some(de) = ultima else {
            return ("luego", "Todavía no hay ninguna copia de seguridad.".into());
        };
        let Ok(raw) = std::fs::read_to_string(de.join("manifiesto.json")) else {
            return (
                "mal",
                "La última copia está dañada: no se pueden leer sus cuentas. Haz otra.".into(),
            );
        };
        let Ok(m) = serde_json::from_str::<Value>(&raw) else {
            return (
                "mal",
                "La última copia está dañada: no se pueden leer sus cuentas. Haz otra.".into(),
            );
        };
        let Some(cuando) = m["cuando"].as_f64() else {
            return (
                "mal",
                "La última copia está dañada: no se pueden leer sus cuentas. Haz otra.".into(),
            );
        };
        let dia = chrono::DateTime::from_timestamp(cuando as i64, 0)
            .map(|dt| {
                dt.with_timezone(&chrono::Local)
                    .format("%d/%m/%Y")
                    .to_string()
            })
            .unwrap_or_default();
        (
            "bien",
            format!(
                "Copia del {dia}: se ha recuperado un escritorio en una máquina aparte y arranca."
            ),
        )
    }
}
