//! Apagado automático, servidores que arrancan con el portal y limpieza de lo que ya no usa nadie.
use super::*;
use crate::solo::suspender;
use horarios::Reloj;
use pupitre::horarios::Orden;
use recursos::{Fallo, Res, resolver};
use std::{
    collections::{BTreeMap, BTreeSet},
    path::PathBuf,
    sync::Arc,
};

pub(in crate::solo) mod prorroga;
mod reglas;

const AVISO: f64 = 300.;
/// Lo más que se para en cada vuelta: tras reiniciar no cae todo a la vez.
const A_LA_VEZ: usize = 3;

/// Lo que solo se sabe mientras el portal está en marcha.
#[derive(Default)]
pub(in crate::solo) struct Equipos {
    pub inicio: f64,
    pub portadas: PathBuf,
    pub(super) avisados: BTreeMap<String, Aviso>,
    mirado: BTreeMap<String, f64>,
    /// Servidores que faltan por arrancar.
    caidos: BTreeMap<String, Caido>,
    pub(super) escribiendo: BTreeSet<String>,
    pub(super) bajadas: BTreeMap<String, bajada::Bajada>,
    pub(super) vez: u64,
}
pub(super) struct Aviso {
    fin: f64,
    tiempo: bool,
    /// Si se ha vuelto a encender, este aviso era de la vez anterior.
    encendido: Option<f64>,
}
#[derive(Clone, Copy)]
struct Caido {
    siguiente: f64,
    intentos: u32,
    encendido: Option<f64>,
}
impl Equipos {
    /// Alguien lo está usando: no se para por falta de uso.
    pub(in crate::solo) fn mirar(&mut self, id: &str, ahora: f64) {
        self.mirado.insert(id.to_owned(), ahora);
    }
    pub(in crate::solo) fn avisado(
        &self,
        bd: &Connection,
        id: &str,
    ) -> Result<Option<(f64, bool)>, Error> {
        self.aviso(bd, id)
    }
    pub(in crate::solo) fn abrir(
        bd: &Connection,
        inicio: f64,
        portadas: PathBuf,
    ) -> Result<Self, Error> {
        let caidos = bd
            .prepare("SELECT id,encendido FROM escritorios WHERE servidor=1 AND estado NOT IN('papelera','desechando')")?
            .query_map([], |f| {
                let c = Caido {
                    siguiente: inicio + 3.,
                    intentos: 0,
                    encendido: f.get(1)?,
                };
                Ok((f.get(0)?, c))
            })?
            .collect::<rusqlite::Result<_>>()?;
        Ok(Self {
            inicio,
            portadas,
            caidos,
            ..Self::default()
        })
    }
    /// Los que va a parar por tiempo máximo o falta de uso: escritorio, hora y si es por el tiempo.
    pub(in crate::solo) fn previstos(
        &self,
        bd: &Connection,
    ) -> Result<Vec<(String, f64, bool)>, Error> {
        let mut l = vec![];
        for id in self.avisados.keys() {
            if let Some((fin, tiempo)) = self.aviso(bd, id)? {
                l.push((id.clone(), fin, tiempo));
            }
        }
        Ok(l)
    }
    /// Cuándo se apagará y si es por el tiempo máximo.
    fn aviso(&self, bd: &Connection, id: &str) -> Result<Option<(f64, bool)>, Error> {
        let Some(a) = self.avisados.get(id) else {
            return Ok(None);
        };
        let vale = bd
            .prepare("SELECT 1 FROM escritorios WHERE id=? AND estado IN('listo','arrancando') AND encendido IS ?")?
            .exists(params![id, a.encendido])?;
        Ok(vale.then_some((a.fin, a.tiempo)))
    }
}

pub(in crate::solo) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if let Some(r) = reglas::ruta(m, camino) {
        return Some(r);
    }
    Some(match (m, camino) {
        (&Method::POST, ["apagado"]) => Ruta::nueva(Rol::Gestor, |c| resolver(politica(c))),
        (&Method::GET | &Method::HEAD, ["equipos", id, "aviso"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(aviso(c)))
        }
        (&Method::POST, ["equipos", id, "seguir"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(seguir(c)))
        }
        _ => return None,
    })
}

fn politica(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = c.datos["categoria"].as_str().unwrap_or("");
    let nombre: Option<String> =
        c.bd.query_row("SELECT nombre FROM categorias WHERE id=?", [id], |f| {
            f.get(0)
        })
        .optional()?;
    let Some(nombre) = nombre.filter(|_| c.persona.rol == Rol::Admin || c.persona.categoria == id)
    else {
        return recursos::falta("Esa categoría no existe.");
    };
    let (tras, inactivo) = (
        editar::plazo(c.datos, "tras")?,
        editar::plazo(c.datos, "inactivo")?,
    );
    c.bd.execute(
        "INSERT OR REPLACE INTO apagados VALUES(?,?,?)",
        params![id, tras, inactivo],
    )?;
    reglas::cambiado(c.bd, c.ahora)?;
    c.equipos.avisados.clear();
    Ok(Cambio::bien(&format!(
        "Cambia el apagado automático de «{nombre}»"
    )))
}

fn aviso(c: &mut Contexto<'_>) -> Res<Cambio> {
    let e = aula::usar(c, c.camino[1], Uso::Ver)?;
    let v = match c.equipos.aviso(c.bd, &e.id)? {
        None => json!({"apaga":null,"por":null,"puede":false}),
        Some((fin, tiempo)) => {
            let que = prorroga::que(c.bd, c.persona, &e.id, (fin, tiempo), c.ahora)?;
            json!({
                "apaga":fin,
                "por":if tiempo {"tiempo"} else {"inactividad"},
                "puede":que.boton().is_some(),
                "boton":que.boton(),
                "motivo":que.motivo(),
            })
        }
    };
    Ok(Cambio::json(StatusCode::OK, v, None))
}

/// `apaga` es la hora del aviso que se estaba mirando: una segunda pulsación ya no la encuentra.
fn seguir(c: &mut Contexto<'_>) -> Res<Cambio> {
    let e = aula::usar(c, c.camino[1], Uso::Seguir)?;
    let mut nota = None;
    let visto = c.datos["apaga"].as_f64();
    if let Some((fin, tiempo)) = c.equipos.aviso(c.bd, &e.id)? {
        if visto.is_some_and(|v| (v - fin).abs() > 1.) {
            return Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), None));
        }
        match prorroga::que(c.bd, c.persona, &e.id, (fin, tiempo), c.ahora)? {
            prorroga::Que::No(codigo, motivo) => return Err(Fallo::Aviso(codigo, motivo)),
            prorroga::Que::Usando => {}
            prorroga::Que::Alargar { minutos, contar } => {
                prorroga::alargar(c.bd, &e.id, fin + minutos as f64 * 60., contar)?;
                let nombre: String =
                    c.bd.query_row("SELECT nombre FROM escritorios WHERE id=?", [&e.id], |f| {
                        f.get(0)
                    })?;
                nota = Some(if contar {
                    format!("Prorroga {minutos} minutos «{nombre}» de {}", e.usuario)
                } else {
                    format!("Da {minutos} minutos más a «{nombre}» de {}", e.usuario)
                });
            }
        }
    }
    c.equipos.mirado.insert(e.id.clone(), c.ahora);
    c.equipos.avisados.remove(&e.id);
    Ok(Cambio::json(StatusCode::OK, json!({"ok":true}), nota))
}

/// Avisa cinco minutos antes, pase lo que pase, y después para.
fn apagados(e: &mut Estado, ahora: f64) -> Result<bool, Error> {
    struct Fila {
        id: String,
        nombre: String,
        usuario: String,
        encendido: Option<f64>,
        visto: f64,
        prorroga: f64,
        dueno: reglas::Dueno,
    }
    let l = e.bd.0
        .prepare("SELECT e.id,e.nombre,p.usuario,e.encendido,coalesce(e.visto,0),e.prorroga,e.apagar_tras,coalesce(g.tras,0),e.apagar_inactivo,coalesce(g.inactivo,0),p.id,p.rol,p.categoria
            FROM escritorios e JOIN personas p ON p.id=e.dueno LEFT JOIN apagados g ON g.categoria=p.categoria
            WHERE e.estado IN('listo','arrancando') AND e.servidor=0")?
        .query_map([], |f| {
            Ok(Fila {
                id: f.get(0)?,
                nombre: f.get(1)?,
                usuario: f.get(2)?,
                encendido: f.get(3)?,
                visto: f.get(4)?,
                prorroga: f.get(5)?,
                dueno: reglas::Dueno {
                    propio: [f.get(6)?, f.get(8)?],
                    tope: [f.get(7)?, f.get(9)?],
                    persona: f.get(10)?,
                    rol: f.get(11)?,
                    categoria: f.get(12)?,
                },
            })
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let todas = reglas::Reglas::leer(&e.bd.0)?;
    let margen = reglas::margen(&e.bd.0)?;
    let vivos: BTreeSet<_> = l.iter().map(|x| x.id.as_str()).collect();
    let q = &mut e.equipos;
    q.avisados.retain(|i, _| vivos.contains(i.as_str()));
    q.mirado.retain(|i, _| vivos.contains(i.as_str()));
    let mut parado = 0;
    for x in &l {
        let [tras, quieto] = todas.de(&e.bd.0, &x.dueno)?;
        let q = &mut e.equipos;
        if e.aula.mirando(&x.id)? > 0 {
            q.mirado.insert(x.id.clone(), ahora);
        }
        // En un examen, con una entrega a medias o con reserva no se para solo.
        // El rato sin uso vuelve a contar después.
        if reglas::exento(&e.bd.0, &x.id, x.dueno.persona, ahora)?.is_some() {
            q.mirado.insert(x.id.clone(), ahora);
            q.avisados.remove(&x.id);
            continue;
        }
        let en_uso = q.mirado.get(&x.id).is_some_and(|m| ahora - m < 60.);
        let desde = x.encendido.unwrap_or(q.inicio);
        let mirado = q.mirado.get(&x.id).copied().unwrap_or(q.inicio);
        // A la vez, manda la falta de uso.
        // La prórroga vale para los dos plazos.
        let plazos = [
            quieto
                .segundos(false)
                .map(|n| ((mirado.max(desde).max(x.visto) + n).max(x.prorroga), false)),
            // Las reglas por tipo, grupo y persona no paran lo que se está usando; el tope sí.
            tras.segundos(en_uso)
                .map(|n| ((desde + n).max(x.prorroga), true)),
        ];
        let fin = plazos
            .into_iter()
            .flatten()
            .min_by(|a, b| a.0.total_cmp(&b.0))
            .map(|(fin, tiempo)| (fin.max(margen), tiempo));
        let Some((fin, tiempo)) = fin.filter(|f| f.0 - ahora <= AVISO) else {
            q.avisados.remove(&x.id);
            continue;
        };
        let antes = q
            .avisados
            .get(&x.id)
            .filter(|a| a.tiempo == tiempo && a.encendido == x.encendido);
        match antes {
            None => {
                let a = Aviso {
                    fin: fin.max(ahora + AVISO),
                    tiempo,
                    encendido: x.encendido,
                };
                q.avisados.insert(x.id.clone(), a);
            }
            Some(a) if ahora >= a.fin && parado < A_LA_VEZ => {
                let (causa, motivo, nota) = if tiempo {
                    (
                        "tiempo",
                        "Se ha parado solo: llevaba encendido el tiempo máximo.",
                        "tiempo máximo",
                    )
                } else {
                    (
                        "inactividad",
                        "Se ha parado solo porque nadie lo estaba usando.",
                        "sin uso",
                    )
                };
                let hecho = e.probar(|bd, motor| {
                    // Si se ha elegido y se puede, se suspende: no se pierde nada. Si no, se para como siempre.
                    let elegido = !tiempo
                        && bd
                            .prepare("SELECT 1 FROM suspender_inactivos WHERE escritorio=?")?
                            .exists([&x.id])?;
                    let nota = if elegido && suspender::pedir(bd, motor, &x.id, ahora)?.is_none() {
                        bd.execute("UPDATE escritorios SET aviso='Se ha suspendido solo porque nadie lo estaba usando.' WHERE id=?", [&x.id])?;
                        "sin uso, suspendido"
                    } else {
                        if !(Reloj { bd, motor, ahora }.parar(&x.id, causa, motivo)?) {
                            return Ok(false);
                        }
                        nota
                    };
                    bd.execute(
                        "INSERT INTO registro(cuando,quien,que) VALUES(?,'portal',?)",
                        params![
                            ahora,
                            format!("Para «{}» de {}: {nota}", x.nombre, x.usuario)
                        ],
                    )?;
                    Ok(true)
                })?;
                if hecho {
                    e.equipos.avisados.remove(&x.id);
                    parado += 1;
                }
            }
            Some(_) => {}
        }
    }
    Ok(parado > 0)
}

/// Los marcados como servidor arrancan con el portal. Si aún no caben, se insiste.
fn servidores(e: &mut Estado, ahora: f64) -> Result<(), Error> {
    let tocan: Vec<_> = e
        .equipos
        .caidos
        .iter()
        .filter(|(_, c)| c.siguiente <= ahora)
        .map(|(i, c)| (i.clone(), *c))
        .collect();
    let vivos = if tocan.is_empty() {
        BTreeSet::new()
    } else {
        e.motor.en_marcha()?
    };
    for (id, c) in tocan {
        let x: Option<(bool, String, String, Option<f64>)> =
            e.bd.0
                .query_row(
                    "SELECT servidor,uuid,estado,encendido FROM escritorios WHERE id=?",
                    [&id],
                    |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?, f.get(3)?)),
                )
                .optional()?;
        let falta = x.filter(|(servidor, uuid, _, encendido)| {
            // Si alguien lo ha iniciado y parado entretanto, manda esa persona.
            *servidor && !vivos.contains(uuid) && (encendido.is_none() || *encendido == c.encendido)
        });
        let Some((_, _, estado, _)) = falta else {
            e.equipos.caidos.remove(&id);
            continue;
        };
        if matches!(estado.as_str(), "apagado" | "error") {
            let hecho =
                e.probar(|bd, motor| Reloj { bd, motor, ahora }.hacer(&id, Orden::Encender));
            let aviso = match hecho {
                Ok(None) => {
                    e.equipos.caidos.remove(&id);
                    continue;
                }
                Ok(Some(m)) => m,
                Err(_) => "No se ha podido completar la operación.".into(),
            };
            e.bd.0.execute(
                "UPDATE escritorios SET aviso=? WHERE id=?",
                params![format!("No ha podido arrancar solo. {aviso}"), id],
            )?;
        }
        let c = Caido {
            siguiente: ahora + if c.intentos < 100 { 3. } else { 60. },
            intentos: c.intentos + 1,
            ..c
        };
        e.equipos.caidos.insert(id, c);
    }
    Ok(())
}

/// Lo guardado al suspender que ya no se va a usar.
fn memorias(e: &mut Estado) -> Result<(), Error> {
    // Sin saber qué está en marcha no se toca nada. Con libvirt lo hace además su vigilancia.
    let Ok(vivos) = e.motor.en_marcha() else {
        return Ok(());
    };
    let Estado { bd, motor, .. } = &mut *e;
    bd.a_la_vez(|bd| suspender::repasar(bd, &vivos, &|u| !motor.ocupado(u)))
}

fn sobrantes(bd: &rusqlite::Connection) -> Result<Vec<String>, Error> {
    Ok(bd
        .prepare("SELECT volumen FROM sobrantes ORDER BY 1")?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<_>>()?)
}

/// Discos, TPM y portadas que ya no son de nadie. Lo que siga en uso queda para otra vuelta.
/// Lo de «sobrantes» que ya no nombra nada, salvo lo que se esté copiando.
pub(in crate::solo) fn borrar_sueltos(
    bd: &rusqlite::Connection,
    m: &mut dyn Motor,
    copiando: &dyn Fn(&str) -> bool,
) -> Result<(), Error> {
    let sobra = format!(
        "SELECT volumen FROM sobrantes WHERE volumen NOT IN({})",
        motor::REFERENCIAS
    );
    let lista: Vec<String> = bd
        .prepare(&sobra)?
        .query_map([], |f| f.get(0))?
        .collect::<rusqlite::Result<_>>()?;
    for v in lista {
        if copiando(&v) {
            continue;
        }
        // Las plantillas de fábrica ya renovadas no llevan nuestro prefijo.
        let hecho = if v.starts_with("base-") {
            m.borrar_base(&v)
        } else {
            m.borrar_disco(&v)
        };
        // Con el motor real aún no se ha borrado: se quita de la lista al terminar.
        if hecho.is_ok() && !m.tarda() {
            bd.execute("DELETE FROM sobrantes WHERE volumen=?", [v])?;
        }
    }
    Ok(())
}

pub(in crate::solo) fn limpiar(e: &mut Estado) -> Result<(), Error> {
    let lista = |e: &Estado, sql: &str| -> Result<Vec<String>, Error> {
        Ok(e.bd
            .0
            .prepare(sql)?
            .query_map([], |f| f.get(0))?
            .collect::<rusqlite::Result<_>>()?)
    };
    let en_obra = &e.en_obra;
    borrar_sueltos(&e.bd.0, &mut e.motor, &|v| en_obra.tiene(v))?;
    for u in lista(e, "SELECT uuid FROM tpm_sobrantes")? {
        if e.motor.olvidar_tpm(&u).is_ok() && !e.motor.tarda() {
            e.bd.0
                .execute("DELETE FROM tpm_sobrantes WHERE uuid=?", [u])?;
        }
    }
    portadas::repasar(&e.bd.0) // también las de las plantillas, que están en la misma carpeta
}

impl Estado {
    /// La copia del motor solo sustituye al original si se confirma SQLite.
    pub(in crate::solo) fn probar<T>(
        &mut self,
        f: impl FnOnce(&rusqlite::Transaction<'_>, &mut dyn Motor) -> Result<T, Error>,
    ) -> Result<T, Error> {
        let mut copia = self.motor.clone();
        let r = self.bd.a_la_vez(|bd| f(bd, &mut copia))?;
        self.motor = copia;
        Ok(r)
    }
}

impl PortalSolo {
    pub(crate) fn vigilar_equipos(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            let mut limpieza = 0.;
            let mut sobraban = vec![];
            let prisa = cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_PRISA").is_some();
            let cada = if prisa { 1. } else { 60. };
            // Las pruebas que comparan la cola de sobrantes la quieren quieta, como la de Python.
            let escoba =
                !(cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_SIN_ESCOBA").is_some());
            loop {
                let Some(p) = portal.upgrade() else { break };
                let mut antes = std::mem::take(&mut sobraban);
                let hecho = tokio::task::spawn_blocking(move || -> Result<_, Error> {
                    let mut e = p.estado()?;
                    let ahora = segundos()?;
                    if apagados(&mut e, ahora)? {
                        p.revisar.notify_one(); // un temporal parado se elimina
                    }
                    servidores(&mut e, ahora)?;
                    memorias(&mut e)?;
                    let Estado { bd, equipos, .. } = &mut *e;
                    bd.a_la_vez(|bd| subida::olvidadas(bd, equipos, ahora))?;
                    crate::solo::viajeras::barrer(&bd.0, ahora)?; // los archivos de plantillas caducan solos
                    // Al borrarse un disco queda libre el de debajo: si la lista cambia no se espera al minuto.
                    let sobran = sobrantes(&e.bd.0)?;
                    if limpieza == 0. {
                        limpieza = ahora + cada; // al abrir hay cosas más urgentes
                        antes = sobran;
                    } else if escoba && (limpieza <= ahora || sobran != antes) {
                        limpieza = ahora + cada;
                        antes = sobran;
                        limpiar(&mut e)?;
                    }
                    Ok((limpieza, antes, e.equipos.caidos.is_empty()))
                })
                .await;
                let mut espera = if prisa { 1 } else { 10 };
                if let Ok(Ok((l, s, sin_caidos))) = hecho {
                    (limpieza, sobraban) = (l, s);
                    if !sin_caidos && !prisa {
                        espera = 3;
                    }
                } else {
                    eprintln!("No se han podido revisar los equipos.");
                }
                tokio::time::sleep(Duration::from_secs(espera)).await;
            }
        });
    }
}

#[cfg(test)]
#[path = "apagado/pruebas.rs"]
mod pruebas;
