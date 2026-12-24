//! Descarga de un medio. Se puede detener y sigue por donde iba.
use super::subida::{CABEZA, cabe, reconocer};
use super::*;
use pupitre::descarga::{Error as Fallo, Salida};
use recursos::Fallo as Negativa;
use std::sync::Arc;
use tokio_util::sync::CancellationToken;

const JUNTO: usize = 1 << 20;

pub(in crate::solo) struct Bajada {
    pub corte: CancellationToken,
    pub progreso: Option<(i64, i64)>,
    /// Distingue esta descarga de otra posterior del mismo medio.
    vez: u64,
}

impl PortalSolo {
    /// Empieza lo que está apuntado y nadie está bajando.
    pub(in crate::solo) fn lanzar_bajadas(self: &Arc<Self>, e: &mut Estado) -> Result<(), Error> {
        let ids =
            e.bd.0
                .prepare("SELECT id FROM medios WHERE estado='bajando'")?
                .query_map([], |f| f.get(0))?
                .collect::<rusqlite::Result<Vec<String>>>()?;
        for id in ids {
            if e.equipos.bajadas.contains_key(&id) {
                continue;
            }
            e.equipos.vez += 1;
            let (vez, corte) = (e.equipos.vez, CancellationToken::new());
            e.equipos.bajadas.insert(
                id.clone(),
                Bajada {
                    corte: corte.clone(),
                    progreso: None,
                    vez,
                },
            );
            let t = Tarea {
                portal: self.clone(),
                id,
                vez,
            };
            tokio::spawn(async move {
                let res = tokio::select! {
                    r = t.salir() => r,
                    () = corte.cancelled() => Err(Fin::Aviso("Descarga detenida.".into(), true)),
                };
                if t.hacer(move |t, e| t.cerrar(e, res)).await.is_err() {
                    eprintln!("No se ha podido cerrar la descarga de un medio.");
                }
            });
        }
        Ok(())
    }
}

enum Fin {
    /// Qué se le dice a la persona y si vale lo que ha llegado hasta ahora.
    Aviso(String, bool),
    Red,
    Interno,
}
impl From<Fallo> for Fin {
    fn from(e: Fallo) -> Self {
        match e {
            Fallo::Aviso(m) => Self::Aviso(m, false),
            Fallo::Red(_) => Self::Red,
        }
    }
}
impl From<Error> for Fin {
    fn from(_: Error) -> Self {
        Self::Interno
    }
}
fn no(m: &str) -> Fin {
    Fin::Aviso(m.into(), false)
}

#[derive(Clone)]
struct Tarea {
    portal: Arc<PortalSolo>,
    id: String,
    vez: u64,
}
impl Tarea {
    async fn hacer<T: Send + 'static>(
        &self,
        f: impl FnOnce(&Self, &mut Estado) -> Result<T, Error> + Send + 'static,
    ) -> Result<T, Error> {
        let t = self.clone();
        tokio::task::spawn_blocking(move || f(&t, &mut *t.portal.estado()?)).await?
    }

    fn mia<'a>(&self, e: &'a mut Estado) -> Result<&'a mut Bajada, Error> {
        e.equipos
            .bajadas
            .get_mut(&self.id)
            .filter(|b| b.vez == self.vez && !b.corte.is_cancelled())
            .ok_or_else(|| "La descarga ya no está en marcha.".into())
    }

    fn guardar(&self, e: &mut Estado) -> Result<(), Error> {
        if let Some((hecho, _)) = e
            .equipos
            .bajadas
            .get(&self.id)
            .filter(|b| b.vez == self.vez)
            .and_then(|b| b.progreso)
        {
            e.bd.0.execute(
                "UPDATE medios SET recibido=? WHERE id=? AND estado='bajando'",
                params![hecho, self.id],
            )?;
        }
        Ok(())
    }

    fn cerrar(&self, e: &mut Estado, res: Result<(), Fin>) -> Result<(), Error> {
        let aviso = match res {
            Ok(()) => None,
            Err(Fin::Aviso(m, vale)) => {
                if vale {
                    self.guardar(e)?;
                }
                Some(m)
            }
            Err(_) => Some(
                "No se ha podido descargar. Comprueba la dirección y pulsa «Reintentar».".into(),
            ),
        };
        if e.equipos
            .bajadas
            .get(&self.id)
            .is_some_and(|b| b.vez == self.vez)
        {
            e.equipos.bajadas.remove(&self.id);
        }
        if let Some(m) = aviso {
            e.bd.0.execute(
                "UPDATE medios SET estado='error',aviso=?,tocado=? WHERE id=? AND estado='bajando'",
                params![m, segundos()?, self.id],
            )?;
        }
        Ok(())
    }

    async fn salir(&self) -> Result<(), Fin> {
        // Lee los certificados del sistema.
        let salida = tokio::task::spawn_blocking(Salida::internet)
            .await
            .map_err(|_| Fin::Interno)??;
        self.descargar(&salida).await
    }

    async fn descargar(&self, salida: &Salida) -> Result<(), Fin> {
        for vuelta in 0..4 {
            tokio::time::sleep(Duration::from_secs(3 * vuelta)).await;
            match self.tramo(salida).await {
                Err(Fin::Red) => self.hacer(Self::guardar).await?,
                r => return r,
            }
        }
        Err(Fin::Red)
    }

    async fn tramo(&self, salida: &Salida) -> Result<(), Fin> {
        let (origen, tipo, volumen, recibido) = self
            .hacer(|t, e| {
                t.mia(e)?.progreso = None;
                Ok(e.bd.0.query_row(
                    "SELECT origen,tipo,volumen,recibido FROM medios WHERE id=?",
                    [&t.id],
                    |f| {
                        Ok((
                            f.get::<_, String>(0)?,
                            f.get::<_, String>(1)?,
                            f.get::<_, String>(2)?,
                            f.get::<_, i64>(3)?,
                        ))
                    },
                )?)
            })
            .await?;
        let mut r = salida.abrir(&origen, recibido).await?;
        let (desde, tam) = (r.desde, r.tam);
        self.hacer(move |t, e| t.empezar(e, desde, tam)).await??;
        let (mut hecho, mut principio, mut junto) = (desde, Vec::new(), Vec::new());
        loop {
            let dato = r.trozo().await;
            let sigue = matches!(dato, Ok(Some(_)));
            if let Ok(Some(d)) = &dato {
                if hecho + (junto.len() + d.len()) as i64 > tam {
                    return Err(no("Ese servidor envía más datos de los anunciados."));
                }
                // Con el principio se sabe si es lo que dice ser. Nunca se guarda más que eso sin mirarlo.
                if desde < CABEZA && principio.len() < CABEZA as usize {
                    principio.extend_from_slice(d);
                    if principio.len() as i64 >= CABEZA.min(tam) - desde {
                        let mut cabeza = principio.clone();
                        if desde > 0 {
                            let v = volumen.clone();
                            cabeza = self.hacer(move |_, e| e.motor.leer(&v, 0, desde)).await?;
                            cabeza.extend_from_slice(&principio);
                        }
                        principio.resize(CABEZA as usize, 0);
                        if let Some(m) = reconocer(&tipo, &cabeza, tam) {
                            return Err(no(m));
                        }
                    }
                }
                junto.extend_from_slice(d);
            }
            if junto.len() >= JUNTO || !sigue && !junto.is_empty() {
                let (d, v, n) = (std::mem::take(&mut junto), volumen.clone(), hecho);
                hecho += d.len() as i64;
                self.hacer(move |t, e| {
                    t.mia(e)?;
                    e.motor.escribir(&v, n, &d)?;
                    t.mia(e)?.progreso = Some((n + d.len() as i64, tam));
                    Ok(())
                })
                .await?;
            }
            if !sigue {
                dato?;
                break;
            }
        }
        if hecho < tam {
            return Err(Fin::Red);
        }
        self.hacer(move |t, e| {
            t.mia(e)?;
            let cabeza = e.motor.leer(&volumen, 0, CABEZA.min(tam))?;
            if let Some(m) = reconocer(&tipo, &cabeza, tam) {
                return Ok(Err(no(m)));
            }
            e.bd.0.execute("UPDATE medios SET recibido=?1,estado='listo',aviso='',tocado=?2 WHERE id=?3 AND estado='bajando'",
                params![tam, segundos()?, t.id])?;
            Ok(Ok(()))
        })
        .await??;
        Ok(())
    }

    /// Ya se sabe cuánto ocupa: se comprueba que cabe y se prepara su sitio.
    fn empezar(&self, e: &mut Estado, desde: i64, tam: i64) -> Result<Result<(), Fin>, Error> {
        self.mia(e)?;
        let (tipo, volumen, antes, recibido): (String, String, i64, i64) = e.bd.0.query_row(
            "SELECT tipo,volumen,tam,recibido FROM medios WHERE id=?",
            [&self.id],
            |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?)),
        )?;
        let poner = |e: &Estado, tam: i64| -> Result<(), Error> {
            e.bd.0.execute(
                "UPDATE medios SET tam=?,recibido=0 WHERE id=? AND estado='bajando'",
                params![tam, self.id],
            )?;
            Ok(())
        };
        if desde > 0 {
            if tam != antes {
                poner(e, 0)?;
                return Ok(Err(no(
                    "El archivo ha cambiado en su servidor. Pulsa «Reintentar» para empezar de nuevo.",
                )));
            }
            return Ok(Ok(()));
        }
        if let Some(m) = reconocer(&tipo, b"", tam) {
            return Ok(Err(no(m)));
        }
        match cabe(&e.bd.0, &e.motor, tam, antes - recibido) {
            Ok(()) => {}
            Err(Negativa::Aviso(_, m)) => return Ok(Err(no(&m))),
            Err(Negativa::Interno(f)) => return Err(f),
            Err(Negativa::Hecho(_)) => return Err("Respuesta inesperada.".into()),
        }
        e.motor.borrar_disco(&volumen)?;
        e.motor.crudo(&volumen, tam)?;
        poner(e, tam)?;
        Ok(Ok(()))
    }
}

#[cfg(test)]
#[path = "bajada/pruebas.rs"]
mod pruebas;
