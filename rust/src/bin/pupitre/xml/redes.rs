use super::*;
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;
use uuid::Uuid;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Tarjeta {
    pub red: u32,
    pub orden: usize,
    pub mac: Option<String>,
    /// El suyo en este servidor. Cero en una vista previa.
    #[serde(default)]
    pub puerto: u16,
    /// El puente del servidor al que va, si es una red del centro unida a uno, y su VLAN (cero, sin etiqueta).
    #[serde(default)]
    pub puente: String,
    #[serde(default)]
    pub vlan: u16,
}

/// El filtro de las tarjetas que van a un puente: ni suplantar la dirección física ni repartir direcciones en la red del centro.
/// Sin IPv6, como el resto de tarjetas del alumnado.
pub(crate) fn filtro_puente(familia: &str) -> (String, String) {
    let nombre = format!("{familia}-puente");
    let xml = format!(
        "<filter name='{nombre}' chain='root'><filterref filter='no-mac-spoofing'/><filterref filter='no-arp-mac-spoofing'/>\
         <rule action='drop' direction='out' priority='100'><udp srcportstart='67' srcportend='67'/></rule>\
         <rule action='drop' direction='inout' priority='210'><mac protocolid='ipv6'/></rule></filter>"
    );
    (nombre, xml)
}

pub(crate) struct Configuracion {
    pub prefijo: String,
    pub red: String,
    /// Nombre del filtro sin la huella de sus reglas.
    pub familia: String,
    pub filtro: String,
    pub atar: bool,
    /// Que libvirt aísle el puerto de cada tarjeta. En contenedores no puede (escribe en /sys) y lo hace el motor con nftables.
    pub aislar: bool,
}
impl Configuracion {
    pub fn leer() -> Result<Self, Error> {
        let valor = |k: &str, v: &str| std::env::var(k).unwrap_or_else(|_| v.to_owned());
        let atar = valor("VDI_ATAR_IP", "1") != "0";
        let filtro = valor("VDI_FILTRO", "vdi-alumno");
        if filtro.contains(['<', '>', '&', '\'', '"']) {
            return Err("Nombre de filtro no válido.".into());
        }
        Ok(Self {
            prefijo: valor("VDI_PREFIJO", "vdi"),
            red: valor("VDI_RED", "vdi"),
            filtro: nombre_filtro(&filtro, atar),
            familia: filtro,
            atar,
            aislar: valor("VDI_AISLAR_PUERTOS", "1") != "0",
        })
    }
    pub fn xml_filtro(&self) -> String {
        xml_filtro(&self.familia, self.atar).replacen(
            &format!("'{}'", self.familia),
            &format!("'{}'", self.filtro),
            1,
        )
    }
    /// Un filtro de esta instalación, de esta versión o de otra.
    pub fn filtro_propio(&self, nombre: &str) -> bool {
        nombre.strip_prefix(&self.familia).is_some_and(|r| {
            let huella = r.strip_prefix('-');
            let hex = |b: u8| b.is_ascii_digit() || (b'a'..=b'f').contains(&b);
            r.is_empty() || huella.is_some_and(|h| h.len() == 8 && h.bytes().all(hex))
        })
    }
}

fn xml_filtro(nombre: &str, atar: bool) -> String {
    let mut reglas = String::from("<filter name='");
    reglas.push_str(nombre);
    reglas.push_str("' chain='root'><filterref filter='no-mac-spoofing'/><filterref filter='no-arp-mac-spoofing'/>");
    if atar {
        reglas.push_str(
            "<filterref filter='no-ip-spoofing'/><filterref filter='no-arp-ip-spoofing'/>",
        );
    }
    for d in ["255.255.255.255", "10.77.0.1"] {
        reglas.push_str(&format!("<rule action='accept' direction='out' priority='100'><ip dstipaddr='{d}' protocol='udp' dstportstart='67' dstportend='67'/></rule>"));
    }
    for p in ["udp", "tcp"] {
        reglas.push_str(&format!("<rule action='accept' direction='out' priority='110'><ip dstipaddr='10.77.0.1' protocol='{p}' dstportstart='53' dstportend='53'/></rule>"));
    }
    for (r, m) in [
        ("0.0.0.0", 8),
        ("10.0.0.0", 8),
        ("100.64.0.0", 10),
        ("127.0.0.0", 8),
        ("169.254.0.0", 16),
        ("172.16.0.0", 12),
        ("192.168.0.0", 16),
        ("224.0.0.0", 3),
    ] {
        reglas.push_str(&format!("<rule action='drop' direction='out' priority='200'><ip dstipaddr='{r}' dstipmask='{m}'/></rule>"));
    }
    reglas.push_str("<rule action='drop' direction='inout' priority='210'><mac protocolid='ipv6'/></rule></filter>");
    reglas
}
// El UUID de versión 5 se calcula sobre los mismos bytes que usa Python.
fn nombre_filtro(nombre: &str, atar: bool) -> String {
    let id = Uuid::new_v5(&Uuid::NAMESPACE_URL, xml_filtro(nombre, atar).as_bytes());
    format!("{nombre}-{}", &id.simple().to_string()[..8])
}

impl Equipo {
    fn mac(&self, prefijo: &str) -> String {
        let h = self.uuid.replace('-', "");
        format!("{prefijo}:{}:{}:{}", &h[..2], &h[2..4], &h[4..6])
    }

    fn internet(&self, c: &Configuracion) -> Element {
        let mut t = nodo("interface", &[("type", "network")]);
        poner(&mut t, nodo("source", &[("network", &c.red)]));
        poner(&mut t, nodo("mac", &[("address", &self.mac("52:54:00"))]));
        poner(&mut t, nodo("model", &[("type", &self.tarjeta_red)]));
        if c.aislar {
            poner(&mut t, nodo("port", &[("isolated", "yes")]));
        }
        let mut f = nodo("filterref", &[("filter", &c.filtro)]);
        if c.atar {
            for (k, v) in [("CTRL_IP_LEARNING", "dhcp"), ("DHCPSERVER", "10.77.0.1")] {
                poner(&mut f, nodo("parameter", &[("name", k), ("value", v)]));
            }
        }
        poner(&mut t, f);
        t
    }

    fn practica(&self, x: &Tarjeta, familia: &str) -> Result<Element, Error> {
        let tipo = if x.puente.is_empty() { "udp" } else { "bridge" };
        let mut t = nodo("interface", &[("type", tipo)]);
        let mac = match x.mac.as_deref().filter(|s| !s.is_empty()) {
            Some(s)
                if s.split(':').count() == 6
                    && s.split(':')
                        .all(|v| v.len() == 2 && v.bytes().all(|n| n.is_ascii_hexdigit())) =>
            {
                s.to_owned()
            }
            Some(_) => return Err("Dirección de tarjeta no válida.".into()),
            None => {
                let h = Sha256::digest(format!("{}/{}", self.uuid, x.red));
                format!("52:54:01:{:02x}:{:02x}:{:02x}", h[0], h[1], h[2])
            }
        };
        poner(&mut t, nodo("mac", &[("address", &mac)]));
        if !x.puente.is_empty() {
            poner(&mut t, nodo("source", &[("bridge", &x.puente)]));
            if x.vlan > 0 {
                let mut v = nodo("vlan", &[]);
                poner(&mut v, nodo("tag", &[("id", &x.vlan.to_string())]));
                poner(&mut t, v);
            }
            poner(&mut t, nodo("model", &[("type", &self.tarjeta_red)]));
            let filtro = filtro_puente(familia).0;
            poner(&mut t, nodo("filterref", &[("filter", &filtro)]));
            return Ok(t);
        }
        let mut fuente = nodo(
            "source",
            &[
                ("address", "127.0.0.1"),
                ("port", &self.conmutador.to_string()),
            ],
        );
        poner(
            &mut fuente,
            nodo(
                "local",
                &[("address", "127.0.0.1"), ("port", &x.puerto.to_string())],
            ),
        );
        poner(&mut t, fuente);
        poner(&mut t, nodo("model", &[("type", &self.tarjeta_red)]));
        Ok(t)
    }

    pub(super) fn interfaces(&self, c: &Configuracion) -> Result<Vec<XMLNode>, Error> {
        let mut lista = Vec::new();
        let mut ids = BTreeSet::new();
        if self.red == "internet" {
            lista.push((self.red_sitio, 0, self.internet(c)));
        }
        if lista.len() + self.tarjetas.len() > 5 {
            return Err("Un escritorio admite 5 conexiones como mucho.".into());
        }
        for t in &self.tarjetas {
            if t.red == 0 || !ids.insert(t.red) {
                return Err("Revisa las redes de prácticas.".into());
            }
            lista.push((t.orden, t.red, self.practica(t, &c.familia)?));
        }
        lista.sort_by_key(|x| (x.0, x.1));
        Ok(lista
            .into_iter()
            .map(|(_, _, t)| XMLNode::Element(t))
            .collect())
    }

    pub(super) fn examen(&self, d: &mut Element) {
        for t in d.children.iter_mut().filter_map(XMLNode::as_mut_element) {
            if t.name == "interface"
                && (self.examen == "nada"
                    || self.examen == "practicas"
                        && t.attributes
                            .get("type")
                            .is_some_and(|s| s == "network" || s == "bridge"))
            {
                poner(t, nodo("link", &[("state", "down")]));
            }
        }
    }

    pub(super) fn cerrada(&self, r: &mut Element) -> Result<(), Error> {
        let mut linea = Element::parse(
            b"<qemu:commandline xmlns:qemu='http://libvirt.org/schemas/domain/qemu/1.0'/>"
                .as_slice(),
        )?;
        let dispositivo = format!(
            "e1000e,netdev=rdp,id=rdp0,mac={},bus=pcie.0,addr=0x10",
            self.mac("52:55:00")
        );
        for valor in [
            "-netdev",
            "user,id=rdp,restrict=on,ipv6=off",
            "-device",
            &dispositivo,
        ] {
            let mut arg = nodo("arg", &[("value", valor)]);
            arg.prefix = linea.prefix.clone();
            arg.namespace = linea.namespace.clone();
            poner(&mut linea, arg);
        }
        poner(r, linea);
        Ok(())
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn la_de_un_puente_va_con_su_etiqueta_y_su_filtro_y_el_examen_la_corta() {
        let e: Equipo = serde_json::from_value(serde_json::json!({"id":"e","generacion":1,"nombre":"E",
            "uuid":"6f9619ff-8b86-4011-b42d-00c04fc964ff","ram":1024,"cpu":1,"so":"linux","firmware":"bios","tpm":false,
            "codigo":null,"nvram":null,"disco_bus":"virtio","disco":"d","base":null,"disco2":null,"arranque":"disco","medios":[],
            "preparar":null,"video":"virtio","grafica":null,"programa":false,"usb":false,"sonido":false,"pantallas":1,"rdp":false,
            "entradas":false,"tarjeta_red":"virtio","red":"aislada","red_sitio":0,"conmutador":20000,"examen":"practicas","limites":{},
            "tarjetas":[{"red":3,"orden":1,"mac":"","puente":"br0","vlan":20},{"red":4,"orden":2,"mac":"","puerto":20001}]}))
        .expect("ficha");
        let c = Configuracion {
            prefijo: "vdi".into(),
            red: "vdi".into(),
            familia: "vdi-alumno".into(),
            filtro: "vdi-alumno".into(),
            atar: true,
            aislar: true,
        };
        let mut d = nodo("devices", &[]);
        d.children = e.interfaces(&c).expect("tarjetas");
        e.examen(&mut d);
        let mut x = Vec::new();
        d.write(&mut x).expect("XML");
        let x = String::from_utf8(x).expect("texto");
        for trozo in [
            "type=\"bridge\"",
            "bridge=\"br0\"",
            "<tag id=\"20\" />",
            "vdi-alumno-puente",
            "type=\"udp\"",
        ] {
            assert!(x.contains(trozo), "{trozo} en {x}");
        }
        // La del puente, sin cable; la aislada, con él.
        assert_eq!(x.matches("state=\"down\"").count(), 1, "{x}");
        assert!(filtro_puente("vdi-alumno").1.contains("srcportstart='67'"));
        // Con IPv6 un escritorio podría anunciarse como enrutador a toda la red del centro.
        assert!(
            filtro_puente("vdi-alumno")
                .1
                .contains("<mac protocolid='ipv6'/>")
        );
    }
}
