use super::*;
use std::{io::Write, process::Command};

/// Las mismas direcciones en los dos lados, con los bordes de cada red reservada.
#[test]
fn direcciones_frente_a_python() -> Result<(), Box<dyn std::error::Error>> {
    let mut ips = Vec::new();
    for r in [
        "0.0.0.0",
        "1.0.0.0",
        "9.255.255.255",
        "10.0.0.0",
        "11.0.0.0",
        "100.64.0.0",
        "100.128.0.0",
        "127.0.0.0",
        "128.0.0.0",
        "169.254.0.0",
        "169.255.0.0",
        "172.16.0.0",
        "172.32.0.0",
        "192.0.0.0",
        "192.0.0.9",
        "192.0.0.171",
        "192.0.1.0",
        "192.0.2.0",
        "192.0.3.0",
        "192.31.196.0",
        "192.52.193.0",
        "192.88.99.0",
        "192.168.0.0",
        "192.169.0.0",
        "192.175.48.0",
        "198.18.0.0",
        "198.20.0.0",
        "198.51.100.0",
        "198.51.101.0",
        "203.0.113.0",
        "203.0.114.0",
        "224.0.0.0",
        "240.0.0.0",
        "255.255.255.255",
        "151.101.2.132",
    ] {
        let n = r.parse::<Ipv4Addr>()?.to_bits();
        for n in [n.wrapping_sub(1), n, n.wrapping_add(1), n.wrapping_add(255)] {
            let a = Ipv4Addr::from_bits(n);
            ips.push(IpAddr::V4(a));
            ips.push(a.to_ipv6_mapped().into());
            ips.push(a.to_ipv6_compatible().into());
            ips.push(IpAddr::V6(Ipv6Addr::from_bits(
                0x64_ff9b << 96 | u128::from(n), // NAT64
            )));
        }
    }
    for r in [
        "::",
        "::1",
        "100::",
        "1fff:ffff::",
        "2000::",
        "2001::",
        "2001:1::",
        "2001:1::1",
        "2001:1::2",
        "2001:1::3",
        "2001:2::",
        "2001:3::",
        "2001:4::",
        "2001:4:112::",
        "2001:4:113::",
        "2001:10::",
        "2001:20::",
        "2001:30::",
        "2001:40::",
        "2001:200::",
        "2001:db8::",
        "2001:db9::",
        "2002::",
        "2002:a00:1::1",
        "2003::",
        "2a04:4e42::644",
        "2620:4f:8000::",
        "3ffe::",
        "3fff:1000::",
        "4000::",
        "5f00::",
        "fc00::",
        "fe80::1",
        "fec0::1",
        "ff02::1",
    ] {
        let n = r.parse::<Ipv6Addr>()?.to_bits();
        for n in [n.wrapping_sub(1), n, n.wrapping_add(1)] {
            ips.push(Ipv6Addr::from_bits(n).into());
        }
    }
    let lista = ips.iter().map(ToString::to_string).collect::<Vec<_>>();
    let mut p = Command::new("python3")
        .args(["-B", "-c", "import sys; sys.path.insert(0,'..'); from vdi.descarga import publica\nfor x in sys.stdin: print(int(publica(x.strip())))"])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .spawn()?;
    p.stdin
        .take()
        .ok_or("Sin entrada")?
        .write_all(lista.join("\n").as_bytes())?;
    let salida = p.wait_with_output()?;
    assert!(salida.status.success());
    let python = String::from_utf8(salida.stdout)?;
    let mal = ips
        .iter()
        .zip(python.lines())
        .filter(|(ip, l)| publica(**ip) != (*l == "1"))
        .collect::<Vec<_>>();
    assert_eq!(python.lines().count(), ips.len());
    assert!(mal.is_empty(), "{mal:?}");
    // Reservada para documentación en 2024: hay versiones de Python que aún no lo saben.
    assert!(!publica("3fff::1".parse()?));
    Ok(())
}

#[test]
fn direcciones_escritas() -> Result<(), Box<dyn std::error::Error>> {
    let casos = [
        ("https://deb.debian.org/a.iso", true),
        ("HTTPS://deb.debian.org:443/a.iso?b=c", true),
        ("https://151.101.2.132/a", true),
        ("https://[2a04:4e42::644]/a", true),
        ("http://deb.debian.org/a.iso", false),
        ("https://deb.debian.org:8443/a", false),
        ("https://a:b@deb.debian.org/a", false),
        ("https://a@deb.debian.org/a", false),
        ("file:///etc/passwd", false),
        ("https:///a", false),
        ("https:deb.debian.org/a", false),
        ("", false),
        ("https://127.0.0.1/a", false),
        ("https://127.1/a", false),
        ("https://2130706433/a", false),
        ("https://0x7f000001/a", false),
        ("https://0177.0.0.1/a", false),
        ("https://１２７.0.0.1/a", false),
        ("https://1.2.3.4.5/a", false),
        ("https://[::1]/a", false),
        ("https://[::ffff:192.168.1.1]/", false),
        ("https://10.77.0.1\\@deb.debian.org/a", false),
    ];
    let guion = "import sys; sys.path.insert(0,'..')
from vdi.descarga import revisar
for u in sys.argv[1:]:
    try: revisar(u); print(1)
    except Exception: print(0)";
    let python = Command::new("python3")
        .args(["-B", "-c", guion])
        .args(casos.map(|x| x.0))
        .output()?;
    let python = String::from_utf8(python.stdout)?;
    let espera = casos.map(|x| if x.1 { "1" } else { "0" });
    assert_eq!(python.lines().collect::<Vec<_>>(), espera);
    for (u, vale) in casos {
        assert_eq!(revisar(u).is_ok(), vale, "{u}");
    }
    assert!(revisar(&format!("https://{}", "a".repeat(3000))).is_err());
    for (s, r) in [
        ("bytes 5-9/10", Some((5, 10))),
        ("bytes 5-9/*", None),
        ("bytes */10", None),
        ("bytes +5-9/10", None),
        ("5-9/10", None),
    ] {
        assert_eq!(rango(s), r, "{s}");
    }
    Ok(())
}

#[test]
fn cabeceras_redireccion_y_largo() -> Result<(), Box<dyn std::error::Error>> {
    use hyper::header::HeaderValue;
    let base = Url::parse("https://deb.debian.org/dir/a.iso")?;

    let mut cab = HeaderMap::new();
    cab.insert(header::LOCATION, HeaderValue::from_bytes(b"/\xff")?);
    assert_eq!(
        destino_redireccion(&cab, &base),
        Err("Esa dirección lleva a un sitio que no se puede abrir.")
    );

    cab.insert(header::LOCATION, HeaderValue::from_static("b.iso"));
    assert_eq!(
        destino_redireccion(&cab, &base)?.as_str(),
        "https://deb.debian.org/dir/b.iso"
    );

    cab.insert(
        header::LOCATION,
        HeaderValue::from_static("https://mirror.example.org/c.iso"),
    );
    assert_eq!(
        destino_redireccion(&cab, &base)?.as_str(),
        "https://mirror.example.org/c.iso"
    );

    for (valor, espera) in [
        ("+123", None),
        ("-5", None),
        ("", None),
        ("12a", None),
        ("١٢٣", None),
        ("12345", Some(12345)),
    ] {
        let mut h = HeaderMap::new();
        h.insert(
            header::CONTENT_LENGTH,
            HeaderValue::from_bytes(valor.as_bytes())?,
        );
        assert_eq!(largo_contenido(&h), espera, "{valor}");
    }
    Ok(())
}
