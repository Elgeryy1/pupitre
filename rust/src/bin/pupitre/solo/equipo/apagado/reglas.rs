//! Reglas de apagado por tipo de cuenta, grupo y persona.
//!
//! De cada plazo manda la regla más concreta que lo diga: persona, grupo y tipo de cuenta. Con
//! varios grupos, la más corta. El límite de la categoría y el del propio escritorio nunca se superan.
use super::*;
use pupitre::permisos::grupos_de;
use sesion::consultas::{filas, nombres};

/// Lo que ya estaba en marcha no se para hasta pasado este rato desde que cambia una regla.
const MARGEN: f64 = 900.;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["apagado", "reglas"]) => {
            Ruta::nueva(Rol::Gestor, |c| resolver(lista(c)))
        }
        (&Method::POST, ["apagado", "regla"]) => Ruta::nueva(Rol::Gestor, |c| resolver(poner(c))),
        (&Method::GET | &Method::HEAD, ["equipos", id, "apagado"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(suya(c)))
        }
        _ => return None,
    })
}

pub(super) fn cambiado(bd: &Connection, ahora: f64) -> rusqlite::Result<()> {
    bd.execute("INSERT OR REPLACE INTO apagado_cambio VALUES(1,?)", [ahora])?;
    Ok(())
}
/// Antes de este momento no se para nada por una regla recién cambiada.
pub(super) fn margen(bd: &Connection) -> rusqlite::Result<f64> {
    Ok(bd
        .query_row("SELECT cuando FROM apagado_cambio", [], |f| {
            f.get::<_, f64>(0)
        })
        .optional()?
        .map_or(0., |c| c + MARGEN))
}

/// Por qué no se puede parar ahora, si hay algo que lo impide. Si no se puede saber, es un error y no se para.
pub(super) fn exento(
    bd: &Connection,
    id: &str,
    dueno: i64,
    ahora: f64,
) -> Result<Option<&'static str>, Error> {
    let hay = |sql: &str| -> rusqlite::Result<bool> { bd.prepare(sql)?.exists([id]) };
    if hay("SELECT 1 FROM examen_puestos WHERE escritorio=? AND fase<>'hecho'")? {
        return Ok(Some("Está en un examen."));
    }
    if hay(
        "SELECT 1 FROM tarea_para WHERE escritorio=? AND (entrega IN('pendiente','copiando') OR reparto='copiando')",
    )? {
        return Ok(Some("Tiene una entrega en curso."));
    }
    let l = bd
        .prepare("SELECT ambito,objeto,persona FROM reservas WHERE inicio<=?1 AND fin>?1")?
        .query_map([ahora], |f| {
            Ok((
                f.get::<_, String>(0)?,
                f.get::<_, String>(1)?,
                f.get::<_, i64>(2)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    if !l.is_empty() {
        let grupos = grupos_de(bd, dueno)?;
        if l.iter().any(|(ambito, objeto, persona)| {
            if ambito == "grupo" {
                *persona == dueno || grupos.contains(objeto)
            } else {
                objeto == id
            }
        }) {
            return Ok(Some("Tiene una reserva ahora."));
        }
    }
    Ok(None)
}

/// Lo que hace falta de un escritorio y de su dueño. Los pares son tiempo máximo e inactividad.
pub(super) struct Dueno {
    pub propio: [i64; 2],
    pub tope: [i64; 2],
    pub persona: i64,
    pub rol: String,
    pub categoria: String,
}

/// Los minutos de un plazo y de dónde salen. Cero es no tener.
pub(super) struct Plazo {
    /// El límite de la categoría y el del escritorio: paran aunque se esté usando.
    tope: (i64, &'static str),
    regla: Option<(i64, String)>,
}
impl Plazo {
    /// Lo que se aplica, y de dónde viene.
    pub(super) fn aplica(&self) -> (i64, &str) {
        match &self.regla {
            Some((n, de)) if *n > 0 && (self.tope.0 == 0 || *n < self.tope.0) => (*n, de),
            Some((0, de)) if self.tope.0 == 0 => (0, de),
            _ => self.tope,
        }
    }
    pub(super) fn segundos(&self, solo_tope: bool) -> Option<f64> {
        let n = if solo_tope {
            self.tope.0
        } else {
            self.aplica().0
        };
        (n > 0).then_some(n as f64 * 60.)
    }
}

fn tope(propio: i64, categoria: i64) -> (i64, &'static str) {
    if categoria > 0 && (propio == 0 || categoria <= propio) {
        (categoria, "límite de la categoría")
    } else if propio > 0 {
        (propio, "ajuste de este escritorio")
    } else {
        (0, "")
    }
}

const TIPOS: [(&str, &str); 4] = [
    ("alumno", "alumnado"),
    ("docente", "docentes"),
    ("gestor", "gestión"),
    ("admin", "administración"),
];

/// Tiempo máximo, inactividad, minutos de prórroga y veces.
type Valores = [Option<i64>; 4];
pub(super) struct Reglas(BTreeMap<(String, String, String), Valores>);
impl Reglas {
    pub(super) fn leer(bd: &Connection) -> rusqlite::Result<Self> {
        bd.prepare(
            "SELECT ambito,categoria,clave,tras,inactivo,prorroga,veces FROM apagado_reglas",
        )?
        .query_map([], |f| {
            Ok((
                (f.get(0)?, f.get(1)?, f.get(2)?),
                [f.get(3)?, f.get(4)?, f.get(5)?, f.get(6)?],
            ))
        })?
        .collect::<rusqlite::Result<_>>()
        .map(Self)
    }
    fn una(&self, ambito: &str, categoria: &str, clave: &str) -> Option<Valores> {
        self.0
            .get(&(ambito.into(), categoria.into(), clave.into()))
            .copied()
    }
    /// Los minutos y las veces que puede prorrogar, si alguna regla lo dice.
    pub(super) fn prorroga(&self, bd: &Connection, d: &Dueno) -> Result<Option<(i64, i64)>, Error> {
        let (persona, grupos, rol) = self.tocan(bd, d)?;
        let par = |v: Valores| Some((v[2]?, v[3].unwrap_or(1)));
        // Con varios grupos, lo que menos alarga.
        Ok(persona
            .and_then(par)
            .or_else(|| {
                grupos
                    .iter()
                    .filter_map(|(_, v)| par(*v))
                    .min_by_key(|(m, v)| (m * v, *m))
            })
            .or_else(|| rol.and_then(par)))
    }
    /// Las reglas que le tocan: la de su cuenta, las de sus grupos y la de su tipo.
    #[allow(clippy::type_complexity)]
    fn tocan(
        &self,
        bd: &Connection,
        d: &Dueno,
    ) -> Result<(Option<Valores>, Vec<(String, Valores)>, Option<Valores>), Error> {
        let persona = self.una("persona", &d.categoria, &d.persona.to_string());
        let mut grupos = vec![];
        if self.0.keys().any(|k| k.0 == "grupo") {
            for g in grupos_de(bd, d.persona)? {
                if let Some((cat, g)) = g.split_once('/')
                    && let Some(v) = self.una("grupo", cat, g)
                {
                    grupos.push((g.to_owned(), v));
                }
            }
        }
        Ok((persona, grupos, self.una("rol", &d.categoria, &d.rol)))
    }
    pub(super) fn de(&self, bd: &Connection, d: &Dueno) -> Result<[Plazo; 2], Error> {
        let (persona, grupos, rol) = self.tocan(bd, d)?;
        let regla = |i: usize| -> Option<(i64, String)> {
            if let Some(n) = persona.and_then(|v| v[i]) {
                return Some((n, "regla de su cuenta".into()));
            }
            // Sin límite es lo más largo: cualquier otra es más corta.
            let corta = grupos
                .iter()
                .filter_map(|(g, v)| Some((v[i]?, g)))
                .min_by_key(|(n, _)| if *n == 0 { i64::MAX } else { *n });
            if let Some((n, g)) = corta {
                return Some((n, format!("regla del grupo {g}")));
            }
            let n = rol.and_then(|v| v[i])?;
            let tipo = TIPOS.iter().find(|t| t.0 == d.rol).map_or("", |t| t.1);
            Some((n, format!("regla de {tipo}")))
        };
        Ok([0, 1].map(|i| Plazo {
            tope: tope(d.propio[i], d.tope[i]),
            regla: regla(i),
        }))
    }
}

/// Lo que las reglas miran de un escritorio y si es un servidor.
pub(super) fn dueno(bd: &Connection, id: &str) -> rusqlite::Result<(Dueno, bool)> {
    bd.query_row(
        "SELECT e.apagar_tras,coalesce(g.tras,0),e.apagar_inactivo,coalesce(g.inactivo,0),p.id,p.rol,p.categoria,e.servidor
         FROM escritorios e JOIN personas p ON p.id=e.dueno LEFT JOIN apagados g ON g.categoria=p.categoria WHERE e.id=?",
        [id],
        |f| {
            Ok((
                Dueno {
                    propio: [f.get(0)?, f.get(2)?],
                    tope: [f.get(1)?, f.get(3)?],
                    persona: f.get(4)?,
                    rol: f.get(5)?,
                    categoria: f.get(6)?,
                },
                f.get::<_, bool>(7)?,
            ))
        },
    )
}

/// La regla que se le aplica a un escritorio, para enseñarla.
fn suya(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = aula::usar(c, c.camino[1], Uso::Ver)?.id;
    let (d, servidor) = dueno(c.bd, &id)?;
    let todas = Reglas::leer(c.bd)?;
    let prorroga = todas
        .prorroga(c.bd, &d)?
        .map(|(minutos, veces)| json!({"minutos": minutos, "veces": veces}));
    let [tras, inactivo] = todas.de(c.bd, &d)?;
    let uno = |p: &Plazo| {
        let (n, de) = p.aplica();
        json!({"minutos": n, "de": de})
    };
    let exento = if servidor {
        Some("Es un servidor: no se para solo.")
    } else {
        exento(c.bd, &id, d.persona, c.ahora)?
    };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"tras": uno(&tras), "inactivo": uno(&inactivo), "prorroga": prorroga, "exento": exento}),
        None,
    ))
}

/// Las reglas de las categorías que lleva quien mira.
fn lista(c: &mut Contexto<'_>) -> Res<Cambio> {
    let admin = c.persona.rol == Rol::Admin;
    let l = filas(
        c.bd,
        "SELECT r.categoria,r.ambito,r.clave,r.tras,r.inactivo,r.prorroga,r.veces,p.nombre persona FROM apagado_reglas r
         LEFT JOIN personas p ON r.ambito='persona' AND p.id=CAST(r.clave AS INTEGER)
         WHERE (?1 OR r.categoria=?2)
         ORDER BY r.categoria,CASE r.ambito WHEN 'rol' THEN 0 WHEN 'grupo' THEN 1 ELSE 2 END,r.clave",
        params![admin, c.persona.categoria],
    )?;
    Ok(Cambio::json(StatusCode::OK, json!({"reglas": l}), None))
}

fn minutos(d: &Value, k: &str) -> Res<Option<i64>> {
    if d[k].is_null() {
        return Ok(None);
    }
    editar::plazo(d, k).map(Some)
}

fn poner(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (bd, yo, d) = (c.bd, c.persona, c.datos);
    let admin = yo.rol == Rol::Admin;
    let cat = d["categoria"].as_str().unwrap_or("");
    let categoria: Option<String> = bd
        .query_row("SELECT nombre FROM categorias WHERE id=?", [cat], |f| {
            f.get(0)
        })
        .optional()?;
    let Some(categoria) = categoria.filter(|_| admin || yo.categoria == cat) else {
        return recursos::falta("Esa categoría no existe.");
    };
    let (ambito, clave) = (
        d["ambito"].as_str().unwrap_or(""),
        d["clave"].as_str().unwrap_or(""),
    );
    let para = match ambito {
        "rol" => {
            let Some(t) = TIPOS
                .iter()
                .find(|t| t.0 == clave && (admin || clave != "admin"))
            else {
                return recursos::falta("Ese tipo de cuenta no existe.");
            };
            t.1.to_owned()
        }
        "grupo" => {
            if !nombres(bd, cat)?.iter().any(|g| g == clave) {
                return recursos::falta("Ese grupo no existe.");
            }
            format!("grupo {clave}")
        }
        "persona" => {
            let id: i64 = clave.parse().unwrap_or(0);
            let p: Option<(String, String, String)> = bd
                .query_row(
                    "SELECT usuario,rol,categoria FROM personas WHERE id=?",
                    [id],
                    |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
                )
                .optional()?;
            let vale = |p: &(String, String, String)| p.2 == cat && (admin || p.1 != "admin");
            let Some((usuario, ..)) = p
                .filter(vale)
                .filter(|_| yo.alcanza(bd, id).unwrap_or(false) && id.to_string() == clave)
            else {
                return recursos::falta("Esa persona no existe.");
            };
            usuario
        }
        _ => return recursos::mal("Elige para quién es la regla."),
    };
    let (tras, inactivo) = (minutos(d, "tras")?, minutos(d, "inactivo")?);
    let entero = |k: &str, de: i64, a: i64| -> Res<Option<i64>> {
        match &d[k] {
            Value::Null => Ok(None),
            v => match v
                .as_i64()
                .filter(|n| *n == 0 && de == 10 || (de..=a).contains(n))
            {
                Some(n) => Ok(Some(n)),
                None => recursos::mal("La prórroga va de 10 a 240 minutos, entre 1 y 10 veces."),
            },
        }
    };
    let prorroga = entero("prorroga", 10, 240)?;
    let veces = match prorroga {
        Some(n) if n > 0 => Some(entero("veces", 1, 10)?.unwrap_or(1)),
        _ => None,
    };
    if tras.is_none() && inactivo.is_none() && prorroga.is_none() {
        bd.execute(
            "DELETE FROM apagado_reglas WHERE categoria=? AND ambito=? AND clave=?",
            [cat, ambito, clave],
        )?;
    } else {
        // Un grupo sin ficha no avisaría al cambiarle el nombre.
        if ambito == "grupo" {
            bd.execute("INSERT OR IGNORE INTO grupos VALUES(?,?,'')", [cat, clave])?;
        }
        bd.execute(
            "INSERT OR REPLACE INTO apagado_reglas VALUES(?,?,?,?,?,?,?)",
            params![cat, ambito, clave, tras, inactivo, prorroga, veces],
        )?;
    }
    cambiado(bd, c.ahora)?;
    c.equipos.avisados.clear();
    Ok(Cambio::bien(&format!(
        "Cambia la regla de apagado de {para} en «{categoria}»"
    )))
}
