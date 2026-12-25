//! Lo que se comprueba sin que nadie espere: la clase por turnos, las pruebas del docente y las del alumnado.
//! El candado del portal no se retiene mientras se habla con un escritorio.
use super::*;
use invitado::{Falla, Invitado, plazo};
use std::{sync::atomic::AtomicBool, time::Instant};
use tokio::sync::{Notify, Semaphore};

const A_LA_VEZ: usize = 4;
const ESPERA_ARRANQUE: f64 = 240.;
const PASO: Duration = Duration::from_secs(2);
const MINUTO: f64 = 60.;

/// El reparto, o la práctica que se prueba, y la persona.
pub(super) type Clave = (String, i64);

/// El alumnado no hace esperar a quien corrige.
pub(in super::super) struct Turnos {
    docente: Arc<Semaphore>,
    alumno: Arc<Semaphore>,
    pub aviso: Arc<Notify>,
}
impl Default for Turnos {
    fn default() -> Self {
        Self {
            docente: Arc::new(Semaphore::new(A_LA_VEZ)),
            alumno: Arc::new(Semaphore::new(A_LA_VEZ)),
            aviso: Default::default(),
        }
    }
}

#[derive(Clone)]
pub(super) struct Maquina {
    pub id: String,
    pub nombre: String,
    uuid: String,
    pub estado: String,
    aviso: String,
    pub windows: bool,
    preparado: bool,
    pub generacion: i64,
    /// Cuándo se inició por última vez.
    pub encendido: f64,
    pub dueno: Option<i64>,
    despliegue: Option<String>,
    pieza: Option<String>,
}
impl Maquina {
    pub fn leer(bd: &Connection, id: &str) -> Result<Option<Self>, Error> {
        let e = uno(bd, "SELECT * FROM escritorios WHERE id=?", [id])?;
        let s = |v: &Value| v.as_str().map(str::to_owned);
        Ok(e.map(|e| Self {
            id: t(&e, "id").into(),
            nombre: t(&e, "nombre").into(),
            uuid: t(&e, "uuid").into(),
            estado: t(&e, "estado").into(),
            aviso: t(&e, "aviso").into(),
            windows: t(&e, "so").starts_with("win"),
            preparado: e["windows"] == "preparado",
            generacion: e["generacion"].as_i64().unwrap_or(0),
            encendido: e["encendido"].as_f64().unwrap_or(0.),
            dueno: e["dueno"].as_i64(),
            despliegue: s(&e["despliegue"]),
            pieza: s(&e["pieza"]),
        }))
    }
    /// El camino hasta su agente. Con el portal suelto.
    pub(super) fn abrir<'a>(&self, p: &PortalSolo) -> Result<Invitado<'a>, Falla> {
        static SIGUE: AtomicBool = AtomicBool::new(false);
        let vivos = p.estado().and_then(|e| e.motor.en_marcha());
        if !vivos.map_err(Falla::Interno)?.contains(&self.uuid) {
            return Err(Falla::Mudo("El escritorio está parado."));
        }
        let canal = p.puente.agente(&self.uuid)?;
        Ok(Invitado::nuevo(canal, self.windows, &SIGUE))
    }
    /// Por qué no se puede comprobar ahora.
    fn motivo(&self) -> Option<&'static str> {
        if self.estado != "listo" {
            Some("El escritorio está parado. Inícialo para poder comprobarlo.")
        } else if self.windows && !self.preparado {
            Some("Para comprobar un Windows hay que prepararlo antes con su CD.")
        } else {
            None
        }
    }
}

#[derive(Clone)]
enum Que {
    /// Lo que lleva la respuesta mientras se prueba, y las huellas de los criterios tal como están escritos: con huecos, lo que
    /// se ejecuta lleva los datos de ejemplo.
    Prueba(Value, Vec<String>),
    Propia,
    /// Si lo hemos encendido nosotros.
    Corregir(bool),
    Laboratorio(Arc<laboratorio::Encargo>),
    Maleta(Arc<maleta::Encargo>),
}
#[derive(Clone)]
struct Trabajo {
    que: Que,
    clave: Clave,
    maquina: Maquina,
    criterios: Vec<Value>,
}

/// Va con lo demás del aula: si la petición no se confirma, tampoco esto.
#[derive(Clone, Default)]
pub(in super::super) struct Memoria {
    curso: HashSet<Clave>,
    desde: HashMap<Clave, Instant>,
    pruebas: HashMap<Clave, Arc<Value>>,
    propias: HashSet<Clave>,
    veces: HashMap<Clave, Vec<Instant>>,
    pub(super) carreras: super::repartos::Fotos,
    pendientes: Vec<Arc<Trabajo>>,
    /// Los borradores que se están validando y sus dos escritorios.
    validando: HashMap<String, [String; 2]>,
    /// Lo de la maleta que está en marcha: si es un montaje.
    maletas: HashMap<Clave, bool>,
}
impl Memoria {
    /// Falso si ya se estaba probando.
    pub(super) fn probar(
        &mut self,
        clave: Clave,
        (base, huellas): (Value, Vec<String>),
        maquina: Maquina,
        criterios: Vec<Value>,
    ) -> bool {
        let en_ello = self.pruebas.get(&clave);
        if en_ello.is_some_and(|p| p["estado"] == "probando") {
            return false;
        }
        let mut va = base.clone();
        va["estado"] = json!("probando");
        self.pruebas.insert(clave.clone(), Arc::new(va));
        self.pendientes.push(Arc::new(Trabajo {
            que: Que::Prueba(base, huellas),
            clave,
            maquina,
            criterios,
        }));
        true
    }
    pub(super) fn validar(
        &mut self,
        clave: Clave,
        maquina: Maquina,
        criterios: Vec<Value>,
        encargo: laboratorio::Encargo,
    ) {
        let los_dos = [maquina.id.clone(), encargo.copia().to_owned()];
        self.validando.insert(clave.0.clone(), los_dos);
        self.pendientes.push(Arc::new(Trabajo {
            que: Que::Laboratorio(Arc::new(encargo)),
            clave,
            maquina,
            criterios,
        }));
    }
    pub(super) fn validando(&self, practica: &str) -> bool {
        self.validando.contains_key(practica)
    }
    pub(super) fn validando_en(&self, escritorio: &str) -> bool {
        self.validando.values().flatten().any(|x| x == escritorio)
    }
    pub(super) fn validaciones(&self) -> usize {
        self.validando.len()
    }
    pub(super) fn prueba(&self, clave: &Clave) -> Value {
        let p = self.pruebas.get(clave);
        p.map_or_else(|| json!({"estado":""}), |p| (**p).clone())
    }
    pub(super) fn comprobando(&self, clave: &Clave) -> bool {
        self.propias.contains(clave)
    }
    /// El alumnado, con tope por minuto.
    pub(super) fn comprobar(
        &mut self,
        clave: Clave,
        tope: usize,
        maquina: Maquina,
        criterios: Vec<Value>,
    ) -> Res<()> {
        if self.comprobando(&clave) {
            return conflicto("Ya se está comprobando.".into());
        }
        self.frenar(clave.clone(), tope, "comprobar")?;
        self.propias.insert(clave.clone());
        self.pendientes.push(Arc::new(Trabajo {
            que: Que::Propia,
            clave,
            maquina,
            criterios,
        }));
        Ok(())
    }
    /// Tope de veces por minuto.
    pub(super) fn frenar(&mut self, clave: Clave, tope: usize, que: &str) -> Res<()> {
        let veces = self.veces.entry(clave).or_default();
        veces.retain(|v| v.elapsed().as_secs_f64() < MINUTO);
        if veces.len() >= tope
            && let Some(v) = veces.first()
        {
            let quedan = (MINUTO - v.elapsed().as_secs_f64()) as i64 + 1;
            return Err(Fallo::Aviso(
                StatusCode::TOO_MANY_REQUESTS,
                format!("Espera {quedan} segundos antes de volver a {que}."),
            ));
        }
        veces.push(Instant::now());
        Ok(())
    }
    pub(super) fn maleta_en(&self, clave: &Clave) -> Option<bool> {
        self.maletas.get(clave).copied()
    }
    pub(super) fn maleta(&mut self, clave: Clave, maquina: Maquina, encargo: maleta::Encargo) {
        let montar = matches!(encargo, maleta::Encargo::Montar(_));
        self.maletas.insert(clave.clone(), montar);
        self.pendientes.push(Arc::new(Trabajo {
            que: Que::Maleta(Arc::new(encargo)),
            clave,
            maquina,
            criterios: vec![],
        }));
    }
    /// Vuelve a contar lo que tarda en arrancar.
    pub(super) fn de_nuevo(&mut self, clave: &Clave) {
        self.desde.remove(clave);
    }
}

pub(in super::super) fn retomar(bd: &Connection) -> Result<(), Error> {
    bd.execute(
        "UPDATE practica_alumnos SET estado='espera' WHERE estado='corrigiendo'",
        [],
    )?;
    Ok(())
}

pub(super) fn poner(bd: &Connection, k: &Clave, estado: &str, aviso: &str) -> Result<(), Error> {
    bd.execute(
        "UPDATE practica_alumnos SET estado=?, aviso=? WHERE reparto=? AND persona=?",
        params![estado, aviso, k.0, k.1],
    )?;
    Ok(())
}

/// Lo que se encendió para corregir se para, salvo que alguien lo haya abierto entretanto.
pub(super) fn soltar(
    c: &mut Contexto<'_>,
    k: &Clave,
    encendido: bool,
    escritorio: &str,
) -> Result<(), Error> {
    c.bd.execute(
        "UPDATE practica_alumnos SET encendido=0 WHERE reparto=? AND persona=?",
        params![k.0, k.1],
    )?;
    if !encendido {
        return Ok(());
    }
    if let Some(e) = Maquina::leer(c.bd, escritorio)?
        && matches!(&*e.estado, "listo" | "arrancando")
        && c.aula.mirando(&e.id)? == 0
    {
        let camino = ["escritorios", &*e.id];
        let mut c = despliegues::con(c, &Value::Null, &camino);
        paradas::pedir(c.bd, &e.id, "correccion", None, "")?;
        // Si no se deja parar, se queda encendido: no estropea la corrección.
        if escritorios::ordenar(&mut c, "apagar", &e.estado, "", "").is_err() {
            eprintln!("No se ha podido parar un escritorio tras corregirlo.");
        }
    }
    Ok(())
}

fn encender(c: &mut Contexto<'_>, id: &str) -> Result<Option<String>, Error> {
    if let Some(aviso) = escritorios::mantenimiento(c.bd, id)? {
        return Ok(Some(
            encendido::permitir(c, id)?.unwrap_or_else(|| aviso.to_owned()),
        ));
    }
    encendido::iniciar(c, id)
}

/// Un paso de cada corrección pendiente. Se llama cada dos segundos y cuando algo cambia.
pub(in super::super) fn despachar(estado: &mut Estado) -> Result<(), Error> {
    let hay = format!("SELECT 1 FROM practica_alumnos WHERE estado IN {EN_MARCHA} LIMIT 1");
    if !estado.bd.0.prepare(&hay)?.exists([])? {
        return Ok(());
    }
    estado.como_portal(pasada)
}

fn pasada(c: &mut Contexto<'_>) -> Result<(), Error> {
    let bd = c.bd;
    let l = filas(
        bd,
        &format!("SELECT f.*, x.criterios, x.despliegue, x.pieza FROM practica_alumnos f JOIN practica_repartos x ON x.id=f.reparto
            WHERE f.estado IN {EN_MARCHA} ORDER BY x.creado, f.nombre"),
        [],
    )?;
    for f in l {
        let clave = (
            t(&f, "reparto").to_owned(),
            f["persona"].as_i64().unwrap_or(0),
        );
        if c.aula.practicas.curso.contains(&clave) {
            continue;
        }
        let (como, nuestro) = (t(&f, "estado"), f["encendido"] != 0);
        let e = Maquina::leer(bd, t(&f, "escritorio"))?.filter(|e| {
            e.dueno == Some(clave.1)
                && e.despliegue.as_deref() == f["despliegue"].as_str()
                && e.pieza.as_deref() == f["pieza"].as_str()
                && !matches!(&*e.estado, "papelera" | "desechando")
        });
        let Some(e) = e else {
            poner(bd, &clave, "error", "Su escritorio ya no está.")?;
            soltar(c, &clave, false, "")?;
            continue;
        };
        let mut acaba = None;
        match (como, &*e.estado) {
            (_, "listo") => {
                if c.aula.practicas.curso.len() < A_LA_VEZ {
                    poner(bd, &clave, "corrigiendo", "")?;
                    let m = &mut c.aula.practicas;
                    match huecos::para(bd, &clave.0, clave.1, varios(&f["criterios"])?) {
                        Ok(criterios) => {
                            m.curso.insert(clave.clone());
                            m.pendientes.push(Arc::new(Trabajo {
                                que: Que::Corregir(nuestro),
                                clave: clave.clone(),
                                maquina: e.clone(),
                                criterios,
                            }));
                        }
                        Err(Fallo::Interno(x)) => return Err(x),
                        Err(_) => {
                            acaba = Some(("error", "Sus datos no valen para algún criterio."))
                        }
                    }
                } else if como != "espera" {
                    poner(bd, &clave, "espera", "")?;
                }
            }
            ("encender", "arrancando") => poner(bd, &clave, "encendiendo", "")?,
            ("encender", "apagado" | "error" | "suspendido") => {
                let nuestros: i64 = bd.query_row(
                    &format!("SELECT COUNT(*) FROM practica_alumnos WHERE encendido=1 AND estado IN {EN_MARCHA}"),
                    [],
                    |r| r.get(0),
                )?;
                // Por turnos: el resto del centro también necesita la memoria.
                if nuestros >= A_LA_VEZ as i64 {
                    continue;
                }
                match encender(c, &e.id) {
                    Ok(None) => {
                        bd.execute(
                            "UPDATE practica_alumnos SET estado='encendiendo', encendido=1 WHERE reparto=? AND persona=?",
                            params![clave.0, clave.1],
                        )?;
                        c.aula.practicas.desde.insert(clave.clone(), Instant::now());
                    }
                    // Si hay otros nuestros en marcha o parándose, dejarán sitio.
                    Ok(Some(m)) => {
                        if nuestros == 0
                            && !bd
                                .prepare("SELECT 1 FROM practica_alumnos f JOIN escritorios e ON e.id=f.escritorio WHERE e.estado='apagando'")?
                                .exists([])?
                        {
                            poner(bd, &clave, "apagado", &m)?;
                        }
                    }
                    // Uno que falla no para a los demás.
                    Err(_) => poner(bd, &clave, "error", "Su escritorio no ha arrancado.")?,
                }
            }
            ("encender", _) => {}
            ("encendiendo", "arrancando" | "creando" | "restaurando") => {
                let desde = c.aula.practicas.desde.entry(clave.clone());
                if desde.or_insert_with(Instant::now).elapsed() > plazo(ESPERA_ARRANQUE) {
                    acaba = Some(("error", "Su escritorio tarda demasiado en arrancar."));
                }
            }
            ("encendiendo", _) if e.aviso.is_empty() => {
                acaba = Some(("error", "Su escritorio no ha arrancado."));
            }
            ("encendiendo", _) => acaba = Some(("error", &e.aviso)),
            _ => {
                acaba = Some(("apagado", "Su escritorio se ha parado antes de corregirlo."));
            }
        }
        if let Some((estado, aviso)) = acaba {
            poner(bd, &clave, estado, aviso)?;
            soltar(c, &clave, nuestro, &e.id)?;
        }
    }
    Ok(())
}

/// Lo que ha contestado, o el motivo por el que no se ha podido.
type Hecho = Result<Vec<Value>, String>;

fn terminar(
    c: &mut Contexto<'_>,
    x: &Trabajo,
    hecho: Result<Vec<Value>, &str>,
) -> Result<(), Error> {
    let (bd, k) = (c.bd, &x.clave);
    let pasa = |l: &[Value]| {
        let l = l.iter().map(|r| (t(r, "id").to_owned(), r["pasa"].clone()));
        l.collect::<HashMap<_, _>>()
    };
    match &x.que {
        Que::Prueba(base, huellas) => {
            let mut res = base.clone();
            match hecho {
                Err(m) => junta(&mut res, json!({"estado":"error","aviso":m})),
                Ok(l) => {
                    let sql = "SELECT pasadas FROM practicas WHERE id=?";
                    if let Some(y) = uno(bd, sql, [&k.0])? {
                        let mut suyos = json!({});
                        for (y, h) in x.criterios.iter().zip(huellas) {
                            suyos[t(y, "id")] = json!([h, por(&l, y)]);
                        }
                        let mut todas = leido(&y["pasadas"])?;
                        todas[t(base, "pasada")] =
                            json!({"cuando":base["cuando"],"criterios":suyos});
                        bd.execute(
                            "UPDATE practicas SET pasadas=? WHERE id=?",
                            params![volcar(&todas, Modo::Guardar), k.0],
                        )?;
                    }
                    junta(&mut res, puntuar(&x.criterios, &l));
                    junta(&mut res, json!({"estado":"hecha","criterios":l}));
                }
            }
            c.aula.practicas.pruebas.insert(k.clone(), Arc::new(res));
        }
        Que::Propia => {
            let mut res = json!({"cuando":c.ahora,"pasa":{}});
            match hecho {
                Err(m) => res["aviso"] = json!(m),
                Ok(l) => {
                    if l.iter().all(|r| r["pasa"].is_null()) {
                        res["aviso"] = json!("Tu escritorio no ha respondido. Inténtalo de nuevo.");
                    }
                    atascados::apuntar(bd, k, &l, c.ahora)?;
                    for r in l {
                        res["pasa"][t(&r, "id")] = r["pasa"].clone();
                    }
                }
            }
            bd.execute(
                "UPDATE practica_alumnos SET propia=?, intentos=intentos+1 WHERE reparto=? AND persona=?",
                params![volcar(&res, Modo::Guardar), k.0, k.1],
            )?;
        }
        Que::Corregir(nuestro) => {
            let e = &x.maquina;
            let mismo = Maquina::leer(bd, &e.id)?.is_some_and(|y| {
                (y.generacion, y.dueno, &y.despliegue) == (e.generacion, e.dueno, &e.despliegue)
            });
            let hecho = match hecho {
                Err(m) => Err(m.to_owned()),
                Ok(_) if !mismo => Err(
                    "Su escritorio ha cambiado mientras se corregía. Vuelve a corregirlo.".into(),
                ),
                // No tapa un resultado anterior que sí valía.
                Ok(l) if l.iter().all(|r| r["pasa"].is_null()) => Err(format!(
                    "No se ha podido comprobar nada. {}",
                    l.first().map_or("", |r| t(r, "dice"))
                )),
                Ok(l) => Ok(l),
            };
            match hecho {
                Err(m) => poner(bd, k, "error", &m)?,
                Ok(l) => {
                    atascados::apuntar(bd, k, &l, c.ahora)?;
                    let sql =
                        "SELECT resultados FROM practica_alumnos WHERE reparto=? AND persona=?";
                    let igual = match uno(bd, sql, params![k.0, k.1])? {
                        Some(a) => pasa(&varios(&a["resultados"])?) == pasa(&l),
                        None => false,
                    };
                    // Si el resultado es otro, lo que se aprobó mirando el anterior ya no vale.
                    bd.execute(
                        "UPDATE practica_alumnos SET estado='hecha', aviso='', cuando=?, resultados=?, aprobada=iif(?,aprobada,NULL) WHERE reparto=? AND persona=?",
                        params![c.ahora, guardar(&l), igual, k.0, k.1],
                    )?;
                }
            }
            soltar(c, k, *nuestro, &e.id)?;
        }
        Que::Laboratorio(e) => {
            let mut res = match hecho {
                Ok(l) => l.into_iter().next().unwrap_or_default(),
                Err(m) => json!({"bien":false,"aviso":m,"pasadas":[]}),
            };
            junta(&mut res, json!({"firma":e.firma(),"cuando":c.ahora}));
            bd.execute(
                "UPDATE laboratorio SET validacion=? WHERE practica=?",
                params![volcar(&res, Modo::Guardar), k.0],
            )?;
        }
        Que::Maleta(e) => maleta::terminar(c, k, &x.maquina, e, hecho)?,
    }
    Ok(())
}

impl Estado {
    /// Lo que hace el portal por su cuenta, en una transacción. Lo demás solo cambia si se confirma.
    pub(super) fn como_portal<T>(
        &mut self,
        f: impl FnOnce(&mut Contexto<'_>) -> Result<T, Error>,
    ) -> Result<T, Error> {
        let (mut motor, mut aula) = (self.motor.clone(), self.aula.clone());
        let equipos = &mut self.equipos;
        let r = self.bd.a_la_vez(|bd| {
            f(&mut Contexto {
                bd,
                persona: &Persona {
                    id: 0,
                    rol: Rol::Admin,
                    categoria: String::new(),
                },
                datos: &Value::Null,
                uri: &hyper::Uri::default(),
                camino: &[],
                ahora: segundos()?,
                huella: "",
                ip: std::net::Ipv4Addr::LOCALHOST.into(),
                seguro: false,
                ficha_https: None,
                fallo_correo: 0.,
                motor: &mut motor,
                equipos,
                aula: &mut aula,
                temporales: &[],
                moviendo: &[],
            })
        })?;
        self.motor = motor;
        self.aula = aula;
        Ok(r)
    }
}

impl PortalSolo {
    pub(crate) fn vigilar_practicas(self: &Arc<Self>) {
        self.vigilar_guardia();
        let (portal, aviso) = (Arc::downgrade(self), self.practicas.aviso.clone());
        tokio::spawn(async move {
            loop {
                let _ = tokio::time::timeout(PASO, aviso.notified()).await;
                let Some(p) = portal.upgrade() else { break };
                let yo = p.clone();
                match tokio::task::spawn_blocking(move || yo.repasar_practicas()).await {
                    Ok(Ok(l)) => {
                        for x in l {
                            tokio::spawn(p.clone().comprobar_practica(x));
                        }
                    }
                    _ => {
                        eprintln!("No se han podido revisar las prácticas.");
                        tokio::time::sleep(PASO).await;
                    }
                }
            }
        });
    }

    fn repasar_practicas(&self) -> Result<Vec<Arc<Trabajo>>, Error> {
        let mut estado = self.estado()?;
        let paso = despachar(&mut estado);
        if let Err(e) = maleta::despachar(&mut estado) {
            eprintln!("No se han podido montar las maletas: {e}");
        }
        let m = &mut estado.aula.practicas;
        m.veces.retain(|_, l| {
            l.last()
                .is_some_and(|v| v.elapsed().as_secs_f64() <= MINUTO)
        });
        let l = std::mem::take(&mut m.pendientes);
        if let Err(e) = paso {
            eprintln!("No se ha podido seguir con las correcciones: {e}");
        }
        Ok(l)
    }

    async fn comprobar_practica(self: Arc<Self>, x: Arc<Trabajo>) {
        let turnos = match x.que {
            Que::Propia => &self.practicas.alumno,
            Que::Maleta(ref e) if !matches!(**e, maleta::Encargo::Montar(_)) => {
                &self.practicas.alumno
            }
            _ => &self.practicas.docente,
        };
        let turno = turnos.clone().acquire_owned().await;
        let (p, y) = (self.clone(), x.clone());
        let r = tokio::task::spawn_blocking(move || p.preguntar_practica(&y)).await;
        drop(turno);
        let r = r.map_err(Error::from).and_then(|r| r);
        let p = self.clone();
        let hecho = tokio::task::spawn_blocking(move || p.guardar_practica(&x, r)).await;
        if !matches!(hecho, Ok(Ok(()))) {
            eprintln!("No se ha podido apuntar lo comprobado en un escritorio.");
        }
        self.practicas.aviso.notify_one();
    }

    /// Bloquea: habla con el escritorio sin retener la base.
    fn preguntar_practica(&self, x: &Trabajo) -> Result<Hecho, Error> {
        if let Some(m) = x.maquina.motivo() {
            return Ok(Err(m.into()));
        }
        if let Que::Maleta(e) = &x.que {
            return Ok(Ok(vec![self.hacer_maleta(&x.maquina, e)]));
        }
        if let Que::Laboratorio(e) = &x.que {
            return Ok(Ok(vec![self.validar_borrador(&x.maquina, e, &x.criterios)]));
        }
        let abrir = || x.maquina.abrir(self);
        Ok(Ok(comprobaciones::ejecutar(abrir, &x.criterios)))
    }

    fn guardar_practica(&self, x: &Trabajo, r: Result<Hecho, Error>) -> Result<(), Error> {
        let mal = match x.que {
            Que::Prueba(..) => "No se ha podido probar.",
            Que::Propia => "No se ha podido comprobar. Inténtalo de nuevo.",
            Que::Corregir(_) => "No se ha podido corregir. Inténtalo de nuevo.",
            Que::Laboratorio(_) => "No se ha podido validar. Inténtalo de nuevo.",
            Que::Maleta(_) => "No se ha podido hacer. Inténtalo de nuevo.",
        };
        let r = r.unwrap_or_else(|e| {
            eprintln!("Ha fallado una comprobación: {e}");
            Err(mal.into())
        });
        let mut estado = self.estado()?;
        // Pase lo que pase con la base: si no, se quedaría sin turno para siempre.
        let m = &mut estado.aula.practicas;
        match x.que {
            Que::Corregir(_) => m.curso.remove(&x.clave),
            Que::Propia => m.propias.remove(&x.clave),
            Que::Prueba(..) => false,
            Que::Laboratorio(_) => m.validando.remove(&x.clave.0).is_some(),
            Que::Maleta(_) => m.maletas.remove(&x.clave).is_some(),
        };
        let r = r.as_ref().cloned().map_err(|m| m.as_str());
        estado.como_portal(|c| terminar(c, x, r)).or_else(|e| {
            estado.como_portal(|c| terminar(c, x, Err(mal)))?;
            Err(e)
        })?;
        estado.aula.cambio();
        despachar(&mut estado)
    }
}
