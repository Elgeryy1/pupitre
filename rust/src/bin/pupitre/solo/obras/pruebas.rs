//! El portal entero, por HTTP, con el motor de verdad sobre un libvirt de mentira: el controlador de pruebas de libvirt no amplía ni escribe discos.
use super::*;

#[path = "pruebas/trabajos.rs"]
mod trabajos;
use crate::motor::real::{Falso, Mentira};
use equipo::{con_libvirt, portal_de_prueba};
use std::sync::Arc;
use tokio::io::{AsyncReadExt, AsyncWriteExt};

const MIB: usize = 1 << 20;
const ENCENDIDA: &str = "UPDATE escritorios SET estado='listo',so='linux'";

struct Banco {
    portal: Arc<PortalSolo>,
    maquinas: Falso,
    discos: Mentira,
    puerto: u16,
    carpeta: tempfile::TempDir,
}
impl Banco {
    async fn nuevo(sql: &str) -> Result<Self, Error> {
        let carpeta = tempfile::tempdir()?;
        let sql = format!(
            "UPDATE escritorios SET volumen='vdi-e',creador=dueno;
            INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,cambiar,creado) SELECT 77,'otra','Otra','B','docente',clave,0,0 FROM personas LIMIT 1;
            UPDATE personas SET cambiar=0;
            INSERT INTO sesiones(huella,persona,caduca) SELECT '{}',dueno,9e9 FROM escritorios;
            INSERT INTO sesiones(huella,persona,caduca) VALUES('{}',77,9e9);{sql}",
            huella("ana"),
            huella("otra"),
        );
        let portal = Arc::new(portal_de_prueba(carpeta.path(), &sql)?);
        let (maquinas, discos) = con_libvirt(&portal, carpeta.path())?;
        discos.almacen_paciente().disco_vacio("vdi-base", 1)?;
        discos.almacen_paciente().disco_vacio("vdi-e", 1)?;
        let base = "UPDATE plantillas SET volumen='vdi-base'";
        portal.estado()?.bd.0.execute(base, [])?;
        renovar(&portal)?;
        let escucha = tokio::net::TcpListener::bind("127.0.0.1:0").await?;
        let puerto = escucha.local_addr()?.port();
        let p = portal.clone();
        tokio::spawn(async move {
            while let Ok((s, ip)) = escucha.accept().await {
                let p = p.clone();
                tokio::spawn(async move {
                    let servir = hyper::service::service_fn(|r| {
                        let p = p.clone();
                        async move {
                            let r = p.atender(r, ip.ip(), false, false).await;
                            Ok::<_, std::convert::Infallible>(r)
                        }
                    });
                    let _ = hyper::server::conn::http1::Builder::new()
                        .half_close(true)
                        .serve_connection(hyper_util::rt::TokioIo::new(s), servir)
                        .await;
                });
            }
        });
        Ok(Self {
            portal,
            maquinas,
            discos,
            puerto,
            carpeta,
        })
    }
    /// Anuncia `largo` y manda `dato`, que puede ser menos. Devuelve lo que contesta.
    async fn mandar(
        &self,
        quien: &str,
        metodo: &str,
        ruta: &str,
        dato: &[u8],
        largo: usize,
    ) -> Result<(u16, Value), Error> {
        let sitio = format!("127.0.0.1:{}", self.puerto);
        let mut s = tokio::net::TcpStream::connect(&sitio).await?;
        let cabeza = format!(
            "{metodo} /api/{ruta} HTTP/1.1\r\nHost: {sitio}\r\nOrigin: http://{sitio}\r\nCookie: vdi_sesion={quien}\r\nContent-Type: application/json\r\nContent-Length: {largo}\r\nConnection: close\r\n\r\n"
        );
        s.write_all(cabeza.as_bytes()).await?;
        // Si no lo quiere, puede cerrar sin leerlo todo.
        let _ = s.write_all(dato).await;
        if dato.len() < largo {
            s.shutdown().await?;
        }
        let mut r = Vec::new();
        let _ = s.read_to_end(&mut r).await;
        let r = String::from_utf8(r)?;
        let codigo = r.split(' ').nth(1).unwrap_or("0").parse()?;
        let cuerpo = r.split_once("\r\n\r\n").map_or("", |x| x.1);
        Ok((codigo, serde_json::from_str(cuerpo).unwrap_or(Value::Null)))
    }
    async fn pedir(
        &self,
        quien: &str,
        metodo: &str,
        ruta: &str,
        d: Value,
    ) -> Result<(u16, Value), Error> {
        let d = d.to_string();
        self.mandar(quien, metodo, ruta, d.as_bytes(), d.len())
            .await
    }
    async fn ampliar(&self, gib: i64) -> Result<(u16, Value), Error> {
        self.pedir("ana", "POST", "discos/e/ampliar", json!({"gib":gib}))
            .await
    }
    async fn subir(&self, id: &str, dato: &[u8], tramo: (usize, usize)) -> Result<u16, Error> {
        let ruta = format!("medios/{id}/datos?desde={}", tramo.0);
        let trozo = &dato[tramo.0..tramo.1];
        Ok(self
            .mandar("ana", "PUT", &ruta, trozo, trozo.len())
            .await?
            .0)
    }
    async fn medio(&self, tam: usize) -> Result<String, Error> {
        let d = json!({"nombre":"M","tipo":"iso","tam":tam});
        let (s, r) = self.pedir("ana", "POST", "medios", d).await?;
        assert_eq!(s, 201, "{r}");
        Ok(r["id"].as_str().ok_or("Sin id.")?.into())
    }
    fn uno<T: rusqlite::types::FromSql>(&self, sql: &str) -> Result<T, Error> {
        Ok(self
            .portal
            .estado()?
            .bd
            .0
            .query_row(sql, [], |f| f.get(0))?)
    }
    fn disco(&self) -> Result<i64, Error> {
        self.uno("SELECT disco FROM escritorios")
    }
    fn mide(&self) -> Result<i64, Error> {
        let m = self.discos.almacen_paciente().medida("vdi-e")?;
        Ok(m.capacidad / motor::GIB)
    }
    fn veces(&self, que: &str) -> usize {
        let hecho = self.discos.apuntado();
        hecho.iter().filter(|h| h.starts_with(que)).count()
    }
    async fn hasta(&self, que: impl Fn() -> bool) -> Result<(), Error> {
        for _ in 0..200 {
            if que() {
                return Ok(());
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
        Err("No llega.".into())
    }
}
fn huella(ficha: &str) -> String {
    use sha2::{Digest, Sha256};
    base16ct::lower::encode_string(&Sha256::digest(ficha))
}
/// Lo que se recuerda de los discos, al día.
fn renovar(p: &PortalSolo) -> Result<(), Error> {
    let mut e = p.estado()?;
    let r = e.motor.real_mut().ok_or("Simulado.")?;
    r.vista = Arc::new(r.mirar()?);
    Ok(())
}
fn iso(largo: usize) -> Vec<u8> {
    let mut v: Vec<_> = (0..largo).map(|i| (i / 7 % 251) as u8).collect();
    v[32769..32774].copy_from_slice(b"CD001");
    v
}

#[tokio::test(flavor = "multi_thread")]
async fn ampliar() -> Result<(), Error> {
    let b = Banco::nuevo("").await?;
    // Quien no puede verlo no sabe ni que existe, y no se toca nada.
    let (s, _) = b
        .pedir("otra", "POST", "discos/e/ampliar", json!({"gib":3}))
        .await?;
    assert_eq!(s, 404);
    assert_eq!(b.ampliar(1).await?.0, 400);
    assert_eq!((b.mide()?, b.veces("ampliar")), (1, 0));
    let (s, r) = b.ampliar(2).await?;
    assert_eq!(s, 200, "{r}");
    assert_eq!((b.disco()?, b.mide()?, b.veces("ampliar")), (2, 2, 1));
    // Otro lo está cambiando: ni se amplía ni se puede encender.
    let r = b.portal.real()?;
    r.ocupar("vdi-e");
    let (s, x) = b.ampliar(3).await?;
    assert_eq!((s, x["error"].as_str()), (409, Some(escritorios::OCUPADO)));
    let (s, x) = b
        .pedir("ana", "POST", "escritorios/e/encender", json!({}))
        .await?;
    assert_eq!((s, x["error"].as_str()), (409, Some(escritorios::OCUPADO)));
    r.soltar("vdi-e");
    assert_eq!((b.disco()?, b.mide()?), (2, 2));
    // El portal lo cree parado, pero una máquina tiene el disco abierto.
    let xml = format!(
        "<domain><devices><disk><source file='{}'/><target dev='vda'/></disk></devices></domain>",
        b.discos.ruta("vdi-e")
    );
    let maquina = json!({"maquinas":{"x":{"nombre":"vdi-x","xml":xml,"estado":[1,1]}}});
    b.maquinas.poner(maquina, json!({}));
    assert_eq!(b.ampliar(3).await?.0, 500);
    assert_eq!(
        (b.disco()?, b.mide()?, b.veces("ampliar")),
        (2, 2, 0),
        "en uso no se toca"
    );
    b.maquinas.poner(json!({"maquinas":{}}), json!({}));
    // El portal cayó después de ampliar y antes de apuntarlo: se repite la petición y cuadra, sin volver a tocarlo.
    b.discos.almacen_paciente().ampliar("vdi-e", 4)?;
    renovar(&b.portal)?;
    b.veces("");
    assert_eq!(b.ampliar(4).await?.0, 200);
    assert_eq!((b.disco()?, b.mide()?, b.veces("ampliar")), (4, 4, 0));
    // Varias a la vez: gana una y las demás no la pisan.
    let (x, y, z) = tokio::join!(b.ampliar(5), b.ampliar(5), b.ampliar(5));
    let mut s = [x?.0, y?.0, z?.0];
    s.sort_unstable();
    assert!(s[0] == 200 && s[1] >= 400 && s[2] < 500, "{s:?}");
    assert_eq!((b.disco()?, b.mide()?, b.veces("ampliar")), (5, 5, 1));
    // Nada queda apartado.
    assert!(!r.ocupado("vdi-e") && !r.ocupado("u"));
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn ampliar_se_vuelve_a_comprobar() -> Result<(), Error> {
    let b = Banco::nuevo("").await?;
    // En cuanto el disco ha crecido, el escritorio deja de ser suyo: no se confirma.
    let mirar = b.portal.clone();
    let ruta = b.discos.ruta("vdi-e");
    let grande = move || {
        let v = std::fs::read(&ruta).unwrap_or_default();
        v.get(24..32) == Some((2 * motor::GIB).to_be_bytes().as_slice())
    };
    // La orden que mira las máquinas al terminar tarda: da tiempo a quitárselo.
    let quitar = std::thread::spawn(move || {
        for _ in 0..4000 {
            if grande() {
                let e = mirar.estado().map_err(|_| "estado")?;
                let sql = "UPDATE escritorios SET estado='borrando'";
                return e.bd.0.execute(sql, []).map_err(|_| "base");
            }
            std::thread::sleep(Duration::from_micros(200));
        }
        Err("No ha crecido.")
    });
    let (s, _) = b.ampliar(2).await?;
    quitar.join().map_err(|_| "Hilo.")??;
    // Según quién llegue antes se confirma o no, pero nunca queda a medias.
    let apuntado = b.disco()?;
    assert!(
        s == 200 && apuntado == 2 || s == 409 && apuntado != 2,
        "{s} {apuntado}"
    );
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn liberar() -> Result<(), Error> {
    let b = Banco::nuevo("").await?;
    let pedir = || b.pedir("ana", "POST", "discos/e/liberar", json!({}));
    assert_eq!(pedir().await?.0, 409, "parado");
    b.portal.estado()?.bd.0.execute(ENCENDIDA, [])?;
    let maquina = json!({"maquinas":{"u":{"nombre":"vdi-e-g1","xml":"<domain/>","estado":[1,1]}}});
    let agente = |cod: i64| json!({"agente":[{"bien":{"return":{"pid":1}}},{"bien":{"return":{"exited":true,"exitcode":cod}}}]});
    b.maquinas.poner(maquina.clone(), agente(0));
    let (s, _) = b
        .pedir("otra", "POST", "discos/e/liberar", json!({}))
        .await?;
    assert_eq!(s, 404);
    let (s, r) = pedir().await?;
    assert_eq!((s, r), (200, json!({"liberado":0})));
    // El invitado falla o no contesta.
    for fallos in [agente(1), json!({"agente":[{"mal":[86,"mudo"]}]})] {
        b.maquinas.poner(maquina.clone(), fallos);
        let (s, r) = pedir().await?;
        assert_eq!((s, r["error"].as_str()), (409, Some(discos::CALLADO)));
    }
    // Ya hay una en marcha. Mientras, el escritorio se puede parar.
    let r = b.portal.real()?;
    r.ocupar("liberar u");
    assert_eq!(pedir().await?.0, 409);
    let (s, x) = b
        .pedir("ana", "POST", "escritorios/e/forzar", json!({}))
        .await?;
    assert_eq!(s, 200, "{x}");
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn subida() -> Result<(), Error> {
    let b = Banco::nuevo("").await?;
    let dato = iso(5 * MIB + 321);
    let id = b.medio(dato.len()).await?;
    let ruta = b
        .discos
        .ruta(&b.uno::<String>("SELECT volumen FROM medios")?);
    assert!(!std::fs::exists(&ruta)?, "aún no hace falta");
    b.veces("");
    let recibido = || b.uno::<i64>("SELECT recibido FROM medios");
    // Se corta a mitad: vale lo que ha llegado, y se sigue por ahí.
    let r = format!("medios/{id}/datos?desde=0");
    b.mandar("ana", "PUT", &r, &dato[..3 * MIB + 5], dato.len())
        .await?;
    b.hasta(|| recibido().is_ok_and(|n| n > 0)).await?;
    let va = usize::try_from(recibido()?)?;
    assert_eq!(va, 3 * MIB + 5);
    assert_eq!(b.veces("subir"), 1, "una transferencia por petición");
    assert_eq!(b.subir(&id, &dato, (0, 9)).await?, 409);
    // Sin sitio o sin confirmar: no se da por recibido. Después se repite el trozo.
    for (f, estado) in [
        (json!({"lleno":4 * MIB}), 507),
        (json!({"corte_subida":4 * MIB}), 500),
        (json!({"no_acaba_subida":1}), 500),
    ] {
        b.discos.fallar(f);
        assert_eq!(b.subir(&id, &dato, (va, dato.len())).await?, estado);
        assert_eq!(recibido()?, va as i64);
    }
    b.discos.fallar(json!({"parte":99_991}));
    // El portal se reinicia: con el motor real lo recibido sigue ahí.
    {
        let e = b.portal.estado()?;
        equipo::subida::retomar(&e.bd.0, &e.motor)?;
    }
    assert_eq!(recibido()?, va as i64);
    assert_eq!(b.subir(&id, &dato, (va, dato.len())).await?, 200);
    assert_eq!(b.uno::<String>("SELECT estado FROM medios")?, "listo");
    assert!(std::fs::read(&ruta)? == dato);
    b.discos.fallar(json!({}));

    // Lo que no es un ISO se rechaza en cuanto se sabe y no deja el archivo. Empieza ya la limpieza de verdad.
    b.portal.vigilar_motor()?;
    let malo = vec![7; 2 * MIB];
    let otro = b.medio(malo.len()).await?;
    let sql = format!("SELECT volumen FROM medios WHERE id='{otro}'");
    let ruta = b.discos.ruta(&b.uno::<String>(&sql)?);
    assert_eq!(
        b.subir(&otro, &malo, (0, 100)).await?,
        200,
        "aún no se sabe"
    );
    assert!(std::fs::exists(&ruta)?);
    assert_eq!(b.subir(&otro, &malo, (100, malo.len())).await?, 415);
    let sql = format!("SELECT count(*) FROM medios WHERE id='{otro}'");
    assert_eq!(b.uno::<i64>(&sql)?, 0);
    equipo::apagado::limpiar(&mut *b.portal.estado()?)?;
    b.hasta(|| !std::fs::exists(&ruta).unwrap_or(true)).await?;
    // Mientras algo lo escribe no se borra: queda apuntado para luego.
    let v = b.uno::<String>("SELECT volumen FROM medios")?;
    let aparte = equipo::vertido::apartar(&*b.portal.estado()?, &v).ok_or("Simulado.")?;
    let (s, _) = b
        .pedir("ana", "DELETE", &format!("medios/{id}"), json!({}))
        .await?;
    assert_eq!(s, 200);
    equipo::apagado::limpiar(&mut *b.portal.estado()?)?;
    tokio::time::sleep(Duration::from_millis(500)).await;
    assert!(std::fs::exists(b.discos.ruta(&v))?);
    assert_eq!(
        b.uno::<i64>("SELECT count(*) FROM sobrantes WHERE volumen<>'nuevo'")?,
        1
    );
    drop(aparte);
    equipo::apagado::limpiar(&mut *b.portal.estado()?)?;
    b.hasta(|| !std::fs::exists(b.discos.ruta(&v)).unwrap_or(true))
        .await
}

#[tokio::test(flavor = "multi_thread")]
async fn cd_de_windows() -> Result<(), Error> {
    let b = Banco::nuevo("").await?;
    let (uno, dos) = (iso(2 * MIB + 3), iso(MIB));
    let volumen = || b.uno::<String>("SELECT volumen FROM medios");
    let sobran = || b.uno::<i64>("SELECT count(*) FROM sobrantes WHERE volumen<>'nuevo'");
    b.portal.montar_cd(&uno, "h1", None)?;
    let primero = volumen()?;
    assert!(std::fs::read(b.discos.ruta(&primero))? == uno);
    assert_eq!((sobran()?, b.veces("subir")), (0, 1));
    // Ya está: no se escribe otra vez.
    b.portal.montar_cd(&uno, "h1", None)?;
    assert_eq!((volumen()?, b.veces("subir")), (primero.clone(), 0));
    // Sin sitio: sigue el de antes y lo escrito a medias queda para la limpieza.
    b.discos.fallar(json!({"lleno":0}));
    assert!(b.portal.montar_cd(&dos, "h2", None).is_err());
    b.discos.fallar(json!({}));
    assert_eq!((volumen()?, sobran()?), (primero.clone(), 1));
    b.portal.montar_cd(&dos, "h2", None)?;
    assert_ne!(volumen()?, primero);
    assert!(std::fs::read(b.discos.ruta(&volumen()?))? == dos);
    // Se borran el viejo y el fallido, y solo ellos.
    assert_eq!(sobran()?, 2);
    b.portal.vigilar_motor()?;
    equipo::apagado::limpiar(&mut *b.portal.estado()?)?;
    b.hasta(|| sobran().is_ok_and(|n| n == 0)).await?;
    assert!(std::fs::exists(b.discos.ruta(&volumen()?))?);
    assert!(!std::fs::exists(b.discos.ruta(&primero))?);
    assert!(b.carpeta.path().join("discos/vdi-e").exists());
    Ok(())
}
