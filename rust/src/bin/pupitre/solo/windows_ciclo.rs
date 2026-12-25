//! Lo que un Windows hace solo (`vdi/partes/windows.py`): la tecla del CD y el paso a los controladores rápidos. Solo con el motor de libvirt.
use super::{motor::Motor, *};
use crate::motor::real::Kvm;
use pupitre::horarios::Orden;
use rusqlite::OptionalExtension;
use std::{
    collections::{HashMap, HashSet},
    thread,
    time::Instant,
};

/// Un disco recién creado no ha escrito nada.
const VACIO: i64 = 8 << 20;
/// La pregunta del CD dura cinco segundos y sale entre el segundo 2 y el 15.
const TECLAS: u32 = 60;
const PREPARADO: &str = "Windows ya está preparado. Guarda lo que tengas abierto: se va a parar y a iniciar solo para terminar.";
const LENTOS: &str = "Windows no arrancaba con los controladores rápidos: sigue con los de antes. Funciona igual, algo más despacio.";

#[derive(Clone, Copy)]
struct Ritmo {
    vuelta: Duration,
    cadencia: Duration,
    /// Entre que se avisa y se para.
    aviso: Duration,
    /// Sin contestar, para volver a los controladores de antes.
    prueba: Duration,
}
impl Ritmo {
    fn actual() -> Self {
        let de_fabrica = Self {
            vuelta: Duration::from_secs(5),
            cadencia: Duration::from_millis(500),
            aviso: Duration::from_secs(25),
            prueba: Duration::from_secs(420),
        };
        // Solo al compilar para desarrollo: «vuelta,cadencia,aviso,prueba» en milisegundos.
        let prueba = || {
            let t = std::env::var("VDI_PRUEBA_WINDOWS_MS").ok()?;
            let mut l = t
                .split(',')
                .map(|x| x.parse().ok().map(Duration::from_millis));
            Some(Self {
                vuelta: l.next()??,
                cadencia: l.next()??,
                aviso: l.next()??,
                prueba: l.next()??,
            })
        };
        cfg!(debug_assertions)
            .then(prueba)
            .flatten()
            .unwrap_or(de_fabrica)
    }
}

/// Como en Python, solo vive en memoria.
#[derive(Default)]
struct Memoria {
    /// Desde cuándo está cada uno en su estado.
    desde: HashMap<String, (String, Instant)>,
    parar_a: HashMap<String, Instant>,
    /// Los que ha parado el portal y hay que volver a iniciar.
    seguir: HashSet<String>,
    /// Qué decirles al terminar de arrancar.
    pendientes: HashMap<String, &'static str>,
    /// El encendido al que ya se le han pulsado las teclas.
    pulsado: HashMap<String, f64>,
}

struct Fila {
    id: String,
    uuid: String,
    estado: String,
    paso: String,
    volumen: String,
    visores: String,
    encendido: f64,
}

/// Lo que hay que escribir de una vez, y la orden que va con ello.
struct Cambio<'a> {
    sql: &'a str,
    datos: Vec<String>,
    orden: Option<Orden>,
    forzar: bool,
}
impl<'a> Cambio<'a> {
    fn solo(sql: &'a str) -> Self {
        Self {
            sql,
            datos: vec![],
            orden: None,
            forzar: false,
        }
    }
}

impl PortalSolo {
    pub(crate) fn vigilar_windows(self: &Arc<Self>) {
        if !self.estado().is_ok_and(|e| e.motor.real().is_some()) {
            return;
        }
        let portal = Arc::downgrade(self);
        let ritmo = Ritmo::actual();
        // Solo se pulsa en lo que se encienda desde ahora.
        let inicio = segundos().unwrap_or(f64::MAX) - 1.;
        thread::spawn(move || {
            let mut memoria = Memoria::default();
            loop {
                thread::sleep(ritmo.vuelta);
                let Some(p) = portal.upgrade() else { break };
                if let Err(e) = p.vuelta_windows(&mut memoria, ritmo, inicio) {
                    eprintln!("No se ha podido seguir preparando los Windows: {e}");
                }
            }
        });
    }

    fn vuelta_windows(
        self: &Arc<Self>,
        m: &mut Memoria,
        ritmo: Ritmo,
        inicio: f64,
    ) -> Result<(), Error> {
        let (k, filas) = {
            let e = self.estado()?;
            let Some(r) = e.motor.real() else {
                return Ok(());
            };
            let filas = e
                .bd
                .0
                .prepare("SELECT id,uuid,estado,coalesce(windows,''),coalesce(volumen,''),coalesce(visores,''),coalesce(encendido,0) FROM escritorios WHERE so LIKE 'win%' AND id NOT IN (SELECT escritorio FROM nodo_escritorios)")?
                .query_map([], |f| {
                    Ok(Fila {
                        id: f.get(0)?,
                        uuid: f.get(1)?,
                        estado: f.get(2)?,
                        paso: f.get(3)?,
                        volumen: f.get(4)?,
                        visores: f.get(5)?,
                        encendido: f.get(6)?,
                    })
                })?
                .collect::<rusqlite::Result<Vec<_>>>()?;
            (r.kvm.clone(), filas)
        };
        let hay = |id: &String| filas.iter().any(|f| f.id == *id);
        m.desde.retain(|id, _| hay(id));
        m.parar_a.retain(|id, _| hay(id));
        m.seguir.retain(&hay);
        m.pendientes.retain(|id, _| hay(id));
        m.pulsado.retain(|id, _| hay(id));
        for f in &filas {
            let v = m
                .desde
                .entry(f.id.clone())
                .or_insert_with(|| (f.estado.clone(), Instant::now()));
            if v.0 != f.estado {
                *v = (f.estado.clone(), Instant::now());
            }
            if let Err(e) = self.un_windows(m, &k, f, ritmo, inicio) {
                eprintln!("Preparar {}: {e}", f.id);
            }
        }
        Ok(())
    }

    fn un_windows(
        self: &Arc<Self>,
        m: &mut Memoria,
        k: &Kvm,
        f: &Fila,
        ritmo: Ritmo,
        inicio: f64,
    ) -> Result<(), Error> {
        let marcha = matches!(f.estado.as_str(), "listo" | "arrancando");
        let quieto = matches!(f.estado.as_str(), "apagado" | "error");
        if f.estado == "listo"
            && let Some(aviso) = m.pendientes.remove(&f.id)
        {
            self.estado()?.bd.0.execute(
                "UPDATE escritorios SET aviso=? WHERE id=? AND estado='listo'",
                [aviso, &f.id],
            )?;
        }
        if f.paso.is_empty()
            && marcha
            && f.encendido >= inicio
            && m.pulsado.get(&f.id) != Some(&f.encendido)
            && self.preguntara_el_cd(f)?
        {
            m.pulsado.insert(f.id.clone(), f.encendido);
            self.pulsar(k.clone(), f.id.clone(), f.uuid.clone(), ritmo.cadencia);
        }
        match f.paso.as_str() {
            "" if f.estado == "listo" && self.con_cd_puesto(&f.id)?.is_some() => {
                let Some(x) = k.marca(&f.uuid) else {
                    return Ok(());
                };
                let mut v: Value = serde_json::from_str(&f.visores).unwrap_or_default();
                if !v.is_object() {
                    v = json!({});
                }
                for (clave, propio) in [
                    ("vnc", json!(true)),
                    ("spice", json!(false)),
                    ("usb", json!(false)),
                ] {
                    if v.get(clave).is_none() {
                        v[clave] = propio;
                    }
                }
                (v["rdp"], v["rdp_usuario"]) = (json!(x.remoto), json!(x.usuario));
                let paso = if x.disco { "avisado" } else { "avisado-sata" };
                let mut c = Cambio::solo(
                    "UPDATE escritorios SET windows=?2,visores=?3,aviso=?4 WHERE id=?1 AND estado='listo'",
                );
                c.datos = vec![paso.into(), v.to_string(), PREPARADO.into()];
                if self.cambiar(f, c)? {
                    m.parar_a.insert(f.id.clone(), Instant::now() + ritmo.aviso);
                }
            }
            "avisado" | "avisado-sata" if quieto => {
                let disco = if f.paso == "avisado" {
                    ",disco_bus='virtio'"
                } else {
                    ""
                };
                let sql = format!(
                    "UPDATE escritorios SET windows='probando',tarjeta_red='virtio',video='virtio'{disco} WHERE id=?1"
                );
                let mut c = Cambio::solo(&sql);
                c.orden = m.seguir.remove(&f.id).then_some(Orden::Encender);
                self.cambiar(f, c)?;
            }
            "avisado" | "avisado-sata" if f.estado == "listo" => {
                let cuando = *m
                    .parar_a
                    .entry(f.id.clone())
                    .or_insert_with(|| Instant::now() + ritmo.aviso);
                if Instant::now() > cuando {
                    m.parar_a.remove(&f.id);
                    m.seguir.insert(f.id.clone());
                    let mut c = Cambio::solo("UPDATE escritorios SET aviso=aviso WHERE id=?1");
                    c.orden = Some(Orden::Apagar);
                    self.cambiar(f, c)?;
                }
            }
            "probando" if marcha && k.listo(&f.uuid, true) => {
                let c = Cambio::solo("UPDATE escritorios SET windows='preparado' WHERE id=?1");
                let cd = self.con_cd_puesto(&f.id)?;
                if self.cambiar(f, c)?
                    && let Some(cd) = cd
                {
                    self.estado()?.bd.0.execute(
                        "DELETE FROM escritorio_medios WHERE escritorio=? AND medio=?",
                        [&f.id, &cd],
                    )?;
                }
            }
            "probando"
                if marcha
                    && m.desde
                        .get(&f.id)
                        .is_some_and(|v| v.1.elapsed() > ritmo.prueba) =>
            {
                let mut c = Cambio::solo(
                    "UPDATE escritorios SET windows='volviendo',estado='apagando' WHERE id=?1",
                );
                c.forzar = true;
                if self.cambiar(f, c)? {
                    m.seguir.insert(f.id.clone());
                }
            }
            "volviendo" if quieto => {
                m.seguir.remove(&f.id);
                let mut c = Cambio::solo(
                    "UPDATE escritorios SET windows='preparado',disco_bus='sata',tarjeta_red='e1000e',video='vga' WHERE id=?1",
                );
                c.orden = Some(Orden::Encender);
                if self.cambiar(f, c)? {
                    m.pendientes.insert(f.id.clone(), LENTOS);
                }
            }
            _ => {}
        }
        Ok(())
    }

    /// Escribe solo si nadie ha actuado mientras se miraba. `?1` es el escritorio.
    fn cambiar(&self, f: &Fila, c: Cambio<'_>) -> Result<bool, Error> {
        let ahora = segundos()?;
        let mut e = self.estado()?;
        let Estado { bd, motor, .. } = &mut *e;
        if motor.ocupado(&f.uuid) {
            return Ok(false);
        }
        let mut copia = motor.clone();
        let hecho = bd.a_la_vez(|bd| {
            let sigue = bd
                .prepare(
                    "SELECT 1 FROM escritorios WHERE id=? AND estado=? AND coalesce(windows,'')=?",
                )?
                .exists([&f.id, &f.estado, &f.paso])?;
            if !sigue {
                return Ok(false);
            }
            if c.forzar || c.orden == Some(Orden::Apagar) {
                paradas::pedir(bd, &f.id, "preparacion", None, "")?;
            }
            let datos = std::iter::once(&f.id).chain(&c.datos);
            bd.execute(c.sql, rusqlite::params_from_iter(datos))?;
            if c.forzar {
                copia.forzar(&f.uuid)?;
            }
            if let Some(orden) = c.orden {
                let mut reloj = horarios::Reloj {
                    bd,
                    motor: &mut copia,
                    ahora,
                };
                if let Some(aviso) = reloj.hacer(&f.id, orden)? {
                    bd.execute("UPDATE escritorios SET aviso=? WHERE id=?", [&aviso, &f.id])?;
                }
            }
            Ok(true)
        })?;
        *motor = copia;
        Ok(hecho)
    }

    /// El CD de preparación, si este escritorio lo tiene puesto.
    fn con_cd_puesto(&self, id: &str) -> Result<Option<String>, Error> {
        let e = self.estado()?;
        let Some(cd) = windows::cd_id(&e.bd.0)? else {
            return Ok(None);
        };
        Ok(e.bd
            .0
            .query_row(
                "SELECT medio FROM escritorio_medios WHERE escritorio=? AND medio=?",
                [id, &cd],
                |r| r.get(0),
            )
            .optional()?)
    }

    /// Solo la primera vez: hay otro CD además del de preparación y el disco está vacío.
    fn preguntara_el_cd(&self, f: &Fila) -> Result<bool, Error> {
        let e = self.estado()?;
        let cd = windows::cd_id(&e.bd.0)?.unwrap_or_default();
        let otro = e
            .bd
            .0
            .prepare("SELECT 1 FROM escritorio_medios x JOIN medios m ON m.id=x.medio WHERE x.escritorio=? AND m.tipo='iso' AND m.id<>?")?
            .exists([&f.id, &cd])?;
        Ok(otro && e.motor.medida(&f.volumen).is_ok_and(|d| d.ocupado <= VACIO))
    }

    /// El CD de Windows espera cinco segundos a que alguien pulse una tecla, y en inglés: la pulsa el portal.
    fn pulsar(self: &Arc<Self>, k: Kvm, id: String, uuid: String, cadencia: Duration) {
        let portal = Arc::downgrade(self);
        thread::spawn(move || {
            for _ in 0..TECLAS {
                thread::sleep(cadencia);
                let Some(p) = portal.upgrade() else { return };
                let sigue = p.estado().and_then(|e| {
                    Ok(e.bd
                        .0
                        .prepare("SELECT 1 FROM escritorios WHERE id=? AND estado IN('arrancando','listo')")?
                        .exists([&id])?)
                });
                if !sigue.unwrap_or(false) {
                    return;
                }
                // Se está encendiendo o apagando justo ahora: se vuelve a probar.
                let _ = k.tecla(&uuid);
            }
        });
    }
}
