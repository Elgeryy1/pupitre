//! Un nodo simulado en una carpeta. Solo al compilar para desarrollo. Con él, las pruebas usan el mismo protocolo que un nodo real.
//! · `maquina.json`: memoria, disco y procesadores. · `estado.json`: discos y máquinas en marcha. · `discos/`: sus bytes.
//! · `caido`: no contesta. · `lento`: segundos que tarda. · `corte`: nombre de la orden que se corta a medias.
//! · `viejo`: como un programa anterior. · `ordenes.log`: lo que se le ha pedido.
use super::*;
use crate::solo::motor::Medida;
use std::{fs, fs::File};

pub(super) struct Prueba {
    carpeta: PathBuf,
    /// Mientras viva, ninguna otra orden toca el estado.
    cerrojo: File,
}

/// Con `viejo`, como un programa de antes de las órdenes añadidas: ni las anuncia ni las entiende.
pub(super) fn puede() -> &'static [&'static str] {
    let viejo = std::env::var_os("PUPITRE_NODO_PRUEBA")
        .is_some_and(|c| PathBuf::from(c).join("viejo").exists());
    if viejo { &[] } else { PUEDE }
}

pub(super) fn antes(args: &[&str]) -> Result<(), Error> {
    let Some(c) = std::env::var_os("PUPITRE_NODO_PRUEBA").map(PathBuf::from) else {
        return Ok(());
    };
    let mut log = File::options()
        .create(true)
        .append(true)
        .open(c.join("ordenes.log"))?;
    writeln!(log, "{}", args.join(" "))?;
    if args
        .first()
        .is_some_and(|a| PUEDE.contains(a) && !puede().contains(a))
    {
        return Err("Orden no válida.".into());
    }
    if let Ok(t) = fs::read_to_string(c.join("lento")) {
        std::thread::sleep(Duration::from_secs_f64(t.trim().parse().unwrap_or(1.)));
    }
    let corta = fs::read_to_string(c.join("corte")).is_ok_and(|t| Some(&t.trim()) == args.first());
    if c.join("caido").exists() || corta {
        if args.first() == Some(&"recibir") {
            // Se lleva parte de los datos antes de cortar.
            let _ = io::stdin().lock().read(&mut [0; 4096]);
        }
        eprintln!("ssh: connect to host: Connection refused");
        std::process::exit(255);
    }
    Ok(())
}

impl Prueba {
    pub fn abrir(carpeta: PathBuf) -> Result<Self, Error> {
        fs::create_dir_all(carpeta.join("discos"))?;
        let cerrojo = File::create(carpeta.join("cerrojo"))?;
        Ok(Self { carpeta, cerrojo })
    }
    fn json(&self, nombre: &str) -> Value {
        fs::read(self.carpeta.join(nombre))
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_else(|| json!({}))
    }
    fn cambiar(&self, f: impl FnOnce(&mut Value) -> Result<(), Error>) -> Result<(), Error> {
        self.cerrojo.lock()?;
        let mut v = self.json("estado.json");
        let hecho = f(&mut v);
        if hecho.is_ok() {
            let nuevo = self.carpeta.join("estado.nuevo");
            fs::write(&nuevo, v.to_string())?;
            fs::rename(nuevo, self.carpeta.join("estado.json"))?;
        }
        self.cerrojo.unlock()?;
        hecho
    }
    fn archivo(&self, nombre: &str) -> PathBuf {
        self.carpeta.join("discos").join(nombre)
    }
}
impl Aqui for Prueba {
    fn vivos(&self) -> Result<BTreeSet<String>, Error> {
        let v = self.json("estado.json");
        Ok(v["vivos"]
            .as_object()
            .map(|m| m.keys().cloned().collect())
            .unwrap_or_default())
    }
    fn discos(&self) -> Result<BTreeMap<String, Disco>, Error> {
        let v = self.json("estado.json");
        let vivos = v["vivos"].as_object().cloned().unwrap_or_default();
        Ok(v["discos"]
            .as_object()
            .into_iter()
            .flatten()
            .map(|(n, d)| {
                let disco = Disco {
                    medida: Medida {
                        capacidad: d["capacidad"].as_i64().unwrap_or_default(),
                        ocupado: fs::metadata(self.archivo(n))
                            .map_or(0, |m| m.len().try_into().unwrap_or(i64::MAX)),
                    },
                    base: d["base"].as_str().map(str::to_owned),
                    en_uso: vivos.values().any(|x| x == n),
                };
                (n.clone(), disco)
            })
            .collect())
    }
    fn espacio(&self) -> Result<(i64, i64), Error> {
        let v = self.json("maquina.json");
        let libre = v["disco_libre"].as_i64().unwrap_or(100_000_000_000);
        Ok((1_000_000_000_000, libre))
    }
    fn memoria(&self) -> Result<(i64, i64), Error> {
        let v = self.json("maquina.json");
        let total = v["ram_total"].as_i64().unwrap_or(32768);
        Ok((total, v["ram_libre"].as_i64().unwrap_or(total - 1024)))
    }
    fn leer(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        Ok(Box::new(File::open(self.archivo(nombre))?))
    }
    fn recibir(
        &mut self,
        nombre: &str,
        capacidad: i64,
        base: Option<&str>,
        datos: &mut dyn Read,
    ) -> Result<(), Error> {
        let parte = self.archivo(&format!("{nombre}.parte"));
        let hecho = File::create(&parte).and_then(|mut f| io::copy(datos, &mut f));
        if let Err(e) = hecho {
            let _ = fs::remove_file(parte);
            return Err(e.into());
        }
        fs::rename(parte, self.archivo(nombre))?;
        self.cambiar(|v| {
            v["discos"][nombre] = json!({"capacidad":capacidad,"base":base});
            Ok(())
        })
    }
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        self.cambiar(|v| {
            v["discos"][nombre]["capacidad"] = json!(gib << 30);
            Ok(())
        })
    }
    fn crear(&mut self, base: &str, nuevo: &str) -> Result<(), Error> {
        self.cambiar(|v| {
            let capacidad = v["discos"][base]["capacidad"]
                .as_i64()
                .ok_or("Falta el disco de origen.")?;
            v["discos"][nuevo] = json!({"capacidad":capacidad,"base":base});
            Ok(())
        })?;
        Ok(fs::write(self.archivo(nuevo), base)?)
    }
    fn copiar(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        let bytes = fs::read(self.archivo(origen)).unwrap_or_default();
        self.cambiar(|v| {
            if v["discos"].get(origen).is_none() {
                return Err("Falta el disco de origen.".into());
            }
            v["discos"][nuevo] = v["discos"][origen].clone();
            Ok(())
        })?;
        Ok(fs::write(self.archivo(nuevo), bytes)?)
    }
    fn contenido(&self, nombre: &str) -> Result<Option<Contenido>, Error> {
        let Some(d) = self.discos()?.remove(nombre) else {
            return Ok(None);
        };
        let largo = fs::metadata(self.archivo(nombre))?.len();
        Ok(Some(Contenido {
            capacidad: d.medida.capacidad,
            ocupado: largo,
            largo,
            base: d.base,
            sello: self.sello(nombre)?,
        }))
    }
    fn foto(&mut self, origen: &str, nuevo: &str) -> Result<bool, Error> {
        self.copiar(origen, nuevo)?;
        // Suelta: con todo dentro, sin base debajo.
        self.cambiar(|v| {
            v["discos"][nuevo]["base"] = Value::Null;
            Ok(())
        })?;
        Ok(false)
    }
    fn borrar(&mut self, nombre: &str) -> Result<(), Error> {
        self.cambiar(|v| {
            let discos = v["discos"].as_object_mut().ok_or("No hay discos.")?;
            if discos.values().any(|d| d["base"] == nombre) {
                return Err("El disco es una base en uso.".into());
            }
            discos.remove(nombre);
            Ok(())
        })?;
        let _ = fs::remove_file(self.archivo(nombre));
        Ok(())
    }
    fn suspender(&mut self, uuid: &str, archivo: &str) -> Result<(), Error> {
        fs::write(self.archivo(archivo), format!("memoria de {uuid}"))?;
        self.cambiar(|v| {
            v["discos"][archivo] = json!({"capacidad":0,"base":null});
            if let Some(m) = v["vivos"].as_object_mut() {
                m.remove(uuid);
            }
            Ok(())
        })
    }
    fn memoria_guardada(&self, archivo: &str) -> Result<Option<i64>, Error> {
        Ok(fs::metadata(self.archivo(archivo))
            .ok()
            .map(|m| m.len().try_into().unwrap_or(i64::MAX)))
    }
    fn sello(&self, volumen: &str) -> Result<String, Error> {
        let mut f = File::open(self.archivo(volumen))?;
        // Con barra, como el de libvirt (fecha de cambio/fecha de estado).
        Ok(format!("{}/1", super::huella(&mut f)?))
    }
    fn reanudar(&mut self, uuid: &str, archivo: &str, xml: &str) -> Result<(), Error> {
        let memoria = fs::read_to_string(self.archivo(archivo))?;
        if memoria != format!("memoria de {uuid}") {
            return Err("Esa memoria no es de este escritorio.".into());
        }
        // El disco que dice la definición, como haría libvirt.
        let volumen = xml
            .split("/vdi/")
            .filter_map(|t| t.split('"').next())
            .find(|d| d.ends_with(".qcow2") && !d.contains("-plantilla"))
            .ok_or("La definición no tiene disco.")?
            .to_owned();
        self.encender(uuid, &volumen, xml)
    }
    fn encender(&mut self, uuid: &str, volumen: &str, xml: &str) -> Result<(), Error> {
        if !xml.contains(uuid) || !xml.contains(volumen) {
            return Err("La definición no es de este escritorio.".into());
        }
        fs::write(self.carpeta.join(format!("xml-{uuid}")), xml)?;
        self.cambiar(|v| {
            v["vivos"][uuid] = json!(volumen);
            Ok(())
        })
    }
    fn apagar(&mut self, uuid: &str) -> Result<(), Error> {
        // Como un sistema que no hace caso al apagado.
        if self.carpeta.join("tozudo").exists() {
            return Ok(());
        }
        self.forzar(uuid)
    }
    fn forzar(&mut self, uuid: &str) -> Result<(), Error> {
        self.cambiar(|v| {
            if let Some(m) = v["vivos"].as_object_mut() {
                m.remove(uuid);
            }
            Ok(())
        })
    }
    fn reiniciar(&mut self, _uuid: &str, _forzar: bool) -> Result<(), Error> {
        Ok(())
    }
    fn pantalla(&self, uuid: &str) -> Result<OwnedFd, Error> {
        Ok(UnixStream::connect(self.carpeta.join("pantallas").join(uuid))?.into())
    }
    fn discos_de(&self, uuid: &str) -> Result<Vec<String>, Error> {
        let v = self.json("estado.json");
        Ok(v["vivos"][uuid]
            .as_str()
            .map(str::to_owned)
            .into_iter()
            .collect())
    }
    fn entrada(&self, uuid: &str) -> Result<Paso, Error> {
        if !self.vivos()?.contains(uuid) {
            return Err("El escritorio está apagado.".into());
        }
        // Como en `solo/puente.rs`: `pasos/<uuid>` dice qué puerto de aquí hace de cada uno de la máquina.
        let pasos = self.json(&format!("pasos/{uuid}"));
        let puerto = pasos[PUERTO.to_string()].as_u64();
        let puerto = puerto.and_then(|p| u16::try_from(p).ok());
        Ok(Paso::nuevo(puerto.ok_or("No se puede entrar.")?, || ()))
    }
    fn agente(&self, uuid: &str, orden: &str, _segundos: u64) -> Result<Vec<u8>, Error> {
        fs::write(self.carpeta.join(format!("agente-{uuid}")), orden)?;
        // `agentes/<uuid>`, si está, es un agente de mentira que contesta de verdad.
        if let Ok(mut s) = UnixStream::connect(self.carpeta.join("agentes").join(uuid)) {
            writeln!(s, "{orden}")?;
            let mut r = String::new();
            io::BufRead::read_line(&mut io::BufReader::new(s), &mut r)?;
            return Ok(r.into_bytes());
        }
        Ok(br#"{"return":{}}"#.to_vec())
    }
    fn miniatura(&self, uuid: &str, _lado: u32) -> Result<Option<Vec<u8>>, Error> {
        Ok(fs::read(self.carpeta.join(format!("foto-{uuid}"))).ok())
    }
}
