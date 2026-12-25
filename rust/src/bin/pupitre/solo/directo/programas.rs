//! Los archivos .vv y .rdp y los dos puertos por los que entran los programas de escritorio.
//! El archivo lleva una ficha: sirve un rato para empezar y, después, solo mientras dure esa sesión.
use super::pantalla::{Llave, Toma};
use super::*;
use pupitre::{
    spice::{self, Agente, Control, Monitor, copiar},
    tunel::Problema,
    vnc::{PORTAPAPELES, Rfb, TAMANO, conectar},
};
use std::{
    io,
    net::{IpAddr, SocketAddr, ToSocketAddrs},
    os::fd::OwnedFd,
};
use tokio::{
    io::{AsyncRead, AsyncReadExt, AsyncWrite, AsyncWriteExt, BufReader},
    net::{TcpListener, TcpStream, UnixStream},
    time::timeout,
};
use tokio_util::either::Either;
use unicode_general_category::{GeneralCategory as Clase, get_general_category};

/// Cuánto vale un archivo descargado, y cuánto se espera a quien ha cortado para volver a entrar.
const ESPERA: f64 = 90.;
const SALUDO: Duration = Duration::from_secs(10);
const SALUDO_RDP: Duration = Duration::from_secs(6);
/// Al mover ventanas llegan muchas medidas seguidas: solo cuenta la última.
const CALMA: Duration = Duration::from_millis(400);
/// Cada cuánto se mira si un examen ha empezado a limitar lo que un programa tiene abierto.
const REPASO_LIMITES: std::time::Duration = std::time::Duration::from_secs(2);
const CANALES: usize = 12;
const PASOS: usize = 2000;
const CABEZA: usize = 65536;
const SUELTAS: usize = 600;
const NUEVAS: usize = 200;
const NUEVAS_IP: usize = 30;
const SIN_RDP: &str = "El escritorio remoto no responde. Actívalo dentro del escritorio: en Windows, «Escritorio remoto»; en Linux, el paquete xrdp.";

// Pantallas de la 2 en adelante. QEMU solo las enciende si lo pide un agente SPICE de verdad, y aquí ese canal es del portapapeles:
// se dan por conectadas desde dentro. Solo en los escritorios Linux de la plantilla. Argumentos: «ancho alto x y» de cada pantalla, o ceros.
const MAS_PANTALLAS: &str = r#"
x() { runuser -u alumno -- env DISPLAY=:0 XAUTHORITY=/home/alumno/.Xauthority xrandr "$@"; }
a="--output Virtual-1 --preferred --pos $3x$4"; n=2; shift 4
while [ $# -ge 4 ]; do
  s=$(ls -d /sys/class/drm/card*-Virtual-$n 2>/dev/null | head -1); o=Virtual-$n; n=$((n+1))
  [ -n "$s" ] || break
  if [ $1 = 0 ]; then
    if [ "$(cat $s/status)" = connected ]; then x --output $o --off; echo detect > $s/status; fi
  else
    if [ "$(cat $s/status)" != connected ]; then echo on > $s/status; sleep 0.5; fi
    m=pupitre-$1x$2; x --newmode $m $((($1+160)*($2+30)*60/1000000)) $1 $(($1+48)) $(($1+80)) $(($1+160)) $2 $(($2+3)) $(($2+8)) $(($2+30)) 2>/dev/null
    x --addmode $o $m; a="$a --output $o --mode $m --pos $3x$4"
  fi
  shift 4
done
# El gestor de pantallas de Xfce recoloca por su cuenta al ver una nueva: se repite cuando ya ha acabado.
x $a; sleep 2; x $a"#;

#[derive(Default)]
struct Curso {
    /// Quien llega primero se la queda.
    ip: Option<IpAddr>,
    vivo: bool,
    /// Sin hora, ya no se puede empezar con ella.
    caduca: Option<Instant>,
    canales: usize,
    teclado: bool,
}
impl Curso {
    fn a_tiempo(&self) -> bool {
        self.caduca.is_some_and(|t| t > Instant::now())
    }
}
struct Paso {
    toma: Arc<Toma>,
    control: Arc<Control>,
    curso: Mutex<Curso>,
    corte: watch::Sender<()>,
}
impl Paso {
    fn curso(&self) -> io::Result<std::sync::MutexGuard<'_, Curso>> {
        self.curso
            .lock()
            .map_err(|_| io::Error::other("Fallo al mirar un visor."))
    }
}

#[derive(Default)]
struct Cola {
    pasos: HashMap<String, Arc<Paso>>,
    sueltas: usize,
    /// Quien aún no ha enseñado su ficha tiene un cupo aparte: sin cuenta no se puede dejar sin sitio a los demás.
    nuevas: HashMap<IpAddr, usize>,
}
#[derive(Clone, Default)]
pub struct Pasos(Arc<Mutex<Cola>>);
impl Pasos {
    fn cola(&self) -> Result<std::sync::MutexGuard<'_, Cola>, Error> {
        Ok(self.0.lock().map_err(|_| "Fallo al mirar los visores.")?)
    }
    fn hay_sitio(&self) -> Result<bool, Error> {
        let mut cola = self.cola()?;
        cola.pasos.retain(|_, p| {
            p.curso()
                .is_ok_and(|c| c.vivo || c.canales > 0 || c.a_tiempo())
        });
        Ok(cola.pasos.len() <= PASOS)
    }
    fn llegar(&self, ip: IpAddr) -> Result<Option<Suelta>, Error> {
        let mut cola = self.cola()?;
        if cola.sueltas >= SUELTAS
            || cola.nuevas.values().sum::<usize>() >= NUEVAS
            || cola.nuevas.get(&ip).is_some_and(|n| *n >= NUEVAS_IP)
        {
            return Ok(None);
        }
        cola.sueltas += 1;
        *cola.nuevas.entry(ip).or_default() += 1;
        Ok(Some(Suelta {
            pasos: self.clone(),
            nueva: Some(ip),
        }))
    }
}

/// Una conexión con uno de los dos puertos.
struct Suelta {
    pasos: Pasos,
    nueva: Option<IpAddr>,
}
impl Suelta {
    fn quitar(&mut self, cola: &mut Cola) {
        if let Some(ip) = self.nueva.take()
            && let Some(n) = cola.nuevas.get_mut(&ip)
        {
            *n -= 1;
            if *n == 0 {
                cola.nuevas.remove(&ip);
            }
        }
    }
    fn conocida(&mut self) -> Result<(), Error> {
        let pasos = self.pasos.clone();
        self.quitar(&mut *pasos.cola()?);
        Ok(())
    }
}
impl Drop for Suelta {
    fn drop(&mut self) {
        let pasos = self.pasos.clone();
        if let Ok(mut cola) = pasos.0.lock() {
            self.quitar(&mut cola);
            cola.sueltas -= 1;
        }
    }
}

/// Una conexión con su ficha comprobada.
struct Canal {
    paso: Arc<Paso>,
    empezado: bool,
    principal: bool,
    teclado: bool,
}
impl Canal {
    /// El canal principal mantiene viva la sesión, y se empieza por él. Devuelve cuándo cortar, o nada si no toca.
    fn empezar(&mut self, principal: Option<bool>) -> io::Result<Option<watch::Receiver<()>>> {
        let paso = self.paso.clone();
        let mut c = paso.curso()?;
        let principal = principal.unwrap_or(!c.vivo);
        if principal && !c.a_tiempo() || !principal && !c.vivo {
            return Ok(None);
        }
        if principal {
            (c.vivo, c.caduca) = (true, None);
            self.principal = true;
        }
        self.empezado = true;
        Ok(Some(paso.corte.subscribe()))
    }
    /// Solo hay un teclado: dos canales podrían repartirse lo que se pulsa y lo que se suelta.
    fn teclear(&mut self) -> io::Result<bool> {
        let paso = self.paso.clone();
        let mut c = paso.curso()?;
        if c.teclado {
            return Ok(false);
        }
        (c.teclado, self.teclado) = (true, true);
        Ok(true)
    }
}
impl Drop for Canal {
    fn drop(&mut self) {
        let Ok(mut c) = self.paso.curso.lock() else {
            return;
        };
        c.canales -= 1;
        if self.teclado {
            c.teclado = false;
        }
        if self.principal {
            c.vivo = false;
            self.paso.corte.send_replace(());
        }
        if self.empezado && self.paso.toma.con_visor("rdp") {
            // Los programas de RDP cortan y vuelven a entrar al pedir la contraseña.
            c.caduca = Some(Instant::now() + invitado::plazo(ESPERA));
        }
    }
}

// Los archivos
fn imprimible(c: char) -> bool {
    use Clase::*;
    c == ' '
        || !matches!(
            get_general_category(c),
            Control
                | Format
                | Surrogate
                | PrivateUse
                | Unassigned
                | LineSeparator
                | ParagraphSeparator
                | SpaceSeparator
        )
}
fn limpio(t: &str) -> String {
    t.chars().filter(|c| imprimible(*c)).take(60).collect()
}
fn archivo(t: &str) -> String {
    use Clase::*;
    let vale = |c: &char| {
        matches!(c, '_' | ' ' | '-')
            || matches!(
                get_general_category(*c),
                UppercaseLetter
                    | LowercaseLetter
                    | TitlecaseLetter
                    | ModifierLetter
                    | OtherLetter
                    | DecimalNumber
                    | LetterNumber
                    | OtherNumber
            )
    };
    let t: String = t.chars().filter(vale).collect();
    let t: String = t.trim_matches(' ').chars().take(40).collect();
    if t.is_empty() { "escritorio".into() } else { t }
}
/// La dirección con la que se ha llegado al portal, sin el puerto.
fn servidor(host: &str) -> Option<String> {
    let host = host.split(['/', '?', '#']).next()?;
    let host = host.rsplit('@').next()?;
    let n = match host.strip_prefix('[') {
        Some(h) => h.split_once(']')?.0,
        None => host.split(':').next()?,
    };
    let vale = (1..=253).contains(&n.len())
        && n.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b".:-".contains(&b));
    vale.then(|| {
        let n = n.to_ascii_lowercase();
        if n.contains(':') { format!("[{n}]") } else { n }
    })
}

pub(super) struct Datos {
    pub uuid: String,
    pub vivo: bool,
}
fn maquina(c: &Contexto<'_>, id: &str) -> Result<Datos, Error> {
    let uuid: String =
        c.bd.query_row("SELECT uuid FROM escritorios WHERE id=?", [id], |f| {
            f.get(0)
        })?;
    Ok(Datos {
        vivo: c.motor.en_marcha()?.contains(&uuid),
        uuid,
    })
}

fn exigir(c: &mut Contexto<'_>, id: &str, visor: &'static str) -> Res<escritorios::Ficha> {
    let e = visores::el_suyo(c, id, "abrir")?;
    let l = visores::permitidos(
        &c.aula.puertas,
        &visores::general(c.bd)?,
        &visores::guardado(c.bd, id)?,
    );
    if !l.contains(&visor) {
        return visores::prohibido("Este escritorio no se puede abrir de esa forma.");
    }
    if !matches!(e.estado.as_str(), "listo" | "arrancando") {
        return conflicto("Inicia antes el escritorio.".into());
    }
    if let Some(por) = examen::con_programa(c, id, visor)? {
        return conflicto(por);
    }
    if !c.aula.deja_teclear(c.bd, c.persona, false, id, e.dueno)? {
        return conflicto(if c.persona.id == e.dueno {
            "Tu docente ha parado la clase. Espera a que la reanude.".into()
        } else {
            "Con un programa se entra controlando. Ábrelo antes en el navegador y pulsa «Controlar».".into()
        });
    }
    Ok(e)
}

/// Lo que se descarga: su nombre, su tipo y su contenido.
fn escribir(
    c: &Contexto<'_>,
    (id, nombre): (&str, &str),
    rdp: bool,
    (servidor, ficha, cifrado): (&str, &str, Option<(String, String)>),
) -> Result<Value, Error> {
    let g = visores::general(c.bd)?;
    if rdp {
        let puerto = c.aula.puertas.puerto("rdp");
        let mut l = format!(
            "full address:s:{servidor}:{puerto}\r\nloadbalanceinfo:s:Cookie: msts=pupitre-{ficha}\r\nprompt for credentials:i:1\r\n\
            authentication level:i:{}\r\nenablecredsspsupport:i:1\r\nscreen mode id:i:1\r\ndynamic resolution:i:1\r\nsmart sizing:i:1\r\n\
            redirectclipboard:i:1\r\naudiomode:i:0\r\nredirectdrives:i:0\r\nredirectprinters:i:0\r\nautoreconnection enabled:i:1\r\n",
            g["rdp_certificado"]
        );
        let propio = visores::guardado(c.bd, id)?;
        if let Some(u) = propio["rdp_usuario"].as_str().filter(|u| !u.is_empty()) {
            l += &format!("username:s:{u}\r\n");
        }
        return Ok(
            json!({"nombre":archivo(nombre)+".rdp","tipo":"application/x-rdp","contenido":l}),
        );
    }
    let mut titulo = limpio(nombre);
    if let Some(r) = examen::rotulo(c.bd, id)? {
        titulo = if titulo.is_empty() {
            r.into()
        } else {
            format!("{titulo} - {r}")
        };
    }
    let usb = g["usb"] == true && examen::sin(c.bd, id)?.tiene("usb");
    let puerto = c.aula.puertas.puerto("programa");
    // Con certificado, el programa cifra dentro del túnel: confía en él y exige ese nombre, no el de la ficha.
    let pantalla = match cifrado {
        Some((confia, nombre)) => {
            let linea = |t: &str| t.replace('\\', "\\\\").replace('\n', "\\n");
            let (nombre, confia) = (linea(&nombre), linea(&confia));
            format!("tls-port=5900\nhost-subject={nombre}\nca={confia}")
        }
        None => "port=5900".into(),
    };
    let l = format!(
        "[virt-viewer]\ntype=spice\nhost=pupitre-{ficha}\n{pantalla}\nproxy=http://{servidor}:{puerto}\npassword=pupitre\ndelete-this-file=1\n\
        title={titulo}\nenable-usbredir={}\nenable-usb-autoshare=0\ntoggle-fullscreen=shift+f11\nrelease-cursor=shift+f12\nsecure-attention=ctrl+alt+end\n",
        u8::from(usb)
    );
    Ok(json!({"nombre":archivo(nombre)+".vv","tipo":"application/x-virt-viewer","contenido":l}))
}

impl PortalSolo {
    /// Una petición hecha en persona que solo mira su camino.
    fn en_persona(
        &self,
        q: &Quien,
        personal: bool,
        f: impl FnOnce(&mut Contexto<'_>) -> Res<Cambio>,
    ) -> Result<Respuesta, Error> {
        let rol = (Rol::Alumno, personal);
        self.estado()?
            .operar(self, q, rol, Some(json!({})), &[], |c| resolver(f(c)))
    }

    /// Archivo para abrirlo con un programa de escritorio o con escritorio remoto. Vale 90 segundos.
    pub(in crate::solo) fn archivo_visor(
        self: &Arc<Self>,
        q: &Quien,
        personal: bool,
        visor: &'static str,
        host: Option<&str>,
    ) -> Result<Respuesta, Error> {
        let rdp = visor == "rdp";
        let id = q.camino().get(1).copied().unwrap_or("").to_owned();
        let mut datos = None;
        let r = self.en_persona(q, personal, |c| {
            exigir(c, &id, visor)?;
            datos = Some(maquina(c, &id)?);
            Ok(Cambio::json(StatusCode::OK, json!({}), None))
        })?;
        let Some(datos) = datos.filter(|_| r.status().is_success()) else {
            return Ok(r);
        };
        // La máquina lo admite: mejor saberlo ahora que al abrir el archivo.
        let hay = if rdp {
            let saluda = self.remoto(&datos, &[1, 0, 8, 0, 3, 0, 0, 0]);
            let r = tokio::runtime::Handle::current().block_on(saluda)?;
            r.map(drop)
        } else {
            let r = self
                .puente
                .grafico(&datos.uuid, Some(datos.vivo), "-spice")?;
            r.map(drop).map_err(|m| error(StatusCode::CONFLICT, m))
        };
        if let Err(r) = hay {
            return Ok(r);
        }
        let Some(servidor) = host.and_then(servidor) else {
            return Ok(error(
                StatusCode::BAD_REQUEST,
                "No se reconoce la dirección del portal.",
            ));
        };
        let ficha = base16ct::lower::encode_string(&rand::random::<[u8; 24]>());
        let cifrado = self.tls().and_then(|tls| tls.programas());
        let r = self.en_persona(q, personal, |c| {
            let e = exigir(c, &id, visor)?;
            if !self.pasos.hay_sitio()? {
                return Err(Fallo::Aviso(
                    StatusCode::TOO_MANY_REQUESTS,
                    "Hay demasiadas conexiones. Inténtalo en un momento.".into(),
                ));
            }
            if c.persona.id == e.dueno {
                c.bd.execute(
                    "UPDATE escritorios SET visto=? WHERE id=?",
                    params![c.ahora, id],
                )?;
            }
            let con = if rdp {
                "escritorio remoto"
            } else {
                "el programa de escritorio"
            };
            Ok(Cambio::json(
                StatusCode::OK,
                escribir(c, (&id, &e.nombre), rdp, (&servidor, &ficha, cifrado))?,
                Some(format!("Abre con {con} «{}» de {}", e.nombre, e.usuario)),
            ))
        })?;
        if r.status().is_success() {
            let control = Arc::new(Control::nuevo(false));
            let paso = Paso {
                toma: Arc::new(Toma {
                    portal: self.clone(),
                    llave: Llave::Cuenta(q.huella.clone()),
                    id,
                    sonido: false,
                    visor: Some((visor, control.clone())),
                }),
                control,
                curso: Mutex::new(Curso {
                    caduca: Some(Instant::now() + invitado::plazo(ESPERA)),
                    ..Default::default()
                }),
                corte: watch::channel(()).0,
            };
            self.pasos.cola()?.pasos.insert(ficha, Arc::new(paso));
        }
        Ok(r)
    }

    /// Escucha en los puertos de los visores. El que no se pueda usar se queda sin ofrecer.
    pub fn abrir_visores(self: &Arc<Self>, escucha: &str) -> Result<(), Error> {
        let puertas = self.estado()?.aula.puertas.clone();
        for visor in ["programa", "rdp"] {
            let puerto = puertas.puerto(visor);
            if puerto == 0 {
                continue;
            }
            match oir(escucha, puerto) {
                Ok(l) => {
                    for s in l {
                        tokio::spawn(self.clone().recibir_visores(s, visor));
                    }
                }
                Err(e) => {
                    eprintln!("No se puede usar el puerto {puerto} ({visor}): {e}");
                    puertas.quitar(visor);
                }
            }
        }
        Ok(())
    }

    async fn recibir_visores(self: Arc<Self>, servidor: TcpListener, visor: &'static str) {
        loop {
            let Ok((s, ip)) = servidor.accept().await else {
                tokio::time::sleep(Duration::from_millis(100)).await;
                continue;
            };
            let Ok(Some(suelta)) = self.pasos.llegar(ip.ip()) else {
                continue;
            };
            let yo = self.clone();
            tokio::spawn(async move {
                // Un corte es lo normal, y lo que cuenta quien se conecta no es de fiar: no se apunta.
                let _ = match visor {
                    "rdp" => yo.canal_rdp(s, ip.ip(), suelta).await,
                    _ => yo.canal_spice(s, ip.ip(), suelta).await,
                };
            });
        }
    }

    /// El primero que llega con la ficha se la queda; después solo vale desde esa dirección y mientras dure la sesión.
    async fn paso(
        &self,
        ficha: Option<&str>,
        visor: &str,
        ip: IpAddr,
    ) -> Result<Option<(Canal, Datos)>, Error> {
        let paso = match ficha {
            Some(f) => self.pasos.cola()?.pasos.get(f).cloned(),
            None => None,
        };
        let vale = |c: &Curso| {
            c.ip.is_none_or(|x| x == ip) && (c.vivo || c.a_tiempo()) && c.canales < CANALES
        };
        let Some(paso) = paso.filter(|p| p.toma.con_visor(visor)) else {
            return Ok(None);
        };
        if !vale(&*paso.curso()?) {
            return Ok(None);
        }
        let Some(datos) = paso.toma.consultar(|t| t.sigue_valiendo()).await? else {
            return Ok(None);
        };
        {
            let mut c = paso.curso()?;
            if !vale(&c) {
                return Ok(None);
            }
            c.ip = Some(ip);
            c.canales += 1;
        }
        let canal = Canal {
            paso,
            empezado: false,
            principal: false,
            teclado: false,
        };
        Ok(Some((canal, datos)))
    }

    async fn canal_spice(
        self: Arc<Self>,
        s: TcpStream,
        ip: IpAddr,
        mut suelta: Suelta,
    ) -> Result<(), Error> {
        let mut cliente = BufReader::new(s);
        let cabeza = timeout(SALUDO, leer_cabeza(&mut cliente)).await??;
        let Some((canal, datos)) = self.paso(ficha_spice(&cabeza), "programa", ip).await? else {
            cliente.write_all(b"HTTP/1.0 403 Forbidden\r\n\r\n").await?;
            return Ok(cliente.shutdown().await?);
        };
        suelta.conocida()?;
        cliente.write_all(b"HTTP/1.0 200 OK\r\n\r\n").await?;
        // Si el archivo pide cifrar, lo que no venga cifrado no pasa.
        match self.tls().filter(|tls| tls.programas().is_some()) {
            Some(tls) => {
                let cifrado = timeout(SALUDO, tls.aceptador().accept(cliente)).await??;
                self.spice_dentro(cifrado, canal, datos).await
            }
            None => self.spice_dentro(cliente, canal, datos).await,
        }
    }

    /// Lo que va por dentro del túnel.
    async fn spice_dentro(
        self: Arc<Self>,
        mut cliente: impl AsyncRead + AsyncWrite + Unpin,
        mut canal: Canal,
        datos: Datos,
    ) -> Result<(), Error> {
        let saludo = timeout(SALUDO, spice::enlace(&mut cliente, 4096)).await??;
        let que = saludo.canal();
        let Some(mut corte) = canal.empezar(Some(que == spice::PRINCIPAL))? else {
            return Ok(());
        };
        if que == spice::ENTRADAS && !canal.teclear()? {
            return Ok(());
        }
        let falta = match que {
            spice::USB => Some("usb"),
            spice::SONIDO | spice::MICRO => Some("sonido"),
            _ => None,
        };
        let (paso, control) = (canal.paso.clone(), canal.paso.control.clone());
        if let Some(falta) = falta
            && !paso.toma.consultar(move |t| t.deja(falta)).await?
        {
            return Ok(());
        }
        // Un teclado USB redirigido también teclea.
        if que == spice::USB && !control.manda() {
            return Ok(());
        }
        let maquina = conectar(self.grafico(&datos, "-spice").await?)?;
        if !canal.principal {
            tokio::select! {
                _ = spice::unir(cliente, maquina, saludo, &control, None) => (),
                _ = corte.changed() => (),
            }
            return Ok(());
        }
        let Ok((sitio, pulso)) = paso.toma.consultar(|t| t.entrar()).await? else {
            return Ok(());
        };
        let medidor = if paso.toma.consultar(|t| t.varias()).await? {
            Some(Medidor::nuevo(self.puente.clone(), datos.uuid.clone()))
        } else {
            None
        };
        let deja = sitio.consola.deja.subscribe();
        control.mandar(deja.borrow().manda);
        let mut orden = deja.clone();
        let obedece = async {
            while orden.changed().await.is_ok() {
                control.mandar(orden.borrow_and_update().manda);
            }
        };
        let portal = self.clone();
        let agente = Agente {
            abrir: Box::pin(async move {
                let fd = portal.grafico(&datos, "").await.map_err(io::Error::other)?;
                Rfb::abrir(fd, &[PORTAPAPELES, TAMANO]).await
            }),
            al_medir: medidor.as_ref().map(|m| {
                let m = m.0.clone();
                let f: Box<dyn Fn(Vec<Option<Monitor>>) + Send + Sync> = Box::new(move |l| {
                    m.send_replace(medidas(&l));
                });
                f
            }),
            comparte: Box::new(move || deja.borrow().comparte),
        };
        let limitan = paso.toma.limitan(pulso.clone());
        tokio::select! {
            _ = limitan => (),
            _ = spice::unir(cliente, maquina, saludo, &control, Some(agente)) => (),
            _ = obedece => (),
            _ = paso.toma.vigilar(&sitio.consola, pulso) => (),
        }
        Ok(())
    }

    async fn canal_rdp(
        self: Arc<Self>,
        mut cliente: TcpStream,
        ip: IpAddr,
        mut suelta: Suelta,
    ) -> Result<(), Error> {
        let d = timeout(SALUDO, leer_tpkt(&mut cliente, 11)).await??;
        let Some((mut canal, datos)) = self.paso(ficha_rdp(&d), "rdp", ip).await? else {
            return Ok(());
        };
        suelta.conocida()?;
        // Tras la ficha va qué seguridad admite el programa. Al escritorio solo le llega eso.
        let pide = d[11..]
            .windows(2)
            .position(|x| x == b"\r\n")
            .map_or(&[][..], |n| &d[13 + n..]);
        let Ok((maquina, respuesta)) = self.remoto(&datos, pide).await? else {
            return Ok(());
        };
        let Some(mut corte) = canal.empezar(None)? else {
            return Ok(());
        };
        cliente.write_all(&respuesta).await?;
        let (mut cl, mut ce) = cliente.split();
        let (mut ml, mut me) = tokio::io::split(maquina);
        let une = async {
            tokio::select! {
                _ = copiar(&mut cl, &mut me, None) => (),
                _ = copiar(&mut ml, &mut ce, None) => (),
            }
        };
        if !canal.principal {
            tokio::select! {
                _ = une => (),
                _ = corte.changed() => (),
            }
            return Ok(());
        }
        let toma = canal.paso.toma.clone();
        let Ok((sitio, pulso)) = toma.consultar(|t| t.entrar()).await? else {
            return Ok(());
        };
        let mut deja = sitio.consola.deja.subscribe();
        let limitan = toma.limitan(pulso.clone());
        tokio::select! {
            _ = limitan => (),
            _ = une => (),
            // Va cifrado de extremo a extremo y no se puede filtrar: quien deja de mandar se queda sin conexión.
            _ = deja.wait_for(|d| !d.manda) => (),
            _ = toma.vigilar(&sitio.consola, pulso) => (),
        }
        Ok(())
    }

    async fn grafico(&self, d: &Datos, tipo: &'static str) -> Result<OwnedFd, Error> {
        let (puente, uuid, vivo) = (self.puente.clone(), d.uuid.clone(), d.vivo);
        let abre = move || puente.grafico(&uuid, Some(vivo), tipo);
        Ok(tokio::task::spawn_blocking(abre).await???)
    }
    /// Su escritorio remoto, que ya ha contestado al saludo. Con libvirt es su puerto 3389, por un paso que se quita al momento.
    pub(super) async fn remoto(
        &self,
        d: &Datos,
        pide: &[u8],
    ) -> Result<Result<(Remoto, Vec<u8>), Respuesta>, Error> {
        let no = |m| Ok(Err(error(StatusCode::CONFLICT, m)));
        let mut paso = None;
        let s = if self.puente.real().is_none() {
            let (puente, uuid, vivo) = (self.puente.clone(), d.uuid.clone(), d.vivo);
            let abre = move || puente.grafico(&uuid, Some(vivo), "-rdp");
            match tokio::task::spawn_blocking(abre).await?? {
                Ok(fd) => Either::Left(conectar(fd)?),
                Err(m) => return no(m),
            }
        } else {
            let p = match self.puente.paso(&d.uuid, 3389).await {
                Ok(p) => paso.insert(p).puerto(),
                Err(Problema(m, codigo)) => {
                    return Ok(Err(error(StatusCode::from_u16(codigo)?, m)));
                }
            };
            match timeout(SALUDO_RDP, TcpStream::connect(("127.0.0.1", p))).await {
                Ok(Ok(s)) => {
                    s.set_nodelay(true)?;
                    Either::Right(s)
                }
                _ => return no(SIN_RDP),
            }
        };
        let r = saludar_rdp(s, pide).await;
        drop(paso);
        r.map_or_else(|_| no(SIN_RDP), |x| Ok(Ok(x)))
    }
}

type Remoto = Either<UnixStream, TcpStream>;

impl Toma {
    fn con_visor(&self, visor: &str) -> bool {
        self.visor.as_ref().is_some_and(|v| v.0 == visor)
    }
    /// Mientras llegue al escritorio y, si es suyo, mientras se pueda abrir así.
    pub(super) fn vale(&self, c: &Contexto<'_>, e: &escritorios::Ficha) -> Result<bool, Error> {
        Ok(match &self.visor {
            Some((v, _)) if c.persona.id == e.dueno => {
                visores::abre(c.bd, c.aula, &self.id)?.contains(v)
            }
            _ => true,
        })
    }
    fn sigue_valiendo(&self) -> Result<Option<Datos>, Error> {
        let r = self.repasar(|c, e| {
            Ok(if self.vale(c, e)? {
                Some(maquina(c, &self.id)?)
            } else {
                None
            })
        });
        match r {
            Ok(d) => Ok(d.flatten()),
            Err(Fallo::Interno(e)) => Err(e),
            Err(_) => Ok(None),
        }
    }
    fn deja(&self, que: &str) -> Result<bool, Error> {
        Ok(examen::sin(&self.portal.estado()?.bd.0, &self.id)?.tiene(que))
    }
    fn limitado(&self) -> Result<bool, Error> {
        Ok(examen::sin(&self.portal.estado()?.bd.0, &self.id)?.sin_programas())
    }
    /// Un programa abre un canal para cada cosa: si un examen empieza a limitar alguno, se corta la sesión y que vuelva a entrar.
    async fn limitan(self: &Arc<Self>, mut pulso: watch::Receiver<()>) {
        if !matches!(self.consultar(|t| t.limitado()).await, Ok(false)) {
            return std::future::pending().await;
        }
        loop {
            let _ = timeout(REPASO_LIMITES, pulso.changed()).await;
            pulso.borrow_and_update();
            if !matches!(self.consultar(|t| t.limitado()).await, Ok(false)) {
                return;
            }
        }
    }
    fn varias(&self) -> Result<bool, Error> {
        let x = visores::guardado(&self.portal.estado()?.bd.0, &self.id)?;
        Ok(x["pantallas"].as_i64().is_some_and(|n| n > 1))
    }
}

// Las pantallas adicionales
type Medidas = [i64; 16];
fn medidas(l: &[Option<Monitor>]) -> Medidas {
    let mut res = [0; 16];
    for (r, m) in res.as_chunks_mut::<4>().0.iter_mut().zip(l) {
        if let Some(m) = m {
            let pos = |n: i32| i64::from(n.max(0));
            *r = [
                i64::from(m.ancho & !7),
                i64::from(m.alto),
                pos(m.x),
                pos(m.y),
            ];
        }
    }
    res
}
/// Al soltarlo se apagan: el navegador solo enseña la primera, y no pueden quedar ventanas en las otras.
struct Medidor(watch::Sender<Medidas>);
impl Medidor {
    fn nuevo(puente: puente::Puente, uuid: String) -> Self {
        let (pone, mut mide) = watch::channel([0; 16]);
        tokio::spawn(async move {
            while mide.changed().await.is_ok() {
                while let Ok(Ok(())) = timeout(CALMA, mide.changed()).await {}
                let v = mide.borrow_and_update().map(|n| n.to_string());
                let (puente, uuid) = (puente.clone(), uuid.clone());
                // Sin agente dentro, se queda como está.
                let _ = tokio::task::spawn_blocking(move || {
                    let args = v.iter().map(String::as_str).collect::<Vec<_>>();
                    let canal = puente.agente(&uuid);
                    let _ = canal.and_then(|c| invitado::ejecutar(c, MAS_PANTALLAS, &args, 10.));
                })
                .await;
            }
        });
        Self(pone)
    }
}
impl Drop for Medidor {
    fn drop(&mut self) {
        self.0.send_replace([0; 16]);
    }
}

// Lo que llega de fuera
/// Un portátil que se duerme o pierde la wifi no se despide. A los dos minutos sin señal se da por ido, esté callado o con datos por recoger.
fn oir(escucha: &str, puerto: u16) -> io::Result<Vec<TcpListener>> {
    use rustix::net::sockopt;
    (escucha, puerto)
        .to_socket_addrs()?
        .map(|a: SocketAddr| {
            let s = std::net::TcpListener::bind(a)?;
            // Lo heredan las conexiones que acepta.
            sockopt::set_socket_keepalive(&s, true)?;
            sockopt::set_tcp_keepidle(&s, Duration::from_secs(60))?;
            sockopt::set_tcp_keepintvl(&s, Duration::from_secs(15))?;
            sockopt::set_tcp_keepcnt(&s, 4)?;
            sockopt::set_tcp_user_timeout(&s, 120_000)?;
            s.set_nonblocking(true)?;
            TcpListener::from_std(s)
        })
        .collect()
}

async fn leer_cabeza(lee: &mut (impl AsyncRead + Unpin)) -> io::Result<Vec<u8>> {
    let mut d = Vec::new();
    while !d.ends_with(b"\r\n\r\n") {
        if d.len() >= CABEZA {
            return Err(io::ErrorKind::InvalidData.into());
        }
        d.push(lee.read_u8().await?);
    }
    Ok(d)
}
fn hexadecimal(d: &[u8]) -> Option<&str> {
    let d = d.get(..48)?;
    let vale = d.iter().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    std::str::from_utf8(d).ok().filter(|_| vale)
}
/// `CONNECT pupitre-<ficha>:<puerto> HTTP/1.x`
fn ficha_spice(d: &[u8]) -> Option<&str> {
    let d = d.strip_prefix(b"CONNECT pupitre-")?;
    let ficha = hexadecimal(d)?;
    let resto = d[48..].strip_prefix(b":")?;
    let n = resto.iter().take_while(|b| b.is_ascii_digit()).count();
    let fin = &resto[n..];
    (n > 0 && (fin.starts_with(b" HTTP/1.0\r\n") || fin.starts_with(b" HTTP/1.1\r\n")))
        .then_some(ficha)
}
fn ficha_rdp(d: &[u8]) -> Option<&str> {
    const ANTES: &[u8] = b"pupitre-";
    let mut sitios = d[4..].windows(ANTES.len()).enumerate();
    sitios.find_map(|(n, x)| {
        (x == ANTES)
            .then(|| hexadecimal(&d[4 + n + ANTES.len()..]))
            .flatten()
    })
}
/// Un paquete entero, con su cabecera.
async fn leer_tpkt(lee: &mut (impl AsyncRead + Unpin), minimo: usize) -> io::Result<Vec<u8>> {
    let mut d = vec![0; 4];
    lee.read_exact(&mut d).await?;
    let largo = usize::from(u16::from_be_bytes([d[2], d[3]]));
    if d[0] != 3 || !(minimo..=1024).contains(&largo) {
        return Err(io::ErrorKind::InvalidData.into());
    }
    d.resize(largo, 0);
    lee.read_exact(&mut d[4..]).await?;
    Ok(d)
}
/// Saluda al escritorio remoto. Devuelve la conexión y la primera respuesta.
async fn saludar_rdp(mut s: Remoto, pide: &[u8]) -> io::Result<(Remoto, Vec<u8>)> {
    let n = u8::try_from(6 + pide.len()).map_err(io::Error::other)?;
    let [alto, bajo] = (u16::from(n) + 5).to_be_bytes();
    let mut d = vec![3, 0, alto, bajo, n, 0xe0, 0, 0, 0, 0, 0];
    d.extend(pide);
    s.write_all(&d).await?;
    let r = timeout(SALUDO_RDP, leer_tpkt(&mut s, 7)).await??;
    Ok((s, r))
}

#[test]
fn nombres_y_direcciones() {
    assert_eq!(archivo("  Año_1: «ñ»/..  "), "Año_1 ñ");
    assert_eq!(archivo("../"), "escritorio");
    assert_eq!(limpio("a\nb\u{202e}c\u{a0}d e"), "abcd e");
    for (host, sale) in [
        ("Aula.es:8080", Some("aula.es")),
        ("[::1]:80", Some("[::1]")),
        ("[::1", None),
        ("a@b.es", Some("b.es")),
        ("a_b", None),
        ("", None),
        ("a\r\nb", None),
    ] {
        assert_eq!(servidor(host).as_deref(), sale, "{host}");
    }
    let f = "0123456789abcdef".repeat(3);
    let c = |x: &str| ficha_spice(x.as_bytes()).is_some();
    assert!(c(&format!("CONNECT pupitre-{f}:5900 HTTP/1.1\r\n\r\n")));
    assert!(!c(&format!("CONNECT pupitre-{f}: HTTP/1.1\r\n\r\n")));
    assert!(!c(&format!("CONNECT pupitre-{f}0:1 HTTP/1.1\r\n\r\n")));
    assert!(!c(&format!("CONNECT pupitre-{f}:1 HTTP/1.2\r\n\r\n")));
    let r = format!("....pupitre-0 pupitre-{f}\r\n");
    assert_eq!(ficha_rdp(r.as_bytes()), Some(f.as_str()));
    assert_eq!(ficha_rdp(b"....pupitre-"), None);
}

#[test]
fn escritorio_remoto_con_libvirt() -> Result<(), Error> {
    use crate::motor::pruebas::{de_mentira, tres};
    use std::io::{Read, Write};
    let t = tempfile::tempdir()?;
    let mut portal = equipo::portal_de_prueba(t.path(), "")?;
    // Contesta al saludo y devuelve lo que le digan. La segunda vez corta a medias.
    let oye = std::net::TcpListener::bind(("127.0.0.1", 0))?;
    let puerto = oye.local_addr()?.port();
    let maquina = std::thread::spawn(move || -> io::Result<()> {
        let mut d = [0; 19];
        let mut s = oye.accept()?.0;
        s.read_exact(&mut d)?;
        s.write_all(&[3, 0, 0, 11, 6, 0xd0, 0, 0, 0, 0, 0])?;
        s.read_exact(&mut d[..4])?;
        s.write_all(&d[..4])?;
        let mut s = oye.accept()?.0;
        s.read_exact(&mut d)?;
        s.write_all(&[3, 0, 0, 11, 6])
    });
    let (f, m) = de_mentira(tres(json!({"puerto":puerto})), json!({}))?;
    portal.puente = puente::Puente::Real(m);
    let quitados = || {
        let l = f.diario("monitor").into_iter();
        l.filter(|x| x[1].to_string().contains("hostfwd_remove"))
            .count()
    };
    let espera = async |n| {
        let fin = Instant::now() + Duration::from_secs(8);
        while quitados() < n {
            assert!(Instant::now() < fin, "el paso sigue abierto");
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
    };
    let de = |uuid: &str| Datos {
        uuid: uuid.into(),
        vivo: true,
    };
    let pide = [1, 0, 8, 0, 3, 0, 0, 0];
    let hilo = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()?;
    hilo.block_on(async {
        let Ok((mut s, r)) = portal.remoto(&de("a"), &pide).await? else {
            return Err("No ha contestado.".into());
        };
        assert_eq!((r.len(), r[5]), (11, 0xd0));
        espera(1).await;
        // Lo ya conectado sigue aunque el paso se haya quitado.
        s.write_all(b"hola").await?;
        let mut d = [0; 4];
        timeout(SALUDO, s.read_exact(&mut d)).await??;
        assert_eq!(&d, b"hola");
        let codigo = async |u| -> Result<Option<u16>, Error> {
            let r = portal.remoto(&de(u), &pide).await?;
            Ok(r.err().map(|r| r.status().as_u16()))
        };
        assert_eq!(codigo("a").await?, Some(409));
        espera(2).await;
        // Nadie escucha ya en la máquina.
        assert_eq!(codigo("a").await?, Some(409));
        espera(3).await;
        assert_eq!(codigo("nada").await?, Some(409));
        assert_eq!(codigo("c").await?, Some(504));
        assert_eq!(f.diario("monitor").len(), 6);
        Ok::<_, Error>(())
    })?;
    maquina.join().map_err(|_| "La máquina ha fallado.")??;
    Ok(())
}
