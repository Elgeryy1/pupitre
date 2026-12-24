//! El conmutador en su propio contenedor. El portal cree que lo inicia como siempre: el programa «conmutador» que tiene al lado es
//! este, que solo pasa las líneas por un enchufe. El de verdad sigue en marcha aunque el portal se reinicie.
//! · `conmutador <puerto>`: lo que ejecuta el portal.
//! · `enlace-red servir`: el contenedor de red. Si el conmutador muere, acaba y su política de reinicio lo vuelve a iniciar.
//! · `enlace-red salud`: para la comprobación de salud.
use std::{
    fs,
    io::{self, BufRead, BufReader, Write},
    os::unix::{
        fs::PermissionsExt,
        net::{UnixListener, UnixStream},
    },
    path::{Path, PathBuf},
    process::{ChildStdin, Command, Stdio},
    sync::{Arc, Mutex, MutexGuard, PoisonError},
    thread,
    time::Duration,
};

type Res<T> = Result<T, Box<dyn std::error::Error + Send + Sync>>;

fn enchufe() -> PathBuf {
    std::env::var_os("PUPITRE_RED_ENCHUFE")
        .map_or_else(|| "/run/red/red.sock".into(), PathBuf::from)
}

fn coger<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Lo que dura una conexión del portal. Al cerrarse cualquiera de los dos lados, acaba.
fn portal(puerto: u16) -> Res<()> {
    let s = UnixStream::connect(enchufe())?;
    let mut salida = s.try_clone()?;
    writeln!(salida, "{puerto}")?;
    let entrada = thread::spawn(move || {
        let r = io::copy(&mut io::stdin().lock(), &mut salida);
        let _ = salida.shutdown(std::net::Shutdown::Both);
        r
    });
    // Sin búfer de líneas, la primera (el puerto) se quedaría esperando.
    let mut lineas = BufReader::new(s);
    let mut linea = String::new();
    while lineas.read_line(&mut linea)? > 0 {
        let mut o = io::stdout().lock();
        o.write_all(linea.as_bytes())?;
        o.flush()?;
        linea.clear();
    }
    drop(entrada);
    Ok(())
}

struct Conmutador {
    entrada: ChildStdin,
    puerto: u16,
    pedido: u16,
}
#[derive(Default)]
struct Red {
    conmutador: Option<Conmutador>,
    /// Por dónde se contesta al portal que hay ahora, y cuál es.
    portal: Option<(u64, UnixStream)>,
}
struct Servidor {
    red: Mutex<Red>,
    programa: PathBuf,
    /// El puerto y la última configuración: con esto se recupera la red aunque el portal no esté.
    guardado: PathBuf,
}

impl Servidor {
    /// Inicia el conmutador si no está en ese puerto. Devuelve el puerto que ha cogido de verdad.
    fn iniciar(self: &Arc<Self>, red: &mut Red, pedido: u16) -> Res<u16> {
        if let Some(c) = &red.conmutador
            && (c.puerto == pedido || c.pedido == pedido)
        {
            return Ok(c.puerto);
        }
        // El de antes acaba solo al cerrársele la entrada.
        let viejo = red.conmutador.take().is_some();
        if viejo {
            thread::sleep(Duration::from_millis(300));
        }
        let mut hijo = Command::new(&self.programa)
            .arg(pedido.to_string())
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()?;
        let entrada = hijo.stdin.take().ok_or("Sin entrada.")?;
        let mut salida = BufReader::new(hijo.stdout.take().ok_or("Sin salida.")?);
        let mut linea = String::new();
        salida.read_line(&mut linea)?;
        let puerto = linea
            .trim()
            .strip_prefix(r#"{"puerto":"#)
            .and_then(|x| x.strip_suffix('}'))
            .and_then(|x| x.parse::<u16>().ok())
            .ok_or("El conmutador no ha dicho su puerto.")?;
        red.conmutador = Some(Conmutador {
            entrada,
            puerto,
            pedido,
        });
        let s = self.clone();
        thread::spawn(move || {
            for linea in salida.lines() {
                let Ok(linea) = linea else { break };
                if let Some((_, p)) = &mut coger(&s.red).portal {
                    let _ = writeln!(p, "{linea}");
                }
            }
            let fin = hijo.wait();
            // Si es el que está puesto, se ha muerto solo: fuera todo, para que se vea y se reinicie.
            let red = coger(&s.red);
            if red.conmutador.as_ref().is_some_and(|c| c.puerto == puerto) {
                eprintln!("El conmutador ha terminado ({fin:?}).");
                std::process::exit(1);
            }
        });
        Ok(puerto)
    }

    fn mandar(&self, red: &mut Red, linea: &str) -> Res<()> {
        let c = red.conmutador.as_mut().ok_or("No hay conmutador.")?;
        writeln!(c.entrada, "{linea}")?;
        c.entrada.flush()?;
        if linea.contains("\"redes\"") {
            // Entero o nada.
            let nuevo = self.guardado.with_extension("nuevo");
            fs::write(&nuevo, format!("{}\n{linea}\n", c.puerto))?;
            fs::rename(nuevo, &self.guardado)?;
        }
        Ok(())
    }

    fn recuperar(self: &Arc<Self>) -> Res<()> {
        let Ok(texto) = fs::read_to_string(&self.guardado) else {
            return Ok(());
        };
        let mut lineas = texto.lines();
        let (Some(puerto), Some(configuracion)) =
            (lineas.next().and_then(|p| p.parse().ok()), lineas.next())
        else {
            return Ok(());
        };
        let mut red = coger(&self.red);
        self.iniciar(&mut red, puerto)?;
        self.mandar(&mut red, configuracion)?;
        println!("Red de prácticas recuperada en el puerto {puerto}.");
        Ok(())
    }

    fn atender(self: Arc<Self>, s: UnixStream, turno: u64) -> Res<()> {
        let mut lineas = BufReader::new(s.try_clone()?).lines();
        let Some(primera) = lineas.next() else {
            return Ok(());
        };
        let primera = primera?;
        let mut s = s;
        if primera == "salud" {
            return Ok(writeln!(s, "bien")?);
        }
        let pedido = primera.parse()?;
        {
            let mut red = coger(&self.red);
            let puerto = self.iniciar(&mut red, pedido)?;
            writeln!(s, "{{\"puerto\":{puerto}}}")?;
            // Uno solo: el portal de antes, si queda algo de él, ya no escribe.
            if let Some((_, antes)) = red.portal.replace((turno, s)) {
                let _ = antes.shutdown(std::net::Shutdown::Both);
            }
        }
        for linea in lineas {
            let linea = linea?;
            let mut red = coger(&self.red);
            if red.portal.as_ref().is_none_or(|p| p.0 != turno) {
                break;
            }
            self.mandar(&mut red, &linea)?;
        }
        let mut red = coger(&self.red);
        if red.portal.as_ref().is_some_and(|p| p.0 == turno) {
            red.portal = None;
        }
        Ok(())
    }
}

fn servir(donde: &Path, programa: PathBuf) -> Res<()> {
    let _ = fs::remove_file(donde);
    let oye = UnixListener::bind(donde)?;
    // Solo el grupo que comparte con el portal.
    fs::set_permissions(donde, fs::Permissions::from_mode(0o660))?;
    let s = Arc::new(Servidor {
        red: Mutex::default(),
        programa,
        guardado: donde.with_file_name("ultima"),
    });
    if let Err(e) = s.recuperar() {
        eprintln!("No se ha podido recuperar la red de antes: {e}");
    }
    println!("Red de prácticas en marcha.");
    for (turno, c) in (0..).zip(oye.incoming()) {
        let (c, s) = (c?, s.clone());
        thread::spawn(move || {
            if let Err(e) = s.atender(c, turno) {
                eprintln!("Red de prácticas: {e}");
            }
        });
    }
    Ok(())
}

fn salud(donde: &Path) -> Res<()> {
    let mut s = UnixStream::connect(donde)?;
    s.set_read_timeout(Some(Duration::from_secs(3)))?;
    writeln!(s, "salud")?;
    let mut linea = String::new();
    BufReader::new(s).read_line(&mut linea)?;
    if linea.trim() != "bien" {
        return Err("La red de prácticas no contesta.".into());
    }
    Ok(())
}

fn main() -> Res<()> {
    let orden = std::env::args().nth(1).unwrap_or_default();
    match orden.as_str() {
        "servir" => servir(
            &enchufe(),
            std::env::current_exe()?.with_file_name("conmutador"),
        ),
        "salud" => salud(&enchufe()),
        x => portal(x.parse().map_err(|_| "Uso: enlace-red servir | salud")?),
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;

    /// Un conmutador de mentira: dice su puerto y repite lo que le llega.
    fn mentira(carpeta: &Path) -> Res<PathBuf> {
        let ruta = carpeta.join("mentira");
        fs::write(
            &ruta,
            "#!/bin/sh\necho \"{\\\"puerto\\\":$1}\"\nwhile read -r l; do echo \"$l\"; done\n",
        )?;
        fs::set_permissions(&ruta, fs::Permissions::from_mode(0o755))?;
        Ok(ruta)
    }
    fn conectar(donde: &Path, puerto: u16) -> Res<(UnixStream, BufReader<UnixStream>)> {
        for _ in 0..200 {
            if let Ok(mut s) = UnixStream::connect(donde) {
                s.set_read_timeout(Some(Duration::from_secs(5)))?;
                writeln!(s, "{puerto}")?;
                let mut l = BufReader::new(s.try_clone()?);
                assert_eq!(linea(&mut l)?, format!("{{\"puerto\":{puerto}}}"));
                return Ok((s, l));
            }
            thread::sleep(Duration::from_millis(10));
        }
        Err("No escucha.".into())
    }
    fn linea(l: &mut BufReader<UnixStream>) -> Res<String> {
        let mut s = String::new();
        l.read_line(&mut s)?;
        Ok(s.trim().into())
    }

    #[test]
    fn el_conmutador_sobrevive_al_portal_y_se_recupera() -> Res<()> {
        let t = tempfile::tempdir()?;
        let (donde, programa) = (t.path().join("red.sock"), mentira(t.path())?);
        let (d, p) = (donde.clone(), programa.clone());
        thread::spawn(move || servir(&d, p));
        let (mut s, mut l) = conectar(&donde, 4000)?;
        salud(&donde)?;
        assert_eq!(donde.metadata()?.permissions().mode() & 0o777, 0o660);
        let orden = r#"{"redes":[],"tarjetas":[]}"#;
        writeln!(s, "{orden}")?;
        assert_eq!(linea(&mut l)?, orden);
        // Otro portal: el mismo conmutador sigue, y el de antes se queda fuera.
        let (mut s2, mut l2) = conectar(&donde, 4000)?;
        assert_eq!(linea(&mut l)?, "");
        writeln!(s2, r#"{{"cuenta":1}}"#)?;
        assert_eq!(linea(&mut l2)?, r#"{"cuenta":1}"#);
        assert_eq!(
            fs::read_to_string(t.path().join("ultima"))?,
            format!("4000\n{orden}\n")
        );
        // Otro servidor de red sobre los mismos datos vuelve a ponerlo sin que nadie se lo pida.
        let s3 = Arc::new(Servidor {
            red: Mutex::default(),
            programa,
            guardado: t.path().join("ultima"),
        });
        s3.recuperar()?;
        assert_eq!(
            coger(&s3.red).conmutador.as_ref().map(|c| c.puerto),
            Some(4000)
        );
        // Que no acabe el proceso de las pruebas al cerrarse el de mentira.
        std::mem::forget(s3);
        Ok(())
    }
}
