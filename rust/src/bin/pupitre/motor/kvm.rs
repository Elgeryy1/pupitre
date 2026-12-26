//! Discos y máquinas juntos: el trait `Motor` sobre libvirt. Aún no está conectado al portal.
//! Casi todo puede tardar: hay que llamarlo sin tener cogida la base ni el estado del portal.
use super::{
    Error,
    almacen::{self, Almacen, Volcado, cerrar, es_medio, sin_carpeta},
    maquinas::{Maquinas, Res, aparatos, dato},
    miniatura,
    taller::{ConBase, Taller},
    windows::Marca,
};
use crate::{
    solo::{
        almacenes::{Almacenes, USOS},
        invitado::Falla,
        motor::{Contenido, Disco, Medida, Motor, de_fabrica, propio},
    },
    xml::{ficha::Real, redes::Configuracion},
};
use rusqlite::{Connection, OpenFlags, TransactionBehavior};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet, VecDeque},
    io::{self, BufRead, Read, Write},
    os::unix::net::UnixStream,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use xmltree::Element;

/// Da el XML de una máquina por su UUID, una vez por intento.
pub type Definir = Arc<dyn Fn(&str) -> Res<String> + Send + Sync>;

/// El controlador de pruebas de libvirt solo admite máquinas suyas.
fn de_test(xml: &str) -> Res<String> {
    let mut x = Element::parse(xml.as_bytes())?;
    x.attributes.insert("type".into(), "test".into());
    // Tampoco pone solo el controlador USB, como sí hace con un equipo de verdad.
    if let Some(d) = x.get_mut_child("devices")
        && !d.children.iter().any(|n| {
            n.as_element().is_some_and(|c| {
                c.name == "controller" && c.attributes.get("type").is_some_and(|t| t == "usb")
            })
        })
    {
        let mut usb = Element::new("controller");
        usb.attributes.insert("type".into(), "usb".into());
        usb.attributes.insert("index".into(), "0".into());
        d.children.push(xmltree::XMLNode::Element(usb));
    }
    let mut b = vec![];
    x.write(&mut b)?;
    Ok(String::from_utf8(b)?)
}

#[derive(Clone)]
pub struct Kvm {
    m: Maquinas,
    a: Almacen,
    pub(super) taller: Taller,
    pub(super) definir: Definir,
    /// La carpeta del controlador de pruebas de libvirt no existe: no se puede medir.
    pub(super) de_mentira: bool,
}
impl Kvm {
    /// El de un portal. `uri` nunca se deduce: la da quien lo arranca.
    pub fn abrir(
        uri: &str,
        pozo: &str,
        carpeta: &str,
        base: ConBase,
        reg: Arc<Almacenes>,
    ) -> Res<Self> {
        let red = Configuracion::leer()?;
        let carpetas = reg.nombres().into_iter().filter_map(|n| reg.carpeta(&n));
        let carpetas = carpetas.map(|c| c.to_string_lossy().into_owned()).collect();
        let a = Almacen::con_almacenes(uri, pozo, &red.prefijo, reg);
        let maquinas = Maquinas::nuevas(uri, pozo, carpeta, red).con_carpetas(carpetas);
        let taller = Taller::nuevo(maquinas, a);
        let mut definir = taller.clone().definir(base);
        // El controlador de pruebas de libvirt solo admite máquinas suyas.
        let de_mentira = cfg!(debug_assertions) && uri.starts_with("test:");
        if de_mentira {
            let real = definir;
            definir = Arc::new(move |uuid| de_test(&real(uuid)?));
        }
        Ok(Self {
            de_mentira,
            ..Self::nuevo(taller, definir)
        })
    }
    /// Lo que hay que dejar hecho antes de atender a nadie.
    pub fn preparar(&self) -> Res<()> {
        self.m.preparar()?;
        if let Err(e) = self.taller.renovar_firmware() {
            eprintln!("No se han podido renovar los firmwares con logotipo: {e}");
        }
        Ok(())
    }
    /// Lo que alguna máquina tiene abierto para escribir. Un ISO conectado se puede leer tal cual; esto no.
    pub fn escritos(&self) -> Res<BTreeSet<String>> {
        let l = self.m.discos_en_marcha()?.into_iter();
        Ok(l.filter(|(_, u)| !u.lectura).map(|(n, _)| n).collect())
    }
    /// Foto de un disco en uso, en otro nuevo. La hace libvirt. Devuelve si el invitado congeló antes sus archivos.
    pub fn copia_viva(&self, nombre: &str, nuevo: &str, cortar: &dyn Fn() -> Res<()>) -> Res<bool> {
        self.nuestro(nuevo)?;
        self.m.copia_viva(&self.a, nombre, nuevo, cortar)
    }
    /// Deshace las copias en marcha que dejó un corte del portal.
    pub fn soltar_copias(&self, uuids: &[String]) -> Res<()> {
        self.m.soltar_copias(uuids.iter().map(String::as_str))
    }
    pub fn almacenes(&self) -> &Arc<Almacenes> {
        self.a.almacenes()
    }
    /// Bytes del almacén de siempre.
    pub fn principal(&self) -> Res<(i64, i64)> {
        if self.de_mentira {
            return Ok((100 << 30, 50 << 30));
        }
        self.a.espacio()
    }
    pub fn releer(&self, nombre: &str) -> Res<Box<dyn io::Read + Send>> {
        self.a.releer(nombre)
    }
    pub fn con_la_base_de_aqui<'a>(
        &self,
        datos: impl Read + 'a,
        base: Option<&str>,
    ) -> Res<Box<dyn Read + 'a>> {
        self.a.con_la_base_de_aqui(datos, base)
    }
    pub fn ruta(&self, disco: &str) -> String {
        let reg = self.a.almacenes();
        let suya = reg.donde(disco).and_then(|a| reg.carpeta(&a));
        suya.map_or_else(
            || self.m.ruta(disco),
            |c| format!("{}/{disco}", c.display()),
        )
    }
    /// Bytes del almacén donde está ese disco.
    pub fn espacio_de(&self, disco: &str) -> Res<(i64, i64)> {
        let reg = self.a.almacenes();
        let suyo = reg.donde(disco).and_then(|a| reg.espacio(&a));
        suyo.map_or_else(|| self.principal(), Ok)
    }
    /// Lo que ocupa una memoria guardada. Libvirt la escribe por su cuenta: hay que mirar la carpeta otra vez.
    pub fn memoria(&self, archivo: &str) -> Res<i64> {
        self.a.refrescar()?;
        Ok(self.a.medida(archivo)?.ocupado)
    }
    /// Si esa memoria se guardó entera. Una a medias, libvirt no la admite.
    pub fn memoria_entera(&self, archivo: &str) -> Res<bool> {
        self.m.memoria_entera(&self.m.ruta(archivo))
    }
    /// Si libvirt aún está con un trabajo suyo, como guardar su memoria.
    pub fn trabajando(&self, uuid: &str) -> Res<bool> {
        self.m.trabajando(uuid)
    }
    /// Lo que hace falta para definir una máquina de prueba, que solo tiene ese disco.
    pub fn de_prueba(&self, disco: &str) -> Res<Real> {
        self.nuestro(disco)?;
        let d = self.a.ficha(disco)?;
        Ok(Real {
            sitios: Default::default(),
            carpeta: self.m.carpeta().into(),
            disco: d.ruta,
            base: d.base,
            codigo: None,
        })
    }
    /// Una máquina que no está en la base de datos.
    pub fn encender_prueba(&self, uuid: &str, xml: &str) -> Res<()> {
        self.m.encender(uuid, &|| {
            if self.de_mentira {
                return de_test(xml);
            }
            Ok(xml.into())
        })
    }
    /// ¿Contesta su pantalla y se ve algo en ella?
    pub fn da_imagen(&self, uuid: &str) -> Res<bool> {
        let Some(fd) = self.m.pantalla(uuid)? else {
            return Ok(false);
        };
        let mut s = UnixStream::from(fd);
        s.set_nonblocking(false)?;
        s.set_read_timeout(Some(Duration::from_secs(5)))?;
        let mut saludo = [0; 4];
        s.read_exact(&mut saludo)?;
        drop(s);
        let foto = self.miniatura(uuid)?;
        Ok(saludo == *b"RFB " && foto.is_some_and(|f| miniatura::se_ve_algo(&f)))
    }
    pub fn maquinas(&self) -> &Maquinas {
        &self.m
    }
    pub fn congeladas(&self) -> Res<BTreeSet<String>> {
        self.m.congeladas()
    }
    pub fn seguir(&self, uuid: &str) -> Res<()> {
        self.m.seguir(uuid)
    }
    pub fn poner_limites(&self, uuid: &str, x: &pupitre::limites::Valores) -> Res<()> {
        self.m.limitar(uuid, x)
    }
    pub fn listo(&self, uuid: &str, windows: bool) -> bool {
        if windows {
            self.m.listo_windows(uuid)
        } else {
            self.m.listo(uuid)
        }
    }
    pub fn tecla(&self, uuid: &str) -> Res<()> {
        self.m.tecla(uuid)
    }
    pub fn marca(&self, uuid: &str) -> Option<Marca> {
        self.m.marca(uuid)
    }
    /// `None` si no está. Falla si no se puede saber.
    pub fn disco(&self, nombre: &str) -> Res<Option<Disco>> {
        Ok(self.inventario()?.remove(nombre))
    }
    pub fn nuevo(taller: Taller, definir: Definir) -> Self {
        let (m, a) = (taller.m.clone(), taller.a.clone());
        Self {
            m,
            a,
            taller,
            definir,
            de_mentira: false,
        }
    }
    /// El archivo de un medio, a cero y con ese tamaño.
    pub fn renovar_medio(&mut self, nombre: &str, tam: i64) -> Res<()> {
        self.medio(nombre)?;
        self.borrar_disco(nombre)?;
        self.crudo(nombre, tam)
    }
    pub fn volcar(&self, nombre: &str, desde: i64, largo: i64) -> Res<Volcado> {
        self.medio(nombre)?;
        self.parado(nombre)?;
        self.a.volcado(nombre, desde, largo)
    }
    /// Con el disco abierto por una máquina, tocarlo lo estropearía. Libvirt no lo comprueba.
    fn parado(&self, disco: &str) -> Res<()> {
        if self.m.discos_en_marcha()?.contains_key(disco) {
            return Err("El disco está en uso.".into());
        }
        Ok(())
    }
    fn nuestro(&self, disco: &str) -> Res<()> {
        if !self.propio(disco) {
            return Err("Volumen ajeno.".into());
        }
        Ok(())
    }
    /// Un ISO o un disquete nuestro. Un disco no se escribe por trozos.
    fn medio(&self, nombre: &str) -> Res<()> {
        self.nuestro(nombre)?;
        if !es_medio(nombre) {
            return Err("Ese volumen no es un medio.".into());
        }
        Ok(())
    }
}
impl Motor for Kvm {
    fn inventario(&self) -> Res<BTreeMap<String, Disco>> {
        let usados = self.m.discos_en_marcha()?.into_keys().collect();
        self.a.inventario(&usados)
    }
    fn espacio(&self) -> Res<(i64, i64)> {
        let reg = self.a.almacenes();
        let suyo = reg.uso(USOS[0]).and_then(|n| reg.espacio(&n));
        suyo.map_or_else(|| self.principal(), Ok)
    }
    fn medida(&self, nombre: &str) -> Res<Medida> {
        self.a.medida(nombre)
    }
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Res<()> {
        self.nuestro(nombre)?;
        self.parado(nombre)?;
        self.a.ampliar(nombre, gib)
    }
    fn liberar(&mut self, uuid: &str, _volumen: &str, windows: bool) -> Res<bool> {
        self.m.vaciar_huecos(uuid, windows)
    }
    fn prefijo(&self) -> &str {
        self.m.prefijo()
    }
    fn disco_vacio(&mut self, nombre: &str, gib: i64) -> Res<()> {
        self.nuestro(nombre)?;
        self.a.disco_vacio(nombre, gib)
    }
    fn copiar_capa(&mut self, origen: &str, nuevo: &str) -> Res<()> {
        self.nuestro(nuevo)?;
        self.parado(origen)?;
        self.a.copiar_capa(origen, nuevo)
    }
    fn copiar_disco(&mut self, origen: &str, nuevo: &str) -> Res<()> {
        self.nuestro(nuevo)?;
        self.parado(origen)?;
        self.a.copiar_disco(origen, nuevo)
    }
    fn sin_identidad(&mut self, uuid: &str, windows: bool) -> Res<()> {
        if windows {
            return self.m.generalizar(uuid);
        }
        self.m.limpiar_identidad(uuid)
    }
    fn propio(&self, nombre: &str) -> bool {
        propio(self.m.prefijo(), nombre)
    }
    fn existe_disco(&self, nombre: &str) -> Res<bool> {
        self.a.quitar_roto(nombre)?;
        self.a.existe_disco(nombre)
    }
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Res<()> {
        self.nuestro(nuevo)?;
        self.a.disco_desde(base, nuevo, 0)
    }
    fn borrar_disco(&mut self, nombre: &str) -> Res<()> {
        self.nuestro(nombre)?;
        // También unas variables UEFI: la máquina las perdería al apagarse.
        if self.m.en_uso(nombre)? {
            return Err("El disco está en uso.".into());
        }
        // Sin mirar la carpeta, una memoria guardada no consta y se daría por borrada.
        if nombre.ends_with(".save") {
            self.a.refrescar()?;
        }
        self.a.borrar_disco(nombre, false)
    }
    fn borrar_base(&mut self, nombre: &str) -> Res<()> {
        if !de_fabrica(nombre) {
            return Err("Volumen ajeno.".into());
        }
        self.parado(nombre)?;
        self.a.borrar_disco(nombre, true)
    }
    /// Lo podrán abrir varias máquinas a la vez.
    fn crudo(&mut self, nombre: &str, tam: i64) -> Res<()> {
        self.medio(nombre)?;
        self.a.crudo(nombre, tam, true)
    }
    fn escribir(&mut self, nombre: &str, desde: i64, dato: &[u8]) -> Res<()> {
        self.medio(nombre)?;
        self.a.escribir(nombre, desde, dato)
    }
    fn leer(&self, nombre: &str, desde: i64, largo: i64) -> Res<Vec<u8>> {
        self.medio(nombre)?;
        self.a.leer(nombre, desde, largo)
    }
    fn encender(&mut self, uuid: &str, volumen: &str) -> Res<()> {
        self.m.encender(uuid, &|| {
            let xml = (self.definir)(uuid)?;
            let raiz = Element::parse(xml.as_bytes())?;
            let mut discos =
                aparatos(&raiz, "disk").filter_map(|x| dato(x, "source", "file").map(sin_carpeta));
            if !discos.any(|n| n == volumen) {
                return Err("La definición no lleva el disco de este escritorio.".into());
            }
            Ok(xml)
        })
    }
    fn suspender(&mut self, uuid: &str, archivo: &str) -> Res<()> {
        self.nuestro(archivo)?;
        self.m.suspender(uuid, &self.m.ruta(archivo))
    }
    fn reanudar(&mut self, uuid: &str, volumen: &str, archivo: &str, sello: &str) -> Res<()> {
        self.nuestro(archivo)?;
        // Si se hubiera escrito en el disco, esa memoria ya no casa con él y lo estropearía.
        let ahora = self
            .a
            .contenido(volumen)?
            .map(|c| c.sello)
            .unwrap_or_default();
        if sello != ahora {
            return Err("El disco ha cambiado desde que se suspendió.".into());
        }
        self.m
            .recuperar(uuid, &self.m.ruta(archivo), &|| (self.definir)(uuid))
    }
    fn apagar(&mut self, uuid: &str) -> Res<()> {
        self.m.apagar(uuid)
    }
    fn forzar(&mut self, uuid: &str) -> Res<()> {
        self.m.forzar(uuid)
    }
    fn reiniciar(&mut self, uuid: &str, forzar: bool) -> Res<()> {
        if forzar {
            self.m.reset(uuid)
        } else {
            self.m.reiniciar(uuid)
        }
    }
    fn desenchufar(&mut self, uuid: &str, fuera: &[&str]) -> Res<()> {
        self.m.desenchufar(uuid, fuera)
    }
    fn averiar_disco(&self, uuid: &str, poner: bool) -> Res<()> {
        self.m.averiar_disco(uuid, poner)
    }
    fn en_marcha(&self) -> Res<BTreeSet<String>> {
        self.m.en_marcha()
    }
    fn miniatura(&self, uuid: &str) -> Res<Option<Vec<u8>>> {
        self.m.miniatura(uuid, 560)
    }
    fn olvidar_tpm(&mut self, uuid: &str) -> Res<()> {
        self.m.olvidar_tpm(uuid)
    }
    fn apagado_limpio(&self, uuid: &str) -> Option<bool> {
        self.m.ultimo_final(uuid)
    }
    fn apagado_dentro(&self, uuid: &str) -> bool {
        self.m.apagado_dentro(uuid)
    }
    fn contenido(&self, nombre: &str) -> Res<Option<Contenido>> {
        self.a.contenido(nombre)
    }
    fn leer_disco(&self, nombre: &str) -> Res<Box<dyn Read + Send>> {
        self.a.leer_disco(nombre)
    }
    fn recibir(&self, nombre: &str, datos: &mut dyn Read, base: Option<&str>) -> Res<()> {
        self.a.recibir(nombre, datos, base)
    }
    fn prever(&self, nombre: &str, largo: u64) {
        self.a.prever(nombre, largo)
    }
    fn incorporar(&mut self, nombre: &str, capacidad: i64, base: Option<&str>) -> Res<()> {
        self.a.incorporar(nombre, capacidad, base)
    }
    fn descartar(&self, nombre: &str) {
        self.a.descartar(nombre)
    }
}

/// Los XML que dará `definir`, en orden. El último se repite.
pub(super) type Definiciones = Arc<Mutex<BTreeMap<String, VecDeque<String>>>>;
pub(super) fn de_lista(l: &Definiciones) -> Definir {
    let l = l.clone();
    Arc::new(move |uuid| {
        let mut l = cerrar(&l);
        let suyos = l.get_mut(uuid).ok_or("Falta la definición.")?;
        let uno = suyos.pop_front().ok_or("Falta la definición.")?;
        if suyos.is_empty() {
            suyos.push_back(uno.clone());
        }
        Ok(uno)
    })
}
/// Como el portal: una transacción cada vez, con la base cogida solo mientras tanto.
pub(super) fn de_archivo(ruta: &str) -> Res<ConBase> {
    let modo = OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX;
    let bd = Mutex::new(Connection::open_with_flags(ruta, modo)?);
    Ok(Arc::new(move |hacer| {
        let mut bd = cerrar(&bd);
        let t = bd.transaction_with_behavior(TransactionBehavior::Immediate)?;
        hacer(&t)?;
        Ok(t.commit()?)
    }))
}
/// Una orden, en JSON: `["forzar","uuid"]`. Solo sirve para comparar con Python.
pub(super) fn ordenar(k: &mut Kvm, defs: &Definiciones, o: &[Value]) -> Res<Value> {
    let t = |i: usize| o.get(i).and_then(Value::as_str).ok_or("Falta un texto.");
    let n = |i: usize| o.get(i).and_then(Value::as_u64);
    let textos = |desde: usize| o.iter().skip(desde).filter_map(Value::as_str);
    let nada = |()| Value::Null;
    Ok(match t(0)? {
        "encender" => {
            let suyos = textos(3).map(str::to_owned).collect();
            cerrar(defs).insert(t(1)?.into(), suyos);
            nada(k.encender(t(1)?, t(2)?)?)
        }
        "apagar" => nada(k.apagar(t(1)?)?),
        "forzar" => nada(k.forzar(t(1)?)?),
        "reiniciar" => nada(k.reiniciar(t(1)?, false)?),
        "reset" => nada(k.reiniciar(t(1)?, true)?),
        "desenchufar" => nada(k.desenchufar(t(1)?, &textos(2).collect::<Vec<_>>())?),
        "seguir" => nada(k.m.seguir(t(1)?)?),
        "limitar" => {
            let x = o.get(2).ok_or("Faltan los límites.")?;
            nada(k.poner_limites(t(1)?, &serde_json::from_value(x.clone())?)?)
        }
        "en_marcha" => json!(k.en_marcha()?),
        "congeladas" => json!(k.m.congeladas()?),
        "discos_en_marcha" => {
            let l = k.m.discos_en_marcha()?.into_iter();
            l.map(|(n, u)| {
                let uso = json!({"uuid":u.uuid,"destino":u.destino,"lectura":u.lectura});
                (n, uso)
            })
            .collect::<serde_json::Map<_, _>>()
            .into()
        }
        "xml" => json!(k.m.xml(t(1)?)?),
        "final" => json!(k.apagado_limpio(t(1)?)),
        // El aviso llega por otro hilo.
        "esperar_final" => {
            let inicio = Instant::now();
            while k.apagado_limpio(t(1)?).is_none() && inicio.elapsed() < Duration::from_secs(5) {
                std::thread::sleep(Duration::from_millis(5));
            }
            json!(k.apagado_limpio(t(1)?))
        }
        "preparar" => json!(k.m.preparar()?),
        "quitar_filtros" => nada(k.m.quitar_filtros(None)?),
        "olvidar_tpm" => nada(k.olvidar_tpm(t(1)?)?),
        "orden" => {
            let espera = Duration::from_secs(n(2).ok_or("Falta el plazo.")?);
            let args: Vec<_> = textos(4).collect();
            let r = k.m.orden(t(1)?, t(3)?, &args, espera)?;
            json!(r.map(|(c, s)| (c, String::from_utf8_lossy(&s).into_owned())))
        }
        "listo" => k.m.listo(t(1)?).into(),
        "sin_identidad" => nada(k.sin_identidad(t(1)?, false)?),
        "tecla" => nada(k.tecla(t(1)?)?),
        "marca" => k.marca(t(1)?).map_or(
            Value::Null,
            |m| json!({"disco":m.disco,"remoto":m.remoto,"cifrado":m.cifrado,"usuario":m.usuario}),
        ),
        "generalizar" => nada(k.sin_identidad(t(1)?, true)?),
        "vaciar_huecos" => k.m.vaciar_huecos(t(1)?, false)?.into(),
        "vaciar_windows" => k.m.vaciar_huecos(t(1)?, true)?.into(),
        // Con un archivo, deja allí la imagen.
        "miniatura" => match k.miniatura(t(1)?)? {
            None => Value::Null,
            Some(foto) => {
                if let Ok(f) = t(2) {
                    std::fs::write(f, &foto)?;
                }
                true.into()
            }
        },
        // Lo que se haría al encenderlo, sin llegar a encenderlo.
        "definir" => json!((k.definir)(t(1)?)?),
        "firmware" => json!(k.taller.firmware(t(1)?)),
        "renovar_firmware" => nada(k.taller.renovar_firmware()?),
        "pantalla" => json!(k.m.pantalla(t(1)?)?.is_some()),
        "canal" => {
            let hasta = Instant::now() + Duration::from_secs(n(3).unwrap_or(15));
            let sigue = n(4) != Some(0);
            match k.m.canal(t(1)?).pedir(t(2)?, hasta, &|| sigue) {
                Ok(b) => String::from_utf8_lossy(&b).into(),
                Err(Falla::Mudo(m)) => json!({"mudo":m}),
                Err(Falla::Problema(m)) => json!({"problema":m}),
                Err(Falla::Cancelado) => "cancelado".into(),
                Err(Falla::Interno(e)) => return Err(e),
            }
        }
        // Con un número, se corta al preguntar esa vez.
        "copia_viva" => {
            let quedan = Mutex::new(n(3).unwrap_or(u64::MAX));
            let cortar = || -> Res<()> {
                let mut n = cerrar(&quedan);
                *n -= 1;
                if *n == 0 {
                    return Err("Se ha cortado.".into());
                }
                Ok(())
            };
            k.m.copia_viva(&k.a, t(1)?, t(2)?, &cortar)?.into()
        }
        "soltar_copias" => nada(k.m.soltar_copias(textos(1))?),
        "motor" => match t(1)? {
            "inventario" => json!(
                k.inventario()?
                    .into_iter()
                    .map(|(n, d)| (n, d.en_uso))
                    .collect::<BTreeMap<_, _>>()
            ),
            "ampliar" => nada(k.ampliar(t(2)?, 9)?),
            "borrar_disco" => nada(k.borrar_disco(t(2)?)?),
            "copiar_disco" => nada(k.copiar_disco(t(2)?, t(3)?)?),
            "copiar_capa" => nada(k.copiar_capa(t(2)?, t(3)?)?),
            "disco_desde" => nada(k.disco_desde(t(2)?, t(3)?)?),
            "disco_vacio" => nada(k.disco_vacio(t(2)?, 1)?),
            "borrar_base" => nada(k.borrar_base(t(2)?)?),
            "existe" => k.existe_disco(t(2)?)?.into(),
            "crudo" => nada(k.crudo(t(2)?, 9)?),
            "escribir" => nada(k.escribir(t(2)?, 0, b"medio")?),
            "leer" => json!(k.leer(t(2)?, 0, 9)?),
            _ => return Err("Orden no válida.".into()),
        },
        _ => almacen::ordenar(&k.a, o)?,
    })
}
/// `pupitre motor maquinas [portal.db [uid gid]]`: una orden por línea, siempre sobre `test:///default`. Con una base de datos, las definiciones
/// salen de ella y no de la orden.
pub fn diagnostico(args: &[String]) -> Result<(), Error> {
    let red = Configuracion::leer()?;
    let mut a = Almacen::nuevo(super::URI, "default-pool", &red.prefijo);
    let (base, cuentas) = args.split_at(args.len().min(1));
    match cuentas {
        [] => {}
        [uid, gid] => a.con_cuentas(uid, gid)?,
        _ => return Err("Uso: pupitre motor maquinas [portal.db [uid gid]]".into()),
    }
    let m = Maquinas::nuevas(super::URI, "default-pool", "/default-pool", red);
    let defs = Definiciones::default();
    let taller = Taller::nuevo(m, a);
    let definir = match base.first() {
        None => de_lista(&defs),
        Some(ruta) => taller.clone().definir(de_archivo(ruta)?),
    };
    let mut k = Kvm::nuevo(taller, definir);
    for linea in io::stdin().lock().lines() {
        let o: Vec<Value> = serde_json::from_str(&linea?)?;
        let r = almacen::responder(ordenar(&mut k, &defs, &o));
        writeln!(io::stdout(), "{r}")?;
    }
    Ok(())
}
