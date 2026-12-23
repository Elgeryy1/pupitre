//! XML de un proveedor SAML: se lee una vez y la firma se comprueba sobre el mismo árbol del que luego se sacan los datos.
//! Así no hay dos lecturas que puedan entender cosas distintas ni un identificador que lleve a otro elemento.
use super::claves_firma::Publica;
use base64ct::{Base64, Encoding};
use sha2::{Digest, Sha256, Sha384, Sha512};
use std::{
    collections::{BTreeMap, BTreeSet},
    rc::Rc,
};
use subtle::ConstantTimeEq;
use xml::reader::{ParserConfig, XmlEvent};

pub(super) const DS: &str = "http://www.w3.org/2000/09/xmldsig#";
const EXC: &str = "http://www.w3.org/2001/10/xml-exc-c14n#";
const EXC_COMENTARIOS: &str = "http://www.w3.org/2001/10/xml-exc-c14n#WithComments";
const ENVUELTA: &str = "http://www.w3.org/2000/09/xmldsig#enveloped-signature";
const HONDO: usize = 64;
const NODOS: usize = 10_000;
const PREFIJOS: usize = 34; // contando «xml» y «xmlns», que siempre están

type Espacios = Rc<BTreeMap<String, String>>;

struct Atributo {
    prefijo: String,
    ns: String,
    nombre: String,
    valor: String,
}
enum Hijo {
    Nodo(Nodo),
    Texto(String),
}
pub(super) struct Nodo {
    prefijo: String,
    ns: String,
    nombre: String,
    atributos: Vec<Atributo>,
    espacios: Espacios,
    hijos: Vec<Hijo>,
}

impl Nodo {
    /// Sin DTD, entidades propias ni instrucciones de proceso. Los comentarios se quitan antes de comprobar nada.
    pub(super) fn leer(crudo: &[u8]) -> Option<Self> {
        let texto = std::str::from_utf8(crudo).ok()?;
        if texto.contains("<!DOCTYPE") || texto.contains("<!ENTITY") {
            return None;
        }
        let texto = texto.replace("\r\n", "\n").replace('\r', "\n");
        let lector = ParserConfig::new()
            .override_encoding(Some(xml::Encoding::Utf8))
            .allow_multiple_root_elements(false)
            .max_attributes(64)
            .max_name_length(1024)
            .ignore_comments(true)
            .cdata_to_characters(true)
            .whitespace_to_characters(true)
            .create_reader(texto.as_bytes());
        let mut pila: Vec<Self> = Vec::new();
        let (mut raiz, mut cuantos) = (None, 0);
        for evento in lector {
            match evento.ok()? {
                XmlEvent::StartElement {
                    name,
                    attributes,
                    namespace,
                } => {
                    cuantos += 1;
                    if pila.len() == HONDO || cuantos > NODOS || namespace.0.len() > PREFIJOS {
                        return None;
                    }
                    let espacios = match pila.last() {
                        Some(p) if *p.espacios == namespace.0 => p.espacios.clone(),
                        _ => Rc::new(namespace.0),
                    };
                    pila.push(Self {
                        prefijo: name.prefix.unwrap_or_default(),
                        ns: name.namespace.unwrap_or_default(),
                        nombre: name.local_name,
                        atributos: attributes
                            .into_iter()
                            .map(|a| Atributo {
                                prefijo: a.name.prefix.unwrap_or_default(),
                                ns: a.name.namespace.unwrap_or_default(),
                                nombre: a.name.local_name,
                                valor: a.value,
                            })
                            .collect(),
                        espacios,
                        hijos: Vec::new(),
                    });
                }
                XmlEvent::EndElement { .. } => {
                    let nodo = pila.pop()?;
                    match pila.last_mut() {
                        Some(p) => p.hijos.push(Hijo::Nodo(nodo)),
                        None => raiz = Some(nodo),
                    }
                }
                XmlEvent::Characters(s) | XmlEvent::CData(s) | XmlEvent::Whitespace(s) => {
                    if let Some(p) = pila.last_mut() {
                        match p.hijos.last_mut() {
                            Some(Hijo::Texto(t)) => t.push_str(&s),
                            _ => p.hijos.push(Hijo::Texto(s)),
                        }
                    }
                }
                XmlEvent::Doctype { .. } | XmlEvent::ProcessingInstruction { .. } => return None,
                _ => {}
            }
        }
        raiz
    }

    pub(super) fn es(&self, ns: &str, nombre: &str) -> bool {
        self.ns == ns && self.nombre == nombre
    }

    pub(super) fn atributo(&self, nombre: &str) -> Option<&str> {
        self.atributos
            .iter()
            .find(|a| a.ns.is_empty() && a.nombre == nombre)
            .map(|a| a.valor.as_str())
    }

    pub(super) fn nodos(&self) -> impl Iterator<Item = &Self> {
        self.hijos.iter().filter_map(|h| match h {
            Hijo::Nodo(n) => Some(n),
            Hijo::Texto(_) => None,
        })
    }

    pub(super) fn todos<'a>(
        &'a self,
        ns: &'a str,
        nombre: &'a str,
    ) -> impl Iterator<Item = &'a Self> {
        self.nodos().filter(move |n| n.es(ns, nombre))
    }

    /// El único hijo con ese nombre. Con dos, ninguno.
    pub(super) fn uno(&self, ns: &str, nombre: &str) -> Option<&Self> {
        let mut l = self.nodos().filter(|n| n.es(ns, nombre));
        l.next().filter(|_| l.next().is_none())
    }

    /// El texto entero de un elemento que no puede tener otros dentro.
    pub(super) fn texto(&self) -> Option<String> {
        self.nodos().next().is_none().then(|| self.principio())
    }

    /// El texto que hay antes del primer elemento.
    pub(super) fn principio(&self) -> String {
        match self.hijos.first() {
            Some(Hijo::Texto(t)) => t.clone(),
            _ => String::new(),
        }
    }

    /// Cuántos elementos cumplen algo, contando este y todo lo que hay dentro.
    pub(super) fn cuenta(&self, f: &dyn Fn(&Self) -> bool) -> usize {
        usize::from(f(self)) + self.nodos().map(|n| n.cuenta(f)).sum::<usize>()
    }

    /// Los hijos vienen en este orden, cada uno entre un mínimo y un máximo de veces, y no hay nada más.
    pub(super) fn ordenado(&self, orden: &[(&str, &str, usize, usize)]) -> bool {
        if self
            .hijos
            .iter()
            .any(|h| matches!(h, Hijo::Texto(t) if !t.trim_ascii().is_empty()))
        {
            return false;
        }
        let mut hijos = self.nodos().peekable();
        for &(ns, nombre, minimo, maximo) in orden {
            let mut n = 0;
            while n < maximo && hijos.next_if(|h| h.es(ns, nombre)).is_some() {
                n += 1;
            }
            if n < minimo {
                return false;
            }
        }
        hijos.next().is_none()
    }

    /// No se repite ningún «ID» en todo el documento.
    pub(super) fn sin_repetidos(&self) -> bool {
        fn mirar<'a>(n: &'a Nodo, vistos: &mut BTreeSet<&'a str>) -> bool {
            n.atributo("ID").is_none_or(|id| vistos.insert(id))
                && n.nodos().all(|h| mirar(h, vistos))
        }
        mirar(self, &mut BTreeSet::new())
    }

    /// Canonicalización exclusiva 1.0, sin comentarios. `salvo` es la firma que va dentro de lo firmado.
    fn canonico(
        &self,
        salvo: Option<&Self>,
        incluidos: &BTreeSet<String>,
        dados: &BTreeMap<&str, &str>,
        s: &mut String,
    ) {
        let nombre = |p: &str, n: &str| {
            if p.is_empty() {
                n.to_owned()
            } else {
                format!("{p}:{n}")
            }
        };
        let etiqueta = nombre(&self.prefijo, &self.nombre);
        s.push('<');
        s.push_str(&etiqueta);
        // Los prefijos que se usan aquí, más los que pide la firma. El del propio XML no se escribe nunca.
        let usados: BTreeSet<&str> = std::iter::once(self.prefijo.as_str())
            .chain(
                self.atributos
                    .iter()
                    .map(|a| a.prefijo.as_str())
                    .filter(|p| !p.is_empty()),
            )
            .chain(
                incluidos
                    .iter()
                    .map(String::as_str)
                    .filter(|p| p.is_empty() || self.espacios.contains_key(*p)),
            )
            .filter(|p| !matches!(*p, "xml" | "xmlns"))
            .collect();
        let mut suyos = dados.clone();
        for p in usados {
            let uri = self.espacios.get(p).map_or("", String::as_str);
            if dados.get(p).copied().unwrap_or("") == uri {
                continue;
            }
            s.push(' ');
            s.push_str(&if p.is_empty() {
                "xmlns".to_owned()
            } else {
                nombre("xmlns", p)
            });
            s.push_str("=\"");
            escapar(uri, true, s);
            s.push('"');
            suyos.insert(p, uri);
        }
        let mut atributos: Vec<_> = self.atributos.iter().collect();
        atributos.sort_by(|a, b| (&a.ns, &a.nombre).cmp(&(&b.ns, &b.nombre)));
        for a in atributos {
            s.push(' ');
            s.push_str(&nombre(&a.prefijo, &a.nombre));
            s.push_str("=\"");
            escapar(&a.valor, true, s);
            s.push('"');
        }
        s.push('>');
        for h in &self.hijos {
            match h {
                Hijo::Texto(t) => escapar(t, false, s),
                Hijo::Nodo(n) if salvo.is_some_and(|x| std::ptr::eq(x, n)) => {}
                Hijo::Nodo(n) => n.canonico(None, incluidos, &suyos, s),
            }
        }
        s.push_str("</");
        s.push_str(&etiqueta);
        s.push('>');
    }

    /// Este elemento lleva dentro una firma suya, de una de esas claves, que lo cubre entero y no cubre otra cosa.
    pub(super) fn firmado(&self, claves: &[Publica]) -> bool {
        self.comprobar_firma(claves).is_some()
    }

    fn comprobar_firma(&self, claves: &[Publica]) -> Option<()> {
        let firma = self.uno(DS, "Signature")?;
        // KeyInfo se admite, pero no se mira: valen las claves de los metadatos y ninguna más.
        let cabe = firma.ordenado(&[
            (DS, "SignedInfo", 1, 1),
            (DS, "SignatureValue", 1, 1),
            (DS, "KeyInfo", 0, 1),
        ]);
        let info = firma.uno(DS, "SignedInfo")?;
        let cabe = cabe
            && info.ordenado(&[
                (DS, "CanonicalizationMethod", 1, 1),
                (DS, "SignatureMethod", 1, 1),
                (DS, "Reference", 1, 1),
            ]);
        let referencia = info.uno(DS, "Reference")?;
        let cabe = cabe
            && referencia.ordenado(&[
                (DS, "Transforms", 1, 1),
                (DS, "DigestMethod", 1, 1),
                (DS, "DigestValue", 1, 1),
            ]);
        let id = self.atributo("ID").filter(|s| !s.is_empty())?;
        if !cabe || referencia.atributo("URI")?.strip_prefix('#') != Some(id) {
            return None;
        }
        let pasos = referencia.uno(DS, "Transforms")?;
        if !pasos.ordenado(&[(DS, "Transform", 2, 2)]) {
            return None;
        }
        let mut pasos = pasos.nodos();
        let primero = pasos.next()?;
        if primero.atributo("Algorithm") != Some(ENVUELTA) || primero.nodos().next().is_some() {
            return None;
        }
        let mut texto = String::new();
        let incluidos = exclusiva(pasos.next()?)?;
        self.canonico(Some(firma), &incluidos, &BTreeMap::new(), &mut texto);
        let resumen = match referencia.uno(DS, "DigestMethod")?.atributo("Algorithm")? {
            "http://www.w3.org/2001/04/xmlenc#sha256" => Sha256::digest(&texto).to_vec(),
            "http://www.w3.org/2001/04/xmldsig-more#sha384" => Sha384::digest(&texto).to_vec(),
            "http://www.w3.org/2001/04/xmlenc#sha512" => Sha512::digest(&texto).to_vec(),
            _ => return None,
        };
        let esperado = en_base64(&referencia.uno(DS, "DigestValue")?.texto()?)?;
        if !bool::from(resumen.as_slice().ct_eq(&esperado)) {
            return None;
        }
        let incluidos = exclusiva(info.uno(DS, "CanonicalizationMethod")?)?;
        texto.clear();
        info.canonico(None, &incluidos, &BTreeMap::new(), &mut texto);
        let algoritmo = algoritmo(info.uno(DS, "SignatureMethod")?.atributo("Algorithm")?)?;
        let valor = en_base64(&firma.uno(DS, "SignatureValue")?.texto()?)?;
        claves
            .iter()
            .any(|k| k.firma_vale(algoritmo, texto.as_bytes(), &valor))
            .then_some(())
    }
}

/// Los prefijos que hay que escribir aunque no se usen, si es la canonicalización exclusiva. Otra no se admite.
fn exclusiva(n: &Nodo) -> Option<BTreeSet<String>> {
    if !matches!(n.atributo("Algorithm"), Some(EXC | EXC_COMENTARIOS))
        || !n.ordenado(&[(EXC, "InclusiveNamespaces", 0, 1)])
    {
        return None;
    }
    Some(
        n.uno(EXC, "InclusiveNamespaces")
            .and_then(|l| l.atributo("PrefixList"))
            .unwrap_or_default()
            .split_ascii_whitespace()
            .map(|p| if p == "#default" { "" } else { p }.to_owned())
            .collect(),
    )
}

/// Ni SHA-1 ni DSA ni claves compartidas.
pub(super) fn algoritmo(uri: &str) -> Option<&'static str> {
    Some(
        match uri.strip_prefix("http://www.w3.org/2001/04/xmldsig-more#")? {
            "rsa-sha256" => "RS256",
            "rsa-sha384" => "RS384",
            "rsa-sha512" => "RS512",
            "ecdsa-sha256" => "ES256",
            "ecdsa-sha384" => "ES384",
            _ => return None,
        },
    )
}

pub(super) fn en_base64(s: &str) -> Option<Vec<u8>> {
    let limpio: String = s.chars().filter(|c| !c.is_ascii_whitespace()).collect();
    Base64::decode_vec(&limpio).ok()
}

fn escapar(t: &str, atributo: bool, s: &mut String) {
    for c in t.chars() {
        match c {
            '&' => s.push_str("&amp;"),
            '<' => s.push_str("&lt;"),
            '>' if !atributo => s.push_str("&gt;"),
            '"' if atributo => s.push_str("&quot;"),
            '\t' if atributo => s.push_str("&#x9;"),
            '\n' if atributo => s.push_str("&#xA;"),
            '\r' => s.push_str("&#xD;"),
            c => s.push(c),
        }
    }
}

#[test]
fn canonicalizacion_exclusiva() {
    // Los dos primeros son los ejemplos de la recomendación (apartado 2.2): el mismo elemento en dos sitios da lo mismo.
    let de = |xml: &str, incluidos: &[&str]| {
        let raiz = Nodo::leer(xml.as_bytes()).expect("XML de prueba");
        let n = raiz.nodos().next().expect("un hijo");
        let mut s = String::new();
        let incluidos = incluidos.iter().map(|p| (*p).to_owned()).collect();
        n.canonico(None, &incluidos, &BTreeMap::new(), &mut s);
        s
    };
    let dentro = r#"<n1:elem2 xmlns:n1="http://example.net" xml:lang="en"><n3:stuff xmlns:n3="ftp://example.org"/></n1:elem2>"#;
    let sale = r#"<n1:elem2 xmlns:n1="http://example.net" xml:lang="en"><n3:stuff xmlns:n3="ftp://example.org"></n3:stuff></n1:elem2>"#;
    for fuera in [
        format!(
            r#"<n0:pdu xmlns:n0="http://a.example" xmlns:n1="http://b.example">{dentro}</n0:pdu>"#
        ),
        format!(r#"<n2:pdu xmlns:n2="http://foo.example" xml:space="retain">{dentro}</n2:pdu>"#),
    ] {
        assert_eq!(de(&fuera, &[]), sale);
    }
    // Espacios de nombres pedidos, orden de atributos, espacio por defecto que se quita y caracteres con escape.
    let xml = "<r xmlns=\"urn:d\" xmlns:a=\"urn:z\" xmlns:b=\"urn:a\" xmlns:c=\"urn:c\"><x z=\"1\" a:p=\"&quot;&#10;'>\" b:q=\"2\" c=\"\t\"><y xmlns=\"\">&gt;&#13;<!-- no --><![CDATA[&]]></y></x></r>";
    assert_eq!(
        de(xml, &["c"]),
        "<x xmlns=\"urn:d\" xmlns:a=\"urn:z\" xmlns:b=\"urn:a\" xmlns:c=\"urn:c\" c=\" \" z=\"1\" b:q=\"2\" a:p=\"&quot;&#xA;'>\"><y xmlns=\"\">&gt;&#xD;&amp;</y></x>"
    );
}
