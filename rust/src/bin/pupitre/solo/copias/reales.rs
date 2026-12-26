//! Copias, recuperación y comprobación con `Central::Real` sobre un libvirt de mentira: los discos son qcow2 de verdad en una carpeta.
use super::*;
use crate::motor::pruebas::Ensayo;
use crate::solo::almacenes::{Almacenes, SENAL};
use central::Real;
use recuperar::Pedido;

const E: &str = "0a0b0c0d-3333-4222-8333-000000000001";
const F: &str = "0b0b0c0d-3333-4222-8333-000000000002";
const MIB: usize = 1 << 20;

struct Todo {
    m: Ensayo,
    p: Arc<PortalSolo>,
    t: tempfile::TempDir,
}
fn lleno(n: u8) -> Vec<u8> {
    (0..2 * MIB)
        .map(|i| (i / 4096) as u8 ^ (i % 251) as u8 ^ n)
        .collect()
}
/// «e» está parado y «f», en marcha. Los dos salen de la misma plantilla.
fn preparar() -> Result<Todo, Error> {
    let t = tempfile::tempdir()?;
    let (datos, almacen) = (t.path().join("datos"), t.path().join("almacen"));
    std::fs::create_dir(&datos)?;
    std::fs::create_dir(&almacen)?;
    let p = equipo::portal_de_prueba(
        &datos,
        &format!(
            "DELETE FROM sobrantes; DELETE FROM plantillas WHERE id<>'base';
             UPDATE plantillas SET volumen='vdi-base'; UPDATE escritorios SET uuid='{E}',volumen='vdi-e',tocado=1;
             INSERT INTO escritorios(id,nombre,dueno,plantilla,uuid,volumen,ram,cpu,red,estado,creado)
             SELECT 'f','F',dueno,'base','{F}','vdi-f',1024,1,'aislada','listo',0 FROM escritorios;"
        ),
    )?;
    // Al abrir se siembra la de fábrica; aquí solo interesa la de la prueba.
    p.estado()?
        .bd
        .0
        .execute("DELETE FROM plantillas WHERE id<>'base'", [])?;
    let (m, kvm) = Ensayo::nuevo(&almacen)?;
    m.poner("vdi-base", &lleno(0), None)?;
    m.poner("vdi-e", &lleno(1), Some("vdi-base"))?;
    m.poner("vdi-f", &lleno(2), Some("vdi-base"))?;
    m.encendida(F, "vdi-f");
    m.estado("llenar", json!(m.ruta("vdi-f")));
    p.estado()?.motor = Central::Real(Box::new(Real::nuevo(kvm)?));
    Ok(Todo {
        m,
        p: Arc::new(p),
        t,
    })
}
impl Todo {
    fn copias(&self) -> Result<Vec<PathBuf>, Error> {
        Ok(formato::todas(&self.p.carpeta_de_copias()?)?)
    }
    /// Hace una y le cambia la fecha: dos no pueden llamarse igual.
    fn copia(&self, dia: u32) -> Result<(PathBuf, Manifiesto), Error> {
        self.p.hacer_copia("ana")?;
        let d = self.copias()?.remove(0);
        let nueva = d.with_file_name(format!("copia-202001{dia:02}-000000"));
        std::fs::rename(&d, &nueva)?;
        let m = Manifiesto::leer(&nueva)?;
        Ok((nueva, m))
    }
    fn dentro(&self, d: &Path, x: &formato::Disco) -> Result<Vec<u8>, Error> {
        let ruta = self.t.path().join("suelto");
        let mut f = File::create(&ruta)?;
        let z = zstd::stream::read::Decoder::new(File::open(d.join(&x.archivo.archivo))?);
        io::copy(&mut z?, &mut f)?;
        self.m.leer(ruta.to_str().ok_or("Ruta rara.")?)
    }
    fn sobran(&self) -> Result<Vec<String>, Error> {
        let e = self.p.estado()?;
        let mut s = e.bd.0.prepare("SELECT volumen FROM sobrantes ORDER BY 1")?;
        Ok(s.query_map([], |f| f.get(0))?
            .collect::<rusqlite::Result<_>>()?)
    }
    fn libres(&self) -> Result<bool, Error> {
        let l = ["vdi-base", "vdi-e", "vdi-e-g2.qcow2", E, F];
        let e = self.p.estado()?;
        Ok(l.iter().all(|c| !e.motor.ocupado(c)))
    }
    fn fila(&self, id: &str) -> Result<(String, String, String, i64), Error> {
        Ok(self.p.estado()?.bd.0.query_row(
            "SELECT estado,aviso,volumen,generacion FROM escritorios WHERE id=?",
            [id],
            |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?)),
        )?)
    }
    fn sql(&self, s: &str) -> Result<(), Error> {
        Ok(self.p.estado()?.bd.0.execute_batch(s)?)
    }
    fn recuperar(&self, d: &Path, id: &str) -> Res<()> {
        let m = Manifiesto::leer(d)?;
        let x = m.escritorios.iter().find(|x| x.id == id).cloned();
        let x = x.ok_or_else(|| Fallo::conflicto("No está.".into()))?;
        let disco = m.disco(&x.volumen).cloned();
        self.p.traer_escritorio(&Pedido {
            clave: None,
            copia: d.into(),
            x,
            disco: disco.ok_or_else(|| Fallo::conflicto("Sin disco.".into()))?,
            m,
            persona: 1,
        })
    }
}

#[test]
fn copia_lo_parado_y_lo_que_esta_en_marcha() -> Result<(), Error> {
    let t = preparar()?;
    let (d, m) = t.copia(1)?;
    assert!(m.saltados.is_empty());
    let como = |m: &Manifiesto, v| m.disco(v).map(|x| x.como.clone()).unwrap_or_default();
    for (n, v, base) in [(0, "vdi-base", None), (1, "vdi-e", Some("vdi-base"))] {
        let x = m.disco(v).ok_or("Falta un disco.")?;
        assert_eq!((x.como.as_str(), x.base.as_deref()), ("parado", base));
        assert!(x.sello.is_some() && x.congelado.is_none());
        if base.is_none() {
            assert_eq!(t.dentro(&d, x)?, lleno(n));
        }
    }
    // En marcha sale entero, sin base debajo y sin sello: nunca se da por igual al siguiente.
    let x = m.disco("vdi-f").ok_or("Falta el que está en marcha.")?;
    assert_eq!(
        (x.como.as_str(), &x.base, &x.sello, x.congelado),
        ("en marcha", &None, &None, Some(true))
    );
    assert_eq!(x.capacidad, 2 * MIB as i64);
    assert_eq!(t.dentro(&d, x)?, lleno(2));
    assert_eq!((t.m.veces("copiar"), t.m.veces("descongelar")), (1, 1));
    assert_eq!(t.m.hay()?, ["vdi-base", "vdi-e", "vdi-f"]);
    assert!(t.sobran()?.is_empty() && t.libres()?);
    // Lo que no ha cambiado se enlaza. Si el invitado no se deja congelar, se dice.
    t.m.fallan(json!({"congelar":[{"mal":[86,"sin agente"]}]}), json!({}));
    let (_, m) = t.copia(2)?;
    assert_eq!(
        (como(&m, "vdi-e"), como(&m, "vdi-f")),
        ("igual".into(), "en marcha".into())
    );
    assert_eq!(m.disco("vdi-f").and_then(|x| x.congelado), Some(false));
    // Si se para antes de llegar a él, se lee como los demás.
    t.m.estado("maquinas", json!({}));
    assert_eq!(como(&t.copia(3)?.1, "vdi-f"), "parado");
    Ok(())
}

#[test]
fn una_incompleta_no_quita_ninguna() -> Result<(), Error> {
    let t = preparar()?;
    t.sql("INSERT INTO ajustes VALUES('copias','{\"conservar\":1}')")?;
    let buena = t.copia(1)?.0;
    // Libvirt no deja copiar el que está en marcha, ninguna de las seis veces.
    let no: Vec<_> = (0..6).map(|_| json!({"mal":[1,"no se deja"]})).collect();
    for dia in [2, 3] {
        t.m.fallan(json!({"copiar":no}), json!({}));
        let (d, m) = t.copia(dia)?;
        let s: Vec<_> = m
            .saltados
            .iter()
            .map(|s| (&*s.volumen, &*s.motivo))
            .collect();
        assert_eq!(s, [("vdi-f", "No se ha podido leer su disco.")]);
        assert_eq!(m.discos.len(), 2);
        assert!(!d.join("vdi-f.zst").exists());
    }
    assert_eq!(t.copias()?.len(), 3);
    assert!(buena.exists() && t.sobran()?.is_empty() && t.m.hay()?.len() == 3);
    let u = ajuste(&t.p.estado()?.bd.0, "copias_ultima")?;
    assert_eq!(
        (&u["saltados"], &u["texto"]),
        (&json!(1), &json!("1 discos sin copiar."))
    );
    // Sin ningún disco no hay copia. Han cambiado, así que no valen los de la anterior.
    t.m.poner("vdi-base", &lleno(5), None)?;
    t.m.poner("vdi-e", &lleno(6), Some("vdi-base"))?;
    t.m.fallan(json!({"copiar":no}), json!({"corte_bajada":0}));
    let e = t.p.hacer_copia("ana").map_err(|e| e.to_string());
    assert_eq!(
        e,
        Err("No se ha podido copiar ningún disco. No se ha guardado la copia.".into())
    );
    // Si no se puede ver qué discos hay, tampoco.
    t.m.fallan(json!({}), json!({"ilegible":"vdi-e"}));
    assert!(t.p.hacer_copia("ana").is_err());
    assert_eq!(t.p.carpeta_de_copias()?.read_dir()?.count(), 3);
    // La siguiente entera sí ordena.
    t.m.fallan(json!({}), json!({}));
    t.p.hacer_copia("ana")?;
    assert_eq!(t.copias()?.len(), 1);
    Ok(())
}

#[test]
fn parar_a_media_copia_no_deja_nada() -> Result<(), Error> {
    let t = preparar()?;
    let ocupada: Vec<_> = (0..5000).map(|_| json!({"bien":1})).collect();
    t.m.fallan(json!({"ocupada":ocupada}), json!({}));
    let hecho = std::thread::scope(|s| {
        s.spawn(|| {
            let fin = Instant::now() + Duration::from_secs(20);
            while t.m.veces("copiar") == 0 && Instant::now() < fin {
                std::thread::sleep(Duration::from_millis(1));
            }
            // Mientras tanto está apuntada: una caída aquí no pierde el disco.
            let l = t.sobran().unwrap_or_default();
            assert!(l.len() == 1 && l[0].starts_with("vdi-copia-"), "{l:?}");
            t.p.copias.corte.store(true, Ordering::SeqCst);
        });
        t.p.hacer_copia("ana")
    });
    assert!(matches!(hecho, Err(Fallo::Parada)), "{hecho:?}");
    assert_eq!((t.m.veces("abortar"), t.m.veces("descongelar")), (1, 1));
    assert!(t.sobran()?.is_empty() && t.libres()?);
    assert_eq!(t.m.hay()?, ["vdi-base", "vdi-e", "vdi-f"]);
    assert_eq!(t.p.carpeta_de_copias()?.read_dir()?.count(), 0);
    // Si no se puede quitar, sigue apuntado para otra vuelta.
    t.p.copias.corte.store(false, Ordering::SeqCst);
    t.m.fallan(json!({}), json!({"no_borra":1}));
    t.p.hacer_copia("ana")?;
    let l = t.sobran()?;
    assert!(l.len() == 1 && t.m.hay()?.contains(&l[0]), "{l:?}");
    // Al volver de una caída se sueltan las máquinas que siguen en marcha, y solo si quedaba alguna copia.
    let (antes, k) = (t.m.veces("abortar"), t.p.real()?.kvm);
    t.m.fallan(json!({"ocupada":[{"bien":1}]}), json!({}));
    faenas::soltar_copias(&k, &t.p.estado()?.bd.0)?;
    assert_eq!(t.m.veces("abortar"), antes + 1);
    t.sql("DELETE FROM sobrantes")?;
    faenas::soltar_copias(&k, &t.p.estado()?.bd.0)?;
    assert_eq!(t.m.veces("abortar"), antes + 1);
    Ok(())
}

#[test]
fn un_resto_que_se_esta_borrando_no_estorba() -> Result<(), Error> {
    let t = preparar()?;
    let resto = "vdi-e-g2.qcow2";
    t.m.poner(resto, &lleno(3), Some("vdi-base"))?;
    t.sql("INSERT INTO sobrantes VALUES('vdi-e-g2.qcow2')")?;
    // Como la limpieza mientras cumple la orden de borrarlo.
    let borrando = faenas::Reserva::nueva(&t.p.real()?, resto);
    let acaba = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(300));
        drop(borrando);
    });
    let mut obra = recuperar::Obra::nueva(&t.p);
    obra.apartar(resto)?;
    acaba.join().map_err(|_| "El hilo se ha caído.")?;
    Ok(())
}

#[test]
fn recupera_y_si_falla_lo_deja_como_estaba() -> Result<(), Error> {
    let t = preparar()?;
    let d = t.copia(1)?.0;
    let antes = t.m.leer(&t.m.ruta("vdi-e"))?;
    // Se corta al subirlo, el almacén se llena o el archivo de la copia está mal.
    let roto = d.join("vdi-e.zst");
    let bueno = std::fs::read(&roto)?;
    for n in 0..3 {
        let mal = [json!({"corte_subida":0}), json!({"lleno":0}), json!({})];
        t.m.fallan(json!({}), mal[n].clone());
        if n == 2 {
            let mut b = bueno.clone();
            let medio = b.len() / 2;
            b[medio] ^= 1;
            std::fs::write(&roto, b)?;
        }
        assert!(t.recuperar(&d, "e").is_err(), "{n}");
        let (estado, aviso, volumen, generacion) = t.fila("e")?;
        assert_eq!((&*estado, &*volumen, generacion), ("apagado", "vdi-e", 1));
        assert!(!aviso.is_empty());
        assert!(
            t.sobran()?.is_empty() && t.libres()?,
            "{n}: {:?}",
            t.sobran()?
        );
        assert_eq!(t.m.hay()?, ["vdi-base", "vdi-e", "vdi-f"]);
    }
    std::fs::write(&roto, bueno)?;
    // Uno en marcha no se toca, aunque la base diga que está parado.
    t.sql("UPDATE escritorios SET estado='apagado' WHERE id='f'")?;
    assert!(t.recuperar(&d, "f").is_err());
    assert_eq!(t.fila("f")?.0, "apagado");
    // Lo que dejó un intento anterior se quita. Un disco que no está apuntado, no.
    t.m.poner("vdi-e-g2.qcow2", &lleno(9), None)?;
    assert!(t.recuperar(&d, "e").is_err());
    assert_eq!(t.m.leer(&t.m.ruta("vdi-e-g2.qcow2"))?, lleno(9));
    t.sql("INSERT INTO sobrantes VALUES('vdi-e-g2.qcow2')")?;
    t.recuperar(&d, "e")?;
    let (estado, aviso, volumen, generacion) = t.fila("e")?;
    assert_eq!(
        (&*estado, &*aviso, &*volumen, generacion),
        ("apagado", "", "vdi-e-g2.qcow2", 2)
    );
    assert_eq!(t.m.leer(&t.m.ruta(&volumen))?, antes);
    assert!(t.libres()? && !t.sobran()?.contains(&volumen));
    assert!(t.p.estado()?.motor.existe_disco(&volumen)?);
    Ok(())
}

#[test]
fn recupera_uno_borrado_con_su_plantilla() -> Result<(), Error> {
    let t = preparar()?;
    let d = t.copia(1)?.0;
    t.sql("DELETE FROM escritorios; DELETE FROM plantillas;")?;
    t.m.estado("maquinas", json!({}));
    for n in t.m.hay()? {
        std::fs::remove_file(t.m.ruta(&n))?;
    }
    // Llega la plantilla y se corta el suyo: no queda ninguno de los dos.
    let grande = t.p.motor_de_copias()?;
    assert!(grande.inventario()?.is_empty());
    let mala = d.join("vdi-e.zst");
    let bueno = std::fs::read(&mala)?;
    std::fs::write(&mala, &bueno[..bueno.len() / 2])?;
    assert!(t.recuperar(&d, "e").is_err());
    assert!(t.m.hay()?.is_empty() && t.sobran()?.is_empty() && t.libres()?);
    std::fs::write(&mala, bueno)?;
    t.recuperar(&d, "e")?;
    assert_eq!(t.fila("e")?.2, "vdi-e-g2.qcow2");
    assert_eq!(t.m.hay()?, ["vdi-base", "vdi-e-g2.qcow2"]);
    assert!(t.sobran()?.is_empty() && t.libres()?);
    // El que estaba en marcha vuelve entero, sin plantilla debajo.
    t.recuperar(&d, "f")?;
    assert_eq!(t.m.leer(&t.m.ruta(&t.fila("f")?.2))?, lleno(2));
    Ok(())
}

/// La pantalla y el agente de una máquina que ha arrancado bien.
fn que_conteste(t: &Todo) -> Result<(), Error> {
    let ruta = |n: &str| t.t.path().join(n);
    std::fs::write(ruta("vnc"), b"RFB 003.008\n")?;
    std::fs::write(ruta("foto"), b"P6 2 1 255\n\0\0\0\xff\xff\xff")?;
    t.m.estado("vnc", json!(ruta("vnc")));
    t.m.estado("foto", json!(ruta("foto")));
    t.m.fallan(json!({"agente":Ensayo::lista()}), json!({}));
    Ok(())
}
#[test]
fn comprueba_el_servidor() -> Result<(), Error> {
    let t = preparar()?;
    let discos = t.m.hay()?;
    let limpio = |t: &Todo| -> Result<(), Error> {
        assert_eq!(
            (t.m.vivas(), t.m.hay()?),
            (vec![F.to_owned()], discos.clone())
        );
        assert!(t.sobran()?.is_empty() && t.libres()?);
        let e = t.p.estado()?;
        assert!(ajuste(&e.bd.0, "comprobacion_marcha")?.is_null());
        let n: i64 = e.bd.0.query_row(
            "SELECT (SELECT count(*) FROM escritorios)*10+(SELECT count(*) FROM plantillas)",
            [],
            |f| f.get(0),
        )?;
        assert_eq!(n, 21);
        Ok(())
    };
    let (r, texto) = t.p.probar_escritorio();
    assert!(
        r == "luego" && texto.contains("ninguna plantilla"),
        "{texto}"
    );
    // Falta el disco de la de fábrica.
    t.sql("UPDATE plantillas SET volumen='base-x'")?;
    let (r, texto) = t.p.probar_escritorio();
    assert!(r == "mal" && texto.contains("crear el disco"), "{texto}");
    t.sql("UPDATE plantillas SET volumen='vdi-base'")?;
    limpio(&t)?;
    std::fs::copy(t.m.ruta("vdi-base"), t.m.ruta("base-x"))?;
    t.sql("UPDATE plantillas SET volumen='base-x'")?;
    let discos = t.m.hay()?;
    que_conteste(&t)?;
    let (r, texto) = t.p.probar_escritorio();
    assert!(r == "bien", "{texto}");
    assert_eq!((t.m.veces("crear"), t.m.hay()?), (1, discos.clone()));
    // No arranca ninguna de las dos veces.
    t.m.fallan(
        json!({"crear":[{"mal":[1,"no"]},{"mal":[1,"no"]}]}),
        json!({}),
    );
    let (r, texto) = t.p.probar_escritorio();
    assert!(
        r == "mal" && texto.contains("no ha podido arrancar"),
        "{texto}"
    );
    assert_eq!(t.m.hay()?, discos);
    // Va bien, pero su disco no se borra: sigue apuntado y se quita antes de la siguiente.
    que_conteste(&t)?;
    t.m.fallan(json!({"agente":Ensayo::lista()}), json!({"no_borra":1}));
    let (r, texto) = t.p.probar_escritorio();
    assert!(
        r == "mal" && texto.contains("no se ha podido borrar"),
        "{texto}"
    );
    let l = t.sobran()?;
    assert!(
        l.len() == 1 && l[0].starts_with("vdi-prueba-") && t.m.hay()?.contains(&l[0]),
        "{l:?}"
    );
    assert!(ajuste(&t.p.estado()?.bd.0, "comprobacion_marcha")?.is_object());
    let (r, texto) = t.p.probar_escritorio();
    assert!(r == "mal" && texto.contains("Queda por borrar"), "{texto}");
    assert_eq!(t.sobran()?, l);
    t.m.fallan(json!({"agente":Ensayo::lista()}), json!({}));
    assert_eq!(t.p.probar_escritorio().0, "bien");
    assert!(t.m.hay()? == discos && t.sobran()?.is_empty());
    Ok(())
}
#[test]
fn la_ultima_copia_arranca() -> Result<(), Error> {
    let t = preparar()?;
    assert_eq!(
        t.p.probar_copia().1,
        "Todavía no hay ninguna copia de seguridad."
    );
    let d = t.copia(1)?.0;
    let discos = t.m.hay()?;
    let limpio = |t: &Todo| -> Result<(), Error> {
        assert_eq!(
            (t.m.vivas(), t.m.hay()?),
            (vec![F.to_owned()], discos.clone())
        );
        assert!(t.sobran()?.is_empty() && t.libres()?);
        assert!(ajuste(&t.p.estado()?.bd.0, "comprobacion_marcha")?.is_null());
        assert_eq!(t.fila("e")?.2, "vdi-e");
        Ok(())
    };
    que_conteste(&t)?;
    let (r, texto) = t.p.probar_copia();
    assert!(
        r == "bien"
            && texto.ends_with("se ha recuperado un escritorio en una máquina aparte y arranca."),
        "{texto}"
    );
    limpio(&t)?;
    // Nadie contesta. Se prueba con los dos.
    t.m.fallan(json!({}), json!({}));
    let antes = t.m.veces("crear");
    let (r, texto) = t.p.probar_copia();
    assert!(
        r == "mal" && texto.ends_with("el escritorio recuperado arranca, pero no contesta."),
        "{texto}"
    );
    assert_eq!(t.m.veces("crear"), antes + 2);
    limpio(&t)?;
    // Una pantalla negra no vale.
    que_conteste(&t)?;
    std::fs::write(t.t.path().join("foto"), b"P6 2 1 255\n\0\0\0\0\0\0")?;
    let mut dos = Ensayo::lista().as_array().cloned().unwrap_or_default();
    dos.extend(dos.clone());
    t.m.fallan(json!({"agente":dos}), json!({}));
    assert!(t.p.probar_copia().1.ends_with("pero no da imagen."));
    limpio(&t)?;
    // No cabe a la vez que lo que ha pedido alguien: se retira.
    t.sql("UPDATE escritorios SET ram=16384 WHERE id='f'")?;
    let (r, texto) = t.p.probar_copia();
    assert!(
        r == "luego" && texto.contains("hacía falta la memoria"),
        "{texto}"
    );
    limpio(&t)?;
    t.sql("UPDATE escritorios SET ram=1024 WHERE id='f'")?;
    // Un disco dañado se nota aunque el manifiesto esté en regla.
    for n in ["vdi-e.zst", "vdi-f.zst"] {
        let mut b = std::fs::read(d.join(n))?;
        let medio = b.len() / 2;
        b[medio] ^= 1;
        std::fs::write(d.join(n), b)?;
    }
    assert!(
        t.p.probar_copia()
            .1
            .ends_with("un disco no se ha podido recuperar. Haz otra copia.")
    );
    limpio(&t)?;
    std::fs::write(d.join("manifiesto.json"), b"{")?;
    assert_eq!(t.p.probar_copia().0, "mal");
    Ok(())
}
#[test]
fn quita_lo_que_dejo_una_comprobacion() -> Result<(), Error> {
    let t = preparar()?;
    let v = "vdi-prueba-x-g1.qcow2";
    let dejar = || -> Result<(), Error> {
        t.m.poner(v, &lleno(3), None)?;
        t.m.encendida(E, v);
        t.sql(&format!("INSERT OR IGNORE INTO sobrantes VALUES('{v}');
            INSERT OR REPLACE INTO ajustes VALUES('comprobacion_marcha','{{\"uuid\":\"{E}\",\"volumenes\":[\"{v}\",\"vdi-e\"]}}')"))
    };
    let arrancar = || -> Result<Value, Error> {
        let mut e = t.p.estado()?;
        let Estado { bd, motor, .. } = &mut *e;
        cuidado::preparar(bd, motor, &t.p.datos)?;
        ajuste(&bd.0, "comprobacion_marcha")
    };
    dejar()?;
    // Si no se puede, sigue apuntado.
    t.m.fallan(json!({}), json!({"no_borra":1}));
    assert!(arrancar()?.is_object() && t.sobran()?.contains(&v.to_owned()));
    t.m.fallan(json!({}), json!({}));
    assert!(arrancar()?.is_null());
    // Solo se borran los suyos, diga lo que diga el apunte.
    assert_eq!(
        (t.m.vivas(), t.m.hay()?),
        (
            vec![F.to_owned()],
            ["vdi-base", "vdi-e", "vdi-f"].map(String::from).to_vec()
        )
    );
    assert!(t.sobran()?.is_empty());
    Ok(())
}

/// Lo que lleva escrito el disco, byte a byte.
fn nombra(disco: &str, ruta: &str) -> Result<bool, Error> {
    Ok(std::fs::read(disco)?
        .windows(ruta.len())
        .any(|x| x == ruta.as_bytes()))
}

#[test]
fn recupera_con_el_almacen_en_otra_carpeta() -> Result<(), Error> {
    let mut t = preparar()?;
    let d = t.copia(1)?.0;
    let (antes, vieja) = (t.m.leer(&t.m.ruta("vdi-e"))?, t.m.ruta("vdi-base"));
    // Se rehace el servidor: no queda nada de antes y los discos van a otro sitio.
    let otra = t.t.path().join("otro-almacen");
    std::fs::create_dir(&otra)?;
    std::fs::remove_dir_all(t.t.path().join("almacen"))?;
    let (m, kvm) = Ensayo::nuevo(&otra)?;
    (t.m, t.p.estado()?.motor) = (m, Central::Real(Box::new(Real::nuevo(kvm)?)));
    t.sql("DELETE FROM escritorios; DELETE FROM plantillas;")?;
    t.recuperar(&d, "e")?;
    let disco = t.m.ruta(&t.fila("e")?.2);
    assert_eq!(t.m.leer(&disco)?, antes);
    assert!(nombra(&disco, &t.m.ruta("vdi-base"))? && !nombra(&disco, &vieja)?);
    Ok(())
}

#[test]
fn recupera_despues_de_mover_su_plantilla_de_almacen() -> Result<(), Error> {
    let mut t = preparar()?;
    let d = t.copia(1)?.0;
    let (antes, vieja) = (t.m.leer(&t.m.ruta("vdi-e"))?, t.m.ruta("vdi-base"));
    let (grande, datos) = (t.t.path().join("grande"), t.t.path().join("registro"));
    std::fs::create_dir_all(grande.join("discos"))?;
    std::fs::create_dir(&datos)?;
    let senal = "0".repeat(32);
    std::fs::write(grande.join(SENAL), &senal)?;
    let admitidos = json!({"admitidos":{"Grande":[senal, grande]},"usos":{},"discos":{}});
    std::fs::write(datos.join("almacenes.json"), admitidos.to_string())?;
    let reg = Almacenes::abrir(&format!("Grande={}", grande.display()), &datos, &datos);
    let nueva = grande.join("discos/vdi-base");
    std::fs::rename(&vieja, &nueva)?;
    reg.intencion("vdi-base", "Grande");
    let (m, kvm) = Ensayo::con(&t.t.path().join("almacen"), Some(reg))?;
    (t.m, t.p.estado()?.motor) = (m, Central::Real(Box::new(Real::nuevo(kvm)?)));
    t.recuperar(&d, "e")?;
    let disco = t.m.ruta(&t.fila("e")?.2);
    assert_eq!(t.m.leer(&disco)?, antes);
    let nueva = nueva.to_str().ok_or("Ruta rara.")?;
    assert!(nombra(&disco, nueva)? && !nombra(&disco, &vieja)?);
    Ok(())
}

/// El portal que arranca sobre los datos y el almacén que dejó el anterior, con `e` parado y `f` en marcha.
fn reabrir(dir: &Path) -> Result<(Arc<PortalSolo>, Ensayo), Error> {
    let p = PortalSolo::abrir(&dir.join("datos/portal.db"), || Ok(None))?;
    let (m, kvm) = Ensayo::nuevo(&dir.join("almacen"))?;
    m.encendida(F, "vdi-f");
    m.estado("llenar", json!(m.ruta("vdi-f")));
    // La orden de libvirt sigue viva aunque el portal no esté.
    m.fallan(json!({"ocupada":[{"bien":1}]}), json!({}));
    // Lo que se hace al conectar con libvirt de verdad.
    faenas::soltar_copias(&kvm, &p.estado()?.bd.0)?;
    p.estado()?.motor = Central::Real(Box::new(Real::nuevo(kvm)?));
    Ok((Arc::new(p), m))
}

/// El proceso que se muere. Solo hace algo cuando lo llama la prueba de abajo.
#[test]
fn copia_que_se_corta() -> Result<(), Error> {
    if let Some(dir) = std::env::var_os("PUPITRE_CARPETA_CORTADA") {
        reabrir(Path::new(&dir))?.0.hacer_copia("ana")?;
    }
    Ok(())
}

#[test]
fn matar_el_portal_en_cada_corte_no_deja_restos() -> Result<(), Error> {
    use std::os::unix::process::ExitStatusExt;
    for paso in [
        "copia-apuntada",
        "copia-a-medias",
        "copia-hecha",
        "copia-bajando",
        "copia-leida",
        "copia-sin-temporal",
        "copia-entera",
        "copia-nombrada",
        "copia-podando",
    ] {
        let t = preparar()?;
        if paso == "copia-podando" {
            t.sql("INSERT INTO ajustes VALUES('copias','{\"conservar\":1}')")?;
        }
        let (vieja, m) = t.copia(1)?;
        let dir = t.t.path().to_owned();
        drop(t.p);
        let hijo = std::process::Command::new(std::env::current_exe()?)
            .args(["copia_que_se_corta", "--test-threads=1"])
            .env("PUPITRE_CARPETA_CORTADA", &dir)
            .env("PUPITRE_CORTE", paso)
            .output()?;
        assert_eq!(hijo.status.signal(), Some(6), "{paso}: no se ha cortado");

        let (p, ensayo) = reabrir(&dir)?;
        let t = Todo {
            m: ensayo,
            p,
            t: t.t,
        };
        assert_eq!(t.m.hay()?, ["vdi-base", "vdi-e", "vdi-f"], "{paso}");
        assert!(t.sobran()?.is_empty(), "{paso}: {:?}", t.sobran()?);
        for (n, v) in ["vdi-base", "vdi-e", "vdi-f"].into_iter().enumerate() {
            assert_eq!(t.m.leer(&t.m.ruta(v))?, lleno(n as u8), "{paso}: {v}");
        }
        for x in t.p.carpeta_de_copias()?.read_dir()? {
            let x = x?.file_name();
            let x = x.to_str().unwrap_or_default();
            assert!(formato::es_copia(x), "{paso}: queda {x}");
        }
        // La de antes sigue entera y la cortada solo está si ya tenía su nombre, también entera.
        let copias = t.copias()?;
        let nueva = matches!(paso, "copia-nombrada");
        let podada = paso == "copia-podando";
        assert_eq!(copias.len(), 1 + usize::from(nueva), "{paso}: {copias:?}");
        assert_eq!(copias.contains(&vieja), !podada, "{paso}");
        let marcha = Marcha {
            corte: &t.p.copias.corte,
            sigue: &|_| (),
        };
        for d in &copias {
            let x = Manifiesto::leer(d)?;
            assert!(
                formato::comprobar(d, x.archivos(), &marcha)?.is_empty(),
                "{paso}"
            );
            assert_eq!(x.discos.len(), m.discos.len(), "{paso}");
        }
        // Y la siguiente se hace con normalidad.
        t.m.fallan(json!({}), json!({}));
        t.p.hacer_copia("ana")?;
        assert!(t.sobran()?.is_empty() && t.libres()?, "{paso}");
    }
    Ok(())
}

#[test]
fn lo_que_quedo_a_medias_sin_la_carpeta_se_quita_en_la_siguiente() -> Result<(), Error> {
    let t = preparar()?;
    let c = t.p.carpeta_de_copias()?;
    let resto = formato::a_medias(&c, "copia-20200101-000000");
    std::fs::create_dir(&resto)?;
    std::fs::create_dir(c.join(".otra.a-medias"))?;
    t.p.hacer_copia("ana")?;
    assert!(!resto.exists() && c.join(".otra.a-medias").exists());
    Ok(())
}
