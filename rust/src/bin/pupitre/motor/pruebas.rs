use super::*;

#[test]
fn ciclo_de_vida() {
    let mut f = Finales::new();
    for (nombre, que, detalle, esperado) in [
        ("vdi2-a", 5, 0, None),
        ("vdi-a", 5, 0, Some(true)),
        ("vdi-a", 2, 0, None),
        ("vdi-a", 5, 1, Some(true)),
        ("vdi-a", 5, 2, Some(false)),
        ("vdi-a", 5, 5, Some(false)),
        ("otro", 2, 0, None),
    ] {
        anotar(
            &mut f,
            "vdi",
            Aviso {
                nombre: nombre.into(),
                uuid: "u".into(),
                que,
                detalle,
            },
        );
        assert_eq!(f.get("u").copied(), esperado);
    }
}

#[test]
fn medidas_repetidas_reinicio_y_ajenas() {
    let mut m = Medidas::default();
    for (ms, ns, esperado) in [
        (0, 0, None),
        (5000, 5_000_000_000, Some(100.)),
        (5100, 5_100_000_000, Some(100.)),
        (10000, 5_100_000_000, Some(2.)),
        (15000, 100, Some(0.)),
    ] {
        assert_eq!(m.cpu("u", Duration::from_millis(ms), ns), esperado);
    }
    let datos = ["otro", "vdi-prueba-1", "otro-2"].map(|nombre| Datos {
        uuid: nombre.into(),
        nombre: nombre.into(),
        gasto: 1,
        real: 20,
        ram: 50,
    });
    assert_eq!(
        m.maquinas(
            datos.into(),
            Duration::from_secs(135),
            &BTreeSet::new(),
            "vdi"
        ),
        json!({"maquinas":[],"ajenas":{"cuantas":2,"ram":100}})
    );
    assert!(m.0.is_empty());
}

#[test]
fn consulta_sin_cambios() -> Result<(), Error> {
    libvirt::preparar()?;
    let c = Connect::open_read_only(Some(URI))?;
    assert_eq!(c.uri()?, URI);
    let escucha = libvirt::escuchar(&c)?;
    escucha.esperar()?;
    let lista = c.list_all_domains(0)?;
    let d = lista.first().ok_or("Falta el dominio de prueba")?;
    let uuid = d.uuid_string()?;
    let aviso = libvirt::simular_aviso(d)?;
    assert_eq!(aviso.uuid, uuid);
    assert_eq!(aviso.nombre, d.name()?);
    assert_eq!(dominio(&c, &uuid)?.ok_or("Sin dominio")?.name()?, d.name()?);
    assert!(dominio(&c, "00000000-0000-0000-0000-000000000000")?.is_none());
    assert!(libvirt::pantalla(d, 0).is_err());
    assert_eq!(
        pantallas(
            "<domain><devices><graphics type='vnc'/><graphics type='spice'/></devices></domain>"
        )?,
        ["vnc", "spice"]
    );
    assert!(pantallas("<domain>").is_err());
    Ok(())
}

// Un libvirt de mentira que apunta las llamadas y falla cuando se le dice. El de Python está en `tests/maquinas_libvirt.py`.
use super::almacen::{Almacen, cerrar, pruebas::Mentira, responder};
use super::kvm::{Definiciones, Kvm, de_lista, ordenar};
use super::maquinas::{Conexion, Maquina, Maquinas, Recurso, Reloj, Res};
use crate::{solo::motor::Motor, xml::redes::Configuracion};
use std::{
    os::fd::OwnedFd,
    sync::mpsc,
    thread::{self, sleep},
};

/// Fallo de libvirt con su código.
#[derive(Debug)]
pub struct Rechazo(pub u32, String);
impl std::fmt::Display for Rechazo {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.1)
    }
}
impl std::error::Error for Rechazo {}

#[derive(Default)]
struct Mundo {
    /// Máquinas, almacenes, redes y filtros.
    estado: Value,
    /// De cada llamada, lo que irá pasando. `null` o nada, lo normal.
    fallos: Value,
    diario: Vec<Value>,
    ms: u64,
}
#[derive(Clone, Default)]
struct Falso(Arc<Mutex<Mundo>>);
impl Falso {
    fn poner(&self, estado: Value, fallos: Value) {
        *cerrar(&self.0) = Mundo {
            estado,
            fallos,
            ..Mundo::default()
        };
    }
    /// Apunta la llamada y hace su efecto, salvo que toque otra cosa.
    fn hacer(
        &self,
        que: &str,
        con: Value,
        normal: Value,
        efecto: impl FnOnce(&mut Value),
    ) -> Res<Value> {
        let mut m = cerrar(&self.0);
        if !matches!(que, "viva" | "estado") {
            m.diario.push(json!([que, con]));
        }
        let toca = match m.fallos[que].as_array_mut() {
            Some(l) if !l.is_empty() => l.remove(0),
            _ => Value::Null,
        };
        let mal = toca["mal"].as_array();
        if toca["nada"].is_null() && (mal.is_none() || toca["hace"] == 1) {
            efecto(&mut m.estado);
        }
        if let Some(m) = mal {
            let codigo = m[0].as_u64().ok_or("Sin código.")?.try_into()?;
            return Err(Rechazo(codigo, m[1].as_str().unwrap_or_default().into()).into());
        }
        Ok(toca.get("bien").cloned().unwrap_or(normal))
    }
    fn simple(&self, que: &str, con: Value) -> Res<()> {
        self.hacer(que, con, Value::Null, |_| {}).map(drop)
    }
    fn claves(&self, de: &str) -> Vec<String> {
        let m = cerrar(&self.0);
        let l = m.estado[de].as_object().into_iter();
        l.flat_map(|l| l.keys().cloned()).collect()
    }
    fn recurso(&self, de: &'static str, nombre: &str) -> Box<dyn Recurso> {
        Box::new(Pieza(self.clone(), de, nombre.into()))
    }
}
fn de_xml(xml: &str, k: &str) -> Res<String> {
    let x = Element::parse(xml.as_bytes())?;
    let t = x.get_child(k).and_then(|x| x.get_text());
    Ok(t.ok_or("Falta un dato.")?.into_owned())
}
struct Pieza(Falso, &'static str, String);
impl Recurso for Pieza {
    fn construir(&self) -> Res<()> {
        self.0.simple("construir", json!(self.2))
    }
    fn siempre(&self) -> Res<()> {
        self.0.simple("siempre", json!(self.2))
    }
    fn activo(&self) -> Res<bool> {
        Ok(cerrar(&self.0.0).estado[self.1][&self.2] == true)
    }
    fn iniciar(&self) -> Res<()> {
        self.0.simple("iniciar", json!(self.2))
    }
}
struct Una(Falso, String);
impl Una {
    fn dato(&self, k: &str) -> Value {
        cerrar(&self.0.0).estado["maquinas"][&self.1][k].clone()
    }
    fn simple(&self, que: &str) -> Res<()> {
        self.0.simple(que, json!(self.1))
    }
    fn quitar(&self, que: &str) -> Res<()> {
        let quita = |e: &mut Value| {
            if let Some(l) = e["maquinas"].as_object_mut() {
                l.remove(&self.1);
            }
        };
        self.0
            .hacer(que, json!(self.1), Value::Null, quita)
            .map(drop)
    }
}
impl Maquina for Una {
    fn uuid(&self) -> Res<String> {
        Ok(self.1.clone())
    }
    fn nombre(&self) -> Res<String> {
        Ok(self.dato("nombre").as_str().ok_or("Sin nombre.")?.into())
    }
    fn xml(&self) -> Res<String> {
        let normal = self.dato("xml");
        let r = self.0.hacer("xml", json!(self.1), normal, |_| {})?;
        Ok(r.as_str().ok_or("Sin XML.")?.into())
    }
    fn estado(&self) -> Res<(u32, u32)> {
        let normal = self.dato("estado");
        let r = self.0.hacer("estado", Value::Null, normal, |_| {})?;
        Ok(serde_json::from_value(r)?)
    }
    fn reanudar(&self) -> Res<()> {
        self.simple("reanudar")
    }
    fn poner_hora(&self, h: Duration) -> Res<()> {
        self.0
            .simple("hora", json!([h.as_secs(), h.subsec_nanos()]))
    }
    fn cambiar(&self, xml: &str) -> Res<()> {
        self.0.simple("cambiar", json!(xml))
    }
    fn apagar(&self, modo: u32) -> Res<()> {
        self.0.simple("apagar", json!(modo))
    }
    fn reiniciar(&self) -> Res<()> {
        self.simple("reiniciar")
    }
    fn reset(&self) -> Res<()> {
        self.simple("reset")
    }
    fn destruir(&self) -> Res<()> {
        self.quitar("destruir")
    }
    fn destruir_con_cuidado(&self) -> Res<()> {
        self.quitar("destruir con cuidado")
    }
    fn olvidar(&self) -> Res<()> {
        self.quitar("olvidar")
    }
    fn agente(&self, orden: &str, segundos: i32) -> Res<String> {
        let r = self
            .0
            .hacer("agente", json!([orden, segundos]), json!("{}"), |_| {})?;
        Ok(r.as_str().map_or_else(|| r.to_string(), str::to_owned))
    }
    fn tope_agente(&self, segundos: i32) -> Res<()> {
        self.0.simple("tope", json!(segundos))
    }
    fn congelar(&self) -> Res<i32> {
        let r = self.0.hacer("congelar", json!(self.1), json!(2), |_| {})?;
        Ok(r.as_i64().ok_or("No es un número.")?.try_into()?)
    }
    fn descongelar(&self) -> Res<()> {
        self.simple("descongelar")
    }
    fn copiar(&self, xml: &str) -> Res<()> {
        self.0.simple("copiar", json!(xml))
    }
    fn ocupada(&self) -> Res<bool> {
        Ok(self.0.hacer("ocupada", json!(self.1), json!(0), |_| {})? != 0)
    }
    fn copia_bien(&self) -> Res<bool> {
        Ok(self
            .0
            .hacer("copia bien", json!(self.1), json!(true), |_| {})?
            == true)
    }
    fn abortar(&self) -> Res<()> {
        self.simple("abortar")
    }
    fn pantalla(&self) -> Res<OwnedFd> {
        self.simple("pantalla")?;
        Ok(std::fs::File::open("/dev/null")?.into())
    }
}
impl Conexion for Falso {
    fn viva(&self) -> bool {
        self.hacer("viva", Value::Null, json!(true), |_| {})
            .is_ok_and(|v| v == true)
    }
    fn maquina(&self, uuid: &str) -> Res<Option<Box<dyn Maquina>>> {
        self.simple("buscar", json!(uuid))?;
        let esta = cerrar(&self.0).estado["maquinas"].get(uuid).is_some();
        Ok(esta.then(|| Box::new(Una(self.clone(), uuid.into())) as _))
    }
    fn lista(&self, en_pausa: bool) -> Res<Vec<Box<dyn Maquina>>> {
        self.simple("lista", json!(en_pausa))?;
        let todas = self
            .claves("maquinas")
            .into_iter()
            .map(|u| Una(self.clone(), u));
        Ok(todas
            .filter(|u| !en_pausa || u.dato("estado")[0] == 3)
            .map(|u| Box::new(u) as _)
            .collect())
    }
    fn crear(&self, xml: &str) -> Res<()> {
        let nueva = json!({"nombre":de_xml(xml, "name")?,"xml":xml,"estado":[1, 1]});
        let uuid = de_xml(xml, "uuid")?;
        self.hacer("crear", json!(xml), Value::Null, |e| {
            e["maquinas"][uuid] = nueva;
        })
        .map(drop)
    }
    fn definir(&self, xml: &str) -> Res<Box<dyn Maquina>> {
        let nueva = json!({"nombre":de_xml(xml, "name")?,"xml":xml,"estado":[5, 0]});
        let uuid = de_xml(xml, "uuid")?;
        self.hacer("definir", json!(xml), Value::Null, |e| {
            e["maquinas"][&uuid] = nueva;
        })?;
        Ok(Box::new(Una(self.clone(), uuid)))
    }
    fn almacenes(&self) -> Res<Vec<String>> {
        Ok(self.claves("almacenes"))
    }
    fn definir_almacen(&self, xml: &str) -> Res<Box<dyn Recurso>> {
        let n = de_xml(xml, "name")?;
        self.hacer("definir almacén", json!(xml), Value::Null, |e| {
            e["almacenes"][&n] = json!(false);
        })?;
        Ok(self.recurso("almacenes", &n))
    }
    fn almacen(&self, nombre: &str) -> Res<Box<dyn Recurso>> {
        Ok(self.recurso("almacenes", nombre))
    }
    fn redes(&self) -> Res<Vec<String>> {
        Ok(self.claves("redes"))
    }
    fn definir_red(&self, xml: &str) -> Res<Box<dyn Recurso>> {
        let n = de_xml(xml, "name")?;
        self.hacer("definir red", json!(xml), Value::Null, |e| {
            e["redes"][&n] = json!(false);
        })?;
        Ok(self.recurso("redes", &n))
    }
    fn red(&self, nombre: &str) -> Res<Box<dyn Recurso>> {
        Ok(self.recurso("redes", nombre))
    }
    fn filtros(&self) -> Res<Vec<String>> {
        Ok(self.claves("filtros"))
    }
    fn definir_filtro(&self, xml: &str) -> Res<()> {
        let n = Element::parse(xml.as_bytes())?.attributes["name"].clone();
        self.hacer("definir filtro", json!(xml), Value::Null, |e| {
            e["filtros"][n] = json!(true);
        })
        .map(drop)
    }
    fn quitar_filtro(&self, nombre: &str) -> Res<()> {
        self.simple("quitar filtro", json!(nombre))
    }
}
impl Reloj for Falso {
    fn ahora(&self) -> Duration {
        Duration::from_millis(cerrar(&self.0).ms)
    }
    fn dormir(&self, d: Duration) {
        let mut m = cerrar(&self.0);
        let ms = d.as_millis() as u64;
        m.ms += ms;
        m.diario.push(json!(["dormir", ms]));
    }
    fn hora(&self) -> Duration {
        Duration::new(1_800_000_000, 123)
    }
}
fn maquinas(f: &Falso, finales: &Arc<Mutex<Finales>>, carpeta: &str) -> Res<Maquinas> {
    let de_abrir = f.clone();
    let abrir = move || {
        de_abrir.simple("abrir", Value::Null)?;
        Ok(Arc::new(de_abrir.clone()) as Arc<dyn Conexion>)
    };
    let enlace = Enlace::nuevo(abrir, |c: &Arc<dyn Conexion>| c.viva());
    let (reloj, red) = (Arc::new(f.clone()), Configuracion::leer()?);
    Ok(Maquinas::sobre(
        enlace,
        finales.clone(),
        reloj,
        red,
        ("vdi", carpeta),
    ))
}

/// Lo arranca `tests/maquinas_libvirt.py` con las mismas órdenes que da a `vdi/motor.py`.
#[test]
#[ignore = "Lo llama la comparación con Python."]
fn piloto() -> Res<()> {
    let g: Value = serde_json::from_slice(&std::fs::read(std::env::var("PUPITRE_GUION")?)?)?;
    let mut salida = Vec::new();
    for caso in g.as_array().ok_or("Faltan los casos.")? {
        let carpeta = caso["carpeta"].as_str().ok_or("Falta la carpeta.")?;
        let (f, discos) = (Falso::default(), Mentira::nueva(carpeta));
        let (finales, defs) = (Arc::default(), Definiciones::default());
        let a: Almacen = discos.almacen();
        let mut k = Kvm::nuevo(maquinas(&f, &finales, carpeta)?, a, de_lista(&defs))?;
        f.poner(caso["estado"].clone(), json!({}));
        for paso in caso["pasos"].as_array().ok_or("Faltan los pasos.")? {
            {
                let mut m = cerrar(&f.0);
                (m.ms, m.fallos) = (0, paso["fallos"].clone());
                m.diario.clear();
            }
            let o = paso["orden"].as_array().ok_or("Falta la orden.")?;
            let t = |i: usize| o[i].as_str().unwrap_or_default().to_owned();
            let r = if o[0] == "aviso" {
                let n = |i: usize| o[i].as_u64().unwrap_or(99) as u32;
                let a = Aviso {
                    uuid: t(1),
                    nombre: t(2),
                    que: n(3),
                    detalle: n(4),
                };
                anotar(&mut cerrar(&finales), "vdi", a);
                Value::Null
            } else {
                responder(ordenar(&mut k, &defs, o))
            };
            let diario = std::mem::take(&mut cerrar(&f.0).diario);
            let vivas = f.claves("maquinas");
            salida.push(json!({"r":r,"diario":diario,"discos":discos.apuntado(),"vivas":vivas}));
        }
    }
    Ok(std::fs::write(
        std::env::var("PUPITRE_SALIDA")?,
        json!(salida).to_string(),
    )?)
}
#[test]
fn comparar_maquinas_con_python() -> Res<()> {
    let r = std::process::Command::new("python3")
        .args(["-B", "tests/maquinas_libvirt.py", "mentira"])
        .arg(std::env::current_exe()?)
        .status()?;
    assert!(r.success());
    Ok(())
}

#[test]
fn libvirt_colgado() -> Res<()> {
    let (suelta, espera) = mpsc::channel::<()>();
    let espera = Mutex::new(espera);
    let f = Falso::default();
    let abrir = move || {
        // La primera vez va bien. La segunda no vuelve hasta que se le deja.
        if !cerrar(&f.0).ms.eq(&0) {
            let _ = cerrar(&espera).recv_timeout(Duration::from_secs(10));
        }
        cerrar(&f.0).ms += 1;
        Ok(f.0.clone())
    };
    let mut e = Enlace::nuevo(abrir, |m: &Arc<Mutex<Mundo>>| cerrar(m).estado.is_null());
    e.limite = Duration::from_millis(40);
    let m = e.c()?;
    assert_eq!(cerrar(&m).ms, 1);
    let otra = e.c()?;
    assert_eq!(cerrar(&otra).ms, 1, "la misma conexión mientras viva");
    cerrar(&m).estado = json!("cortada");
    let texto = "El programa que mueve los escritorios no contesta. Espera un momento.";
    let queja = |r: Res<Arc<Mutex<Mundo>>>| r.err().map(|e| e.to_string());
    assert_eq!(queja(e.c()).as_deref(), Some(texto));
    // Con uno colgado, los siguientes no esperan.
    e.limite = Duration::from_secs(10);
    let antes = Instant::now();
    assert_eq!(queja(e.c()).as_deref(), Some(texto));
    assert!(antes.elapsed() < Duration::from_secs(5));
    cerrar(&m).estado = Value::Null;
    suelta.send(())?;
    while e.c().is_err() {
        assert!(antes.elapsed() < Duration::from_secs(9));
        // La siguiente apertura también espera permiso.
        let _ = suelta.send(());
        sleep(Duration::from_millis(2));
    }
    Ok(())
}

#[test]
fn sin_respuesta_nada_se_da_por_parado() -> Res<()> {
    let (f, t) = (Falso::default(), tempfile::tempdir()?);
    let discos = Mentira::nueva(t.path().to_str().ok_or("Ruta rara.")?);
    let carpeta = t.path().to_str().ok_or("Ruta rara.")?;
    let disco = |n: &str| {
        format!(
            "<domain><devices><disk><source file='{carpeta}/{n}'/><target dev='vda'/></disk></devices></domain>"
        )
    };
    let estado = json!({"maquinas":{"a":{"nombre":"vdi-a-g1","xml":disco("vdi-a"),"estado":[1,1]},
        "b":{"nombre":"otra","xml":disco("vdi-b"),"estado":[1,1]}}});
    f.poner(estado.clone(), json!({}));
    let m = maquinas(&f, &Arc::default(), carpeta)?;
    let mut k = Kvm::nuevo(m.clone(), discos.almacen(), de_lista(&Arc::default()))?;
    for n in ["vdi-a", "vdi-b", "vdi-c"] {
        k.disco_vacio(n, 1)?;
    }
    // Abiertos por una máquina nuestra o ajena, no se tocan.
    discos.apuntado();
    for n in ["vdi-a", "vdi-b"] {
        assert!(k.borrar_disco(n).is_err() && k.ampliar(n, 9).is_err());
        assert!(k.copiar_disco(n, "vdi-x").is_err() && k.copiar_capa(n, "vdi-x").is_err());
    }
    let rota = json!({"mal":[38,"mentira: cortada"]});
    let siempre = json!(vec![rota.clone(); 40]);
    f.poner(
        estado.clone(),
        json!({"lista":siempre,"viva":[rota.clone()],"abrir":[]}),
    );
    assert_eq!(k.en_marcha().len(), 2, "se queda con lo último que supo");
    // Sin saber qué está abierto, tampoco se toca nada.
    assert!(k.borrar_disco("vdi-c").is_err() && k.ampliar("vdi-c", 9).is_err());
    assert!(k.inventario().is_err());
    assert!(Kvm::nuevo(m, discos.almacen(), de_lista(&Arc::default())).is_err());
    f.poner(estado.clone(), json!({"xml":[rota]}));
    assert!(k.borrar_disco("vdi-c").is_err());
    assert!(discos.apuntado().is_empty());
    f.poner(estado, json!({}));
    assert!(k.borrar_disco("base-debian").is_err() && k.disco_vacio("vdi2-x", 1).is_err());
    let i = k.inventario()?;
    assert!(i["vdi-a"].en_uso && i["vdi-b"].en_uso && !i["vdi-c"].en_uso);
    k.borrar_disco("vdi-c")?;
    f.poner(json!({"maquinas":{}}), json!({}));
    assert!(k.clone().en_marcha().is_empty() && k.en_marcha().is_empty());
    k.borrar_disco("vdi-a")
}

/// Los avisos y la reconexión, con la biblioteca de verdad y su controlador de pruebas.
#[test]
fn avisos_de_varios_hilos() -> Res<()> {
    let red = Configuracion::leer()?;
    let (m, n) = (red.prefijo.clone(), 4);
    let m = (
        Maquinas::nuevas(URI, "default-pool", "/default-pool", red),
        m,
    );
    let guardada = Connect::open(Some(URI))?; // conserva el estado del controlador
    thread::scope(|s| {
        let hilos: Vec<_> = (0..n)
            .map(|i| {
                let (m, prefijo) = (m.0.clone(), &m.1);
                s.spawn(move || -> Res<()> {
                    let u = format!("0a0b0c0d-0000-4000-8000-00000000000{i}");
                    let xml = format!(
                        "<domain type='test'><name>{prefijo}-{i}-g1</name><uuid>{u}</uuid><memory>1024</memory><os><type>hvm</type></os></domain>"
                    );
                    for _ in 0..5 {
                        m.encender(&u, &|| Ok(xml.clone()))?;
                        assert!(m.en_marcha()?.contains(&u));
                        m.forzar(&u)?;
                        let inicio = Instant::now();
                        while m.ultimo_final(&u) != Some(true) {
                            assert!(inicio.elapsed() < Duration::from_secs(8), "sin aviso");
                            sleep(Duration::from_millis(1));
                        }
                    }
                    Ok(())
                })
            })
            .collect();
        hilos
            .into_iter()
            .try_for_each(|h| h.join().map_err(|_| "Un hilo ha fallado.")?)
    })?;
    drop(guardada);
    Ok(())
}
