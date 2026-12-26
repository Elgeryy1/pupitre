//! Quien cuida los discos: de uno en uno. Nada se hace con la máquina encendida y todo se vuelve a mirar mientras dura.
//! Lo pedido a mano deja el escritorio «copiando», como las demás copias, hasta que acaba. El repaso de noche no lo cierra:
//! si alguien lo quiere iniciar, se deja.
use super::{
    qemu::{Dejado, Estado as Sale, Mala, Seguir, cabecera, compactar, comprobar, reparar},
    *,
};
use crate::solo::motor::{GIB, Motor, de_fabrica};
use chrono::{Local, NaiveTime, TimeDelta, TimeZone};
use rusqlite::Transaction;
use std::{
    fs::File,
    os::unix::fs::{DirBuilderExt, MetadataExt},
    path::{Path, PathBuf},
    sync::Weak,
    thread,
    time::{Duration, Instant},
};

pub(super) const CARPETA: &str = "cuidado-discos";
/// Lo que ha de sobrar donde se trabaja, además de las copias.
const HOLGURA: u64 = 1 << 30;
/// Ganar menos no merece cambiar un disco.
const GANANCIA: i64 = 512 << 20;
const SEMANA: f64 = 6. * 86400.;
const TOPE: Duration = Duration::from_secs(2 * 3600);
const SIN_SITIO_AL_GUARDAR: &str = "No queda sitio para guardar el disco nuevo. Vacía la papelera o borra algo y vuelve a intentarlo.";
const NO_MERECE: &str = "No merece la pena compactarlo: se ganaría muy poco.";

/// Solo en las pruebas: parar o matar el portal en un punto.
fn hito(nombre: &str, seguir: &mut Seguir<'_>) -> Result<(), Error> {
    if cfg!(debug_assertions)
        && let Some(carpeta) = std::env::var_os("VDI_PRUEBA_DISCOS_PASO").map(PathBuf::from)
    {
        if carpeta.join(format!("{nombre}.caida")).exists() {
            std::process::abort();
        }
        let para = carpeta.join(format!("{nombre}.para"));
        while para.exists() {
            File::create(carpeta.join(format!("{nombre}.llega")))?;
            seguir()?;
            thread::sleep(Duration::from_millis(50));
        }
    }
    Ok(())
}
fn prueba(nombre: &str) -> Option<i64> {
    let v = cfg!(debug_assertions).then(|| std::env::var(nombre).ok())?;
    v?.parse().ok()
}
fn dejado(porque: &str) -> Error {
    Box::new(Dejado(match porque {
        "uso" => "Se ha dejado: alguien necesita el escritorio.",
        "copia" => "Se ha dejado: hay una copia de seguridad en marcha.",
        "examen" => "Se ha dejado: hay un examen.",
        "turno" => "Se ha dejado: había otra copia de discos esperando.",
        _ => "Se ha dejado: ha acabado la hora del repaso.",
    }))
}
fn hay_examen(bd: &Connection, ahora: f64) -> Result<bool, Error> {
    Ok(bd
        .prepare("SELECT 1 FROM examenes WHERE estado IN('marcha','cerrando') OR estado='programado' AND empieza<?")?
        .exists([ahora + 7200.])?)
}
/// Cuándo empezó y cuándo acaba el repaso de ahora. `None` fuera de su hora.
fn ventana(x: &Value, ahora: f64) -> Option<(f64, f64)> {
    let hora = NaiveTime::parse_from_str(x["hora"].as_str()?, "%H:%M").ok()?;
    let horas = x["horas"].as_i64()?;
    let ya = Local.timestamp_opt(ahora as i64, 0).single()?.naive_local();
    let mut desde = ya.date().and_time(hora);
    if desde > ya {
        desde -= TimeDelta::days(1);
    }
    let desde = Local.from_local_datetime(&desde).earliest()?.timestamp() as f64;
    let hasta = desde + 3600. * horas as f64;
    (ahora < hasta).then_some((desde, hasta))
}

#[derive(Clone)]
struct Tarea {
    id: String,
    cual: i64,
    /// «comprobar», «compactar», «reparar», «soltar» o «repaso».
    que: String,
    /// El repaso: cuándo acaba y si además compacta.
    noche: Option<(f64, bool)>,
    /// El disco es de una plantilla y no de un escritorio.
    plantilla: bool,
}
impl Tarea {
    /// Si mientras se hace no se puede usar el escritorio.
    fn cierra(&self) -> bool {
        self.noche.is_none() && !self.plantilla
    }
    /// Dónde se apunta y con qué columna.
    fn tabla(&self) -> (&'static str, &'static str) {
        if self.plantilla {
            ("cuidado_plantillas", "plantilla")
        } else {
            ("cuidado_discos", "escritorio")
        }
    }
    /// Si en ese estado se puede trabajar con su disco.
    fn quieto(&self, estado: &str) -> bool {
        if self.plantilla {
            estado == "lista"
        } else {
            matches!(estado, "apagado" | "error")
        }
    }
}

struct Ficha {
    uuid: String,
    nombre: String,
    dueno: String,
    estado: String,
    volumen: String,
    generacion: i64,
}

/// Lo apartado mientras dura. Al soltarse, el escritorio vuelve a como estaba.
struct Apartado<'a> {
    p: &'a PortalSolo,
    t: Tarea,
    antes: Option<String>,
    carpeta: PathBuf,
    _disco: discos::Reserva,
    _maquina: Option<faenas::Reserva>,
}
impl Drop for Apartado<'_> {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.carpeta);
        let maquina = self._maquina.take();
        let hecho = self.p.estado().and_then(|mut e| {
            let hecho = e.bd.a_la_vez(|bd| {
                let (tabla, clave) = self.t.tabla();
                if let Some(antes) = &self.antes {
                    bd.execute(
                        "UPDATE escritorios SET estado=? WHERE id=? AND estado='copiando'",
                        [antes, &self.t.id],
                    )?;
                }
                bd.execute(
                    &format!("UPDATE {tabla} SET haciendo='' WHERE {clave}=? AND cual=?"),
                    params![self.t.id, self.t.cual],
                )?;
                Ok(())
            });
            // Antes que el portal: quien lo vea apagado ya puede encenderlo.
            drop(maquina);
            hecho
        });
        if hecho.is_err() {
            eprintln!("No se ha podido soltar un disco que se estaba cuidando.");
        }
    }
}

fn ficha(bd: &Connection, t: &Tarea) -> Result<Option<Ficha>, Error> {
    let sql = if t.plantilla {
        "SELECT '',t.nombre,coalesce(p.nombre,'el portal'),t.estado,t.volumen,t.version
         FROM plantillas t LEFT JOIN personas p ON p.id=t.dueno WHERE t.id=?1 AND ?2=1"
    } else {
        "SELECT e.uuid,e.nombre,p.nombre,e.estado,CASE ?2 WHEN 1 THEN e.volumen ELSE e.disco2 END,e.generacion
         FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?1"
    };
    Ok(bd
        .query_row(sql, params![t.id, t.cual], |r| {
            Ok(Ficha {
                uuid: r.get(0)?,
                nombre: r.get(1)?,
                dueno: r.get(2)?,
                estado: r.get(3)?,
                volumen: r.get(4)?,
                generacion: r.get(5)?,
            })
        })
        .optional()?)
}
/// Apunta cómo ha quedado. Con `resultado` vacío se conserva el que había.
fn apuntar_disco(
    bd: &Connection,
    t: &Tarea,
    generacion: i64,
    resultado: &str,
    nota: &str,
    comprobado: Option<f64>,
) -> Result<(), Error> {
    let (tabla, clave) = t.tabla();
    bd.execute(
        &format!(
            "INSERT INTO {tabla}({clave},cual,generacion,resultado,nota,comprobado) VALUES(?1,?2,?3,?4,?5,coalesce(?6,0))
             ON CONFLICT({clave},cual) DO UPDATE SET nota=?5,comprobado=coalesce(?6,comprobado),
             resultado=CASE WHEN ?4<>'' THEN ?4 WHEN generacion=?3 THEN resultado ELSE '' END,
             previsto=CASE WHEN generacion=?3 THEN previsto ELSE -1 END,
             suelto_previsto=CASE WHEN generacion=?3 THEN suelto_previsto ELSE -1 END,generacion=?3"
        ),
        params![t.id, t.cual, generacion, resultado, nota, comprobado],
    )?;
    Ok(())
}
fn anotar(bd: &Connection, ahora: f64, que: &str) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO registro(cuando,quien,que) VALUES(?,'El portal',?)",
        params![ahora, que],
    )?;
    Ok(())
}
pub(super) fn referencias(bd: &Connection, volumen: &str) -> Result<i64, Error> {
    let sql = format!(
        "SELECT count(*) FROM ({}) WHERE volumen=?",
        motor::REFERENCIAS
    );
    Ok(bd.query_row(&sql, [volumen], |r| r.get(0))?)
}

impl PortalSolo {
    pub(crate) fn vigilar_discos(self: &Arc<Self>) {
        let portal: Weak<Self> = Arc::downgrade(self);
        let cada = Duration::from_millis(prueba("VDI_PRUEBA_DISCOS_MS").unwrap_or(30_000) as u64);
        thread::spawn(move || {
            let mut mirado = Instant::now();
            loop {
                thread::sleep(Duration::from_millis(250));
                let Some(p) = portal.upgrade() else { break };
                let noche = mirado.elapsed() >= cada;
                if noche {
                    mirado = Instant::now();
                }
                let hecho = p.pendiente(noche).and_then(|t| match t {
                    Some(t) => p.cuidar(t),
                    None => Ok(()),
                });
                if let Err(e) = hecho {
                    eprintln!("No se han podido cuidar los discos: {e}");
                }
            }
        });
    }

    /// Lo que toca ahora: primero lo pedido y, a su hora, el repaso.
    fn pendiente(&self, noche: bool) -> Result<Option<Tarea>, Error> {
        let copiando = self.copias.trabajando();
        let e = self.estado()?;
        let bd = &e.bd.0;
        let pedido = bd
            .query_row(
                "SELECT escritorio,cual,pedido FROM cuidado_discos WHERE pedido<>'' ORDER BY rowid LIMIT 1",
                [],
                |r| {
                    Ok(Tarea {
                        id: r.get(0)?,
                        cual: r.get(1)?,
                        que: r.get(2)?,
                        noche: None,
                        plantilla: false,
                    })
                },
            )
            .optional()?;
        let pedido = match pedido {
            Some(t) => Some(t),
            None => bd
                .query_row(
                    "SELECT plantilla,pedido FROM cuidado_plantillas WHERE pedido<>'' ORDER BY rowid LIMIT 1",
                    [],
                    |r| {
                        Ok(Tarea {
                            id: r.get(0)?,
                            cual: 1,
                            que: r.get(1)?,
                            noche: None,
                            plantilla: true,
                        })
                    },
                )
                .optional()?,
        };
        if pedido.is_some() || !noche || copiando || !qemu::disponible() {
            return Ok(pedido);
        }
        let (x, ahora) = (ajustes(bd)?, segundos()?);
        let compacta = x["compactar"] == true;
        if x["comprobar"] != true && !compacta || hay_examen(bd, ahora)? {
            return Ok(None);
        }
        let Some((desde, hasta)) = ventana(&x, ahora) else {
            return Ok(None);
        };
        // El que lleva más sin mirarse va primero: así cada noche sigue donde lo dejó.
        Ok(bd
            .query_row(
                "SELECT e.id,s.cual FROM (SELECT id,1 cual FROM escritorios UNION ALL SELECT id,2 FROM escritorios WHERE disco2<>'') s
                 JOIN escritorios e ON e.id=s.id LEFT JOIN cuidado_discos c ON c.escritorio=e.id AND c.cual=s.cual
                 WHERE e.estado='apagado' AND e.temporal=0 AND coalesce(c.comprobado,0)<?
                 AND e.id NOT IN (SELECT escritorio FROM nodo_escritorios)
                 AND NOT EXISTS(SELECT 1 FROM examen_puestos WHERE escritorio=e.id AND fase<>'hecho')
                 ORDER BY coalesce(c.comprobado,0),e.id,s.cual LIMIT 1",
                [desde],
                |r| {
                    Ok(Tarea {
                        id: r.get(0)?,
                        cual: r.get(1)?,
                        que: "repaso".into(),
                        noche: Some((hasta, compacta)),
                        plantilla: false,
                    })
                },
            )
            .optional()?)
    }

    /// Mira, en este momento, que se pueda empezar y aparta lo que haga falta.
    fn apartar_disco(&self, t: &Tarea) -> Result<Option<(Ficha, Apartado<'_>)>, Error> {
        let copiando = self.copias.trabajando();
        let mut e = self.estado()?;
        let Estado {
            bd,
            motor,
            en_obra,
            moviendo,
            ..
        } = &mut *e;
        let f = ficha(&bd.0, t)?;
        let pega = match &f {
            None => Some("Ese disco ya no existe."),
            Some(f) if moviendo.contains(&f.volumen) => {
                Some("No se ha hecho: se estaba moviendo a otro almacén.")
            }
            Some(f) if motor.averia(&f.volumen).is_some() => {
                Some("No se ha hecho: su almacén no está montado.")
            }
            Some(f) if !t.quieto(&f.estado) => Some("No se ha hecho: el escritorio estaba en uso."),
            Some(f)
                if motor.en_marcha()?.contains(&f.uuid)
                    || motor.ocupado(&f.uuid)
                    || motor.ocupado(&f.volumen)
                    || en_obra.tiene(&f.volumen) =>
            {
                Some("No se ha hecho: el escritorio estaba en uso.")
            }
            Some(_) if copiando => Some("No se ha hecho: hay una copia de seguridad en marcha."),
            Some(_)
                if bd
                    .0
                    .prepare("SELECT 1 FROM examen_puestos WHERE escritorio=? AND fase<>'hecho'")?
                    .exists([&t.id])? =>
            {
                Some("No se ha hecho: el escritorio está en un examen.")
            }
            Some(_) => None,
        };
        let generacion = f.as_ref().map(|f| f.generacion);
        let (tabla, clave) = t.tabla();
        bd.a_la_vez(|bd| {
            bd.execute(
                &format!("UPDATE {tabla} SET pedido='' WHERE {clave}=? AND cual=?"),
                params![t.id, t.cual],
            )?;
            if let (Some(pega), Some(g)) = (pega, generacion) {
                apuntar_disco(bd, t, g, "", pega, None)?;
            }
            Ok(())
        })?;
        let Some(f) = f.filter(|_| pega.is_none()) else {
            return Ok(None);
        };
        bd.a_la_vez(|bd| {
            apuntar_disco(bd, t, f.generacion, "", "", None)?;
            bd.execute(
                &format!("UPDATE {tabla} SET haciendo='Copiando el disco (paso 1)' WHERE {clave}=? AND cual=?"),
                params![t.id, t.cual],
            )?;
            if t.cierra() {
                bd.execute(
                    "UPDATE escritorios SET estado='copiando',aviso='' WHERE id=?",
                    [&t.id],
                )?;
            }
            Ok(())
        })?;
        let maquina = match motor.real() {
            Some(r) if t.cierra() => Some(faenas::Reserva::nueva(r, &f.uuid)),
            _ => None,
        };
        let a = Apartado {
            p: self,
            t: t.clone(),
            antes: t.cierra().then(|| f.estado.clone()),
            carpeta: self.datos.join(CARPETA),
            _disco: en_obra.reservar([f.volumen.clone()]),
            _maquina: maquina,
        };
        Ok(Some((f, a)))
    }

    /// Lo que obliga a dejarlo, si hay algo.
    fn sigue_libre(&self, t: &Tarea, uuid: &str) -> Result<(), Error> {
        if self.copias.trabajando() {
            return Err(dejado("copia"));
        }
        let e = self.estado()?;
        let f = ficha(&e.bd.0, t)?.ok_or_else(|| dejado("uso"))?;
        let vale = if t.cierra() {
            f.estado == "copiando"
        } else {
            t.quieto(&f.estado)
        };
        if !vale || e.motor.en_marcha()?.contains(uuid) {
            return Err(dejado("uso"));
        }
        if let Some((hasta, _)) = t.noche {
            // Quien ha pedido algo no espera a que acabe el repaso.
            if self
                .esperan_discos
                .load(std::sync::atomic::Ordering::SeqCst)
                > 0
            {
                return Err(dejado("turno"));
            }
            let ahora = segundos()?;
            if hay_examen(&e.bd.0, ahora)? {
                return Err(dejado("examen"));
            }
            if ahora >= hasta {
                return Err(dejado("hora"));
            }
        }
        Ok(())
    }

    fn marcar_paso(&self, t: &Tarea, texto: &str) -> Result<(), Error> {
        let (tabla, clave) = t.tabla();
        self.estado()?.bd.a_la_vez(|bd| {
            bd.execute(
                &format!("UPDATE {tabla} SET haciendo=? WHERE {clave}=? AND cual=?"),
                params![texto, t.id, t.cual],
            )?;
            Ok(())
        })
    }

    fn cuidar(&self, t: Tarea) -> Result<(), Error> {
        // Gasta el mismo sitio que las demás copias de discos: con otra en marcha, se queda pedido para luego.
        let Some(_turno) = self.turno_discos_libre() else {
            return Ok(());
        };
        let Some((f, apartado)) = self.apartar_disco(&t)? else {
            return Ok(());
        };
        let empezado = segundos()?;
        let mut visto: Option<Instant> = None;
        let mut seguir = || -> Result<(), Error> {
            if visto.is_none_or(|v| v.elapsed() > Duration::from_millis(200)) {
                self.sigue_libre(&t, &f.uuid)?;
                visto = Some(Instant::now());
            }
            Ok(())
        };
        let hecho = self.trabajar(&t, &f, &apartado.carpeta, &mut seguir);
        if let Err(e) = hecho {
            let ahora = segundos()?;
            let (nota, mirado) = match e.downcast_ref::<Dejado>() {
                // Si se lleva media ventana y no cabe, que no tape a los demás.
                Some(d) => (
                    d.0,
                    t.noche
                        .is_some_and(|(hasta, _)| ahora - empezado > (hasta - empezado) / 2.)
                        .then_some(ahora),
                ),
                None => {
                    eprintln!("Cuidado del disco de {}: {e}", t.id);
                    let nota = if e.to_string() == SIN_SITIO_AL_GUARDAR {
                        SIN_SITIO_AL_GUARDAR
                    } else {
                        "No se ha podido terminar. El disco sigue como estaba."
                    };
                    (nota, Some(ahora))
                }
            };
            self.estado()?
                .bd
                .a_la_vez(|bd| apuntar_disco(bd, &t, f.generacion, "", nota, mirado))?;
        }
        Ok(())
    }

    /// Una réplica del motor para leer y escribir sin retener el portal.
    fn motor_aparte(&self) -> Result<central::Central, Error> {
        let m = self.estado()?.motor.clone();
        m.al_dia()
    }

    fn trabajar(
        &self,
        t: &Tarea,
        f: &Ficha,
        carpeta: &Path,
        seguir: &mut Seguir<'_>,
    ) -> Result<(), Error> {
        let motor = self.motor_aparte()?;
        // Comprobar son dos pasos; lo que prepara un disco nuevo, cuatro.
        let pasos = if matches!(t.que.as_str(), "compactar" | "reparar" | "soltar") {
            4
        } else {
            2
        };
        let paso = |n: u8, total: u8, que: &str| {
            self.marcar_paso(t, &format!("{que} (paso {n} de {total})"))
        };
        paso(1, pasos, "Copiando el disco")?;
        let terminar = |resultado: &str, nota: &str| -> Result<(), Error> {
            let ahora = segundos()?;
            self.estado()?
                .bd
                .a_la_vez(|bd| apuntar_disco(bd, t, f.generacion, resultado, nota, Some(ahora)))
        };
        let Some(disco) = motor.contenido(&f.volumen)? else {
            return terminar("nose", "Este servidor no deja leer ese disco.");
        };
        // La cadena de capas, según el almacén y contrastada con lo que sabe el portal.
        let mut capas = vec![(f.volumen.clone(), disco.base.clone())];
        let mut pesan = disco.largo.saturating_mul(2);
        while let Some(base) = capas.last().and_then(|c| c.1.clone()) {
            let conocida = {
                let e = self.estado()?;
                de_fabrica(&base)
                    || e.bd
                        .0
                        .prepare("SELECT 1 FROM plantillas WHERE volumen=?1 UNION ALL SELECT 1 FROM sobrantes WHERE volumen=?1")?
                        .exists([&base])?
            };
            let debajo = motor.contenido(&base)?.filter(|_| conocida);
            let Some(debajo) = debajo.filter(|_| capas.len() < 5) else {
                return terminar(
                    "nose",
                    "La capa de debajo no es la que tiene apuntada el portal. No se toca.",
                );
            };
            pesan = pesan.saturating_add(debajo.largo);
            capas.push((base, debajo.base));
        }
        std::fs::DirBuilder::new()
            .recursive(true)
            .mode(0o700)
            .create(carpeta)?;
        let sitio = rustix::fs::statvfs(carpeta)?;
        let libre = prueba("VDI_PRUEBA_DISCOS_LIBRE")
            .map_or(sitio.f_bavail.saturating_mul(sitio.f_frsize), |x| x as u64);
        // Para solo comprobar basta con la capa de arriba.
        if libre < disco.largo.saturating_add(HOLGURA) {
            return terminar(
                "",
                "No queda sitio para hacer la copia con la que se trabaja.",
            );
        }
        // Baja un disco, y comprueba que su cabecera dice lo que se sabe y que no ha cambiado.
        let bajar = |i: usize,
                     seguir: &mut Seguir<'_>|
         -> Result<Result<PathBuf, (&str, &str)>, Error> {
            let (nombre, base) = &capas[i];
            let antes = motor.contenido(nombre)?.ok_or("Falta el disco.")?.sello;
            let ruta = carpeta.join(format!("capa{i}.qcow2"));
            qemu::guardar(&mut motor.leer_disco(nombre)?, &ruta, seguir)?;
            if motor.contenido(nombre)?.ok_or("Falta el disco.")?.sello != antes {
                return Err(dejado("uso"));
            }
            Ok(match cabecera(&ruta)? {
                Err(Mala::Rota) => Err(("danado", "La cabecera del disco no se entiende.")),
                Err(Mala::Rara) => Err((
                    "nose",
                    "El disco pide leer otro archivo o va cifrado. No se toca.",
                )),
                Ok(c) => {
                    let escrita = c.base.as_deref().map(|r| r.rsplit('/').next().unwrap_or(r));
                    let entera = base
                        .as_ref()
                        .zip(motor.real())
                        .is_none_or(|(b, r)| c.base.as_deref() == Some(r.kvm.ruta(b).as_str()));
                    if escrita == base.as_deref() && entera {
                        Ok(ruta)
                    } else {
                        Err((
                            "nose",
                            "La capa de debajo no es la que tiene apuntada el portal. No se toca.",
                        ))
                    }
                }
            })
        };
        let arriba = match bajar(0, seguir)? {
            Ok(r) => r,
            Err((resultado, nota)) => return self.sale_mal(t, f, resultado, nota),
        };
        hito("bajado", seguir)?;
        paso(2, pasos, "Comprobando")?;
        let sale = comprobar(carpeta, &arriba, TOPE, seguir)?;
        hito("comprobado", seguir)?;
        let reparando = t.que == "reparar";
        let soltando = t.que == "soltar";
        let compactando = t.que == "compactar"
            || t.noche.is_some_and(|x| x.1) && t.cual == 1 && {
                let e = self.estado()?;
                let hecho: f64 = e.bd.0.query_row(
                    "SELECT coalesce(max(compactado),0) FROM cuidado_discos WHERE escritorio=?",
                    [&t.id],
                    |r| r.get(0),
                )?;
                segundos()? - hecho > SEMANA
            };
        if sale == Sale::Danado && !reparando {
            return self.sale_mal(t, f, "danado", "");
        }
        if sale == Sale::NoSe {
            return terminar("nose", "No se ha podido comprobar.");
        }
        if reparando && sale != Sale::Danado {
            return terminar(sale.clave(), "Ya no está dañado: no hacía falta reparar.");
        }
        let apuntar_numero = |columna: &str, valor: i64| -> Result<(), Error> {
            let (tabla, clave) = t.tabla();
            self.estado()?.bd.a_la_vez(|bd| {
                bd.execute(
                    &format!("UPDATE {tabla} SET {columna}=? WHERE {clave}=? AND cual=?"),
                    params![valor, t.id, t.cual],
                )?;
                Ok(())
            })
        };
        // Lo que ocupará suelto: se miden los bloques escritos de toda la cadena. El repaso no baja las capas de debajo.
        if t.que == "comprobar"
            && t.noche.is_none()
            && !t.plantilla
            && t.cual == 1
            && disco.base.is_some()
            && sale != Sale::Danado
            && libre >= pesan.saturating_add(HOLGURA)
        {
            let mut ficheros = vec![arriba.clone()];
            for i in 1..capas.len() {
                match bajar(i, seguir)? {
                    Ok(r) => ficheros.push(r),
                    Err(_) => break,
                }
            }
            if ficheros.len() == capas.len()
                && let Some(n) = qemu::medir(carpeta, &ficheros, TOPE, seguir)?
            {
                apuntar_numero("suelto_previsto", con_margen(n))?;
            }
        }
        // Lo que se ganaría al compactar: lo que ocupa de más sobre lo que tiene escrito esta capa.
        if t.cual == 1 && sale != Sale::Danado {
            let datos = qemu::datos(carpeta, &arriba, TOPE, seguir)?;
            let previsto = datos.map_or(-1, |d| {
                i64::try_from(disco.ocupado.saturating_sub(d)).unwrap_or(-1)
            });
            apuntar_numero("previsto", previsto)?;
        }
        if !reparando && !compactando && !soltando {
            return terminar(sale.clave(), "");
        }
        // Desde aquí se prepara un disco nuevo. Uno del que cuelgan otros no se toca nunca.
        let base_de_otros = t.plantilla && de_fabrica(&f.volumen)
            || motor
                .inventario()?
                .values()
                .any(|d| d.base.as_deref() == Some(f.volumen.as_str()))
            || referencias(&self.estado()?.bd.0, &f.volumen)? != 1;
        let resultado = if reparando { "danado" } else { sale.clave() };
        if base_de_otros {
            return terminar(resultado, "Otros discos cuelgan de este: no se toca.");
        }
        if soltando && disco.base.is_none() {
            return terminar(resultado, "Ya no depende de ninguna plantilla.");
        }
        const SIN_SITIO: &str = "No queda sitio para preparar el disco nuevo.";
        // Al soltarlo, lo que hará falta se mide cuando están bajadas todas las capas.
        let cabe = soltando || espacio::cabe(&motor, &f.volumen, false)?;
        if !cabe || libre < pesan.saturating_add(HOLGURA) {
            return terminar(resultado, SIN_SITIO);
        }
        let minimo = prueba("VDI_PRUEBA_DISCOS_GANANCIA").unwrap_or(GANANCIA);
        let ocupado = i64::try_from(disco.ocupado)?;
        // El repaso compacta después de comprobar: pasa a tener cuatro pasos.
        let (nuevo, ganado) = if reparando {
            paso(3, 4, "Reparando una copia")?;
            if !reparar(carpeta, &arriba, TOPE, seguir)? {
                return self.sale_mal(
                    t,
                    f,
                    "danado",
                    "No se ha podido reparar. El disco sigue como estaba.",
                );
            }
            (arriba, 0)
        } else {
            if ocupado < minimo && !soltando {
                return terminar(resultado, NO_MERECE);
            }
            paso(3, 4, "Preparando el disco nuevo")?;
            let mut ficheros = vec![arriba];
            for i in 1..capas.len() {
                match bajar(i, seguir)? {
                    Ok(r) => ficheros.push(r),
                    Err((_, nota)) => return terminar(resultado, nota),
                }
            }
            if soltando {
                let Some(n) = qemu::medir(carpeta, &ficheros, TOPE, seguir)? else {
                    return terminar(
                        resultado,
                        "No se ha podido calcular cuánto ocupará. El disco sigue como estaba.",
                    );
                };
                let ocupara = con_margen(n);
                let trabajo = pesan.saturating_add(u64::try_from(ocupara)?);
                if !espacio::caben_bytes(&motor, &f.volumen, ocupara)?
                    || libre < trabajo.saturating_add(HOLGURA)
                {
                    return terminar(resultado, SIN_SITIO);
                }
            }
            let nuevo = carpeta.join("nuevo.qcow2");
            let escrita = cabecera(&ficheros[0])?.ok().and_then(|c| c.base);
            let escrita = escrita.filter(|_| !soltando);
            if !compactar(
                carpeta,
                &ficheros,
                &nuevo,
                escrita.as_deref(),
                soltando,
                TOPE,
                seguir,
            )? {
                return terminar(
                    resultado,
                    "El disco nuevo no ha quedado igual. El disco sigue como estaba.",
                );
            }
            let queda = i64::try_from(std::fs::metadata(&nuevo)?.blocks() * 512)?;
            let ganado = ocupado - queda;
            if !soltando && ganado < minimo.max(ocupado / 10) {
                return terminar(resultado, NO_MERECE);
            }
            (nuevo, ganado)
        };
        hito("compactado", seguir)?;
        seguir()?;
        paso(4, 4, "Guardando el disco nuevo")?;
        self.poner_disco(t, f, &motor, (&disco, &nuevo), (reparando, ganado), seguir)
    }

    /// Pone el disco nuevo en el sitio del viejo, si nada ha cambiado.
    fn poner_disco(
        &self,
        t: &Tarea,
        f: &Ficha,
        motor: &central::Central,
        (disco, nuevo): (&motor::Contenido, &Path),
        (reparado, ganado): (bool, i64),
        seguir: &mut Seguir<'_>,
    ) -> Result<(), Error> {
        // Una plantilla no cambia de versión: su contenido es el mismo.
        let siguiente = if t.plantilla {
            f.generacion
        } else {
            f.generacion.checked_add(1).ok_or("Generación no válida.")?
        };
        let nombre = if t.plantilla {
            let azar = rand::random::<u32>();
            format!("{}-plantilla-{}-{azar:08x}.qcow2", motor.prefijo(), t.id)
        } else {
            format!("{}-{}-g{siguiente}.qcow2", motor.prefijo(), t.id)
        };
        let soltado = t.que == "soltar";
        let base = disco.base.as_deref().filter(|_| !soltado);
        // El nuevo releva al viejo en su mismo almacén, que es donde se ha mirado el sitio.
        let donde = self.almacenes.donde(&f.volumen);
        self.almacenes.destino(&nombre, donde.as_deref());
        let mut obra = copias::Obra::nueva(self);
        let mut archivo = File::open(nuevo)?;
        let largo = archivo.metadata()?.len();
        let escrito = obra.escribir(&mut archivo, &nombre, disco.capacidad, base, largo);
        self.almacenes.libre(&nombre);
        // A la persona se le dice poco; la causa se queda en el registro del servicio.
        escrito.map_err(|e| {
            eprintln!("Cuidado del disco de {}: {nombre}: {e}", t.id);
            if crate::solo::almacenes_portal::sin_sitio(&e.to_string()) {
                Error::from(SIN_SITIO_AL_GUARDAR)
            } else {
                Error::from("No se ha podido guardar el disco nuevo.")
            }
        })?;
        hito("subido", seguir)?;
        seguir()?;
        if motor.contenido(&f.volumen)?.ok_or("Falta el disco.")?.sello != disco.sello {
            return Err(dejado("uso"));
        }
        // Si mientras tanto ha salido un escritorio de esa plantilla, su base ya está en uso.
        if t.plantilla
            && self
                .motor_aparte()?
                .inventario()?
                .values()
                .any(|d| d.base.as_deref() == Some(f.volumen.as_str()))
        {
            return Err(dejado("uso"));
        }
        let cierra = t.cierra();
        let gigas = ganado as f64 / GIB as f64;
        let ganancia = if gigas >= 1. {
            format!("{gigas:.1} GB").replace('.', ",")
        } else {
            format!("{} MB", ganado >> 20)
        };
        obra.terminar(|bd: &Transaction<'_>, ahora| {
            let ya = ficha(bd, t)?.ok_or("El escritorio ya no existe.")?;
            if t.plantilla {
                return poner_plantilla(bd, t, f, (&ya, &nombre, ahora), (reparado, &ganancia, ganado));
            }
            let libre = if cierra {
                ya.estado == "copiando"
            } else {
                matches!(ya.estado.as_str(), "apagado" | "error")
            };
            if !libre || referencias(bd, &f.volumen)? != 1 {
                return Err(dejado("uso"));
            }
            // Antes de reparar, el original queda como punto de recuperación.
            let conservar = |bd: &Transaction<'_>| -> Result<(), Error> {
                let categoria: String = bd.query_row(
                    "SELECT p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
                    [&t.id],
                    |r| r.get(0),
                )?;
                let horas = papelera::horas(bd, &categoria)?.max(168);
                bd.execute(
                    "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,caduca)
                     SELECT ?1,id,'Antes de reparar',volumen,?2,'red',version,max(disco,disco_gb),?3 FROM escritorios WHERE id=?4",
                    params![discos::clave(), ahora, ahora + 3600. * horas as f64, t.id],
                )?;
                Ok(())
            };
            Escritor::cambiar_disco_en(
                bd,
                &t.id,
                &f.volumen,
                &nombre,
                siguiente,
                reparado.then_some(&conservar),
            )?;
            // El segundo disco no cambia: su resultado sigue valiendo.
            bd.execute(
                "UPDATE cuidado_discos SET generacion=?1 WHERE escritorio=?2 AND generacion=?3",
                params![siguiente, t.id, f.generacion],
            )?;
            // Lo que se iba a ganar ya se ha ganado. Del disco suelto no se sabe hasta comprobarlo.
            let previsto = if soltado { -1 } else { 0 };
            let nota = if soltado {
                "Suelto: ya no depende del disco de la plantilla.".to_owned()
            } else if reparado {
                "Reparado. El disco de antes queda como punto de recuperación.".to_owned()
            } else {
                format!("Compactado: se han ganado {ganancia}.")
            };
            apuntar_disco(bd, t, siguiente, "bien", &nota, Some(ahora))?;
            bd.execute(
                "UPDATE cuidado_discos SET previsto=? WHERE escritorio=? AND cual=?",
                params![previsto, t.id, t.cual],
            )?;
            if soltado {
                bd.execute(
                    "UPDATE cuidado_discos SET suelto=1 WHERE escritorio=? AND cual=1",
                    [&t.id],
                )?;
            }
            if !reparado && !soltado {
                bd.execute(
                    "UPDATE cuidado_discos SET compactado=?,ganado=? WHERE escritorio=? AND cual=?",
                    params![ahora, ganado, t.id, t.cual],
                )?;
            }
            let hecho = if soltado {
                "Suelta de su plantilla".to_owned()
            } else if reparado {
                "Repara".to_owned()
            } else {
                format!("Compacta (gana {ganancia})")
            };
            anotar(
                bd,
                ahora,
                &format!("{hecho} el disco de «{}» de {}", f.nombre, f.dueno),
            )
        })
        .map_err(|e| match e {
            copias::Fallo::Interno(e) => e,
            e => {
                eprintln!("Cuidado del disco de {}: {e}", t.id);
                Error::from("No se ha podido guardar el disco nuevo.")
            }
        })?;
        hito("cambiado", &mut || Ok(()))
    }

    /// Un disco que no está bien. Si es nuevo que esté dañado, queda en Actividad.
    fn sale_mal(&self, t: &Tarea, f: &Ficha, resultado: &str, nota: &str) -> Result<(), Error> {
        let ahora = segundos()?;
        let (tabla, clave) = t.tabla();
        self.estado()?.bd.a_la_vez(|bd| {
            let antes: bool = bd
                .prepare(&format!("SELECT 1 FROM {tabla} WHERE {clave}=? AND cual=? AND generacion=? AND resultado='danado'"))?
                .exists(params![t.id, t.cual, f.generacion])?;
            apuntar_disco(bd, t, f.generacion, resultado, nota, Some(ahora))?;
            if resultado == "danado" && !antes {
                anotar(
                    bd,
                    ahora,
                    &format!("Encuentra dañado el disco de «{}» de {}", f.nombre, f.dueno),
                )?;
            }
            Ok(())
        })
    }
}

/// Con sitio para lo que se escriba entre la medida y la copia.
fn con_margen(n: u64) -> i64 {
    i64::try_from(n.saturating_add(n / 20).saturating_add(128 << 20)).unwrap_or(i64::MAX)
}

/// Cambia el disco de una plantilla de la que no depende nadie. Al reparar, el de antes queda en una plantilla oculta.
fn poner_plantilla(
    bd: &Transaction<'_>,
    t: &Tarea,
    f: &Ficha,
    (ya, nombre, ahora): (&Ficha, &str, f64),
    (reparado, ganancia, ganado): (bool, &str, i64),
) -> Result<(), Error> {
    let haciendose = bd
        .prepare(
            "SELECT 1 FROM escritorios WHERE plantilla=? AND estado IN('creando','restaurando')",
        )?
        .exists([&t.id])?;
    if ya.estado != "lista"
        || ya.volumen != f.volumen
        || referencias(bd, &f.volumen)? != 1
        || haciendose
    {
        return Err(dejado("uso"));
    }
    if reparado {
        bd.execute(
            "INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno,equipo,nvram,windows,activa)
             SELECT ?1,substr('Antes de reparar: '||nombre,1,40),detalle,volumen,'lista',?2,dueno,equipo,nvram,windows,0
             FROM plantillas WHERE id=?3",
            params![discos::clave(), ahora, t.id],
        )?;
    } else {
        bd.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [&f.volumen])?;
    }
    bd.execute("DELETE FROM sobrantes WHERE volumen=?", [nombre])?;
    bd.execute(
        "UPDATE plantillas SET volumen=? WHERE id=?",
        params![nombre, t.id],
    )?;
    let nota = if reparado {
        "Reparado. El disco de antes queda en una plantilla oculta.".to_owned()
    } else {
        format!("Compactado: se han ganado {ganancia}.")
    };
    apuntar_disco(bd, t, f.generacion, "bien", &nota, Some(ahora))?;
    bd.execute(
        "UPDATE cuidado_plantillas SET previsto=0,compactado=?,ganado=? WHERE plantilla=?",
        params![ahora, ganado, t.id],
    )?;
    let hecho = if reparado { "Repara" } else { "Compacta" };
    anotar(
        bd,
        ahora,
        &format!("{hecho} el disco de la plantilla «{}»", f.nombre),
    )
}

#[test]
fn la_hora_del_repaso_cruza_la_medianoche() {
    let hora = |h, m| {
        let x = chrono::NaiveDate::from_ymd_opt(2026, 3, 10).and_then(|d| d.and_hms_opt(h, m, 0));
        x.and_then(|x| Local.from_local_datetime(&x).earliest())
            .map_or(0., |x| x.timestamp() as f64)
    };
    let x = json!({"hora":"23:00","horas":3});
    assert!(ventana(&x, hora(23, 30)).is_some());
    assert!(ventana(&x, hora(1, 30)).is_some());
    assert!(ventana(&x, hora(2, 30)).is_none());
    assert!(ventana(&x, hora(22, 59)).is_none());
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn no_coincide_con_otra_copia_de_discos() -> Result<(), Error> {
        let carpeta = tempfile::tempdir()?;
        let sql = "UPDATE escritorios SET estado='apagado',volumen='vdi-e'";
        let p = crate::solo::equipo::portal_de_prueba(carpeta.path(), sql)?;
        p.estado()?.bd.0.execute_batch(
            "INSERT INTO cuidado_discos(escritorio,cual,generacion,resultado,nota,comprobado,pedido)
             VALUES('e',1,0,'','',0,'comprobar')",
        )?;
        let queda = || -> Result<String, Error> {
            let sql = "SELECT pedido FROM cuidado_discos";
            Ok(p.estado()?.bd.0.query_row(sql, [], |f| f.get(0))?)
        };
        let tarea = |noche| Tarea {
            id: "e".into(),
            cual: 1,
            que: "comprobar".into(),
            noche,
            plantilla: false,
        };
        // Otro está copiando discos: no se empieza, y sigue pedido.
        let turno = p.turno_discos();
        p.cuidar(tarea(None))?;
        assert_eq!(queda()?, "comprobar");
        // El repaso de noche, con alguien esperando el turno, se deja.
        let noche = Some((f64::MAX, false));
        thread::scope(|s| -> Result<(), Error> {
            s.spawn(|| drop(p.turno_discos()));
            while p.esperan_discos.load(std::sync::atomic::Ordering::SeqCst) == 0 {
                thread::sleep(Duration::from_millis(5));
            }
            let dicho = p.sigue_libre(&tarea(noche), "u").map_err(|e| e.to_string());
            drop(turno);
            assert_eq!(
                dicho.err().as_deref(),
                Some("Se ha dejado: había otra copia de discos esperando.")
            );
            Ok(())
        })?;
        // Libre ya el turno, lo pedido se atiende.
        p.cuidar(tarea(None))?;
        assert_eq!(queda()?, "");
        Ok(())
    }
}
