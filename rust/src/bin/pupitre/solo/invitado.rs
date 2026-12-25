//! Archivos entre el portal y los escritorios, por el agente de QEMU. Todo lo que contesta el escritorio es hostil:
//! su dueño es administrador ahí dentro y puede cambiar el agente. Nada de lo que diga decide una ruta en el servidor.
use super::{Error, tareas};
use base64ct::{Base64, Encoding};
use serde::{Deserialize, de::DeserializeOwned, de::IgnoredAny};
use serde_json::{Value, json};
use std::{
    collections::{BTreeSet, HashSet},
    fmt::Write as _,
    fs::File,
    io::{ErrorKind, Read, Write},
    os::unix::net::UnixStream,
    path::{Path, PathBuf},
    sync::{
        OnceLock,
        atomic::{AtomicBool, Ordering::Relaxed},
    },
    time::{Duration, Instant},
};

const ESCRIBE: u64 = 48 << 10; // con órdenes de más de 64 KB el agente se llega a quedar mudo
const LEE: usize = 128 << 10;
pub(super) const MAX_ENTREGA: u64 = 200 << 20;
const MAX_RECOGER: usize = 500;
const MAX_LISTA: usize = 500_000;
/// Una respuesta más larga no es de ninguna de estas órdenes.
pub(crate) const MAX_RESPUESTA: usize = 8 << 20;
const PESA: &str = "Pesa más de 200 MB.";
const NO_CABE: &str = "No cabe en el disco del escritorio.";

/// Un plazo en segundos.
pub(super) fn plazo(segundos: f64) -> Duration {
    // Solo al compilar para desarrollo: las pruebas no pueden esperar minutos a que venza cada uno.
    static PRISA: OnceLock<f64> = OnceLock::new();
    let prisa = *PRISA.get_or_init(|| {
        let v = std::env::var("VDI_PRUEBA_PRISA").ok();
        let v = v.filter(|_| cfg!(debug_assertions));
        v.and_then(|v| v.parse().ok())
            .filter(|n| *n >= 1.)
            .unwrap_or(1.)
    });
    Duration::from_secs_f64(segundos / prisa)
}

pub(crate) enum Falla {
    /// El escritorio no contesta: se reintenta. Un problema, no.
    Mudo(&'static str),
    Problema(String),
    /// Ya no hay que copiarlo.
    Cancelado,
    Interno(Error),
}
impl From<std::io::Error> for Falla {
    fn from(e: std::io::Error) -> Self {
        Self::Interno(e.into())
    }
}
pub(crate) type Res<T> = Result<T, Falla>;
fn mudo<T>() -> Res<T> {
    Err(Falla::Mudo("El escritorio no responde."))
}
fn problema<T>(m: impl Into<String>) -> Res<T> {
    Err(Falla::Problema(m.into()))
}

/// El camino hasta el agente de una máquina. Con libvirt, virDomainQemuAgentCommand ya empareja cada orden con su respuesta.
pub(crate) trait Canal: Send {
    /// Envía una orden y espera su respuesta, sin interpretarla. Si falla, se puede volver a intentar con otra.
    fn pedir(&mut self, orden: &str, hasta: Instant, sigue: &dyn Fn() -> bool) -> Res<Vec<u8>>;
}

/// Un agente que habla por un enchufe del servidor. Solo con el motor simulado.
pub(super) fn enchufe(ruta: PathBuf) -> Box<dyn Canal> {
    Box::new(Enchufe {
        ruta,
        s: None,
        leido: vec![],
    })
}

struct Enchufe {
    ruta: PathBuf,
    /// Nada si aún no se ha abierto o si no se sabe por dónde va la conversación.
    s: Option<UnixStream>,
    leido: Vec<u8>,
}
impl Enchufe {
    /// Lo que se espera de una vez, para poder dejarlo a medias.
    fn rato(hasta: Instant, sigue: &dyn Fn() -> bool) -> Res<Duration> {
        if !sigue() {
            return Err(Falla::Cancelado);
        }
        match hasta.checked_duration_since(Instant::now()) {
            Some(q) if !q.is_zero() => Ok(q.min(Duration::from_millis(200))),
            _ => mudo(),
        }
    }
    fn enviar(
        s: &mut UnixStream,
        mut d: &[u8],
        hasta: Instant,
        sigue: &dyn Fn() -> bool,
    ) -> Res<()> {
        while !d.is_empty() {
            s.set_write_timeout(Some(Self::rato(hasta, sigue)?))?;
            match s.write(d) {
                Ok(n) if n > 0 => d = &d[n..],
                Err(e) if espera(&e) => {}
                _ => return mudo(),
            }
        }
        Ok(())
    }
    fn linea(
        &mut self,
        s: &mut UnixStream,
        hasta: Instant,
        sigue: &dyn Fn() -> bool,
    ) -> Res<Vec<u8>> {
        let (mut visto, mut d) = (0, vec![0; 64 << 10]);
        loop {
            if let Some(n) = self.leido[visto..].iter().position(|b| *b == b'\n') {
                let resto = self.leido.split_off(visto + n + 1);
                return Ok(std::mem::replace(&mut self.leido, resto));
            }
            visto = self.leido.len();
            if visto > MAX_RESPUESTA {
                return mudo();
            }
            s.set_read_timeout(Some(Self::rato(hasta, sigue)?))?;
            match s.read(&mut d) {
                Ok(n) if n > 0 => self.leido.extend(&d[..n]),
                Err(e) if espera(&e) => {}
                _ => return mudo(),
            }
        }
    }
    /// Descarta lo que quede de órdenes anteriores: si no, la siguiente respuesta podría ser de otra.
    fn al_dia(&mut self, s: &mut UnixStream, hasta: Instant, sigue: &dyn Fn() -> bool) -> Res<()> {
        let hasta = hasta.min(Instant::now() + plazo(5.));
        let id = i64::from(rand::random::<u32>());
        let orden = json!({"execute":"guest-sync","arguments":{"id":id}});
        Self::enviar(s, format!("{orden}\n").as_bytes(), hasta, sigue)?;
        for _ in 0..100 {
            let l = self.linea(s, hasta, sigue)?;
            if serde_json::from_slice::<Sobre<i64>>(&l).is_ok_and(|x| x.vuelve == Some(id)) {
                return Ok(());
            }
        }
        mudo()
    }
}
fn espera(e: &std::io::Error) -> bool {
    use ErrorKind::*;
    matches!(e.kind(), WouldBlock | TimedOut | Interrupted)
}
impl Canal for Enchufe {
    fn pedir(&mut self, orden: &str, hasta: Instant, sigue: &dyn Fn() -> bool) -> Res<Vec<u8>> {
        let mut s = if let Some(s) = self.s.take() {
            s
        } else if let Ok(s) = UnixStream::connect(&self.ruta) {
            self.leido.clear();
            s
        } else {
            return mudo();
        };
        self.al_dia(&mut s, hasta, sigue)?;
        Self::enviar(&mut s, format!("{orden}\n").as_bytes(), hasta, sigue)?;
        let l = self.linea(&mut s, hasta, sigue)?;
        self.s = Some(s); // solo si ha ido bien: lo que llegue tarde no vale para otra orden
        Ok(l)
    }
}

// Lo que contesta el agente. Lo que no se usa ni se guarda.
#[derive(Deserialize)]
struct Sobre<T> {
    #[serde(rename = "return")]
    vuelve: Option<T>,
    error: Option<Averia>,
}
#[derive(Deserialize)]
struct Averia {
    desc: Option<String>,
}
#[derive(Deserialize)]
struct Proceso {
    pid: i64,
}
#[derive(Deserialize)]
#[serde(rename_all = "kebab-case")]
struct Final {
    #[serde(default)]
    exited: bool,
    exitcode: Option<i64>,
    /// Con qué señal ha acabado, si no ha salido por su pie.
    #[serde(default)]
    signal: i64,
    out_data: Option<String>,
}
#[derive(Deserialize)]
struct Escrito {
    count: Option<i64>,
}
#[derive(Deserialize)]
#[serde(rename_all = "kebab-case")]
struct Leido {
    buf_b64: Option<String>,
    #[serde(default)]
    eof: bool,
}

/// Un guion suelto en un escritorio Linux, sin mirar lo que conteste.
pub(super) fn ejecutar(
    canal: Box<dyn Canal>,
    linux: &'static str,
    args: &[&str],
    segundos: f64,
) -> Res<()> {
    let sigue = AtomicBool::new(false);
    let mut x = Invitado::nuevo(canal, false, &sigue);
    x.fin += plazo(segundos);
    let guion = Guion { linux, windows: "" };
    x.ejecutar_guion(&guion, args, segundos).map(|_| ())
}

/// Un guion de PowerShell sin datos, con su plazo.
pub(crate) fn powershell(
    canal: Box<dyn Canal>,
    windows: &'static str,
    segundos: f64,
) -> Res<(i64, Vec<u8>)> {
    let sigue = AtomicBool::new(false);
    let mut x = Invitado::nuevo(canal, true, &sigue);
    x.fin += plazo(segundos);
    let guion = Guion { linux: "", windows };
    x.ejecutar_guion(&guion, &[], segundos)
}

pub(crate) fn de_base64(t: &str) -> Option<Vec<u8>> {
    Base64::decode_vec(t).ok()
}

/// Un archivo de la tarea: su ruta en el escritorio, ya limpia, y dónde está en el servidor.
pub(super) struct Archivo {
    pub ruta: String,
    pub sitio: PathBuf,
    pub tamano: u64,
}

pub(super) struct Invitado<'a> {
    canal: Box<dyn Canal>,
    windows: bool,
    cancelado: &'a AtomicBool,
    /// Se está quitando lo que se dejó a medias: eso se hace aunque ya no haya que copiar.
    limpiando: bool,
    fin: Instant,
}
/// Código y lo que ha escrito.
type Salida = (i64, Vec<u8>);
impl<'a> Invitado<'a> {
    pub fn nuevo(canal: Box<dyn Canal>, windows: bool, cancelado: &'a AtomicBool) -> Self {
        Self {
            canal,
            windows,
            cancelado,
            limpiando: false,
            fin: Instant::now(),
        }
    }

    fn ga<T: DeserializeOwned>(&mut self, orden: &str, datos: Value) -> Res<T> {
        let (limpiando, cancelado) = (self.limpiando, self.cancelado);
        let sigue = || limpiando || !cancelado.load(Relaxed);
        if !sigue() {
            return Err(Falla::Cancelado);
        }
        if Instant::now() > self.fin {
            return problema("El escritorio responde demasiado despacio.");
        }
        let texto = json!({"execute":orden,"arguments":datos}).to_string();
        let res = self
            .canal
            .pedir(&texto, Instant::now() + plazo(15.), &sigue)?;
        match serde_json::from_slice::<Sobre<T>>(&res) {
            Ok(Sobre { error: Some(e), .. }) => match e.desc {
                Some(d) if d.contains("No space left") => problema(NO_CABE),
                _ => mudo(),
            },
            Ok(Sobre {
                vuelve: Some(v), ..
            }) => Ok(v),
            _ => mudo(),
        }
    }

    fn guion(&mut self, g: &Guion, args: &[&str]) -> Res<(i64, Vec<u8>)> {
        self.ejecutar_guion(g, args, 60.)
    }
    fn ejecutar_guion(&mut self, g: &Guion, args: &[&str], segundos: f64) -> Res<(i64, Vec<u8>)> {
        let orden = if self.windows {
            de_powershell(g.windows, args)
        } else {
            let mut arg = vec!["-c", g.linux, "sh"];
            arg.extend(args);
            json!({"path":"/bin/sh","arg":arg,"capture-output":true})
        };
        self.ejecutar(orden, segundos)
    }

    /// Un guion de sh de solo mirar, con su plazo. La salida se corta en `MAX_LISTA`.
    pub fn mirar(
        &mut self,
        linux: &'static str,
        args: &[&str],
        segundos: f64,
    ) -> Res<(i64, Vec<u8>)> {
        self.fin = Instant::now() + plazo(segundos + 15.);
        self.ejecutar_guion(&Guion { linux, windows: "" }, args, segundos)
    }

    pub fn windows(&self) -> bool {
        self.windows
    }

    /// Un guion de PowerShell con sus datos. El plazo es solo el suyo.
    pub fn powershell(&mut self, guion: &str, args: &[String], espera: f64) -> Res<(i64, Vec<u8>)> {
        self.fin = Instant::now() + plazo(espera + 60.);
        let args = args.iter().map(|x| &**x).collect::<Vec<_>>();
        self.ejecutar(de_powershell(guion, &args), espera)
    }

    /// Un guion de sh que se corta dentro a los `fuera` segundos. Si pasa de los `tiempo` que se le dan, lo que haya escrito.
    pub fn sh_con_tope(
        &mut self,
        guion: &str,
        args: &[String],
        fuera: i64,
        tiempo: i64,
    ) -> Res<Result<Salida, Vec<u8>>> {
        let raro = |_| Falla::Interno("El agente ha contestado algo raro.".into());
        let espera = fuera as f64 + 5.;
        self.fin = Instant::now() + plazo(espera + 60.);
        let fuera = fuera.to_string();
        let entrada = Base64::encode_string(por_la_entrada(guion, args).as_bytes());
        let orden = json!({"path":"/bin/sh","arg":["-c",DE_LA_ENTRADA,"sh",fuera],"input-data":entrada,"capture-output":true});
        let r: Value = self.ga("guest-exec", orden)?;
        let Proceso { pid } = serde_json::from_value(r).map_err(raro)?;
        let (t, mut pausa) = (Instant::now(), 0.03);
        while t.elapsed() < plazo(espera) {
            let r: Value = self.ga("guest-exec-status", json!({"pid":pid}))?;
            let r: Final = serde_json::from_value(r).map_err(raro)?;
            if r.exited {
                let codigo = r.exitcode.unwrap_or(r.signal.saturating_add(128));
                let sale = Base64::decode_vec(&r.out_data.unwrap_or_default());
                let (0..=255, Ok(mut sale)) = (codigo, sale) else {
                    return Err(Falla::Interno("Una salida que no se entiende.".into()));
                };
                sale.truncate((256 << 10) + 1);
                let tarda = t.elapsed() > plazo(tiempo as f64 - 0.5);
                return Ok(if tarda && matches!(codigo, 124 | 137) {
                    Err(sale)
                } else {
                    Ok((codigo, sale))
                });
            }
            std::thread::sleep(Duration::from_secs_f64(pausa));
            pausa = f64::min(0.3, pausa * 1.5);
        }
        Ok(Err(vec![]))
    }

    fn ejecutar(&mut self, orden: Value, espera: f64) -> Res<(i64, Vec<u8>)> {
        let Proceso { pid } = self.ga("guest-exec", orden)?;
        let (fin, mut pausa) = (Instant::now() + plazo(espera), 0.02);
        while Instant::now() < fin {
            let r: Final = self.ga("guest-exec-status", json!({"pid":pid}))?;
            if r.exited {
                let Ok(mut sale) = Base64::decode_vec(&r.out_data.unwrap_or_default()) else {
                    return mudo();
                };
                sale.truncate(MAX_LISTA);
                return Ok((r.exitcode.unwrap_or(-1), sale));
            }
            std::thread::sleep(Duration::from_secs_f64(pausa));
            pausa = f64::min(0.3, pausa * 1.5);
        }
        mudo()
    }

    /// Un guion de sh que llega por la entrada: ni él ni sus datos quedan en la orden que el agente apunta.
    pub fn sh_entrada(&mut self, guion: &str, espera: f64) -> Res<(i64, Vec<u8>)> {
        self.fin = Instant::now() + plazo(espera + 60.);
        let orden = json!({"path":"/bin/sh","arg":["-s"],"input-data":Base64::encode_string(guion.as_bytes()),"capture-output":true});
        self.ejecutar(orden, espera)
    }

    /// Ejecuta una orden suelta dentro del escritorio (Linux sh o Windows PowerShell).
    pub fn ejecutar_orden(
        &mut self,
        guion_linux: &str,
        orden: &str,
        segundos: i64,
        root: bool,
    ) -> Res<(i64, Vec<u8>)> {
        let espera = if self.windows {
            segundos as f64 + 12.
        } else {
            segundos as f64 + 8.
        };
        self.fin = Instant::now() + plazo(espera);
        let req = if self.windows {
            const ORDEN_WIN: &str = r#"$i=New-Object Diagnostics.ProcessStartInfo 'powershell.exe',("-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand "+$a[0])
$i.UseShellExecute=$false;$i.CreateNoWindow=$true;$i.WorkingDirectory=$env:SystemDrive+'\';$i.RedirectStandardInput=$true;$i.RedirectStandardOutput=$true;$i.RedirectStandardError=$true;$i.StandardOutputEncoding=[Text.Encoding]::UTF8
$p=[Diagnostics.Process]::Start($i);$p.StandardInput.Close();$s=$p.StandardOutput.ReadToEndAsync();$e=$p.StandardError.ReadToEndAsync()
if($p.WaitForExit([int]$a[1]*1000)){$c=$p.ExitCode}else{taskkill /T /F /PID $p.Id 2>&1|Out-Null;$c=124}
if($s.Wait(2000)){$t=$s.Result;[Console]::Write($t.Substring(0,[Math]::Min($t.Length,[int]$a[2])))}
if($c -lt 0 -or $c -gt 255){$c=1};exit $c"#;
            let dentro = format!(
                "[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false;$ProgressPreference='SilentlyContinue';$global:fin=1\n& {{\n{orden}\n$global:fin=if($?){{0}}elseif($LASTEXITCODE){{$LASTEXITCODE}}else{{1}}\n}} 2>&1|Out-String -Width 400\nexit $global:fin\n"
            );
            let dentro_b64 = Base64::encode_string(
                &dentro
                    .encode_utf16()
                    .flat_map(u16::to_le_bytes)
                    .collect::<Vec<_>>(),
            );
            let guion = [ENTRADA, ORDEN_WIN].concat();
            let guion_b64 = Base64::encode_string(
                &guion
                    .encode_utf16()
                    .flat_map(u16::to_le_bytes)
                    .collect::<Vec<_>>(),
            );
            let s = segundos.to_string();
            let args = [&dentro_b64[..], &s, "16000"];
            json!({
                "path": CONSOLA,
                "arg": ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", guion_b64],
                "input-data": Base64::encode_string(lista_ascii(&args).as_bytes()),
                "capture-output": true
            })
        } else {
            let s = segundos.to_string();
            let r = if root { "root" } else { "" };
            json!({
                "path": "/bin/sh",
                "arg": ["-c", guion_linux, "sh", s, orden, r],
                "capture-output": true
            })
        };
        let Proceso { pid } = self.ga("guest-exec", req)?;
        let mut pausa = 0.02;
        while Instant::now() < self.fin {
            let r: Final = self.ga("guest-exec-status", json!({"pid": pid}))?;
            if r.exited {
                let Ok(mut sale) = Base64::decode_vec(&r.out_data.unwrap_or_default()) else {
                    return mudo();
                };
                sale.truncate(MAX_LISTA);
                return Ok((r.exitcode.unwrap_or(-1), sale));
            }
            std::thread::sleep(Duration::from_secs_f64(pausa));
            pausa = f64::min(0.3, pausa * 1.5);
        }
        mudo()
    }

    /// Se copian pocas a la vez: una máquina que contesta con cuentagotas no puede quedarse el turno de las demás.
    fn dar_plazo(&mut self, octetos: u64) {
        self.fin = Instant::now() + plazo(120. + octetos as f64 / 524_288.);
    }

    /// `dentro`: subcarpeta vacía para la entrega.
    pub fn repartir(&mut self, carpeta: &str, archivos: &[Archivo], dentro: &str) -> Res<()> {
        let octetos = archivos.iter().map(|a| a.tamano).sum::<u64>();
        self.dar_plazo(octetos);
        let megas = (octetos / (1 << 20) + 20).to_string();
        let (cod, sale) = self.guion(&PREPARA, &[&megas])?;
        if cod == 6 {
            return problema(NO_CABE);
        }
        let paso = String::from_utf8_lossy(&sale);
        let largo = paso.chars().count();
        if cod != 0
            || !paso.starts_with('/')
            || paso.contains(['\0', '\n'])
            || !(2..=301).contains(&largo)
        {
            return problema("Este sistema no admite el reparto de archivos.");
        }
        let hecho = self.llevar(&paso, archivos).and_then(|()| {
            if self.guion(&COLOCA, &[&paso, carpeta, dentro])?.0 != 0 {
                return problema("No se ha podido crear la carpeta en el escritorio.");
            }
            Ok(())
        });
        if let Err(e) = &hecho {
            self.limpiando = matches!(e, Falla::Cancelado);
            // El plazo del reparto puede haber vencido: quitar lo que se ha dejado tiene el suyo.
            self.fin = Instant::now() + plazo(60.);
            let _ = self.guion(&QUITA, &[&paso]);
        }
        hecho
    }

    fn llevar(&mut self, paso: &str, archivos: &[Archivo]) -> Res<()> {
        let carpetas = archivos
            .iter()
            .filter_map(|a| Some(a.ruta.rsplit_once('/')?.0));
        let carpetas = carpetas
            .collect::<BTreeSet<_>>()
            .into_iter()
            .collect::<Vec<_>>();
        for l in carpetas.chunks(100) {
            if self.guion(&CARPETAS, &[&[paso], l].concat())?.0 != 0 {
                return problema("No se han podido crear las carpetas en el escritorio.");
            }
        }
        for a in archivos {
            self.con_archivo(&format!("{paso}/{}", a.ruta), "wb", |yo, h| {
                let mut f = File::open(&a.sitio)?;
                loop {
                    let mut dato = vec![];
                    (&mut f).take(ESCRIBE).read_to_end(&mut dato)?;
                    if dato.is_empty() {
                        return Ok(());
                    }
                    let datos = json!({"handle":h,"buf-b64":Base64::encode_string(&dato)});
                    let r: Escrito = yo.ga("guest-file-write", datos)?;
                    if r.count != Some(dato.len() as i64) {
                        return problema(NO_CABE);
                    }
                }
            })?;
        }
        Ok(())
    }

    /// Abre un archivo del escritorio y lo cierra pase lo que pase. En Windows la ruta llega como «/C:/carpeta/archivo».
    fn con_archivo<T>(
        &mut self,
        ruta: &str,
        modo: &str,
        f: impl FnOnce(&mut Self, i64) -> Res<T>,
    ) -> Res<T> {
        let ruta = match ruta.as_bytes() {
            [b'/', l, b':', b'/', ..] if self.windows && l.is_ascii_alphabetic() => &ruta[1..],
            _ => ruta,
        };
        let h = self.ga("guest-file-open", json!({"path":ruta,"mode":modo}))?;
        let res = f(self, h);
        let cerrado = self.ga::<IgnoredAny>("guest-file-close", json!({"handle":h}));
        cerrado.and(res)
    }

    /// Copia a `destino` los archivos normales, numerados. Devuelve [(ruta limpia, tamaño)] y cuántos se saltan.
    pub fn recoger(
        &mut self,
        carpeta: &str,
        dentro: &str,
        destino: &Path,
    ) -> Res<(Vec<(String, u64)>, usize)> {
        self.dar_plazo(0);
        let falta = || problema(format!("No está la carpeta «{dentro}»."));
        let (cod, sale) = self.guion(&LISTA, &[carpeta, dentro])?;
        if cod == 3 {
            return falta();
        }
        let mut trozos = sale.split(|b| *b == 0);
        let aqui = trozos.next().unwrap_or_default();
        if cod != 0 || !aqui.starts_with(b"/") {
            return problema("Este sistema no admite la recogida de archivos.");
        }
        let mut trozos = trozos.collect::<Vec<_>>();
        trozos.pop(); // lo de detrás del último nulo está vacío o cortado
        let todos = trozos.len();
        // Fuera, los nombres que no son UTF-8: no se le pueden pedir al agente.
        let lista = trozos.into_iter().filter_map(renglon).collect::<Vec<_>>();
        let mut fuera = todos - lista.len();
        if lista.len() > MAX_RECOGER {
            return problema(format!(
                "Hay más de {MAX_RECOGER} archivos. Pide que los entregue en un zip."
            ));
        }
        let octetos = lista.iter().fold(0, |n: u64, x| n.saturating_add(x.0));
        if octetos > MAX_ENTREGA {
            return problema(PESA);
        }
        self.dar_plazo(octetos);
        let Ok(aqui) = str::from_utf8(aqui) else {
            return falta();
        };
        let (mut res, mut usados, mut hueco) = (vec![], HashSet::new(), MAX_ENTREGA);
        for (_, ruta) in lista {
            let limpia = tareas::archivos::ruta_limpia(ruta);
            if limpia.is_empty() {
                fuera += 1;
                continue;
            }
            let sitio = destino.join(res.len().to_string());
            let n = self.leer(&format!("{aqui}/{ruta}"), &sitio, hueco)?;
            hueco -= n;
            let limpia = tareas::sin_repetir(limpia, &usados);
            usados.insert(limpia.to_lowercase());
            res.push((limpia, n));
        }
        Ok((res, fuera))
    }

    fn leer(&mut self, ruta: &str, sitio: &Path, hueco: u64) -> Res<u64> {
        self.con_archivo(ruta, "rb", |yo, h| {
            let (mut f, mut n) = (File::create_new(sitio)?, 0);
            loop {
                let r: Leido = yo.ga("guest-file-read", json!({"handle":h,"count":LEE}))?;
                let Ok(dato) = Base64::decode_vec(&r.buf_b64.unwrap_or_default()) else {
                    return mudo();
                };
                n += dato.len() as u64;
                // Puede crecer mientras se lee.
                if n > hueco || dato.len() > LEE {
                    return problema(PESA);
                }
                f.write_all(&dato)?;
                if r.eof || dato.is_empty() {
                    return Ok(n);
                }
            }
        })
    }
}

/// «tamaño ruta», como lo escriben los dos guiones.
fn renglon(x: &[u8]) -> Option<(u64, &str)> {
    let (tamano, ruta) = str::from_utf8(x).ok()?.split_once(' ')?;
    let cifras = !tamano.is_empty() && tamano.bytes().all(|b| b.is_ascii_digit());
    cifras.then(|| (tamano.parse().unwrap_or(u64::MAX), ruta))
}

/// Como lo quiere `-EncodedCommand`.
pub(super) fn codificado(guion: &str) -> String {
    let b = guion.encode_utf16().flat_map(u16::to_le_bytes);
    Base64::encode_string(&b.collect::<Vec<_>>())
}
fn de_powershell(guion: &str, args: &[&str]) -> Value {
    let guion = codificado(&[ENTRADA, guion].concat());
    json!({"path":CONSOLA,"arg":["-NoProfile","-NonInteractive","-ExecutionPolicy","Bypass","-EncodedCommand",guion],
        "input-data":Base64::encode_string(lista_ascii(args).as_bytes()),"capture-output":true})
}

/// El agente apunta en el diario de la máquina la orden y sus argumentos, y ahí los puede leer quien administre dentro.
/// Lo que entra por la entrada no se apunta: por ahí van el guion y sus datos. Luego el guion se queda sin entrada, como siempre.
const DE_LA_ENTRADA: &str =
    r#"exec timeout -k 2 "$1" /bin/sh -c 'g=$(cat); exec </dev/null; eval "$g"'"#;

/// El guion con sus datos ya puestos en «$1», «$2»… Entre comillas simples, sh no interpreta nada.
fn por_la_entrada(guion: &str, args: &[String]) -> String {
    let mut res = String::from("set --");
    for a in args {
        res += &format!(" '{}'", a.replace('\'', r"'\''"));
    }
    res + "\n" + guion
}

/// Una lista en JSON sin nada fuera de ASCII, como la escribe json.dumps de Python: PowerShell 5 la lee igual con cualquier página de códigos.
fn lista_ascii(l: &[&str]) -> String {
    let mut res = String::new();
    for c in l
        .iter()
        .map(|x| Value::from(*x).to_string())
        .collect::<Vec<_>>()
        .join(", ")
        .chars()
    {
        if (' '..='~').contains(&c) {
            res.push(c);
        } else {
            for n in c.encode_utf16(&mut [0; 2]) {
                let _ = write!(res, "\\u{n:04x}");
            }
        }
    }
    format!("[{res}]")
}

// Los guiones, los mismos que en Python, con sus datos siempre aparte: ningún nombre ni ruta se pega nunca al texto.
struct Guion {
    linux: &'static str,
    windows: &'static str,
}
macro_rules! casa {
    () => {
        r##"u=$(getent passwd 1000) || exit 4; n=${u%%:*}; h=$(echo "$u" | cut -d: -f6); g=$(echo "$u" | cut -d: -f4)
d=$(runuser -u "$n" -- env HOME="$h" xdg-user-dir DESKTOP 2>/dev/null); [ -d "$d" ] || d=$h
"##
    };
}
macro_rules! casa_windows {
    () => {
        r##"
$q=(Get-CimInstance Win32_ComputerSystem).UserName;$s=$null
if($q){try{$s=(New-Object Security.Principal.NTAccount $q).Translate([Security.Principal.SecurityIdentifier]).Value}catch{}}
$l=@(Get-CimInstance Win32_UserProfile|?{-not $_.Special -and $_.SID -like 'S-1-5-21-*' -and (Test-Path $_.LocalPath)})
$u=$l|?{$_.SID -eq $s}|select -First 1
if(-not $u){$u=$l|sort LastUseTime -Descending|select -First 1}
if(-not $u){exit 4}
$s=$u.SID;$h=$u.LocalPath;$d="$h\Desktop"
$k=Get-ItemProperty "Registry::HKEY_USERS\$s\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders" -Name Desktop -EA SilentlyContinue
if($k){$c=(Get-Item "Registry::HKEY_USERS\$s\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders").GetValue('Desktop','','DoNotExpandEnvironmentNames') -replace '%USERPROFILE%',$h.Replace('$','$$');if($c -notmatch '%' -and (Test-Path -LiteralPath $c)){$d=$c}}
function Recta($p){while($p -and $p.Length -gt $h.Length){$i=Get-Item -LiteralPath $p -Force -EA SilentlyContinue;if($i -and ($i.Attributes -band 1024) -and $i.LinkType){exit 5};$p=Split-Path $p}}
"##
    };
}
pub(crate) const CONSOLA: &str = "C:/Windows/System32/WindowsPowerShell/v1.0/powershell.exe";
/// Delante de cada guion de PowerShell. Dentro, «$a» es la lista de datos.
const ENTRADA: &str = r##"$ErrorActionPreference='Stop';$ProgressPreference='SilentlyContinue';[Console]::OutputEncoding=New-Object Text.UTF8Encoding $false;$a=ConvertFrom-Json ([Console]::In.ReadToEnd())
"##;
/// Códigos de salida: 3 no está, 4 no hay cuenta, 5 no se puede, 6 no cabe.
const PREPARA: Guion = Guion {
    linux: concat!(
        casa!(),
        r##"t=$(mktemp -d "$h/.pupitre-XXXXXXXX") || exit 5
[ $(($(df -Pk "$t" | awk 'NR==2{print $4}') / 1024)) -gt "$1" ] || { rmdir "$t"; exit 6; }
printf '%s' "$t" "##
    ),
    windows: concat!(
        casa_windows!(),
        r##"
if((Get-PSDrive $h.Substring(0,1)).Free/1MB -lt [int]$a[0]){exit 6}
$t="$env:ProgramData\Pupitre\paso-"+[guid]::NewGuid().ToString('N')
New-Item $t -ItemType Directory -Force|Out-Null
[Console]::Write('/'+$t.Replace('\','/'))"##
    ),
};
const CARPETAS: Guion = Guion {
    linux: r##"cd "$1" && shift && for x; do mkdir -p -- "$x" || exit 5; done"##,
    windows: r##"$b=$a[0].Substring(1);$a|select -Skip 1|%{[IO.Directory]::CreateDirectory("$b/$_")|Out-Null}"##,
};
/// Aparece todo de golpe, no ocupa el doble y nunca pisa lo que ya haya hecho el alumnado.
const COLOCA: Guion = Guion {
    linux: concat!(
        casa!(),
        r##"d="$d/$2"; runuser -u "$n" -- mkdir -p -- "$d" || exit 5
[ -z "$3" ] || runuser -u "$n" -- mkdir -p -- "$d/$3"
chmod -R u=rwX,go=rX "$1"; chown -hR "$n:$g" "$1" && cp -aln -- "$1/." "$d/" 2>/dev/null; rm -rf -- "$1"; chown -h "$n:$g" "$d"; exit 0"##
    ),
    windows: concat!(
        casa_windows!(),
        r##"
$t=(Get-Item -LiteralPath $a[0].Substring(1)).FullName;$d=Join-Path $d $a[1];Recta $d
[IO.Directory]::CreateDirectory($d)|Out-Null
if($a[2]){[IO.Directory]::CreateDirectory((Join-Path $d $a[2]))|Out-Null}
foreach($f in Get-ChildItem -LiteralPath $t -Recurse -Force){$r=$f.FullName.Substring($t.Length+1);$x=Join-Path $d $r;Recta $x
 if($f.PSIsContainer){[IO.Directory]::CreateDirectory($x)|Out-Null}elseif(-not(Test-Path -LiteralPath $x)){Move-Item -LiteralPath $f.FullName -Destination $x}}
Remove-Item -LiteralPath $t -Recurse -Force -EA SilentlyContinue
icacls $d /reset /T /C /Q /L >$null 2>&1; icacls $d /setowner "*$s" /T /C /Q /L >$null 2>&1; exit 0"##
    ),
};
const QUITA: Guion = Guion {
    linux: r##"rm -rf -- "$1""##,
    windows: r##"$t=$a[0].Substring(1);if($t -match '/Pupitre/paso-[0-9a-f]{32}$'){Remove-Item -LiteralPath $t -Recurse -Force}"##,
};
const LISTA: Guion = Guion {
    linux: concat!(
        casa!(),
        r##"cd "$d/$1/$2" 2>/dev/null || exit 3; pwd | tr -d '\n'; printf '\0'
find . -mindepth 1 -type f -printf '%s %P\0' 2>/dev/null | head -c 400000"##
    ),
    windows: concat!(
        casa_windows!(),
        r##"
$d=[IO.Path]::Combine($d,$a[0],$a[1]);Recta $d
if(-not(Test-Path -LiteralPath $d -PathType Container)){exit 3}
$d=(Get-Item -LiteralPath $d -Force).FullName;$o=New-Object Text.StringBuilder;[void]$o.Append('/'+$d.Replace('\','/')+"`0")
$p=New-Object Collections.Stack;$p.Push($d)
while($p.Count -and $o.Length -lt 400000){foreach($f in Get-ChildItem -LiteralPath $p.Pop() -Force -EA SilentlyContinue){
 if($f.LinkType){continue};if($f.PSIsContainer){$p.Push($f.FullName);continue};if($f.Name -in 'desktop.ini','Thumbs.db'){continue}
 [void]$o.Append("$($f.Length) "+$f.FullName.Substring($d.Length+1).Replace('\','/')+"`0")}}
[Console]::Write($o.ToString())"##
    ),
};

#[test]
fn lo_que_dice_el_invitado() {
    for (x, vale) in [
        ("3 a b", Some((3, "a b"))),
        ("0 ", Some((0, ""))),
        ("99999999999999999999999 a", Some((u64::MAX, "a"))),
        ("-3 a", None),
        ("+3 a", None),
        (" a", None),
        ("3", None),
        ("", None),
    ] {
        assert_eq!(renglon(x.as_bytes()), vale, "{x}");
    }
    assert_eq!(renglon(b"3 \xff"), None);
    assert_eq!(
        lista_ascii(&["ñ\"\\", "🦊\n\u{7f}"]),
        r#"["\u00f1\"\\", "\ud83e\udd8a\n\u007f"]"#
    );
}
