//! Taller de averías: se rompe algo en un escritorio Linux, se arregla y se comprueba.
//! No guarda nada: si la avería está puesta lo dice el propio escritorio, y la nota se enseña como propuesta y se olvida.
//! Cada avería lleva cuatro guiones: ver si está puesta, romper, arreglar (la solución, para las pruebas) y limpiar.
//! Corren dentro del escritorio, como administración y sin internet. Solo tocan rutas propias, siempre escritas enteras:
//! si alguna ya existe y no es nuestra, no se toca nada. Romper limpia antes, así que cada intento empieza igual.
use super::*;
use invitado::{Falla, Invitado};
use practicas::comprobaciones::{ejecutar, puntuar, revisar};
use recursos::{Fallo, Res, conflicto, falta, resolver};
use std::{collections::HashSet, sync::atomic::AtomicBool};

/// Códigos con los que acaban los guiones cuando no pueden.
const OCUPADO: i64 = 3;
const FALTAN: i64 = 4;
const OTRA: i64 = 75;
const A_LA_VEZ: usize = 4;

macro_rules! base {
    () => {
        r##"PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin; LC_ALL=C.UTF-8; export PATH LC_ALL; umask 022; cd /
M='Taller de averías de Pupitre'
puesta() { [ -e /var/lib/pupitre-taller/tablon ] || grep -qsF "$M" /etc/systemd/system/tablon.service /etc/tablon.conf /usr/local/bin/tablon; }
turno() { exec 9</etc/systemd/system; flock -w 20 9 || exit 75; }
escucha() { ss -Hltnp 'sport = :8085'; }
limpiar() {
  systemctl unmask tablon; systemctl unmask --runtime tablon; systemctl disable tablon
  systemctl kill -s KILL tablon; systemctl stop tablon
  for p in $(escucha | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u); do [ "$p" -le 1 ] || kill -KILL "$p"; done
  find /etc/systemd /run/systemd -name tablon.service \( -type f -o -type l \) -delete
  rm -rf --one-file-system /etc/systemd/system/tablon.service.d /etc/systemd/system.control/tablon.service.d /run/systemd/system/tablon.service.d /run/systemd/system.control/tablon.service.d
  rm -rf --one-file-system /etc/tablon.conf /usr/local/bin/tablon /srv/tablon /srv/tablon-2024
  rmdir /etc/systemd/system.control /run/systemd/system.control     # «set-property» las crea; solo se van si están vacías
  systemctl daemon-reload; systemctl reset-failed tablon
  rm -f /var/lib/pupitre-taller/tablon; rmdir /var/lib/pupitre-taller
} >/dev/null 2>&1
libre() {
  for x in /etc/systemd/system/tablon.service /etc/systemd/system/tablon.service.d /etc/tablon.conf /usr/local/bin/tablon /srv/tablon /srv/tablon-2024; do [ ! -e "$x" ] && [ ! -L "$x" ] || return 1; done
  [ -z "$(escucha)" ]
}
"##
    };
}

struct Averia {
    id: &'static str,
    titulo: &'static str,
    enunciado: &'static str,
    criterios: fn() -> Value,
    puesta: &'static str,
    romper: &'static str,
    limpiar: &'static str,
}

const AVERIAS: [Averia; 1] = [Averia {
    id: "servicio-parado",
    titulo: "El tablón no se abre",
    enunciado: "El tablón del aula es una página que sirve este mismo escritorio en http://localhost:8085. Ayer funcionaba y hoy no se abre.\nAverigua por qué, arréglalo y déjalo de forma que siga funcionando cuando se reinicie el equipo.\nLo sirve un servicio que se llama «tablon». Abre un terminal: puedes usar sudo.",
    criterios: || {
        json!([
            {"id":"enmarcha","texto":"El servicio está en marcha","puntos":4,"pista":"Pregunta al servicio qué le pasa: systemctl status tablon",
                "comprobacion":{"tipo":"servicio","servicio":"tablon.service","arranque":false}},
            {"id":"responde","texto":"La página del tablón se abre","puntos":4,"pista":"Mira de dónde saca el servicio la carpeta de la página y si esa carpeta existe.",
                "comprobacion":{"tipo":"web","puerto":8085,"camino":"/","contiene":"Tablón del aula"}},
            {"id":"arranque","texto":"Sigue en marcha después de reiniciar el equipo","puntos":2,"pista":"Iniciar un servicio ahora no hace que se inicie solo mañana.",
                "comprobacion":{"tipo":"servicio","servicio":"tablon.service","arranque":true}}
        ])
    },
    puesta: concat!(base!(), r##"puesta || exit 3"##),
    // La causa: la configuración apunta a una carpeta que no existe. El programa lo dice en el registro, y el servicio no se inicia solo.
    romper: concat!(
        base!(),
        r##"turno
for x in systemctl python3 curl ss flock; do command -v $x >/dev/null || exit 4; done; [ -d /run/systemd/system ] || exit 4
if puesta; then limpiar; fi
libre || exit 3
mkdir -p /var/lib/pupitre-taller /srv/tablon && : >/var/lib/pupitre-taller/tablon || exit 1
cat >/srv/tablon/index.html <<'FIN'
<!doctype html>
<html lang="es"><meta charset="utf-8"><title>Tablón del aula</title>
<h1>Tablón del aula</h1>
<p>Si lees esto, el servicio funciona.</p></html>
FIN
cat >/etc/tablon.conf <<FIN
# Tablón del aula. $M.
# Carpeta con la página que se enseña
CARPETA=/srv/tablon-2024
FIN
cat >/usr/local/bin/tablon <<FIN
#!/bin/sh
# $M.
if [ ! -f "\$CARPETA/index.html" ]; then
  echo "No se puede iniciar: no existe \$CARPETA/index.html. La carpeta se elige en /etc/tablon.conf" >&2
  exit 1
fi
exec /usr/bin/python3 -m http.server 8085 --bind 127.0.0.1 --directory "\$CARPETA"
FIN
cat >/etc/systemd/system/tablon.service <<FIN
# $M.
[Unit]
Description=Tablón del aula

[Service]
EnvironmentFile=/etc/tablon.conf
ExecStart=/usr/local/bin/tablon
DynamicUser=yes

[Install]
WantedBy=multi-user.target
FIN
chmod 755 /usr/local/bin/tablon; touch -d @1767225600 /srv/tablon/index.html /srv/tablon /etc/tablon.conf /usr/local/bin/tablon /etc/systemd/system/tablon.service
systemctl daemon-reload && systemctl start tablon
n=0; until systemctl is-failed -q tablon; do n=$((n + 1)); [ $n -lt 50 ] || exit 5; sleep .1; done"##
    ),
    // Si no está puesta no se borra nada: lo que haya con esos nombres es de otra persona.
    limpiar: concat!(
        base!(),
        r##"turno; puesta || exit 0; limpiar; ! puesta && libre || exit 5"##
    ),
}];

/// Los escritorios con algo en marcha y los turnos: un escritorio lento no deja sin hilos al portal.
#[derive(Clone)]
pub(super) struct Taller {
    ocupados: Arc<Mutex<HashSet<String>>>,
    turnos: Arc<tokio::sync::Semaphore>,
}
impl Default for Taller {
    fn default() -> Self {
        Self {
            ocupados: Default::default(),
            turnos: Arc::new(tokio::sync::Semaphore::new(A_LA_VEZ)),
        }
    }
}
/// En cada escritorio, una cosa cada vez: comprobar a mitad de reiniciar no diría nada.
struct Ocupado(Taller, String);
impl Drop for Ocupado {
    fn drop(&mut self) {
        if let Ok(mut l) = self.0.ocupados.lock() {
            l.remove(&self.1);
        }
    }
}
impl Taller {
    fn ocupar(&self, id: &str) -> Result<Option<Ocupado>, Error> {
        let mut l = self.ocupados.lock().map_err(|_| "Fallo en el taller.")?;
        Ok(l.insert(id.into())
            .then(|| Ocupado(self.clone(), id.into())))
    }
}

#[derive(Clone, Copy, PartialEq)]
pub(super) enum Orden {
    Ver,
    Empezar,
    Comprobar,
    Quitar,
}

pub(super) fn peticion(m: &Method, camino: &[&str]) -> Option<Orden> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["taller", a, id]) if !a.is_empty() && !id.is_empty() => {
            Orden::Ver
        }
        (&Method::POST, ["taller", a, id, "empezar"]) if !a.is_empty() && !id.is_empty() => {
            Orden::Empezar
        }
        (&Method::POST, ["taller", a, id, "comprobar"]) if !a.is_empty() && !id.is_empty() => {
            Orden::Comprobar
        }
        (&Method::DELETE, ["taller", a, id]) if !a.is_empty() && !id.is_empty() => Orden::Quitar,
        _ => return None,
    })
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if matches!((m, camino), (&Method::GET | &Method::HEAD, ["taller"])) {
        return Some(Ruta::nueva(Rol::Alumno, lista));
    }
    peticion(m, camino).map(|_| Ruta::nueva(Rol::Alumno, |_| Err("Se atiende aparte.".into())))
}

fn lista(_: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let l: Vec<Value> = AVERIAS
        .iter()
        .map(|a| {
            let criterios = (a.criterios)();
            let criterios: Vec<Value> = criterios
                .as_array()
                .into_iter()
                .flatten()
                .map(|c| json!({"id":c["id"],"texto":c["texto"],"puntos":c["puntos"]}))
                .collect();
            json!({"id":a.id,"titulo":a.titulo,"enunciado":a.enunciado,"criterios":criterios})
        })
        .collect();
    Ok(Cambio::json(StatusCode::OK, json!({"averias":l}), None))
}

/// La avería y el escritorio de la petición, si esa persona puede y está en marcha.
struct Sitio {
    averia: &'static Averia,
    id: String,
    nombre: String,
    uuid: String,
}

fn sitio(c: &Contexto<'_>, orden: Orden) -> Res<Sitio> {
    let (que, id) = (c.camino[1], c.camino[2]);
    let accion = match orden {
        Orden::Ver => "ver",
        Orden::Comprobar => "comprobar",
        Orden::Empezar | Orden::Quitar => "cambiar",
    };
    let e = escritorios::suyo(c, id, accion)?.map_err(Fallo::Hecho)?;
    let Some(averia) = AVERIAS.iter().find(|a| a.id == que) else {
        return falta("Esa avería no existe.");
    };
    let (so, edita, uuid): (String, String, String) = c.bd.query_row(
        "SELECT coalesce(so,''),coalesce(edita,''),uuid FROM escritorios WHERE id=?",
        [id],
        |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
    )?;
    if so.starts_with("win") {
        return conflicto("Esta avería es para escritorios con Linux.".into());
    }
    if !edita.is_empty() {
        return conflicto(
            "Con este escritorio se cambia una plantilla. Usa otro: la avería acabaría en los de todos."
                .into(),
        );
    }
    if e.estado != "listo" {
        return conflicto("Inicia el escritorio y espera a que esté listo.".into());
    }
    Ok(Sitio {
        averia,
        id: id.into(),
        nombre: e.nombre,
        uuid,
    })
}

/// Lo que se contesta cuando el taller no puede.
enum No {
    Dice(&'static str),
    Falla(Falla),
}
impl From<Falla> for No {
    fn from(f: Falla) -> Self {
        Self::Falla(f)
    }
}

/// Va por la entrada: en los argumentos quedaría en el diario de la máquina, con la causa de la avería a la vista.
fn guion(inv: &mut Invitado<'_>, texto: &str) -> Result<i64, Falla> {
    match inv.sh_con_tope(texto, &[], 60, 60)? {
        Ok((codigo, _)) => Ok(codigo),
        Err(_) => Err(Falla::Mudo("El escritorio no responde.")),
    }
}

fn puesta(inv: &mut Invitado<'_>, a: &Averia) -> Result<bool, No> {
    match guion(inv, a.puesta)? {
        0 => Ok(true),
        OCUPADO => Ok(false),
        _ => Err(No::Dice("No se ha podido mirar cómo está el escritorio.")),
    }
}

fn limpiar(inv: &mut Invitado<'_>, a: &Averia) -> Result<(), No> {
    if guion(inv, a.limpiar)? != 0 {
        return Err(No::Dice(
            "No se ha podido quitar todo. Para dejar el escritorio como nuevo, restáuralo desde su plantilla: se pierde lo que haya dentro.",
        ));
    }
    Ok(())
}

fn criterios(a: &Averia) -> Result<Vec<Value>, No> {
    revisar(&(a.criterios)())
        .map_err(|_| No::Falla(Falla::Interno("Una avería está mal escrita.".into())))
}

impl PortalSolo {
    /// El escritorio de esa máquina, por su agente.
    fn invitado<'a>(&self, uuid: &str, sigue: &'a AtomicBool) -> Result<Invitado<'a>, Falla> {
        Ok(Invitado::nuevo(self.puente.agente(uuid)?, false, sigue))
    }

    /// Pone la avería, siempre desde cero, y comprueba que de verdad está rota. Si no lo está, la quita.
    fn romper(&self, x: &Sitio) -> Result<(), No> {
        let sigue = AtomicBool::new(false);
        let mut inv = self.invitado(&x.uuid, &sigue)?;
        let codigo = guion(&mut inv, x.averia.romper)?;
        match codigo {
            OCUPADO => {
                return Err(No::Dice(
                    "Este escritorio ya tiene archivos o un programa donde va la avería. No se ha tocado nada. Usa otro escritorio.",
                ));
            }
            FALTAN => {
                return Err(No::Dice(
                    "A este escritorio le faltan programas para esta avería. Usa uno de la plantilla de Pupitre.",
                ));
            }
            OTRA => {
                return Err(No::Dice(
                    "El escritorio está ocupado con otra avería. Espera un momento.",
                ));
            }
            _ => (),
        }
        let criterios = criterios(x.averia)?;
        if codigo != 0
            || ejecutar(|| self.invitado(&x.uuid, &sigue), &criterios)
                .iter()
                .any(|r| r["pasa"] != false)
        {
            limpiar(&mut inv, x.averia)?;
            return Err(No::Dice(
                "La avería no ha quedado bien puesta y se ha quitado. Vuelve a intentarlo o usa otro escritorio.",
            ));
        }
        Ok(())
    }

    /// No cambia nada en el escritorio. La nota es solo una propuesta.
    fn mirar(&self, x: &Sitio) -> Result<Value, No> {
        let sigue = AtomicBool::new(false);
        let mut inv = self.invitado(&x.uuid, &sigue)?;
        if !puesta(&mut inv, x.averia)? {
            return Err(No::Dice("Esa avería no está puesta en este escritorio."));
        }
        let criterios = criterios(x.averia)?;
        let l = ejecutar(|| self.invitado(&x.uuid, &sigue), &criterios);
        let mut res = puntuar(&criterios, &l);
        res["arreglada"] = l.iter().all(|r| r["pasa"] == true).into();
        res["criterios"] = criterios
            .iter()
            .map(|c| {
                let r = l.iter().find(|r| r["id"] == c["id"]);
                let pasa = r.map_or(&Value::Null, |r| &r["pasa"]);
                let mut y = json!({"id":c["id"],"texto":c["texto"],"pasa":pasa,"dice":r.map_or(&Value::Null,|r|&r["dice"])});
                if pasa != true {
                    y["pista"] = c["pista"].clone();
                }
                y
            })
            .collect();
        Ok(res)
    }

    fn hacer(&self, orden: Orden, x: &Sitio) -> Result<Value, No> {
        let sigue = AtomicBool::new(false);
        Ok(match orden {
            Orden::Ver => {
                let mut inv = self.invitado(&x.uuid, &sigue)?;
                json!({"puesta":puesta(&mut inv, x.averia)?})
            }
            Orden::Empezar => {
                self.romper(x)?;
                json!({"puesta":true})
            }
            Orden::Comprobar => self.mirar(x)?,
            Orden::Quitar => {
                limpiar(&mut self.invitado(&x.uuid, &sigue)?, x.averia)?;
                json!({"puesta":false})
            }
        })
    }

    /// Mira el permiso con la base cogida, habla con el escritorio sin ella y apunta después lo que se ha cambiado.
    pub(in crate::solo) fn atender_taller(
        self: &Arc<Self>,
        q: &Quien,
        personal: bool,
        orden: Orden,
    ) -> Result<Respuesta, Error> {
        let mut x = None;
        let mut persona = 0;
        let r = self.estado()?.operar(
            self,
            q,
            (Rol::Alumno, personal),
            Some(json!({})),
            &[],
            |c| {
                persona = c.persona.id;
                resolver((|| {
                    x = Some(sitio(c, orden)?);
                    Ok(Cambio::json(StatusCode::OK, json!({}), None))
                })())
            },
        )?;
        let Some(x) = x.filter(|_| r.status().is_success()) else {
            return Ok(r);
        };
        let Some(_suyo) = self.taller.ocupar(&x.id)? else {
            return Ok(error(
                StatusCode::CONFLICT,
                "Ya se está haciendo algo en ese escritorio. Espera un momento.",
            ));
        };
        let turnos = self.taller.turnos.clone();
        let _turno = tokio::runtime::Handle::current().block_on(turnos.acquire_owned())?;
        let res = match self.hacer(orden, &x) {
            Ok(res) => res,
            Err(No::Dice(m)) => return Ok(error(StatusCode::CONFLICT, m)),
            Err(No::Falla(Falla::Mudo(m))) => return Ok(error(StatusCode::CONFLICT, m)),
            Err(No::Falla(Falla::Problema(m))) => return Ok(error(StatusCode::CONFLICT, &m)),
            Err(No::Falla(Falla::Cancelado)) => {
                return Ok(error(StatusCode::CONFLICT, "Se ha cancelado."));
            }
            Err(No::Falla(Falla::Interno(e))) => return Err(e),
        };
        let que = match orden {
            Orden::Empezar => Some("Pone"),
            Orden::Quitar => Some("Quita"),
            Orden::Ver | Orden::Comprobar => None,
        };
        if let Some(que) = que {
            let de = if orden == Orden::Empezar { "en" } else { "de" };
            let m = format!("{que} la avería «{}» {de} «{}»", x.averia.titulo, x.nombre);
            let mut e = self.estado()?;
            e.bd.a_la_vez(|bd| apuntar(bd, segundos()?, &q.huella, persona, &m))?;
        }
        Ok(sesion::json_respuesta(StatusCode::OK, res))
    }
}
