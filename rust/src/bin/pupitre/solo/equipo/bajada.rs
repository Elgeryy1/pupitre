//! Descarga de un medio. Se puede detener y sigue por donde iba.
use super::subida::{CABEZA, cabe, reconocer};
use super::*;
use pupitre::descarga::{Error as Fallo, Salida};
use recursos::Fallo as Negativa;
use std::sync::Arc;
use tokio_util::sync::CancellationToken;
use vertido::{JUNTO, Vertido, apartar};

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
                corte,
            };
            tokio::spawn(async move {
                let res = t.salir().await;
                if t.hacer(move |t, e| t.cerrar(e, res)).await.is_err() {
                    eprintln!("No se ha podido cerrar la descarga de un medio.");
                }
            });
        }
        Ok(())
    }
}

type Aparte = Option<(crate::motor::real::Kvm, faenas::Reserva)>;
enum Fin {
    /// Qué se le dice a la persona. Lo que ha llegado no vale.
    Aviso(String),
    Detenida,
    Red,
    Interno,
}
impl From<Fallo> for Fin {
    fn from(e: Fallo) -> Self {
        match e {
            Fallo::Aviso(m) => Self::Aviso(m),
            Fallo::Red(_) => Self::Red,
        }
    }
}
impl From<Error> for Fin {
    fn from(e: Error) -> Self {
        if almacenes_portal::sin_sitio(&e.to_string()) {
            return no(SIN_SITIO);
        }
        Self::Interno
    }
}
const SIN_SITIO: &str = "No queda sitio en el servidor para ese archivo. Borra algún medio, plantilla o escritorio y pulsa «Reintentar».";
fn no(m: &str) -> Fin {
    Fin::Aviso(m.into())
}

#[derive(Clone)]
struct Tarea {
    portal: Arc<PortalSolo>,
    id: String,
    vez: u64,
    corte: CancellationToken,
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

    /// Lo que ya está escrito y confirmado.
    fn guardar(&self, e: &mut Estado, hecho: i64, tam: i64) -> Result<(), Error> {
        let suya = e.equipos.bajadas.get(&self.id);
        if suya.is_some_and(|b| b.vez == self.vez) {
            e.bd.0.execute("UPDATE medios SET recibido=?1,estado=iif(?2,'listo',estado),aviso=iif(?2,'',aviso),tocado=iif(?2,?3,tocado) WHERE id=?4 AND estado='bajando'",
                params![hecho, hecho == tam, segundos()?, self.id])?;
        }
        Ok(())
    }
    /// Se deja de esperar en cuanto se detiene la descarga.
    async fn salvo_corte<T>(&self, f: impl Future<Output = T>) -> Result<T, Fin> {
        tokio::select! {
            biased;
            () = self.corte.cancelled() => Err(Fin::Detenida),
            r = f => Ok(r),
        }
    }

    fn cerrar(&self, e: &mut Estado, res: Result<(), Fin>) -> Result<(), Error> {
        // Detenida antes de empezar (o a la vez que fallaba), no es un fallo de la descarga: se ha detenido.
        let res = match res {
            Err(Fin::Red | Fin::Interno) if self.corte.is_cancelled() => Err(Fin::Detenida),
            r => r,
        };
        let aviso = match res {
            Ok(()) => None,
            Err(Fin::Aviso(m)) => Some(m),
            Err(Fin::Detenida) => Some("Descarga detenida.".into()),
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
        let salida = tokio::task::spawn_blocking(Salida::internet);
        let salida = self
            .salvo_corte(salida)
            .await?
            .map_err(|_| Fin::Interno)??;
        self.descargar(&salida).await
    }

    async fn descargar(&self, salida: &Salida) -> Result<(), Fin> {
        for vuelta in 0..4 {
            let espera = tokio::time::sleep(Duration::from_secs(3 * vuelta));
            self.salvo_corte(espera).await?;
            match self.tramo(salida).await {
                Err(Fin::Red) => {}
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
        let abierta = self.salvo_corte(salida.abrir(&origen, recibido)).await?;
        let mut r = abierta?;
        let (desde, tam) = (r.desde, r.tam);
        let aparte = self.hacer(move |t, e| t.empezar(e, desde, tam)).await??;
        let nuevo = (desde == 0).then_some(tam);
        let parte = (desde, tam - desde);
        let mut v = Vertido::abrir(&self.portal, &volumen, parte, nuevo, aparte).await?;
        let (mut principio, mut junto) = (Vec::new(), Vec::new());
        // Detenida o cortada, lo que ha llegado se aprovecha. Si no es lo que dice ser, no.
        let fin = loop {
            let dato = match self.salvo_corte(r.trozo()).await {
                Ok(d) => d.map_err(Fin::from),
                Err(f) => Err(f),
            };
            let sigue = matches!(dato, Ok(Some(_)));
            if let Ok(Some(d)) = &dato {
                if v.por() + (junto.len() + d.len()) as i64 > tam {
                    return Err(no("Ese servidor envía más datos de los anunciados."));
                }
                // Con el principio se sabe si es lo que dice ser. Nunca se guarda más que eso sin mirarlo.
                if desde < CABEZA && principio.len() < CABEZA as usize {
                    principio.extend_from_slice(d);
                    if principio.len() as i64 >= CABEZA.min(tam) - desde {
                        let mut cabeza = principio.clone();
                        if desde > 0 {
                            cabeza = vertido::leer(&self.portal, &volumen, 0, desde).await?;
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
                v.escribir(std::mem::take(&mut junto)).await?;
                let hecho = v.por();
                self.hacer(move |t, e| {
                    if let Ok(b) = t.mia(e) {
                        b.progreso = Some((hecho, tam));
                    }
                    Ok(())
                })
                .await?;
            }
            if !sigue {
                break dato.err();
            }
        };
        let hecho = v.por();
        v.cerrar().await?;
        // Ya entero, se vuelve a mirar el principio de lo guardado antes de darlo por listo.
        if hecho == tam {
            let cabeza = vertido::leer(&self.portal, &volumen, 0, CABEZA.min(tam)).await?;
            if let Some(m) = reconocer(&tipo, &cabeza, tam) {
                return Err(no(m));
            }
        }
        self.hacer(move |t, e| t.guardar(e, hecho, tam)).await?;
        if hecho < tam {
            return Err(fin.unwrap_or(Fin::Red));
        }
        Ok(())
    }

    /// Ya se sabe cuánto ocupa: se comprueba que cabe y se aparta su archivo.
    fn empezar(&self, e: &mut Estado, desde: i64, tam: i64) -> Result<Result<Aparte, Fin>, Error> {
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
            return Ok(Ok(apartar(e, &volumen)));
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
        // Primero se olvida lo de antes: si el portal cae al rehacer el archivo, no se da por recibido lo que ya no está.
        poner(e, tam)?;
        if !e.motor.tarda() {
            e.motor.borrar_disco(&volumen)?;
            e.motor.crudo(&volumen, tam)?;
        }
        Ok(Ok(apartar(e, &volumen)))
    }
}

#[cfg(test)]
#[path = "bajada/pruebas.rs"]
mod pruebas;

#[cfg(test)]
mod lleno {
    use super::*;

    #[test]
    fn una_descarga_sin_sitio_lo_dice() {
        let e = Error::from("error: cannot allocate: No space left on device");
        assert!(matches!(Fin::from(e), Fin::Aviso(m) if m.starts_with("No queda sitio")));
        assert!(matches!(Fin::from(Error::from("otra cosa")), Fin::Interno));
    }
}
