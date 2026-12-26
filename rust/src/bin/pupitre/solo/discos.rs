//! Se prepara otra capa antes de cambiar la referencia del escritorio.
use super::{
    central::{Encargo, Nuevo, Que},
    *,
};
use discos_segundo::{self as segundo, Segundo};
use personas::{conflicto, mal};
use rusqlite::{OptionalExtension, Transaction};
use sesion::consultas::filas;

/// Por debajo de esto no se amplía nada: sin sitio, las máquinas encendidas se quedan congeladas.
pub(super) const CALLADO: &str =
    "El escritorio no ha respondido. Inténtalo de nuevo en un momento.";

pub(super) fn clave() -> String {
    format!("{:012x}", rand::random::<u64>() >> 16)
}

fn ver(c: &Contexto<'_>, id: &str, estado: &str) -> Result<Cambio, Error> {
    let puntos = filas(
        c.bd,
        "SELECT id,nombre,creado,tipo,caduca,p.volumen,s.volumen volumen2,s.gb segundo,(?1 OR quien IS NULL OR quien=?2) mio
        FROM puntos p LEFT JOIN puntos_disco2 s ON s.punto=p.id WHERE escritorio=?3 ORDER BY creado DESC",
        params![c.persona.rol != Rol::Alumno, c.persona.id, id],
    )?;
    // Los de otro servidor se miden con lo último que dijo su nodo.
    let nodo = nodos::de(c.bd, id)?;
    let suyos = nodo.and_then(|n| c.motor.red().map(|r| r.vista(n).medidas));
    let discos = c.motor.inventario()?;
    let ocupa = |v: &str| match &suyos {
        Some(m) => m.get(v).map(|x| x.1),
        None => discos.get(v).map(|d| d.medida.ocupado),
    };
    let actual = segundo::actual(c.bd, id)?.gb;
    let mide = |v: Option<Value>| {
        v.as_ref()
            .and_then(Value::as_str)
            .and_then(&ocupa)
            .unwrap_or(0)
    };
    let puntos: Vec<_> = puntos
        .into_iter()
        .map(|mut p| {
            p["mio"] = json!(p["mio"] == 1);
            let mut quita = |k| p.as_object_mut().and_then(|p| p.remove(k));
            let ocupado = mide(quita("volumen")) + mide(quita("volumen2"));
            p["ocupado"] = json!(ocupado);
            // Solo se dice cuando hay algún segundo disco del que hablar.
            if p["segundo"].as_i64().is_none_or(|n| n == 0 && actual == 0)
                && let Some(p) = p.as_object_mut()
            {
                p.remove("segundo");
            }
            p
        })
        .collect();
    let (aviso, auto, volumen): (String, Option<String>, String) = c.bd.query_row(
        "SELECT aviso,puntos_auto,volumen FROM escritorios WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    let (capacidad, ocupado) = match &suyos {
        Some(m) => m.get(&volumen).copied().unwrap_or_default(),
        None => {
            let m = c.motor.medida(&volumen)?;
            (m.capacidad, m.ocupado)
        }
    };
    let aj = sesion::ajuste(c.bd, "puntos")?;
    let mut res = json!({"ocupado":ocupado,"capacidad":capacidad,"puntos":puntos,"maximo":aj["maximo"].as_u64().unwrap_or(5),"estado":estado,"aviso":aviso,"auto":auto,
        "auto_general":aj["auto"].as_str().unwrap_or(""),"disco_maximo":sesion::ajuste(c.bd,"disco_maximo")?.as_u64().unwrap_or(200)});
    if actual > 0 {
        res["segundo"] = json!(actual);
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

/// Discos que se copian o se leen sin retener el portal: la limpieza no los toca.
#[derive(Clone, Default)]
pub(super) struct EnObra(Arc<Mutex<std::collections::BTreeMap<String, usize>>>);
/// Al soltarse, los discos dejan de estar en obra.
pub(super) struct Reserva(EnObra, Vec<String>);
impl EnObra {
    fn lista(&self) -> std::sync::MutexGuard<'_, std::collections::BTreeMap<String, usize>> {
        self.0
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
    pub(super) fn reservar(&self, discos: impl IntoIterator<Item = String>) -> Reserva {
        let discos = discos.into_iter().collect::<Vec<_>>();
        let mut l = self.lista();
        for d in &discos {
            *l.entry(d.clone()).or_default() += 1;
        }
        drop(l);
        Reserva(self.clone(), discos)
    }
    pub(super) fn tiene(&self, disco: &str) -> bool {
        self.lista().contains_key(disco)
    }
}
impl Drop for Reserva {
    fn drop(&mut self) {
        let mut l = self.0.lista();
        for d in &self.1 {
            if let Some(n) = l.get_mut(d) {
                *n -= 1;
                if *n == 0 {
                    l.remove(d);
                }
            }
        }
    }
}

pub(super) fn parar(
    bd: &Connection,
    m: &mut dyn Motor,
    id: &str,
    ahora: f64,
    forzar: bool,
) -> Result<(), Error> {
    let uuid: String = bd.query_row("SELECT uuid FROM escritorios WHERE id=?", [id], |r| {
        r.get(0)
    })?;
    if forzar {
        m.forzar(&uuid)?
    } else {
        m.apagar(&uuid)?
    }
    if m.en_marcha()?.contains(&uuid) {
        return Err("El escritorio no se ha parado a tiempo.".into());
    }
    bd.execute(
        "UPDATE usos SET abierto=0,hasta=? WHERE escritorio=? AND abierto=1",
        params![ahora, id],
    )?;
    bd.execute(
        "UPDATE escritorios SET estado='apagado',aviso='',encendido=NULL WHERE id=?",
        [id],
    )?;
    enchufes::soltar(bd, id)?;
    Ok(())
}

pub(super) fn guardar(
    bd: &Connection,
    m: &mut dyn Motor,
    id: &str,
    punto: &Nuevo,
    ahora: f64,
) -> Result<(), Error> {
    let nuevo = format!("{}-{id}-p{}.qcow2", m.prefijo(), punto.id);
    let volumen: String =
        bd.query_row("SELECT volumen FROM escritorios WHERE id=?", [id], |r| {
            r.get(0)
        })?;
    m.copiar_capa(&volumen, &nuevo)?;
    // Con la máquina parada, los dos discos son del mismo instante; se apuntan en la misma transacción.
    let segundo = segundo::actual(bd, id)?;
    let nombre = format!("{}-{id}-p{}-d2.qcow2", m.prefijo(), punto.id);
    let segundo = segundo::copiar(bd, m, &segundo, nombre)?;
    segundo::apuntar(bd, &punto.id, &segundo)?;
    bd.execute(
        "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,quien)
        SELECT ?1,id,?2,?3,?4,?5,version,max(disco,disco_gb),?6 FROM escritorios WHERE id=?7",
        params![
            punto.id,
            punto.nombre,
            nuevo,
            ahora,
            punto.tipo,
            punto.quien,
            id
        ],
    )?;
    Ok(())
}

struct Punto {
    id: String,
    nombre: String,
    volumen: String,
    version: i64,
    disco: i64,
    quien: Option<i64>,
}

fn cambiar(
    bd: &Transaction<'_>,
    m: &mut dyn Motor,
    id: &str,
    punto: Option<&Punto>,
    ahora: f64,
) -> Result<(), Error> {
    let (viejo,generacion,base,version,categoria,tocado,nvram):(String,i64,String,i64,String,bool,String)=bd.query_row(
        "SELECT e.volumen,e.generacion,t.volumen,t.version,p.categoria,coalesce(e.tocado,0)<>0,coalesce(e.nvram,'')
         FROM escritorios e JOIN plantillas t ON t.id=e.plantilla JOIN personas p ON p.id=e.dueno WHERE e.id=?",[id],
        |r|Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?,r.get(4)?,r.get(5)?,r.get(6)?)))?;
    let siguiente = generacion.checked_add(1).ok_or("Generación no válida.")?;
    let nuevo = format!("{}-{id}-g{siguiente}.qcow2", m.prefijo());
    if !m.propio(&nuevo)
        || bd
            .prepare(&format!(
                "SELECT 1 FROM ({}) WHERE volumen=?",
                motor::REFERENCIAS
            ))?
            .exists([&nuevo])?
    {
        return Err("El volumen de destino no está disponible.".into());
    }
    if bd
        .prepare("SELECT 1 FROM sobrantes WHERE volumen=?")?
        .exists([&nuevo])?
    {
        m.borrar_resto(&nuevo)?;
    }
    let motivo = if let Some(p) = punto {
        m.copiar_capa(&p.volumen, &nuevo)?;
        format!("Antes de volver a «{}»", p.nombre)
    } else {
        m.disco_desde(&base, &nuevo)?;
        let gib: i64 = bd.query_row("SELECT disco FROM escritorios WHERE id=?", [id], |r| {
            r.get(0)
        })?;
        if (1..=2048).contains(&gib) && gib * motor::GIB > m.medida(&nuevo)?.capacidad {
            m.ampliar(&nuevo, gib)?;
        }
        "Antes de restaurar".to_owned()
    };
    let h = papelera::horas(bd, &categoria)?;
    // El segundo disco: vuelve con el punto que lo guarda. Sin eso, se queda como está.
    let antes = segundo::actual(bd, id)?;
    let guardado = match punto {
        Some(p) => segundo::de_punto(bd, &p.id)?,
        None => None,
    };
    let hay = segundo::estrenado(m, &antes)?;
    let red = h > 0 && (tocado || guardado.is_some() && hay);
    let para_red = if !red {
        None
    } else if guardado.is_some() {
        // El escritorio deja ese disco: el punto se lo queda, sin copiar nada.
        let volumen = if hay {
            antes.volumen.clone()
        } else {
            String::new()
        };
        Some(Segundo {
            volumen,
            gb: antes.gb,
        })
    } else if !hay || espacio::caben(m, &[&antes.volumen])? {
        let nombre = format!("{}-{id}-g{siguiente}-r2.qcow2", m.prefijo());
        Some(segundo::copiar(bd, m, &antes, nombre)?)
    } else {
        None // sin sitio, el punto de antes se queda sin él: sigue en el escritorio
    };
    if let Some(g) = guardado {
        let mut volumen = String::new();
        if g.gb > 0 {
            volumen = format!("{}-{id}-g{siguiente}-d2.qcow2", m.prefijo());
            segundo::libre(bd, m, &volumen)?;
            if !g.volumen.is_empty() {
                m.copiar_capa(&g.volumen, &volumen)?;
            } // sin estrenar: se crea al iniciar
            bd.execute("DELETE FROM sobrantes WHERE volumen=?", [&volumen])?;
        }
        if para_red.is_none() && !antes.volumen.is_empty() {
            bd.execute(
                "INSERT OR IGNORE INTO sobrantes VALUES(?)",
                [&antes.volumen],
            )?;
        }
        bd.execute(
            "UPDATE escritorios SET disco2=?,disco2_gb=? WHERE id=?",
            params![volumen, g.gb, id],
        )?;
    }
    let conservar = |t: &Transaction<'_>| -> Result<(), Error> {
        let punto = clave();
        if let Some(s) = &para_red {
            segundo::apuntar(t, &punto, s)?;
        }
        t.execute(
            "INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo,version,disco,caduca)
            SELECT ?1,id,?2,volumen,?3,'red',version,max(disco,disco_gb),?4 FROM escritorios WHERE id=?5",
            params![
                punto,
                motivo.chars().take(80).collect::<String>(),
                ahora,
                ahora + 3600. * h as f64,
                id
            ],
        )?;
        Ok(())
    };
    Escritor::cambiar_disco_en(
        bd,
        id,
        &viejo,
        &nuevo,
        siguiente,
        if red { Some(&conservar) } else { None },
    )?;
    if let Some(p) = punto {
        bd.execute(
            "UPDATE escritorios SET version=?1,disco=?2,disco_gb=CASE WHEN disco_gb>0 AND ?2>0 THEN ?2 ELSE disco_gb END,tocado=creado WHERE id=?3",
            params![p.version, p.disco, id],
        )?;
    } else {
        bd.execute(
            "UPDATE escritorios SET version=?,tocado=NULL WHERE id=?",
            params![version, id],
        )?;
        if !nvram.is_empty() {
            let vars = format!("{}-{id}-{}-vars.fd", m.prefijo(), &clave()[..8]);
            if !m.propio(&vars) || m.existe_disco(&vars)? {
                return Err("Nombre de variables UEFI no disponible.".into());
            }
            bd.execute(
                "UPDATE escritorios SET nvram=? WHERE id=?",
                params![vars, id],
            )?;
            bd.execute("INSERT OR IGNORE INTO sobrantes SELECT ?1 WHERE NOT EXISTS(SELECT 1 FROM plantillas WHERE nvram=?1 UNION ALL SELECT 1 FROM escritorios WHERE nvram=?1)",[nvram])?;
        }
    }
    Ok(())
}

/// Con el motor real, el disco se cambia en segundo plano. El estado dice qué falta aunque el portal se caiga.
fn encargar(
    c: &mut Contexto<'_>,
    estado: &str,
    que: Que,
    encender: bool,
    (codigo, mensaje): (StatusCode, String),
) -> Result<Cambio, Error> {
    let id = c.camino[1];
    c.bd.execute(
        "UPDATE escritorios SET estado=?,aviso='' WHERE id=?",
        [estado, id],
    )?;
    c.motor.encargar(id, Encargo { que, encender });
    Ok(Cambio::json(codigo, json!({"ok":true}), Some(mensaje)))
}
/// Lo para y le pone el disco de un punto o el de su plantilla.
pub(super) fn restaurar(
    bd: &Transaction<'_>,
    m: &mut dyn Motor,
    id: &str,
    punto: Option<&str>,
    ahora: f64,
) -> Result<(), Error> {
    parar(bd, m, id, ahora, punto.is_none())?;
    let p = punto.map(|x| bd.query_row(PUNTO, [x, id], leer_punto));
    cambiar(bd, m, id, p.transpose()?.as_ref(), ahora)
}
const PUNTO: &str =
    "SELECT nombre,volumen,version,disco,quien,id FROM puntos WHERE id=? AND escritorio=?";
fn leer_punto(r: &rusqlite::Row<'_>) -> rusqlite::Result<Punto> {
    Ok(Punto {
        nombre: r.get(0)?,
        volumen: r.get(1)?,
        version: r.get(2)?,
        disco: r.get(3)?,
        quien: r.get(4)?,
        id: r.get(5)?,
    })
}

pub(super) fn gestionar(
    c: &mut Contexto<'_>,
    estado: &str,
    nombre: &str,
    usuario: &str,
) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let bd = c.bd;
    // El disco de este escritorio puede estar en otro servidor. También llegan aquí el asistente, los despliegues y las
    // órdenes a un grupo: allí solo vale lo que su hilo sabe cumplir.
    let nodo = nodos::de(bd, id)?;
    if nodo.is_some()
        && !matches!(
            c.camino,
            ["escritorios", _, "restaurar"]
                | ["discos", _]
                | ["discos", _, "automaticos"]
                | ["discos", _, "puntos", ..]
        )
    {
        return Ok(personas::conflicto(nodos::AUN_NO));
    }
    let vivo = !matches!(estado, "apagado" | "error");
    if matches!(c.camino, ["discos", _, "puntos" | "automaticos"])
        && permisos_alumnado::sin_puntos(c, id)?
    {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Tu docente no permite guardar puntos en este escritorio.",
        ));
    }
    let (codigo, mensaje) = match c.camino {
        ["discos", _] => return ver(c, id, estado),
        ["discos", _, "ampliar"] => return ampliar(c, estado, nombre, usuario),
        ["discos", _, "liberar"] => return liberar(c, estado),
        ["discos", _, "automaticos"] => {
            let cada = &c.datos["cada"];
            if !cada.is_null() && !matches!(cada.as_str(), Some("" | "dia" | "semana")) {
                return Ok(mal("Elige cada cuánto se guardan."));
            }
            bd.execute(
                "UPDATE escritorios SET puntos_auto=? WHERE id=?",
                params![cada.as_str(), id],
            )?;
            return Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None));
        }
        ["discos", _, "puntos"] => {
            let titulo = match claves::texto(c.datos, "nombre", "el nombre del punto", 60) {
                Ok(s) => s,
                Err(m) => return Ok(mal(&m)),
            };
            if let Some(f) = escritorios::ocupado(estado) {
                return Ok(f);
            }
            if vivo && c.datos["parar"] != true {
                return Ok(conflicto("Para el escritorio antes de guardar un punto."));
            }
            let max = sesion::ajuste(bd, "puntos")?["maximo"]
                .as_i64()
                .unwrap_or(5);
            if max == 0 {
                return Ok(conflicto("Los puntos de recuperación están desactivados."));
            }
            if bd.query_row(
                "SELECT count(*) FROM puntos WHERE escritorio=? AND tipo='mano'",
                [id],
                |r| r.get::<_, i64>(0),
            )? >= max
            {
                return Ok(conflicto(&format!(
                    "Ya hay {max} puntos guardados. Borra uno antes."
                )));
            }
            let mensaje = format!("Guarda el punto «{titulo}» de «{nombre}» de {usuario}");
            let punto = Nuevo {
                id: clave(),
                nombre: titulo,
                quien: Some(c.persona.id),
                tipo: "mano",
            };
            if let Some(n) = nodo {
                return nodos::ordenes::guardar(c, n, vivo, punto, mensaje);
            }
            let actual: String =
                bd.query_row("SELECT volumen FROM escritorios WHERE id=?", [id], |r| {
                    r.get(0)
                })?;
            if !espacio::caben(c.motor, &[&actual, &con_segundo(bd, c.motor, id)?])? {
                return Ok(conflicto(espacio::NO_QUEDA));
            }
            if c.motor.tarda() {
                return encargar(
                    c,
                    "copiando",
                    Que::Guardar(punto),
                    vivo,
                    (StatusCode::ACCEPTED, mensaje),
                );
            }
            paradas::pedir(bd, id, "copia", None, "")?;
            parar(bd, c.motor, id, c.ahora, false)?;
            guardar(bd, c.motor, id, &punto, c.ahora)?;
            (StatusCode::ACCEPTED, mensaje)
        }
        ["discos", _, "puntos", pid, ..] => {
            let Some(p) = bd
                .query_row(PUNTO, params![pid, id], leer_punto)
                .optional()?
            else {
                return Ok(Cambio::fallo(
                    StatusCode::NOT_FOUND,
                    "Ese punto ya no existe.",
                ));
            };
            if c.camino.len() == 4 {
                if c.persona.rol == Rol::Alumno && p.quien.is_some_and(|q| q != c.persona.id) {
                    return Ok(Cambio::fallo(
                        StatusCode::FORBIDDEN,
                        "Ese punto lo guardó tu docente. Solo se puede borrar desde su cuenta.",
                    ));
                }
                if let Some(f) = escritorios::ocupado(estado) {
                    return Ok(f);
                }
                soltar(bd, pid)?;
                return Ok(Cambio::bien(&format!(
                    "Borra el punto «{}» de «{nombre}» de {usuario}",
                    p.nombre
                )));
            }
            if let Some(f) = escritorios::ocupado(estado) {
                return Ok(f);
            }
            if let Some(n) = nodo {
                let mensaje = format!("Devuelve «{nombre}» de {usuario} al punto «{}»", p.nombre);
                return nodos::ordenes::volver(c, n, vivo, &p.id, &p.volumen, mensaje);
            }
            let guardado = segundo::de_punto(bd, &p.id)?.unwrap_or_default();
            if !espacio::caben(c.motor, &[&p.volumen, &guardado.volumen])? {
                return Ok(conflicto(espacio::NO_QUEDA));
            }
            // Si vuelve un disco que se quitó o más grande, cuenta como una ampliación.
            let mas = guardado.gb - segundo::actual(bd, id)?.gb;
            if mas > 0
                && let Some(f) = cupo(c, id, mas)?
            {
                return Ok(f);
            }
            let mensaje = format!("Devuelve «{nombre}» de {usuario} al punto «{}»", p.nombre);
            if c.motor.tarda() {
                let que = Que::Volver((*pid).into());
                return encargar(c, "copiando", que, vivo, (StatusCode::ACCEPTED, mensaje));
            }
            paradas::pedir(bd, id, "copia", None, "")?;
            parar(bd, c.motor, id, c.ahora, false)?;
            cambiar(bd, c.motor, id, Some(&p), c.ahora)?;
            (StatusCode::ACCEPTED, mensaje)
        }
        _ => {
            if let Some(f) = escritorios::ocupado(estado) {
                return Ok(f);
            }
            if bd
                .prepare("SELECT 1 FROM escritorios WHERE id=? AND plantilla='sin-plantilla'")?
                .exists([id])?
            {
                return Ok(conflicto(
                    "Este escritorio no sale de una plantilla: no hay nada a lo que volver.",
                ));
            }
            if bd
                .prepare("SELECT 1 FROM escritorios e JOIN plantillas t ON t.id=e.plantilla WHERE e.id=? AND t.estado='papelera'")?
                .exists([id])?
            {
                return Ok(conflicto(
                    "Su plantilla está en la papelera. Restáurala antes.",
                ));
            }
            let mensaje = format!("Restaura «{nombre}» de {usuario}");
            if let Some(n) = nodo {
                let encender = vivo && estado != "apagando";
                return nodos::ordenes::restaurar(c, n, vivo, encender, mensaje);
            }
            if c.motor.tarda() {
                let encender = vivo && estado != "apagando";
                let sale = (StatusCode::OK, mensaje);
                return encargar(c, "restaurando", Que::Estado, encender, sale);
            }
            paradas::pedir(bd, id, "restauracion", None, "")?;
            parar(bd, c.motor, id, c.ahora, true)?;
            cambiar(bd, c.motor, id, None, c.ahora)?;
            (StatusCode::OK, mensaje)
        }
    };
    if vivo && (estado != "apagando" || codigo == StatusCode::ACCEPTED) {
        escritorios::intentar(c, id)?;
    }
    Ok(Cambio::json(codigo, json!({"ok":true}), Some(mensaje)))
}

fn soltar(bd: &Connection, pid: &str) -> Result<(), Error> {
    bd.execute(
        "INSERT OR IGNORE INTO sobrantes SELECT volumen FROM puntos WHERE id=?",
        [pid],
    )?;
    bd.execute("DELETE FROM puntos WHERE id=?", [pid])?;
    Ok(())
}

pub(super) fn retomar(bd: &mut Escritor, m: &mut Central, ahora: f64) -> Result<(), Error> {
    bd.a_la_vez(|t|{
        // Lo de otros servidores lo retoma su hilo.
        let aqui = nodos::AQUI;
        t.execute(&format!("DELETE FROM enchufes WHERE escritorio IN(SELECT id FROM escritorios WHERE estado='copiando' AND {aqui})"),[])?;
        t.execute(&format!("UPDATE escritorios SET estado='apagado',encendido=NULL,aviso='Se interrumpió la copia del disco. No se ha perdido nada: mira sus puntos de recuperación.' WHERE estado='copiando' AND {aqui}"),[])?;
        Ok(())
    })?;
    reintentar(bd, m, ahora)
}

pub(super) fn reintentar(bd: &mut Escritor, m: &mut Central, ahora: f64) -> Result<(), Error> {
    if m.tarda() {
        return Ok(()); // lo hacen las faenas
    }
    let ids =
        // Los de otros servidores los restaura su hilo.
        bd.0.prepare(&format!(
            "SELECT id FROM escritorios WHERE estado='restaurando' AND {}",
            nodos::AQUI
        ))?
            .query_map([], |r| r.get(0))?
            .collect::<rusqlite::Result<Vec<String>>>()?;
    for id in ids {
        let mut copia = m.clone();
        if bd
            .a_la_vez(|t| {
                parar(t, &mut copia, &id, ahora, true)?;
                cambiar(t, &mut copia, &id, None, ahora)
            })
            .is_ok()
        {
            *m = copia
        } else {
            bd.a_la_vez(|t|{
                t.execute("UPDATE escritorios SET aviso='No se ha podido restaurar. Se volverá a intentar.' WHERE id=?",[&id])?;
                Ok(())
            })?;
        }
    }
    Ok(())
}

pub(super) fn revisar(bd: &mut Escritor, m: &mut Central, ahora: f64) -> Result<(), Error> {
    let mut copia = m.clone();
    bd.a_la_vez(|t|{
        let ids=t.prepare("SELECT id FROM (SELECT id,tipo,caduca,row_number() OVER(PARTITION BY escritorio,tipo ORDER BY creado DESC,rowid DESC) n FROM puntos WHERE tipo IN('auto','red'))
            WHERE caduca<=? OR n>CASE tipo WHEN 'auto' THEN 3 ELSE 2 END")?.query_map([ahora],|r|r.get(0))?.collect::<rusqlite::Result<Vec<String>>>()?;
        for id in ids{soltar(t,&id)?}
        let aj=sesion::ajuste(t,"puntos")?;
        let auto=aj["auto"].as_str().unwrap_or("");
        let id=toca_automatico(t,auto,ahora,None)?;
        // Sin sitio, ya se guardará.
        if let Some(id)=id.filter(|_|!espacio::lleno(&copia).unwrap_or(true)){
            let punto=Nuevo{id:clave(),nombre:"Automático".into(),quien:None,tipo:"auto"};
            if copia.tarda(){
                t.execute("UPDATE escritorios SET estado='copiando',aviso='' WHERE id=?",[&id])?;
                copia.encargar(&id,Encargo{que:Que::Guardar(punto),encender:false});
            }else{guardar(t,&mut copia,&id,&punto,ahora)?}
        }
        Ok(())
    })?;
    *m = copia;
    Ok(())
}

/// El escritorio parado que lleva más esperando su punto automático, del principal o de ese nodo.
pub(super) fn toca_automatico(
    bd: &Connection,
    general: &str,
    ahora: f64,
    nodo: Option<i64>,
) -> Result<Option<String>, Error> {
    Ok(bd.query_row("SELECT id FROM (SELECT e.id,e.tocado,coalesce(e.puntos_auto,?1) cada,coalesce((SELECT max(creado) FROM puntos WHERE escritorio=e.id AND tipo<>'red'),0) ultimo
        FROM escritorios e WHERE estado='apagado' AND tocado IS NOT NULL AND NOT EXISTS(SELECT 1 FROM examen_puestos WHERE escritorio=e.id AND fase<>'hecho')
        AND (SELECT nodo FROM nodo_escritorios WHERE escritorio=e.id) IS ?3)
        WHERE tocado>ultimo AND ?2-ultimo>CASE cada WHEN 'dia' THEN 72000 WHEN 'semana' THEN 561600 END ORDER BY tocado LIMIT 1",params![general,ahora,nodo],|r|r.get(0)).optional()?)
}

#[cfg(test)]
pub(super) fn restaurar_prueba(
    bd: &Transaction<'_>,
    m: &mut dyn Motor,
    volver: bool,
) -> Result<(), Error> {
    parar(bd, m, "e", 20., true)?;
    let punto = if volver {
        Some(bd.query_row("SELECT nombre,volumen,version,disco,quien,id FROM puntos WHERE tipo='red' AND escritorio='e'",[],leer_punto)?)
    } else {
        None
    };
    cambiar(bd, m, "e", punto.as_ref(), 20.)
}

fn ampliar(
    c: &mut Contexto<'_>,
    estado: &str,
    nombre: &str,
    usuario: &str,
) -> Result<Cambio, Error> {
    let id = c.camino[1];
    let tope = sesion::ajuste(c.bd, "disco_maximo")?
        .as_i64()
        .unwrap_or(200);
    let Some(gib) = c.datos["gib"].as_i64().filter(|n| (1..=tope).contains(n)) else {
        return Ok(mal(&format!("El disco puede llegar hasta {tope} GB.")));
    };
    if let Some(f) = escritorios::ocupado(estado) {
        return Ok(f);
    }
    if !matches!(estado, "apagado" | "error") {
        return Ok(conflicto("Para el escritorio antes de ampliar su disco."));
    }
    let (volumen, anterior): (String, i64) = c.bd.query_row(
        "SELECT volumen,max(disco,disco_gb) FROM escritorios WHERE id=?",
        [id],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    let actual = c.motor.medida(&volumen)?.capacidad;
    let destino = gib.checked_mul(motor::GIB).ok_or("Tamaño no válido.")?;
    // Si falló la transacción tras ampliar, el disco ya mide lo solicitado.
    // Una plantilla sin ampliaciones no cuenta para la cuota.
    let pendiente = if destino != actual || gib <= anterior {
        false
    } else if anterior > 0 {
        true
    } else {
        let base: String = c.bd.query_row(
            "SELECT p.volumen FROM escritorios e JOIN plantillas p ON e.plantilla=p.id WHERE e.id=?",
            [id],
            |r| r.get(0),
        )?;
        // El que se soltó de una plantilla ya eliminada no tiene con qué compararse.
        base != "ninguno" && c.motor.medida(&base)?.capacidad < actual
    };
    if destino <= actual && !pendiente {
        return Ok(mal(&format!(
            "El disco ya tiene {} GB. Solo se puede hacer más grande.",
            actual / motor::GIB
        )));
    }
    if !pendiente && espacio::lleno_en(c.motor, &volumen)? {
        return Ok(conflicto("No queda sitio en el servidor."));
    }
    if let Some(f) = cupo(c, id, gib - anterior)? {
        return Ok(f);
    }
    if !c.motor.propio(&volumen)
        || c.bd.query_row(
            &format!(
                "SELECT count(*) FROM ({}) WHERE volumen=?",
                motor::REFERENCIAS
            ),
            [&volumen],
            |r| r.get::<_, i64>(0),
        )? != 1
    {
        return Ok(conflicto("El disco tiene otras referencias."));
    }
    if !pendiente {
        c.motor.ampliar(&volumen, gib)?;
    }
    c.bd.execute("UPDATE escritorios SET disco=?1,disco_gb=CASE disco_gb WHEN 0 THEN 0 ELSE ?1 END WHERE id=?2",params![gib,id])?;
    Ok(Cambio::bien(&format!(
        "Amplía el disco de «{nombre}» de {usuario} a {gib} GB"
    )))
}

/// El motivo por el que su dueño no puede tener `mas` GB de disco.
fn cupo(c: &mut Contexto<'_>, id: &str, mas: i64) -> Result<Option<Cambio>, Error> {
    let (propio,dueno,rol,categoria,grupo,persona):(bool,i64,String,String,String,String)=c.bd.query_row(
        "SELECT e.creador IS e.dueno,p.id,p.rol,p.categoria,p.grupo,p.nombre FROM escritorios e JOIN personas p ON e.dueno=p.id WHERE e.id=?",[id],
        |r|Ok((r.get(0)?,r.get(1)?,r.get(2)?,r.get(3)?,r.get(4)?,r.get(5)?)))?;
    let p = Persona {
        id: dueno,
        categoria,
        rol: serde_json::from_value(json!(rol))?,
    };
    crear::limites(
        c,
        &p,
        &grupo,
        &persona,
        mas,
        propio,
        crear::Alta::Ampliacion,
    )
}

/// El segundo disco, si ya tiene archivo.
fn con_segundo(bd: &Connection, m: &dyn Motor, id: &str) -> Result<String, Error> {
    let s = segundo::actual(bd, id)?;
    Ok(if segundo::estrenado(m, &s)? {
        s.volumen
    } else {
        String::new()
    })
}

fn liberar(c: &mut Contexto<'_>, estado: &str) -> Result<Cambio, Error> {
    if estado != "listo" {
        return Ok(conflicto(
            "Inicia el escritorio: es él quien dice qué espacio ya no usa.",
        ));
    }
    let (uuid, volumen, windows): (String, String, bool) = c.bd.query_row(
        "SELECT uuid,volumen,coalesce(so,'') LIKE 'win%' FROM escritorios WHERE id=?",
        [c.camino[1]],
        |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
    )?;
    let antes = c.motor.medida(&volumen)?.ocupado;
    let bien = c.motor.liberar(&uuid, &volumen, windows);
    if !bien.unwrap_or(false) {
        return Ok(conflicto(CALLADO));
    }
    let liberado = (antes - c.motor.medida(&volumen)?.ocupado).max(0);
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"liberado":liberado}),
        None,
    ))
}
