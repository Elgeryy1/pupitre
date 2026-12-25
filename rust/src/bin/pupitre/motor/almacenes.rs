//! Varios almacenes vistos como uno: el de siempre y las carpetas de más. Todo lo que pasa por `Almacen` (inventario, bases, sobrantes,
//! copias) cuenta así los discos de todos. Uno sin montar enseña lo último que se vio, para que nada se dé por borrado, y no se toca.
use super::{
    Error,
    almacen::{Flujo, Pozo, Tramo, cerrar},
};
use crate::solo::almacenes::Almacenes;
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::{Arc, Mutex},
};
use xmltree::Element;

type Res<T> = Result<T, Error>;
type Abrir = Box<dyn Fn(&str) -> Res<Arc<dyn Pozo>> + Send + Sync>;

pub(super) struct Varios {
    principal: Arc<dyn Pozo>,
    reg: Arc<Almacenes>,
    prefijo: String,
    abrir: Abrir,
    /// Los que ya se han abierto y siguen montados.
    otros: Mutex<BTreeMap<String, Arc<dyn Pozo>>>,
}
fn dato(xml: &str, camino: &str) -> Option<String> {
    let x = Element::parse(xml.as_bytes()).ok()?;
    let mut x = &x;
    for paso in camino.split('/') {
        x = x.get_child(paso)?;
    }
    x.get_text().map(|t| t.into_owned())
}
fn capacidad(ficha: &str) -> String {
    let desde = ficha.find("<capacity").unwrap_or(0);
    let hasta = ficha.find("</capacity>").unwrap_or(desde);
    ficha[desde..hasta].to_owned()
}

impl Varios {
    pub fn nuevo(
        principal: Arc<dyn Pozo>,
        reg: Arc<Almacenes>,
        prefijo: &str,
        abrir: Abrir,
    ) -> Self {
        Self {
            principal,
            reg,
            prefijo: prefijo.into(),
            abrir,
            otros: Mutex::default(),
        }
    }
    /// El pozo de un almacén montado. Falla diciendo por qué si no lo está.
    fn suyo(&self, nombre: &str) -> Res<Arc<dyn Pozo>> {
        let mut otros = cerrar(&self.otros);
        if let Err(e) = self.reg.estado(nombre) {
            otros.remove(nombre);
            return Err(e.into());
        }
        if let Some(p) = otros.get(nombre) {
            return Ok(p.clone());
        }
        let p = (self.abrir)(nombre)?;
        p.refrescar()?; // lo que libvirt recuerde de antes de montarlo no vale
        otros.insert(nombre.into(), p.clone());
        Ok(p)
    }
    /// El pozo donde está ese disco.
    fn de(&self, disco: &str) -> Res<Arc<dyn Pozo>> {
        match self.reg.donde(disco) {
            Some(n) => self.suyo(&n),
            None => Ok(self.principal.clone()),
        }
    }
    /// Las fichas de un almacén de más: las de ahora, o las que se recuerdan.
    fn sus_fichas(&self, nombre: &str) -> Vec<(String, String)> {
        let ahora = || -> Res<Vec<(String, String)>> {
            let p = self.suyo(nombre)?;
            let mut res = vec![];
            for x in p.fichas()? {
                let disco = dato(&x, "name").ok_or("Hay un disco sin nombre.")?;
                if !disco.starts_with('.') {
                    res.push((disco, x));
                }
            }
            // Si se ha desmontado mientras se listaba, esto no vale.
            self.reg.estado(nombre)?;
            Ok(res)
        };
        match ahora() {
            Ok(l) => {
                let vistos = l.iter();
                let vistos = vistos.map(|(n, x)| (n.clone(), x.clone(), capacidad(x)));
                self.reg.visto(nombre, vistos.collect());
                l
            }
            Err(_) => self
                .reg
                .apuntes(nombre)
                .into_iter()
                .filter(|(_, a)| !a.ficha.is_empty())
                .map(|(n, a)| (n, a.ficha))
                .collect(),
        }
    }
    /// De dónde copiar, visto desde el pozo de destino.
    fn origen(&self, de: &str, destino: Option<&str>) -> Res<String> {
        let esta = self.reg.donde(de);
        if esta.as_deref() == destino {
            return Ok(de.into());
        }
        // En otro pozo, por su ruta entera.
        let x = self.de(de)?.ficha(de)?;
        Ok(dato(&x, "target/path").ok_or("El disco de origen no tiene ruta.")?)
    }
}

impl Pozo for Varios {
    fn xml(&self) -> Res<String> {
        self.principal.xml()
    }
    fn nombres(&self) -> Res<Vec<String>> {
        let mut res: BTreeSet<String> = self.principal.nombres()?.into_iter().collect();
        for n in self.reg.nombres() {
            res.extend(self.sus_fichas(&n).into_iter().map(|x| x.0));
        }
        Ok(res.into_iter().collect())
    }
    fn fichas(&self) -> Res<Vec<String>> {
        let mut res = self.principal.fichas()?;
        for n in self.reg.nombres() {
            res.extend(self.sus_fichas(&n).into_iter().map(|x| x.1));
        }
        Ok(res)
    }
    fn ficha(&self, nombre: &str) -> Res<String> {
        let Some(n) = self.reg.donde(nombre) else {
            return self.principal.ficha(nombre);
        };
        match self.suyo(&n) {
            Ok(p) => p.ficha(nombre),
            Err(e) => {
                let apuntes = self.reg.apuntes(&n).into_iter();
                let mut suya = apuntes.filter(|(x, a)| x == nombre && !a.ficha.is_empty());
                suya.next().map(|x| x.1.ficha).ok_or(e)
            }
        }
    }
    fn crear(&self, xml: &str, de: Option<&str>) -> Res<()> {
        let nombre = dato(xml, "name").ok_or("Sin nombre.")?;
        let hay = self.nombres()?;
        if hay.contains(&nombre) {
            return Err(format!("Ya hay un disco que se llama {nombre}.").into());
        }
        if let Some(base) = dato(xml, "backingStore/path")
            && let Some(e) = self.reg.averia(super::almacen::sin_carpeta(&base))
        {
            return Err(e.into());
        }
        let destino = self.reg.elegir(&nombre, de, &self.prefijo, &hay);
        let origen = de.map(|d| self.origen(d, destino.as_deref())).transpose()?;
        let Some(n) = destino else {
            self.reg.olvidar(&nombre);
            return self.principal.crear(xml, origen.as_deref());
        };
        let p = self.suyo(&n)?;
        self.reg.intencion(&nombre, &n);
        p.crear(xml, origen.as_deref()).inspect_err(|_| {
            if p.ficha(&nombre).is_err() {
                self.reg.olvidar(&nombre);
            }
        })
    }
    fn borrar(&self, nombre: &str) -> Res<()> {
        let Some(n) = self.reg.donde(nombre) else {
            return self.principal.borrar(nombre);
        };
        let p = self.suyo(&n)?;
        if !self.reg.creado(nombre) {
            return Err(format!("{nombre} no lo ha creado Pupitre: no se borra.").into());
        }
        p.borrar(nombre)?;
        self.reg.olvidar(nombre);
        Ok(())
    }
    fn ampliar(&self, nombre: &str, bytes: u64) -> Res<()> {
        self.de(nombre)?.ampliar(nombre, bytes)
    }
    fn refrescar(&self) -> Res<()> {
        for n in self.reg.nombres() {
            if let Ok(p) = self.suyo(&n) {
                let _ = p.refrescar();
            }
        }
        self.principal.refrescar()
    }
    fn bajar(&self, nombre: &str, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>> {
        self.de(nombre)?.bajar(nombre, tramo)
    }
    fn subir(&self, nombre: &str, tramo: Option<Tramo>) -> Res<Box<dyn Flujo>> {
        self.de(nombre)?.subir(nombre, tramo)
    }
    fn verter(&self, nombre: &str, tramo: Tramo) -> Res<Box<dyn Flujo>> {
        self.de(nombre)?.verter(nombre, tramo)
    }
}
