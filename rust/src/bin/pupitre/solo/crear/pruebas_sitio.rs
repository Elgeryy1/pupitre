//! Sin sitio en el disco no se crea ni un escritorio ni una plantilla.
use super::*;
use http_body_util::BodyExt;
use motor::{Disco, GIB, Medida};
use std::collections::{BTreeMap, BTreeSet};

/// El motor de pruebas con el disco como se quiera de lleno. La base de fábrica ocupa 2 GiB y el escritorio, 1.
struct Lleno(Simulado, i64);

impl Motor for Lleno {
    fn espacio(&self) -> Result<(i64, i64), Error> {
        Ok((100 * GIB, self.1))
    }
    fn inventario(&self) -> Result<BTreeMap<String, Disco>, Error> {
        let mut discos = self.0.inventario()?;
        for (nombre, d) in &mut discos {
            d.medida.ocupado = if nombre == "base-deb" { 2 * GIB } else { GIB };
            d.base = (nombre == "antes").then(|| "base-deb".into());
        }
        Ok(discos)
    }
    fn medida(&self, n: &str) -> Result<Medida, Error> {
        self.0.medida(n)
    }
    fn ampliar(&mut self, n: &str, gib: i64) -> Result<(), Error> {
        self.0.ampliar(n, gib)
    }
    fn liberar(&mut self, u: &str) -> Result<bool, Error> {
        self.0.liberar(u)
    }
    fn prefijo(&self) -> &str {
        self.0.prefijo()
    }
    fn disco_vacio(&mut self, n: &str, gib: i64) -> Result<(), Error> {
        self.0.disco_vacio(n, gib)
    }
    fn copiar_capa(&mut self, o: &str, n: &str) -> Result<(), Error> {
        self.0.copiar_capa(o, n)
    }
    fn copiar_disco(&mut self, o: &str, n: &str) -> Result<(), Error> {
        self.0.copiar_disco(o, n)
    }
    fn sin_identidad(&mut self, u: &str, windows: bool) -> Result<(), Error> {
        self.0.sin_identidad(u, windows)
    }
    fn propio(&self, n: &str) -> bool {
        self.0.propio(n)
    }
    fn existe_disco(&self, n: &str) -> bool {
        self.0.existe_disco(n)
    }
    fn disco_desde(&mut self, b: &str, n: &str) -> Result<(), Error> {
        self.0.disco_desde(b, n)
    }
    fn borrar_disco(&mut self, n: &str) -> Result<(), Error> {
        self.0.borrar_disco(n)
    }
    fn encender(&mut self, u: &str, v: &str) -> Result<(), Error> {
        self.0.encender(u, v)
    }
    fn apagar(&mut self, u: &str) -> Result<(), Error> {
        self.0.apagar(u)
    }
    fn reiniciar(&mut self, u: &str, forzar: bool) -> Result<(), Error> {
        self.0.reiniciar(u, forzar)
    }
    fn en_marcha(&self) -> BTreeSet<String> {
        self.0.en_marcha()
    }
}

/// El código y el cuerpo con que responde a la docente del portal de «esquema.py» con ese sitio libre.
fn pedir(
    orden: fn(&mut Contexto<'_>) -> Result<Cambio, Error>,
    datos: Value,
    libre: i64,
) -> Result<(u16, String), Error> {
    let t = tempfile::tempdir()?;
    let hecho = std::process::Command::new("python3")
        .args(["-B", "tests/esquema.py"])
        .arg(t.path())
        .status()?;
    assert!(hecho.success());
    let base = t.path().join("portal.db");
    let bd = rusqlite::Connection::open(&base)?;
    bd.pragma_update(None, "application_id", 0x5055_5054)?;
    bd.execute_batch(
        "UPDATE plantillas SET volumen='base-deb';
         UPDATE escritorios SET estado='listo';",
    )?;
    drop(bd);
    let portal = PortalSolo::abrir(&base, None)?;
    let mut e = portal.estado()?;
    let Estado {
        bd,
        motor,
        equipos,
        aula,
        ..
    } = &mut *e;
    let mut lleno = Lleno(motor.clone(), libre);
    let r = bd.a_la_vez(|bd| {
        let docente = Persona {
            id: 1,
            rol: Rol::Docente,
            categoria: "A".into(),
        };
        orden(&mut Contexto {
            bd,
            persona: &docente,
            datos: &datos,
            uri: &hyper::Uri::default(),
            camino: &[],
            ahora: 10.,
            huella: "",
            ip: std::net::Ipv4Addr::LOCALHOST.into(),
            seguro: false,
            ficha_https: None,
            fallo_correo: 0.,
            motor: &mut lleno,
            equipos,
            aula,
            temporales: &[],
        })
    })?;
    let estado = r.respuesta.status().as_u16();
    let cuerpo = tokio::runtime::Builder::new_current_thread()
        .build()?
        .block_on(r.respuesta.into_body().collect())?;
    Ok((estado, String::from_utf8(cuerpo.to_bytes().to_vec())?))
}

#[test]
fn sin_sitio_no_se_crea_un_escritorio() -> Result<(), Error> {
    let datos = json!({"nombre":"Otro","plantilla":"base","ram":1024,"cpu":1,"red":"aislada"});
    let (estado, cuerpo) = pedir(alta, datos.clone(), 5 * GIB)?;
    assert_eq!(estado, 201, "{cuerpo}");
    assert_eq!(pedir(alta, datos, 5 * GIB - 1)?.0, 507);
    Ok(())
}

#[test]
fn sin_sitio_no_se_guarda_una_plantilla() -> Result<(), Error> {
    let guardar = |c: &mut Contexto<'_>| {
        let m = Method::POST;
        let ruta = alta_plantilla::ruta(&m, &["plantillas"]).ok_or("Falta la ruta.")?;
        (ruta.ejecutar)(c)
    };
    let datos = json!({"escritorio":"e","nombre":"Nueva"});
    // Copiarlo ocupa 1 GiB suyo y 2×4 de la base de fábrica, que va comprimida; 5 quedan libres.
    assert_eq!(pedir(guardar, datos.clone(), 14 * GIB)?.0, 202);
    assert_eq!(pedir(guardar, datos, 14 * GIB - 1)?.0, 409);
    Ok(())
}
