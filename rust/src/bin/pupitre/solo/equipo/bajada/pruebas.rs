//! Descarga completa con un servidor https de verdad en esta máquina.
use super::*;
use std::{net::IpAddr, process::Command, sync::Mutex as Cerrojo};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio_rustls::{
    TlsAcceptor,
    rustls::{
        RootCertStore, ServerConfig,
        pki_types::{CertificateDer, PrivateKeyDer, pem::PemObject},
    },
};

fn iso() -> Vec<u8> {
    let mut v = vec![0; 32769];
    v.extend(b"CD001");
    v.extend([1; 60000]);
    v
}

type Pedidos = Arc<Cerrojo<Vec<String>>>;

async fn responder(
    mut s: impl AsyncReadExt + AsyncWriteExt + Unpin,
    vistos: Pedidos,
) -> Result<(), Error> {
    let mut b = Vec::new();
    while !b.ends_with(b"\r\n\r\n") {
        b.push(s.read_u8().await?);
    }
    let pide = String::from_utf8(b)?.to_ascii_lowercase();
    let ruta = pide.split(' ').nth(1).unwrap_or("").to_owned();
    let desde = pide
        .split_once("range: bytes=")
        .and_then(|x| x.1.split('-').next()?.parse::<usize>().ok());
    vistos
        .lock()
        .map_err(|_| "vistos")?
        .push(format!("{ruta} {}", desde.unwrap_or(0)));
    let (iso, n) = (iso(), iso().len());
    let lleva = |sitio: &str| {
        format!("HTTP/1.1 302 Found\r\nLocation: {sitio}\r\nContent-Length: 0\r\n\r\n")
    };
    let entero = |extra: &str| format!("HTTP/1.1 200 OK\r\nContent-Length: {n}\r\n{extra}\r\n");
    let (cabeza, cuerpo): (String, &[u8]) = match (ruta.as_str(), desde) {
        ("/salta", _) => (lleva("/bueno.iso"), b""),
        ("/dentro", _) => (lleva("https://192.168.1.1/"), b""),
        ("/llano", _) => (lleva("http://localhost/a.iso"), b""),
        ("/puerto", _) => (lleva("https://localhost:22/a.iso"), b""),
        ("/vueltas", _) => (lleva("/vueltas"), b""),
        ("/bueno.iso", _) => (entero(""), &iso),
        ("/no.iso", _) => (entero(""), &[b'<'; 92774]),
        ("/apretado.iso", _) => (entero("Content-Encoding: gzip\r\n"), &iso),
        ("/sinlargo.iso", _) => (
            "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n1\r\na\r\n0\r\n\r\n".into(),
            b"",
        ),
        ("/enorme.iso", _) => (
            "HTTP/1.1 200 OK\r\nContent-Length: 13958643712\r\n\r\n".into(),
            b"",
        ),
        ("/corta.iso", None) => (entero(""), &iso[..50000]),
        ("/corta.iso", Some(d)) => (
            format!(
                "HTTP/1.1 206 Partial Content\r\nContent-Length: {}\r\nContent-Range: bytes {d}-{}/{n}\r\n\r\n",
                n - d,
                n - 1
            ),
            &iso[d..],
        ),
        // Se corta antes de saber qué es: al seguir hay que juntar las dos partes.
        ("/pronto.iso", None) => (entero(""), &iso[..1000]),
        ("/pronto.iso", Some(d)) => (
            format!(
                "HTTP/1.1 206 Partial Content\r\nContent-Length: {}\r\nContent-Range: bytes {d}-{}/{n}\r\n\r\n",
                n - d,
                n - 1
            ),
            &iso[d..],
        ),
        ("/cambia.iso", None) => (entero(""), &iso[..50000]),
        ("/cambia.iso", Some(d)) => (
            format!(
                "HTTP/1.1 206 Partial Content\r\nContent-Length: 5\r\nContent-Range: bytes {d}-{}/{}\r\n\r\n",
                d + 4,
                d + 5
            ),
            b"xxxxx",
        ),
        ("/otrorango.iso", None) => (entero(""), &iso[..50000]),
        ("/otrorango.iso", Some(_)) => (
            format!(
                "HTTP/1.1 206 Partial Content\r\nContent-Length: 5\r\nContent-Range: bytes 0-4/{n}\r\n\r\n"
            ),
            b"xxxxx",
        ),
        ("/lenta.iso", None) => (entero(""), &iso[..50000]),
        _ => (
            "HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n".into(),
            b"",
        ),
    };
    s.write_all(cabeza.as_bytes()).await?;
    s.write_all(cuerpo).await?;
    s.flush().await?;
    if ruta == "/lenta.iso" {
        tokio::time::sleep(Duration::from_secs(60)).await;
    }
    s.shutdown().await?;
    Ok(())
}

async fn servidor(carpeta: &std::path::Path, vistos: Pedidos) -> Result<Salida, Error> {
    let (cert, clave) = (carpeta.join("c.pem"), carpeta.join("k.pem"));
    let hecho = Command::new("openssl")
        .args([
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
        ])
        .args([
            "-addext",
            "subjectAltName=DNS:localhost",
            "-addext",
            "basicConstraints=critical,CA:FALSE",
        ])
        .arg("-keyout")
        .arg(&clave)
        .arg("-out")
        .arg(&cert)
        .output()?;
    assert!(hecho.status.success());
    let c = CertificateDer::from_pem_file(&cert)?;
    let mut raices = RootCertStore::empty();
    raices.add(c.clone())?;
    let proveedor = pupitre::descarga::cifrado();
    let tls = ServerConfig::builder_with_provider(proveedor)
        .with_safe_default_protocol_versions()?
        .with_no_client_auth()
        .with_single_cert(vec![c], PrivateKeyDer::from_pem_file(&clave)?)?;
    let (escucha, tls) = (
        tokio::net::TcpListener::bind("127.0.0.1:0").await?,
        TlsAcceptor::from(Arc::new(tls)),
    );
    let puerto = escucha.local_addr()?.port();
    tokio::spawn(async move {
        while let Ok((s, _)) = escucha.accept().await {
            let (tls, vistos) = (tls.clone(), vistos.clone());
            tokio::spawn(async move {
                if let Ok(s) = tls.accept(s).await {
                    let _ = responder(s, vistos).await;
                }
            });
        }
    });
    let vale = |ip: IpAddr| ip.is_loopback() || pupitre::descarga::publica(ip);
    Salida::con(raices, puerto, vale).map_err(|_| "Sin salida".into())
}

fn apuntar(p: &Arc<PortalSolo>, ruta: &str) -> Result<Tarea, Error> {
    let mut e = p.estado()?;
    let id = ruta.trim_end_matches(".iso").to_owned();
    e.bd.0.execute(
        "INSERT OR REPLACE INTO medios(id,nombre,tipo,volumen,estado,origen,creado,tocado) VALUES(?1,'M','iso','vdi-medio-'||?1||'.iso','bajando','https://localhost/'||?2,0,0)",
        [id.as_str(), ruta],
    )?;
    empezada(p, &mut e, id)
}
fn empezada(p: &Arc<PortalSolo>, e: &mut Estado, id: String) -> Result<Tarea, Error> {
    e.equipos.vez += 1;
    let vez = e.equipos.vez;
    let corte = CancellationToken::new();
    let nueva = Bajada {
        corte: corte.clone(),
        progreso: None,
        vez,
    };
    e.equipos.bajadas.insert(id.clone(), nueva);
    Ok(Tarea {
        portal: p.clone(),
        id,
        vez,
        corte,
    })
}
async fn acabar(t: &Tarea, salida: &Salida) -> Result<(String, String, i64), Error> {
    let r = t.descargar(salida).await;
    t.hacer(move |t, e| t.cerrar(e, r)).await?;
    como(t)
}
fn como(t: &Tarea) -> Result<(String, String, i64), Error> {
    let e = t.portal.estado()?;
    assert!(!e.equipos.bajadas.contains_key(&t.id));
    Ok(e.bd.0.query_row(
        "SELECT estado,aviso,recibido FROM medios WHERE id=?",
        [&t.id],
        |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
    )?)
}

#[tokio::test]
async fn descargas() -> Result<(), Error> {
    probar(false).await
}
#[tokio::test]
async fn descargas_con_libvirt() -> Result<(), Error> {
    probar(true).await
}
async fn probar(real: bool) -> Result<(), Error> {
    let t = tempfile::tempdir()?;
    let p = Arc::new(portal_de_prueba(t.path(), "")?);
    let discos = if real {
        Some(con_libvirt(&p, t.path())?.1)
    } else {
        None
    };
    let vistos = Pedidos::default();
    let salida = servidor(t.path(), vistos.clone()).await?;
    let largo = iso().len() as i64;
    // Las que se cortan esperan tres segundos antes de seguir: van a la vez.
    let caso = |ruta: &'static str| {
        let (t, salida) = (apuntar(&p, ruta), salida.clone());
        async move { acabar(&t?, &salida).await.map(|r| (ruta, r)) }
    };
    for x in futures_util::future::join_all(
        [
            "bueno.iso",
            "salta",
            "corta.iso",
            "pronto.iso",
            "cambia.iso",
            "otrorango.iso",
            "dentro",
            "llano",
            "puerto",
            "vueltas",
            "no.iso",
            "falta",
            "apretado.iso",
            "sinlargo.iso",
            "enorme.iso",
        ]
        .map(caso),
    )
    .await
    {
        let (ruta, (estado, aviso, recibido)) = x?;
        let (dice, queda) = match ruta {
            "bueno.iso" | "salta" | "corta.iso" | "pronto.iso" => ("", largo),
            "cambia.iso" => ("ha cambiado", 0),
            "otrorango.iso" => ("no deja continuar", 50000),
            "dentro" => ("no es de internet", 0),
            "llano" | "puerto" => ("https://", 0),
            "vueltas" => ("vueltas", 0),
            "no.iso" => ("ISO", 0),
            "falta" => ("404", 0),
            "apretado.iso" => ("respuesta 200", 0),
            "sinlargo.iso" => ("cuánto ocupa", 0),
            _ => ("12 GB", 0),
        };
        assert_eq!(estado == "listo", dice.is_empty(), "{ruta} {aviso}");
        assert!(aviso.contains(dice), "{ruta} {aviso}");
        assert_eq!(recibido, queda, "{ruta}");
        if estado == "listo" {
            let v = format!("vdi-medio-{}.iso", ruta.trim_end_matches(".iso"));
            let leido = vertido::leer(&p, &v, 0, 40960).await?;
            assert_eq!(leido, iso()[..40960], "{ruta}");
            if let Some(d) = &discos {
                assert!(std::fs::read(d.ruta(&v))? == iso(), "{ruta}");
            }
        }
    }
    let v = vistos.lock().map_err(|_| "vistos")?.clone();
    assert!(
        v.contains(&"/corta.iso 50000".into()) && v.contains(&"/pronto.iso 1000".into()),
        "{v:?}"
    );

    // Detener y quitar mientras baja
    let t = apuntar(&p, "lenta.iso")?;
    let baja = t.descargar(&salida);
    tokio::pin!(baja);
    let sigue = tokio::time::timeout(Duration::from_millis(1500), &mut baja).await;
    assert!(sigue.is_err());
    t.portal.estado()?.equipos.bajadas[&t.id].corte.cancel();
    assert!(t.hacer(|t, e| t.mia(e).map(|_| ())).await.is_err());
    let fin = baja.await;
    assert!(matches!(fin, Err(Fin::Detenida)));
    t.hacer(|t, e| t.cerrar(e, fin)).await?;
    // Lo que había llegado se aprovecha.
    let (estado, aviso, recibido) = como(&t)?;
    assert_eq!(
        (estado.as_str(), aviso.as_str(), recibido),
        ("error", "Descarga detenida.", 50000)
    );
    // La anterior ya no puede tocar nada de la nueva.
    let nueva = empezada(&p, &mut *p.estado()?, t.id.clone())?;
    t.hacer(|t, e| t.cerrar(e, Ok(()))).await?;
    assert!(p.estado()?.equipos.bajadas.contains_key(&nueva.id));
    assert!(t.hacer(|t, e| t.mia(e).map(|_| ())).await.is_err());
    // Detenida antes de que la tarea llegue a mirar la base: se corta por dentro, y sigue siendo «detenida».
    let t = apuntar(&p, "lenta.iso")?;
    t.portal.estado()?.equipos.bajadas[&t.id].corte.cancel();
    let fin = t.tramo(&salida).await;
    assert!(matches!(fin, Err(Fin::Interno)));
    t.hacer(|t, e| t.cerrar(e, fin)).await?;
    assert_eq!(como(&t)?.1, "Descarga detenida.");
    let Some(d) = discos else { return Ok(()) };
    // Sin sitio, cortado o sin confirmar: no se da por recibido lo que no lo está, y al reintentar sale entero.
    for (n, f) in [
        json!({"lleno":0}),
        json!({"corte_subida":0}),
        json!({"no_acaba_subida":1}),
    ]
    .into_iter()
    .enumerate()
    {
        d.fallar(f);
        let t = apuntar(&p, "bueno.iso")?;
        let (estado, aviso, recibido) = acabar(&t, &salida).await?;
        assert_eq!((estado.as_str(), recibido), ("error", 0), "{n} {aviso}");
        assert!(aviso.contains("Reintentar"), "{aviso}");
        d.fallar(json!({}));
        let t = apuntar(&p, "bueno.iso")?;
        assert_eq!(acabar(&t, &salida).await?.0, "listo");
        assert!(std::fs::read(d.ruta("vdi-medio-bueno.iso"))? == iso());
    }
    // Una sola transferencia por descarga.
    d.apuntado();
    acabar(&apuntar(&p, "bueno.iso")?, &salida).await?;
    let hecho = d.apuntado();
    let de = |x: &str| hecho.iter().filter(|h| h.starts_with(x)).count();
    assert_eq!((de("subir"), de("abortar")), (1, 0), "{hecho:?}");
    Ok(())
}
