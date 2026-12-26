//! Traer: se sube por trozos, se comprueba entero sin fiarse de nada y, visto lo que trae, se guarda como plantilla propia.
use super::paquete::{self, DISCO, Indice, PORTADA, PRACTICAS, VARIABLES};
use super::{disco::Formato, disco::Que, *};
use std::{
    fs::File,
    io::{self, Read, Seek, SeekFrom},
};
use tokio::io::{AsyncSeekExt, AsyncWriteExt};

const TROZO: u64 = 64 << 20;

fn tam_de(carpeta: &Path) -> u64 {
    fs::metadata(carpeta.join("origen")).map_or(0, |m| m.len())
}
fn gib(n: i64) -> u64 {
    (n.max(0) as u64).saturating_mul(motor::GIB as u64)
}

/// Lo que se sube acaba siendo una plantilla: quien no puede tener otra, tampoco esto.
fn cabe_otra(c: &Contexto<'_>) -> Res<()> {
    let grupo: String =
        c.bd.query_row(
            "SELECT grupo FROM personas WHERE id=?",
            [c.persona.id],
            |r| r.get(0),
        )
        .map_err(Error::from)?;
    match crear::limites(c, c.persona, &grupo, "", 0, true, crear::Alta::Plantilla)? {
        Some(f) => Err(Fallo::Hecho(f)),
        None => Ok(()),
    }
}

pub(super) fn nueva(c: &mut Contexto<'_>) -> Res<Cambio> {
    let d = c.datos;
    let archivo: String = d["archivo"]
        .as_str()
        .unwrap_or("")
        .rsplit(['/', '\\'])
        .next()
        .unwrap_or("")
        .chars()
        .filter(|x| !x.is_control())
        .take(255)
        .collect();
    let archivo = archivo.trim();
    if archivo.is_empty() {
        return mal("Elige un archivo.");
    }
    let tam = d["tam"].as_u64().unwrap_or(0);
    if tam == 0 {
        return mal("Elige un archivo que no esté vacío.");
    }
    let max = max_gb(c.bd)?;
    if tam > gib(max.saturating_add(max / 8).saturating_add(1)) {
        return Err(Fallo::Aviso(
            StatusCode::PAYLOAD_TOO_LARGE,
            format!("El archivo ocupa demasiado: el disco máximo son {max} GB."),
        ));
    }
    cabe_otra(c)?;
    let raiz = raiz(c.bd)?;
    let apalabrado: u64 = todas(&raiz)
        .iter()
        .filter(|x| x.1.estado == "subiendo")
        .map(|x| x.1.tam.saturating_sub(tam_de(&x.0)))
        .sum();
    // El archivo y lo que se saca de él están a la vez.
    let hace_falta = tam.saturating_mul(2).saturating_add(RESERVA);
    let pozo = espacio::libre_para_plantillas(c.motor)?.max(0) as u64;
    if libre(raiz.parent().unwrap_or(&raiz))?.saturating_sub(apalabrado) < hace_falta
        || pozo < tam.saturating_add(RESERVA)
    {
        return sin_sitio();
    }
    let (_, f) = abrir_viaje(
        c,
        Ficha {
            nombre: archivo.to_owned(),
            tam,
            estado: "subiendo".into(),
            ..Ficha::default()
        },
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":f.id,"trozo":TROZO}),
        Some(format!("Empieza a subir la plantilla «{archivo}»")),
    ))
}

struct Trozo {
    carpeta: PathBuf,
    ficha: Ficha,
    desde: u64,
    largo: u64,
    cortar: Arc<AtomicBool>,
}

/// Comprueba el turno y lo aparta: nadie más escribe en él hasta «terminar».
fn reservar(c: &mut Contexto<'_>, largo: Option<u64>) -> Res<Trozo> {
    let (carpeta, ficha) = gobernada(c, c.camino[1])?;
    if ficha.sale || ficha.dueno != c.persona.id {
        return falta("Ese archivo ya no está.");
    }
    let mut v = vivos();
    let vivo = v.entry(carpeta.clone()).or_default();
    if ficha.estado != "subiendo" || vivo.ocupado {
        return conflicto("Esa subida no está esperando datos.".into());
    }
    let recibido = tam_de(&carpeta);
    let desde = sesion::consultas::parametros(c.uri)
        .unwrap_or_default()
        .get("desde")
        .and_then(|s| s.parse::<u64>().ok());
    if desde != Some(recibido) {
        return Err(Fallo::Hecho(Cambio::json(
            StatusCode::CONFLICT,
            json!({"error":"La subida sigue por otro punto.","recibido":recibido}),
            None,
        )));
    }
    let Some(largo) = largo.filter(|&n| n > 0 && n <= TROZO && recibido + n <= ficha.tam) else {
        return Err(Fallo::Aviso(
            StatusCode::PAYLOAD_TOO_LARGE,
            "El trozo no tiene el tamaño esperado.".into(),
        ));
    };
    if libre(&carpeta)? < RESERVA.saturating_add(largo) {
        return sin_sitio();
    }
    vivo.ocupado = true;
    let cortar = vivo.cortar.clone();
    Ok(Trozo {
        carpeta,
        ficha,
        desde: recibido,
        largo,
        cortar,
    })
}

pub(crate) async fn recibir(p: Arc<PortalSolo>, r: Peticion, q: Quien) -> Result<Respuesta, Error> {
    let largo = r
        .headers()
        .get(header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok()?.parse().ok());
    let portal = p.clone();
    let (res, trozo) = tokio::task::spawn_blocking(move || {
        let mut trozo = None;
        let res = portal.operar(&q, Rol::Docente, |c| {
            resolver(reservar(c, largo).map(|t| {
                trozo = Some(t);
                Cambio::json(StatusCode::OK, json!({}), None)
            }))
        })?;
        Ok::<_, Error>((res, trozo))
    })
    .await??;
    let Some(t) = trozo else {
        return Ok(res);
    };
    if !res.status().is_success() {
        soltar(&t.carpeta, &t.cortar);
        return Ok(res);
    }
    // Va aparte: si quien sube se marcha, lo que ha llegado se aprovecha igual.
    tokio::spawn(async move {
        let escrito = copiar(r.into_body(), &t).await;
        terminar(t, escrito)
    })
    .await?
}

async fn copiar(mut cuerpo: Incoming, t: &Trozo) -> Result<(), Error> {
    let mut f = tokio::fs::OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(false)
        .mode(0o600)
        .open(t.carpeta.join("origen"))
        .await?;
    if f.metadata().await?.len() != t.desde {
        f.set_len(t.desde).await?;
    }
    f.seek(io::SeekFrom::Start(t.desde)).await?;
    let (mut va, mut fallo) = (0, None);
    while !t.cortar.load(Ordering::SeqCst) {
        let Ok(Some(Ok(x))) = tokio::time::timeout(Duration::from_secs(60), cuerpo.frame()).await
        else {
            break; // el final, un corte o demasiado silencio
        };
        if let Ok(dato) = x.into_data() {
            va += dato.len() as u64;
            if va > t.largo {
                return Err("Petición no válida.".into());
            }
            // Si no cabe, se sigue leyendo: quien sube tiene que poder recibir la explicación.
            if fallo.is_none() {
                fallo = f.write_all(&dato).await.err();
            }
        }
    }
    if let Some(e) = fallo.map_or(f.flush().await.err(), Some) {
        // Lo que haya llegado de este trozo se suelta: no quita sitio y se vuelve a mandar.
        let _ = f.set_len(t.desde).await;
        return Err(e.into());
    }
    Ok(())
}

fn terminar(mut t: Trozo, escrito: Result<(), Error>) -> Result<Respuesta, Error> {
    if t.cortar.load(Ordering::SeqCst) {
        soltar(&t.carpeta, &t.cortar);
        return Ok(error(StatusCode::NOT_FOUND, "Ese archivo ya no está."));
    }
    soltar(&t.carpeta, &t.cortar);
    if let Err(e) = &escrito
        && almacenes_portal::sin_sitio(&e.to_string())
    {
        return Ok(error(StatusCode::INSUFFICIENT_STORAGE, GRANDE));
    }
    escrito?;
    let recibido = tam_de(&t.carpeta);
    let listo = recibido == t.ficha.tam;
    t.ficha.tocado = segundos()?;
    if listo {
        t.ficha.estado = "comprobando".into();
    }
    apuntar(&t.carpeta, &t.cortar, &t.ficha);
    if listo {
        lanzar(t.carpeta, t.ficha);
    }
    Ok(sesion::json_respuesta(
        StatusCode::OK,
        json!({"recibido":recibido,"listo":listo}),
    ))
}

pub(super) fn lanzar(carpeta: PathBuf, mut f: Ficha) {
    let (cortar, pct) = ocupar(&carpeta);
    std::thread::spawn(move || {
        let _turno = TURNO.lock().unwrap_or_else(PoisonError::into_inner);
        if !cortar.load(Ordering::SeqCst) {
            let hecho = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                comprobar(&carpeta, &f, &cortar, &pct)
            }))
            .unwrap_or_else(|_| Err("No se ha podido leer el archivo.".into()));
            match hecho {
                Ok(info) => {
                    f.nombre.clone_from(&info.nombre);
                    f.info = Some(info);
                    f.estado = "listo".into();
                    let _ = fs::remove_file(carpeta.join("origen"));
                }
                Err(e) => {
                    f.estado = "error".into();
                    f.aviso = e;
                    vaciar(&carpeta);
                }
            }
            f.tocado = segundos().unwrap_or(f.tocado);
            apuntar(&carpeta, &cortar, &f);
        }
        soltar(&carpeta, &cortar);
    });
}

/// Saca las partes a sus archivos, con sus resúmenes, y mira cada una.
fn comprobar(
    carpeta: &Path,
    f: &Ficha,
    cortar: &Arc<AtomicBool>,
    pct: &AtomicU8,
) -> Result<Info, String> {
    let interno = |e: io::Error| {
        if almacenes_portal::sin_sitio(&e.to_string()) {
            GRANDE.to_owned()
        } else {
            "No se ha podido leer el archivo.".to_owned()
        }
    };
    let mut origen = File::open(carpeta.join("origen")).map_err(interno)?;
    let max = gib(f.max_gb);
    let (indice, partes) = paquete::abrir(&origen, max)?;
    if indice.tam == 0 || indice.tam > max {
        return Err(format!(
            "El disco mide {} GB por dentro y el máximo son {} GB.",
            indice.tam.div_ceil(motor::GIB as u64),
            f.max_gb
        ));
    }
    let total: u64 = partes.iter().map(|x| x.0.bytes).sum();
    if libre(carpeta).map_err(|_| interno(io::ErrorKind::Other.into()))?
        < total.saturating_add(RESERVA)
    {
        return Err(GRANDE.into());
    }
    let mut hecho = 0;
    for (p, e) in &partes {
        origen.seek(SeekFrom::Start(e.desde)).map_err(interno)?;
        // El nombre es uno de la lista cerrada: nunca una ruta.
        let mut sale = File::create(carpeta.join(&p.nombre)).map_err(interno)?;
        let (n, resumen) =
            paquete::resumir(&mut (&mut origen).take(e.largo), &mut sale, &mut |n| {
                pct.store(
                    ((hecho + n).saturating_mul(80) / total.max(1)) as u8,
                    Ordering::SeqCst,
                );
                !cortar.load(Ordering::SeqCst)
            })
            .map_err(interno)?;
        if n != p.bytes || resumen != p.sha256 {
            return Err(format!(
                "La parte «{}» no coincide con su resumen: el archivo se ha estropeado al descargarlo o lo han cambiado.",
                p.nombre
            ));
        }
        hecho += n;
    }
    let disco = carpeta.join(DISCO);
    let abierto = File::open(&disco).map_err(interno)?;
    // Lo primero, sin `qemu-img`: nada que apunte a otro archivo, ni cifrado.
    let Que::Disco(Formato::Qcow2, _) = disco::reconocer(&abierto)? else {
        return Err("El disco del archivo no es un qcow2.".into());
    };
    let dentro = qemu::mirar(carpeta, &disco, Formato::Qcow2, cortar)?;
    if dentro != indice.tam {
        return Err("El disco no mide lo que dice el archivo.".into());
    }
    qemu::entero(carpeta, &disco, Formato::Qcow2, cortar)?;
    let tiene = |n: &str| indice.partes.iter().any(|x| x.nombre == n);
    if tiene(PORTADA) {
        // Se dibuja otra vez: de la imagen que llega no se guarda nada.
        let d = fs::read(carpeta.join(PORTADA)).map_err(interno)?;
        let foto = portadas::dibujar(&d).ok_or("La portada del archivo no es una imagen.")?;
        fs::write(carpeta.join(PORTADA), foto).map_err(interno)?;
    }
    if tiene(VARIABLES) {
        variables(carpeta, &indice)?;
    }
    let practicas = if tiene(PRACTICAS) {
        practicas_de(carpeta)?
    } else {
        vec![]
    };
    let ocupa = indice
        .partes
        .iter()
        .find(|x| x.nombre == DISCO)
        .map_or(0, |x| x.bytes);
    let titulos = practicas
        .iter()
        .filter_map(|x| x["titulo"].as_str().map(str::to_owned))
        .collect();
    let d = serde_json::to_vec(&indice).map_err(|e| e.to_string())?;
    fs::write(carpeta.join(paquete::INDICE), d).map_err(interno)?;
    Ok(Info {
        portada: tiene(PORTADA),
        nombre: indice.nombre,
        detalle: indice.detalle,
        sistema: indice.sistema,
        uefi: indice.uefi,
        ram: indice.ram,
        cpu: indice.cpu,
        tam: dentro,
        ocupa,
        practicas: titulos,
    })
}

/// Las variables UEFI: un volumen de firmware, o un qcow2 que no apunte a nada.
fn variables(carpeta: &Path, indice: &Indice) -> Result<(), String> {
    let mal = || "Las variables UEFI del archivo no lo son.".to_owned();
    if !indice.uefi {
        return Err(mal());
    }
    let ruta = carpeta.join(VARIABLES);
    let mut c = [0; 44];
    File::open(&ruta)
        .and_then(|mut f| f.read_exact(&mut c))
        .map_err(|_| mal())?;
    // Lo que empieza como un qcow2 se juzga como tal: en el sitio de «_FVH» podría llevar cualquier cosa.
    // El firmware de verdad empieza con dieciséis ceros: así no pasa otro formato de disco con la marca puesta.
    let vale = if c.starts_with(b"QFI\xfb") {
        matches!(
            disco::reconocer(&File::open(&ruta).map_err(|_| mal())?),
            Ok(Que::Disco(Formato::Qcow2, _))
        )
    } else {
        c[..16] == [0; 16] && &c[40..44] == b"_FVH"
    };
    if !vale {
        return Err(mal());
    }
    Ok(())
}

/// Las prácticas ya revisadas con las mismas reglas que si se escribieran a mano.
fn practicas_de(carpeta: &Path) -> Result<Vec<Value>, String> {
    let mal = || "Las prácticas del archivo no se entienden.".to_owned();
    let d = fs::read(carpeta.join(PRACTICAS)).map_err(|_| mal())?;
    if paquete::hondo(&d) {
        return Err(mal());
    }
    let l: Vec<Value> = serde_json::from_slice(&d).map_err(|_| mal())?;
    if l.len() > paquete::MAX_PRACTICAS {
        return Err("El archivo trae demasiadas prácticas.".into());
    }
    l.iter()
        .map(|x| practicas::de_fuera(x).ok_or_else(mal))
        .collect()
}

struct Plan {
    carpeta: PathBuf,
    ficha: Ficha,
    indice: Indice,
    nombre: String,
    detalle: String,
    volumen: String,
    nvram: String,
    practicas: Vec<Value>,
    cortar: Arc<AtomicBool>,
    pct: Arc<AtomicU8>,
}

/// La plantilla aparece ya, «guardando» y sin disco: «Obra» no escribe en uno que ya esté apuntado.
fn anotar_nueva(c: &mut Contexto<'_>) -> Res<(Cambio, Plan)> {
    let (carpeta, mut f) = gobernada(c, c.camino[1])?;
    if f.sale || f.dueno != c.persona.id {
        return conflicto("Solo puede guardarla quien la ha subido.".into());
    }
    let listo = f.estado == "listo" && !vivos().get(&carpeta).is_some_and(|x| x.ocupado);
    let Some(info) = f.info.clone().filter(|_| listo) else {
        return conflicto("Esa subida no está lista.".into());
    };
    let max = max_gb(c.bd)?;
    if info.tam > gib(max) {
        return conflicto(format!("El disco no cabe en el máximo de {max} GB."));
    }
    if (espacio::libre_para_plantillas(c.motor)?.max(0) as u64) < info.ocupa.saturating_add(RESERVA)
    {
        return sin_sitio();
    }
    let d = c.datos;
    let pedido =
        |k: &str, serie: &str| json!({k: d.get(k).cloned().unwrap_or_else(|| serie.into())});
    let nombre = claves::texto(
        &pedido("nombre", &info.nombre),
        "nombre",
        "el nombre de la plantilla",
        40,
    )?;
    let detalle = claves::opcional(
        &pedido("detalle", &info.detalle),
        "detalle",
        "la descripción",
        140,
    )?;
    cabe_otra(c)?;
    let roto = |_| Error::from("Falta lo comprobado.");
    let indice: Indice =
        serde_json::from_slice(&fs::read(carpeta.join(paquete::INDICE)).map_err(roto)?)
            .map_err(Error::from)?;
    let practicas = if d["practicas"] != false && !info.practicas.is_empty() {
        practicas_de(&carpeta)?
    } else {
        vec![]
    };
    // Nada del archivo sirve de identificador ni de nombre de disco.
    let t = crear::clave();
    let de = format!("{}-plantilla-{t}", c.motor.prefijo());
    let volumen = format!("{de}.qcow2");
    let nvram = if indice.partes.iter().any(|x| x.nombre == VARIABLES) {
        format!("{de}-{:08x}-vars.fd", rand::random::<u32>())
    } else {
        String::new()
    };
    c.bd.execute(
        "INSERT INTO plantillas(id,nombre,detalle,volumen,estado,creado,dueno) VALUES(?,?,?,'ninguno','guardando',?,?)",
        params![t, nombre, detalle, c.ahora, c.persona.id],
    )?;
    f.estado = "guardando".into();
    f.aviso.clear();
    f.plantilla = t.clone();
    f.tocado = c.ahora;
    let cambio = Cambio::json(
        StatusCode::ACCEPTED,
        json!({"id":t}),
        Some(format!("Trae la plantilla «{nombre}» de un archivo")),
    );
    let (cortar, pct) = ocupar(&carpeta);
    let plan = Plan {
        carpeta,
        ficha: f,
        indice,
        nombre,
        detalle,
        volumen,
        nvram,
        practicas,
        cortar,
        pct,
    };
    Ok((cambio, plan))
}

pub(crate) async fn guardar(p: Arc<PortalSolo>, q: Quien, datos: Option<Value>) -> Respuesta {
    let hecho = tokio::task::spawn_blocking(move || {
        let mut plan = None;
        let res = p
            .estado()?
            .operar(&p, &q, (Rol::Docente, false), datos, &[], |c| {
                resolver(anotar_nueva(c).map(|(cambio, x)| {
                    plan = Some(x);
                    cambio
                }))
            });
        let Some(plan) = plan else {
            return res;
        };
        match &res {
            Ok(r) if r.status().is_success() => {
                escribir(&plan.carpeta, &plan.ficha)?;
                std::thread::spawn(move || al_almacen(&p, plan));
            }
            _ => soltar(&plan.carpeta, &plan.cortar),
        }
        res
    })
    .await;
    match hecho {
        Ok(Ok(r)) => r,
        _ => averia(),
    }
}

/// Lee contando y se corta si se cancela.
struct Contado {
    f: File,
    hecho: u64,
    total: u64,
    cortar: Arc<AtomicBool>,
    pct: Arc<AtomicU8>,
}
impl Read for Contado {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        if self.cortar.load(Ordering::SeqCst) {
            return Err(io::Error::other("Cancelado."));
        }
        let n = self.f.read(b)?;
        self.hecho += n as u64;
        let pct = self.hecho.saturating_mul(100) / self.total.max(1);
        self.pct.store(pct.min(99) as u8, Ordering::SeqCst);
        Ok(n)
    }
}

fn meter(p: &PortalSolo, plan: &Plan) -> Result<(), Error> {
    let _turno = p.turno_discos();
    let mut obra = copias::Obra::nueva(p);
    let mut poner = |parte: &str, volumen: &str, capacidad: Option<u64>| -> Result<(), Error> {
        let f = File::open(plan.carpeta.join(parte))?;
        let total = f.metadata()?.len();
        let mut datos = Contado {
            f,
            hecho: 0,
            total,
            cortar: plan.cortar.clone(),
            pct: plan.pct.clone(),
        };
        let capacidad = i64::try_from(capacidad.unwrap_or(total))?;
        obra.meter(volumen, capacidad, &mut datos, total)
            .map_err(|e| e.to_string())?;
        Ok(())
    };
    poner(DISCO, &plan.volumen, Some(plan.indice.tam))?;
    if !plan.nvram.is_empty() {
        poner(VARIABLES, &plan.nvram, None)?;
    }
    let x = &plan.indice;
    let equipo = serde_json::to_string(&x.equipo)?;
    let visores = if x.visores.is_null() {
        String::new()
    } else {
        equipo::visores(&x.visores)?
    };
    let (id, dueno) = (&plan.ficha.plantilla, plan.ficha.dueno);
    let portada = x
        .partes
        .iter()
        .any(|p| p.nombre == PORTADA)
        .then(|| (segundos().unwrap_or(1.) * 1000.) as i64);
    obra.terminar(|t, ahora| {
        let n = t.execute(
            "UPDATE plantillas SET estado='lista',volumen=?,nombre=?,detalle=?,equipo=?,nvram=?,windows=?,portada=? WHERE id=? AND estado='guardando'",
            params![plan.volumen, plan.nombre, plan.detalle, equipo, plan.nvram, visores, portada, id],
        )?;
        if n != 1 || plan.cortar.load(Ordering::SeqCst) {
            return Err("La plantilla ya no está esperando el disco.".into());
        }
        for x in &plan.practicas {
            practicas::poner(t, x, id, dueno, ahora)?;
        }
        Ok(())
    })
    .map_err(|e| e.to_string())?;
    // Ya apuntada, la portada a su sitio. Si no se puede, se queda sin ella.
    if portada.is_some() {
        let carpeta = p.datos.join("portadas");
        if let Err(e) = crear_carpeta(&carpeta).and_then(|()| {
            fs::copy(
                plan.carpeta.join(PORTADA),
                carpeta.join(format!("{id}.jpg")),
            )
        }) {
            eprintln!("No se ha podido poner la portada: {e}");
        }
    }
    Ok(())
}

fn al_almacen(p: &PortalSolo, plan: Plan) {
    let hecho = meter(p, &plan);
    let mut f = plan.ficha.clone();
    if let Err(e) = &hecho {
        eprintln!("No se ha podido guardar una plantilla traída: {e}");
        // Los discos ya los quita «Obra»; queda la fila.
        let quitada = p.estado().and_then(|mut x| {
            x.bd.a_la_vez(|t| {
                t.execute(
                    "DELETE FROM plantillas WHERE id=? AND estado='guardando'",
                    [&f.plantilla],
                )?;
                Ok(())
            })
        });
        if let Err(e) = quitada {
            eprintln!("Y la plantilla se ha quedado a medias: {e}");
        }
        f.estado = "listo".into();
        f.aviso = if almacenes_portal::sin_sitio(&e.to_string()) {
            "No queda sitio en el servidor para guardar la plantilla. Borra puntos o vacía la papelera y vuelve a guardarla."
        } else {
            "No se ha podido guardar la plantilla. Vuelve a intentarlo."
        }
        .into();
        f.plantilla.clear();
    }
    let mut v = vivos();
    if let Some(x) = v.get_mut(&plan.carpeta) {
        x.ocupado = false;
    }
    if hecho.is_ok() || plan.cortar.load(Ordering::SeqCst) {
        v.remove(&plan.carpeta);
        quitar(&plan.carpeta);
    } else if let Err(e) = escribir(&plan.carpeta, &f) {
        eprintln!("No se ha podido apuntar la plantilla traída: {e}");
    }
}
