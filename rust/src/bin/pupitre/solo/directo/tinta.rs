//! Tinta encima: trazos que quien enseña una pantalla dibuja sobre ella. Viven en memoria, por escritorio,
//! y se borran cuando su autor deja de enseñarla. Cada punto va de 0 a `ESCALA` sobre el ancho y el alto de la imagen.
use super::*;
use std::sync::MutexGuard;

const ESCALA: u64 = 10_000;
const COLORES: u64 = 4;
const GROSORES: u64 = 2;
const POR_MENSAJE: usize = 128;
const POR_TRAZO: usize = 2_000;
const TRAZOS: usize = 300;
const PUNTOS: usize = 20_000;
/// Mensajes que admite cada pantalla en un segundo.
const POR_SEGUNDO: u32 = 30;

struct Trazo {
    autor: i64,
    n: u32,
    color: u8,
    grosor: u8,
    /// x, y, x, y…
    puntos: Vec<u16>,
}

impl Trazo {
    fn json(&self, desde: usize) -> Value {
        json!({"c":self.color,"g":self.grosor,"p":&self.puntos[desde..]})
    }
}

#[derive(Default)]
struct Hoja {
    /// Cambia al quitar algo: quien mira vuelve a empezar.
    epoca: u64,
    trazos: Vec<Trazo>,
    ventana: Option<Instant>,
    mensajes: u32,
}

#[cfg_attr(test, derive(Debug, PartialEq))]
enum Orden {
    Trazo {
        n: u32,
        color: u8,
        grosor: u8,
        puntos: Vec<u16>,
    },
    Deshacer,
    Borrar,
}

impl Orden {
    fn leer(d: &Value) -> Option<Self> {
        let menor = |k: &str, tope: u64| d[k].as_u64().filter(|n| *n < tope);
        match d["que"].as_str()? {
            "deshacer" => Some(Self::Deshacer),
            "borrar" => Some(Self::Borrar),
            "trazo" => {
                let l = d["puntos"].as_array()?;
                if l.is_empty() || l.len() > 2 * POR_MENSAJE || l.len() % 2 != 0 {
                    return None;
                }
                Some(Self::Trazo {
                    n: menor("n", 1 << 32)? as u32,
                    color: menor("color", COLORES)? as u8,
                    grosor: menor("grosor", GROSORES)? as u8,
                    puntos: l
                        .iter()
                        .map(|v| v.as_u64().filter(|n| *n <= ESCALA).map(|n| n as u16))
                        .collect::<Option<_>>()?,
                })
            }
            _ => None,
        }
    }
}

impl Hoja {
    /// Si queda algo distinto. El fallo es lo que se le contesta a quien dibuja.
    fn aplicar(
        &mut self,
        autor: i64,
        orden: Orden,
        ahora: Instant,
    ) -> Result<bool, (StatusCode, &'static str)> {
        if self
            .ventana
            .is_none_or(|v| ahora.saturating_duration_since(v) >= Duration::from_secs(1))
        {
            (self.ventana, self.mensajes) = (Some(ahora), 0);
        }
        if self.mensajes >= POR_SEGUNDO {
            return Err((
                StatusCode::TOO_MANY_REQUESTS,
                "Estás dibujando demasiado deprisa.",
            ));
        }
        self.mensajes += 1;
        let lleno = Err((
            StatusCode::CONFLICT,
            "No cabe más tinta. Borra algo para seguir.",
        ));
        match orden {
            Orden::Trazo {
                n,
                color,
                grosor,
                puntos,
            } => {
                let total: usize = self.trazos.iter().map(|t| t.puntos.len()).sum();
                if total + puntos.len() > 2 * PUNTOS {
                    return lleno;
                }
                // Solo se alarga el último de cada autor.
                match self.trazos.iter_mut().rev().find(|t| t.autor == autor) {
                    Some(t) if t.n == n => {
                        if t.puntos.len() + puntos.len() > 2 * POR_TRAZO {
                            return lleno;
                        }
                        t.puntos.extend(puntos);
                    }
                    _ => {
                        if self.trazos.len() >= TRAZOS {
                            return lleno;
                        }
                        self.trazos.push(Trazo {
                            autor,
                            n,
                            color,
                            grosor,
                            puntos,
                        });
                    }
                }
            }
            Orden::Deshacer => {
                let Some(i) = self.trazos.iter().rposition(|t| t.autor == autor) else {
                    return Ok(false);
                };
                self.trazos.remove(i);
                self.epoca += 1;
            }
            Orden::Borrar => return Ok(self.quitar(|t| t.autor == autor)),
        }
        Ok(true)
    }

    fn quitar(&mut self, sobra: impl Fn(&Trazo) -> bool) -> bool {
        let antes = self.trazos.len();
        self.trazos.retain(|t| !sobra(t));
        let cambia = self.trazos.len() != antes;
        self.epoca += u64::from(cambia);
        cambia
    }

    /// Lo que le falta a quien ya tiene `sabe`, o nada.
    fn novedad(&self, sabe: &mut Sabe) -> Option<Value> {
        let limpia = sabe.epoca != self.epoca;
        if limpia {
            *sabe = Sabe {
                epoca: self.epoca,
                puntos: Vec::new(),
            };
        }
        sabe.puntos.resize(self.trazos.len(), 0);
        let mut nuevo = vec![];
        for (i, (t, ya)) in self.trazos.iter().zip(&mut sabe.puntos).enumerate() {
            if t.puntos.len() > *ya {
                let mut x = t.json(*ya);
                x["i"] = i.into();
                nuevo.push(x);
                *ya = t.puntos.len();
            }
        }
        (limpia || !nuevo.is_empty()).then(|| json!({"tinta":nuevo,"limpia":limpia}))
    }
}

#[derive(Default)]
struct Sabe {
    epoca: u64,
    puntos: Vec<usize>,
}

/// Las hojas de todos los escritorios. Todas las copias del aula comparten la misma.
#[derive(Default)]
pub struct Tinta(Mutex<HashMap<String, watch::Sender<Hoja>>>);

impl Tinta {
    fn hojas(&self) -> MutexGuard<'_, HashMap<String, watch::Sender<Hoja>>> {
        self.0
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    /// Para una conexión que ve ese escritorio. Empieza con todo lo que ya haya dibujado.
    pub(super) fn ver(&self, id: &str) -> Lienzo {
        let mut llega = self.hojas().entry(id.to_owned()).or_default().subscribe();
        llega.mark_changed();
        Lienzo {
            llega,
            sabe: Sabe::default(),
        }
    }

    /// Quita lo de quien ya no enseña ese escritorio.
    pub(super) fn podar(&self, muestras: &[Muestra]) {
        self.hojas().retain(|id, hoja| {
            hoja.send_if_modified(|h| {
                h.quitar(|t| {
                    !muestras
                        .iter()
                        .any(|m| m.escritorio == *id && m.puesto.persona == t.autor)
                })
            });
            hoja.receiver_count() > 0 || !hoja.borrow().trazos.is_empty()
        });
    }

    fn aplicar(&self, id: &str, autor: i64, orden: Orden) -> Res<()> {
        let mut res = Ok(());
        self.hojas()
            .entry(id.to_owned())
            .or_default()
            .send_if_modified(|h| match h.aplicar(autor, orden, Instant::now()) {
                Ok(cambia) => cambia,
                Err((estado, texto)) => {
                    res = Err(Fallo::Aviso(estado, texto.into()));
                    false
                }
            });
        res
    }

    fn de(&self, id: &str, autor: i64) -> Vec<Value> {
        self.hojas().get(id).map_or_else(Vec::new, |hoja| {
            let h = hoja.borrow();
            let suyos = h.trazos.iter().filter(|t| t.autor == autor);
            suyos.map(|t| t.json(0)).collect()
        })
    }
}

pub(super) struct Lienzo {
    llega: watch::Receiver<Hoja>,
    sabe: Sabe,
}

impl Lienzo {
    /// El mensaje pendiente de enviar.
    pub(super) fn novedad(&mut self) -> Option<String> {
        if !self.llega.has_changed().unwrap_or(false) {
            return None;
        }
        let dato = self.llega.borrow_and_update().novedad(&mut self.sabe);
        dato.map(|d| d.to_string())
    }

    /// Espera a que haya algo nuevo, sin darlo por leído.
    pub(super) async fn cambio(&mut self) {
        if self.llega.changed().await.is_err() {
            std::future::pending::<()>().await;
        }
        self.llega.mark_changed();
    }
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["escritorios", _, "tinta"]) => {
            Ruta::nueva(Rol::Docente, |c| resolver(ver(c)))
        }
        (&Method::POST, ["escritorios", _, "tinta"]) => {
            Ruta::nueva(Rol::Docente, |c| resolver(dibujar(c)))
        }
        _ => return None,
    })
}

/// Solo dibuja quien está enseñando ese escritorio.
fn emite(c: &Contexto<'_>, id: &str) -> bool {
    let yo = c.persona.id;
    let l = &c.aula.muestras;
    l.iter()
        .any(|m| m.escritorio == id && m.puesto.persona == yo)
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = puede(c, c.camino[1], false)?.id;
    let dibuja = emite(c, &id);
    let trazos = c.aula.tinta.de(&id, c.persona.id);
    let dato = json!({"dibuja":dibuja,"trazos":trazos});
    Ok(Cambio::json(StatusCode::OK, dato, None))
}

fn dibujar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let id = puede(c, c.camino[1], false)?.id;
    if !emite(c, &id) {
        return Err(Fallo::Aviso(
            StatusCode::NOT_FOUND,
            "No estás enseñando esa pantalla.".into(),
        ));
    }
    let Some(orden) = Orden::leer(c.datos) else {
        return Err(Fallo::Aviso(
            StatusCode::BAD_REQUEST,
            "Ese trazo no vale.".into(),
        ));
    };
    c.aula.visto(c.persona.id);
    c.aula.tinta.aplicar(&id, c.persona.id, orden)?;
    hecho(None)
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn trazo(n: u32, puntos: usize) -> Orden {
        Orden::Trazo {
            n,
            color: 0,
            grosor: 0,
            puntos: vec![5; 2 * puntos],
        }
    }

    /// Cada orden en un segundo distinto, para que no cuente la frecuencia.
    fn pone(h: &mut Hoja, autor: i64, orden: Orden, t: &mut Instant) -> Result<bool, StatusCode> {
        *t += Duration::from_secs(1);
        h.aplicar(autor, orden, *t).map_err(|e| e.0)
    }

    #[test]
    fn solo_entran_trazos_bien_formados() {
        let bueno =
            json!({"que":"trazo","n":1,"color":3,"grosor":1,"puntos":[0,0,10000,10000],"mas":1});
        assert!(Orden::leer(&bueno).is_some());
        assert_eq!(Orden::leer(&json!({"que":"borrar"})), Some(Orden::Borrar));
        for (k, v) in [
            ("que", json!("otra")),
            ("que", json!(null)),
            ("n", json!(-1)),
            ("n", json!(1u64 << 32)),
            ("color", json!(4)),
            ("color", json!("0")),
            ("grosor", json!(2)),
            ("puntos", json!([])),
            ("puntos", json!([1])),
            ("puntos", json!([1, 10001])),
            ("puntos", json!([1, 2.5])),
            ("puntos", json!([1, -2])),
            ("puntos", json!("1,2")),
            ("puntos", json!(vec![1; 2 * POR_MENSAJE + 2])),
        ] {
            let mut malo = bueno.clone();
            malo[k] = v;
            assert_eq!(Orden::leer(&malo), None, "{malo}");
        }
    }

    #[test]
    fn topes_de_tinta_y_de_frecuencia() {
        let (mut h, mut t) = (Hoja::default(), Instant::now());
        for _ in 0..POR_TRAZO / POR_MENSAJE {
            assert_eq!(pone(&mut h, 1, trazo(1, POR_MENSAJE), &mut t), Ok(true));
        }
        let resto = POR_TRAZO % POR_MENSAJE;
        assert_eq!(pone(&mut h, 1, trazo(1, resto), &mut t), Ok(true));
        let lleno = Err(StatusCode::CONFLICT);
        assert_eq!(pone(&mut h, 1, trazo(1, 1), &mut t), lleno);
        for n in 2..=(PUNTOS / POR_TRAZO) as u32 {
            assert_eq!(pone(&mut h, 1, trazo(n, POR_TRAZO), &mut t), Ok(true));
        }
        assert_eq!(pone(&mut h, 1, trazo(99, 1), &mut t), lleno);
        assert_eq!(pone(&mut h, 1, Orden::Borrar, &mut t), Ok(true));
        for n in 0..TRAZOS as u32 {
            assert_eq!(pone(&mut h, 1, trazo(n, 1), &mut t), Ok(true));
        }
        assert_eq!(pone(&mut h, 1, trazo(999, 1), &mut t), lleno);
        for _ in 0..POR_SEGUNDO {
            assert!(
                h.aplicar(1, Orden::Deshacer, t + Duration::from_secs(5))
                    .is_ok()
            );
        }
        let deprisa = h.aplicar(1, Orden::Deshacer, t + Duration::from_millis(5999));
        assert_eq!(deprisa.map_err(|e| e.0), Err(StatusCode::TOO_MANY_REQUESTS));
        assert!(
            h.aplicar(1, Orden::Deshacer, t + Duration::from_secs(6))
                .is_ok()
        );
    }

    #[test]
    fn cada_cual_recibe_lo_que_le_falta() {
        let (mut h, mut t) = (Hoja::default(), Instant::now());
        let (mut pronto, mut tarde) = (Sabe::default(), Sabe::default());
        assert_eq!(h.novedad(&mut pronto), None);
        assert_eq!(pone(&mut h, 1, trazo(7, 1), &mut t), Ok(true));
        let n = h.novedad(&mut pronto);
        assert_eq!(
            n,
            Some(json!({"tinta":[{"i":0,"c":0,"g":0,"p":[5,5]}],"limpia":false}))
        );
        assert_eq!(pone(&mut h, 2, trazo(7, 1), &mut t), Ok(true));
        assert_eq!(pone(&mut h, 1, trazo(7, 1), &mut t), Ok(true));
        let n = h.novedad(&mut pronto).unwrap();
        assert_eq!(
            (&n["tinta"][0]["i"], &n["tinta"][0]["p"]),
            (&json!(0), &json!([5, 5]))
        );
        assert_eq!(n["tinta"][1]["i"], 1);
        assert_eq!(
            h.novedad(&mut tarde).unwrap()["tinta"][0]["p"],
            json!([5, 5, 5, 5])
        );
        // Deshacer quita solo lo propio.
        assert_eq!(pone(&mut h, 1, Orden::Deshacer, &mut t), Ok(true));
        assert_eq!(pone(&mut h, 1, Orden::Deshacer, &mut t), Ok(false));
        let n = h.novedad(&mut pronto).unwrap();
        assert_eq!(
            (&n["limpia"], n["tinta"].as_array().unwrap().len()),
            (&json!(true), 1)
        );
        assert_eq!(pone(&mut h, 2, Orden::Borrar, &mut t), Ok(true));
        assert_eq!(
            h.novedad(&mut pronto),
            Some(json!({"tinta":[],"limpia":true}))
        );
    }
}
