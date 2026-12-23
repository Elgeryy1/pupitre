use std::collections::HashSet;
use std::net::Ipv4Addr;

const MAC_SERVICIO: [u8; 6] = [0x52, 0x54, 1, 0, 0, 1];
const MARCA: [u8; 4] = [99, 130, 83, 99];

fn suma(datos: &[u8]) -> u16 {
    let mut total = 0u32;
    for par in datos.chunks(2) {
        total += u16::from_be_bytes([par[0], par.get(1).copied().unwrap_or(0)]) as u32;
    }
    while total > 65535 {
        total = (total & 65535) + (total >> 16);
    }
    !(total as u16)
}

fn ipv4(origen: Ipv4Addr, destino: &[u8], carga: &[u8]) -> Vec<u8> {
    let mut ip = vec![0x45, 0];
    ip.extend(((20 + carga.len()) as u16).to_be_bytes());
    ip.extend([0, 0, 0, 0, 64, 17, 0, 0]);
    ip.extend(origen.octets());
    ip.extend(destino);
    let control = suma(&ip);
    ip[10..12].copy_from_slice(&control.to_be_bytes());
    ip.extend(carga);
    ip
}

pub fn arp(t: &[u8], servidor: Ipv4Addr) -> Option<Vec<u8>> {
    if t.get(12..22)? != b"\x08\x06\0\x01\x08\0\x06\x04\0\x01"
        || t.get(38..42)? != servidor.octets()
    {
        return None;
    }
    let mut r = t[6..12].to_vec();
    r.extend(MAC_SERVICIO);
    r.extend(b"\x08\x06\0\x01\x08\0\x06\x04\0\x02");
    r.extend(MAC_SERVICIO);
    r.extend(servidor.octets());
    r.extend(&t[22..32]);
    Some(r)
}

fn mascara_de(bits: u8) -> Option<Ipv4Addr> {
    if bits > 32 {
        return None;
    }
    Some(Ipv4Addr::from(
        !((u32::MAX).checked_shr(bits.into()).unwrap_or(0)),
    ))
}

pub fn dhcp(
    t: &[u8],
    mia: Ipv4Addr,
    servidor: Ipv4Addr,
    prefijo: u8,
    rutas: &[(Ipv4Addr, u8)],
) -> Option<Vec<u8>> {
    if t.len() < 282 || t[12..14] != [8, 0] || t[23] != 17 {
        return None;
    }
    let u = 14 + (t[14] & 15) as usize * 4;
    if u < 34 || t[u + 2..u + 4] != [0, 67] {
        return None;
    }
    let b = &t[u + 8..];
    if b.len() < 240 || b[..3] != [1, 1, 6] || b[236..240] != MARCA {
        return None;
    }
    let (mut tipo, mut pide, mut para) = (&[][..], &[][..], None);
    let mut i = 240;
    while i + 1 < b.len() && b[i] != 255 {
        if b[i] == 0 {
            i += 1;
            continue;
        }
        let fin = (i + 2 + b[i + 1] as usize).min(b.len());
        let valor = &b[i + 2..fin];
        match b[i] {
            53 => tipo = valor,
            50 => pide = valor,
            54 => para = Some(valor),
            _ => {}
        }
        i = fin;
    }
    let yo = servidor.octets();
    if para.is_some_and(|x| x != yo) {
        return None;
    }
    let actual = &b[12..16];
    if pide.is_empty() && actual != [0; 4] {
        pide = actual;
    }
    let respuesta = match tipo {
        [1] => 2,
        [3] if pide.is_empty() || pide == mia.octets() => 5,
        [3] => 6,
        _ => return None,
    };
    let mut cuerpo = vec![0; 236];
    cuerpo[..3].copy_from_slice(&[2, 1, 6]);
    cuerpo[4..8].copy_from_slice(&b[4..8]);
    cuerpo[10..16].copy_from_slice(&b[10..16]);
    cuerpo[20..24].copy_from_slice(&yo);
    cuerpo[24..44].copy_from_slice(&b[24..44]);
    cuerpo.extend(MARCA);
    cuerpo.extend([53, 1, respuesta, 54, 4]);
    cuerpo.extend(yo);
    if respuesta != 6 {
        cuerpo[16..20].copy_from_slice(&mia.octets());
        for (clave, plazo) in [(51, 43200u32), (58, 21600), (59, 37800)] {
            cuerpo.extend([clave, 4]);
            cuerpo.extend(plazo.to_be_bytes());
        }
        cuerpo.extend([1, 4]);
        cuerpo.extend(mascara_de(prefijo)?.octets());
        if !rutas.is_empty() {
            let mut opciones = Vec::new();
            for &(red, bits) in rutas {
                let mascara = mascara_de(bits)?;
                if red & mascara != red {
                    return None;
                }
                opciones.push(bits);
                opciones.extend(&red.octets()[..bits.div_ceil(8) as usize]);
                opciones.extend(yo);
            }
            cuerpo.extend([121, u8::try_from(opciones.len()).ok()?]);
            cuerpo.extend(opciones);
        }
    }
    cuerpo.push(255);
    cuerpo.resize(cuerpo.len().max(300), 0);
    let mut udp = vec![0, 67, 0, 68];
    udp.extend(((8 + cuerpo.len()) as u16).to_be_bytes());
    udp.extend([0, 0]);
    udp.extend(cuerpo);
    let destino = if respuesta == 6 || b[10] & 128 != 0 || actual == [0; 4] {
        &[255; 4]
    } else {
        actual
    };
    let mut r = if destino == [255; 4] {
        vec![255; 6]
    } else {
        t[6..12].to_vec()
    };
    r.extend(MAC_SERVICIO);
    r.extend([8, 0]);
    r.extend(ipv4(servidor, destino, &udp));
    Some(r)
}

// Algunas tarjetas quitan las etiquetas de VLAN 0 y la envoltura SNAP al recibir.
fn carga(mut datos: &[u8]) -> &[u8] {
    loop {
        datos = match datos {
            [0x81, 0, a, 0, resto @ ..] | [0x88, 0xa8, a, 0, resto @ ..] if a & 15 == 0 => resto,
            [0..=5, _, 0xaa, 0xaa, 3, 0, 0, 0, resto @ ..] => resto,
            _ => return datos,
        };
    }
}

pub fn suplanta(t: &[u8], mia: Option<Ipv4Addr>, dadas: &HashSet<Ipv4Addr>) -> bool {
    let ajena = |bytes: &[u8]| {
        let ip = Ipv4Addr::new(bytes[0], bytes[1], bytes[2], bytes[3]);
        Some(ip) != mia && dadas.contains(&ip)
    };
    match carga(&t[12..]) {
        [8, 6, arp @ ..] if arp.len() >= 18 => ajena(&arp[14..18]),
        [8, 0, ip @ ..] if ip.len() >= 20 => {
            let u = (ip[0] & 15) as usize * 4;
            ajena(&ip[12..16])
                || (u >= 20
                    && ip[9] == 17
                    && ip.get(u + 2..u + 4) == Some(&[0, 68])
                    && ip[6] & 31 == 0
                    && ip[7] == 0)
        }
        _ => false,
    }
}
