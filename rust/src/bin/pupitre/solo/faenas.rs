//! Lo que tarda con el motor real: se hace en segundo plano y con la base suelta. Traduce `Servicio.lanzar`, `retomar` y `conciliar`.
//! El estado del escritorio dice siempre qué falta, así que una caída del portal no deja nada a medias.
use super::{
    central::{Central, Encargo, Obra, Que, Real},
    colas::{Carril, Cola, Orden as EnCola},
    suspender, *,
};
use crate::motor::real::Kvm;
use crate::volver::corte;
use pupitre::horarios::Orden;
use rusqlite::{OptionalExtension, Transaction};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::{PoisonError, Weak},
    thread,
    time::Instant,
};

static COPIAS: espacio::Apalabrado = espacio::Apalabrado::nuevo();
const FALLO: &str = "No se ha podido completar la operación.";
/// Lo que dicen `qemu-img` o libvirt cuando no queda sitio, dicho para quien no sabe qué es eso.
fn sin_sitio(fallo: &str) -> &str {
    if fallo.contains("No space left on device") {
        espacio::NO_QUEDA
    } else {
        fallo
    }
}
const CONGELADO: &str =
    "En pausa: el servidor se ha quedado sin disco. No lo pares. Seguirá solo cuando haya sitio.";
const TARDA: &str = "Tarda más de lo normal. Puedes abrirlo para ver qué ocurre.";
/// Copiar discos no hace esperar a quien enciende.
const FAENAS: usize = 3;
/// Lo que ha fallado no se repite al momento.
const DESCANSO: Duration = Duration::from_secs(30);
/// Con el motor en pie antes de intentarlo, las veces seguidas que puede dejar de contestar antes de dejarlo: puede ser el
/// propio intento el que lo tumba, y repetirlo sin fin lo tumbaría para todo el centro.
const INTENTOS: u32 = 3;

/// Lo que se le dice a quien esperaba eso que ya no se va a repetir.
fn agotado(estado: &str) -> String {
    let que = match estado {
        "creando" => "preparar",
        "restaurando" => "restaurar",
        _ => "eliminar",
    };
    format!(
        "No se ha podido {que}: al intentarlo, el programa que mueve los escritorios deja de contestar. No se repetirá solo. Avisa a quien administra el servidor."
    )
}

/// Un borrado que se ha dejado de intentar lleva este aviso: los repasos que eliminan solos no lo vuelven a coger.
pub(super) fn borrado_rendido() -> String {
    agotado("borrando")
}

/// Cuando lo que falla es libvirt, no el escritorio.
const SIN_MOTOR: &str =
    "El programa que mueve los escritorios no contesta. Vuelve a intentarlo dentro de un momento.";
const SIN_MOTOR_CREANDO: &str = "El programa que mueve los escritorios no contesta. Se terminará de preparar solo cuando vuelva.";

/// Lo que se le dice al dueño cuando una orden no sale.
/// QEMU no abre un disco que alguien tiene cogido: lo normal, una copia que libvirt sigue haciendo tras caer el portal.
const DISCO_OCUPADO: &str = "Su disco está ocupado, quizá por una copia que aún no ha terminado. Espera unos minutos y vuelve a iniciarlo.";

fn publico(fallo: &str) -> &str {
    if motor::sin_motor(fallo) {
        return SIN_MOTOR;
    }
    if fallo.contains("Failed to get \"write\" lock") {
        return DISCO_OCUPADO;
    }
    let claro = fallo.starts_with("Falta el disco del escritorio.")
        || fallo.starts_with("El almacén «")
        || fallo.starts_with("El escritorio no ha respondido");
    if claro { fallo } else { FALLO }
}

/// Segundos de apagado ordenado. Un sistema instalado a mano se toma más tiempo.
pub(super) fn paciencia(so: &str) -> Duration {
    Duration::from_secs(if so.is_empty() { 60 } else { 240 })
}

/// Dónde pueden cortar las pruebas al guardar una plantilla: justo después de cada paso.
fn paso(o: &Obra) -> &'static str {
    match o {
        Obra::SinIdentidad(_) => "plantilla-identidad",
        Obra::Parar { .. } => "plantilla-parado",
        Obra::Copia(..) => "plantilla-disco",
        Obra::Vars(..) => "plantilla-vars",
        _ => "",
    }
}

/// Hasta que termine la copia, ese sitio no es de nadie más.
fn apartar(k: &Kvm, origen: &str, entera: bool) -> Result<espacio::Hueco<'static>, Error> {
    let falta = espacio::peso(k, origen, entera)?;
    // El sitio del almacén donde va a quedar la copia.
    let reg = k.almacenes();
    let destino = if entera {
        reg.uso(almacenes::USOS[1])
    } else {
        reg.donde(origen)
    };
    let libre = match destino.and_then(|a| reg.espacio(&a)) {
        Some(x) => x,
        None => k.principal()?,
    };
    let hueco = COPIAS.apartar(libre.1, falta);
    Ok(hueco.ok_or(espacio::NO_QUEDA)?)
}

/// Una orden a libvirt. Puede tardar: nunca con la base ni el estado cogidos.
fn hacer(k: &mut Kvm, obra: &Obra, espera: Duration) -> Result<(), Error> {
    match obra {
        Obra::Encender { uuid, volumen } => {
            if let Some(e) = k.almacenes().averia(volumen) {
                return Err(e.into());
            }
            if !k.existe_disco(volumen)? {
                return Err("Falta el disco del escritorio. Recupéralo de una copia de seguridad o restáuralo para volver a empezar.".into());
            }
            k.encender(uuid, volumen)
        }
        Obra::Apagar(u) => k.apagar(u),
        Obra::Forzar(u) => k.forzar(u),
        Obra::Reiniciar { uuid, forzar } => k.reiniciar(uuid, *forzar),
        Obra::Tpm(u) => k.olvidar_tpm(u),
        Obra::Suspender { uuid, archivo } => k.suspender(uuid, archivo),
        Obra::Reanudar {
            uuid,
            volumen,
            archivo,
            sello,
        } => k.reanudar(uuid, volumen, archivo, sello),
        Obra::Limites(_) => Err("Los límites salen de la base: van por «limites_vivos.rs».".into()),
        Obra::Borrar(v) => k.borrar_disco(v),
        Obra::BorrarBase(v) => k.borrar_base(v),
        Obra::SinIdentidad(u) => k.sin_identidad(u, false),
        Obra::Parar { uuid, forzar } => {
            if *forzar {
                k.forzar(uuid)?;
            }
            let (fin, mut otra) = (Instant::now() + espera, Instant::now());
            while k.en_marcha()?.contains(uuid) {
                let ahora = Instant::now();
                if ahora > fin {
                    return Err(
                        "El escritorio no se ha parado a tiempo. No se ha tocado nada.".into(),
                    );
                }
                // Un sistema que está arrancando puede no hacer caso a la primera.
                if !forzar && ahora >= otra {
                    otra = ahora + Duration::from_secs(10);
                    let _ = k.apagar(uuid);
                }
                thread::sleep(Duration::from_millis(500));
            }
            Ok(())
        }
        Obra::Resto(v) => {
            if k.existe_disco(v)? {
                k.borrar_disco(v)?;
            }
            Ok(())
        }
        Obra::Vacio(v, gib) => k.disco_vacio(v, *gib),
        Obra::Desde(b, v) => k.disco_desde(b, v),
        Obra::Capa(o, v) => {
            let _hueco = apartar(k, o, false)?;
            k.copiar_capa(o, v)
        }
        // Su sitio se aparta en `guardar_plantilla`, antes de tocar la máquina.
        Obra::Copia(o, v) => k.copiar_disco(o, v),
        Obra::Vars(o, v) => k.copiar_capa(o, v),
        Obra::Ampliar(v, gib) => k.ampliar(v, *gib),
        Obra::Liberar {
            uuid,
            volumen,
            windows,
        } => {
            if !k.liberar(uuid, volumen, *windows)? {
                return Err("El escritorio no ha respondido.".into());
            }
            Ok(())
        }
        Obra::Medio(v, tam) => k.renovar_medio(v, *tam),
        Obra::Incorporar(v, capacidad, base) => k.incorporar(v, *capacidad, base.as_deref()),
    }
}

/// Reserva una máquina o un disco mientras dure.
pub(super) struct Reserva(Box<Real>, String);
impl Reserva {
    pub fn nueva(r: &Real, clave: &str) -> Self {
        r.ocupar(clave);
        Self(Box::new(r.clone()), clave.into())
    }
}
impl Drop for Reserva {
    fn drop(&mut self) {
        self.0.soltar(&self.1);
    }
}

/// Lo que tiene cogido una faena. Se suelta a la vez que se publica cómo queda el escritorio, con el portal todavía
/// cogido: quien lo ve parado ya puede encenderlo.
struct Fin {
    id: String,
    cola: Arc<Cola>,
    reserva: Reserva,
}
impl Fin {
    fn cerrar(self, bd: &Connection, bien: bool) {
        let empezado = self.cola.larga_en_curso(&self.id);
        if self.cola.apunta()
            && let Err(e) = trabajos::acabar_larga(bd, &self.id, bien, empezado)
        {
            eprintln!("No se ha podido apuntar un trabajo: {e}");
        }
        self.cola.acabar_larga(&self.id);
        drop(self.reserva);
    }
}

/// El aviso de uno que se ve parado: el de la parada pedida se queda, el resto ya no vale.
fn porque(estado: &str, aviso: &str) -> String {
    if estado == "apagando" {
        aviso.into()
    } else {
        String::new()
    }
}

/// Un escritorio que se ha parado, o que no ha llegado a arrancar.
pub(super) fn parado(
    bd: &Connection,
    id: &str,
    estado: &str,
    aviso: &str,
    ahora: f64,
) -> Result<(), Error> {
    bd.execute(
        "UPDATE escritorios SET estado=?,aviso=? WHERE id=?",
        [estado, aviso, id],
    )?;
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![ahora, id],
    )?;
    enchufes::soltar(bd, id)
}

/// Al soltar el estado: lo que ya está confirmado sale hacia libvirt.
pub(super) fn despachar(bd: &Connection, motor: &mut Central) {
    let Some(r) = motor.real_mut() else { return };
    let quien = std::mem::take(&mut r.quien);
    if quien != 0
        && let Err(e) = trabajos::largas(bd, r, quien)
    {
        eprintln!("No se ha podido apuntar un trabajo: {e}");
    }
    if r.despues.is_empty() {
        return;
    }
    if let Err(e) = r.apuntar(bd) {
        eprintln!("No se han podido apuntar los discos que sobran: {e}");
    }
    let l = std::mem::take(&mut r.despues);
    for o in l.iter().filter(|o| o.ocupa()) {
        r.ocupar(o.de());
    }
    trabajos::encolar(bd, r, l, quien);
}

/// Se conecta a libvirt y mira qué hay. Si no contesta, el portal no arranca: sin saber qué está en marcha no se puede decidir nada.
pub(super) fn abrir(
    uri: &str,
    yo: &Arc<std::sync::OnceLock<Weak<PortalSolo>>>,
    bd: &Connection,
    almacenes: Arc<almacenes::Almacenes>,
) -> Result<Central, Error> {
    let (pozo, carpeta) = if uri.starts_with("test:") {
        ("default-pool", "/default-pool")
    } else {
        (crate::motor::POZO, crate::motor::CARPETA)
    };
    let yo = yo.clone();
    let base: crate::motor::real::ConBase = Arc::new(move |f| {
        let p = yo.get().and_then(Weak::upgrade);
        let p = p.ok_or("El portal aún no está listo.")?;
        let mut e = p.estado()?;
        e.bd.a_la_vez(|bd| f(bd))
    });
    let mut k = Kvm::abrir(uri, pozo, carpeta, base, almacenes)?;
    if cfg!(debug_assertions) && uri.starts_with("test:") {
        // El controlador de pruebas empieza vacío cada vez y no tiene filtros: se ponen los discos que dice la base.
        let sql = format!(
            "SELECT DISTINCT volumen FROM ({}) WHERE volumen<>''",
            motor::REFERENCIAS
        );
        for v in bd.prepare(&sql)?.query_map([], |f| f.get::<_, String>(0))? {
            let v = v?;
            if k.propio(&v) {
                k.disco_vacio(&v, 1)?;
            }
        }
    } else {
        k.preparar()?;
    }
    soltar_copias(&k, bd)?;
    Ok(Central::Real(Box::new(Real::nuevo(k)?)))
}
/// El portal se cayó copiando un disco en marcha: sin soltarlo, su máquina no deja hacer otra copia.
pub(super) fn soltar_copias(k: &Kvm, bd: &Connection) -> Result<(), Error> {
    let marca = format!("{}-copia-", k.prefijo());
    let quedan = "SELECT 1 FROM sobrantes WHERE substr(volumen,1,length(?1))=?1";
    if bd.prepare(quedan)?.exists([&marca])? {
        let uuids = bd
            .prepare("SELECT uuid FROM escritorios")?
            .query_map([], |f| f.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?;
        if let Err(e) = k.soltar_copias(&uuids) {
            eprintln!("No se han podido soltar las copias en marcha: {e}");
        }
    }
    Ok(())
}

fn de_uuid(bd: &Connection, uuid: &str, estado: &str) -> Result<Option<String>, Error> {
    Ok(bd
        .query_row(
            "SELECT id FROM escritorios WHERE uuid=? AND estado=?",
            [uuid, estado],
            |f| f.get(0),
        )
        .optional()?)
}
/// Lo que se puede contar de un fallo. Lo de libvirt queda en el registro del servidor: a quien lo usa no le dice nada.
fn causa(fallo: &Error, otra: &str) -> String {
    let texto = fallo.to_string();
    let nuestro = [
        "El disco ha cambiado",
        "Ha cambiado la red",
        "La memoria guardada no es",
        "Tiene un",
        "Tiene una",
    ];
    if nuestro.iter().any(|p| texto.starts_with(p)) {
        texto
    } else if motor::sin_motor(&texto) {
        SIN_MOTOR.into()
    } else {
        otra.into()
    }
}
/// Vuelve a «suspendido», con la memoria como estaba.
fn no_recuperado(bd: &Connection, id: &str, texto: &str, ahora: f64) -> Result<(), Error> {
    bd.execute(
        "UPDATE escritorios SET estado='suspendido',aviso=?,encendido=NULL WHERE id=?",
        params![texto, id],
    )?;
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![ahora, id],
    )?;
    Ok(())
}

struct Fila {
    id: String,
    uuid: String,
    estado: String,
    generacion: i64,
    aviso: String,
    so: String,
    windows: String,
    temporal: bool,
    volumen: String,
}
/// Lo que recuerda la vigilancia de cada escritorio.
struct Visto {
    estado: String,
    desde: Instant,
    pedidos: u32,
    seguido: Option<Instant>,
}
enum Paso {
    Marcar(&'static str, String),
    Avisar(&'static str),
    Forzar,
    Temporal,
}

impl PortalSolo {
    pub(super) fn real(&self) -> Result<Real, Error> {
        let e = self.estado()?;
        Ok(e.motor.real().ok_or("El motor es simulado.")?.clone())
    }
    /// Hace una orden y deja apuntado lo que ha cambiado, antes de que nadie más la pueda dar por hecha o por pendiente.
    pub(super) fn aplicar(&self, k: &mut Kvm, o: &Obra, espera: Duration) -> Result<(), Error> {
        let hecho = hacer(k, o, espera);
        // Aunque falle puede haber cambiado algo: se mira.
        let vivos = k.en_marcha();
        let disco = match o {
            Obra::Encender { .. }
            | Obra::Apagar(_)
            | Obra::Forzar(_)
            | Obra::Reiniciar { .. }
            | Obra::Suspender { .. }
            | Obra::Reanudar { .. }
            | Obra::Parar { .. }
            | Obra::SinIdentidad(_)
            | Obra::Limites(_)
            | Obra::Tpm(_) => None,
            _ => Some((o.de(), k.disco(o.de()))),
        };
        // Lo que para una máquina suelta sus discos: la vigilancia ya no la verá en marcha y no volvería a mirarlos.
        let todos = matches!(
            o,
            Obra::Apagar(_) | Obra::Forzar(_) | Obra::Parar { .. } | Obra::Suspender { .. }
        )
        .then(|| k.inventario());
        let mut e = self.estado()?;
        let r = e.motor.real_mut().ok_or("El motor es simulado.")?;
        r.cambios += 1;
        let v = Arc::make_mut(&mut r.vista);
        if let Ok(vivos) = vivos {
            v.vivos = vivos;
        }
        if let Some(Ok(discos)) = todos {
            v.discos = discos;
        }
        match disco {
            Some((n, Ok(Some(d)))) => {
                v.discos.insert(n.into(), d);
            }
            Some((n, Ok(None))) => {
                v.discos.remove(n);
            }
            _ => {}
        }
        hecho
    }

    /// Una transacción que necesita cambios en libvirt antes de confirmarse. Se repite entera, con lo ya hecho apuntado, hasta que no pide
    /// nada más: si entretanto ha cambiado algo en la base, no llega a confirmarse. Los discos que sobren quedan en «sobrantes».
    pub(super) fn obrar<T>(
        &self,
        espera: Duration,
        f: impl FnMut(&Transaction<'_>, &mut dyn Motor) -> Result<T, Error>,
    ) -> Result<T, Error> {
        self.obrar_y(espera, f, |_| {})
    }
    /// Como `obrar`, y con lo confirmado y el portal aún cogido se llama a `publicado`.
    pub(super) fn obrar_y<T>(
        &self,
        espera: Duration,
        mut f: impl FnMut(&Transaction<'_>, &mut dyn Motor) -> Result<T, Error>,
        publicado: impl FnOnce(&Connection),
    ) -> Result<T, Error> {
        let mut k = self.real()?.kvm;
        let (mut hechas, mut reservas) = (vec![], vec![]);
        for _ in 0..20 {
            let falta = {
                let mut e = self.estado()?;
                let Estado { bd, motor, .. } = &mut *e;
                let r = motor.real().ok_or("El motor es simulado.")?;
                let mut copia = r.para_faena(&hechas);
                let hecho = bd.a_la_vez(|bd| {
                    let x = f(bd, &mut copia)?;
                    copia.apuntar(bd)?;
                    Ok(x)
                });
                match hecho {
                    Ok(x) => {
                        if let Some(r) = motor.real_mut() {
                            *r = copia.confirmada();
                        }
                        // Lo reservado se suelta antes que el portal: nadie ve el resultado con la máquina aún cogida.
                        reservas.clear();
                        publicado(&bd.0);
                        return Ok(x);
                    }
                    Err(fallo) => {
                        let falta: Obra = copia.falta.take().ok_or(fallo)?;
                        reservas.push(Reserva::nueva(r, falta.de()));
                        if let Some(v) = falta.nuevo() {
                            bd.0.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [v])?;
                        }
                        falta
                    }
                }
            };
            self.aplicar(&mut k, &falta, espera)?;
            corte(paso(&falta));
            hechas.push(falta);
        }
        Err("La operación no termina de prepararse.".into())
    }

    /// Una orden que ya estaba confirmada. Si falla, se ve en el escritorio.
    fn cumplir(
        &self,
        o: &Obra,
        publicado: impl FnOnce(&Connection, &Result<(), Error>),
    ) -> Result<(), Error> {
        if let Obra::Limites(uuid) = o {
            return self.limitar_en_vivo(uuid);
        }
        let Real {
            kvm: mut k, cola, ..
        } = self.real()?;
        let hecho = self
            .aplicar(&mut k, o, Duration::from_secs(60))
            .and_then(|()| {
                let Obra::Reiniciar { uuid, .. } = o else {
                    return Ok(());
                };
                let e = self.estado()?;
                let (so, windows): (String, String) = e.bd.0.query_row(
                    "SELECT coalesce(so,''),coalesce(windows,'') FROM escritorios WHERE uuid=?",
                    [uuid],
                    |f| Ok((f.get(0)?, f.get(1)?)),
                )?;
                drop(e);
                // Sin agente no hay forma de saber si ha hecho caso: queda «Forzar reinicio».
                let avisa = matches!(windows.as_str(), "probando" | "preparado");
                if !so.is_empty() && !avisa {
                    return Ok(());
                }
                // El «listo» de antes del reinicio no cuenta.
                for _ in 0..if avisa { 360 } else { 60 } {
                    thread::sleep(Duration::from_millis(500));
                    // Si se pide pararlo, no se hace esperar a la parada.
                    if !k.listo(uuid, avisa) || cola.apremia(uuid) {
                        return Ok(());
                    }
                }
                Err("El escritorio no ha respondido a la orden de reinicio.".into())
            });
        // Se pregunta a libvirt sin tener cogido el portal.
        let guardada = match (o, &hecho) {
            (Obra::Suspender { archivo, .. }, Ok(())) => Some(k.memoria(archivo)),
            _ => None,
        };
        let mut e = self.estado()?;
        let ahora = segundos()?;
        match (o, &hecho) {
            (Obra::Suspender { uuid, .. }, _) => {
                let Estado { bd, motor, .. } = &mut *e;
                bd.a_la_vez(|bd| {
                    let Some(id) = de_uuid(bd, uuid, "suspendiendo")? else {
                        return Ok(());
                    };
                    match (&hecho, guardada) {
                        (Ok(()), Some(bytes)) => {
                            // Sin saber lo que ocupa se cuenta lo apartado, que es más.
                            let bytes = match bytes {
                                Ok(b) => b,
                                Err(_) => bd.query_row(
                                    "SELECT bytes FROM suspendidos WHERE escritorio=?",
                                    [&id],
                                    |f| f.get(0),
                                )?,
                            };
                            let sello = suspender::sello(bd, motor, &id)?;
                            suspender::confirmar(bd, &id, &sello, bytes, ahora)?;
                        }
                        (fallo, _) => {
                            let causa =
                                fallo.as_ref().err().map_or(String::new(), |e| causa(e, ""));
                            suspender::soltar(bd, &id)?;
                            bd.execute(
                                "UPDATE escritorios SET estado='arrancando',aviso=? WHERE id=?",
                                params![
                                    format!("No se ha podido suspender y sigue en marcha. {causa}"),
                                    id
                                ],
                            )?;
                        }
                    }
                    Ok(())
                })?;
            }
            (Obra::Reanudar { uuid, .. }, Ok(())) => {
                let Estado { bd, .. } = &mut *e;
                bd.a_la_vez(|bd| {
                    if let Some(id) = de_uuid(bd, uuid, "arrancando")? {
                        suspender::soltar(bd, &id)?;
                    }
                    Ok(())
                })?;
            }
            (Obra::Reanudar { uuid, .. }, Err(fallo)) => {
                let texto = format!(
                    "No se ha podido recuperar lo que quedó abierto. {} Sigue guardado: puedes reintentarlo o arrancar normal.",
                    causa(fallo, "La memoria guardada no se puede cargar.")
                );
                let Estado { bd, .. } = &mut *e;
                bd.a_la_vez(|bd| {
                    if let Some(id) = de_uuid(bd, uuid, "arrancando")? {
                        no_recuperado(bd, &id, &texto, ahora)?;
                    }
                    Ok(())
                })?;
            }
            (Obra::Borrar(v) | Obra::BorrarBase(v), Ok(())) => {
                e.bd.0
                    .execute("DELETE FROM sobrantes WHERE volumen=?", [v])?;
            }
            (Obra::Tpm(u), Ok(())) => {
                e.bd.0
                    .execute("DELETE FROM tpm_sobrantes WHERE uuid=?", [u])?;
            }
            (
                Obra::Encender { uuid, .. }
                | Obra::Apagar(uuid)
                | Obra::Forzar(uuid)
                | Obra::Reiniciar { uuid, .. },
                Err(fallo),
            ) => {
                let texto = fallo.to_string();
                let caido = motor::sin_motor(&texto);
                let texto = publico(&texto);
                e.bd.a_la_vez(|bd| {
                    let id: Option<String> = bd
                        .query_row(
                            "SELECT id FROM escritorios WHERE uuid=? AND estado IN('arrancando','apagando')",
                            [uuid],
                            |f| f.get(0),
                        )
                        .optional()?;
                    if let Some(id) = id {
                        // Sin libvirt el escritorio no se ha roto: se queda como estaba antes de pedirlo, para repetirlo.
                        // Si lo creído no es verdad, la vigilancia lo corrige cuando vuelva.
                        if caido && !matches!(o, Obra::Encender { .. }) {
                            bd.execute(
                                "UPDATE escritorios SET estado='listo',aviso=? WHERE id=?",
                                [texto, &id],
                            )?;
                        } else {
                            // Si sigue en marcha, la vigilancia lo devolverá a «arrancando» sin perder el porqué.
                            let aun = caido || texto == DISCO_OCUPADO;      // el escritorio no se ha roto
                            let estado = if aun { "apagado" } else { "error" };
                            parado(bd, &id, estado, texto, ahora)?;
                        }
                    }
                    Ok(())
                })?;
            }
            _ => {}
        }
        publicado(&e.bd.0, &hecho);
        hecho
    }

    /// Cumple una orden de la cola, apunta cómo ha acabado y suelta la máquina.
    fn ejecutar(&self, r: &Real, o: EnCola) {
        let mut suelta = false;
        let soltar = |bd: Option<&Connection>, hecho: &Result<(), Error>| {
            if let Err(e) = hecho {
                eprintln!("Motor: {} no ha salido bien: {e}", o.obra.de());
            }
            if let Some(bd) = bd
                && o.trabajo > 0
            {
                let empezado = r.cola.en_curso().get(&o.trabajo).copied();
                let fallo = hecho
                    .as_ref()
                    .err()
                    .map(|e| publico(&e.to_string()).to_owned());
                if let Err(e) = trabajos::acabar(bd, o.trabajo, fallo.as_deref(), empezado) {
                    eprintln!("No se ha podido apuntar un trabajo: {e}");
                }
            }
            r.cola.hecha(&o.obra);
            if o.obra.ocupa() {
                r.soltar(o.obra.de());
            }
        };
        // Con lo que ha quedado escrito se suelta la máquina, antes de soltar el portal.
        let hecho = self.cumplir(&o.obra, |bd, hecho| {
            soltar(Some(bd), hecho);
            suelta = true;
        });
        if !suelta {
            match self.estado() {
                Ok(e) => soltar(Some(&e.bd.0), &hecho),
                Err(_) => soltar(None, &hecho),
            }
        }
        #[cfg(test)]
        r.cola.parar_aqui();
    }

    /// Termina lo que dice el estado del escritorio.
    fn faena(
        &self,
        id: &str,
        estado: &str,
        so: &str,
        e: &Encargo,
        fin: &mut Option<Fin>,
    ) -> Result<(), Error> {
        let ahora = segundos()?;
        let espera = paciencia(so);
        if estado != "creando" && !matches!(e.que, Que::Guardar(..)) {
            miniaturas::olvidar(&self.datos, id); // enseña lo que había en el disco de antes
        }
        // Si no hay que encenderlo después, con esto queda acabado.
        let acabar = |fin: &mut Option<Fin>, bd: &Connection| {
            if !e.encender
                && let Some(f) = fin.take()
            {
                f.cerrar(bd, true);
            }
        };
        match (estado, &e.que) {
            ("creando", _) => self.obrar_y(
                espera,
                |bd, m| crear::terminar(bd, m, id),
                |bd| acabar(fin, bd),
            ),
            ("restaurando", _) => self.obrar_y(
                espera,
                |bd, m| discos::restaurar(bd, m, id, None, ahora),
                |bd| acabar(fin, bd),
            ),
            ("borrando", _) => self.obrar_y(
                espera,
                |bd, m| bajas::eliminar(bd, m, id, ahora),
                |bd| acabar(fin, bd),
            ),
            ("copiando", Que::Guardar(punto)) => self.obrar_y(
                espera,
                |bd, m| {
                    discos::parar(bd, m, id, ahora, false)?;
                    discos::guardar(bd, m, id, punto, ahora)
                },
                |bd| acabar(fin, bd),
            ),
            ("copiando", Que::Volver(punto)) => self.obrar_y(
                espera,
                |bd, m| discos::restaurar(bd, m, id, Some(punto), ahora),
                |bd| acabar(fin, bd),
            ),
            ("guardando", Que::Plantilla(g)) => {
                self.guardar_plantilla(id, g, espera, |bd| acabar(fin, bd))
            }
            ("guardando", _) => Err(plantillas::INTERRUMPIDO.into()),
            // No se sabe qué se estaba copiando: el portal se cerró a la mitad.
            _ => Err("Se interrumpió la copia del disco. No se ha perdido nada: mira sus puntos de recuperación.".into()),
        }?;
        if !e.encender {
            return Ok(());
        }
        let mut estado = self.estado()?;
        let Estado { bd, motor, .. } = &mut *estado;
        let mut copia = motor.clone();
        bd.a_la_vez(|bd| {
            let mut reloj = horarios::Reloj {
                bd,
                motor: &mut copia,
                ahora,
            };
            if let Some(aviso) = reloj.hacer(id, Orden::Encender)? {
                bd.execute("UPDATE escritorios SET aviso=? WHERE id=?", [&aviso, id])?;
            }
            Ok(())
        })?;
        *motor = copia;
        if let Some(f) = fin.take() {
            f.cerrar(&bd.0, true);
        }
        Ok(())
    }
    /// Le quita la identidad, lo para y copia su disco. Hasta que está todo copiado, la plantilla no cambia.
    fn guardar_plantilla(
        &self,
        id: &str,
        g: &plantillas::Guardado,
        espera: Duration,
        publicado: impl FnOnce(&Connection),
    ) -> Result<(), Error> {
        let ahora = segundos()?;
        // Limpiar la identidad no tiene vuelta atrás: antes, todo lo que puede impedir la copia.
        let k = self.real()?.kvm;
        let (volumen, nvram) = plantillas::origen(&self.estado()?.bd.0, id)?;
        for n in [&volumen, &nvram] {
            if !n.is_empty() && !k.existe_disco(n)? {
                return Err("Falta un disco del escritorio.".into());
            }
        }
        let _hueco = apartar(&k, &volumen, true)?;
        let hecho = self.obrar_y(
            espera,
            |bd, m| plantillas::terminar(bd, m, id, g, ahora),
            |bd| {
                corte("plantilla-apuntada");
                publicado(bd)
            },
        );
        hecho.map_err(|e| {
            if e.to_string().starts_with("El escritorio no se ha parado") {
                g.no_para().into()
            } else {
                e
            }
        })
    }
    /// Lo que repetido tumbaría el motor una y otra vez se queda en «Error», diciendo por qué.
    fn dejar_de_intentar(&self, id: &str, estado: &str) -> Result<(), Error> {
        let e = self.estado()?;
        e.bd.0.execute(
            "UPDATE escritorios SET estado='error',aviso=? WHERE id=? AND estado=?",
            [&agotado(estado), id, estado],
        )?;
        Ok(())
    }
    /// Qué se dice cuando no sale. Restaurar y borrar se vuelven a intentar.
    fn faena_fallida(
        &self,
        id: &str,
        uuid: &str,
        estado: &str,
        que: &Que,
        fallo: &str,
        fin: &mut Option<Fin>,
    ) -> Result<(), Error> {
        let publico = [
            "El escritorio no se ha parado",
            "Se interrumpió la copia",
            espacio::NO_QUEDA,
            plantillas::INTERRUMPIDO,
            plantillas::NO_PARA,
            plantillas::ELIMINADA,
            central::SIN_WINDOWS,
            "El almacén «",
            SIN_MOTOR,
        ];
        // Lo que se estaba creando sigue pendiente: se repite solo, como restaurar y eliminar, y su trabajo no se cierra.
        if estado == "creando" && motor::sin_motor(fallo) {
            let e = self.estado()?;
            e.bd.0.execute(
                "UPDATE escritorios SET aviso=? WHERE id=? AND estado='creando'",
                [SIN_MOTOR_CREANDO, id],
            )?;
            if let Some(f) = fin.take() {
                f.cola.acabar_larga(&f.id);
            }
            return Ok(());
        }
        let fallo = if motor::sin_motor(fallo) {
            SIN_MOTOR
        } else {
            sin_sitio(fallo)
        };
        let publico = publico.iter().any(|x| fallo.starts_with(x));
        let (nuevo, aviso) = match estado {
            "creando" => ("error", if publico { fallo } else { FALLO }),
            "restaurando" => (estado, "No se ha podido restaurar. Se volverá a intentar."),
            "borrando" => (estado, "No se ha podido eliminar. Se volverá a intentar."),
            "guardando" => ("error", if publico { fallo } else { FALLO }),
            _ if publico => ("apagado", fallo),
            _ => (
                "apagado",
                "No se ha podido copiar el disco. No se ha perdido nada.",
            ),
        };
        // Si sigue en marcha, la vigilancia lo pone como está.
        let mut e = self.estado()?;
        let Estado { bd, motor, .. } = &mut *e;
        let ahora = segundos()?;
        let hecho = bd.a_la_vez(|bd| {
            let suyo = bd.execute(
                "UPDATE escritorios SET estado=?,aviso=? WHERE id=? AND estado=?",
                [nuevo, aviso, id, estado],
            )?;
            if suyo > 0 && matches!(estado, "guardando" | "copiando") {
                bd.execute("UPDATE escritorios SET encendido=NULL WHERE id=?", [id])?;
                bd.execute(
                    "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
                    params![ahora, id],
                )?;
                if !motor.en_marcha()?.contains(uuid) {
                    enchufes::soltar(bd, id)?;
                }
            }
            if let Que::Plantilla(g) = que {
                g.deshacer(bd, motor)?;
            }
            Ok(())
        });
        if let Some(f) = fin.take() {
            f.cerrar(&bd.0, false);
        }
        hecho
    }
    fn empezar_faenas(
        self: &Arc<Self>,
        fallidas: &Arc<Mutex<BTreeMap<String, Instant>>>,
        caidas: &Arc<Mutex<BTreeMap<String, u32>>>,
        turno: &Arc<Mutex<usize>>,
    ) -> Result<(), Error> {
        let mut e = self.estado()?;
        let Estado { bd, motor, .. } = &mut *e;
        let Some(r) = motor.real_mut() else {
            return Ok(());
        };
        let filas = bd
            .0
            .prepare("SELECT id,uuid,estado,coalesce(so,'') FROM escritorios WHERE estado IN('creando','restaurando','borrando','copiando','guardando') AND id NOT IN (SELECT escritorio FROM nodo_escritorios) ORDER BY rowid")?
            .query_map([], |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?)))?
            .collect::<rusqlite::Result<Vec<(String, String, String, String)>>>()?;
        r.encargos.retain(|id, _| filas.iter().any(|f| f.0 == *id));
        trabajos::largas(&bd.0, r, 0)?;
        let ids: Vec<_> = filas.iter().map(|f| f.0.as_str()).collect();
        let (orden, sobran) = r.cola.orden_largas(&ids);
        if r.cola.apunta() {
            trabajos::olvidar_largas(&bd.0, &sobran)?;
        }
        // Por turnos entre quienes piden, no por el número de fila.
        let filas: Vec<_> = orden
            .iter()
            .filter_map(|id| filas.iter().find(|f| f.0 == *id).cloned())
            .collect();
        let cerrar = |m: &Mutex<usize>, n: isize| -> bool {
            let mut t = m.lock().unwrap_or_else(PoisonError::into_inner);
            let cabe = n < 0 || *t < FAENAS;
            if cabe {
                *t = t.saturating_add_signed(n);
            }
            cabe
        };
        for (id, uuid, estado, so) in filas {
            #[cfg(not(test))]
            let descanso = DESCANSO;
            #[cfg(test)]
            let descanso = *self.descanso.get().unwrap_or(&DESCANSO);
            let espera = |i: &Instant| i.elapsed() < descanso;
            let mut l = fallidas.lock().unwrap_or_else(PoisonError::into_inner);
            if r.ocupado(&uuid) || l.get(&id).is_some_and(espera) {
                continue;
            }
            l.remove(&id);
            drop(l);
            if !cerrar(turno, 1) {
                break;
            }
            // Que las plantillas no ocupen todos los turnos.
            if !r.cola.empezar_larga(&id, FAENAS - 1) {
                cerrar(turno, -1);
                continue;
            }
            let cola = r.cola.clone();
            let mut fin = Some(Fin {
                id: id.clone(),
                cola: cola.clone(),
                reserva: Reserva::nueva(r, &uuid),
            });
            let encargo = r.encargos.get(&id).cloned().unwrap_or_default();
            let (p, fallidas, turno) = (self.clone(), fallidas.clone(), turno.clone());
            let caidas = caidas.clone();
            thread::spawn(move || {
                let repite = matches!(estado.as_str(), "creando" | "restaurando" | "borrando");
                // Un libvirt que ya no contestaba no gasta intentos.
                let en_pie = repite
                    && p.real()
                        .is_ok_and(|r| r.kvm.en_marcha().is_ok() && r.kvm.principal().is_ok());
                let hecho = p.faena(&id, &estado, &so, &encargo, &mut fin);
                let tumba = hecho
                    .as_ref()
                    .err()
                    .is_some_and(|f| repite && motor::sin_motor(&f.to_string()));
                let harto = {
                    let mut l = caidas.lock().unwrap_or_else(PoisonError::into_inner);
                    if !tumba {
                        l.remove(&id);
                        false
                    } else if en_pie {
                        let n = l.entry(id.clone()).or_default();
                        *n += 1;
                        let harto = *n >= INTENTOS;
                        if harto {
                            l.remove(&id);
                        }
                        harto
                    } else {
                        false
                    }
                };
                let bien = hecho.is_ok();
                if let Err(f) = &hecho {
                    eprintln!("Escritorio {id} ({estado}): {f}");
                    // Antes de soltarlo: que no se vuelva a intentar en el acto.
                    let mut l = fallidas.lock().unwrap_or_else(PoisonError::into_inner);
                    l.insert(id.clone(), Instant::now());
                    drop(l);
                    let dicho = if harto {
                        p.dejar_de_intentar(&id, &estado)
                    } else {
                        let f = f.to_string();
                        p.faena_fallida(&id, &uuid, &estado, &encargo.que, &f, &mut fin)
                    };
                    if let Err(e) = dicho {
                        eprintln!("No se ha podido avisar de un fallo: {e}");
                    }
                }
                // Si no se ha podido publicar nada, se suelta igual.
                if let Some(f) = fin.take() {
                    match p.estado() {
                        Ok(e) => f.cerrar(&e.bd.0, bien),
                        Err(_) => f.cola.acabar_larga(&f.id),
                    }
                }
                #[cfg(test)]
                cola.parar_aqui();
                // Como Python: la versión de antes, o la copia a medias, se recoge ya y no al reiniciar.
                if matches!(encargo.que, Que::Plantilla(_))
                    && p.estado()
                        .and_then(|mut e| equipo::apagado::limpiar(&mut e))
                        .is_err()
                {
                    eprintln!("Quedan discos sin recoger. Se volverá a intentar.");
                }
                cerrar(&turno, -1);
                p.revisar.notify_one(); // quizá era lo último de una cuenta o de un despliegue
            });
        }
        Ok(())
    }

    /// Contrasta la base con libvirt, una vez por segundo.
    fn conciliar(&self, memoria: &mut BTreeMap<String, Visto>, todo: bool) -> Result<(), Error> {
        // La foto de la base va primero: lo que empiece después no se juzga con datos viejos.
        let (r, filas) = {
            let e = self.estado()?;
            let r = e.motor.real().ok_or("El motor es simulado.")?.clone();
            let filas =
                e.bd.0
                    .prepare("SELECT id,uuid,estado,generacion,coalesce(aviso,''),coalesce(so,''),coalesce(windows,''),temporal,volumen FROM escritorios
                        WHERE estado NOT IN('creando','restaurando','borrando','guardando','copiando','desechando') AND id NOT IN (SELECT escritorio FROM nodo_escritorios)")?
                    .query_map([], |f| {
                        Ok(Fila {
                            id: f.get(0)?,
                            uuid: f.get(1)?,
                            estado: f.get(2)?,
                            generacion: f.get(3)?,
                            aviso: f.get(4)?,
                            so: f.get(5)?,
                            windows: f.get(6)?,
                            temporal: f.get(7)?,
                            volumen: f.get(8)?,
                        })
                    })?
                    .collect::<rusqlite::Result<Vec<_>>>()?;
            let filas: Vec<_> = filas.into_iter().filter(|f| !r.ocupado(&f.uuid)).collect();
            (r, filas)
        };
        let mut k = r.kvm.clone();
        let (vivos, congeladas) = (k.en_marcha()?, k.congeladas()?);
        // Al pararse o arrancar algo cambian los discos en uso: sin mirarlos, un temporal recién apagado no se deja borrar.
        let discos = if todo || vivos != r.vista.vivos {
            Some((k.inventario()?, k.espacio()?, k.principal()?))
        } else {
            None
        };
        memoria.retain(|id, _| filas.iter().any(|f| f.id == *id));
        // Preguntar a cada agente puede tardar segundos: todos a la vez.
        let listos: BTreeSet<String> = thread::scope(|s| {
            let pregunta = |f: &Fila| {
                f.estado == "arrancando" && vivos.contains(&f.uuid) && !congeladas.contains(&f.uuid)
            };
            let hilos: Vec<_> = filas
                .iter()
                .filter(|f| pregunta(f))
                .map(|f| {
                    let avisa = matches!(f.windows.as_str(), "probando" | "preparado");
                    let lleva = memoria.get(&f.id).filter(|v| v.estado == f.estado);
                    let harto = lleva.is_some_and(|v| v.desde.elapsed().as_secs() > 900);
                    let k = k.clone();
                    s.spawn(move || {
                        let si = !f.so.is_empty() && !avisa || harto && avisa;
                        (si || k.listo(&f.uuid, avisa)).then(|| f.id.clone())
                    })
                })
                .collect();
            hilos
                .into_iter()
                .filter_map(|h| h.join().ok().flatten())
                .collect()
        });
        // Lo que un corte dejó guardándose o recuperándose. Con una orden pendiente no está en `filas`.
        let mut cortadas = vec![];
        for f in &filas {
            let guardado = || -> Result<Option<String>, Error> {
                let e = self.estado()?;
                Ok(suspender::guardado(&e.bd.0, &f.id)?.map(|g| g.0))
            };
            let vivo = vivos.contains(&f.uuid);
            if f.estado == "suspendiendo" && !(vivo && k.trabajando(&f.uuid)?) {
                let entera = match guardado()? {
                    Some(a) if !vivo && k.memoria_entera(&a)? => Some(k.memoria(&a)),
                    _ => None,
                };
                if vivo && congeladas.contains(&f.uuid) {
                    let _ = k.seguir(&f.uuid);
                }
                cortadas.push((f, vivo, entera));
            } else if f.estado == "arrancando" && !vivo && guardado()?.is_some() {
                cortadas.push((f, vivo, None));
            }
        }
        let mut pasos = vec![];
        for f in &filas {
            if cortadas.iter().any(|c| c.0.id == f.id) {
                continue;
            }
            let ahora = Instant::now();
            let v = memoria.entry(f.id.clone()).or_insert_with(|| Visto {
                estado: f.estado.clone(),
                desde: ahora,
                pedidos: 1,
                seguido: None,
            });
            if v.estado != f.estado {
                (v.estado, v.desde, v.pedidos) = (f.estado.clone(), ahora, 1);
            }
            let vivo = vivos.contains(&f.uuid);
            if vivo
                && congeladas.contains(&f.uuid)
                && matches!(f.estado.as_str(), "arrancando" | "listo" | "apagando")
            {
                v.desde = ahora; // en pausa no puede ni arrancar ni apagarse: el plazo empieza cuando siga
                if f.aviso != CONGELADO {
                    pasos.push((f, Paso::Avisar(CONGELADO)));
                }
                let hace = v.seguido.is_none_or(|s| s.elapsed().as_secs() > 30);
                if hace
                    && k.espacio_de(&f.volumen)
                        .is_ok_and(|(_, libre)| libre > 2 * motor::GIB)
                {
                    v.seguido = Some(ahora);
                    let _ = k.seguir(&f.uuid);
                }
                continue;
            }
            let lleva = v.desde.elapsed();
            let aviso = if f.aviso == CONGELADO { "" } else { &f.aviso };
            let paso = match (f.estado.as_str(), vivo) {
                ("listo" | "arrancando" | "apagando", false) if f.temporal => Some(Paso::Temporal),
                ("arrancando", false) => Some(Paso::Marcar(
                    "error",
                    "El escritorio se apagó mientras arrancaba.".into(),
                )),
                ("arrancando", true) if listos.contains(&f.id) => {
                    let aviso = if aviso == TARDA { "" } else { aviso };
                    Some(Paso::Marcar("listo", aviso.into()))
                }
                ("arrancando", true)
                    if aviso.is_empty()
                        && lleva.as_secs() > if f.windows.is_empty() { 180 } else { 480 } =>
                {
                    Some(Paso::Avisar(TARDA))
                }
                ("listo" | "apagando", false) => {
                    Some(Paso::Marcar("apagado", porque(&f.estado, aviso)))
                }
                ("apagando", true) => {
                    let tope = if f.so.starts_with("win") { 240 } else { 45 };
                    if lleva.as_secs() > tope {
                        Some(Paso::Forzar)
                    } else {
                        if lleva.as_secs() > 10 * u64::from(v.pedidos) {
                            v.pedidos += 1;
                            let _ = k.apagar(&f.uuid);
                        }
                        None
                    }
                }
                ("papelera", true) => Some(Paso::Forzar),
                // Algo ha fallado sin llegar a pararla: que no se pierda el porqué.
                ("apagado" | "error" | "suspendido", true) => {
                    Some(Paso::Marcar("arrancando", aviso.into()))
                }
                _ => None,
            };
            match paso {
                Some(p) => pasos.push((f, p)),
                None if f.aviso == CONGELADO => pasos.push((f, Paso::Avisar(""))),
                None => {}
            }
        }
        let mut e = self.estado()?;
        let ahora = segundos()?;
        let Estado {
            bd, motor, cuidado, ..
        } = &mut *e;
        let real = motor.real_mut().ok_or("El motor es simulado.")?;
        let mut parados = vec![];
        // Si algo ha terminado mientras se miraba, esta foto ya es vieja.
        let vivos_ahora = vivos.clone();
        if real.cambios == r.cambios {
            let v = Arc::make_mut(&mut real.vista);
            v.vivos = vivos;
            if let Some((discos, espacio, principal)) = discos {
                (v.discos, v.espacio, v.principal) = (discos, espacio, principal);
            }
        }
        let mut copia = real.clone();
        bd.a_la_vez(|bd| {
            let mut temporal = false;
            for (f, paso) in pasos {
                let sigue = "SELECT 1 FROM escritorios WHERE id=? AND estado=? AND generacion=?";
                // Solo si nadie ha actuado mientras se comprobaba.
                if copia.ocupado(&f.uuid)
                    || !bd
                        .prepare(sigue)?
                        .exists(params![f.id, f.estado, f.generacion])?
                {
                    continue;
                }
                match paso {
                    Paso::Marcar(nuevo @ ("apagado" | "error"), aviso) => {
                        // Sin pasar por «apagando» no lo ha pedido nadie desde el portal.
                        if f.estado == "listo" && nuevo == "apagado" {
                            let como = match k.apagado_limpio(&f.uuid) {
                                _ if k.apagado_dentro(&f.uuid) => "dentro",
                                Some(false) => "caida",
                                _ => "",
                            };
                            paradas::pedir(bd, &f.id, como, None, "")?;
                        }
                        parado(bd, &f.id, nuevo, &aviso, ahora)?;
                        parados.push((f, nuevo, aviso));
                    }
                    Paso::Marcar(nuevo, aviso) => {
                        bd.execute(
                            "UPDATE escritorios SET estado=?,aviso=?,encendido=coalesce(encendido,?) WHERE id=?",
                            params![nuevo, aviso, ahora, f.id],
                        )?;
                        encendido::abrir_uso(bd, &f.id, ahora)?;
                    }
                    Paso::Avisar(aviso) => {
                        bd.execute("UPDATE escritorios SET aviso=? WHERE id=?", [aviso, &f.id])?;
                    }
                    Paso::Forzar => copia.forzar(&f.uuid)?,
                    Paso::Temporal => {
                        temporal = true;
                        bd.execute(
                            "UPDATE escritorios SET estado='apagando' WHERE id=? AND estado='arrancando'",
                            [&f.id],
                        )?;
                    }
                }
            }
            for (f, vivo, entera) in cortadas {
                let sigue = "SELECT 1 FROM escritorios WHERE id=? AND estado=? AND generacion=?";
                if copia.ocupado(&f.uuid) || !bd.prepare(sigue)?.exists(params![f.id, f.estado, f.generacion])? {
                    continue;
                }
                if f.estado == "arrancando" {
                    no_recuperado(bd, &f.id, "Se cortó al recuperar lo que quedó abierto. Vuelve a intentarlo.", ahora)?;
                } else if let Some(bytes) = entera {
                    let sello = suspender::sello(bd, &copia, &f.id)?;
                    suspender::confirmar(bd, &f.id, &sello, bytes?, ahora)?;
                } else {
                    suspender::soltar(bd, &f.id)?;
                    if vivo {
                        bd.execute("UPDATE escritorios SET estado='arrancando',aviso='No se terminó de suspender. Sigue en marcha.' WHERE id=?", [&f.id])?;
                    } else {
                        parado(bd, &f.id, "apagado", "Se apagó sin terminar de guardar lo que había abierto.", ahora)?;
                    }
                }
            }
            suspender::repasar(bd, &vivos_ahora, &|u| !copia.ocupado(u))?;
            if temporal && temporales::revisar(bd, &copia, ahora, temporales::Paso::Aviso)? {
                self.revisar.notify_one();
            }
            Ok(())
        })?;
        *real = copia;
        for (f, nuevo, aviso) in parados {
            let visto = (&*f.id, &*f.estado, nuevo, &*aviso);
            cuidado.fondo.visto_parar(&bd.0, visto, ahora)?;
        }
        Ok(())
    }

    /// Solo con el motor real: quien cumple las órdenes, quien termina las faenas y quien vigila.
    pub(crate) fn vigilar_motor(self: &Arc<Self>) -> Result<(), Error> {
        let _ = self.yo.set(Arc::downgrade(self));
        let Ok(r) = self.real() else { return Ok(()) };
        self.renovar_cd();
        let bucle = |f: Box<dyn Fn(Arc<Self>) + Send>| {
            let portal: Weak<Self> = Arc::downgrade(self);
            thread::spawn(move || {
                while let Some(p) = portal.upgrade() {
                    f(p);
                }
            });
        };
        trabajos::abrir(self)?;
        for carril in Carril::TODOS {
            for _ in 0..carril.obreros() {
                let r = r.clone();
                bucle(Box::new(move |p| {
                    let Some(o) = r.cola.sacar(carril) else {
                        return;
                    };
                    // Un reinicio espera a que el sistema haga caso: que no ocupe un obrero mientras.
                    if matches!(o.obra, Obra::Reiniciar { .. }) {
                        let r = r.clone();
                        thread::spawn(move || p.ejecutar(&r, o));
                    } else {
                        p.ejecutar(&r, o);
                    }
                }));
            }
        }
        let (fallidas, caidas, turno) = Default::default();
        bucle(Box::new(move |p| {
            if let Err(e) = p.empezar_faenas(&fallidas, &caidas, &turno) {
                eprintln!("No se ha podido seguir con lo pendiente: {e}");
            }
            drop(p);
            thread::sleep(Duration::from_millis(300));
        }));
        bucle(Box::new(move |p| {
            if let Some(m) = p.puente.real()
                && let Err(e) = m.repasar_pasos()
            {
                eprintln!("No se ha podido cerrar un paso hasta un escritorio: {e}");
            }
            drop(p);
            thread::sleep(Duration::from_secs(5));
        }));
        let memoria = Mutex::new((BTreeMap::new(), 0u32));
        bucle(Box::new(move |p| {
            let mut m = memoria.lock().unwrap_or_else(PoisonError::into_inner);
            m.1 = m.1.wrapping_add(1);
            let todo = m.1 % 10 == 1;
            if let Err(e) = p.conciliar(&mut m.0, todo) {
                eprintln!("No se ha podido mirar qué está en marcha: {e}");
            }
            drop(p);
            thread::sleep(Duration::from_secs(1));
        }));
        Ok(())
    }
}

#[cfg(test)]
mod guardar;

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn el_porque_de_una_parada_pedida_no_se_pierde() {
        assert_eq!(
            porque("apagando", "La gráfica está reservada."),
            "La gráfica está reservada."
        );
        assert_eq!(porque("listo", "Tarda en arrancar."), "");
    }
}

#[cfg(test)]
mod pruebas_sin_sitio {
    use super::*;

    #[test]
    fn crear_sin_sitio_dice_que_no_queda_sitio() {
        let qemu = "error: internal error: Child process (qemu-img create) unexpected exit status 1: qemu-img: a.qcow2: Could not write qcow2 header: No space left on device";
        assert_eq!(sin_sitio(qemu), espacio::NO_QUEDA);
        assert_eq!(sin_sitio("otra cosa"), "otra cosa");
    }
}

#[test]
fn un_disco_cogido_no_es_un_escritorio_roto() {
    let qemu = "internal error: process exited: qemu-system-x86_64: -blockdev {}: Failed to get \"write\" lock";
    assert_eq!(publico(qemu), DISCO_OCUPADO);
    assert_eq!(publico("error: internal error: process exited"), FALLO);
}
