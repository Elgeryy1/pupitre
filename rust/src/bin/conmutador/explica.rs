//! Qué es una trama, en español llano y por capas, sacado solo de sus cabeceras.
//! Lo que dicen las aplicaciones no se mira, ni el nombre que se pregunta al DNS. Lo que no se reconoce, se dice.
use super::paquetes::carga;
use super::trafico::clase;
use serde::Serialize;
use std::net::Ipv4Addr;

#[derive(Clone, Serialize)]
pub struct Capa {
    pub nombre: &'static str,
    pub datos: Vec<String>,
}
#[derive(Clone, Serialize)]
pub struct Explica {
    /// El mismo que cuenta Red viva: arp, icmp, dhcp, dns, tcp, udp u otro.
    pub tipo: &'static str,
    pub titulo: String,
    pub capas: Vec<Capa>,
    /// De TCP: es el saludo, la despedida o una confirmación sin datos.
    #[serde(skip)]
    pub sin_datos: bool,
}

const CORTADA: &str = "La trama llega cortada: no se puede leer más.";

fn mac(m: &[u8]) -> String {
    m.iter()
        .map(|b| format!("{b:02x}"))
        .collect::<Vec<_>>()
        .join(":")
}
fn ip(b: &[u8]) -> Ipv4Addr {
    <[u8; 4]>::try_from(b).map_or(Ipv4Addr::UNSPECIFIED, Ipv4Addr::from)
}
fn numero(b: &[u8]) -> u32 {
    b.iter().fold(0, |x, &y| x << 8 | u32::from(y))
}

fn servicio(puerto: u32) -> &'static str {
    match puerto {
        21 => " (transferir archivos, FTP)",
        22 => " (consola remota, SSH)",
        23 => " (consola remota sin cifrar, Telnet)",
        25 => " (correo)",
        53 => " (nombres, DNS)",
        67 | 68 => " (direcciones, DHCP)",
        80 => " (web sin cifrar)",
        443 => " (web cifrada)",
        445 => " (archivos compartidos)",
        3389 => " (escritorio remoto)",
        _ => "",
    }
}

impl Explica {
    fn pon(&mut self, nombre: &'static str, datos: Vec<String>) {
        self.capas.push(Capa { nombre, datos });
    }
}

pub fn explicar(trama: &[u8]) -> Explica {
    let mut x = Explica {
        tipo: clase(trama).0,
        titulo: "Paquete que Pupitre no sabe explicar".into(),
        capas: vec![],
        sin_datos: false,
    };
    let Some(resto) = trama.get(12..).filter(|r| r.len() >= 2) else {
        x.titulo = "Trama cortada".into();
        x.pon("Ethernet", vec![CORTADA.into()]);
        return x;
    };
    let destino = &trama[..6];
    let para = if destino == [255; 6] {
        "todas las tarjetas de la red (difusión)".into()
    } else if destino[0] & 1 != 0 {
        format!("un grupo de tarjetas ({})", mac(destino))
    } else {
        format!("la tarjeta {}", mac(destino))
    };
    x.pon(
        "Ethernet: de tarjeta a tarjeta",
        vec![
            format!("Sale de la tarjeta {}", mac(&trama[6..12])),
            format!("Va a {para}"),
        ],
    );
    match carga(resto) {
        [8, 6, a @ ..] => arp(&mut x, a),
        [8, 0, a @ ..] => ipv4(&mut x, a),
        [0x86, 0xdd, ..] => {
            x.titulo = "Paquete IPv6".into();
            x.pon(
                "IPv6",
                vec!["Pupitre todavía no explica IPv6. Muchos sistemas lo mandan solos.".into()],
            );
        }
        [a, b, ..] => {
            let t = u16::from_be_bytes([*a, *b]);
            x.pon(
                "Contenido",
                vec![if t <= 1500 {
                    "Trama de las antiguas, sin tipo (por ejemplo, la que usan los conmutadores entre sí). No se reconoce.".into()
                } else {
                    format!("Tipo 0x{t:04x}: no se reconoce.")
                }],
            );
        }
        _ => x.pon("Contenido", vec![CORTADA.into()]),
    }
    x
}

fn arp(x: &mut Explica, a: &[u8]) {
    let Some(a) = a.get(..28).filter(|a| a[..6] == [0, 1, 8, 0, 6, 4]) else {
        x.titulo = "ARP que no se entiende".into();
        return x.pon("ARP", vec![CORTADA.into()]);
    };
    let (op, sm, si, ti) = (
        numero(&a[6..8]),
        mac(&a[8..14]),
        ip(&a[14..18]),
        ip(&a[24..28]),
    );
    let (titulo, datos) = match op {
        1 if si.is_unspecified() => (
            format!("¿Alguien usa ya {ti}?"),
            vec![
                format!(
                    "Antes de quedarse la dirección {ti}, comprueba que no la tiene otra máquina."
                ),
                "Se manda a todas porque no sabe quién podría tenerla. Si nadie contesta, es suya."
                    .into(),
            ],
        ),
        1 if si == ti => (
            format!("Aviso: {si} soy yo"),
            vec![format!(
                "Sin que se lo pregunten, cuenta a todas que {si} está en la tarjeta {sm}."
            )],
        ),
        1 => (
            format!("¿Quién tiene {ti}?"),
            vec![
                format!("Pregunta {si}: ¿qué tarjeta tiene la dirección {ti}?"),
                "Se manda a todas porque todavía no sabe cuál es la tarjeta que busca.".into(),
                format!("Pide que se lo contesten a la tarjeta {sm}."),
            ],
        ),
        2 => (
            format!("{si} la tengo yo"),
            vec![
                format!("Contesta: la dirección {si} es la de la tarjeta {sm}."),
                format!("Va solo a quien preguntaba ({ti}), que apuntará la respuesta un rato."),
            ],
        ),
        n => (
            "ARP que no se reconoce".into(),
            vec![format!("Operación número {n}.")],
        ),
    };
    x.titulo = titulo;
    x.pon("ARP: de dirección IP a tarjeta", datos);
}

fn ipv4(x: &mut Explica, a: &[u8]) {
    let u = a.first().map_or(0, |b| usize::from(b & 15) * 4);
    if a.len() < 20 || a[0] >> 4 != 4 || u < 20 || a.len() < u {
        x.titulo = "Paquete IP cortado o mal formado".into();
        return x.pon("IP", vec![CORTADA.into()]);
    }
    let (origen, destino, total) = (ip(&a[12..16]), ip(&a[16..20]), numero(&a[2..4]) as usize);
    let mut datos = vec![
        format!("De {origen} a {destino}"),
        format!("Le quedan {} saltos entre redes (TTL)", a[8]),
    ];
    if total > a.len() || total < u {
        datos.push(CORTADA.into());
    }
    x.pon("IP: de máquina a máquina", datos);
    x.titulo = format!("Paquete de {origen} a {destino}");
    let dentro = &a[u..total.clamp(u, a.len())];
    if a[6] & 31 != 0 || a[7] != 0 {
        return x.pon(
            "Contenido",
            vec!["Es un trozo de un paquete mayor, que venía partido.".into()],
        );
    }
    match a[9] {
        1 => icmp(x, dentro, origen, destino),
        6 => tcp(x, dentro),
        17 => udp(x, dentro),
        n => x.pon(
            "Contenido",
            vec![format!("Protocolo número {n}: no se reconoce.")],
        ),
    }
}

fn icmp(x: &mut Explica, a: &[u8], origen: Ipv4Addr, destino: Ipv4Addr) {
    if a.len() < 8 {
        x.titulo = "ICMP cortado".into();
        return x.pon("ICMP", vec![CORTADA.into()]);
    }
    let (id, vez) = (numero(&a[4..6]), numero(&a[6..8]));
    let (titulo, datos) = match (a[0], a[1]) {
        (8, _) => (
            format!("Ping: ¿{destino}, estás ahí?"),
            vec![
                format!("Petición de eco número {vez} (tanda {id}): {origen} pide a {destino} que le devuelva lo mismo."),
                "Sirve para saber si se llega y cuánto se tarda.".into(),
            ],
        ),
        (0, _) => (
            format!("Ping: sí, {origen} está aquí"),
            vec![format!("Respuesta de eco número {vez} (tanda {id}), para {destino}.")],
        ),
        (3, c) => (
            "No se puede llegar".into(),
            vec![match c {
                0 => "No se conoce camino hasta esa red.",
                1 => "Esa máquina no contesta.",
                3 => "En ese puerto no hay ningún programa escuchando.",
                13 => "Un cortafuegos no lo deja pasar.",
                _ => "No se ha podido entregar.",
            }
            .into()],
        ),
        (11, _) => (
            "Se le han acabado los saltos".into(),
            vec!["El paquete ha pasado por demasiados encaminadores y se ha descartado. Así funciona «traceroute».".into()],
        ),
        (t, c) => (
            "Aviso de red que no se reconoce".into(),
            vec![format!("ICMP de tipo {t}, código {c}.")],
        ),
    };
    x.titulo = titulo;
    x.pon("ICMP: avisos y ping", datos);
}

fn tcp(x: &mut Explica, a: &[u8]) {
    let u = a.get(12).map_or(0, |b| usize::from(b >> 4) * 4);
    if a.len() < 20 || u < 20 || a.len() < u {
        x.titulo = "TCP cortado".into();
        return x.pon("TCP", vec![CORTADA.into()]);
    }
    let (de, para) = (numero(&a[..2]), numero(&a[2..4]));
    let (orden, confirma) = (numero(&a[4..8]), numero(&a[8..12]));
    let (fin, syn, rst, ack) = (
        a[13] & 1 != 0,
        a[13] & 2 != 0,
        a[13] & 4 != 0,
        a[13] & 16 != 0,
    );
    let n = a.len() - u;
    x.sin_datos = n == 0 || syn || fin || rst;
    let (titulo, que) = if rst {
        ("Conexión rechazada o cortada de golpe", "RST: «aquí no hay conexión». Pasa si nadie escucha en ese puerto o si se corta sin despedirse.".to_owned())
    } else if syn && ack {
        (
            "Saludo TCP, paso 2: de acuerdo",
            format!("SYN y ACK: acepta, confirma el número {confirma} y propone el suyo, {orden}."),
        )
    } else if syn {
        (
            "Saludo TCP, paso 1: ¿hablamos?",
            format!("SYN: quiere abrir una conexión y empieza a contar en {orden}."),
        )
    } else if fin {
        (
            "TCP: he terminado",
            "FIN: ya no va a mandar más. La otra parte lo confirma y se despide igual.".to_owned(),
        )
    } else if n > 0 {
        (
            "Datos por TCP",
            format!("Lleva {n} octetos de la aplicación. Pupitre no enseña lo que dicen."),
        )
    } else if ack {
        (
            "TCP: recibido",
            format!(
                "ACK: confirma que le ha llegado todo hasta el número {confirma}. Si va justo detrás del paso 2, es el paso 3 del saludo y la conexión queda abierta."
            ),
        )
    } else {
        (
            "TCP que no se reconoce",
            "Sin las marcas de siempre.".to_owned(),
        )
    };
    x.titulo = titulo.into();
    x.pon(
        "TCP: una conexión con orden y confirmaciones",
        vec![
            format!(
                "Del puerto {de}{} al puerto {para}{}",
                servicio(de),
                servicio(para)
            ),
            que,
        ],
    );
}

fn udp(x: &mut Explica, a: &[u8]) {
    if a.len() < 8 {
        x.titulo = "UDP cortado".into();
        return x.pon("UDP", vec![CORTADA.into()]);
    }
    let (de, para) = (numero(&a[..2]), numero(&a[2..4]));
    x.titulo = format!("Mensaje UDP al puerto {para}");
    x.pon(
        "UDP: mensajes sueltos, sin confirmación",
        vec![format!(
            "Del puerto {de}{} al puerto {para}{}",
            servicio(de),
            servicio(para)
        )],
    );
    match x.tipo {
        "dhcp" => dhcp(x, &a[8..]),
        "dns" => dns(x, &a[8..]),
        _ => x.pon(
            "Contenido",
            vec!["Lo que lleva es de la aplicación: no se enseña.".into()],
        ),
    }
}

fn dhcp(x: &mut Explica, b: &[u8]) {
    if b.len() < 240 || b[236..240] != [99, 130, 83, 99] {
        x.titulo = "DHCP cortado o mal formado".into();
        return x.pon("DHCP", vec![CORTADA.into()]);
    }
    let (mut tipo, mut pide, mut servidor, mut plazo, mut mascara, mut puerta, mut nombres) =
        (0, None, None, None, None, None, vec![]);
    let mut i = 240;
    while i + 1 < b.len() && b[i] != 255 {
        if b[i] == 0 {
            i += 1;
            continue;
        }
        let fin = (i + 2 + usize::from(b[i + 1])).min(b.len());
        let v = &b[i + 2..fin];
        match (b[i], v.len()) {
            (53, 1) => tipo = v[0],
            (50, 4) => pide = Some(ip(v)),
            (54, 4) => servidor = Some(ip(v)),
            (51, 4) => plazo = Some(numero(v)),
            (1, 4) => mascara = Some(ip(v)),
            (3, n) if n >= 4 => puerta = Some(ip(&v[..4])),
            (6, n) if n >= 4 => {
                nombres = v
                    .as_chunks::<4>()
                    .0
                    .iter()
                    .take(3)
                    .map(|x| Ipv4Addr::from(*x))
                    .collect()
            }
            _ => {}
        }
        i = fin;
    }
    let dada = ip(&b[16..20]);
    let (titulo, que) = match tipo {
        1 => (
            "DHCP 1: ¿hay quien me dé una dirección?",
            "Acaba de llegar y no tiene dirección, así que pregunta a todas (DISCOVER).".to_owned(),
        ),
        2 => (
            "DHCP 2: te ofrezco una",
            format!("El servidor ofrece la dirección {dada} (OFFER)."),
        ),
        3 => (
            "DHCP 3: me la quedo",
            format!(
                "Pide quedarse con {} (REQUEST). Lo dice a todas para que otros servidores retiren su oferta.",
                pide.unwrap_or_else(|| ip(&b[12..16]))
            ),
        ),
        4 => (
            "DHCP: esa dirección ya está en uso",
            "La rechaza porque ha visto que otra la tiene (DECLINE).".to_owned(),
        ),
        5 => (
            "DHCP 4: concedida",
            format!("El servidor confirma: la dirección {dada} es tuya (ACK)."),
        ),
        6 => (
            "DHCP: no puede ser",
            "El servidor le niega esa dirección (NAK); tendrá que empezar de nuevo.".to_owned(),
        ),
        7 => (
            "DHCP: devuelvo mi dirección",
            "Ya no la necesita (RELEASE).".to_owned(),
        ),
        8 => (
            "DHCP: ya tengo dirección, dime lo demás",
            "Pide solo los otros datos de la red (INFORM).".to_owned(),
        ),
        _ => (
            "DHCP que no se reconoce",
            format!("Mensaje de tipo {tipo}."),
        ),
    };
    x.titulo = titulo.into();
    let mut datos = vec![que, format!("Para la tarjeta {}", mac(&b[28..34]))];
    datos.extend(mascara.map(|m| format!("Máscara: {m}")));
    datos.extend(puerta.map(|m| format!("Puerta de enlace: {m}")));
    if !nombres.is_empty() {
        datos.push(format!(
            "Servidores de nombres: {}",
            nombres
                .iter()
                .map(ToString::to_string)
                .collect::<Vec<_>>()
                .join(", ")
        ));
    }
    datos.extend(plazo.map(|s| format!("Se la presta durante {} minutos", s / 60)));
    datos.extend(servidor.map(|s| format!("Servidor DHCP: {s}")));
    x.pon("DHCP: reparto de direcciones", datos);
}

fn dns(x: &mut Explica, b: &[u8]) {
    if b.len() < 12 {
        x.titulo = "DNS cortado".into();
        return x.pon("DNS", vec![CORTADA.into()]);
    }
    let (respuesta, codigo, id) = (b[2] & 128 != 0, b[3] & 15, numero(&b[..2]));
    let (preguntas, respuestas) = (numero(&b[4..6]), numero(&b[6..8]));
    // El nombre se salta: solo interesa el tipo de dato que se pide.
    let mut i = 12;
    while let Some(&n) = b.get(i).filter(|&&n| n > 0 && n < 64) {
        i += 1 + usize::from(n);
    }
    let pide = match b.get(i..i + 3).filter(|v| preguntas > 0 && v[0] == 0) {
        Some(v) => match numero(&v[1..]) {
            1 => "la dirección IPv4 (A)",
            28 => "la dirección IPv6 (AAAA)",
            12 => "el nombre de una dirección (PTR)",
            15 => "el servidor de correo (MX)",
            _ => "otro dato",
        },
        None => "un dato",
    };
    let (titulo, que) = if !respuesta {
        (
            "DNS: ¿qué dirección tiene este nombre?",
            format!("Pregunta número {id}: pide {pide} de un nombre."),
        )
    } else if codigo == 3 {
        (
            "DNS: ese nombre no existe",
            format!("Contesta a la pregunta número {id} que no hay tal nombre."),
        )
    } else if codigo != 0 {
        (
            "DNS: no puedo contestar",
            format!("Contesta a la pregunta número {id} con un error ({codigo})."),
        )
    } else {
        (
            "DNS: la respuesta",
            format!("Contesta a la pregunta número {id} con {respuestas} resultado(s)."),
        )
    };
    x.titulo = titulo.into();
    x.pon(
        "DNS: de nombre a dirección",
        vec![
            que,
            "El nombre no se enseña: Pupitre no mira qué busca cada cual.".into(),
        ],
    );
}

#[cfg(test)]
pub(super) mod pruebas;
