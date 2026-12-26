//! Volver a la versión anterior con sus datos: `pupitre volver guardar | mirar | volver | deshacer`, con el portal parado.
//!
//! Antes de actualizar se guarda una copia de la base. Al volver hay dos caminos:
//! - de fábrica se conserva lo de ahora. Lo que la anterior no conoce (tablas, disparadores, índices) se aparta dentro de
//!   la misma base, en `apartado_*`: entra en las copias de seguridad y la versión nueva lo recupera al arrancar. Sin
//!   apartarlo, la anterior no podría ni borrar un escritorio: se niega a escribir en tablas que no conoce.
//! - con `--datos-de-antes`, la base de entonces con los discos de hoy, para que ninguna limpieza borre uno en uso.
use crate::{
    Error,
    actualizar_cli::{copiar_base, solo_leer},
};
use chrono::Local;
use rusqlite::{Connection, OptionalExtension, params};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, DirBuilder, File},
    io::{self, BufRead, IsTerminal, Write},
    os::unix::fs::DirBuilderExt,
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

const AYUDA: &str = "\
Uso: pupitre volver guardar                      antes de actualizar: copia de la base
     pupitre volver mirar [--datos-de-antes]     qué pasaría al volver (no cambia nada)
     pupitre volver volver [--datos-de-antes]    prepara la base para la versión anterior
     pupitre volver deshacer                     deja la base como estaba antes de volver
Opciones: --si (no preguntar). El portal tiene que estar parado (menos en «mirar»).
La carpeta de datos es la de VDI_DATOS.";
const CONSERVAR: usize = 3;

/// Las pruebas cortan el programa en un paso concreto. En la versión que se instala no hace nada.
fn corte(paso: &str) {
    if cfg!(debug_assertions) && std::env::var("PUPITRE_CORTE").is_ok_and(|p| p == paso) {
        std::process::abort();
    }
}
const APARTADO: &str = "apartado_";

/// Lo que se le dice a quien administra.
#[derive(Default, Debug)]
pub(crate) struct Informe {
    /// Por qué no se puede volver, cada una con cómo arreglarlo.
    pub negativas: Vec<String>,
    pub avisos: Vec<String>,
}

fn ahora() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// Entre comillas para SQL: los nombres salen de `sqlite_master`, pero pueden ser cualquier cosa.
fn id(n: &str) -> String {
    format!("\"{}\"", n.replace('"', "\"\""))
}

fn textos(db: &Connection, sql: &str) -> Result<Vec<String>, Error> {
    let mut q = db.prepare(sql)?;
    let l = q
        .query_map([], |f| f.get::<_, Option<String>>(0))?
        .collect::<Result<Vec<_>, _>>()?;
    Ok(l.into_iter().flatten().collect())
}

/// Si la base no tiene esa tabla o columna, no hay nada que contar.
fn si_hay(db: &Connection, sql: &str) -> Vec<String> {
    textos(db, sql).unwrap_or_default()
}

fn hay_tabla(db: &Connection, de: &str, nombre: &str) -> Result<bool, Error> {
    Ok(db
        .prepare(&format!(
            "SELECT 1 FROM {de}.sqlite_master WHERE type='table' AND name=?"
        ))?
        .exists([nombre])?)
}

fn columnas(db: &Connection, de: &str, tabla: &str) -> Result<Vec<String>, Error> {
    let mut q = db.prepare(&format!("PRAGMA {de}.table_info({})", id(tabla)))?;
    Ok(q.query_map([], |f| f.get(1))?
        .collect::<Result<Vec<_>, _>>()?)
}

#[derive(Clone)]
struct Objeto {
    tipo: String,
    nombre: String,
    sql: String,
}

/// Tablas, índices, disparadores y vistas de una base, sin lo de SQLite ni lo ya apartado.
fn objetos(db: &Connection) -> Result<Vec<Objeto>, Error> {
    let mut q = db.prepare(
        "SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*' AND name NOT GLOB 'apartado_*' ORDER BY name",
    )?;
    Ok(q.query_map([], |f| {
        Ok(Objeto {
            tipo: f.get(0)?,
            nombre: f.get(1)?,
            sql: f.get(2)?,
        })
    })?
    .collect::<Result<Vec<_>, _>>()?)
}

fn escribir_sobre(ruta: &Path) -> Result<Connection, Error> {
    let db = Connection::open(ruta)?;
    db.execute_batch("PRAGMA foreign_keys=OFF; PRAGMA legacy_alter_table=ON;")?;
    Ok(db)
}

fn marca(db: &Connection, deshacer: &str, antes: bool) -> Result<(), Error> {
    db.execute_batch(
        "CREATE TABLE IF NOT EXISTS apartado_vuelta(cuando REAL NOT NULL, deshacer TEXT NOT NULL, datos_de_antes INTEGER NOT NULL)",
    )?;
    db.execute(
        "INSERT INTO apartado_vuelta VALUES(?,?,?)",
        params![ahora(), deshacer, antes],
    )?;
    Ok(())
}

/// Sobre una copia de la base de ahora, deja solo lo que la de «antes» tenía. Devuelve las tablas apartadas con filas.
fn apartar(destino: &Path, antes: &Path) -> Result<Vec<(String, i64)>, Error> {
    let viejos = objetos(&solo_leer(antes)?)?;
    let tenia = |x: &Objeto| {
        viejos
            .iter()
            .any(|v| v.tipo == x.tipo && v.nombre == x.nombre && v.sql == x.sql)
    };
    let mut db = escribir_sobre(destino)?;
    let t = db.transaction()?;
    let nuevos = objetos(&t)?;
    t.execute_batch(
        "CREATE TABLE IF NOT EXISTS apartado_esquema(tipo TEXT NOT NULL, nombre TEXT NOT NULL, sql TEXT NOT NULL, PRIMARY KEY(tipo,nombre))",
    )?;
    let apunta = |x: &Objeto| {
        t.execute(
            "INSERT OR REPLACE INTO apartado_esquema VALUES(?,?,?)",
            params![x.tipo, x.nombre, x.sql],
        )
    };
    // Primero disparadores, índices y vistas: nombran tablas que se van a quitar.
    for x in nuevos.iter().filter(|x| x.tipo != "table" && !tenia(x)) {
        apunta(x)?;
        t.execute_batch(&format!("DROP {} {}", x.tipo.to_uppercase(), id(&x.nombre)))?;
    }
    let mut res = Vec::new();
    for x in nuevos.iter().filter(|x| {
        x.tipo == "table"
            && !viejos
                .iter()
                .any(|v| v.tipo == "table" && v.nombre == x.nombre)
    }) {
        apunta(x)?;
        let (de, a) = (id(&x.nombre), id(&format!("{APARTADO}{}", x.nombre)));
        t.execute_batch(&format!(
            "DROP TABLE IF EXISTS {a}; CREATE TABLE {a} AS SELECT * FROM {de};"
        ))?;
        let n: i64 = t.query_row(&format!("SELECT COUNT(*) FROM {a}"), [], |f| f.get(0))?;
        // La anterior borra lo de «sobrantes»: un disco que aún nombra lo apartado no puede estar ahí.
        if n > 0 && hay_tabla(&t, "main", "sobrantes")? {
            for c in columnas(&t, "main", &x.nombre)? {
                t.execute_batch(&format!(
                    "DELETE FROM sobrantes WHERE volumen IN(SELECT {} FROM {a} WHERE typeof({0})='text')",
                    id(&c)
                ))?;
            }
        }
        t.execute_batch(&format!("DROP TABLE {de}"))?;
        if n > 0 {
            res.push((x.nombre.clone(), n));
        }
    }
    // Los que la anterior tenía y ya no están como los dejó.
    let quedan = objetos(&t)?;
    for v in viejos.iter().filter(|v| v.tipo != "table") {
        if !quedan
            .iter()
            .any(|x| x.tipo == v.tipo && x.nombre == v.nombre)
        {
            t.execute_batch(&v.sql)?;
        }
    }
    t.commit()?;
    Ok(res)
}

/// Al arrancar la versión nueva: devuelve a su sitio todo lo apartado. Entero o nada.
/// Devuelve cuántas filas ha recuperado, o nada si no se había vuelto.
pub(crate) fn recuperar(bd: &mut Connection) -> Result<Option<i64>, Error> {
    if !hay_tabla(bd, "main", "apartado_vuelta")? {
        return Ok(None);
    }
    bd.execute_batch("PRAGMA foreign_keys=OFF; PRAGMA legacy_alter_table=ON;")?;
    let t = bd.transaction()?;
    let mut filas = 0;
    let mut tablas = Vec::new();
    if hay_tabla(&t, "main", "apartado_esquema")? {
        let guardados = {
            let mut q =
                t.prepare("SELECT tipo,nombre,sql FROM apartado_esquema ORDER BY nombre")?;
            q.query_map([], |f| {
                Ok(Objeto {
                    tipo: f.get(0)?,
                    nombre: f.get(1)?,
                    sql: f.get(2)?,
                })
            })?
            .collect::<Result<Vec<_>, _>>()?
        };
        let falta = |x: &Objeto| -> Result<bool, Error> {
            Ok(!t
                .prepare("SELECT 1 FROM sqlite_master WHERE type=? AND name=?")?
                .exists([&x.tipo, &x.nombre])?)
        };
        for x in guardados.iter().filter(|x| x.tipo == "table") {
            if falta(x)? {
                t.execute_batch(&x.sql)?;
            }
            let de = format!("{APARTADO}{}", x.nombre);
            if !hay_tabla(&t, "main", &de)? {
                continue;
            }
            let suyas = columnas(&t, "main", &de)?;
            let son = columnas(&t, "main", &x.nombre)?
                .into_iter()
                .filter(|c| suyas.contains(c))
                .map(|c| id(&c))
                .collect::<Vec<_>>()
                .join(",");
            let (a, de) = (id(&x.nombre), id(&de));
            t.execute_batch(&format!("DELETE FROM {a}"))?;
            filas += t.execute(
                &format!("INSERT OR REPLACE INTO {a}({son}) SELECT {son} FROM {de}"),
                [],
            )? as i64;
            tablas.push(x.nombre.clone());
        }
        // Después de los datos, para que ningún disparador actúe sobre ellos.
        for x in guardados.iter().filter(|x| x.tipo != "table") {
            if falta(x)? {
                t.execute_batch(&x.sql)?;
            }
        }
    }
    sin_dueno(&t, &tablas)?;
    for n in textos(
        &t,
        "SELECT name FROM sqlite_master WHERE type='table' AND name GLOB 'apartado_*'",
    )? {
        t.execute_batch(&format!("DROP TABLE {}", id(&n)))?;
    }
    t.commit()?;
    Ok(Some(filas))
}

/// Mientras estuvo la anterior pudo borrarse algo a lo que lo apartado apunta. Se hace lo que habría hecho el borrado.
fn sin_dueno(t: &Connection, tablas: &[String]) -> Result<(), Error> {
    loop {
        let mut cambiado = false;
        for tabla in tablas {
            let malas = {
                let mut q = t.prepare(&format!("PRAGMA foreign_key_check({})", id(tabla)))?;
                q.query_map([], |f| {
                    Ok((f.get::<_, Option<i64>>(1)?, f.get::<_, i64>(3)?))
                })?
                .collect::<Result<Vec<_>, _>>()?
            };
            for (fila, clave) in malas {
                let Some(fila) = fila else { continue };
                let (columna, accion): (String, String) = t.query_row(
                    "SELECT \"from\",on_delete FROM pragma_foreign_key_list(?1) WHERE id=?2 ORDER BY seq LIMIT 1",
                    params![tabla, clave],
                    |f| Ok((f.get(0)?, f.get(1)?)),
                )?;
                let sql = if accion == "SET NULL" {
                    format!(
                        "UPDATE {} SET {}=NULL WHERE rowid=?",
                        id(tabla),
                        id(&columna)
                    )
                } else {
                    format!("DELETE FROM {} WHERE rowid=?", id(tabla))
                };
                cambiado |= t.execute(&sql, [fila])? > 0;
            }
        }
        if !cambiado {
            break;
        }
    }
    // Lo que no tiene clave ajena. Cada orden es la de su disparador; si la tabla no está, no hay nada que limpiar.
    for sql in [
        "INSERT OR IGNORE INTO sobrantes SELECT volumen FROM puntos_disco2 WHERE punto NOT IN(SELECT id FROM puntos) AND volumen<>''",
        "DELETE FROM puntos_disco2 WHERE punto NOT IN(SELECT id FROM puntos)",
        "DELETE FROM arranques WHERE (origen='horario' AND de NOT IN(SELECT id FROM horarios)) OR (origen='reserva' AND de NOT IN(SELECT id FROM reservas))",
        "DELETE FROM copiloto_despliegues WHERE despliegue NOT IN(SELECT id FROM despliegues)",
        "DELETE FROM apagado_prorrogadas WHERE escritorio NOT IN(SELECT id FROM escritorios)",
        "DELETE FROM apagado_reglas WHERE ambito='persona' AND clave NOT IN(SELECT CAST(id AS TEXT) FROM personas)",
        "DELETE FROM desuso_protegidos WHERE escritorio NOT IN(SELECT id FROM escritorios)",
        // La anterior no apunta el uso: sin esto, todo lo usado mientras tanto parecería abandonado.
        "DELETE FROM desuso_avisos",
        "DELETE FROM desuso_usos",
        "UPDATE desuso SET reloj=CAST(strftime('%s','now') AS REAL), desde=CAST(strftime('%s','now') AS REAL)",
        // Avisos de hace días sobre reservas que quizá ya no son así.
        "DELETE FROM correos_reservas",
        "DELETE FROM correos_quitado",
    ] {
        if let Err(e) = t.execute(sql, [])
            && !e.to_string().contains("no such")
        {
            return Err(e.into());
        }
    }
    Ok(())
}

/// Columnas que dicen de quién es cada disco: si la de ahora las guarda de otra forma, no se arriesga.
const DISCOS: [&str; 11] = [
    "id",
    "uuid",
    "volumen",
    "generacion",
    "disco",
    "disco2",
    "nvram",
    "objeto",
    "caduca",
    "escritorio",
    "borrada",
];
/// De estas, cada fila que siga existiendo se toma como está ahora.
const AL_DIA: [&str; 4] = ["plantillas", "escritorios", "medios", "maquinas_pedidas"];
/// Estas se toman enteras de la de ahora, con solo lo que cuelga de algo que la de antes conoce.
const ENTERAS: [(&str, &str); 10] = [
    // Dónde está cada escritorio de otro servidor y con qué disco: con lo de entonces se buscaría uno que ya no es.
    ("nodos", "1"),
    (
        "nodo_escritorios",
        "escritorio IN(SELECT id FROM main.escritorios) AND nodo IN(SELECT id FROM main.nodos)",
    ),
    (
        "nodo_trabajos",
        "escritorio IN(SELECT id FROM main.escritorios)",
    ),
    ("puntos", "escritorio IN(SELECT id FROM main.escritorios)"),
    (
        "papelera",
        "(tipo='escritorio' AND objeto IN(SELECT id FROM main.escritorios)) OR (tipo='plantilla' AND objeto IN(SELECT id FROM main.plantillas))",
    ),
    (
        "maquinas_entregadas",
        "pedida IN(SELECT id FROM main.maquinas_pedidas)",
    ),
    (
        "maquinas_turno",
        "pedida IN(SELECT id FROM main.maquinas_pedidas)",
    ),
    (
        "escritorio_medios",
        "escritorio IN(SELECT id FROM main.escritorios) AND medio IN(SELECT id FROM main.medios)",
    ),
    (
        "tarjetas",
        "escritorio IN(SELECT id FROM main.escritorios) AND red IN(SELECT id FROM main.redes)",
    ),
    (
        "enchufes",
        "escritorio IN(SELECT id FROM main.escritorios) AND red IN(SELECT id FROM main.redes)",
    ),
];
/// Lo que la de antes borraría por su cuenta. Vacío no se borra nada; como mucho quedan discos sin usar.
const VACIAS: [&str; 4] = ["sobrantes", "tpm_sobrantes", "bajas", "nodo_borrar"];

/// Lo que la base de antes no conoce, para decirlo.
#[derive(Default, Debug)]
pub(crate) struct Casado {
    pub nuevos: Vec<String>,
    pub sin_disco: Vec<String>,
    pub discos: Vec<String>,
}

/// Los discos que nombran escritorios, plantillas, puntos y medios.
fn discos_de(db: &Connection) -> BTreeSet<String> {
    [
        "SELECT volumen FROM escritorios",
        "SELECT disco2 FROM escritorios",
        "SELECT nvram FROM escritorios",
        "SELECT volumen FROM plantillas",
        "SELECT volumen FROM puntos",
        "SELECT volumen FROM puntos_disco2",
        "SELECT volumen FROM medios",
    ]
    .iter()
    .flat_map(|sql| si_hay(db, sql))
    .filter(|v| !v.is_empty())
    .collect()
}

/// Copia de la base «vieja» que cuadra con los discos de «ahora». Tal cual, sus limpiezas borrarían discos en uso: lo que
/// entonces estaba en la papelera o sobraba puede ser hoy el trabajo de alguien.
pub(crate) fn casar(vieja: &Path, actual: &Path, destino: &Path) -> Result<Casado, Error> {
    copiar_base(vieja, destino)?;
    let res = {
        let mut db = escribir_sobre(destino)?;
        db.execute("ATTACH ? AS ahora", [actual.to_string_lossy()])?;
        let t = db.transaction()?;
        for n in textos(
            &t,
            "SELECT name FROM main.sqlite_master WHERE type='table' AND name GLOB 'apartado_*'",
        )? {
            t.execute_batch(&format!("DROP TABLE main.{}", id(&n)))?;
        }
        let res = casar_en(&t).map_err(|e| -> Error {
            format!("Los datos de entonces no cuadran con los discos de ahora ({e}). Volver podría borrar trabajo.").into()
        })?;
        // La de antes busca discos sueltos en todas las tablas: apuntados aquí, no deja borrarlos.
        if !res.discos.is_empty() {
            t.execute_batch("CREATE TABLE main.apartado_discos(volumen TEXT PRIMARY KEY)")?;
            for v in &res.discos {
                t.execute("INSERT OR IGNORE INTO main.apartado_discos VALUES(?)", [v])?;
            }
        }
        t.commit()?;
        res
    };
    Ok(res)
}

fn casar_en(t: &Connection) -> Result<Casado, Error> {
    let hay = |n: &str| hay_tabla(t, "main", n);
    for tabla in AL_DIA.iter().copied().chain(ENTERAS.iter().map(|x| x.0)) {
        if !hay(tabla)? {
            continue;
        }
        let suyas = columnas(t, "ahora", tabla)?;
        if columnas(t, "main", tabla)?
            .iter()
            .any(|c| DISCOS.contains(&c.as_str()) && !suyas.contains(c))
        {
            return Err(format!("la tabla «{tabla}» ha cambiado").into());
        }
    }
    if !hay("papelera")? && !si_hay(t, "SELECT nombre FROM ahora.papelera").is_empty() {
        return Err("la versión anterior no tiene papelera y hay cosas en ella".into());
    }
    let nombres = |sql: &str| si_hay(t, sql);
    let res = Casado {
        nuevos: nombres(
            "SELECT nombre FROM ahora.escritorios WHERE id NOT IN(SELECT id FROM main.escritorios) ORDER BY nombre",
        ),
        sin_disco: nombres(
            "SELECT nombre FROM main.escritorios WHERE id NOT IN(SELECT id FROM ahora.escritorios) ORDER BY nombre",
        ),
        discos: Vec::new(),
    };
    let rotas = || -> Result<BTreeSet<(String, Option<i64>)>, Error> {
        let mut q = t.prepare("PRAGMA main.foreign_key_check")?;
        Ok(q.query_map([], |f| Ok((f.get(0)?, f.get(1)?)))?
            .collect::<Result<_, _>>()?)
    };
    let ya_rotas = rotas()?;
    for tabla in AL_DIA {
        if !hay(tabla)? || !hay_tabla(t, "ahora", tabla)? {
            continue;
        }
        let suyas = columnas(t, "ahora", tabla)?;
        let son: Vec<String> = columnas(t, "main", tabla)?
            .into_iter()
            .filter(|c| suyas.contains(c))
            .collect();
        // Si el dueño de ahora no existía entonces, sigue el de entonces. De un despliegue nuevo, ninguno.
        let mut valen = Vec::new();
        for c in &son {
            let de = match c.as_str() {
                "dueno" | "autor" | "creador" => Some("personas"),
                "plantilla" => Some("plantillas"),
                "despliegue" => Some("despliegues"),
                "pieza" => Some("despliegue_piezas"),
                _ => None,
            };
            valen.push(match de {
                Some(d) if hay(d)? => format!(
                    "CASE WHEN h.{c} IN(SELECT id FROM main.{d}) THEN h.{c} ELSE {} END",
                    if matches!(c.as_str(), "despliegue" | "pieza") {
                        "NULL".to_string()
                    } else {
                        format!("{tabla}.{c}")
                    }
                ),
                _ => format!("h.{c}"),
            });
        }
        t.execute_batch(&format!(
            "UPDATE main.{tabla} SET ({})=(SELECT {} FROM ahora.{tabla} h WHERE h.id={tabla}.id) WHERE id IN(SELECT id FROM ahora.{tabla})",
            son.join(","),
            valen.join(",")
        ))?;
    }
    for (tabla, filtro) in ENTERAS {
        if !hay(tabla)? || !hay_tabla(t, "ahora", tabla)? {
            continue;
        }
        let suyas = columnas(t, "ahora", tabla)?;
        let son = columnas(t, "main", tabla)?
            .into_iter()
            .filter(|c| suyas.contains(c))
            .collect::<Vec<_>>()
            .join(",");
        t.execute_batch(&format!(
            "DELETE FROM main.{tabla}; INSERT INTO main.{tabla}({son}) SELECT {son} FROM ahora.{tabla} WHERE {filtro};"
        ))?;
    }
    for tabla in VACIAS {
        if hay(tabla)? {
            t.execute_batch(&format!("DELETE FROM main.{tabla}"))?;
        }
    }
    // Aquí no se borra nada: lo que ya no existe se queda a la vista, sin poder usarse, para que alguien decida.
    if hay("escritorios")? && hay_tabla(t, "ahora", "escritorios")? {
        t.execute(
            "UPDATE main.escritorios SET estado='error', aviso='Se borró del todo antes de volver a esta versión: su disco ya no existe. Restáuralo para empezar de cero, o elimínalo.' WHERE id NOT IN(SELECT id FROM ahora.escritorios)",
            [],
        )?;
    }
    if hay("plantillas")?
        && columnas(t, "main", "plantillas")?
            .iter()
            .any(|c| c == "activa")
    {
        t.execute_batch(
            "UPDATE main.plantillas SET activa=0 WHERE id NOT IN(SELECT id FROM ahora.plantillas)",
        )?;
    }
    if hay("medios")? && hay_tabla(t, "ahora", "medios")? {
        t.execute_batch("DELETE FROM main.medios WHERE id NOT IN(SELECT id FROM ahora.medios)")?;
    }
    // El número de una cuenta de después no se da a otra: heredaría lo que aún lo nombra.
    if hay("ajustes")? && hay("personas")? && hay_tabla(t, "ahora", "personas")? {
        t.execute_batch(
            "INSERT OR REPLACE INTO main.ajustes(clave,valor) SELECT 'ultima_persona', CAST(MAX(n) AS TEXT) FROM (SELECT MAX(id) n FROM main.personas UNION ALL SELECT MAX(id) FROM ahora.personas) HAVING MAX(n) IS NOT NULL",
        )?;
    }
    if rotas()?.difference(&ya_rotas).next().is_some() {
        return Err("quedarían datos sin su dueño".into());
    }
    // Los discos que la de antes no nombra por ningún lado.
    let actual: BTreeSet<String> = [
        "SELECT volumen FROM ahora.escritorios",
        "SELECT disco2 FROM ahora.escritorios",
        "SELECT nvram FROM ahora.escritorios",
        "SELECT volumen FROM ahora.plantillas",
        "SELECT volumen FROM ahora.puntos",
        "SELECT volumen FROM ahora.puntos_disco2",
        "SELECT volumen FROM ahora.medios",
        "SELECT volumen FROM ahora.sobrantes",
    ]
    .iter()
    .flat_map(|sql| si_hay(t, sql))
    .filter(|v| !v.is_empty())
    .collect();
    let conocidos = discos_de(t);
    Ok(Casado {
        discos: actual.difference(&conocidos).cloned().collect(),
        ..res
    })
}

/// Los nombres, sin que una lista larga llene la pantalla.
fn lista(l: &[String]) -> String {
    let mut s = l
        .iter()
        .take(10)
        .map(|n| format!("«{n}»"))
        .collect::<Vec<_>>()
        .join(", ");
    if l.len() > 10 {
        s.push_str(&format!(" y {} más", l.len() - 10));
    }
    s
}

/// Lo que se llama cada cosa apartada, para quien administra. Lo que no está aquí se cuenta como «otras cosas».
fn nombre_de(tabla: &str) -> &'static str {
    const NOMBRES: [(&str, &str); 22] = [
        ("timos", "laboratorio de timos"),
        ("laboratorio", "laboratorio de prácticas"),
        ("reto", "retos"),
        ("guardia", "guardias"),
        ("maleta", "maletas"),
        ("guia", "guías"),
        ("cuaderno", "cuaderno"),
        ("nube", "nube de clase"),
        ("desuso", "limpieza por desuso"),
        ("apagado", "reglas de apagado y prórrogas"),
        ("historia", "historia de los escritorios"),
        ("tanda", "arranques por tandas"),
        ("arranques", "arranques por tandas"),
        ("practica", "datos de prácticas"),
        ("cuidado", "cuidado de discos"),
        ("puntos_disco2", "segundo disco de los puntos"),
        ("nodo", "otros servidores"),
        ("despliegue", "ajustes de despliegues"),
        ("copiloto", "copilotos"),
        ("mudanza", "mudanzas de centro"),
        ("redes", "redes del centro"),
        ("plantilla_redes", "redes de las plantillas"),
    ];
    NOMBRES
        .iter()
        .find(|x| tabla.starts_with(x.0))
        .map_or("otras cosas", |x| x.1)
}

/// Lo que hay ahora y la versión anterior no entendería. `antes`: su base.
fn revisar(datos: &Path, antes: &Path, de_antes: bool) -> Result<Informe, Error> {
    let mut i = Informe::default();
    let ahora_db = solo_leer(&datos.join("portal.db"))?;
    let antes_db = solo_leer(antes)?;
    let q = |sql: &str| si_hay(&ahora_db, sql);
    // Lo que la anterior sabe se ve en las tablas que ya tenía.
    let sabe = |tabla: &str| hay_tabla(&antes_db, "main", tabla);
    if !sabe("entiende_almacenes")? {
        let apuntes: serde_json::Value = fs::read(datos.join("almacenes.json"))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        let fuera: BTreeSet<&String> = apuntes["discos"]
            .as_object()
            .into_iter()
            .flatten()
            .map(|x| x.0)
            .collect();
        if !fuera.is_empty() {
            let mut suyos = Vec::new();
            for sql in [
                "SELECT nombre,volumen FROM escritorios",
                "SELECT nombre,volumen FROM plantillas",
            ] {
                let mut c = ahora_db.prepare(sql)?;
                let l =
                    c.query_map([], |f| Ok((f.get::<_, String>(0)?, f.get::<_, String>(1)?)))?;
                for x in l {
                    let (n, v) = x?;
                    if fuera.contains(&v) {
                        suyos.push(n);
                    }
                }
            }
            let cuales = if suyos.is_empty() {
                format!("{} discos", fuera.len())
            } else {
                lista(&suyos)
            };
            i.negativas.push(format!(
                "Hay discos en otro almacén y la versión anterior no los vería: {cuales}. Muévelos al almacén principal (en «Almacenamiento») y vuelve a intentarlo."
            ));
        }
    }
    if !sabe("nodo_escritorios")? {
        let l = q(
            "SELECT e.nombre FROM nodo_escritorios n JOIN escritorios e ON e.id=n.escritorio ORDER BY 1",
        );
        if !l.is_empty() {
            i.negativas.push(format!(
                "Hay escritorios en otros servidores y la versión anterior no llega a ellos: {}. Guarda lo que haga falta, elimínalos (y vacía la papelera) y vuelve a intentarlo.",
                lista(&l)
            ));
        }
    }
    // Una versión con otros servidores pero sin esto dejaría a medias lo que se está haciendo allí.
    if sabe("nodo_escritorios")? && !sabe("nodo_trabajos")? {
        let l = q(
            "SELECT e.nombre FROM nodo_escritorios n JOIN escritorios e ON e.id=n.escritorio
             WHERE e.estado IN('restaurando','copiando','suspendiendo','suspendido') ORDER BY 1",
        );
        if !l.is_empty() {
            i.negativas.push(format!(
                "Hay escritorios de otros servidores a medias o suspendidos, y la versión anterior no sabe seguir con ellos: {}. Espera a que terminen o inícialos, apágalos y vuelve a intentarlo.",
                lista(&l)
            ));
        }
        if !q("SELECT p.id FROM puntos p JOIN nodo_escritorios n ON n.escritorio=p.escritorio")
            .is_empty()
        {
            i.avisos.push("Los puntos de recuperación de escritorios de otros servidores no se pueden usar en la versión anterior. No los borres desde ella: su disco se quedaría allí ocupando sitio.".into());
        }
    }
    if !sabe("suspendidos")? {
        let l = q(
            "SELECT e.nombre FROM suspendidos s JOIN escritorios e ON e.id=s.escritorio ORDER BY 1",
        );
        if !l.is_empty() {
            i.negativas.push(format!(
                "Hay escritorios suspendidos y la versión anterior perdería lo que tienen abierto: {}. Inícialos, guarda el trabajo, apágalos y vuelve a intentarlo.",
                lista(&l)
            ));
        }
    }
    if !sabe("redes_centro")? {
        let l = q("SELECT r.nombre FROM redes_centro c JOIN redes r ON r.id=c.red ORDER BY 1");
        if !l.is_empty() {
            i.negativas.push(format!(
                "La versión anterior no tiene redes del centro: {}. Elimínalas (en «Redes») y vuelve a intentarlo.",
                lista(&l)
            ));
        }
    }
    if !sabe("reto_aperturas")? && !q("SELECT id FROM reto_aperturas WHERE abierta").is_empty() {
        i.negativas.push(
            "Hay retos abiertos y la versión anterior no vigilaría sus redes. Páralos (en «Retos») y vuelve a intentarlo."
                .into(),
        );
    }
    let numero = |db: &Connection| -> Result<i64, Error> {
        Ok(db.query_row("PRAGMA user_version", [], |f| f.get(0))?)
    };
    if !de_antes && numero(&ahora_db)? > numero(&antes_db)? {
        i.negativas.push(
            "La versión anterior no sabe leer los datos de ahora. Solo se puede volver a los datos de antes de actualizar: añade --datos-de-antes."
                .into(),
        );
    }

    let cifradas = q("SELECT valor FROM ajustes WHERE clave='copias'")
        .iter()
        .filter_map(|x| serde_json::from_str::<serde_json::Value>(x).ok())
        .any(|x| x["cifrado"].is_string());
    if cifradas && !sabe("entiende_cifrado")? {
        i.avisos.push(
            "COPIAS CIFRADAS: la versión anterior no sabe leerlas ni cifrar. Siguen donde están, pero para restaurarlas hará falta volver a actualizar y tener la frase. Las copias que haga mientras tanto irán SIN cifrar."
                .into(),
        );
    }
    if !sabe("desuso")? && !q("SELECT '1' FROM desuso WHERE activo").is_empty() {
        i.avisos.push("La limpieza por desuso deja de hacerse. No se borra nada; al volver a actualizar, el plazo empieza de cero.".into());
    }
    if !sabe("apagado_reglas")? && !q("SELECT ambito FROM apagado_reglas").is_empty() {
        i.avisos.push("Las reglas de apagado por grupo y las prórrogas dejan de aplicarse: mandan las generales.".into());
    }
    if !sabe("puntos_disco2")? && !q("SELECT punto FROM puntos_disco2").is_empty() {
        i.avisos.push("Hay puntos de recuperación con dos discos. En la versión anterior, volver a uno solo cambia el primero: no lo hagas hasta actualizar otra vez.".into());
    }
    if de_antes {
        perdidas(&mut i, &ahora_db, &antes_db);
    } else {
        let mut hay = BTreeMap::<&str, i64>::new();
        for x in objetos(&ahora_db)?.iter().filter(|x| x.tipo == "table") {
            if sabe(&x.nombre)? {
                continue;
            }
            let n: i64 = ahora_db.query_row(
                &format!("SELECT COUNT(*) FROM {}", id(&x.nombre)),
                [],
                |f| f.get(0),
            )?;
            // Una fila de ajustes de fábrica no es nada que contar.
            if n > 0 && x.nombre != "desuso" {
                *hay.entry(nombre_de(&x.nombre)).or_default() += n;
            }
        }
        if !hay.is_empty() {
            let l: Vec<String> = hay.iter().map(|(n, c)| format!("{n} ({c})")).collect();
            i.avisos.push(format!(
                "La versión anterior no enseña esto, que se guarda aparte y vuelve al actualizar: {}.",
                l.join(", ")
            ));
        }
        i.avisos.push(
            "Cuentas, escritorios, entregas y todo lo demás se quedan como están ahora.".into(),
        );
    }
    Ok(i)
}

/// Con los datos de antes: qué se deja de ver, con nombres.
fn perdidas(i: &mut Informe, ahora_db: &Connection, antes_db: &Connection) {
    let nuevos = |sql: &str| -> Vec<String> {
        let fila = |db: &Connection| -> Vec<(String, String)> {
            let leer = || -> Result<Vec<(String, String)>, rusqlite::Error> {
                db.prepare(sql)?
                    .query_map([], |f| Ok((f.get(0)?, f.get(1)?)))?
                    .collect()
            };
            leer().unwrap_or_default()
        };
        let viejos: BTreeSet<String> = fila(antes_db).into_iter().map(|x| x.0).collect();
        fila(ahora_db)
            .into_iter()
            .filter(|x| !viejos.contains(&x.0))
            .map(|x| x.1)
            .collect()
    };
    i.avisos.push("Vuelven las cuentas, los ajustes y las tareas del día en que se actualizó. Lo hecho desde entonces en el portal deja de verse.".into());
    for (que, sql) in [
        (
            "Cuentas creadas después",
            "SELECT CAST(id AS TEXT),usuario FROM personas",
        ),
        (
            "Plantillas creadas después",
            "SELECT id,nombre FROM plantillas",
        ),
        ("Tareas creadas después", "SELECT id,titulo FROM tareas"),
        (
            "Entregas hechas después",
            "SELECT tarea||'/'||escritorio||'/'||archivo, archivo FROM entregas",
        ),
        (
            "Escritorios creados después (sus discos no se borran)",
            "SELECT id,nombre FROM escritorios",
        ),
    ] {
        let l = nuevos(sql);
        if !l.is_empty() {
            i.avisos.push(format!("{que}: {}.", lista(&l)));
        }
    }
    let borrados: Vec<String> = {
        let ids: BTreeSet<String> = si_hay(ahora_db, "SELECT id FROM escritorios")
            .into_iter()
            .collect();
        si_hay(antes_db, "SELECT id||char(10)||nombre FROM escritorios")
            .into_iter()
            .filter_map(|x| {
                let (i, n) = x.split_once('\n')?;
                (!ids.contains(i)).then(|| n.to_string())
            })
            .collect()
    };
    if !borrados.is_empty() {
        i.avisos.push(format!(
            "Borrados del todo después, vuelven a la lista pero sin disco: {}.",
            lista(&borrados)
        ));
    }
}

fn mkdir(d: &Path) -> io::Result<()> {
    DirBuilder::new().recursive(true).mode(0o700).create(d)
}

/// Las copias guardadas de un tipo, de la más reciente a la más antigua.
fn guardadas(datos: &Path, tipo: &str) -> Vec<PathBuf> {
    let mut l: Vec<PathBuf> = fs::read_dir(datos.join("volver").join(tipo))
        .into_iter()
        .flatten()
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.join("portal.db").is_file())
        .collect();
    l.sort();
    l.reverse();
    l
}

/// Copia entera de la base en `volver/<tipo>/<fecha>`. La carpeta aparece de golpe, ya completa.
fn guardar_copia(datos: &Path, tipo: &str) -> Result<PathBuf, Error> {
    let raiz = datos.join("volver").join(tipo);
    mkdir(&raiz)?;
    let obra = raiz.join(".nueva");
    let _ = fs::remove_dir_all(&obra);
    mkdir(&obra)?;
    copiar_base(&datos.join("portal.db"), &obra.join("portal.db"))?;
    let sello = Local::now().format("%Y%m%d-%H%M%S").to_string();
    let mut destino = raiz.join(&sello);
    let mut n = 1;
    while destino.exists() {
        n += 1;
        destino = raiz.join(format!("{sello}-{n}"));
    }
    fs::rename(&obra, &destino)?;
    File::open(&raiz)?.sync_all()?;
    for vieja in guardadas(datos, tipo).into_iter().skip(CONSERVAR) {
        let _ = fs::remove_dir_all(vieja);
    }
    Ok(destino.join("portal.db"))
}

/// Cambia la base de golpe: con un corte queda la de antes o la nueva, nunca media.
fn poner(datos: &Path, nueva: &Path) -> Result<(), Error> {
    let base = datos.join("portal.db");
    // Las dos quedan sin archivos al lado: SQLite aplicaría el diario de una sobre la otra.
    for b in [nueva, &base] {
        let db = Connection::open(b)?;
        db.query_row("PRAGMA journal_mode=DELETE", [], |_| Ok(()))?;
    }
    // La versión anterior exige el diario WAL. Se anota en el propio archivo y al cerrar no queda nada al lado.
    Connection::open(nueva)?.query_row("PRAGMA journal_mode=WAL", [], |_| Ok(()))?;
    File::open(nueva)?.sync_all()?;
    fs::rename(nueva, &base)?;
    File::open(datos)?.sync_all()?;
    Ok(())
}

/// El mismo cerrojo que el portal: con él en marcha no se toca nada.
fn cerrojo(datos: &Path) -> Result<File, Error> {
    let f = File::options()
        .write(true)
        .create(true)
        .truncate(false)
        .open(datos.join(".en-uso"))?;
    f.try_lock().map_err(
        |_| "El portal está en marcha con estos datos. Páralo antes. No se ha cambiado nada.",
    )?;
    Ok(f)
}

/// La marca de que ya se ha vuelto: la carpeta de la copia para deshacerlo y si fue con los datos de antes.
fn vuelta(datos: &Path) -> Result<Option<(String, bool)>, Error> {
    let db = solo_leer(&datos.join("portal.db"))?;
    if !hay_tabla(&db, "main", "apartado_vuelta")? {
        return Ok(None);
    }
    Ok(db
        .query_row(
            "SELECT deshacer,datos_de_antes FROM apartado_vuelta ORDER BY cuando DESC LIMIT 1",
            [],
            |f| Ok((f.get(0)?, f.get(1)?)),
        )
        .optional()?)
}

fn preguntar(si: bool, texto: &str) -> Result<(), Error> {
    if si {
        return Ok(());
    }
    if !io::stdin().is_terminal() {
        return Err("Hace falta confirmar. Ejecútalo en una terminal o añade --si.".into());
    }
    print!("{texto} Escribe «si» para seguir: ");
    io::stdout().flush()?;
    let mut linea = String::new();
    io::stdin().lock().read_line(&mut linea)?;
    if !matches!(linea.trim().to_lowercase().as_str(), "si" | "sí") {
        return Err("No se ha cambiado nada.".into());
    }
    Ok(())
}

fn ultima_de_antes(datos: &Path) -> Result<PathBuf, Error> {
    guardadas(datos, "antes")
        .first()
        .map(|d| d.join("portal.db"))
        .ok_or_else(|| {
            "No hay ninguna copia de antes de actualizar. No se ha cambiado nada.".into()
        })
}

fn informar(i: &Informe) -> Result<(), Error> {
    for a in &i.avisos {
        println!("- {a}");
    }
    if i.negativas.is_empty() {
        return Ok(());
    }
    Err(format!(
        "NO SE PUEDE VOLVER todavía. No se ha cambiado nada.\n- {}",
        i.negativas.join("\n- ")
    )
    .into())
}

fn hacer(datos: &Path, orden: &str, de_antes: bool, si: bool) -> Result<(), Error> {
    if !datos.join("portal.db").is_file() {
        return Err("No encuentro los datos del portal. Revisa VDI_DATOS.".into());
    }
    match orden {
        "guardar" => {
            let _llave = cerrojo(datos)?;
            guardar_copia(datos, "antes")?;
            println!("Guardada la base de antes de actualizar.");
        }
        "mirar" | "volver" => {
            let _llave = (orden == "volver").then(|| cerrojo(datos)).transpose()?;
            if vuelta(datos)?.is_some() {
                println!("La base ya está preparada para la versión anterior.");
                return Ok(());
            }
            let antes = ultima_de_antes(datos)?;
            let mut i = revisar(datos, &antes, de_antes)?;
            let obra = datos.join("volver/.prueba");
            let _ = fs::remove_dir_all(&obra);
            mkdir(&obra)?;
            let nueva = obra.join("portal.db");
            if de_antes {
                // Se prepara ya en «mirar»: lo que no cuadre se dice antes de parar nada.
                let actual = obra.join("ahora.db");
                copiar_base(&datos.join("portal.db"), &actual)?;
                let c = casar(&antes, &actual, &nueva)?;
                let encendidos = {
                    let db = solo_leer(&actual)?;
                    si_hay(&db, "SELECT nombre FROM escritorios WHERE estado IN('arrancando','listo','apagando')")
                        .into_iter()
                        .filter(|n| c.nuevos.contains(n))
                        .collect::<Vec<_>>()
                };
                if !encendidos.is_empty() {
                    i.negativas.push(format!(
                        "La versión anterior no podría apagar estos escritorios, que no conoce: {}. Apágalos y vuelve a intentarlo.",
                        lista(&encendidos)
                    ));
                }
                if !c.discos.is_empty() {
                    i.avisos.push(format!(
                        "{} discos que la versión anterior no conoce se quedan donde están, en la carpeta de discos de Pupitre; no se borran: {}.",
                        c.discos.len(),
                        lista(&c.discos)
                    ));
                }
            }
            let hecho = informar(&i);
            if orden == "mirar" || hecho.is_err() {
                let _ = fs::remove_dir_all(&obra);
                return hecho;
            }
            preguntar(si, "¿Preparar la base para la versión anterior?")?;
            let deshacer = guardar_copia(datos, "deshacer")?;
            corte("copia");
            if !de_antes {
                copiar_base(&datos.join("portal.db"), &nueva)?;
                apartar(&nueva, &antes)?;
            }
            let carpeta = deshacer
                .parent()
                .and_then(Path::file_name)
                .ok_or("Ruta no válida.")?
                .to_string_lossy()
                .into_owned();
            marca(&Connection::open(&nueva)?, &carpeta, de_antes)?;
            corte("preparada");
            poner(datos, &nueva)?;
            corte("puesta");
            let _ = fs::remove_dir_all(&obra);
            println!(
                "Base preparada. Cómo estaba se ha guardado en volver/deshacer/{carpeta}, dentro de la carpeta de datos."
            );
        }
        "deshacer" => {
            let _llave = cerrojo(datos)?;
            let Some((carpeta, _)) = vuelta(datos)? else {
                println!(
                    "No hay ninguna vuelta que deshacer: la base ya es la de la versión nueva."
                );
                return Ok(());
            };
            let copia = datos
                .join("volver/deshacer")
                .join(&carpeta)
                .join("portal.db");
            if !copia.is_file() {
                return Err("No está la copia para deshacer. No se ha cambiado nada.".into());
            }
            println!(
                "La base queda como estaba justo antes de volver. Lo hecho con la versión anterior desde entonces se pierde."
            );
            preguntar(si, "¿Deshacer la vuelta?")?;
            // Por si acaso, lo de ahora también se guarda.
            guardar_copia(datos, "antes-de-deshacer")?;
            let nueva = datos.join("volver/.deshacer.db");
            copiar_base(&copia, &nueva)?;
            poner(datos, &nueva)?;
            println!("Hecho.");
        }
        _ => return Err(AYUDA.into()),
    }
    Ok(())
}

pub fn ejecutar(args: Vec<String>) -> Result<(), Error> {
    let (mut orden, mut de_antes, mut si) = (None, false, false);
    for a in &args {
        match a.as_str() {
            "--datos-de-antes" => de_antes = true,
            "--si" => si = true,
            x if orden.is_none() && !x.starts_with('-') => orden = Some(x),
            _ => return Err(AYUDA.into()),
        }
    }
    let datos = std::env::var_os("VDI_DATOS")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .ok_or(AYUDA)?;
    hacer(&datos, orden.ok_or(AYUDA)?, de_antes, si)
}
