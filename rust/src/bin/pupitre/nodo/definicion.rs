//! La definición de una máquina llega por la red: aquí solo pasa lo que genera `xml/ficha.rs` para un escritorio que puede
//! estar en un nodo. Es una lista de lo permitido; si `xml` empieza a generar algo más, hay que añadirlo aquí.
use super::{CARPETA, Error, palabra};
use crate::xml::redes::Configuracion;
use std::collections::BTreeSet;
use xmltree::{Element, EmitterConfig, XMLNode};

const QEMU: &str = "http://libvirt.org/schemas/domain/qemu/1.0";

enum Vale {
    Es(&'static [&'static str]),
    Numero,
    /// Se mira aparte, o da igual lo que diga.
    Libre,
}
use Vale::{Es, Libre, Numero};
impl Vale {
    fn admite(&self, v: &str) -> bool {
        match self {
            Es(l) => l.contains(&v),
            Numero => !v.is_empty() && v.len() <= 20 && v.bytes().all(|b| b.is_ascii_digit()),
            Libre => true,
        }
    }
}

type Atributos = &'static [(&'static str, Vale)];

/// Los atributos y el texto que admite cada elemento, por su sitio dentro de `<domain>`. Lo que no está no pasa.
fn regla(sitio: &str) -> Option<(Atributos, Option<Vale>)> {
    const NADA: Atributos = &[];
    let sin = |a: Atributos| Some((a, None));
    match sitio {
        "" => sin(&[("type", Es(&["kvm"]))]),
        "name" | "uuid" | "title" => Some((NADA, Some(Libre))),
        "memory" => Some((&[("unit", Es(&["MiB"]))], Some(Numero))),
        "vcpu" | "cputune/shares" => Some((NADA, Some(Numero))),
        "on_poweroff" | "on_crash" => Some((NADA, Some(Es(&["destroy"])))),
        "on_reboot" => Some((NADA, Some(Es(&["restart"])))),
        "cputune" | "os" | "features" | "features/acpi" | "features/apic" | "pm" | "devices" => {
            sin(NADA)
        }
        "os/type" => Some((
            &[("arch", Es(&["x86_64"])), ("machine", Es(&["q35"]))],
            Some(Es(&["hvm"])),
        )),
        "os/boot" => sin(&[("dev", Es(&["hd"]))]),
        "features/vmcoreinfo" => sin(&[("state", Es(&["off"]))]),
        "features/hyperv" => sin(&[("mode", Es(&["custom"]))]),
        "features/hyperv/relaxed"
        | "features/hyperv/vapic"
        | "features/hyperv/vpindex"
        | "features/hyperv/runtime"
        | "features/hyperv/synic"
        | "features/hyperv/stimer"
        | "features/hyperv/frequencies"
        | "features/hyperv/tlbflush"
        | "features/hyperv/ipi" => sin(&[("state", Es(&["on"]))]),
        "features/hyperv/spinlocks" => sin(&[("state", Es(&["on"])), ("retries", Numero)]),
        "cpu" => sin(&[("mode", Es(&["host-passthrough"]))]),
        "cpu/topology" => sin(&[
            ("sockets", Numero),
            ("dies", Numero),
            ("cores", Numero),
            ("threads", Numero),
        ]),
        "clock" => sin(&[("offset", Es(&["utc", "localtime"]))]),
        "clock/timer" => sin(&[
            ("name", Es(&["rtc", "hpet", "pit", "hypervclock"])),
            ("tickpolicy", Es(&["catchup", "delay"])),
            ("present", Es(&["yes", "no"])),
        ]),
        "pm/suspend-to-mem" | "pm/suspend-to-disk" => sin(&[("enabled", Es(&["no"]))]),
        "devices/disk" => sin(&[("type", Es(&["file"])), ("device", Es(&["disk"]))]),
        "devices/disk/driver" => sin(&[
            ("name", Es(&["qemu"])),
            ("type", Es(&["qcow2"])),
            ("cache", Es(&["none"])),
            ("discard", Es(&["unmap"])),
        ]),
        "devices/disk/source" | "devices/disk/backingStore/source" => sin(&[("file", Libre)]),
        "devices/disk/backingStore" => sin(&[("type", Es(&["file"]))]),
        "devices/disk/backingStore/format" => sin(&[("type", Es(&["qcow2"]))]),
        "devices/disk/backingStore/backingStore" => sin(NADA),
        "devices/disk/target" => sin(&[
            ("dev", Es(&["vda", "sda"])),
            ("bus", Es(&["virtio", "sata"])),
        ]),
        "devices/disk/blockio" => sin(&[("discard_granularity", Es(&["65536"]))]),
        "devices/disk/iotune" => sin(NADA),
        "devices/interface" => sin(&[("type", Es(&["network"]))]),
        "devices/interface/source" => sin(&[("network", Libre)]),
        "devices/interface/mac" => sin(&[("address", Libre)]),
        "devices/interface/model" => sin(&[("type", Es(&["virtio", "e1000e"]))]),
        "devices/interface/port" => sin(&[("isolated", Es(&["yes"]))]),
        "devices/interface/filterref" => sin(&[("filter", Libre)]),
        "devices/interface/filterref/parameter" => sin(&[("name", Libre), ("value", Libre)]),
        "devices/interface/bandwidth" => sin(NADA),
        "devices/interface/bandwidth/inbound" | "devices/interface/bandwidth/outbound" => {
            sin(&[("average", Numero), ("burst", Numero)])
        }
        "devices/interface/link" => sin(&[("state", Es(&["down"]))]),
        "devices/graphics" => sin(&[
            ("type", Es(&["vnc", "spice"])),
            ("sharePolicy", Es(&["force-shared"])),
        ]),
        "devices/graphics/listen" => sin(&[("type", Es(&["none"]))]),
        "devices/graphics/audio" | "devices/sound/audio" => sin(&[("id", Es(&["1"]))]),
        "devices/graphics/image" => sin(&[("compression", Es(&["auto_glz"]))]),
        "devices/graphics/streaming" => sin(&[("mode", Es(&["filter"]))]),
        "devices/graphics/filetransfer" => sin(&[("enable", Es(&["no"]))]),
        "devices/video" => sin(NADA),
        "devices/video/model" => sin(&[
            ("type", Es(&["virtio", "vga", "qxl"])),
            ("heads", Numero),
            ("primary", Es(&["yes"])),
            ("vram", Numero),
            ("ram", Numero),
            ("vgamem", Numero),
        ]),
        "devices/input" => sin(&[("type", Es(&["tablet"])), ("bus", Es(&["usb"]))]),
        // Sin `source` con ruta: ni enchufes ni archivos del nodo.
        "devices/channel" => sin(&[("type", Es(&["unix", "qemu-vdagent"]))]),
        "devices/channel/target" => sin(&[
            ("type", Es(&["virtio"])),
            (
                "name",
                Es(&["org.qemu.guest_agent.0", "com.redhat.spice.0"]),
            ),
        ]),
        "devices/channel/source" => sin(NADA),
        "devices/channel/source/clipboard" => sin(&[("copypaste", Es(&["yes"]))]),
        "devices/channel/source/mouse" => sin(&[("mode", Es(&["client"]))]),
        "devices/rng" => sin(&[("model", Es(&["virtio"]))]),
        "devices/rng/backend" => Some((&[("model", Es(&["random"]))], Some(Es(&["/dev/urandom"])))),
        "devices/memballoon" => sin(&[
            ("model", Es(&["virtio"])),
            ("freePageReporting", Es(&["on"])),
        ]),
        "devices/sound" => sin(&[("model", Es(&["ich9"]))]),
        "devices/sound/codec" => sin(&[("type", Es(&["output"]))]),
        "devices/audio" => sin(&[("id", Es(&["1"])), ("type", Es(&["spice", "none"]))]),
        // El USB del equipo de quien mira, por su visor. Un aparato del nodo sería `hostdev`, que no está.
        "devices/redirdev" => sin(&[("bus", Es(&["usb"])), ("type", Es(&["spicevmc"]))]),
        _ => sitio
            .strip_prefix("devices/disk/iotune/")
            .filter(|c| {
                ["read_bytes_sec", "write_bytes_sec", "total_iops_sec"]
                    .iter()
                    .any(|k| {
                        c.strip_prefix(k)
                            .is_some_and(|r| matches!(r, "" | "_max" | "_max_length"))
                    })
            })
            .map(|_| (NADA, Some(Numero))),
    }
}

/// Lo que puede salir más de una vez dentro de lo mismo. Del resto, libvirt y quien mira aquí podrían leer distinto.
const VARIOS: &[&str] = &[
    "clock/timer",
    "devices/disk",
    "devices/interface",
    "devices/interface/filterref/parameter",
    "devices/graphics",
    "devices/channel",
    "devices/redirdev",
];

fn hijos(e: &Element) -> impl Iterator<Item = &Element> {
    e.children.iter().filter_map(XMLNode::as_element)
}
fn atributo<'a>(e: &'a Element, k: &str) -> &'a str {
    e.attributes.get(k).map_or("", String::as_str)
}
fn mac(t: &str, prefijo: &str) -> bool {
    t.strip_prefix(prefijo).is_some_and(|r| {
        r.len() == 8
            && r.split(':')
                .all(|p| p.len() == 2 && p.bytes().all(|b| b.is_ascii_hexdigit()))
    })
}

fn mirar(e: &Element, sitio: &str) -> Result<(), Error> {
    let no = || {
        Error::from(format!(
            "La definición lleva algo que un nodo no admite: {sitio}."
        ))
    };
    let (atributos, texto) = regla(sitio).ok_or_else(no)?;
    if e.namespace.is_some() || e.prefix.is_some() {
        return Err(no());
    }
    for (k, v) in &e.attributes {
        if !atributos.iter().any(|(n, vale)| n == k && vale.admite(v)) {
            return Err(no());
        }
    }
    let mut escrito = String::new();
    let mut vistos = BTreeSet::new();
    for x in &e.children {
        match x {
            XMLNode::Text(t) => escrito.push_str(t),
            // La línea de órdenes de QEMU tiene su propia comprobación.
            XMLNode::Element(h) if sitio.is_empty() && h.name == "commandline" => linea(h)?,
            XMLNode::Element(h) => {
                let dentro = if sitio.is_empty() {
                    h.name.clone()
                } else {
                    format!("{sitio}/{}", h.name)
                };
                if !vistos.insert(h.name.as_str()) && !VARIOS.contains(&dentro.as_str()) {
                    return Err(no());
                }
                mirar(h, &dentro)?;
            }
            _ => return Err(no()),
        }
    }
    match texto {
        Some(vale) if vale.admite(&escrito) && hijos(e).next().is_none() => Ok(()),
        None if escrito.trim().is_empty() => Ok(()),
        _ => Err(no()),
    }
}

/// La única que genera el portal: la tarjeta para el escritorio remoto, sin salida a ningún sitio.
fn linea(e: &Element) -> Result<(), Error> {
    let no = || Error::from("La definición lleva órdenes para QEMU que un nodo no admite.");
    let de_qemu = |x: &Element| x.namespace.as_deref() == Some(QEMU);
    if !de_qemu(e) || !e.attributes.is_empty() {
        return Err(no());
    }
    let mut valores = vec![];
    for x in &e.children {
        match x {
            XMLNode::Element(a)
                if de_qemu(a)
                    && a.name == "arg"
                    && a.children.is_empty()
                    && a.attributes.len() == 1 =>
            {
                valores.push(atributo(a, "value"));
            }
            XMLNode::Text(t) if t.trim().is_empty() => {}
            _ => return Err(no()),
        }
    }
    let [
        "-netdev",
        "user,id=rdp,restrict=on,ipv6=off",
        "-device",
        tarjeta,
    ] = valores[..]
    else {
        return Err(no());
    };
    tarjeta
        .strip_prefix("e1000e,netdev=rdp,id=rdp0,mac=")
        .and_then(|r| r.strip_suffix(",bus=pcie.0,addr=0x10"))
        .filter(|m| mac(m, "52:55:00:"))
        .map(drop)
        .ok_or_else(no)
}

/// Devuelve la definición escrita de nuevo a partir de lo mirado: libvirt no lee otra cosa que lo que se ha comprobado.
/// `propio` dice si un disco del almacén es del principal.
pub(crate) fn revisar(
    xml: &str,
    volumen: &str,
    red: &Configuracion,
    propio: &dyn Fn(&str) -> bool,
) -> Result<String, Error> {
    let raiz = Element::parse(xml.as_bytes())?;
    if raiz.name != "domain" {
        return Err("La definición no es de una máquina.".into());
    }
    mirar(&raiz, "")?;

    let nombre = raiz.get_child("name").and_then(Element::get_text);
    if !nombre.is_some_and(|n| n.starts_with("vdi-") && palabra(&n)) {
        return Err("La definición no es de un escritorio.".into());
    }
    let aparatos = raiz.get_child("devices").ok_or("Faltan los aparatos.")?;
    // El nombre del disco del almacén al que apunta, si es del principal.
    let disco = |e: &Element| -> Option<String> {
        let ruta = atributo(e.get_child("source")?, "file");
        let n = ruta.strip_prefix(CARPETA)?.strip_prefix('/')?;
        (palabra(n) && !n.ends_with(".save") && propio(n)).then(|| n.to_owned())
    };
    let ajeno = || Error::from("La definición usa un disco que no es de este principal.");
    let mut discos = 0;
    for d in hijos(aparatos).filter(|d| d.name == "disk") {
        discos += 1;
        if disco(d).as_deref() != Some(volumen) {
            return Err(ajeno());
        }
        // Sin `backingStore`, libvirt haría caso a lo que diga la cabecera del disco.
        let debajo = d.get_child("backingStore").ok_or_else(ajeno)?;
        let vacio = debajo.attributes.is_empty() && hijos(debajo).next().is_none();
        let entero = atributo(debajo, "type") == "file"
            && disco(debajo).is_some()
            && debajo
                .get_child("backingStore")
                .is_some_and(|f| f.attributes.is_empty());
        if !vacio && !entero {
            return Err(ajeno());
        }
    }
    if discos != 1 {
        return Err("La definición tiene que llevar un disco.".into());
    }
    for t in hijos(aparatos).filter(|t| t.name == "interface") {
        let de = |h: &str, k: &str| t.get_child(h).map_or("", |x| atributo(x, k));
        let parametros = t.get_child("filterref").map(hijos);
        if de("source", "network") != red.red
            || !red.filtro_propio(de("filterref", "filter"))
            || !mac(de("mac", "address"), "52:54:00:")
            || !parametros.into_iter().flatten().all(|p| {
                matches!(
                    (atributo(p, "name"), atributo(p, "value")),
                    ("CTRL_IP_LEARNING", "dhcp") | ("DHCPSERVER", "10.77.0.1")
                )
            })
        {
            return Err("La definición usa una red que un nodo no admite.".into());
        }
    }
    let mut escrita = Vec::new();
    raiz.write_with_config(
        &mut escrita,
        EmitterConfig::new().write_document_declaration(false),
    )?;
    Ok(String::from_utf8(escrita)?)
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn red() -> Configuracion {
        Configuracion {
            prefijo: "vdi".into(),
            red: "vdi".into(),
            familia: "vdi-alumno".into(),
            filtro: "vdi-alumno".into(),
            atar: true,
            aislar: true,
        }
    }
    fn maquina(disco: &str, dentro: &str, fuera: &str) -> String {
        format!(
            "<domain type='kvm'><name>vdi-a-g1</name><uuid>u</uuid><devices><disk type='file' device='disk'>\
             <source file='{CARPETA}/{disco}'/><backingStore/></disk>{dentro}</devices>{fuera}</domain>"
        )
    }
    fn vale(xml: &str) -> bool {
        revisar(xml, "vdi-a.qcow2", &red(), &|n| n.starts_with("vdi-")).is_ok()
    }

    #[test]
    fn solo_pasa_lo_que_genera_el_portal() {
        assert!(vale(&maquina("vdi-a.qcow2", "", "")));
        for dentro in [
            "<emulator>/tmp/x</emulator>",
            "<filesystem type='mount'><source dir='/'/><target dir='x'/></filesystem>",
            "<hostdev mode='subsystem' type='pci'/>",
            "<serial type='file'><source path='/etc/x'/></serial>",
            "<serial type='tcp'/>",
            "<graphics type='vnc'><listen type='address' address='0.0.0.0'/></graphics>",
            "<graphics type='vnc' port='5900'/>",
            "<graphics type='egl-headless'/>",
            "<channel type='unix'><source mode='bind' path='/x'/></channel>",
            "<smartcard mode='host'/>",
            "<redirdev bus='usb' type='tcp'/>",
        ] {
            assert!(!vale(&maquina("vdi-a.qcow2", dentro, "")), "{dentro}");
        }
        for fuera in [
            "<os><kernel>/boot/x</kernel></os>",
            "<os><loader>/x</loader></os>",
            "<seclabel type='none'/>",
            "<memoryBacking><access mode='shared'/></memoryBacking>",
            "<devices/>",
            "<q:commandline xmlns:q='http://libvirt.org/schemas/domain/qemu/1.0'><q:arg value='-s'/></q:commandline>",
            "<q:env xmlns:q='http://libvirt.org/schemas/domain/qemu/1.0'/>",
        ] {
            assert!(!vale(&maquina("vdi-a.qcow2", "", fuera)), "{fuera}");
        }
        // Discos: fuera del almacén, de otro, o con algo debajo que no se ha mirado.
        assert!(!vale(&maquina("ajeno.qcow2", "", "")));
        assert!(!vale(&maquina("../vdi-a.qcow2", "", "")));
        assert!(!vale(&maquina("vdi-b.qcow2", "", "")));
        let bueno = maquina("vdi-a.qcow2", "", "");
        assert!(!vale(&bueno.replace("<backingStore/>", "")));
        assert!(!vale(&bueno.replace(CARPETA, "/etc")));
        assert!(!vale(&bueno.replace(
            "<backingStore/>",
            "<backingStore type='file'><source file='/etc/shadow'/><backingStore/></backingStore>"
        )));
        assert!(!vale(&bueno.replace(
            "<backingStore/>",
            &format!("<backingStore type='file'><source file='{CARPETA}/vdi-p'/></backingStore>")
        )));
    }
}
