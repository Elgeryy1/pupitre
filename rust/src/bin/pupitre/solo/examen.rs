//! Los límites de un examen y lo que se intenta hacer durante uno.
use super::*;
use std::{collections::HashMap, time::Instant};

mod ciclo;
mod gestion;
mod grabadora;
mod video;
pub use ciclo::Memoria;
pub(super) use ciclo::{al_cambiar, preparar};
pub(super) use gestion::{estado, ruta, tras_cambio};
pub(super) use video::{pide, servir};

const FUERA: [(&str, &str); 7] = [
    ("portapapeles", "copiar y pegar con el equipo de fuera"),
    ("archivos", "recibir ni entregar archivos"),
    ("sonido", "el sonido"),
    ("usb", "conectar aparatos USB"),
    ("programa", "abrirlo con el programa de escritorio"),
    ("rdp", "abrirlo con escritorio remoto"),
    ("enlace", "entrar con un enlace directo"),
];
/// Una página abierta insiste sola: lo mismo en estos segundos cuenta una vez.
const REPITE: Duration = Duration::from_secs(30);
const MARCAS: i64 = 500;
const AVISO: &str = "Este examen graba tu pantalla. Antes de entrar, lee el aviso y confírmalo.";

fn intentado(que: &str) -> &str {
    match que {
        "cambiar" => "cambiar el escritorio",
        "restaurar" => "restaurar el escritorio",
        "borrar" => "eliminar el escritorio",
        "otro" => "usar otro escritorio",
        "crear" => "crear otro escritorio",
        "programa" => "abrirlo con el programa de escritorio",
        "rdp" => "abrirlo con escritorio remoto",
        "enlace" => "entrar con un enlace directo",
        "archivos" => "entregar archivos",
        "ssh" => "entrar por SSH",
        "web" => "ver la web de un escritorio",
        _ => que,
    }
}

enum Apunte {
    Intento { persona: i64, que: &'static str },
    Marca { tipo: &'static str, texto: String },
}
#[derive(Default)]
struct Cola {
    contado: HashMap<(String, i64, &'static str), Instant>,
    /// Examen, escritorio, hora y qué.
    pendientes: Vec<(String, String, f64, Apunte)>,
}
/// Lo que se niega también se apunta, y su transacción se deshace: espera aquí a que acabe la petición.
#[derive(Clone, Default)]
pub struct Intentos(Arc<Mutex<Cola>>);
impl Intentos {
    fn cola(&self) -> Result<std::sync::MutexGuard<'_, Cola>, Error> {
        Ok(self.0.lock().map_err(|_| "Fallo al apuntar el examen.")?)
    }
    pub fn guardar(&self, bd: &mut Escritor) -> Result<(), Error> {
        let l = std::mem::take(&mut self.cola()?.pendientes);
        if l.is_empty() {
            return Ok(());
        }
        bd.a_la_vez(|bd| {
            for (examen, escritorio, cuando, x) in &l {
                match x {
                    Apunte::Intento { persona, que } => {
                        bd.execute(
                            "INSERT INTO examen_intentos(examen,persona,que,ultimo) SELECT id,?,?,? FROM examenes WHERE id=?
                            ON CONFLICT DO UPDATE SET veces=veces+1,ultimo=excluded.ultimo",
                            params![persona, que, cuando, examen],
                        )?;
                    }
                    Apunte::Marca { tipo, texto } => marcar(bd, examen, escritorio, *cuando, tipo, texto)?,
                }
            }
            Ok(())
        })
    }
}

fn marcar(
    bd: &Connection,
    examen: &str,
    escritorio: &str,
    cuando: f64,
    tipo: &str,
    texto: &str,
) -> Result<(), Error> {
    bd.execute(
        "INSERT INTO examen_marcas SELECT id,?2,?3,?4,?5 FROM examenes WHERE id=?1
        AND (SELECT count(*) FROM examen_marcas WHERE examen=?1 AND escritorio=?2)<?6",
        params![examen, escritorio, cuando, tipo, texto, MARCAS],
    )?;
    Ok(())
}

pub(super) struct Puesto {
    examen: String,
    escritorio: String,
    pub persona: i64,
    titulo: String,
    fin: f64,
    fase: String,
    grabar: bool,
    visto: bool,
    permite: Value,
}
/// Los que cumplen la condición, primero los que no han acabado.
fn puestos(
    bd: &Connection,
    donde: &str,
    clave: &[&dyn rusqlite::ToSql],
) -> Result<Vec<Puesto>, Error> {
    let filas = bd
        .prepare(
            &format!(
                "SELECT u.examen,u.escritorio,u.persona,x.titulo,u.fase,x.grabar,coalesce(u.visto,0)<>0,x.permite,u.fin
                FROM examen_puestos u JOIN examenes x ON x.id=u.examen WHERE {donde} ORDER BY u.fase='hecho'"
            ))?.query_map(clave,
            |f| {
                Ok((
                    Puesto {
                        examen: f.get(0)?,
                        escritorio: f.get(1)?,
                        persona: f.get(2)?,
                        titulo: f.get(3)?,
                        fin: f.get(8)?,
                        fase: f.get(4)?,
                        grabar: f.get(5)?,
                        visto: f.get(6)?,
                        permite: Value::Null,
                    },
                    f.get::<_, String>(7)?,
                ))
            },
        )?.collect::<rusqlite::Result<Vec<_>>>()?;
    filas
        .into_iter()
        .map(|(p, permite)| {
            Ok(Puesto {
                permite: serde_json::from_str(&permite)?,
                ..p
            })
        })
        .collect()
}
/// El puesto de ese escritorio, mientras tiene límites o sigue bloqueado.
fn dentro(bd: &Connection, id: &str) -> Result<Option<Puesto>, Error> {
    let donde = "u.escritorio=? AND (u.fase<>'hecho' OR u.bloqueado=1)";
    Ok(puestos(bd, donde, &[&id])?.into_iter().next())
}
/// El examen que está haciendo, si no deja usar otros escritorios.
fn solo_este(bd: &Connection, persona: i64) -> Result<Option<Puesto>, Error> {
    let donde =
        "u.persona=? AND u.fase<>'hecho' AND NOT coalesce(json_extract(x.permite,'$.otros'),0)";
    Ok(puestos(bd, donde, &[&persona])?.into_iter().next())
}

impl Puesto {
    fn deja(&self, que: &str) -> bool {
        self.permite[que] == true
    }
    /// Por qué no se puede, si no se puede.
    fn quita(&self, que: &str) -> Option<String> {
        if self.fase == "hecho" {
            return None;
        }
        let t = &self.titulo;
        let no = |v: &str| Some(format!("Durante el examen «{t}» no se permite {v}."));
        match que {
            // Por SSH y por la web pasa de todo, y no sale en la grabación.
            "ssh" | "web"
                if self.grabar
                    || self.permite["red"] != "todo"
                    || !self.deja("portapapeles")
                    || !self.deja("archivos") =>
            {
                no(if que == "ssh" {
                    "entrar por SSH"
                } else {
                    "ver webs de los escritorios"
                })
            }
            "cambios" => Some(format!(
                "Este escritorio está en el examen «{t}». Se podrá cambiar cuando acabe."
            )),
            _ => FUERA
                .iter()
                .find(|f| f.0 == que && !self.deja(que))
                .and_then(|f| no(f.1)),
        }
    }
    fn acabado(&self) -> String {
        let fin = if self.fase == "cerrando" {
            "Se está guardando tu trabajo."
        } else {
            "Podrás volver a entrar cuando tu docente desbloquee el escritorio."
        };
        format!("El examen «{}» ha terminado. {fin}", self.titulo)
    }
    fn solo_ese(&self) -> String {
        format!(
            "Durante el examen «{}» solo puedes usar el escritorio del examen.",
            self.titulo
        )
    }
    fn sin_leer(&self) -> Option<String> {
        (self.grabar && !self.visto).then(|| AVISO.into())
    }
    fn marca(&self, c: &Contexto<'_>, tipo: &'static str, texto: String) -> Result<(), Error> {
        if self.grabar {
            c.aula.intentos.cola()?.pendientes.push((
                self.examen.clone(),
                self.escritorio.clone(),
                c.ahora,
                Apunte::Marca { tipo, texto },
            ));
        }
        Ok(())
    }
    fn intento(&self, c: &Contexto<'_>, que: &'static str) -> Result<(), Error> {
        let ya = {
            let mut cola = c.aula.intentos.cola()?;
            let t = Instant::now();
            cola.contado.retain(|_, x| t.duration_since(*x) < REPITE);
            let ya = cola
                .contado
                .insert((self.examen.clone(), self.persona, que), t)
                .is_some();
            if !ya {
                cola.pendientes.push((
                    self.examen.clone(),
                    self.escritorio.clone(),
                    c.ahora,
                    Apunte::Intento {
                        persona: self.persona,
                        que,
                    },
                ));
            }
            ya
        };
        if ya {
            return Ok(());
        }
        self.marca(c, "intento", format!("Intentó: {}", intentado(que)))
    }
    fn negar(&self, c: &Contexto<'_>, que: &'static str) -> Result<Option<String>, Error> {
        let por = self.quita(que);
        if por.is_some() {
            self.intento(c, que)?;
        }
        Ok(por)
    }
}

/// El que está haciendo esa persona en ese escritorio.
fn suyo(bd: &Connection, id: &str, persona: i64) -> Result<Option<Puesto>, Error> {
    Ok(dentro(bd, id)?.filter(|x| x.fase == "dentro" && x.persona == persona))
}
pub(super) fn al_abrir(bd: &Connection, id: &str, persona: i64, ahora: f64) -> Result<(), Error> {
    let Some(x) = suyo(bd, id, persona)? else {
        return Ok(());
    };
    let fuera = bd
        .prepare("SELECT 1 FROM examen_puestos WHERE examen=? AND escritorio=? AND (entro IS NULL OR salio IS NOT NULL)")?
        .exists([&x.examen, id])?;
    if fuera && x.grabar {
        marcar(bd, &x.examen, id, ahora, "entra", "Entró")?;
    }
    bd.execute(
        "UPDATE examen_puestos SET entro=coalesce(entro,?),salio=NULL,aviso='' WHERE examen=? AND escritorio=?",
        params![ahora, x.examen, id],
    )?;
    Ok(())
}
/// Ya no le queda ninguna pantalla abierta. El corte de antes de leer el aviso lo hace el propio examen.
pub(super) fn al_cerrar(bd: &Connection, id: &str, persona: i64, ahora: f64) -> Result<(), Error> {
    let Some(x) = suyo(bd, id, persona)? else {
        return Ok(());
    };
    if x.grabar && x.visto {
        marcar(bd, &x.examen, id, ahora, "corte", "Perdió la conexión")?;
    }
    bd.execute(
        "UPDATE examen_puestos SET salio=?,cortes=cortes+1 WHERE examen=? AND escritorio=? AND entro IS NOT NULL",
        params![ahora, x.examen, id],
    )?;
    Ok(())
}

/// Lo que ese escritorio no tiene ahora mismo, y por qué.
pub(super) struct Sin(Option<Puesto>);
impl Sin {
    pub fn por(&self, que: &str) -> Option<String> {
        self.0.as_ref()?.quita(que)
    }
    pub fn tiene(&self, que: &str) -> bool {
        self.por(que).is_none()
    }
    /// Si las sesiones abiertas con un programa tienen que volver a entrar: llevan juntas todas estas cosas.
    pub fn sin_programas(&self) -> bool {
        !["programa", "sonido", "usb", "portapapeles"]
            .iter()
            .all(|q| self.tiene(q))
    }
}
pub(super) fn sin(bd: &Connection, id: &str) -> Result<Sin, Error> {
    Ok(Sin(dentro(bd, id)?))
}

/// Los de todos los escritorios que tienen límites.
pub(super) fn todos(bd: &Connection) -> Result<HashMap<String, Sin>, Error> {
    let mut res = HashMap::new();
    for x in puestos(bd, "u.fase<>'hecho'", &[])? {
        res.entry(x.escritorio.clone()).or_insert(Sin(Some(x)));
    }
    Ok(res)
}

const TOCAR: [&str; 3] = ["cambiar", "restaurar", "borrar"];

/// Por qué quien da la clase no puede hacer eso en un escritorio en examen.
pub(super) fn sin_cambios(bd: &Connection, id: &str, que: &str) -> Result<Option<String>, Error> {
    if !TOCAR.contains(&que) {
        return Ok(None);
    }
    Ok(dentro(bd, id)?.and_then(|x| x.quita("cambios")))
}

/// Con un examen sin acabar no hay cuaderno: traería apuntes de antes o se llevaría las preguntas.
/// Para guardar se mira además el escritorio, que puede seguir bloqueado.
pub(super) fn sin_cuaderno(
    bd: &Connection,
    persona: i64,
    escritorio: Option<&str>,
) -> Result<Option<String>, Error> {
    let suyo = puestos(bd, "u.persona=? AND u.fase<>'hecho'", &[&persona])?;
    let x = match (suyo.into_iter().next(), escritorio) {
        (Some(x), _) => Some(x),
        (None, Some(id)) => dentro(bd, id)?,
        (None, None) => None,
    };
    Ok(x.map(|x| {
        format!(
            "Durante el examen «{}» no se permite usar el cuaderno.",
            x.titulo
        )
    }))
}

/// Con un examen de por medio no se lanzan visitas a la web de un escritorio: ni a ese, ni las de quien está examinándose.
pub(super) fn sin_carga(
    bd: &Connection,
    escritorio: &str,
    personas: &[i64],
) -> Result<Option<String>, Error> {
    let mut x = dentro(bd, escritorio)?;
    for p in personas {
        if x.is_none() {
            x = puestos(bd, "u.persona=? AND u.fase<>'hecho'", &[p])?
                .into_iter()
                .next();
        }
    }
    Ok(x.map(|x| {
        format!(
            "Durante el examen «{}» no se pueden hacer pruebas de carga.",
            x.titulo
        )
    }))
}

/// Si esa persona no puede hacer eso con el escritorio por un examen, por qué.
pub(super) fn al_usar(c: &Contexto<'_>, id: &str, que: &str) -> Result<Option<String>, Error> {
    let tocar = TOCAR.into_iter().find(|x| *x == que);
    if c.persona.rol != Rol::Alumno {
        return sin_cambios(c.bd, id, que);
    }
    let x = dentro(c.bd, id)?;
    let Some(x) = x else {
        let Some(y) = solo_este(c.bd, c.persona.id)? else {
            return Ok(None);
        };
        if !matches!(que, "ver" | "seguir") {
            y.intento(c, "otro")?;
        }
        return Ok(Some(y.solo_ese()));
    };
    if x.fase != "dentro" {
        return Ok((que != "ver").then(|| x.acabado()));
    }
    if let Some(que) = tocar {
        x.intento(c, que)?;
        return Ok(x.quita("cambios"));
    }
    match que {
        "enlace" | "entregar" => {
            let por = x.negar(
                c,
                if que == "enlace" {
                    "enlace"
                } else {
                    "archivos"
                },
            )?;
            if por.is_none() {
                x.marca(c, "entrega", "Entregó archivos".into())?;
            }
            Ok(por)
        }
        "abrir" | "seguir" => Ok(x.sin_leer()),
        _ => Ok(None),
    }
}

/// Abrirlo fuera del navegador durante un examen. Si no se puede, por qué.
pub(super) fn con_programa(
    c: &Contexto<'_>,
    id: &str,
    visor: &'static str,
) -> Result<Option<String>, Error> {
    if let Some(m) = retos::cerrada(c.bd, id)? {
        return Ok(Some(m));
    }
    let x = dentro(c.bd, id)?.filter(|x| c.persona.rol == Rol::Alumno && x.fase == "dentro");
    match x {
        None => Ok(None),
        Some(x) if x.sin_leer().is_some() => Ok(x.sin_leer()),
        Some(x) => x.negar(c, visor),
    }
}
/// Lo que debe ver siempre quien lo abre con un programa: va en el título de su ventana.
pub(super) fn rotulo(bd: &Connection, id: &str) -> Result<Option<&'static str>, Error> {
    let x = dentro(bd, id)?.filter(|x| x.grabar && x.fase == "dentro");
    Ok(x.map(|_| "Este examen graba tu pantalla"))
}

/// Para quien entra sin abrir su pantalla. `cuenta`: lo acaba de pedir; al repasar lo que ya estaba abierto no se apunta.
pub(super) fn antes_de_ver(
    c: &Contexto<'_>,
    id: &str,
    visor: &'static str,
    cuenta: bool,
) -> Result<Option<String>, Error> {
    if let Some(m) = retos::cerrada(c.bd, id)? {
        return Ok(Some(m));
    }
    if c.persona.rol != Rol::Alumno {
        return Ok(None);
    }
    if visor != "rdp"
        && let Some(y) = solo_este(c.bd, c.persona.id)?.filter(|y| y.escritorio != id)
    {
        if cuenta {
            y.intento(c, visor)?;
        }
        return Ok(Some(y.solo_ese()));
    }
    let Some(x) = dentro(c.bd, id)? else {
        return Ok(None);
    };
    if x.fase != "dentro" {
        return Ok(Some(x.acabado()));
    }
    // En la web de otra persona manda su examen, pero ni el aviso ni el intento son de quien la mira.
    let suyo = visor == "rdp" || x.persona == c.persona.id;
    if suyo && let Some(aviso) = x.sin_leer() {
        return Ok(Some(aviso));
    }
    if suyo && cuenta {
        x.negar(c, visor)
    } else {
        Ok(x.quita(visor))
    }
}

/// Si esa persona tiene un examen sin acabar.
pub(super) fn en_curso(bd: &Connection, persona: i64) -> Result<bool, Error> {
    let donde = "u.persona=? AND u.fase<>'hecho'";
    Ok(!puestos(bd, donde, &[&persona])?.is_empty())
}

pub(super) fn antes_de_crear(c: &Contexto<'_>) -> Result<Option<String>, Error> {
    if c.persona.rol != Rol::Alumno {
        return Ok(None);
    }
    let Some(x) = solo_este(c.bd, c.persona.id)? else {
        return Ok(None);
    };
    x.intento(c, "crear")?;
    Ok(Some(format!(
        "Durante el examen «{}» no puedes crear escritorios.",
        x.titulo
    )))
}
