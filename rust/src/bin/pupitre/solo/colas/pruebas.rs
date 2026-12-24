use super::*;
use std::{error::Error, sync::Arc, thread};

fn encender(u: &str) -> Obra {
    Obra::Encender {
        uuid: u.into(),
        volumen: format!("vdi-{u}"),
    }
}
fn poner(c: &Cola, o: Obra, quien: i64) -> Vec<(Obra, i64)> {
    c.poner(vec![(o, 0)], quien)
}
fn sale(c: &Cola, carril: Carril) -> Option<Obra> {
    c.sacar(carril).map(|o| o.obra)
}

#[test]
fn cada_maquina_por_orden_y_cada_carril_por_su_lado() {
    let c = Cola::default();
    poner(&c, encender("a"), 1);
    assert_eq!(sale(&c, Carril::Iniciar), Some(encender("a")));
    // Con «a» a medias, su parada espera. La de «b» no, aunque haya una fila de inicios.
    for u in ["c", "d", "e"] {
        poner(&c, encender(u), 1);
    }
    poner(&c, Obra::Forzar("a".into()), 1);
    poner(&c, Obra::Forzar("b".into()), 1);
    assert_eq!(sale(&c, Carril::Urgente), Some(Obra::Forzar("b".into())));
    assert_eq!(sale(&c, Carril::Urgente), None);
    assert!(c.apremia("a"));
    c.hecha(&encender("a"));
    assert_eq!(sale(&c, Carril::Urgente), Some(Obra::Forzar("a".into())));
}

#[test]
fn parar_deja_sin_sentido_el_inicio_que_espera() {
    let c = Cola::default();
    c.poner(vec![(encender("a"), 7)], 1);
    let fuera = c.poner(vec![(Obra::Apagar("a".into()), 8)], 1);
    assert_eq!(fuera, vec![(encender("a"), 7)]);
    let fuera = c.poner(vec![(Obra::Forzar("a".into()), 9)], 1);
    assert_eq!(fuera, vec![(Obra::Apagar("a".into()), 8)]);
    // Repetida no se hace dos veces.
    let fuera = c.poner(vec![(Obra::Forzar("a".into()), 10)], 1);
    assert_eq!(fuera, vec![(Obra::Forzar("a".into()), 10)]);
    // Iniciar después de parar no adelanta a la parada.
    poner(&c, encender("a"), 1);
    assert_eq!(sale(&c, Carril::Iniciar), None);
    assert_eq!(sale(&c, Carril::Urgente), Some(Obra::Forzar("a".into())));
}

#[test]
fn una_clase_no_deja_atras_a_quien_pide_uno() {
    let c = Cola::default();
    for n in 0..30 {
        poner(&c, encender(&format!("clase{n}")), 1);
    }
    poner(&c, encender("ana"), 2);
    assert_eq!(c.puestos()["ana"], 2);
    assert_eq!(sale(&c, Carril::Iniciar), Some(encender("clase0")));
    assert_eq!(c.puestos()["ana"], 1);
    assert_eq!(sale(&c, Carril::Iniciar), Some(encender("ana")));
    // Treinta personas, una cada una: en el orden en que llegan.
    let c = Cola::default();
    for n in 0..30 {
        poner(&c, encender(&format!("{n}")), n);
    }
    for n in 0..30 {
        assert_eq!(sale(&c, Carril::Iniciar), Some(encender(&format!("{n}"))));
    }
    // Quien llega cada vez no deja sin turno a la clase.
    let c = Cola::default();
    for n in 0..5 {
        poner(&c, encender(&format!("clase{n}")), 1);
    }
    let mut de_la_clase = 0;
    for n in 0..10 {
        poner(&c, encender(&format!("otro{n}")), 100 + n);
        let o = sale(&c, Carril::Iniciar);
        de_la_clase += usize::from(o.is_some_and(|o| o.de().starts_with("clase")));
    }
    // Las vueltas crecen con quien va llegando, pero la clase sale en cada una.
    assert!(de_la_clase >= 3, "{de_la_clase}");
}

#[test]
fn lo_largo_se_turna_y_las_plantillas_dejan_sitio() {
    let c = Cola::default();
    for id in ["p1", "p2", "p3"] {
        c.larga(id, 1, true);
    }
    c.larga("r1", 1, false);
    c.larga("ana", 2, false);
    let (orden, sobran) = c.orden_largas(&["p1", "p2", "p3", "r1", "ana"]);
    assert!(sobran.is_empty());
    assert_eq!(orden, ["p1", "ana", "p2", "p3", "r1"]);
    assert!(c.empezar_larga("p1", 2) && c.empezar_larga("p2", 2));
    assert!(!c.empezar_larga("p3", 2));
    assert!(c.empezar_larga("r1", 2));
    assert!(!c.retirar_larga("p1"));
    assert!(c.retirar_larga("p3"));
    assert_eq!(c.puestos_largas()["ana"], 1);
    assert_eq!(c.puestos_largas().len(), 1);
}

/// Muchas órdenes y muchos obreros: todo sale, nada se cruza y cada máquina va en su orden.
#[test]
fn muchas_a_la_vez_sin_bloquearse() -> Result<(), Box<dyn Error>> {
    const MAQUINAS: usize = 40;
    const VUELTAS: usize = 50;
    let c = Arc::new(Cola::default());
    let hechas = Arc::new(Mutex::new(Vec::<(String, Obra)>::new()));
    let ocupadas = Arc::new(Mutex::new(BTreeSet::<String>::new()));
    let fin = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let mut obreros = vec![];
    for carril in Carril::TODOS {
        for _ in 0..carril.obreros() {
            let (c, hechas, ocupadas, fin) =
                (c.clone(), hechas.clone(), ocupadas.clone(), fin.clone());
            obreros.push(thread::spawn(move || {
                while !fin.load(std::sync::atomic::Ordering::SeqCst) {
                    let Some(o) = c.sacar(carril) else { continue };
                    let clave = o.obra.de().to_owned();
                    let libre = ocupadas
                        .lock()
                        .unwrap_or_else(PoisonError::into_inner)
                        .insert(clave.clone());
                    assert!(libre, "dos órdenes a la vez sobre la misma máquina");
                    thread::yield_now();
                    hechas
                        .lock()
                        .unwrap_or_else(PoisonError::into_inner)
                        .push((clave.clone(), o.obra.clone()));
                    ocupadas
                        .lock()
                        .unwrap_or_else(PoisonError::into_inner)
                        .remove(&clave);
                    c.hecha(&o.obra);
                }
            }));
        }
    }
    let piden: Vec<_> = (0..4)
        .map(|quien| {
            let c = c.clone();
            thread::spawn(move || {
                let mut fuera = 0;
                for n in 0..VUELTAS {
                    for m in (quien..MAQUINAS).step_by(4) {
                        let u = format!("m{m}");
                        // Reiniciar alterna de carril y nada la sustituye.
                        let o = Obra::Reiniciar {
                            uuid: u,
                            forzar: n % 2 == 0,
                        };
                        fuera += c.poner(vec![(o, 0)], quien as i64).len();
                    }
                }
                fuera
            })
        })
        .collect();
    for p in piden {
        assert_eq!(p.join().map_err(|_| "Un hilo ha fallado.")?, 0);
    }
    let limite = Instant::now() + Duration::from_secs(30);
    while hechas.lock().unwrap_or_else(PoisonError::into_inner).len() < MAQUINAS * VUELTAS {
        assert!(
            Instant::now() < limite,
            "no terminan: algo se ha quedado esperando"
        );
        thread::sleep(Duration::from_millis(5));
    }
    fin.store(true, std::sync::atomic::Ordering::SeqCst);
    for o in obreros {
        o.join().map_err(|_| "Un obrero ha fallado.")?;
    }
    let l = hechas.lock().unwrap_or_else(PoisonError::into_inner);
    for m in 0..MAQUINAS {
        let u = format!("m{m}");
        let de: Vec<_> = l
            .iter()
            .filter(|x| x.0 == u)
            .map(|x| matches!(x.1, Obra::Reiniciar { forzar: true, .. }))
            .collect();
        assert_eq!(de, (0..VUELTAS).map(|n| n % 2 == 0).collect::<Vec<_>>());
    }
    Ok(())
}
