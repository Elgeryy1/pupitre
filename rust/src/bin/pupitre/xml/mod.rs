//! Vista previa sin abrir discos, reservar puertos ni conectar a libvirt.
mod discos;
pub(crate) mod ficha;
pub(crate) mod redes;
mod visores;
use super::Error;
use pupitre::limites;
use serde::Deserialize;
use std::io::{self, BufRead, Read, Write};
use xmltree::{Element, EmitterConfig, XMLNode};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Equipo {
    id: String,
    generacion: u32,
    nombre: String,
    uuid: String,
    ram: u32,
    cpu: u32,
    so: String,
    firmware: String,
    tpm: bool,
    codigo: Option<String>,
    nvram: Option<String>,
    disco_bus: String,
    disco: String,
    base: Option<String>,
    disco2: Option<String>,
    arranque: String,
    medios: Vec<(String, String)>,
    preparar: Option<String>,
    video: String,
    grafica: Option<String>,
    programa: bool,
    usb: bool,
    sonido: bool,
    pantallas: u8,
    rdp: bool,
    entradas: bool,
    tarjeta_red: String,
    red: String,
    red_sitio: usize,
    tarjetas: Vec<redes::Tarjeta>,
    conmutador: u16,
    examen: String,
    limites: serde_json::Value,
}

fn nodo(nombre: &str, atributos: &[(&str, &str)]) -> Element {
    let mut x = Element::new(nombre);
    for &(k, v) in atributos {
        x.attributes.insert(k.into(), v.into());
    }
    x
}
fn poner(p: &mut Element, x: Element) {
    p.children.push(XMLNode::Element(x));
}
fn texto(p: &mut Element, s: impl ToString) {
    p.children.push(XMLNode::Text(s.to_string()));
}
fn hijo<'a>(p: &'a mut Element, k: &str) -> Result<&'a mut Element, Error> {
    p.get_mut_child(k)
        .ok_or_else(|| format!("Falta {k} en el XML de serie.").into())
}
/// Python busca los discos por su nombre en el almacén, que no admite carpetas. Aquí nada cambia de carpeta ni se queda en ella.
fn ruta(s: &str) -> bool {
    s.strip_prefix('/')
        .is_some_and(|r| r.split('/').all(|p| !matches!(p, "" | "." | "..")))
        && !s.contains(char::is_control)
}

impl Equipo {
    fn windows(&self) -> bool {
        self.so.starts_with("win")
    }
    /// Todas las que acaban en la definición. Vacías, las opcionales no cuentan.
    fn rutas(&self) -> impl Iterator<Item = &str> {
        let uefi = self.firmware != "bios";
        [&self.base, &self.disco2, &self.codigo]
            .into_iter()
            .filter_map(|r| r.as_deref().filter(|r| !r.is_empty()))
            .chain(self.nvram.as_deref().filter(|_| uefi))
            .chain(self.preparar.as_deref())
            .chain(self.medios.iter().map(|m| m.1.as_str()))
            .chain([self.disco.as_str()])
    }
    fn revisar(&self) -> Result<(), Error> {
        uuid::Uuid::parse_str(&self.uuid)?;
        if self.uuid.len() != 36
            || self.cpu == 0
            || self.ram == 0
            || !self.rutas().all(ruta)
            || !matches!(
                self.so.as_str(),
                "" | "linux" | "win10" | "win11" | "winserver"
            )
            || !matches!(self.firmware.as_str(), "bios" | "uefi" | "segura")
            || !matches!(self.disco_bus.as_str(), "sata" | "virtio")
            || !matches!(self.tarjeta_red.as_str(), "virtio" | "e1000e")
            || !matches!(self.video.as_str(), "virtio" | "vga" | "qxl")
            || !matches!(self.arranque.as_str(), "cd" | "disco")
            || !matches!(self.red.as_str(), "aislada" | "internet")
            || !matches!(self.examen.as_str(), "todo" | "practicas" | "nada")
            || self.medios.len() > 4
            || self.medios.iter().filter(|x| x.0 == "disquete").count() > 2
            || self
                .medios
                .iter()
                .any(|(tipo, _)| !matches!(tipo.as_str(), "iso" | "disquete"))
            || !(1..=4).contains(&self.pantallas)
        {
            return Err("Revisa el equipo.".into());
        }
        Ok(())
    }

    fn sistema(&self, r: &mut Element) -> Result<(), Error> {
        let os = hijo(r, "os")?;
        if self.medios.is_empty() {
            poner(os, nodo("boot", &[("dev", "hd")]));
        }
        let segura = self.firmware == "segura";
        if self.firmware != "bios" {
            let marca = if segura { ".ms" } else { "" };
            let mut loader = nodo(
                "loader",
                &[
                    ("readonly", "yes"),
                    ("secure", if segura { "yes" } else { "no" }),
                    ("type", "pflash"),
                ],
            );
            let original = format!("/usr/share/OVMF/OVMF_CODE_4M{marca}.fd");
            texto(
                &mut loader,
                self.codigo
                    .as_deref()
                    .filter(|s| !s.is_empty())
                    .unwrap_or(&original),
            );
            poner(os, loader);
            let mut nv = nodo(
                "nvram",
                &[(
                    "template",
                    &format!("/usr/share/OVMF/OVMF_VARS_4M{marca}.fd"),
                )],
            );
            texto(
                &mut nv,
                self.nvram.as_deref().ok_or("Falta la ruta de NVRAM.")?,
            );
            poner(os, nv);
            if segura {
                poner(hijo(r, "features")?, nodo("smm", &[("state", "on")]));
            }
        }
        if self.tpm {
            let mut t = nodo("tpm", &[("model", "tpm-crb")]);
            poner(
                &mut t,
                nodo(
                    "backend",
                    &[
                        ("type", "emulator"),
                        ("version", "2.0"),
                        ("persistent_state", "yes"),
                    ],
                ),
            );
            poner(hijo(r, "devices")?, t);
        }
        if self.windows() {
            let mut hv = nodo("hyperv", &[("mode", "custom")]);
            for k in [
                "relaxed",
                "vapic",
                "vpindex",
                "runtime",
                "synic",
                "stimer",
                "frequencies",
                "tlbflush",
                "ipi",
            ] {
                poner(&mut hv, nodo(k, &[("state", "on")]));
            }
            poner(
                &mut hv,
                nodo("spinlocks", &[("state", "on"), ("retries", "8191")]),
            );
            poner(hijo(r, "features")?, hv);
            let mut pm = Element::new("pm");
            for k in ["suspend-to-mem", "suspend-to-disk"] {
                poner(&mut pm, nodo(k, &[("enabled", "no")]));
            }
            poner(r, pm);
            poner(
                hijo(r, "cpu")?,
                nodo(
                    "topology",
                    &[
                        ("sockets", "1"),
                        ("dies", "1"),
                        ("cores", &self.cpu.to_string()),
                        ("threads", "1"),
                    ],
                ),
            );
            let reloj = hijo(r, "clock")?;
            reloj.attributes.insert("offset".into(), "localtime".into());
            poner(
                reloj,
                nodo("timer", &[("name", "pit"), ("tickpolicy", "delay")]),
            );
            poner(
                reloj,
                nodo("timer", &[("name", "hypervclock"), ("present", "yes")]),
            );
        }
        Ok(())
    }

    fn generar(&self, red: &redes::Configuracion) -> Result<String, Error> {
        self.revisar()?;
        let mut r = Element::parse(include_bytes!("base.xml").as_slice())?;
        texto(
            hijo(&mut r, "name")?,
            format!("{}-{}-g{}", red.prefijo, self.id, self.generacion),
        );
        texto(hijo(&mut r, "uuid")?, &self.uuid);
        texto(hijo(&mut r, "title")?, &self.nombre);
        texto(hijo(&mut r, "memory")?, self.ram);
        texto(hijo(&mut r, "vcpu")?, self.cpu);
        texto(
            hijo(hijo(&mut r, "cputune")?, "shares")?,
            512 * u64::from(self.cpu),
        );
        self.sistema(&mut r)?;
        let d = hijo(&mut r, "devices")?;
        self.visores(d)?;
        let discos = self.discos();
        let sitio = if self.red == "internet" {
            discos.len()
        } else {
            discos.len() + d.children.len()
        };
        d.children.splice(0..0, discos);
        d.children.splice(sitio..sitio, self.interfaces(red)?);
        let mut topes = limites::fabrica();
        topes.extend(limites::leer(&self.limites).map_err(|_| "Revisa los límites.")?);
        limites::dominio(&topes, &mut r);
        self.aceleracion(hijo(&mut r, "devices")?)?;
        self.examen(hijo(&mut r, "devices")?);
        if self.rdp || self.entradas && !self.windows() {
            self.cerrada(&mut r)?;
        }
        if self.windows() {
            self.fin_windows(hijo(&mut r, "devices")?);
        }
        let mut datos = Vec::new();
        r.write_with_config(
            &mut datos,
            EmitterConfig::new().write_document_declaration(false),
        )?;
        let xml = String::from_utf8(datos)?;
        // El escritor escapa las marcas, pero deja pasar lo que ningún lector de XML admite.
        if !xml.chars().all(::xml::common::is_xml10_char) {
            return Err("Hay caracteres que no se pueden usar.".into());
        }
        Ok(xml)
    }
}

// Una ficha local por línea. Los errores no dejan una definición a medias.
pub fn procesar() -> Result<(), Error> {
    let red = redes::Configuracion::leer()?;
    let mut entrada = io::stdin().lock();
    let mut salida = io::stdout().lock();
    loop {
        let mut linea = String::new();
        let n = entrada.by_ref().take(65537).read_line(&mut linea)?;
        if n == 0 {
            break;
        }
        if n > 65536 {
            return Err("Ficha demasiado grande.".into());
        }
        let ficha: Equipo = serde_json::from_str(&linea)?;
        let xml = ficha.generar(&red)?;
        writeln!(salida, "{}", serde_json::to_string(&xml)?)?;
        salida.flush()?;
    }
    Ok(())
}
