//! Avisos sobre reservas: el recado del portal y, si hay correo, también un mensaje.
//! El correo se apunta con el propio cambio y se manda después: si falla, lo hecho vale igual.
use super::*;
use rusqlite::OptionalExtension;

/// Pasado este tiempo sin poder salir, ya no interesa.
const CADUCA: f64 = 86400.;
/// Cada cola de correos con su asunto y adónde lleva.
const COLAS: [(&str, &str, &str); 2] = [
    (
        "correos_reservas",
        "Pupitre: aviso sobre tu reserva",
        "/#reservas",
    ),
    (
        "correos_quitado",
        "Pupitre: algo ha dejado de estar disponible",
        "",
    ),
];

pub(super) fn avisar(bd: &Connection, persona: i64, ahora: f64, texto: &str) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO recados(persona,cuando,texto) VALUES(?,?,?)",
        params![persona, ahora, texto],
    )?;
    if sesion::ajuste(bd, "correo")?["servidor"]
        .as_str()
        .is_some_and(|s| !s.is_empty())
    {
        bd.execute(
            "INSERT INTO correos_reservas(persona,cuando,texto)
             SELECT id,?2,?3 FROM personas WHERE id=?1 AND correo<>'' AND activa=1",
            params![persona, ahora, texto],
        )?;
    }
    Ok(())
}

struct Envio {
    cfg: Value,
    clave: Option<String>,
    para: String,
    asunto: &'static str,
    texto: String,
}

impl PortalSolo {
    pub(crate) fn vigilar_correos(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_secs(5)).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || p.mandar_correos()).await;
                if !matches!(hecho, Ok(Ok(()))) {
                    eprintln!("No se han podido mandar los avisos por correo.");
                }
            }
        });
    }

    /// Cada uno se borra antes de mandarlo: antes perder un correo que repetirlo sin fin.
    fn mandar_correos(self: &Arc<Self>) -> Result<(), Error> {
        let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
        loop {
            let envio = self.estado()?.bd.a_la_vez(|bd| siguiente(bd, ahora))?;
            let Some(e) = envio else { return Ok(()) };
            // Fuera del bloqueo de SQLite.
            let res = correo_smtp::enviar(&e.cfg, e.clave.as_deref(), &e.para, e.asunto, &e.texto);
            self.resultado_correo(&res);
        }
    }
}

fn siguiente(bd: &Connection, ahora: f64) -> Result<Option<Envio>, Error> {
    for (tabla, asunto, camino) in COLAS {
        bd.execute(
            &format!("DELETE FROM {tabla} WHERE cuando<?"),
            [ahora - CADUCA],
        )?;
        let fila: Option<(i64, String, String)> = bd
            .query_row(
                &format!(
                    "SELECT c.id,p.correo,c.texto FROM {tabla} c
                     JOIN personas p ON p.id=c.persona ORDER BY c.id LIMIT 1"
                ),
                [],
                |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
            )
            .optional()?;
        let Some((id, para, texto)) = fila else {
            continue;
        };
        bd.execute(&format!("DELETE FROM {tabla} WHERE id=?"), [id])?;
        let cfg = sesion::ajuste(bd, "correo")?;
        let clave = if cfg["usuario"].as_str().is_some_and(|s| !s.is_empty()) {
            configuracion_acceso::secreto(bd, "correo")?
        } else {
            None
        };
        let sitio = sesion::ajuste(bd, "direccion")?;
        let pie = sitio
            .as_str()
            .filter(|s| !s.is_empty())
            .map_or_else(String::new, |s| format!("\n\n{s}{camino}"));
        return Ok(Some(Envio {
            cfg,
            clave,
            para,
            asunto,
            texto: format!("{texto}{pie}"),
        }));
    }
    Ok(None)
}
