//! Lo que ocupa cada cosa y los discos que ya no nombra nadie.
use super::*;
use motor::Disco;
use personas::mal;
use rusqlite::params_from_iter;
use sesion::consultas::{filas, ve_entrega};
use std::collections::{BTreeMap, BTreeSet, HashSet};

type Discos = BTreeMap<String, Disco>;

/// Por debajo de esto no se copia, crea ni inicia nada: sin sitio, las máquinas encendidas se congelan todas a la vez.
pub(super) const MARGEN: i64 = 5 * motor::GIB;
pub(super) const LLENO: &str = "El servidor se ha quedado sin sitio en el disco. Avisa a quien lo administra: hay que vaciar la papelera o borrar algo.";
pub(super) const NO_QUEDA: &str =
    "No queda sitio en el servidor. Borra puntos o vacía la papelera.";

/// Antes de crear o iniciar.
pub(super) fn lleno(m: &dyn Motor) -> Result<bool, Error> {
    Ok(m.espacio()?.1 < MARGEN)
}
/// Antes de iniciar o ampliar uno que ya existe: su almacén puede no ser el de los nuevos.
pub(super) fn lleno_en(m: &dyn Motor, disco: &str) -> Result<bool, Error> {
    Ok(m.espacio_de(disco)?.1 < MARGEN)
}
/// Libre donde nacen las plantillas.
pub(super) fn libre_para_plantillas(m: &dyn Motor) -> Result<i64, Error> {
    let nueva = format!("{}-plantilla-nueva.qcow2", m.prefijo());
    Ok(m.espacio_de(&nueva)?.1)
}
/// Lo que ocupará la copia. Si es entera, con la plantilla de debajo; la de fábrica va comprimida.
pub(super) fn peso(m: &dyn Motor, volumen: &str, entera: bool) -> Result<i64, Error> {
    let discos = m.inventario()?;
    let ocupa = |n: &str| discos.get(n).map_or(0, |d| d.medida.ocupado);
    let base = discos.get(volumen).and_then(|d| d.base.as_deref());
    let base = base.filter(|_| entera).map_or(0, |b| {
        ocupa(b).saturating_mul(if b.starts_with("base-") { 4 } else { 1 })
    });
    Ok(ocupa(volumen).saturating_add(base))
}
/// Se mira al pedir la copia, y otra vez al hacerla.
pub(super) fn cabe(m: &dyn Motor, volumen: &str, entera: bool) -> Result<bool, Error> {
    // La copia entera es una plantilla nueva; la otra se queda junto a su disco.
    let destino = if entera {
        format!("{}-plantilla-nueva.qcow2", m.prefijo())
    } else {
        volumen.to_owned()
    };
    Ok(m.espacio_de(&destino)?
        .1
        .saturating_sub(peso(m, volumen, entera)?)
        >= MARGEN)
}
/// Varios discos a la vez, sin lo que tengan debajo.
pub(super) fn caben(m: &dyn Motor, volumenes: &[&str]) -> Result<bool, Error> {
    let primero = volumenes.first().copied().unwrap_or_default();
    let mut libre = m.espacio_de(primero)?.1;
    for v in volumenes.iter().filter(|v| !v.is_empty()) {
        libre = libre.saturating_sub(peso(m, v, false)?);
    }
    Ok(libre >= MARGEN)
}

/// Si quedan libres esos bytes sin bajar del margen donde está ese disco, que es donde se escribirá el que lo releve.
pub(super) fn caben_bytes(m: &dyn Motor, disco: &str, falta: i64) -> Result<bool, Error> {
    Ok(m.espacio_de(disco)?.1.saturating_sub(falta) >= MARGEN)
}

/// Sitio que ya se están llevando otras copias.
#[derive(Default)]
pub(super) struct Apalabrado(std::sync::Mutex<i64>);
pub(super) struct Hueco<'a>(&'a Apalabrado, i64);
impl Apalabrado {
    pub const fn nuevo() -> Self {
        Self(std::sync::Mutex::new(0))
    }
    fn total(&self) -> std::sync::MutexGuard<'_, i64> {
        self.0
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
    pub fn apartar(&self, libre: i64, falta: i64) -> Option<Hueco<'_>> {
        let mut t = self.total();
        let queda = libre.saturating_sub(*t).saturating_sub(falta);
        (queda >= MARGEN).then(|| {
            *t += falta;
            Hueco(self, falta)
        })
    }
}
impl Drop for Hueco<'_> {
    fn drop(&mut self) {
        *self.0.total() -= self.1;
    }
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    match (m, camino) {
        (&Method::GET | &Method::HEAD, ["almacenaje"]) => Some(Ruta::nueva(Rol::Docente, ver)),
        (&Method::GET | &Method::HEAD, ["almacenaje", "huerfanos"]) => {
            Some(Ruta::nueva(Rol::Admin, ver_huerfanos))
        }
        (&Method::POST, ["almacenaje", "huerfanos"]) => {
            Some(Ruta::nueva(Rol::Admin, borrar_huerfanos))
        }
        _ => None,
    }
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (bd, p) = (c.bd, c.persona);
    let (discos, (total, libre)) = (c.motor.inventario()?, c.motor.espacio()?);
    let mide = |v: &Value| {
        v.as_str()
            .and_then(|n| discos.get(n))
            .map_or(0, |d| d.medida.ocupado)
    };
    let mut puntos: BTreeMap<String, (i64, i64)> = BTreeMap::new();
    // El segundo disco de un punto ocupa, pero no es otro punto.
    let sql = "SELECT escritorio,volumen,1 uno FROM puntos
        UNION ALL SELECT p.escritorio,s.volumen,0 FROM puntos p JOIN puntos_disco2 s ON s.punto=p.id";
    for x in filas(bd, sql, [])? {
        let de = x["escritorio"].as_str().ok_or("Falta el escritorio.")?;
        let suma = puntos.entry(de.to_owned()).or_default();
        suma.0 += x["uno"].as_i64().unwrap_or(0);
        suma.1 += mide(&x["volumen"]);
    }
    let (donde, args) = p.alcance("p");
    let sql = format!(
        "SELECT e.*,p.nombre dueno_nombre,p.grupo,p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE {donde}"
    );
    let mut escritorios = vec![];
    for e in filas(bd, &sql, params_from_iter(args))? {
        let (id, volumen) = (e["id"].as_str().unwrap_or(""), e["volumen"].as_str());
        let (n, en_puntos) = puntos.get(id).copied().unwrap_or_default();
        escritorios.push(json!({"id":id,"nombre":e["nombre"],"dueno":e["dueno"],"dueno_nombre":e["dueno_nombre"],
            "grupo":e["grupo"],"categoria":e["categoria"],"papelera":matches!(e["estado"].as_str(),Some("papelera"|"desechando")),
            "ocupado":mide(&e["volumen"])+mide(&e["disco2"]),
            "capacidad":volumen.and_then(|v|discos.get(v)).map_or(0,|d|d.medida.capacidad),
            "puntos":n,"en_puntos":en_puntos}));
    }
    let (mut plantillas, mut contados) = (vec![], HashSet::new());
    for t in filas(
        bd,
        "SELECT id,nombre,estado,volumen,dueno FROM plantillas ORDER BY creado",
        [],
    )? {
        let id = t["id"].as_str().ok_or("Falta la plantilla.")?;
        if plantillas::gobierna(bd, p, id, t["dueno"].as_i64())? {
            // Un duplicado no ocupa nada.
            let ya = !contados.insert(t["volumen"].as_str().unwrap_or("").to_owned());
            plantillas.push(
                json!({"id":id,"nombre":t["nombre"],"estado":t["estado"],"comparte":ya,
                "ocupado":if ya{0}else{mide(&t["volumen"])}}),
            );
        }
    }
    let mut entregas = vec![];
    for q in filas(bd, "SELECT * FROM maquinas_pedidas", [])? {
        if !ve_entrega(bd, p, &q)? {
            continue;
        }
        for x in filas(
            bd,
            "SELECT id,nombre,disco,disco2,nvram FROM maquinas_entregadas WHERE pedida=? AND borrada IS NULL",
            [q["id"].as_str()],
        )? {
            entregas.push(json!({"id":x["id"],"nombre":x["nombre"],"sub":q["titulo"],"ocupado":mide(&x["disco"])+mide(&x["disco2"])+mide(&x["nvram"])}));
        }
    }
    let mut res = json!({"escritorios":escritorios,"plantillas":plantillas,"disco":{"total":total,"libre":libre},"entregas":entregas});
    if p.rol == Rol::Admin {
        let viejas = filas(
            bd,
            "SELECT volumen FROM sobrantes WHERE volumen NOT IN(SELECT volumen FROM plantillas)",
            [],
        )?;
        res["versiones"] = json!(viejas.iter().map(|x| mide(&x["volumen"])).sum::<i64>());
        let de_aqui = |n: &str| c.motor.propio(n) || contados.contains(n);
        res["pupitre"] = json!(
            discos
                .iter()
                .filter(|(n, _)| de_aqui(n))
                .map(|(_, d)| d.medida.ocupado)
                .sum::<i64>()
        );
    }
    Ok(Cambio::json(StatusCode::OK, res, None))
}

/// Todo disco nombrado en cualquier tabla, sea de la parte que sea. Solo se salta el registro.
/// Las que se añadan más adelante cuentan sin tocar nada aquí.
fn apuntados(bd: &Connection, prefijo: &str) -> Result<BTreeSet<String>, Error> {
    let marca = format!("{prefijo}-");
    let mut res = BTreeSet::new();
    let tablas = filas(
        bd,
        "SELECT name FROM sqlite_master WHERE type='table' AND name<>'registro' AND name NOT GLOB 'sqlite_*'",
        [],
    )?;
    let entre = |s: &str| format!("\"{}\"", s.replace('"', "\"\""));
    for t in &tablas {
        let tabla = entre(t["name"].as_str().ok_or("Tabla sin nombre")?);
        let consulta = bd.prepare(&format!("SELECT * FROM {tabla} LIMIT 0"))?;
        for col in consulta.column_names().map(entre) {
            let sql = format!(
                "SELECT {col} FROM {tabla} WHERE typeof({col})='text' AND instr({col},?)>0"
            );
            let mut consulta = bd.prepare(&sql)?;
            let mut valores = consulta.query([&marca])?;
            while let Some(f) = valores.next()? {
                let mut resto = f.get_ref(0)?.as_str()?;
                while let Some(i) = resto.find(&marca) {
                    let desde = &resto[i..];
                    let fin = desde
                        .find(|x: char| !x.is_alphanumeric() && !"_.-".contains(x))
                        .unwrap_or(desde.len());
                    res.insert(desde[..fin].to_owned());
                    resto = &desde[fin..];
                }
            }
        }
    }
    Ok(res)
}

/// Discos con nuestro prefijo que no nombra ninguna tabla ni usa ninguna máquina en marcha.
/// Los de la papelera, los puntos, las entregas y los sobrantes están nombrados: no salen nunca.
fn huerfanos(bd: &Connection, m: &dyn Motor) -> Result<Discos, Error> {
    let discos = m.inventario()?;
    let usados = apuntados(bd, m.prefijo())?;
    Ok(discos
        .into_iter()
        .filter(|(n, d)| m.propio(n) && !d.en_uso && !usados.contains(n))
        .collect())
}

fn ver_huerfanos(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let lista: Vec<_> = huerfanos(c.bd, c.motor)?
        .into_iter()
        .map(|(n, d)| json!({"volumen":n,"ocupado":d.medida.ocupado,"base":d.base}))
        .collect();
    Ok(Cambio::json(StatusCode::OK, Value::Array(lista), None))
}

fn borrar(
    bd: &Connection,
    m: &mut dyn Motor,
    pedidos: &[&str],
) -> Result<(usize, Vec<String>), Error> {
    let hay = huerfanos(bd, m)?;
    let mut vistos = HashSet::new();
    let mut quedan: Vec<String> = pedidos
        .iter()
        .filter(|v| hay.contains_key(**v) && vistos.insert(**v))
        .map(|v| v.to_string())
        .collect();
    let total = quedan.len();
    // Primero caen los de encima. Luego, sus bases. Si algo los usa todavía, el motor se niega y se quedan.
    loop {
        let antes = quedan.len();
        quedan.retain(|v| m.borrar_disco(v).is_err());
        if quedan.len() == antes {
            return Ok((total - antes, quedan));
        }
    }
}

fn borrar_huerfanos(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let pedidos: Option<Vec<&str>> = c.datos["volumenes"]
        .as_array()
        .and_then(|l| l.iter().map(Value::as_str).collect());
    let Some(pedidos) = pedidos else {
        return Ok(mal("Petición no válida."));
    };
    let (hechos, quedan) = borrar(c.bd, c.motor, &pedidos)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":hechos,"quedan":quedan}),
        Some(format!("Borra {hechos} discos sin dueño")),
    ))
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn dos_copias_no_gastan_el_mismo_sitio() {
        let (a, gib) = (Apalabrado::nuevo(), motor::GIB);
        let una = a.apartar(20 * gib, 10 * gib);
        assert!(una.is_some() && a.apartar(20 * gib, 6 * gib).is_none());
        assert!(a.apartar(20 * gib, 5 * gib).is_some());
        drop(una);
        assert!(a.apartar(20 * gib, 15 * gib).is_some());
        assert!(a.apartar(20 * gib, 15 * gib + 1).is_none());
    }

    fn base() -> Result<Connection, Error> {
        let bd = Connection::open_in_memory()?;
        bd.execute_batch(
            "CREATE TABLE escritorios(id TEXT,volumen TEXT,estado TEXT);
            CREATE TABLE sobrantes(volumen TEXT);
            CREATE TABLE registro(que TEXT);
            CREATE TABLE \"de otra \"\"parte\"(n INTEGER,\"sus \"\"datos\" TEXT);
            INSERT INTO escritorios VALUES('a','vdi-uso','listo'),('b','vdi-papelera','papelera');
            INSERT INTO sobrantes VALUES('vdi-cola');
            INSERT INTO registro VALUES('Borra vdi-solo');
            INSERT INTO \"de otra \"\"parte\" VALUES(7,'{\"a\":\"vdi-uno.qcow2\",\"b\":[\"/x/vdi-dos_ñ\"]}');",
        )?;
        Ok(bd)
    }

    #[test]
    fn busca_en_todas_las_tablas() -> Result<(), Error> {
        let hay = apuntados(&base()?, "vdi")?;
        let hay: Vec<_> = hay.iter().map(String::as_str).collect();
        assert_eq!(
            hay,
            [
                "vdi-cola",
                "vdi-dos_ñ",
                "vdi-papelera",
                "vdi-uno.qcow2",
                "vdi-uso"
            ]
        );
        assert!(apuntados(&base()?, "otro")?.is_empty());
        Ok(())
    }

    #[test]
    fn solo_borra_lo_que_no_usa_nadie() -> Result<(), Error> {
        let bd = base()?;
        let nombres = "vdi-uso vdi-papelera vdi-cola vdi-uno.qcow2 vdi-solo vdi-abajo vdi-viva vdi-debajo vdi-libre ajeno-x vdib-y base-debian";
        let mut m = Simulado::nuevo(nombres.split(' ').map(str::to_owned));
        m.disco_desde("vdi-abajo", "vdi-encima")?;
        m.encender("u", "vdi-viva")?; // en marcha sin que la nombre ninguna tabla
        m.disco_desde("vdi-debajo", "vdi-hijo")?;
        bd.execute(
            "INSERT INTO escritorios VALUES('c','vdi-hijo','apagado')",
            [],
        )?;
        let hay = huerfanos(&bd, &m)?;
        assert_eq!(
            hay.keys().map(String::as_str).collect::<Vec<_>>(),
            [
                "vdi-abajo",
                "vdi-debajo",
                "vdi-encima",
                "vdi-libre",
                "vdi-solo"
            ]
        );
        assert_eq!(hay["vdi-encima"].base.as_deref(), Some("vdi-abajo"));
        assert!(hay["vdi-abajo"].base.is_none());
        // Se pide todo, dos veces y con la base por delante. vdi-debajo sostiene un disco en uso; vdi-libre no se pide.
        let todo: Vec<&str> = nombres
            .split(' ')
            .filter(|n| *n != "vdi-libre")
            .chain(["vdi-encima", "vdi-hijo", "vdi-abajo", "no-existe"])
            .collect();
        let (hechos, quedan) = borrar(&bd, &mut m, &todo)?;
        assert_eq!((hechos, quedan), (3, vec!["vdi-debajo".to_owned()]));
        for n in nombres.split(' ').chain(["vdi-hijo"]) {
            assert_eq!(
                m.existe_disco(n)?,
                !["vdi-solo", "vdi-abajo"].contains(&n),
                "{n}"
            );
        }
        assert!(!m.existe_disco("vdi-encima")?);
        assert_eq!(
            borrar(&bd, &mut m, &["vdi-uso", "vdi-papelera", "vdi-viva"])?.0,
            0
        );
        Ok(())
    }
}
