use super::*;

pub(crate) const A: [u8; 6] = [82, 84, 1, 0, 0, 97];
pub(crate) const B: [u8; 6] = [82, 84, 1, 0, 0, 98];

pub(crate) fn trama(a: [u8; 6], de: [u8; 6], tipo: [u8; 2], carga: &[u8]) -> Vec<u8> {
    [&a[..], &de, &tipo, carga].concat()
}
pub(crate) fn pregunta_arp(de: [u8; 6], si: [u8; 4], ti: [u8; 4]) -> Vec<u8> {
    let arp = [&[0, 1, 8, 0, 6, 4, 0, 1][..], &de, &si, &[0; 6], &ti].concat();
    trama([255; 6], de, [8, 6], &arp)
}
pub(crate) fn ip(protocolo: u8, dentro: &[u8]) -> Vec<u8> {
    let mut x = vec![0x45, 0];
    x.extend(((20 + dentro.len()) as u16).to_be_bytes());
    x.extend([0, 0, 0, 0, 64, protocolo, 0, 0, 10, 0, 0, 97, 10, 0, 0, 98]);
    x.extend(dentro);
    trama(B, A, [8, 0], &x)
}
pub(crate) fn ping(vez: u8) -> Vec<u8> {
    ip(1, &[8, 0, 0, 0, 0, 7, 0, vez, b'x'])
}
pub(crate) fn tcp(marcas: u8, datos: &[u8]) -> Vec<u8> {
    let mut x = vec![
        0x9c, 0x40, 0, 80, 0, 0, 0, 5, 0, 0, 0, 9, 0x50, marcas, 1, 0, 0, 0, 0, 0,
    ];
    x.extend(datos);
    ip(6, &x)
}
fn udp(de: u16, para: u16, dentro: &[u8]) -> Vec<u8> {
    let mut x = de.to_be_bytes().to_vec();
    x.extend(para.to_be_bytes());
    x.extend(((8 + dentro.len()) as u16).to_be_bytes());
    x.extend([0, 0]);
    x.extend(dentro);
    ip(17, &x)
}
fn todo(x: &Explica) -> String {
    let mut s = x.titulo.clone();
    for c in &x.capas {
        s += &format!("\n{}: {}", c.nombre, c.datos.join(" | "));
    }
    s
}

#[test]
fn arp_dice_quien_pregunta_y_que_contestan() {
    let p = explicar(&pregunta_arp(A, [10, 0, 0, 97], [10, 0, 0, 98]));
    assert_eq!(
        (p.tipo, p.titulo.as_str()),
        ("arp", "¿Quién tiene 10.0.0.98?")
    );
    let t = todo(&p);
    assert!(
        t.contains("Pregunta 10.0.0.97") && t.contains("a todas"),
        "{t}"
    );
    assert!(
        t.contains("52:54:01:00:00:61") && t.contains("difusión"),
        "{t}"
    );
    let mut r = pregunta_arp(A, [10, 0, 0, 97], [10, 0, 0, 98]);
    r[21] = 2;
    assert_eq!(explicar(&r).titulo, "10.0.0.97 la tengo yo");
    let sonda = explicar(&pregunta_arp(A, [0; 4], [10, 0, 0, 97]));
    assert_eq!(sonda.titulo, "¿Alguien usa ya 10.0.0.97?");
    let aviso = explicar(&pregunta_arp(A, [10, 0, 0, 97], [10, 0, 0, 97]));
    assert_eq!(aviso.titulo, "Aviso: 10.0.0.97 soy yo");
}

#[test]
fn ping_tcp_dhcp_y_dns() {
    let p = explicar(&ping(3));
    assert_eq!(p.titulo, "Ping: ¿10.0.0.98, estás ahí?");
    assert!(todo(&p).contains("número 3 (tanda 7)"));

    let syn = explicar(&tcp(2, &[]));
    assert_eq!(
        (syn.tipo, syn.titulo.as_str(), syn.sin_datos),
        ("tcp", "Saludo TCP, paso 1: ¿hablamos?", true)
    );
    assert!(todo(&syn).contains("puerto 80 (web sin cifrar)"));
    assert_eq!(
        explicar(&tcp(18, &[])).titulo,
        "Saludo TCP, paso 2: de acuerdo"
    );
    assert!(explicar(&tcp(16, &[])).sin_datos);
    let datos = explicar(&tcp(24, b"contrasena-secreta"));
    assert!(
        !datos.sin_datos && !todo(&datos).contains("secreta"),
        "{}",
        todo(&datos)
    );

    let mut b = vec![0; 240];
    b[..3].copy_from_slice(&[1, 1, 6]);
    b[28..34].copy_from_slice(&A);
    b[236..240].copy_from_slice(&[99, 130, 83, 99]);
    b.extend([53, 1, 1, 255]);
    let d = explicar(&udp(68, 67, &b));
    assert_eq!(
        (d.tipo, d.titulo.as_str()),
        ("dhcp", "DHCP 1: ¿hay quien me dé una dirección?")
    );
    b[16..20].copy_from_slice(&[10, 0, 0, 9]);
    b.truncate(240);
    b.extend([
        53, 1, 5, 1, 4, 255, 255, 255, 0, 51, 4, 0, 0, 0x0e, 0x10, 54, 4, 10, 0, 0, 254, 255,
    ]);
    let t = todo(&explicar(&udp(67, 68, &b)));
    assert!(
        t.contains("DHCP 4")
            && t.contains("10.0.0.9")
            && t.contains("255.255.255.0")
            && t.contains("60 minutos"),
        "{t}"
    );

    let pregunta = [
        &[0, 5, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0][..],
        b"\x07secreto\x07example\0",
        &[0, 1, 0, 1],
    ]
    .concat();
    let q = explicar(&udp(40000, 53, &pregunta));
    assert!(
        todo(&q).contains("IPv4 (A)")
            && !todo(&q).contains("secreto\x07")
            && !todo(&q).contains("example"),
        "{}",
        todo(&q)
    );
    let mut r = pregunta;
    r[2] = 0x81;
    r[7] = 2;
    assert!(todo(&explicar(&udp(53, 40000, &r))).contains("2 resultado(s)"));
}

#[test]
fn lo_que_no_se_reconoce_se_dice() {
    assert!(
        todo(&explicar(&trama(B, A, [0x88, 0xcc], &[1, 2]))).contains("0x88cc: no se reconoce")
    );
    assert_eq!(
        explicar(&trama(B, A, [0x86, 0xdd], &[0; 40])).titulo,
        "Paquete IPv6"
    );
    assert!(todo(&explicar(&ip(99, &[1; 8]))).contains("Protocolo número 99"));
    assert!(todo(&explicar(&ip(1, &[42, 0, 0, 0, 0, 0, 0, 0]))).contains("ICMP de tipo 42"));
}

#[test]
fn tramas_cortadas_y_hostiles_no_rompen_nada() {
    let mut todas = vec![
        pregunta_arp(A, [10, 0, 0, 97], [10, 0, 0, 98]),
        ping(1),
        tcp(2, b"abc"),
        udp(68, 67, &[0; 250]),
        udp(1, 53, &[0; 20]),
    ];
    for t in todas.clone() {
        for n in 0..t.len() {
            explicar(&t[..n]);
        }
        // Cada octeto puesto a lo más alto: largos y contadores mentirosos.
        for i in 0..t.len() {
            let mut mala = t.clone();
            mala[i] = 255;
            explicar(&mala);
        }
    }
    let mut b = vec![0; 236];
    b.extend([99, 130, 83, 99, 53, 200, 1]);
    todas = vec![
        udp(68, 67, &b),
        udp(1, 53, &[0, 0, 0, 0, 0, 9, 0, 0, 0, 0, 0, 0, 63]),
    ];
    for t in todas {
        explicar(&t);
    }
    assert!(todo(&explicar(&ping(1)[..30])).contains("cortad"));
}
