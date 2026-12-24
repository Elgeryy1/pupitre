//! Lo que solo se le hace a un Windows: la tecla del CD, la marca que deja la preparación y quitarle la identidad.
use super::maquinas::{Maquinas, Res};
use crate::solo::invitado::{self, Falla};
use serde_json::{Value, json};

const F9: u32 = 67;
const MARCA: &str = "C:/ProgramData/Pupitre/preparado.json";
const GENERALIZAR: &str = include_str!("../../../../../vdi/windows/generalizar.ps1");
const CIFRADO: &str = "El disco de este Windows está cifrado con BitLocker y sus copias pedirían la clave de recuperación. Quítalo en «Cifrado de dispositivo» o «Administrar BitLocker» y espera a que termine.";
const A_MEDIAS: &str = "Windows tiene una actualización a medias. Reinícialo, deja que termine y vuelve a guardar la plantilla.";
const SYSPREP: &str = r"Windows no ha podido prepararse para copiarse (sysprep). Reinícialo y vuelve a probar. El detalle está en C:\Windows\System32\Sysprep\Panther\setupact.log.";
const NO_CONTESTA: &str =
    "Este Windows no contesta. Comprueba que está preparado y que ha terminado de arrancar.";

/// Lo que ha dejado escrito el CD de preparación al terminar, ya revisado.
#[derive(Debug, PartialEq)]
pub struct Marca {
    pub disco: bool,
    pub remoto: bool,
    pub cifrado: bool,
    pub usuario: String,
}

/// Lo que dice el invitado no es de fiar.
pub(super) fn leida(dato: &[u8]) -> Option<Marca> {
    let dato = dato.strip_prefix(b"\xef\xbb\xbf").unwrap_or(dato);
    let x: Value = serde_json::from_slice(dato).ok()?;
    if x["version"] != 1 {
        return None;
    }
    let vale = |u: &&str| {
        (1..=20).contains(&u.chars().count())
            && u.chars().all(|c| c.is_alphanumeric() || "_. -".contains(c))
    };
    Some(Marca {
        disco: x["disco"] == true,
        remoto: x["remoto"] == true,
        cifrado: x["cifrado"] == "quitando",
        usuario: x["usuario"]
            .as_str()
            .filter(vale)
            .unwrap_or_default()
            .into(),
    })
}

/// Solo al compilar para desarrollo: el libvirt de pruebas no tiene agente. El archivo dice qué contesta cada escritorio.
pub(super) fn fingido(uuid: &str) -> Option<Value> {
    let ruta = std::env::var_os("VDI_PRUEBA_AGENTE_WINDOWS").filter(|_| cfg!(debug_assertions))?;
    let todo: Value = std::fs::read(ruta)
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default();
    Some(todo[uuid].clone())
}

impl Maquinas {
    /// F9 vale para «pulse una tecla para arrancar desde el CD» y no hace nada en ninguna pantalla de después.
    pub fn tecla(&self, uuid: &str) -> Res<()> {
        #[cfg(debug_assertions)]
        if let Some(ruta) = std::env::var_os("VDI_PRUEBA_AGENTE_WINDOWS") {
            use std::io::Write;
            let mut ruta = ruta;
            ruta.push(".teclas");
            let mut f = std::fs::File::options()
                .create(true)
                .append(true)
                .open(ruta)?;
            writeln!(f, "{uuid}")?;
        }
        self.propia(uuid)?.map_or(Ok(()), |d| d.tecla(F9, 60))
    }
    /// Ante cualquier fallo, nada.
    pub fn marca(&self, uuid: &str) -> Option<Marca> {
        if let Some(x) = fingido(uuid) {
            return leida(x["marca"].to_string().as_bytes());
        }
        let d = self.propia(uuid).ok()??;
        let ga = |orden: &str, datos: Value| -> Option<Value> {
            let r = d.agente(&json!({"execute":orden,"arguments":datos}).to_string(), 3);
            let mut r: Value = serde_json::from_str(&r.ok()?).ok()?;
            Some(r.get_mut("return")?.take())
        };
        let h = ga("guest-file-open", json!({"path":MARCA,"mode":"rb"}))?;
        let leido = ga("guest-file-read", json!({"handle":h,"count":4096}));
        // Se cierra pase lo que pase.
        ga("guest-file-close", json!({"handle":h}))?;
        leida(&invitado::de_base64(leido?["buf-b64"].as_str()?)?)
    }
    /// Sysprep: quita la identidad (SID, nombre de equipo, certificado de Escritorio remoto). Al volver hay que apagarlo; cada copia se
    /// pone a punto sola la primera vez que arranca, y este mismo escritorio también.
    pub fn generalizar(&self, uuid: &str) -> Res<()> {
        let texto = match invitado::powershell(self.canal(uuid), GENERALIZAR, 1200.) {
            Ok((0, _)) => return Ok(()),
            Ok((10, _)) => CIFRADO,
            Ok((11, _)) => A_MEDIAS,
            Ok(_) => SYSPREP,
            Err(Falla::Mudo(_)) => NO_CONTESTA,
            Err(Falla::Problema(t)) => return Err(t.into()),
            Err(Falla::Cancelado) => NO_CONTESTA,
            Err(Falla::Interno(e)) => return Err(e),
        };
        Err(texto.into())
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn la_marca_no_es_de_fiar() {
        let m = leida(
            "\u{feff}{\"version\":1,\"disco\":true,\"remoto\":1,\"usuario\":\"Profe Ñ.\"}"
                .as_bytes(),
        );
        assert_eq!(
            m,
            Some(Marca {
                disco: true,
                remoto: false,
                cifrado: false,
                usuario: "Profe Ñ.".into()
            })
        );
        for u in ["a;b", "con\\barra", &"x".repeat(21)] {
            let x = json!({"version":1,"usuario":u}).to_string();
            assert!(leida(x.as_bytes()).is_some_and(|m| m.usuario.is_empty()));
        }
        for mala in ["", "[]", "{\"version\":2}", "{\"disco\":true}", "no"] {
            assert!(leida(mala.as_bytes()).is_none(), "{mala}");
        }
    }
}
