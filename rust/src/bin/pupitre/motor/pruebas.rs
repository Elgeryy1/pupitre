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
        assert_eq!(f.get("u").map(|x| x.0), esperado);
        assert_eq!(
            f.get("u").is_some_and(|x| x.1),
            esperado.is_some() && (que, detalle) == (5, 0)
        );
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
use super::almacen::{
    Almacen, Flujo, Pozo, cerrar,
    pruebas::{Mentira, qemu_img},
    responder,
};
use super::kvm::{Definiciones, Kvm, de_archivo, de_lista, ordenar};
use super::maquinas::{Conexion, Maquina, Maquinas, Recurso, Reloj, Res};
use super::taller::Taller;
use crate::solo::almacenes::Almacenes;
use crate::{solo::motor::Motor, xml::redes::Configuracion};
use pupitre::limites::Valores;
use std::{
    io::{Read, Write},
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
pub struct Mundo {
    /// Máquinas, almacenes, redes y filtros.
    estado: Value,
    /// De cada llamada, lo que irá pasando. `null` o nada, lo normal.
    fallos: Value,
    diario: Vec<Value>,
    ms: u64,
}
#[derive(Clone, Default)]
pub struct Falso(Arc<Mutex<Mundo>>);
impl Falso {
    /// Las veces que se ha hecho algo, y con qué.
    pub fn diario(&self, que: &str) -> Vec<Value> {
        let m = cerrar(&self.0);
        let suyas = m.diario.iter().filter(|x| x[0] == que);
        suyas.map(|x| x[1].clone()).collect()
    }
    pub fn poner(&self, estado: Value, fallos: Value) {
        *cerrar(&self.0) = Mundo {
            estado,
            fallos,
            ..Mundo::default()
        };
    }
    /// Cambia lo que falla sin tocar lo que hay.
    pub fn fallar(&self, fallos: Value) {
        cerrar(&self.0).fallos = fallos;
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
    fn guardar_memoria(&self, ruta: &str) -> Res<()> {
        self.0.simple("guardar memoria", json!(ruta))
    }
    fn poner_hora(&self, h: Duration) -> Res<()> {
        self.0
            .simple("hora", json!([h.as_secs(), h.subsec_nanos()]))
    }
    fn cambiar(&self, xml: &str) -> Res<()> {
        self.0.simple("cambiar", json!(xml))
    }
    fn limitar_red(&self, mac: &str, x: &Valores) -> Res<()> {
        self.0.simple("limitar red", json!([mac, x]))
    }
    fn limitar_disco(&self, disco: &str, x: &Valores) -> Res<()> {
        self.0.simple("limitar disco", json!([disco, x]))
    }
    fn apagar(&self, modo: u32) -> Res<()> {
        // Solo hace caso si la prueba lo dice.
        let quita = |e: &mut Value| {
            if let (true, Some(l)) = (e["obedece"] == true, e["maquinas"].as_object_mut()) {
                l.remove(&self.1);
            }
        };
        self.0
            .hacer("apagar", json!(modo), Value::Null, quita)
            .map(drop)
    }
    fn reiniciar(&self) -> Res<()> {
        self.simple("reiniciar")
    }
    fn reset(&self) -> Res<()> {
        self.simple("reset")
    }
    fn tecla(&self, codigo: u32, ms: u32) -> Res<()> {
        self.0.simple("tecla", json!([codigo, ms]))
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
        self.0.simple("copiar", json!(xml))?;
        // Con un disco, deja en el nuevo lo que tiene, como QEMU.
        if let Some(de) = cerrar(&self.0.0).estado["llenar"].as_str() {
            let raiz = Element::parse(xml.as_bytes())?;
            let discos = raiz.get_child("disks").ok_or("Sin discos.")?;
            let mut l = discos.children.iter().filter_map(|x| x.as_element());
            let nuevo = l.find_map(|d| d.get_child("target")?.attributes.get("file"));
            qemu_img(&["convert", "-O", "qcow2", de, nuevo.ok_or("Sin destino.")?])?;
        }
        Ok(())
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
    fn monitor(&self, orden: &str) -> Res<String> {
        let con = json!([self.1, orden]);
        let tarda = cerrar(&self.0.0).estado["tarda"].as_u64();
        sleep(Duration::from_millis(tarda.unwrap_or(0)));
        // Con un programa detrás, el puerto lleva de verdad a él mientras no se quite.
        let puerto = |antes: &str| orden.strip_prefix(antes)?.split('-').next()?.parse().ok();
        if let Some(p) = puerto("hostfwd_add rdp tcp:127.0.0.1:")
            && let Some(dentro) = cerrar(&self.0.0).estado["puerto"].as_u64()
        {
            llevar(p, dentro as u16)?;
        }
        let r = self.0.hacer("monitor", con, json!(""), |_| {})?;
        Ok(r.as_str().ok_or("No es un texto.")?.into())
    }
    fn pantalla(&self, indice: u32) -> Res<OwnedFd> {
        match indice {
            0 => self.simple("pantalla")?,
            n => self.0.simple("pantalla", json!([self.1, n]))?,
        }
        // Con un archivo, manda lo que diría la pantalla. Si está vacío, no dice nada ni se cierra.
        match cerrar(&self.0.0).estado["vnc"].as_str() {
            None => Ok(std::fs::File::open("/dev/null")?.into()),
            Some(ruta) => servir(std::fs::read(ruta)?),
        }
    }
    fn captura(&self) -> Res<Box<dyn Flujo>> {
        self.simple("captura")?;
        let foto = cerrar(&self.0.0).estado["foto"].clone();
        let dato = match foto.as_str() {
            Some(ruta) => std::fs::read(ruta)?,
            None => vec![],
        };
        Ok(Box::new(Foto(self.0.clone(), std::io::Cursor::new(dato))))
    }
}
/// Atiende una sola conexión.
fn llevar(puerto: u16, dentro: u16) -> Res<()> {
    let oye = std::net::TcpListener::bind(("127.0.0.1", puerto))?;
    thread::spawn(move || -> std::io::Result<()> {
        let mut fuera = oye.accept()?.0;
        let mut maquina = std::net::TcpStream::connect(("127.0.0.1", dentro))?;
        let (mut a, mut b) = (fuera.try_clone()?, maquina.try_clone()?);
        thread::spawn(move || std::io::copy(&mut a, &mut b));
        std::io::copy(&mut maquina, &mut fuera)?;
        fuera.shutdown(std::net::Shutdown::Both)
    });
    Ok(())
}
fn servir(dato: Vec<u8>) -> Res<OwnedFd> {
    let (mut a, b) = std::os::unix::net::UnixStream::pair()?;
    thread::spawn(move || {
        let _ = a.write_all(&dato);
        if !dato.is_empty() {
            let _ = a.shutdown(std::net::Shutdown::Write);
        }
        let _ = std::io::copy(&mut a, &mut std::io::sink());
    });
    Ok(b.into())
}
struct Foto(Falso, std::io::Cursor<Vec<u8>>);
impl Flujo for Foto {
    fn recibir(&mut self, b: &mut [u8]) -> Res<usize> {
        self.0.simple("recibir", Value::Null)?;
        Ok(self.1.read(b)?)
    }
    fn mandar(&mut self, _: &[u8]) -> Res<usize> {
        Err("Solo se lee.".into())
    }
    fn hueco(&mut self, _: usize) -> Res<()> {
        Err("Solo se lee.".into())
    }
    fn acabar(self: Box<Self>) -> Res<()> {
        self.0.simple("acabar", Value::Null)
    }
    fn abortar(self: Box<Self>) {
        let _ = self.0.simple("dejar", Value::Null);
    }
}
impl Conexion for Falso {
    fn todas(&self) -> Res<Vec<Box<dyn Maquina>>> {
        self.simple("todas", Value::Null)?;
        let l = self.claves("maquinas").into_iter();
        Ok(l.map(|u| Box::new(Una(self.clone(), u)) as _).collect())
    }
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
    fn memoria(&self, ruta: &str) -> Res<String> {
        self.simple("memoria", json!(ruta))?;
        let x = cerrar(&self.0).estado["memorias"][ruta]
            .as_str()
            .map(str::to_owned);
        Ok(x.ok_or("No hay memoria guardada.")?)
    }
    fn restaurar(&self, ruta: &str) -> Res<()> {
        self.simple("restaurar", json!(ruta))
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

/// Un motor entero sin libvirt: máquinas de mentira y discos en esa carpeta. Para probar el portal.
pub fn de_prueba(carpeta: &str) -> Res<(Kvm, Falso, Mentira)> {
    let (f, discos) = (Falso::default(), Mentira::nueva(carpeta));
    f.poner(json!({"maquinas":{}}), json!({}));
    let taller = Taller::nuevo(
        maquinas(&f, &Arc::default(), carpeta)?,
        discos.almacen_paciente(),
    );
    let mut k = Kvm::nuevo(taller, de_lista(&Arc::default()));
    k.de_mentira = true; // el sitio libre no depende del equipo
    Ok((k, f, discos))
}

/// El mismo, sabiendo definir esas máquinas (uuid y XML), para poder encenderlas.
pub fn de_prueba_definiendo(
    carpeta: &str,
    maquinas: Vec<(String, String)>,
) -> Res<(Kvm, Falso, Mentira)> {
    let (mut k, f, discos) = de_prueba(carpeta)?;
    let l = maquinas.into_iter().map(|(u, x)| (u, [x].into()));
    k.definir = de_lista(&Arc::new(Mutex::new(l.collect())));
    Ok((k, f, discos))
}

/// Un motor entero para probar el portal: las máquinas son de mentira y los discos, archivos de una carpeta.
pub(crate) struct Ensayo {
    f: Falso,
    discos: Mentira,
    carpeta: String,
}
impl Ensayo {
    pub fn nuevo(carpeta: &std::path::Path) -> Res<(Self, Kvm)> {
        Self::con(carpeta, None)
    }
    /// Con `reg`, además tiene esos almacenes.
    pub fn con(carpeta: &std::path::Path, reg: Option<Arc<Almacenes>>) -> Res<(Self, Kvm)> {
        let carpeta = carpeta.to_str().ok_or("Ruta rara.")?.to_owned();
        let (f, discos) = (Falso::default(), Mentira::nueva(&carpeta));
        Pozo::refrescar(&discos)?;
        let almacen = match reg {
            Some(r) => discos.almacen_con(r),
            None => discos.almacen(),
        };
        let taller = Taller::nuevo(maquinas(&f, &Arc::default(), &carpeta)?, almacen);
        let k = Kvm::nuevo(taller, de_lista(&Definiciones::default()));
        f.poner(json!({"maquinas":{}}), json!({}));
        Ok((Self { f, discos, carpeta }, k))
    }
    pub fn ruta(&self, n: &str) -> String {
        format!("{}/{n}", self.carpeta)
    }
    /// Un qcow2 que contiene eso.
    pub fn poner(&self, n: &str, dentro: &[u8], base: Option<&str>) -> Res<()> {
        let crudo = tempfile::NamedTempFile::new()?;
        std::fs::write(crudo.path(), dentro)?;
        let (de, a) = (crudo.path().to_str().ok_or("Ruta rara.")?, self.ruta(n));
        let base = base.map(|b| self.ruta(b));
        let mut o = vec!["convert", "-f", "raw", "-O", "qcow2"];
        if let Some(b) = &base {
            o.extend(["-B", b, "-F", "qcow2"]);
        }
        o.extend([de, &a]);
        qemu_img(&o)?;
        Pozo::refrescar(&self.discos)
    }
    /// Lo que vería una máquina.
    pub fn leer(&self, ruta: &str) -> Res<Vec<u8>> {
        let crudo = tempfile::NamedTempFile::new()?;
        let a = crudo.path().to_str().ok_or("Ruta rara.")?;
        qemu_img(&["convert", "-O", "raw", ruta, a])?;
        Ok(std::fs::read(crudo.path())?)
    }
    pub fn hay(&self) -> Res<Vec<String>> {
        let mut l = self.discos.nombres()?;
        l.sort();
        Ok(l)
    }
    pub fn encendida(&self, uuid: &str, disco: &str) {
        let xml = format!(
            "<domain><devices><disk type='file'><source file='{}'/><target dev='vda'/></disk></devices></domain>",
            self.ruta(disco)
        );
        cerrar(&self.f.0).estado["maquinas"][uuid] =
            json!({"nombre":"vdi-x-g1","xml":xml,"estado":[1,1]});
    }
    pub fn vivas(&self) -> Vec<String> {
        self.f.claves("maquinas")
    }
    pub fn estado(&self, clave: &str, v: Value) {
        cerrar(&self.f.0).estado[clave] = v;
    }
    pub fn fallan(&self, maquinas: Value, discos: Value) {
        cerrar(&self.f.0).fallos = maquinas;
        self.discos.fallar(discos);
    }
    /// Cuántas veces se ha pedido eso a libvirt.
    pub fn veces(&self, que: &str) -> usize {
        let m = cerrar(&self.f.0);
        m.diario.iter().filter(|x| x[0] == que).count()
    }
    /// Las respuestas del agente de una máquina que ya está lista.
    pub fn lista() -> Value {
        let uno = |v: Value| json!({"bien":json!({"return":v}).to_string()});
        json!([
            uno(json!({"pid":1})),
            uno(json!({"exited":true,"exitcode":0,"out-data":"bGlzdG8K"}))
        ])
    }
}

/// Unas máquinas de mentira para probar lo que las usa.
pub fn de_mentira(estado: Value, fallos: Value) -> Res<(Falso, Maquinas)> {
    let f = Falso::default();
    f.poner(estado, fallos);
    let m = maquinas(&f, &Arc::default(), "/x")?;
    Ok((f, m))
}

/// El motor entero sobre la mentira, para probar el portal con él.
pub struct Identidad {
    f: Falso,
    discos: Mentira,
    finales: Arc<Mutex<Finales>>,
    pub kvm: Kvm,
}
impl Identidad {
    /// Una máquina en marcha con ese disco. `responde`: lo que contesta su agente.
    pub fn nuevo(carpeta: &str, uuid: &str, disco: &str, responde: Value) -> Res<Self> {
        let (f, discos) = (Falso::default(), Mentira::nueva(carpeta));
        Pozo::refrescar(&discos)?;
        let finales = Arc::default();
        let taller = Taller::nuevo(maquinas(&f, &finales, carpeta)?, discos.almacen());
        let kvm = Kvm::nuevo(taller, de_lista(&Definiciones::default()));
        let xml = format!(
            "<domain><devices><disk type='file' device='disk'><source file='{carpeta}/{disco}'/><target dev='vda'/></disk></devices></domain>"
        );
        let maquinas = json!({uuid:{"nombre":"vdi-prueba","xml":xml,"estado":[1,1]}});
        f.poner(
            json!({"obedece":true,"maquinas":maquinas}),
            json!({"agente":responde}),
        );
        discos.apuntado();
        Ok(Self {
            f,
            discos,
            finales,
            kvm,
        })
    }
    pub fn sorda(&self) {
        cerrar(&self.f.0).estado["obedece"] = json!(false);
    }
    /// El aviso de libvirt al pararse una máquina, que la mentira no manda sola.
    pub fn se_paro(&self, uuid: &str, detalle: u32) {
        let a = Aviso {
            uuid: uuid.into(),
            nombre: "vdi-prueba".into(),
            que: 5,
            detalle,
        };
        anotar(&mut cerrar(&self.finales), "vdi", a);
    }
    pub fn fallar_discos(&self, v: Value) {
        self.discos.fallar(v);
    }
    /// Órdenes al agente y de apagado, en orden, y los discos creados o borrados.
    /// Detrás de cada orden que lleva entrada, en otra línea, lo que ha entrado por ella.
    pub fn apuntado(&self) -> (Vec<String>, Vec<String>) {
        let l = std::mem::take(&mut cerrar(&self.f.0).diario);
        let l = l.iter().filter(|x| x[0] == "agente" || x[0] == "apagar");
        let discos = self.discos.apuntado().into_iter();
        let discos = discos.filter(|x| x.starts_with("crear") || x.starts_with("borrar"));
        let l = l.map(|x| match entrada(x) {
            Some(e) => format!("{x}\n{e}"),
            None => x.to_string(),
        });
        (l.collect(), discos.collect())
    }
}

fn entrada(x: &Value) -> Option<String> {
    let o: Value = serde_json::from_str(x[1][0].as_str()?).ok()?;
    let e = crate::solo::invitado::de_base64(o["arguments"]["input-data"].as_str()?)?;
    String::from_utf8(e).ok()
}

/// Para probar el portal: ese motor sobre un libvirt de mentira, y algo que mira lo apuntado. Mientras mira, libvirt no contesta.
pub type Mirar = Box<dyn Fn(&mut dyn FnMut(&[Value]))>;
pub fn de_mentira_mirando(carpeta: &str, estado: Value) -> Res<(Kvm, Mirar)> {
    let (f, discos) = (Falso::default(), Mentira::nueva(carpeta));
    f.poner(estado, json!({}));
    let taller = Taller::nuevo(maquinas(&f, &Arc::default(), carpeta)?, discos.almacen());
    let k = Kvm::nuevo(taller, de_lista(&Arc::default()));
    Ok((k, Box::new(move |ver| ver(&cerrar(&f.0).diario))))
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
        let mut m = maquinas(&f, &finales, carpeta)?;
        m.fotos.limite = Duration::from_secs(120); // sin optimizar y con el equipo cargado, la de 8K tarda
        let taller = Taller::nuevo(m, a);
        let definir = match caso["base"].as_str() {
            Some(ruta) => taller.clone().definir(de_archivo(ruta)?),
            None => de_lista(&defs),
        };
        let mut k = Kvm::nuevo(taller, definir);
        k.en_marcha()?; // abre la conexión
        if caso["base"].is_string() {
            Pozo::refrescar(&discos)?; // de quién es capa cada disco
            discos.apuntado();
        }
        f.poner(caso["estado"].clone(), json!({}));
        for paso in caso["pasos"].as_array().ok_or("Faltan los pasos.")? {
            {
                let mut m = cerrar(&f.0);
                (m.ms, m.fallos) = (0, paso["fallos"].clone());
                m.diario.clear();
            }
            discos.fallar(paso.get("discos").cloned().unwrap_or(json!({})));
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

fn taller_con_python(que: &str) -> Res<()> {
    let r = std::process::Command::new("python3")
        .args(["-B", "tests/taller_libvirt.py", que])
        .arg(std::env::current_exe()?)
        .status()?;
    assert!(r.success());
    Ok(())
}
#[test]
fn comparar_definiciones_con_python() -> Res<()> {
    taller_con_python("definir")
}
#[test]
fn comparar_miniaturas_con_python() -> Res<()> {
    taller_con_python("miniaturas")
}
#[test]
fn una_pantalla_colgada_no_para_a_las_demas() -> Res<()> {
    let (f, t) = (Falso::default(), tempfile::tempdir()?);
    let ruta = |n: &str| t.path().join(n).to_str().map(str::to_owned);
    std::fs::write(t.path().join("nada"), b"")?;
    let una = |n: &str| json!({"nombre":n,"xml":"<domain/>","estado":[1,1]});
    let estado = json!({"maquinas":{"a":una("vdi-a"),"b":una("vdi-b")},"vnc":ruta("nada")});
    f.poner(estado, json!({"captura":[{"mal":[1,"con 3D"]}]}));
    let mut m = maquinas(&f, &Arc::default(), "/x")?;
    m.fotos.limite = Duration::from_millis(100);
    let mal = |r: Res<Option<Vec<u8>>>| r.err().map(|e| e.to_string());
    let texto = "El escritorio no manda su imagen. Espera un momento.";
    assert_eq!(mal(m.miniatura("a", 560)).as_deref(), Some(texto));
    m.fotos.limite = Duration::from_secs(9);
    let inicio = Instant::now();
    assert_eq!(mal(m.miniatura("a", 560)).as_deref(), Some(texto));
    std::fs::write(t.path().join("nada"), b"P6 1 1 255\nabc")?;
    cerrar(&f.0).estado["foto"] = json!(ruta("nada"));
    assert!(
        m.miniatura("b", 560)?
            .is_some_and(|b| b.starts_with(b"\xff\xd8"))
    );
    assert!(inicio.elapsed() < Duration::from_secs(4));
    Ok(())
}
/// Entre leer la base y encender se prepara todo sin tenerla cogida.
#[test]
fn si_cambia_mientras_se_prepara_no_se_enciende() -> Res<()> {
    let (f, t) = (Falso::default(), tempfile::tempdir()?);
    let carpeta = t.path().to_str().ok_or("Ruta rara.")?;
    let discos = Mentira::nueva(carpeta);
    let taller = Taller::nuevo(maquinas(&f, &Arc::default(), carpeta)?, discos.almacen());
    taller.a.disco_vacio("vdi-a", 1)?;
    let bd = rusqlite::Connection::open_in_memory()?;
    bd.execute_batch("CREATE TABLE plantillas(id,nvram); INSERT INTO plantillas VALUES('p','');
        CREATE TABLE escritorios(id,uuid,plantilla,volumen,disco2,disco2_gb,firmware,nvram,tpm); INSERT INTO escritorios VALUES('a','u','p','vdi-a','vdi-a-2',1,'bios','',0);")?;
    let (bd, veces) = (Mutex::new(bd), Mutex::new(0));
    let definir = taller.definir(Arc::new(move |hacer| {
        let bd = bd.try_lock().map_err(|_| "La base sigue cogida.")?;
        *cerrar(&veces) += 1;
        if *cerrar(&veces) == 2 {
            bd.execute("UPDATE escritorios SET disco2='vdi-a-3'", [])?;
        }
        hacer(&bd)
    }));
    let mal = |u: &str| definir(u).err().map(|e| e.to_string());
    let texto = "El escritorio ha cambiado mientras se preparaba.";
    assert_eq!(mal("u").as_deref(), Some(texto));
    assert!(mal("otro").is_some());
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
    drop(suelta); // a partir de aquí ninguna apertura espera
    while e.c().is_err() {
        assert!(antes.elapsed() < Duration::from_secs(9));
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
    let taller = Taller::nuevo(m, discos.almacen());
    let mut k = Kvm::nuevo(taller, de_lista(&Arc::default()));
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
    let rota_otra = rota.clone();
    let siempre = json!(vec![rota.clone(); 40]);
    f.poner(
        estado.clone(),
        json!({"lista":siempre,"viva":[rota.clone()],"abrir":[]}),
    );
    assert!(k.en_marcha().is_err());
    // Sin saber qué está abierto, no se toca nada.
    assert!(k.borrar_disco("vdi-c").is_err() && k.ampliar("vdi-c", 9).is_err());
    assert!(k.inventario().is_err());
    f.poner(estado.clone(), json!({"xml":[rota]}));
    assert!(k.borrar_disco("vdi-c").is_err());
    assert!(discos.apuntado().is_empty());
    f.poner(estado, json!({}));
    assert!(k.borrar_disco("base-debian").is_err() && k.disco_vacio("vdi2-x", 1).is_err());
    let i = k.inventario()?;
    assert!(i["vdi-a"].en_uso && i["vdi-b"].en_uso && !i["vdi-c"].en_uso);
    k.borrar_disco("vdi-c")?;
    f.poner(json!({"maquinas":{}}), json!({}));
    assert!(k.en_marcha()?.is_empty());
    k.borrar_disco("vdi-a")?;
    // Las plantillas de fábrica, solo si nadie las usa. Y los medios, solo los nuestros.
    for n in ["base-debian", "base-vieja", "base-uefi-x"] {
        discos.almacen().disco_vacio(n, 1)?;
    }
    discos.almacen().disco_desde("base-debian", "vdi-capa", 0)?;
    f.poner(
        json!({"maquinas":{"b":{"nombre":"otra","xml":disco("base-vieja"),"estado":[1,1]}}}),
        json!({}),
    );
    discos.apuntado();
    for n in [
        "base-debian",
        "base-vieja",
        "base-uefi-x",
        "vdi-capa",
        "otra",
    ] {
        assert!(k.borrar_base(n).is_err(), "{n}");
    }
    for n in ["vdi-capa", "otro-medio-a", "vdi2-1-medio-a", "base-debian"] {
        assert!(
            k.crudo(n, 9).is_err() && k.escribir(n, 0, b"x").is_err() && k.leer(n, 0, 1).is_err()
        );
    }
    assert!(discos.apuntado().is_empty());
    k.crudo("vdi-1-medio-a", 9)?;
    k.escribir("vdi-1-medio-a", 3, b"abc")?;
    assert_eq!(k.leer("vdi-1-medio-a", 2, 5)?, b"\0abc\0");
    f.poner(json!({"maquinas":{}}), json!({"lista":[rota_otra]}));
    assert!(k.borrar_base("base-vieja").is_err());
    k.borrar_base("base-vieja")?;
    assert!(k.existe_disco("base-debian")? && !k.existe_disco("base-vieja")?);
    Ok(())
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

use super::pasos::Falta;
/// «a» y «b» son nuestras y «c» es ajena.
pub fn tres(mas: Value) -> Value {
    let xml = |g: &str| format!("<domain><devices><graphics type='vnc'/>{g}</devices></domain>");
    let una = |n: &str, g| json!({"nombre":n,"xml":xml(g),"estado":[1,1]});
    let mut e = json!({"maquinas":{"a":una("vdi-a","<graphics type='spice'/>"),"b":una("vdi-b",""),
        "c":una("vdi2-c","<graphics type='spice'/>")}});
    if let (Some(e), Some(mas)) = (e.as_object_mut(), mas.as_object()) {
        e.extend(mas.clone());
    }
    e
}
/// Lo que se hace en otro hilo tarda un momento.
fn pronto(f: impl Fn() -> bool) {
    let inicio = Instant::now();
    while !f() {
        assert!(inicio.elapsed() < Duration::from_secs(8), "no llega");
        sleep(Duration::from_millis(2));
    }
}
#[test]
fn cada_programa_abre_su_pantalla() -> Res<()> {
    let sin_ella = json!({"mal":[42,"ya no está"]});
    let parada = json!({"mal":[55,"no está en marcha"]});
    let (f, m) = de_mentira(tres(json!({})), json!({}))?;
    assert!(m.grafico("a", None)?.is_ok());
    assert!(m.grafico("a", Some("spice"))?.is_ok());
    assert_eq!(f.diario("pantalla"), [json!("a"), json!(["a", 1])]);
    let falta = |u, t| -> Res<Option<Falta>> { Ok(m.grafico(u, t)?.err()) };
    assert_eq!(falta("b", Some("spice"))?, Some(Falta::Aparato));
    assert_eq!(falta("nada", None)?, Some(Falta::Apagado));
    assert!(m.grafico("c", None).is_err() && m.grafico("c", Some("spice")).is_err());
    // Se para justo mientras se abre. Un fallo de otra clase no se da por apagado.
    f.poner(
        tres(json!({})),
        json!({"pantalla":[sin_ella, parada, {"mal":[1,"rota"]}],"xml":[{"mal":[42,""]}]}),
    );
    for _ in 0..2 {
        assert_eq!(falta("a", None)?, Some(Falta::Apagado));
    }
    assert!(m.grafico("a", None).is_err());
    assert_eq!(falta("a", Some("spice"))?, Some(Falta::Apagado));
    Ok(())
}
#[test]
fn un_paso_se_quita_siempre() -> Res<()> {
    let ocupado = json!({"bien":"could not set up host forwarding rule 'x'"});
    let (f, m) = de_mentira(
        tres(json!({})),
        json!({"monitor":[ocupado.clone(), ocupado.clone()]}),
    )?;
    // A la tercera hay puerto. Solo en 127.0.0.1, y quien lo tenga decide cuándo se quita.
    let p = m.paso("a", 3389)?.map_err(|_| "Sin paso.")?;
    let puesto = |p: u16| json!(["a", format!("hostfwd_add rdp tcp:127.0.0.1:{p}-:3389")]);
    let quitado = |p: u16| json!(["a", format!("hostfwd_remove rdp tcp:127.0.0.1:{p}")]);
    assert_eq!(f.diario("monitor").len(), 3);
    assert_eq!(f.diario("monitor")[2], puesto(p.puerto()));
    // El repaso no toca los que usa alguien ni los de otra tarjeta, y sí los del portal anterior. A «c», ajena, ni se le habla.
    let n = p.puerto();
    let tabla = format!(
        "Hub -1 (otra):\r\n  Protocol[State]    FD  Source Address  Port   Dest. Address  Port RecvQ SendQ\r\n  TCP[HOST_FORWARD]  11       127.0.0.1  4001       10.0.2.15  3389     0     0\r\n\
        Hub -1 (rdp):\r\n  Protocol[State]    FD  Source Address  Port   Dest. Address  Port RecvQ SendQ\r\n  TCP[HOST_FORWARD]  12       127.0.0.1  4002       10.0.2.15 10022     0     0\r\n\
        \x20 TCP[HOST_FORWARD]  13       127.0.0.1 {n:5}       10.0.2.15  3389     0     0\r\n  TCP[ESTABLISHED]   14       127.0.0.1  4003       10.0.2.15  3389     0     0\r\n"
    );
    f.poner(tres(json!({})), json!({"monitor":[{"bien":tabla}]}));
    m.repasar_pasos()?;
    let info = |u: &str| json!([u, "info usernet"]);
    assert_eq!(f.diario("monitor"), [info("a"), quitado(4002), info("b")]);
    drop(p);
    pronto(|| f.diario("monitor").contains(&quitado(n)));
    // Si no se puede quitar, se vuelve a intentar hasta que sale.
    let p = m.paso("a", 10022)?.map_err(|_| "Sin paso.")?;
    let (n, rota) = (p.puerto(), json!({"mal":[38,"cortada"]}));
    let suelto =
        format!("Hub -1 (rdp):\n  TCP[HOST_FORWARD]  12 127.0.0.1 {n} 10.0.2.15 10022 0 0\n");
    f.poner(
        tres(json!({})),
        json!({"monitor":[rota.clone(), rota.clone(), {"bien":suelto}]}),
    );
    drop(p);
    pronto(|| f.diario("monitor").len() == 1);
    pronto(|| m.repasar_pasos().is_err());
    assert_eq!(f.diario("monitor"), [quitado(n), info("a")]);
    m.repasar_pasos()?;
    assert_eq!(f.diario("monitor")[2..], [info("a"), quitado(n)]);
    // No queda nada pendiente: ya no se pregunta más.
    m.repasar_pasos()?;
    assert_eq!(f.diario("monitor").len(), 4);
    // Si se corta al abrirlo, no se sabe si está: se repasa.
    f.poner(tres(json!({})), json!({"monitor":[rota]}));
    assert!(m.paso("a", 3389).is_err());
    m.repasar_pasos()?;
    assert_eq!(f.diario("monitor").last(), Some(&info("a")));
    Ok(())
}
#[test]
fn un_paso_que_no_se_abre() -> Res<()> {
    let ocupado = json!({"bien":"could not set up host forwarding rule 'x'"});
    let sin_tarjeta = json!({"bien":"unrecognized netdev id 'rdp'\r\n"});
    let (f, m) = de_mentira(
        tres(json!({})),
        json!({"monitor":[ocupado.clone(), ocupado.clone(), ocupado, sin_tarjeta]}),
    )?;
    let falta = |u| -> Res<Option<Falta>> { Ok(m.paso(u, 3389)?.err()) };
    assert_eq!(falta("a")?, Some(Falta::Aparato));
    assert_eq!(falta("a")?, Some(Falta::Aparato));
    assert_eq!(f.diario("monitor").len(), 4);
    assert_eq!(falta("nada")?, Some(Falta::Apagado));
    assert!(m.paso("c", 3389).is_err());
    assert_eq!(f.diario("monitor").len(), 4, "a una ajena no se le habla");
    f.poner(tres(json!({})), json!({"monitor":[{"mal":[55,"parada"]}]}));
    assert_eq!(falta("a")?, Some(Falta::Apagado));
    // QEMU tarda más de lo que se espera: se dice que no, y cuando por fin lo abre se quita.
    f.poner(tres(json!({"tarda":150})), json!({}));
    *cerrar(&m.pasos.limite) = Duration::from_millis(20);
    let inicio = Instant::now();
    assert!(m.paso("a", 3389).is_err() && inicio.elapsed() < Duration::from_millis(140));
    let quitados = || {
        let l = f.diario("monitor").into_iter();
        l.filter(|x| {
            x[1].as_str()
                .is_some_and(|x| x.starts_with("hostfwd_remove"))
        })
        .count()
    };
    pronto(|| quitados() == 1);
    Ok(())
}
#[test]
fn una_maquina_colgada_no_gasta_todos_los_hilos() -> Res<()> {
    let (f, m) = de_mentira(tres(json!({"tarda":600})), json!({}))?;
    *cerrar(&m.pasos.limite) = Duration::from_millis(5);
    for _ in 0..40 {
        assert!(m.paso("a", 3389).is_err());
    }
    // Las que ya no caben ni se intentan; las de otra máquina, sí.
    let a = f.diario("buscar").iter().filter(|u| **u == "a").count();
    assert!(a <= 16, "{a}");
    assert!(m.grafico("a", None).is_err());
    *cerrar(&m.pasos.limite) = Duration::from_secs(9);
    assert!(m.grafico("b", None)?.is_ok());
    Ok(())
}
mod instalar;
#[test]
fn el_buzon_se_suelta_al_cerrar() -> Res<()> {
    let c = libvirt::conectar(URI)?;
    let dentro = Arc::new(());
    let suyo = dentro.clone();
    let suscrita = libvirt::suscribir(&c, Box::new(move |_| drop(suyo.clone())))?;
    drop(c);
    drop(suscrita);
    pronto(|| Arc::strong_count(&dentro) == 1);
    Ok(())
}
#[test]
fn un_tpm_a_medio_olvidar_no_es_el_escritorio() -> Res<()> {
    let resto =
        json!({"maquinas":{"a":{"nombre":"vdi-olvidar-a","xml":"<domain/>","estado":[5,0]}}});
    let (f, m) = de_mentira(resto, json!({}))?;
    assert!(m.propia("a")?.is_none());
    m.forzar("a")?;
    assert!(f.diario("destruir con cuidado").is_empty());
    m.encender("a", &|| {
        Ok("<domain><name>vdi-a-g1</name><uuid>a</uuid></domain>".into())
    })?;
    assert_eq!((f.diario("olvidar").len(), f.diario("crear").len()), (1, 1));
    Ok(())
}
#[test]
fn forzar_una_que_ya_se_ha_ido() -> Res<()> {
    let fallos = json!({"destruir con cuidado":[{"mal":[38,"no muere"]}],
        "destruir":[{"mal":[42,"ya no está"],"hace":1}]});
    let (_f, m) = de_mentira(tres(json!({})), fallos)?;
    m.forzar("a")
}
#[test]
fn descongelar_tras_un_corte() -> Res<()> {
    let rota = json!({"mal":[38,"cortada"]});
    let no = json!({"bien":false});
    let fallos = json!({"descongelar":[rota.clone(), rota.clone(), rota], "viva":[no.clone(), no]});
    let (f, m) = de_mentira(tres(json!({})), fallos)?;
    m.soltar_copias(["a"])?;
    // Con otra conexión se sigue insistiendo hasta que sale.
    assert_eq!(f.diario("abrir").len(), 2);
    assert_eq!(f.diario("descongelar").len(), 4);
    Ok(())
}
#[test]
fn al_agente_no_se_le_espera_sin_fin() -> Res<()> {
    let (f, m) = de_mentira(tres(json!({})), json!({}))?;
    m.seguir("a")?;
    assert_eq!(f.diario("tope"), [json!(10)]);
    m.recuperar("a", "/x/m", &|| Err("No hace falta.".into()))?;
    assert_eq!(f.diario("tope").len(), 2);
    m.soltar_copias(["a"])?;
    assert_eq!(f.diario("tope").len(), 3);
    Ok(())
}
#[test]
fn una_copia_rota_se_vuelve_a_quitar() -> Res<()> {
    let t = tempfile::tempdir()?;
    let (mut k, _f, discos) = de_prueba(t.path().to_str().ok_or("Ruta rara.")?)?;
    k.disco_vacio("vdi-uno", 1)?;
    discos.fallar(json!({"corte_crear":1,"no_borra":1}));
    assert!(k.copiar_disco("vdi-uno", "vdi-dos").is_err());
    // Mientras no se pueda quitar, no se dice que no está.
    discos.fallar(json!({"no_borra":1}));
    assert!(k.existe_disco("vdi-dos").is_err());
    discos.fallar(json!({}));
    assert!(!k.existe_disco("vdi-dos")?);
    assert_eq!(discos.nombres()?, ["vdi-uno"]);
    k.copiar_disco("vdi-uno", "vdi-dos")
}
#[test]
fn una_congelada_que_no_contesta_no_ha_seguido() -> Res<()> {
    let quieta = json!({"maquinas":{"a":{"nombre":"vdi-a","xml":"<domain/>","estado":[3,5]}}});
    let fallos = json!({"estado":[{"mal":[38,"cortada"]}, {"mal":[42,"ya no está"]}]});
    let (_f, m) = de_mentira(quieta, fallos)?;
    assert!(m.congeladas().is_err());
    assert!(m.congeladas()?.is_empty());
    assert_eq!(m.congeladas()?.len(), 1);
    Ok(())
}
#[test]
fn las_variables_uefi_en_uso_no_se_borran() -> Res<()> {
    let t = tempfile::tempdir()?;
    let carpeta = t.path().to_str().ok_or("Ruta rara.")?;
    let (mut k, f, discos) = de_prueba(carpeta)?;
    discos.almacen().disco_vacio("vdi-a-vars", 1)?;
    let ruta = format!("{carpeta}/vdi-a-vars");
    for nvram in [
        format!("<nvram>{ruta}</nvram>"),
        format!("<nvram type='file'><source file='{ruta}'/></nvram>"),
    ] {
        let xml = format!("<domain><os>{nvram}</os><devices/></domain>");
        let una = json!({"nombre":"vdi-a-g1","xml":xml,"estado":[1,1]});
        f.poner(json!({"maquinas":{"a":una}}), json!({}));
        assert!(k.borrar_disco("vdi-a-vars").is_err());
    }
    f.poner(json!({"maquinas":{}}), json!({}));
    k.borrar_disco("vdi-a-vars")
}
#[test]
fn una_que_falla_no_deja_congeladas_a_las_demas() -> Res<()> {
    let fallos = json!({"buscar":[{"mal":[38,"cortada"]}]});
    let (f, m) = de_mentira(tres(json!({})), fallos)?;
    assert!(m.soltar_copias(["a", "b"]).is_err());
    assert_eq!(f.diario("descongelar"), [json!("b")]);
    Ok(())
}
