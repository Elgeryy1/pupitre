//! Recalcula las huellas SHA-256 de una entrega para comprobar que no ha cambiado.
use super::*;
use sha2::{Digest, Sha256};
use std::io::Read;

pub(super) fn huella_disco(m: &dyn Motor, nombre: &str) -> Result<String, Error> {
    let mut h = Sha256::new();
    match m.leer_disco(nombre) {
        Ok(mut lector) => {
            let mut buf = [0u8; 65536];
            loop {
                let n = lector.read(&mut buf)?;
                if n == 0 {
                    break;
                }
                h.update(&buf[..n]);
            }
        }
        Err(err) => {
            if !m.existe_disco(nombre) || m.contenido(nombre)?.is_some() {
                return Err(err);
            }
        }
    }
    Ok(base16ct::lower::encode_string(&h.finalize()))
}

pub(super) fn total(huellas: &[(&str, String)]) -> String {
    let mut texto = String::new();
    for k in DISCOS {
        if let Some((_, h)) = huellas.iter().find(|(clave, _)| *clave == k) {
            texto.push_str(k);
            texto.push(' ');
            texto.push_str(h);
            texto.push('\n');
        }
    }
    sesion::sha256(&texto)
}

pub(in crate::solo) fn comprobar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id = c.camino[2];
    let Some(x) = filas(
        c.bd,
        "SELECT pedida,nombre,disco,disco2,nvram,huella,borrada FROM maquinas_entregadas WHERE id=?",
        [id],
    )?
    .pop() else {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa entrega no existe. Puede que se haya sustituido por otra más nueva.",
        ));
    };
    let Some(q) = peticion(
        c,
        x["pedida"]
            .as_str()
            .ok_or("Falta la petición de entrega.")?,
    )?
    else {
        return Ok(oculta());
    };
    if !x["borrada"].is_null() {
        return Ok(conflicto(
            "Esta máquina ya se ha borrado. Solo queda el recibo.",
        ));
    }
    let mut ahora = Vec::with_capacity(DISCOS.len());
    for k in DISCOS {
        let v = x[k].as_str().unwrap_or("");
        if v.is_empty() {
            continue;
        }
        let Ok(h) = huella_disco(c.motor, v) else {
            return Ok(Cambio::fallo(
                StatusCode::INTERNAL_SERVER_ERROR,
                "No se ha podido leer la máquina entregada. Avisa a quien administra el servidor.",
            ));
        };
        ahora.push((k, h));
    }
    let huella = total(&ahora);
    let igual = x["huella"].as_str() == Some(huella.as_str());
    let nombre = x["nombre"].as_str().ok_or("Falta el nombre.")?;
    let titulo = q["titulo"].as_str().ok_or("Falta el título.")?;
    let estado = if igual {
        "no ha cambiado"
    } else {
        "NO COINCIDE"
    };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"igual": igual, "huella": huella}),
        Some(format!(
            "Comprueba la entrega de {nombre} en «{titulo}»: {estado}"
        )),
    ))
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn total_respeta_orden_discos() {
        let h1 = vec![
            ("nvram", "ccc".to_owned()),
            ("disco", "aaa".to_owned()),
            ("disco2", "bbb".to_owned()),
        ];
        let h2 = vec![
            ("disco", "aaa".to_owned()),
            ("disco2", "bbb".to_owned()),
            ("nvram", "ccc".to_owned()),
        ];
        assert_eq!(total(&h1), total(&h2));
        assert_eq!(
            total(&h1),
            sesion::sha256("disco aaa\ndisco2 bbb\nnvram ccc\n")
        );
    }

    #[test]
    fn huella_con_y_sin_archivo() -> Result<(), Error> {
        let dir = tempfile::tempdir()?;
        let carpeta = dir.path().join("discos-de-prueba");
        std::fs::create_dir(&carpeta)?;
        std::fs::write(carpeta.join("vdi-a"), b"apuntes")?;
        let mut m = Simulado::nuevo(["vdi-a".into(), "vdi-b".into()]).con_discos(dir.path());
        assert_eq!(huella_disco(&m, "vdi-a")?, sesion::sha256("apuntes"));
        assert_eq!(huella_disco(&m, "vdi-b")?, sesion::sha256(""));
        assert!(huella_disco(&m, "vdi-no").is_err());
        m.copiar_capa("vdi-a", "vdi-copia")?;
        assert_eq!(huella_disco(&m, "vdi-copia")?, sesion::sha256("apuntes"));
        std::fs::write(carpeta.join("vdi-copia"), b"tocado")?;
        assert_eq!(huella_disco(&m, "vdi-copia")?, sesion::sha256("tocado"));
        m.borrar_disco("vdi-copia")?;
        assert!(!carpeta.join("vdi-copia").exists());
        Ok(())
    }
}
