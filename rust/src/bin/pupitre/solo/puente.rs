//! Por dónde se llega a la máquina de un escritorio: su pantalla, su agente y sus puertos. Nunca con la base ni el estado cogidos.
//! El motor simulado no tiene máquinas: vale lo que alguien haya dejado en los datos de la copia.
//! · `pantallas/<uuid>`: el enchufe de su pantalla. Con «-spice» o «-rdp» detrás, los de los programas de escritorio.
//! · `agentes/<uuid>`: el enchufe de su agente, el mismo para tareas, órdenes y entradas.
//! · `pasos/<uuid>`: `{"10022": puerto, "3389": puerto}`, puertos de 127.0.0.1 que hacen de los de la máquina.
use super::*;
use crate::motor::real::{Falta, Maquinas};
use pupitre::tunel::{Paso, Problema};
use std::{
    collections::HashMap, io, os::fd::OwnedFd, os::unix::net::UnixStream, path::PathBuf, sync::Arc,
};

#[derive(Clone)]
pub(super) enum Puente {
    Prueba(PathBuf),
    Real(Maquinas),
    /// Lo de siempre para el principal; lo de los demás servidores, por su enlace.
    Varios(Box<Puente>, Arc<nodos::Red>),
}
/// Lo que gasta una máquina: el tiempo de procesador acumulado (ns) y sus procesadores, o ya el tanto por ciento.
#[derive(Default)]
pub(super) struct Consumo {
    pub tiempo: Option<(u64, u32)>,
    pub cpu: Option<f64>,
    pub ram: Option<f64>,
}
fn vale(uuid: &str) -> bool {
    !uuid.is_empty() && uuid.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}
impl Puente {
    pub fn nuevo(motor: &Central, datos: &Path) -> Self {
        let aqui = match motor.real() {
            Some(r) => Self::Real(r.kvm.maquinas().clone()),
            None => Self::Prueba(datos.into()),
        };
        match motor.red() {
            Some(red) => Self::Varios(Box::new(aqui), red.clone()),
            None => aqui,
        }
    }
    pub fn red(&self) -> Option<&Arc<nodos::Red>> {
        match self {
            Self::Varios(_, red) => Some(red),
            _ => None,
        }
    }
    /// Si la máquina está en otro servidor: nada suyo se busca en este.
    pub fn de_fuera(&self, uuid: &str) -> bool {
        self.red().is_some_and(|r| r.nodo(uuid).is_some())
    }
    pub fn real(&self) -> Option<&Maquinas> {
        match self {
            Self::Real(m) => Some(m),
            Self::Prueba(_) => None,
            Self::Varios(aqui, _) => aqui.real(),
        }
    }

    /// Una conexión con una pantalla de la máquina, o por qué no se puede. De la normal basta con saber que está; de lo demás se dice
    /// qué falta. `tipo`: vacío para la normal, o con qué acaba el nombre de las otras.
    pub fn grafico(
        &self,
        uuid: &str,
        vivo: Option<bool>,
        tipo: &str,
    ) -> io::Result<Result<OwnedFd, &'static str>> {
        if let Self::Varios(aqui, red) = self {
            if red.nodo(uuid).is_none() {
                return aqui.grafico(uuid, vivo, tipo);
            }
            // De un nodo solo llega la pantalla normal.
            if !tipo.is_empty() {
                return Err(io::ErrorKind::Unsupported.into());
            }
            if vivo == Some(false) {
                return Ok(Err(Falta::Apagado.texto()));
            }
            return red
                .pantalla(uuid)
                .unwrap_or_else(|| Ok(Err(Falta::Apagado.texto())));
        }
        if vivo == Some(false) {
            return Ok(Err(Falta::Apagado.texto()));
        }
        let datos = match self {
            Self::Real(m) => {
                let tipo = match tipo {
                    "" => None,
                    "-spice" => Some("spice"),
                    _ => return Err(io::ErrorKind::Unsupported.into()),
                };
                let r = m.grafico(uuid, tipo).map_err(io::Error::other)?;
                return Ok(r.map_err(Falta::texto));
            }
            Self::Prueba(d) => d,
            Self::Varios(..) => return Err(io::ErrorKind::Unsupported.into()),
        };
        let falta = if vivo.is_none() {
            Falta::Apagado
        } else {
            Falta::Aparato
        };
        if !vale(uuid) {
            return Ok(Err(falta.texto()));
        }
        match UnixStream::connect(datos.join("pantallas").join(format!("{uuid}{tipo}"))) {
            Ok(s) => Ok(Ok(s.into())),
            Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(Err(falta.texto())),
            Err(e) => Err(e),
        }
    }

    /// Si hay agentes con los que hablar.
    pub fn hay_agentes(&self) -> bool {
        match self {
            Self::Real(_) => true,
            Self::Prueba(d) => d.join("agentes").is_dir(),
            Self::Varios(aqui, red) => aqui.hay_agentes() || red.hay(),
        }
    }
    pub fn agente(&self, uuid: &str) -> invitado::Res<Box<dyn invitado::Canal>> {
        match self {
            Self::Varios(aqui, red) => red.agente(uuid).unwrap_or_else(|| aqui.agente(uuid)),
            Self::Real(m) => Ok(m.canal(uuid)),
            Self::Prueba(d) if vale(uuid) => Ok(invitado::enchufe(d.join("agentes").join(uuid))),
            Self::Prueba(_) => Err(invitado::Falla::Mudo("El escritorio no responde.")),
        }
    }

    /// Cuánto gasta la máquina. Nada si no está encendida; si no se sabe, sin cifras.
    pub fn consumo(&self, uuid: &str) -> Option<Consumo> {
        match self {
            // De otro servidor no llegan cifras.
            Self::Varios(aqui, red) => match red.nodo(uuid) {
                Some(_) => Some(Consumo::default()),
                None => aqui.consumo(uuid),
            },
            Self::Real(m) => match m.consumo(uuid) {
                Ok(x) => x.map(|x| Consumo {
                    tiempo: Some((x.ns, x.cpus)),
                    cpu: None,
                    ram: x.ram,
                }),
                Err(_) => Some(Consumo::default()),
            },
            Self::Prueba(d) => {
                let x = vale(uuid).then(|| std::fs::read(d.join("uso").join(uuid)).ok());
                let x = x.flatten();
                let x = x.and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok());
                let x = x.unwrap_or_default();
                (x["apagado"] != true).then(|| Consumo {
                    tiempo: None,
                    cpu: x["cpu"].as_f64(),
                    ram: x["ram"].as_f64(),
                })
            }
        }
    }

    /// Mientras se tenga, un puerto de 127.0.0.1 lleva a ese puerto de la máquina.
    pub async fn paso(&self, uuid: &str, dentro: u16) -> Result<Paso, Problema> {
        let aqui = match self {
            Self::Varios(aqui, red) if red.nodo(uuid).is_none() => aqui,
            Self::Varios(..) => return Err(Problema(nodos::AUN_NO, 409)),
            x => x,
        };
        let m = match aqui {
            Self::Prueba(d) => return Ok(Paso::nuevo(puerto(d, uuid, dentro)?, || ())),
            Self::Real(m) => m.clone(),
            Self::Varios(..) => return Err(Problema("El portal ha fallado.", 500)),
        };
        let uuid = uuid.to_owned();
        // Si quien lo pide se va, el paso se suelta en cuanto esté.
        match tokio::task::spawn_blocking(move || m.paso(&uuid, dentro)).await {
            Ok(Ok(r)) => r.map_err(|f| Problema(f.texto(), 409)),
            Ok(Err(e)) => {
                eprintln!("No se ha podido abrir un paso hasta un escritorio: {e}");
                Err(Problema(
                    "El escritorio no contesta. Espera un momento.",
                    504,
                ))
            }
            Err(_) => Err(Problema("El portal ha fallado.", 500)),
        }
    }
}
fn puerto(datos: &Path, uuid: &str, dentro: u16) -> Result<u16, Problema> {
    let mal = |f: Falta| Problema(f.texto(), 409);
    let texto = vale(uuid).then(|| datos.join("pasos").join(uuid));
    let texto = texto.and_then(|r| std::fs::read(r).ok());
    serde_json::from_slice::<HashMap<String, u16>>(&texto.ok_or(mal(Falta::Apagado))?)
        .ok()
        .and_then(|m| m.get(&dentro.to_string()).copied())
        .filter(|p| *p != 0)
        .ok_or(mal(Falta::Aparato))
}

#[test]
fn el_destino_no_sale_de_la_carpeta() -> io::Result<()> {
    let t = tempfile::tempdir()?;
    std::fs::create_dir(t.path().join("pasos"))?;
    std::fs::write(t.path().join("fuera"), r#"{"3389":22}"#)?;
    std::fs::write(t.path().join("pasos/a-1"), r#"{"3389":4000,"22":0}"#)?;
    std::fs::write(t.path().join("pasos/b"), r#"{"3389":"10.0.0.1:22"}"#)?;
    let puerto = |uuid: &str, dentro| puerto(t.path(), uuid, dentro);
    assert_eq!(puerto("a-1", 3389), Ok(4000));
    for (uuid, dentro) in [
        ("../fuera", 3389),
        ("", 3389),
        ("no", 3389),
        ("a-1", 22),
        ("a-1", 80),
        ("b", 3389),
    ] {
        assert_eq!(puerto(uuid, dentro).map_err(|p| p.1), Err(409), "{uuid}");
    }
    let p = Puente::Prueba(t.path().into());
    assert!(p.agente("../fuera").is_err() && p.grafico("../fuera", None, "")?.is_err());
    Ok(())
}
