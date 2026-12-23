use super::*;

fn unidad(tipo: &str, ruta: &str, bus: &str, dev: &str, base: Option<&str>) -> Element {
    let mut d = nodo("disk", &[("type", "file"), ("device", tipo)]);
    if tipo == "disk" {
        poner(
            &mut d,
            nodo(
                "driver",
                &[
                    ("name", "qemu"),
                    ("type", "qcow2"),
                    ("cache", "none"),
                    ("discard", "unmap"),
                ],
            ),
        );
    } else {
        // El invitado no elige el formato de un medio subido.
        poner(&mut d, nodo("driver", &[("name", "qemu"), ("type", "raw")]));
    }
    poner(&mut d, nodo("source", &[("file", ruta)]));
    if tipo == "disk" {
        let mut cadena = Element::new("backingStore");
        if let Some(base) = base.filter(|v| !v.is_empty()) {
            cadena.attributes.insert("type".into(), "file".into());
            poner(&mut cadena, nodo("format", &[("type", "qcow2")]));
            poner(&mut cadena, nodo("source", &[("file", base)]));
            poner(&mut cadena, Element::new("backingStore"));
        }
        poner(&mut d, cadena);
    }
    poner(&mut d, nodo("target", &[("dev", dev), ("bus", bus)]));
    if tipo != "disk" {
        poner(&mut d, Element::new("readonly"));
    }
    d
}
fn orden(d: &mut Element, n: usize) {
    poner(d, nodo("boot", &[("order", &n.to_string())]));
}

impl Equipo {
    pub(super) fn discos(&self) -> Vec<XMLNode> {
        let sata = self.disco_bus == "sata";
        let cd = self.arranque == "cd";
        let mut primero = unidad(
            "disk",
            &self.disco,
            &self.disco_bus,
            if sata { "sda" } else { "vda" },
            self.base.as_deref(),
        );
        if !self.medios.is_empty() {
            orden(&mut primero, if cd { self.medios.len() + 1 } else { 1 });
        }
        let mut discos = vec![XMLNode::Element(primero)];
        if let Some(segundo) = self.disco2.as_deref().filter(|v| !v.is_empty()) {
            poner_disco(
                &mut discos,
                unidad(
                    "disk",
                    segundo,
                    &self.disco_bus,
                    if sata { "sdb" } else { "vdb" },
                    None,
                ),
            );
        }
        let mut sd = if sata { discos.len() as u8 } else { 0 };
        let mut fd = 0;
        for (i, (tipo, ruta)) in self.medios.iter().enumerate() {
            let (clase, bus, dev) = if tipo == "iso" {
                let letra = char::from(b'a' + sd);
                sd += 1;
                ("cdrom", "sata", format!("sd{letra}"))
            } else {
                let letra = char::from(b'a' + fd);
                fd += 1;
                ("floppy", "fdc", format!("fd{letra}"))
            };
            let mut d = unidad(clase, ruta, bus, &dev, None);
            orden(&mut d, i + if cd { 1 } else { 2 });
            poner_disco(&mut discos, d);
        }
        discos
    }

    pub(super) fn fin_windows(&self, disp: &mut Element) {
        for d in disp.children.iter_mut().filter_map(XMLNode::as_mut_element) {
            if d.name == "disk"
                && d.get_child("target")
                    .and_then(|t| t.attributes.get("bus"))
                    .is_some_and(|s| s == "virtio")
            {
                poner(d, nodo("blockio", &[("discard_granularity", "65536")]));
            }
        }
        if let Some(ruta) = &self.preparar {
            let mut d = unidad("cdrom", ruta, "virtio", "vdp", None);
            d.attributes.insert("device".into(), "disk".into());
            let mut serie = Element::new("serial");
            texto(&mut serie, "PREPARAR");
            poner(&mut d, serie);
            poner(disp, d);
        }
    }
}
fn poner_disco(discos: &mut Vec<XMLNode>, d: Element) {
    discos.push(XMLNode::Element(d));
}
