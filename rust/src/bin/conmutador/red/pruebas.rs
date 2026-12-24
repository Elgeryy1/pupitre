use super::*;
use serde_json::json;

const A: Mac = [82, 84, 1, 0, 0, 97];
const B: Mac = [82, 84, 1, 0, 0, 98];
const D: Mac = [82, 84, 1, 0, 0, 100];
const FALSA: Mac = [2, 0, 0, 0, 0, 153];
const TODAS: Mac = [255; 6];

fn orden(falsear: bool, mbps: u32) -> Orden {
    let tarjetas: Vec<_> = (97..=100)
        .map(|p| {
            json!({"puerto":p, "red":if p==99 {2} else {1},
        "mac": format!("5254010000{p:02x}"),"ip": format!("10.100.1.{}",100+p),"mbps":mbps})
        })
        .collect();
    serde_json::from_value(json!({"redes":[{"id":1,"falsear":falsear,"servidor":"10.100.1.254","prefijo":24,
        "dadas":["10.100.1.197","10.100.1.198","10.100.1.120","10.100.1.254"]},{"id":2,"falsear":falsear}],"tarjetas":tarjetas})).unwrap()
}

fn envia(c: &mut Conmutador, ahora: Instant, p: u16, de: Mac, a: Mac, carga: &[u8]) -> Vec<u16> {
    let trama = [&a[..], &de, carga].concat();
    let mut reciben = Vec::new();
    c.tratar(&trama, p, ahora, |t, x| {
        assert_eq!(t, trama);
        reciben.push(x);
    });
    reciben
}

#[test]
fn aislamiento_y_cambios() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    c.poner(&mut orden(false, 100), h)?;
    assert_eq!(envia(&mut c, h, 97, A, TODAS, b"hola"), [98, 100]);
    assert_eq!(envia(&mut c, h, 97, A, B, b"hola"), [98]);
    for (p, de, a) in [
        (0, A, B),
        (97, A, A),
        (97, A, FALSA),
        (97, FALSA, B),
        (99, [82, 84, 1, 0, 0, 99], TODAS),
    ] {
        assert!(envia(&mut c, h, p, de, a, b"hola").is_empty());
    }
    let cuenta = c.cuenta();
    c.poner(&mut orden(true, 100), h)?;
    assert_eq!(cuenta, c.cuenta());
    assert!(envia(&mut c, h, 97, TODAS, B, b"hola").is_empty());
    assert_eq!(envia(&mut c, h, 97, FALSA, TODAS, b"hola"), [98, 100]);
    c.poner(&mut orden(true, 100), h)?;
    assert_eq!(envia(&mut c, h, 98, B, FALSA, b"hola"), [97]);
    c.poner(&mut orden(false, 100), h)?;
    assert!(c.aprendidas.is_empty());
    assert!(envia(&mut c, h, 98, B, FALSA, b"hola").is_empty());
    Ok(())
}

#[test]
fn caducidad_y_duena() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    c.poner(&mut orden(true, 100), h)?;
    for i in 0..21000u32 {
        let [a, b, d, e] = i.to_be_bytes();
        c.aprender(97, 1, [2, 0, a, b, d, e], h);
    }
    assert_eq!(c.aprendidas.len(), 256);
    assert_eq!(c.tarjetas[&97].aprendidas.len(), 256);
    envia(&mut c, h, 100, FALSA, TODAS, b"hola");
    assert_eq!(envia(&mut c, h, 97, A, FALSA, b"hola"), [100]);
    let h = h + CADUCA;
    assert_eq!(envia(&mut c, h, 97, A, FALSA, b"hola"), [98, 100]);
    envia(&mut c, h, 97, B, TODAS, b"hola");
    assert_eq!(envia(&mut c, h, 100, D, B, b"hola"), [97]);
    envia(&mut c, h, 98, B, TODAS, b"hola");
    assert_eq!(envia(&mut c, h, 100, D, B, b"hola"), [98]);
    Ok(())
}

#[test]
fn topes() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    c.poner(&mut orden(false, 1), h)?;
    for _ in 0..60 {
        envia(&mut c, h, 97, A, B, &[0; 1402]);
    }
    assert_eq!(c.cuenta()[&97], [22, 22 * 1414, 38]);
    for _ in 0..600 {
        envia(&mut c, h, 100, D, TODAS, b"hola");
    }
    assert_eq!(c.cuenta()[&100], [400, 400 * 16, 200]);
    c.poner(&mut orden(false, 1000), h)?;
    for i in 0..40000 {
        envia(&mut c, h + Duration::from_micros(i * 10), 98, B, A, &[8, 0]);
    }
    assert!((25000..30000).contains(&c.cuenta()[&98][0]));
    assert!(c.cuenta()[&98][2] > 1000);
    Ok(())
}

#[test]
fn direcciones_y_envolturas() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    c.poner(&mut orden(false, 100), h)?;
    let mut ip = [0; 28];
    ip[0] = 0x45;
    ip[9] = 17;
    ip[12..16].copy_from_slice(&[10, 100, 1, 198]);
    let mut arp = [0; 28];
    arp[14..18].copy_from_slice(&[10, 100, 1, 120]);
    for (tipo, datos) in [([8, 6], arp), ([8, 0], ip)] {
        for prefijo in [
            &[][..],
            &[129, 0, 224, 0],
            &[136, 168, 0, 0, 129, 0, 0, 0],
            &[0, 36, 170, 170, 3, 0, 0, 0],
        ] {
            let carga = [prefijo, &tipo, &datos].concat();
            assert!(envia(&mut c, h, 97, A, B, &carga).is_empty());
        }
    }
    ip[15] = 197;
    for (protocolo, fragmento, puerto, pasa) in [
        (17, 0, 68, false),
        (17, 8192, 68, false),
        (6, 0, 68, true),
        (17, 5, 68, true),
        (17, 0, 67, true),
    ] {
        ip[9] = protocolo;
        ip[6..8].copy_from_slice(&(fragmento as u16).to_be_bytes());
        ip[23] = puerto;
        assert_eq!(
            !envia(&mut c, h, 97, A, B, &[&[8, 0][..], &ip].concat()).is_empty(),
            pasa
        );
    }
    for n in 0..350 {
        let mut t = [B.as_slice(), &A, &[8, 0], &[0x4f; 350]].concat();
        t[23] = 17;
        c.tratar(&t[..n], 97, h, |_, _| {});
    }
    assert!(envia(&mut c, h, 97, A, B, &[0; MAXIMO - 11]).is_empty());
    assert_eq!(envia(&mut c, h, 97, A, B, &[0; MAXIMO - 12]), [98]);
    Ok(())
}

#[test]
fn ofertas_y_renovaciones() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    c.poner(&mut orden(false, 100), h)?;
    for (tipo, pide, esperada) in [(1, 0, 2), (3, 197, 5), (3, 5, 6)] {
        let mut t = [TODAS.as_slice(), &A, &[8, 0], &[0; 268]].concat();
        t[14] = 0x45;
        t[23] = 17;
        t[37] = 67;
        t[42..45].copy_from_slice(&[1, 1, 6]);
        t[46..50].copy_from_slice(b"ABCD");
        t[278..].copy_from_slice(&[99, 130, 83, 99]);
        t.extend([53, 1, tipo, 50, 4, 10, 100, 1, pide, 255]);
        let mut respuestas = Vec::new();
        c.tratar(&t, 97, h, |r, p| {
            assert_eq!(p, 97);
            respuestas.push(r.to_vec());
        });
        assert_eq!(respuestas.len(), 1);
        let b = &respuestas[0][42..];
        assert_eq!(&b[4..8], b"ABCD");
        assert_eq!(b[242], esperada);
        assert_eq!(b[19], if esperada == 6 { 0 } else { 197 });
        t.pop();
        t.extend([54, 4, 10, 100, 1, 1, 255]);
        assert_eq!(envia(&mut c, h, 97, A, TODAS, &t[12..]), [98, 100]);
    }
    Ok(())
}

#[test]
fn no_aprende_mac_de_trama_suplantada() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    c.poner(&mut orden(true, 100), h)?;
    let mut ip = [0; 20];
    ip[0] = 0x45;
    ip[12..16].copy_from_slice(&[10, 100, 1, 198]);
    let carga = [&[8, 0][..], &ip].concat();
    assert!(envia(&mut c, h, 97, FALSA, TODAS, &carga).is_empty());
    assert!(!c.aprendidas.contains_key(&(1, FALSA)));
    assert_eq!(envia(&mut c, h, 98, B, FALSA, b"hola"), [97, 100]);
    Ok(())
}

/// Un cliente DHCP que lee tramas crudas calcula el puerto con el largo anunciado, aunque sea imposible.
#[test]
fn no_reparte_con_cabecera_ip_imposible() {
    let mia = Ipv4Addr::new(10, 100, 0, 68);
    let mut trama = [B.as_slice(), &A, &[8, 0], &[0; 20]].concat();
    trama[14] = 0x43;
    trama[23] = 17;
    trama[26..30].copy_from_slice(&mia.octets());
    assert!(suplanta(&trama, Some(mia), &HashSet::from([mia])));
}

fn ipv4(protocolo: u8, origen: u16, destino: u16, secreto: &[u8]) -> Vec<u8> {
    let mut ip = vec![8, 0, 0x45, 0, 0, 0, 0, 0, 0, 0, 64, protocolo, 0, 0];
    ip.extend([10, 100, 1, 197, 10, 100, 1, 198]);
    ip.extend(origen.to_be_bytes());
    ip.extend(destino.to_be_bytes());
    ip.extend(secreto);
    ip
}

#[test]
fn cable_cortado() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    let con = |cortada: bool| {
        let mut o = orden(false, 100);
        for t in o.tarjetas.iter_mut().flatten() {
            t.cortada = cortada && t.puerto == 98;
        }
        o
    };
    c.poner(&mut con(false), h)?;
    assert_eq!(envia(&mut c, h, 98, B, A, b"hola"), [97]);
    c.poner(&mut con(true), h)?;
    // Ni manda, ni le llega nada directo o a todos. Los demás siguen.
    assert!(envia(&mut c, h, 98, B, A, b"hola").is_empty());
    assert!(envia(&mut c, h, 97, A, B, b"hola").is_empty());
    assert_eq!(envia(&mut c, h, 97, A, TODAS, b"hola"), [100]);
    // Tampoco le contesta el que da las direcciones.
    assert!(envia(&mut c, h, 98, B, TODAS, &arp_de(197, 254)).is_empty());
    c.poner(&mut con(false), h)?;
    assert_eq!(envia(&mut c, h, 97, A, B, b"hola"), [98]);
    assert_eq!(envia(&mut c, h, 97, A, TODAS, b"hola"), [98, 100]);
    Ok(())
}

fn arp_de(de: u8, pide: u8) -> Vec<u8> {
    let mut t = vec![8, 6, 0, 1, 8, 0, 6, 4, 0, 1];
    t.extend(B);
    t.extend([10, 100, 1, de]);
    t.extend([0; 6]);
    t.extend([10, 100, 1, pide]);
    t
}

#[test]
fn trafico_solo_mientras_se_mira() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    let seg = Duration::from_secs;
    c.poner(&mut orden(false, 100), h)?;
    envia(&mut c, h, 97, A, B, &ipv4(6, 40000, 80, b"clave secreta"));
    assert!(c.mirado.is_empty(), "nadie mira: no se cuenta nada");
    assert_eq!(
        c.trafico(&[1, 99], h).len(),
        1,
        "de una red que no hay no se cuenta"
    );
    for trama in [
        ipv4(6, 40000, 80, b"clave secreta"),
        ipv4(6, 80, 40000, b"otra"),
        ipv4(17, 40000, 53, b"instituto.ejemplo"),
        ipv4(17, 68, 67, b""),
        ipv4(1, 0, 0, b""),
        ipv4(17, 5000, 6000, b""),
    ] {
        envia(&mut c, h, 97, A, B, &trama);
    }
    envia(&mut c, h, 97, A, TODAS, b"\x08\x06resto");
    // El que se descarta no cuenta.
    envia(&mut c, h, 97, FALSA, B, &ipv4(6, 1, 2, b""));
    let r = &c.trafico(&[1], h)[&1];
    assert_eq!(r.ventana, 1);
    let hay: Vec<_> = r
        .flujos
        .iter()
        .map(|f| (f.de, f.a, f.tipo, f.puerto, f.tramas))
        .collect();
    for x in [
        (97, 98, "tcp", 80, 2),
        (97, 98, "dns", 0, 1),
        (97, 98, "dhcp", 0, 1),
        (97, 98, "icmp", 0, 1),
        (97, 98, "udp", 5000, 1),
        (97, TODOS, "arp", 0, 1),
    ] {
        assert!(hay.contains(&x), "{x:?} en {hay:?}");
    }
    assert_eq!(hay.len(), 6);
    let texto = serde_json::to_string(r).map_err(|_| "JSON")?;
    assert!(
        !texto.contains("secret") && !texto.contains("instituto"),
        "{texto}"
    );
    // Cinco segundos después ya no entra, y sin preguntar se deja de contar.
    assert!(c.trafico(&[1], h + seg(4))[&1].flujos.len() == 6);
    assert!(c.trafico(&[1], h + seg(6))[&1].flujos.is_empty());
    envia(&mut c, h + seg(20), 97, A, B, b"hola");
    assert!(c.mirado.is_empty());
    Ok(())
}

#[test]
fn memoria_con_tope() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    c.poner(&mut orden(false, 1000), h)?;
    c.trafico(&[1], h);
    for puerto in 1..500 {
        envia(&mut c, h, 97, A, B, &ipv4(6, puerto, 40000, b""));
    }
    let r = &c.trafico(&[1], h)[&1];
    assert_eq!(r.flujos.len(), crate::trafico::FLUJOS + 1);
    assert_eq!(r.flujos.iter().map(|f| f.tramas).sum::<u64>(), 499);
    Ok(())
}

/// Lo que cuesta cada trama sin mirar y mirando. Con `--release --nocapture` da las cifras.
#[test]
fn coste_del_recuento() -> Result<(), &'static str> {
    const CUANTAS: u32 = 100_000;
    let trama = [&B[..], &A, &ipv4(6, 40000, 80, &[0; 1000])].concat();
    let medir = |mirando: bool| -> Result<f64, &'static str> {
        let mut c = Conmutador::default();
        let h = Instant::now();
        c.poner(&mut orden(false, 100_000_000), h)?;
        if mirando {
            c.trafico(&[1], h);
        }
        let mut llegan = 0;
        let antes = Instant::now();
        for i in 0..CUANTAS {
            // El reloj avanza para que no la frene el límite de la tarjeta, sin llegar a que caduque el recuento.
            let t = h + Duration::from_micros(u64::from(i) * 30);
            c.tratar(&trama, 97, t, |_, _| llegan += 1);
        }
        let ns = antes.elapsed().as_nanos() as f64 / f64::from(CUANTAS);
        assert_eq!(llegan, CUANTAS);
        assert_eq!(c.mirado.is_empty(), !mirando);
        Ok(ns)
    };
    let mejor = |m: bool| -> Result<f64, &'static str> {
        (0..5).try_fold(f64::MAX, |a, _| Ok(a.min(medir(m)?)))
    };
    let (sin, con) = (mejor(false)?, mejor(true)?);
    println!("Por trama: {sin:.0} ns sin mirar, {con:.0} ns mirando.");
    assert!(con < sin + 5000., "{sin} {con}");
    Ok(())
}

#[test]
fn red_lenta() -> Result<(), &'static str> {
    let mut c = Conmutador::default();
    let h = Instant::now();
    let mut o = orden(false, 100);
    assert!({
        c.poner(&mut o, h)?;
        c.lentas.is_empty()
    });
    for t in o.tarjetas.iter_mut().flatten() {
        if t.puerto == 98 {
            (t.retardo, t.perdida) = (200, 10);
        }
    }
    c.poner(&mut o, h)?;
    let ms = |x| Some(Duration::from_millis(x));
    assert_eq!(demora(&c.lentas, 97, 100, || 0), ms(0));
    assert_eq!(demora(&c.lentas, 97, 98, || 10), ms(200));
    assert_eq!(demora(&c.lentas, 98, 97, || 99), ms(200));
    assert_eq!(demora(&c.lentas, 98, 98, || 99), ms(200));
    assert_eq!(demora(&c.lentas, 97, 98, || 9), None);
    Ok(())
}
