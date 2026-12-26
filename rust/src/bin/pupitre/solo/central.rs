//! El motor que usa el portal. El simulado cambia al momento y se deshace con la transacción. Uno real no se puede deshacer:
//! - Lo que solo puede fallar sin perder nada (iniciar, parar, borrar) se apunta y sale cuando SQLite ya ha confirmado.
//! - Lo que hace falta antes (crear y copiar discos, esperar a que pare) se hace con la base suelta. La transacción se repite hasta que
//!   no pide nada nuevo, y solo entonces se confirma. Ver `faenas.rs`.
use super::{
    Error,
    colas::Cola,
    motor::{self, Disco, Medida, Motor, Simulado},
    nodos::Varios,
};
use crate::motor::real::Kvm;
use rusqlite::Connection;
use std::{
    collections::{BTreeMap, BTreeSet},
    io::Read,
    sync::{Arc, Mutex, PoisonError},
};

const AUN_NO: &str = "Este cambio aún no se puede hacer con el motor real.";
/// Falta su guion: la plantilla llevaría la identidad del original.
pub(super) const SIN_WINDOWS: &str =
    "Este servidor aún no puede preparar un Windows para copiarlo. No se ha cambiado nada.";

/// Un cambio en libvirt.
#[derive(Clone, Debug, PartialEq)]
pub(super) enum Obra {
    Encender {
        uuid: String,
        volumen: String,
    },
    Apagar(String),
    Forzar(String),
    Reiniciar {
        uuid: String,
        forzar: bool,
    },
    Tpm(String),
    Suspender {
        uuid: String,
        archivo: String,
    },
    Reanudar {
        uuid: String,
        volumen: String,
        archivo: String,
        sello: String,
    },
    /// Los límites se leen al cumplirla: con dos cambios seguidos queda el último.
    Limites(String),
    Borrar(String),
    BorrarBase(String),
    // Antes de confirmar
    /// Con la máquina encendida: lo hace su agente.
    SinIdentidad(String),
    /// Vuelve cuando ya está parada.
    Parar {
        uuid: String,
        forzar: bool,
    },
    /// Lo que dejó a medias un intento anterior.
    Resto(String),
    Vacio(String, i64),
    Desde(String, String),
    Capa(String, String),
    /// Las variables UEFI: unos KiB que no se apartan, o el sitio del disco contaría dos veces.
    Vars(String, String),
    Copia(String, String),
    Ampliar(String, i64),
    Liberar {
        uuid: String,
        volumen: String,
        windows: bool,
    },
    /// El archivo de un medio, a cero y con ese tamaño.
    Medio(String, i64),
    /// Un disco recibido de una copia de seguridad: su nombre, su capacidad y su base.
    Incorporar(String, i64, Option<String>),
}
impl Obra {
    /// La máquina o el disco que ocupa mientras se hace.
    pub fn de(&self) -> &str {
        match self {
            Self::Encender { uuid, .. }
            | Self::Apagar(uuid)
            | Self::Forzar(uuid)
            | Self::Reiniciar { uuid, .. }
            | Self::Suspender { uuid, .. }
            | Self::Reanudar { uuid, .. }
            | Self::Parar { uuid, .. }
            | Self::SinIdentidad(uuid)
            | Self::Limites(uuid)
            | Self::Tpm(uuid) => uuid,
            Self::Borrar(n)
            | Self::BorrarBase(n)
            | Self::Resto(n)
            | Self::Vacio(n, _)
            | Self::Desde(_, n)
            | Self::Capa(_, n)
            | Self::Vars(_, n)
            | Self::Copia(_, n)
            | Self::Ampliar(n, _)
            | Self::Liberar { volumen: n, .. }
            | Self::Medio(n, _)
            | Self::Incorporar(n, ..) => n,
        }
    }
    /// Cambiar los límites no impide dar otras órdenes: solo guarda su turno.
    pub fn ocupa(&self) -> bool {
        !matches!(self, Self::Limites(_))
    }
    /// El disco que crea.
    pub fn nuevo(&self) -> Option<&str> {
        match self {
            Self::Vacio(n, _)
            | Self::Desde(_, n)
            | Self::Capa(_, n)
            | Self::Vars(_, n)
            | Self::Copia(_, n)
            | Self::Incorporar(n, ..) => Some(n),
            _ => None,
        }
    }
}

/// Lo último que se supo de libvirt. Se mira con la base suelta y se consulta con ella cogida.
#[derive(Clone, Default)]
pub(super) struct Vista {
    pub vivos: BTreeSet<String>,
    pub discos: BTreeMap<String, Disco>,
    pub espacio: (i64, i64),
    /// El del almacén de siempre.
    pub principal: (i64, i64),
}

/// Qué hacer con el disco de un escritorio que se queda «copiando», «creando» o «restaurando».
#[derive(Clone, Default)]
pub struct Encargo {
    pub que: Que,
    /// Estaba en marcha, o se pidió iniciarlo.
    pub encender: bool,
}
/// Un punto de recuperación que se va a guardar.
#[derive(Clone)]
pub struct Nuevo {
    pub id: String,
    pub nombre: String,
    pub quien: Option<i64>,
    /// `mano`, `auto` o `examen`.
    pub tipo: &'static str,
}
#[derive(Clone, Default)]
pub enum Que {
    /// Lo que diga su estado.
    #[default]
    Estado,
    Guardar(Nuevo),
    Volver(String),
    /// Una plantilla nueva o una versión.
    Plantilla(super::plantillas::Guardado),
}

#[derive(Clone)]
pub(super) struct Real {
    pub kvm: Kvm,
    pub vista: Arc<Vista>,
    pub despues: Vec<Obra>,
    /// Solo en una faena: lo que ya está hecho para esta transacción.
    hechas: Option<Vec<Obra>>,
    pub falta: Option<Obra>,
    pub encargos: BTreeMap<String, Encargo>,
    pub cola: Arc<Cola>,
    /// Quién ha pedido lo que se está apuntando. Cero es el portal.
    pub quien: i64,
    /// Cuántas órdenes han terminado: con una más, una foto empezada antes ya no vale.
    pub cambios: u64,
    /// Máquinas y discos con algo pendiente. Lo comparten todas las copias.
    ocupados: Arc<Mutex<BTreeMap<String, usize>>>,
}
impl Real {
    pub fn nuevo(kvm: Kvm) -> Result<Self, Error> {
        let mut yo = Self {
            kvm,
            vista: Arc::default(),
            despues: vec![],
            hechas: None,
            falta: None,
            encargos: BTreeMap::new(),
            cola: Arc::default(),
            quien: 0,
            cambios: 0,
            ocupados: Arc::default(),
        };
        yo.vista = Arc::new(yo.mirar()?);
        Ok(yo)
    }
    /// Habla con libvirt: sin la base ni el estado.
    pub fn mirar(&self) -> Result<Vista, Error> {
        Ok(Vista {
            vivos: self.kvm.en_marcha()?,
            discos: self.kvm.inventario()?,
            espacio: self.kvm.espacio()?,
            principal: self.kvm.principal()?,
        })
    }
    fn lista(&self) -> std::sync::MutexGuard<'_, BTreeMap<String, usize>> {
        self.ocupados.lock().unwrap_or_else(PoisonError::into_inner)
    }
    pub fn ocupar(&self, clave: &str) {
        *self.lista().entry(clave.into()).or_default() += 1;
    }
    pub fn soltar(&self, clave: &str) {
        let mut l = self.lista();
        if let Some(n) = l.get_mut(clave) {
            *n -= 1;
            if *n == 0 {
                l.remove(clave);
            }
        }
    }
    pub fn para_faena(&self, hechas: &[Obra]) -> Self {
        Self {
            hechas: Some(hechas.to_vec()),
            falta: None,
            ..self.clone()
        }
    }
    /// La que se queda en el estado cuando SQLite confirma.
    pub fn confirmada(mut self) -> Self {
        (self.hechas, self.falta) = (None, None);
        self
    }
    /// Dentro de la transacción, lo último: que ningún disco se quede sin apuntar si el portal cae justo después.
    pub fn apuntar(&self, bd: &Connection) -> Result<(), Error> {
        for o in &self.despues {
            match o {
                Obra::Borrar(v) | Obra::BorrarBase(v) => {
                    bd.execute("INSERT OR IGNORE INTO sobrantes VALUES(?)", [v])?;
                }
                Obra::Tpm(u) => {
                    bd.execute("INSERT OR IGNORE INTO tpm_sobrantes VALUES(?)", [u])?;
                }
                _ => {}
            }
        }
        for v in self.hechas.iter().flatten().filter_map(Obra::nuevo) {
            bd.execute(
                &format!(
                    "DELETE FROM sobrantes WHERE volumen=? AND volumen IN({})",
                    motor::REFERENCIAS
                ),
                [v],
            )?;
        }
        Ok(())
    }
    fn hecha(&self, o: &Obra) -> bool {
        self.hechas.iter().flatten().any(|x| x == o)
    }
    /// Si aún no está hecho, se corta la transacción y se hace con la base suelta.
    fn antes(&mut self, o: Obra) -> Result<(), Error> {
        if self.hecha(&o) {
            return Ok(());
        }
        if self.hechas.is_none() {
            return Err(AUN_NO.into());
        }
        self.falta = Some(o);
        Err("Falta preparar algo antes.".into())
    }
    fn luego(&mut self, o: Obra) -> Result<(), Error> {
        if !self.despues.contains(&o) {
            self.despues.push(o);
        }
        Ok(())
    }
    fn nuestro(&self, nombre: &str) -> Result<(), Error> {
        if self.propio(nombre) {
            Ok(())
        } else {
            Err("Volumen ajeno.".into())
        }
    }
    fn suelto(&self, nombre: &str) -> Result<(), Error> {
        let usado = |d: &Disco| d.base.as_deref() == Some(nombre);
        if self.vista.discos.get(nombre).is_some_and(|d| d.en_uso)
            || self.vista.discos.values().any(usado)
            || self.lista().contains_key(nombre)
        {
            return Err("El disco está en uso.".into());
        }
        Ok(())
    }
    fn detener(&mut self, uuid: &str, forzar: bool) -> Result<(), Error> {
        let uuid = uuid.to_owned();
        if self.hechas.is_none() {
            return self.luego(if forzar {
                Obra::Forzar(uuid)
            } else {
                Obra::Apagar(uuid)
            });
        }
        if !self.vista.vivos.contains(&uuid) {
            return Ok(());
        }
        self.antes(Obra::Parar { uuid, forzar })
    }
}
impl Motor for Real {
    fn tarda(&self) -> bool {
        true
    }
    fn ocupado(&self, clave: &str) -> bool {
        self.lista().contains_key(clave)
    }
    /// La tiene cogida algo que no es una orden de la cola. Parar no espera a que la cola avance.
    fn retenido(&self, clave: &str) -> bool {
        let veces = self.lista().get(clave).copied().unwrap_or_default();
        veces > self.cola.ocupa(clave)
    }
    fn encargar(&mut self, id: &str, e: Encargo) {
        self.encargos.insert(id.into(), e);
    }
    fn encargado(&self, id: &str) -> Option<Encargo> {
        self.encargos.get(id).cloned()
    }
    fn colas(&self) -> Option<Arc<Cola>> {
        Some(self.cola.clone())
    }
    /// Quita de la cola una orden que aún espera y suelta su máquina.
    fn retirar(&mut self, trabajo: i64) -> bool {
        let Some(o) = self.cola.retirar(trabajo) else {
            return false;
        };
        if o.ocupa() {
            self.soltar(o.de());
        }
        true
    }
    fn inventario(&self) -> Result<BTreeMap<String, Disco>, Error> {
        Ok(self.vista.discos.clone())
    }
    fn espacio(&self) -> Result<(i64, i64), Error> {
        Ok(self.vista.espacio)
    }
    fn espacio_de(&self, nombre: &str) -> Result<(i64, i64), Error> {
        let reg = self.kvm.almacenes();
        let a = if self.vista.discos.contains_key(nombre) {
            reg.donde(nombre)
        } else {
            reg.categoria(nombre)
        };
        Ok(a.and_then(|a| reg.espacio(&a))
            .unwrap_or(self.vista.principal))
    }
    fn espacio_principal(&self) -> Result<(i64, i64), Error> {
        Ok(self.vista.principal)
    }
    fn espacio_minimo(&self) -> Result<(i64, i64), Error> {
        Ok(self.kvm.almacenes().minimo(self.vista.principal))
    }
    fn averia(&self, nombre: &str) -> Option<String> {
        let reg = self.kvm.almacenes();
        let base = self
            .vista
            .discos
            .get(nombre)
            .and_then(|d| d.base.as_deref());
        reg.averia(nombre)
            .or_else(|| base.and_then(|b| reg.averia(b)))
    }
    fn medida(&self, nombre: &str) -> Result<Medida, Error> {
        let d = self.vista.discos.get(nombre);
        Ok(d.ok_or("Falta el disco.")?.medida.clone())
    }
    fn ampliar(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        self.nuestro(nombre)?;
        self.antes(Obra::Ampliar(nombre.into(), gib))
    }
    /// Lo hace `PortalSolo::operar_con_obra`, que también mide. No hay nada que confirmar después.
    fn liberar(&mut self, uuid: &str, volumen: &str, windows: bool) -> Result<bool, Error> {
        let (uuid, volumen) = (uuid.into(), volumen.into());
        self.antes(Obra::Liberar {
            uuid,
            volumen,
            windows,
        })?;
        Ok(true)
    }
    fn prefijo(&self) -> &str {
        self.kvm.prefijo()
    }
    fn disco_vacio(&mut self, nombre: &str, gib: i64) -> Result<(), Error> {
        self.nuestro(nombre)?;
        self.antes(Obra::Vacio(nombre.into(), gib))
    }
    fn copiar_capa(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        self.nuestro(nuevo)?;
        self.antes(Obra::Capa(origen.into(), nuevo.into()))
    }
    fn copiar_vars(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        self.nuestro(nuevo)?;
        self.antes(Obra::Vars(origen.into(), nuevo.into()))
    }
    fn copiar_disco(&mut self, origen: &str, nuevo: &str) -> Result<(), Error> {
        self.nuestro(nuevo)?;
        self.antes(Obra::Copia(origen.into(), nuevo.into()))
    }
    fn sin_identidad(&mut self, uuid: &str, windows: bool) -> Result<(), Error> {
        if windows {
            return Err(SIN_WINDOWS.into());
        }
        self.antes(Obra::SinIdentidad(uuid.into()))
    }
    fn propio(&self, nombre: &str) -> bool {
        self.kvm.propio(nombre)
    }
    fn existe_disco(&self, nombre: &str) -> Result<bool, Error> {
        Ok(self.vista.discos.contains_key(nombre))
    }
    fn disco_desde(&mut self, base: &str, nuevo: &str) -> Result<(), Error> {
        self.nuestro(nuevo)?;
        self.antes(Obra::Desde(base.into(), nuevo.into()))
    }
    fn borrar_disco(&mut self, nombre: &str) -> Result<(), Error> {
        self.nuestro(nombre)?;
        self.suelto(nombre)?;
        self.luego(Obra::Borrar(nombre.into()))
    }
    fn borrar_resto(&mut self, nombre: &str) -> Result<(), Error> {
        self.nuestro(nombre)?;
        // Si ya se ha creado para esta misma transacción, no es un resto.
        let mio = |o: &Obra| o.nuevo() == Some(nombre);
        if self.hechas.iter().flatten().any(mio) {
            return Ok(());
        }
        self.antes(Obra::Resto(nombre.into()))
    }
    fn borrar_base(&mut self, nombre: &str) -> Result<(), Error> {
        if !motor::de_fabrica(nombre) {
            return Err("Volumen ajeno.".into());
        }
        self.suelto(nombre)?;
        self.luego(Obra::BorrarBase(nombre.into()))
    }
    fn encender(&mut self, uuid: &str, volumen: &str) -> Result<(), Error> {
        if let Some(e) = self.averia(volumen) {
            return Err(e.into());
        }
        self.luego(Obra::Encender {
            uuid: uuid.into(),
            volumen: volumen.into(),
        })
    }
    fn apagar(&mut self, uuid: &str) -> Result<(), Error> {
        self.detener(uuid, false)
    }
    fn forzar(&mut self, uuid: &str) -> Result<(), Error> {
        self.detener(uuid, true)
    }
    fn reiniciar(&mut self, uuid: &str, forzar: bool) -> Result<(), Error> {
        let uuid = uuid.into();
        self.luego(Obra::Reiniciar { uuid, forzar })
    }
    fn suspender(&mut self, uuid: &str, archivo: &str) -> Result<(), Error> {
        self.nuestro(archivo)?;
        let (uuid, archivo) = (uuid.into(), archivo.into());
        self.luego(Obra::Suspender { uuid, archivo })
    }
    fn reanudar(
        &mut self,
        uuid: &str,
        volumen: &str,
        archivo: &str,
        sello: &str,
    ) -> Result<(), Error> {
        self.nuestro(archivo)?;
        self.luego(Obra::Reanudar {
            uuid: uuid.into(),
            volumen: volumen.into(),
            archivo: archivo.into(),
            sello: sello.into(),
        })
    }
    fn limitar(&mut self, uuid: &str) -> Result<(), Error> {
        self.luego(Obra::Limites(uuid.into()))
    }
    fn en_marcha(&self) -> Result<BTreeSet<String>, Error> {
        Ok(self.vista.vivos.clone())
    }
    fn olvidar_tpm(&mut self, uuid: &str) -> Result<(), Error> {
        self.luego(Obra::Tpm(uuid.into()))
    }
    // Discos de las copias de seguridad: hablan con libvirt. Solo sobre una réplica, sin la base ni el estado.
    fn contenido(&self, nombre: &str) -> Result<Option<motor::Contenido>, Error> {
        self.kvm.contenido(nombre)
    }
    fn leer_disco(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        self.kvm.leer_disco(nombre)
    }
    fn recibir(&self, nombre: &str, datos: &mut dyn Read, base: Option<&str>) -> Res<()> {
        if !motor::de_fabrica(nombre) {
            self.nuestro(nombre)?;
        }
        self.kvm.recibir(nombre, datos, base)
    }
    fn prever(&self, nombre: &str, largo: u64) {
        self.kvm.prever(nombre, largo);
    }
    fn incorporar(&mut self, nombre: &str, capacidad: i64, base: Option<&str>) -> Res<()> {
        let base = base.map(str::to_owned);
        self.antes(Obra::Incorporar(nombre.into(), capacidad, base))
    }
    fn descartar(&self, nombre: &str) {
        self.kvm.descartar(nombre);
    }
    fn releer(&self, nombre: &str) -> Result<Box<dyn Read + Send>, Error> {
        self.kvm.releer(nombre)
    }
    /// Lo guarda el proceso: no pregunta a libvirt.
    fn apagado_limpio(&self, uuid: &str) -> Option<bool> {
        self.kvm.apagado_limpio(uuid)
    }
    fn apagado_dentro(&self, uuid: &str) -> bool {
        self.kvm.apagado_dentro(uuid)
    }
}

#[derive(Clone)]
pub(super) enum Central {
    Simulado(Simulado),
    Real(Box<Real>),
    /// Cualquiera de los anteriores, con los demás servidores al lado. Ver `nodos.rs`.
    Varios(Box<Varios>),
}
impl Central {
    pub fn real(&self) -> Option<&Real> {
        match self {
            Self::Real(r) => Some(r),
            Self::Simulado(_) => None,
            Self::Varios(v) => v.aqui.real(),
        }
    }
    /// Para lo que no se puede fiar de lo último que se vio: pregunta a libvirt, así que va sin la base ni el estado.
    /// Aquí un disco solo está en uso si alguna máquina lo tiene abierto para escribir. Nunca vuelve al estado del portal.
    pub fn al_dia(mut self) -> Result<Self, Error> {
        if let Self::Varios(v) = &mut self {
            v.aqui = v.aqui.clone().al_dia()?;
        }
        if let Self::Real(r) = &mut self {
            let mut v = r.mirar()?;
            let escritos = r.kvm.escritos()?;
            for (n, d) in &mut v.discos {
                d.en_uso = escritos.contains(n);
            }
            r.vista = Arc::new(v);
        }
        Ok(self)
    }
    /// Este motor con `r` como el del principal, sin perder los demás servidores.
    pub fn con_aqui(&self, r: Real) -> Self {
        let aqui = Self::Real(Box::new(r));
        match self {
            Self::Varios(v) => Self::Varios(Box::new(Varios {
                aqui,
                red: v.red.clone(),
            })),
            _ => aqui,
        }
    }
    /// Para lo que se va a `recibir` con base. El motor simulado solo mira el nombre.
    pub fn con_la_base_de_aqui<'a>(
        &self,
        datos: impl Read + 'a,
        base: Option<&str>,
    ) -> Result<Box<dyn Read + 'a>, Error> {
        match self {
            Self::Simulado(_) => Ok(Box::new(datos)),
            Self::Real(r) => r.kvm.con_la_base_de_aqui(datos, base),
            Self::Varios(v) => v.aqui.con_la_base_de_aqui(datos, base),
        }
    }
    pub fn real_mut(&mut self) -> Option<&mut Real> {
        match self {
            Self::Real(r) => Some(r),
            Self::Simulado(_) => None,
            Self::Varios(v) => v.aqui.real_mut(),
        }
    }
}
macro_rules! reparte {
    ($(fn $f:ident(&$($m:ident)? ; $($a:ident: $t:ty),*) $(-> $r:ty)?;)*) => {
        impl Motor for Central {
            fn prefijo(&self) -> &str {
                match self { Self::Simulado(m) => m.prefijo(), Self::Real(m) => m.prefijo(), Self::Varios(m) => m.prefijo() }
            }
            $(reparte!(@ $f [$($m)?] ($($a: $t),*) $(-> $r)?);)*
        }
    };
    (@ $f:ident [] ($($a:ident: $t:ty),*) $(-> $r:ty)?) => {
        fn $f(&self, $($a: $t),*) $(-> $r)? {
            match self { Self::Simulado(m) => m.$f($($a),*), Self::Real(m) => m.$f($($a),*), Self::Varios(m) => m.$f($($a),*) }
        }
    };
    (@ $f:ident [mut] ($($a:ident: $t:ty),*) $(-> $r:ty)?) => {
        fn $f(&mut self, $($a: $t),*) $(-> $r)? {
            match self { Self::Simulado(m) => m.$f($($a),*), Self::Real(m) => m.$f($($a),*), Self::Varios(m) => m.$f($($a),*) }
        }
    };
}
type Res<T> = Result<T, Error>;
reparte! {
    fn tarda(&;) -> bool;
    fn tarda_en(&; uuid: &str) -> bool;
    fn red(&;) -> Option<&Arc<super::nodos::Red>>;
    fn ocupado(&; clave: &str) -> bool;
    fn retenido(&; clave: &str) -> bool;
    fn encargar(&mut; id: &str, e: Encargo);
    fn encargado(&; id: &str) -> Option<Encargo>;
    fn colas(&;) -> Option<Arc<Cola>>;
    fn retirar(&mut; trabajo: i64) -> bool;
    fn inventario(&;) -> Res<BTreeMap<String, Disco>>;
    fn espacio(&;) -> Res<(i64, i64)>;
    fn espacio_de(&; nombre: &str) -> Res<(i64, i64)>;
    fn espacio_principal(&;) -> Res<(i64, i64)>;
    fn espacio_minimo(&;) -> Res<(i64, i64)>;
    fn averia(&; nombre: &str) -> Option<String>;
    fn releer(&; nombre: &str) -> Res<Box<dyn Read + Send>>;
    fn medida(&; nombre: &str) -> Res<Medida>;
    fn ampliar(&mut; nombre: &str, gib: i64) -> Res<()>;
    fn liberar(&mut; uuid: &str, volumen: &str, windows: bool) -> Res<bool>;
    fn disco_vacio(&mut; nombre: &str, gib: i64) -> Res<()>;
    fn copiar_capa(&mut; origen: &str, nuevo: &str) -> Res<()>;
    fn copiar_disco(&mut; origen: &str, nuevo: &str) -> Res<()>;
    fn copiar_vars(&mut; origen: &str, nuevo: &str) -> Res<()>;
    fn sin_identidad(&mut; uuid: &str, windows: bool) -> Res<()>;
    fn propio(&; nombre: &str) -> bool;
    fn existe_disco(&; nombre: &str) -> Res<bool>;
    fn disco_desde(&mut; base: &str, nuevo: &str) -> Res<()>;
    fn borrar_disco(&mut; nombre: &str) -> Res<()>;
    fn borrar_resto(&mut; nombre: &str) -> Res<()>;
    fn borrar_base(&mut; nombre: &str) -> Res<()>;
    fn encender(&mut; uuid: &str, volumen: &str) -> Res<()>;
    fn apagar(&mut; uuid: &str) -> Res<()>;
    fn forzar(&mut; uuid: &str) -> Res<()>;
    fn reiniciar(&mut; uuid: &str, forzar: bool) -> Res<()>;
    fn suspender(&mut; uuid: &str, archivo: &str) -> Res<()>;
    fn reanudar(&mut; uuid: &str, volumen: &str, archivo: &str, sello: &str) -> Res<()>;
    fn limitar(&mut; uuid: &str) -> Res<()>;
    fn desenchufar(&mut; uuid: &str, fuera: &[&str]) -> Res<()>;
    fn averiar_disco(&; uuid: &str, poner: bool) -> Res<()>;
    fn en_marcha(&;) -> Res<BTreeSet<String>>;
    fn miniatura(&; uuid: &str) -> Res<Option<Vec<u8>>>;
    fn crudo(&mut; nombre: &str, tam: i64) -> Res<()>;
    fn escribir(&mut; nombre: &str, desde: i64, dato: &[u8]) -> Res<()>;
    fn leer(&; nombre: &str, desde: i64, largo: i64) -> Res<Vec<u8>>;
    fn olvidar_tpm(&mut; uuid: &str) -> Res<()>;
    fn apagado_limpio(&; uuid: &str) -> Option<bool>;
    fn apagado_dentro(&; uuid: &str) -> bool;
    fn contenido(&; nombre: &str) -> Res<Option<motor::Contenido>>;
    fn leer_disco(&; nombre: &str) -> Res<Box<dyn Read + Send>>;
    fn recibir(&; nombre: &str, datos: &mut dyn Read, base: Option<&str>) -> Res<()>;
    fn prever(&; nombre: &str, largo: u64);
    fn incorporar(&mut; nombre: &str, capacidad: i64, base: Option<&str>) -> Res<()>;
    fn descartar(&; nombre: &str);
}
