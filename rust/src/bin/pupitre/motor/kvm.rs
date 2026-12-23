//! Discos y máquinas juntos: el trait `Motor` sobre libvirt. Aún no está conectado al portal.
use super::{
    Error,
    almacen::{self, Almacen, cerrar, sin_carpeta},
    maquinas::{Maquinas, Res, aparatos, dato},
};
use crate::{
    solo::{
        invitado::Falla,
        motor::{Contenido, Disco, Medida, Motor, propio},
    },
    xml::redes::Configuracion,
};
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, BTreeSet, VecDeque},
    io::{self, BufRead, Read, Write},
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use xmltree::Element;

/// Da el XML de una máquina por su UUID, una vez por intento.
pub type Definir = Arc<dyn Fn(&str) -> Res<String> + Send + Sync>;

#[derive(Clone)]
pub struct Kvm {
    m: Maquinas,
    a: Almacen,
    definir: Definir,
    /// Lo último que se supo. Que libvirt no conteste no significa que se haya parado todo.
    vivos: Arc<Mutex<BTreeSet<String>>>,
}
impl Kvm {
    /// Falla si no se puede saber qué hay en marcha.
    pub fn nuevo(m: Maquinas, a: Almacen, definir: Definir) -> Res<Self> {
        let vivos = Arc::new(Mutex::new(m.en_marcha()?));
        Ok(Self {
            m,
            a,
            definir,
            vivos,
        })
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
}
impl Motor for Kvm {
    fn inventario(&self) -> Res<BTreeMap<String, Disco>> {
        let usados = self.m.discos_en_marcha()?.into_keys().collect();
        self.a.inventario(&usados)
    }
    fn espacio(&self) -> Res<(i64, i64)> {
        self.a.espacio()
    }
    fn medida(&self, nombre: &str) -> Res<Medida> {
        self.a.medida(nombre)
    }
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Res<()> {
        self.nuestro(nombre)?;
        self.parado(nombre)?;
        self.a.ampliar(nombre, gib)
    }
    fn liberar(&mut self, uuid: &str) -> Res<bool> {
        self.m.vaciar_huecos(uuid)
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
    /// Falta traducir los guiones que limpian por dentro. Sin ellos no se guarda ninguna plantilla: llevaría la identidad del original.
    fn sin_identidad(&mut self, _uuid: &str, _windows: bool) -> Res<()> {
        Err("Este motor aún no prepara escritorios para copiarlos.".into())
    }
    fn propio(&self, nombre: &str) -> bool {
        propio(self.m.prefijo(), nombre)
    }
    fn existe_disco(&self, nombre: &str) -> bool {
        self.a.existe_disco(nombre).unwrap_or(false)
    }
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Res<()> {
        self.nuestro(nuevo)?;
        self.a.disco_desde(base, nuevo, 0)
    }
    fn borrar_disco(&mut self, nombre: &str) -> Res<()> {
        self.nuestro(nombre)?;
        self.parado(nombre)?;
        self.a.borrar_disco(nombre, false)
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
    fn en_marcha(&self) -> BTreeSet<String> {
        let ahora = self.m.en_marcha();
        let mut vivos = cerrar(&self.vivos);
        match ahora {
            Ok(v) => *vivos = v,
            Err(e) => eprintln!("No se sabe qué hay en marcha: {e}"),
        }
        vivos.clone()
    }
    fn olvidar_tpm(&mut self, uuid: &str) -> Res<()> {
        self.m.olvidar_tpm(uuid)
    }
    fn apagado_limpio(&self, uuid: &str) -> Option<bool> {
        self.m.ultimo_final(uuid)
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
        "seguir" => nada(k.m.seguir(t(1)?)?),
        "en_marcha" => json!(k.m.en_marcha()?),
        "vivos" => json!(k.en_marcha()),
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
        "vaciar_huecos" => k.liberar(t(1)?)?.into(),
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
            _ => return Err("Orden no válida.".into()),
        },
        _ => almacen::ordenar(&k.a, o)?,
    })
}
/// `pupitre motor maquinas`: una orden por línea, siempre sobre `test:///default`.
pub fn diagnostico() -> Result<(), Error> {
    let red = Configuracion::leer()?;
    let a = Almacen::nuevo(super::URI, "default-pool", &red.prefijo);
    let m = Maquinas::nuevas(super::URI, "default-pool", "/default-pool", red);
    let defs = Definiciones::default();
    let mut k = Kvm::nuevo(m, a, de_lista(&defs))?;
    for linea in io::stdin().lock().lines() {
        let o: Vec<Value> = serde_json::from_str(&linea?)?;
        let r = almacen::responder(ordenar(&mut k, &defs, &o));
        writeln!(io::stdout(), "{r}")?;
    }
    Ok(())
}
