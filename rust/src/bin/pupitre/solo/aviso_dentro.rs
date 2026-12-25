//! El aviso de apagado dentro del propio escritorio: quien entra por SPICE, por Escritorio remoto o a pantalla completa no ve el portal.
//! Lo que ya se ha dicho solo se guarda en memoria: tras reiniciar el portal, como mucho se repite un aviso.
use super::*;
use chrono::{DateTime, Local};
use rusqlite::OptionalExtension;
use std::{
    collections::{BTreeMap, HashMap},
    sync::{Arc, atomic::AtomicBool},
};
use tokio::sync::Semaphore;

/// Cuánto antes se avisa. La web ya enseña la hora entre 5 y 15 minutos antes: el primer aviso llega cuando ella la sabe.
const AVISOS: [f64; 2] = [600., 120.];
/// Con cuántos escritorios se habla a la vez.
const A_LA_VEZ: usize = 6;
/// Si la hora se atrasa más de esto, se vuelve a avisar.
const APLAZADO: f64 = 30.;

/// Las notificaciones van a la sesión de cada persona, como ella. Si ninguna la recoge, a los terminales.
const LINUX: &str = r#"n=0
for b in /run/user/*/bus; do
  i=${b%/bus}; i=${i##*/}
  [ "$i" -ge 1000 ] 2>/dev/null && u=$(id -nu "$i") || continue
  timeout 5 runuser -u "$u" -- env DBUS_SESSION_BUS_ADDRESS="unix:path=$b" notify-send -u critical -a Pupitre -- "$1" "$2" </dev/null >/dev/null 2>&1 && n=1
done
[ $n = 1 ] || printf '%s\n%s\n' "$1" "$2" | timeout 5 wall"#;
/// `msg.exe` no viene en las ediciones Home: en ellas no se avisa.
const WINDOWS: &str = r#"$m="$env:SystemRoot\System32\msg.exe";if(-not(Test-Path $m)){exit 3}
& $m '*' /TIME:600 $a[0];exit $LASTEXITCODE"#;

/// Un escritorio que se va a parar.
struct Previsto {
    id: String,
    uuid: String,
    windows: bool,
    alumno: bool,
    encendido: Option<f64>,
    fin: f64,
    por: &'static str,
    /// El botón del portal con el que puede seguir quien es su dueño, si lo hay.
    boton: Option<String>,
}
/// Lo último que se le ha dicho a cada escritorio.
struct Dado {
    fin: f64,
    encendido: Option<f64>,
    nivel: usize,
}
#[derive(Default)]
struct Dados(BTreeMap<String, Dado>);

/// Cuántos de los avisos tocan ya.
fn nivel(queda: f64) -> usize {
    AVISOS.iter().filter(|a| queda <= **a).count()
}

impl Dados {
    /// Los que aún no saben lo que les toca, primero los que se paran antes.
    fn pendientes<'a>(&mut self, l: &'a [Previsto], ahora: f64) -> Vec<&'a Previsto> {
        // Que deje de estar en la lista un momento no borra lo dicho.
        self.0.retain(|_, d| d.fin > ahora - 120.);
        let mut res: Vec<_> = l
            .iter()
            .filter(|x| {
                if self
                    .0
                    .get(&x.id)
                    .is_some_and(|d| d.encendido != x.encendido || x.fin > d.fin + APLAZADO)
                {
                    self.0.remove(&x.id);
                }
                let dicho = self.0.get(&x.id).map_or(0, |d| d.nivel);
                x.fin > ahora && nivel(x.fin - ahora) > dicho
            })
            .collect();
        res.sort_by(|a, b| a.fin.total_cmp(&b.fin));
        res
    }
    fn dado(&mut self, x: &Previsto, ahora: f64) {
        let d = Dado {
            fin: x.fin,
            encendido: x.encendido,
            nivel: nivel(x.fin - ahora),
        };
        self.0.insert(x.id.clone(), d);
    }
}

/// Título y texto. Solo llevan cosas del portal, nada que haya escrito nadie.
fn mensaje(x: &Previsto, ahora: f64) -> (String, String) {
    let minutos = ((x.fin - ahora) / 60.).ceil().max(1.) as u64;
    let hora = DateTime::from_timestamp(x.fin as i64, 0)
        .map(|t| t.with_timezone(&Local).format("%H:%M").to_string())
        .unwrap_or_default();
    let s = if minutos == 1 { "" } else { "s" };
    let titulo = format!("El escritorio se apagará en {minutos} minuto{s}, a las {hora}");
    let texto = match x.por {
        "tiempo" => match &x.boton {
            Some(b) => {
                return (
                    titulo,
                    format!("Es su tiempo máximo. Guarda tu trabajo o pulsa «{b}» en el portal."),
                );
            }
            None if x.alumno => {
                "Es su tiempo máximo. Guarda tu trabajo. Si necesitas más, pídelo a tu docente."
            }
            None => "Es su tiempo máximo. Guarda tu trabajo.",
        },
        "inactividad" => match &x.boton {
            Some(b) => {
                return (
                    titulo,
                    format!(
                        "Desde el portal no se ve que nadie lo use. Guarda tu trabajo o pulsa «{b}» en el portal."
                    ),
                );
            }
            None => "Desde el portal no se ve que nadie lo use. Guarda tu trabajo.",
        },
        "horario" => "Lo para su horario. Guarda tu trabajo.",
        "reserva" => "Termina su reserva. Guarda tu trabajo.",
        "grafica" => "Otra persona tiene reservada la gráfica. Guarda tu trabajo.",
        _ => "Hace falta sitio para una clase con reserva. Guarda tu trabajo.",
    };
    (titulo, texto.into())
}

/// Junta lo que se para por horario, reserva o sitio con lo que se para por tiempo o por falta de uso. En un examen no se avisa:
/// no se para solo, y el examen tiene su propio reloj.
fn previstos(e: &Estado, ahora: f64) -> Result<Vec<Previsto>, Error> {
    let mut fines: HashMap<String, (f64, &'static str)> =
        estado_partes::finales(&e.bd.0, &e.aula, ahora)?
            .into_iter()
            .map(|(id, (fin, por, _))| (id, (fin, por)))
            .collect();
    for (id, fin, tiempo) in e.equipos.previstos(&e.bd.0)? {
        let por = if tiempo { "tiempo" } else { "inactividad" };
        if fines.get(&id).is_none_or(|x| x.0 > fin) {
            fines.insert(id, (fin, por));
        }
    }
    let mut consulta = e.bd.0.prepare(
        "SELECT e.uuid,coalesce(e.so,'') LIKE 'win%',p.rol='alumno',e.encendido,p.id,p.rol,p.categoria FROM escritorios e JOIN personas p ON p.id=e.dueno
        WHERE e.id=? AND e.estado IN('listo','arrancando')
        AND NOT EXISTS(SELECT 1 FROM examen_puestos u WHERE u.escritorio=e.id AND u.fase<>'hecho')",
    )?;
    let mut res = vec![];
    for (id, (fin, por)) in fines {
        let x = consulta
            .query_row([&id], |f| {
                let dueno = (f.get(4)?, f.get::<_, String>(5)?, f.get(6)?);
                Ok((
                    Previsto {
                        id: id.clone(),
                        uuid: f.get(0)?,
                        windows: f.get(1)?,
                        alumno: f.get(2)?,
                        encendido: f.get(3)?,
                        fin,
                        por,
                        boton: None,
                    },
                    dueno,
                ))
            })
            .optional()?;
        let Some((mut x, (persona, rol, categoria))) = x else {
            continue;
        };
        if matches!(por, "tiempo" | "inactividad") {
            let dueno = Persona {
                id: persona,
                rol: serde_json::from_value(json!(rol))?,
                categoria,
            };
            x.boton = equipo::apagado::prorroga::que(
                &e.bd.0,
                &dueno,
                &x.id,
                (fin, por == "tiempo"),
                ahora,
            )?
            .boton();
        }
        res.push(x);
    }
    Ok(res)
}

/// El texto va siempre aparte, como dato. Todo tiene plazo.
fn enviar(
    canal: Box<dyn invitado::Canal>,
    windows: bool,
    titulo: &str,
    texto: &str,
) -> invitado::Res<()> {
    if windows {
        let sigue = AtomicBool::new(false);
        let todo = format!("{titulo}. {texto}");
        invitado::Invitado::nuevo(canal, true, &sigue)
            .powershell(WINDOWS, &[todo], 10.)
            .map(|_| ())
    } else {
        invitado::ejecutar(canal, LINUX, &[titulo, texto], 20.)
    }
}

impl PortalSolo {
    /// Va por su cuenta: un agente que no contesta no retrasa ninguna parada. Con la base cogida solo se mira la lista.
    pub(crate) fn vigilar_aviso_dentro(self: &Arc<Self>) {
        let portal = Arc::downgrade(self);
        let prisa = cfg!(debug_assertions) && std::env::var_os("VDI_PRUEBA_PRISA").is_some();
        let cada = Duration::from_secs(if prisa { 1 } else { 5 });
        tokio::spawn(async move {
            let plazas = Arc::new(Semaphore::new(A_LA_VEZ));
            let mut dados = Dados::default();
            loop {
                tokio::time::sleep(cada).await;
                let Some(p) = portal.upgrade() else { break };
                let hecho = tokio::task::spawn_blocking(move || -> Result<_, Error> {
                    let ahora = segundos()?;
                    let l = previstos(&*p.estado()?, ahora)?;
                    Ok((p, l, ahora))
                })
                .await;
                let Ok(Ok((p, l, ahora))) = hecho else {
                    eprintln!("No se ha podido mirar a quién avisar del apagado.");
                    continue;
                };
                for x in dados.pendientes(&l, ahora) {
                    // Lo que no quepa ahora se mira en la vuelta siguiente.
                    let Ok(plaza) = plazas.clone().try_acquire_owned() else {
                        break;
                    };
                    dados.dado(x, ahora);
                    let (titulo, texto) = mensaje(x, ahora);
                    let (puente, uuid, windows) = (p.puente.clone(), x.uuid.clone(), x.windows);
                    tokio::task::spawn_blocking(move || {
                        let _plaza = plaza;
                        // Si no contesta, se queda sin aviso: la parada no depende de esto.
                        let _ = puente
                            .agente(&uuid)
                            .and_then(|c| enviar(c, windows, &titulo, &texto));
                    });
                }
            }
        });
    }
}

#[cfg(test)]
#[path = "aviso_dentro/pruebas.rs"]
mod pruebas;
