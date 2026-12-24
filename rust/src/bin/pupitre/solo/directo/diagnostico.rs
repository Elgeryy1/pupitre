//! «¿Por qué no me va?»: lo que el portal puede mirar de un escritorio, paso a paso y con palabras corrientes.
//! La conexión del navegador la prueba él mismo. Aquí no se cambia nada del escritorio, y ningún texto lleva direcciones ni fichas.
use super::*;
use crate::solo::{encendido, escritorios, espacio, examen, visores};
use std::sync::{
    LazyLock,
    atomic::{AtomicBool, Ordering},
};
use tokio::time::timeout;

/// Cuántas comprobaciones puede pedir una persona en un minuto: cada una pregunta a la máquina.
const POR_MINUTO: usize = 6;
static PEDIDAS: LazyLock<Mutex<HashMap<i64, Vec<Instant>>>> = LazyLock::new(Mutex::default);
const ESPERA_AGENTE: Duration = Duration::from_secs(3);
const ESPERA_PANTALLA: Duration = Duration::from_secs(8);

fn paso(id: &str, como: &str, titulo: &str, texto: impl Into<String>) -> Value {
    json!({"id":id,"como":como,"titulo":titulo,"texto":texto.into()})
}

fn otra_vez(persona: i64) -> Result<bool, Error> {
    let mut l = PEDIDAS.lock().map_err(|_| "Fallo al contar las pruebas.")?;
    l.retain(|_, v| v.iter().any(|x| x.elapsed() < Duration::from_secs(60)));
    let suyas = l.entry(persona).or_default();
    suyas.retain(|x| x.elapsed() < Duration::from_secs(60));
    if suyas.len() >= POR_MINUTO {
        return Ok(false);
    }
    suyas.push(Instant::now());
    Ok(true)
}

/// La respuesta, los pasos y, si está en marcha y merece la pena preguntarle, la máquina.
type Visto = (Value, Vec<Value>, Option<(String, bool)>);

/// Lo que ya se sabe sin tocar la máquina.
fn mirar(c: &mut Contexto<'_>, id: &str) -> Res<Visto> {
    let e = escritorios::alcanzado(c.bd, c.persona, id, "ver")?.map_err(Fallo::Hecho)?;
    if !otra_vez(c.persona.id)? {
        return Err(Fallo::Aviso(
            StatusCode::TOO_MANY_REQUESTS,
            "Has repetido la prueba muchas veces seguidas. Espera un minuto.".into(),
        ));
    }
    let (uuid, aviso, encendido_en): (String, String, f64) = c.bd.query_row(
        "SELECT uuid,aviso,coalesce(encendido,0) FROM escritorios WHERE id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
    )?;
    let vivo = c.motor.en_marcha()?.contains(&uuid);
    let (alumno, admin) = (c.persona.rol == Rol::Alumno, c.persona.rol == Rol::Admin);
    let mut l = Vec::new();

    // El portal.
    let parado = escritorios::mantenimiento(c.bd, id)?;
    l.push(match parado {
        Some(m) => paso("portal", "aviso", "El portal", m),
        None => paso(
            "portal",
            "bien",
            "El portal",
            "Responde y está dando servicio.",
        ),
    });
    if admin {
        let libre = encendido::libre()?;
        let disco = espacio::lleno(c.motor)?;
        let como = if disco || libre < 3072 {
            "aviso"
        } else {
            "bien"
        };
        let sin = if disco { " El disco está lleno." } else { "" };
        l.push(paso(
            "servidor",
            como,
            "El servidor",
            format!("Memoria disponible: {}.{sin}", encendido::gb(libre)),
        ));
    }

    // El escritorio.
    let t = "El escritorio";
    let porque = |a: &str| {
        if a.is_empty() {
            String::new()
        } else {
            format!(" {a}")
        }
    };
    let en_marcha = match e.estado.as_str() {
        "listo" if vivo => {
            l.push(paso("escritorio", "bien", t, "Está en marcha."));
            true
        }
        "listo" => {
            l.push(paso("escritorio", "mal", t, "El portal lo da por encendido, pero la máquina no está en marcha. Espera un minuto; si sigue igual, páralo y vuelve a iniciarlo."));
            false
        }
        "arrancando" if c.ahora - encendido_en > 300. => {
            l.push(paso("escritorio", "mal", t, "Lleva más de cinco minutos arrancando. Usa «Forzar parada», vuelve a iniciarlo y, si se repite, pide ayuda."));
            vivo
        }
        "arrancando" => {
            l.push(paso(
                "escritorio",
                "aviso",
                t,
                "Está arrancando. Suele tardar un par de minutos: espera.",
            ));
            vivo
        }
        "apagado" | "error" => {
            let texto = if e.estado == "error" {
                format!("No ha podido arrancar.{}", porque(&aviso))
            } else {
                format!("Está parado.{}", porque(&aviso))
            };
            // «permitir» es lo mismo que se mira al pulsar «Iniciar».
            let no = match parado {
                Some(m) => Some(m.to_owned()),
                None => encendido::permitir(c, id)?,
            };
            l.push(match no {
                Some(m) => paso(
                    "escritorio",
                    "mal",
                    t,
                    format!("{texto} Ahora no se puede iniciar: {m}"),
                ),
                None => paso("escritorio", "mal", t, format!("{texto} Pulsa «Iniciar».")),
            });
            false
        }
        "apagando" => {
            l.push(paso(
                "escritorio",
                "aviso",
                t,
                "Se está parando. Espera a que termine e inícialo.",
            ));
            false
        }
        _ => {
            l.push(paso(
                "escritorio",
                "aviso",
                t,
                "El portal está trabajando con él. Espera a que termine.",
            ));
            false
        }
    };
    if en_marcha && !aviso.is_empty() {
        l.push(paso("aviso", "aviso", "Aviso del escritorio", aviso));
    }

    // La clase y los exámenes.
    let situacion = c.aula.situacion(c.bd, c.persona, id, e.dueno)?;
    let parada = !situacion["bloqueo"].is_null() || situacion["parada"] == true;
    let examen_no = examen::antes_de_ver(c, id, "navegador", false)?;
    let examinando = !alumno && examen::todos(c.bd)?.contains_key(id);
    l.push(if let Some(m) = examen_no {
        paso("clase", "mal", "Clase y examen", m)
    } else if parada {
        paso("clase", "mal", "Clase y examen", if e.dueno == c.persona.id {
            "Tu docente ha parado la clase: el teclado y el ratón no responden hasta que la reanude."
        } else {
            "La clase está parada: su dueño no puede usar el teclado ni el ratón."
        })
    } else if examinando {
        paso("clase", "aviso", "Clase y examen", "Está en un examen: puede tener cosas limitadas.")
    } else {
        paso("clase", "bien", "Clase y examen", "Ni la clase está parada ni un examen lo impide.")
    });

    let permitidos = visores::abre(c.bd, c.aula, id)?;
    let res = json!({"nombre":e.nombre,"estado":e.estado,"propio":e.dueno == c.persona.id,"permitidos":permitidos});
    Ok((res, l, en_marcha.then_some((uuid, vivo))))
}

impl PortalSolo {
    pub(in crate::solo) fn diagnostico(self: &Arc<Self>, q: &Quien) -> Result<Respuesta, Error> {
        let id = q.camino().get(1).copied().unwrap_or("").to_owned();
        let mut visto = None;
        let r =
            self.estado()?
                .operar(self, q, (Rol::Alumno, false), Some(json!({})), &[], |c| {
                    resolver(mirar(c, &id).map(|x| {
                        visto = Some(x);
                        Cambio::json(StatusCode::OK, json!({}), None)
                    }))
                })?;
        let Some((mut res, mut l, maquina)) = visto.filter(|_| r.status().is_success()) else {
            return Ok(r);
        };
        // A la máquina se le pregunta con el portal suelto y con tope.
        let mut visores = json!({"programa":Value::Null,"rdp":Value::Null});
        if let Some((uuid, vivo)) = maquina {
            l.push(match self.puente.grafico(&uuid, Some(vivo), "") {
                Ok(Ok(_)) => paso("pantalla", "bien", "La pantalla de la máquina", "La máquina la ofrece."),
                Ok(Err(_)) => paso("pantalla", "mal", "La pantalla de la máquina", "La máquina no ofrece pantalla. Páralo y vuelve a iniciarlo; si se repite, pide ayuda."),
                Err(_) => paso("pantalla", "sin", "La pantalla de la máquina", "No se ha podido comprobar."),
            });
            let t = "El programa de dentro (agente)";
            l.push(if !self.puente.hay_agentes() {
                paso("agente", "sin", t, "No se ha podido comprobar.")
            } else if self.saluda(&uuid)? {
                paso("agente", "bien", t, "Contesta: el sistema de dentro está funcionando.")
            } else {
                paso("agente", "aviso", t, "No contesta. Puede que el sistema esté arrancando o colgado, o que no lo tenga instalado. La pantalla puede funcionar igual.")
            });
            let tiene = |v| {
                res["permitidos"]
                    .as_array()
                    .is_some_and(|l| l.iter().any(|x| x == v))
            };
            if tiene("programa") {
                visores["programa"] = match self.puente.grafico(&uuid, Some(vivo), "-spice") {
                    Ok(x) => x.is_ok().into(),
                    Err(_) => Value::Null,
                };
            }
            if tiene("rdp") {
                let datos = programas::Datos { uuid, vivo };
                let saludo = timeout(
                    ESPERA_PANTALLA,
                    self.remoto(&datos, &[1, 0, 8, 0, 3, 0, 0, 0]),
                );
                visores["rdp"] = match tokio::runtime::Handle::current().block_on(saludo) {
                    Ok(Ok(x)) => x.is_ok().into(),
                    _ => Value::Null,
                };
            }
        }
        res["pasos"] = l.into();
        res["maquina"] = visores;
        Ok(sesion::json_respuesta(StatusCode::OK, res))
    }

    fn saluda(&self, uuid: &str) -> Result<bool, Error> {
        static SIGUE: AtomicBool = AtomicBool::new(true);
        let Ok(mut canal) = self.puente.agente(uuid) else {
            return Ok(false);
        };
        let sigue = || SIGUE.load(Ordering::Relaxed);
        let r = canal.pedir(
            r#"{"execute":"guest-ping"}"#,
            Instant::now() + ESPERA_AGENTE,
            &sigue,
        );
        Ok(r.is_ok_and(|x| {
            serde_json::from_slice::<Value>(&x).is_ok_and(|v| v.get("return").is_some())
        }))
    }
}
