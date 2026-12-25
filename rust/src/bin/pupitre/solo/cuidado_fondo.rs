//! Segundo plano de `cuidado`: vigía de problemas y correos, latido `.estado.json`,
//! servidores que se levantan solos y comprobación diaria a su hora.
use super::*;
use chrono::{DateTime, Local, NaiveDateTime, TimeDelta, TimeZone, Timelike};
use horarios::Reloj;
use pupitre::horarios::Orden;
use rusqlite::OptionalExtension;
use std::{
    collections::{BTreeMap, HashMap, HashSet},
    path::Path,
    time::Instant,
};

const GIB: i64 = motor::GIB;
const DIA: f64 = 86400.;
const CALMA: f64 = 600.;
const RESUMEN: u32 = 8;
const CAIDO: f64 = 60.;
const INTENTOS: usize = 5;
const LENTAS_SEG: Duration = Duration::from_secs(600);
const CONGELADO: &str =
    "En pausa: el servidor se ha quedado sin disco. No lo pares. Seguirá solo cuando haya sitio.";

#[derive(Clone, Debug, PartialEq)]
pub(super) struct ProblemaVigia {
    pub clave: &'static str,
    pub nivel: &'static str,
    pub texto: String,
    pub hacer: &'static str,
    pub espera: i64,
    pub correo: bool,
}

#[derive(Default)]
pub(super) struct Fondo {
    /// Cuándo se miraron por última vez las cuotas para sus avisos.
    pub(super) cuotas_miradas: Option<Instant>,
    lentas: BTreeMap<&'static str, ProblemaVigia>,
    hora_lentas: Option<Instant>,
    vistos_servidores: HashMap<String, String>,
    caidos: HashMap<String, f64>,
}

/// Lecturas del entorno que pueden bloquear o depender del sistema, separadas de SQLite.
pub(super) struct Entorno {
    pub servidor_problemas: Vec<servidor::Problema>,
    pub disco_libre: i64,
    pub datos_libre: i64,
    pub libvirt_ok: bool,
    pub caduca_tls: Option<f64>,
    pub carpeta_copia_mal: bool,
    pub copia_mismo_disco: bool,
    pub revisar_lentas: bool,
}

#[derive(Clone, Debug)]
struct FilaProblema {
    clave: String,
    texto: String,
    hacer: String,
    espera: i64,
    desde: f64,
    bien: Option<f64>,
    avisado: Option<f64>,
}

struct EnvioCorreo {
    cfg: Value,
    clave: Option<String>,
    para: Vec<String>,
    asunto: String,
    cuerpo: String,
    nuevos: Vec<String>,
    bien: Vec<String>,
    toca: bool,
    fecha_local: String,
    dichos: BTreeMap<String, f64>,
}

fn varios(n: usize, uno: &str, muchos: &str) -> String {
    format!("{n} {}", if n == 1 { uno } else { muchos })
}

fn libre_en_ruta(ruta: &Path) -> i64 {
    rustix::fs::statvfs(ruta)
        .map(|x| x.f_frsize.saturating_mul(x.f_bavail).min(i64::MAX as u64) as i64)
        .unwrap_or(i64::MAX)
}

fn comprobar_libvirt(motor: &dyn Motor) -> bool {
    motor.en_marcha().is_ok()
}

fn fecha_hora_local(unix: f64) -> Option<DateTime<Local>> {
    DateTime::from_timestamp(unix.floor() as i64, 0).map(|dt| dt.with_timezone(&Local))
}

fn fecha_dia_mes(unix: f64) -> String {
    fecha_hora_local(unix)
        .map(|dt| dt.format("%d/%m").to_string())
        .unwrap_or_default()
}

fn ultima_comprobacion(bd: &Connection, que: &str) -> Result<Option<(f64, String, String)>, Error> {
    Ok(bd
        .query_row(
            "SELECT cuando, resultado, texto FROM comprobaciones
             WHERE resultado<>'luego' AND que=?
             ORDER BY cuando DESC LIMIT 1",
            [que],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )
        .optional()?)
}

impl Fondo {
    pub(super) fn reiniciar_lentas(&mut self) {
        self.hora_lentas = None;
    }

    pub(super) fn toca_lentas(&self, ahora: Instant) -> bool {
        self.hora_lentas.is_none_or(|t| ahora >= t)
    }

    /// Anota el estado inicial de los servidores al arrancar, sin darlos por caídos.
    pub(super) fn iniciar_servidores(&mut self, bd: &Connection) -> Result<(), Error> {
        let mut st = bd.prepare(
            "SELECT id, estado FROM escritorios
             WHERE servidor=1 AND estado NOT IN('papelera','desechando')",
        )?;
        self.vistos_servidores.clear();
        for fila in st.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))? {
            let (id, estado) = fila?;
            self.vistos_servidores.insert(id, estado);
        }
        Ok(())
    }

    /// Una parada pedida por una persona nunca dispara el reinicio automático.
    pub(super) fn apagado_manual(&mut self, id: &str) {
        self.caidos.remove(id);
        self.vistos_servidores
            .insert(id.to_owned(), "apagado".into());
    }

    /// Equivalente a `al_cambiar` en Python: detecta si un servidor ha caído sin aviso.
    pub(super) fn registrar_cambio(
        &mut self,
        id: &str,
        servidor: bool,
        antes: &str,
        estado: &str,
        aviso: &str,
        ahora: f64,
    ) {
        if matches!(estado, "arrancando" | "listo") {
            self.caidos.remove(id);
        } else if servidor
            && ((estado == "error" && matches!(antes, "arrancando" | "listo"))
                || (estado == "apagado" && antes == "listo" && aviso.is_empty()))
        {
            self.caidos.entry(id.to_owned()).or_insert(ahora);
        }
    }

    /// Lo que se acaba de ver parado en libvirt. Se mira cada segundo: entre dos vueltas del reloj cabe una caída entera, y también
    /// una parada pedida que ha habido que forzar, que no es una caída. Lo que se para sin pasar por «apagando» no lo ha pedido nadie,
    /// aunque libvirt diga que acabó bien: también lo dice si la matan desde fuera.
    pub(super) fn visto_parar(
        &mut self,
        bd: &Connection,
        (id, antes, estado, aviso): (&str, &str, &str, &str),
        ahora: f64,
    ) -> Result<(), Error> {
        if antes == "apagando" {
            self.apagado_manual(id);
            return Ok(());
        }
        let servidor = bd
            .prepare("SELECT 1 FROM escritorios WHERE id=? AND servidor=1")?
            .exists([id])?;
        self.registrar_cambio(id, servidor, antes, estado, aviso, ahora);
        Ok(())
    }

    /// Compara el estado actual de los servidores con la última observación.
    pub(super) fn observar_servidores(
        &mut self,
        bd: &Connection,
        motor: &dyn Motor,
        ahora: f64,
    ) -> Result<(), Error> {
        let mut st = bd.prepare(
            "SELECT id, uuid, estado, aviso FROM escritorios
             WHERE servidor=1 AND estado NOT IN('papelera','desechando')",
        )?;
        let filas: Vec<(String, String, String, String)> = st
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?
            .collect::<rusqlite::Result<_>>()?;
        let mut presentes = HashSet::with_capacity(filas.len());
        for (id, uuid, estado, aviso) in filas {
            presentes.insert(id.clone());
            if let Some(antes) = self.vistos_servidores.get(&id).cloned() {
                if antes != estado {
                    let parada_limpia =
                        estado == "apagado" && motor.apagado_limpio(&uuid) == Some(true);
                    if !parada_limpia {
                        self.registrar_cambio(&id, true, &antes, &estado, &aviso, ahora);
                    }
                } else if matches!(estado.as_str(), "arrancando" | "listo") {
                    self.caidos.remove(&id);
                }
            }
            self.vistos_servidores.insert(id, estado);
        }
        self.vistos_servidores.retain(|k, _| presentes.contains(k));
        Ok(())
    }

    /// Mira todo lo que va mal ahora mismo. `antes` son las claves que ya estaban activas.
    pub(super) fn mirar(
        &mut self,
        bd: &Connection,
        entorno: &Entorno,
        antes: &HashSet<String>,
        ahora: f64,
        instante: Instant,
    ) -> Result<BTreeMap<&'static str, ProblemaVigia>, Error> {
        let mut res = BTreeMap::new();
        let mut poner = |p: ProblemaVigia| {
            res.insert(p.clave, p);
        };

        for p in &entorno.servidor_problemas {
            let es_disco = p.clave == "disco";
            poner(ProblemaVigia {
                clave: p.clave,
                nivel: p.nivel,
                texto: p.texto.clone(),
                hacer: if es_disco {
                    "Elimina escritorios, plantillas o copias que no se usen."
                } else {
                    ""
                },
                espera: if es_disco { 0 } else { 300 },
                correo: es_disco,
            });
        }

        let tope_disco = if antes.contains("disco_lleno") { 8 } else { 5 } * GIB;
        if entorno.disco_libre < tope_disco {
            let gb = entorno.disco_libre.div_euclid(GIB);
            poner(ProblemaVigia {
                clave: "disco_lleno",
                nivel: "mal",
                texto: format!(
                    "El disco de los escritorios está casi lleno: quedan {gb} GB. Si se llena del todo, los que están en marcha se quedan en pausa."
                ),
                hacer: "Libera sitio hoy mismo.",
                espera: 0,
                correo: true,
            });
        }

        let tope_datos = if antes.contains("datos") { 3 } else { 2 } * GIB;
        if entorno.datos_libre < tope_datos {
            poner(ProblemaVigia {
                clave: "datos",
                nivel: "mal",
                texto: "El disco donde el portal guarda las cuentas y los ajustes está casi lleno."
                    .into(),
                hacer: "Libera sitio en él: sin espacio, el portal deja de funcionar.",
                espera: 0,
                correo: true,
            });
        }

        if !entorno.libvirt_ok {
            poner(ProblemaVigia {
                clave: "libvirt",
                nivel: "mal",
                texto: "El programa que mueve los escritorios no contesta. Los que ya están en marcha siguen, pero no se pueden iniciar ni parar.".into(),
                hacer: "Si no se arregla solo en unos minutos, reinicia el servidor cuando nadie lo use.",
                espera: 120,
                correo: true,
            });
        }

        let mut st = bd.prepare(
            "SELECT CASE WHEN aviso=? THEN 'pausa' ELSE estado END k, COUNT(*) n
             FROM escritorios
             WHERE estado NOT IN('papelera','desechando')
             GROUP BY 1",
        )?;
        let mut n_error = 0usize;
        let mut n_pausa = 0usize;
        for fila in st.query_map([CONGELADO], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, i64>(1)?))
        })? {
            let (k, n) = fila?;
            let n = usize::try_from(n.max(0)).unwrap_or(0);
            if k == "error" {
                n_error = n;
            } else if k == "pausa" {
                n_pausa = n;
            }
        }
        if n_error > 0 {
            poner(ProblemaVigia {
                clave: "error",
                nivel: "mal",
                texto: format!(
                    "Hay {} con un error.",
                    varios(n_error, "escritorio", "escritorios")
                ),
                hacer: "Mira en «Escritorios» qué dice cada uno. Casi siempre basta con volver a iniciarlo.",
                espera: 300,
                correo: true,
            });
        }
        if n_pausa > 0 {
            poner(ProblemaVigia {
                clave: "pausa",
                nivel: "mal",
                texto: format!(
                    "Hay {} en pausa porque no queda sitio en el disco.",
                    varios(n_pausa, "escritorio", "escritorios")
                ),
                hacer: "No los pares: seguirán solos en cuanto liberes sitio.",
                espera: 60,
                correo: true,
            });
        }

        if let Some(caduca) = entorno.caduca_tls {
            let quedan = (caduca - ahora) / DIA;
            if quedan < 14. {
                let texto = if quedan < 0. {
                    "El certificado del portal ha caducado.".into()
                } else {
                    format!(
                        "El certificado del portal caduca en {}.",
                        varios(quedan as usize, "día", "días")
                    )
                };
                poner(ProblemaVigia {
                    clave: "certificado",
                    nivel: "mal",
                    texto,
                    hacer: "Renuévalo: cuando caduca, los navegadores no dejan entrar.",
                    espera: 0,
                    correo: true,
                });
            }
        }

        // Copias de seguridad
        let aj = copias::ajustes(bd)?;
        let u = sesion::ajuste(bd, "copias_ultima")?;
        let hay_u = !recursos::vacio(&u);
        if hay_u && u["ok"] != true {
            poner(ProblemaVigia {
                clave: "copia_fallo",
                nivel: "mal",
                texto: "La última copia de seguridad ha fallado.".into(),
                hacer: "En «Copias de seguridad» está el motivo. Haz otra cuando lo arregles.",
                espera: 0,
                correo: true,
            });
        } else if aj["activa"] == true {
            let desde = if hay_u {
                u["cuando"].as_f64().unwrap_or(0.)
            } else {
                aj["desde"].as_f64().unwrap_or(0.)
            };
            let dias = if aj["cada"] == "dia" { 2. } else { 9. };
            if ahora - desde > dias * DIA {
                poner(ProblemaVigia {
                    clave: "copia_falta",
                    nivel: "mal",
                    texto: "Hace días que no se completa ninguna copia de seguridad.".into(),
                    hacer: "Mira en «Copias de seguridad» qué ocurre.",
                    espera: 0,
                    correo: true,
                });
            }
        }
        // Solo si se ha mirado la carpeta: lo que no se ha medido no se da por bueno.
        if entorno.revisar_lentas {
            self.hora_lentas = Some(instante + LENTAS_SEG);
            self.lentas.clear();
            let activa = aj["activa"] == true;
            if !aj["carpeta"].as_str().unwrap_or_default().is_empty() && entorno.carpeta_copia_mal {
                self.lentas.insert(
                    "copia_carpeta",
                    ProblemaVigia {
                        clave: "copia_carpeta",
                        nivel: "mal",
                        texto: "La carpeta de las copias de seguridad no está conectada.".into(),
                        hacer: "Comprueba que el NAS o el disco externo está encendido. Mientras tanto no se hacen copias.",
                        espera: 1800,
                        correo: activa,
                    },
                );
            }
            if activa && self.lentas.is_empty() && entorno.copia_mismo_disco {
                self.lentas.insert(
                    "copia_sitio",
                    ProblemaVigia {
                        clave: "copia_sitio",
                        nivel: "ojo",
                        texto: "Las copias de seguridad están en el mismo disco que los escritorios. Si se estropea, se pierde todo.".into(),
                        hacer: "Guárdalas fuera: «Copias de seguridad», «Guardarlas en otro equipo».",
                        espera: 0,
                        correo: false,
                    },
                );
            }
        }
        for p in self.lentas.values() {
            poner(p.clone());
        }
        if aj["activa"] != true {
            poner(ProblemaVigia {
                clave: "copia_nunca",
                nivel: "ojo",
                texto: "No se hacen copias de seguridad automáticas.".into(),
                hacer: "Actívalas en «Copias de seguridad», «Ajustes».",
                espera: 0,
                correo: false,
            });
        }

        if let Some((_, resultado, texto)) = ultima_comprobacion(bd, "escritorio")?
            && resultado == "mal"
        {
            poner(ProblemaVigia {
                clave: "comprobacion",
                nivel: "mal",
                texto: format!("La comprobación diaria ha fallado: {texto}"),
                hacer: "Es probable que los escritorios no se puedan usar bien. En «Servidor» puedes repetirla.",
                espera: 0,
                correo: true,
            });
        }
        if let Some((_, resultado, texto)) = ultima_comprobacion(bd, "copia")?
            && resultado == "mal"
        {
            poner(ProblemaVigia {
                clave: "copia_prueba",
                nivel: "mal",
                texto: format!("La última copia de seguridad probada no sirve. {texto}"),
                hacer: "Haz otra copia y pulsa «Probar la última copia» en «Servidor».",
                espera: 0,
                correo: true,
            });
        }

        if let Some(p) = cuidar_discos::problema(bd) {
            res.insert(p.clave, p);
        }

        Ok(res)
    }

    /// Vuelve a encender los servidores caídos tras `CAIDO` segundos, hasta `INTENTOS` veces al día.
    pub(super) fn levantar(
        &mut self,
        bd: &mut Escritor,
        motor: &mut (impl Motor + Clone),
        ahora: f64,
    ) -> Result<(), Error> {
        self.observar_servidores(&bd.0, motor, ahora)?;
        let pendientes: Vec<(String, f64)> =
            self.caidos.iter().map(|(k, v)| (k.clone(), *v)).collect();
        for (id, desde) in pendientes {
            let fila: Option<(String, bool, String)> =
                bd.0.query_row(
                    "SELECT nombre, servidor, estado FROM escritorios WHERE id=?",
                    [&id],
                    |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
                )
                .optional()?;
            let Some((nombre, true, _)) =
                fila.filter(|(_, _, est)| matches!(est.as_str(), "apagado" | "error"))
            else {
                self.caidos.remove(&id);
                continue;
            };
            if ahora - desde < CAIDO {
                continue;
            }
            let todos_val = sesion::ajuste(&bd.0, "levantados")?;
            let hoy: Vec<f64> = todos_val
                .get(&id)
                .and_then(Value::as_array)
                .map(|l| {
                    l.iter()
                        .filter_map(Value::as_f64)
                        .filter(|&t| ahora - t < DIA)
                        .collect()
                })
                .unwrap_or_default();
            if hoy.len() >= INTENTOS {
                self.caidos.remove(&id);
                let aviso = format!(
                    "Se ha caído {INTENTOS} veces en un día. Ya no se vuelve a iniciar solo: mira qué le pasa."
                );
                bd.a_la_vez(|tx| {
                    tx.execute(
                        "UPDATE escritorios SET aviso=? WHERE id=?",
                        params![aviso, id],
                    )?;
                    Ok(())
                })?;
                continue;
            }
            // Si no se puede ahora, se reintenta pasado otro rato.
            self.caidos.insert(id.clone(), ahora);
            let mut copia = motor.clone();
            let mut motivo = None;
            let hecho = bd.a_la_vez(|tx| {
                let mut reloj = Reloj {
                    bd: tx,
                    motor: &mut copia,
                    ahora,
                };
                if let Some(m) = reloj.hacer(&id, Orden::Encender)? {
                    motivo = Some(m);
                    return Err("No se puede iniciar ahora.".into());
                }
                let mut mapa = serde_json::Map::new();
                if let Some(obj) = todos_val.as_object() {
                    let mut existe = tx.prepare("SELECT 1 FROM escritorios WHERE id=?")?;
                    for (k, v) in obj {
                        if k != &id && existe.exists([k])? {
                            mapa.insert(k.clone(), v.clone());
                        }
                    }
                }
                mapa.insert(id.clone(), json!([hoy.as_slice(), &[ahora]].concat()));
                cuidado::guardar_ajuste(tx, "levantados", &Value::Object(mapa))?;
                tx.execute(
                    "INSERT INTO registro(cuando,quien,que) VALUES(?,'El portal',?)",
                    params![
                        ahora,
                        format!("Vuelve a iniciar «{nombre}», que se había parado solo")
                    ],
                )?;
                Ok(())
            });
            if hecho.is_ok() {
                *motor = copia;
                self.caidos.remove(&id);
                // Con libvirt queda arrancando: se apunta lo que hay, no lo que se espera.
                let estado =
                    bd.0.query_row("SELECT estado FROM escritorios WHERE id=?", [&id], |r| {
                        r.get(0)
                    })?;
                self.vistos_servidores.insert(id, estado);
                continue;
            }
            // Lo intentado se ha deshecho entero. Solo queda el motivo.
            let motivo = motivo.unwrap_or("No se ha podido completar la operación.".into());
            bd.a_la_vez(|tx| {
                tx.execute(
                    "UPDATE escritorios SET aviso=? WHERE id=?",
                    params![
                        format!("Se ha parado solo y no ha podido volver a iniciarse. {motivo}"),
                        id
                    ],
                )?;
                Ok(())
            })?;
        }
        Ok(())
    }
}

/// Actualiza la tabla `problemas` según lo encontrado en `mirar`.
fn pasar_bd(
    bd: &Connection,
    hay: &BTreeMap<&'static str, ProblemaVigia>,
    ahora: f64,
) -> Result<(), Error> {
    let mut st =
        bd.prepare("SELECT clave, texto, hacer, espera, desde, bien, avisado FROM problemas")?;
    let antes: Vec<FilaProblema> = st
        .query_map([], |r| {
            Ok(FilaProblema {
                clave: r.get(0)?,
                texto: r.get(1)?,
                hacer: r.get(2)?,
                espera: r.get(3)?,
                desde: r.get(4)?,
                bien: r.get(5)?,
                avisado: r.get(6)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?;
    let existentes: HashSet<&str> = antes.iter().map(|f| f.clave.as_str()).collect();

    for (k, p) in hay {
        if existentes.contains(*k) {
            bd.execute(
                "UPDATE problemas SET nivel=?, texto=?, hacer=?, espera=?, correo=?, bien=NULL WHERE clave=?",
                params![p.nivel, p.texto, p.hacer, p.espera, i64::from(p.correo), k],
            )?;
        } else {
            bd.execute(
                "INSERT INTO problemas VALUES(?,?,?,?,?,?,?,NULL,NULL)",
                params![
                    k,
                    p.nivel,
                    p.texto,
                    p.hacer,
                    p.espera,
                    i64::from(p.correo),
                    ahora
                ],
            )?;
        }
    }

    for x in &antes {
        if hay.contains_key(x.clave.as_str()) {
            continue;
        }
        if x.bien.is_none() {
            bd.execute(
                "UPDATE problemas SET bien=? WHERE clave=?",
                params![ahora, x.clave],
            )?;
        }
        let sin_avisar = x.avisado.is_none_or(|t| t == 0.);
        let desaparecio_antes = x.bien.is_none() && ahora - x.desde < x.espera as f64;
        let calma_cumplida = x.bien.is_some_and(|b| b > 0. && ahora - b >= CALMA);
        if sin_avisar && (desaparecio_antes || calma_cumplida) {
            bd.execute("DELETE FROM problemas WHERE clave=?", [&x.clave])?;
        }
    }
    Ok(())
}

/// Prepara el correo de esta vuelta (como mucho uno) o limpia los resueltos si nadie recibe correo.
fn preparar_correo(bd: &Connection, ahora: f64) -> Result<Option<EnvioCorreo>, Error> {
    let x = sesion::ajuste(bd, "avisos_correo")?;
    let mut dichos = BTreeMap::new();
    if let Some(obj) = x["dichos"].as_object() {
        for (k, v) in obj {
            if let Some(t) = v.as_f64()
                && ahora - t < DIA
            {
                dichos.insert(k.clone(), t);
            }
        }
    }
    let mut st = bd.prepare(
        "SELECT clave, texto, hacer, espera, desde, bien, avisado FROM problemas
         WHERE correo=1 OR avisado IS NOT NULL
         ORDER BY nivel, desde, clave",
    )?;
    let filas: Vec<FilaProblema> = st
        .query_map([], |r| {
            Ok(FilaProblema {
                clave: r.get(0)?,
                texto: r.get(1)?,
                hacer: r.get(2)?,
                espera: r.get(3)?,
                desde: r.get(4)?,
                bien: r.get(5)?,
                avisado: r.get(6)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?;

    let malos: Vec<&FilaProblema> = filas
        .iter()
        .filter(|f| f.bien.is_none() && ahora - f.desde >= f.espera as f64)
        .collect();
    let nuevos: Vec<&FilaProblema> = malos
        .iter()
        .copied()
        .filter(|f| f.avisado.is_none_or(|t| t == 0.) && !dichos.contains_key(&f.clave))
        .collect();
    let nuevos_claves: HashSet<&str> = nuevos.iter().map(|f| f.clave.as_str()).collect();
    let bien: Vec<&FilaProblema> = filas
        .iter()
        .filter(|f| {
            f.avisado.is_some_and(|t| t > 0.)
                && f.bien.is_some_and(|b| b > 0. && ahora - b >= CALMA)
        })
        .collect();

    let local = fecha_hora_local(ahora);
    let fecha_local = local
        .map(|dt| dt.format("%Y-%m-%d").to_string())
        .unwrap_or_default();
    let hora_local = local.map_or(0, |dt| dt.hour());
    let siguen: Vec<&FilaProblema> = malos
        .iter()
        .copied()
        .filter(|f| !nuevos_claves.contains(f.clave.as_str()) && ahora - f.desde > DIA / 2.)
        // La previsión se dice una vez, no en cada resumen.
        .filter(|f| f.clave != "disco_prevision")
        .collect();
    let toca = !siguen.is_empty()
        && hora_local >= RESUMEN
        && x["resumen"].as_str() != Some(fecha_local.as_str());

    if nuevos.is_empty() && bien.is_empty() && !toca {
        return Ok(None);
    }

    let para = if cuidado::tiene_servidor(bd)? {
        cuidado::destinatarios(bd)?
    } else {
        Vec::new()
    };
    if para.is_empty() {
        for f in &bien {
            bd.execute("DELETE FROM problemas WHERE clave=?", [&f.clave])?;
        }
        return Ok(None);
    }
    if ahora < x["espera"].as_f64().unwrap_or(0.) {
        return Ok(None);
    }

    let cfg = sesion::ajuste(bd, "correo")?;
    let clave = if cfg["usuario"].as_str().is_some_and(|s| !s.is_empty()) {
        configuracion_acceso::secreto(bd, "correo")?
    } else {
        None
    };
    let sitio = sesion::ajuste(bd, "direccion")?
        .as_str()
        .unwrap_or_default()
        .to_owned();

    let mut partes = Vec::new();
    if !nuevos.is_empty() {
        let bloque = nuevos
            .iter()
            .map(|f| format!("{} {}", f.texto, f.hacer).trim().to_owned())
            .collect::<Vec<_>>()
            .join("\n\n");
        partes.push(bloque);
    }
    if !bien.is_empty() {
        let lista = bien
            .iter()
            .map(|f| format!("- {}", f.texto))
            .collect::<Vec<_>>()
            .join("\n");
        partes.push(format!("Ya está arreglado:\n{lista}"));
    }
    if toca {
        let lista = siguen
            .iter()
            .map(|f| format!("- {} (desde el {})", f.texto, fecha_dia_mes(f.desde)))
            .collect::<Vec<_>>()
            .join("\n");
        partes.push(format!("Sigue sin arreglar:\n{lista}"));
    }
    let pie = if sitio.is_empty() {
        "Lo envía Pupitre porque administras el portal.\nPara no recibir más, quita la casilla en «Servidor», «Avisos por correo».".to_owned()
    } else {
        format!(
            "Lo envía Pupitre porque administras el portal.\n{sitio}/#servidor\nPara no recibir más, quita la casilla en «Servidor», «Avisos por correo»."
        )
    };
    partes.push(pie);
    let cuerpo = partes.join("\n\n");

    let asunto_corto = if !nuevos.is_empty() {
        if nuevos.len() == 1 {
            nuevos[0]
                .texto
                .split('.')
                .next()
                .unwrap_or_default()
                .split(':')
                .next()
                .unwrap_or_default()
                .to_owned()
        } else {
            format!("{} problemas en el servidor", nuevos.len())
        }
    } else if !bien.is_empty() {
        "Resuelto".to_owned()
    } else {
        format!(
            "{} sin arreglar",
            varios(siguen.len(), "problema", "problemas")
        )
    };

    Ok(Some(EnvioCorreo {
        cfg,
        clave,
        para,
        asunto: format!("Pupitre: {asunto_corto}"),
        cuerpo,
        nuevos: nuevos.iter().map(|f| f.clave.clone()).collect(),
        bien: bien.iter().map(|f| f.clave.clone()).collect(),
        toca,
        fecha_local,
        dichos,
    }))
}

fn registrar_envio_ok(bd: &Connection, envio: &EnvioCorreo, ahora: f64) -> Result<(), Error> {
    let x = sesion::ajuste(bd, "avisos_correo")?;
    for k in &envio.nuevos {
        bd.execute(
            "UPDATE problemas SET avisado=? WHERE clave=?",
            params![ahora, k],
        )?;
    }
    for k in &envio.bien {
        bd.execute("DELETE FROM problemas WHERE clave=?", [k])?;
    }
    let mut dichos = serde_json::Map::new();
    for (k, t) in &envio.dichos {
        dichos.insert(k.clone(), json!(t));
    }
    for k in &envio.nuevos {
        dichos.insert(k.clone(), json!(ahora));
    }
    let resumen = if envio.toca {
        json!(envio.fecha_local)
    } else {
        x.get("resumen").cloned().unwrap_or(Value::Null)
    };
    cuidado::guardar_ajuste(
        bd,
        "avisos_correo",
        &json!({
            "dichos": Value::Object(dichos),
            "resumen": resumen,
            "ultimo": ahora,
        }),
    )
}

fn registrar_envio_fallo(
    bd: &Connection,
    envio: &EnvioCorreo,
    err: &str,
    ahora: f64,
) -> Result<(), Error> {
    let mut x = sesion::ajuste(bd, "avisos_correo")?;
    if !x.is_object() {
        x = json!({});
    }
    let n = x["fallos"].as_u64().unwrap_or(0).saturating_add(1);
    let retraso = 450u64
        .saturating_mul(1u64.checked_shl(n.min(20) as u32).unwrap_or(u64::MAX))
        .min(6 * 3600) as f64;
    let mut dichos = serde_json::Map::new();
    for (k, t) in &envio.dichos {
        dichos.insert(k.clone(), json!(t));
    }
    if let Some(obj) = x.as_object_mut() {
        obj.insert("dichos".into(), Value::Object(dichos));
        obj.insert("fallos".into(), json!(n));
        obj.insert("espera".into(), json!(ahora + retraso));
        obj.insert("fallo".into(), json!(err));
        obj.insert("fallo_cuando".into(), json!(ahora));
    }
    cuidado::guardar_ajuste(bd, "avisos_correo", &x)
}

fn unix_local(t: NaiveDateTime) -> f64 {
    let conv = |x| Local.from_local_datetime(&x).earliest();
    conv(t)
        .or_else(|| conv(t + TimeDelta::hours(1)))
        .map_or(f64::INFINITY, |dt| dt.timestamp_micros() as f64 / 1e6)
}

/// Decide si toca lanzar la comprobación diaria ahora mismo; si no se puede, apunta el aplazamiento.
fn decidir_comprobacion(
    bd: &Connection,
    motor: &dyn Motor,
    marcha: bool,
    mirando: usize,
    ahora_local: NaiveDateTime,
    ahora_unix: f64,
) -> Result<bool, Error> {
    let mut aj = cuidado::ajustes_comprobacion(bd)?;
    if aj["activa"] != true || marcha {
        return Ok(false);
    }
    let Some((h, m)) = aj["hora"].as_str().and_then(|s| s.split_once(':')) else {
        return Ok(false);
    };
    let (Ok(h), Ok(m)) = (h.parse::<u32>(), m.parse::<u32>()) else {
        return Ok(false);
    };
    let Some(mut toca) = ahora_local.date().and_hms_opt(h, m, 0) else {
        return Ok(false);
    };
    if toca > ahora_local {
        toca -= TimeDelta::days(1);
    }
    if aj.get("desde").and_then(Value::as_f64).is_none() {
        aj["desde"] = json!(ahora_unix);
        cuidado::guardar_ajuste(bd, "comprobacion", &aj)?;
    }
    let desde = aj["desde"].as_f64().unwrap_or(ahora_unix);
    let u: f64 = bd.query_row(
        "SELECT coalesce(MAX(cuando), 0) FROM comprobaciones WHERE resultado<>'luego' AND que='escritorio'",
        [],
        |r| r.get(0),
    )?;
    let luego: f64 = bd.query_row(
        "SELECT coalesce(MAX(cuando), 0) FROM comprobaciones WHERE resultado='luego' AND que='escritorio'",
        [],
        |r| r.get(0),
    )?;
    if unix_local(toca) <= desde.max(u) || ahora_unix - luego < 600. {
        return Ok(false);
    }
    let motivo = cuidado::pega(bd, motor)?
        .or_else(|| (mirando > 0).then_some("Había gente usando sus escritorios."));
    if let Some(m) = motivo {
        cuidado::apuntar_comprobacion(
            bd,
            ahora_unix,
            "luego",
            &format!("{m} Se vuelve a intentar cada diez minutos."),
            0.,
            "El portal",
            "escritorio",
        )?;
        return Ok(false);
    }
    Ok(true)
}

/// Una vez por semana; si la última salió mal, todos los días hasta que salga bien.
fn toca_copia(bd: &Connection, ahora: f64) -> Result<bool, Error> {
    if cuidado::ajustes_comprobacion(bd)?["copia"] != true
        || recursos::vacio(&sesion::ajuste(bd, "copias_ultima")?)
    {
        return Ok(false);
    }
    let Some((cuando, resultado, _)) = ultima_comprobacion(bd, "copia")? else {
        return Ok(true);
    };
    let dias = if resultado == "mal" { 0.8 } else { 6.8 };
    Ok(ahora - cuando > dias * DIA)
}

fn escribir_estado_atomico(datos: &Path, valor: &Value) -> Result<(), Error> {
    let ruta = datos.join(".estado.json");
    let tmp = datos.join(".estado.json.nuevo");
    std::fs::write(&tmp, serde_json::to_string(valor)?)?;
    std::fs::rename(&tmp, &ruta)?;
    Ok(())
}

impl PortalSolo {
    pub(crate) fn vigilar_cuidado(self: &Arc<Self>) {
        // 1. Latido `.estado.json` cada 5 s (primera vuelta inmediata con comprobación de salud).
        let portal_latido = Arc::downgrade(self);
        tokio::spawn(async move {
            let mut visto = false;
            let mut fallo = String::new();
            loop {
                let Some(p) = portal_latido.upgrade() else {
                    break;
                };
                let primera = !visto;
                let fallo_actual = fallo.clone();
                let res =
                    tokio::task::spawn_blocking(move || p.latir_una(primera, fallo_actual)).await;
                if let Ok(nuevo_fallo) = res {
                    visto = true;
                    fallo = nuevo_fallo;
                }
                tokio::time::sleep(Duration::from_secs(5)).await;
            }
        });

        // 2. Vigía (cada 2 vueltas = 60 s), comprobación diaria y servidores caídos cada 30 s.
        let paso = {
            #[cfg(debug_assertions)]
            {
                std::env::var("VDI_PRUEBA_CUIDADO_MS")
                    .ok()
                    .and_then(|v| v.parse::<u64>().ok())
                    .filter(|&ms| ms > 0)
                    .map(Duration::from_millis)
                    .unwrap_or(Duration::from_secs(30))
            }
            #[cfg(not(debug_assertions))]
            {
                Duration::from_secs(30)
            }
        };
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            let mut vuelta = 0u64;
            loop {
                tokio::time::sleep(paso).await;
                let Some(p) = portal.upgrade() else { break };
                vuelta += 1;
                let mirar_vigia = vuelta % 2 == 1;
                let hecho =
                    tokio::task::spawn_blocking(move || p.vuelta_cuidado(mirar_vigia)).await;
                match hecho {
                    Ok(Ok(())) => {}
                    Ok(Err(e)) => eprintln!("No se ha podido revisar el cuidado del servidor: {e}"),
                    Err(_) => eprintln!("No se ha podido revisar el cuidado del servidor."),
                }
            }
        });
    }

    fn latir_una(&self, primera: bool, mut fallo: String) -> String {
        if primera && let Err(err) = self.salud() {
            eprintln!("La página principal no se puede preparar: {err}");
            fallo = "no puede preparar la página principal".into();
        }
        // Sin saber quién hay dentro no se escribe: con un cero, el actualizador creería que no molesta a nadie.
        let (pantallas, trabajos) = match self.gente() {
            Ok(n) => n,
            Err(err) => {
                eprintln!("No se ha podido mirar quién usa el portal: {err}");
                return fallo;
            }
        };
        let cuando = segundos().unwrap_or(0.);
        let estado = json!({
            "version": cuidado::VERSION,
            "esquema": cuidado::ESQUEMA,
            "pid": std::process::id(),
            "cuando": cuando,
            "listo": true,
            "fallo": fallo,
            "pantallas": pantallas,
            "trabajos": trabajos,
        });
        if let Err(err) = escribir_estado_atomico(&self.datos, &estado) {
            eprintln!("No se ha podido escribir .estado.json: {err}");
        }
        fallo
    }

    /// Pantallas abiertas y trabajos a medias.
    fn gente(&self) -> Result<(usize, usize), Error> {
        let copiando = self.copias.trabajando();
        let e = self.estado()?;
        let ocupados: i64 = e.bd.0.query_row(
            "SELECT count(*) FROM escritorios
             WHERE estado IN ('creando','restaurando','borrando','guardando','copiando','desechando')",
            [],
            |r| r.get(0),
        )?;
        Ok((
            e.aula.pantallas_abiertas()?,
            usize::try_from(ocupados)? + usize::from(copiando),
        ))
    }

    fn salud(&self) -> Result<(), Error> {
        let copiando = self.copias.trabajando();
        let mut estado = self.estado()?;
        let personas: Vec<Persona> = {
            let mut st = estado
                .bd
                .0
                .prepare("SELECT id, rol, categoria FROM personas WHERE activa=1 GROUP BY rol")?;
            let filas = st
                .query_map([], |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, String>(2)?,
                    ))
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            filas
                .into_iter()
                .map(|(id, rol, categoria)| -> Result<Persona, Error> {
                    Ok(Persona {
                        id,
                        rol: serde_json::from_value(rol.into())?,
                        categoria,
                    })
                })
                .collect::<Result<Vec<_>, _>>()?
        };
        for p in &personas {
            let (tx, partes) = estado.partes(copiando)?;
            estado_portal::ver(&tx, p, false, false, partes)?;
        }
        Ok(())
    }

    fn vuelta_cuidado(self: &Arc<Self>, mirar_vigia: bool) -> Result<(), Error> {
        if let Err(e) = self.avisar_solos() {
            eprintln!("No se han podido repasar los avisos: {e}");
        }
        if mirar_vigia {
            self.vigia_pasar()?;
        }
        self.comprobar_a_su_hora()?;
        self.levantar_servidores()?;
        Ok(())
    }

    fn vigia_pasar(&self) -> Result<(), Error> {
        let ahora = segundos()?;
        let instante = Instant::now();
        let (
            antes_activos,
            aj_copias,
            revisar_lentas,
            (disco_total, disco_libre),
            serie,
            libvirt_ok,
        ) = {
            let e = self.estado()?;
            let mut st =
                e.bd.0
                    .prepare("SELECT clave FROM problemas WHERE bien IS NULL")?;
            let activos: HashSet<String> = st
                .query_map([], |r| r.get(0))?
                .collect::<rusqlite::Result<_>>()?;
            (
                activos,
                copias::ajustes(&e.bd.0)?,
                e.cuidado.fondo.toca_lentas(instante),
                e.motor.espacio_minimo()?,
                e.motor.espacio()?,
                comprobar_libvirt(&e.motor),
            )
        };

        // Mediciones de sistema y carpeta de copias fuera del bloqueo de SQLite.
        // Sin ellas no se sigue: parecería que lo que iba mal ya está arreglado.
        let lectura = servidor::medir(false)?;
        let datos_libre = libre_en_ruta(&self.datos);
        let caduca_tls = self.ficha_https().and_then(|f| f["caduca"].as_f64());
        let (carpeta_copia_mal, copia_mismo_disco) = if revisar_lentas {
            self.copias.vigilar_carpeta(&aj_copias)
        } else {
            (false, false)
        };

        let envio = {
            let mut e = self.estado()?;
            let Estado {
                bd, motor, cuidado, ..
            } = &mut *e;
            let servidor_problemas = servidor::problemas(
                &bd.0,
                motor,
                &lectura,
                &servidor::Espacio {
                    total: disco_total,
                    libre: disco_libre,
                },
                antes_activos.contains("disco"),
                ahora as i64,
            )?;
            let entorno = Entorno {
                servidor_problemas,
                disco_libre,
                datos_libre,
                libvirt_ok,
                caduca_tls,
                carpeta_copia_mal,
                copia_mismo_disco,
                revisar_lentas,
            };
            bd.a_la_vez(|tx| {
                let mut hay = cuidado
                    .fondo
                    .mirar(tx, &entorno, &antes_activos, ahora, instante)?;
                prevision::vigilar(
                    tx,
                    &mut hay,
                    serie,
                    antes_activos.contains("disco_prevision"),
                    ahora,
                )?;
                pasar_bd(tx, &hay, ahora)?;
                preparar_correo(tx, ahora)
            })?
        };

        let Some(envio) = envio else {
            return Ok(());
        };

        // Envío SMTP fuera del bloqueo de SQLite.
        let mut bien = 0usize;
        let mut ultimo_fallo = None;
        for d in &envio.para {
            let res = correo_smtp::enviar_motivo(
                &envio.cfg,
                envio.clave.as_deref(),
                d,
                &envio.asunto,
                &envio.cuerpo,
            );
            let res_portal = res
                .as_ref()
                .map(|_| ())
                .map_err(|m| error(StatusCode::BAD_GATEWAY, m));
            self.resultado_correo(&res_portal);
            match res {
                Ok(()) => bien += 1,
                Err(m) => ultimo_fallo = Some(m),
            }
        }

        let mut e = self.estado()?;
        if bien > 0 {
            e.bd.a_la_vez(|tx| registrar_envio_ok(tx, &envio, ahora))?;
        } else {
            let err = ultimo_fallo.unwrap_or_else(|| {
                "El servidor de correo no responde, o su certificado no es válido.".into()
            });
            e.bd.a_la_vez(|tx| registrar_envio_fallo(tx, &envio, &err, ahora))?;
        }
        Ok(())
    }

    fn comprobar_a_su_hora(self: &Arc<Self>) -> Result<(), Error> {
        let ahora_unix = segundos()?;
        let ahora_local = Local::now().naive_local();
        let lanzar = {
            let mut e = self.estado()?;
            let marcha = e.cuidado.marcha.is_some();
            let mirando = e.aula.pantallas_abiertas()?;
            let Estado { bd, motor, .. } = &mut *e;
            let toca = bd.a_la_vez(|tx| {
                decidir_comprobacion(tx, motor, marcha, mirando, ahora_local, ahora_unix)
            })?;
            if toca {
                e.cuidado.marcha = Some(cuidado::Marcha {
                    paso: "Creando un escritorio…".into(),
                    desde: ahora_unix,
                });
            }
            toca
        };
        if !lanzar {
            return Ok(());
        }

        let portal = self.clone();
        tokio::task::spawn_blocking(move || {
            let bien = portal.comprobar_y_apuntar("escritorio", "El portal") == "bien";
            let sigue = bien
                && portal.estado().is_ok_and(|mut e| {
                    let ahora = segundos().unwrap_or(ahora_unix);
                    let sigue = matches!(cuidado::pega(&e.bd.0, &e.motor), Ok(None))
                        && toca_copia(&e.bd.0, ahora).unwrap_or(false);
                    if let Some(m) = e.cuidado.marcha.as_mut().filter(|_| sigue) {
                        m.paso = "Buscando la última copia…".into();
                    }
                    sigue
                });
            if sigue {
                portal.comprobar_y_apuntar("copia", "El portal");
            }
            if let Ok(mut e) = portal.estado() {
                e.cuidado.marcha = None;
            }
        });
        Ok(())
    }

    fn levantar_servidores(&self) -> Result<(), Error> {
        let ahora = segundos()?;
        let mut e = self.estado()?;
        let Estado {
            bd, motor, cuidado, ..
        } = &mut *e;
        cuidado.fondo.levantar(bd, motor, ahora)
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use chrono::NaiveDate;

    fn base_pruebas() -> Result<Escritor, Error> {
        let mem = Connection::open_in_memory()?;
        mem.execute_batch(
            "PRAGMA user_version=5;
             CREATE TABLE ajustes(clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
             CREATE TABLE personas(id INTEGER PRIMARY KEY, usuario TEXT NOT NULL, nombre TEXT NOT NULL,
                 grupo TEXT NOT NULL DEFAULT '', rol TEXT NOT NULL, categoria TEXT NOT NULL DEFAULT 'general',
                 activa INTEGER NOT NULL DEFAULT 1, correo TEXT NOT NULL DEFAULT '', avisos INTEGER NOT NULL DEFAULT 1);
             CREATE TABLE escritorios(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, dueno INTEGER NOT NULL,
                 plantilla TEXT NOT NULL DEFAULT 'debian13xfce', uuid TEXT NOT NULL, volumen TEXT NOT NULL,
                 ram INTEGER NOT NULL DEFAULT 1024, cpu INTEGER NOT NULL DEFAULT 1, red TEXT NOT NULL DEFAULT 'internet',
                 estado TEXT NOT NULL, despliegue TEXT, aviso TEXT NOT NULL DEFAULT '', encendido REAL, tocado REAL,
                 prorroga INTEGER NOT NULL DEFAULT 0, servidor INTEGER NOT NULL DEFAULT 0,
                 temporal INTEGER NOT NULL DEFAULT 0, disco_gb INTEGER NOT NULL DEFAULT 20, disco2 TEXT NOT NULL DEFAULT '',
                 disco2_gb INTEGER NOT NULL DEFAULT 0, nvram TEXT NOT NULL DEFAULT '');
             CREATE TABLE problemas(clave TEXT PRIMARY KEY, nivel TEXT NOT NULL, texto TEXT NOT NULL,
                 hacer TEXT NOT NULL, espera INTEGER NOT NULL, correo INTEGER NOT NULL,
                 desde REAL NOT NULL, bien REAL, avisado REAL);
             CREATE TABLE comprobaciones(cuando REAL PRIMARY KEY, resultado TEXT NOT NULL, texto TEXT NOT NULL,
                 segundos REAL NOT NULL, quien TEXT NOT NULL, que TEXT NOT NULL DEFAULT 'escritorio');
             CREATE TABLE registro(id INTEGER PRIMARY KEY AUTOINCREMENT, cuando REAL NOT NULL, quien TEXT NOT NULL,
                 que TEXT NOT NULL, persona INTEGER, rol TEXT, categoria TEXT, llave TEXT);
             CREATE TABLE usos(id INTEGER PRIMARY KEY AUTOINCREMENT, escritorio TEXT NOT NULL, titulo TEXT NOT NULL,
                 persona INTEGER NOT NULL, usuario TEXT NOT NULL, nombre TEXT NOT NULL, rol TEXT NOT NULL,
                 grupo TEXT NOT NULL, categoria TEXT NOT NULL, ram INTEGER NOT NULL, cpu INTEGER NOT NULL,
                 desde REAL NOT NULL, hasta REAL NOT NULL, abierto INTEGER NOT NULL DEFAULT 1);
             CREATE TABLE cuotas(ambito TEXT NOT NULL, clave TEXT NOT NULL, marcha INTEGER, cpu INTEGER, ram INTEGER,
                 PRIMARY KEY(ambito, clave));
             CREATE TABLE categorias(id TEXT PRIMARY KEY, nombre TEXT NOT NULL);
             CREATE TABLE grupos(categoria TEXT NOT NULL, nombre TEXT NOT NULL, PRIMARY KEY(categoria, nombre));
             CREATE TABLE secundarios(persona INTEGER NOT NULL, grupo TEXT NOT NULL);
             CREATE TABLE plantillas(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, volumen TEXT NOT NULL, estado TEXT NOT NULL, equipo TEXT NOT NULL DEFAULT '{}');
             CREATE TABLE sobrantes(volumen TEXT PRIMARY KEY);
             CREATE TABLE puntos(id TEXT PRIMARY KEY, escritorio TEXT NOT NULL, volumen TEXT NOT NULL);
             CREATE TABLE despliegues(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, categoria TEXT NOT NULL);
             CREATE TABLE horarios(id INTEGER PRIMARY KEY, objeto TEXT NOT NULL, ambito TEXT NOT NULL);
             CREATE TABLE practicas(id TEXT PRIMARY KEY, titulo TEXT NOT NULL);
             CREATE TABLE practica_repartos(id TEXT PRIMARY KEY, practica TEXT, despliegue TEXT NOT NULL, pieza TEXT NOT NULL);
             CREATE TABLE practica_alumnos(reparto TEXT NOT NULL, persona INTEGER NOT NULL, escritorio TEXT);
             CREATE TABLE redes(id INTEGER PRIMARY KEY, nombre TEXT NOT NULL DEFAULT '');
             CREATE TABLE tarjetas(escritorio TEXT NOT NULL, red INTEGER NOT NULL, mac TEXT NOT NULL DEFAULT '', orden INTEGER NOT NULL DEFAULT 0);
             CREATE TABLE enchufes(puerto INTEGER NOT NULL, escritorio TEXT NOT NULL, red INTEGER NOT NULL, mac TEXT NOT NULL);
             CREATE TABLE usa(escritorio TEXT NOT NULL, recurso TEXT NOT NULL, hasta REAL NOT NULL);
             CREATE TABLE maquinas_turno(pedida TEXT NOT NULL, escritorio TEXT NOT NULL, aviso TEXT NOT NULL DEFAULT '');
             CREATE TABLE maquinas_pedidas(id TEXT PRIMARY KEY, titulo TEXT NOT NULL, tipo TEXT NOT NULL DEFAULT '', valor TEXT NOT NULL DEFAULT '', recoger INTEGER NOT NULL DEFAULT 0, cerrada INTEGER NOT NULL DEFAULT 0, limite REAL);
             CREATE TABLE despliegues_borrados(id TEXT PRIMARY KEY);
             CREATE TABLE examen_puestos(examen TEXT NOT NULL, escritorio TEXT NOT NULL, fase TEXT NOT NULL);
             CREATE TABLE reservas(id TEXT PRIMARY KEY, recurso TEXT NOT NULL, persona INTEGER NOT NULL, ambito TEXT NOT NULL,
                 objeto TEXT NOT NULL, inicio REAL NOT NULL, fin REAL NOT NULL, unidades INTEGER NOT NULL DEFAULT 1);
             CREATE TABLE recursos(id TEXT PRIMARY KEY, nombre TEXT NOT NULL, obligatoria INTEGER NOT NULL DEFAULT 0,
                 activo INTEGER NOT NULL DEFAULT 1, unidades INTEGER NOT NULL DEFAULT 1);
             CREATE TABLE secretos(clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
             INSERT INTO personas(id, usuario, nombre, rol, correo, avisos) VALUES(1, 'jefa', 'Jefa', 'admin', 'jefa@centro.test', 1);
             INSERT INTO personas(id, usuario, nombre, rol, correo, avisos) VALUES(2, 'anabel', 'Anabel', 'alumno', 'ana@centro.test', 0);
             INSERT INTO ajustes VALUES('copias', '{\"activa\":true,\"desde\":1000000000}');",
        )?;
        mem.execute_batch(include_str!("../escritura/propias.sql"))?;
        Ok(Escritor(mem))
    }

    fn entorno_sano() -> Entorno {
        Entorno {
            servidor_problemas: vec![],
            disco_libre: 100 * GIB,
            datos_libre: 50 * GIB,
            libvirt_ok: true,
            caduca_tls: None,
            carpeta_copia_mal: false,
            copia_mismo_disco: false,
            revisar_lentas: true,
        }
    }

    fn activar_correo(bd: &Connection) -> Result<(), Error> {
        cuidado::guardar_ajuste(
            bd,
            "correo",
            &json!({"servidor": "127.0.0.1", "puerto": 2525, "cifrado": "no", "usuario": "", "remitente": "portal@centro.test", "ca": ""}),
        )
    }

    fn claves_vigentes(bd: &Connection, ahora: f64) -> Result<Vec<String>, Error> {
        Ok(cuidado::vigentes(bd, ahora)?
            .into_iter()
            .filter_map(|v| v["clave"].as_str().map(str::to_owned))
            .collect())
    }

    #[test]
    fn mirar_todos_los_motivos_e_histeresis() -> Result<(), Error> {
        let bd = base_pruebas()?;
        let mut fondo = Fondo::default();
        let ahora = 1_800_000_000.;
        let t0 = Instant::now();
        cuidado::guardar_ajuste(
            &bd.0,
            "copias",
            &json!({"activa": true, "desde": 1.0, "carpeta": "/mnt/nas"}),
        )?;
        bd.0.execute(
            "INSERT INTO escritorios(id, nombre, dueno, uuid, volumen, estado, aviso)
             VALUES('e1','Uno',2,'u1','vdi-e1','listo',?), ('e2','Dos',2,'u2','vdi-e2','error','mal')",
            [CONGELADO],
        )?;
        cuidado::apuntar_comprobacion(
            &bd.0,
            ahora - 10.,
            "mal",
            "No da imagen.",
            3.,
            "El portal",
            "escritorio",
        )?;
        cuidado::apuntar_comprobacion(
            &bd.0,
            ahora - 5.,
            "mal",
            "Copia dañada.",
            4.,
            "El portal",
            "copia",
        )?;

        let mut env = entorno_sano();
        env.servidor_problemas = vec![
            servidor::Problema {
                clave: "disco",
                nivel: "mal",
                texto: "Quedan 10 GB de disco para los escritorios.".into(),
            },
            servidor::Problema {
                clave: "temperatura",
                nivel: "ojo",
                texto: "El procesador está a 90 °C. Comprueba la ventilación del equipo.".into(),
            },
        ];
        env.disco_libre = 3 * GIB;
        env.datos_libre = GIB;
        env.libvirt_ok = false;
        env.caduca_tls = Some(ahora + 5.5 * DIA);
        env.carpeta_copia_mal = true;

        let hay = fondo.mirar(&bd.0, &env, &HashSet::new(), ahora, t0)?;
        let claves: HashSet<&str> = hay.keys().copied().collect();
        assert_eq!(
            claves,
            HashSet::from([
                "disco",
                "temperatura",
                "disco_lleno",
                "datos",
                "libvirt",
                "error",
                "pausa",
                "certificado",
                "copia_falta",
                "copia_carpeta",
                "comprobacion",
                "copia_prueba",
            ])
        );
        assert!(hay["certificado"].texto.contains("5 días"));
        assert!(hay["disco"].correo && hay["disco"].espera == 0);
        assert!(!hay["temperatura"].correo && hay["temperatura"].espera == 300);
        assert_eq!(hay["libvirt"].espera, 120);
        assert_eq!(hay["error"].espera, 300);
        assert_eq!(hay["pausa"].espera, 60);
        assert_eq!(hay["copia_carpeta"].espera, 1800);

        // Certificado caducado (< 0 días)
        env.caduca_tls = Some(ahora - 10.);
        let hay2 = fondo.mirar(&bd.0, &env, &HashSet::new(), ahora, t0)?;
        assert_eq!(
            hay2["certificado"].texto,
            "El certificado del portal ha caducado."
        );

        // Histéresis de disco_lleno (5 -> 8 GiB) y datos (2 -> 3 GiB)
        let mut env_h = entorno_sano();
        env_h.disco_libre = 7 * GIB;
        env_h.datos_libre = (2.5 * GIB as f64) as i64;
        cuidado::guardar_ajuste(&bd.0, "copias", &json!({"activa": true, "desde": ahora}))?;
        let sin_antes = fondo.mirar(&bd.0, &env_h, &HashSet::new(), ahora, t0)?;
        assert!(!sin_antes.contains_key("disco_lleno"));
        assert!(!sin_antes.contains_key("datos"));
        let con_antes = fondo.mirar(
            &bd.0,
            &env_h,
            &HashSet::from(["disco_lleno".into(), "datos".into()]),
            ahora,
            t0,
        )?;
        assert!(con_antes.contains_key("disco_lleno"));
        assert!(con_antes.contains_key("datos"));

        // copia_sitio y copia_nunca
        let mut env_c = entorno_sano();
        env_c.copia_mismo_disco = true;
        env_c.revisar_lentas = true;
        let hay_sitio = fondo.mirar(&bd.0, &env_c, &HashSet::new(), ahora, t0)?;
        assert_eq!(hay_sitio["copia_sitio"].nivel, "ojo");
        assert!(!hay_sitio["copia_sitio"].correo);
        cuidado::guardar_ajuste(&bd.0, "copias", &json!({}))?;
        let hay_nunca = fondo.mirar(&bd.0, &env_c, &HashSet::new(), ahora, t0)?;
        assert_eq!(hay_nunca["copia_nunca"].nivel, "ojo");
        assert!(!hay_nunca["copia_nunca"].correo);
        Ok(())
    }

    #[test]
    fn pasar_calma_dichos_resumen_y_reintentos_smtp() -> Result<(), Error> {
        let bd = base_pruebas()?;
        activar_correo(&bd.0)?;
        let mut fondo = Fondo::default();
        let t = Local
            .with_ymd_and_hms(2026, 10, 19, 11, 0, 0)
            .earliest()
            .ok_or("fecha")?
            .timestamp() as f64;
        cuidado::guardar_ajuste(&bd.0, "copias", &json!({"activa": true, "desde": t}))?;
        let inst = Instant::now();

        let paso =
            |fondo: &mut Fondo, libre: i64, ahora: f64| -> Result<Option<EnvioCorreo>, Error> {
                let mut env = entorno_sano();
                env.disco_libre = libre;
                let mut st =
                    bd.0.prepare("SELECT clave FROM problemas WHERE bien IS NULL")?;
                let antes: HashSet<String> = st
                    .query_map([], |r| r.get(0))?
                    .collect::<rusqlite::Result<_>>()?;
                let hay = fondo.mirar(&bd.0, &env, &antes, ahora, inst)?;
                pasar_bd(&bd.0, &hay, ahora)?;
                preparar_correo(&bd.0, ahora)
            };

        // Sano -> nada
        assert!(paso(&mut fondo, 100 * GIB, t)?.is_none());
        assert!(claves_vigentes(&bd.0, t)?.is_empty());

        // Disco casi lleno -> un correo al empezar
        let mut cartas = Vec::new();
        for n in 0..4 {
            let ahora = t + 60. * n as f64;
            if let Some(envio) = paso(&mut fondo, 3 * GIB, ahora)? {
                registrar_envio_ok(&bd.0, &envio, ahora)?;
                cartas.push(envio);
            }
        }
        assert_eq!(claves_vigentes(&bd.0, t + 200.)?, ["disco_lleno"]);
        assert_eq!(cartas.len(), 1);
        assert_eq!(cartas[0].para, ["jefa@centro.test"]);
        assert!(cartas[0].cuerpo.contains("quedan 3 GB"));
        assert!(cartas[0].asunto.contains("casi lleno"));

        // Histéresis: 7 GiB sigue mal
        assert!(paso(&mut fondo, 7 * GIB, t + 300.)?.is_none());
        assert_eq!(claves_vigentes(&bd.0, t + 300.)?, ["disco_lleno"]);

        // Vuelve a 100 GiB -> ya no sale en vigentes, pero no avisa antes de CALMA
        assert!(paso(&mut fondo, 100 * GIB, t + 360.)?.is_none());
        assert!(claves_vigentes(&bd.0, t + 360.)?.is_empty());
        assert!(paso(&mut fondo, 100 * GIB, t + 420.)?.is_none());
        // Va y viene: reinicia bien
        assert!(paso(&mut fondo, 3 * GIB, t + 480.)?.is_none());
        assert!(paso(&mut fondo, 100 * GIB, t + 540.)?.is_none());
        assert!(paso(&mut fondo, 100 * GIB, t + 1000.)?.is_none());

        // Tras CALMA (600 s desde t+540 -> t+1140): correo de Resuelto
        let resuelto = paso(&mut fondo, 100 * GIB, t + 1200.)?.ok_or("esperaba resuelto")?;
        assert_eq!(resuelto.asunto, "Pupitre: Resuelto");
        assert!(resuelto.cuerpo.contains("Ya está arreglado:"));
        registrar_envio_ok(&bd.0, &resuelto, t + 1200.)?;

        // Si vuelve el mismo día, no reenvía correo (dichos), aunque sí sale en el portal
        assert!(paso(&mut fondo, 3 * GIB, t + 2000.)?.is_none());
        assert!(paso(&mut fondo, 3 * GIB, t + 9000.)?.is_none());
        assert_eq!(claves_vigentes(&bd.0, t + 9000.)?, ["disco_lleno"]);

        // Resumen diario a partir de las 08:00 si lleva > 12 h
        let bd2 = base_pruebas()?;
        activar_correo(&bd2.0)?;
        let hoy = Local
            .with_ymd_and_hms(2026, 10, 19, 7, 30, 0)
            .earliest()
            .ok_or("fecha")?
            .timestamp() as f64;
        cuidado::guardar_ajuste(&bd2.0, "copias", &json!({"activa": true, "desde": hoy}))?;
        bd2.0.execute(
            "INSERT INTO problemas VALUES('disco_lleno','mal','El disco está casi lleno.','Libera.',0,1,?,NULL,?)",
            params![1000.0, 1000.0],
        )?;
        assert!(preparar_correo(&bd2.0, hoy)?.is_none(), "antes de las 8 no");
        let mut enviados_resumen = 0;
        for n in 1..20 {
            let ahora = hoy + n as f64 * 1800.;
            if let Some(envio) = preparar_correo(&bd2.0, ahora)? {
                assert!(envio.cuerpo.contains("Sigue sin arreglar:"));
                assert_eq!(envio.asunto, "Pupitre: 1 problema sin arreglar");
                registrar_envio_ok(&bd2.0, &envio, ahora)?;
                enviados_resumen += 1;
            }
        }
        assert_eq!(enviados_resumen, 1);
        let manana = preparar_correo(&bd2.0, hoy + DIA + 3600.)?;
        assert!(manana.is_some());

        // Reintentos exponenciales ante fallo SMTP
        let bd3 = base_pruebas()?;
        activar_correo(&bd3.0)?;
        let t3 = 1_800_000_000.;
        bd3.0.execute(
            "INSERT INTO problemas VALUES('disco_lleno','mal','El disco está casi lleno.','Libera.',0,1,?,NULL,NULL)",
            [t3],
        )?;
        let mut intentos = 0;
        for n in 0..30 {
            let ahora = t3 + 60. * n as f64;
            if let Some(envio) = preparar_correo(&bd3.0, ahora)? {
                intentos += 1;
                registrar_envio_fallo(&bd3.0, &envio, "El servidor de correo no responde.", ahora)?;
            }
        }
        assert_eq!(
            intentos, 2,
            "450*2=900 s y 450*4=1800 s => solo 2 en 30 minutos"
        );
        let av = sesion::ajuste(&bd3.0, "avisos_correo")?;
        assert_eq!(av["fallos"], 2);
        assert_eq!(av["fallo"], "El servidor de correo no responde.");
        // Al recuperarse después de la espera, limpia fallo y guarda ultimo
        let rec = preparar_correo(&bd3.0, t3 + 20000.)?.ok_or("esperaba reintento")?;
        registrar_envio_ok(&bd3.0, &rec, t3 + 20000.)?;
        let av2 = sesion::ajuste(&bd3.0, "avisos_correo")?;
        assert!(av2.get("fallo").is_none());
        assert_eq!(av2["ultimo"], t3 + 20000.);
        Ok(())
    }

    #[test]
    fn correo_sin_datos_personales() -> Result<(), Error> {
        let bd = base_pruebas()?;
        activar_correo(&bd.0)?;
        let t = 1_800_000_000.;
        cuidado::guardar_ajuste(&bd.0, "direccion", &json!("https://portal.centro.test"))?;
        cuidado::guardar_ajuste(&bd.0, "copias", &json!({"activa": true, "desde": t}))?;
        cuidado::guardar_ajuste(
            &bd.0,
            "copias_ultima",
            &json!({"cuando": t, "ok": false, "texto": "No se ha leído el disco de Anabel"}),
        )?;
        bd.0.execute(
            "INSERT INTO escritorios(id, nombre, dueno, uuid, volumen, estado, aviso)
             VALUES('e-secreto', 'Practica secreta', 2, 'u-ana', 'vdi-ana', 'error', 'Fallo de Anabel')",
            [],
        )?;
        let mut fondo = Fondo::default();
        let inst = Instant::now();
        let hay = fondo.mirar(&bd.0, &entorno_sano(), &HashSet::new(), t, inst)?;
        pasar_bd(&bd.0, &hay, t)?;
        let c1 = preparar_correo(&bd.0, t)?.ok_or("copia_fallo")?;
        registrar_envio_ok(&bd.0, &c1, t)?;
        let c2 = preparar_correo(&bd.0, t + 301.)?.ok_or("error tras 300s")?;
        registrar_envio_ok(&bd.0, &c2, t + 301.)?;

        let todo =
            format!("{} {} {} {}", c1.asunto, c1.cuerpo, c2.asunto, c2.cuerpo).to_lowercase();
        for prohibido in ["anabel", "secreta", "e-secreto"] {
            assert!(!todo.contains(prohibido), "se coló {prohibido} en: {todo}");
        }
        assert!(todo.contains("1 escritorio con un error"));
        assert!(todo.contains("https://portal.centro.test/#servidor"));
        Ok(())
    }

    #[test]
    fn servidores_se_levantan_hasta_cinco_veces_y_respetan_parada_manual() -> Result<(), Error> {
        let mut bd = base_pruebas()?;
        let mut motor = Simulado::nuevo(["vdi-srv".into(), "vdi-normal".into()]);
        motor.encender("u-srv", "vdi-srv")?;
        motor.encender("u-normal", "vdi-normal")?;
        bd.0.execute(
            "INSERT INTO escritorios(id, nombre, dueno, uuid, volumen, estado, servidor)
             VALUES('srv', 'Servidor aula', 1, 'u-srv', 'vdi-srv', 'listo', 1),
                   ('normal', 'Escritorio', 1, 'u-normal', 'vdi-normal', 'listo', 0)",
            [],
        )?;
        let mut fondo = Fondo::default();
        fondo.iniciar_servidores(&bd.0)?;
        let mut t = 1_800_000_000.;

        // Caída inesperada de ambos: solo el marcado servidor entra en caidos
        bd.0.execute(
            "UPDATE escritorios SET estado='apagado', aviso='' WHERE id IN ('srv','normal')",
            [],
        )?;
        // Simulamos desaparición sin apagado limpio: usamos un motor nuevo con discos y sin vivos/apagados
        motor = Simulado::nuevo(["vdi-srv".into(), "vdi-normal".into()]);
        fondo.levantar(&mut bd, &mut motor, t)?;
        assert_eq!(fondo.caidos.len(), 1);
        assert!(fondo.caidos.contains_key("srv"));
        // Antes de 60 s no se levanta
        t += 59.;
        fondo.levantar(&mut bd, &mut motor, t)?;
        let est: String =
            bd.0.query_row("SELECT estado FROM escritorios WHERE id='srv'", [], |r| {
                r.get(0)
            })?;
        assert_eq!(est, "apagado");

        // A los 60 s se levanta y anota en registro
        t += 2.;
        fondo.levantar(&mut bd, &mut motor, t)?;
        let est: String =
            bd.0.query_row("SELECT estado FROM escritorios WHERE id='srv'", [], |r| {
                r.get(0)
            })?;
        assert_eq!(est, "listo");
        let reg: String = bd.0.query_row(
            "SELECT que FROM registro ORDER BY id DESC LIMIT 1",
            [],
            |r| r.get(0),
        )?;
        assert!(reg.contains("Vuelve a iniciar «Servidor aula»"));

        // Parada manual: NO se vuelve a levantar
        motor.apagar("u-srv")?;
        bd.0.execute(
            "UPDATE escritorios SET estado='apagado', aviso='' WHERE id='srv'",
            [],
        )?;
        fondo.apagado_manual("srv");
        t += 120.;
        fondo.levantar(&mut bd, &mut motor, t)?;
        let est: String =
            bd.0.query_row("SELECT estado FROM escritorios WHERE id='srv'", [], |r| {
                r.get(0)
            })?;
        assert_eq!(est, "apagado", "si se para a mano, se queda parado");

        // Volvemos a arrancarlo y provocamos 4 caídas más (total 5) y una 6ª que se rinde
        motor.encender("u-srv", "vdi-srv")?;
        bd.0.execute(
            "UPDATE escritorios SET estado='listo', aviso='' WHERE id='srv'",
            [],
        )?;
        fondo.observar_servidores(&bd.0, &motor, t)?;

        for _ in 0..4 {
            motor = Simulado::nuevo(["vdi-srv".into(), "vdi-normal".into()]);
            bd.0.execute(
                "UPDATE escritorios SET estado='error', aviso='' WHERE id='srv'",
                [],
            )?;
            t += 10.;
            fondo.levantar(&mut bd, &mut motor, t)?;
            t += 61.;
            fondo.levantar(&mut bd, &mut motor, t)?;
            let est: String =
                bd.0.query_row("SELECT estado FROM escritorios WHERE id='srv'", [], |r| {
                    r.get(0)
                })?;
            assert_eq!(est, "listo");
        }

        // 6ª caída en menos de 24 h: ya no arranca y deja el aviso de 5 veces
        motor = Simulado::nuevo(["vdi-srv".into(), "vdi-normal".into()]);
        bd.0.execute(
            "UPDATE escritorios SET estado='apagado', aviso='' WHERE id='srv'",
            [],
        )?;
        t += 10.;
        fondo.levantar(&mut bd, &mut motor, t)?;
        t += 61.;
        fondo.levantar(&mut bd, &mut motor, t)?;
        let (est, aviso): (String, String) = bd.0.query_row(
            "SELECT estado, aviso FROM escritorios WHERE id='srv'",
            [],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        assert_eq!(est, "apagado");
        assert!(aviso.contains("5 veces en un día"));
        assert!(fondo.caidos.is_empty());
        Ok(())
    }

    #[test]
    fn una_caida_entre_dos_miradas_cuenta_y_una_parada_forzada_no() -> Result<(), Error> {
        let mut bd = base_pruebas()?;
        bd.0.execute(
            "INSERT INTO escritorios(id,nombre,dueno,uuid,volumen,estado,servidor) VALUES
             ('srv','Aula',1,'u-srv','vdi-srv','apagado',1),('otro','Otro',1,'u-otro','vdi-otro','apagado',0)",
            [],
        )?;
        let mut motor = Simulado::nuevo(["vdi-srv".into(), "vdi-otro".into()]);
        // Ha arrancado y se ha caído sin que el reloj llegue a verlo en marcha.
        let mut fondo = Fondo::default();
        let t = 1_800_000_000.;
        for id in ["srv", "otro"] {
            fondo.visto_parar(&bd.0, (id, "listo", "apagado", ""), t)?;
        }
        assert_eq!(fondo.caidos.keys().collect::<Vec<_>>(), ["srv"]);
        for (pasan, estado) in [(30., "apagado"), (61., "listo")] {
            fondo.levantar(&mut bd, &mut motor, t + pasan)?;
            let e: String =
                bd.0.query_row("SELECT estado FROM escritorios WHERE id='srv'", [], |r| {
                    r.get(0)
                })?;
            assert_eq!(e, estado);
        }
        // Un horario lo para y hay que forzarlo: el reloj lo recordaba en marcha y no consta un apagado limpio.
        motor = Simulado::nuevo(["vdi-srv".into(), "vdi-otro".into()]);
        bd.0.execute("UPDATE escritorios SET estado='apagado'", [])?;
        fondo.visto_parar(&bd.0, ("srv", "apagando", "apagado", ""), t + 90.)?;
        for pasan in [91., 200.] {
            fondo.levantar(&mut bd, &mut motor, t + pasan)?;
        }
        assert!(fondo.caidos.is_empty() && motor.en_marcha()?.is_empty());
        Ok(())
    }

    #[test]
    fn servidor_que_no_puede_volver_no_deja_nada_a_medias() -> Result<(), Error> {
        let mut bd = base_pruebas()?;
        bd.0.execute(
            "INSERT INTO escritorios(id,nombre,dueno,uuid,volumen,estado,servidor) VALUES('srv','Aula',1,'u-srv','vdi-srv','listo',1)",
            [],
        )?;
        let mut fondo = Fondo::default();
        fondo.iniciar_servidores(&bd.0)?;
        bd.0.execute("UPDATE escritorios SET estado='apagado'", [])?;
        let mut motor = Simulado::nuevo([]); // ha perdido su disco
        for t in [0., 61.] {
            fondo.levantar(&mut bd, &mut motor, 1_800_000_000. + t)?;
        }
        let ver = |sql: &str| bd.0.query_row(sql, [], |r| r.get::<_, String>(0));
        assert_eq!(ver("SELECT estado FROM escritorios")?, "apagado");
        assert!(
            ver("SELECT aviso FROM escritorios")?
                .starts_with("Se ha parado solo y no ha podido volver")
        );
        // Ni cuenta como intento, ni dice que se ha iniciado, ni queda tiempo de uso abierto.
        assert_eq!(
            ver(
                "SELECT (SELECT count(*) FROM registro)||(SELECT count(*) FROM usos)||(SELECT count(*) FROM ajustes WHERE clave='levantados')"
            )?,
            "000"
        );
        assert!(motor.en_marcha()?.is_empty() && fondo.caidos.contains_key("srv"));
        // Con el disco otra vez en su sitio, a la siguiente arranca.
        motor = Simulado::nuevo(["vdi-srv".into()]);
        fondo.levantar(&mut bd, &mut motor, 1_800_000_000. + 130.)?;
        assert_eq!(
            bd.0.query_row("SELECT estado FROM escritorios", [], |r| r
                .get::<_, String>(0))?,
            "listo"
        );
        Ok(())
    }

    #[test]
    fn lo_que_no_se_ha_medido_no_se_da_por_bueno() -> Result<(), Error> {
        let bd = base_pruebas()?;
        cuidado::guardar_ajuste(
            &bd.0,
            "copias",
            &json!({"activa": true, "desde": 1.0, "carpeta": "/mnt/nas"}),
        )?;
        let (mut fondo, t0) = (Fondo::default(), Instant::now());
        let mut env = entorno_sano();
        env.carpeta_copia_mal = true;
        let nada = HashSet::new();
        assert!(
            fondo
                .mirar(&bd.0, &env, &nada, 1_800_000_000., t0)?
                .contains_key("copia_carpeta")
        );
        // Entre una revisión de la carpeta y otra, el problema sigue.
        env.carpeta_copia_mal = false;
        env.revisar_lentas = false;
        assert!(
            fondo
                .mirar(&bd.0, &env, &nada, 1_800_000_030., t0)?
                .contains_key("copia_carpeta")
        );
        env.revisar_lentas = true;
        assert!(
            !fondo
                .mirar(&bd.0, &env, &nada, 1_800_000_900., t0)?
                .contains_key("copia_carpeta")
        );
        Ok(())
    }

    #[test]
    fn comprobacion_a_su_hora_y_toca_copia() -> Result<(), Error> {
        let bd = base_pruebas()?;
        let motor = Simulado::nuevo([]);
        let dia = |d, h, m| {
            let dt = NaiveDate::from_ymd_opt(2026, 10, d)
                .and_then(|f| f.and_hms_opt(h, m, 0))
                .unwrap_or_default();
            (dt, unix_local(dt))
        };

        // Recién instalado: guarda `desde` y espera a la próxima 06:30
        let (l, u) = dia(19, 12, 0);
        assert!(!decidir_comprobacion(&bd.0, &motor, false, 0, l, u)?);
        let (l, u) = dia(19, 20, 0);
        assert!(!decidir_comprobacion(&bd.0, &motor, false, 0, l, u)?);
        let (l, u) = dia(20, 6, 29);
        assert!(!decidir_comprobacion(&bd.0, &motor, false, 0, l, u)?);

        // A las 06:30 con alguien mirando: se aplaza 10 min
        let (l, u) = dia(20, 6, 30);
        assert!(!decidir_comprobacion(&bd.0, &motor, false, 1, l, u)?);
        let res: String = bd.0.query_row(
            "SELECT resultado FROM comprobaciones ORDER BY cuando DESC LIMIT 1",
            [],
            |r| r.get(0),
        )?;
        assert_eq!(res, "luego");

        // A las 06:35 todavía no han pasado 10 minutos
        let (l, u) = dia(20, 6, 35);
        assert!(!decidir_comprobacion(&bd.0, &motor, false, 0, l, u)?);

        // A las 06:41 sin nadie mirando: toca lanzar
        let (l, u) = dia(20, 6, 41);
        assert!(decidir_comprobacion(&bd.0, &motor, false, 0, l, u)?);

        // Si se desactiva: nunca toca
        cuidado::guardar_ajuste(
            &bd.0,
            "comprobacion",
            &json!({"activa": false, "hora": "06:30", "copia": true, "desde": 1.0}),
        )?;
        let (l, u) = dia(20, 8, 0);
        assert!(!decidir_comprobacion(&bd.0, &motor, false, 0, l, u)?);

        // toca_copia
        let ahora = 1_800_000_000.;
        assert!(!toca_copia(&bd.0, ahora)?, "sin copias_ultima no toca");
        cuidado::guardar_ajuste(
            &bd.0,
            "copias_ultima",
            &json!({"cuando": ahora - 10., "ok": true}),
        )?;
        assert!(toca_copia(&bd.0, ahora)?, "nunca probada => toca");
        cuidado::apuntar_comprobacion(
            &bd.0,
            ahora - 6. * DIA,
            "bien",
            "ok",
            1.,
            "El portal",
            "copia",
        )?;
        assert!(!toca_copia(&bd.0, ahora)?);
        bd.0.execute(
            "UPDATE comprobaciones SET cuando=? WHERE que='copia'",
            [ahora - 7. * DIA],
        )?;
        assert!(toca_copia(&bd.0, ahora)?);
        bd.0.execute(
            "UPDATE comprobaciones SET cuando=?, resultado='mal' WHERE que='copia'",
            [ahora - DIA],
        )?;
        assert!(toca_copia(&bd.0, ahora)?);
        cuidado::guardar_ajuste(
            &bd.0,
            "comprobacion",
            &json!({"activa": true, "hora": "06:30", "copia": false, "desde": 1.0}),
        )?;
        assert!(!toca_copia(&bd.0, ahora)?);
        Ok(())
    }

    #[test]
    fn estado_json_atomico() -> Result<(), Error> {
        let dir = tempfile::tempdir()?;
        let valor = json!({
            "version": cuidado::VERSION,
            "esquema": cuidado::ESQUEMA,
            "pid": 1234,
            "cuando": 100.5,
            "listo": true,
            "fallo": "",
            "pantallas": 0,
            "trabajos": 1,
        });
        escribir_estado_atomico(dir.path(), &valor)?;
        assert!(!dir.path().join(".estado.json.nuevo").exists());
        let leido: Value =
            serde_json::from_str(&std::fs::read_to_string(dir.path().join(".estado.json"))?)?;
        assert_eq!(leido, valor);
        Ok(())
    }
}
