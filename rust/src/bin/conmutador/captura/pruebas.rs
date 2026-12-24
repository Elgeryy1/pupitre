use super::super::red::{Conmutador, Orden};
use super::*;
use serde_json::{Value, json};
use std::path::Path;
use std::time::{Duration, Instant};

const A: [u8; 6] = [82, 84, 1, 0, 0, 97];
const B: [u8; 6] = [82, 84, 1, 0, 0, 98];
const C: [u8; 6] = [82, 84, 1, 0, 0, 99];
const TODAS: [u8; 6] = [255; 6];

/// Las tarjetas 97 y 98 en la red 1; las 99 y 100, en la 2.
fn orden(capturas: Value) -> Orden {
    let tarjetas: Vec<_> = (97..=100)
        .map(|p| {
            json!({"puerto":p,"red":if p>98 {2} else {1},"mac":format!("5254010000{p:02x}"),
                "ip":format!("10.100.1.{}",100+p),"mbps":10000})
        })
        .collect();
    serde_json::from_value(json!({"redes":[{"id":1,"falsear":false,"servidor":"10.100.1.254","prefijo":24},{"id":2,"falsear":false}],
        "tarjetas":tarjetas,"capturas":capturas}))
    .unwrap()
}

fn pedida(id: &str, red: u64, archivo: &Path, octetos: u64) -> Value {
    json!({"id":id,"red":red,"archivo":archivo,"hasta":4e9,"octetos":octetos,"nombres":{"97":"Cliente","98":"Servidor","99":"Otra"}})
}

fn envia(c: &mut Conmutador, puerto: u16, trama: &[u8]) -> usize {
    let mut reciben = 0;
    c.tratar(trama, puerto, Instant::now(), |_, _| reciben += 1);
    reciben
}

fn trama(a: [u8; 6], de: [u8; 6], carga: &[u8]) -> Vec<u8> {
    [&a[..], &de, carga].concat()
}

fn entero(b: &[u8]) -> usize {
    u32::from_le_bytes(b[..4].try_into().unwrap()) as usize
}

/// Datos, largo original y comentario de cada trama del archivo, comprobando los largos de cada bloque.
fn tramas(archivo: &[u8]) -> Vec<(Vec<u8>, usize, String)> {
    assert_eq!(archivo[..cabecera().len()], cabecera()[..]);
    let mut resto = &archivo[cabecera().len()..];
    let mut res = Vec::new();
    while !resto.is_empty() {
        let n = entero(&resto[4..]);
        assert_eq!((entero(resto), n % 4, entero(&resto[n - 4..])), (6, 0, n));
        let (dentro, original) = (entero(&resto[20..]), entero(&resto[24..]));
        let comentario = 28 + dentro.next_multiple_of(4);
        let texto = if comentario < n - 4 {
            let largo = u16::from_le_bytes([resto[comentario + 2], resto[comentario + 3]]) as usize;
            String::from_utf8(resto[comentario + 4..comentario + 4 + largo].to_vec()).unwrap()
        } else {
            String::new()
        };
        res.push((resto[28..28 + dentro].to_vec(), original, texto));
        resto = &resto[n..];
    }
    res
}

/// Espera al hilo que escribe.
fn leer(archivo: &Path, cuantas: usize) -> Vec<u8> {
    let fin = Instant::now() + Duration::from_secs(5);
    loop {
        let b = std::fs::read(archivo).unwrap_or_default();
        if b.len() >= cabecera().len() && tramas(&b).len() >= cuantas {
            return b;
        }
        assert!(Instant::now() < fin, "no se ha escrito");
        std::thread::sleep(Duration::from_millis(10));
    }
}

#[test]
fn formato_byte_a_byte() {
    #[rustfmt::skip]
    let cabeza = [
        0x0a, 0x0d, 0x0d, 0x0a, 28, 0, 0, 0, 0x4d, 0x3c, 0x2b, 0x1a, 1, 0, 0, 0,
        255, 255, 255, 255, 255, 255, 255, 255, 28, 0, 0, 0,
        1, 0, 0, 0, 20, 0, 0, 0, 1, 0, 0, 0, 0, 8, 0, 0, 20, 0, 0, 0,
    ];
    assert_eq!(cabecera(), cabeza);
    #[rustfmt::skip]
    let esperado = [
        6, 0, 0, 0, 52, 0, 0, 0, 0, 0, 0, 0, 2, 0, 0, 0, 1, 0, 0, 0,
        5, 0, 0, 0, 5, 0, 0, 0, b'h', b'o', b'l', b'a', b'!', 0, 0, 0,
        1, 0, 2, 0, b'P', b'C', 0, 0, 0, 0, 0, 0, 52, 0, 0, 0,
    ];
    assert_eq!(bloque(b"hola!", Some("PC"), (2 << 32) + 1), esperado);
    let grande = bloque(&[7; 3000], None, 0);
    assert_eq!(
        (grande.len(), entero(&grande[20..]), entero(&grande[24..])),
        (32 + CORTE, CORTE, 3000)
    );
    // El comentario no parte una letra.
    let largo = bloque(b"x", Some(&"ñ".repeat(100)), 0);
    assert_eq!(largo.len() % 4, 0);
}

#[test]
fn dos_capturas_y_solo_lo_entregado() {
    let t = tempfile::tempdir().unwrap();
    let (uno, dos) = (t.path().join("uno"), t.path().join("dos"));
    let mut c = Conmutador::default();
    let lista = json!([pedida("u", 1, &uno, 1 << 20), pedida("d", 2, &dos, 1 << 20)]);
    c.poner(&mut orden(lista.clone()), Instant::now()).unwrap();
    let enviadas = [
        trama(TODAS, A, b"\x08\x00difusion"),
        trama(A, B, b"\x08\x00respuesta"),
    ];
    assert_eq!(envia(&mut c, 97, &enviadas[0]), 1);
    assert_eq!(envia(&mut c, 98, &enviadas[1]), 1);
    // Nada de esto llega a nadie: origen falso, corta, gigante, destino que no está y puerto ajeno.
    for (puerto, t) in [
        (97, trama(B, C, b"\x08\x00")),
        (97, vec![0; 13]),
        (97, trama(B, A, &[0; 9100])),
        (97, trama(C, A, b"\x08\x00")),
        (5, trama(B, A, b"\x08\x00")),
    ] {
        assert_eq!(envia(&mut c, puerto, &t), 0);
    }
    let otra = trama(TODAS, C, b"\x08\x00otra red");
    envia(&mut c, 99, &otra);
    // La misma captura sigue en el mismo archivo.
    c.poner(&mut orden(lista), Instant::now()).unwrap();
    assert_eq!(c.grabado()["u"].0, 2);
    let pregunta = [
        &trama(TODAS, A, &[8, 6, 0, 1, 8, 0, 6, 4, 0, 1])[..],
        &A,
        &[10, 100, 1, 197],
        &[0; 6],
        &[10, 100, 1, 254],
    ]
    .concat();
    assert_eq!(envia(&mut c, 97, &pregunta), 1);
    c.poner(&mut orden(json!([])), Instant::now()).unwrap();
    assert!(c.grabado().is_empty());
    let l = tramas(&leer(&uno, 4));
    assert_eq!(l.len(), 4);
    assert_eq!(
        l[0],
        (enviadas[0].clone(), enviadas[0].len(), "Cliente".into())
    );
    assert_eq!(
        l[1],
        (enviadas[1].clone(), enviadas[1].len(), "Servidor".into())
    );
    // La pregunta y lo que contesta el conmutador.
    assert_eq!(l[2].0, pregunta);
    assert_eq!((l[3].2.as_str(), &l[3].0[..6]), ("Pupitre", &A[..]));
    let l = tramas(&leer(&dos, 1));
    assert_eq!(l, [(otra.clone(), otra.len(), "Otra".into())]);
    use std::os::unix::fs::PermissionsExt;
    assert_eq!(
        std::fs::metadata(&uno).unwrap().permissions().mode() & 0o777,
        0o600
    );
}

#[test]
fn con_la_cola_llena_la_red_no_pierde_nada() {
    let mut c = Conmutador::default();
    c.poner(&mut orden(json!([])), Instant::now()).unwrap();
    // Nadie lee la cola: es un disco que no responde.
    let (cola, _atascado) = sync_channel(3);
    c.capturas
        .insert(1, Grabacion::de_prueba(cola, 1 << 30, 4e9));
    let t = trama(B, A, &[8, 0, 1, 2]);
    for _ in 0..5000 {
        assert_eq!(envia(&mut c, 97, &t), 1);
    }
    let (tramas, perdidas, _, fin) = c.grabado()["prueba"];
    assert_eq!((tramas, perdidas, fin), (3, 4997, ""));
}

#[test]
fn topes_de_tamano_y_tiempo() {
    let mut c = Conmutador::default();
    c.poner(&mut orden(json!([])), Instant::now()).unwrap();
    let t = trama(B, A, &[8, 0, 1, 2]);
    let uno = bloque(&t, None, 0).len() as u64;
    let (cola, recibe) = sync_channel(64);
    c.capturas
        .insert(1, Grabacion::de_prueba(cola, 3 * uno + 5, 4e9));
    for _ in 0..10 {
        assert_eq!(envia(&mut c, 97, &t), 1);
    }
    let (n, _, octetos, fin) = c.grabado()["prueba"];
    assert_eq!((n, octetos, fin), (3, 3 * uno, "tamaño"));
    assert_eq!(recibe.try_iter().count(), 3);
    let (cola, recibe) = sync_channel(64);
    c.capturas
        .insert(1, Grabacion::de_prueba(cola, 1 << 20, 1.));
    assert_eq!(envia(&mut c, 97, &t), 1);
    assert_eq!(c.grabado()["prueba"].3, "tiempo");
    assert_eq!(recibe.try_iter().count(), 0);
}

#[test]
fn sin_donde_escribir_la_red_sigue() {
    let t = tempfile::tempdir().unwrap();
    let mut c = Conmutador::default();
    let lista = json!([pedida("x", 1, &t.path().join("no/existe"), 1 << 20)]);
    c.poner(&mut orden(lista), Instant::now()).unwrap();
    let f = trama(B, A, &[8, 0]);
    let fin = Instant::now() + Duration::from_secs(5);
    while c.grabado()["x"].3 != "disco" {
        assert_eq!(envia(&mut c, 97, &f), 1);
        assert!(Instant::now() < fin);
        std::thread::sleep(Duration::from_millis(5));
    }
    assert_eq!(envia(&mut c, 97, &f), 1);
}
