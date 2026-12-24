//! Lo propio de correr como servicio de un centro: proxys de delante (`VDI_PROXY`) y no simular sobre datos de verdad.
use hyper::HeaderMap;
use std::{net::IpAddr, path::Path};

/// Una dirección o una red de `VDI_PROXY`.
pub(crate) struct Red {
    ip: IpAddr,
    bits: u32,
}

impl Red {
    fn tiene(&self, otra: IpAddr) -> bool {
        match (self.ip, otra) {
            (IpAddr::V4(a), IpAddr::V4(b)) => {
                (u32::from(a) ^ u32::from(b))
                    .checked_shr(32 - self.bits)
                    .unwrap_or(0)
                    == 0
            }
            (IpAddr::V6(a), IpAddr::V6(b)) => {
                (u128::from(a) ^ u128::from(b))
                    .checked_shr(128 - self.bits)
                    .unwrap_or(0)
                    == 0
            }
            _ => false,
        }
    }
}

/// Direcciones o redes, separadas por comas. Una que no se entiende impide arrancar, como en Python.
pub(crate) fn proxys(t: &str) -> Result<Vec<Red>, String> {
    let mal = |x: &str| format!("VDI_PROXY no se entiende: «{x}» no es una dirección ni una red.");
    t.split(',')
        .map(str::trim)
        .filter(|x| !x.is_empty())
        .map(|x| {
            let (ip, bits) = x.split_once('/').map_or((x, None), |(a, b)| (a, Some(b)));
            let ip: IpAddr = ip.parse().map_err(|_| mal(x))?;
            let todo = if ip.is_ipv4() { 32 } else { 128 };
            let bits = match bits {
                Some(b) => b
                    .parse()
                    .ok()
                    .filter(|b| *b <= todo)
                    .ok_or_else(|| mal(x))?,
                None => todo,
            };
            Ok(Red { ip, bits })
        })
        .collect()
}

/// Desde dónde llega. La cabecera la puede escribir cualquiera: solo vale lo que añade un proxy declarado.
pub(crate) fn direccion(llega: IpAddr, h: &HeaderMap, proxys: &[Red]) -> IpAddr {
    let mut ip = llega;
    let mut antes = Vec::new();
    for v in h.get_all("x-forwarded-for") {
        antes.extend(
            String::from_utf8_lossy(v.as_bytes())
                .split(',')
                .map(|x| x.trim().to_string()),
        );
    }
    for otra in antes.iter().rev() {
        if !proxys.iter().any(|p| p.tiene(ip)) {
            break;
        }
        let Ok(otra) = otra.parse() else { break };
        ip = otra;
    }
    ip
}

/// ¿El navegador habla HTTPS con el proxy de delante?
pub(crate) fn por_https(h: &HeaderMap) -> bool {
    h.get("x-forwarded-proto").is_some_and(|v| v == "https")
}

/// El motor simulado junto a una instalación de Python daría por paradas máquinas que no lo están.
/// `instalar.sh` deja `portal.conf` al lado de la carpeta de datos.
pub(crate) fn no_simular(base: &Path) {
    if std::env::var_os("PUPITRE_LIBVIRT").is_some_and(|v| !v.is_empty()) {
        return;
    }
    let Ok(base) = std::path::absolute(base) else {
        return;
    };
    if base
        .parent()
        .and_then(Path::parent)
        .is_some_and(|d| d.join("portal.conf").exists())
    {
        eprintln!(
            "Estos datos son de un Pupitre instalado y no se pueden abrir con el motor simulado. Pon PUPITRE_LIBVIRT=qemu:///system."
        );
        // Reintentarlo no lo arregla: la unidad de systemd no insiste con este código.
        std::process::exit(78);
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn cabeceras(xff: &[&str]) -> HeaderMap {
        let mut h = HeaderMap::new();
        for x in xff {
            h.append("x-forwarded-for", x.parse().unwrap());
        }
        h
    }

    #[test]
    fn solo_se_cree_al_proxy_declarado() {
        let p = proxys(" 127.0.0.1, 10.0.0.9/8 ,fd00::/8,").unwrap();
        for (llega, xff, sale) in [
            ("192.168.1.5", &["1.2.3.4"][..], "192.168.1.5"),
            ("127.0.0.1", &[], "127.0.0.1"),
            ("127.0.0.1", &["1.2.3.4"], "1.2.3.4"),
            ("127.0.0.1", &["6.6.6.6, 1.2.3.4, 10.200.0.1"], "1.2.3.4"),
            ("127.0.0.1", &["6.6.6.6", "1.2.3.4"], "1.2.3.4"),
            ("127.0.0.1", &["1.2.3.4, mentira"], "127.0.0.1"),
            ("127.0.0.1", &["mentira, 10.0.0.1"], "10.0.0.1"),
            ("fd00::2", &["2001:db8::1"], "2001:db8::1"),
            ("11.0.0.1", &["1.2.3.4"], "11.0.0.1"),
        ] {
            assert_eq!(
                direccion(llega.parse().unwrap(), &cabeceras(xff), &p),
                sale.parse::<IpAddr>().unwrap(),
                "{llega} {xff:?}"
            );
        }
        assert!(proxys("").unwrap().is_empty());
        for mal in ["nada", "1.2.3.4/33", "::/129", "1.2.3.4/"] {
            assert!(proxys(mal).is_err(), "{mal}");
        }
        assert!(proxys("0.0.0.0/0").unwrap()[0].tiene("8.8.8.8".parse().unwrap()));
    }
}
