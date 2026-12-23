use super::*;

#[test]
fn ciclo_de_vida() {
    let mut f = Finales::new();
    for (nombre, que, detalle, esperado) in [
        ("vdi2-a", 5, 0, None),
        ("vdi-a", 5, 0, Some(true)),
        ("vdi-a", 2, 0, None),
        ("vdi-a", 5, 1, Some(true)),
        ("vdi-a", 5, 2, Some(false)),
        ("vdi-a", 5, 5, Some(false)),
        ("otro", 2, 0, None),
    ] {
        anotar(
            &mut f,
            "vdi",
            Aviso {
                nombre: nombre.into(),
                uuid: "u".into(),
                que,
                detalle,
            },
        );
        assert_eq!(f.get("u").copied(), esperado);
    }
}

#[test]
fn medidas_repetidas_reinicio_y_ajenas() {
    let mut m = Medidas::default();
    for (ms, ns, esperado) in [
        (0, 0, None),
        (5000, 5_000_000_000, Some(100.)),
        (5100, 5_100_000_000, Some(100.)),
        (10000, 5_100_000_000, Some(2.)),
        (15000, 100, Some(0.)),
    ] {
        assert_eq!(m.cpu("u", Duration::from_millis(ms), ns), esperado);
    }
    let datos = ["otro", "vdi-prueba-1", "otro-2"].map(|nombre| Datos {
        uuid: nombre.into(),
        nombre: nombre.into(),
        gasto: 1,
        real: 20,
        ram: 50,
    });
    assert_eq!(
        m.maquinas(
            datos.into(),
            Duration::from_secs(135),
            &BTreeSet::new(),
            "vdi"
        ),
        json!({"maquinas":[],"ajenas":{"cuantas":2,"ram":100}})
    );
    assert!(m.0.is_empty());
}

#[test]
fn consulta_sin_cambios() -> Result<(), Error> {
    libvirt::preparar()?;
    let c = Connect::open_read_only(Some(URI))?;
    assert_eq!(c.uri()?, URI);
    let escucha = libvirt::escuchar(&c)?;
    escucha.esperar()?;
    let lista = c.list_all_domains(0)?;
    let d = lista.first().ok_or("Falta el dominio de prueba")?;
    let uuid = d.uuid_string()?;
    let aviso = libvirt::simular_aviso(d)?;
    assert_eq!(aviso.uuid, uuid);
    assert_eq!(aviso.nombre, d.name()?);
    assert_eq!(dominio(&c, &uuid)?.ok_or("Sin dominio")?.name()?, d.name()?);
    assert!(dominio(&c, "00000000-0000-0000-0000-000000000000")?.is_none());
    assert!(libvirt::pantalla(d, 0).is_err());
    assert_eq!(
        pantallas(
            "<domain><devices><graphics type='vnc'/><graphics type='spice'/></devices></domain>"
        )?,
        ["vnc", "spice"]
    );
    assert!(pantallas("<domain>").is_err());
    Ok(())
}
