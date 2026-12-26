//! Recuperar un solo escritorio, exista todavía o no. Lo nuevo se baja y se comprueba aparte. El cambio va en una sola transacción.
use super::*;
use central::Real;
use faenas::Reserva;
use formato::{Disco, Escritorio, Lee};
use rusqlite::{MAIN_DB, OptionalExtension, Transaction, params_from_iter, types::Value as Sql};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;

const OCUPADO: &str = "El escritorio está ocupado. Espera a que termine.";
const ENCENDIDO: &str = "El escritorio se ha encendido mientras tanto. No se ha tocado nada.";
const QUEJA: &str = "No se ha podido recuperar la copia. El escritorio está como estaba.";
type Fila = BTreeMap<String, Sql>;
type Guardar<'a> = &'a dyn Fn(&Transaction<'_>) -> Result<(), Error>;
/// Qué se recupera, de dónde y quién lo pide.
pub(super) struct Pedido {
    pub(super) copia: PathBuf,
    pub(super) m: Manifiesto,
    pub(super) x: Escritorio,
    pub(super) disco: Disco,
    pub(super) persona: i64,
    pub(super) clave: Option<Clave>,
}

/// Discos recibidos que aún no son de nadie. Están en «sobrantes» por si hay una caída. Si algo falla, se quitan.
pub(in crate::solo) struct Obra<'a> {
    p: &'a PortalSolo,
    nuevos: Vec<(String, i64, Option<String>)>,
    /// Mientras llegan, la limpieza no puede llevárselos de «sobrantes».
    en_obra: Vec<discos::Reserva>,
    hecho: bool,
    /// Con el motor real, los discos nuevos, las bases que usan y el escritorio: nadie más los toca mientras tanto.
    reales: Vec<Reserva>,
}
impl Drop for Obra<'_> {
    fn drop(&mut self) {
        if self.hecho {
            return;
        }
        if self.p.real().is_ok() {
            // Primero el escritorio y al final su base. Lo que no se pueda quitar sigue en «sobrantes».
            for (n, ..) in self.nuevos.iter().rev() {
                if let Err(e) = self.p.quitar_disco(n) {
                    eprintln!("recuperación a medias, {n}: {e}");
                }
            }
            return;
        }
        let quitar = || -> Res<()> {
            let mut e = self.p.estado()?;
            for (n, ..) in &self.nuevos {
                e.motor.descartar(n);
            }
            e.bd.a_la_vez(|t| {
                for (n, ..) in &self.nuevos {
                    t.execute("DELETE FROM sobrantes WHERE volumen=?", [n])?;
                }
                Ok(())
            })?;
            Ok(())
        };
        if quitar().is_err() {
            eprintln!("No se han podido quitar los discos de una recuperación que ha fallado.");
        }
    }
}
impl Obra<'_> {
    /// Con el motor real, un disco que otro esté creando, copiando o borrando no se toca.
    pub(in crate::solo) fn reservar(&mut self, clave: &str) -> Res<()> {
        let e = self.p.estado()?;
        let Some(r) = e.motor.real() else {
            return Ok(());
        };
        if r.ocupado(clave) {
            return conflicto(OCUPADO);
        }
        self.reales.push(Reserva::nueva(r, clave));
        Ok(())
    }
    pub(in crate::solo) fn cogidas(&mut self) -> &mut Vec<Reserva> {
        &mut self.reales
    }
    /// Que las faenas y la vigilancia no lo toquen mientras está «copiando».
    pub(in crate::solo) fn reservar_escritorio(&mut self, id: &str) -> Res<()> {
        let uuid = {
            let e = self.p.estado()?;
            let fila =
                e.bd.0
                    .query_row("SELECT uuid FROM escritorios WHERE id=?", [id], |f| {
                        f.get::<_, String>(0)
                    });
            let uuid = fila.optional()?;
            let vivo = |r: &Real| uuid.as_ref().is_some_and(|u| r.vista.vivos.contains(u));
            if e.motor.real().is_some_and(vivo) {
                return conflicto(ENCENDIDO);
            }
            uuid
        };
        uuid.map_or(Ok(()), |u| self.reservar(&u))
    }
    /// Un intento cortado deja en «sobrantes» un disco con el mismo nombre que el siguiente, y la limpieza puede estar
    /// borrándolo justo ahora: se espera a que acabe en vez de decir que el escritorio está ocupado.
    fn esperar_borrado(&self, nuevo: &str) -> Res<()> {
        for _ in 0..600 {
            {
                let e = self.p.estado()?;
                if !e.motor.real().is_some_and(|r| r.ocupado(nuevo)) || usado(&e.bd.0, nuevo)? {
                    break;
                }
            }
            std::thread::sleep(Duration::from_millis(50));
        }
        Ok(())
    }
    /// Deja libre el nombre de un disco nuevo y lo apunta en «sobrantes» antes de crearlo.
    fn sitio_en_real(&mut self, nuevo: &str) -> Res<()> {
        self.esperar_borrado(nuevo)?;
        self.reservar(nuevo)?;
        // Lo último que se vio puede ser de hace unos segundos: antes de quitar un resto se pregunta.
        let esta = self.p.motor_de_copias()?.existe_disco(nuevo)?;
        let ocupado = "El volumen de destino no está disponible.";
        Ok(self.p.obrar(Duration::ZERO, |t, m| {
            let cola = "SELECT 1 FROM sobrantes WHERE volumen=?";
            if usado(t, nuevo)? || esta && !t.prepare(cola)?.exists([nuevo])? {
                return Err(ocupado.into());
            }
            if esta {
                m.borrar_resto(nuevo)?;
            }
            t.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [nuevo])?;
            Ok(())
        })?)
    }
    /// Reserva el nombre. Con lo que devuelve se escribe el disco sin retener el portal.
    pub(in crate::solo) fn apartar(&mut self, nuevo: &str) -> Res<Central> {
        if self.p.real().is_ok() {
            self.sitio_en_real(nuevo)?;
            return self.p.motor_de_copias();
        }
        Ok({
            let Estado {
                bd, motor, en_obra, ..
            } = &mut *self.p.estado()?;
            self.en_obra.push(en_obra.reservar([nuevo.to_owned()]));
            let mut m = motor.clone();
            bd.a_la_vez(|t| {
                if usado(t, nuevo)? {
                    return Err("El volumen de destino no está disponible.".into());
                }
                let cola = "SELECT 1 FROM sobrantes WHERE volumen=?";
                if m.existe_disco(nuevo)? {
                    if !t.prepare(cola)?.exists([nuevo])? {
                        return Err("El volumen de destino no está disponible.".into());
                    }
                    m.borrar_disco(nuevo)?; // lo dejó en «sobrantes» un intento anterior
                }
                t.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [nuevo])?;
                Ok(())
            })?;
            *motor = m;
            motor.clone()
        })
    }
    /// Un disco nuevo escrito entero con esos datos, sin copia de seguridad de por medio.
    pub(in crate::solo) fn escribir(
        &mut self,
        datos: &mut dyn std::io::Read,
        nuevo: &str,
        capacidad: i64,
        base: Option<&str>,
        largo: u64,
    ) -> Res<()> {
        let motor = self.apartar(nuevo)?;
        self.nuevos
            .push((nuevo.into(), capacidad, base.map(str::to_owned)));
        motor.prever(nuevo, largo);
        let mut datos = motor.con_la_base_de_aqui(datos, base)?;
        Ok(motor.recibir(nuevo, &mut datos, base)?)
    }
    /// Uno que se va a escribir: si no se llega a terminar, se quita.
    pub(in crate::solo) fn anotar(&mut self, nuevo: &str, capacidad: i64, base: Option<String>) {
        self.nuevos.push((nuevo.into(), capacidad, base));
    }
    /// Baja un disco de la copia. Si vuelve bien, está entero y su huella coincide.
    fn traer(
        &mut self,
        copia: &Path,
        d: &Disco,
        nuevo: &str,
        marcha: &Marcha<'_>,
        clave: Option<&Clave>,
    ) -> Res<()> {
        let motor = self.apartar(nuevo)?;
        self.nuevos
            .push((nuevo.into(), d.capacidad, d.base.clone()));
        // La huella se comprueba sobre lo que se lee de la copia, antes de cambiar nada.
        let datos = Lee::nuevo(copia, &d.archivo, marcha, clave)?;
        let mut datos = motor.con_la_base_de_aqui(datos, d.base.as_deref())?;
        motor.prever(nuevo, d.archivo.largo);
        Ok(motor.recibir(nuevo, &mut datos, d.base.as_deref())?)
    }
    /// Un disco entero, sin base, que llega de fuera. Cuenta desde `terminar`.
    pub(in crate::solo) fn meter(
        &mut self,
        nuevo: &str,
        capacidad: i64,
        datos: &mut dyn io::Read,
        largo: u64,
    ) -> Res<()> {
        let motor = self.apartar(nuevo)?;
        self.nuevos.push((nuevo.into(), capacidad, None));
        motor.prever(nuevo, largo);
        Ok(motor.recibir(nuevo, datos, None)?)
    }
    /// Todo a la vez: si falla el apunte, los discos no cuentan.
    pub(in crate::solo) fn terminar(
        self,
        f: impl FnMut(&Transaction<'_>, f64) -> Result<(), Error>,
    ) -> Res<()> {
        self.terminar_soltando(&mut Vec::new(), f)
    }
    /// Lo reservado, aquí y en `otras`, se suelta si sale bien, a la vez que se publica: con el portal aún cogido.
    pub(in crate::solo) fn terminar_soltando(
        mut self,
        otras: &mut Vec<Reserva>,
        mut f: impl FnMut(&Transaction<'_>, f64) -> Result<(), Error>,
    ) -> Res<()> {
        if self.p.real().is_ok() {
            self.p.obrar_y(
                Duration::ZERO,
                |t, m| {
                    for (n, capacidad, base) in &self.nuevos {
                        m.incorporar(n, *capacidad, base.as_deref())?;
                    }
                    f(t, segundos()?)
                },
                |_| {
                    self.reales.clear();
                    otras.clear();
                },
            )?;
        } else {
            let Estado { bd, motor, .. } = &mut *self.p.estado()?;
            let (mut m, ahora) = (motor.clone(), hora()?);
            for (n, capacidad, base) in &self.nuevos {
                m.incorporar(n, *capacidad, base.as_deref())?;
            }
            bd.a_la_vez(|t| f(t, ahora))?;
            *motor = m;
        }
        self.hecho = true;
        Ok(())
    }
}
impl<'a> Obra<'a> {
    pub(in crate::solo) fn nueva(p: &'a PortalSolo) -> Self {
        Self {
            p,
            nuevos: Vec::new(),
            en_obra: vec![],
            hecho: false,
            reales: vec![],
        }
    }
    /// Otro disco igual, de uno que está parado. Devuelve la huella de lo escrito y lo que ocupa.
    pub(in crate::solo) fn copiar(
        &mut self,
        origen: &str,
        nuevo: &str,
    ) -> Result<(String, i64), Error> {
        let motor = self.p.estado()?.motor.clone();
        if let Some(r) = motor.real() {
            // Lo crea libvirt y ya está en «sobrantes». La huella, de lo que ha quedado escrito.
            self.reales.push(Reserva::nueva(r, nuevo));
            let copia = |_: &Transaction<'_>, m: &mut dyn Motor| m.copiar_capa(origen, nuevo);
            self.p.obrar(Duration::ZERO, copia)?;
            let mut datos = Sumado(r.kvm.leer_disco(nuevo)?, Sha256::new());
            io::copy(&mut datos, &mut io::sink())?;
            let huella = base16ct::lower::encode_string(&datos.1.finalize());
            return Ok((huella, r.kvm.medida(nuevo)?.ocupado));
        }
        let x = motor
            .contenido(origen)?
            .ok_or("No se puede leer el disco.")?;
        let motor = self.apartar(nuevo)?;
        self.nuevos
            .push((nuevo.into(), x.capacidad, x.base.clone()));
        let mut datos = Sumado(motor.leer_disco(origen)?, Sha256::new());
        motor.prever(nuevo, x.largo);
        motor.recibir(nuevo, &mut datos, x.base.as_deref())?;
        let huella = base16ct::lower::encode_string(&datos.1.finalize());
        Ok((huella, i64::try_from(x.ocupado)?))
    }
}
/// Calcula la huella de lo que va leyendo.
struct Sumado(Box<dyn Read + Send>, Sha256);
impl Read for Sumado {
    fn read(&mut self, b: &mut [u8]) -> io::Result<usize> {
        let n = self.0.read(b)?;
        self.1.update(&b[..n]);
        Ok(n)
    }
}
/// ¿Lo nombra ya algo que no sea la cola de borrado?
pub(in crate::solo) fn usado(bd: &Connection, v: &str) -> Result<bool, Error> {
    let sql = format!("SELECT 1 FROM ({}) WHERE volumen=?", motor::REFERENCIAS);
    Ok(bd.prepare(&sql)?.exists([v])?)
}
/// Volumen y generación del escritorio, si existe y se puede tocar su disco.
fn libre(bd: &Connection, id: &str, encendido: &str) -> Res<Option<(String, i64)>> {
    let fila = bd.query_row(
        "SELECT estado,volumen,generacion FROM escritorios WHERE id=?",
        [id],
        |r| Ok((r.get::<_, String>(0)?, r.get(1)?, r.get(2)?)),
    );
    let Some((estado, volumen, generacion)) = fila.optional()? else {
        return Ok(None);
    };
    if estado == "papelera" {
        return conflicto("Ese escritorio está en la papelera. Restáuralo antes desde allí.");
    }
    if escritorios::ocupado(&estado).is_some() {
        return conflicto(OCUPADO);
    }
    let examen = bd.query_row(
        "SELECT x.titulo FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE u.escritorio=? AND u.fase<>'hecho' LIMIT 1",
        [id],
        |r| r.get::<_, String>(0),
    );
    if let Some(t) = examen.optional()? {
        return Err(Fallo::conflicto(format!(
            "Este escritorio está en el examen «{t}». Se podrá cambiar cuando acabe."
        )));
    }
    if !matches!(estado.as_str(), "apagado" | "error") {
        return conflicto(encendido);
    }
    Ok(Some((volumen, generacion)))
}
fn una(bd: &Connection, tabla: &str, id: &str) -> Res<Fila> {
    let mut s = bd.prepare(&format!("SELECT * FROM {tabla} WHERE id=?"))?;
    let columnas = s.column_names().map(str::to_owned).collect::<Vec<_>>();
    let fila = s.query_row([id], |r| {
        columnas
            .iter()
            .enumerate()
            .map(|(i, c)| Ok((c.clone(), r.get(i)?)))
            .collect()
    });
    match fila.optional()? {
        Some(f) => Ok(f),
        None => conflicto("La base de datos de la copia no está bien."),
    }
}
fn texto<'a>(f: &'a Fila, k: &str) -> &'a str {
    match f.get(k) {
        Some(Sql::Text(s)) => s,
        _ => "",
    }
}
/// Solo las columnas que tiene hoy la tabla: la copia puede ser de otra versión.
fn poner(t: &Connection, tabla: &str, fila: &Fila) -> Result<(), Error> {
    let columnas = t
        .prepare(&format!("SELECT * FROM {tabla} LIMIT 0"))?
        .column_names()
        .filter(|c| fila.contains_key(*c))
        .map(str::to_owned)
        .collect::<Vec<_>>();
    let huecos = vec!["?"; columnas.len()].join(",");
    t.execute(
        &format!(
            "INSERT INTO {tabla}({}) VALUES({huecos})",
            columnas.join(",")
        ),
        params_from_iter(columnas.iter().map(|c| &fila[c])),
    )?;
    Ok(())
}

impl PortalSolo {
    pub(super) fn recuperar(
        self: &Arc<Self>,
        huella: &str,
        d: PathBuf,
        datos: &Value,
    ) -> Res<Respuesta> {
        let m = Manifiesto::leer(&d)?;
        let x = m
            .escritorios
            .iter()
            .find(|e| datos["escritorio"] == e.id.as_str())
            .cloned();
        let disco = x.as_ref().and_then(|x| m.disco(&x.volumen)).cloned();
        let motor = self.motor_de_copias()?;
        let (Some(x), Some(disco), true) = (x, disco, m.prefijo == motor.prefijo()) else {
            return ausente("Ese escritorio no está en la copia.");
        };
        // El motor de pruebas no tiene almacén que medir y dice cero.
        let (total, sitio) = motor.espacio()?;
        if total > 0
            && (sitio.max(0) as u64)
                < disco
                    .archivo
                    .largo
                    .saturating_mul(2)
                    .saturating_add(5 * GIB)
        {
            return conflicto("No queda sitio en el servidor.");
        }
        let (turno, persona) = self.escribir(huella, true, |t, p, _| {
            libre(t, &x.id, "Para el escritorio antes de recuperar su copia.")?;
            if nodos::de(t, &x.id)?.is_some() {
                return conflicto(
                    "Está en otro servidor, y allí no se puede recuperar una copia suelta.",
                );
            }
            let turno = self.turno("Recuperar escritorio")?;
            let que = format!(
                "Recupera «{}» de {} desde la {}",
                x.nombre,
                x.usuario,
                formato::nombre(&d)
            );
            Ok(((turno, p.id), Some(que)))
        })?;
        let clave = self.copias.clave_de(&m)?;
        let q = Pedido {
            clave,
            copia: d,
            m,
            x,
            disco,
            persona,
        };
        self.lanzar(turno, "Recuperar escritorio", false, move |p| {
            p.traer_escritorio(&q)?;
            let texto = format!("«{}» de {} se ha recuperado.", q.x.nombre, q.x.dueno_nombre);
            p.apuntar(|t, ahora| avisar(t, true, &texto, ahora))
        })?;
        bien(StatusCode::ACCEPTED)
    }

    pub(super) fn traer_escritorio(&self, q: &Pedido) -> Res<()> {
        let Pedido {
            copia: d,
            m,
            x,
            disco,
            clave,
            ..
        } = q;
        let c = &self.copias;
        c.va(format!("Recuperando «{}»", x.nombre));
        c.cuenta(disco.archivo.largo);
        let callada = Marcha {
            corte: &c.corte,
            sigue: &|_| (),
        };
        let marcha = Marcha {
            corte: &c.corte,
            sigue: &|n| c.sigue(n),
        };
        let base = leer_base(d, m, &callada, clave.as_ref())?;
        let fila = una(&base, "escritorios", &x.id)?;
        let mut plantilla = una(&base, "plantillas", texto(&fila, "plantilla"))?;
        drop(base);
        let (id_plantilla, volumen) = (
            texto(&plantilla, "id").to_owned(),
            texto(&plantilla, "volumen").to_owned(),
        );
        let (hay, motor) = {
            let e = self.estado()?;
            let hay =
                e.bd.0
                    .prepare("SELECT 1 FROM plantillas WHERE id=?")?
                    .exists([&id_plantilla])?;
            (hay, e.motor.clone())
        };
        let mut obra = Obra::nueva(self);
        // Su base puede haberse borrado ya. Si se trae, queda apuntada para desaparecer cuando no la use nadie.
        let mut bases = disco
            .base
            .iter()
            .map(String::as_str)
            .chain((!hay).then_some(volumen.as_str()))
            .collect::<Vec<_>>();
        bases.dedup();
        for v in bases {
            let b = m.disco(v).filter(|b| b.base.is_none());
            // Con el motor real, que nadie la borre mientras llega lo que va encima.
            let suya = self.real().ok().map(|r| Reserva::nueva(&r, v));
            let motor = self.motor_de_copias()?;
            if motor.existe_disco(v)? {
                obra.reales.extend(suya);
                // Encima de otra base, el disco recuperado no serviría para nada.
                let largo = motor.contenido(v)?.map(|x| x.largo);
                if b.zip(largo).is_some_and(|(b, n)| b.archivo.largo != n) {
                    return conflicto("La plantilla de ese escritorio ya no es la de la copia.");
                }
                continue;
            }
            drop(suya);
            let Some(b) = b else {
                return conflicto("A la copia le falta la plantilla de ese escritorio.");
            };
            obra.traer(d, b, v, &callada, clave.as_ref())?;
        }
        plantilla.insert("estado".into(), Sql::Text("convertida".into()));
        plantilla.insert("dueno".into(), Sql::Null);
        // Si no estaba, vuelve escondida y se irá con su último escritorio.
        let volver = |t: &Connection| -> Result<(), Error> {
            if !t
                .prepare("SELECT 1 FROM plantillas WHERE id=?")?
                .exists([&id_plantilla])?
            {
                poner(t, "plantillas", &plantilla)?;
                t.execute("DELETE FROM sobrantes WHERE volumen=?", [&volumen])?;
            }
            Ok(())
        };
        // Antes que el cambio de estado: si no, parecería una copia que se quedó a medias.
        obra.reservar_escritorio(&x.id)?;
        // Ocupado desde aquí: nadie lo enciende ni lo cambia mientras llega su disco.
        let antes = self.apuntar(|t, _| {
            let e = libre(t, &x.id, ENCENDIDO)?;
            t.execute(
                "UPDATE escritorios SET estado='copiando',aviso='',encendido=NULL WHERE id=?",
                [&x.id],
            )?;
            Ok(e)
        })?;
        let Some((viejo, generacion)) = antes else {
            return self.rehacer(q, fila, obra, &volver, &marcha);
        };
        let nuevo = format!("{}-{}-g{}.qcow2", motor.prefijo(), x.id, generacion + 1);
        // Se sueltan al salir, cuando el escritorio ya no está «copiando».
        let _reservas = std::mem::take(&mut obra.reales);
        let cambiar = || {
            obra.traer(d, disco, &nuevo, &marcha, q.clave.as_ref())?;
            obra.terminar(|t, ahora| {
                volver(t)?;
                let (categoria, tocado): (String, bool) = t.query_row(
                    "SELECT p.categoria,coalesce(e.tocado,0)<>0 FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
                    [&x.id],
                    |r| Ok((r.get(0)?, r.get(1)?)),
                )?;
                let h = papelera::horas(t, &categoria)?;
                let conservar = |t: &Transaction<'_>| -> Result<(), Error> {
                    t.execute(
                        "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,caduca)
                         SELECT ?1,id,'Antes de recuperar una copia',volumen,?2,'red',version,disco,?3 FROM escritorios WHERE id=?4",
                        params![crear::clave(), ahora, ahora + 3600. * h as f64, x.id],
                    )?;
                    Ok(())
                };
                let guardar: Option<Guardar<'_>> = if tocado && h > 0 { Some(&conservar) } else { None };
                Escritor::cambiar_disco_en(t, &x.id, &viejo, &nuevo, generacion + 1, guardar)?;
                t.execute(
                    "UPDATE escritorios SET version=?,disco=?,tocado=creado,estado='apagado',aviso='' WHERE id=?",
                    params![fila["version"], fila["disco"], x.id],
                )?;
                Ok(())
            })
        };
        cambiar().or_else(|e: Fallo| {
            if let Fallo::Interno(e) = &e {
                eprintln!("recuperar {}: {e}", x.id);
            }
            let texto = match e {
                Fallo::Problema(_, s) => s,
                _ => QUEJA.into(),
            };
            self.apuntar(|t, _| {
                t.execute("UPDATE escritorios SET estado='apagado',aviso=? WHERE id=? AND estado='copiando'", params![texto, x.id])?;
                Ok(())
            })?;
            conflicto(&texto)
        })
    }

    /// Ya no queda nada de él: vuelve como si saliera de la papelera.
    fn rehacer(
        &self,
        q: &Pedido,
        mut fila: Fila,
        mut obra: Obra<'_>,
        volver: &dyn Fn(&Connection) -> Result<(), Error>,
        marcha: &Marcha<'_>,
    ) -> Res<()> {
        let Pedido {
            copia: d,
            m,
            x,
            disco,
            persona,
            clave,
        } = q;
        let motor = self.motor_de_copias()?;
        let Some(Sql::Integer(antes)) = fila.get("generacion") else {
            return conflicto("La base de datos de la copia no está bien.");
        };
        // En la cola de borrado puede quedar algún disco suyo de entonces.
        let mut generacion = antes + 1;
        let nombre = |g| format!("{}-{}-g{g}.qcow2", motor.prefijo(), x.id);
        while motor.existe_disco(&nombre(generacion))? {
            generacion += 1;
        }
        let nuevo = nombre(generacion);
        obra.traer(d, disco, &nuevo, marcha, clave.as_ref())?;
        let mut aviso = "Recuperado de una copia de seguridad.";
        let callada = Marcha {
            corte: marcha.corte,
            sigue: &|_| (),
        };
        // Su segundo disco y sus variables de arranque.
        for campo in ["disco2", "nvram"] {
            let v = texto(&fila, campo);
            if v.is_empty() || motor.existe_disco(v)? {
                continue;
            }
            match m.disco(v) {
                Some(q) => obra.traer(d, q, v, &callada, clave.as_ref())?,
                None if campo == "disco2" => {
                    aviso = "Recuperado de una copia de seguridad que no tenía su segundo disco: estará vacío."
                }
                None => {}
            }
        }
        for (k, v) in [
            ("volumen", Sql::Text(nuevo)),
            ("generacion", Sql::Integer(generacion)),
            ("creador", Sql::Integer(*persona)),
            ("estado", Sql::Text("apagado".into())),
            ("aviso", Sql::Text(aviso.into())),
            ("edita", Sql::Text(String::new())),
            ("encendido", Sql::Null),
        ] {
            fila.insert(k.into(), v);
        }
        obra.terminar(|t, _| {
            volver(t)?;
            let dueno = t.query_row("SELECT id FROM personas WHERE usuario=?", [&x.usuario], |r| r.get(0));
            fila.insert("dueno".into(), Sql::Integer(dueno.optional()?.unwrap_or(*persona)));
            let mut u = texto(&fila, "uuid").to_owned();
            let mut hay = t.prepare("SELECT 1 FROM escritorios WHERE substr(uuid,1,6)=substr(?,1,6)")?;
            while u.is_empty() || hay.exists([&u])? {
                u = uuid::Builder::from_random_bytes(rand::random()).into_uuid().to_string(); // el mismo, o uno con la misma MAC
            }
            t.execute("DELETE FROM tpm_sobrantes WHERE uuid=?", [&u])?;
            fila.insert("uuid".into(), Sql::Text(u));
            poner(t, "escritorios", &fila)?;
            for v in [texto(&fila, "volumen"), texto(&fila, "disco2"), texto(&fila, "nvram")] {
                t.execute("DELETE FROM sobrantes WHERE volumen=?", [v])?;
            }
            // Recupera su sitio en el despliegue, salvo que ya no exista o lo ocupe otro. Igual que en la papelera.
            t.execute("UPDATE escritorios AS e SET despliegue=NULL,pieza=NULL WHERE id=? AND despliegue IS NOT NULL AND (
                NOT EXISTS(SELECT 1 FROM despliegue_piezas z JOIN despliegues d ON d.id=z.despliegue WHERE z.id=e.pieza AND d.borrando=0)
                OR EXISTS(SELECT 1 FROM despliegue_para WHERE despliegue=e.despliegue AND con='sin' AND valor=CAST(e.dueno AS TEXT))
                OR EXISTS(SELECT 1 FROM escritorios o WHERE o.dueno=e.dueno AND o.pieza=e.pieza AND o.id<>e.id AND o.estado NOT IN('papelera','desechando')))", [&x.id])?;
            Ok(())
        })
    }
}

/// La base de la copia, en memoria. No se escribe en ningún sitio.
impl PortalSolo {
    /// Prueba la última copia sin tocar el escritorio de nadie: lee sus cuentas y, enteros, los discos de un escritorio.
    /// El motor simulado no puede encenderlo, y el texto lo dice.
    pub(in crate::solo) fn copia_sirve(&self) -> Res<(&'static str, String)> {
        if self.copias.hay_trabajo() {
            return conflicto("Hay una tarea de copias en marcha.");
        }
        let Some(d) = formato::todas(&self.carpeta_de_copias()?)?
            .into_iter()
            .next()
        else {
            return conflicto("Todavía no hay ninguna copia de seguridad.");
        };
        let marcha = Marcha {
            corte: &self.copias.corte,
            sigue: &|_| (),
        };
        let leida = Manifiesto::leer(&d).and_then(|m| {
            let clave = self.copias.clave_de(&m)?;
            let bd = leer_base(&d, &m, &marcha, clave.as_ref())?;
            let mut l = vec![];
            // Si no hay ningún escritorio en la copia, vale una plantilla.
            for tabla in ["escritorios", "plantillas"] {
                l = bd
                    .prepare(&format!("SELECT id,volumen FROM {tabla}"))?
                    .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
                    .collect::<rusqlite::Result<Vec<(String, String)>>>()?;
                // Como Python: sin su base en la copia no vale, y entonces se mira una plantilla.
                l.retain(|(_, v)| {
                    m.disco(v).is_some_and(|q| {
                        let entera = |b: &String| m.disco(b).is_some_and(|b| b.base.is_none());
                        q.base.as_ref().is_none_or(entera)
                    })
                });
                if !l.is_empty() {
                    break;
                }
            }
            Ok((m, l))
        });
        let (m, filas) = match leida {
            Ok(x) => x,
            Err(Fallo::Parada) => return Err(Fallo::Parada),
            Err(_) if !d.is_dir() => {
                return conflicto("No se ha podido leer la última copia de seguridad.");
            }
            Err(_) => {
                return Ok((
                    "mal",
                    "La última copia está dañada: no se pueden leer sus cuentas. Haz otra.".into(),
                ));
            }
        };
        let clave = self.copias.clave_de(&m)?;
        let dia = chrono::DateTime::from_timestamp(m.cuando as i64, 0)
            .map(|t| {
                t.with_timezone(&chrono::Local)
                    .format("%d/%m/%Y")
                    .to_string()
            })
            .unwrap_or_default();
        // Primero los que hace más que no se prueban y, de esos, el que menos ocupa.
        let hechas = sesion::ajuste(&self.estado()?.bd.0, "copia_probada")?;
        let hechas = hechas.as_array().cloned().unwrap_or_default();
        let candidato = filas
            .iter()
            .filter_map(|(id, v)| {
                let q = m.disco(v)?;
                let b = match &q.base {
                    Some(b) => Some(m.disco(b).filter(|b| b.base.is_none())?),
                    None => None,
                };
                let hace = hechas.iter().position(|x| x == id).unwrap_or(usize::MAX);
                let largo = q.archivo.largo + b.map_or(0, |b| b.archivo.largo);
                Some((id, q, b, std::cmp::Reverse(hace), largo))
            })
            .min_by_key(|x| (x.3, x.4));
        let Some((id, q, b, ..)) = candidato else {
            return conflicto(
                "En la última copia no hay ningún escritorio que se pueda probar aquí.",
            );
        };
        let mut probadas = vec![json!(id)];
        probadas.extend(hechas.into_iter().filter(|x| x != id).take(199));
        self.apuntar(|t, _| ajustar(t, "copia_probada", probadas.into()))?;
        for a in b.into_iter().chain([q]).map(|x| &x.archivo) {
            let leer = || -> std::io::Result<u64> {
                std::io::copy(
                    &mut Lee::nuevo(&d, a, &marcha, clave.as_ref())?,
                    &mut std::io::sink(),
                )
            };
            if leer().is_err() {
                marcha.cortar()?;
                if !d.is_dir() {
                    return conflicto(
                        "La copia ha dejado de estar disponible mientras se probaba.",
                    );
                }
                return Ok((
                    "mal",
                    format!("Copia del {dia}: un disco no se ha podido recuperar. Haz otra copia."),
                ));
            }
        }
        Ok((
            "bien",
            format!(
                "Copia del {dia}: las cuentas y los discos de un escritorio se leen bien. No se ha encendido."
            ),
        ))
    }
}

pub(super) fn leer_base(
    d: &Path,
    m: &Manifiesto,
    marcha: &Marcha<'_>,
    clave: Option<&Clave>,
) -> Res<Connection> {
    let mut b = Vec::new();
    Lee::nuevo(d, &m.base, marcha, clave)?.read_to_end(&mut b)?;
    if b.len() < 100 || !b.starts_with(b"SQLite format 3\0") {
        return conflicto("La base de datos de la copia no está bien.");
    }
    b[18..20].fill(1);
    let mut bd = Connection::open_in_memory()?;
    bd.deserialize_read_exact(MAIN_DB, &b[..], b.len(), true)?;
    bd.execute_batch("PRAGMA trusted_schema=OFF")?;
    Ok(bd)
}
