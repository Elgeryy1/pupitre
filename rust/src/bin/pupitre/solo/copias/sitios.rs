//! Dónde está de verdad una carpeta: en este disco, en otro o en otro equipo. Y las órdenes para montar un NAS o un disco externo, que ejecuta quien administra.
//! Solo lee /proc, /sys y lo que udev deja a la vista.
use super::{Fallo, Res, formato, mal};
/// Dónde guarda los escritorios el motor de verdad.
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet, HashSet},
    fs,
    io::{self, Write},
    os::unix::fs::MetadataExt,
    path::{Path, PathBuf},
};
use unicode_general_category::{GeneralCategory::*, get_general_category};

pub(super) const RED: [&str; 13] = [
    "cifs",
    "smb3",
    "smbfs",
    "nfs",
    "nfs4",
    "fuse.sshfs",
    "9p",
    "ceph",
    "glusterfs",
    "fuse.glusterfs",
    "fuse.rclone",
    "davfs",
    "fuse.davfs2",
];
const MEMORIA: [&str; 3] = ["tmpfs", "ramfs", "devtmpfs"];
const PUNTO: &str = "/mnt/pupitre-copias";
const CLAVES: &str = "/etc/pupitre-copias.cred";

struct Montaje {
    numero: String,
    donde: String,
    tipo: String,
    origen: String,
}
fn limpio(s: &str) -> String {
    let (b, mut res, mut i) = (s.as_bytes(), Vec::new(), 0);
    while i < b.len() {
        if b[i] == b'\\'
            && let Some(n) = s
                .get(i + 1..i + 4)
                .and_then(|x| u8::from_str_radix(x, 8).ok())
        {
            res.push(n);
            i += 4;
        } else {
            res.push(b[i]);
            i += 1;
        }
    }
    String::from_utf8_lossy(&res).into_owned()
}
fn montajes(texto: &str) -> Vec<Montaje> {
    texto
        .lines()
        .filter_map(|l| {
            let (a, b) = l.split_once(" - ")?;
            let (mut a, mut b) = (a.split_whitespace().skip(2), b.split_whitespace());
            Some(Montaje {
                numero: a.next()?.into(),
                donde: limpio(a.nth(1)?),
                tipo: b.next()?.into(),
                origen: limpio(b.next()?),
            })
        })
        .collect()
}
/// El montaje en el que cae la ruta. Si hay varios en el mismo punto (montaje automático), el último.
fn montaje(ruta: &Path, l: Vec<Montaje>) -> Option<Montaje> {
    l.into_iter()
        .filter(|m| ruta.starts_with(&m.donde))
        .max_by_key(|m| m.donde.len())
}
fn actual() -> io::Result<Vec<Montaje>> {
    Ok(montajes(&fs::read_to_string("/proc/self/mountinfo")?))
}
/// La ruta de verdad, aunque el final todavía no exista.
pub(super) fn resolver(ruta: &Path) -> PathBuf {
    ruta.canonicalize()
        .unwrap_or_else(|_| match (ruta.parent(), ruta.file_name()) {
            (Some(p), Some(n)) => resolver(p).join(n),
            _ => ruta.to_owned(),
        })
}
pub(super) fn en_red(ruta: &Path) -> bool {
    actual()
        .ok()
        .and_then(|l| montaje(&resolver(ruta), l))
        .is_some_and(|m| RED.contains(&m.tipo.as_str()))
}
/// Discos de verdad que hay debajo de un dispositivo, atravesando particiones, LVM, RAID y cifrado.
fn fisicos(numero: &str, bloques: &Path) -> BTreeSet<String> {
    let Ok(d) = bloques.join(numero).canonicalize() else {
        return BTreeSet::new();
    };
    let debajo = fs::read_dir(d.join("slaves"))
        .map(|l| l.flatten().map(|x| x.path()).collect::<Vec<_>>())
        .unwrap_or_default();
    if debajo.is_empty() {
        let disco = if d.join("partition").exists() {
            d.parent().unwrap_or(&d)
        } else {
            &d
        };
        return [formato::nombre(disco)].into();
    }
    debajo
        .iter()
        .filter_map(|x| fs::read_to_string(x.join("dev")).ok())
        .flat_map(|n| fisicos(n.trim(), bloques))
        .collect()
}
fn discos(m: &Montaje) -> BTreeSet<String> {
    let bloques = Path::new("/sys/dev/block");
    if m.numero.starts_with("0:") && m.origen.starts_with("/dev/") {
        // btrfs no usa el número del disco
        return fs::metadata(&m.origen)
            .map(|x| {
                let n = x.rdev();
                let mayor = n >> 8 & 0xfff | n >> 32 & 0xffff_f000;
                let menor = n & 0xff | n >> 12 & 0xffff_ff00;
                fisicos(&format!("{mayor}:{menor}"), bloques)
            })
            .unwrap_or_default();
    }
    fisicos(&m.numero, bloques)
}
/// donde: red (otro equipo), otro (otro disco), mismo (que los escritorios), memoria o desconocido.
/// `escritorios` son las carpetas donde están sus discos. Si no se ven todas desde aquí, no se asegura que sea otro disco.
pub(super) fn sitio(ruta: &Path, escritorios: &[PathBuf]) -> Res<(&'static str, String)> {
    let Some(m) = montaje(&resolver(ruta), actual()?) else {
        return Ok(("desconocido", String::new()));
    };
    if RED.contains(&m.tipo.as_str()) {
        let equipo = m.origen.trim_start_matches('/').split(['/', ':']).next();
        return Ok(("red", equipo.unwrap_or_default().into()));
    }
    if MEMORIA.contains(&m.tipo.as_str()) {
        return Ok(("memoria", String::new()));
    }
    let aqui = discos(&m);
    let mut todas = !aqui.is_empty() && !escritorios.is_empty();
    for c in escritorios {
        // Una carpeta que no está aquí caería en el montaje de la raíz y diría lo que no es.
        let alli = if c.is_dir() {
            montaje(&resolver(c), actual()?).map(|m| discos(&m))
        } else {
            None
        };
        let alli = alli.unwrap_or_default();
        if !aqui.is_disjoint(&alli) {
            return Ok(("mismo", String::new()));
        }
        todas &= !alli.is_empty();
    }
    Ok((if todas { "otro" } else { "desconocido" }, String::new()))
}
/// Las carpetas de los escritorios que se pueden mirar desde el portal. Con el motor en otro equipo, ninguna.
pub(super) fn escritorios(uri: &str, otras: impl IntoIterator<Item = PathBuf>) -> Vec<PathBuf> {
    // `qemu:///system` es de aquí; `qemu+ssh://equipo/system`, no.
    if uri.split_once("://").is_some_and(|x| !x.1.starts_with('/')) {
        return vec![];
    }
    std::iter::once(PathBuf::from(crate::motor::CARPETA))
        .chain(otras)
        .collect()
}
/// (libre, total) en bytes, como `shutil.disk_usage`.
pub(super) fn espacio(ruta: &Path) -> Res<(u64, u64)> {
    let x = rustix::fs::statvfs(ruta).map_err(io::Error::from)?;
    Ok((x.f_frsize * x.f_bavail, x.f_frsize * x.f_blocks))
}
pub(super) struct Mirada {
    pub(super) donde: &'static str,
    pub(super) equipo: String,
    pub(super) escribe: bool,
    pub(super) libre: u64,
    pub(super) total: u64,
}
/// Prueba una carpeta que ya existe: dónde está, si se puede escribir y cuánto queda.
pub(super) fn mirar(c: &Path, escritorios: &[PathBuf]) -> Res<Mirada> {
    let prueba = c.join(format!(".pupitre-{:08x}", rand::random::<u32>()));
    let texto = b"Prueba de escritura. Se puede borrar.\n";
    let escribe = formato::crear(&prueba)
        .and_then(|mut f| f.write_all(texto))
        .and_then(|()| fs::read(&prueba))
        .is_ok_and(|b| !b.is_empty());
    let quitada = match fs::remove_file(&prueba) {
        Err(e) => e.kind() == io::ErrorKind::NotFound,
        Ok(()) => true,
    };
    let ((donde, equipo), (libre, total)) = (sitio(c, escritorios)?, espacio(c)?);
    Ok(Mirada {
        donde,
        equipo,
        escribe: escribe && quitada,
        libre,
        total,
    })
}

// Montar
/// Los que no guardan dueños (los tres últimos) necesitan que se les diga al montar.
fn externo(tipo: &str) -> Option<&'static str> {
    Some(match tipo {
        "ext4" | "xfs" | "btrfs" => "",
        "exfat" => "exfat",
        "ntfs" => "ntfs3",
        "vfat" => "vfat",
        _ => return None,
    })
}
/// Particiones con formato que no usa nadie: candidatas a disco de copias.
pub(super) fn externos() -> Res<Vec<Value>> {
    externos_en(
        Path::new("/run/udev/data"),
        Path::new("/sys/class/block"),
        Path::new("/dev/disk/by-uuid"),
        actual()?.into_iter().map(|m| m.numero).collect(),
    )
}
fn externos_en(
    udev: &Path,
    bloques: &Path,
    uuids: &Path,
    usados: HashSet<String>,
) -> Res<Vec<Value>> {
    let Ok(l) = fs::read_dir(uuids) else {
        return Ok(vec![]);
    };
    let mut l = l.flatten().map(|x| x.path()).collect::<Vec<_>>();
    l.sort();
    Ok(l.iter()
        .filter_map(|x| {
            let id = x.file_name()?.to_str().filter(|s| !s.starts_with('.'))?;
            let n = formato::nombre(&resolver(x));
            let d = bloques.join(&n);
            let numero = fs::read_to_string(d.join("dev")).ok()?.trim().to_owned();
            let ficha = fs::read(udev.join(format!("b{numero}"))).ok()?;
            let ficha = String::from_utf8_lossy(&ficha);
            let ficha = ficha
                .lines()
                .filter_map(|l| l.strip_prefix("E:")?.split_once('='))
                .collect::<BTreeMap<_, _>>();
            let sectores = fs::read_to_string(d.join("size")).ok()?;
            let tam = sectores.trim().parse::<u64>().ok()?.checked_mul(512)?;
            let tipo = *ficha.get("ID_FS_TYPE")?;
            let ocupado = fs::read_dir(d.join("holders")).is_ok_and(|mut l| l.next().is_some());
            if externo(tipo).is_none() || usados.contains(&numero) || tam < 8 << 30 || ocupado {
                return None;
            }
            let de = |k| ficha.get(k).copied().filter(|s| !s.is_empty());
            let nombre = de("ID_FS_LABEL").or_else(|| de("ID_MODEL")).unwrap_or(&n);
            let nombre = nombre
                .replace('_', " ")
                .chars()
                .take(60)
                .collect::<String>();
            Some(json!({"id":id,"tipo":tipo,"tam":tam,"nombre":nombre}))
        })
        .collect())
}

/// Como `strip` de Python, que también quita los separadores de control.
pub(super) fn pelar(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c))
}
fn equipo_valido(s: &str) -> bool {
    let extremo = |c: Option<char>| c.is_some_and(|c| c.is_ascii_alphanumeric());
    s.len() <= 252
        && extremo(s.chars().next())
        && extremo(s.chars().next_back())
        && s.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b".-".contains(&b))
}
fn compartida_valida(s: &str) -> bool {
    let letra = |c: char| {
        c == '_'
            || matches!(
                get_general_category(c),
                UppercaseLetter
                    | LowercaseLetter
                    | TitlecaseLetter
                    | ModifierLetter
                    | OtherLetter
                    | DecimalNumber
                    | LetterNumber
                    | OtherNumber
            )
    };
    s.chars().count() <= 200
        && !s.ends_with(' ')
        && s.split('/')
            .all(|t| t.starts_with(letra) && t.chars().all(|c| letra(c) || " .+-".contains(c)))
}
fn quien(campo: &str) -> Res<String> {
    fs::read_to_string("/proc/self/status")?
        .lines()
        .find_map(|l| l.strip_prefix(campo)?.split_whitespace().next())
        .map(str::to_owned)
        .ok_or_else(|| Fallo::Interno("No se sabe con qué usuario corre el portal.".into()))
}
/// Pasos para quien administra. El portal no ejecuta nada de esto: necesita permisos que no tiene.
pub(super) fn ordenes(d: &Value) -> Res<Value> {
    ordenes_con(d, &quien("Uid:")?, &quien("Gid:")?, externos)
}
fn ordenes_con(
    d: &Value,
    uid: &str,
    gid: &str,
    externos: impl Fn() -> Res<Vec<Value>>,
) -> Res<Value> {
    let dueno = format!("uid={uid},gid={gid},file_mode=0600,dir_mode=0700");
    let siempre = "nofail,x-systemd.automount,x-systemd.mount-timeout=30";
    let mut pasos = Vec::new();
    let mut paso = |texto: &str, orden: String| pasos.push(json!({"texto":texto,"orden":orden}));
    let mut permiso = None;
    let linea = match d["tipo"].as_str() {
        Some(tipo @ ("smb" | "nfs")) => {
            let equipo = pelar(d["equipo"].as_str().unwrap_or_default());
            if !equipo_valido(equipo) {
                return mal(
                    "Escribe el nombre del NAS en la red o su dirección, por ejemplo nas.local o 192.168.1.20.",
                );
            }
            let ruta = pelar(d["compartida"].as_str().unwrap_or_default()).replace('\\', "/");
            let ruta = ruta.trim_matches('/');
            if !compartida_valida(ruta) {
                return mal(
                    "Escribe la carpeta compartida como sale en el NAS, por ejemplo copias. Solo letras, números, espacios, puntos y guiones.",
                );
            }
            let plano = ruta.replace(' ', "\\040");
            let instala = "Instala lo que hace falta para hablar con el NAS.";
            if tipo == "smb" {
                paso(instala, "sudo apt install -y cifs-utils".into());
                paso(
                    "Guarda el usuario y la contraseña del NAS. Te los pregunta la terminal y solo los puede leer el sistema: el portal no los ve.",
                    format!(
                        r#"sudo bash -c 'umask 077; read -rp "Usuario del NAS: " u; read -rsp "Contraseña: " c; echo; printf "username=%s\npassword=%s\n" "$u" "$c" >{CLAVES}'"#
                    ),
                );
                format!(
                    "//{equipo}/{plano} {PUNTO} cifs credentials={CLAVES},{dueno},_netdev,{siempre} 0 0"
                )
            } else {
                paso(instala, "sudo apt install -y nfs-common".into());
                permiso = Some(
                    "Deja que el portal escriba en ella. Si el NAS no lo permite, hazlo en él: da permiso de escritura a la carpeta para este servidor.",
                );
                format!(
                    "{equipo}:/{plano} {PUNTO} nfs soft,timeo=150,retrans=3,_netdev,{siempre} 0 0"
                )
            }
        }
        Some("disco") => {
            let l = externos()?;
            let x = l.iter().find(|x| x["id"] == d["disco"]);
            let id = x.and_then(|x| x["id"].as_str()).filter(|s| {
                (4..=40).contains(&s.len())
                    && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
            });
            let tipo = x.and_then(|x| x["tipo"].as_str()).unwrap_or_default();
            let (Some(id), Some(nuestro)) = (id, externo(tipo)) else {
                return mal("Elige un disco de la lista.");
            };
            if nuestro.is_empty() {
                permiso = Some("Deja que el portal escriba en ella.");
                format!("UUID={id} {PUNTO} {tipo} {siempre} 0 0")
            } else {
                format!("UUID={id} {PUNTO} {nuestro} uid={uid},gid={gid},umask=077,{siempre} 0 0")
            }
        }
        _ => return mal("Elige dónde quieres guardar las copias."),
    };
    // Se puede repetir: quita la línea anterior de esta carpeta antes de poner la nueva, y deja una copia del archivo.
    let linea = linea.replace('\'', r#"'"'"'"#);
    paso(
        "Conecta la carpeta. Se volverá a conectar sola cada vez que arranque el servidor.",
        format!(
            r"sudo mkdir -p {PUNTO} && sudo sed -i.antes-de-pupitre '\# {PUNTO} #d' /etc/fstab && echo '{linea}' | sudo tee -a /etc/fstab >/dev/null && sudo systemctl daemon-reload && sudo mount {PUNTO}"
        ),
    );
    if let Some(texto) = permiso {
        paso(
            texto,
            format!("sudo chown {uid}:{gid} {PUNTO} && sudo chmod 700 {PUNTO}"),
        );
    }
    Ok(json!({"pasos":pasos,"carpeta":PUNTO}))
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn el_ultimo_montaje_manda() {
        let t = "1 0 8:1 / / rw - ext4 /dev/sda1 rw\n2 1 0:5 / /mnt/a\\040b rw - autofs x rw\n3 2 0:6 / /mnt/a\\040b rw - cifs //nas/copias rw\n4 1 0:7 / /mnt/a rw - tmpfs t rw";
        for (ruta, tipo) in [
            ("/mnt/a b/c", "cifs"),
            ("/mnt/a", "tmpfs"),
            ("/mnt/ab", "ext4"),
        ] {
            let m = montaje(Path::new(ruta), montajes(t)).map(|m| m.tipo);
            assert_eq!(m.as_deref(), Some(tipo), "{ruta}");
        }
    }
    #[test]
    fn mismo_disco_que_los_escritorios() -> Result<(), Fallo> {
        // Junto al código y no en /tmp, que suele estar en memoria.
        let d = tempfile::tempdir_in(env!("CARGO_MANIFEST_DIR"))?;
        let (copias, discos) = (d.path().join("copias"), d.path().join("discos"));
        fs::create_dir(&copias)?;
        fs::create_dir(&discos)?;
        let falta = d.path().join("no-esta");
        let donde = |l: &[PathBuf]| sitio(&copias, l).map(|x| x.0);
        assert_eq!(donde(std::slice::from_ref(&discos))?, "mismo");
        // Basta con que un almacén comparta disco.
        assert_eq!(donde(&[falta.clone(), discos.clone()])?, "mismo");
        // Lo que no se ve no se compara.
        assert_eq!(donde(&[falta])?, "desconocido");
        assert_eq!(donde(&[])?, "desconocido");
        // Con el motor en otro equipo no se mira nada, aunque haya carpetas que se llamen igual.
        for uri in [
            "qemu+ssh://usuario@equipo/system",
            "qemu+tcp://equipo/system",
        ] {
            assert!(escritorios(uri, [discos.clone()]).is_empty(), "{uri}");
        }
        for uri in ["", "qemu:///system", "qemu+unix:///system?socket=/x"] {
            assert!(
                escritorios(uri, [discos.clone()]).contains(&discos),
                "{uri}"
            );
        }
        Ok(())
    }
    #[test]
    fn ordenes_de_un_disco() -> Result<(), Fallo> {
        let hay =
            |tipo: &'static str, id: &'static str| move || Ok(vec![json!({"id":id,"tipo":tipo})]);
        let d = json!({"tipo":"disco","disco":"AB-12"});
        let x = ordenes_con(&d, "7", "8", hay("exfat", "AB-12"))?;
        assert_eq!(x["pasos"].as_array().map(Vec::len), Some(1));
        assert!(x["pasos"][0]["orden"].as_str().is_some_and(|s| {
            s.contains("echo 'UUID=AB-12 /mnt/pupitre-copias exfat uid=7,gid=8,umask=077,nofail,")
        }));
        let x = ordenes_con(&d, "7", "8", hay("ext4", "AB-12"))?;
        assert!(
            x["pasos"][1]["orden"]
                .as_str()
                .is_some_and(|s| s.starts_with("sudo chown 7:8 "))
        );
        assert!(ordenes_con(&d, "7", "8", hay("ext4", "otro")).is_err());
        assert!(
            ordenes_con(
                &json!({"tipo":"disco","disco":"a;b c"}),
                "7",
                "8",
                hay("ext4", "a;b c")
            )
            .is_err()
        );
        Ok(())
    }
}
