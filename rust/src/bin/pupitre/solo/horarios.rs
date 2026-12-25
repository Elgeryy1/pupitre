//! Horarios de encendido y parada, y final de lo que se queda sin reserva.
use super::*;
use chrono::Local;
use escritorios::ordenar;
use pupitre::horarios::{Error as Fallo, Horarios, Orden, Servicio};
use sesion::consultas::horarios_de;

pub(super) fn ruta(metodo: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    Some(match (metodo, camino) {
        (&Method::POST, ["festivos"]) => Ruta::nueva(Rol::Admin, |c| resolver(festivos(c))),
        (&Method::POST, ["horarios"]) => Ruta::nueva(Rol::Docente, |c| resolver(poner(c))),
        (&Method::POST, ["horarios", n]) if numero(n) => {
            Ruta::nueva(Rol::Docente, |c| resolver(poner(c)))
        }
        (&Method::DELETE, ["horarios", n]) if numero(n) => {
            Ruta::nueva(Rol::Docente, |c| resolver(borrar(c)))
        }
        (&Method::POST, ["horarios", n, "saltar"]) if numero(n) => {
            Ruta::nueva(Rol::Docente, |c| resolver(saltar(c)))
        }
        (&Method::POST, ["horarios", n, "dueno"]) if numero(n) => {
            Ruta::nueva(Rol::Gestor, |c| resolver(pasar_a(c)))
        }
        _ => return None,
    })
}

fn resolver(r: Result<Cambio, Fallo>) -> Result<Cambio, Error> {
    match r {
        Ok(c) => Ok(c),
        Err(Fallo::Problema(m, codigo)) => Ok(Cambio::fallo(StatusCode::from_u16(codigo)?, &m)),
        Err(Fallo::Base(e)) => Err(e.into()),
        Err(Fallo::Datos(e)) => Err(e.into()),
    }
}
/// Solo faltaría si la ruta no lo lleva. Ningún horario tiene el cero.
fn numero(c: &Contexto<'_>) -> i64 {
    c.camino.get(1).and_then(|n| n.parse().ok()).unwrap_or(0)
}

fn festivos(c: &mut Contexto<'_>) -> Result<Cambio, Fallo> {
    Horarios::nuevo(c.bd).poner_festivos(&c.datos["fechas"])?;
    Ok(Cambio::bien("Cambia los días sin horarios"))
}

fn poner(c: &mut Contexto<'_>) -> Result<Cambio, Fallo> {
    let id = (c.camino.len() > 1).then(|| numero(c));
    let Ok(antes) = tandas::minutos(c.datos) else {
        return Err(Fallo::Problema("Revisa cuándo se inician.".into(), 400));
    };
    let id = horarios_de(c.bd).poner(c.persona, c.datos, id, Local::now().naive_local())?;
    if let Some(m) = antes {
        tandas::pedir(c.bd, "horario", id, m)?;
    }
    let nombre = c.datos["nombre"].as_str().unwrap_or_default();
    Ok(Cambio::bien(&format!("Guarda el horario «{nombre}»")))
}

fn borrar(c: &mut Contexto<'_>) -> Result<Cambio, Fallo> {
    let x = horarios_de(c.bd).ver(c.persona, numero(c))?;
    c.bd.execute("DELETE FROM horarios WHERE id=?", [x.id])?;
    Ok(Cambio::bien(&format!("Elimina el horario «{}»", x.nombre)))
}

fn saltar(c: &mut Contexto<'_>) -> Result<Cambio, Fallo> {
    let x = horarios_de(c.bd).ver(c.persona, numero(c))?;
    let (dia, texto) = if c.datos["saltar"] == false {
        (String::new(), "hoy sí")
    } else {
        (Local::now().date_naive().to_string(), "hoy no")
    };
    c.bd.execute(
        "UPDATE horarios SET saltar=? WHERE id=?",
        params![dia, x.id],
    )?;
    Ok(Cambio::bien(&format!("Horario «{}»: {texto}", x.nombre)))
}

fn pasar_a(c: &mut Contexto<'_>) -> Result<Cambio, Fallo> {
    let h = horarios_de(c.bd);
    let x = h.ver(c.persona, numero(c))?;
    let (q, _) = h.pasar_a(c.persona, x.id, &c.datos["persona"])?;
    let usuario: String =
        c.bd.query_row("SELECT usuario FROM personas WHERE id=?", [q.id], |r| {
            r.get(0)
        })?;
    Ok(Cambio::bien(&format!(
        "Pasa el horario «{}» a {usuario}",
        x.nombre
    )))
}

/// El portal actúa por su cuenta: los límites son los del dueño del escritorio.
pub(super) struct Reloj<'a> {
    pub bd: &'a rusqlite::Transaction<'a>,
    pub motor: &'a mut dyn Motor,
    pub ahora: f64,
}
impl Reloj<'_> {
    /// Por qué un examen no deja tocarlo, si está en uno.
    pub(super) fn examen(&self, id: &str) -> Option<String> {
        use rusqlite::OptionalExtension;
        self
            .bd
            .query_row(
                "SELECT x.titulo FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.escritorio=? AND u.fase<>'hecho'",
                [id],
                |r| r.get::<_, String>(0),
            )
            .optional()
            // Si no se puede saber, no se para.
            .unwrap_or_else(|_| Some(String::new()))
            .map(|t| format!("Está en el examen «{t}»."))
    }
    /// Si falla, no deja nada a medias en la base: lo demás del turno puede seguir.
    pub(super) fn hacer(&mut self, id: &str, orden: Orden) -> Result<Option<String>, Error> {
        self.bd.execute_batch("SAVEPOINT orden")?;
        let r = self.dar(id, orden);
        if r.is_err() {
            self.bd.execute_batch("ROLLBACK TO orden")?;
        }
        self.bd.execute_batch("RELEASE orden")?;
        r
    }

    fn dar(&mut self, id: &str, orden: Orden) -> Result<Option<String>, Error> {
        let (estado, dueno): (String, i64) = self.bd.query_row(
            "SELECT estado,dueno FROM escritorios WHERE id=?",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )?;
        if orden == Orden::Encender
            && let Some(m) = encendido::mantenimiento(self.bd, dueno)?
        {
            return Ok(Some(m));
        }
        let portal = Persona {
            id: 0,
            rol: Rol::Admin,
            categoria: String::new(),
        };
        let mut c = Contexto {
            bd: self.bd,
            persona: &portal,
            datos: &Value::Null,
            uri: &hyper::Uri::default(),
            camino: &["escritorios", id],
            ahora: self.ahora,
            huella: "",
            ip: std::net::Ipv4Addr::LOCALHOST.into(),
            seguro: false,
            ficha_https: None,
            fallo_correo: 0.,
            motor: &mut *self.motor,
            equipos: &mut Equipos::default(),
            aula: &mut Default::default(),
            temporales: &[],
            moviendo: &[],
        };
        if orden == Orden::Encender {
            return encendido::iniciar(&mut c, id);
        }
        ordenar(&mut c, "apagar", &estado, "", "")?;
        Ok(None)
    }

    /// Falso si se ha intentado y no ha salido: quien llama no lo da por parado.
    pub(super) fn parar(&mut self, id: &str, causa: &str, motivo: &str) -> Result<bool, Error> {
        if self.sin_paradas(id).is_none() {
            paradas::pedir(self.bd, id, causa, None, motivo)?;
            if let Err(e) = self.hacer(id, Orden::Apagar) {
                paradas::olvidar(self.bd, id)?;
                eprintln!("No se ha podido parar el escritorio {id}: {e}");
                return Ok(false);
            }
            self.bd.execute(
                // Con libvirt tarda en parar: el porqué se apunta ya y se conserva al verlo parado.
                "UPDATE escritorios SET aviso=? WHERE id=? AND estado IN('apagado','error','apagando')",
                [motivo, id],
            )?;
        }
        Ok(true)
    }

    /// Para lo que se ha quedado sin reserva o estorba a una clase que la tiene.
    /// Donde hay alguien, no se para.
    fn terminar(&mut self, aula: &directo::Aula) -> Result<(), Error> {
        for (id, nombre) in reservas::vencidos(self.bd, self.ahora)? {
            let motivo = format!("Ha terminado la reserva de «{nombre}».");
            self.parar(&id, "reserva", &motivo)?;
        }
        for (id, causa, motivo) in reservas::vencidas(self.bd, self.ahora)? {
            self.parar(&id, causa, motivo)?;
        }
        let protegido = |id: &str| Ok(aula.mirando(id)? > 0 || self.sin_paradas(id).is_some());
        for id in reservas::estorban(self.bd, self.ahora, protegido)? {
            self.parar(
                &id,
                "memoria",
                "Se ha parado para dejar memoria a una clase con reserva.",
            )?;
        }
        Ok(())
    }
}
impl Servicio for Reloj<'_> {
    // Aquí cada orden termina antes de empezar la siguiente. Lo que está a medias lo dice su estado.
    fn ocupado(&self, _: &str) -> bool {
        false
    }
    fn sin_paradas(&self, id: &str) -> Option<String> {
        self.examen(id).or_else(|| {
            // La clase que empieza por tandas no se para con el horario o la reserva de la anterior.
            match tandas::protegidos(self.bd, self.ahora) {
                Ok(l) => l
                    .iter()
                    .any(|x| x == id)
                    .then(|| "Lo va a usar la clase que empieza.".into()),
                Err(_) => Some("No se puede saber si lo va a usar otra clase.".into()),
            }
        })
    }
    fn ejecutar(&mut self, id: &str, orden: Orden) -> Result<(), String> {
        if orden == Orden::Apagar && self.sin_paradas(id).is_none() {
            paradas::pedir(self.bd, id, "horario", None, "")
                .map_err(|_| "No se ha podido completar la operación.")?;
        }
        match self.hacer(id, orden) {
            Ok(None) => Ok(()),
            Ok(Some(m)) => Err(m),
            Err(_) => {
                if orden == Orden::Apagar {
                    let _ = paradas::olvidar(self.bd, id);
                }
                Err("No se ha podido completar la operación.".into())
            }
        }
    }
}

fn turno(estado: &mut Estado) -> Result<(), Error> {
    let Estado {
        bd,
        motor,
        insistir,
        aula,
        ..
    } = estado;
    let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
    // Las copias solo sustituyen a los originales si se confirma SQLite.
    let mut copia = motor.clone();
    let pendientes = bd.a_la_vez(|bd| aplicar(bd, &mut copia, aula, insistir.clone(), ahora))?;
    *motor = copia;
    *insistir = pendientes;
    Ok(())
}

/// Todo lo que toca en ese instante: tandas, horarios y reservas.
pub(super) fn aplicar(
    bd: &rusqlite::Transaction<'_>,
    motor: &mut dyn Motor,
    aula: &directo::Aula,
    insistir: pupitre::horarios::Insistir,
    ahora: f64,
) -> Result<pupitre::horarios::Insistir, Error> {
    let hoy = chrono::TimeZone::timestamp_opt(&Local, ahora as i64, 0)
        .earliest()
        .ok_or("La hora del servidor no es válida.")?
        .naive_local();
    let mut s = Reloj { bd, motor, ahora };
    let mut h = horarios_de(bd);
    h.insistir = insistir;
    // Antes, para que lo que va por tandas no se inicie además de golpe.
    tandas::pasar(&mut s, hoy)?;
    h.aparte = tandas::aparte(bd)?;
    h.pasar(&mut s, hoy)
        .map_err(|_| "No se han podido aplicar los horarios.")?;
    s.terminar(aula)?;
    Ok(h.insistir)
}

pub(super) fn limpiar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    redes::limpiar(bd)?;
    graficas::limpiar(bd)?;
    recursos::limpiar(bd, ahora)?;
    aula::limpiar(bd, ahora)?;
    tareas::revisar(bd, ahora)?;
    Horarios::nuevo(bd)
        .limpiar()
        .map_err(|_| "No se han podido limpiar los horarios.".into())
}

/// Para lo que tenga en marcha una cuenta desactivada. De las bajas se ocupa `bajas`.
fn parar_inactivas(Estado { bd, motor, .. }: &mut Estado) -> Result<(), Error> {
    let l = bd
        .0
        .prepare(
            "SELECT e.id FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE p.activa=0 AND e.estado IN('listo','arrancando')
            AND NOT EXISTS(SELECT 1 FROM bajas WHERE tipo='persona' AND clave=CAST(p.id AS TEXT))",
        )?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    if l.is_empty() {
        return Ok(());
    }
    let ahora = segundos()?;
    let mut copia = motor.clone();
    bd.a_la_vez(|bd| {
        let motor = &mut copia;
        let mut s = Reloj { bd, motor, ahora };
        for id in &l {
            paradas::pedir(s.bd, id, "cuenta", None, "")?;
            if let Err(e) = s.hacer(id, Orden::Apagar) {
                eprintln!(
                    "No se ha podido parar el escritorio {id} de una cuenta desactivada: {e}"
                );
            }
        }
        Ok(())
    })?;
    *motor = copia;
    Ok(())
}

impl PortalSolo {
    pub(crate) fn vigilar_reloj(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(5)).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || {
                    let mut estado = p.estado()?;
                    let hecho = turno(&mut estado).and(parar_inactivas(&mut estado));
                    servidor::pasar(&mut estado.bd);
                    hecho
                })
                .await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se han podido revisar los horarios y las reservas.");
                }
            }
        });
    }
}
