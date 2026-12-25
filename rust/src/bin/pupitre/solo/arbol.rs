//! Lo que depende de una plantilla y cuánto sitio libera eliminarla.
//! La cuenta no repite las reglas del borrado: lo ensaya con sus mismas funciones y lo deshace.
use super::*;
use motor::{Disco, Simulado};
use sesion::consultas::filas;
use std::collections::{BTreeMap, BTreeSet};

type Discos = BTreeMap<String, Disco>;

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!((m, camino), (&Method::GET | &Method::HEAD, ["plantillas", id, "arbol"]) if !id.is_empty())
        .then(|| Ruta::nueva(Rol::Docente, ver))
}

/// De qué plantilla ha salido otra, en «ajustes»: «madre:hija». Solo se sabe de las creadas desde que se apunta.
pub(super) fn nacida(bd: &Connection, hija: &str, madre: &str) -> Result<(), Error> {
    if !matches!(madre, "" | "sin-plantilla") {
        bd.execute(
            "INSERT OR REPLACE INTO ajustes(clave,valor) VALUES('madre:'||?1,json_quote(?2))",
            [hija, madre],
        )?;
    }
    Ok(())
}

pub(super) fn olvidar(bd: &Connection, id: &str) -> Result<(), Error> {
    bd.execute("DELETE FROM ajustes WHERE clave='madre:'||?", [id])?;
    Ok(())
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let (bd, p, id) = (c.bd, c.persona, c.camino[1]);
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa plantilla no está disponible.");
    let Some(t) = filas(bd, "SELECT t.volumen,t.version,t.dueno,q.categoria FROM plantillas t LEFT JOIN personas q ON q.id=t.dueno
        WHERE t.id=? AND t.id<>'sin-plantilla' AND t.estado NOT IN('papelera','convertida')", [id])?.pop()
    else {
        return Ok(oculta());
    };
    if !plantillas::gobierna(bd, p, id, t["dueno"].as_i64())? {
        return Ok(oculta());
    }
    let (donde, mut args) = p.alcance("p");
    args.push(id.to_owned().into());
    let sql = format!("SELECT e.id,e.nombre,e.estado,e.version,p.nombre dueno_nombre,p.grupo,({donde}) visible
        FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.plantilla=? ORDER BY p.grupo,p.nombre,e.nombre");
    let (mut visibles, mut arrastra) = (vec![], vec![]);
    let (mut otros, mut tirados, mut aparte) = (0, 0, 0);
    // Los sueltos salieron de ella pero su disco no la necesita: al eliminarla se quedan.
    let sueltos = cuidar_discos::sueltos(bd, c.motor)?;
    for e in filas(bd, &sql, rusqlite::params_from_iter(args))? {
        if e["id"].as_str().is_some_and(|i| sueltos.contains(i)) {
            aparte += usize::from(e["visible"] == 1);
        } else if matches!(e["estado"].as_str(), Some("papelera" | "desechando")) {
            tirados += 1;
        } else if e["visible"] == 1 {
            arrastra.push(e["id"].as_str().ok_or("Falta escritorio")?.to_owned());
            visibles.push(json!({"nombre":e["nombre"],"dueno_nombre":e["dueno_nombre"],"grupo":e["grupo"],"version":e["version"]}));
        } else {
            otros += 1;
        }
    }
    let bloqueada = id == "debian13xfce" || otros > 0 || plantillas::despliegues(c, id)?.1 > 0;
    let discos = c.motor.inventario()?;
    let volumen = t["volumen"].as_str().unwrap_or_default();
    let arrastra = (!bloqueada).then_some(arrastra.as_slice());
    let e = ensayar(bd, &discos, c.motor.prefijo(), id, arrastra, c.ahora)?;
    let mut queda = vec![];
    for (disco, q) in familia(bd, &discos, id, volumen)?
        .iter()
        .filter(|d| !e.libres.contains(*d))
        .filter_map(|d| e.sujetan.get(d).map(|q| (d, q)))
    {
        let (mut nombres, mut ajenas) = (vec![], 0);
        for (otra, nombre, dueno) in &q.plantillas {
            if plantillas::gobierna(bd, p, otra, *dueno)?
                || p.accesible(bd, "plantilla", otra, *dueno)?
            {
                nombres.push(nombre.clone());
            } else {
                ajenas += 1;
            }
        }
        queda.push(json!({"bytes":discos.get(disco).map(|d| d.medida.ocupado),"anterior":disco != volumen,
            "escritorios":q.escritorios,"papelera":q.papelera,"plantillas":nombres,"otras_plantillas":ajenas}));
    }
    let mut vistas = BTreeSet::from([id.to_owned()]);
    let (hijas, hijas_otras) = hijas(bd, p, id, volumen, &sueltos, &mut vistas)?;
    let categoria = t["categoria"].as_str().unwrap_or(&p.categoria);
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"version":t["version"],"escritorios":visibles,"sueltos":aparte,"otros":otros,"papelera":tirados,"hijas":hijas,"hijas_otras":hijas_otras,
            "bloqueada":bloqueada,"horas":papelera::horas(bd,categoria)?,"queda":queda,
            "libera":{"bytes":e.libres.iter().filter_map(|n| discos.get(n)).map(|d| d.medida.ocupado).sum::<i64>(),"sin_tamano":e.sin_tamano}}),
        None,
    ))
}

#[derive(Default)]
struct Sujeto {
    escritorios: usize,
    papelera: usize,
    plantillas: Vec<(String, String, Option<i64>)>,
}
struct Ensayo {
    /// Discos que dejan de existir.
    libres: BTreeSet<String>,
    /// Qué sujeta cada uno de los que se quedan.
    sujetan: BTreeMap<String, Sujeto>,
    /// Discos que se irían y el almacén no sabe medir.
    sin_tamano: usize,
}

/// Elimina de verdad la plantilla y «arrastra» dentro de un punto de vuelta, mira qué queda y lo deshace.
/// Sin «arrastra» no se puede eliminar: solo se mira quién sujeta cada disco.
fn ensayar(
    bd: &Connection,
    discos: &Discos,
    prefijo: &str,
    id: &str,
    arrastra: Option<&[String]>,
    ahora: f64,
) -> Result<Ensayo, Error> {
    bd.execute_batch("SAVEPOINT ensayo")?;
    let hecho = sin_red(bd, discos, prefijo, id, arrastra, ahora);
    bd.execute_batch("ROLLBACK TO ensayo;RELEASE ensayo")?;
    hecho
}

fn sin_red(
    bd: &Connection,
    discos: &Discos,
    prefijo: &str,
    id: &str,
    arrastra: Option<&[String]>,
    ahora: f64,
) -> Result<Ensayo, Error> {
    let mut m = Simulado::de_inventario(discos, prefijo);
    // Lo que el portal iba a borrar igualmente no es cosa de esta plantilla.
    let pasada = |m: &mut Simulado| -> Result<BTreeSet<String>, Error> {
        papelera::plantillas(bd, m, ahora)?;
        plantillas::convertidas(bd, m)?;
        // Al caer un disco queda suelto el de debajo.
        loop {
            let antes = m.inventario()?.len();
            equipo::apagado::borrar_sueltos(bd, m, &|_| false)?;
            let quedan = m.inventario()?;
            if quedan.len() == antes {
                return Ok(quedan.into_keys().collect());
            }
        }
    };
    let antes = pasada(&mut m)?;
    let mut sin_tamano = BTreeSet::new();
    if let Some(ids) = arrastra {
        let suyos = "SELECT volumen FROM plantillas WHERE id=?1 UNION SELECT volumen FROM escritorios WHERE id=?1
            UNION SELECT disco2 FROM escritorios WHERE id=?1 UNION SELECT volumen FROM puntos WHERE escritorio=?1";
        for i in ids.iter().map(String::as_str).chain([id]) {
            for v in filas(bd, suyos, [i])? {
                let v = v["volumen"].as_str().unwrap_or_default();
                if !v.is_empty() && !discos.contains_key(v) {
                    sin_tamano.insert(v.to_owned());
                }
            }
        }
        for i in ids {
            bd.execute("UPDATE escritorios SET estado='borrando' WHERE id=?", [i])?;
            // Si el portal no puede con uno, se queda y sigue sujetando lo suyo.
            if bajas::eliminar(bd, &mut m, i, ahora).is_err() {
                bd.execute("UPDATE escritorios SET estado='error' WHERE id=?", [i])?;
            }
        }
        bd.execute("UPDATE plantillas SET estado='papelera' WHERE id=?", [id])?;
        bd.execute("INSERT OR REPLACE INTO papelera(tipo,objeto,nombre,quien_nombre,cuando,caduca,lote) VALUES('plantilla',?,'','',0,0,'')", [id])?;
    }
    let despues = pasada(&mut m)?;
    let libres: BTreeSet<String> = antes.difference(&despues).cloned().collect();

    let mut sujetan: BTreeMap<String, Sujeto> = BTreeMap::new();
    let quedan = m.inventario()?;
    // De cada disco, él y todos los que tiene debajo.
    let cadena = |n: &str| {
        let mut res = vec![n.to_owned()];
        while let Some(b) = res.last().and_then(|n| quedan.get(n)?.base.clone()) {
            if res.contains(&b) {
                break;
            }
            res.push(b);
        }
        res
    };
    let mut de_cada: BTreeMap<String, BTreeSet<(String, bool)>> = BTreeMap::new();
    for e in filas(bd, "SELECT e.id,e.estado IN('papelera','desechando') tirado,x.volumen FROM escritorios e JOIN
        (SELECT id escritorio,volumen FROM escritorios UNION ALL SELECT id,disco2 FROM escritorios UNION ALL SELECT escritorio,volumen FROM puntos) x ON x.escritorio=e.id", [])?
    {
        let quien = (e["id"].as_str().unwrap_or_default().to_owned(), e["tirado"] == 1);
        for d in cadena(e["volumen"].as_str().unwrap_or_default()) {
            de_cada.entry(d).or_default().insert(quien.clone());
        }
    }
    // Mientras quede uno hecho con ella, la plantilla no se va, aunque su disco sea de otra versión.
    for t in filas(
        bd,
        "SELECT e.id,e.estado IN('papelera','desechando') tirado,t.volumen FROM escritorios e JOIN plantillas t ON t.id=e.plantilla WHERE t.id=?",
        [id],
    )? {
        let quien = (
            t["id"].as_str().unwrap_or_default().to_owned(),
            t["tirado"] == 1,
        );
        de_cada
            .entry(t["volumen"].as_str().unwrap_or_default().to_owned())
            .or_default()
            .insert(quien);
    }
    for (d, quienes) in de_cada {
        let s = sujetan.entry(d).or_default();
        s.escritorios = quienes.len();
        s.papelera = quienes.iter().filter(|q| q.1).count();
    }
    for t in filas(
        bd,
        "SELECT id,nombre,dueno,volumen FROM plantillas WHERE id<>?",
        [id],
    )? {
        let campo = |k: &str| t[k].as_str().unwrap_or_default().to_owned();
        for d in cadena(&campo("volumen")) {
            sujetan.entry(d).or_default().plantillas.push((
                campo("id"),
                campo("nombre"),
                t["dueno"].as_i64(),
            ));
        }
    }
    Ok(Ensayo {
        libres,
        sujetan,
        sin_tamano: sin_tamano.len(),
    })
}

/// El disco de la plantilla y los de sus versiones anteriores que aún tiene alguien debajo.
fn familia(
    bd: &Connection,
    discos: &Discos,
    id: &str,
    volumen: &str,
) -> Result<BTreeSet<String>, Error> {
    let mut res = BTreeSet::from([volumen.to_owned()]);
    let sql = "SELECT volumen FROM escritorios WHERE plantilla=?1 UNION
        SELECT p.volumen FROM puntos p JOIN escritorios e ON e.id=p.escritorio WHERE e.plantilla=?1";
    for v in filas(bd, sql, [id])? {
        let mut d = v["volumen"].as_str().unwrap_or_default();
        while let Some(b) = discos.get(d).and_then(|d| d.base.as_deref()) {
            if !res.insert(b.to_owned()) {
                break;
            }
            d = b;
        }
    }
    Ok(res)
}

/// Las plantillas que han salido de esta. Las que no se alcanzan solo se cuentan.
fn hijas(
    bd: &Connection,
    p: &Persona,
    madre: &str,
    volumen: &str,
    sueltos: &std::collections::HashSet<String>,
    vistas: &mut BTreeSet<String>,
) -> Result<(Vec<Value>, usize), Error> {
    let (mut res, mut otras) = (vec![], 0);
    let sql = "SELECT t.id,t.nombre,t.dueno,t.volumen,(SELECT count(*) FROM escritorios WHERE plantilla=t.id) n
        FROM ajustes m JOIN plantillas t ON m.clave='madre:'||t.id WHERE m.valor=json_quote(?) AND t.estado IN('lista','guardando') ORDER BY t.nombre";
    for t in filas(bd, sql, [madre])? {
        let campo = |k: &str| t[k].as_str().unwrap_or_default();
        let (id, dueno) = (campo("id"), t["dueno"].as_i64());
        if !vistas.insert(id.to_owned()) {
            continue;
        }
        if !plantillas::gobierna(bd, p, id, dueno)? && !p.accesible(bd, "plantilla", id, dueno)? {
            otras += 1;
            continue;
        }
        let (suyas, ajenas) = hijas(bd, p, id, volumen, sueltos, vistas)?;
        let fuera = filas(bd, "SELECT id FROM escritorios WHERE plantilla=?", [id])?
            .iter()
            .filter(|e| e["id"].as_str().is_some_and(|i| sueltos.contains(i)))
            .count() as i64;
        let n = t["n"].as_i64().unwrap_or(0) - fuera;
        res.push(json!({"nombre":campo("nombre"),"comparte":campo("volumen") == volumen,"escritorios":n,"hijas":suyas,"hijas_otras":ajenas}));
    }
    Ok((res, otras))
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use equipo::portal_de_prueba;
    use std::sync::Arc;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    fn huella(ficha: &str) -> String {
        use sha2::{Digest, Sha256};
        base16ct::lower::encode_string(&Sha256::digest(ficha))
    }

    async fn pedir(puerto: u16, ruta: &str, d: Value) -> Result<(), Error> {
        let sitio = format!("127.0.0.1:{puerto}");
        let d = d.to_string();
        let mut s = tokio::net::TcpStream::connect(&sitio).await?;
        let r = format!(
            "POST /api/{ruta} HTTP/1.1\r\nHost: {sitio}\r\nOrigin: http://{sitio}\r\nCookie: vdi_sesion=ana\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{d}",
            d.len()
        );
        s.write_all(r.as_bytes()).await?;
        let mut r = String::new();
        s.read_to_string(&mut r).await?;
        assert!(r.starts_with("HTTP/1.1 200"), "{ruta}: {r}");
        Ok(())
    }

    fn hay(p: &PortalSolo) -> Result<BTreeSet<String>, Error> {
        Ok(p.estado()?.motor.inventario()?.into_keys().collect())
    }

    /// «e1», «e2» (con un punto) y «tirado» cuelgan de «vdi-t»; «viejo», de la versión anterior. Se elimina «t» de verdad.
    async fn comparar(otra: bool) -> Result<BTreeSet<String>, Error> {
        let carpeta = tempfile::tempdir()?;
        let mut sql = format!(
            "UPDATE personas SET cambiar=0;
            INSERT INTO sesiones(huella,persona,caduca) SELECT '{}',dueno,9e9 FROM escritorios;
            INSERT INTO plantillas(id,nombre,volumen,estado,creado,dueno,version) SELECT 't','T','vdi-t','lista',0,dueno,2 FROM escritorios;
            INSERT INTO sobrantes VALUES('vdi-vieja');
            INSERT INTO puntos(id,escritorio,nombre,volumen,creado,tipo) VALUES('p','e2','P','vdi-punto',1,'mano');",
            huella("ana")
        );
        for i in ["e1", "e2", "tirado"] {
            let estado = if i == "tirado" { "papelera" } else { "apagado" };
            sql += &format!(
                "INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado) SELECT '{i}','{i}',dueno,'t','u-{i}','vdi-{i}',1024,1,'aislada','{estado}',0 FROM escritorios WHERE id='e';"
            );
        }
        sql += "INSERT INTO papelera(tipo,objeto,nombre,dueno,quien,cuando,caduca) SELECT 'escritorio','tirado','t',dueno,dueno,0,9e9 FROM escritorios WHERE id='e';";
        if otra {
            sql += "INSERT INTO plantillas(id,nombre,volumen,estado,creado) VALUES('copia','C','vdi-t','lista',0);";
        }
        let p = Arc::new(portal_de_prueba(carpeta.path(), &sql)?);
        let previsto = {
            let mut e = p.estado()?;
            let Estado { bd, motor, .. } = &mut *e;
            bd.0.execute(
                "INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
                SELECT 'viejo','viejo',dueno,'t','u-viejo','vdi-viejo',1024,1,'aislada','apagado',0 FROM escritorios WHERE id='e'",
                [],
            )?;
            motor.disco_desde("vdi-vieja", "vdi-viejo")?;
            let ids = ["e1", "e2", "viejo"].map(String::from);
            let discos = motor.inventario()?;
            let prefijo = motor.prefijo().to_owned();
            bd.a_la_vez(|bd| Ok(ensayar(bd, &discos, &prefijo, "t", Some(&ids), 100.)?.libres))?
        };
        let antes = hay(&p)?;
        let escucha = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let puerto = escucha.local_addr()?.port();
        let servidor = p.clone();
        tokio::spawn(async move {
            while let Ok((s, ip)) = escucha.accept().await {
                let p = servidor.clone();
                let servir = hyper::service::service_fn(move |r| {
                    let p = p.clone();
                    async move {
                        let r = p.atender(r, ip.ip(), false, false).await;
                        Ok::<_, std::convert::Infallible>(r)
                    }
                });
                let _ = hyper::server::conn::http1::Builder::new()
                    .serve_connection(hyper_util::rt::TokioIo::new(s), servir)
                    .await;
            }
        });
        pedir(puerto, "plantillas/t/borrar", json!({"arrastrar":3})).await?;
        // Se vacía solo lo de esta plantilla, no lo que ya estaba tirado.
        let ids: Vec<i64> = {
            let e = p.estado()?;
            let mut s =
                e.bd.0
                    .prepare("SELECT id FROM papelera WHERE objeto<>'tirado'")?;
            s.query_map([], |r| r.get(0))?
                .collect::<rusqlite::Result<_>>()?
        };
        pedir(puerto, "papelera/vaciar", json!({ "ids": ids })).await?;
        {
            let mut e = p.estado()?;
            let Estado { bd, motor, .. } = &mut *e;
            bajas::retomar(bd, motor, 100.)?;
            for _ in 0..3 {
                equipo::apagado::limpiar(&mut e)?;
            }
        }
        let fuera: BTreeSet<String> = antes.difference(&hay(&p)?).cloned().collect();
        assert_eq!(previsto, fuera);
        Ok(fuera)
    }

    #[tokio::test(flavor = "multi_thread")]
    async fn lo_previsto_es_lo_que_se_borra() -> Result<(), Error> {
        let nombres = |l: &[&str]| l.iter().map(|s| (*s).to_owned()).collect::<BTreeSet<_>>();
        let propios = ["vdi-e1", "vdi-e2", "vdi-punto", "vdi-viejo", "vdi-vieja"];
        // Con uno en la papelera, la plantilla y su disco se quedan; con otra que lo comparte, también.
        assert_eq!(comparar(false).await?, nombres(&propios));
        assert_eq!(comparar(true).await?, nombres(&propios));
        Ok(())
    }
}
