//! Recalcula las huellas SHA-256 de una entrega para comprobar que no ha cambiado.
use super::*;
use sha2::{Digest, Sha256};
use std::io::Read;

pub(super) fn huella_disco(m: &dyn Motor, nombre: &str) -> Result<String, Error> {
    match m.leer_disco(nombre) {
        Ok(lector) => huella(lector),
        Err(err) => {
            if !m.existe_disco(nombre)? || m.contenido(nombre)?.is_some() {
                return Err(err);
            }
            huella(std::io::empty())
        }
    }
}

pub(super) fn huella(mut lector: impl Read) -> Result<String, Error> {
    let mut h = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = lector.read(&mut buf)?;
        if n == 0 {
            break;
        }
        h.update(&buf[..n]);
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

/// La entrega y su petición, si quien pregunta puede verla y la máquina sigue ahí.
fn mirar(c: &Contexto<'_>) -> Result<Result<(Value, Value), Cambio>, Error> {
    let Some(x) = filas(
        c.bd,
        "SELECT pedida,nombre,disco,disco2,nvram,huella,borrada FROM maquinas_entregadas WHERE id=?",
        [c.camino[2]],
    )?
    .pop() else {
        return Ok(Err(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa entrega no existe. Puede que se haya sustituido por otra más nueva.",
        )));
    };
    let pedida = x["pedida"]
        .as_str()
        .ok_or("Falta la petición de entrega.")?;
    let Some(q) = peticion(c, pedida)? else {
        return Ok(Err(oculta()));
    };
    if !x["borrada"].is_null() {
        return Ok(Err(conflicto(
            "Esta máquina ya se ha borrado. Solo queda el recibo.",
        )));
    }
    Ok(Ok((x, q)))
}

impl PortalSolo {
    /// Leer los discos puede tardar minutos: se hace sin retener el portal. El permiso se mira antes y después.
    pub(in crate::solo) fn comprobar_entrega(
        &self,
        quien: &Quien,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let rol = (Rol::Docente, false);
        let mut discos = vec![];
        let (motor, _obra) = {
            let mut estado = self.estado()?;
            let en_obra = estado.en_obra.clone();
            let r = estado.operar(self, quien, rol, datos.clone(), &[], |c| {
                let x = match mirar(c)? {
                    Ok((x, _)) => x,
                    Err(fallo) => return Ok(fallo),
                };
                for k in DISCOS {
                    if let Some(v) = x[k].as_str().filter(|v| !v.is_empty()) {
                        discos.push((k, v.to_owned()));
                    }
                }
                Ok(Cambio::json(StatusCode::OK, Value::Null, None))
            })?;
            if !r.status().is_success() {
                return Ok(r);
            }
            // Que nadie los borre mientras se leen.
            let obra = en_obra.reservar(discos.iter().map(|d| d.1.clone()));
            (estado.motor.clone(), obra)
        };
        let huellas = {
            let _turno = self.turno_discos();
            // Con libvirt el contenido se lee del almacén: la vista del portal no lo tiene.
            let lee: &dyn Motor = match motor.real() {
                Some(r) => &r.kvm,
                None => &motor,
            };
            discos
                .iter()
                .map(|(k, v)| Ok((*k, huella_disco(lee, v)?)))
                .collect::<Result<Vec<_>, Error>>()
        };
        let Ok(huellas) = huellas else {
            return Ok(error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "No se ha podido leer la máquina entregada. Avisa a quien administra el servidor.",
            ));
        };
        let huella = total(&huellas);
        self.estado()?.operar(self, quien, rol, datos, &[], |c| {
            let (x, q) = match mirar(c)? {
                Ok(l) => l,
                Err(fallo) => return Ok(fallo),
            };
            let igual = x["huella"] == huella;
            let nombre = x["nombre"].as_str().ok_or("Falta el nombre.")?;
            let titulo = q["titulo"].as_str().ok_or("Falta el título.")?;
            let como = if igual {
                "no ha cambiado"
            } else {
                "NO COINCIDE"
            };
            Ok(Cambio::json(
                StatusCode::OK,
                json!({"igual": igual, "huella": huella}),
                Some(format!(
                    "Comprueba la entrega de {nombre} en «{titulo}»: {como}"
                )),
            ))
        })
    }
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
