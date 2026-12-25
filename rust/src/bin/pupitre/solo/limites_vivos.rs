//! Límites de velocidad en las máquinas en marcha. Traduce `en_caliente`.
use super::*;
use rusqlite::OptionalExtension;

/// Deja la orden para ese escritorio, o para todos. Los parados los cogen al encender.
pub(super) fn encargar(c: &mut Contexto<'_>, id: Option<&str>) -> Result<(), Error> {
    let uuids = c
        .bd
        .prepare("SELECT uuid FROM escritorios WHERE estado IN('listo','arrancando') AND (?1 IS NULL OR id=?1) ORDER BY rowid")?
        .query_map([id], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<String>>>()?;
    for u in uuids {
        c.motor.limitar(&u)?;
    }
    Ok(())
}

impl PortalSolo {
    /// Lee los de ahora y los pone, con la base suelta. Si falla, quedan para el siguiente encendido.
    pub(super) fn limitar_en_vivo(&self, uuid: &str) -> Result<(), Error> {
        let (k, x) = {
            let e = self.estado()?;
            let sql = "SELECT dueno,coalesce(limites,'') FROM escritorios WHERE uuid=?";
            let fila = e.bd.0.query_row(sql, [uuid], |f| {
                Ok((f.get::<_, i64>(0)?, f.get::<_, String>(1)?))
            });
            let Some((dueno, propios)) = fila.optional()? else {
                return Ok(());
            };
            let x = pupitre::limites::de(&e.bd.0, dueno, &propios)
                .map_err(pupitre::limites::Error::interno)?;
            (
                e.motor.real().ok_or("El motor es simulado.")?.kvm.clone(),
                x,
            )
        };
        k.poner_limites(uuid, &x)
    }
}

#[cfg(test)]
mod pruebas {
    use super::{
        central::{Central, Obra, Real},
        *,
    };
    use std::{thread, time::Instant};

    /// Una petición de esa persona. Devuelve el código y las órdenes que deja para libvirt.
    fn pide(
        p: &PortalSolo,
        (id, rol): (i64, Rol),
        camino: &[&str],
        datos: Value,
    ) -> Result<(u16, Vec<Obra>), Error> {
        let mut e = p.estado()?;
        let Estado {
            bd,
            motor,
            equipos,
            aula,
            ..
        } = &mut *e;
        let persona = Persona {
            id,
            rol,
            categoria: "general".into(),
        };
        let ruta = ruta(&Method::POST, camino).ok_or("Falta la ruta.")?;
        if rol < ruta.rol {
            return Ok((403, vec![]));
        }
        let mut copia = motor.clone();
        let t = bd.0.transaction()?;
        let r = (ruta.ejecutar)(&mut Contexto {
            bd: &t,
            persona: &persona,
            datos: &datos,
            uri: &hyper::Uri::default(),
            camino,
            ahora: 1.,
            huella: "",
            ip: std::net::Ipv4Addr::LOCALHOST.into(),
            seguro: false,
            ficha_https: None,
            fallo_correo: 0.,
            motor: &mut copia,
            aula,
            equipos,
            temporales: &[],
            moviendo: &[],
        })?;
        let codigo = r.respuesta.status().as_u16();
        if codigo != 200 {
            return Ok((codigo, copia.real().ok_or("Simulado.")?.despues.clone()));
        }
        t.commit()?;
        let ordenes = copia.real().ok_or("Simulado.")?.despues.clone();
        *motor = copia;
        Ok((codigo, ordenes))
    }

    type Ver<'a> = dyn Fn(&mut dyn FnMut(&[Value])) + 'a;

    /// Lo que libvirt ha recibido desde el principio, sin las consultas.
    fn puestos(ver: &Ver<'_>) -> Vec<Value> {
        let mut l = vec![];
        ver(&mut |d| {
            l = d
                .iter()
                .filter(|x| x[0].as_str().is_some_and(|q| q.starts_with("limitar")))
                .cloned()
                .collect();
        });
        l
    }

    #[test]
    fn llegan_a_las_maquinas_en_marcha() -> Result<(), Error> {
        let t = tempfile::tempdir()?;
        let hecho = std::process::Command::new("python3")
            .args(["-B", "tests/esquema.py"])
            .arg(t.path())
            .status()?;
        assert!(hecho.success());
        let base = t.path().join("portal.db");
        let bd = Connection::open(&base)?;
        bd.pragma_update(None, "application_id", 0x5055_5054)?;
        bd.execute_batch(
            "UPDATE escritorios SET uuid='a',estado='listo' WHERE id='e';
            INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
            SELECT 'f','F',dueno,'base','b','antes',1024,1,'aislada','apagado',0 FROM escritorios WHERE id='e';",
        )?;
        drop(bd);
        let p = Arc::new(PortalSolo::abrir(&base, || Ok(None))?);
        let xml = "<domain><devices><interface type='network'><mac address='52:54:00:00:00:01'/></interface><disk device='disk'><target dev='vda'/></disk></devices></domain>";
        let una = |n: &str| json!({"nombre":n,"xml":xml,"estado":[1,1]});
        // El almacén falso va aparte: la carpeta de datos tiene subcarpetas.
        let discos = t.path().join("discos");
        std::fs::create_dir(&discos)?;
        let carpeta = discos.to_str().ok_or("Ruta rara.")?;
        let (k, ver) = crate::motor::real::de_mentira_mirando(
            carpeta,
            json!({"maquinas":{"a":una("vdi-a-g1"),"z":una("otra")}}),
        )?;
        let suelto = k.clone();
        p.estado()?.motor = Central::Real(Box::new(Real::nuevo(k)?));
        p.vigilar_motor()?;
        let admin = (1, Rol::Admin);
        let general = |bajada: u64| json!({"limites":{"bajada":bajada,"lectura":10}});

        // Denegado: ni se apunta nada ni llega a libvirt.
        let (s, o) = pide(&p, (1, Rol::Docente), &["limites"], general(8))?;
        assert_eq!((s, o), (403, vec![]));
        let propio = ["recursos", "escritorio", "e", "limites"];
        let (s, o) = pide(&p, (1, Rol::Alumno), &propio, general(8))?;
        assert_eq!((s, o), (403, vec![]));
        assert!(puestos(&ver).is_empty());

        // Los generales: solo al que está en marcha.
        let (s, o) = pide(&p, admin, &["limites"], general(8))?;
        assert_eq!((s, o), (200, vec![Obra::Limites("a".into())]));
        let espera = |n: usize| -> Vec<Value> {
            let fin = Instant::now() + Duration::from_secs(10);
            while puestos(&ver).len() < n && Instant::now() < fin {
                thread::sleep(Duration::from_millis(20));
            }
            puestos(&ver)
        };
        let l = espera(2);
        assert_eq!(l.len(), 2, "{l:?}");
        assert_eq!(l[0][0], "limitar red");
        assert_eq!(l[0][1][0], "52:54:00:00:00:01");
        assert_eq!(l[0][1][1]["inbound.average"], 1000);
        assert_eq!(l[0][1][1]["outbound.average"], 50 * 125);
        assert_eq!(l[1][0], "limitar disco");
        assert_eq!(l[1][1][0], "vda");
        assert_eq!(l[1][1][1]["read_bytes_sec"], 10_000_000);

        // Los de un escritorio parado no mueven nada. Los del que está en marcha mandan sobre los generales.
        let parado = ["recursos", "escritorio", "f", "limites"];
        let (s, o) = pide(&p, admin, &parado, general(3))?;
        assert_eq!((s, o), (200, vec![]));
        let (s, o) = pide(&p, admin, &propio, general(0))?;
        assert_eq!((s, o), (200, vec![Obra::Limites("a".into())]));
        let l = espera(4);
        assert_eq!(l.len(), 4, "{l:?}");
        assert_eq!(l[2][1][1]["inbound.average"], 0);

        // Se leen al cumplir la orden, no al pedirla.
        p.estado()?.bd.0.execute(
            "UPDATE escritorios SET limites='{\"bajada\":2}' WHERE id='e'",
            [],
        )?;
        p.limitar_en_vivo("a")?;
        assert_eq!(puestos(&ver)[4][1][1]["inbound.average"], 250);

        // Sin escritorio o con la máquina parada no hay nada que hacer. Una ajena no se toca.
        p.limitar_en_vivo("nadie")?;
        p.limitar_en_vivo("b")?;
        assert!(
            suelto
                .poner_limites("z", &pupitre::limites::fabrica())
                .is_err()
        );
        assert_eq!(puestos(&ver).len(), 6);
        Ok(())
    }
}
