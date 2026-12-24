//! Cambios en un escritorio que ya existe, y a quién pertenece.
use super::*;
use recursos::{Fallo, Res, mal, resolver};
use sesion::consultas::{cuota_guardada, cuota_personal, filas, uso_cuota};

pub(in crate::solo) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::POST, ["equipos", id]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(editar(c)))
        }
        (&Method::POST, ["equipos", id, "dueno"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Docente, |c| resolver(pasar_a(c)))
        }
        (&Method::GET | &Method::HEAD, ["equipos", id, "xml"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Admin, |c| resolver(ver_xml(c)))
        }
        _ => return None,
    })
}

/// El escritorio, si esa persona puede cambiarlo.
pub(super) fn editable(c: &Contexto<'_>, uso: Uso) -> Res<aula::Escritorio> {
    let e = aula::usar(c, c.camino[1], uso)?;
    let creador: Option<i64> =
        c.bd.query_row("SELECT creador FROM escritorios WHERE id=?", [&e.id], |f| {
            f.get(0)
        })?;
    if c.persona.rol == Rol::Alumno && creador != Some(c.persona.id) {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Este escritorio te lo ha dado tu docente: solo se puede cambiar desde su cuenta."
                .into(),
        ));
    }
    Ok(e)
}
fn libre(e: &aula::Escritorio) -> Res<()> {
    // Lo guardado al suspender es de la máquina y el disco que tenía.
    if matches!(e.estado.as_str(), "suspendiendo" | "suspendido") {
        return Err(Fallo::Hecho(personas::conflicto(
            crate::solo::suspender::SUSPENDIDO,
        )));
    }
    escritorios::ocupado(&e.estado).map_or(Ok(()), |f| Err(Fallo::Hecho(f)))
}
fn fila(c: &Contexto<'_>, id: &str) -> Res<Value> {
    Ok(filas(c.bd, "SELECT * FROM escritorios WHERE id=?", [id])?
        .pop()
        .ok_or("Falta el escritorio.")
        .map_err(Error::from)?)
}

pub(super) fn plazo(d: &Value, k: &str) -> Res<i64> {
    match d[k].as_i64() {
        Some(n @ (0 | 10..=10080)) => Ok(n),
        _ => mal("El tiempo de apagado va de 10 minutos a 7 días. Pon 0 para no usarlo."),
    }
}

/// Igual que «==» de Python: 1, 1.0 y verdadero son lo mismo.
fn mismo(a: &Value, b: &Value) -> bool {
    let n = |v: &Value| v.as_f64().or(v.as_bool().map(|b| f64::from(u8::from(b))));
    match (a, b) {
        (Value::Array(a), Value::Array(b)) => {
            a.len() == b.len() && a.iter().zip(b).all(|(a, b)| mismo(a, b))
        }
        _ => a == b || n(a).is_some() && n(a) == n(b),
    }
}

fn elegir_medios(c: &Contexto<'_>, pedidos: &Value, ya: &[Value]) -> Res<Vec<String>> {
    let cuantos = "Se pueden conectar hasta 4 medios distintos.";
    let Some(l) = pedidos.as_array().filter(|l| l.len() <= 4) else {
        return mal(cuantos);
    };
    if l.iter().enumerate().any(|(i, x)| l[..i].contains(x)) {
        return mal(cuantos);
    }
    let (mut ids, mut disquetes) = (vec![], 0);
    for x in l {
        let id = x.as_str().unwrap_or("");
        let m: Option<(Option<i64>, String, String)> =
            c.bd.query_row(
                "SELECT dueno,tipo,estado FROM medios WHERE id=?",
                [id],
                |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
            )
            .optional()?;
        let Some((dueno, tipo, estado)) = m else {
            return mal("Elige un medio disponible.");
        };
        if !ya.contains(x)
            && !(estado == "listo"
                && (medios::gobierna(c, dueno)?
                    || c.persona.accesible(c.bd, "medio", id, dueno)?))
        {
            return mal("Elige un medio disponible.");
        }
        disquetes += i32::from(tipo == "disquete");
        ids.push(id.to_owned());
    }
    if disquetes > 2 {
        return mal("Se pueden conectar dos disquetes como mucho.");
    }
    Ok(ids)
}

fn editar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = editable(c, Uso::Cambiar)?;
    let (d, bd, id) = (c.datos, c.bd, x.id.as_str());
    libre(&x)?;
    let e = fila(c, id)?;
    let quieto = matches!(x.estado.as_str(), "apagado" | "error");
    // Aparte de los demás campos: solo lo tiene esta versión.
    if let Some(v) = d.get("suspender_inactivo") {
        let sql = if v == true {
            "INSERT OR IGNORE INTO suspender_inactivos VALUES(?)"
        } else {
            "DELETE FROM suspender_inactivos WHERE escritorio=?"
        };
        bd.execute(sql, [id])?;
    }
    // Columna y valor de lo que cambia. Los nombres son siempre los de aquí.
    let mut n: Vec<(&str, Value)> = vec![];
    if d.get("nombre").is_some() {
        let s = claves::texto(d, "nombre", "el nombre del escritorio", 40)?;
        n.push(("nombre", json!(s)));
    }
    if d.get("detalle").is_some() {
        let s = claves::opcional(d, "detalle", "la descripción", 255)?;
        n.push(("detalle", json!(s)));
    }
    for k in ["apagar_tras", "apagar_inactivo"] {
        if d.get(k).is_some() {
            n.push((k, json!(plazo(d, k)?)));
        }
    }
    let marca = |k: &str| {
        let antes = e[k] == 1;
        (antes, d.get(k).map_or(antes, |v| v == true))
    };
    let ((temporal, sera_temporal), (servidor, sera_servidor)) =
        (marca("temporal"), marca("servidor"));
    for (k, v) in [("temporal", sera_temporal), ("servidor", sera_servidor)] {
        if d.get(k).is_some() {
            n.push((k, json!(i64::from(v))));
        }
    }
    if sera_temporal && !temporal && quieto {
        n.push(("encendido", Value::Null)); // cuenta desde el próximo uso: si no, se iría ahora mismo
    }
    if servidor != sera_servidor && !c.persona.al_menos(Rol::Gestor) {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Solo gestión o administración pueden marcar un escritorio como servidor.".into(),
        ));
    }
    if sera_servidor && sera_temporal {
        return mal("Un servidor no puede ser temporal.");
    }
    let ya: Vec<Value> = bd
        .prepare("SELECT medio FROM escritorio_medios WHERE escritorio=? ORDER BY orden")?
        .query_map([id], |f| Ok(json!(f.get::<_, String>(0)?)))?
        .collect::<rusqlite::Result<_>>()?;
    let cambia = |k: &str| {
        let hay = match k {
            "medios" => &json!(ya),
            "disco2" => &e["disco2_gb"],
            _ => &e[k],
        };
        d.get(k).filter(|v| !mismo(v, hay))
    };
    let fisico = [
        "ram",
        "cpu",
        "red",
        "arranque",
        "medios",
        "video",
        "disco_bus",
        "tarjeta_red",
        "disco2",
    ]
    .iter()
    .any(|k| cambia(k).is_some());
    let (mut elegidos, mut mas, mut fuera) = (None, 0, "");
    if fisico {
        if !quieto {
            return recursos::conflicto("Para el escritorio antes de cambiar su hardware.".into());
        }
        let v = |k| cambia(k).unwrap_or(&e[k]);
        if ["ram", "cpu", "red"].iter().any(|k| cambia(k).is_some()) {
            let plantilla = e["plantilla"].as_str().unwrap_or_default();
            if !matches!(
                (v("cpu").as_i64(), v("red").as_str()),
                (Some(1..=4), Some("aislada" | "internet"))
            ) || !v("ram")
                .as_i64()
                .map_or(Ok(false), |r| minimas::vale(bd, plantilla, r))?
            {
                return mal("Revisa la memoria, los procesadores y la red.");
            }
            n.extend(["ram", "cpu", "red"].map(|k| (k, v(k).clone())));
        }
        for (k, opciones, nombre) in OPCIONES {
            if let Some(v) = cambia(k) {
                if !v.as_str().is_some_and(|s| opciones.contains(&s)) {
                    return mal(&format!("Revisa {nombre}."));
                }
                n.push((k, v.clone()));
            }
        }
        if let Some(l) = cambia("medios") {
            elegidos = Some(elegir_medios(c, l, &ya)?);
        }
        if let Some(v) = cambia("disco2") {
            let max = sesion::ajuste(bd, "disco_maximo")?.as_i64().unwrap_or(200);
            let Some(gb) = v.as_i64().filter(|n| (0..=max).contains(n)) else {
                return mal(&format!(
                    "Revisa el tamaño del segundo disco en GB: entre 0 y {max}."
                ));
            };
            let hay = e["disco2"].as_str().unwrap_or("");
            if gb > 0 && !hay.is_empty() {
                return mal(
                    "Ya hay un segundo disco. Quítalo antes de poner otro de distinto tamaño.",
                );
            }
            let nuevo = if gb > 0 {
                let azar = rand::random::<u32>() >> 8;
                format!("{}-{id}-d{azar:06x}.qcow2", c.motor.prefijo()) // se crea al encender
            } else {
                fuera = hay;
                String::new()
            };
            mas = gb;
            n.extend([("disco2_gb", json!(gb)), ("disco2", json!(nuevo))]);
        }
    }
    if fisico || temporal != sera_temporal {
        let q = Quien::leer(bd, x.dueno)?;
        let suyo = e["creador"] == x.dueno;
        if let Some(f) = crear::limites(
            c,
            &q.persona,
            &q.grupo,
            &q.nombre,
            mas,
            suyo,
            crear::Alta::Ampliacion,
        )? {
            return Err(Fallo::Hecho(f));
        }
        if suyo && temporal != sera_temporal {
            q.cambiar_de_cuenta(bd, sera_temporal)?;
        }
    }
    if !fuera.is_empty() {
        bd.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [fuera])?;
    }
    for (k, v) in &n {
        let sql = format!("UPDATE escritorios SET {k}=? WHERE id=?");
        match v {
            Value::Null => bd.execute(&sql, params![None::<i64>, id]),
            Value::String(s) => bd.execute(&sql, params![s, id]),
            _ => bd.execute(&sql, params![v.as_i64(), id]),
        }?;
    }
    if let Some(l) = &elegidos {
        bd.execute("DELETE FROM escritorio_medios WHERE escritorio=?", [id])?;
        for (orden, m) in l.iter().enumerate() {
            bd.execute(
                "INSERT INTO escritorio_medios VALUES(?,?,?)",
                params![id, m, orden as i64],
            )?;
        }
    }
    c.equipos.avisados.remove(id);
    let nota = (!n.is_empty() || elegidos.is_some()).then(|| {
        let nombre = n
            .iter()
            .find(|x| x.0 == "nombre")
            .map_or(&e["nombre"], |x| &x.1);
        format!(
            "Edita «{}» de {}",
            nombre.as_str().unwrap_or_default(),
            x.usuario
        )
    });
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), nota))
}

/// Una cuenta con lo que hace falta para mirar sus máximos.
struct Quien {
    persona: Persona,
    nombre: String,
    usuario: String,
    grupo: String,
}
struct Tope {
    propio: bool,
    nombre: String,
    limite: Value,
    uso: Value,
    aparte: bool,
}
fn plural(n: i64) -> String {
    format!("{n} escritorio{}", if n == 1 { "" } else { "s" })
}
impl Quien {
    fn leer(bd: &Connection, id: i64) -> Result<Self, Error> {
        let (usuario, nombre, grupo, categoria, rol): (_, _, _, _, String) = bd.query_row(
            "SELECT usuario,nombre,grupo,categoria,rol FROM personas WHERE id=?",
            [id],
            |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?, f.get(4)?)),
        )?;
        Ok(Self {
            persona: Persona {
                id,
                categoria,
                rol: serde_json::from_value(json!(rol))?,
            },
            nombre,
            usuario,
            grupo,
        })
    }

    /// Sus máximos y los de su grupo y su categoría, salvo los que ya son también de «de».
    fn topes(&self, bd: &Connection, de: Option<&Self>) -> Result<Vec<Tope>, Error> {
        let p = &self.persona;
        if p.rol == Rol::Admin {
            return Ok(vec![]);
        }
        let mut mia = cuota_personal(bd, p)?;
        let mut l = vec![Tope {
            propio: true,
            nombre: self.nombre.clone(),
            limite: mia["cuota"].take(),
            uso: mia["uso"].take(),
            aparte: mia["aparte"] == true,
        }];
        let misma = de.is_some_and(|d| d.persona.categoria == p.categoria);
        let grupo = self.grupo.as_str();
        if !grupo.is_empty() && !(misma && de.is_some_and(|d| d.grupo == grupo)) {
            let clave = format!("{}/{grupo}", p.categoria);
            self.conjunto(bd, &mut l, "limite-grupo", &clave, Some(grupo))?;
        }
        if !misma {
            self.conjunto(bd, &mut l, "limite-categoria", &p.categoria, None)?;
        }
        Ok(l)
    }
    fn conjunto(
        &self,
        bd: &Connection,
        l: &mut Vec<Tope>,
        ambito: &str,
        clave: &str,
        grupo: Option<&str>,
    ) -> Result<(), Error> {
        let limite = cuota_guardada(bd, ambito, clave)?;
        if limite.as_object().is_some_and(|v| !v.is_empty()) {
            let aparte = limite.get("temporales").is_some();
            l.push(Tope {
                propio: false,
                nombre: grupo.map_or("la categoría".into(), |g| format!("el grupo {g}")),
                uso: uso_cuota(bd, None, &self.persona.categoria, grupo, aparte)?,
                limite,
                aparte,
            });
        }
        Ok(())
    }

    /// Un escritorio suyo pasa a ser temporal, o deja de serlo.
    fn cambiar_de_cuenta(&self, bd: &Connection, temporal: bool) -> Res<()> {
        let (k, que) = if temporal {
            ("temporales", "de usar y tirar")
        } else {
            ("escritorios", "para guardar")
        };
        for t in self.topes(bd, None)?.iter().filter(|t| t.aparte) {
            if let Some(n) = t.limite[k].as_i64()
                && t.uso[k].as_i64().unwrap_or(0) >= n
            {
                return recursos::conflicto(format!(
                    "No se puede cambiar: el máximo para {} es de {} {que}.",
                    t.nombre,
                    plural(n)
                ));
            }
        }
        Ok(())
    }

    /// Un escritorio de «de» pasa a esta cuenta. Si se lo da otra persona no gasta su cuota.
    fn recibir(&self, bd: &Connection, e: &Value, propio: bool, de: &Self) -> Res<()> {
        let n = |k: &str| e[k].as_i64().unwrap_or(0);
        for t in self.topes(bd, Some(de))? {
            if t.propio && !propio {
                continue;
            }
            let (k, que) = if t.aparte && n("temporal") != 0 {
                ("temporales", " de usar y tirar")
            } else {
                ("escritorios", "")
            };
            let uso = |k: &str| t.uso[k].as_i64().unwrap_or(0);
            if let Some(max) = t.limite[k].as_i64()
                && uso(k) + 1 > max
            {
                return recursos::conflicto(format!(
                    "No cabe: el máximo para {} es de {}{que} y ya tiene {}.",
                    t.nombre,
                    plural(max),
                    uso(k)
                ));
            }
            let gigas = n("disco").max(n("disco_gb")) + n("disco2_gb");
            if gigas > 0
                && let Some(max) = t.limite["disco"].as_i64()
                && uso("disco") + gigas > max
            {
                return recursos::conflicto(format!(
                    "No cabe tanto disco: el máximo para {} es de {max} GB, ya usa {} y se añadirían {gigas}.",
                    t.nombre,
                    uso("disco")
                ));
            }
        }
        Ok(())
    }
}

fn pasar_a(c: &mut Contexto<'_>) -> Res<Cambio> {
    let x = editable(c, Uso::Cambiar)?;
    libre(&x)?;
    let bd = c.bd;
    let nuevo = match c.datos["dueno"].as_i64() {
        Some(n) if c.persona.alcanza(bd, n)? => n,
        _ => return mal("Elige a quién pertenece."),
    };
    if nuevo == x.dueno {
        return Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None));
    }
    let (q, de) = (Quien::leer(bd, nuevo)?, Quien::leer(bd, x.dueno)?);
    if bd
        .prepare("SELECT 1 FROM bajas WHERE tipo='persona' AND clave=?")?
        .exists([nuevo.to_string()])?
    {
        return recursos::conflicto(format!(
            "La cuenta de {} se está eliminando. Espera un momento.",
            q.nombre
        ));
    }
    let e = fila(c, &x.id)?;
    q.recibir(bd, &e, nuevo == c.persona.id, &de)?;
    // Cada cosa que era de la persona anterior se retira.
    for sql in [
        "UPDATE escritorios SET despliegue=NULL,pieza=NULL WHERE id=?",
        "UPDATE tarea_para SET entrega='' WHERE escritorio=? AND entrega IN('pendiente','copiando')",
        "UPDATE tarea_para SET reparto='sin' WHERE escritorio=?",
        "DELETE FROM ayudas WHERE escritorio=? AND atendida IS NULL",
        "DELETE FROM enlaces WHERE escritorio=?",
        "DELETE FROM web_compartida WHERE escritorio=?",
        "DELETE FROM web_puertos WHERE escritorio=?",
        "UPDATE examen_puestos SET bloqueado=0 WHERE escritorio=?",
        "DELETE FROM reservas WHERE ambito='escritorio' AND objeto=?1 AND persona=(SELECT dueno FROM escritorios WHERE id=?1)",
        "DELETE FROM enchufes WHERE escritorio=? AND red IN(SELECT id FROM redes WHERE clase='personal')",
        "DELETE FROM tarjetas WHERE escritorio=? AND red IN(SELECT id FROM redes WHERE clase='personal')",
    ] {
        bd.execute(sql, [&x.id])?;
    }
    bd.execute(
        "UPDATE escritorios SET dueno=?,creador=?,visto=NULL WHERE id=?",
        params![nuevo, c.persona.id, x.id],
    )?;
    Ok(Cambio::bien(&format!(
        "Pasa «{}» de {} a {}",
        e["nombre"].as_str().unwrap_or_default(),
        x.usuario,
        q.usuario
    )))
}

fn ver_xml(c: &mut Contexto<'_>) -> Res<Cambio> {
    let e = aula::usar(c, c.camino[1], Uso::Ver)?;
    let Ok(xml) = crate::xml::ficha::definir(c.bd, &e.id, c.motor.prefijo(), None) else {
        return recursos::conflicto(
            "Ahora mismo no se puede leer. Puede que le falte el disco.".into(),
        );
    };
    let vivo = matches!(e.estado.as_str(), "arrancando" | "listo" | "apagando");
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"xml":xml,"vivo":vivo}),
        None,
    ))
}
