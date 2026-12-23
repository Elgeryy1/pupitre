//! El camino hasta la máquina. Es la costura con el motor: el destino lo calcula siempre el servidor.
//!
//! HUECO: falta libvirt. El motor de pruebas no tiene máquinas, así que se usa lo que alguien haya dejado en la copia:
//! · `agentes/<uuid>`: el enchufe de su agente, el mismo que usa el reparto de tareas. Con libvirt, virDomainQemuAgentCommand.
//! · `pasos/<uuid>`: `{"10022": puerto, "3389": puerto}`, puertos de 127.0.0.1 que hacen de los de la máquina. Con libvirt,
//!   `hostfwd_add rdp tcp:127.0.0.1:P-:N` antes y `hostfwd_remove` al soltar el [`Paso`], y la tarjeta cerrada al definir el dominio.
use super::*;
use pupitre::tunel::{Escritorio, Motor, Paso, Problema};
use std::io;

pub(super) struct Camino {
    pasos: PathBuf,
    agentes: PathBuf,
}
impl Camino {
    pub fn nuevo(datos: &Path) -> Self {
        Self {
            pasos: datos.join("pasos"),
            agentes: datos.join("agentes"),
        }
    }
    fn puerto(&self, uuid: &str, dentro: u16) -> Result<u16, Problema> {
        let apagado = Problema("El escritorio está apagado.", 409);
        if uuid.is_empty() || !uuid.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-') {
            return Err(apagado);
        }
        let Ok(texto) = std::fs::read(self.pasos.join(uuid)) else {
            return Err(apagado);
        };
        serde_json::from_slice::<HashMap<String, u16>>(&texto)
            .ok()
            .and_then(|m| m.get(&dentro.to_string()).copied())
            .filter(|p| *p != 0)
            .ok_or(Problema(
                "Para el escritorio y vuelve a iniciarlo para poder abrirlo así.",
                409,
            ))
    }
}

impl Motor for Camino {
    /// Ejecuta en la máquina y devuelve lo que escribe, o nada si no acaba a tiempo. No es de fiar.
    fn orden(
        &self,
        uuid: &str,
        programa: &str,
        args: &[String],
        espera: u64,
    ) -> io::Result<Option<Vec<u8>>> {
        use base64ct::{Base64, Encoding};
        let mudo = || io::Error::other("el agente no contesta");
        let fin = Instant::now() + Duration::from_secs(espera);
        let mut canal = invitado::abrir(&self.agentes, uuid).map_err(|_| mudo())?;
        let mut pedir = |orden: &str, datos: Value| -> io::Result<Value> {
            let texto = json!({"execute":orden,"arguments":datos}).to_string();
            let hasta = Instant::now() + Duration::from_secs(5);
            let d = canal.pedir(&texto, hasta, &|| true).map_err(|_| mudo())?;
            let mut v: Value = serde_json::from_slice(&d).map_err(|_| mudo())?;
            Ok(v["return"].take())
        };
        let pid = pedir(
            "guest-exec",
            json!({"path":programa,"arg":args,"capture-output":true}),
        )?["pid"]
            .as_i64()
            .ok_or_else(mudo)?;
        while Instant::now() < fin {
            let r = pedir("guest-exec-status", json!({"pid":pid}))?;
            if r["exited"] == true {
                let mut d = Base64::decode_vec(r["out-data"].as_str().unwrap_or_default())
                    .map_err(|_| mudo())?;
                d.truncate(4096);
                return Ok(Some(d));
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        Ok(None)
    }

    async fn paso_local(&self, e: &Escritorio, puerto: u16) -> Result<Paso, Problema> {
        Ok(Paso::nuevo(self.puerto(&e.uuid, puerto)?, || ()))
    }
}

#[test]
fn el_destino_no_sale_de_la_carpeta() -> io::Result<()> {
    let t = tempfile::tempdir()?;
    let c = Camino::nuevo(t.path());
    std::fs::create_dir(t.path().join("pasos"))?;
    std::fs::write(t.path().join("fuera"), r#"{"3389":22}"#)?;
    std::fs::write(t.path().join("pasos/a-1"), r#"{"3389":4000,"22":0}"#)?;
    std::fs::write(t.path().join("pasos/b"), r#"{"3389":"10.0.0.1:22"}"#)?;
    assert_eq!(c.puerto("a-1", 3389), Ok(4000));
    for (uuid, dentro) in [
        ("../fuera", 3389),
        ("", 3389),
        ("no", 3389),
        ("a-1", 22),
        ("a-1", 80),
        ("b", 3389),
    ] {
        assert_eq!(c.puerto(uuid, dentro).map_err(|p| p.1), Err(409), "{uuid}");
    }
    Ok(())
}
