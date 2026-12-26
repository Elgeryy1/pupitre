//! Lo que ve y hace administración con los almacenes: cuánto queda, para qué se usa cada uno y mover un escritorio parado o una
//! plantilla sin dependientes. Mover es copiar aparte, comprobar, cambiar la referencia en una transacción y quitar lo viejo:
//! si se corta, queda lo de antes o lo nuevo entero, y lo que sobre está apuntado en «sobrantes».
use super::{
    almacenes::{PRINCIPAL, USOS},
    copias::{self, Fallo, Obra},
    *,
};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;
use sha2::{Digest, Sha256};
use std::{collections::BTreeSet, io::Read};

/// Sitio que debe quedar libre en el destino después de copiar.
const MARGEN: i64 = 5 * motor::GIB;
const SIGUE: &str = "Todo sigue donde estaba.";

pub(super) enum Orden {
    Ver,
    Usar,
    Mover,
}
pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Orden> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["almacenes"]) => Orden::Ver,
        (&Method::POST, ["almacenes"]) => Orden::Usar,
        (&Method::POST, ["almacenes", "mover"]) => Orden::Mover,
        _ => return None,
    })
}

#[derive(Clone)]
pub(super) struct Traslado {
    nombre: String,
    a: String,
    hecho: u64,
    total: u64,
    /// `moviendo`, `hecho` o `mal`.
    fase: &'static str,
    texto: String,
}

/// Un escritorio o una plantilla, con sus discos.
struct Cosa {
    tipo: &'static str,
    id: String,
    nombre: String,
    quien: String,
    discos: Vec<String>,
    /// Por qué no se puede mover ahora; vacío si se puede.
    motivo: &'static str,
}

const ALLI: &str = "Hay escritorios de otro servidor que salen de ella.";

/// Discos de plantilla de los que sale algún escritorio de otro servidor: su copia de allí busca ese nombre como base.
fn salen_alli(bd: &Connection) -> Result<BTreeSet<String>, Error> {
    let mut s = bd.prepare(
        "SELECT p.volumen FROM nodo_escritorios n JOIN escritorios e ON e.id=n.escritorio JOIN plantillas p ON p.id=e.plantilla",
    )?;
    let l = s.query_map([], |f| f.get(0))?;
    Ok(l.collect::<rusqlite::Result<_>>()?)
}

fn coger<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(std::sync::PoisonError::into_inner)
}
fn texto(x: &Value, k: &str) -> String {
    x[k].as_str().unwrap_or_default().to_owned()
}
const CUIDANDOSE: &str = "Se está cuidando su disco. Espera a que termine.";
/// Los discos principales que están en la lista de quien cuida los discos o en sus manos.
fn cuidandose(bd: &Connection) -> Result<BTreeSet<String>, Error> {
    Ok(filas(
        bd,
        "SELECT e.volumen FROM cuidado_discos c JOIN escritorios e ON e.id=c.escritorio
         WHERE c.pedido<>'' OR c.haciendo<>'' UNION
         SELECT t.volumen FROM cuidado_plantillas c JOIN plantillas t ON t.id=c.plantilla
         WHERE c.pedido<>'' OR c.haciendo<>''",
        [],
    )?
    .iter()
    .map(|x| texto(x, "volumen"))
    .collect())
}
/// Lo que hay que mover, con los discos que dependen de otros ya mirados.
fn cosas(bd: &Connection, bases: &BTreeSet<String>) -> Result<Vec<Cosa>, Error> {
    let mut res = vec![];
    let cuidando = cuidandose(bd)?;
    for e in filas(
        bd,
        "SELECT e.id,e.nombre,e.estado,e.volumen,coalesce(e.disco2,'') disco2,coalesce(p.nombre,'') quien
         FROM escritorios e LEFT JOIN personas p ON p.id=e.dueno
         WHERE e.estado NOT IN('papelera','desechando','borrando') AND e.id NOT IN (SELECT escritorio FROM nodo_escritorios)
         ORDER BY e.nombre,e.id",
        [],
    )? {
        let id = texto(&e, "id");
        let mut discos = vec![texto(&e, "volumen"), texto(&e, "disco2")];
        for p in filas(
            bd,
            "SELECT volumen FROM puntos WHERE escritorio=?1 UNION ALL
             SELECT s.volumen FROM puntos p JOIN puntos_disco2 s ON s.punto=p.id WHERE p.escritorio=?1",
            [&id],
        )? {
            discos.push(texto(&p, "volumen"));
        }
        discos.retain(|d| !d.is_empty());
        let motivo = if e["estado"] == "suspendido" {
            suspender::SUSPENDIDO
        } else if discos.iter().any(|d| cuidando.contains(d)) {
            CUIDANDOSE
        } else if !matches!(e["estado"].as_str(), Some("apagado" | "error")) {
            "Tiene que estar parado."
        } else if discos.iter().any(|d| bases.contains(d)) {
            "Hay otros discos que salen de él."
        } else {
            ""
        };
        res.push(Cosa {
            tipo: "escritorio",
            id,
            nombre: texto(&e, "nombre"),
            quien: texto(&e, "quien"),
            discos,
            motivo,
        });
    }
    let suyos: BTreeSet<String> = res.iter().flat_map(|c| c.discos.clone()).collect();
    let alli = salen_alli(bd)?;
    let mut vistos = BTreeSet::new();
    for t in filas(
        bd,
        "SELECT id,nombre,estado,volumen FROM plantillas WHERE id<>'sin-plantilla' AND estado<>'papelera' ORDER BY nombre,id",
        [],
    )? {
        let v = texto(&t, "volumen");
        // Un duplicado comparte disco; una convertida es ya el disco de un escritorio.
        if v.is_empty() || suyos.contains(&v) || !vistos.insert(v.clone()) {
            continue;
        }
        let motivo = if t["estado"] != "lista" {
            "Se está guardando."
        } else if cuidando.contains(&v) {
            CUIDANDOSE
        } else if motor::de_fabrica(&v) {
            "Las de fábrica se quedan donde se importaron."
        } else if bases.contains(&v) {
            "Hay discos que salen de ella."
        } else if alli.contains(&v) {
            ALLI
        } else {
            ""
        };
        res.push(Cosa {
            tipo: "plantilla",
            id: texto(&t, "id"),
            nombre: texto(&t, "nombre"),
            quien: String::new(),
            discos: vec![v],
            motivo,
        });
    }
    Ok(res)
}
/// El nombre del disco ya movido.
fn renombrar(prefijo: &str, cosa: &Cosa) -> String {
    let azar = format!("{:08x}", rand::random::<u32>());
    match cosa.tipo {
        "escritorio" => format!("{prefijo}-{}-m{azar}.qcow2", cosa.id),
        _ => format!("{prefijo}-plantilla-{}-m{azar}.qcow2", cosa.id),
    }
}

/// ¿Es que no queda sitio? Lo dicen el sistema, libvirt, `qemu-img` y SQLite, cada uno a su manera.
pub(super) fn sin_sitio(motivo: &str) -> bool {
    [
        "No space left on device",
        "database or disk is full",
        "no storage space",
    ]
    .iter()
    .any(|x| motivo.contains(x))
}
/// Lo que se contesta cuando no es culpa de lo que se ha pedido.
fn averia_de_almacenes(motivo: &str) -> (StatusCode, &'static str) {
    if sin_sitio(motivo) {
        return (
            StatusCode::INSUFFICIENT_STORAGE,
            "No queda sitio en el disco del servidor. Libera sitio y vuelve a intentarlo.",
        );
    }
    (
        StatusCode::SERVICE_UNAVAILABLE,
        "Ahora no se puede preguntar por los discos. Espera un momento y vuelve a intentarlo. Si sigue así, avisa a quien administra el servidor.",
    )
}

/// Va contando y resumiendo lo que pasa. Las pruebas lo frenan o lo llenan a mitad.
struct Cuenta<'a> {
    datos: Box<dyn Read + 'a>,
    resumen: Sha256,
    sigue: &'a dyn Fn(u64),
}
impl Read for Cuenta<'_> {
    fn read(&mut self, b: &mut [u8]) -> std::io::Result<usize> {
        if cfg!(debug_assertions)
            && let Some(f) = std::env::var_os("VDI_PRUEBA_MOVER")
        {
            loop {
                match std::fs::read_to_string(&f).unwrap_or_default().trim() {
                    "lento" => std::thread::sleep(std::time::Duration::from_millis(50)),
                    "lleno" => return Err(std::io::ErrorKind::StorageFull.into()),
                    _ => break,
                }
            }
        }
        let n = self.datos.read(b)?;
        self.resumen.update(&b[..n]);
        (self.sigue)(n as u64);
        Ok(n)
    }
}
fn resumen(mut c: Cuenta<'_>) -> Result<[u8; 32], Error> {
    std::io::copy(&mut c, &mut std::io::sink())?;
    Ok(c.resumen.finalize().into())
}

/// Lo que se va a copiar: el disco de ahora, el nuevo, su base, su capacidad y su largo.
struct Disco {
    viejo: String,
    nuevo: String,
    base: Option<String>,
    capacidad: i64,
    largo: i64,
}

impl PortalSolo {
    pub(super) fn atender_almacenes(
        self: &Arc<Self>,
        o: Orden,
        huella: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let personal = !matches!(o, Orden::Ver);
        let puede = self.autorizar(
            &self.estado()?.bd.0,
            huella,
            segundos()?,
            Rol::Admin,
            false,
            personal,
        )?;
        if let Err(r) = puede {
            return Ok(r.unwrap_or_else(pendiente));
        }
        let res = match o {
            Orden::Ver => self.ver_almacenes(),
            Orden::Usar => self.usar_almacen(huella, &datos.unwrap_or_default()),
            Orden::Mover => self.mover(huella, &datos.unwrap_or_default()),
        };
        match res.map_err(Fallo::from) {
            Err(Fallo::Problema(c, s)) => Ok(error(c, &s)),
            Err(e) => {
                eprintln!("almacenes: {e}");
                let (codigo, texto) = averia_de_almacenes(&e.to_string());
                Ok(error(codigo, texto))
            }
            Ok(r) => Ok(r),
        }
    }
    /// Con los discos que sirven de base a otro.
    fn mirar_cosas(&self) -> Result<(Vec<Cosa>, Central), Error> {
        let motor = self.estado()?.motor.clone().al_dia()?;
        let bases = motor
            .inventario()?
            .into_values()
            .filter_map(|d| d.base)
            .collect();
        let cosas = cosas(&self.estado()?.bd.0, &bases)?;
        Ok((cosas, motor))
    }
    fn ver_almacenes(&self) -> Result<Respuesta, Error> {
        let reg = &self.almacenes;
        if !reg.hay() {
            let vacio = json!({"almacenes":[]});
            return Ok(sesion::json_respuesta(StatusCode::OK, vacio));
        }
        let (cosas, motor) = self.mirar_cosas()?;
        let discos = motor.inventario()?;
        let copias = copias::ajustes(&self.estado()?.bd.0)?;
        let copias = copias["carpeta"].as_str().unwrap_or_default();
        let de_copias = |n: &str| {
            let c = reg
                .raiz(n)
                .and_then(|c| c.join("copias").canonicalize().ok());
            c.is_some_and(|c| Path::new(copias) == c)
        };
        let principal = motor.espacio_principal()?;
        let mut lista =
            vec![json!({"nombre":PRINCIPAL,"aviso":"","total":principal.0,"libre":principal.1})];
        let mut en_copias = if copias.is_empty() { PRINCIPAL } else { "" }.to_owned();
        for n in reg.nombres() {
            let aviso = reg.estado(&n).err();
            let espacio = reg.espacio(&n);
            if de_copias(&n) {
                en_copias = n.clone();
            }
            lista.push(
                json!({"nombre":n,"aviso":aviso.unwrap_or_default(),"total":espacio.map(|x|x.0),
                "libre":espacio.map(|x|x.1)}),
            );
        }
        let cosas: Vec<Value> = cosas
            .iter()
            .map(|c| {
                let bytes: i64 = c
                    .discos
                    .iter()
                    .filter_map(|d| discos.get(d))
                    .map(|d| d.medida.ocupado)
                    .sum();
                let donde = c.discos.first().and_then(|d| reg.donde(d));
                json!({"tipo":c.tipo,"id":c.id,"nombre":c.nombre,"quien":c.quien,"motivo":c.motivo,
                    "almacen":donde.unwrap_or_else(||PRINCIPAL.into()),"bytes":bytes})
            })
            .collect();
        let elegido = |u| reg.uso(u).unwrap_or_else(|| PRINCIPAL.into());
        let traslado = coger(&self.traslado).as_ref().map(|t| {
            json!({"nombre":t.nombre,"a":t.a,"hecho":t.hecho,"total":t.total,"fase":t.fase,"texto":t.texto})
        });
        let otros_servidores: bool =
            self.estado()?
                .bd
                .0
                .query_row("SELECT EXISTS(SELECT 1 FROM nodos)", [], |r| r.get(0))?;
        let res = json!({"almacenes":lista,"cosas":cosas,"traslado":traslado,"otros_servidores":otros_servidores,
            "elegidos":{"escritorios":elegido(USOS[0]),"plantillas":elegido(USOS[1]),"copias":en_copias}});
        Ok(sesion::json_respuesta(StatusCode::OK, res))
    }
    /// `None` es el de siempre. Los demás, solo por su nombre y montados.
    fn destino(&self, d: &Value) -> Result<Option<String>, Fallo> {
        let n = d["almacen"].as_str().unwrap_or_default();
        if n == PRINCIPAL {
            return Ok(None);
        }
        if !self.almacenes.nombres().iter().any(|x| x == n) {
            return Err(Fallo::Problema(
                StatusCode::NOT_FOUND,
                "Ese almacén no existe.".into(),
            ));
        }
        let montado = self.almacenes.estado(n);
        montado.map_err(|e| Fallo::Problema(StatusCode::CONFLICT, e))?;
        Ok(Some(n.to_owned()))
    }
    fn usar_almacen(self: &Arc<Self>, huella: &str, d: &Value) -> Result<Respuesta, Error> {
        let destino = self.destino(d)?;
        let uso = d["uso"].as_str().unwrap_or_default();
        if uso == "copias" {
            return self.copias_en(huella, destino.as_deref());
        }
        let Some(uso) = USOS.into_iter().find(|u| *u == uso) else {
            return Ok(error(StatusCode::BAD_REQUEST, "Revisa para qué es."));
        };
        let nombre = destino.as_deref().unwrap_or(PRINCIPAL);
        self.escribir(huella, true, |_, _, _| {
            Ok(((), Some(format!("Guarda {uso} en el almacén «{nombre}»"))))
        })?;
        self.almacenes.usar(uso, destino.as_deref());
        Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok":true})))
    }
    /// Las copias siguen con sus ajustes de siempre: solo cambia su carpeta.
    fn copias_en(&self, huella: &str, destino: Option<&str>) -> Result<Respuesta, Error> {
        let carpeta = match destino.and_then(|n| self.almacenes.raiz(n)) {
            None => String::new(),
            Some(c) => {
                let c = c.join("copias");
                if let Err(e) = std::fs::create_dir(&c)
                    && e.kind() != std::io::ErrorKind::AlreadyExists
                {
                    if e.kind() == std::io::ErrorKind::StorageFull {
                        return Ok(error(
                            StatusCode::INSUFFICIENT_STORAGE,
                            "No queda sitio en ese almacén. Libera sitio y vuelve a intentarlo.",
                        ));
                    }
                    return Ok(error(
                        StatusCode::CONFLICT,
                        "No se puede crear la carpeta de copias en ese almacén.",
                    ));
                }
                c.to_string_lossy().into_owned()
            }
        };
        let mut aj = copias::ajustes(&self.estado()?.bd.0)?;
        aj["carpeta"] = json!(carpeta);
        Ok(self.ajustar_copias(huella, &aj)?)
    }
    fn mover(self: &Arc<Self>, huella: &str, d: &Value) -> Result<Respuesta, Error> {
        let destino = self.destino(d)?;
        let a = destino.clone().unwrap_or_else(|| PRINCIPAL.into());
        let (cosas, motor) = self.mirar_cosas()?;
        let id = d["id"].as_str().unwrap_or_default();
        let tipo = d["tipo"].as_str().unwrap_or_default();
        if tipo == "escritorio" && nodos::de(&self.estado()?.bd.0, id)?.is_some() {
            return Ok(error(StatusCode::CONFLICT, nodos::AUN_NO));
        }
        let Some(cosa) = cosas.into_iter().find(|c| c.id == id && c.tipo == tipo) else {
            return Ok(error(StatusCode::NOT_FOUND, "Eso ya no está."));
        };
        let no = |s: &str| Ok(error(StatusCode::CONFLICT, s));
        if !cosa.motivo.is_empty() {
            return no(cosa.motivo);
        }
        let prefijo = motor.prefijo().to_owned();
        let mut discos = vec![];
        for v in &cosa.discos {
            if self.almacenes.donde(v) == destino {
                continue;
            }
            if let Some(e) = motor.averia(v) {
                return no(&e);
            }
            // El segundo disco nace con el primer encendido: si aún no está, nacerá junto al otro.
            if Some(v) != cosa.discos.first() && !motor.existe_disco(v)? {
                continue;
            }
            let Some(x) = motor.contenido(v)? else {
                return no("No se puede leer uno de sus discos.");
            };
            discos.push(Disco {
                viejo: v.clone(),
                nuevo: renombrar(&prefijo, &cosa),
                base: x.base,
                capacidad: x.capacidad,
                largo: i64::try_from(x.largo)?,
            });
        }
        if discos.is_empty() {
            return no("Ya está en ese almacén.");
        }
        let hace_falta: i64 = discos.iter().map(|d| d.largo).sum();
        let libre = match &destino {
            Some(n) => self.almacenes.espacio(n).map_or(0, |x| x.1),
            None => motor.espacio_principal()?.1,
        };
        if libre.saturating_sub(hace_falta) < MARGEN {
            let gb = |b: i64| (b.max(0) as f64 / motor::GIB as f64 * 10.).ceil() / 10.;
            return Ok(error(
                StatusCode::INSUFFICIENT_STORAGE,
                &format!(
                    "No cabe en «{a}»: hacen falta {} GB y deben quedar otros 5 GB libres. Hay {} GB.",
                    gb(hace_falta),
                    gb(libre)
                ),
            ));
        }
        {
            let mut t = coger(&self.traslado);
            if t.as_ref().is_some_and(|t| t.fase == "moviendo") {
                return no("Ya se está moviendo otra cosa. Espera a que termine.");
            }
            // Primero se avisa a quien cuida los discos y luego se vuelve a mirar: así no se cruzan.
            self.estado()?.moviendo = cosa.discos.clone();
            let apuntado = self.escribir(huella, true, |bd, _, _| {
                let cuidando = cuidandose(bd)?;
                if cosa.discos.iter().any(|d| cuidando.contains(d)) {
                    return Err(Fallo::Problema(StatusCode::CONFLICT, CUIDANDOSE.into()));
                }
                let que = format!("Mueve «{}» al almacén «{a}»", cosa.nombre);
                Ok(((), Some(que)))
            });
            if let Err(e) = apuntado {
                self.estado()?.moviendo.clear();
                return match e {
                    Fallo::Problema(_, s) => no(&s),
                    e => Err(e.into()),
                };
            }
            *t = Some(Traslado {
                nombre: cosa.nombre.clone(),
                a: a.clone(),
                hecho: 0,
                total: 2 * u64::try_from(hace_falta)?,
                fase: "moviendo",
                texto: String::new(),
            });
        }
        let p = self.clone();
        std::thread::Builder::new().spawn(move || {
            let hecho = p.trasladar(&cosa, &discos, destino.as_deref());
            for d in &discos {
                p.almacenes.libre(&d.nuevo);
            }
            if let Ok(mut e) = p.estado() {
                e.moviendo.clear();
            }
            let (fase, texto) = match hecho {
                Ok(()) => ("hecho", String::new()),
                Err(e) => {
                    eprintln!("mover {} {}: {e}", cosa.tipo, cosa.id);
                    let lleno = matches!(&e, Fallo::Interno(e) if e
                        .downcast_ref::<std::io::Error>()
                        .is_some_and(|e| e.kind() == std::io::ErrorKind::StorageFull))
                        || sin_sitio(&e.to_string());
                    let justo = destino
                        .as_deref()
                        .and_then(|n| p.almacenes.espacio(n))
                        .is_some_and(|x| x.1 < hace_falta);
                    let porque = match e {
                        _ if lleno || justo => {
                            format!(
                                "No queda sitio en «{a}». Libera sitio allí y vuelve a intentarlo."
                            )
                        }
                        Fallo::Problema(_, s) => s,
                        _ => format!(
                            "No se ha podido mover a «{a}». Vuelve a intentarlo y, si sigue igual, avisa a quien administra el servidor."
                        ),
                    };
                    ("mal", format!("{porque} {SIGUE}"))
                }
            };
            if let Some(t) = &mut *coger(&p.traslado) {
                (t.fase, t.texto) = (fase, texto);
            }
        })?;
        Ok(sesion::json_respuesta(
            StatusCode::ACCEPTED,
            json!({"ok":true}),
        ))
    }
    fn trasladar(&self, cosa: &Cosa, discos: &[Disco], destino: Option<&str>) -> Result<(), Fallo> {
        let escritorio = cosa.tipo == "escritorio";
        // La reserva del escritorio va aparte de la obra: dura hasta haberle devuelto su estado. Si se soltara con la obra,
        // las faenas lo verían «copiando» y libre, y lo darían por una copia interrumpida.
        let mut guarda = Obra::nueva(self);
        let obra = Obra::nueva(self);
        let mut antes = None;
        if escritorio {
            // Ocupado desde aquí: nadie lo inicia ni lo cambia mientras tanto. Si se corta, el arranque lo deja parado.
            guarda.reservar_escritorio(&cosa.id)?;
            antes = self.escribir_solo(|t| {
                let e: Option<String> = t
                    .query_row(
                        "SELECT estado FROM escritorios WHERE id=? AND estado IN('apagado','error')",
                        [&cosa.id],
                        |f| f.get(0),
                    )
                    .optional()?;
                t.execute(
                    "UPDATE escritorios SET estado='copiando' WHERE id=? AND estado IN('apagado','error')",
                    [&cosa.id],
                )?;
                Ok(e)
            })?;
            if antes.is_none() {
                return Err(Fallo::Problema(
                    StatusCode::CONFLICT,
                    "Tiene que estar parado.".into(),
                ));
            }
        }
        let hecho =
            self.copiar_y_cambiar((obra, &mut guarda), cosa, discos, destino, antes.as_deref());
        if hecho.is_err() && escritorio {
            let mut e = self.estado()?;
            e.bd.a_la_vez(|t| {
                t.execute(
                    "UPDATE escritorios SET estado=?2 WHERE id=?1 AND estado='copiando'",
                    [&cosa.id, antes.as_deref().unwrap_or("apagado")],
                )?;
                Ok(())
            })?;
            guarda.cogidas().clear();
        }
        hecho
    }
    fn escribir_solo<T>(
        &self,
        f: impl FnOnce(&rusqlite::Transaction<'_>) -> Result<T, Error>,
    ) -> Result<T, Error> {
        self.estado()?.bd.a_la_vez(f)
    }
    fn copiar_y_cambiar(
        &self,
        (mut obra, guarda): (Obra<'_>, &mut Obra<'_>),
        cosa: &Cosa,
        discos: &[Disco],
        destino: Option<&str>,
        antes: Option<&str>,
    ) -> Result<(), Fallo> {
        let sigue = |n: u64| {
            if let Some(t) = &mut *coger(&self.traslado) {
                t.hecho = (t.hecho + n).min(t.total);
            }
        };
        let cuenta = |datos| Cuenta {
            datos,
            resumen: Sha256::new(),
            sigue: &sigue,
        };
        for d in discos {
            obra.reservar(&d.viejo)?;
        }
        let mal = |s: &str| Fallo::Problema(StatusCode::CONFLICT, s.into());
        for d in discos {
            self.almacenes.destino(&d.nuevo, destino);
            let motor = obra.apartar(&d.nuevo)?;
            obra.anotar(&d.nuevo, d.capacidad, d.base.clone());
            let sello = motor.contenido(&d.viejo)?.map(|x| x.sello);
            // Se compara con lo que se manda, que ya nombra la base donde está ahora.
            let de = motor.leer_disco(&d.viejo)?;
            let mut original = cuenta(motor.con_la_base_de_aqui(de, d.base.as_deref())?);
            motor.prever(&d.nuevo, u64::try_from(d.largo).unwrap_or_default());
            motor.recibir(&d.nuevo, &mut original, d.base.as_deref())?;
            let original: [u8; 32] = original.resumen.finalize().into();
            if resumen(cuenta(motor.releer(&d.nuevo)?))? != original {
                return Err(mal("La copia no coincide con el original."));
            }
            if motor.contenido(&d.viejo)?.map(|x| x.sello) != sello {
                return Err(mal("El disco ha cambiado mientras se copiaba."));
            }
        }
        // Si entretanto ha nacido algo encima del disco de antes, no se cambia nada.
        let motor = self.estado()?.motor.clone().al_dia()?;
        let encima = motor.inventario()?.into_values().any(|x| {
            let base = x.base.as_deref();
            discos.iter().any(|d| base == Some(d.viejo.as_str()))
        });
        if encima {
            return Err(mal("Ha nacido un disco que sale de este."));
        }
        obra.terminar_soltando(guarda.cogidas(), |t, _| {
            for d in discos {
                let cambio = [&d.nuevo, &d.viejo];
                let n = if cosa.tipo == "escritorio" {
                    t.execute("UPDATE escritorios SET volumen=?1 WHERE volumen=?2", cambio)?
                        + t.execute("UPDATE escritorios SET disco2=?1 WHERE disco2=?2", cambio)?
                        + t.execute("UPDATE puntos SET volumen=?1 WHERE volumen=?2", cambio)?
                        + t.execute(
                            "UPDATE puntos_disco2 SET volumen=?1 WHERE volumen=?2",
                            cambio,
                        )?
                } else {
                    t.execute("UPDATE plantillas SET volumen=?1 WHERE volumen=?2", cambio)?
                };
                // Uno de otro servidor puede haber nacido de ella mientras se copiaba: el inventario de aquí no lo ve.
                if n == 0 || copias::usado(t, &d.viejo)? || salen_alli(t)?.contains(&d.viejo) {
                    return Err("Ha cambiado mientras se movía.".into());
                }
                t.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [&d.viejo])?;
                t.execute("DELETE FROM sobrantes WHERE volumen=?", [&d.nuevo])?;
            }
            if let Some(estado) = antes {
                t.execute(
                    "UPDATE escritorios SET estado=?2 WHERE id=?1 AND estado='copiando'",
                    [&cosa.id, estado],
                )?;
            }
            Ok(())
        })?;
        #[cfg(test)]
        if let Ok(r) = self.real() {
            r.cola.parar_aqui();
        }
        // Ya está movido. Si ahora no se puede quitar lo de antes, se quitará más tarde.
        let limpio = self
            .estado()
            .and_then(|mut e| equipo::apagado::limpiar(&mut e));
        if let Err(e) = limpio {
            eprintln!("Quedan discos sin recoger: {e}");
        }
        Ok(())
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn un_fallo_al_mirar_los_discos_no_es_un_500() {
        for m in [
            "error: cannot allocate 9 bytes in file 'x': No space left on device [code=38]",
            "database or disk is full",
        ] {
            let (c, texto) = averia_de_almacenes(m);
            assert_eq!(c, StatusCode::INSUFFICIENT_STORAGE, "{m}");
            assert!(texto.contains("Libera sitio"), "{texto}");
        }
        for m in [
            "El programa que mueve los escritorios no contesta. Espera un momento.",
            "error: End of file while reading data: Input/output error",
        ] {
            let (c, texto) = averia_de_almacenes(m);
            assert_eq!(c, StatusCode::SERVICE_UNAVAILABLE, "{m}");
            assert!(texto.contains("vuelve a intentarlo"), "{texto}");
        }
    }
}
