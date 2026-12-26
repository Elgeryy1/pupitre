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
    /// Direcciones PCI de la gráfica cedida entera. Salen del servidor.
    #[serde(default)]
    pci: Vec<String>,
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

impl Equipo {
    fn windows(&self) -> bool {
        self.so.starts_with("win")
    }
    fn revisar(&self) -> Result<(), Error> {
        uuid::Uuid::parse_str(&self.uuid)?;
        if self.uuid.len() != 36
            || self.cpu == 0
            || self.ram == 0
            || self.disco.is_empty()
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

    /// Con `managed='no'` libvirt no suelta nada del sistema ni lo devuelve: la tarjeta ya tiene que estar en
    /// vfio-pci. Si no lo está, la máquina no arranca y no se toca nada.
    fn cedidas(&self, d: &mut Element) -> Result<(), Error> {
        for x in &self.pci {
            let (dominio, bus, ranura, funcion) =
                pupitre::tarjetas::partes(x).ok_or("Dirección PCI no válida.")?;
            let mut aparato = nodo(
                "hostdev",
                &[("mode", "subsystem"), ("type", "pci"), ("managed", "no")],
            );
            let mut origen = Element::new("source");
            poner(
                &mut origen,
                nodo(
                    "address",
                    &[
                        ("domain", &format!("0x{dominio:04x}")),
                        ("bus", &format!("0x{bus:02x}")),
                        ("slot", &format!("0x{ranura:02x}")),
                        ("function", &format!("0x{funcion:x}")),
                    ],
                ),
            );
            poner(&mut aparato, origen);
            poner(d, aparato);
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
        self.cedidas(hijo(&mut r, "devices")?)?;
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
        Ok(String::from_utf8(datos)?)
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

#[cfg(test)]
mod pruebas {
    use super::*;

    /// El nodo solo admite lo que conoce (`nodo/definicion.rs`): nada de lo que genera esto para él se le puede escapar.
    #[test]
    fn todo_lo_que_genera_para_un_nodo_lo_admite_el_nodo() -> Result<(), Error> {
        let red = redes::Configuracion {
            prefijo: "vdi".into(),
            red: "vdi".into(),
            familia: "vdi-alumno".into(),
            filtro: "vdi-alumno-0123abcd".into(),
            atar: true,
            aislar: true,
        };
        let base = format!("{}/vdi-plantilla-a.qcow2", crate::nodo::CARPETA);
        let disco = format!("{}/vdi-a-g1.qcow2", crate::nodo::CARPETA);
        let topes: serde_json::Map<String, serde_json::Value> = limites::fabrica()
            .keys()
            .map(|k| (k.to_string(), 50.into()))
            .collect();
        // Cada bit cambia una cosa; con 2 elevado a 9 salen todas las parejas y sus mezclas.
        for n in 0u32..512 {
            let si = |b: u32| n >> b & 1 == 1;
            for so in ["", "linux", "win10", "win11", "winserver"] {
                let e: Equipo = serde_json::from_value(serde_json::json!({
                    "id":"a","generacion":1,"nombre":"Aula <1> & «dos»","uuid":"6f9619ff-8b86-4011-b42d-00c04fc964ff",
                    "ram":2048,"cpu":2,"so":so,"firmware":"bios","tpm":false,"codigo":null,
                    "nvram":format!("{}/vdi-a.nvram", crate::nodo::CARPETA),
                    "disco_bus": if si(0) { "sata" } else { "virtio" },
                    "disco":disco,"base": si(1).then_some(&base),"disco2":null,"arranque":"disco","medios":[],"preparar":null,
                    "video": (["virtio", "vga", "qxl"][(n % 3) as usize]),
                    "grafica":null,"programa":si(2),"usb":si(3),"sonido":si(4),"pantallas":1 + n % 4,
                    "rdp":si(5),"entradas":si(6),
                    "tarjeta_red": if si(7) { "e1000e" } else { "virtio" },
                    "red": if si(8) { "internet" } else { "aislada" },
                    "red_sitio":0,"tarjetas":[],"conmutador":0,
                    "examen": (["todo", "practicas", "nada"][(n / 5 % 3) as usize]),
                    "limites": if si(0) { serde_json::json!({}) } else { topes.clone().into() },
                }))?;
                let xml = e.generar(&red)?;
                // Como la manda el portal: con sangrías.
                let mut sangrada = Vec::new();
                Element::parse(xml.as_bytes())?
                    .write_with_config(&mut sangrada, EmitterConfig::new().perform_indent(true))?;
                let vista = crate::nodo::definicion::revisar(
                    &String::from_utf8(sangrada)?,
                    "vdi-a-g1.qcow2",
                    &red,
                    &|_| true,
                )
                .map_err(|x| format!("{x} {xml}"))?;
                assert_eq!(
                    Element::parse(vista.as_bytes())?,
                    Element::parse(xml.as_bytes())?,
                    "{vista}"
                );
            }
        }
        Ok(())
    }

    #[test]
    fn la_grafica_entera_nunca_se_quita_al_sistema() -> Result<(), Error> {
        let mut e: Equipo = serde_json::from_value(serde_json::json!({
            "id":"a","generacion":1,"nombre":"a","uuid":"00000000-0000-0000-0000-000000000001","ram":1024,"cpu":1,
            "so":"linux","firmware":"bios","tpm":false,"codigo":null,"nvram":null,"disco_bus":"virtio","disco":"/x/a",
            "base":null,"disco2":null,"arranque":"disco","medios":[],"preparar":null,"video":"virtio","grafica":null,
            "programa":false,"usb":false,"sonido":false,"pantallas":1,"rdp":false,"entradas":false,
            "tarjeta_red":"virtio","red":"aislada","red_sitio":0,"tarjetas":[],"conmutador":0,"examen":"todo","limites":{}
        }))?;
        let mut d = Element::new("devices");
        e.cedidas(&mut d)?;
        assert!(d.children.is_empty());
        e.pci = vec!["0000:01:00.0".into(), "0000:01:00.1".into()];
        e.cedidas(&mut d)?;
        let mut xml = Vec::new();
        d.write(&mut xml)?;
        let xml = String::from_utf8(xml)?;
        assert_eq!(xml.matches("managed=\"no\"").count(), 2, "{xml}");
        assert!(
            !xml.contains("managed=\"yes\"") && xml.contains("bus=\"0x01\""),
            "{xml}"
        );
        for mala in ["0000:01:00.0' x='", "../x", ""] {
            e.pci = vec![mala.into()];
            assert!(e.cedidas(&mut d).is_err(), "{mala}");
        }
        Ok(())
    }
}
