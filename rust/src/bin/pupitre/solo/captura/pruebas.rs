use super::*;

fn una(id: &str, hasta: f64) -> Captura {
    Captura {
        id: id.into(),
        persona: 1,
        por: "Ana".into(),
        red: 1,
        red_nombre: "Clase".into(),
        desde: 0.,
        hasta,
        acabada: None,
        motivo: String::new(),
        gobierno: false,
        tramas: 0,
        perdidas: 0,
        octetos: 0,
    }
}

/// Los topes de tiempo, tamaño y disco, y el borrado a las horas. Los permisos se prueban con el portal entero.
#[test]
fn para_al_llegar_al_tope_y_borra_lo_viejo() -> Result<(), Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch("CREATE TABLE registro(cuando REAL,quien TEXT,que TEXT); CREATE TABLE personas(id INTEGER); INSERT INTO personas VALUES(1);")?;
    let t = tempfile::tempdir()?;
    let mut c = Capturas::default();
    c.abrir(t.path())?;
    c.lista = vec![una("hora", 100.), una("llena", 1e9), una("disco", 1e9)];
    for x in &c.lista {
        std::fs::write(c.archivo(&x.id), b"x")?;
    }
    for (id, por) in [("llena", "tamaño"), ("disco", "disco")] {
        c.contado
            .lock()
            .map_err(|_| "cerrojo")?
            .insert(id.into(), (7, 2, 900, por.into()));
    }
    c.revisar(&bd, 100.);
    let motivos = c
        .lista
        .iter()
        .map(|x| x.motivo.as_str())
        .collect::<Vec<_>>();
    assert_eq!(
        motivos,
        [
            "Se ha llegado al tiempo máximo.",
            "Se ha llegado al tamaño máximo.",
            "No se ha podido escribir. Puede que el disco esté lleno."
        ]
    );
    assert_eq!((c.lista[1].tramas, c.lista[1].perdidas), (7, 2));
    assert!(c.tocada && c.pedidas(&bd)?.is_empty());
    assert_eq!(
        bd.query_row("SELECT count(*) FROM registro", [], |f| f.get::<_, i64>(0))?,
        3
    );
    c.repasar(&bd, 100. + GUARDA);
    assert_eq!(c.lista.len(), 3);
    c.repasar(&bd, 101. + GUARDA);
    assert!(c.lista.is_empty());
    assert_eq!(std::fs::read_dir(t.path().join("tramas"))?.count(), 0);
    // Al volver a arrancar no queda nada de antes.
    std::fs::write(c.archivo("resto"), b"x")?;
    c.abrir(t.path())?;
    assert_eq!(std::fs::read_dir(t.path().join("tramas"))?.count(), 0);
    Ok(())
}
