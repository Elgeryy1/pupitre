use pupitre::rfb::{BOTONES_EXTRA, Filtro, PORTAPAPELES};
use std::process::Command;

const SALUDO: &[u8] = b"RFB 003.008\n\x01\x01";
const TECLA: &[u8] = &[4, 1, 0, 0, 0, 0, 0, 97];
const QEMU: &[u8] = &[255, 0, 0, 1, 0, 0, 0, 97, 0, 0, 0, 29];
const RATON: &[u8] = &[5, 1, 0, 5, 0, 6];
const PIDE: &[u8] = &[3, 1, 0, 0, 0, 0, 0, 9, 0, 9];
const TEXTO: &[u8] = b"\x06\0\0\0\0\0\0\x04hola";
const MEDIDA: &[u8] = &[
    251, 0, 0, 8, 0, 8, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
];

fn codif(valores: &[i32]) -> Vec<u8> {
    let mut r = vec![2, 0, 0, valores.len() as u8];
    for v in valores {
        r.extend(v.to_be_bytes());
    }
    r
}

#[test]
fn trozos() -> Result<(), String> {
    let todo = [
        SALUDO,
        &codif(&[7, 0]),
        &[0; 20],
        PIDE,
        TECLA,
        QEMU,
        RATON,
        TEXTO,
        MEDIDA,
        &[
            255, 1, 0, 2, 3, 2, 0, 0, 172, 68, 255, 1, 0, 0, 250, 0, 1, 2,
        ],
    ]
    .concat();
    for n in 1..=todo.len() {
        let mut f = Filtro::nuevo(true);
        let mut salida = Vec::new();
        for trozo in todo.chunks(n) {
            salida.extend(f.pasar(trozo)?);
        }
        assert_eq!(salida, todo);
    }
    Ok(())
}

#[test]
fn mirar_y_controlar() -> Result<(), String> {
    let mut f = Filtro::nuevo(false);
    assert_eq!(f.pasar(SALUDO)?, SALUDO);
    assert_eq!(
        f.pasar(&[TECLA, QEMU, RATON, TEXTO, MEDIDA, &[250, 0, 1, 2], PIDE].concat())?,
        PIDE
    );
    let todos = codif(&[7, PORTAPAPELES, 0]);
    assert_eq!(f.pasar(&todos)?, codif(&[7, 0]));
    assert_eq!(f.mandar(true), todos);
    assert_eq!(f.pasar(TECLA)?, TECLA);
    assert_eq!(f.compartir(false), codif(&[7, 0]));
    assert!(f.compartir(false).is_empty());
    assert_eq!(f.pasar(&[TEXTO, QEMU].concat())?, QEMU);
    assert_eq!(f.pasar(&todos)?, codif(&[7, 0]));
    assert_eq!(f.compartir(true), todos);
    assert_eq!(f.pasar(TEXTO)?, TEXTO);
    let mut f = Filtro::nuevo(false);
    f.compartir(false);
    f.pasar(&[SALUDO, &todos].concat())?;
    assert_eq!(f.mandar(true), codif(&[7, 0]));
    assert!(f.pasar(TEXTO)?.is_empty());
    Ok(())
}

#[test]
fn soltar_y_limitar() -> Result<(), String> {
    let mut f = Filtro::nuevo(true);
    f.pasar(&[SALUDO, QEMU, TECLA, TECLA, RATON].concat())?;
    assert_eq!(
        f.mandar(false),
        [
            255, 0, 0, 0, 0, 0, 0, 97, 0, 0, 0, 29, 4, 0, 0, 0, 0, 0, 0, 97, 5, 0, 0, 5, 0, 6
        ]
    );
    assert_eq!(
        f.pasar(&[QEMU, RATON, MEDIDA, PIDE].concat())?,
        [MEDIDA, PIDE].concat()
    );
    assert!(f.mandar(false).is_empty());
    f.mandar(true);
    for n in 0..100 {
        f.pasar(&[4, 1, 0, 0, 0, 0, 0, n])?;
    }
    assert_eq!(f.mandar(false).len(), 64 * 8);
    Ok(())
}

#[test]
fn limites_y_mensajes_ocultos() -> Result<(), String> {
    for malo in [b"RFB 003.003\n".as_slice(), b"RFB 003.008\n\x02"] {
        assert!(Filtro::nuevo(true).pasar(malo).is_err());
    }
    for malo in [
        &[7][..],
        &[255, 9],
        &[150],
        &[6, 0, 0, 0, 0, 32, 0, 0],
        &[6, 0, 0, 0, 128, 0, 0, 0],
    ] {
        assert!(Filtro::nuevo(true).pasar(&[SALUDO, malo].concat()).is_err());
    }
    let mut f = Filtro::nuevo(false);
    f.pasar(SALUDO)?;
    assert_eq!(
        f.pasar(&[&[6, 0, 0, 0, 0, 0, 0, 24][..], TECLA, TECLA, TECLA, PIDE].concat())?,
        PIDE
    );
    assert_eq!(f.pasar(&codif(&[BOTONES_EXTRA, 0]))?, codif(&[0]));
    Ok(())
}

#[test]
fn mandar_antes_de_abrir() -> Result<(), String> {
    let mut f = Filtro::nuevo(false);
    assert!(f.mandar(true).is_empty());
    assert!(f.mandar(false).is_empty());
    assert!(f.compartir(false).is_empty());
    assert!(f.mandar(true).is_empty());
    let mut f = Filtro::nuevo(true);
    assert!(f.mandar(false).is_empty());
    assert!(!f.manda());
    assert_eq!(f.pasar(SALUDO)?, SALUDO);
    assert_eq!(
        f.pasar(&[TECLA, QEMU, RATON, TEXTO, MEDIDA, PIDE].concat())?,
        [MEDIDA, PIDE].concat()
    );
    Ok(())
}

#[test]
fn tramas_truncadas() -> Result<(), String> {
    assert!(Filtro::nuevo(true).pasar(b"RFB 003")?.is_empty());
    for truncado in [
        &[0; 19][..],
        &[2, 0, 0][..],
        &[2, 0, 0, 2, 0, 0, 0][..],
        &[3, 1, 0, 0, 0, 0, 0, 9, 0][..],
        &[4, 1, 0][..],
        &[5, 1, 0][..],
        &[6, 0, 0, 0, 0, 0][..],
        &[6, 0, 0, 0, 0, 0, 0, 5, 1, 2][..],
        &[250, 0, 1][..],
        &[251, 0, 0, 0, 0, 0][..],
        &[251, 0, 0, 0, 0, 0, 1, 0, 1, 2][..],
        &[255][..],
        &[255, 0, 0, 0][..],
        &[255, 1][..],
        &[255, 1, 0][..],
        &[255, 1, 0, 2, 0, 0][..],
    ] {
        let mut f = Filtro::nuevo(true);
        assert_eq!(f.pasar(SALUDO)?, SALUDO);
        assert!(f.pasar(truncado)?.is_empty());
    }
    Ok(())
}

#[test]
fn comparar_con_python() -> Result<(), Box<dyn std::error::Error>> {
    let salida = Command::new("python3")
        .current_dir("..")
        .args([
            "-B",
            "-c",
            r#"
from vdi.rfb import Filtro,Raro
import json, random
azar=random.Random(13)
casos=[]
for propia in (False,True):
    for t in range(256):
        f=Filtro(propia)
        f.pasar(b'RFB 003.008\n\x01\x00')
        dato=bytes([t])+azar.randbytes(30)
        try: r=list(f.pasar(dato))
        except Raro as e: r=str(e)
        casos.append((propia,list(dato),r))
print(json.dumps(casos))
"#,
        ])
        .output()?;
    assert!(salida.status.success());
    let casos: Vec<(bool, Vec<u8>, serde_json::Value)> = serde_json::from_slice(&salida.stdout)?;
    assert_eq!(casos.len(), 512);
    for (propia, dato, resultado) in casos {
        let mut f = Filtro::nuevo(propia);
        assert_eq!(f.pasar(b"RFB 003.008\n\x01\x00")?, SALUDO);
        let r = match f.pasar(&dato) {
            Ok(v) => serde_json::json!(v),
            Err(e) => serde_json::json!(e),
        };
        assert_eq!(r, resultado);
    }
    Ok(())
}
