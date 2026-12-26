//! Hacer una copia y quitar las que sobran. Se prepara con otro nombre y solo recibe el suyo cuando está entera y releída.
use super::*;
use crate::volver::corte;
use central::{Obra as Orden, Real};
use faenas::Reserva;
use formato::{Archivo, Disco, Escribe, Escritorio, Saltado};
use rusqlite::{MAIN_DB, OptionalExtension, backup::Backup};
use sesion::consultas::filas;
use std::collections::{BTreeMap, BTreeSet, HashMap};

/// Lo que no va en la copia. «videos» son las pantallas grabadas en los exámenes; «viajeras», plantillas que van o vienen en un archivo;
/// «traidos», discos a medio traer. La clave de las copias tampoco.
const FUERA: [&str; 16] = [
    cifrado::ARCHIVO,
    "portal.db",
    "portal.db-wal",
    "portal.db-shm",
    "codigo-instalacion",
    "capturas",
    ".en-uso",
    "volver", // bases de antes de actualizar: la de ahora ya entra
    "viajeras",
    ".estado.json",
    "videos",
    "tramas", // las capturas de las redes de prácticas
    "traidos",
    // La carpeta de una mudanza: datos personales y discos que ya están en el almacén.
    "mudanza",
    // La clave con la que se entra en los demás servidores: tras restaurar se confirman de nuevo.
    "nodos",
    motor::DISCOS_DE_PRUEBA,
];
/// La carpeta en la que se prepara. Si la copia no llega al final, se quita.
struct Obra(PathBuf);
impl Drop for Obra {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
struct Volumen {
    base: Option<String>,
    ocupado: u64,
    sello: Option<String>,
    vivo: bool,
}
/// Disco del almacén para la foto de uno en marcha. Está en «sobrantes» desde antes de existir y se quita siempre.
struct Temporal<'a> {
    p: &'a PortalSolo,
    nombre: String,
    _reserva: Reserva,
}
impl<'a> Temporal<'a> {
    fn nuevo(p: &'a PortalSolo, prefijo: &str) -> Res<Self> {
        let nombre = format!("{prefijo}-copia-{:010x}.qcow2", rand::random::<u64>() >> 24);
        let e = p.estado()?;
        let r = e.motor.real().ok_or_else(sin_motor)?;
        e.bd.0
            .execute("INSERT INTO sobrantes VALUES(?)", [&nombre])?;
        corte("copia-apuntada");
        Ok(Self {
            p,
            _reserva: Reserva::nueva(r, &nombre),
            nombre,
        })
    }
}
impl Drop for Temporal<'_> {
    fn drop(&mut self) {
        // Si no se puede, sigue apuntado y se quitará con los demás que sobran.
        if let Err(e) = self.p.quitar_disco(&self.nombre) {
            eprintln!("copia temporal {}: {e}", self.nombre);
        }
    }
}
/// Disco de paso en otro servidor para la foto de uno en marcha. Está apuntado para borrarse desde antes de existir: si el
/// portal se cae, su hilo lo quita al volver. Mientras viva esto, lo deja en paz.
struct DePaso {
    red: Arc<nodos::Red>,
    nombre: String,
}
impl DePaso {
    fn nuevo(p: &PortalSolo, red: &Arc<nodos::Red>, nodo: i64) -> Res<Self> {
        let e = p.estado()?;
        let nombre = format!(
            "{}-copia-{:010x}.qcow2",
            e.motor.prefijo(),
            rand::random::<u64>() >> 24
        );
        red.dentro().reservados.insert(nombre.clone());
        let paso = Self {
            red: red.clone(),
            nombre,
        };
        e.bd.0.execute(
            "INSERT INTO nodo_borrar VALUES(?,?)",
            params![nodo, paso.nombre],
        )?;
        Ok(paso)
    }
}
impl Drop for DePaso {
    fn drop(&mut self) {
        self.red.dentro().reservados.remove(&self.nombre);
    }
}
fn sin_motor() -> Fallo {
    Fallo::Interno("El motor es simulado.".into())
}
struct Fila {
    id: String,
    nombre: String,
    usuario: String,
    dueno_nombre: String,
    estado: String,
    volumen: String,
    nuevo: Option<(String, i64)>,
}
/// Los discos de la última copia, por nombre y sello. El sello cambia con cada escritura o encendido.
type Anterior = HashMap<(String, String), (PathBuf, Disco)>;
type Hecho = Result<Disco, String>;
const ILEGIBLE: &str = "No se ha podido leer su disco.";

impl PortalSolo {
    pub(super) fn hacer_copia(&self, quien: &str) -> Res<()> {
        let aj = ajustes(&self.estado()?.bd.0)?;
        let c = self.copias.carpeta(&aj)?;
        let clave = self.copias.clave_puesta(&aj)?;
        // Si la carpeta no estaba al arrancar tras un corte, lo que quedó a medias se quita ahora. Con el turno cogido.
        if let Err(e) = limpiar(&c) {
            eprintln!("copias a medias: {e}");
        }
        let (nombre, obra) = loop {
            let n = Local::now().format("copia-%Y%m%d-%H%M%S").to_string();
            let obra = formato::a_medias(&c, &n);
            // Dos en el mismo segundo no pueden llamarse igual.
            if c.join(&n).symlink_metadata().is_err() && obra.symlink_metadata().is_err() {
                formato::crear_carpeta(&obra, false)?;
                break (n, Obra(obra));
            }
            self.copias.dormir(1)?;
        };
        self.copias.carpeta(&aj)?; // si se ha desconectado justo ahora, lo recién creado está en el disco local y se quita
        let (cuando, saltados) = self.copiar(quien, &c, &obra.0, clave.as_ref())?;
        let destino = c.join(&nombre);
        self.copias.carpeta(&aj)?;
        if destino.symlink_metadata().is_ok() {
            return conflicto("Ya hay otra copia con ese nombre.");
        }
        asentar(&obra.0)?;
        corte("copia-entera");
        std::fs::rename(&obra.0, &destino)?;
        asentar(&c)?;
        corte("copia-nombrada");
        self.apuntar(|t, ahora| {
            let texto = if saltados > 0 {
                format!("{saltados} discos sin copiar.")
            } else {
                String::new()
            };
            ajustar(t, "copias_ultima", json!({"cuando":cuando,"ok":true,"copia":nombre,"saltados":saltados,"texto":texto,"duro":ahora-cuando}))
        })?;
        // A una incompleta le falta algo que puede estar en las de antes: con el motor real no quita ninguna.
        if saltados > 0 && self.estado()?.motor.tarda() {
            return Ok(());
        }
        // La copia ya está hecha: si no se pueden quitar las antiguas, no es un fallo de la copia.
        if let Err(e) = self.podar(&c, &destino) {
            eprintln!("copias antiguas: {e}");
            let texto = "La copia está hecha, pero no se han podido quitar las antiguas.";
            self.apuntar(|t, ahora| avisar(t, false, texto, ahora))?;
        }
        Ok(())
    }

    fn copiar(
        &self,
        quien: &str,
        c: &Path,
        obra: &Path,
        clave: Option<&Clave>,
    ) -> Res<(f64, usize)> {
        let (cuando, copias) = (hora()?, &self.copias);
        let mut foto = self.fotografiar()?;
        let motor = self.motor_de_copias()?;
        let prefijo = motor.prefijo().to_owned();
        let mut discos = BTreeMap::new();
        for (n, d) in motor.inventario()? {
            let x = match motor.contenido(&n) {
                // Uno que no se puede leer no para la copia de los demás. Al llegar a él se dice por qué falta.
                Err(e) if motor.tarda() => {
                    eprintln!("copia de {n}: {e}");
                    None
                }
                x => x?,
            };
            let medido = d.medida.ocupado.max(0) as u64;
            let v = Volumen {
                base: x.as_ref().and_then(|x| x.base.clone()).or(d.base),
                ocupado: x.as_ref().map_or(medido, |x| x.ocupado),
                sello: x.map(|x| x.sello).filter(|_| !d.en_uso),
                vivo: d.en_uso && motor.tarda(),
            };
            discos.insert(n, v);
        }
        let (lista, mut saltados, mut es) = elegir(&foto, &prefijo, &discos)?;
        let anterior = reutilizables(c, &prefijo, clave)?;

        // ¿Cabe? Se cuenta sin comprimir: mejor negarse que quedarse a medias.
        let igual = |v: &String| {
            let s = discos[v].sello.clone();
            s.is_some_and(|s| anterior.contains_key(&(v.clone(), s)))
        };
        let falta = lista
            .iter()
            .filter(|v| !igual(v))
            .map(|v| peso(v, &discos))
            .sum::<u64>();
        let fuera = de_nodos(&foto)?;
        let red = self.estado()?.motor.red().cloned();
        let falta = falta
            + fuera
                .iter()
                .filter_map(|(n, v)| Some(red.as_ref()?.vista(*n).medidas.get(v)?.1.max(0) as u64))
                .sum::<u64>();
        cabe(sitios::espacio(c)?.0, falta)?;
        copias.cuenta(falta);

        let mut hechos = Vec::new();
        for v in lista {
            let nombre = titulo(&foto, &v, &es)?;
            copias.va(format!("Copiando {nombre}"));
            let e = es.iter_mut().find(|e| e.volumen == v);
            match self.un_disco(&v, e, obra, &anterior, &discos, clave)? {
                Ok(d) => hechos.push(Disco { nombre, ..d }),
                Err(motivo) => saltados.push(Saltado {
                    volumen: v,
                    nombre,
                    motivo,
                }),
            }
        }
        for (nodo, v) in fuera {
            let nombre = titulo(&foto, &v, &es)?;
            copias.va(format!("Copiando {nombre}"));
            let e = es.iter_mut().find(|e| e.volumen == v);
            let mut hecho = self.de_nodo(nodo, &v, e, obra, &anterior, clave)?;
            // Sin su base el disco no sirve, y la copia entera no se dejaría restaurar.
            if let Ok(d) = &hecho
                && d.base
                    .as_ref()
                    .is_some_and(|b| !hechos.iter().any(|h| &h.volumen == b))
            {
                std::fs::remove_file(obra.join(&d.archivo.archivo))?;
                hecho = Err("La plantilla de la que sale no va en la copia.".into());
            }
            match hecho {
                Ok(d) => hechos.push(Disco { nombre, ..d }),
                Err(motivo) => saltados.push(Saltado {
                    volumen: v,
                    nombre,
                    motivo,
                }),
            }
        }
        if hechos.is_empty() && !saltados.is_empty() && motor.tarda() {
            return conflicto("No se ha podido copiar ningún disco. No se ha guardado la copia.");
        }
        for e in &es {
            if let Some((volumen, generacion)) = &e.nuevo {
                foto.execute(
                    "UPDATE escritorios SET volumen=?,generacion=? WHERE id=?",
                    params![volumen, generacion, e.id],
                )?;
            }
        }
        let callada = Marcha {
            corte: &copias.corte,
            sigue: &|_| (),
        };
        let mut m = Manifiesto {
            formato: 1,
            cuando,
            quien: quien.into(),
            prefijo,
            base: guardar_base(&mut foto, obra, clave)?,
            datos: self.guardar_datos(obra, &callada, clave)?,
            escritorios: es
                .into_iter()
                .map(|e| Escritorio {
                    volumen: e.nuevo.map_or(e.volumen, |n| n.0),
                    id: e.id,
                    nombre: e.nombre,
                    usuario: e.usuario,
                    dueno_nombre: e.dueno_nombre,
                    estado: e.estado,
                })
                .collect(),
            discos: hechos,
            saltados,
            cifrado: None,
        };
        if let Some(c) = clave {
            m.sellar(c)?;
        }
        m.escribir(obra)?;
        copias.va("Comprobando lo copiado".into());
        let nuevos = || {
            m.discos
                .iter()
                .filter(|d| d.como != "igual")
                .map(|d| &d.archivo)
        };
        copias.cuenta(nuevos().map(|a| a.bytes).sum());
        let marcha = Marcha {
            corte: &copias.corte,
            sigue: &|n| copias.sigue(n),
        };
        let mal = formato::comprobar(
            obra,
            [&m.base, &m.datos].into_iter().chain(nuevos()),
            &marcha,
        )?;
        if !mal.is_empty() || !formato::entera(obra, &Manifiesto::leer(obra)?) {
            return conflicto(
                "Lo que se ha escrito no coincide con lo leído. Revisa el disco de la carpeta de copias.",
            );
        }
        Ok((cuando, m.saltados.len()))
    }

    /// La base de ese instante, en memoria: el portal solo espera lo que se tarda en leerla y nada se escribe sin comprimir.
    fn fotografiar(&self) -> Res<Connection> {
        let mut foto = Connection::open_in_memory()?;
        {
            let e = self.estado()?;
            Backup::new(&e.bd.0, &mut foto)?.step(-1)?;
        }
        // Con las claves ajenas se van sus plazos y los «ver como»: si quedaran sueltos, la copia no se dejaría restaurar.
        foto.execute_batch("PRAGMA foreign_keys=ON; DELETE FROM sesiones;")?;
        Ok(foto)
    }

    /// `Err` lleva el motivo por el que ese disco no va en la copia.
    fn un_disco(
        &self,
        v: &str,
        mut e: Option<&mut Fila>,
        obra: &Path,
        anterior: &Anterior,
        discos: &BTreeMap<String, Volumen>,
        clave: Option<&Clave>,
    ) -> Res<Hecho> {
        let c = &self.copias;
        let (mut actual, mut motivo) = (v.to_owned(), "No se ha dejado copiar.");
        for intento in 0..6 {
            c.dormir(intento.min(3))?;
            if let Some(e) = &mut e
                && let Err(m) = self.al_dia(e, &mut actual)?
            {
                return Ok(Err(m));
            }
            let mirar = || -> Result<_, Error> {
                let m = self.motor_de_copias()?;
                let vivo = m.inventario()?.get(&actual).is_some_and(|d| d.en_uso);
                // Con el motor real, de uno en marcha no hace falta la ficha: la foto es otro disco.
                let ficha = if vivo && m.tarda() {
                    None
                } else {
                    m.contenido(&actual)?
                };
                Ok((ficha, vivo, m))
            };
            let (ficha, vivo, m) = match mirar() {
                Ok(x) => x,
                Err(e) => {
                    eprintln!("copia de {actual}, intento {}: {e}", intento + 1);
                    motivo = "No se ha podido leer su disco.";
                    continue;
                }
            };
            let nombre = format!("{actual}.zst");
            // La copia de un disco en uso la hace libvirt. Leerlo tal cual daría una copia estropeada.
            if vivo && let Some(r) = m.real() {
                match self.en_vivo(r, &actual, obra, &nombre, discos, clave)? {
                    Ok(d) => return Ok(Ok(d)),
                    Err(m) => motivo = m,
                }
                if obra.join(&nombre).exists() {
                    std::fs::remove_file(obra.join(&nombre))?;
                }
                continue;
            }
            if vivo {
                return Ok(Err(
                    "Está en marcha y el motor de pruebas no puede copiarlo así.".into(),
                ));
            }
            let Some(ficha) = ficha else {
                return Ok(Err(
                    "El motor de pruebas no guarda el contenido de este disco.".into(),
                ));
            };
            if let Some(d) = self.repetir(&actual, &ficha, anterior, obra, &nombre)? {
                return Ok(Ok(d));
            }
            let leido = match self.leer_del_almacen(&m, &actual) {
                Some(d) => self.bajar(d, &actual, obra, &nombre, clave)?,
                None => None,
            };
            let despues = mirar().ok().filter(|x| !x.1).and_then(|x| x.0);
            match leido {
                Some(archivo)
                    if despues.is_some_and(|x| x.sello == ficha.sello)
                        && archivo.largo == ficha.largo =>
                {
                    return Ok(Ok(Disco {
                        volumen: actual,
                        nombre: String::new(),
                        como: "parado".into(),
                        capacidad: ficha.capacidad,
                        base: ficha.base,
                        sello: Some(ficha.sello),
                        congelado: None,
                        archivo,
                    }));
                }
                Some(_) => motivo = "Ha cambiado cada vez que se intentaba copiar.",
                None => motivo = "No se ha podido leer su disco.",
            }
            std::fs::remove_file(obra.join(&nombre))?;
        }
        Ok(Err(motivo.into()))
    }
    /// Restaurar o volver a un punto cambia el disco de un escritorio: vale el de ahora, y se anota en la base copiada.
    fn al_dia(&self, e: &mut Fila, actual: &mut String) -> Res<Result<(), String>> {
        let mut vueltas = 0;
        let ahora = loop {
            let x = self.estado()?.bd.0.query_row(
                "SELECT estado,volumen,generacion FROM escritorios WHERE id=?",
                [&e.id],
                |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get(2)?)),
            );
            match x.optional()? {
                Some(x) if escritorios::ocupado(&x.0).is_some() => vueltas += 1,
                x => break x,
            }
            if vueltas == 45 {
                return Ok(Err("Ha estado ocupado todo el rato.".into()));
            }
            self.copias.dormir(2)?;
        };
        let Some((_, volumen, generacion)) = ahora else {
            return Ok(Err("Se ha borrado mientras se hacía la copia.".into()));
        };
        if volumen != *actual {
            actual.clone_from(&volumen);
            e.nuevo = Some((volumen, generacion));
        }
        Ok(Ok(()))
    }

    /// Un disco que vive en otro servidor: se trae por su conexión. `Err` lleva el motivo por el que no va.
    fn de_nodo(
        &self,
        nodo: i64,
        v: &str,
        mut e: Option<&mut Fila>,
        obra: &Path,
        anterior: &Anterior,
        clave: Option<&Clave>,
    ) -> Res<Hecho> {
        let mut actual = v.to_owned();
        let mut motivo = "No se ha podido leer su disco.".to_owned();
        for intento in 0..4 {
            self.copias.dormir(intento)?;
            if let Some(e) = &mut e
                && let Err(m) = self.al_dia(e, &mut actual)?
            {
                return Ok(Err(m));
            }
            let Some(red) = self.estado()?.motor.red().cloned() else {
                break;
            };
            let vista = red.vista(nodo);
            let Some(enlace) = vista.enlace.clone().filter(|_| vista.conectado) else {
                return Ok(Err(
                    "Su servidor no contesta. Lo que hay allí no va en esta copia.".into(),
                ));
            };
            if !vista.puede.contains("leer") {
                return Ok(Err(
                    "Administración tiene que actualizar Pupitre en su servidor.".into(),
                ));
            }
            let pedir = |args: &[&str], plazo| -> Result<Value, nodos::enlace::Falla> {
                let r = enlace.pedir(args, None, plazo, &Arc::default())?;
                serde_json::from_slice(&r)
                    .map_err(|_| nodos::enlace::Falla::No("No contesta como un nodo.".into()))
            };
            let ficha = |d: &str| pedir(&["ficha", d], Duration::from_secs(60));
            let antes = match ficha(&actual) {
                Ok(x) => x,
                Err(e) => {
                    motivo = format!("No se ha podido leer su disco. {e}");
                    continue;
                }
            };
            let nombre = format!("{actual}.zst");
            let en_marcha = antes["en_uso"] == true;
            // De uno en marcha se hace allí una foto suelta, que se lee y se borra.
            let (de, _paso, congelado) = if en_marcha {
                let ocupado = nodos::cifra(&antes["ocupado"]);
                if vista.disco_libre.saturating_sub(ocupado.saturating_mul(2)) < 5 * GIB as i64 {
                    return Ok(Err(
                        "Está en marcha y no hay sitio en su servidor para su copia temporal."
                            .into(),
                    ));
                }
                let paso = DePaso::nuevo(self, &red, nodo)?;
                match pedir(&["foto", &actual, &paso.nombre], Duration::from_secs(7200)) {
                    Ok(x) => (
                        paso.nombre.clone(),
                        Some(paso),
                        Some(x["congelado"] == true),
                    ),
                    Err(e) => {
                        motivo = format!("No se ha podido leer su disco. {e}");
                        continue;
                    }
                }
            } else {
                (actual.clone(), None, None)
            };
            let dicho = match ficha(&de) {
                Ok(x) => x,
                Err(e) => {
                    motivo = format!("No se ha podido leer su disco. {e}");
                    continue;
                }
            };
            let ficha_ = motor::Contenido {
                capacidad: nodos::cifra(&dicho["capacidad"]),
                ocupado: nodos::cifra(&dicho["ocupado"]).unsigned_abs(),
                largo: nodos::cifra(&dicho["largo"]).unsigned_abs(),
                base: dicho["base"].as_str().map(str::to_owned),
                sello: dicho["sello"].as_str().unwrap_or_default().to_owned(),
            };
            if !en_marcha
                && let Some(d) = self.repetir(&actual, &ficha_, anterior, obra, &nombre)?
            {
                return Ok(Ok(d));
            }
            // El largo lo dice el nodo: antes de traer nada se mira que quepa.
            if sitios::espacio(obra)?.0 < ficha_.largo.saturating_add(2 * GIB) {
                return Ok(Err("No cabe en la carpeta de copias.".into()));
            }
            // La base la dice el nodo, y al recuperar se pondrá debajo: solo una plantilla que se le haya copiado.
            if let Some(b) = &ficha_.base
                && !self.estado()?.bd.0.query_row(
                    "SELECT EXISTS(SELECT 1 FROM nodo_plantillas WHERE nodo=? AND volumen=?)",
                    rusqlite::params![nodo, b],
                    |r| r.get::<_, bool>(0),
                )?
            {
                return Ok(Err(
                    "Su servidor dice que se apoya en un disco que no se le ha mandado.".into(),
                ));
            }
            let leido = match enlace.leer(&["leer", &de], ficha_.largo) {
                Ok(l) => self.bajar(Box::new(l), &actual, obra, &nombre, clave)?,
                Err(_) => None,
            };
            let igual = en_marcha
                || ficha(&de).is_ok_and(|x| {
                    x["en_uso"] != true && x["sello"].as_str() == Some(ficha_.sello.as_str())
                });
            match leido {
                Some(archivo) if igual && archivo.largo == ficha_.largo => {
                    return Ok(Ok(Disco {
                        volumen: actual,
                        nombre: String::new(),
                        como: if en_marcha { "en marcha" } else { "parado" }.into(),
                        capacidad: ficha_.capacidad,
                        base: ficha_.base,
                        sello: (!en_marcha).then_some(ficha_.sello),
                        congelado,
                        archivo,
                    }));
                }
                Some(_) => motivo = "Ha cambiado cada vez que se intentaba copiar.".into(),
                None => motivo = "No se ha podido leer su disco.".into(),
            }
            if obra.join(&nombre).exists() {
                std::fs::remove_file(obra.join(&nombre))?;
            }
        }
        Ok(Err(motivo))
    }
    /// Disco de una máquina encendida: libvirt deja en el almacén una foto entera de ese instante, y se baja como uno parado.
    fn en_vivo(
        &self,
        r: &Real,
        v: &str,
        obra: &Path,
        nombre: &str,
        discos: &BTreeMap<String, Volumen>,
        clave: Option<&Clave>,
    ) -> Res<Result<Disco, &'static str>> {
        let c = &self.copias;
        let Some(medida) = r.vista.discos.get(v).map(|d| &d.medida) else {
            return Ok(Err(ILEGIBLE));
        };
        // Tiene que caber entera, con lo que pone su plantilla, y dejar sitio a las máquinas en marcha.
        let falta = peso(v, discos).max(medida.ocupado.max(0) as u64);
        if (r.vista.espacio.1.max(0) as u64) < falta.saturating_add(5 * GIB) {
            return Ok(Err(
                "Está en marcha y no hay sitio en el almacén para su copia temporal.",
            ));
        }
        let foto = Temporal::nuevo(self, r.prefijo())?;
        let cortar = || {
            corte("copia-a-medias");
            c.corta().map_err(Error::from)
        };
        let congelado = match r.kvm.copia_viva(v, &foto.nombre, &cortar) {
            Ok(si) => si,
            Err(e) => {
                c.corta()?; // el almacén puede haber envuelto la parada
                eprintln!("copia en marcha de {v}: {e}");
                return Ok(Err(ILEGIBLE));
            }
        };
        corte("copia-hecha");
        let leido = match self.leer_del_almacen(r, &foto.nombre) {
            Some(d) => self.bajar(d, &foto.nombre, obra, nombre, clave)?,
            None => None,
        };
        let Some(archivo) = leido else {
            return Ok(Err(ILEGIBLE));
        };
        corte("copia-leida");
        Ok(Ok(Disco {
            volumen: v.into(),
            nombre: String::new(),
            como: "en marcha".into(),
            capacidad: medida.capacidad,
            base: None,
            sello: None,
            congelado: Some(congelado),
            archivo,
        }))
    }
    /// Borra un disco que ya no es de nadie y lo quita de «sobrantes». Con la base suelta.
    pub(super) fn quitar_disco(&self, v: &str) -> Result<(), Error> {
        let mut k = self.real()?.kvm;
        if recuperar::usado(&self.estado()?.bd.0, v)? {
            return Err("El disco ya es de alguien.".into());
        }
        k.descartar(v);
        let orden = if motor::de_fabrica(v) {
            Orden::BorrarBase(v.into())
        } else {
            Orden::Borrar(v.into())
        };
        self.aplicar(&mut k, &orden, Duration::ZERO)?;
        corte("copia-sin-temporal");
        self.estado()?
            .bd
            .0
            .execute("DELETE FROM sobrantes WHERE volumen=?", [v])?;
        Ok(())
    }
    /// Lo que no ha cambiado se enlaza. Antes se relee: un archivo que se haya estropeado no debe pasar de una copia a la siguiente.
    fn repetir(
        &self,
        v: &str,
        ficha: &motor::Contenido,
        anterior: &Anterior,
        obra: &Path,
        nombre: &str,
    ) -> Res<Option<Disco>> {
        let Some((de, d)) = anterior.get(&(v.to_owned(), ficha.sello.clone())) else {
            return Ok(None);
        };
        let marcha = Marcha {
            corte: &self.copias.corte,
            sigue: &|_| (),
        };
        if d.archivo.largo != ficha.largo || !formato::sano(de, &d.archivo, &marcha)? {
            return Ok(None);
        }
        let mut d = d.clone();
        let (origen, destino) = (de.join(&d.archivo.archivo), obra.join(nombre));
        d.archivo.archivo = nombre.into();
        d.como = "igual".into();
        if std::fs::hard_link(&origen, &destino).is_err() {
            // Carpeta sin enlaces (FAT, algunas de red): se copia el archivo.
            io::copy(
                &mut formato::abrir(&origen)?,
                &mut formato::crear(&destino)?,
            )?;
        }
        if !formato::sano(obra, &d.archivo, &marcha)? {
            std::fs::remove_file(&destino)?;
            return Ok(None);
        }
        Ok(Some(d))
    }
    /// `None` si no se puede leer el disco. Un fallo al escribir termina la copia.
    fn bajar(
        &self,
        mut disco: Box<dyn Read + Send>,
        v: &str,
        obra: &Path,
        nombre: &str,
        clave: Option<&Clave>,
    ) -> Res<Option<Archivo>> {
        let mut f = Escribe::nuevo(obra, nombre.into(), clave)?;
        let mut b = vec![0; 256 << 10];
        loop {
            self.copias.corta()?;
            match disco.read(&mut b) {
                Ok(0) => return Ok(Some(f.cerrar()?)),
                Ok(n) => {
                    f.write_all(&b[..n])?;
                    corte("copia-bajando");
                    self.copias.sigue(n as u64);
                }
                Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
                Err(e) => {
                    eprintln!("copia de {v}: {e}");
                    return Ok(None);
                }
            }
        }
    }

    fn leer_del_almacen(&self, m: &dyn Motor, v: &str) -> Option<Box<dyn Read + Send>> {
        m.leer_disco(v)
            .inspect_err(|e| eprintln!("copia de {v}: {e}"))
            .ok()
    }

    fn guardar_datos(
        &self,
        obra: &Path,
        marcha: &Marcha<'_>,
        clave: Option<&Clave>,
    ) -> Res<Archivo> {
        let mut f = Escribe::nuevo(obra, "datos.tar.zst".into(), clave)?;
        let mut l = self
            .copias
            .datos
            .read_dir()?
            .collect::<io::Result<Vec<_>>>()?;
        l.sort_by_key(|x| x.file_name());
        for x in l {
            let n = x.file_name();
            if !FUERA.iter().any(|f| n == *f) {
                tar::meter(&mut f, &x.path(), &n, marcha)?;
            }
        }
        tar::cerrar(&mut f)?;
        Ok(f.cerrar()?)
    }

    /// Quedan las últimas y, si ninguna de ellas está completa, también la última que lo esté. Solo cuentan, y solo se quitan,
    /// las de este portal con su manifiesto en regla y todos sus archivos. Lo demás que haya en la carpeta no se toca.
    fn podar(&self, c: &Path, nueva: &Path) -> Res<()> {
        let (conservar, prefijo) = {
            let e = self.estado()?;
            let n = ajustes(&e.bd.0)?["conservar"].as_u64().unwrap_or(7);
            (n.max(1) as usize, e.motor.prefijo().to_owned())
        };
        let mut l = formato::todas(c)?
            .into_iter()
            .filter_map(|d| Some((Manifiesto::leer(&d).ok()?, d)))
            .filter(|(m, d)| m.prefijo == prefijo && formato::entera(d, m))
            .collect::<Vec<_>>();
        // Por fecha y no por nombre: al atrasar el reloj en otoño, los nombres se desordenan.
        l.sort_by(|a, b| b.0.cuando.total_cmp(&a.0.cuando));
        let mut completa = false;
        for (n, (m, d)) in l.iter().enumerate() {
            let entera = m.saltados.is_empty();
            if n >= conservar && (completa || !entera) && d != nueva {
                let fuera = formato::apartar(d)?;
                corte("copia-podando");
                let _ = std::fs::remove_dir_all(fuera);
            }
            completa |= entera;
        }
        Ok(())
    }
}

fn asentar(carpeta: &Path) -> Res<()> {
    let _ = File::open(carpeta)?.sync_all(); // algunas carpetas de red no lo admiten para carpetas; los archivos ya están escritos
    Ok(())
}
/// Lo que puede ocupar en la copia. En marcha sale entero, con lo que pone la plantilla, que va comprimida.
fn peso(v: &str, discos: &BTreeMap<String, Volumen>) -> u64 {
    let Some(d) = discos.get(v) else { return 0 };
    let (mut n, mut vistos, mut base) = (d.ocupado, BTreeSet::from([v]), d.base.as_deref());
    while d.vivo
        && let Some(b) = base
        && let Some(x) = discos.get(b)
        && vistos.insert(b)
    {
        n = n.saturating_add(x.ocupado.saturating_mul(4));
        base = x.base.as_deref();
    }
    n
}
fn cabe(libre: u64, falta: u64) -> Res<()> {
    if libre < falta + 2 * GIB {
        return Err(Fallo::conflicto(format!(
            "No cabe: hacen falta unos {} GB y quedan {} GB en la carpeta de copias.",
            falta / GIB + 2,
            libre / GIB
        )));
    }
    Ok(())
}
fn guardar_base(foto: &mut Connection, obra: &Path, clave: Option<&Clave>) -> Res<Archivo> {
    let datos = foto.serialize(MAIN_DB)?;
    let mut cabecera: [u8; 100] = datos
        .get(..100)
        .and_then(|b| b.try_into().ok())
        .ok_or_else(|| Fallo::Interno("La base copiada está vacía.".into()))?;
    cabecera[18..20].fill(1); // sin diario WAL: va en un solo archivo
    let mut f = Escribe::nuevo(obra, "portal.db.zst".into(), clave)?;
    f.write_all(&cabecera)?;
    f.write_all(&datos[100..])?;
    Ok(f.cerrar()?)
}
fn reutilizables(c: &Path, prefijo: &str, clave: Option<&Clave>) -> Res<Anterior> {
    let ultima = formato::todas(c)?.into_iter().find_map(|d| {
        Some((
            Manifiesto::leer(&d).ok().filter(|m| m.prefijo == prefijo)?,
            d,
        ))
    });
    let Some((m, d)) = ultima else {
        return Ok(HashMap::new());
    };
    if m.cifrado.as_ref().map(|c| c.id.clone()) != clave.map(Clave::id) {
        return Ok(HashMap::new());
    }
    let discos = m.discos.into_iter();
    Ok(discos
        .filter_map(|x| Some(((x.volumen.clone(), x.sello.clone()?), (d.clone(), x))))
        .collect())
}

/// Qué discos van: los que nombra la base de datos y las bases en las que se apoyan.
fn elegir(
    foto: &Connection,
    prefijo: &str,
    discos: &BTreeMap<String, Volumen>,
) -> Res<(Vec<String>, Vec<Saltado>, Vec<Fila>)> {
    let lista = |sql: &str| -> rusqlite::Result<BTreeSet<String>> {
        foto.prepare(sql)?.query_map([], |r| r.get(0))?.collect()
    };
    let es = foto
        .prepare("SELECT e.id,e.nombre,p.usuario,p.nombre,e.estado,e.volumen FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.estado NOT IN('creando','borrando')")?
        .query_map([], |r| Ok(Fila { id: r.get(0)?, nombre: r.get(1)?, usuario: r.get(2)?, dueno_nombre: r.get(3)?, estado: r.get(4)?, volumen: r.get(5)?, nuevo: None }))?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let plantillas = lista(
        "SELECT volumen FROM plantillas WHERE estado NOT IN('guardando','borrando') AND volumen<>'ninguno'",
    )?;
    let mut nombres = apuntados(foto, prefijo, discos)?;
    nombres.extend(plantillas.iter().cloned());
    nombres.extend(lista("SELECT volumen FROM puntos")?);
    nombres.extend(es.iter().map(|e| e.volumen.clone()));
    // Lo que está en otro servidor no se busca en el almacén: se trae de allí.
    for (_, v) in de_nodos(foto)? {
        nombres.remove(&v);
    }
    let mut saltados = Vec::new();
    for v in nombres.iter().filter(|v| !discos.contains_key(*v)) {
        saltados.push(Saltado {
            volumen: v.clone(),
            nombre: titulo(foto, v, &es)?,
            motivo: "Su disco no está en el almacén.".into(),
        });
    }
    nombres.retain(|v| discos.contains_key(v));
    let mut bases = BTreeSet::new();
    for v in &nombres {
        let mut v = v;
        while let Some(b) = discos[v].base.as_ref().filter(|b| discos.contains_key(*b)) {
            if !bases.insert(b.clone()) {
                break;
            }
            v = b;
        }
    }
    let mut lista = nombres.union(&bases).cloned().collect::<Vec<_>>();
    lista.sort_by_key(|v| (!bases.contains(v), !plantillas.contains(v)));
    Ok((lista, saltados, es))
}
/// Los discos que viven en otro servidor y en cuál: los de sus escritorios y sus puntos.
fn de_nodos(foto: &Connection) -> Res<Vec<(i64, String)>> {
    let mut s = foto.prepare(
        "SELECT nodo,e.volumen FROM nodo_escritorios n JOIN escritorios e ON e.id=n.escritorio WHERE e.estado NOT IN('creando','borrando')
         UNION ALL SELECT nodo,p.volumen FROM nodo_escritorios n JOIN puntos p ON p.escritorio=n.escritorio",
    )?;
    let l = s.query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?;
    Ok(l.collect::<rusqlite::Result<_>>()?)
}

/// Los discos del almacén nombrados en cualquier tabla, sea de la parte que sea: así no hace falta conocerlas.
fn apuntados(
    bd: &Connection,
    prefijo: &str,
    discos: &BTreeMap<String, Volumen>,
) -> Res<BTreeSet<String>> {
    let (marca, mut res) = (format!("{prefijo}-"), BTreeSet::new());
    let entre = |s: &str| format!("\"{}\"", s.replace('"', "\"\""));
    for t in filas(
        bd,
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN('registro','sobrantes') AND name NOT GLOB 'sqlite_*'",
        [],
    )? {
        let tabla = entre(t["name"].as_str().unwrap_or_default());
        let columnas = bd.prepare(&format!("SELECT * FROM {tabla} LIMIT 0"))?;
        for col in columnas.column_names().map(entre) {
            let sql = format!(
                "SELECT {col} FROM {tabla} WHERE typeof({col})='text' AND instr({col},?)>0"
            );
            let mut s = bd.prepare(&sql)?;
            let mut valores = s.query([&marca])?;
            while let Some(f) = valores.next()? {
                let trozos = f.get_ref(0)?.as_str().map_err(rusqlite::Error::from)?;
                let trozos = trozos.split(|c: char| !c.is_alphanumeric() && !"_.-".contains(c));
                for t in trozos.filter_map(|t| t.find(&marca).map(|i| &t[i..])) {
                    if discos.contains_key(t) {
                        res.insert(t.to_owned());
                    }
                }
            }
        }
    }
    Ok(res)
}
fn titulo(foto: &Connection, v: &str, es: &[Fila]) -> Res<String> {
    if let Some(e) = es.iter().find(|e| e.volumen == v) {
        return Ok(format!("«{}» de {}", e.nombre, e.dueno_nombre));
    }
    let t = foto.query_row(
        "SELECT 'la plantilla «'||nombre||'»' FROM plantillas WHERE volumen=?1 UNION ALL
         SELECT 'el punto «'||p.nombre||'» de «'||e.nombre||'»' FROM puntos p JOIN escritorios e ON e.id=p.escritorio WHERE p.volumen=?1",
        [v],
        |r| r.get(0),
    );
    Ok(t.optional()?.unwrap_or_else(|| v.to_owned()))
}

#[test]
fn se_niega_si_no_cabe() {
    assert!(cabe(5 * GIB, 3 * GIB).is_ok());
    let e = cabe(5 * GIB - 1, 3 * GIB).map_err(|e| e.to_string());
    assert_eq!(
        e,
        Err("No cabe: hacen falta unos 5 GB y quedan 4 GB en la carpeta de copias.".into())
    );
}
