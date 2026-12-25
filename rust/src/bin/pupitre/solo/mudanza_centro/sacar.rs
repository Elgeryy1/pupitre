//! `pupitre centro sacar <carpeta>`: deja en una carpeta, con el formato de `docs/mudanza.md`, el centro de este Pupitre
//! (de Rust o de Python) para traerlo en otro. De la base solo lee. Las contraseñas no salen.
use super::formato::{LISTAS, MANIFIESTO, resumen};
use crate::{
    Error,
    motor::almacen::Almacen,
    solo::{almacenes::Almacenes, motor::base_escrita},
};
use rusqlite::{Connection, OpenFlags, Params, Row};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    env,
    fs::{self, File},
    io::{self, Read},
    path::{Path, PathBuf},
    process::Command,
    sync::Arc,
    time::Duration,
};

const USO: &str = "\
Uso: pupitre centro sacar <carpeta> [nombre de este portal]
Usa VDI_DATOS y, con escritorios de verdad, PUPITRE_LIBVIRT, igual que el portal. Hace falta qemu-img.
Si el portal es el de Rust, páralo antes. La carpeta tiene que estar vacía.";
/// Las capas que se siguen como mucho. Una plantilla normal tiene una o dos.
const CAPAS: usize = 16;

enum Discos {
    Libvirt(Box<Almacen>),
    /// El motor simulado: un archivo por disco.
    Archivos(PathBuf, Arc<Almacenes>),
}
impl Discos {
    fn leer(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        match self {
            Self::Libvirt(a) => a.leer_disco(nombre),
            Self::Archivos(c, reg) if !nombre.contains('/') && !nombre.starts_with('.') => {
                let carpeta = match reg.donde(nombre) {
                    None => c.clone(),
                    Some(a) => {
                        reg.estado(&a)?;
                        reg.carpeta(&a).ok_or("Ese almacén no está permitido.")?
                    }
                };
                Ok(Box::new(File::open(carpeta.join(nombre))?))
            }
            Self::Archivos(..) => Err("Nombre de disco no válido.".into()),
        }
    }
}

fn qemu(carpeta: &Path, args: &[&str]) -> Result<(), Error> {
    let fin = Command::new("qemu-img")
        .args(args)
        .current_dir(carpeta)
        .status()
        .map_err(|_| "Falta «qemu-img».")?;
    if !fin.success() {
        return Err("«qemu-img» no ha podido juntar un disco.".into());
    }
    Ok(())
}

/// El disco entero, sin base debajo, en `carpeta/nombre`. Las capas se bajan a archivos que se quitan al acabar.
fn disco(discos: &Discos, volumen: &str, carpeta: &Path, nombre: &str) -> Result<Value, Error> {
    let mut capas: Vec<(String, &str)> = vec![];
    let hecho = (|| -> Result<Value, Error> {
        let mut siguiente = Some(volumen.to_owned());
        while let Some(v) = siguiente {
            if capas.len() >= CAPAS {
                return Err("El disco cuelga de demasiados discos.".into());
            }
            let capa = format!(".capa{}", capas.len());
            let ruta = carpeta.join(&capa);
            capas.push((capa, "raw"));
            io::copy(&mut discos.leer(&v)?, &mut File::create(&ruta)?)?;
            let mut primero = vec![];
            File::open(&ruta)?.take(1 << 16).read_to_end(&mut primero)?;
            if primero.starts_with(b"QFI\xfb") {
                capas.last_mut().ok_or("Sin capas.")?.1 = "qcow2";
            }
            siguiente = base_escrita(&primero);
        }
        // Cada copia apunta a la de debajo por su nombre aquí.
        for x in capas.windows(2) {
            let ((esta, f), (debajo, fd)) = (&x[0], &x[1]);
            qemu(
                carpeta,
                &["rebase", "-u", "-f", f, "-F", fd, "-b", debajo, "--", esta],
            )?;
        }
        let (primera, f) = capas.first().ok_or("Sin capas.")?;
        qemu(
            carpeta,
            &["convert", "-f", f, "-O", "qcow2", "--", primera, nombre],
        )?;
        let mut suma = Sha256::new();
        let mut entero = File::open(carpeta.join(nombre))?;
        let mut b = vec![0; 1 << 20];
        let mut bytes = 0;
        loop {
            let n = entero.read(&mut b)?;
            if n == 0 {
                break;
            }
            suma.update(&b[..n]);
            bytes += n as u64;
        }
        let sha256 = base16ct::lower::encode_string(&suma.finalize());
        Ok(json!({"archivo":nombre,"bytes":bytes,"sha256":sha256}))
    })();
    for (capa, _) in &capas {
        let _ = fs::remove_file(carpeta.join(capa));
    }
    hecho
}

fn filas<T>(
    bd: &Connection,
    sql: &str,
    p: impl Params,
    f: impl FnMut(&Row<'_>) -> rusqlite::Result<T>,
) -> Result<Vec<T>, Error> {
    Ok(bd
        .prepare(sql)?
        .query_map(p, f)?
        .collect::<rusqlite::Result<_>>()?)
}
/// Siempre el mismo para el mismo grupo, y sin barras ni nombres largos.
fn de_grupo(grupo: &str) -> String {
    format!("g-{}", &resumen(grupo.as_bytes())[..16])
}

/// Lo que no sale, para decirlo al acabar.
#[derive(Default)]
struct Fuera(BTreeSet<String>);
impl Fuera {
    fn pon(&mut self, t: impl Into<String>) {
        self.0.insert(t.into());
    }
}

struct Persona {
    id: i64,
    usuario: String,
    nombre: String,
    correo: String,
    rol: String,
    categoria: String,
    grupo: String,
}

/// Todo menos los discos. Las plantillas llevan, de momento, el nombre de su volumen.
fn centro(bd: &Connection, origen: &str, fuera: &mut Fuera) -> Result<Value, Error> {
    let categorias = filas(
        bd,
        "SELECT id,nombre,detalle FROM categorias ORDER BY id",
        [],
        |r| {
            Ok(
                json!({"id":r.get::<_,String>(0)?,"nombre":r.get::<_,String>(1)?,"detalle":r.get::<_,String>(2)?}),
            )
        },
    )?;
    let personas = filas(
        bd,
        "SELECT id,usuario,nombre,correo,rol,categoria,grupo FROM personas p WHERE activa=1
         AND NOT EXISTS(SELECT 1 FROM bajas b WHERE b.tipo='persona' AND b.clave=CAST(p.id AS TEXT)) ORDER BY id",
        [],
        |r| {
            Ok(Persona {
                id: r.get(0)?,
                usuario: r.get(1)?,
                nombre: r.get(2)?,
                correo: r.get(3)?,
                rol: r.get(4)?,
                categoria: r.get(5)?,
                grupo: r.get(6)?,
            })
        },
    )?;
    let desactivadas: i64 =
        bd.query_row("SELECT COUNT(*) FROM personas WHERE activa=0", [], |r| {
            r.get(0)
        })?;
    if desactivadas > 0 {
        fuera.pon(format!("{desactivadas} cuentas desactivadas."));
    }
    let hay: BTreeSet<String> = personas.iter().map(|p| p.id.to_string()).collect();

    // Los grupos apuntados y los que solo existen porque alguien está en ellos.
    let mut grupos: BTreeMap<String, (String, String, String, Vec<String>)> =
        filas(bd, "SELECT categoria,nombre,detalle FROM grupos", [], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get(2)?))
        })?
        .into_iter()
        .map(|(c, n, d)| (format!("{c}/{n}"), (c, n, d, vec![])))
        .collect();
    for p in personas.iter().filter(|p| !p.grupo.is_empty()) {
        grupos
            .entry(format!("{}/{}", p.categoria, p.grupo))
            .or_insert_with(|| (p.categoria.clone(), p.grupo.clone(), String::new(), vec![]));
    }
    let docencia = filas(
        bd,
        "SELECT p.categoria||'/'||d.grupo,CAST(p.id AS TEXT) FROM docencia d JOIN personas p ON p.id=d.persona WHERE p.rol='docente'",
        [],
        |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
    )?;
    for (g, p) in docencia {
        if let Some(x) = grupos.get_mut(&g).filter(|_| hay.contains(&p)) {
            x.3.push(p);
        }
    }
    if bd.prepare("SELECT 1 FROM secundarios")?.exists([])? {
        fuera.pon("Los grupos secundarios del alumnado.");
    }

    let externos: BTreeMap<i64, String> = filas(
        bd,
        "SELECT persona,externo FROM identidades ORDER BY cuando",
        [],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?
    .into_iter()
    .collect();
    let gente = personas
        .iter()
        .map(|p| {
            let mut x = json!({"id":p.id.to_string(),"usuario":p.usuario,"nombre":p.nombre,"correo":p.correo,"rol":p.rol});
            if p.grupo.is_empty() {
                x["categoria"] = json!(p.categoria);
            } else {
                x["grupo"] = json!(de_grupo(&format!("{}/{}", p.categoria, p.grupo)));
            }
            if let Some(e) = externos.get(&p.id) {
                x["externo"] = json!(e);
            }
            x
        })
        .collect::<Vec<_>>();

    // Un destinatario de aquí, con el número que lleva en la carpeta.
    let destino = |con: &str, valor: &str| -> Option<Value> {
        let valor = match con {
            "todos" | "rol" | "categoria" => valor.to_owned(),
            "grupo" => grupos.contains_key(valor).then(|| de_grupo(valor))?,
            "persona" => hay.contains(valor).then(|| valor.to_owned())?,
            _ => return None,
        };
        Some(json!({"con":con,"valor":valor}))
    };

    // La de fábrica ya la tiene el otro: solo va si la usa un despliegue.
    let plantillas = filas(
        bd,
        "SELECT id,nombre,detalle,volumen,coalesce(dueno,0),equipo,activa,coalesce(nvram,''),
         EXISTS(SELECT 1 FROM despliegue_piezas x WHERE x.plantilla=p.id) FROM plantillas p WHERE estado='lista' ORDER BY id",
        [],
        |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, i64>(4)?,
                r.get::<_, Option<String>>(5)?.unwrap_or_default(),
                r.get::<_, bool>(6)?,
                r.get::<_, String>(7)?,
                r.get::<_, bool>(8)?,
            ))
        },
    )?;
    let mut modelos = vec![];
    for (id, nombre, detalle, volumen, dueno, equipo, activa, nvram, usada) in plantillas {
        if !activa {
            fuera.pon(format!("La plantilla «{nombre}», que está desactivada."));
            continue;
        }
        if volumen.starts_with("base-") && !usada {
            continue;
        }
        if !nvram.is_empty() {
            fuera.pon(format!("Las variables UEFI de «{nombre}»."));
        }
        let equipo: Value = serde_json::from_str(&equipo).unwrap_or_default();
        let uefi = if matches!(equipo["firmware"].as_str(), Some("uefi" | "segura")) {
            "si"
        } else {
            "no"
        };
        let compartida = filas(
            bd,
            "SELECT con,valor FROM compartido WHERE tipo='plantilla' AND objeto=? ORDER BY con,valor",
            [&id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )?;
        let compartida = compartida
            .iter()
            .filter_map(|(c, v)| destino(c, v))
            .collect::<Vec<_>>();
        modelos.push(json!({"id":id,"nombre":nombre,"detalle":detalle,"dueno":dueno.to_string(),
            "so":equipo["so"].as_str().unwrap_or_default(),"uefi":uefi,"compartida":compartida,"volumen":volumen}));
    }

    let redes = filas(
        bd,
        "SELECT CAST(id AS TEXT),nombre,categoria||'/'||grupo,CAST(dueno AS TEXT),rango,dhcp FROM redes WHERE clase='grupo' ORDER BY id",
        [],
        |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
                r.get::<_, String>(4)?,
                r.get::<_, bool>(5)?,
            ))
        },
    )?
    .into_iter()
    .map(|(id, nombre, grupo, dueno, rango, dhcp)| {
        json!({"id":id,"nombre":nombre,"grupo":de_grupo(&grupo),"dueno":dueno,"rango":rango,"dhcp":dhcp})
    })
    .collect::<Vec<_>>();

    let lista = filas(
        bd,
        "SELECT id,nombre,detalle,coalesce(CAST(dueno AS TEXT),'') FROM despliegues WHERE borrando=0 ORDER BY creado",
        [],
        |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, String>(3)?,
            ))
        },
    )?;
    let mut despliegues = vec![];
    for (id, nombre, detalle, dueno) in lista {
        let para = filas(
            bd,
            "SELECT con,valor FROM despliegue_para WHERE despliegue=? AND con<>'sin' ORDER BY con,valor",
            [&id],
            |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)),
        )?;
        let para = para
            .iter()
            .filter_map(|(c, v)| destino(c, v))
            .collect::<Vec<_>>();
        let escritorios = filas(
            bd,
            "SELECT nombre,plantilla,ram,cpu,red FROM despliegue_piezas WHERE despliegue=? ORDER BY creado",
            [&id],
            |r| {
                Ok(
                    json!({"nombre":r.get::<_,String>(0)?,"plantilla":r.get::<_,String>(1)?,
                    "ram":r.get::<_,i64>(2)?,"cpu":r.get::<_,i64>(3)?,"red":r.get::<_,String>(4)?}),
                )
            },
        )?;
        despliegues.push(json!({"id":id,"nombre":nombre,"detalle":detalle,"dueno":dueno,"para":para,"escritorios":escritorios}));
    }

    let grupos = grupos
        .iter()
        .map(|(clave, (categoria, nombre, detalle, docentes))| {
            json!({"id":de_grupo(clave),"nombre":nombre,"detalle":detalle,"categoria":categoria,"docentes":docentes})
        })
        .collect::<Vec<_>>();
    Ok(
        json!({"version":1,"origen":origen,"categorias":categorias,"grupos":grupos,"personas":gente,
        "plantillas":modelos,"redes":redes,"despliegues":despliegues}),
    )
}

fn sacar(datos: &Path, discos: &Discos, carpeta: &Path, origen: &str) -> Result<(), Error> {
    let mut bd =
        Connection::open_with_flags(datos.join("portal.db"), OpenFlags::SQLITE_OPEN_READ_ONLY)
            .map_err(|_| "No encuentro los datos del portal. Revisa VDI_DATOS.")?;
    bd.busy_timeout(Duration::from_secs(3))?;
    fs::create_dir_all(carpeta)?;
    if fs::read_dir(carpeta)?.next().is_some() {
        return Err("La carpeta no está vacía.".into());
    }
    let mut fuera = Fuera::default();
    // Una sola lectura: lo que se escribe es de un mismo momento.
    let lectura = bd.transaction()?;
    let mut x = centro(&lectura, origen, &mut fuera).map_err(|e| {
        format!("No se ha podido leer la base ({e}). Si el portal está en marcha, páralo.")
    })?;
    lectura.finish()?;
    for (lista, _, max) in LISTAS {
        if x[lista].as_array().is_some_and(|l| l.len() > max) {
            return Err(format!("Hay más de {max} en «{lista}»: no caben en una mudanza.").into());
        }
    }
    let total = x["plantillas"].as_array().map_or(0, Vec::len);
    for (n, t) in x["plantillas"]
        .as_array_mut()
        .into_iter()
        .flatten()
        .enumerate()
    {
        let volumen = t["volumen"].as_str().unwrap_or_default().to_owned();
        let nombre = format!("{}.qcow2", t["id"].as_str().unwrap_or_default());
        println!("Disco {} de {total}: {}", n + 1, t["nombre"]);
        t["disco"] = disco(discos, &volumen, carpeta, &nombre)?;
        if let Some(o) = t.as_object_mut() {
            o.remove("volumen");
        }
    }
    // Lo último: sin «mudanza.json» la carpeta no vale.
    fs::write(carpeta.join(MANIFIESTO), serde_json::to_vec_pretty(&x)?)?;
    for (lista, _, _) in LISTAS {
        println!("{lista}: {}", x[lista].as_array().map_or(0, Vec::len));
    }
    println!("No van: las contraseñas ni los escritorios.");
    for t in &fuera.0 {
        println!("Tampoco: {t}");
    }
    println!(
        "Hecho en {}. Tiene datos personales: bórrala al terminar.",
        carpeta.display()
    );
    Ok(())
}

pub fn orden(args: Vec<String>) -> Result<(), Error> {
    let args: Vec<_> = args.iter().map(String::as_str).collect();
    let (carpeta, origen) = match args[..] {
        ["sacar", c] => (c, None),
        ["sacar", c, o] => (c, Some(o)),
        _ => return Err(USO.into()),
    };
    let datos = env::var_os("VDI_DATOS")
        .filter(|x| !x.is_empty())
        .map(PathBuf::from)
        .or_else(|| env::var_os("HOME").map(|h| Path::new(&h).join("vdi/datos")))
        .ok_or("Falta VDI_DATOS.")?;
    let origen = match origen {
        Some(o) => o.to_owned(),
        None => format!(
            "Pupitre de {}",
            fs::read_to_string("/proc/sys/kernel/hostname")?.trim()
        ),
    };
    let origen: String = origen.chars().take(60).collect();
    let uri = env::var("PUPITRE_LIBVIRT").unwrap_or_default();
    let simulados = datos.join(crate::solo::motor::DISCOS_DE_PRUEBA);
    let almacenes = Almacenes::abrir(
        &env::var("VDI_ALMACENES").unwrap_or_default(),
        &datos,
        Path::new(crate::motor::CARPETA),
    );
    let discos = if !uri.is_empty() {
        let prefijo = env::var("VDI_PREFIJO").unwrap_or_else(|_| "vdi".into());
        let a = Almacen::con_almacenes(&uri, crate::motor::POZO, &prefijo, almacenes);
        Discos::Libvirt(Box::new(a))
    } else if simulados.is_dir() {
        Discos::Archivos(simulados, almacenes)
    } else {
        return Err("Falta PUPITRE_LIBVIRT, la dirección de libvirt.".into());
    };
    sacar(&datos, &discos, Path::new(carpeta), &origen)
}
