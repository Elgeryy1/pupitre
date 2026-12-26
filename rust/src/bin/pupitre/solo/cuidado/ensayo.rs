//! La comprobación con el motor real: crea una máquina que no es de nadie, la enciende, mira que conteste y dé imagen, y la borra.
//! Con libvirt se habla siempre con el estado suelto. Sigue a `vdi/autocomprobacion.py`.
use super::*;
use crate::{motor::real::Kvm, xml::ficha};
use central::Real;
use faenas::Reserva;
use std::{
    cell::Cell,
    collections::BTreeMap,
    panic::{AssertUnwindSafe, catch_unwind},
    sync::atomic::{AtomicBool, Ordering},
    time::Instant,
};

type Salida = (&'static str, String);
/// Lo que cambia de un equipo de serie, por columna.
type Equipo = BTreeMap<&'static str, String>;
/// Crea el disco de la máquina de prueba y, si hace falta, su base. Se le dice cómo se llaman y cuándo hay que dejarlo.
type Poner<'a> = &'a dyn Fn(&mut Kvm, &str, &str, &AtomicBool) -> Result<(), Error>;
const CEDE: &str = "Hace falta la memoria.";

fn frase(fallo: &str) -> &'static str {
    match fallo {
        "disco" => "No se ha podido crear el disco de un escritorio.",
        "encender" => "Un escritorio de prueba no ha podido arrancar.",
        "listo" => "Un escritorio de prueba ha arrancado, pero no contesta.",
        "imagen" => "Un escritorio de prueba ha arrancado, pero no da imagen.",
        _ => "El escritorio de prueba funcionó, pero no se ha podido borrar.",
    }
}
fn frase_de_copia(fallo: &str) -> &'static str {
    match fallo {
        "traer" => "un disco no se ha podido recuperar. Haz otra copia.",
        "encender" => "el escritorio recuperado no ha podido arrancar.",
        "listo" => "el escritorio recuperado arranca, pero no contesta.",
        "imagen" => "el escritorio recuperado arranca, pero no da imagen.",
        _ => "el escritorio recuperado funcionó, pero no se ha podido borrar.",
    }
}
/// Solo al compilar para desarrollo: las pruebas esperan cien veces menos.
fn plazo(segundos: u64) -> Duration {
    let prisa = cfg!(test) || cfg!(debug_assertions) && env::var_os("VDI_PRUEBA_PRISA").is_some();
    Duration::from_millis(segundos * if prisa { 10 } else { 1000 })
}
/// Para la máquina y borra sus discos, primero el de encima. ¿Ha quedado todo limpio?
pub(super) fn despejar(k: &mut Kvm, uuid: &str, volumenes: &[String]) -> bool {
    // Con un identificador que no lo es no puede haber ninguna máquina.
    let mut bien = uuid::Uuid::parse_str(uuid).is_err()
        || k.forzar(uuid)
            .inspect_err(|e| eprintln!("comprobación, al parar: {e}"))
            .is_ok();
    let nuestro = format!("{}-prueba-", k.prefijo());
    for v in volumenes.iter().filter(|v| v.starts_with(&nuestro)) {
        k.descartar(v);
        let quitado = k.borrar_disco(v).and_then(|()| k.existe_disco(v));
        if !matches!(quitado, Ok(false)) {
            eprintln!("comprobación, al borrar {v}: {:?}", quitado.err());
            bien = false;
        }
    }
    bien
}
/// Lo que una comprobación tiene o dejó a medias.
pub(super) fn pendiente_de_borrar(bd: &Connection) -> Result<Option<(String, Vec<String>)>, Error> {
    let x = sesion::ajuste(bd, "comprobacion_marcha")?;
    let l = x["volumenes"].as_array().into_iter().flatten();
    let l = l.filter_map(|v| v.as_str().map(str::to_owned)).collect();
    let uuid = x["uuid"].as_str().unwrap_or_default().to_owned();
    Ok(x.is_object().then_some((uuid, l)))
}
pub(super) fn olvidar(bd: &Connection, volumenes: &[String]) -> Result<(), Error> {
    for v in volumenes {
        bd.execute("DELETE FROM sobrantes WHERE volumen=?", [v])?;
    }
    bd.execute("DELETE FROM ajustes WHERE clave='comprobacion_marcha'", [])?;
    Ok(())
}
/// La definición de un escritorio que no está en la base: se apunta, se lee y se deshace.
fn definicion(
    bd: &mut Escritor,
    prefijo: &str,
    (id, uuid, volumen): (&str, &str, &str),
    red: &str,
    equipo: &Equipo,
    real: &ficha::Real,
) -> Result<String, Error> {
    let mut xml = None;
    let deshecho = bd.a_la_vez(|t| -> Result<(), Error> {
        t.execute(
            "INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES(?,'','','lista',0)",
            [id],
        )?;
        t.execute(
            "INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
             SELECT ?1,'Comprobación',min(id),?1,?2,?3,?4,1,?5,'arrancando',0 FROM personas",
            params![id, uuid, volumen, RAM, red],
        )?;
        for (columna, valor) in equipo {
            let sql = format!("UPDATE escritorios SET {columna}=? WHERE id=?");
            t.execute(&sql, [valor.as_str(), id])?;
        }
        xml = Some(ficha::definir(t, id, prefijo, Some(real))?);
        Err("Solo era para leerla.".into())
    });
    match (xml, deshecho) {
        (Some(x), _) => Ok(x),
        (None, Err(e)) => Err(e),
        (None, Ok(())) => Err("Falta la definición.".into()),
    }
}

impl PortalSolo {
    fn paso_de_prueba(&self, paso: &str) {
        if let Ok(mut e) = self.estado()
            && let Some(m) = &mut e.cuidado.marcha
        {
            m.paso = paso.into();
        }
    }
    /// Si alguien va a quedar justo de memoria, la prueba se quita de en medio.
    fn estorba(&self) -> bool {
        let Ok(e) = self.estado() else { return true };
        memoria(&e.bd.0).is_ok_and(|m| m.sobra < RAM || m.usada + RAM > m.tope)
    }
    fn quitar_prueba(&self, uuid: &str, volumenes: &[String]) -> bool {
        let quitar = || -> Result<bool, Error> {
            let mut k = self.real()?.kvm;
            let bien = despejar(&mut k, uuid, volumenes);
            let mut e = self.estado()?;
            let Estado { bd, motor, .. } = &mut *e;
            let r = motor.real_mut().ok_or("El motor es simulado.")?;
            r.cambios += 1;
            if bien {
                let v = Arc::make_mut(&mut r.vista);
                v.vivos.remove(uuid);
                v.discos.retain(|n, _| !volumenes.contains(n));
                bd.a_la_vez(|t| olvidar(t, volumenes))?;
            }
            Ok(bien)
        };
        quitar().unwrap_or_else(|e| {
            eprintln!("comprobación, al borrar: {e}");
            false
        })
    }

    /// «poner» deja listos el disco y, si hace falta, su base. Devuelve el paso que ha fallado, o `None`.
    /// Si no se llega a probar, el error dice cómo se apunta.
    fn ensayar(
        &self,
        que: &str,
        red: &str,
        equipo: &Equipo,
        con_base: bool,
        (primero, poner): (&'static str, Poner<'_>),
    ) -> Result<Option<&'static str>, Salida> {
        let interno = |e: Error| {
            eprintln!("comprobación: {e}");
            ("mal", SIN_TERMINAR.to_owned())
        };
        // Solo se recuerda una: si queda otra por borrar, va antes.
        let quedo = self.estado().and_then(|e| pendiente_de_borrar(&e.bd.0));
        if let Some((u, l)) = quedo.map_err(interno)?
            && !self.quitar_prueba(&u, &l)
        {
            let texto = "Queda por borrar un escritorio de prueba anterior.";
            return Err(("mal", texto.into()));
        }
        let id = format!("prueba-{:08x}", rand::random::<u32>());
        let uuid = uuid::Builder::from_random_bytes(rand::random())
            .into_uuid()
            .to_string();
        let empezar = || -> Result<_, Error> {
            let mut e = self.estado()?;
            let Estado { bd, motor, .. } = &mut *e;
            let r: &Real = motor.real().ok_or("El motor es simulado.")?;
            let disco = |g| format!("{}-{id}-g{g}.qcow2", r.prefijo());
            let mut l = vec![disco(1)];
            l.extend(con_base.then(|| disco(0)));
            // Apuntado antes de crearlo: si el portal se cae, al volver se para la máquina y se borran los discos.
            bd.a_la_vez(|t| {
                for v in &l {
                    t.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [v])?;
                }
                let marcha = json!({"uuid": uuid, "volumenes": l});
                guardar_ajuste(t, "comprobacion_marcha", &marcha)
            })?;
            let reservas = [&uuid].into_iter().chain(&l);
            let reservas: Vec<_> = reservas.map(|c| Reserva::nueva(r, c)).collect();
            Ok((r.kvm.clone(), l, disco(0), reservas))
        };
        let (mut k, volumenes, base, _reservas) = empezar().map_err(interno)?;
        let (paso, cede) = (Cell::new(primero), AtomicBool::new(false));
        let sitio = || -> Result<(), Error> {
            if cede.load(Ordering::SeqCst) || self.estorba() {
                cede.store(true, Ordering::SeqCst);
                return Err(CEDE.into());
            }
            Ok(())
        };
        let hasta = |segundos: u64, f: &dyn Fn() -> Result<bool, Error>| -> Result<(), Error> {
            let fin = Instant::now() + plazo(segundos);
            loop {
                sitio()?;
                let r = f();
                if matches!(r, Ok(true)) {
                    return Ok(());
                }
                if Instant::now() > fin {
                    r?;
                    return Err(format!("pasados {segundos} segundos").into());
                }
                std::thread::sleep(plazo(2));
            }
        };
        let probar = || -> Result<(), Error> {
            poner(&mut k, &volumenes[0], &base, &cede)?;
            paso.set("encender");
            self.paso_de_prueba("Encendiéndolo…");
            sitio()?;
            let real = k.de_prueba(&volumenes[0])?;
            let de = (id.as_str(), uuid.as_str(), volumenes[0].as_str());
            let xml = definicion(&mut self.estado()?.bd, k.prefijo(), de, red, equipo, &real)?;
            encendido::PRESTADA.store(RAM, Ordering::SeqCst);
            k.encender_prueba(&uuid, &xml)?;
            paso.set("listo");
            self.paso_de_prueba("Esperando a que conteste…");
            hasta(180, &|| Ok(k.listo(&uuid, false)))?;
            paso.set("imagen");
            self.paso_de_prueba("Mirando la pantalla…");
            hasta(30, &|| k.da_imagen(&uuid))
        };
        // Pase lo que pase, la máquina se para y sus discos se borran.
        let hecho = catch_unwind(AssertUnwindSafe(probar))
            .unwrap_or_else(|_| Err("La comprobación se ha roto.".into()));
        self.paso_de_prueba("Borrándolo…");
        let quitado = self.quitar_prueba(&uuid, &volumenes);
        encendido::PRESTADA.store(0, Ordering::SeqCst);
        match hecho {
            Err(_) if cede.load(Ordering::SeqCst) => {
                let cuando = if que == "escritorio" {
                    "cada diez minutos"
                } else {
                    "mañana"
                };
                Err((
                    "luego",
                    format!(
                        "Se ha dejado a medias porque hacía falta la memoria. Se vuelve a intentar {cuando}."
                    ),
                ))
            }
            Err(e) => {
                eprintln!("comprobación, {}: {e}", paso.get());
                Ok(Some(paso.get()))
            }
            Ok(()) => Ok((!quitado).then_some("borrar")),
        }
    }

    pub(super) fn ensayar_escritorio(&self) -> Salida {
        let una = || {
            let base = self.estado().and_then(|e| plantilla_de_prueba(&e.bd.0));
            let base = base.ok().flatten().ok_or_else(|| {
                (
                    "luego",
                    "No hay ninguna plantilla con la que probar.".to_owned(),
                )
            })?;
            let poner = |k: &mut Kvm, v: &str, _: &str, _: &AtomicBool| k.disco_desde(&base, v);
            let equipo = Equipo::new();
            self.ensayar("escritorio", "internet", &equipo, false, ("disco", &poner))
        };
        let mut fallo = None;
        for _ in 0..2 {
            // Un tropiezo suelto no merece un aviso.
            fallo = match una() {
                Ok(f) => f,
                Err(s) => return s,
            };
            if matches!(fallo, None | Some("borrar")) {
                break;
            }
        }
        match fallo {
            Some(f) => ("mal", frase(f).into()),
            None => ("bien", TODO_BIEN.into()),
        }
    }
    /// Prueba la última copia sin tocar el escritorio de nadie.
    pub(super) fn ensayar_copia(&self) -> Salida {
        self.probar_ultima().unwrap_or_else(|s| s)
    }
    fn probar_ultima(&self) -> Result<Salida, Salida> {
        let luego = |s: &str| ("luego", s.to_owned());
        let interno = |e: Error| {
            eprintln!("comprobación: {e}");
            ("mal", SIN_TERMINAR.to_owned())
        };
        self.paso_de_prueba("Buscando la última copia…");
        let mut u = self.ultima_copia()?;
        if u.candidatos.is_empty() {
            return Err(luego(
                "En la última copia no hay ningún escritorio que se pueda probar aquí. Los de Windows no se prueban.",
            ));
        }
        let espacio = self.real().and_then(|r| r.kvm.espacio());
        let libre = espacio.map_err(interno)?.1;
        u.candidatos.retain(|c| c.cabe(libre));
        if u.candidatos.is_empty() {
            return Err(luego(
                "No hay sitio en el disco para recuperar un escritorio de prueba.",
            ));
        }
        let mut fallo = None;
        // El primero puede haberlo estropeado quien lo usa: con otro se sale de dudas.
        for x in u.candidatos.iter().take(2) {
            self.paso_de_prueba("Recuperando un escritorio de la copia…");
            let apuntado = self.estado().and_then(|mut e| {
                e.bd.a_la_vez(|t| {
                    let l = sesion::ajuste(t, "copia_probada")?;
                    let antes = l.as_array().cloned().unwrap_or_default().into_iter();
                    let l = [json!(x.id)]
                        .into_iter()
                        .chain(antes.filter(|i| *i != *x.id));
                    let l: Value = l.take(200).collect::<Vec<_>>().into();
                    guardar_ajuste(t, "copia_probada", &l)
                })
            });
            apuntado.map_err(interno)?;
            let poner = |k: &mut Kvm, v: &str, base: &str, corte: &AtomicBool| {
                let mirado = Mutex::new(Instant::now());
                let sigue = |_| {
                    let Ok(mut m) = mirado.lock() else { return };
                    if m.elapsed() > plazo(2) {
                        *m = Instant::now();
                        if self.estorba() {
                            corte.store(true, Ordering::SeqCst);
                        }
                    }
                };
                let (clave, de) = (u.clave(), &u.carpeta);
                Self::traer_prueba(k, de, x, (v, base), corte, &sigue, clave)
            };
            let como = ("traer", &poner as &_);
            fallo = self.ensayar("copia", "aislada", &x.equipo, x.con_base(), como)?;
            if fallo.is_some() && !u.carpeta.is_dir() {
                return Err(luego(
                    "La copia ha dejado de estar disponible mientras se probaba.",
                ));
            }
            if matches!(fallo, None | Some("borrar")) {
                break;
            }
        }
        let dia = dia(u.cuando);
        Ok(match fallo {
            Some(f) => ("mal", format!("Copia del {dia}: {}", frase_de_copia(f))),
            None => ("bien", copia_bien(&dia)),
        })
    }
}
