//! RDCleanPath, de Devolutions: un mensaje ASN.1 DER de ida y otro de vuelta. Lo que llega es del navegador o de la máquina.

pub(super) const VERSION: u32 = 3390;
/// Del 16384 en adelante son para cada pasante.
pub(super) const NO_RESPONDE: u32 = 16386;

fn der(marca: u8, dato: &[u8]) -> Vec<u8> {
    let n = dato.len();
    let mut res = vec![marca];
    if n < 128 {
        res.push(n as u8);
    } else {
        let b = n.to_be_bytes();
        let b = &b[b.iter().take_while(|x| **x == 0).count()..];
        res.push(0x80 | b.len() as u8);
        res.extend(b);
    }
    res.extend(dato);
    res
}
fn entero(n: u32) -> Vec<u8> {
    let b = [&[0][..], &n.to_be_bytes()].concat();
    // Sin ceros de más, salvo el que hace falta para que no parezca negativo.
    let sobran = b.windows(2).take_while(|x| x[0] == 0 && x[1] < 128).count();
    der(2, &b[sobran..])
}

/// `[(marca, dato)]` de una lista de elementos seguidos.
fn leer(mut d: &[u8]) -> Option<Vec<(u8, &[u8])>> {
    let mut res = vec![];
    while !d.is_empty() {
        if d.len() < 2 || d[0] & 31 == 31 {
            return None;
        }
        let (mut n, mut i) = (usize::from(d[1]), 2);
        if n & 0x80 != 0 {
            let k = n & 0x7f;
            if !(1..=3).contains(&k) {
                return None;
            }
            n = d
                .get(2..2 + k)?
                .iter()
                .fold(0, |n, b| n << 8 | usize::from(*b));
            i = 2 + k;
        }
        res.push((d[0], d.get(i..i + n)?));
        d = &d[i + n..];
    }
    Some(res)
}
fn uno(d: &[u8]) -> Option<(u8, &[u8])> {
    match leer(d)?.as_slice() {
        [x] => Some(*x),
        _ => None,
    }
}

/// La petición de conexión (X.224) de la página y su billete. El destino que pida da igual: siempre es su escritorio.
pub(super) fn peticion(d: &[u8]) -> Option<(&[u8], String)> {
    let (0x30, dentro) = uno(d)? else {
        return None;
    };
    let campos = leer(dentro)?;
    let campo = |marca| uno(campos.iter().rfind(|x| x.0 == marca)?.1);
    let ((2, version), (4, x224), (12, billete)) = (campo(0xA0)?, campo(0xA6)?, campo(0xA3)?)
    else {
        return None;
    };
    let ceros = version.iter().take_while(|x| **x == 0).count();
    let vale = version[ceros..] == VERSION.to_be_bytes()[2..]
        && (11..=1024).contains(&x224.len())
        && x224[0] == 3
        && usize::from(u16::from_be_bytes([x224[2], x224[3]])) == x224.len();
    vale.then(|| (x224, String::from_utf8_lossy(billete).into_owned()))
}

/// Qué seguridad admite la página: es lo único de su petición que le llega a la máquina.
pub(super) fn negocia(x224: &[u8]) -> &[u8] {
    match x224.len() {
        n if n >= 19 && x224[n - 8] == 1 && x224[n - 6..n - 4] == [8, 0] => &x224[n - 8..],
        _ => &[],
    }
}

pub(super) fn respuesta(x224: &[u8], certificado: &[u8]) -> Vec<u8> {
    der(
        0x30,
        &[
            der(0xA0, &entero(VERSION)),
            der(0xA6, &der(4, x224)),
            der(0xA7, &der(0x30, &der(4, certificado))),
            der(0xA9, &der(12, b"escritorio")),
        ]
        .concat(),
    )
}
pub(super) fn fallo(codigo: u32) -> Vec<u8> {
    let motivo = der(0xA1, &der(0x30, &der(0xA0, &entero(codigo))));
    der(0x30, &[der(0xA0, &entero(VERSION)), motivo].concat())
}

/// Seguridad que ha elegido la máquina: 0 sin TLS, 1 TLS, 2 NLA… o nada si ha rechazado.
pub(super) fn elegida(x224: &[u8]) -> Option<u32> {
    if x224.len() < 19 {
        return Some(0);
    }
    (x224[11] == 2).then(|| u32::from_le_bytes([x224[15], x224[16], x224[17], x224[18]]))
}

#[test]
fn mensajes() {
    let x224 = [3, 0, 0, 19, 14, 0xE0, 0, 0, 0, 0, 0, 1, 0, 8, 0, 3, 0, 0, 0];
    let pide = |version, x: &[u8]| {
        let campos = [
            der(0xA0, &entero(version)),
            der(0xA2, &der(12, b"10.77.0.1:22")),
            der(0xA3, &der(12, b"-")),
            der(0xA6, &der(4, x)),
        ];
        der(0x30, &campos.concat())
    };
    let buena = pide(VERSION, &x224);
    assert_eq!(peticion(&buena), Some((&x224[..], "-".to_owned())));
    assert_eq!(negocia(&x224), &x224[11..]);
    assert!(negocia(&x224[..11]).is_empty());
    let otro_largo = [&[3, 0, 0, 32][..], &x224[4..]].concat();
    let de_mas = [&buena[..], &[0]].concat();
    for mala in [
        &b""[..],
        b"\x30",
        b"\x30\x84\xff\xff\xff\xff",
        b"\x30\x80\0\0",
        &pide(1, &x224),
        &pide(VERSION, &otro_largo),
        &pide(VERSION, b"GET / HTTP/1.1"),
        &buena[..buena.len() - 1],
        &de_mas,
        &[0x5a; 200],
    ] {
        assert_eq!(peticion(mala), None, "{mala:?}");
    }
    let largo = der(4, &[b'x'; 70000]);
    assert_eq!(leer(&largo), Some(vec![(4, &[b'x'; 70000][..])]));
    let r = respuesta(&x224, b"cert");
    let marcas = leer(uno(&r).unwrap().1).unwrap();
    assert_eq!(
        marcas.iter().map(|x| x.0).collect::<Vec<_>>(),
        [0xA0, 0xA6, 0xA7, 0xA9]
    );
    let cc = |tipo, n| {
        [
            3, 0, 0, 19, 14, 0xD0, 0, 0, 0, 0, 0, tipo, 0, 8, 0, n, 0, 0, 0,
        ]
    };
    assert_eq!(
        [cc(2, 1), cc(2, 2), cc(2, 0), cc(3, 5)].map(|x| elegida(&x)),
        [Some(1), Some(2), Some(0), None]
    );
    assert_eq!(elegida(&x224[..11]), Some(0));
    // Lo mismo que escribe Python.
    let sale = fallo(NO_RESPONDE);
    let igual = b"\x30\x10\xa0\x04\x02\x02\x0d\x3e\xa1\x08\x30\x06\xa0\x04\x02\x02\x40\x02";
    assert_eq!(sale, igual);
    assert_eq!(entero(200), [2, 2, 0, 200]);
    assert_eq!(entero(0), [2, 1, 0]);
}
