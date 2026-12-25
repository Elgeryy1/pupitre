use super::*;
use russh::server::{self, Auth, VerifiedPublicKey};
use std::process::Command;
use std::sync::{
    Mutex as Cerrojo,
    atomic::{AtomicUsize, Ordering::SeqCst},
};
use tokio::net::TcpListener;

#[test]
fn puertos_del_escritorio() {
    for d in [
        b"".as_slice(),
        b"cualquier cosa\n",
        &[255; 100],
        b"*:0\n*:99999\n*:-1\n*:8000;ls\n",
        &[&[b'a'; 90][..], b":80"].concat(),
    ] {
        assert!(puertos(d).is_empty());
    }
    assert_eq!(
        puertos(b"0.0.0.0:22\n[::]:22\n127.0.0.1:8000\n*:10022\n127.0.0.53%lo:53\n"),
        [22, 53, 8000]
    );
    let lista: String = (1..9000).rev().map(|n| format!("*:{n}\n")).collect();
    assert_eq!(puertos(lista.as_bytes()), (1..=60).collect::<Vec<_>>());
}

#[test]
fn comprobar_python() -> io::Result<()> {
    // Solo se carga la función pura. El motor y el servidor SSH no se ejecutan.
    let p=Command::new("python3").current_dir("..").args(["-B","-c",r#"
import ast,json,pathlib,re,random
arbol=ast.parse(pathlib.Path("vdi/tunel.py").read_text())
for nodo in arbol.body:
    if isinstance(nodo,ast.Assign) and getattr(nodo.targets[0],"id","")=="ARRANQUE":
        assert ast.literal_eval(nodo.value)==pathlib.Path("rust/src/tunel/arranque.sh").read_text()
    if isinstance(nodo,ast.FunctionDef) and nodo.name=="puertos":
        exec(compile(ast.Module(body=[nodo],type_ignores=[]),"tunel.py","exec"))
PUERTO=10022
r=random.Random(22)
datos=[r.randbytes(r.randrange(80))+b':'+str(r.randrange(70000)).encode()+b'\n*:8080' for _ in range(300)]
print(json.dumps([(list(d),puertos(d)) for d in datos]))
"#]).output()?;
    assert!(p.status.success());
    let casos: Vec<(Vec<u8>, Vec<u16>)> = serde_json::from_slice(&p.stdout)?;
    assert_eq!(casos.len(), 300);
    for (d, r) in casos {
        assert_eq!(puertos(&d), r);
    }
    Ok(())
}

#[test]
fn respuestas_rotas() {
    for d in [
        b"".as_slice(),
        b"ok ana ssh-ed25519 aa",
        b"ok a;ls ssh-ed25519 x",
        b"ok root ssh-rsa AAAA",
        b"ok usu\nfalta",
        b"nadie",
        b"tarjeta",
        b"direccion",
        b"arranque",
    ] {
        assert_eq!(respuesta(d).unwrap_err().1, 409);
    }
}

struct Servidor(PublicKey);
impl server::Handler for Servidor {
    type Error = russh::Error;

    async fn auth_publickey(
        &mut self,
        usuario: &str,
        clave: VerifiedPublicKey<'_>,
    ) -> Result<Auth, Self::Error> {
        Ok(
            if usuario == "ana" && self.0.key_data() == clave.public_key.key_data() {
                Auth::Accept
            } else {
                Auth::reject()
            },
        )
    }
}

struct Simulado {
    host: PrivateKey,
    cliente: Cerrojo<Option<PublicKey>>,
    equivocado: bool,
    abiertos: Arc<AtomicUsize>,
    veces: AtomicUsize,
}

fn clave() -> PrivateKey {
    PrivateKey::random(&mut rand::rng(), Algorithm::Ed25519).unwrap()
}

fn motor(equivocado: bool) -> Arc<Simulado> {
    Arc::new(Simulado {
        host: clave(),
        cliente: Cerrojo::new(None),
        equivocado,
        abiertos: Arc::default(),
        veces: AtomicUsize::new(0),
    })
}

fn escritorio() -> Escritorio {
    Escritorio {
        id: "e".into(),
        uuid: "u".into(),
        generacion: 1,
        encendido: Some(2.),
        so: "linux".into(),
    }
}

impl Motor for Simulado {
    fn orden(
        &self,
        uuid: &str,
        programa: &str,
        args: &[String],
        entrada: &str,
        espera: u64,
    ) -> io::Result<Option<Vec<u8>>> {
        // En los argumentos, que quedan apuntados en la máquina, ni el guion ni sus datos.
        assert_eq!((uuid, programa), ("u", "/bin/sh"));
        assert_eq!(args, ["-c", guiones::LEE, "pupitre"]);
        let (datos, guion) = entrada.split_once('\n').ok_or(io::ErrorKind::InvalidData)?;
        if guion == ESCUCHAN {
            assert_eq!(datos, "set --");
            assert_eq!(espera, 8);
            return Ok(Some(b"127.0.0.1:8000\n*:10022".to_vec()));
        }
        // ARRANQUE lleva saltos de línea: los datos acaban donde empieza.
        let datos = entrada
            .strip_suffix(ARRANQUE)
            .and_then(|d| d.strip_prefix("set -- '"))
            .and_then(|d| d.strip_suffix("' '10022'\n"))
            .ok_or(io::ErrorKind::InvalidData)?;
        assert_eq!(espera, 25);
        self.veces.fetch_add(1, SeqCst);
        let publica = PublicKey::from_openssh(datos).map_err(io::Error::other)?;
        *self.cliente.lock().unwrap() = Some(publica);
        Ok(Some(
            format!(
                "aviso\nok ana {}\n",
                self.host.public_key().to_openssh().unwrap()
            )
            .into_bytes(),
        ))
    }

    async fn paso_local(&self, _: &Escritorio, puerto: u16) -> Result<Paso, Problema> {
        assert_eq!(puerto, 10022);
        let llave = if self.equivocado {
            clave()
        } else {
            self.host.clone()
        };
        let mut config = server::Config::default();
        config.keys.push(llave);
        config.auth_rejection_time = Duration::from_millis(5);
        let escucha = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let local = escucha.local_addr().unwrap().port();
        let cliente = self.cliente.lock().unwrap().take().unwrap();
        tokio::spawn(async move {
            let (socket, _) = escucha.accept().await.unwrap();
            drop(escucha);
            if let Ok(sesion) =
                server::run_stream(Arc::new(config), socket, Servidor(cliente)).await
            {
                let _ = sesion.await;
            }
        });
        let cuenta = self.abiertos.clone();
        cuenta.fetch_add(1, SeqCst);
        Ok(Paso::nuevo(local, move || {
            cuenta.fetch_sub(1, SeqCst);
        }))
    }
}

#[tokio::test]
async fn una_conexion_por_arranque() -> Result<(), Problema> {
    let m = motor(false);
    let t = Tuneles::nuevos(m.clone());
    let mut e = escritorio();
    assert_eq!(t.puertos(&e).await?, [8000]);
    let (a, b) = tokio::join!(t.conectar(&e), t.conectar(&e));
    let a = a?;
    assert!(Arc::ptr_eq(&a, &b?));
    assert_eq!(m.veces.load(SeqCst), 1);
    assert_eq!(m.abiertos.load(SeqCst), 0);
    e.generacion += 1;
    let c = t.conectar(&e).await?;
    assert!(!Arc::ptr_eq(&a, &c));
    let entrada = t.entradas.lock().await["e"].clone();
    entrada.lock().await.as_mut().unwrap().usado = Instant::now() - Duration::from_secs(601);
    t.repasar(&HashSet::from(["e".to_string()])).await;
    assert!(entrada.lock().await.is_some());
    t.repasar(&HashSet::new()).await;
    assert!(entrada.lock().await.is_none());
    t.conectar(&e).await?;
    t.cerrar("e").await;
    assert!(entrada.lock().await.is_none());
    t.olvidar("e").await;
    assert!(t.entradas.lock().await.is_empty());
    Ok(())
}

#[tokio::test]
async fn servidor_distinto_y_windows() {
    let m = motor(true);
    let t = Tuneles::nuevos(m.clone());
    let mut e = escritorio();
    assert!(matches!(t.conectar(&e).await, Err(Problema(FALLO, 409))));
    assert_eq!(m.abiertos.load(SeqCst), 0);
    e.so = "win11".into();
    assert!(matches!(t.conectar(&e).await, Err(Problema(_, 409))));
    assert_eq!(m.veces.load(SeqCst), 1);
}
