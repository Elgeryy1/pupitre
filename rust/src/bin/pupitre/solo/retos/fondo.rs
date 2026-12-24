//! Deja el código de cada persona en su máquina cuando está en marcha. El portal no se retiene mientras habla con ella.
use super::*;
use invitado::{Falla, Invitado};
use std::sync::atomic::AtomicBool;

const PASO: Duration = Duration::from_secs(3);
/// Lo que se espera antes de volver a intentarlo en la misma.
const OTRA_VEZ: f64 = 15.;
const A_LA_VEZ: i64 = 8;

struct Pendiente {
    apertura: String,
    persona: i64,
    uuid: String,
    windows: bool,
    generacion: i64,
    codigo: String,
    guion: String,
}

/// Las máquinas en marcha que aún no tienen su código, o que se han restaurado desde que se les puso.
fn pendientes(bd: &Connection, ahora: f64) -> Result<Vec<Pendiente>, Error> {
    let Some(secreto) = secreto(bd)? else {
        return Ok(vec![]);
    };
    let filas = bd
        .prepare(
            "SELECT j.apertura,j.persona,e.uuid,e.so LIKE 'win%',e.generacion,json_extract(a.foto,'$.preparar')
             FROM reto_jugadores j JOIN reto_aperturas a ON a.id=j.apertura AND a.abierta JOIN escritorios e ON e.id=j.escritorio AND e.dueno=j.persona
             WHERE e.estado='listo' AND (j.colocado IS NULL OR j.generacion<>e.generacion) AND j.probado<?-? ORDER BY j.probado LIMIT ?",
        )?
        .query_map(params![ahora, OTRA_VEZ, A_LA_VEZ], |f| {
            Ok(Pendiente {
                apertura: f.get(0)?,
                persona: f.get(1)?,
                uuid: f.get(2)?,
                windows: f.get(3)?,
                generacion: f.get(4)?,
                codigo: String::new(),
                guion: f.get(5)?,
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut l = vec![];
    for mut p in filas {
        bd.execute(
            "UPDATE reto_jugadores SET probado=? WHERE apertura=? AND persona=?",
            params![ahora, p.apertura, p.persona],
        )?;
        p.codigo = codigo(&secreto, &p.apertura, p.persona);
        l.push(p);
    }
    Ok(l)
}

impl PortalSolo {
    pub(crate) fn vigilar_retos(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            loop {
                tokio::time::sleep(PASO).await;
                let Some(p) = portal.upgrade() else { break };
                if let Ok(Err(e)) = tokio::task::spawn_blocking(move || p.colocar_codigos()).await {
                    eprintln!("No se han podido dejar los códigos de los retos: {e}");
                }
            }
        });
    }

    fn colocar_codigos(&self) -> Result<(), Error> {
        let l = {
            let mut estado = self.estado()?;
            let ahora = segundos()?;
            estado.bd.a_la_vez(|bd| pendientes(bd, ahora))?
        };
        for p in l {
            let aviso = self.colocar_uno(&p);
            let mut estado = self.estado()?;
            let ahora = segundos()?;
            estado.bd.a_la_vez(|bd| {
                bd.execute(
                    "UPDATE reto_jugadores SET colocado=iif(?1='',?2,NULL),generacion=?3,aviso=?1 WHERE apertura=?4 AND persona=?5",
                    params![aviso, ahora, p.generacion, p.apertura, p.persona],
                )?;
                Ok(())
            })?;
        }
        Ok(())
    }

    /// Vacío si ha ido bien. Lo que conteste la máquina no se enseña: es hostil.
    fn colocar_uno(&self, p: &Pendiente) -> String {
        if p.windows {
            return "Los retos solo preparan máquinas Linux.".into();
        }
        let sigue = AtomicBool::new(false);
        let r = self.puente.agente(&p.uuid).and_then(|canal| {
            let mut x = Invitado::nuevo(canal, false, &sigue);
            x.sh_con_tope(&p.guion, std::slice::from_ref(&p.codigo), 30, 35)
        });
        match r {
            Ok(Ok((0, _))) => String::new(),
            Ok(_) => {
                "La preparación del reto ha fallado en este escritorio. Avisa a tu docente.".into()
            }
            Err(Falla::Mudo(_)) => "El escritorio aún no responde. Se volverá a intentar.".into(),
            Err(_) => "No se ha podido preparar el escritorio. Se volverá a intentar.".into(),
        }
    }
}
