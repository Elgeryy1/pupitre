use super::super::explica::pruebas::{A, B, ping, pregunta_arp, tcp, trama};
use super::super::red::{Conmutador, Orden as Ordenes};
use super::*;
use serde_json::json;

const C: [u8; 6] = [82, 84, 1, 0, 0, 99];
const AJENA: [u8; 6] = [82, 84, 1, 0, 0, 100];

/// Tarjetas 97, 98 y 100 en la red 1; la 99, en la 2.
fn orden(cortada: bool) -> Ordenes {
    let tarjetas: Vec<_> = (97..=100)
        .map(|p| {
            json!({"puerto":p,"red":if p == 99 {2} else {1},"mac":format!("5254010000{p:02x}"),
                "ip":format!("10.0.0.{p}"),"mbps":10000,"cortada":cortada && p == 98})
        })
        .collect();
    serde_json::from_value(json!({"redes":[{"id":1,"falsear":false,"servidor":"10.0.0.254","prefijo":24},{"id":2,"falsear":false}],
        "tarjetas":tarjetas}))
    .unwrap()
}

fn pide(accion: &str, n: u64, tipo: &str) -> Orden {
    serde_json::from_value(
        json!({"red":1,"sesion":7,"tipos":["arp","icmp","tcp"],"puertos":[97,98],
        "accion":accion,"n":n,"tipo":tipo}),
    )
    .unwrap()
}

struct Banco {
    c: Conmutador,
    ahora: Instant,
    /// Puerto y trama de lo que ha salido.
    salido: Vec<(u16, Vec<u8>)>,
}
impl Banco {
    fn nuevo() -> Self {
        let mut c = Conmutador::default();
        let ahora = Instant::now();
        c.poner(&mut orden(false), ahora).unwrap();
        Self {
            c,
            ahora,
            salido: vec![],
        }
    }
    fn manda(&mut self, puerto: u16, t: &[u8]) -> Vec<u16> {
        self.salido.clear();
        let s = &mut self.salido;
        self.c
            .tratar(t, puerto, self.ahora, |t, p| s.push((p, t.to_vec())));
        self.puertos()
    }
    fn paso(&mut self, o: &Orden) -> Estado {
        self.salido.clear();
        let s = &mut self.salido;
        self.c.paso(o, self.ahora, |t, p| s.push((p, t.to_vec())))
    }
    fn pasan(&mut self, segundos: u64) -> Vec<u16> {
        self.ahora += Duration::from_secs(segundos);
        self.salido.clear();
        let s = &mut self.salido;
        self.c.vencer(self.ahora, |t, p| s.push((p, t.to_vec())));
        self.puertos()
    }
    fn puertos(&self) -> Vec<u16> {
        let mut l: Vec<u16> = self.salido.iter().map(|x| x.0).collect();
        l.sort_unstable();
        l
    }
}

fn arp_a_b() -> Vec<u8> {
    pregunta_arp(A, [10, 0, 0, 97], [10, 0, 0, 98])
}

#[test]
fn espera_hasta_que_se_pide_la_siguiente() {
    let mut b = Banco::nuevo();
    assert!(b.paso(&pide("", 0, "")).activa);
    assert!(b.manda(97, &arp_a_b()).is_empty());
    let e = b.paso(&pide("", 0, ""));
    assert_eq!(
        (e.cola, e.actual, e.pasos.len(), e.pasos[0].de, e.pasos[0].a),
        (1, Some(1), 1, 97, 0)
    );
    // Repetirlo no hace cola: se cuenta.
    assert!(b.manda(97, &arp_a_b()).is_empty());
    assert_eq!(b.paso(&pide("", 0, "")).pasos[0].repetida, 1);
    // Un número que no es el que espera no suelta nada.
    b.paso(&pide("siguiente", 9, ""));
    assert!(b.salido.is_empty());
    let e = b.paso(&pide("siguiente", 1, ""));
    assert_eq!((b.puertos(), e.cola), (vec![98, 100], 0));
    b.paso(&pide("siguiente", 1, ""));
    assert!(b.salido.is_empty());
}

#[test]
fn lo_filtrado_lo_ajeno_y_las_otras_redes_no_se_detienen() {
    let mut b = Banco::nuevo();
    b.paso(&pide("", 0, ""));
    // Datos de TCP, otro protocolo, la máquina que no ve y la otra red.
    assert_eq!(b.manda(97, &tcp(24, b"datos")), [98]);
    assert_eq!(b.manda(97, &trama(B, A, [0x88, 0xcc], &[1])), [98]);
    assert_eq!(b.manda(100, &trama(A, AJENA, [8, 0], &[1])), [97]);
    assert!(b.manda(99, &trama([255; 6], C, [8, 0], &[1])).is_empty());
    assert!(b.manda(97, &tcp(2, &[])).is_empty());
    assert!(b.manda(97, &ping(1)).is_empty());
    assert_eq!(b.paso(&pide("", 0, "")).cola, 2);
    // Solo entre dos: lo que va a otra pasa.
    let mut o = pide("", 0, "");
    o.entre = Some([97, 100]);
    b.paso(&o);
    assert_eq!(b.manda(97, &ping(2)), [98]);
}

#[test]
fn lo_del_servicio_y_el_que_no_esta() {
    let mut b = Banco::nuevo();
    b.paso(&pide("", 0, ""));
    // ARP por la puerta de enlace: espera la pregunta y después la respuesta del conmutador.
    assert!(
        b.manda(97, &pregunta_arp(A, [10, 0, 0, 97], [10, 0, 0, 254]))
            .is_empty()
    );
    let e = b.paso(&pide("siguiente", 1, ""));
    assert!(b.salido.is_empty() && e.pasos[0].a == -1 && e.pasos[1].de == -1 && e.cola == 1);
    b.paso(&pide("siguiente", 2, ""));
    assert_eq!(b.puertos(), [97]);
    assert!(b.manda(97, &trama(C, A, [8, 0], &ping(1)[14..])).is_empty());
    let e = b.paso(&pide("", 0, ""));
    assert_eq!(e.pasos.last().unwrap().a, -2);
    b.paso(&pide("siguiente", e.actual.unwrap(), ""));
    assert!(b.salido.is_empty());
}

#[test]
fn seguir_hasta_un_tipo_dejar_pasar_y_salir() {
    let mut b = Banco::nuevo();
    b.paso(&pide("", 0, ""));
    b.manda(97, &arp_a_b());
    b.manda(97, &ping(1));
    let e = b.paso(&pide("seguir", 1, "tcp"));
    assert_eq!(
        (b.salido.len(), e.cola, e.buscando.as_deref()),
        (3, 0, Some("tcp"))
    );
    assert_eq!(b.manda(97, &ping(2)), [98]);
    assert!(b.manda(97, &tcp(2, &[])).is_empty());
    assert_eq!(b.paso(&pide("", 0, "")).buscando, None);
    let e = b.paso(&pide("pasar", 0, ""));
    assert_eq!((b.puertos(), e.detener, e.activa), (vec![98], false, true));
    assert_eq!(b.manda(97, &ping(3)), [98]);
    assert!(b.paso(&pide("detener", 0, "")).detener);
    assert!(b.manda(97, &ping(4)).is_empty());
    assert!(!b.paso(&pide("salir", 0, "")).activa);
    assert_eq!(b.puertos(), [98]);
    assert_eq!(b.manda(97, &ping(5)), [98]);
}

#[test]
fn sin_noticias_todo_sigue_y_hay_tope_de_espera_y_de_cola() {
    let mut b = Banco::nuevo();
    b.paso(&pide("", 0, ""));
    for i in 0..COLA as u8 {
        assert!(b.manda(97, &ping(i)).is_empty());
    }
    assert_eq!(b.manda(97, &ping(200)), [98]);
    assert_eq!(b.paso(&pide("", 0, "")).llenas, 1);
    assert!(b.pasan(5).is_empty());
    assert_eq!(b.pasan(2).len(), COLA);
    assert!(b.c.pasos.is_empty());
    assert_eq!(b.manda(97, &ping(1)), [98]);

    // Con alguien que sigue mirando, cada trama espera como mucho dos minutos.
    b.paso(&pide("", 0, ""));
    b.manda(97, &ping(1));
    for _ in 0..23 {
        assert!(b.pasan(5).is_empty());
        b.paso(&pide("", 0, ""));
    }
    assert_eq!(b.pasan(5), [98]);
}

#[test]
fn un_cable_cortado_sigue_cortado_y_lo_que_se_apaga_se_olvida() {
    let mut b = Banco::nuevo();
    b.paso(&pide("", 0, ""));
    b.manda(97, &ping(1));
    b.c.poner(&mut orden(true), b.ahora).unwrap();
    b.paso(&pide("siguiente", 1, ""));
    assert!(b.salido.is_empty());
    b.c.poner(&mut orden(false), b.ahora).unwrap();
    b.manda(97, &ping(2));
    let mut sin = orden(false);
    sin.redes.as_mut().unwrap().truncate(2);
    let mut v = serde_json::json!({"redes":[{"id":1,"falsear":false}],"tarjetas":[{"puerto":98,"red":1,"mac":"525401000062","mbps":1}]});
    b.c.poner(&mut serde_json::from_value(v.take()).unwrap(), b.ahora)
        .unwrap();
    assert_eq!(b.paso(&pide("", 0, "")).cola, 0);
}

#[test]
fn grabar_no_detiene_y_tiene_tope() {
    let mut b = Banco::nuevo();
    let mut o = pide("", 0, "");
    o.grabar = true;
    assert!(b.paso(&o).grabando);
    assert_eq!(b.manda(97, &arp_a_b()), [98, 100]);
    assert_eq!(b.manda(97, &ping(1)), [98]);
    let e = b.paso(&o);
    assert_eq!((e.cola, e.pasos.len()), (0, 2));
    o.accion = Some("parar".into());
    let e = b.paso(&o);
    assert!(!e.grabando && e.activa);
    b.manda(97, &ping(2));
    o.accion = None;
    assert_eq!(b.paso(&o).pasos.len(), 2);
    // «detener» no convierte una grabación en paso a paso.
    o.accion = Some("detener".into());
    assert!(!b.paso(&o).detener);
}

#[test]
fn no_hay_mas_redes_de_las_que_caben() {
    let mut c = Conmutador::default();
    let redes: Vec<_> = (0..=SESIONES)
        .map(|i| json!({"id":i,"falsear":false}))
        .collect();
    c.poner(
        &mut serde_json::from_value(json!({"redes":redes,"tarjetas":[]})).unwrap(),
        Instant::now(),
    )
    .unwrap();
    for i in 0..=SESIONES {
        let o = serde_json::from_value(json!({"red":i,"sesion":1})).unwrap();
        assert_eq!(c.paso(&o, Instant::now(), |_, _| {}).activa, i < SESIONES);
    }
}
