//! La vista rápida: de cada trama, quién, a quién y de qué tipo. Nunca su contenido.
//! Las tramas las manda cualquier máquina: ningún largo que traigan dentro se da por bueno.
use serde::Serialize;
use std::collections::VecDeque;
use std::net::{Ipv4Addr, Ipv6Addr};

/// Hasta dónde llegan los bloques enteros. Un archivo que se está escribiendo se corta ahí.
pub(super) fn enteros(datos: &[u8]) -> usize {
    let mut n = 0;
    while let Some(largo) = entero(datos, n + 4)
        && largo >= 12
        && largo % 4 == 0
        && largo <= datos.len() - n
    {
        n += largo;
    }
    n
}

fn entero(d: &[u8], i: usize) -> Option<usize> {
    let b = d.get(i..i.checked_add(4)?)?;
    Some(u32::from_le_bytes(b.try_into().ok()?) as usize)
}
fn corto(d: &[u8], i: usize) -> Option<u16> {
    Some(u16::from_be_bytes([*d.get(i)?, *d.get(i + 1)?]))
}

#[derive(Serialize)]
pub(super) struct Fila {
    /// Segundos desde 1970.
    hora: f64,
    /// Nombre de la máquina de la que sale, según el portal.
    maquina: String,
    origen: String,
    destino: String,
    protocolo: &'static str,
    /// «ipv4» o «ipv6», si va sobre uno de ellos.
    #[serde(skip_serializing_if = "str::is_empty")]
    capa: &'static str,
    resumen: String,
}

/// Las últimas que casan con el filtro, y cuántas tramas tiene la captura.
pub(super) fn ultimas(datos: &[u8], filtro: &str, cuantas: usize) -> (Vec<Fila>, usize) {
    let mut filas = VecDeque::new();
    let mut total = 0;
    let mut i = 0;
    while let (Some(tipo), Some(largo)) = (entero(datos, i), entero(datos, i + 4)) {
        let Some(bloque) = datos.get(i..i + largo).filter(|_| largo >= 12) else {
            break;
        };
        i += largo;
        if tipo != 6 {
            continue;
        }
        let Some(f) = fila(bloque) else { continue };
        total += 1;
        if filtro.is_empty() || f.protocolo == filtro || f.capa == filtro {
            filas.push_back(f);
            if filas.len() > cuantas {
                filas.pop_front();
            }
        }
    }
    (filas.into(), total)
}

fn fila(b: &[u8]) -> Option<Fila> {
    let micros = (entero(b, 12)? as u64) << 32 | entero(b, 16)? as u64;
    let dentro = entero(b, 20)?;
    let original = entero(b, 24)?;
    let trama = b.get(28..28usize.checked_add(dentro)?)?;
    let opcion = 28 + dentro.next_multiple_of(4);
    let maquina = match (b.get(opcion..opcion + 4), b.len().checked_sub(4)) {
        (Some([1, 0, n, 0]), Some(fin)) => {
            let texto = b.get(opcion + 4..opcion + 4 + usize::from(*n))?;
            (opcion + 4 + usize::from(*n) <= fin)
                .then(|| String::from_utf8_lossy(texto).into_owned())?
        }
        _ => String::new(),
    };
    let mut f = leer(trama, original);
    f.hora = micros as f64 / 1e6;
    f.maquina = maquina;
    Some(f)
}

fn mac(b: &[u8]) -> String {
    b.iter()
        .map(|x| format!("{x:02x}"))
        .collect::<Vec<_>>()
        .join(":")
}
fn ip4(d: &[u8], i: usize) -> Option<Ipv4Addr> {
    let b: [u8; 4] = d.get(i..i + 4)?.try_into().ok()?;
    Some(b.into())
}
fn ip6(d: &[u8], i: usize) -> Option<Ipv6Addr> {
    let b: [u8; 16] = d.get(i..i + 16)?.try_into().ok()?;
    Some(b.into())
}

/// Sin las etiquetas de VLAN ni la envoltura SNAP, como lo mira el conmutador.
fn carga(mut d: &[u8]) -> &[u8] {
    loop {
        d = match d {
            [0x81, 0, _, _, resto @ ..] | [0x88, 0xa8, _, _, resto @ ..] => resto,
            [a, b, 0xaa, 0xaa, 3, 0, 0, 0, resto @ ..] if u16::from_be_bytes([*a, *b]) <= 1500 => {
                resto
            }
            _ => return d,
        };
    }
}

fn leer(t: &[u8], original: usize) -> Fila {
    let trozo = |a, b| t.get(a..b).map_or_else(String::new, mac);
    let mut f = Fila {
        hora: 0.,
        maquina: String::new(),
        origen: trozo(6, 12),
        destino: trozo(0, 6),
        protocolo: "otro",
        capa: "",
        resumen: format!("Trama de {original} octetos"),
    };
    let d = t.get(12..).map(carga).unwrap_or_default();
    match d {
        [8, 6, resto @ ..] => arp(&mut f, resto),
        [8, 0, ip @ ..] => ipv4(&mut f, ip),
        [0x86, 0xdd, ip @ ..] => ipv6(&mut f, ip),
        [a, b, ..] => {
            f.resumen = format!("Tipo 0x{a:02x}{b:02x}, {original} octetos");
        }
        _ => {}
    }
    f
}

fn arp(f: &mut Fila, d: &[u8]) {
    f.protocolo = "arp";
    let (Some(que), Some(de), Some(a)) = (corto(d, 6), ip4(d, 14), ip4(d, 24)) else {
        f.resumen = "ARP incompleto".into();
        return;
    };
    f.resumen = match que {
        1 => format!("¿Quién tiene {a}? Lo pregunta {de}"),
        2 => format!("{de} está en {}", mac(&d[8..14])),
        n => format!("ARP de tipo {n}"),
    };
}

fn ipv4(f: &mut Fila, d: &[u8]) {
    f.capa = "ipv4";
    f.protocolo = "ipv4";
    let largo = d.first().map_or(0, |x| usize::from(x & 15) * 4);
    let (Some(de), Some(a), Some(&proto), Some(trozo)) =
        (ip4(d, 12), ip4(d, 16), d.get(9), corto(d, 6))
    else {
        f.resumen = "IPv4 incompleto".into();
        return;
    };
    (f.origen, f.destino) = (de.to_string(), a.to_string());
    if trozo & 0x1fff != 0 {
        f.resumen = format!("Fragmento de un paquete, protocolo {proto}");
        return;
    }
    let Some(resto) = d.get(largo..).filter(|_| largo >= 20) else {
        f.resumen = "Cabecera IPv4 incorrecta".into();
        return;
    };
    match proto {
        1 => icmp(f, resto),
        6 => tcp(f, resto),
        17 => udp(f, resto),
        n => f.resumen = format!("Protocolo {n}"),
    }
}

fn ipv6(f: &mut Fila, d: &[u8]) {
    f.capa = "ipv6";
    f.protocolo = "ipv6";
    let (Some(de), Some(a), Some(&siguiente), Some(resto)) =
        (ip6(d, 8), ip6(d, 24), d.get(6), d.get(40..))
    else {
        f.resumen = "IPv6 incompleto".into();
        return;
    };
    (f.origen, f.destino) = (de.to_string(), a.to_string());
    match siguiente {
        6 => tcp(f, resto),
        17 => udp(f, resto),
        58 => {
            f.protocolo = "icmp";
            f.resumen = match resto.first() {
                Some(128) => "Petición de eco (ping)".into(),
                Some(129) => "Respuesta de eco (ping)".into(),
                Some(133) => "Busca un enrutador".into(),
                Some(134) => "Anuncio de enrutador".into(),
                Some(135) => "Busca a un vecino".into(),
                Some(136) => "Anuncio de vecino".into(),
                Some(n) => format!("ICMPv6 de tipo {n}"),
                None => "ICMPv6 incompleto".into(),
            };
        }
        n => f.resumen = format!("Siguiente cabecera {n}"),
    }
}

fn icmp(f: &mut Fila, d: &[u8]) {
    f.protocolo = "icmp";
    let numero = |i| corto(d, i).unwrap_or(0);
    f.resumen = match d.first() {
        Some(8) => format!("Petición de eco (ping), secuencia {}", numero(6)),
        Some(0) => format!("Respuesta de eco (ping), secuencia {}", numero(6)),
        Some(3) => "Destino inalcanzable".into(),
        Some(11) => "Se ha agotado el tiempo de vida".into(),
        Some(n) => format!("ICMP de tipo {n}"),
        None => "ICMP incompleto".into(),
    };
}

fn tcp(f: &mut Fila, d: &[u8]) {
    f.protocolo = "tcp";
    let (Some(de), Some(a), Some(&marcas)) = (corto(d, 0), corto(d, 2), d.get(13)) else {
        f.resumen = "TCP incompleto".into();
        return;
    };
    let nombres = ["FIN", "SYN", "RST", "PSH", "ACK", "URG"];
    let puestas = (0..6)
        .filter(|i| marcas & (1 << i) != 0)
        .map(|i| nombres[i])
        .collect::<Vec<_>>()
        .join(", ");
    f.resumen = format!("Puerto {de} → {a} [{puestas}]");
}

fn udp(f: &mut Fila, d: &[u8]) {
    f.protocolo = "udp";
    let (Some(de), Some(a)) = (corto(d, 0), corto(d, 2)) else {
        f.resumen = "UDP incompleto".into();
        return;
    };
    f.resumen = format!("Puerto {de} → {a}");
    let resto = d.get(8..).unwrap_or_default();
    if matches!((de, a), (67 | 68, 67 | 68)) {
        f.protocolo = "dhcp";
        f.resumen = dhcp(resto).into();
    } else if matches!((de, a), (546 | 547, 546 | 547)) {
        f.protocolo = "dhcp";
        f.resumen = "DHCP para IPv6".into();
    } else if de == 53 || a == 53 {
        f.protocolo = "dns";
        f.resumen = match resto.get(2) {
            Some(x) if x & 0x80 != 0 => "Respuesta DNS".into(),
            Some(_) => "Consulta DNS".into(),
            None => "DNS incompleto".into(),
        };
    }
}

/// La opción 53 dice de qué mensaje se trata.
fn dhcp(d: &[u8]) -> &'static str {
    let mut opciones = d.get(240..).unwrap_or_default();
    while let [que, resto @ ..] = opciones {
        match (que, resto) {
            (0, _) => opciones = resto,
            (255, _) => break,
            (53, [1, tipo, ..]) => {
                return match tipo {
                    1 => "DHCP: busca un servidor",
                    2 => "DHCP: oferta de dirección",
                    3 => "DHCP: pide una dirección",
                    4 => "DHCP: rechaza la dirección",
                    5 => "DHCP: dirección concedida",
                    6 => "DHCP: petición denegada",
                    7 => "DHCP: devuelve la dirección",
                    8 => "DHCP: pide datos de la red",
                    _ => "DHCP",
                };
            }
            (_, [n, mas @ ..]) => opciones = mas.get(usize::from(*n)..).unwrap_or_default(),
            _ => break,
        }
    }
    "DHCP"
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn bloque(trama: &[u8]) -> Vec<u8> {
        let mut c = Vec::new();
        for x in [0, 0, 1_000_000, trama.len() as u32, trama.len() as u32] {
            c.extend(x.to_le_bytes());
        }
        c.extend(trama);
        c.resize(c.len().next_multiple_of(4), 0);
        c.extend([1, 0, 2, 0, b'P', b'C', 0, 0, 0, 0, 0, 0]);
        let n = (c.len() as u32 + 12).to_le_bytes();
        [&6u32.to_le_bytes()[..], &n, &c, &n].concat()
    }

    fn ip(proto: u8, resto: &[u8]) -> Vec<u8> {
        let mut t = [&[255; 6][..], &[2; 6], &[8, 0]].concat();
        t.extend([
            0x45, 0, 0, 0, 0, 0, 0, 0, 64, proto, 0, 0, 10, 0, 0, 1, 10, 0, 0, 2,
        ]);
        t.extend(resto);
        t
    }

    #[test]
    fn clasifica_sin_ensenar_contenido() {
        let secreto = b"contrasena-secreta";
        let mut dns = vec![0x9c, 0x40, 0, 53, 0, 0, 0, 0, 0, 1, 1, 0];
        dns.extend(secreto);
        let mut dhcp = vec![0, 68, 0, 67, 0, 0, 0, 0];
        dhcp.resize(248, 0);
        dhcp.extend([99, 4, 1, 2, 3, 4, 53, 1, 3, 255]);
        let tcp = [
            &[0x9c, 0x40, 0, 80, 0, 0, 0, 0, 0, 0, 0, 0, 0x50, 0x12][..],
            secreto,
        ]
        .concat();
        let mut arp = [&[255; 6][..], &[2; 6], &[8, 6, 0, 1, 8, 0, 6, 4, 0, 1]].concat();
        arp.extend([2, 2, 2, 2, 2, 2, 10, 0, 0, 1, 0, 0, 0, 0, 0, 0, 10, 0, 0, 2]);
        let mut archivo = Vec::new();
        for t in [
            arp,
            ip(1, &[8, 0, 0, 0, 0, 1, 0, 7]),
            ip(17, &dns),
            ip(17, &dhcp),
            ip(6, &tcp),
        ] {
            archivo.extend(bloque(&t));
        }
        let (filas, total) = ultimas(&archivo, "", 100);
        assert_eq!(total, 5);
        let vistas = filas
            .iter()
            .map(|f| (f.protocolo, f.resumen.as_str()))
            .collect::<Vec<_>>();
        assert_eq!(
            vistas,
            [
                ("arp", "¿Quién tiene 10.0.0.2? Lo pregunta 10.0.0.1"),
                ("icmp", "Petición de eco (ping), secuencia 7"),
                ("dns", "Consulta DNS"),
                ("dhcp", "DHCP: pide una dirección"),
                ("tcp", "Puerto 40000 → 80 [SYN, ACK]"),
            ]
        );
        assert_eq!(
            (filas[1].origen.as_str(), filas[1].maquina.as_str()),
            ("10.0.0.1", "PC")
        );
        assert_eq!(filas[1].hora, 1.);
        assert!(!serde_json::to_string(&filas).unwrap().contains("secreta"));
        assert_eq!(ultimas(&archivo, "icmp", 100).0.len(), 1);
        assert_eq!(ultimas(&archivo, "ipv4", 2).0.len(), 2);
        // A medio escribir: solo cuenta lo entero.
        for n in 0..archivo.len() {
            let entero = enteros(&archivo[..n]);
            assert!(entero <= n);
            ultimas(&archivo[..entero], "", 3);
        }
        assert_eq!(enteros(&archivo), archivo.len());
    }

    #[test]
    fn nada_de_lo_que_venga_lo_rompe() {
        let mut semilla = 7u32;
        let mut azar = move || {
            semilla = semilla.wrapping_mul(1_103_515_245).wrapping_add(12345);
            (semilla >> 16) as u8
        };
        let cabezas: [&[u8]; 5] = [&[8, 0, 0x4f], &[8, 6], &[0x86, 0xdd], &[0x81, 0, 0, 0], &[]];
        for n in 0..3000 {
            let mut t = [0; 12].to_vec();
            t.extend(cabezas[n % 5]);
            t.extend((0..n % 300).map(|_| azar()));
            leer(&t, n);
            dhcp(&t);
            let basura = (0..n % 200).map(|_| azar()).collect::<Vec<_>>();
            ultimas(&basura, "", 5);
            enteros(&basura);
            fila(&basura);
            let mut roto = bloque(&t);
            let i = usize::from(azar()) % roto.len();
            roto[i] = azar();
            ultimas(&roto, "", 5);
        }
        let largos = [6u32, 40, 0, 0, u32::MAX, u32::MAX, 0, 0, 0, 40];
        let b = largos
            .iter()
            .flat_map(|x| x.to_le_bytes())
            .collect::<Vec<_>>();
        assert!(ultimas(&b, "", 5).0.is_empty());
    }
}
