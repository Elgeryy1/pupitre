use super::*;
use crate::motor::instalar::{FABRICA, con_tpm, olvidar, plantilla};

const TROZO: usize = 1 << 20;

/// Un qcow2 sin base con esos datos detrás de la cabecera.
fn disco(largo: usize) -> Vec<u8> {
    let mut b: Vec<u8> = (0..largo).map(|i| (i % 251) as u8).collect();
    b[..104].fill(0);
    b[..8].copy_from_slice(b"QFI\xfb\0\0\0\x03");
    b[24..32].copy_from_slice(&(20u64 << 30).to_be_bytes());
    b
}
fn texto<T>(r: Res<T>) -> String {
    r.err().map(|e| e.to_string()).unwrap_or_default()
}

#[test]
fn plantilla_de_fabrica() -> Res<()> {
    let t = tempfile::tempdir()?;
    let (origen, pozo) = (t.path().join("nueva.qcow2"), t.path().join("p"));
    std::fs::create_dir(&pozo)?;
    let r = std::process::Command::new("qemu-img")
        .args(["create", "-q", "-f", "qcow2"])
        .arg(&origen)
        .arg("20G")
        .status()?;
    assert!(r.success());
    // Con hueco en medio y sin acabar en un trozo justo.
    let mut b = std::fs::read(&origen)?;
    b.resize(6 * TROZO, 0);
    b.extend(disco(TROZO + 77));
    std::fs::write(&origen, &b)?;
    let m = Mentira::nueva(pozo.to_str().ok_or("Ruta rara.")?);
    let (a, dentro) = (m.almacen(), pozo.join(FABRICA));

    // Lo que no vale no llega al almacén.
    let mala = t.path().join("mala");
    for dato in [&b""[..], b"QFI", b"<html>no es un disco</html>"] {
        std::fs::write(&mala, dato)?;
        assert!(texto(plantilla(&a, &mala)).contains("qcow2"));
    }
    assert!(texto(plantilla(&a, &t.path().join("falta"))).contains("No se puede leer"));
    assert!(m.apuntado().is_empty());

    // Si falla al subir o al comprobarla, no queda nada.
    for fallo in [
        json!({"corte_subida":TROZO}),
        json!({"no_acaba_subida":1}),
        json!({"corte_bajada":TROZO}),
        json!({"no_acaba_bajada":1}),
        json!({"cambia":1}),
    ] {
        m.fallar(fallo.clone());
        assert!(plantilla(&a, &origen).is_err(), "{fallo}");
        assert!(!dentro.exists(), "{fallo}");
    }
    m.fallar(json!({"cambia":1,"no_borra":1}));
    assert!(texto(plantilla(&a, &origen)).contains("no se ha podido quitar"));
    m.fallar(json!({}));
    std::fs::remove_file(&dentro)?;
    m.apuntado();

    assert!(plantilla(&a, &origen)?);
    assert_eq!(std::fs::read(&dentro)?, b);
    let crea = m.apuntado();
    assert!(crea[0].contains("<mode>0400</mode><owner>7</owner><group>8</group>"));

    // Repetirla no toca nada. A medias tampoco, pero lo dice.
    assert!(!plantilla(&a, &origen)?);
    std::fs::write(&dentro, &b[..2 * TROZO])?;
    assert!(texto(plantilla(&a, &origen)).contains("a medias"));
    assert!(m.apuntado().is_empty());
    assert_eq!(std::fs::metadata(&dentro)?.len(), 2 * TROZO as u64);
    Ok(())
}

#[test]
fn tpm_de_una_instancia() -> Res<()> {
    const A: &str = "0a0b0c0d-2222-4222-8333-00000000000a";
    const B: &str = "0a0b0c0d-2222-4222-8333-00000000000b";
    const C: &str = "0a0b0c0d-2222-4222-8333-00000000000c";
    let t = tempfile::tempdir()?;
    let ruta = t.path().join("portal.db");
    assert!(con_tpm(&ruta)?.is_empty() && !ruta.exists());
    let bd = rusqlite::Connection::open(&ruta)?;
    bd.execute_batch("CREATE TABLE escritorios(uuid)")?;
    assert!(con_tpm(&ruta)?.is_empty(), "de antes del TPM");
    bd.execute_batch(
        "ALTER TABLE escritorios ADD tpm DEFAULT 0; CREATE TABLE tpm_sobrantes(uuid);",
    )?;
    bd.execute(
        "INSERT INTO escritorios VALUES(?,1),(?,1),('sin',0)",
        [A, B],
    )?;
    bd.execute("INSERT INTO tpm_sobrantes VALUES(?),(?)", [A, C])?;
    let l = con_tpm(&ruta)?;
    assert_eq!(l, [A, B, C]);

    // La segunda sigue en marcha: se avisa y las otras dos se olvidan.
    let f = Falso::default();
    let viva = json!({"nombre":"vdi-b-g1","xml":"<domain/>","estado":[1,1]});
    f.poner(json!({"maquinas":{B:viva}}), json!({}));
    let m = maquinas(&f, &Arc::default(), "/x")?;
    let mal = texto(olvidar(&m, &l));
    assert!(mal.contains(B) && mal.contains("sigue en marcha") && !mal.contains(A));
    let hecho = std::mem::take(&mut cerrar(&f.0).diario);
    let olvidadas: Vec<_> = hecho.iter().filter(|x| x[0] == "olvidar").collect();
    assert_eq!(olvidadas, [&json!(["olvidar", A]), &json!(["olvidar", C])]);
    assert_eq!(f.claves("maquinas"), [B]);
    olvidar(&m, &[A.into()])
}
