//! Con archivos qcow2 de verdad, pequeños, en una carpeta temporal.
use super::*;

const TOPE: Duration = Duration::from_secs(60);
fn sin_parar() -> impl FnMut() -> Result<(), Error> {
    || Ok(())
}
fn orden(programa: &str, args: &[&str]) -> Result<(), Error> {
    let r = Command::new(programa).args(args).output()?;
    if !r.status.success() {
        return Err(String::from_utf8_lossy(&r.stderr).into_owned().into());
    }
    Ok(())
}
fn texto(p: &Path) -> &str {
    p.to_str().unwrap_or_default()
}
/// Una base y una capa con datos escritos, puestos a cero y descartados.
fn discos(d: &Path) -> Result<(PathBuf, PathBuf), Error> {
    let (base, capa) = (d.join("base.qcow2"), d.join("capa.qcow2"));
    orden(
        "qemu-img",
        &["create", "-q", "-f", "qcow2", texto(&base), "64M"],
    )?;
    orden(
        "qemu-io",
        &["-f", "qcow2", "-c", "write -P 7 0 4M", texto(&base)],
    )?;
    let args = ["create", "-q", "-f", "qcow2", "-F", "qcow2", "-b"];
    orden(
        "qemu-img",
        &[&args[..], &[texto(&base), texto(&capa)]].concat(),
    )?;
    let escribir = [
        "write -P 9 1M 8M",
        "write -P 0 2M 1M",
        "write -P 5 20M 8M",
        "discard 20M 8M",
    ];
    let mut args = vec!["-f", "qcow2"];
    for x in &escribir {
        args.extend(["-c", x]);
    }
    args.push(texto(&capa));
    orden("qemu-io", &args)?;
    Ok((base, capa))
}
fn numero(b: &[u8], desde: usize, largo: usize) -> u64 {
    b[desde..desde + largo]
        .iter()
        .fold(0, |n, &x| n << 8 | u64::from(x))
}
/// Dónde está en el archivo el primer bloque de referencias, y el tamaño de cluster en bits.
fn referencias(b: &[u8]) -> (usize, u64) {
    let tabla = numero(b, 48, 8) as usize;
    (numero(b, tabla, 8) as usize, numero(b, 20, 4))
}
/// Deja sin contar un cluster de datos: eso es daño.
fn romper(ruta: &Path) -> Result<(), Error> {
    let mut b = std::fs::read(ruta)?;
    let (bloque, bits) = referencias(&b);
    let l2 = (numero(&b, numero(&b, 40, 8) as usize, 8) & 0x00ff_ffff_ffff_fe00) as usize;
    let dato = (0..1 << (bits - 3))
        .map(|i| numero(&b, l2 + i * 8, 8) & 0x00ff_ffff_ffff_fe00)
        .find(|e| *e != 0)
        .ok_or("Sin datos.")?;
    let en = bloque + (dato >> bits) as usize * 2;
    b[en..en + 2].fill(0);
    Ok(std::fs::write(ruta, b)?)
}
/// Cuenta dos clusters que no usa nadie: eso es sitio perdido.
fn perder(ruta: &Path) -> Result<(), Error> {
    let mut b = std::fs::read(ruta)?;
    let (bloque, bits) = referencias(&b);
    let n = b.len() >> bits;
    b.resize((n + 2) << bits, 0);
    b[bloque + n * 2..bloque + n * 2 + 4].copy_from_slice(&[0, 1, 0, 1]);
    Ok(std::fs::write(ruta, b)?)
}

#[test]
fn distingue_sano_con_sitio_perdido_y_danado_y_repara() -> Result<(), Error> {
    let d = tempfile::tempdir()?;
    let (_, capa) = discos(d.path())?;
    let (fuga, roto) = (d.path().join("fuga"), d.path().join("roto"));
    std::fs::copy(&capa, &fuga)?;
    std::fs::copy(&capa, &roto)?;
    perder(&fuga)?;
    romper(&roto)?;
    let mirar = |p: &Path| comprobar(d.path(), p, TOPE, &mut sin_parar());
    let antes = std::fs::read(&roto)?;
    assert_eq!(mirar(&capa)?, Estado::Bien);
    assert_eq!(mirar(&fuga)?, Estado::Sitio);
    assert_eq!(mirar(&roto)?, Estado::Danado);
    assert_eq!(std::fs::read(&roto)?, antes, "comprobar no escribe");
    assert!(reparar(d.path(), &roto, TOPE, &mut sin_parar())?);
    assert_eq!(mirar(&roto)?, Estado::Bien);
    std::fs::write(&roto, b"no es un disco")?;
    assert!(matches!(cabecera(&roto)?, Err(Mala::Rota)));
    Ok(())
}

#[test]
fn compacta_sin_aplanar_y_sin_seguir_la_ruta_del_disco() -> Result<(), Error> {
    let d = tempfile::tempdir()?;
    let (base, capa) = discos(d.path())?;
    let nuevo = d.path().join("nuevo.qcow2");
    // El disco dice que cuelga de un sitio que no existe: no se le hace caso.
    let falsa = "/no/existe/base.qcow2";
    let args = ["rebase", "-q", "-u", "-F", "qcow2", "-b", falsa];
    orden("qemu-img", &[&args[..], &[texto(&capa)]].concat())?;
    let capas = [capa.clone(), base];
    let original = std::fs::read(&capa)?;
    let mut s = sin_parar();
    assert!(compactar(
        d.path(),
        &capas,
        &nuevo,
        Some(falsa),
        false,
        TOPE,
        &mut s
    )?);
    assert_eq!(std::fs::read(&capa)?, original);
    let (a, n) = (
        std::fs::metadata(&capa)?.len(),
        std::fs::metadata(&nuevo)?.len(),
    );
    assert!(n < a, "{n} {a}");
    // Sigue siendo una capa: lo de la base no se ha metido dentro.
    assert!(n < 9 << 20, "{n}");
    let quedo = cabecera(&nuevo)?.ok().ok_or("cabecera")?;
    assert_eq!(quedo.base.as_deref(), Some(falsa));
    // Suelto: lleva dentro lo de la base y no apunta a nada.
    let suelto = d.path().join("suelto.qcow2");
    assert!(compactar(
        d.path(),
        &capas,
        &suelto,
        None,
        true,
        TOPE,
        &mut s
    )?);
    assert_eq!(std::fs::read(&capa)?, original);
    assert!(cabecera(&suelto)?.ok().ok_or("cabecera")?.base.is_none());
    assert!(std::fs::metadata(&suelto)?.len() > n);
    let escrito = datos(d.path(), &capa, TOPE, &mut s)?.ok_or("Sin mapa.")?;
    assert!(
        escrito > 0 && escrito < std::fs::metadata(&capa)?.len(),
        "{escrito}"
    );
    Ok(())
}

#[test]
fn no_admite_datos_en_otro_archivo_y_se_puede_dejar() -> Result<(), Error> {
    let d = tempfile::tempdir()?;
    let fuera = d.path().join("fuera.raw");
    let raro = d.path().join("raro.qcow2");
    let opcion = format!("data_file={}", texto(&fuera));
    let args = [
        "create",
        "-q",
        "-f",
        "qcow2",
        "-o",
        &opcion,
        texto(&raro),
        "1M",
    ];
    orden("qemu-img", &args)?;
    assert!(matches!(cabecera(&raro)?, Err(Mala::Rara)));
    let (_, capa) = discos(d.path())?;
    let mut ya = || -> Result<(), Error> { Err(Dejado("Lo quiere usar alguien.").into()) };
    let r = comprobar(d.path(), &capa, TOPE, &mut ya);
    // Si ha acabado antes de la primera mirada, vale; si no, se ha dejado.
    assert!(r.map_or_else(|e| e.is::<Dejado>(), |e| e == Estado::Bien));
    let mut datos: &[u8] = &[0; 3 << 20];
    let copia = d.path().join("ceros");
    guardar(&mut datos, &copia, &mut sin_parar())?;
    assert_eq!(std::fs::metadata(&copia)?.len(), 3 << 20);
    Ok(())
}
