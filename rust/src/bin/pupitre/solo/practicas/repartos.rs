//! Lo repartido a una clase: corregir, aprobar y publicar, y lo que ve el alumnado.
use super::*;
use fondo::{Maquina, poner, soltar};
use serde_json::Map;
use std::collections::BTreeMap;
use std::sync::Arc;

/// La fila, sus criterios y su despliegue, si sigue existiendo.
pub(super) struct Reparto {
    pub(super) x: Value,
    pub(super) criterios: Vec<Value>,
    d: Option<Value>,
}
impl Reparto {
    pub(super) fn id(&self) -> &str {
        t(&self.x, "id")
    }
    pub(super) fn titulo(&self) -> &str {
        t(&self.x, "titulo")
    }
    pub(super) fn fila(&self) -> &Value {
        &self.x
    }
    /// El despliegue y su nombre, para enseñarlos.
    pub(super) fn para(&self) -> Value {
        match &self.d {
            Some(d) => json!({"despliegue":d["id"],"para":d["nombre"]}),
            None => json!({"despliegue":null,"para":""}),
        }
    }
}

/// `None` si no puede ver nada; `Some(None)` si el despliegue ya no existe y la práctica es suya.
fn gobernado(c: &Contexto<'_>, x: &Value) -> Result<Option<Option<Value>>, Error> {
    let i = t(x, "despliegue");
    if let Some(d) = uno(c.bd, "SELECT * FROM despliegues WHERE id=?", [i])? {
        return Ok((gobierna(c.bd, c.persona, i)? == Some(true)).then_some(Some(d)));
    }
    Ok(alcanza(c, &x["autor"])?.then_some(None))
}

/// `guia`: cuántos pasos tiene la de su práctica. Solo si tiene.
fn con_guia(bd: &Connection, y: &mut Value, practica: &str) -> Result<(), Error> {
    let n = guia::pasos_publicados(bd, practica)?;
    if n > 0 {
        y["guia"] = json!(n);
    }
    Ok(())
}

/// `manda`: hace falta seguir mandando sobre sus escritorios, no solo haberlo repartido.
pub(super) fn el_reparto(c: &Contexto<'_>, id: &str, manda: bool) -> Res<Reparto> {
    let no = "Esa práctica no existe.";
    let Some(x) = uno(c.bd, "SELECT * FROM practica_repartos WHERE id=?", [id])? else {
        return falta(no);
    };
    let Some(d) = gobernado(c, &x)? else {
        return falta(no);
    };
    if manda && d.as_ref().is_none_or(|d| d["borrando"] != 0) {
        return conflicto("Los escritorios de esta práctica ya no existen.".into());
    }
    let criterios = varios(&x["criterios"])?;
    Ok(Reparto { x, criterios, d })
}

fn destinos(bd: &Connection, x: &Value) -> Result<Vec<Value>, Error> {
    filas(
        bd,
        "SELECT e.id, e.estado, e.dueno, p.nombre duena, p.usuario, p.grupo FROM escritorios e JOIN personas p ON p.id=e.dueno
        WHERE e.despliegue=? AND e.pieza=? AND e.estado NOT IN('papelera','desechando') ORDER BY p.grupo, p.nombre",
        [t(x, "despliegue"), t(x, "pieza")],
    )
}

/// Todo el mundo: con escritorio, sin él todavía, o con resultados de uno que ya no está.
pub(super) fn personas(bd: &Connection, x: &Value) -> Result<Vec<Value>, Error> {
    let nadie = |id: &Value, nombre: &Value, f: &Value| {
        json!({"persona":id,"nombre":nombre,"usuario":f["usuario"],"grupo":f["grupo"],"estado":"","aviso":"","cuando":null,"resultados":null,
            "nota":null,"comentario":"","aprobada":null,"publicado":null,"propia":null,"intentos":0,"escritorio":null})
    };
    let mut l = filas(
        bd,
        "SELECT * FROM practica_alumnos WHERE reparto=?",
        [t(x, "id")],
    )?;
    let mut sitio = HashMap::new();
    for (n, f) in l.iter().enumerate() {
        sitio.insert(f["persona"].as_i64(), n);
    }
    for q in filas(bd, &despliegues::sql_gente("=?"), [t(x, "despliegue")])? {
        sitio.entry(q["id"].as_i64()).or_insert_with(|| {
            l.push(nadie(&q["id"], &q["nombre"], &q));
            l.len() - 1
        });
    }
    for e in destinos(bd, x)? {
        let n = *sitio.entry(e["dueno"].as_i64()).or_insert_with(|| {
            l.push(nadie(&e["dueno"], &e["duena"], &e));
            l.len() - 1
        });
        junta(
            &mut l[n],
            json!({"maquina":e["id"],"maquina_estado":e["estado"]}),
        );
    }
    l.sort_by(|a, b| {
        let k = |f: &Value| (t(f, "grupo").to_owned(), t(f, "nombre").to_owned());
        k(a).cmp(&k(b))
    });
    Ok(l)
}

fn ids(l: &[Value]) -> Vec<i64> {
    l.iter().filter_map(|f| f["persona"].as_i64()).collect()
}
/// Con los valores de la persona, si la práctica lleva huecos.
fn con_datos(t: &Value, datos: Option<&Map<String, Value>>) -> Value {
    match (t.as_str(), datos) {
        (Some(t), Some(v)) => json!(huecos::poner(t, v)),
        _ => t.clone(),
    }
}

pub(super) fn lista(c: &Contexto<'_>) -> Res<Vec<Value>> {
    let mut res = vec![];
    for x in filas(
        c.bd,
        "SELECT * FROM practica_repartos ORDER BY creado DESC LIMIT 1000",
        [],
    )? {
        let Some(d) = gobernado(c, &x)? else {
            continue;
        };
        let mut y = solo(&x, &["id", "titulo", "creado", "practica"]);
        let n = uno(
            c.bd,
            &format!("SELECT COUNT(cuando) corregidas, coalesce(SUM(aprobada IS NOT NULL),0) aprobadas, coalesce(SUM(publicado IS NOT NULL),0) publicadas,
                coalesce(SUM(estado IN {EN_MARCHA}),0) en_marcha FROM practica_alumnos WHERE reparto=?"),
            [t(&x, "id")],
        )?;
        junta(&mut y, n.unwrap_or_default());
        junta(&mut y, json!({"personas":personas(c.bd, &x)?.len()}));
        let r = Reparto {
            x,
            criterios: vec![],
            d,
        };
        junta(&mut y, r.para());
        con_guia(c.bd, &mut y, t(&r.x, "practica"))?;
        res.push(y);
    }
    Ok(res)
}

/// Si ve los criterios, si puede comprobarse y cuántas veces por minuto.
fn opciones(d: &Value) -> Res<(bool, bool, i64)> {
    let n = d.get("por_minuto").map_or(Some(3), Value::as_i64);
    let Some(n) = n.filter(|n| (1..=10).contains(n)) else {
        return mal("Los intentos por minuto van de 1 a 10.");
    };
    let ver = d["ver_criterios"] != false;
    Ok((ver, ver && d["comprobar"] == true, n))
}

/// Los escritorios donde se hace: los de un despliegue que ya hay («despliegue» y «pieza») o unos nuevos («para»).
/// Lo que se cuenta de ellos, el despliegue y la pieza.
pub(super) fn destino(
    c: &mut Contexto<'_>,
    titulo: &str,
    plantilla: Option<&str>,
) -> Res<(Value, String, String)> {
    let d = c.datos;
    let mut res = json!({"hechos":0,"fallos":[]});
    let (despliegue, pieza);
    if !nada(&d["despliegue"]) {
        despliegue = t(d, "despliegue").to_owned();
        aula::el_despliegue(c.bd, c.persona, &despliegue)?;
        let piezas = filas(
            c.bd,
            "SELECT id FROM despliegue_piezas WHERE despliegue=? ORDER BY creado",
            [&despliegue],
        )?;
        let suya = match &d["pieza"] {
            v if nada(v) => piezas.first(),
            v => piezas.iter().find(|z| z["id"] == *v),
        };
        let Some(z) = suya else {
            return mal("Elige uno de los escritorios de ese despliegue.");
        };
        pieza = t(z, "id").to_owned();
    } else {
        let Some(plantilla) = plantilla else {
            return conflicto("Elige antes la plantilla de la práctica.".into());
        };
        let corto = |n| titulo.chars().take(n).collect::<String>();
        let datos = json!({"nombre":corto(50),"para":d["para"],"restaurable":d["restaurable"]!=false,"encender":d["encender"]==true,"sello":d["sello"],
            "piezas":[{"nombre":corto(40),"plantilla":plantilla,"ram":d["ram"],"cpu":d["cpu"],"red":d["red"]}]});
        let hecho = despliegues::crear(&mut despliegues::con(c, &datos, &["despliegues"]))?;
        res = despliegues::pasa(hecho)?;
        despliegue = t(&res, "id").to_owned();
        pieza = c.bd.query_row(
            "SELECT id FROM despliegue_piezas WHERE despliegue=?",
            [&despliegue],
            |r| r.get(0),
        )?;
    }
    Ok((res, despliegue, pieza))
}

// Enlazar una práctica en el aula virtual (`moodle/contenido.rs`) repite estas comprobaciones y este INSERT.
pub(in crate::solo) fn repartir(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (x, criterios) = la_practica(c, c.camino[1])?;
    laboratorio::repartible(c, t(&x, "id"))?;
    // Una guía grabada se puede repartir sola, sin nada que corregir.
    if criterios.is_empty() && guia::pasos_publicados(c.bd, t(&x, "id"))? == 0 {
        return conflicto("Añade antes algún criterio.".into());
    }
    sin_revisar(&x)?;
    let (d, id) = (c.datos, t(&x, "id"));
    let (ver, comprobar, por_minuto) = opciones(d)?;
    let plantilla = x["plantilla"].as_str().filter(|x| !x.is_empty());
    let (mut res, despliegue, pieza) = destino(c, t(&x, "titulo"), plantilla)?;
    if c.bd
        .prepare("SELECT 1 FROM practica_repartos WHERE practica=? AND pieza=?")?
        .exists([id, &pieza])?
    {
        return conflicto("Esta práctica ya está repartida ahí.".into());
    }
    let n = crear::clave();
    c.bd.execute(
        "INSERT INTO practica_repartos(id,practica,titulo,enunciado,criterios,despliegue,pieza,autor,creado,ver_criterios,comprobar,por_minuto) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        params![n, id, t(&x, "titulo"), t(&x, "enunciado"), guardar(&criterios), despliegue, pieza, c.persona.id, c.ahora, ver, comprobar, por_minuto],
    )?;
    huecos::repartido(c.bd, &n, id)?;
    if !huecos::de_reparto(c.bd, &n)?.0.is_empty() {
        let fila = json!({"id":n,"despliegue":despliegue,"pieza":pieza});
        let quienes = ids(&personas(c.bd, &fila)?);
        // Se avisa antes de repartir: al rechazar, no queda nada de lo anterior.
        if d["repetidos"] != true
            && let Some(m) = huecos::faltan(c.bd, &n, quienes.len())?
        {
            return conflicto(m);
        }
        huecos::datos(c.bd, &n, &quienes)?;
    }
    let mut nota = format!("Reparte la práctica «{}»", t(&x, "titulo"));
    if let Some(h) = res["hechos"].as_u64().filter(|h| *h > 0) {
        nota += &format!(", {}", despliegues::plural(h as usize));
    }
    res["id"] = json!(n);
    Ok(Cambio::json(StatusCode::CREATED, res, Some(nota)))
}

pub(super) fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    let practica = uno(
        c.bd,
        "SELECT criterios, enunciado, titulo FROM practicas WHERE id=?",
        [r.x["practica"].as_str()],
    )?;
    let atrasada = match practica {
        Some(p) => {
            p["enunciado"] != r.x["enunciado"]
                || p["titulo"] != r.x["titulo"]
                || !mismo(&leido(&p["criterios"])?, &json!(r.criterios))
                || huecos::de_practica(c.bd, t(&r.x, "practica"))?
                    != huecos::de_reparto(c.bd, r.id())?.0
        }
        None => false,
    };
    let mut pend = HashMap::<_, usize>::new();
    for s in filas(
        c.bd,
        "SELECT persona FROM practica_propuestas WHERE reparto=?",
        [r.id()],
    )? {
        *pend.entry(s["persona"].as_i64()).or_default() += 1;
    }
    let mut gente = vec![];
    let todas = personas(c.bd, &r.x)?;
    let datos = huecos::datos(c.bd, r.id(), &ids(&todas))?;
    for f in todas {
        let suyos = f["persona"].as_i64().and_then(|p| datos.get(&p));
        let res = varios(&f["resultados"])?;
        let claves = [
            "persona", "nombre", "usuario", "grupo", "estado", "aviso", "cuando", "nota",
            "aprobada", "intentos",
        ];
        let mut y = solo(&f, &claves);
        junta(
            &mut y,
            if nada(&f["cuando"]) {
                json!({"puntos":null,"propuesta":null,"dudas":0})
            } else {
                puntuar(&r.criterios, &res)
            },
        );
        let mut pasa = json!({});
        for z in &res {
            pasa[t(z, "id")] = z["pasa"].clone();
        }
        junta(
            &mut y,
            json!({"escritorio":f["maquina"],"escritorio_estado":f["maquina_estado"],"pasa":pasa,"publicada":!nada(&f["publicado"]),
                "sin_publicar":por_publicar(&r, &f, suyos)?,"propuestas":pend.get(&f["persona"].as_i64()).unwrap_or(&0)}),
        );
        if let Some(v) = suyos {
            y["datos"] = json!(v);
        }
        gente.push(y);
    }
    let claves = [
        "id",
        "titulo",
        "enunciado",
        "creado",
        "ver_criterios",
        "comprobar",
        "por_minuto",
        "practica",
    ];
    let mut res = solo(&r.x, &claves);
    junta(&mut res, r.para());
    con_guia(c.bd, &mut res, t(&r.x, "practica"))?;
    junta(
        &mut res,
        json!({"atrasada":atrasada,"maximo":puntuar(&r.criterios, &[])["maximo"],"personas":gente,"criterios":r.criterios}),
    );
    Ok(Cambio::json(StatusCode::OK, res, None))
}

// Carrera en directo. Se proyecta delante de la clase: solo cifras, y nunca de quién.
/// Con menos gente no se cuenta nada: cualquier cifra diría algo de alguien.
const CLASE_MINIMA: usize = 6;
/// Ni «falta 1» ni «solo 1»: a menos de esto de ninguno o de todos, no se da la cifra exacta.
const MARGEN: usize = 3;
const FOTOS: usize = 200;

/// Lo último publicado de cada reparto. Un criterio solo cambia cuando son MARGEN personas las que lo tienen distinto de
/// como está publicado: así, quien ve moverse una cifra no sabe de quién es, y abrir otra vez la vista no da otra.
/// Está solo en memoria: tras reiniciar, la primera vista enseña lo que haya, y quien recuerde la cifra de antes puede
/// deducir que cambió en una o dos personas.
#[derive(Clone, Default)]
pub(super) struct Fotos {
    /// De cada reparto, su foto y cuándo se miró por última vez.
    l: HashMap<String, (Arc<Foto>, u64)>,
    turno: u64,
}
#[derive(Clone)]
struct Foto {
    /// De cada criterio, quién lo llevaba hecho y de cuántas personas.
    puntos: Vec<(HashSet<i64>, usize)>,
    /// La comprobación más antigua y la última que había.
    horas: (i64, i64),
}
impl Fotos {
    fn olvidar(&mut self, id: &str) {
        self.l.remove(id);
    }

    /// Lo que se puede enseñar con lo que hay ahora. Nada mientras no se haya comprobado nada.
    fn publicar(
        &mut self,
        id: &str,
        ahora: Vec<HashSet<i64>>,
        total: usize,
        horas: Option<(i64, i64)>,
    ) -> Option<Arc<Foto>> {
        let foto = match self.l.get(id) {
            Some((antes, _)) => {
                let mut foto = Foto::clone(antes);
                let mut cambia = false;
                for (punto, hechos) in foto.puntos.iter_mut().zip(ahora) {
                    // Sin nadie distinto la cifra es la misma, y solo puede haber cambiado el total.
                    let distintas = punto.0.symmetric_difference(&hechos).count();
                    if distintas == 0 || distintas >= MARGEN {
                        *punto = (hechos, total);
                        cambia |= distintas > 0;
                    }
                }
                // La hora sola también diría quién acaba de pulsar.
                if cambia && let Some(h) = horas {
                    foto.horas = h;
                }
                foto
            }
            None => Foto {
                horas: horas?,
                puntos: ahora.into_iter().map(|h| (h, total)).collect(),
            },
        };
        // Con el tope lleno se va la que lleva más sin mirarse.
        if self.l.len() >= FOTOS && !self.l.contains_key(id) {
            let vieja = self.l.iter().min_by_key(|(_, x)| x.1);
            if let Some(k) = vieja.map(|(k, _)| k.clone()) {
                self.l.remove(&k);
            }
        }
        self.turno += 1;
        let foto = Arc::new(foto);
        self.l.insert(id.to_owned(), (foto.clone(), self.turno));
        Some(foto)
    }
}

/// Lo último que se sabe de una persona, entre la corrección y lo que ha comprobado ella, y de cuándo es.
fn ultimo(f: &Value) -> Result<(Vec<Value>, Option<f64>), Error> {
    let propia = leido(&f["propia"])?;
    let suyas = propia["pasa"].as_object().into_iter().flatten();
    let mut fuentes = [
        (f["cuando"].as_f64(), varios(&f["resultados"])?),
        (
            propia["cuando"].as_f64(),
            suyas
                .map(|(id, pasa)| json!({"id":id,"pasa":pasa}))
                .collect(),
        ),
    ];
    fuentes.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
    let (mut todo, mut cuando) = (vec![], None);
    for (hora, mut l) in fuentes {
        // Lo que no se pudo comprobar no borra lo que ya se sabía.
        l.retain(|x| !x["pasa"].is_null());
        if !l.is_empty() {
            cuando = hora;
            todo.append(&mut l);
        }
    }
    Ok((todo, cuando))
}

/// Con lo que ya hay: abrirla no comprueba nada en ningún escritorio.
pub(super) fn carrera(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    let gente = personas(c.bd, &r.x)?;
    let total = gente.len();
    let cuenta = total >= CLASE_MINIMA;
    let mut hechos = vec![HashSet::new(); r.criterios.len()];
    let mut horas = vec![];
    for f in &gente {
        let (res, cuando) = ultimo(f)?;
        // Al minuto: con el segundo se sabría quién acaba de pulsar.
        horas.extend(cuando.map(|s| (s / 60.).floor() as i64 * 60));
        for (l, x) in hechos.iter_mut().zip(&r.criterios) {
            if *por(&res, x) == true {
                l.extend(f["persona"].as_i64());
            }
        }
    }
    let horas = horas.iter().min().copied().zip(horas.iter().max().copied());
    let fotos = &mut c.aula.practicas.carreras;
    let foto = cuenta
        .then(|| fotos.publicar(r.id(), hechos, total, horas))
        .flatten();
    let criterios = r.criterios.iter().enumerate().map(|(i, x)| {
        let mut y = json!({});
        // Ni el texto de los ocultos ni, si el alumnado no ve los criterios, el de ninguno.
        if x["oculto"] != true && r.x["ver_criterios"] != 0 {
            y["texto"] = x["texto"].clone();
        }
        if let Some((suyos, de)) = foto.as_ref().and_then(|f| f.puntos.get(i)) {
            let n = suyos.len();
            y["de"] = json!(de);
            if n < MARGEN {
                y["menos_de"] = json!(MARGEN);
            } else if n > de - MARGEN {
                y["al_menos"] = json!(de - MARGEN + 1);
            } else {
                y["hechos"] = json!(n);
            }
        }
        y
    });
    let criterios = criterios.collect::<Vec<_>>();
    let horas = foto.map(|f| f.horas);
    let res = json!({"titulo":r.x["titulo"],"minimo":CLASE_MINIMA,"personas":cuenta.then_some(total),
        "desde":horas.map(|h| h.0),"hasta":horas.map(|h| h.1),"criterios":criterios});
    Ok(Cambio::json(StatusCode::OK, res, None))
}

fn de(bd: &Connection, r: &Reparto, persona: Option<i64>) -> Res<Value> {
    let l = personas(bd, &r.x)?.into_iter();
    let f = l
        .filter(|_| persona.is_some())
        .find(|f| f["persona"].as_i64() == persona);
    match f {
        Some(f) => Ok(f),
        None => falta("Esa persona no tiene esta práctica."),
    }
}

pub(super) fn ver_persona(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    let f = de(c.bd, &r, c.camino[3].parse().ok())?;
    let res = varios(&f["resultados"])?;
    let claves = [
        "persona",
        "nombre",
        "usuario",
        "grupo",
        "estado",
        "aviso",
        "cuando",
        "nota",
        "comentario",
        "aprobada",
        "intentos",
    ];
    let mut y = solo(&f, &claves);
    if !nada(&f["cuando"]) {
        junta(&mut y, puntuar(&r.criterios, &res));
    }
    let suyas = propuestas(
        c.bd,
        "reparto=? AND persona=?",
        params![r.id(), f["persona"].as_i64()],
    )?;
    let todas = personas(c.bd, &r.x)?;
    let datos = huecos::datos(c.bd, r.id(), &ids(&todas))?;
    let mios = f["persona"].as_i64().and_then(|p| datos.get(&p));
    if let Some(mios) = mios {
        // Como la ve esa persona, con los ocultos: esto solo lo abre quien la corrige.
        let criterios = huecos::rellenar(&r.criterios, mios)?;
        let otros = todas
            .iter()
            .filter(|q| q["persona"] != f["persona"])
            .filter_map(|q| {
                Some((
                    t(q, "nombre").to_owned(),
                    datos.get(&q["persona"].as_i64()?)?,
                ))
            })
            .collect::<Vec<_>>();
        junta(
            &mut y,
            json!({"datos":mios,"como":{"enunciado":con_datos(&r.x["enunciado"], Some(mios)),"criterios":criterios},
                "coincidencias":huecos::coincidencias(&r.criterios, &res, mios, &otros)}),
        );
    }
    junta(
        &mut y,
        json!({"escritorio":f["maquina"],"escritorio_estado":f["maquina_estado"],"resultados":res,"propia":leido(&f["propia"])?,
            "publicado":leido(&f["publicado"])?,"sin_publicar":por_publicar(&r, &f, mios)?,"propuestas":suyas}),
    );
    Ok(Cambio::json(StatusCode::OK, y, None))
}

fn clave(f: &Value) -> (String, i64) {
    (
        t(f, "reparto").to_owned(),
        f["persona"].as_i64().unwrap_or(0),
    )
}

pub(super) fn borrar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    for f in filas(
        c.bd,
        "SELECT * FROM practica_alumnos WHERE reparto=? AND encendido=1",
        [r.id()],
    )? {
        soltar(c, &clave(&f), true, t(&f, "escritorio"))?;
    }
    c.bd.execute("DELETE FROM practica_repartos WHERE id=?", [r.id()])?;
    c.aula.practicas.carreras.olvidar(r.id());
    bien(format!(
        "Elimina la práctica repartida «{}» y sus notas",
        r.titulo()
    ))
}

pub(super) fn cambiar_opciones(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    let (ver, comprobar, n) = opciones(c.datos)?;
    c.bd.execute(
        "UPDATE practica_repartos SET ver_criterios=?, comprobar=?, por_minuto=? WHERE id=?",
        params![ver, comprobar, n, r.id()],
    )?;
    bien(format!("Cambia las opciones de «{}»", r.titulo()))
}

pub(super) fn actualizar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], true)?;
    let (y, criterios) = la_practica(c, t(&r.x, "practica"))?;
    laboratorio::repartible(c, t(&y, "id"))?;
    sin_revisar(&y)?;
    let practica = t(&y, "id").to_owned();
    if criterios.is_empty() && guia::pasos_publicados(c.bd, t(&y, "id"))? == 0 {
        return conflicto("La práctica se ha quedado sin criterios.".into());
    }
    if c.bd
        .prepare(&format!(
            "SELECT 1 FROM practica_alumnos WHERE reparto=? AND estado IN {EN_MARCHA}"
        ))?
        .exists([r.id()])?
    {
        return conflicto("Se está corrigiendo. Espera a que termine o párala.".into());
    }
    c.bd.execute(
        "UPDATE practica_repartos SET titulo=?, enunciado=?, criterios=? WHERE id=?",
        [
            t(&y, "titulo"),
            t(&y, "enunciado"),
            &guardar(&criterios),
            r.id(),
        ],
    )?;
    huecos::repartido(c.bd, r.id(), &practica)?;
    c.bd.execute(
        "UPDATE practica_alumnos SET estado='', aviso='', cuando=NULL, resultados=NULL, propia=NULL, aprobada=NULL WHERE reparto=?",
        [r.id()],
    )?;
    // Los criterios pueden ser otros: se vuelve a contar desde la próxima comprobación.
    c.bd.execute("DELETE FROM practica_avances WHERE reparto=?", [r.id()])?;
    // Los criterios pueden ser otros y lo corregido se ha borrado: lo publicado ya no vale.
    c.aula.practicas.carreras.olvidar(r.id());
    bien(format!(
        "Actualiza la práctica repartida «{}»",
        t(&y, "titulo")
    ))
}

// Corregir a la clase
fn apuntar(
    bd: &Connection,
    id: &str,
    persona: i64,
    nombre: &str,
    usuario: &str,
    grupo: &str,
) -> Result<(), Error> {
    bd.execute(
        "INSERT OR IGNORE INTO practica_alumnos(reparto,persona,nombre,usuario,grupo) VALUES(?,?,?,?,?)",
        params![id, persona, nombre, usuario, grupo],
    )?;
    Ok(())
}
fn elegidas(d: &Value) -> Res<HashSet<i64>> {
    let l = d["personas"].as_array();
    let l = l.filter(|l| (1..=500).contains(&l.len()));
    match l.and_then(|l| l.iter().map(Value::as_i64).collect()) {
        Some(l) => Ok(l),
        None => mal("Di de qué personas."),
    }
}

pub(super) fn corregir(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], true)?;
    maleta::no_se_corrige(c.bd, r.id())?;
    if r.criterios.is_empty() && guia::pasos_publicados(c.bd, t(&r.x, "practica"))? > 0 {
        return conflicto("Esta práctica es solo una guía: no hay nada que corregir.".into());
    }
    let estas = match &c.datos["personas"] {
        Value::Null => None,
        _ => Some(elegidas(c.datos)?),
    };
    let (mut hechos, mut parados) = (0, 0);
    for e in destinos(c.bd, &r.x)? {
        let persona = e["dueno"].as_i64().unwrap_or(0);
        if estas.as_ref().is_some_and(|l| !l.contains(&persona)) {
            continue;
        }
        let (nombre, grupo) = (t(&e, "duena"), t(&e, "grupo"));
        apuntar(c.bd, r.id(), persona, nombre, t(&e, "usuario"), grupo)?;
        let en_ello: bool = c.bd.query_row(
            &format!(
                "SELECT estado IN {EN_MARCHA} FROM practica_alumnos WHERE reparto=? AND persona=?"
            ),
            params![r.id(), persona],
            |f| f.get(0),
        )?;
        if en_ello {
            continue;
        }
        let (estado, aviso) = match t(&e, "estado") {
            "listo" => ("espera", ""),
            "arrancando" => ("encendiendo", ""),
            "apagado" | "error" if c.datos["encender"] == true => ("encender", ""),
            "apagado" | "error" => ("apagado", "Su escritorio está parado: no se ha corregido."),
            _ => (
                "error",
                "Su escritorio está ocupado. Corrígelo dentro de un momento.",
            ),
        };
        match estado {
            "apagado" => parados += 1,
            "error" => {}
            _ => hechos += 1,
        }
        c.aula.practicas.de_nuevo(&(r.id().to_owned(), persona));
        c.bd.execute(
            "UPDATE practica_alumnos SET estado=?, aviso=?, escritorio=?, nombre=?, grupo=? WHERE reparto=? AND persona=?",
            params![estado, aviso, t(&e, "id"), nombre, grupo, r.id(), persona],
        )?;
    }
    Ok(Cambio::json(
        StatusCode::ACCEPTED,
        json!({"hechos":hechos,"parados":parados}),
        Some(format!(
            "Corrige la práctica «{}», {}",
            r.titulo(),
            despliegues::plural(hechos)
        )),
    ))
}

pub(super) fn parar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    let l = filas(
        c.bd,
        "SELECT * FROM practica_alumnos WHERE reparto=? AND estado IN('encender','encendiendo','espera')",
        [r.id()],
    )?;
    for f in &l {
        let k = clave(f);
        let estado = if nada(&f["cuando"]) { "" } else { "hecha" };
        poner(c.bd, &k, estado, "")?;
        soltar(c, &k, f["encendido"] != 0, t(f, "escritorio"))?;
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":l.len()}),
        None,
    ))
}

// Notas
/// Lo que verá el alumnado: sin órdenes, sin salidas y sin contar qué miran los criterios ocultos.
fn publicable(r: &Reparto, f: &Value, datos: Option<&Map<String, Value>>) -> Result<Value, Error> {
    let res = varios(&f["resultados"])?;
    let (mut ver, mut otros) = (vec![], vec![]);
    if r.x["ver_criterios"] != 0 && !res.is_empty() {
        (otros, ver) = r.criterios.iter().partition(|x| x["oculto"] == true);
    }
    if ver.is_empty() {
        otros.clear();
    }
    let suyos = ver.iter().map(
        |x| json!({"texto":con_datos(&x["texto"], datos),"puntos":x["puntos"],"pasa":por(&res, x)}),
    );
    let suyos = suyos.collect::<Vec<_>>();
    let resto = (!otros.is_empty()).then(|| {
        let bien = otros.iter().filter(|x| *por(&res, x) == true);
        json!({"puntos":suma(bien.map(|x| &x["puntos"])),"maximo":suma(otros.iter().map(|x| &x["puntos"]))})
    });
    Ok(json!({"nota":f["nota"],"comentario":f["comentario"],"criterios":suyos,"otros":resto}))
}
/// Aprobada y distinta de lo que ya ve el alumnado.
fn por_publicar(r: &Reparto, f: &Value, datos: Option<&Map<String, Value>>) -> Result<bool, Error> {
    if f["aprobada"].is_null() {
        return Ok(false);
    }
    let mut ya = leido(&f["publicado"])?;
    if let Some(o) = ya.as_object_mut() {
        o.remove("cuando");
    }
    Ok(!mismo(&ya, &publicable(r, f, datos)?))
}

fn es_nota(v: &Value) -> bool {
    v.as_f64().is_some_and(|n| (0. ..=10.).contains(&n))
}

pub(super) fn aprobar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (r, d) = (el_reparto(c, c.camino[1], false)?, c.datos);
    let comentario = parrafo(&o_vacio(&d["comentario"]), "el comentario", 2000, true)?;
    if !es_nota(&d["nota"]) {
        return mal("La nota va de 0 a 10.");
    }
    let f = de(c.bd, &r, d["persona"].as_i64())?;
    if EN_MARCHA.contains(&format!("'{}'", t(&f, "estado"))) {
        return conflicto("Se está corrigiendo. Espera a ver el resultado.".into());
    }
    if d.get("cuando").is_some_and(|v| !mismo(v, &f["cuando"])) {
        return conflicto(
            "Se ha vuelto a corregir mientras lo mirabas. Ciérralo y revisa el resultado nuevo."
                .into(),
        );
    }
    let (persona, usuario) = (f["persona"].as_i64().unwrap_or(0), t(&f, "usuario"));
    let (nombre, grupo) = (t(&f, "nombre"), t(&f, "grupo"));
    apuntar(c.bd, r.id(), persona, nombre, usuario, grupo)?;
    c.bd.execute(
        "UPDATE practica_alumnos SET nota=?, comentario=?, aprobada=? WHERE reparto=? AND persona=?",
        params![redondo(&d["nota"]).as_f64(), comentario, c.ahora, r.id(), persona],
    )?;
    bien(format!("Aprueba la nota de {usuario} en «{}»", r.titulo()))
}

fn cuantas(n: usize) -> String {
    format!("{n} {}", if n == 1 { "nota" } else { "notas" })
}

/// Lleva la nota a la tarea del aula virtual, si la hay. Que falle no impide publicarla aquí.
fn al_aula(
    c: &Contexto<'_>,
    r: &Reparto,
    persona: i64,
    nota: Option<f64>,
    comentario: &str,
) -> Result<(), Error> {
    let cual = (r.id(), t(&r.x, "despliegue"));
    c.bd.execute_batch("SAVEPOINT al_aula")?;
    if let Err(e) = moodle::al_publicar(c.bd, cual, persona, nota, comentario, c.persona.id) {
        eprintln!("{e}");
        c.bd.execute_batch("ROLLBACK TO al_aula")?;
    }
    Ok(c.bd.execute_batch("RELEASE al_aula")?)
}

pub(super) fn publicar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    let (l, mut hechos) = (elegidas(c.datos)?, 0);
    let datos = huecos::datos(c.bd, r.id(), &l.iter().copied().collect::<Vec<_>>())?;
    for f in filas(
        c.bd,
        "SELECT * FROM practica_alumnos WHERE reparto=?",
        [r.id()],
    )? {
        let persona = f["persona"].as_i64().unwrap_or(0);
        if !l.contains(&persona) || !por_publicar(&r, &f, datos.get(&persona))? {
            continue;
        }
        let mut y = publicable(&r, &f, datos.get(&persona))?;
        y["cuando"] = json!(c.ahora);
        c.bd.execute(
            "UPDATE practica_alumnos SET publicado=? WHERE reparto=? AND persona=?",
            params![volcar(&y, Modo::Guardar), r.id(), persona],
        )?;
        al_aula(c, &r, persona, f["nota"].as_f64(), t(&f, "comentario"))?;
        c.bd.execute(
            "INSERT INTO mensajes(persona,de,texto,cuando) SELECT ?,nombre,?,? FROM personas WHERE id=?",
            params![persona, format!("Ya puedes ver tu nota de «{}» en «Prácticas».", r.titulo()), c.ahora, c.persona.id],
        )?;
        hechos += 1;
    }
    if hechos == 0 {
        return conflicto("No hay ninguna nota aprobada por publicar.".into());
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":hechos}),
        Some(format!("Publica {} de «{}»", cuantas(hechos), r.titulo())),
    ))
}

pub(super) fn retirar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let r = el_reparto(c, c.camino[1], false)?;
    let l = elegidas(c.datos)?.into_iter().collect::<Vec<_>>();
    let tenian = c
        .bd
        .prepare("SELECT persona FROM practica_alumnos WHERE reparto=? AND publicado IS NOT NULL AND persona IN(SELECT value FROM json_each(?))")?
        .query_map([r.id(), &json!(l).to_string()], |f| f.get(0))?
        .collect::<rusqlite::Result<Vec<i64>>>()?;
    let n = c.bd.execute(
        "UPDATE practica_alumnos SET publicado=NULL WHERE reparto=? AND publicado IS NOT NULL AND persona IN(SELECT value FROM json_each(?))",
        [r.id(), &json!(l).to_string()],
    )?;
    for p in tenian {
        al_aula(c, &r, p, None, "")?;
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":n}),
        Some(format!("Retira {} de «{}»", cuantas(n), r.titulo())),
    ))
}

/// `f"{v:g}"` con coma.
fn coma(v: &Value) -> String {
    let Some(n) = v.as_f64() else {
        return String::new();
    };
    let enteras = if n >= 1. {
        n.log10().floor() as usize
    } else {
        0
    };
    let t = format!("{n:.*}", 5usize.saturating_sub(enteras));
    let t = if t.contains('.') {
        t.trim_end_matches('0').trim_end_matches('.')
    } else {
        &t
    };
    t.replace('.', ",")
}

pub(super) fn notas(c: &mut Contexto<'_>) -> Res<Cambio> {
    use chrono::TimeZone;
    let r = el_reparto(c, c.camino[1], false)?;
    let maximo = coma(&puntuar(&r.criterios, &[])["maximo"]);
    let mut l = vec![];
    let todas = personas(c.bd, &r.x)?;
    let datos = huecos::datos(c.bd, r.id(), &ids(&todas))?;
    let huecos = huecos::de_reparto(c.bd, r.id())?.0;
    for f in todas {
        let res = varios(&f["resultados"])?;
        let cuando = f["cuando"].as_f64().filter(|n| *n != 0.);
        let q = cuando.map_or(Value::Null, |_| puntuar(&r.criterios, &res));
        let fecha = match cuando {
            Some(s) => chrono::Local
                .timestamp_opt(s.floor() as i64, 0)
                .single()
                .ok_or_else(|| Error::from("Fecha no válida."))?
                .format("%d/%m/%Y %H:%M")
                .to_string(),
            None => String::new(),
        };
        let nota = if nada(&f["aprobada"]) {
            String::new()
        } else {
            coma(&f["nota"])
        };
        let publicada = if nada(&f["publicado"]) { "No" } else { "Sí" };
        let mut fila = vec![
            t(&f, "nombre").to_owned(),
            t(&f, "usuario").to_owned(),
            t(&f, "grupo").to_owned(),
            fecha,
            coma(&q["puntos"]),
            maximo.clone(),
            coma(&q["propuesta"]),
            nota,
            publicada.into(),
            comprobaciones::llano(t(&f, "comentario")),
        ];
        fila.extend(r.criterios.iter().map(|x| {
            let dice = match (cuando, por(&res, x)) {
                (None, _) => "",
                (_, Value::Bool(true)) => "Sí",
                (_, Value::Bool(false)) => "No",
                _ => "Sin comprobar",
            };
            dice.to_owned()
        }));
        let suyos = f["persona"].as_i64().and_then(|p| datos.get(&p));
        fila.extend(huecos.iter().map(|d| {
            let v = suyos.and_then(|v| v.get(t(d, "nombre"))?.as_str());
            v.unwrap_or_default().to_owned()
        }));
        l.push(fila.into_iter().map(Some).collect());
    }
    let mut cabecera = [
        "Nombre",
        "Usuario",
        "Grupo",
        "Corregida",
        "Puntos",
        "Máximo",
        "Nota propuesta",
        "Nota aprobada",
        "Publicada",
        "Comentario",
    ]
    .map(str::to_owned)
    .to_vec();
    let suyos = r.criterios.iter().enumerate();
    cabecera.extend(suyos.map(|(n, x)| format!("{}. {}", n + 1, t(x, "texto"))));
    cabecera.extend(huecos.iter().map(|d| format!("Dato: {}", t(d, "nombre"))));
    let nombre = format!("Notas de {}", nombre_de(r.titulo(), "la práctica"));
    let respuesta = adjunto(
        "text/csv; charset=utf-8",
        pupitre::csvs::escribir(&cabecera, &l),
        &nombre,
        ".csv",
    )?;
    Ok(Cambio {
        respuesta,
        registro: Some(format!("Descarga las notas de «{}»", r.titulo())),
    })
}

pub(super) fn proponer(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (r, d) = (el_reparto(c, c.camino[1], false)?, c.datos);
    let f = de(c.bd, &r, d["persona"].as_i64())?;
    if !d["nota"].is_null() && !es_nota(&d["nota"]) {
        return mal("La nota va de 0 a 10.");
    }
    let comentario = parrafo(&d["comentario"], "el comentario", 2000, false)?;
    super::proponer(
        c,
        &json!({"comentario":comentario,"nota":d["nota"]}),
        None,
        Some(r.id()),
        f["persona"].as_i64(),
    )
}

// Alumnado
/// Lo repartido en escritorios que esa persona tiene y puede ver ahora.
pub(super) fn suyos(c: &Contexto<'_>, id: Option<&str>) -> Result<Vec<Value>, Error> {
    filas(
        c.bd,
        "SELECT x.*, e.id escritorio, e.estado escritorio_estado, q.nombre de FROM practica_repartos x JOIN escritorios e ON e.despliegue=x.despliegue AND e.pieza=x.pieza LEFT JOIN personas q ON q.id=x.autor
        WHERE e.dueno=?1 AND e.estado NOT IN('papelera','desechando') AND NOT (EXISTS(SELECT 1 FROM despliegues d WHERE d.id=e.despliegue AND d.visible=0)
        OR EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno)) AND (?2 IS NULL OR x.id=?2) ORDER BY x.creado DESC LIMIT 100",
        params![c.persona.id, id],
    )
}
fn visibles(x: &Value) -> Result<Vec<Value>, Error> {
    let mut l = varios(&x["criterios"])?;
    l.retain(|y| y["oculto"] != true);
    Ok(l)
}

pub(super) fn mios(c: &mut Contexto<'_>) -> Res<Cambio> {
    let suyas = filas(
        c.bd,
        "SELECT f.reparto, f.propia, f.publicado, x.titulo, q.nombre de FROM practica_alumnos f JOIN practica_repartos x ON x.id=f.reparto LEFT JOIN personas q ON q.id=x.autor WHERE f.persona=?",
        [c.persona.id],
    )?;
    let por_id = suyas
        .iter()
        .map(|f| (t(f, "reparto"), f))
        .collect::<BTreeMap<_, _>>();
    let mut res: Vec<Value> = vec![];
    for x in suyos(c, None)? {
        let id = t(&x, "id");
        let activo = x["comprobar"] != 0;
        let datos = huecos::datos(c.bd, id, &[c.persona.id])?.remove(&c.persona.id);
        let mut ver = if x["ver_criterios"] != 0 {
            visibles(&x)?
        } else {
            vec![]
        };
        if let Some(v) = &datos {
            ver = huecos::rellenar(&ver, v)?;
        }
        let propia = match por_id.get(id) {
            Some(f) if activo => leido(&f["propia"])?,
            _ => Value::Null,
        };
        let mut criterios = vec![];
        for y in &ver {
            let pasa = &propia["pasa"][t(y, "id")];
            let mut z = solo(y, &["id", "texto", "puntos"]);
            z["pasa"] = pasa.clone();
            // La pista, solo a quien lo ha intentado y no le sale.
            if *pasa == false && !nada(&y["pista"]) {
                z["pista"] = y["pista"].clone();
            }
            criterios.push(z);
        }
        let clave = (id.to_owned(), c.persona.id);
        let mut y = solo(
            &x,
            &[
                "id",
                "titulo",
                "de",
                "enunciado",
                "escritorio",
                "escritorio_estado",
                "creado",
            ],
        );
        y["enunciado"] = con_datos(&y["enunciado"], datos.as_ref());
        junta(
            &mut y,
            json!({"criterios":criterios,"comprobar":activo && !ver.is_empty(),"comprobando":c.aula.practicas.comprobando(&clave),
                "comprobada":propia["cuando"],"aviso":t(&propia, "aviso")}),
        );
        con_guia(c.bd, &mut y, t(&x, "practica"))?;
        // Dos escritorios del mismo reparto: cuenta el último, en el sitio del primero.
        match res.iter_mut().find(|z| z["id"] == y["id"]) {
            Some(z) => *z = y,
            None => res.push(y),
        }
    }
    // La nota publicada se sigue viendo aunque el escritorio ya no esté.
    for f in suyas.iter().filter(|f| !nada(&f["publicado"])) {
        let publicado = leido(&f["publicado"])?;
        match res.iter_mut().find(|z| z["id"] == f["reparto"]) {
            Some(z) => z["publicado"] = publicado,
            None => res.push(json!({"id":f["reparto"],"titulo":f["titulo"],"de":f["de"],"criterios":[],"publicado":publicado})),
        }
    }
    Ok(Cambio::json(StatusCode::OK, json!(res), None))
}

pub(super) fn comprobar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let prohibido = |m: &str| Err(Fallo::Aviso(StatusCode::FORBIDDEN, m.into()));
    if c.bd
        .prepare("SELECT 1 FROM suplencias WHERE huella=?")?
        .exists([c.huella])?
    {
        return prohibido(
            "Estás viendo el portal como otra persona. Vuelve a tu cuenta para hacer esto.",
        );
    }
    let Some(x) = suyos(c, Some(c.camino[1]))?.into_iter().next() else {
        return falta("Esa práctica no existe.");
    };
    // Los ocultos ni se ejecutan: es administrador de su máquina y vería pasar las órdenes.
    let criterios = visibles(&x)?;
    if x["comprobar"] == 0 || criterios.is_empty() {
        return prohibido("Tu docente no ha activado «Comprobar» en esta práctica.");
    }
    let e = Maquina::leer(c.bd, t(&x, "escritorio"))?;
    let Some(e) = e.filter(|e| e.estado == "listo") else {
        return conflicto("Inicia tu escritorio para poder comprobarlo.".into());
    };
    let (id, tope) = (t(&x, "id"), x["por_minuto"].as_u64().unwrap_or(3));
    let criterios = huecos::para(c.bd, id, c.persona.id, criterios)?;
    let clave = (id.to_owned(), c.persona.id);
    c.aula
        .practicas
        .comprobar(clave, tope as usize, e, criterios)?;
    c.bd.execute(
        "INSERT OR IGNORE INTO practica_alumnos(reparto,persona,nombre,usuario,grupo) SELECT ?,id,nombre,usuario,grupo FROM personas WHERE id=?",
        params![id, c.persona.id],
    )?;
    Ok(Cambio::json(StatusCode::ACCEPTED, json!({"ok":true}), None))
}
