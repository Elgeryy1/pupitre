//! La cola y la lista de trabajos por HTTP, con el motor de verdad sobre el libvirt de mentira.
use super::*;
use crate::solo::{central, colas::Carril, trabajos};

/// «otra» es de administración, «alu» es alumnado con escritorios f0…f{n} y «ajeno», un docente que no lleva a nadie.
async fn banco(n: usize) -> Result<Banco, Error> {
    let mut sql = format!(
        "UPDATE personas SET rol='admin' WHERE id=77;
        INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,cambiar,creado) SELECT 88,'alu','Alu','Z','alumno',clave,0,0 FROM personas LIMIT 1;
        INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,cambiar,creado) SELECT 99,'ajeno','Ajeno','B','docente',clave,0,0 FROM personas LIMIT 1;
        INSERT INTO sesiones(huella,persona,caduca) VALUES('{}',88,9e9),('{}',99,9e9);
        INSERT OR REPLACE INTO cuotas(ambito,clave,datos) VALUES('rol','alumno','{{\"escritorios\":99,\"marcha\":99}}');",
        huella("alu"),
        huella("ajeno"),
    );
    for i in 0..n {
        sql.push_str(&format!(
            "INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so)
             VALUES('f{i}','F{i}',88,88,'base','00000000-0000-0000-0000-{i:012}','vdi-f{i}',64,1,'aislada','apagado',0,'linux');"
        ));
    }
    let mut b = Banco::nuevo(&sql).await?;
    let discos = b.carpeta.path().join("discos");
    let discos = discos.to_str().ok_or("Ruta rara.")?;
    let maquinas = (0..n)
        .map(|i| {
            let uuid = format!("00000000-0000-0000-0000-{i:012}");
            let xml = format!(
                "<domain><name>vdi-f{i}-g1</name><uuid>{uuid}</uuid><devices><disk type='file'>\
                 <source file='{discos}/vdi-f{i}'/><target dev='vda'/></disk></devices></domain>"
            );
            (uuid, xml)
        })
        .collect();
    let (k, maquinas, pozo) = crate::motor::real::de_prueba_definiendo(discos, maquinas)?;
    b.portal.estado()?.motor = central::Central::Real(Box::new(central::Real::nuevo(k)?));
    (b.maquinas, b.discos) = (maquinas, pozo);
    b.discos.almacen_paciente().disco_vacio("vdi-base", 1)?;
    for i in 0..n {
        let disco = format!("vdi-f{i}");
        b.discos.almacen_paciente().disco_vacio(&disco, 1)?;
    }
    renovar(&b.portal)?;
    Ok(b)
}

impl Banco {
    async fn orden(&self, quien: &str, id: &str, que: &str) -> Result<u16, Error> {
        let ruta = format!("escritorios/{id}/{que}");
        let (s, r) = self.pedir(quien, "POST", &ruta, json!({})).await?;
        if s != 200 {
            eprintln!("{quien} {que} {id}: {s} {r}");
        }
        Ok(s)
    }
    async fn lista(&self, quien: &str) -> Result<Vec<Value>, Error> {
        let (s, r) = self.pedir(quien, "GET", "trabajos", json!({})).await?;
        assert_eq!(s, 200, "{r}");
        Ok(r["trabajos"].as_array().cloned().unwrap_or_default())
    }
    /// El trabajo más reciente de ese escritorio.
    async fn trabajo(&self, quien: &str, nombre: &str) -> Result<Value, Error> {
        let l = self.lista(quien).await?;
        Ok(l.into_iter()
            .find(|t| t["nombre"] == nombre)
            .ok_or("Sin trabajo.")?)
    }
    async fn hacer(&self, quien: &str, t: &Value, que: &str) -> Result<u16, Error> {
        let ruta = format!("trabajos/{}/{que}", t["id"]);
        Ok(self.pedir(quien, "POST", &ruta, json!({})).await?.0)
    }
    fn estado_de(&self, id: &str) -> Result<String, Error> {
        self.uno(&format!("SELECT estado FROM escritorios WHERE id='{id}'"))
    }
    /// Un obrero que coge la primera orden de inicio y se queda con ella: así hay cola sin depender del tiempo.
    fn coger_un_inicio(&self) -> Result<(), Error> {
        let r = self.portal.real()?;
        r.cola.sacar(Carril::Iniciar).ok_or("No hay inicios.")?;
        Ok(())
    }
}

#[tokio::test(flavor = "multi_thread")]
async fn cola_permisos_cancelar_y_reinicio() -> Result<(), Error> {
    let b = banco(3).await?;
    trabajos::abrir(&b.portal)?;
    for id in ["f0", "f1", "f2"] {
        assert_eq!(b.orden("alu", id, "encender").await?, 200);
    }
    b.coger_un_inicio()?;
    // El puesto sale en la tarjeta, sin decir quién va delante.
    let (_, r) = b.pedir("alu", "GET", "estado", json!({})).await?;
    let puestos: Vec<_> = r["escritorios"]
        .as_array()
        .ok_or("Sin lista.")?
        .iter()
        .map(|e| e["cola"].as_i64())
        .collect();
    assert_eq!(puestos, [None, Some(1), Some(2)], "{r}");
    // Cada cual ve lo suyo.
    assert_eq!(b.lista("alu").await?.len(), 3);
    assert_eq!(b.lista("otra").await?.len(), 3);
    assert_eq!(b.lista("ajeno").await?.len(), 0);
    let (uno, dos) = (b.trabajo("alu", "F0").await?, b.trabajo("alu", "F1").await?);
    assert_eq!(
        (uno["estado"].as_str(), dos["puesto"].as_i64()),
        (Some("marcha"), Some(1))
    );
    assert_eq!(b.hacer("ajeno", &dos, "cancelar").await?, 404);
    assert_eq!(b.hacer("alu", &uno, "cancelar").await?, 409);
    assert_eq!(b.hacer("alu", &dos, "cancelar").await?, 200);
    assert_eq!(b.estado_de("f1")?, "apagado");
    assert_eq!(b.hacer("alu", &dos, "cancelar").await?, 409);
    assert!(
        !b.portal
            .real()?
            .ocupado("00000000-0000-0000-0000-000000000001")
    );
    // Lo que pide administración no lo cancela el alumnado.
    assert_eq!(b.orden("otra", "f1", "encender").await?, 200);
    let t = b.trabajo("alu", "F1").await?;
    assert_eq!(t["cancelar"], false);
    assert_eq!(b.hacer("alu", &t, "cancelar").await?, 403);
    // Parar deja sin efecto el inicio que esperaba.
    assert_eq!(b.orden("alu", "f2", "apagar").await?, 200);
    let f2: Vec<_> = b
        .lista("alu")
        .await?
        .into_iter()
        .filter(|t| t["nombre"] == "F2")
        .map(|t| (t["que"].clone(), t["estado"].clone()))
        .collect();
    assert_eq!(f2[0], (json!("Parar"), json!("espera")));
    assert_eq!(f2[1], (json!("Iniciar"), json!("cancelado")));
    // El portal se reinicia: la cola se pierde y se dice.
    {
        let k = b.portal.real()?.kvm;
        b.portal.estado()?.motor = Central::Real(Box::new(central::Real::nuevo(k)?));
    }
    trabajos::abrir(&b.portal)?;
    let perdido = b.trabajo("alu", "F1").await?;
    assert_eq!(perdido["estado"], "perdido", "{perdido}");
    assert_eq!(b.estado_de("f1")?, "apagado");
    let aviso: String = b.uno("SELECT aviso FROM escritorios WHERE id='f1'")?;
    assert!(aviso.starts_with("El portal se ha reiniciado"), "{aviso}");
    // Reintentar vuelve a comprobar la cuota de ahora.
    let cuota = |marcha: u32| -> Result<(), Error> {
        b.portal.estado()?.bd.0.execute(
            "UPDATE cuotas SET datos=? WHERE ambito='rol' AND clave='alumno'",
            [json!({"escritorios":99,"marcha":marcha}).to_string()],
        )?;
        Ok(())
    };
    cuota(0)?;
    assert_eq!(b.hacer("alu", &perdido, "reintentar").await?, 409);
    assert_eq!(b.estado_de("f1")?, "apagado");
    cuota(99)?;
    assert_eq!(b.hacer("ajeno", &perdido, "reintentar").await?, 404);
    assert_eq!(b.hacer("alu", &perdido, "reintentar").await?, 200);
    assert_eq!(b.hacer("alu", &perdido, "reintentar").await?, 409);
    assert_eq!(b.estado_de("f1")?, "arrancando");
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn restaurar_en_espera_se_cancela_sin_tocar_nada() -> Result<(), Error> {
    let b = banco(1).await?;
    trabajos::abrir(&b.portal)?;
    assert_eq!(b.orden("alu", "f0", "restaurar").await?, 200);
    assert_eq!(b.estado_de("f0")?, "restaurando");
    let t = b.trabajo("alu", "F0").await?;
    assert_eq!(
        (t["que"].as_str(), t["estado"].as_str()),
        (Some("Restaurar"), Some("espera"))
    );
    assert_eq!(b.hacer("alu", &t, "cancelar").await?, 200);
    assert_eq!(b.estado_de("f0")?, "apagado");
    let volumen: String = b.uno("SELECT volumen FROM escritorios WHERE id='f0'")?;
    assert_eq!(volumen, "vdi-f0");
    // Pedido otra vez y con los obreros en marcha, sale.
    assert_eq!(b.orden("alu", "f0", "restaurar").await?, 200);
    b.portal.vigilar_motor()?;
    b.hasta(|| b.estado_de("f0").is_ok_and(|e| e == "apagado"))
        .await?;
    for _ in 0..100 {
        if b.trabajo("alu", "F0").await?["estado"] == "hecho" {
            return Ok(());
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    Err("La restauración no queda apuntada.".into())
}

#[tokio::test(flavor = "multi_thread")]
async fn muchas_ordenes_a_la_vez_y_una_que_falla() -> Result<(), Error> {
    let b = banco(30).await?;
    b.maquinas.poner(
        json!({"maquinas":{}}),
        json!({"crear":[{"mal":[1,"no se puede"]}]}),
    );
    b.portal.vigilar_motor()?;
    assert_eq!(b.orden("alu", "f0", "encender").await?, 200);
    b.hasta(|| b.estado_de("f0").is_ok_and(|e| e == "error"))
        .await?;
    let mut t = b.trabajo("alu", "F0").await?;
    for _ in 0..100 {
        if t["estado"] == "fallo" {
            break;
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
        t = b.trabajo("alu", "F0").await?;
    }
    assert_eq!(
        (t["estado"].as_str(), t["reintentar"].as_bool()),
        (Some("fallo"), Some(true)),
        "{t}"
    );
    assert_eq!(b.hacer("alu", &t, "reintentar").await?, 200);
    // Treinta máquinas, con inicios, paradas y forzados mezclados.
    let mut pendientes = tokio::task::JoinSet::new();
    let b = Arc::new(b);
    for i in 0..30 {
        let b = b.clone();
        pendientes.spawn(async move {
            let id = format!("f{i}");
            let mut l = vec![];
            for que in ["encender", "apagar", "forzar"] {
                l.push(b.orden("alu", &id, que).await.map_err(|e| e.to_string()));
            }
            l
        });
    }
    while let Some(r) = pendientes.join_next().await {
        for codigo in r? {
            assert!(codigo? < 500);
        }
    }
    for _ in 0..600 {
        let l = b.lista("otra").await?;
        let quietos = l
            .iter()
            .all(|t| !matches!(t["estado"].as_str(), Some("espera" | "marcha")));
        let libres = (0..30).all(|i| {
            b.portal
                .real()
                .is_ok_and(|r| !r.ocupado(&format!("00000000-0000-0000-0000-{i:012}")))
        });
        if quietos
            && libres
            && (0..30).all(|i| b.estado_de(&format!("f{i}")).is_ok_and(|e| e == "apagado"))
        {
            return Ok(());
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    Err(format!("No terminan: {:?}", b.lista("otra").await?).into())
}

/// Se para justo cuando algo acaba de dejar `id` en `como` y, ahí, lo enciende: tiene que poder.
/// `pedir` es lo que lo pone a trabajar.
async fn se_enciende_al_publicarse(
    b: &Banco,
    id: &str,
    como: &str,
    pedir: (&str, String, Value),
) -> Result<(), Error> {
    let (avisa, avisado) = std::sync::mpsc::channel();
    let (sigue, espera) = std::sync::mpsc::channel::<()>();
    let (p, escritorio, como) = (b.portal.clone(), id.to_owned(), como.to_owned());
    let mut hecho = false;
    *b.portal.real()?.cola.pausa.lock().expect("pausa") = Some(Box::new(move || {
        let estado: Option<String> = p.estado().ok().and_then(|e| {
            let sql = "SELECT estado FROM escritorios WHERE id=?";
            e.bd.0.query_row(sql, [&escritorio], |f| f.get(0)).ok()
        });
        if !hecho && estado.as_deref() == Some(como.as_str()) {
            hecho = true;
            let _ = avisa.send(());
            let _ = espera.recv_timeout(Duration::from_secs(20));
        }
    }));
    let (quien, ruta, datos) = pedir;
    let (s, r) = b.pedir(quien, "POST", &ruta, datos).await?;
    assert!(s == 200 || s == 202, "{ruta}: {s} {r}");
    tokio::task::block_in_place(|| avisado.recv_timeout(Duration::from_secs(30)))?;
    assert_eq!(b.orden("alu", id, "encender").await?, 200, "{ruta}");
    sigue.send(())?;
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn lo_que_se_ve_apagado_se_puede_encender_al_acabar_de_restaurar() -> Result<(), Error> {
    let b = banco(1).await?;
    trabajos::abrir(&b.portal)?;
    b.portal.vigilar_motor()?;
    let pedir = ("alu", "escritorios/f0/restaurar".into(), json!({}));
    se_enciende_al_publicarse(&b, "f0", "apagado", pedir).await
}

#[tokio::test(flavor = "multi_thread")]
async fn lo_que_se_ve_apagado_se_puede_encender_al_guardar_un_punto() -> Result<(), Error> {
    let b = banco(1).await?;
    trabajos::abrir(&b.portal)?;
    b.portal.vigilar_motor()?;
    let pedir = ("alu", "discos/f0/puntos".into(), json!({"nombre":"Antes"}));
    se_enciende_al_publicarse(&b, "f0", "apagado", pedir).await
}

#[tokio::test(flavor = "multi_thread")]
async fn una_orden_que_falla_se_puede_repetir_en_cuanto_se_ve() -> Result<(), Error> {
    let b = banco(1).await?;
    b.maquinas.poner(
        json!({"maquinas":{}}),
        json!({"crear":[{"mal":[1,"no se puede"]}]}),
    );
    trabajos::abrir(&b.portal)?;
    b.portal.vigilar_motor()?;
    let pedir = ("alu", "escritorios/f0/encender".into(), json!({}));
    se_enciende_al_publicarse(&b, "f0", "error", pedir).await
}

#[tokio::test(flavor = "multi_thread")]
async fn libvirt_caido_se_entiende_y_se_sale_solo() -> Result<(), Error> {
    const NO: &str = "El programa que mueve los escritorios no contesta.";
    let b = banco(2).await?;
    b.portal.vigilar_motor()?;
    let aviso =
        |id: &str| b.uno::<String>(&format!("SELECT aviso FROM escritorios WHERE id='{id}'"));
    let es = |id: &str, estado: &str| b.estado_de(id).is_ok_and(|e| e == estado);
    let rota = |que: &str, texto: &str| {
        b.maquinas.fallar(json!({que:[{"mal":[38,texto]}]}));
    };

    // Encender: se queda parado, no roto, y dice por qué.
    rota(
        "crear",
        "Failed to connect socket to '/x': No such file or directory",
    );
    assert_eq!(b.orden("alu", "f0", "encender").await?, 200);
    b.hasta(|| es("f0", "apagado")).await?;
    assert!(aviso("f0")?.starts_with(NO), "{}", aviso("f0")?);
    let t = b.trabajo("alu", "F0").await?;
    assert_eq!(t["estado"], "fallo", "{t}");
    assert!(t.to_string().contains(NO), "{t}");
    // Vuelve: se pide otra vez y arranca.
    assert_eq!(b.orden("alu", "f0", "encender").await?, 200);
    b.hasta(|| es("f0", "listo")).await?;
    assert_eq!(aviso("f0")?, "");

    // Apagar: sigue en marcha, como estaba.
    // Libvirt entero: ni siquiera se puede preguntar qué hay en marcha.
    let mal = json!({"mal":[38,"End of file while reading data: Input/output error"]});
    let mal = vec![mal; 500];
    b.maquinas.fallar(json!({"buscar":mal.clone(),"lista":mal}));
    assert_eq!(b.orden("alu", "f0", "apagar").await?, 200);
    b.hasta(|| aviso("f0").is_ok_and(|a| a.starts_with(NO)))
        .await?;
    b.maquinas.fallar(json!({}));
    tokio::time::sleep(Duration::from_millis(1500)).await; // una vuelta de la vigilancia
    assert_eq!(b.estado_de("f0")?, "listo");

    // Crear y restaurar: se quedan pendientes. Con libvirt entero caído no se gastan intentos, por muchos que pasen.
    let _ = b.portal.descanso.set(Duration::from_millis(100));
    let caido = || {
        let mal = vec![json!({"mal":[38,"Cannot recv data: Connection reset by peer"]}); 500];
        b.maquinas.fallar(json!({"buscar":mal.clone(),"lista":mal}));
        b.discos.fallar(json!({"caido":1}));
    };
    let vuelve = || {
        b.maquinas.fallar(json!({}));
        b.discos.fallar(json!({}));
    };
    let pedir = |sql: &str| -> Result<(), Error> {
        b.portal.estado()?.bd.0.execute(sql, [])?;
        Ok(())
    };
    let dos_segundos = || tokio::time::sleep(Duration::from_secs(2));
    caido();
    pedir("UPDATE escritorios SET estado='creando',volumen='vdi-nuevo' WHERE id='f1'")?;
    b.hasta(|| aviso("f1").is_ok_and(|a| a.starts_with(NO)))
        .await?;
    dos_segundos().await;
    assert_eq!(b.estado_de("f1")?, "creando");
    vuelve();
    b.hasta(|| es("f1", "apagado")).await?;
    assert_eq!(aviso("f1")?, "");

    // El motor contesta a lo demás y es ese intento el que lo deja mudo: a la tercera se deja.
    for (estado, id, que) in [
        ("creando", "f1", "preparar"),
        ("restaurando", "f0", "restaurar"),
    ] {
        b.discos.fallar(json!({"caido":1}));
        b.maquinas.fallar(json!({}));
        let volumen = if id == "f1" {
            ",volumen='vdi-otro'"
        } else {
            ""
        };
        pedir(&format!(
            "UPDATE escritorios SET estado='{estado}'{volumen} WHERE id='{id}'"
        ))?;
        b.hasta(|| es(id, "error")).await?;
        let dicho = aviso(id)?;
        assert!(
            dicho.starts_with(&format!("No se ha podido {que}"))
                && dicho.contains("No se repetirá"),
            "{dicho}"
        );
        // Ya no se repite, aunque vuelva a ir bien.
        vuelve();
        dos_segundos().await;
        assert_eq!(b.estado_de(id)?, "error");
    }
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn el_borrado_que_se_rinde_se_puede_pedir_otra_vez() -> Result<(), Error> {
    let b = banco(4).await?;
    b.portal.vigilar_motor()?;
    let _ = b.portal.descanso.set(Duration::from_millis(100));
    let pon = |sql: &str| -> Result<(), Error> {
        b.portal.estado()?.bd.0.execute(sql, [])?;
        Ok(())
    };
    let guardar = |horas: u32| {
        pon(&format!(
            "INSERT OR REPLACE INTO ajustes VALUES('papelera','{{\"horas\":{horas}}}')"
        ))
    };
    let cuantos = |tabla: &str, donde: &str| {
        b.uno::<i64>(&format!("SELECT count(*) FROM {tabla} WHERE {donde}"))
    };
    let disco = |id: &str| b.carpeta.path().join("discos").join(format!("vdi-{id}"));
    let aviso =
        |id: &str| b.uno::<String>(&format!("SELECT aviso FROM escritorios WHERE id='{id}'"));
    let borrar = async |id: &str| -> Result<(), Error> {
        let ruta = format!("escritorios/{id}");
        let (s, r) = b.pedir("alu", "DELETE", &ruta, json!({})).await?;
        assert_eq!(s, 200, "{r}");
        Ok(())
    };
    // En marcha, y apagarlo a la fuerza es justo lo que deja mudo a libvirt: a la tercera se deja.
    let rendirse = async |id: &str| -> Result<(), Error> {
        assert_eq!(b.orden("alu", id, "encender").await?, 200);
        b.hasta(|| b.estado_de(id).is_ok_and(|e| e == "listo"))
            .await?;
        let mal = vec![json!({"mal":[38,"Cannot recv data: Connection reset by peer"]}); 500];
        b.maquinas
            .fallar(json!({"destruir con cuidado":mal.clone(),"destruir":mal}));
        borrar(id).await?;
        b.hasta(|| b.estado_de(id).is_ok_and(|e| e == "error"))
            .await?;
        let dicho = aviso(id)?;
        assert!(dicho.starts_with("No se ha podido eliminar"), "{dicho}");
        b.maquinas.fallar(json!({}));
        tokio::time::sleep(Duration::from_secs(2)).await;
        // Sigue encendido de verdad, así que la vigilancia lo enseña como está; el porqué no se pierde.
        let (estado, dicho) = (b.estado_de(id)?, aviso(id)?);
        assert!(
            estado == "listo" || estado == "error",
            "no se repite solo: {estado}"
        );
        assert!(
            dicho.starts_with("No se ha podido eliminar"),
            "{estado} {dicho}"
        );
        assert!(disco(id).exists());
        Ok(())
    };
    // El repaso de cada medio minuto, a mano.
    let repasar = || -> Result<(), Error> {
        let mut e = b.portal.estado()?;
        let crate::solo::Estado { bd, motor, .. } = &mut *e;
        crate::solo::bajas::retomar(bd, motor, crate::solo::segundos()?)
    };
    let fuera = async |id: &str| -> Result<(), Error> {
        b.hasta(|| cuantos("escritorios", &format!("id='{id}'")).is_ok_and(|n| n == 0))
            .await?;
        assert_eq!(cuantos("papelera", &format!("objeto='{id}'"))?, 0);
        b.hasta(|| !disco(id).exists()).await
    };

    // Sin papelera: desde «Error», eliminar lo borra de verdad y deja de contar.
    guardar(0)?;
    rendirse("f0").await?;
    assert_eq!(cuantos("escritorios", "dueno=88")?, 4);
    borrar("f0").await?;
    fuera("f0").await?;
    assert_eq!(cuantos("escritorios", "dueno=88")?, 3);

    // Con papelera: desde «Error» va a ella, una sola vez, y de allí se va del todo.
    rendirse("f1").await?;
    guardar(168)?;
    borrar("f1").await?;
    b.hasta(|| b.estado_de("f1").is_ok_and(|e| e == "papelera"))
        .await?;
    assert_eq!(cuantos("papelera", "objeto='f1'")?, 1);
    let ficha = b.uno::<i64>("SELECT id FROM papelera WHERE objeto='f1'")?;
    let ruta = format!("papelera/{ficha}");
    let (s, r) = b.pedir("alu", "DELETE", &ruta, json!({})).await?;
    assert_eq!(s, 200, "{r}");
    repasar()?;
    fuera("f1").await?;

    // Los repasos que eliminan solos (quien se ha dado de baja, un despliegue que se quita) no lo vuelven a coger.
    guardar(0)?;
    rendirse("f2").await?;
    rendirse("f3").await?;
    pon(
        "INSERT INTO despliegues(id,nombre,categoria,creado,borrando) VALUES('d1','D','alumno',0,1)",
    )?;
    pon("UPDATE escritorios SET despliegue='d1' WHERE id='f3'")?;
    for _ in 0..3 {
        let mut e = b.portal.estado()?;
        let crate::solo::Estado { bd, motor, .. } = &mut *e;
        crate::solo::despliegues::seguir(bd, motor, crate::solo::segundos()?)?;
    }
    tokio::time::sleep(Duration::from_secs(1)).await;
    assert_eq!(
        cuantos("escritorios", "id='f3' AND estado<>'borrando'")?,
        1,
        "el despliegue"
    );
    pon("INSERT INTO bajas(tipo,clave) VALUES('persona','88')")?;
    for _ in 0..4 {
        repasar()?;
        tokio::time::sleep(Duration::from_millis(500)).await;
    }
    assert_eq!(
        cuantos("escritorios", "id='f2' AND estado<>'borrando'")?,
        1,
        "la baja"
    );
    // A mano sí: es lo que dice el aviso.
    let (s, r) = b
        .pedir("otra", "DELETE", "escritorios/f2", json!({}))
        .await?;
    assert_eq!(s, 200, "{r}");
    fuera("f2").await?;
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn lo_de_una_baja_o_un_despliegue_se_vuelve_a_probar_una_vez_al_dia() -> Result<(), Error> {
    let b = banco(2).await?;
    b.portal.vigilar_motor()?;
    let _ = b.portal.descanso.set(Duration::from_millis(100));
    let pon = |sql: &str| -> Result<(), Error> {
        b.portal.estado()?.bd.0.execute(sql, [])?;
        Ok(())
    };
    let repasar = |cuando: std::time::Instant| -> Result<(), Error> {
        {
            let mut e = b.portal.estado()?;
            let crate::solo::Estado { bd, motor, .. } = &mut *e;
            let ahora = crate::solo::segundos()?;
            crate::solo::bajas::retomar(bd, motor, ahora)?;
            crate::solo::despliegues::seguir(bd, motor, ahora)?;
        }
        b.portal.repasar_rendidos(cuando)
    };
    let mudo = || {
        let mal = vec![json!({"mal":[38,"Cannot recv data: Connection reset by peer"]}); 500];
        b.maquinas
            .fallar(json!({"destruir con cuidado":mal.clone(),"destruir":mal}));
    };
    for id in ["f0", "f1"] {
        assert_eq!(b.orden("alu", id, "encender").await?, 200);
        b.hasta(|| b.estado_de(id).is_ok_and(|e| e == "listo"))
            .await?;
    }
    pon("INSERT OR REPLACE INTO ajustes VALUES('papelera','{\"horas\":0}')")?;
    mudo();
    for id in ["f0", "f1"] {
        let ruta = format!("escritorios/{id}");
        let (s, r) = b.pedir("alu", "DELETE", &ruta, json!({})).await?;
        assert_eq!(s, 200, "{r}");
        b.hasta(|| {
            b.uno::<String>(&format!("SELECT aviso FROM escritorios WHERE id='{id}'"))
                .is_ok_and(|a| a.contains("No se repetirá"))
        })
        .await?;
    }
    pon(
        "INSERT INTO despliegues(id,nombre,categoria,creado,borrando) VALUES('d1','D','alumno',0,1)",
    )?;
    pon("UPDATE escritorios SET despliegue='d1' WHERE id='f1'")?;
    pon("INSERT INTO bajas(tipo,clave) VALUES('persona','88')")?;

    // Antes de tiempo no se toca nada, y administración ve qué falta y por qué.
    let intentos = b.maquinas.diario("destruir con cuidado").len();
    for _ in 0..3 {
        repasar(std::time::Instant::now())?;
        tokio::time::sleep(Duration::from_millis(500)).await;
    }
    assert_eq!(b.maquinas.diario("destruir con cuidado").len(), intentos);
    let dicho = b.uno::<String>("SELECT aviso FROM bajas WHERE clave='88'")?;
    assert!(
        dicho.starts_with("Falta borrar «F0»") && dicho.contains("una vez al día"),
        "{dicho}"
    );
    let (_, r) = b.pedir("otra", "GET", "estado", json!({})).await?;
    let d = r["despliegues"][0]["pendiente"]
        .as_str()
        .unwrap_or_default();
    assert!(d.starts_with("Falta borrar "), "{r}");

    // Al día siguiente lo intenta las mismas tres veces y, si sigue mudo, lo vuelve a dejar.
    let manana = std::time::Instant::now() + Duration::from_secs(25 * 3600);
    b.portal.repasar_rendidos(manana)?;
    // Como el repaso de cada medio minuto: uno que la vigilancia tenga «arrancando» se coge en la vuelta siguiente.
    b.hasta(|| {
        let _ = repasar(std::time::Instant::now());
        b.uno::<i64>("SELECT count(*) FROM escritorios WHERE aviso LIKE '%No se repetirá%'")
            .is_ok_and(|n| n == 2)
    })
    .await?;
    tokio::time::sleep(Duration::from_millis(500)).await;
    assert_eq!(
        b.maquinas.diario("destruir con cuidado").len(),
        intentos * 2
    );

    // Al otro, con el motor bien, se borra solo.
    b.maquinas.fallar(json!({}));
    b.portal
        .repasar_rendidos(manana + Duration::from_secs(25 * 3600))?;
    b.hasta(|| {
        let _ = repasar(std::time::Instant::now());
        b.uno::<i64>("SELECT count(*) FROM escritorios WHERE id IN('f0','f1')")
            .is_ok_and(|n| n == 0)
    })
    .await?;
    Ok(())
}

#[tokio::test(flavor = "multi_thread")]
async fn lo_de_una_baja_se_vuelve_a_probar_al_arrancar() -> Result<(), Error> {
    let sql = format!(
        "INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,cambiar,creado) SELECT 88,'ido','Ido','Z','alumno',clave,0,0 FROM personas LIMIT 1;
        INSERT INTO escritorios(id,nombre,dueno,creador,plantilla,uuid,volumen,ram,cpu,red,estado,creado,so,aviso)
        VALUES('z','Z',88,88,'base','00000000-0000-0000-0000-000000000099','vdi-z',64,1,'aislada','error',0,'linux','{}');
        INSERT INTO bajas(tipo,clave) VALUES('persona','88');",
        crate::solo::faenas::borrado_rendido()
    );
    let b = Banco::nuevo(&sql).await?;
    assert_eq!(
        b.uno::<i64>("SELECT count(*) FROM escritorios WHERE id='z'")?,
        0
    );
    Ok(())
}
