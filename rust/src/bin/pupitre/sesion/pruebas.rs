use super::*;
use hyper::header::HeaderValue;

fn cabeceras(galletas: &[&[u8]], marca: Option<&str>) -> HeaderMap {
    let mut h = HeaderMap::new();
    for g in galletas {
        h.append(header::COOKIE, HeaderValue::from_bytes(g).unwrap());
    }
    if let Some(m) = marca {
        h.insert("x-pupitre-sesion", m.parse().unwrap());
    }
    h
}

// Otra web de la misma máquina puede poner galletas con cualquier byte: no debe cerrar el paso a la nuestra.
#[test]
fn una_galleta_ajena_no_anula_la_sesion() {
    let marca = &sha256("marca:buena")[..24];
    for g in [
        "vdi_sesion=buena; otra=ñ".as_bytes(),
        b"otra=\xff\xfe; vdi_sesion=\"buena\"",
        b"\xff; vdi_sesion=buena",
    ] {
        assert_eq!(ficha(&cabeceras(&[g], None)), Some("buena"), "{g:?}");
        assert_eq!(ficha(&cabeceras(&[g], Some(marca))), Some("buena"), "{g:?}");
    }
    let dos: &[&[u8]] = &[b"otra=\xff", b"vdi_sesion=buena"];
    assert_eq!(ficha(&cabeceras(dos, None)), Some("buena"));
    let plantada: &[&[u8]] = &[b"vdi_sesion=\xff; vdi_sesion=buena"];
    assert_eq!(ficha(&cabeceras(plantada, Some(marca))), Some("buena"));
}

// La última es la nuestra: si está rota o vacía, no vale la anterior.
#[test]
fn una_ficha_ilegible_no_cede_el_sitio_a_otra() {
    for g in [
        &b"vdi_sesion=buena; vdi_sesion=\xff"[..],
        b"vdi_sesion=buena; vdi_sesion=",
        b"vdi_sesion=buena; vdi_sesion",
        b"vdi_sesiones=buena",
        b"",
    ] {
        assert_eq!(ficha(&cabeceras(&[g], None)), None, "{g:?}");
    }
    assert_eq!(
        ficha(&cabeceras(&[b"vdi_sesion=buena"], Some("otra"))),
        None
    );
}
