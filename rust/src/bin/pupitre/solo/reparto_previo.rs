//! Antes de repartir: cuántos escritorios se crearán, para quién y quién se queda fuera.
//! Hace el reparto de verdad dentro de la transacción, con un motor que no toca nada, y lo deshace.
use super::*;
use motor::{Disco, Medida};
use recursos::{Res, mal, resolver};
use rusqlite::params_from_iter;
use std::collections::{BTreeMap, BTreeSet};

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    matches!((m, camino), (&Method::POST, ["reparto", "previa"]))
        .then(|| Ruta::nueva(Rol::Docente, |c| resolver(previa(c))))
}

/// Contesta como el de verdad lo que se le pregunta, y no hace nada de lo que se le manda.
struct Mirador<'a>(&'a dyn Motor);
impl Motor for Mirador<'_> {
    fn tarda(&self) -> bool {
        self.0.tarda()
    }
    fn ocupado(&self, clave: &str) -> bool {
        self.0.ocupado(clave)
    }
    fn inventario(&self) -> Result<BTreeMap<String, Disco>, Error> {
        self.0.inventario()
    }
    fn espacio(&self) -> Result<(i64, i64), Error> {
        self.0.espacio()
    }
    fn espacio_de(&self, nombre: &str) -> Result<(i64, i64), Error> {
        self.0.espacio_de(nombre)
    }
    fn espacio_principal(&self) -> Result<(i64, i64), Error> {
        self.0.espacio_principal()
    }
    fn espacio_minimo(&self) -> Result<(i64, i64), Error> {
        self.0.espacio_minimo()
    }
    fn averia(&self, nombre: &str) -> Option<String> {
        self.0.averia(nombre)
    }
    fn medida(&self, nombre: &str) -> Result<Medida, Error> {
        self.0.medida(nombre)
    }
    fn prefijo(&self) -> &str {
        self.0.prefijo()
    }
    fn propio(&self, nombre: &str) -> bool {
        self.0.propio(nombre)
    }
    fn existe_disco(&self, nombre: &str) -> Result<bool, Error> {
        self.0.existe_disco(nombre)
    }
    fn en_marcha(&self) -> Result<BTreeSet<String>, Error> {
        self.0.en_marcha()
    }
    fn borrar_resto(&mut self, _: &str) -> Result<(), Error> {
        Ok(())
    }
    fn ampliar(&mut self, _: &str, _: i64) -> Result<(), Error> {
        Ok(())
    }
    fn liberar(&mut self, _: &str, _: &str, _: bool) -> Result<bool, Error> {
        Ok(false)
    }
    fn disco_vacio(&mut self, _: &str, _: i64) -> Result<(), Error> {
        Ok(())
    }
    fn copiar_capa(&mut self, _: &str, _: &str) -> Result<(), Error> {
        Ok(())
    }
    fn copiar_disco(&mut self, _: &str, _: &str) -> Result<(), Error> {
        Ok(())
    }
    fn sin_identidad(&mut self, _: &str, _: bool) -> Result<(), Error> {
        Ok(())
    }
    fn disco_desde(&mut self, _: &str, _: &str) -> Result<(), Error> {
        Ok(())
    }
    fn borrar_disco(&mut self, _: &str) -> Result<(), Error> {
        Ok(())
    }
    fn encender(&mut self, _: &str, _: &str) -> Result<(), Error> {
        Ok(())
    }
    fn apagar(&mut self, _: &str) -> Result<(), Error> {
        Ok(())
    }
    fn reiniciar(&mut self, _: &str, _: bool) -> Result<(), Error> {
        Ok(())
    }
}

/// Lo que se va a pedir después, con la petición tal como la mandaría la pantalla.
fn previa(c: &mut Contexto<'_>) -> Res<Cambio> {
    let pedido = c.datos;
    let accion = pedido["accion"].as_str().unwrap_or_default();
    let id = pedido["id"].as_str().unwrap_or_default();
    let mut datos = pedido["datos"].clone();
    let Some(o) = datos.as_object_mut() else {
        return mal("Petición no válida.");
    };
    // Lo de iniciarlos se mira aparte, uno a uno.
    o.insert("encender".into(), json!(false));
    o.insert("sello".into(), json!(""));
    o.remove("ver");
    let camino = match accion {
        "crear" => vec!["despliegues"],
        "anadir" | "faltan" => vec!["despliegues", id, accion],
        // Cambiar el equipo de los que ya hay no crea nada.
        "pieza" if recursos::vacio(&datos["id"]) => vec!["despliegues", id, accion],
        "practica" if recursos::vacio(&datos["despliegue"]) => vec!["practicas", id, "repartir"],
        _ => return mal("Petición no válida."),
    };
    c.bd.execute_batch("SAVEPOINT previa")?;
    let visto = probar(c, accion, &datos, &camino);
    c.bd.execute_batch("ROLLBACK TO previa; RELEASE previa")?;
    let (res, no_inician, ram) = visto?;
    let (reciben, fuera, personas) = quienes(c, accion, id, &datos, &res["detalle"])?;
    let total = res["hechos"].as_u64().unwrap_or_default();
    let v = json!({"escritorios":total,"personas":personas,"reciben":reciben,"fuera":fuera,"ram":ram,
        "encender":{"pueden":total as usize - no_inician.len(),"no":no_inician},"sello":res["sello"]});
    Ok(Cambio::json(StatusCode::OK, v, None))
}

/// Reparte y prueba a iniciar lo creado. Quien llama lo deshace.
fn probar(
    c: &mut Contexto<'_>,
    accion: &str,
    datos: &Value,
    camino: &[&str],
) -> Res<(Value, Vec<Value>, i64)> {
    let mut motor = Mirador(&*c.motor);
    let mut d = Contexto {
        bd: c.bd,
        persona: c.persona,
        datos,
        uri: c.uri,
        camino,
        ahora: c.ahora,
        huella: c.huella,
        ip: c.ip,
        seguro: c.seguro,
        ficha_https: c.ficha_https,
        fallo_correo: c.fallo_correo,
        motor: &mut motor,
        equipos: &mut Default::default(),
        aula: &mut Default::default(),
        temporales: &[],
        moviendo: &[],
    };
    let hecho = match accion {
        "crear" => despliegues::crear(&mut d)?,
        "practica" => practicas::repartos::repartir(&mut d)?,
        _ => despliegues::accion(&mut d)?,
    };
    let res = despliegues::pasa(hecho)?;
    let (mut no, mut ram) = (vec![], 0);
    for x in res["detalle"]["hechos"].as_array().into_iter().flatten() {
        let id = x["id"].as_str().unwrap_or_default();
        let (dueno, nombre, mib): (i64, String, i64) = d.bd.query_row(
            "SELECT p.id,p.nombre,e.ram FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?",
            [id],
            |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
        )?;
        ram += mib;
        let motivo = match encendido::mantenimiento(d.bd, dueno)? {
            Some(m) => Some(m),
            None => encendido::iniciar(&mut d, id)?,
        };
        if let Some(motivo) = motivo {
            no.push(json!({"nombre":nombre,"escritorio":x["escritorio"],"motivo":motivo}));
        }
    }
    Ok((res, no, ram))
}

const YA_TIENE: &str = "Ya tiene el suyo.";

struct Candidato {
    id: i64,
    nombre: String,
    grupo: String,
    activa: bool,
    /// Llega por un grupo que lleva quien pregunta: ya sabe que está en él.
    suyo: bool,
}

/// A quién se ha nombrado, también a quien no le va a llegar.
fn candidatos(c: &Contexto<'_>, accion: &str, id: &str, datos: &Value) -> Res<Vec<Candidato>> {
    let nombrada = despliegues::nombrada();
    // Lo que se manda ya lo ha revisado el reparto.
    let pedidos = match accion {
        "crear" | "anadir" | "practica" => datos["para"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|x| {
                let valor = x["valor"].as_str().map(str::to_owned);
                (
                    x["con"].as_str().unwrap_or_default().to_owned(),
                    valor.unwrap_or_else(|| x["valor"].to_string()),
                )
            })
            .collect::<Vec<_>>(),
        _ => {
            c.bd.prepare("SELECT con,valor FROM despliegue_para WHERE despliegue=? AND con<>'sin'")?
                .query_map([id], |r| Ok((r.get(0)?, r.get(1)?)))?
                .collect::<rusqlite::Result<_>>()?
        }
    };
    let mut consulta = c.bd.prepare(&format!(
        "SELECT p.id,p.nombre,p.grupo,p.activa FROM (SELECT ? con,? valor) x JOIN personas p ON {nombrada}"
    ))?;
    let mut res = BTreeMap::<i64, Candidato>::new();
    for (con, valor) in pedidos {
        let suyo = con == "grupo" && c.persona.lleva_grupo(c.bd, &valor)?;
        let mut filas = consulta.query(params_from_iter([con, valor]))?;
        while let Some(r) = filas.next()? {
            let q = Candidato {
                id: r.get(0)?,
                nombre: r.get(1)?,
                grupo: r.get(2)?,
                activa: r.get(3)?,
                suyo,
            };
            res.entry(q.id).or_insert(q).suyo |= suyo;
        }
    }
    let mut res = res.into_values().collect::<Vec<_>>();
    res.sort_by(|a, b| (&a.grupo, &a.nombre).cmp(&(&b.grupo, &b.nombre)));
    Ok(res)
}

/// Quién recibe qué, quién se queda sin algo y por qué, y cuántas personas reciben.
fn quienes(
    c: &Contexto<'_>,
    accion: &str,
    id: &str,
    datos: &Value,
    detalle: &Value,
) -> Res<(Vec<Value>, Vec<Value>, usize)> {
    let lista = |k: &str| detalle[k].as_array().cloned().unwrap_or_default();
    let (hechos, fallos) = (lista("hechos"), lista("fallos"));
    let todos = candidatos(c, accion, id, datos)?;
    let (mut reciben, mut fuera) = (vec![], vec![]);
    for q in &todos {
        let suyos = hechos
            .iter()
            .filter(|x| x["persona"] == q.id)
            .map(|x| x["escritorio"].clone())
            .collect::<Vec<_>>();
        if !suyos.is_empty() {
            reciben.push(json!({"nombre":q.nombre,"grupo":q.grupo,"escritorios":suyos}));
        }
        let mut motivos = fallos
            .iter()
            .filter(|x| x["persona"] == q.id)
            .filter_map(|x| x["motivo"].as_str().map(str::to_owned))
            .collect::<Vec<_>>();
        motivos.dedup();
        if motivos.is_empty()
            && suyos.is_empty()
            && let Some(m) = ausente(c, id, q)?
        {
            motivos.push(m.into());
        }
        for m in motivos {
            // Quien ya lo tiene no se queda sin nada: la pantalla lo cuenta aparte.
            let tiene = m == YA_TIENE;
            fuera.push(json!({"nombre":q.nombre,"grupo":q.grupo,"motivo":m,"tiene":tiene}));
        }
    }
    let personas = reciben.len();
    Ok((reciben, fuera, personas))
}

/// Por qué el reparto ni lo intenta con alguien. Sin motivo si no se le puede contar a quien pregunta.
fn ausente(c: &Contexto<'_>, id: &str, q: &Candidato) -> Res<Option<&'static str>> {
    let hay = |sql: &str, quien: &str| -> Res<bool> {
        Ok(!id.is_empty() && c.bd.prepare(sql)?.exists([id, quien])?)
    };
    let quien = q.id.to_string();
    let tiene = hay(
        "SELECT 1 FROM escritorios WHERE despliegue=? AND dueno=? AND estado NOT IN('papelera','desechando')",
        &quien,
    )?;
    // De quien no lleva ni tiene nada en el despliegue no se cuenta nada.
    if !tiene && !q.suyo && !c.persona.alcanza(c.bd, q.id)? {
        return Ok(None);
    }
    Ok(Some(if !q.activa {
        "Su cuenta está desactivada."
    } else if tiene {
        YA_TIENE
    } else if hay(
        "SELECT 1 FROM despliegue_para WHERE despliegue=? AND con='sin' AND valor=?",
        &quien,
    )? {
        "Se quitó del despliegue: para dárselo, añádelo por su nombre."
    } else {
        "Ya estaba en el despliegue: usa «Crear los que faltan»."
    }))
}
