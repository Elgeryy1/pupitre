//! Ayuda por tareas, bienvenida de la primera vez y lo que falta para dejar listo el portal.
//! El formato de las páginas se explica en vdi/partes/manual.py. Se leen una vez, al arrancar.
use super::*;
use recursos::vacio;
use sesion::{ajuste, consultas::parametros};
use std::{
    collections::{BTreeMap, HashMap},
    io::Read,
    path::PathBuf,
    sync::{
        OnceLock,
        atomic::{AtomicBool, Ordering},
        mpsc,
    },
};

const BASE: &str = "es";
const FABRICA: &str = "debian13xfce";
const SENAL: u64 = 4096;
static PAGINAS: OnceLock<BTreeMap<String, Vec<Pagina>>> = OnceLock::new();

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["manual"]) => Ruta::nueva(Rol::Alumno, ver),
        (&Method::POST, ["manual", "bienvenida"]) => {
            Ruta::nueva(Rol::Alumno, cerrar_bienvenida).en_persona()
        }
        (&Method::GET | &Method::HEAD, ["manual", "pendiente"]) => {
            Ruta::nueva(Rol::Admin, por_hacer)
        }
        _ => return None,
    })
}

struct Pagina {
    para: Rol,
    orden: i64,
    datos: Value,
}

/// La ayuda va junto a la web, que se elige con PUPITRE_WEB.
fn carpeta() -> PathBuf {
    std::env::var_os("PUPITRE_WEB")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../web"))
        .join("../ayuda")
}

/// Carga las páginas. A quien ya usaba el portal antes de que hubiera bienvenida no se le enseña.
/// A administración sí: le dice qué falta.
pub(super) fn preparar(bd: &Connection, ahora: f64) -> Result<(), Error> {
    let raiz = carpeta();
    let mut paginas = BTreeMap::new();
    for x in raiz
        .read_dir()
        .map_err(|_| "No se encuentra la ayuda de Pupitre.")?
    {
        let x = x?;
        if x.path().is_dir()
            && let Some(idioma) = x.file_name().to_str()
        {
            paginas.insert(idioma.to_owned(), cargar(&raiz, idioma)?);
        }
    }
    if paginas.get(BASE).is_none_or(Vec::is_empty) {
        return Err("No se encuentra la ayuda de Pupitre.".into());
    }
    let _ = PAGINAS.set(paginas);
    if vacio(&ajuste(bd, "bienvenida_desde")?) {
        bd.execute("INSERT OR IGNORE INTO bienvenidas SELECT id,? FROM personas WHERE rol<>'admin' AND id IN(SELECT persona FROM accesos)",[ahora])?;
        bd.execute("INSERT INTO ajustes(clave,valor) VALUES('bienvenida_desde',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",[json!(ahora).to_string()])?;
    }
    Ok(())
}

fn cargar(raiz: &Path, idioma: &str) -> Result<Vec<Pagina>, Error> {
    let mut res: Vec<(String, Pagina)> = Vec::new();
    // La página que falte en un idioma sale en español.
    for i in [BASE, idioma].iter().take(1 + usize::from(idioma != BASE)) {
        let mut archivos = raiz
            .join(i)
            .read_dir()?
            .map(|x| Ok(x?.path()))
            .collect::<std::io::Result<Vec<_>>>()?;
        archivos.retain(|f| f.extension().is_some_and(|e| e == "txt"));
        archivos.sort();
        for f in archivos {
            let Some(nombre) = f.file_stem().and_then(|s| s.to_str()) else {
                continue;
            };
            let leida = std::fs::read_to_string(&f)
                .map_err(|_| "no se puede leer".to_owned())
                .and_then(|t| leer(nombre, &t));
            match leida {
                Ok(p) => match res.iter_mut().find(|(n, _)| n == nombre) {
                    Some(x) => x.1 = p,
                    None => res.push((nombre.to_owned(), p)),
                },
                // Una página mal traducida no deja sin ayuda a las demás.
                Err(m) => eprintln!("ayuda {i}: {nombre}: {m}"),
            }
        }
    }
    let mut res = res.into_iter().map(|(_, p)| p).collect::<Vec<_>>();
    res.sort_by_key(|p| (p.para, p.orden));
    Ok(res)
}

fn leer(nombre: &str, texto: &str) -> Result<Pagina, String> {
    let texto = texto.replace("\r\n", "\n").replace('\r', "\n");
    let (cabeza, cuerpo) = texto.split_once("\n\n").unwrap_or((&texto, ""));
    let c = cabeza
        .lines()
        .map(|x| x.split_once(':').unwrap_or((x, "")))
        .map(|(k, v)| (k.trim(), v.trim()))
        .collect::<HashMap<_, _>>();
    let mal = || "revisa la cabecera".to_owned();
    let campo = |k: &str| c.get(k).copied().ok_or_else(mal);
    if c.len() != 6 {
        return Err(mal());
    }
    // Quien la ve, y quien además la tiene entre las suyas.
    let roles = campo("para")?.split_whitespace().collect::<Vec<_>>();
    let rol = |r: &&str| serde_json::from_value::<Rol>(json!(r)).map_err(|_| mal());
    let para = roles.first().ok_or_else(mal).and_then(rol)?;
    for r in &roles {
        rol(r)?;
    }
    let orden = campo("orden")?.parse::<i64>().map_err(|_| mal())?;
    let (pantallas, palabras, consigue) =
        (campo("pantallas")?, campo("palabras")?, campo("consigue")?);
    let titulo = campo("titulo")?;

    let (mut pasos, mut falla) = (Vec::<String>::new(), Vec::<String>::new());
    let mut en_falla = false;
    for x in cuerpo.lines().filter(|x| !x.trim().is_empty()) {
        let paso = x
            .split_once(". ")
            .filter(|(n, _)| !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit()));
        if x.trim() == "Si falla" {
            en_falla = true;
        } else if let Some((_, t)) = paso.filter(|_| !en_falla) {
            pasos.push(t.to_owned());
        } else if let Some(t) = x.strip_prefix("- ").filter(|_| en_falla) {
            falla.push(t.to_owned());
        } else if x.starts_with("  ")
            && let Some(ultimo) = if en_falla { &mut falla } else { &mut pasos }.last_mut()
        {
            ultimo.push(' ');
            ultimo.push_str(x.trim());
        } else {
            return Err(format!("no entiendo «{x}»"));
        }
    }
    let falla = falla
        .iter()
        .map(|x| x.split_once(": "))
        .map(|x| x.map(|(q, z)| json!({"que":trozos(q),"haz":trozos(z)})))
        .collect::<Option<Vec<_>>>()
        .filter(|l| !l.is_empty() && !pasos.is_empty())
        .ok_or("faltan los pasos o qué hacer si falla")?;
    Ok(Pagina {
        para,
        orden,
        datos: json!({"id":nombre,"titulo":titulo,"para":para,"tambien":roles[1..],"orden":orden,
            "pantallas":pantallas.split_whitespace().collect::<Vec<_>>(),
            "palabras":palabras.split(';').map(str::trim).filter(|x|!x.is_empty()).collect::<Vec<_>>(),
            "consigue":trozos(consigue),"pasos":pasos.iter().map(|x|trozos(x)).collect::<Vec<_>>(),"falla":falla}),
    })
}

/// Texto con marcas: cadenas y {boton|seccion|pagina|orden: …}. [Mirar|ojo] lleva además el dibujo del botón.
fn trozos(t: &str) -> Vec<Value> {
    let (mut res, mut suelto, mut i) = (Vec::new(), 0, 0);
    while let Some(c) = t[i..].chars().next() {
        if let Some((v, n)) = marca(&t[i..]) {
            if suelto < i {
                res.push(json!(&t[suelto..i]));
            }
            res.push(v);
            i += n;
            suelto = i;
        } else {
            i += c.len_utf8();
        }
    }
    if suelto < t.len() {
        res.push(json!(&t[suelto..]));
    }
    res
}
/// La marca con la que empieza el texto y lo que ocupa.
fn marca(t: &str) -> Option<(Value, usize)> {
    let minusculas = |s: &str| !s.is_empty() && s.bytes().all(|b| b.is_ascii_lowercase());
    let hasta = |fin: char| {
        let (s, _) = t[1..].split_once(fin)?;
        (!s.is_empty()).then_some((s, s.len() + 2))
    };
    match t.as_bytes()[0] {
        b'[' => {
            let (s, n) = hasta(']')?;
            match s.split_once('|') {
                None => Some((json!({"boton":s}), n)),
                Some((b, d)) => {
                    (!b.is_empty() && minusculas(d)).then(|| (json!({"boton":b,"dibujo":d}), n))
                }
            }
        }
        b'{' => hasta('}')
            .filter(|(s, _)| minusculas(s))
            .map(|(s, n)| (json!({"seccion":s}), n)),
        b'@' => {
            let n = t[1..]
                .bytes()
                .take_while(|b| b.is_ascii_lowercase() || *b == b'-')
                .count();
            (n > 0).then(|| (json!({"pagina":&t[1..=n]}), n + 1))
        }
        b'`' => hasta('`').map(|(s, n)| (json!({"orden":s}), n)),
        _ => None,
    }
}

fn en(uri: &hyper::Uri) -> &'static [Pagina] {
    let Some(todas) = PAGINAS.get() else {
        return &[];
    };
    parametros(uri)
        .and_then(|q| todas.get(q.get("idioma")?))
        .filter(|l| !l.is_empty())
        .or_else(|| todas.get(BASE))
        .map_or(&[], Vec::as_slice)
}

/// Las páginas de su tipo de cuenta y las de quien puede menos.
fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let l = en(c.uri)
        .iter()
        .filter(|x| c.persona.al_menos(x.para))
        .map(|x| &x.datos)
        .collect::<Vec<_>>();
    Ok(Cambio::json(StatusCode::OK, json!({"paginas":l}), None))
}

/// Qué hacer si no se puede entrar. Sin cuenta: es para quien está en la puerta.
pub(super) fn entrada(uri: &hyper::Uri) -> Respuesta {
    let falla = en(uri)
        .iter()
        .find(|x| x.datos["id"] == "entrar")
        .map_or_else(|| json!([]), |x| x.datos["falla"].clone());
    sesion::json_respuesta(StatusCode::OK, json!({"falla":falla}))
}

fn cerrar_bienvenida(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    c.bd.execute(
        "INSERT OR IGNORE INTO bienvenidas VALUES(?,?)",
        params![c.persona.id, c.ahora],
    )?;
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None))
}

/// Lo que falta para dejar listo el portal, comprobado en el momento.
fn por_hacer(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let cuantos = |rol: &str| {
        c.bd.query_row("SELECT COUNT(*) FROM personas WHERE rol=?", [rol], |r| {
            r.get::<_, i64>(0)
        })
    };
    let (copias, ultima) = (ajuste(c.bd, "copias")?, ajuste(c.bd, "copias_ultima")?);
    let correo = ajuste(c.bd, "correo")?;
    let puesto = !vacio(&correo["servidor"]);
    let plantillas =
        c.bd.prepare("SELECT id,volumen FROM plantillas WHERE estado='lista' AND activa=1")?
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
            .collect::<rusqlite::Result<Vec<(String, String)>>>()?
            .into_iter()
            .filter(|(_, v)| c.motor.existe_disco(v).unwrap_or(true))
            .collect::<Vec<_>>();
    let activas = copias.get("activa").cloned().unwrap_or(json!(false));
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"docentes":cuantos("docente")?,"alumnado":cuantos("alumno")?,
            "copias":{"activas":activas,"hecha":hay_copia(copias),"fallo":!vacio(&ultima) && vacio(&ultima["ok"])},
            "correo":{"puesto":puesto,"probado":puesto && ajuste(c.bd,"correo_probado")?==correo},
            "plantillas":plantillas.len(),"propias":plantillas.iter().filter(|(i,_)|i!=FABRICA).count()}),
        None,
    ))
}

/// ¿Hay alguna copia? La carpeta puede ser de un NAS que no contesta: se mira en otro hilo, con un plazo corto porque
/// el portal espera, y mientras ese hilo siga preso no se gasta otro.
fn hay_copia(ajustes: Value) -> bool {
    static PRESO: AtomicBool = AtomicBool::new(false);
    if PRESO.swap(true, Ordering::AcqRel) {
        return false;
    }
    let (dar, tomar) = mpsc::channel();
    let hilo = std::thread::Builder::new().spawn(move || {
        let hay = mirar(&ajustes).unwrap_or(false);
        PRESO.store(false, Ordering::Release);
        let _ = dar.send(hay);
    });
    if hilo.is_err() {
        PRESO.store(false, Ordering::Release);
        return false;
    }
    tomar.recv_timeout(Duration::from_secs(2)).unwrap_or(false)
}
fn mirar(aj: &Value) -> Result<bool, Error> {
    let propia = aj["carpeta"].as_str().filter(|s| !s.is_empty());
    let carpeta = match propia {
        Some(c) => {
            let c = PathBuf::from(c);
            // Sin montar, la carpeta de un disco externo es una carpeta vacía de este. Por eso lleva dentro una señal.
            // La carpeta es de fuera: la señal tiene que ser un archivo, que una tubería no acaba de abrirse, y pequeño.
            let senal = c.join(".copias-de-pupitre");
            if !std::fs::symlink_metadata(&senal)?.is_file() {
                return Ok(false);
            }
            let mut aqui = String::new();
            std::fs::File::open(senal)?
                .take(SENAL)
                .read_to_string(&mut aqui)?;
            if aj["senal"].as_str().is_some_and(|s| !aqui.contains(s))
                || !vacio(&aj["red"]) && !de_red(&c.canonicalize()?)?
            {
                return Ok(false);
            }
            c
        }
        None => por_defecto()?,
    };
    for x in carpeta.read_dir()? {
        let x = x?;
        if x.file_name().as_encoded_bytes().starts_with(b"copia-") && x.path().is_dir() {
            return Ok(true);
        }
    }
    Ok(false)
}
fn por_defecto() -> Result<PathBuf, Error> {
    if let Some(c) = std::env::var_os("VDI_COPIAS").filter(|c| !c.is_empty()) {
        return Ok(c.into());
    }
    let datos = PathBuf::from(std::env::var_os("VDI_DATOS").ok_or("Falta VDI_DATOS.")?);
    let datos = datos.canonicalize()?;
    let mut nombre = datos.file_name().ok_or("Carpeta no válida.")?.to_owned();
    if nombre == "datos" {
        nombre = "copias".into();
    } else {
        nombre.push("-copias");
    }
    Ok(datos.with_file_name(nombre))
}
/// ¿Está en un montaje de red? Si hay varios en el mismo punto, vale el último.
fn de_red(ruta: &Path) -> Result<bool, Error> {
    let mut mejor = (0, false);
    for l in std::fs::read_to_string("/proc/self/mountinfo")?.lines() {
        let Some((a, b)) = l.split_once(" - ") else {
            continue;
        };
        let (Some(punto), Some(tipo)) = (a.split(' ').nth(4), b.split(' ').next()) else {
            continue;
        };
        let punto = punto
            .replace("\\040", " ")
            .replace("\\011", "\t")
            .replace("\\012", "\n")
            .replace("\\134", "\\");
        if ruta.starts_with(&punto) && punto.len() >= mejor.0 {
            let red = matches!(
                tipo,
                "cifs"
                    | "smb3"
                    | "smbfs"
                    | "nfs"
                    | "nfs4"
                    | "fuse.sshfs"
                    | "9p"
                    | "ceph"
                    | "glusterfs"
                    | "fuse.glusterfs"
                    | "fuse.rclone"
                    | "davfs"
                    | "fuse.davfs2"
            );
            mejor = (punto.len(), red);
        }
    }
    Ok(mejor.1)
}

#[test]
fn marcas() {
    assert_eq!(
        json!(trozos(
            "Pulsa [Mirar|ojo], ve a {inicio} o @no-va: `ls` [] {A} [a|B] @ fin"
        )),
        json!(["Pulsa ",{"boton":"Mirar","dibujo":"ojo"},", ve a ",{"seccion":"inicio"}," o ",{"pagina":"no-va"},": ",{"orden":"ls"}," [] {A} [a|B] @ fin"])
    );
    let bien = "titulo: A\npara: docente alumno\norden: 1\npantallas: a b\npalabras: x; ;y\nconsigue: c\n\n1. Uno\n  sigue\nSi falla\n- Q: z";
    let p = leer("a", bien).expect("Debe leerse");
    assert_eq!(p.datos["pasos"], json!([["Uno sigue"]]));
    assert_eq!(p.datos["tambien"], json!(["alumno"]));
    for (viejo, nuevo) in [
        ("docente", "jefe"),
        ("titulo", "otro"),
        ("orden: 1", "orden: x"),
        ("1. Uno", "Uno"),
        ("- Q: z", "- Q"),
        ("1. Uno\n  sigue\n", ""),
    ] {
        assert!(leer("a", &bien.replace(viejo, nuevo)).is_err(), "{nuevo}");
    }
}
