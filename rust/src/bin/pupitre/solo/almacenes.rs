//! Más carpetas de discos aparte de la de siempre: qué almacenes permite la configuración del servidor, cuáles están montados,
//! dónde está cada disco y dónde se pone uno nuevo. Lo usan el motor real y el simulado; el navegador solo elige por nombre.
//!
//! Se permiten con `VDI_ALMACENES="Grande=/srv/grande;Rápido=/srv/rapido"`. Dentro de cada carpeta, Pupitre deja una señal
//! (`.pupitre-almacen`) y guarda los discos en `discos/`. Sin la señal, la carpeta es el punto de montaje vacío: no se escribe.
use serde::{Deserialize, Serialize};
use std::{
    collections::{BTreeMap, BTreeSet},
    io::Write,
    os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt},
    path::{Path, PathBuf},
    sync::{Arc, Mutex, MutexGuard, PoisonError},
};

pub(crate) const PRINCIPAL: &str = "Principal";
pub(crate) const SENAL: &str = ".pupitre-almacen";
pub(crate) const USOS: [&str; 2] = ["escritorios", "plantillas"];

#[derive(Clone, Serialize, Deserialize)]
pub(crate) struct Apunte {
    pub almacen: String,
    /// La última ficha que dio libvirt: con el almacén desmontado, el disco sigue contando.
    #[serde(default)]
    pub ficha: String,
    /// Lo ha creado Pupitre: en un almacén de más no se borra nada que no lo sea.
    #[serde(default)]
    pub creado: bool,
}
#[derive(Default, Serialize, Deserialize)]
struct Memoria {
    /// Nombre del almacén: su señal y su carpeta.
    admitidos: BTreeMap<String, (String, String)>,
    usos: BTreeMap<String, String>,
    discos: BTreeMap<String, Apunte>,
}
#[derive(Default)]
pub(crate) struct Almacenes {
    lista: Vec<(String, PathBuf)>,
    archivo: Option<PathBuf>,
    /// Carpetas que ya usa el portal: ningún almacén puede estar dentro ni contenerlas.
    ajenas: Vec<PathBuf>,
    memoria: Mutex<Memoria>,
    /// Dónde poner un disco concreto, sin mirar los usos: al moverlo y en las copias en marcha.
    destinos: Mutex<BTreeMap<String, Option<String>>>,
}

fn coger<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}
fn nombre_valido(n: &str) -> bool {
    n == n.trim()
        && (1..=30).contains(&n.chars().count())
        && !n.eq_ignore_ascii_case(PRINCIPAL)
        && n.chars().all(|c| c.is_alphanumeric() || " _-.".contains(c))
}
/// `Nombre=/carpeta;Otro=/carpeta`. Lo mal escrito se dice y se deja fuera.
pub(crate) fn leer_lista(texto: &str) -> (Vec<(String, PathBuf)>, Vec<String>) {
    let (mut res, mut mal) = (Vec::<(String, PathBuf)>::new(), vec![]);
    for trozo in texto.split(';').map(str::trim).filter(|t| !t.is_empty()) {
        let (n, c) = trozo.split_once('=').unwrap_or((trozo, ""));
        let (n, c) = (n.trim(), Path::new(c.trim()));
        let bueno = nombre_valido(n)
            && c.is_absolute()
            && !c.components().any(|x| x.as_os_str() == "..")
            && !res.iter().any(|x| x.0.eq_ignore_ascii_case(n));
        if bueno {
            res.push((n.to_owned(), c.to_path_buf()));
        } else {
            mal.push(trozo.to_owned());
        }
    }
    (res, mal)
}
/// Solo al compilar para desarrollo: las pruebas usan carpetas del mismo disco.
fn sin_montar() -> bool {
    cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_SIN_MONTAR").is_some()
}
fn disco_de(c: &Path) -> Option<u64> {
    std::fs::metadata(c).ok().map(|m| m.dev())
}
fn escribir_nuevo(c: &Path, dato: &[u8]) -> std::io::Result<()> {
    let mut f = std::fs::File::options()
        .write(true)
        .create_new(true)
        .mode(0o644)
        .open(c)?;
    // En un disco lleno el archivo se crea pero no se escribe: a medias no se deja.
    f.write_all(dato)
        .and_then(|()| f.sync_all())
        .inspect_err(|_| drop(std::fs::remove_file(c)))
}
/// La señal de esa carpeta; si no la tiene, se le pone.
fn sellar(c: &Path) -> Result<String, String> {
    let no = |_| "el portal no puede escribir en ella.".to_owned();
    let sin_sitio = |e: std::io::Error| match e.kind() {
        std::io::ErrorKind::StorageFull => "no queda sitio en ella. Libera sitio.".to_owned(),
        _ => no(e),
    };
    let ruta = c.join(SENAL);
    match std::fs::read_to_string(&ruta) {
        // La de un servidor que se está rehaciendo.
        Ok(s) if s.trim().len() == 32 && s.trim().bytes().all(|b| b.is_ascii_hexdigit()) => {
            return Ok(s.trim().to_owned());
        }
        // Vacía: se cortó al escribirla, casi siempre porque no quedaba sitio.
        Ok(s) if s.is_empty() => std::fs::remove_file(&ruta).map_err(no)?,
        Ok(_) => return Err("su señal no es de Pupitre.".into()),
        Err(_) => {}
    }
    let s = format!("{:032x}", rand::random::<u128>());
    escribir_nuevo(&ruta, s.as_bytes()).map_err(sin_sitio)?;
    Ok(s)
}
/// (total, libre) en bytes de la carpeta.
pub(crate) fn medir(c: &Path) -> Option<(i64, i64)> {
    let d = rustix::fs::statvfs(c).ok()?;
    let en = |bloques: u64| i64::try_from(d.f_frsize.saturating_mul(bloques)).ok();
    Some((en(d.f_blocks)?, en(d.f_bavail)?))
}

impl Almacenes {
    /// Sin almacenes de más: todo como siempre.
    pub fn ninguno() -> Arc<Self> {
        Arc::default()
    }
    pub fn abrir(texto: &str, datos: &Path, principal: &Path) -> Arc<Self> {
        let (lista, mal) = leer_lista(texto);
        for m in mal {
            eprintln!("VDI_ALMACENES no se entiende y se deja fuera: {m}");
        }
        let archivo = datos.join("almacenes.json");
        let memoria = std::fs::read(&archivo)
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        let yo = Arc::new(Self {
            lista,
            archivo: Some(archivo),
            ajenas: vec![datos.to_path_buf(), principal.to_path_buf()],
            memoria: Mutex::new(memoria),
            destinos: Mutex::default(),
        });
        for (n, _) in &yo.lista {
            if let Err(e) = yo.estado(n) {
                eprintln!("{e}");
            }
        }
        yo
    }
    pub fn hay(&self) -> bool {
        !self.lista.is_empty() || !coger(&self.memoria).discos.is_empty()
    }
    /// Los de la configuración y los que ya no están pero aún tienen discos.
    pub fn nombres(&self) -> Vec<String> {
        let mut res: Vec<_> = self.lista.iter().map(|x| x.0.clone()).collect();
        let perdidos: BTreeSet<_> = coger(&self.memoria)
            .discos
            .values()
            .map(|a| a.almacen.clone())
            .filter(|a| !res.contains(a))
            .collect();
        res.extend(perdidos);
        res
    }
    /// Donde van los discos de ese almacén. Aunque no esté montado.
    pub fn carpeta(&self, nombre: &str) -> Option<PathBuf> {
        let c = self.lista.iter().find(|x| x.0 == nombre)?;
        Some(c.1.join("discos"))
    }
    pub fn raiz(&self, nombre: &str) -> Option<PathBuf> {
        Some(self.lista.iter().find(|x| x.0 == nombre)?.1.clone())
    }
    /// El identificador que distingue su pozo de libvirt.
    pub fn marca(&self, nombre: &str) -> Option<String> {
        Some(coger(&self.memoria).admitidos.get(nombre)?.0.clone())
    }
    /// Está permitido y montado. La primera vez que lo está, se comprueba y se le pone la señal.
    pub fn estado(&self, nombre: &str) -> Result<(), String> {
        let Some((_, c)) = self.lista.iter().find(|x| x.0 == nombre) else {
            return Err(format!(
                "El almacén «{nombre}» ya no está en la configuración del servidor."
            ));
        };
        let suelto = || {
            format!("El almacén «{nombre}» no está montado. Avisa a quien administra el servidor.")
        };
        let mut m = coger(&self.memoria);
        if let Some((senal, ruta)) = m.admitidos.get(nombre) {
            let esta = std::fs::read_to_string(c.join(SENAL)).is_ok_and(|s| s.trim() == senal)
                && c.join("discos").is_dir();
            if esta {
                if Path::new(ruta) != c {
                    let senal = senal.clone();
                    let ruta = c.to_string_lossy().into_owned();
                    m.admitidos.insert(nombre.into(), (senal, ruta));
                    self.guardar(&m);
                }
                return Ok(());
            }
            // Cambiar de carpeta solo vale si no quedan discos en la de antes.
            if Path::new(ruta) == c || m.discos.values().any(|a| a.almacen == nombre) {
                return Err(suelto());
            }
        }
        let senal = self
            .admitir(&m, c)
            .map_err(|e| format!("El almacén «{nombre}» no se puede usar: {e}"))?;
        m.admitidos
            .insert(nombre.into(), (senal, c.to_string_lossy().into_owned()));
        self.guardar(&m);
        Ok(())
    }
    fn admitir(&self, m: &Memoria, carpeta: &Path) -> Result<String, String> {
        let c = carpeta
            .canonicalize()
            .ok()
            .filter(|c| c.is_dir())
            .ok_or("la carpeta no existe.")?;
        let cruza = |o: &Path| {
            let o = o.canonicalize().unwrap_or_else(|_| o.to_path_buf());
            c.starts_with(&o) || o.starts_with(&c)
        };
        let otros = self.lista.iter().filter(|x| x.1 != carpeta);
        if self.ajenas.iter().any(|o| cruza(o)) || otros.clone().any(|x| cruza(&x.1)) {
            return Err("esa carpeta ya se usa para otra cosa.".into());
        }
        if !sin_montar() {
            let suyo = disco_de(&c);
            if suyo == disco_de(Path::new("/")) {
                return Err("no está montada: está en el disco del sistema.".into());
            }
            let admitidos = otros.filter(|x| m.admitidos.contains_key(&x.0));
            let usados = self
                .ajenas
                .iter()
                .map(PathBuf::as_path)
                .chain(admitidos.map(|x| x.1.as_path()));
            if usados.filter_map(disco_de).any(|d| Some(d) == suyo) {
                return Err("es el mismo disco que ya usa Pupitre.".into());
            }
        }
        let no = |_| "el portal no puede escribir en ella.".to_owned();
        let senal = sellar(&c)?;
        let discos = c.join("discos");
        match std::fs::create_dir(&discos) {
            Ok(()) => {
                std::fs::set_permissions(&discos, PermissionsExt::from_mode(0o711)).map_err(no)?
            }
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => {}
            Err(e) => return Err(no(e)),
        }
        // libvirt tiene que poder llegar hasta los discos.
        let abierta = std::fs::metadata(&c).map_err(no)?.permissions().mode();
        if abierta & 0o001 == 0 {
            std::fs::set_permissions(&c, PermissionsExt::from_mode(abierta | 0o011)).map_err(no)?;
        }
        let prueba = c.join(format!(".pupitre-{:08x}", rand::random::<u32>()));
        escribir_nuevo(&prueba, b"Prueba de escritura.\n").map_err(no)?;
        std::fs::remove_file(prueba).map_err(no)?;
        Ok(senal)
    }
    fn guardar(&self, m: &Memoria) {
        let Some(a) = &self.archivo else { return };
        let tmp = a.with_extension("json.nuevo");
        let hecho = serde_json::to_vec(m)
            .map_err(std::io::Error::other)
            .and_then(|b| {
                let mut f = std::fs::File::options()
                    .write(true)
                    .create(true)
                    .truncate(true)
                    .mode(0o600)
                    .open(&tmp)?;
                f.write_all(&b)?;
                f.sync_all()?;
                std::fs::rename(&tmp, a)
            });
        if let Err(e) = hecho {
            eprintln!("No se ha podido apuntar dónde están los discos: {e}");
        }
    }

    pub fn uso(&self, uso: &str) -> Option<String> {
        coger(&self.memoria).usos.get(uso).cloned()
    }
    pub fn usar(&self, uso: &str, almacen: Option<&str>) {
        let mut m = coger(&self.memoria);
        match almacen {
            Some(a) => m.usos.insert(uso.into(), a.into()),
            None => m.usos.remove(uso),
        };
        self.guardar(&m);
    }

    /// El almacén donde está un disco; `None`, el de siempre.
    pub fn donde(&self, volumen: &str) -> Option<String> {
        Some(coger(&self.memoria).discos.get(volumen)?.almacen.clone())
    }
    /// Por qué no se puede usar ese disco ahora.
    pub fn averia(&self, volumen: &str) -> Option<String> {
        self.estado(&self.donde(volumen)?).err()
    }
    pub fn creado(&self, volumen: &str) -> bool {
        coger(&self.memoria)
            .discos
            .get(volumen)
            .is_some_and(|a| a.creado)
    }
    /// Antes de crearlo: que ni un corte a mitad lo deje sin dueño.
    pub fn intencion(&self, volumen: &str, almacen: &str) {
        let mut m = coger(&self.memoria);
        let nuevo = Apunte {
            almacen: almacen.into(),
            ficha: String::new(),
            creado: true,
        };
        m.discos.insert(volumen.into(), nuevo);
        self.guardar(&m);
    }
    pub fn olvidar(&self, volumen: &str) {
        let mut m = coger(&self.memoria);
        if m.discos.remove(volumen).is_some() {
            self.guardar(&m);
        }
    }
    /// Lo que se ha visto ahora mismo en un almacén montado: (nombre, ficha). Con `tamano` solo se escribe si algo cambia de verdad.
    pub fn visto(&self, almacen: &str, fichas: Vec<(String, String, String)>) {
        let mut m = coger(&self.memoria);
        let hay: BTreeSet<_> = fichas.iter().map(|x| x.0.clone()).collect();
        let antes = m.discos.len();
        // Lo que se está creando aún no sale en la lista y su apunte no se puede perder.
        m.discos
            .retain(|n, a| a.almacen != almacen || hay.contains(n) || a.ficha.is_empty());
        let mut cambia = antes != m.discos.len();
        for (nombre, ficha, huella) in fichas {
            let creado = m.discos.get(&nombre).is_some_and(|a| a.creado);
            let viejo = m.discos.get(&nombre);
            cambia |= viejo.is_none_or(|a| {
                a.almacen != almacen || !a.ficha.contains(&huella) || a.ficha.is_empty()
            });
            let a = Apunte {
                almacen: almacen.into(),
                ficha,
                creado,
            };
            m.discos.insert(nombre, a);
        }
        if cambia {
            self.guardar(&m);
        }
    }
    /// Lo último que se vio en ese almacén.
    pub fn apuntes(&self, almacen: &str) -> Vec<(String, Apunte)> {
        let m = coger(&self.memoria);
        let suyos = m.discos.iter().filter(|x| x.1.almacen == almacen);
        suyos.map(|(n, a)| (n.clone(), a.clone())).collect()
    }

    /// Fija dónde irá ese disco; `None`, en el de siempre. Se quita con `libre`.
    pub fn destino(&self, volumen: &str, almacen: Option<&str>) {
        coger(&self.destinos).insert(volumen.into(), almacen.map(str::to_owned));
    }
    pub fn libre(&self, volumen: &str) {
        coger(&self.destinos).remove(volumen);
    }
    /// El almacén que le toca a un disco nuevo por lo que es.
    pub fn categoria(&self, nuevo: &str) -> Option<String> {
        if !nuevo.ends_with(".qcow2") || nuevo.contains("-medio-") {
            return None;
        }
        let de_plantilla = nuevo.contains("-plantilla-") || nuevo.starts_with("base-");
        self.uso(USOS[usize::from(de_plantilla)])
    }
    /// El sitio más justo entre el de siempre y los que se están usando.
    pub fn minimo(&self, principal: (i64, i64)) -> (i64, i64) {
        let usados = self.nombres().into_iter().filter(|n| {
            USOS.iter().any(|u| self.uso(u).as_deref() == Some(n)) || !self.apuntes(n).is_empty()
        });
        let otros = usados.filter_map(|n| self.espacio(&n));
        otros.fold(principal, |a, b| if b.1 < a.1 { b } else { a })
    }
    /// Dónde poner un disco nuevo. `existentes` son los nombres que ya hay, en cualquier almacén.
    pub fn elegir(
        &self,
        nuevo: &str,
        origen: Option<&str>,
        prefijo: &str,
        existentes: &[String],
    ) -> Option<String> {
        if let Some(d) = coger(&self.destinos).get(nuevo) {
            return d.clone();
        }
        // Medios, variables de arranque y firmware: pequeños y siempre en el de siempre. Las plantillas, al suyo.
        let plantilla = |n: &str| n.contains("-plantilla-") || n.starts_with("base-");
        if !nuevo.ends_with(".qcow2") || nuevo.contains("-medio-") || plantilla(nuevo) {
            return self.categoria(nuevo);
        }
        // Todo lo de un escritorio va junto: si se movió, sus puntos y sus discos nuevos le siguen.
        let raiz = |n: &str| {
            let resto = n.strip_prefix(prefijo)?.strip_prefix('-')?;
            let id = resto.split_once('-')?.0;
            (!matches!(id, "copia" | "prueba")).then(|| format!("{prefijo}-{id}-"))
        };
        if let Some(r) = raiz(nuevo)
            && let Some(h) = existentes
                .iter()
                .find(|n| n.starts_with(&r) && n.ends_with(".qcow2"))
        {
            return self.donde(h);
        }
        if let Some(o) = origen.filter(|o| !plantilla(o) && existentes.iter().any(|n| n == o)) {
            return self.donde(o);
        }
        self.uso(USOS[0])
    }
    /// (total, libre). `None` si no está montado.
    pub fn espacio(&self, almacen: &str) -> Option<(i64, i64)> {
        self.estado(almacen).ok()?;
        let c = self.raiz(almacen)?;
        let (total, libre) = medir(&c)?;
        // Las pruebas lo llenan con un archivo dentro.
        let lleno = cfg!(debug_assertions) && c.join("lleno").exists();
        Some((total, if lleno { libre.min(4 << 30) } else { libre }))
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn la_lista_solo_admite_nombres_y_carpetas_completas() {
        let (l, mal) = leer_lista(
            " Grande = /srv/g ;Rápido=/srv/r;Principal=/x;a/b=/x;c=relativa;d=/x/../y;grande=/z;;solo",
        );
        assert_eq!(
            l,
            [
                ("Grande".into(), PathBuf::from("/srv/g")),
                ("Rápido".into(), PathBuf::from("/srv/r"))
            ]
        );
        assert_eq!(mal.len(), 6);
    }

    #[test]
    fn cada_disco_va_donde_le_toca() {
        let a = Almacenes::default();
        a.usar("escritorios", Some("R"));
        a.usar("plantillas", Some("G"));
        let hay = |n: &[&str]| n.iter().map(|x| x.to_string()).collect::<Vec<_>>();
        let elegir = |n: &str, o, h: &[&str]| a.elegir(n, o, "vdi", &hay(h));
        assert_eq!(elegir("vdi-e1-g1.qcow2", None, &[]), Some("R".into()));
        assert_eq!(elegir("vdi-plantilla-x.qcow2", None, &[]), Some("G".into()));
        assert_eq!(elegir("base-debian.qcow2", None, &[]), Some("G".into()));
        assert_eq!(elegir("vdi-medio-3.iso", None, &[]), None);
        assert_eq!(elegir("vdi-e1-ab-vars.fd", None, &[]), None);
        // Ya tiene un disco en el de siempre: el siguiente va con él.
        assert_eq!(elegir("vdi-e1-g2.qcow2", None, &["vdi-e1-g1.qcow2"]), None);
        a.intencion("vdi-e2-g1.qcow2", "G");
        let hermano = ["vdi-e2-g1.qcow2"];
        assert_eq!(elegir("vdi-e2-pz.qcow2", None, &hermano), Some("G".into()));
        // La copia en marcha, con su origen.
        let de = Some("vdi-e2-g1.qcow2");
        assert_eq!(elegir("vdi-copia-9.qcow2", de, &hermano), Some("G".into()));
        a.destino("vdi-e1-g3.qcow2", Some("G"));
        assert_eq!(elegir("vdi-e1-g3.qcow2", None, &[]), Some("G".into()));
    }

    #[test]
    fn sin_la_senal_no_esta_montado_y_no_se_crea_nada() {
        let t = tempfile::tempdir().unwrap();
        let (datos, otro) = (t.path().join("datos"), t.path().join("otro"));
        for c in [&datos, &otro] {
            std::fs::create_dir(c).unwrap();
        }
        let texto = format!("Grande={}", otro.display());
        // En el mismo disco que el sistema o que los datos no se admite, salvo en las pruebas.
        let a = Almacenes::abrir(&texto, &datos, &datos);
        if std::env::var_os("VDI_PRUEBA_SIN_MONTAR").is_none() {
            assert!(a.estado("Grande").unwrap_err().contains("no se puede usar"));
            assert!(!otro.join(SENAL).exists());
            let senal = "0".repeat(32);
            std::fs::write(otro.join(SENAL), &senal).unwrap();
            std::fs::create_dir(otro.join("discos")).unwrap();
            let memoria = json_admitido("Grande", &senal, &otro);
            std::fs::write(datos.join("almacenes.json"), memoria).unwrap();
            let a = Almacenes::abrir(&texto, &datos, &datos);
            a.estado("Grande").unwrap();
            // Desmontado: queda la carpeta vacía.
            std::fs::remove_file(otro.join(SENAL)).unwrap();
            std::fs::remove_dir(otro.join("discos")).unwrap();
            assert!(a.estado("Grande").unwrap_err().contains("no está montado"));
            assert_eq!(std::fs::read_dir(&otro).unwrap().count(), 0);
        }
    }
    #[test]
    fn una_senal_a_medias_no_deja_el_almacen_inservible() {
        let t = tempfile::tempdir().unwrap();
        // Lo que dejaba admitirlo por primera vez con el disco lleno.
        std::fs::write(t.path().join(SENAL), "").unwrap();
        let s = sellar(t.path()).unwrap();
        assert_eq!(std::fs::read_to_string(t.path().join(SENAL)).unwrap(), s);
        std::fs::write(t.path().join(SENAL), "otra cosa").unwrap();
        assert!(sellar(t.path()).unwrap_err().contains("no es de Pupitre"));
    }
    fn json_admitido(n: &str, senal: &str, c: &Path) -> String {
        serde_json::json!({"admitidos":{n:[senal, c]},"usos":{},"discos":{}}).to_string()
    }
}
