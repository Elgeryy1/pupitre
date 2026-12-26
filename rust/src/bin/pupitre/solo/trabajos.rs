//! La lista de trabajos: qué se le ha pedido al motor, de quién es, cómo va y cómo acabó. Solo con el motor real: con el simulado todo está
//! hecho al momento. Lo que espera y lo que está en marcha lo sabe `colas.rs`; aquí queda escrito para verlo y para contar qué se perdió si
//! el portal se reinicia.
use super::{
    central::{Central, Encargo, Obra, Que, Real},
    escritorios::Ficha,
    motor::Motor,
    *,
};
use personas::conflicto;
use recursos::falta;
use rusqlite::OptionalExtension;
use sesion::consultas::filas;
use std::hash::{DefaultHasher, Hash, Hasher};

/// Cuántas filas se guardan y durante cuánto.
const TOPE: i64 = 1000;
const DIAS: f64 = 7.;
/// Cuántas ve una persona.
const VISTAS: usize = 100;

const TABLA: &str = "CREATE TABLE IF NOT EXISTS trabajos(id INTEGER PRIMARY KEY AUTOINCREMENT, escritorio TEXT NOT NULL,
    nombre TEXT NOT NULL, dueno INTEGER NOT NULL, quien INTEGER NOT NULL, que TEXT NOT NULL, extra TEXT NOT NULL DEFAULT '',
    larga INTEGER NOT NULL, fija INTEGER NOT NULL DEFAULT 0, estado TEXT NOT NULL DEFAULT 'espera', texto TEXT NOT NULL DEFAULT '',
    repetido INTEGER NOT NULL DEFAULT 0, creado REAL NOT NULL, empezado REAL, fin REAL)";

const LARGOS: &str = "('creando','restaurando','borrando','copiando','guardando')";

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    let numero = |s: &str| (1..=12).contains(&s.len()) && s.bytes().all(|b| b.is_ascii_digit());
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["trabajos"]) => Ruta::nueva(Rol::Alumno, ver),
        (&Method::POST, ["trabajos", n, "cancelar"]) if numero(n) => {
            Ruta::nueva(Rol::Alumno, cancelar)
        }
        (&Method::POST, ["trabajos", n, "reintentar"]) if numero(n) => {
            Ruta::nueva(Rol::Alumno, reintentar)
        }
        _ => return None,
    })
}

struct Nuevo<'a> {
    escritorio: &'a str,
    nombre: &'a str,
    dueno: i64,
    quien: i64,
    que: &'a str,
    extra: &'a str,
    larga: bool,
    /// De un examen o del propio portal: ni se cancela ni se reintenta.
    fija: bool,
}

fn insertar(bd: &Connection, n: &Nuevo<'_>, ahora: f64) -> Result<i64, Error> {
    bd.execute(
        "INSERT INTO trabajos(escritorio,nombre,dueno,quien,que,extra,larga,fija,creado) VALUES(?,?,?,?,?,?,?,?,?)",
        params![n.escritorio, n.nombre, n.dueno, n.quien, n.que, n.extra, n.larga, n.fija, ahora],
    )?;
    let id = bd.last_insert_rowid();
    bd.execute(
        "DELETE FROM trabajos WHERE estado<>'espera' AND (id<=?1 OR creado<?2)",
        params![id - TOPE, ahora - DIAS * 86400.],
    )?;
    Ok(id)
}

fn cerrar(
    bd: &Connection,
    id: i64,
    estado: &str,
    texto: &str,
    empezado: Option<f64>,
) -> Result<(), Error> {
    bd.execute(
        "UPDATE trabajos SET estado=?,texto=?,empezado=?,fin=? WHERE id=? AND estado='espera'",
        params![estado, texto, empezado, segundos()?, id],
    )?;
    Ok(())
}

/// Una orden que va a la cola. Devuelve su fila, o cero si no es de las que se enseñan.
fn orden(bd: &Connection, o: &Obra, quien: i64) -> Result<i64, Error> {
    let (uuid, que) = match o {
        Obra::Encender { uuid, .. } => (uuid, "encender"),
        Obra::Apagar(u) => (u, "apagar"),
        Obra::Forzar(u) => (u, "forzar"),
        Obra::Reiniciar { uuid, forzar } => (uuid, if *forzar { "reset" } else { "reiniciar" }),
        _ => return Ok(0),
    };
    // Al eliminar un escritorio también se corta: eso ya se ve como eliminación.
    let Some((id, nombre, dueno)) = bd
        .query_row(
            "SELECT id,nombre,dueno FROM escritorios WHERE uuid=? AND estado NOT IN('papelera','desechando','borrando')",
            [uuid],
            |f| Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?, f.get(2)?)),
        )
        .optional()?
    else {
        return Ok(0);
    };
    let n = Nuevo {
        escritorio: &id,
        nombre: &nombre,
        dueno,
        quien,
        que,
        extra: "",
        larga: false,
        fija: false,
    };
    insertar(bd, &n, segundos()?)
}

/// Confirma el lote antes de usar sus identificadores; no altera una transacción ajena.
fn de_una<T>(bd: &Connection, f: impl FnOnce(bool) -> T) -> (T, bool) {
    let propia = bd.is_autocommit()
        && match bd.execute_batch("BEGIN") {
            Ok(()) => true,
            Err(e) => {
                eprintln!("No se ha podido abrir la transacción: {e}");
                false
            }
        };
    let resultado = f(propia);
    let confirmado = !propia
        || match bd.execute_batch("COMMIT") {
            Ok(()) => true,
            Err(e) => {
                eprintln!("No se han podido confirmar los trabajos: {e}");
                let _ = bd.execute_batch("ROLLBACK");
                false
            }
        };
    (resultado, confirmado)
}

/// Una fila fallida no impide registrar las demás.
fn apuntar<T>(
    bd: &Connection,
    propia: bool,
    f: impl FnOnce() -> Result<T, Error>,
) -> Result<T, Error> {
    if !propia {
        return f();
    }
    bd.execute_batch("SAVEPOINT trabajo")?;
    let resultado = f();
    if resultado.is_ok() {
        bd.execute_batch("RELEASE trabajo")?;
    } else {
        bd.execute_batch("ROLLBACK TO trabajo; RELEASE trabajo")?;
    }
    resultado
}

/// Al soltar el estado: lo que sale hacia libvirt entra en la cola y en la lista.
pub(super) fn encolar(bd: &Connection, r: &Real, l: Vec<Obra>, quien: i64) {
    let apunta = r.cola.apunta();
    let (mut l, confirmado) = de_una(bd, |propia| {
        l.into_iter()
            .map(|o| {
                let fila = if apunta {
                    apuntar(bd, propia, || orden(bd, &o, quien))
                } else {
                    Ok(0)
                };
                let fila = fila.unwrap_or_else(|e| {
                    eprintln!("No se ha podido apuntar un trabajo: {e}");
                    0
                });
                (o, fila)
            })
            .collect::<Vec<_>>()
    });
    if !confirmado {
        for (_, fila) in &mut l {
            *fila = 0;
        }
    }
    for (o, fila) in r.cola.poner(l, quien) {
        if o.ocupa() {
            r.soltar(o.de());
        }
        let por = "Lo ha sustituido una orden posterior.";
        if fila > 0
            && let Err(e) = cerrar(bd, fila, "cancelado", por, None)
        {
            eprintln!("No se ha podido apuntar un trabajo: {e}");
        }
    }
}

/// Cómo ha acabado una orden.
pub(super) fn acabar(
    bd: &Connection,
    fila: i64,
    fallo: Option<&str>,
    empezado: Option<f64>,
) -> Result<(), Error> {
    let estado = if fallo.is_some() { "fallo" } else { "hecho" };
    cerrar(bd, fila, estado, fallo.unwrap_or_default(), empezado)
}

fn que_largo(estado: &str, e: Option<&Encargo>) -> (&'static str, String, bool) {
    match (estado, e.map(|e| &e.que)) {
        ("creando", _) => ("preparar", String::new(), false),
        ("restaurando", _) => ("restaurar", String::new(), false),
        ("borrando", _) => ("eliminar", String::new(), false),
        ("copiando", Some(Que::Guardar(p))) => ("punto", p.nombre.clone(), p.tipo != "mano"),
        ("copiando", Some(Que::Volver(p))) => ("volver", p.clone(), false),
        ("guardando", _) => ("plantilla", String::new(), false),
        _ => ("copiar", String::new(), true),
    }
}

/// Apunta lo largo que aún no estaba en la fila. `quien` es quien acaba de pedirlo; cero, que no se sabe.
pub(super) fn largas(bd: &Connection, r: &Real, quien: i64) -> Result<(), Error> {
    let sql = format!(
        "SELECT id,nombre,dueno,estado,coalesce(despliegue,'') despliegue FROM escritorios WHERE estado IN{LARGOS} ORDER BY rowid"
    );
    let filas = filas(bd, &sql, [])?;
    de_una(bd, |propia| {
        for f in filas {
            let t = |c: &str| f[c].as_str().unwrap_or_default().to_owned();
            let (id, estado, despliegue) = (t("id"), t("estado"), t("despliegue"));
            let dueno = f["dueno"].as_i64().unwrap_or_default();
            // Sin saber quién, un despliegue entero cuenta como uno.
            let turno = if quien != 0 {
                quien
            } else if despliegue.is_empty() {
                dueno
            } else {
                let mut h = DefaultHasher::new();
                despliegue.hash(&mut h);
                -((h.finish() >> 2) as i64) - 1
            };
            if !r.cola.larga(&id, turno, estado == "guardando") || !r.cola.apunta() {
                continue;
            }
            let (que, extra, fija) = que_largo(&estado, r.encargos.get(&id));
            let resultado = apuntar(bd, propia, || -> Result<(), Error> {
                // Lo que se reintenta solo no llena la lista.
                if matches!(que, "restaurar" | "eliminar")
            && bd.execute(
                "UPDATE trabajos SET estado='espera',texto='',empezado=NULL,fin=NULL WHERE escritorio=? AND que=? AND estado='fallo'",
                [id.as_str(), que],
            )? > 0
        {
            return Ok(());
        }
                let n = Nuevo {
                    escritorio: &id,
                    nombre: &t("nombre"),
                    dueno,
                    quien,
                    que,
                    extra: &extra,
                    larga: true,
                    fija,
                };
                insertar(bd, &n, segundos()?)?;
                Ok(())
            });
            if let Err(e) = resultado {
                eprintln!("No se ha podido apuntar un trabajo: {e}");
            }
        }
    });
    Ok(())
}

/// Lo que esperaba y ya no hace falta.
pub(super) fn olvidar_largas(bd: &Connection, ids: &[String]) -> Result<(), Error> {
    for id in ids {
        bd.execute(
            "UPDATE trabajos SET estado='cancelado',texto='Ya no hacía falta.',fin=? WHERE escritorio=? AND larga AND estado='espera'",
            params![segundos()?, id],
        )?;
    }
    Ok(())
}

/// Cómo ha acabado algo largo. El motivo de un fallo es el que ha quedado en el escritorio.
pub(super) fn acabar_larga(
    bd: &Connection,
    escritorio: &str,
    bien: bool,
    empezado: Option<f64>,
) -> Result<(), Error> {
    let aviso: Option<String> = bd
        .query_row(
            "SELECT coalesce(aviso,'') FROM escritorios WHERE id=?",
            [escritorio],
            |f| f.get(0),
        )
        .optional()?;
    let (estado, texto) = match aviso {
        _ if bien => ("hecho", String::new()),
        Some(a) if !a.is_empty() => ("fallo", a),
        _ => ("fallo", "No se ha podido completar la operación.".into()),
    };
    bd.execute(
        "UPDATE trabajos SET estado=?,texto=?,empezado=?,fin=? WHERE escritorio=? AND larga AND estado='espera'",
        params![estado, texto, empezado, segundos()?, escritorio],
    )?;
    Ok(())
}

/// Al arrancar: la tabla, y qué pasó con lo que estaba a medias cuando se cerró.
pub(super) fn abrir(portal: &PortalSolo) -> Result<(), Error> {
    let mut e = portal.estado()?;
    if e.motor.real().is_some_and(|r| r.cola.apunta()) {
        return Ok(());
    }
    e.bd.poner(TABLA)?;
    let Estado { bd, motor, .. } = &mut *e;
    let ahora = segundos()?;
    bd.a_la_vez(|bd| retomar(bd, motor, ahora))?;
    if let Some(r) = motor.real() {
        r.cola.apuntar_desde_ahora();
    }
    Ok(())
}

fn retomar(bd: &Connection, motor: &Central, ahora: f64) -> Result<(), Error> {
    let vivos = motor.en_marcha()?;
    let sql = "SELECT t.id,t.que,t.larga,e.id escritorio,e.estado,e.uuid,e.servidor,e.temporal
        FROM trabajos t LEFT JOIN escritorios e ON e.id=t.escritorio WHERE t.estado='espera'";
    for f in filas(bd, sql, [])? {
        let t = |c: &str| f[c].as_str().unwrap_or_default();
        let fila = f["id"].as_i64().unwrap_or_default();
        let estado = t("estado");
        let vivo = vivos.contains(t("uuid"));
        let largo = matches!(
            estado,
            "creando" | "restaurando" | "borrando" | "copiando" | "guardando"
        );
        let (como, texto) = match t("que") {
            _ if f["larga"].as_i64() == Some(1) => (
                "perdido",
                if largo {
                    "El portal se reinició a la mitad. Se vuelve a intentar solo."
                } else {
                    "El portal se reinició antes de saber cómo acabó."
                },
            ),
            "encender" if vivo => ("hecho", ""),
            "encender" => {
                let texto = "El portal se ha reiniciado antes de iniciarlo. Vuelve a iniciarlo.";
                // Los servidores y los temporales siguen su propio camino.
                if estado == "arrancando" && f["servidor"] == 0 && f["temporal"] == 0 {
                    faenas::parado(bd, t("escritorio"), "apagado", texto, ahora)?;
                }
                ("perdido", texto)
            }
            "apagar" | "forzar" if !vivo => ("hecho", ""),
            "apagar" | "forzar" => ("perdido", "El portal se reinició. La parada sigue sola."),
            _ => (
                "perdido",
                "El portal se reinició antes de saber si se había reiniciado.",
            ),
        };
        cerrar(bd, fila, como, texto, None)?;
    }
    Ok(())
}

fn nombre_de(que: &str) -> &'static str {
    match que {
        "encender" => "Iniciar",
        "apagar" => "Parar",
        "forzar" => "Forzar la parada",
        "reiniciar" => "Reiniciar",
        "reset" => "Forzar el reinicio",
        "preparar" => "Preparar el escritorio",
        "restaurar" => "Restaurar",
        "eliminar" => "Eliminar",
        "punto" => "Guardar un punto",
        "volver" => "Volver a un punto",
        "plantilla" => "Guardar plantilla",
        _ => "Copiar el disco",
    }
}

/// Lo suyo, lo que ha pedido y, con más permisos, lo que ya alcanza.
fn lo_ve(c: &Contexto<'_>, escritorio: &str, dueno: i64, quien: i64) -> Result<bool, Error> {
    if dueno == c.persona.id || quien == c.persona.id {
        return Ok(true);
    }
    if !c.persona.al_menos(Rol::Docente) {
        return Ok(false);
    }
    Ok(c.persona.alcanza(c.bd, dueno)?
        || escritorios::alcanzado(c.bd, c.persona, escritorio, "ver")?.is_ok())
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let vacia = json!({"trabajos":[]});
    let Some(cola) = c.motor.colas().filter(|x| x.apunta()) else {
        return Ok(Cambio::json(StatusCode::OK, vacia, None));
    };
    // El nombre de la persona se comprueba con su fecha: un número reutilizado no hereda la lista de otra.
    let l = filas(
        c.bd,
        "SELECT t.id,t.escritorio,t.nombre,t.dueno,t.quien,t.que,t.larga,t.fija,t.estado,t.texto,t.repetido,t.creado,t.empezado,t.fin,
         p.nombre dueno_nombre FROM trabajos t JOIN personas p ON p.id=t.dueno AND p.creado<=t.creado ORDER BY t.id DESC",
        [],
    )?;
    let (puestos, curso, largas) = (
        cola.puestos_de_trabajos(),
        cola.en_curso(),
        cola.puestos_largas(),
    );
    let docente = c.persona.al_menos(Rol::Docente);
    let mut res = vec![];
    for f in l {
        if res.len() == VISTAS {
            break;
        }
        let t = |x: &str| f[x].as_str().unwrap_or_default().to_owned();
        let n = |x: &str| f[x].as_i64().unwrap_or_default();
        let (escritorio, que) = (t("escritorio"), t("que"));
        if !lo_ve(c, &escritorio, n("dueno"), n("quien"))? {
            continue;
        }
        let (fila, larga, fija) = (n("id"), n("larga") == 1, n("fija") == 1);
        let mut estado = t("estado");
        let (mut desde, mut puesto) = (f["empezado"].as_f64(), None);
        if estado == "espera" {
            let va = if larga {
                cola.larga_en_curso(&escritorio)
            } else {
                curso.get(&fila).copied()
            };
            if let Some(va) = va {
                (estado, desde) = ("marcha".into(), Some(va));
            } else {
                puesto = if larga {
                    largas.get(&escritorio)
                } else {
                    puestos.get(&fila)
                };
            }
        }
        let suyo = n("quien") == c.persona.id || docente;
        let cancelar = estado == "espera" && !fija && suyo && que != "eliminar";
        let reintentar = matches!(estado.as_str(), "fallo" | "perdido")
            && !fija
            && n("repetido") == 0
            && matches!(
                que.as_str(),
                "encender" | "apagar" | "forzar" | "reiniciar" | "reset" | "punto" | "volver"
            );
        let porque = match estado.as_str() {
            "marcha" if larga => {
                "Ya está en marcha y cortarlo lo dejaría a medias. Espera a que termine."
            }
            "marcha" => "Ya se está haciendo.",
            "espera" if que == "eliminar" => "Un borrado que ya has confirmado no se cancela.",
            _ => "",
        };
        res.push(json!({"id":fila,"que":nombre_de(&que),"nombre":f["nombre"],"dueno_nombre":f["dueno_nombre"],
            "mio":n("dueno") == c.persona.id,"estado":estado,"texto":f["texto"],"puesto":puesto,"creado":f["creado"],
            "empezado":desde,"fin":f["fin"],"cancelar":cancelar,"reintentar":reintentar,"porque":porque}));
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"trabajos":res,"ahora":c.ahora}),
        None,
    ))
}

struct Fila {
    escritorio: String,
    dueno: i64,
    quien: i64,
    que: String,
    extra: String,
    larga: bool,
    fija: bool,
    estado: String,
    repetido: bool,
}

/// La fila, si esa persona la ve.
fn la_fila(c: &Contexto<'_>) -> Result<Option<(i64, Fila)>, Error> {
    let id: i64 = c.camino[1].parse()?;
    if !c.motor.colas().is_some_and(|x| x.apunta()) {
        return Ok(None);
    }
    let f = c
        .bd
        .query_row(
            "SELECT t.escritorio,t.dueno,t.quien,t.que,t.extra,t.larga,t.fija,t.estado,t.repetido FROM trabajos t
             JOIN personas p ON p.id=t.dueno AND p.creado<=t.creado WHERE t.id=?",
            [id],
            |f| {
                Ok(Fila {
                    escritorio: f.get(0)?,
                    dueno: f.get(1)?,
                    quien: f.get(2)?,
                    que: f.get(3)?,
                    extra: f.get(4)?,
                    larga: f.get(5)?,
                    fija: f.get(6)?,
                    estado: f.get(7)?,
                    repetido: f.get(8)?,
                })
            },
        )
        .optional()?;
    let Some(f) = f else { return Ok(None) };
    Ok(lo_ve(c, &f.escritorio, f.dueno, f.quien)?.then_some((id, f)))
}

const NO_ESTA: &str = "Ese trabajo no existe.";
const YA: &str =
    "Ya está en marcha y no se puede cortar sin dejarlo a medias. Espera a que termine.";
const PASADO: &str = "Ese trabajo ya había terminado.";

fn prohibido(m: &str) -> Cambio {
    Cambio::fallo(StatusCode::FORBIDDEN, m)
}

/// Cancelar lo que espera. Se vuelve a comprobar que esa persona pueda deshacerlo.
fn cancelar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some((id, f)) = la_fila(c)? else {
        return recursos::resolver(falta(NO_ESTA));
    };
    if f.estado != "espera" {
        return Ok(conflicto(PASADO));
    }
    if f.fija {
        return Ok(conflicto("Lo ha puesto el portal y no se puede cancelar."));
    }
    if f.quien != c.persona.id && !c.persona.al_menos(Rol::Docente) {
        return Ok(prohibido(
            "No lo has pedido tú. Pide a tu docente que lo cancele.",
        ));
    }
    if f.que == "eliminar" {
        return Ok(conflicto("Un borrado que ya has confirmado no se cancela."));
    }
    let accion = match f.que.as_str() {
        "encender" => "apagar",
        "apagar" | "forzar" => "encender",
        "preparar" => "borrar",
        "punto" => "cambiar",
        "volver" | "restaurar" => "restaurar",
        "plantilla" => "cambiar",
        _ => "reiniciar",
    };
    let Ficha {
        nombre,
        usuario,
        creador,
        ..
    } = match escritorios::suyo(c, &f.escritorio, accion)? {
        Ok(x) => x,
        Err(no) => return Ok(no),
    };
    if f.que == "preparar" && c.persona.rol == Rol::Alumno && creador != Some(c.persona.id) {
        return Ok(prohibido(
            "Este escritorio te lo ha dado tu docente: solo se puede quitar desde su cuenta.",
        ));
    }
    if f.que == "plantilla" && !c.persona.al_menos(Rol::Docente) {
        return Ok(prohibido("Solo puede cancelarlo tu docente."));
    }
    let (uuid, estado): (String, String) = c.bd.query_row(
        "SELECT uuid,estado FROM escritorios WHERE id=?",
        [&f.escritorio],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let vivo = c.motor.en_marcha()?.contains(&uuid);
    // Lo primero, quitarlo de la fila: si un obrero ya lo ha cogido, no se toca nada.
    let quitado = if f.larga {
        let encargo = c.motor.encargado(&f.escritorio);
        if !c
            .motor
            .colas()
            .is_some_and(|x| x.retirar_larga(&f.escritorio))
        {
            return Ok(conflicto(YA));
        }
        if f.que == "preparar" {
            // Aún no se ha hecho nada de él: se quita como cualquier eliminación.
            c.bd.execute(
                "UPDATE escritorios SET estado='borrando',aviso='' WHERE id=?",
                [&f.escritorio],
            )?;
        } else {
            if let Some(Encargo {
                que: Que::Plantilla(g),
                ..
            }) = encargo
            {
                g.deshacer(c.bd, c.motor)?;
            }
            dejar(c, &f.escritorio, vivo)?;
        }
        true
    } else if c.motor.retirar(id) {
        match f.que.as_str() {
            "encender" if estado == "arrancando" => dejar(c, &f.escritorio, false)?,
            "apagar" | "forzar" if estado == "apagando" => dejar(c, &f.escritorio, vivo)?,
            _ => {}
        }
        true
    } else {
        false
    };
    if !quitado {
        return Ok(conflicto(YA));
    }
    cerrar(c.bd, id, "cancelado", "", None)?;
    Ok(Cambio::bien(&format!(
        "Cancela «{}» de «{nombre}» de {usuario}",
        nombre_de(&f.que)
    )))
}

/// Como estaba antes de pedirlo: en marcha, y ya dirá el motor cuándo está listo, o parado.
fn dejar(c: &mut Contexto<'_>, id: &str, vivo: bool) -> Result<(), Error> {
    if vivo {
        c.bd.execute(
            "UPDATE escritorios SET estado='arrancando',aviso='',encendido=coalesce(encendido,?) WHERE id=?",
            params![c.ahora, id],
        )?;
    } else {
        faenas::parado(c.bd, id, "apagado", "", c.ahora)?;
        c.bd.execute("UPDATE escritorios SET encendido=NULL WHERE id=?", [id])?;
    }
    Ok(())
}

/// Volver a pedirlo, como si se pulsara el mismo botón: con los permisos y la cuota de ahora.
fn reintentar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let Some((id, f)) = la_fila(c)? else {
        return recursos::resolver(falta(NO_ESTA));
    };
    if f.fija || f.repetido || !matches!(f.estado.as_str(), "fallo" | "perdido") {
        return Ok(conflicto("Ese trabajo no se puede reintentar."));
    }
    let e = f.escritorio.as_str();
    let (camino, datos): (Vec<&str>, Value) = match f.que.as_str() {
        x @ ("encender" | "apagar" | "forzar" | "reiniciar" | "reset") => {
            (vec!["escritorios", e, x], json!({}))
        }
        "punto" => (
            vec!["discos", e, "puntos"],
            json!({"nombre":f.extra,"parar":true}),
        ),
        "volver" => (vec!["discos", e, "puntos", &f.extra, "volver"], json!({})),
        _ => return Ok(conflicto("Vuelve a pedirlo desde el escritorio.")),
    };
    let hecho = escritorios::gestionar(&mut despliegues::con(c, &datos, &camino))?;
    if hecho.respuesta.status().is_success() {
        c.bd.execute("UPDATE trabajos SET repetido=1 WHERE id=?", [id])?;
    }
    Ok(hecho)
}

#[cfg(test)]
mod pruebas_lotes {
    use super::*;
    use std::sync::{
        Arc,
        atomic::{AtomicUsize, Ordering},
    };

    #[test]
    fn trabajos_lote() {
        let mut bd = Connection::open_in_memory().unwrap();
        bd.execute_batch(TABLA).unwrap();
        let cuenta = Arc::new(AtomicUsize::new(0));
        let c = cuenta.clone();
        bd.commit_hook(Some(move || {
            c.fetch_add(1, Ordering::SeqCst);
            false
        }))
        .unwrap();
        let (_, bien) = de_una(&bd, |propia| {
            for i in 0..30 {
                let n = Nuevo {
                    escritorio: "e",
                    nombre: "n",
                    dueno: 1,
                    quien: 1,
                    que: "encender",
                    extra: "",
                    larga: false,
                    fija: false,
                };
                apuntar(&bd, propia, || insertar(&bd, &n, i as f64)).unwrap();
            }
        });
        assert!(bien);
        assert_eq!(cuenta.load(Ordering::SeqCst), 1);
        assert_eq!(
            bd.query_row("SELECT count(*) FROM trabajos", [], |f| f.get::<_, i64>(0))
                .unwrap(),
            30
        );
        bd.execute_batch("BEGIN").unwrap();
        cuenta.store(0, Ordering::SeqCst);
        de_una(&bd, |_| {
            bd.execute("UPDATE trabajos SET nombre='otro'", []).unwrap()
        });
        assert_eq!(cuenta.load(Ordering::SeqCst), 0);
        bd.execute_batch("ROLLBACK").unwrap();
    }
    #[test]
    fn trabajos_fallo_y_confirmacion() {
        let mut bd = Connection::open_in_memory().unwrap();
        bd.execute_batch(TABLA).unwrap();
        bd.execute_batch("CREATE TRIGGER rechaza BEFORE INSERT ON trabajos WHEN NEW.nombre='fallo' BEGIN SELECT RAISE(FAIL, 'fallo'); END").unwrap();
        let (ids, bien) = de_una(&bd, |propia| {
            (0..30)
                .map(|i| {
                    let n = Nuevo {
                        escritorio: "e",
                        nombre: if i == 15 { "fallo" } else { "bien" },
                        dueno: 1,
                        quien: 1,
                        que: "encender",
                        extra: "",
                        larga: false,
                        fija: false,
                    };
                    apuntar(&bd, propia, || insertar(&bd, &n, 0.)).unwrap_or(0)
                })
                .collect::<Vec<_>>()
        });
        assert!(bien);
        assert_eq!(ids.iter().filter(|id| **id != 0).count(), 29);
        assert_eq!(
            bd.query_row("SELECT count(*) FROM trabajos", [], |f| f.get::<_, i64>(0))
                .unwrap(),
            29
        );
        bd.commit_hook(Some(|| true)).unwrap();
        let (_, bien) = de_una(&bd, |_| {
            bd.execute("UPDATE trabajos SET nombre='otro'", []).unwrap()
        });
        assert!(!bien);
        assert_eq!(
            bd.query_row(
                "SELECT count(*) FROM trabajos WHERE nombre='otro'",
                [],
                |f| f.get::<_, i64>(0)
            )
            .unwrap(),
            0
        );
    }
}
