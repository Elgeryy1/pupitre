//! Cuándo fue la última copia buena de cada escritorio. Solo lee: la base y los manifiestos de la carpeta.
use super::*;
use std::{collections::HashMap, path::Path};

/// ¿Se puede recuperar ese disco de esa copia? Están, con su tamaño, las cuentas, el disco y su base.
/// Lo que les pase a los discos de otros no cuenta. No relee nada: eso lo hace «Comprobar».
fn recuperable(carpeta: &Path, m: &Manifiesto, volumen: &str) -> bool {
    let Some(disco) = m.disco(volumen) else {
        return false;
    };
    let base = match &disco.base {
        Some(b) => match m.disco(b).filter(|b| b.base.is_none()) {
            Some(b) => Some(&b.archivo),
            None => return false,
        },
        None => None,
    };
    [&m.base, &m.datos, &disco.archivo]
        .into_iter()
        .chain(base)
        .all(|a| {
            std::fs::symlink_metadata(carpeta.join(&a.archivo))
                .is_ok_and(|x| x.is_file() && x.len() == a.bytes)
        })
}

impl PortalSolo {
    pub(super) fn copias_por_escritorio(&self) -> Res<Respuesta> {
        let (aj, hechas, prefijo, escritorios) = {
            let e = self.estado()?;
            let bd = &e.bd.0;
            let escritorios = sesion::consultas::filas(
                bd,
                "SELECT e.id,e.nombre,e.volumen,p.usuario,p.nombre AS dueno_nombre FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.estado NOT IN('creando','borrando') ORDER BY p.usuario,e.nombre,e.id",
                [],
            )?;
            (
                ajustes(bd)?,
                ajuste(bd, "copias_comprobadas")?,
                e.motor.prefijo().to_owned(),
                escritorios,
            )
        };
        let mirar = || -> Res<HashMap<String, Value>> {
            let mut hay = HashMap::new();
            // De la más nueva a la más vieja: la primera que sirve es la última buena.
            for d in formato::todas(&self.copias.carpeta(&aj)?)? {
                if hay.len() == escritorios.len() {
                    break;
                }
                let n = formato::nombre(&d);
                if hechas[&n]["mal"].as_u64().is_some_and(|x| x > 0) {
                    continue;
                }
                let Ok(m) = Manifiesto::leer(&d) else {
                    continue;
                };
                if m.prefijo != prefijo {
                    continue;
                }
                for x in &escritorios {
                    let (Some(id), Some(volumen)) = (x["id"].as_str(), x["volumen"].as_str())
                    else {
                        continue;
                    };
                    if !hay.contains_key(id)
                        && m.escritorios
                            .iter()
                            .any(|e| e.id == id && e.volumen == volumen)
                        && recuperable(&d, &m, volumen)
                    {
                        let comprobada = hechas[&n]["mal"] == 0;
                        hay.insert(
                            id.to_owned(),
                            json!({"copia":n,"cuando":m.cuando,"comprobada":comprobada}),
                        );
                    }
                }
            }
            Ok(hay)
        };
        let (hay, mal) = match mirar() {
            Ok(h) => (h, String::new()),
            Err(Fallo::Interno(_)) => (
                HashMap::new(),
                "No se puede usar la carpeta de copias.".into(),
            ),
            Err(e) => (HashMap::new(), e.to_string()),
        };
        // Sin poder mirar la carpeta no se dice de nadie que no tiene copia.
        let mut lista = if mal.is_empty() {
            escritorios
                .iter()
                .map(|x| {
                    let c = x["id"].as_str().and_then(|i| hay.get(i));
                    let de = |k: &str| c.map_or(Value::Null, |c| c[k].clone());
                    json!({"id":x["id"],"nombre":x["nombre"],"usuario":x["usuario"],"dueno_nombre":x["dueno_nombre"],"copia":de("copia"),"cuando":de("cuando"),"comprobada":de("comprobada")})
                })
                .collect::<Vec<_>>()
        } else {
            Vec::new()
        };
        // Primero quien no tiene ninguna y luego quien la tiene más vieja.
        lista.sort_by(|a, b| {
            let cuando = |x: &Value| x["cuando"].as_f64().unwrap_or(f64::MIN);
            cuando(a).total_cmp(&cuando(b))
        });
        Ok(ver(json!({"escritorios":lista,"mal":mal})))
    }
}
