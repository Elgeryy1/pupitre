//! Lleva los archivos de las tareas a los escritorios encendidos y recoge las entregas. Una copia por escritorio y pocas a la vez.
//! Mientras se habla con una máquina no se retiene la base: al acabar se comprueba que lo pedido sigue igual y se apunta de una vez.
use super::*;
use binario::{crear_carpeta, libre};
use invitado::{Archivo, Falla, Invitado, MAX_ENTREGA, plazo};
use std::{
    collections::HashMap,
    path::PathBuf,
    sync::atomic::{AtomicBool, Ordering::Relaxed},
    time::Instant,
};

const A_LA_VEZ: usize = 4;
const INTENTOS: u32 = 6;
const ENTREGAR: &str = "Entregar";
const PASO: Duration = Duration::from_secs(2);
/// Lo que se recuerdan los intentos fallidos de un escritorio que no vuelve.
const OLVIDO: Duration = Duration::from_secs(3600);
/// Durante un examen que no lo permite no entra ni sale nada.
const PERMITIDO: &str = "NOT EXISTS(SELECT 1 FROM examen_puestos u JOIN examenes q ON q.id=u.examen WHERE u.escritorio=e.id AND u.fase<>'hecho'
    AND NOT coalesce(json_extract(q.permite,'$.archivos'),0))";

#[derive(Clone, Copy, PartialEq)]
enum Que {
    Reparto,
    Entrega,
}
impl Que {
    /// También el nombre de su columna.
    fn texto(self) -> &'static str {
        match self {
            Self::Reparto => "reparto",
            Self::Entrega => "entrega",
        }
    }
}

/// Lo que no puede cambiar mientras se copia. Si se restaura, se reinicia o pasa a otra persona, ya no es el mismo escritorio.
#[derive(Clone, PartialEq)]
struct Foto {
    persona: i64,
    uuid: String,
    generacion: i64,
    encendido: Option<f64>,
    pedida: Option<f64>,
}
const FOTO: &str = "x.persona,e.uuid,e.generacion,e.encendido,x.pedida";
impl Foto {
    fn leer(f: &rusqlite::Row<'_>, que: Que) -> rusqlite::Result<Self> {
        Ok(Self {
            persona: f.get(0)?,
            uuid: f.get(1)?,
            generacion: f.get(2)?,
            encendido: f.get(3)?,
            pedida: if que == Que::Entrega { f.get(4)? } else { None },
        })
    }
}

type Clave = (String, String);
struct Trabajo {
    /// Tarea y escritorio.
    clave: Clave,
    que: Que,
    foto: Foto,
    viva: bool,
    windows: bool,
    carpeta: String,
    titulo: String,
    recoge: bool,
    autor: Option<i64>,
    usuario: String,
    pide: String,
    primera: bool,
    archivos: Vec<Archivo>,
    cancelado: AtomicBool,
}

struct Espera {
    hasta: Instant,
    intentos: u32,
    /// Si se vuelve a pedir, se empieza de cero.
    pedida: Option<f64>,
}

/// Lo que se está copiando, por escritorio, y lo que ha fallado y se volverá a intentar.
#[derive(Default)]
pub(in super::super) struct Turnos {
    en_curso: HashMap<String, Arc<Trabajo>>,
    espera: HashMap<Clave, Espera>,
}
impl Turnos {
    /// Alguien ha tocado la tarea: no hay que esperar al siguiente intento.
    pub fn olvidar(&mut self, tarea: &str) {
        self.espera.retain(|k, _| k.0 != tarea);
    }
}

/// Lo recogido, en una carpeta nueva. Se borra sola si no llega a sustituir a la anterior.
struct Lote {
    ruta: PathBuf,
    conservar: bool,
}
impl Drop for Lote {
    fn drop(&mut self) {
        if !self.conservar {
            let _ = std::fs::remove_dir_all(&self.ruta);
        }
    }
}
enum Hecho {
    Repartido,
    Recogido {
        lote: Lote,
        lista: Vec<(String, u64)>,
        fuera: usize,
    },
}

enum Ahora {
    Igual,
    /// Sigue pendiente, pero lo copiado ya no vale.
    Otro,
    /// Ya no lo quiere nadie.
    Nada,
}
fn ahora_mismo(bd: &Connection, t: &Trabajo) -> Result<Ahora, Error> {
    let que = t.que.texto();
    let sql = format!(
        "SELECT {FOTO},e.dueno=x.persona AND {PERMITIDO} FROM tarea_para x JOIN tareas t ON t.id=x.tarea JOIN escritorios e ON e.id=x.escritorio
        WHERE x.tarea=? AND x.escritorio=? AND x.{que}='copiando' AND t.estado='activa'"
    );
    let fila = bd
        .query_row(&sql, params![t.clave.0, t.clave.1], |f| {
            Ok((Foto::leer(f, t.que)?, f.get(5)?))
        })
        .optional()?;
    Ok(match fila {
        None => Ahora::Nada,
        Some((foto, true)) if foto == t.foto => Ahora::Igual,
        Some(_) => Ahora::Otro,
    })
}

fn poner(bd: &Connection, t: &Trabajo, estado: &str, aviso: &str) -> Result<(), Error> {
    let que = t.que.texto();
    bd.execute(
        &format!("UPDATE tarea_para SET {que}=?,{que}_aviso=? WHERE tarea=? AND escritorio=? AND {que}='copiando'"),
        params![estado, aviso, t.clave.0, t.clave.1],
    )?;
    Ok(())
}

fn decir(bd: &Connection, t: &Trabajo, que: &str, ahora: f64) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO mensajes(persona,de,texto,cuando) VALUES(?,coalesce((SELECT nombre FROM personas WHERE id=?),'Pupitre'),?,?)",
        params![t.foto.persona, t.autor, que, ahora],
    )?;
    Ok(())
}

/// Ya está apuntado el lote nuevo. Dentro, el que se deja de usar.
struct Cambiado(Option<String>);

/// Apunta lo que ha salido bien.
fn apuntar(bd: &Connection, t: &Trabajo, h: &Hecho, ahora: f64) -> Result<Option<Cambiado>, Error> {
    let (tarea, escritorio) = &t.clave;
    let Hecho::Recogido { lote, lista, fuera } = h else {
        bd.execute(
            "UPDATE tarea_para SET reparto='hecho',reparto_aviso='',reparto_cuando=?,reparto_generacion=? WHERE tarea=? AND escritorio=?",
            params![ahora, t.foto.generacion, tarea, escritorio],
        )?;
        if t.primera {
            let mut que = format!("Tienes la carpeta «{}» en tu escritorio.", t.carpeta);
            if t.recoge {
                que += &format!(" Deja tu trabajo en «{ENTREGAR}».");
            }
            decir(bd, t, &que, ahora)?;
        }
        return Ok(None);
    };
    let viejo: Option<String> = bd.query_row(
        "SELECT lote FROM tarea_para WHERE tarea=? AND escritorio=?",
        [tarea, escritorio],
        |f| f.get(0),
    )?;
    let mut aviso = String::new();
    if *fuera > 0 {
        aviso = format!("Se han quedado fuera {fuera} con un nombre no válido.");
    }
    if lista.is_empty() {
        // Una carpeta vacía no borra lo que ya se había entregado.
        let (estado, vacia) = match viejo {
            None => ("vacia", format!("La carpeta «{ENTREGAR}» está vacía.")),
            Some(_) => (
                "hecho",
                "Ahora está vacía: se conserva la entrega anterior.".into(),
            ),
        };
        poner(bd, t, estado, if *fuera > 0 { &aviso } else { &vacia })?;
        return Ok(None);
    }
    bd.execute(
        "DELETE FROM entregas WHERE tarea=? AND escritorio=?",
        [tarea, escritorio],
    )?;
    for (n, (ruta, _)) in lista.iter().enumerate() {
        bd.execute(
            "INSERT INTO entregas(tarea,escritorio,archivo,ruta) VALUES(?,?,?,?)",
            params![tarea, escritorio, n.to_string(), ruta],
        )?;
    }
    let nuevo = lote.ruta.file_name().unwrap_or_default().to_string_lossy();
    bd.execute(
        "UPDATE tarea_para SET entrega='hecho',entrega_aviso=?,entrega_cuando=?,entrega_por=?,entrega_pedida=?,entrega_encendido=?,n=?,bytes=?,lote=? WHERE tarea=? AND escritorio=?",
        params![aviso, ahora, t.pide, t.foto.pedida, t.foto.encendido, lista.len() as i64, lista.iter().map(|x| x.1 as i64).sum::<i64>(), nuevo, tarea, escritorio],
    )?;
    let cuantos = match lista.len() {
        1 => "1 archivo".to_owned(),
        n => format!("{n} archivos"),
    };
    if t.pide == "alumno" {
        bd.execute(
            "INSERT INTO registro(cuando,quien,que,persona,rol,categoria) SELECT ?1,?2,?3,p.id,p.rol,p.categoria FROM (SELECT 1) LEFT JOIN personas p ON p.usuario=?2",
            params![ahora, t.usuario, format!("Entrega «{}», {cuantos}", t.titulo)],
        )?;
    } else {
        let que = format!(
            "Se ha recogido tu carpeta «{ENTREGAR}» de «{}»: {cuantos}.",
            t.titulo
        );
        decir(bd, t, &que, ahora)?;
    }
    Ok(Some(Cambiado(viejo)))
}

/// Lo que se puede poner en marcha ahora, ya marcado.
fn elegir(bd: &Connection, m: &dyn Motor, turnos: &Turnos) -> Result<Vec<Trabajo>, Error> {
    let (vivos, base, ahora) = (m.en_marcha()?, archivos::carpeta(bd)?, Instant::now());
    let mut res: Vec<Trabajo> = vec![];
    let mut sql = bd.prepare(&format!(
        "SELECT {FOTO},x.tarea,x.escritorio,x.reparto='pendiente',coalesce(e.so,'') LIKE 'win%',t.carpeta,t.titulo,t.recoge,t.autor,x.usuario,coalesce(x.pide,''),x.reparto_cuando IS NULL
        FROM tarea_para x JOIN tareas t ON t.id=x.tarea JOIN escritorios e ON e.id=x.escritorio
        WHERE t.estado='activa' AND e.estado='listo' AND (x.reparto='pendiente' OR x.reparto='hecho' AND x.entrega='pendiente')
        AND e.dueno=x.persona AND {PERMITIDO} ORDER BY t.creado,x.nombre"
    ))?;
    let mut filas = sql.query([])?;
    while turnos.en_curso.len() + res.len() < A_LA_VEZ
        && let Some(f) = filas.next()?
    {
        let que = if f.get(7)? {
            Que::Reparto
        } else {
            Que::Entrega
        };
        let (clave, foto): (Clave, _) = ((f.get(5)?, f.get(6)?), Foto::leer(f, que)?);
        let espera = turnos.espera.get(&clave);
        if turnos.en_curso.contains_key(&clave.1)
            || res.iter().any(|t| t.clave.1 == clave.1)
            || espera.is_some_and(|e| e.hasta > ahora && e.pedida == foto.pedida)
        {
            continue;
        }
        res.push(Trabajo {
            viva: vivos.contains(&foto.uuid),
            clave,
            que,
            foto,
            windows: f.get(8)?,
            carpeta: f.get(9)?,
            titulo: f.get(10)?,
            recoge: f.get(11)?,
            autor: f.get(12)?,
            usuario: f.get(13)?,
            pide: f.get(14)?,
            primera: f.get(15)?,
            archivos: vec![],
            cancelado: AtomicBool::new(false),
        });
    }
    for t in &mut res {
        let (que, tarea) = (t.que.texto(), &t.clave.0);
        bd.execute(
            &format!("UPDATE tarea_para SET {que}='copiando' WHERE tarea=? AND escritorio=?"),
            [tarea, &t.clave.1],
        )?;
        if t.que == Que::Reparto {
            let suyos = base.join(tarea).join("archivos");
            t.archivos = bd
                .prepare(
                    "SELECT ruta,archivo,tamano FROM tarea_archivos WHERE tarea=? ORDER BY ruta",
                )?
                .query_map([tarea], |f| {
                    Ok(Archivo {
                        ruta: f.get(0)?,
                        sitio: suyos.join(f.get::<_, String>(1)?),
                        tamano: f.get::<_, i64>(2)?.max(0) as u64,
                    })
                })?
                .collect::<rusqlite::Result<_>>()?;
        }
    }
    Ok(res)
}

/// Lo que figura a medias sin que nadie lo esté copiando vuelve a la espera.
fn sueltos(bd: &Connection, turnos: &Turnos) -> Result<(), Error> {
    for que in [Que::Reparto, Que::Entrega] {
        let c = que.texto();
        let l = bd
            .prepare(&format!(
                "SELECT tarea,escritorio FROM tarea_para WHERE {c}='copiando'"
            ))?
            .query_map([], |f| Ok((f.get(0)?, f.get(1)?)))?
            .collect::<rusqlite::Result<Vec<Clave>>>()?;
        for k in l {
            let suyo = turnos.en_curso.get(&k.1);
            if suyo.is_none_or(|t| t.clave != k || t.que != que) {
                bd.execute(
                    &format!(
                        "UPDATE tarea_para SET {c}='pendiente' WHERE tarea=? AND escritorio=?"
                    ),
                    [&k.0, &k.1],
                )?;
            }
        }
    }
    Ok(())
}

impl PortalSolo {
    /// Vence los plazos, deja a medias lo que ya no vale y elige lo siguiente. Sin agentes con los que hablar, todo queda en espera.
    fn despachar(&self) -> Result<Vec<Arc<Trabajo>>, Error> {
        if !self.agentes.is_dir() {
            return Ok(vec![]);
        }
        let mut estado = self.estado()?;
        let Estado {
            bd,
            motor,
            aula,
            turnos,
            ..
        } = &mut *estado;
        turnos.espera.retain(|_, e| e.hasta.elapsed() < OLVIDO);
        let vivos = motor.en_marcha()?;
        for t in turnos.en_curso.values() {
            if !vivos.contains(&t.foto.uuid) || !matches!(ahora_mismo(&bd.0, t)?, Ahora::Igual) {
                t.cancelado.store(true, Relaxed);
            }
        }
        let antes = bd.0.total_changes();
        let nuevos = bd.a_la_vez(|bd| {
            vencer(
                bd,
                SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64(),
            )?;
            sueltos(bd, turnos)?;
            elegir(bd, motor, turnos)
        })?;
        if bd.0.total_changes() != antes {
            aula.cambio(); // la consola avisa de que se está recogiendo
        }
        let nuevos = nuevos.into_iter().map(Arc::new).collect::<Vec<_>>();
        for t in &nuevos {
            turnos.en_curso.insert(t.clave.1.clone(), t.clone());
        }
        Ok(nuevos)
    }

    /// Habla con la máquina. Aquí no se toca la base ni el estado del portal.
    fn hablar(&self, t: &Trabajo) -> Result<Hecho, Falla> {
        let invitado = || {
            if !t.viva {
                return Err(Falla::Mudo("El escritorio está parado."));
            }
            let canal = invitado::abrir(&self.agentes, &t.foto.uuid)?;
            Ok(Invitado::nuevo(canal, t.windows, &t.cancelado))
        };
        if t.que == Que::Reparto {
            let dentro = if t.recoge { ENTREGAR } else { "" };
            invitado()?.repartir(&t.carpeta, &t.archivos, dentro)?;
            return Ok(Hecho::Repartido);
        }
        let base = self.agentes.with_file_name("tareas");
        if libre(&base).map_err(Falla::Interno)? < archivos::RESERVA + MAX_ENTREGA {
            return Err(Falla::Problema(
                "Queda poco disco en el servidor. Elimina tareas antiguas e inténtalo de nuevo."
                    .into(),
            ));
        }
        let nombre = format!("{:032x}", rand::random::<u128>());
        let lote = Lote {
            ruta: base.join(&t.clave.0).join("entregas").join(nombre),
            conservar: false,
        };
        crear_carpeta(&lote.ruta)?;
        let (lista, fuera) = invitado()?.recoger(&t.carpeta, ENTREGAR, &lote.ruta)?;
        Ok(Hecho::Recogido { lote, lista, fuera })
    }

    /// Apunta cómo ha acabado, si aún le importa a alguien, y deja libre el turno.
    fn terminar(&self, t: &Trabajo, mut r: Result<Hecho, Falla>) -> Result<(), Error> {
        let mut estado = self.estado()?;
        let Estado {
            bd,
            motor,
            aula,
            turnos,
            ..
        } = &mut *estado;
        // Si no se sabe, vale lo que haya dicho la máquina.
        let viva = motor.en_marcha().map_or(true, |v| v.contains(&t.foto.uuid));
        let mut espera = None;
        let mut hecho = bd.a_la_vez(|bd| {
            match ahora_mismo(bd, t)? {
                Ahora::Igual => {}
                Ahora::Otro => return poner(bd, t, "pendiente", "").map(|()| None),
                Ahora::Nada => return Ok(None),
            }
            let parado = Falla::Mudo("El escritorio está parado.");
            match if viva { r.as_ref() } else { Err(&parado) } {
                Ok(h) => {
                    let ahora = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64();
                    return apuntar(bd, t, h, ahora);
                }
                Err(Falla::Mudo(m)) => {
                    // Se apagó o no contesta: más tarde.
                    let n = turnos.espera.get(&t.clave);
                    let n = n
                        .filter(|e| e.pedida == t.foto.pedida)
                        .map_or(0, |e| e.intentos)
                        + 1;
                    if n < INTENTOS {
                        espera = Some(Espera {
                            hasta: Instant::now() + plazo(5. * f64::from(n)),
                            intentos: n,
                            pedida: t.foto.pedida,
                        });
                        poner(bd, t, "pendiente", "")?;
                    } else {
                        poner(bd, t, "error", m)?;
                    }
                }
                Err(Falla::Problema(m)) => poner(bd, t, "error", m)?,
                Err(Falla::Cancelado) => poner(bd, t, "pendiente", "")?,
                Err(Falla::Interno(e)) => {
                    eprintln!("No se han podido copiar los archivos de una tarea: {e}");
                    poner(bd, t, "error", "No se han podido copiar los archivos.")?;
                }
            }
            Ok(None)
        });
        if hecho.is_err() {
            espera = None;
            let m = "No se han podido copiar los archivos.";
            hecho = hecho.or_else(|e| {
                bd.a_la_vez(|bd| poner(bd, t, "error", m))?;
                Err(e)
            });
        }
        // Pase lo que pase con la base: si no, el escritorio se quedaría sin turno para siempre.
        turnos.en_curso.remove(&t.clave.1);
        match espera {
            Some(e) => turnos.espera.insert(t.clave.clone(), e),
            None => turnos.espera.remove(&t.clave),
        };
        aula.cambio();
        drop(estado);
        if let (Ok(Hecho::Recogido { lote, .. }), Ok(Some(Cambiado(viejo)))) = (&mut r, &hecho) {
            lote.conservar = true;
            if let Some(v) = viejo {
                let _ = std::fs::remove_dir_all(lote.ruta.with_file_name(v));
            }
        }
        hecho.map(|_| ())
    }
}

impl PortalSolo {
    pub(crate) fn vigilar_reparto(self: &Arc<Self>) {
        let (portal, aviso) = (Arc::downgrade(self), self.repartir.clone());
        tokio::spawn(async move {
            loop {
                let _ = tokio::time::timeout(PASO, aviso.notified()).await;
                let Some(p) = portal.upgrade() else { break };
                let yo = p.clone();
                let Ok(Ok(l)) = tokio::task::spawn_blocking(move || yo.despachar()).await else {
                    eprintln!("No se han podido revisar las tareas.");
                    tokio::time::sleep(PASO).await;
                    continue;
                };
                for t in l {
                    tokio::spawn(p.clone().llevar(t));
                }
            }
        });
    }

    async fn llevar(self: Arc<Self>, t: Arc<Trabajo>) {
        let (p, x) = (self.clone(), t.clone());
        let r = tokio::task::spawn_blocking(move || p.hablar(&x)).await;
        let r = r.unwrap_or_else(|e| Err(Falla::Interno(e.into())));
        let p = self.clone();
        let hecho = tokio::task::spawn_blocking(move || p.terminar(&t, r)).await;
        if !matches!(hecho, Ok(Ok(()))) {
            eprintln!("No se ha podido apuntar una copia de archivos.");
        }
        self.repartir.notify_one();
    }
}

/// Lo que no se puede provocar a mitad de una copia desde fuera.
#[test]
fn si_cambia_algo_no_se_apunta() -> Result<(), Error> {
    let dir = tempfile::tempdir()?;
    let orden = std::process::Command::new("python3")
        .args(["-B", "tests/esquema.py"])
        .arg(dir.path())
        .status()?;
    assert!(orden.success());
    let bd = Connection::open(dir.path().join("portal.db"))?;
    bd.execute_batch(
        "INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,creado) VALUES(77,'eva','Eva','A','alumno','x',0);
        UPDATE escritorios SET estado='listo',encendido=1;
        INSERT INTO tareas(id,titulo,detalle,carpeta,creado,recoge,estado) VALUES('t','T','','T',0,1,'activa');
        INSERT INTO tarea_para(tarea,escritorio,persona,nombre,usuario,grupo) SELECT 't',id,dueno,'Ana','ana','A' FROM escritorios",
    )?;
    let mut motor = Simulado::nuevo(["antes".into()]);
    motor.encender("u", "antes")?;
    let t = elegir(&bd, &motor, &Turnos::default())?.remove(0);
    assert!(t.viva && t.que == Que::Reparto);
    assert!(matches!(ahora_mismo(&bd, &t)?, Ahora::Igual));
    let examen = |permite| {
        format!(
            "INSERT INTO examenes(id,titulo,autor_nombre,tipo,valor,nombre,empieza,minutos,permite,al_acabar,creado) VALUES('q','Q','','','','',0,1,'{permite}','',0);
            INSERT INTO examen_puestos(examen,escritorio,persona,nombre,fin) VALUES('q','e',1,'',9)"
        )
    };
    for (cambio, vale) in [
        ("UPDATE escritorios SET generacion=generacion+1".into(), 'o'),
        ("UPDATE escritorios SET encendido=2".into(), 'o'),
        ("UPDATE escritorios SET uuid='otro'".into(), 'o'),
        ("UPDATE escritorios SET dueno=77".into(), 'o'),
        ("UPDATE tarea_para SET persona=77".into(), 'o'),
        (examen("{}"), 'o'),
        (examen(r#"{"archivos":true}"#), 'i'),
        ("UPDATE tarea_para SET pedida=5".into(), 'i'), // solo importa al recoger
        ("UPDATE tareas SET estado='borrador'".into(), 'n'),
        ("UPDATE tarea_para SET reparto='sin'".into(), 'n'),
        ("DELETE FROM tareas".into(), 'n'),
    ] {
        bd.execute_batch(&format!("PRAGMA foreign_keys=ON; SAVEPOINT x; {cambio}"))?;
        let res = match ahora_mismo(&bd, &t)? {
            Ahora::Igual => 'i',
            Ahora::Otro => 'o',
            Ahora::Nada => 'n',
        };
        assert_eq!(res, vale, "{cambio}");
        bd.execute_batch("ROLLBACK TO x; RELEASE x")?;
    }
    Ok(())
}
