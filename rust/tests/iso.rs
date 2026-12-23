use pupitre::iso::{Archivo, crear};
use std::collections::BTreeMap;
use std::process::Command;

fn n(d: &[u8], i: usize) -> usize {
    u32::from_le_bytes(d[i..i + 4].try_into().unwrap()) as usize
}

fn leer(d: &[u8], joliet: bool) -> BTreeMap<String, Vec<u8>> {
    let v = &d[if joliet { 17 * 2048 } else { 16 * 2048 }..];
    assert_eq!(&v[1..6], b"CD001");
    assert_eq!(v[0], if joliet { 2 } else { 1 });
    let inicio = n(v, 158) * 2048;
    let raiz = &d[inicio..inicio + n(v, 166)];
    let mut archivos = BTreeMap::new();
    let mut p = 0;
    while p < raiz.len() {
        let tam = raiz[p] as usize;
        if tam == 0 {
            p = (p + 1).next_multiple_of(2048);
            continue;
        }
        assert!(p % 2048 + tam <= 2048);
        let r = &raiz[p..p + tam];
        p += tam;
        let nombre = &r[33..33 + r[32] as usize];
        if nombre == [0] || nombre == [1] {
            continue;
        }
        let nombre = if joliet {
            String::from_utf16(
                &nombre
                    .as_chunks::<2>()
                    .0
                    .iter()
                    .map(|b| u16::from_be_bytes(*b))
                    .collect::<Vec<_>>(),
            )
            .unwrap()
        } else {
            let s = String::from_utf8(nombre.to_vec()).unwrap();
            let (base, ext) = s.strip_suffix(";1").unwrap().split_once('.').unwrap();
            assert!((1..=8).contains(&base.len()) && ext.len() <= 3);
            assert!(
                base.bytes()
                    .chain(ext.bytes())
                    .all(|b| b.is_ascii_uppercase() || b.is_ascii_digit() || b == b'_')
            );
            s
        };
        let i = n(r, 2) * 2048;
        assert!(
            archivos
                .insert(nombre, d[i..i + n(r, 10)].to_vec())
                .is_none()
        );
    }
    archivos
}

#[test]
fn sectores_y_nombres() -> Result<(), &'static str> {
    let mut datos = vec![
        ("Preparar este Windows.cmd".to_owned(), b"hola".repeat(700)),
        ("vacío.txt".to_owned(), vec![]),
    ];
    for i in 0..90 {
        datos.push((
            format!("un archivo de nombre largo {i}.txt"),
            vec![i; i as usize],
        ));
    }
    let archivos = datos
        .iter()
        .map(|(nombre, d)| Archivo {
            nombre,
            datos: d,
            oculto: false,
        })
        .collect::<Vec<_>>();
    let d = crear("Preparar Windows", &archivos, Some(1000000000))?;
    assert_eq!(n(&d, 16 * 2048 + 80) * 2048, d.len());
    assert_eq!(d, crear("Preparar Windows", &archivos, Some(1000000000))?);
    assert_eq!(leer(&d, true), datos.iter().cloned().collect());
    let mut cortos = leer(&d, false).into_values().collect::<Vec<_>>();
    cortos.sort();
    let mut contenido = datos.into_iter().map(|(_, d)| d).collect::<Vec<_>>();
    contenido.sort();
    assert_eq!(cortos, contenido);
    let p=Command::new("python3").current_dir("..").args(["-B","-c",r#"
from vdi.iso import crear
import sys
a={"Preparar este Windows.cmd":b"hola"*700,"vacío.txt":b"",**{f"un archivo de nombre largo {i}.txt":bytes([i])*i for i in range(90)}}
sys.stdout.buffer.write(crear("Preparar Windows",a,10**9))
"#]).output().unwrap();
    assert!(p.status.success());
    assert_eq!(d.len(), p.stdout.len());
    assert_eq!(d.iter().zip(p.stdout).position(|(&a, b)| a != b), None);
    Ok(())
}

#[test]
fn ocultos_y_unicode() {
    let archivos = [
        Archivo {
            nombre: "á β.txt",
            datos: b"oculto",
            oculto: true,
        },
        Archivo {
            nombre: "DOCUMENTO",
            datos: &[0; 2048],
            oculto: false,
        },
    ];
    let d = crear("Preparación!", &archivos, Some(1700000000)).unwrap();
    let p=Command::new("python3").current_dir("..").args(["-B","-c",r#"
from vdi.iso import crear
import sys
sys.stdout.buffer.write(crear("Preparación!",{"á β.txt":b"oculto","DOCUMENTO":bytes(2048)},1700000000,["á β.txt"]))
"#]).output().unwrap();
    assert!(p.status.success());
    assert!(d == p.stdout);
}

#[test]
fn nombres_imposibles() {
    for nombre in [
        "a/b",
        &"x".repeat(65),
        "",
        "a:b",
        "x\0",
        "a;1",
        "*",
        "?",
        "\\",
        &"😀".repeat(64),
    ] {
        assert!(
            crear(
                "X",
                &[Archivo {
                    nombre,
                    datos: &[],
                    oculto: false
                }],
                None
            )
            .is_err()
        );
    }
    assert!(crear("X", &[], None).is_err());
}

#[test]
fn rechaza_punto_y_doble_punto() {
    for nombre in [".", ".."] {
        assert!(
            crear(
                "X",
                &[Archivo {
                    nombre,
                    datos: &[],
                    oculto: false
                }],
                None
            )
            .is_err()
        );
    }
}
