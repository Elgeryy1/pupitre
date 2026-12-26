//! El camino hasta la máquina para las entradas. El destino lo calcula siempre el servidor; por dónde se llega lo sabe [`Puente`].
use super::*;
use puente::Puente;
use pupitre::tunel::{Escritorio, Motor, PUERTO, Paso, Problema};
use std::io;

pub(super) struct Camino(pub Puente);

impl Motor for Camino {
    /// Ejecuta en la máquina y devuelve lo que escribe, o nada si no acaba a tiempo. No es de fiar.
    fn orden(
        &self,
        uuid: &str,
        programa: &str,
        args: &[String],
        entrada: &str,
        espera: u64,
    ) -> io::Result<Option<Vec<u8>>> {
        use base64ct::{Base64, Encoding};
        let espera = Duration::from_secs(espera);
        if let Some(m) = self.0.real().filter(|_| !self.0.de_fuera(uuid)) {
            let args: Vec<_> = args.iter().map(String::as_str).collect();
            let r = m.orden_con_entrada(uuid, programa, &args, Some(entrada), espera);
            return Ok(r.map_err(io::Error::other)?.map(|(_, sale)| sale));
        }
        let mudo = || io::Error::other("el agente no contesta");
        let fin = Instant::now() + espera;
        let mut canal = self.0.agente(uuid).map_err(|_| mudo())?;
        let mut pedir = |orden: &str, datos: Value| -> io::Result<Value> {
            let texto = json!({"execute":orden,"arguments":datos}).to_string();
            let hasta = Instant::now() + Duration::from_secs(5);
            let d = canal.pedir(&texto, hasta, &|| true).map_err(|_| mudo())?;
            let mut v: Value = serde_json::from_slice(&d).map_err(|_| mudo())?;
            Ok(v["return"].take())
        };
        let entrada = Base64::encode_string(entrada.as_bytes());
        let pid = pedir(
            "guest-exec",
            json!({"path":programa,"arg":args,"input-data":entrada,"capture-output":true}),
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
        // A otro servidor solo se llega al SSH, por donde van también las webs.
        match self.0.red() {
            Some(red) if puerto == PUERTO && self.0.de_fuera(&e.uuid) => red.paso(&e.uuid).await,
            _ => self.0.paso(&e.uuid, puerto).await,
        }
    }
}

#[test]
fn con_libvirt() -> Result<(), Error> {
    use crate::motor::pruebas::{de_mentira, tres};
    let bien = |v: Value| json!({"bien":json!({"return":v}).to_string()});
    let sale = json!({"exited":true,"exitcode":0,"out-data":"aG9sYQ=="});
    let mudo = json!({"mal":[86,"el agente no contesta"]});
    let fallos = json!({"agente":[bien(json!({"pid":7})), bien(sale), mudo, bien(json!([]))]});
    let (f, m) = de_mentira(tres(json!({})), fallos)?;
    let c = Camino(Puente::Real(m));
    let orden = |u: &str| {
        let args = ["-c".into(), pupitre::guiones::LEE.into()];
        c.orden(u, "/bin/sh", &args, "ss", 5)
    };
    assert_eq!(orden("a")?.as_deref(), Some(&b"hola"[..]));
    // Mudo o con una respuesta que no vale, falla: se puede reintentar. Parado, no hay nada que contestar.
    assert!(orden("a").is_err() && orden("a").is_err());
    assert_eq!(orden("nada")?, None);
    assert!(orden("c").is_err(), "la máquina es ajena");
    let hilo = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    let e = |uuid: &str| Escritorio {
        id: "e".into(),
        uuid: uuid.into(),
        generacion: 1,
        encendido: None,
        so: String::new(),
    };
    hilo.block_on(async {
        assert!(c.paso_local(&e("a"), 10022).await.is_ok());
        let codigo = async |u| c.paso_local(&e(u), 22).await.err().map(|p| p.1);
        assert_eq!(codigo("nada").await, Some(409));
        assert_eq!(codigo("c").await, Some(504));
        // Quien lo pedía se va antes de tenerlo: se abre y se quita.
        f.poner(tres(json!({"tarda":60})), json!({}));
        let a = e("a");
        let plazo = tokio::time::timeout(Duration::from_millis(15), c.paso_local(&a, 22));
        assert!(plazo.await.is_err());
        let inicio = Instant::now();
        while f.diario("monitor").len() < 2 {
            assert!(inicio.elapsed() < Duration::from_secs(8));
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
        let quita = f.diario("monitor")[1][1].to_string();
        assert!(quita.contains("hostfwd_remove"), "{quita}");
    });
    Ok(())
}
