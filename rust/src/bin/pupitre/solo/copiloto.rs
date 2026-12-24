//! Conductor y copiloto: dos personas de la misma clase en un escritorio, con un solo teclado por turnos.
//! Las parejas viven en memoria: al reiniciar el portal se acaban. Solo se guarda en qué despliegues lo permite el docente.
use super::*;
use aula::{el_despliegue, es_suyo};
use directo::Aula;
use recursos::{Res, conflicto, falta, mal, resolver};
use rusqlite::OptionalExtension;
use sesion::consultas::filas;
use visores::prohibido;

/// Cada cuántos minutos puede cambiar solo el turno. Cero: solo cuando ellos quieran.
const CADA: [u64; 4] = [0, 2, 5, 10];
/// Lo que espera una invitación.
const INVITACION: f64 = 600.;
const YA_NO: &str = "Ya no estás de copiloto en ese escritorio.";

/// Cuánto puede estar sin la pantalla abierta: lo justo para recargar la página.
fn ausencia() -> f64 {
    if prisa() { 4. } else { 30. }
}
fn minuto() -> f64 {
    if prisa() { 2. } else { 60. }
}
/// Solo al compilar para desarrollo: las pruebas no esperan minutos.
fn prisa() -> bool {
    cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_PRISA").is_some()
}

#[derive(Clone)]
pub(super) struct Pareja {
    pub id: String,
    pub escritorio: String,
    pub dueno: i64,
    pub invitado: i64,
    nombre_dueno: String,
    nombre_invitado: String,
    /// Las sesiones con las que se invitó y se aceptó: al cerrar cualquiera, se acaba.
    huella_dueno: String,
    huella_invitado: String,
    pub aceptada: bool,
    turno_invitado: bool,
    /// Quien no tiene el turno lo ha pedido.
    pide: bool,
    cada: u64,
    cambio: f64,
    desde: f64,
    visto_dueno: f64,
    visto_invitado: f64,
}
impl Pareja {
    fn turno(&self) -> &'static str {
        if self.turno_invitado {
            "copiloto"
        } else {
            "dueno"
        }
    }
    fn pasar_turno(&mut self, a_invitado: bool, ahora: f64) {
        self.turno_invitado = a_invitado;
        self.pide = false;
        self.cambio = ahora + self.cada as f64 * minuto();
    }
    /// Lo que ve esa persona.
    fn json(&self, quien: i64) -> Value {
        let papel = match quien {
            x if x == self.dueno => "dueno",
            x if x == self.invitado => "copiloto",
            _ => "fuera",
        };
        json!({"id":self.id,"papel":papel,"dueno":self.nombre_dueno,"copiloto":self.nombre_invitado,
            "aceptada":self.aceptada,"turno":self.turno(),"mando":self.aceptada && papel == self.turno(),
            "pide":self.pide,"cada":self.cada,"cambia":(self.cada > 0).then_some(self.cambio)})
    }
}

/// La aceptada de ese escritorio, si la hay.
pub(super) fn aceptada<'a>(aula: &'a Aula, id: &str) -> Option<&'a Pareja> {
    aula.parejas
        .iter()
        .find(|x| x.aceptada && x.escritorio == id)
}
pub(super) fn es_copiloto(aula: &Aula, id: &str, persona: i64) -> bool {
    aceptada(aula, id).is_some_and(|x| x.invitado == persona)
}
pub(super) fn tiene_el_turno(aula: &Aula, id: &str) -> bool {
    aceptada(aula, id).is_some_and(|x| x.turno_invitado)
}

/// Si el docente lo permite en el despliegue de ese escritorio.
fn permitido(bd: &Connection, id: &str) -> Result<bool, Error> {
    Ok(bd
        .prepare(
            "SELECT 1 FROM escritorios e JOIN despliegues d ON d.id=e.despliegue JOIN copiloto_despliegues c ON c.despliegue=d.id
            WHERE e.id=?1 AND d.borrando=0 AND d.visible=1
            AND NOT EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno)",
        )?
        .exists([id])?)
}

/// Las filas de quienes comparten grupo con «a.id», con las dos cuentas activas.
const COMPANEROS: &str = "
    SELECT b.id,b.nombre FROM personas a JOIN personas b ON b.id<>a.id AND b.categoria=a.categoria
    WHERE a.id=?1 AND a.activa=1 AND b.activa=1 AND a.rol='alumno' AND b.rol='alumno'
    AND NOT EXISTS(SELECT 1 FROM bajas WHERE tipo='persona' AND clave IN(CAST(a.id AS TEXT),CAST(b.id AS TEXT)))
    AND EXISTS(SELECT 1 FROM (SELECT id persona,grupo FROM personas UNION ALL SELECT persona,grupo FROM secundarios) x
        JOIN (SELECT id persona,grupo FROM personas UNION ALL SELECT persona,grupo FROM secundarios) y ON y.grupo=x.grupo
        WHERE x.persona=a.id AND y.persona=b.id AND x.grupo<>'')";

fn companeros(bd: &Connection, a: i64, b: i64) -> Result<bool, Error> {
    Ok(bd
        .prepare(&format!("{COMPANEROS} AND b.id=?2"))?
        .exists([a, b])?)
}

/// Un examen de cualquiera de los dos, o del escritorio.
fn en_examen(bd: &Connection, id: &str, a: i64, b: i64) -> Result<bool, Error> {
    Ok(bd
        .prepare("SELECT 1 FROM examen_puestos WHERE fase<>'hecho' AND (escritorio=?1 OR persona IN(?2,?3))")?
        .exists(params![id, a, b])?
        || examen::sin(bd, id)?.por("portapapeles").is_some())
}

fn con_programa(aula: &Aula, id: &str) -> Result<bool, Error> {
    Ok(aula
        .abiertas_de(id)?
        .iter()
        .any(|v| matches!(*v, "programa" | "rdp")))
}

/// Por qué no se puede repartir ahora ese escritorio, sea con quien sea.
fn motivo(bd: &Connection, aula: &Aula, id: &str) -> Result<Option<&'static str>, Error> {
    let Some((estado, dueno)) = bd
        .query_row(
            "SELECT estado,dueno FROM escritorios WHERE id=?",
            [id],
            |f| Ok((f.get::<_, String>(0)?, f.get::<_, i64>(1)?)),
        )
        .optional()?
    else {
        return Ok(Some("El escritorio ya no existe."));
    };
    Ok(if !permitido(bd, id)? {
        Some("Tu docente no permite el copiloto en este escritorio.")
    } else if !matches!(estado.as_str(), "listo" | "arrancando") {
        Some("El escritorio está parado.")
    } else if en_examen(bd, id, dueno, dueno)? {
        Some("Durante un examen no hay copiloto.")
    } else if !visores::abre(bd, aula, id)?.contains(&"navegador") || con_programa(aula, id)? {
        Some(
            "Con programas de escritorio (SPICE o RDP) no se puede repartir el control: ábrelo solo en el navegador.",
        )
    } else {
        None
    })
}

/// Todo lo que tiene que seguir siendo verdad. Se mira al entrar y mientras dura.
fn fin(
    bd: &Connection,
    aula: &Aula,
    x: &Pareja,
    ahora: f64,
) -> Result<Option<&'static str>, Error> {
    if let Some(m) = motivo(bd, aula, &x.escritorio)? {
        return Ok(Some(m));
    }
    let suyo = bd
        .prepare("SELECT 1 FROM escritorios WHERE id=? AND dueno=?")?
        .exists(params![x.escritorio, x.dueno])?;
    if !suyo || !companeros(bd, x.dueno, x.invitado)? {
        return Ok(Some("Ya no sois de la misma clase."));
    }
    if en_examen(bd, &x.escritorio, x.dueno, x.invitado)? {
        return Ok(Some("Durante un examen no hay copiloto."));
    }
    let abierta =
        |h: &str| -> Result<bool, Error> { Ok(sesion::identificar(bd, h, ahora, false)?.is_ok()) };
    if !abierta(&x.huella_dueno)? || x.aceptada && !abierta(&x.huella_invitado)? {
        return Ok(Some("Se ha cerrado la sesión."));
    }
    Ok(None)
}

/// La pareja de la que esa persona es copiloto ahora mismo, con todo en regla.
pub(super) fn vale(c: &Contexto<'_>, id: &str) -> Result<bool, Error> {
    Ok(match aceptada(c.aula, id) {
        Some(x) if x.invitado == c.persona.id && x.huella_invitado == c.huella => {
            fin(c.bd, c.aula, x, c.ahora)?.is_none()
        }
        _ => false,
    })
}

/// Lo que añade a la situación de una consola abierta.
pub(super) fn situacion(
    bd: &Connection,
    aula: &Aula,
    p: &Persona,
    id: &str,
    res: &mut Value,
) -> Result<(), Error> {
    if let Some(x) = aula.parejas.iter().find(|x| x.escritorio == id) {
        res["pareja"] = x.json(p.id);
    } else if res["vigilada"] == true && permitido(bd, id)? {
        res["invitar"] = true.into();
    }
    Ok(())
}

/// Lo que ve cada cual en la página principal.
pub(super) fn estado(
    bd: &Connection,
    aula: &Aula,
    p: &Persona,
    res: &mut Value,
) -> Result<(), Error> {
    for e in res["escritorios"]
        .as_array_mut()
        .ok_or("Faltan los escritorios.")?
    {
        let id = e["id"].as_str().ok_or("Falta el escritorio.")?;
        if let Some(x) = aula.parejas.iter().find(|x| x.escritorio == id)
            && (x.dueno == p.id || p.al_menos(Rol::Docente))
        {
            e["copiloto"] = x.json(p.id);
        }
    }
    let mut mias = vec![];
    for x in aula.parejas.iter().filter(|x| x.invitado == p.id) {
        let Some((nombre, estado)) = bd
            .query_row(
                "SELECT nombre,estado FROM escritorios WHERE id=?",
                [&x.escritorio],
                |f| Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?)),
            )
            .optional()?
        else {
            continue;
        };
        let mut y = x.json(p.id);
        y["escritorio"] = x.escritorio.as_str().into();
        y["nombre"] = nombre.into();
        y["estado"] = estado.into();
        mias.push(y);
    }
    if !mias.is_empty() {
        res["copiloto"] = mias.into();
    }
    if p.al_menos(Rol::Docente)
        && let Some(l) = res["despliegues"].as_array_mut()
    {
        let si: std::collections::HashSet<String> = bd
            .prepare("SELECT despliegue FROM copiloto_despliegues")?
            .query_map([], |f| f.get(0))?
            .collect::<rusqlite::Result<_>>()?;
        for d in l {
            // Solo cuando lo permite: sin eso, la respuesta es la de siempre.
            if d["id"].as_str().is_some_and(|x| si.contains(x)) {
                d["copiloto"] = true.into();
            }
        }
    }
    Ok(())
}

/// El repaso de cada pocos segundos: cambia los turnos y acaba lo que ya no vale. Devuelve lo que hay que apuntar.
pub(super) fn repasar(bd: &Connection, aula: &mut Aula, ahora: f64) -> Result<Vec<String>, Error> {
    let (mut quedan, mut sueltos, mut cambiado) = (vec![], vec![], false);
    for mut x in aula.parejas.clone() {
        if aula.conectado_en_navegador(&x.escritorio, x.dueno)? {
            x.visto_dueno = ahora;
        }
        if aula.conectado_en_navegador(&x.escritorio, x.invitado)? {
            x.visto_invitado = ahora;
        }
        let razon = match fin(bd, aula, &x, ahora)? {
            Some(m) => Some(m),
            None if !x.aceptada && ahora - x.desde > INVITACION => Some("Nadie ha contestado."),
            None if ahora - x.visto_dueno > ausencia() => Some("Su dueño ya no lo tiene abierto."),
            None => None,
        };
        if let Some(m) = razon {
            sueltos.push(format!(
                "Se acaba el copiloto de {} con {}: {m}",
                x.nombre_dueno, x.nombre_invitado
            ));
            cambiado = true;
            continue;
        }
        // Quien se ha ido no se queda con el teclado.
        if x.turno_invitado && ahora - x.visto_invitado > ausencia() {
            x.pasar_turno(false, ahora);
            cambiado = true;
        } else if x.aceptada
            && x.cada > 0
            && ahora >= x.cambio
            && aula.conectado_en_navegador(&x.escritorio, x.invitado)?
        {
            x.pasar_turno(!x.turno_invitado, ahora);
            cambiado = true;
        }
        quedan.push(x);
    }
    aula.parejas = quedan;
    if cambiado {
        aula.cambio();
    }
    Ok(sueltos)
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET, ["escritorios", id, "copiloto"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(candidatos(c))).en_persona()
        }
        (&Method::POST, ["escritorios", id, "copiloto"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(invitar(c))).en_persona()
        }
        (
            &Method::POST,
            [
                "copiloto",
                id,
                "aceptar" | "salir" | "pedir" | "ceder" | "recuperar" | "ritmo" | "cortar",
            ],
        ) if !id.is_empty() => Ruta::nueva(Rol::Alumno, |c| resolver(orden(c))).en_persona(),
        (&Method::POST, ["despliegues", id, "copiloto"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(permitir(c)))
        }
        _ => return None,
    })
}

/// El suyo y que puede ver: de otro modo, como si no existiera.
fn propio(c: &Contexto<'_>) -> Res<String> {
    let id = c.camino[1];
    aula::puede(c, id, false)?;
    if !es_suyo(c, id)? || c.persona.rol != Rol::Alumno {
        return falta("Ese escritorio no existe.");
    }
    Ok(id.into())
}

fn candidatos(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = propio(c)?;
    let motivo = motivo(c.bd, c.aula, &id)?;
    let l = if motivo.is_some() {
        vec![]
    } else {
        filas(
            c.bd,
            &format!(
                "{COMPANEROS} AND NOT EXISTS(SELECT 1 FROM examen_puestos WHERE persona=b.id AND fase<>'hecho') ORDER BY b.nombre"
            ),
            [c.persona.id],
        )?
    };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"motivo":motivo,"companeros":l}),
        None,
    ))
}

fn ritmo(v: &Value) -> Res<u64> {
    match v.as_u64() {
        Some(n) if CADA.contains(&n) => Ok(n),
        None if v.is_null() => Ok(0),
        _ => mal("Elige cada cuánto cambia el turno."),
    }
}

fn invitar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = propio(c)?;
    let cada = ritmo(&c.datos["cada"])?;
    if let Some(m) = motivo(c.bd, c.aula, &id)? {
        return conflicto(m.into());
    }
    let yo = c.persona.id;
    let Some(otro) = c.datos["persona"].as_i64() else {
        return mal("Elige a quién invitar.");
    };
    if !companeros(c.bd, yo, otro)? {
        return falta("Esa persona no está en tu clase.");
    }
    if en_examen(c.bd, &id, yo, otro)? {
        return conflicto("Durante un examen no hay copiloto.".into());
    }
    if c.aula.parejas.iter().any(|x| x.escritorio == id) {
        return conflicto("Ya has invitado a alguien. Córtalo antes.".into());
    }
    // Quien invita está delante: así se ve siempre quién entra.
    if !c.aula.conectado_en_navegador(&id, yo)? {
        return conflicto("Abre antes la pantalla de tu escritorio.".into());
    }
    let nombre = |i: i64| -> Res<String> {
        Ok(c.bd.query_row("SELECT nombre FROM personas WHERE id=?", [i], |f| f.get(0))?)
    };
    let pareja = Pareja {
        id: format!("{:016x}", rand::random::<u64>()),
        nombre_dueno: nombre(yo)?,
        nombre_invitado: nombre(otro)?,
        escritorio: id,
        dueno: yo,
        invitado: otro,
        huella_dueno: c.huella.into(),
        huella_invitado: String::new(),
        aceptada: false,
        turno_invitado: false,
        pide: false,
        cada,
        cambio: 0.,
        desde: c.ahora,
        visto_dueno: c.ahora,
        visto_invitado: c.ahora,
    };
    let que = format!("Invita a {} como copiloto", pareja.nombre_invitado);
    c.aula.parejas.push(pareja);
    c.aula.cambio();
    Ok(Cambio::bien(&que))
}

fn hecho(registro: Option<String>) -> Res<Cambio> {
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), registro))
}

/// Para quien no es el dueño ni el copiloto: solo cortar, y solo si gobierna el despliegue.
fn docente_corta(c: &mut Contexto<'_>, n: usize) -> Res<Cambio> {
    let x = &c.aula.parejas[n];
    let despliegue: Option<String> =
        c.bd.query_row(
            "SELECT despliegue FROM escritorios WHERE id=?",
            [&x.escritorio],
            |f| f.get(0),
        )
        .optional()?
        .flatten();
    if c.camino[2] != "cortar" || !c.persona.al_menos(Rol::Docente) {
        return falta(YA_NO);
    }
    el_despliegue(c.bd, c.persona, despliegue.as_deref().unwrap_or(""))?;
    let x = c.aula.parejas.remove(n);
    c.aula.cambio();
    hecho(Some(format!(
        "Corta el copiloto de {} con {}",
        x.nombre_dueno, x.nombre_invitado
    )))
}

fn orden(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (id, que, yo, ahora) = (c.camino[1], c.camino[2], c.persona.id, c.ahora);
    let Some(n) = c.aula.parejas.iter().position(|x| x.id == id) else {
        return falta(YA_NO);
    };
    let mut x = c.aula.parejas[n].clone();
    let dueno = x.dueno == yo;
    if !dueno && x.invitado != yo {
        return docente_corta(c, n);
    }
    let registro = match que {
        "cortar" | "salir" if dueno || que == "salir" => {
            c.aula.parejas.remove(n);
            c.aula.cambio();
            return hecho(Some(if dueno {
                format!("Corta a su copiloto, {}", x.nombre_invitado)
            } else {
                format!("Deja de ser copiloto de {}", x.nombre_dueno)
            }));
        }
        "aceptar" if !dueno => {
            x.huella_invitado = c.huella.into();
            x.aceptada = true;
            x.visto_invitado = ahora;
            x.pasar_turno(false, ahora);
            if let Some(m) = fin(c.bd, c.aula, &x, ahora)? {
                return conflicto(m.into());
            }
            Some(format!("Acepta ser copiloto de {}", x.nombre_dueno))
        }
        "aceptar" => return prohibido("La invitación la contesta la otra persona."),
        _ if !x.aceptada => return conflicto("Todavía no ha aceptado.".into()),
        "pedir" => {
            x.pide = x.turno_invitado == dueno;
            None
        }
        "ceder" => {
            if x.turno_invitado == dueno {
                return conflicto("No tienes tú el teclado.".into());
            }
            x.pasar_turno(dueno, ahora);
            None
        }
        "recuperar" if dueno => {
            x.cada = 0;
            x.pasar_turno(false, ahora);
            None
        }
        "ritmo" if dueno => {
            x.cada = ritmo(&c.datos["cada"])?;
            x.cambio = ahora + x.cada as f64 * minuto();
            None
        }
        _ => return prohibido("Eso lo decide quien te ha invitado."),
    };
    c.aula.parejas[n] = x;
    c.aula.cambio();
    hecho(registro)
}

fn permitir(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.camino[1];
    let nombre = el_despliegue(c.bd, c.persona, id)?;
    let Some(si) = c.datos["permitir"].as_bool() else {
        return mal("Di si se permite.");
    };
    if si {
        c.bd.execute("INSERT OR IGNORE INTO copiloto_despliegues VALUES(?)", [id])?;
    } else {
        c.bd.execute("DELETE FROM copiloto_despliegues WHERE despliegue=?", [id])?;
        // En el acto, sin esperar al repaso.
        let suyos: std::collections::HashSet<String> =
            c.bd.prepare("SELECT id FROM escritorios WHERE despliegue=?")?
                .query_map([id], |f| f.get(0))?
                .collect::<rusqlite::Result<_>>()?;
        c.aula.parejas.retain(|x| !suyos.contains(&x.escritorio));
    }
    c.aula.cambio();
    hecho(Some(format!(
        "{} el copiloto en «{nombre}»",
        if si { "Permite" } else { "Quita" }
    )))
}
