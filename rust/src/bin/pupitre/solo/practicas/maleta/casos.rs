//! Los tres casos de la maleta forense: registros y archivos inventados, con los datos de cada persona sacados de su semilla.
//! Todo es ASCII y solo texto. Las direcciones son las reservadas para documentacion y los nombres no son de nadie.
use crate::sesion;
use chrono::{Days, NaiveDate, NaiveDateTime, TimeDelta};
use std::fmt::Write as _;

/// Identificador, título y de qué va, para elegirlo.
pub(super) const CASOS: [(&str, &str, &str); 3] = [
    (
        "cuenta",
        "La cuenta que no era de nadie",
        "Alguien adivinó una contraseña débil y dejó una cuenta nueva. Registros de acceso.",
    ),
    (
        "portada",
        "La portada cambiada",
        "La web de una academia enseña un teléfono que no es el suyo. Registros del servidor y fechas.",
    ),
    (
        "borrado",
        "Los archivos que faltan",
        "Faltan documentos de una empresa. Historial, papelera y tareas programadas.",
    ),
];

pub(super) fn ficha(id: &str) -> Option<(&'static str, &'static str, &'static str)> {
    CASOS.into_iter().find(|x| x.0 == id)
}

const COMUN: &str = "\n\nLas pruebas son una copia de lo que había en el equipo afectado y están en /srv/maleta. Las fechas de modificación de sus archivos son las del equipo (las de cambio de inodo, no: son de cuando se preparó el caso).\n\nAntes de tocar nada, sella las pruebas que recojas: calcula su resumen con «sha256sum archivo» y apúntalo en Prácticas. Si después alguien cambia el archivo, el resumen ya no coincide: eso es la cadena de custodia. Trabaja sobre copias.\n\nResponde las preguntas en Prácticas, en el portal. Las horas, como HH:MM. Al final, escribe tus conclusiones.";

pub(super) fn enunciado(id: &str) -> String {
    let suyo = match id {
        "cuenta" => {
            "En el servidor de una gestoría ha aparecido una cuenta que nadie reconoce. Averigua por dónde entraron, cuándo y qué dejaron hecho."
        }
        "portada" => {
            "La web de una academia muestra un teléfono que no es el suyo. Averigua quién cambió la portada, cuándo y desde dónde."
        }
        _ => {
            "Una empresa ha perdido documentos y sospecha de alguien de dentro. Averigua quién fue, desde dónde, qué borró y qué dejó preparado."
        }
    };
    format!("{suyo}{COMUN}")
}

#[derive(Clone, Copy)]
pub(super) enum Tipo {
    /// Sin distinguir mayúsculas.
    Texto,
    Ip,
    /// Con margen de unos minutos.
    Hora,
    Numero,
    Telefono,
    /// Vale con la ruta o solo con el nombre.
    Archivo,
}

pub(super) struct Pregunta {
    pub id: &'static str,
    pub texto: &'static str,
    pub ayuda: &'static str,
    pub tipo: Tipo,
    pub respuesta: String,
    /// La solución explicada, con los datos de esa persona.
    pub como: String,
}

pub(super) struct Archivo {
    pub ruta: String,
    pub texto: String,
    /// «AAAA-MM-DD HH:MM:SS», la fecha de modificación que se le pone.
    pub cuando: String,
}

pub(super) struct Caso {
    pub archivos: Vec<Archivo>,
    pub preguntas: Vec<Pregunta>,
}

/// Números que salen siempre igual de la misma semilla.
struct Azar<'a> {
    semilla: &'a str,
    n: u32,
}
impl Azar<'_> {
    fn num(&mut self, de: u32, a: u32) -> u32 {
        self.n += 1;
        let h = sesion::sha256(&format!("{}|{}", self.semilla, self.n));
        de + u32::from_str_radix(&h[..8], 16).unwrap_or(0) % (a - de + 1)
    }
    /// `n` distintos, en orden al azar.
    fn varios(&mut self, l: &[&str], n: usize) -> Vec<String> {
        let mut quedan = l.to_vec();
        (0..n.min(l.len()))
            .map(|_| {
                let i = self.num(0, quedan.len() as u32 - 1) as usize;
                quedan.swap_remove(i).to_owned()
            })
            .collect()
    }
    /// Direcciones distintas de una de las tres redes de documentacion.
    fn ips(&mut self, redes: &[&str], n: usize) -> Vec<String> {
        let mut l: Vec<String> = vec![];
        while l.len() < n {
            let red = redes[self.num(0, redes.len() as u32 - 1) as usize];
            let ip = format!("{red}.{}", self.num(2, 250));
            if !l.contains(&ip) {
                l.push(ip);
            }
        }
        l
    }
}
const OFICINA: [&str; 1] = ["192.0.2"];
const FUERA: [&str; 2] = ["198.51.100", "203.0.113"];
const GENTE: [&str; 20] = [
    "alba", "bruno", "carla", "dario", "elena", "fabio", "gala", "hugo", "irene", "joel", "lara",
    "marc", "nadia", "oriol", "paula", "ruben", "sara", "teo", "vera", "victor",
];

/// Segundos desde las 00:00 de dos dias antes del incidente. El dia 2 es el del incidente.
struct Reloj(NaiveDateTime);
impl Reloj {
    fn fecha(&self, s: u32) -> String {
        let t = self.0 + TimeDelta::seconds(i64::from(s));
        t.format("%Y-%m-%d %H:%M:%S").to_string()
    }
    fn iso(&self, s: u32) -> String {
        self.fecha(s).replace(' ', "T")
    }
}
const fn a_las(dia: u32, h: u32, m: u32) -> u32 {
    dia * 86400 + h * 3600 + m * 60
}
/// `HH:MM`
fn hora(s: u32) -> String {
    format!("{:02}:{:02}", s % 86400 / 3600, s % 3600 / 60)
}

/// Lineas de un registro, que se ordenan por hora antes de escribirlas.
#[derive(Default)]
struct Registro(Vec<(u32, String)>);
impl Registro {
    fn pon(&mut self, cuando: u32, linea: String) {
        self.0.push((cuando, linea));
    }
    fn archivo(mut self, r: &Reloj, ruta: &str, forma: impl Fn(&str, &str) -> String) -> Archivo {
        self.0.sort_by_key(|x| x.0);
        let ultima = self.0.last().map_or(0, |x| x.0);
        let mut texto = String::new();
        for (cuando, linea) in &self.0 {
            let _ = writeln!(texto, "{}", forma(&r.iso(*cuando), linea));
        }
        Archivo {
            ruta: ruta.into(),
            texto,
            cuando: r.fecha(ultima),
        }
    }
}
fn archivo(r: &Reloj, ruta: impl Into<String>, cuando: u32, texto: impl Into<String>) -> Archivo {
    Archivo {
        ruta: ruta.into(),
        texto: texto.into(),
        cuando: r.fecha(cuando),
    }
}
fn pregunta(
    id: &'static str,
    texto: &'static str,
    tipo: Tipo,
    respuesta: impl Into<String>,
    como: String,
) -> Pregunta {
    let ayuda = match tipo {
        Tipo::Texto => "Un nombre de usuario",
        Tipo::Ip => "Una dirección IP",
        Tipo::Hora => "HH:MM",
        Tipo::Numero => "Un número",
        Tipo::Telefono => "Un teléfono",
        Tipo::Archivo => "Un nombre de archivo",
    };
    Pregunta {
        id,
        texto,
        ayuda,
        tipo,
        respuesta: respuesta.into(),
        como,
    }
}

/// `base`: el dia en que se repartio; el incidente es unos dias antes.
pub(super) fn montar(id: &str, semilla: &str, base: NaiveDate) -> Option<Caso> {
    let mut z = Azar { semilla, n: 0 };
    let dia = base.checked_sub_days(Days::new(u64::from(z.num(3, 6))))?;
    let r = Reloj(dia.checked_sub_days(Days::new(2))?.and_hms_opt(0, 0, 0)?);
    match id {
        "cuenta" => Some(cuenta(&mut z, &r)),
        "portada" => Some(portada(&mut z, &r)),
        "borrado" => Some(borrado(&mut z, &r)),
        _ => None,
    }
}

fn leeme(r: &Reloj, que: &str, donde: &str) -> Archivo {
    let t = format!(
        "COPIA DE PRUEBAS - todo lo que hay aqui es inventado para la clase.\n\n{que}\n\nDonde mirar:\n{donde}\nNo cambies estos archivos: copialos a tu carpeta antes de trabajar con ellos.\n"
    );
    archivo(r, "LEEME.txt", a_las(3, 9, 0), t)
}

fn cuenta(z: &mut Azar<'_>, r: &Reloj) -> Caso {
    let gente = z.varios(&GENTE, 6);
    let (victima, jefa) = (gente[0].clone(), gente[1].clone());
    let casa = z.ips(&OFICINA, 6);
    let fuera = z.ips(&FUERA, 6);
    let mala = fuera[0].clone();
    let nueva = z.varios(
        &[
            "soporte",
            "sysadm",
            "svc_copia",
            "monitor",
            "tecnico",
            "auditor",
            "actualiza",
            "impresora",
        ],
        1,
    )[0]
    .clone();
    let becaria = z.varios(&["practicas", "becario", "recepcion", "invitado2"], 1)[0].clone();
    let mut auth = Registro::default();
    let mut pid = z.num(400, 900);
    let mut sesion_de = |z: &mut Azar<'_>, auth: &mut Registro, t: u32, quien: &str, ip: &str| {
        pid += z.num(3, 40);
        let puerto = z.num(40000, 60000);
        auth.pon(
            t,
            format!("sshd[{pid}]: Accepted password for {quien} from {ip} port {puerto} ssh2"),
        );
        auth.pon(
            t + 1,
            format!("sshd[{pid}]: pam_unix(sshd:session): session opened for user {quien}"),
        );
        let fin = t + z.num(900, 21000);
        auth.pon(
            fin,
            format!("sshd[{pid}]: pam_unix(sshd:session): session closed for user {quien}"),
        );
    };
    for dia in 0..3 {
        for (i, quien) in gente.iter().enumerate() {
            let t = a_las(dia, 8, 0) + z.num(0, 5400);
            sesion_de(z, &mut auth, t, quien, &casa[i]);
        }
    }
    // Ruido de fondo: intentos desde fuera que no llegan a nada.
    for dia in 0..3 {
        for ip in &fuera[1..] {
            let mut t = a_las(dia, 0, 0) + z.num(0, 80000);
            let p = z.num(2000, 9000);
            for _ in 0..z.num(2, 9) {
                t += z.num(2, 30);
                let quien =
                    z.varios(&["root", "admin", "test", "oracle", "pi", "git"], 1)[0].clone();
                let invalido = if quien == "root" { "" } else { "invalid user " };
                let puerto = z.num(40000, 60000);
                auth.pon(t, format!("sshd[{p}]: Failed password for {invalido}{quien} from {ip} port {puerto} ssh2"));
            }
        }
    }
    // Una cuenta que si es legitima, para no quedarse con la primera que aparezca.
    let alta = a_las(1, 10, 0) + z.num(0, 3600);
    auth.pon(alta, format!("sudo: {jefa} : TTY=pts/0 ; PWD=/home/{jefa} ; USER=root ; COMMAND=/usr/sbin/useradd -m -s /bin/bash {becaria}"));
    auth.pon(alta + 1, format!("useradd[{}]: new user: name={becaria}, UID=1006, GID=1006, home=/home/{becaria}, shell=/bin/bash", z.num(3000, 9000)));
    // El ataque.
    let mut t = a_las(2, 1, 0) + z.num(0, 14000);
    let p = z.num(9000, 9900);
    for quien in z.varios(&["admin", "test", "usuario", "backup", "ftp"], 3) {
        t += z.num(3, 9);
        let puerto = z.num(40000, 60000);
        auth.pon(
            t,
            format!(
                "sshd[{p}]: Failed password for invalid user {quien} from {mala} port {puerto} ssh2"
            ),
        );
    }
    let fallos = z.num(23, 48);
    for i in 0..fallos {
        t += z.num(3, 11);
        let puerto = z.num(40000, 60000);
        auth.pon(
            t,
            format!(
                "sshd[{}]: Failed password for {victima} from {mala} port {puerto} ssh2",
                p + 1 + i / 4
            ),
        );
    }
    let dentro = t + z.num(4, 12);
    let puerto = z.num(40000, 60000);
    auth.pon(
        dentro,
        format!(
            "sshd[{}]: Accepted password for {victima} from {mala} port {puerto} ssh2",
            p + 20
        ),
    );
    auth.pon(
        dentro + 1,
        format!(
            "sshd[{}]: pam_unix(sshd:session): session opened for user {victima}",
            p + 20
        ),
    );
    let crea = dentro + z.num(60, 240);
    let orden = |cmd: &str| {
        format!("sudo: {victima} : TTY=pts/1 ; PWD=/home/{victima} ; USER=root ; COMMAND={cmd}")
    };
    auth.pon(
        crea,
        orden(&format!("/usr/sbin/useradd -m -s /bin/bash {nueva}")),
    );
    auth.pon(crea + 1, format!("useradd[{}]: new user: name={nueva}, UID=1007, GID=1007, home=/home/{nueva}, shell=/bin/bash", p + 33));
    auth.pon(crea + 25, orden(&format!("/usr/bin/passwd {nueva}")));
    let grupo = crea + z.num(40, 90);
    auth.pon(grupo, orden(&format!("/usr/sbin/usermod -aG sudo {nueva}")));
    let sale = grupo + z.num(60, 300);
    auth.pon(
        sale,
        format!(
            "sshd[{}]: pam_unix(sshd:session): session closed for user {victima}",
            p + 20
        ),
    );
    let vuelve = sale + z.num(600, 2400);
    let puerto = z.num(40000, 60000);
    auth.pon(
        vuelve,
        format!(
            "sshd[{}]: Accepted password for {nueva} from {mala} port {puerto} ssh2",
            p + 51
        ),
    );

    let mut passwd = String::from(
        "root:x:0:0:root:/root:/bin/bash\ndaemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\nwww-data:x:33:33:www-data:/var/www:/usr/sbin/nologin\nsshd:x:101:65534::/run/sshd:/usr/sbin/nologin\n",
    );
    let todas = gente
        .iter()
        .cloned()
        .chain([becaria.clone(), nueva.clone()]);
    for (i, q) in todas.enumerate() {
        let uid = 1000 + i;
        let _ = writeln!(passwd, "{q}:x:{uid}:{uid}::/home/{q}:/bin/bash");
    }
    let grupos = format!(
        "root:x:0:\nsudo:x:27:{jefa},{victima},{nueva}\nwww-data:x:33:\nusers:x:100:{}\n",
        gente.join(",")
    );
    let mut archivos = vec![
        leeme(
            r,
            "Servidor srv-gestoria. Ha aparecido una cuenta que nadie reconoce.",
            "var/log/auth.log  quien ha entrado y desde donde\netc/passwd        las cuentas\netc/group         los grupos\nhome/             lo que ha escrito cada cual\n",
        ),
        auth.archivo(r, "var/log/auth.log", |t, l| {
            format!("{t} srv-gestoria {l}")
        }),
        archivo(r, "etc/passwd", crea + 1, passwd),
        archivo(r, "etc/group", grupo, grupos),
    ];
    let rutina = [
        "ls",
        "cd /srv/datos",
        "ls -l",
        "df -h",
        "nano notas.txt",
        "cat notas.txt",
        "exit",
    ];
    for (i, q) in gente.iter().enumerate() {
        let mut h: String = rutina
            .iter()
            .skip(i % 3)
            .map(|x| format!("{x}\n"))
            .collect();
        let mut cuando = a_las(2, 14, 0) + z.num(0, 9000);
        if *q == victima {
            let _ = writeln!(
                h,
                "id\nsudo useradd -m -s /bin/bash {nueva}\nsudo passwd {nueva}\nsudo usermod -aG sudo {nueva}\nexit"
            );
            cuando = sale;
        }
        archivos.push(archivo(r, format!("home/{q}/.bash_history"), cuando, h));
    }
    archivos.push(archivo(
        r,
        format!("home/{nueva}/.bash_history"),
        vuelve + 300,
        "whoami\nls /home\ncat /etc/group\n",
    ));
    let preguntas = vec![
        pregunta(
            "usuario",
            "¿En qué cuenta adivinaron la contraseña?",
            Tipo::Texto,
            victima.clone(),
            format!(
                "En var/log/auth.log hay {fallos} «Failed password for {victima}» seguidos desde {mala} y después un «Accepted password»: esa cuenta es {victima}."
            ),
        ),
        pregunta(
            "ip",
            "¿Desde qué dirección IP entraron?",
            Tipo::Ip,
            mala.clone(),
            format!(
                "La misma dirección falla muchas veces y acaba entrando: {mala}. Las demás prueban cuentas y nunca pasan."
            ),
        ),
        pregunta(
            "hora",
            "¿A qué hora consiguieron entrar?",
            Tipo::Hora,
            hora(dentro),
            format!(
                "El primer «Accepted password for {victima}» desde {mala} es de las {}.",
                hora(dentro)
            ),
        ),
        pregunta(
            "fallos",
            "¿Cuántas veces fallaron la contraseña de esa cuenta antes de acertar?",
            Tipo::Numero,
            fallos.to_string(),
            format!(
                "«grep -c 'Failed password for {victima} from {mala}' var/log/auth.log» da {fallos}."
            ),
        ),
        pregunta(
            "nueva",
            "¿Qué cuenta nueva crearon?",
            Tipo::Texto,
            nueva.clone(),
            format!(
                "Con la sesión de {victima} se ejecutó «useradd {nueva}» y «usermod -aG sudo {nueva}». La cuenta {becaria} la creó {jefa} por la mañana y es legítima."
            ),
        ),
    ];
    Caso {
        archivos,
        preguntas,
    }
}

fn portada(z: &mut Azar<'_>, r: &Reloj) -> Caso {
    let editores = z.varios(&GENTE, 4);
    let robada = editores[0].clone();
    let casa = z.ips(&OFICINA, 4);
    let fuera = z.ips(&FUERA, 9);
    let mala = fuera[0].clone();
    let telefono = |z: &mut Azar<'_>| format!("900 {} {}", z.num(100, 999), z.num(100, 999));
    let bueno = telefono(z);
    let mut falso = telefono(z);
    while falso == bueno {
        falso = telefono(z);
    }
    let (mut web, mut panel) = (Registro::default(), Registro::default());
    let pide = |z: &mut Azar<'_>, web: &mut Registro, t: u32, ip: &str, que: &str, codigo: u32| {
        web.pon(t, format!("{ip}|{que}|{codigo}|{}", z.num(180, 9000)));
    };
    for dia in 0..3 {
        for _ in 0..40 {
            let t = a_las(dia, 7, 0) + z.num(0, 57000);
            let ip = fuera[z.num(1, 8) as usize].clone();
            let que = z.varios(
                &[
                    "GET / HTTP/1.1",
                    "GET /horarios.html HTTP/1.1",
                    "GET /contacto.html HTTP/1.1",
                    "GET /estilo.css HTTP/1.1",
                    "GET /noticias.html HTTP/1.1",
                ],
                1,
            )[0]
            .clone();
            pide(z, &mut web, t, &ip, &que, 200);
        }
    }
    let mut n = z.num(1000, 4000);
    // Guardados legitimos: uno tambien de la portada, el dia anterior.
    for (quien, dia, pagina) in [
        (1, 0, "noticias"),
        (2, 1, "index"),
        (3, 2, "horarios"),
        (0, 1, "noticias"),
    ] {
        let t = a_las(dia, 9, 0) + z.num(0, 28000);
        n += z.num(5, 90);
        let u = &editores[quien];
        pide(
            z,
            &mut web,
            t,
            &casa[quien],
            "POST /panel/entrar HTTP/1.1",
            302,
        );
        panel.pon(t, format!("sesion s-{n} abierta usuario={u}"));
        pide(
            z,
            &mut web,
            t + 40,
            &casa[quien],
            &format!("GET /panel/editar?pagina={pagina} HTTP/1.1"),
            200,
        );
        pide(
            z,
            &mut web,
            t + 200,
            &casa[quien],
            &format!("POST /panel/guardar?pagina={pagina} HTTP/1.1"),
            200,
        );
        panel.pon(t + 200, format!("sesion s-{n} guardada pagina={pagina}"));
        panel.pon(t + 320, format!("sesion s-{n} cerrada"));
    }
    let mut t = a_las(2, 0, 30) + z.num(0, 19000);
    let fallos = z.num(7, 19);
    for _ in 0..fallos {
        t += z.num(4, 15);
        pide(z, &mut web, t, &mala, "POST /panel/entrar HTTP/1.1", 401);
        panel.pon(t, format!("acceso fallido usuario={robada}"));
    }
    t += z.num(5, 20);
    n += z.num(5, 90);
    pide(z, &mut web, t, &mala, "POST /panel/entrar HTTP/1.1", 302);
    panel.pon(t, format!("sesion s-{n} abierta usuario={robada}"));
    pide(
        z,
        &mut web,
        t + 30,
        &mala,
        "GET /panel/editar?pagina=index HTTP/1.1",
        200,
    );
    let guarda = t + z.num(120, 420);
    pide(
        z,
        &mut web,
        guarda,
        &mala,
        "POST /panel/guardar?pagina=index HTTP/1.1",
        200,
    );
    panel.pon(guarda, format!("sesion s-{n} guardada pagina=index"));
    panel.pon(guarda + 45, format!("sesion s-{n} cerrada"));
    pide(z, &mut web, guarda + 20, &mala, "GET / HTTP/1.1", 200);

    let pagina = |tel: &str| {
        format!(
            "<!doctype html>\n<html lang=\"es\">\n<head><title>Academia Los Naranjos</title><link rel=\"stylesheet\" href=\"estilo.css\"></head>\n<body>\n<h1>Academia Los Naranjos</h1>\n<p>Clases de repaso por las tardes.</p>\n<p>Matricula abierta. Llamanos al <strong>{tel}</strong>.</p>\n<p><a href=\"horarios.html\">Horarios</a> | <a href=\"contacto.html\">Contacto</a></p>\n</body>\n</html>\n"
        )
    };
    let simple = |titulo: &str, texto: &str| {
        format!(
            "<!doctype html>\n<html lang=\"es\">\n<head><title>{titulo}</title></head>\n<body>\n<h1>{titulo}</h1>\n<p>{texto}</p>\n</body>\n</html>\n"
        )
    };
    let antigua = a_las(1, 2, 0);
    let archivos = vec![
        leeme(
            r,
            "Servidor web-academia. La portada muestra un telefono que no es el de la academia.",
            "var/www/html/           la web tal como esta ahora\nvar/backups/web/        la copia de la noche anterior\nvar/log/web/access.log  que se ha pedido al servidor y desde donde\nvar/log/web/panel.log   lo que ha apuntado el panel de edicion\n",
        ),
        web.archivo(r, "var/log/web/access.log", |t, l| {
            let mut x = l.split('|');
            let (ip, que, codigo, bytes) = (
                x.next().unwrap_or(""),
                x.next().unwrap_or(""),
                x.next().unwrap_or(""),
                x.next().unwrap_or(""),
            );
            format!("{ip} - - [{t}] \"{que}\" {codigo} {bytes}")
        }),
        panel.archivo(r, "var/log/web/panel.log", |t, l| format!("{t} panel: {l}")),
        archivo(r, "var/www/html/index.html", guarda, pagina(&falso)),
        archivo(
            r,
            "var/www/html/horarios.html",
            a_las(2, 9, 30),
            simple("Horarios", "De lunes a jueves, de 16:00 a 20:00."),
        ),
        archivo(
            r,
            "var/www/html/contacto.html",
            a_las(0, 11, 0),
            simple("Contacto", "Calle de Ejemplo, 1."),
        ),
        archivo(
            r,
            "var/www/html/estilo.css",
            a_las(0, 8, 0),
            "body { font-family: sans-serif; max-width: 40rem; margin: auto; }\n",
        ),
        archivo(r, "var/backups/web/index.html", antigua, pagina(&bueno)),
    ];
    let preguntas = vec![
        pregunta(
            "telefono",
            "¿Qué teléfono pusieron en la portada?",
            Tipo::Telefono,
            falso.clone(),
            format!(
                "Compara var/www/html/index.html con la copia de var/backups/web: el bueno era {bueno} y ahora pone {falso}."
            ),
        ),
        pregunta(
            "hora",
            "¿A qué hora se cambió la portada?",
            Tipo::Hora,
            hora(guarda),
            format!(
                "La fecha de modificación de index.html («ls -l --time-style=full-iso») y el «POST /panel/guardar?pagina=index» coinciden: las {}.",
                hora(guarda)
            ),
        ),
        pregunta(
            "usuario",
            "¿Con qué cuenta del panel se hizo el cambio?",
            Tipo::Texto,
            robada.clone(),
            format!(
                "En var/log/web/panel.log, la sesión que guarda index a esa hora la abrió {robada}."
            ),
        ),
        pregunta(
            "ip",
            "¿Desde qué dirección IP se hizo?",
            Tipo::Ip,
            mala.clone(),
            format!(
                "En var/log/web/access.log, ese guardado viene de {mala}, que no es ninguna de las direcciones de la oficina."
            ),
        ),
        pregunta(
            "fallos",
            "¿Cuántas veces falló la contraseña desde esa dirección antes de entrar?",
            Tipo::Numero,
            fallos.to_string(),
            format!(
                "Hay {fallos} respuestas 401 a «POST /panel/entrar» desde {mala} antes del 302."
            ),
        ),
    ];
    Caso {
        archivos,
        preguntas,
    }
}

fn borrado(z: &mut Azar<'_>, r: &Reloj) -> Caso {
    let gente = z.varios(&GENTE, 5);
    let (quien, otra) = (gente[0].clone(), gente[1].clone());
    let casa = z.ips(&OFICINA, 5);
    let fuera = z.ips(&FUERA, 2).swap_remove(0);
    let clientes = z.varios(
        &[
            "naranjos",
            "molinos",
            "acacias",
            "fuentes",
            "robles",
            "almendros",
            "olivos",
            "pinares",
        ],
        5,
    );
    let zona = z.varios(&["norte", "sur", "este", "oeste", "centro"], 3);
    let num = z.num(100, 989);
    let presupuesto = format!("presupuesto-{}-{num}.txt", clientes[0]);
    let lista = format!("clientes-{}-{}.csv", zona[0], z.num(10, 99));
    let mut auth = Registro::default();
    let mut pid = z.num(500, 900);
    for dia in 0..3 {
        for (i, q) in gente.iter().enumerate() {
            let t = a_las(dia, 8, 0) + z.num(0, 3600);
            pid += z.num(3, 40);
            let puerto = z.num(40000, 60000);
            auth.pon(
                t,
                format!(
                    "sshd[{pid}]: Accepted password for {q} from {} port {puerto} ssh2",
                    casa[i]
                ),
            );
            auth.pon(
                t + z.num(25000, 32000),
                format!("sshd[{pid}]: pam_unix(sshd:session): session closed for user {q}"),
            );
        }
    }
    let entra = a_las(2, 19, 30) + z.num(0, 9000);
    let puerto = z.num(40000, 60000);
    auth.pon(
        entra,
        format!(
            "sshd[{}]: Accepted password for {quien} from {fuera} port {puerto} ssh2",
            pid + 80
        ),
    );
    let tira = entra + z.num(120, 600);
    let borra = tira + z.num(90, 400);
    let programa = borra + z.num(90, 400);
    let sale = programa + z.num(60, 300);
    auth.pon(
        programa,
        format!("crontab[{}]: ({quien}) REPLACE ({quien})", pid + 91),
    );
    auth.pon(
        sale,
        format!(
            "sshd[{}]: pam_unix(sshd:session): session closed for user {quien}",
            pid + 80
        ),
    );
    let (cron_h, cron_m) = (z.num(1, 5), z.num(0, 59));

    let historial = format!(
        "cd /srv/empresa/presupuestos\nls -l\ngio trash {presupuesto}\ncd /srv/empresa/clientes\nls\nrm {lista}\ncrontab -e\nexit\n"
    );
    let basura = |nombre: &str, carpeta: &str, cuando: u32| {
        format!(
            "[Trash Info]\nPath=/srv/empresa/{carpeta}/{nombre}\nDeletionDate={}\n",
            r.iso(cuando)
        )
    };
    let papelera = format!("home/{quien}/.local/share/Trash");
    let vieja = format!("home/{otra}/.local/share/Trash");
    let borrador = format!("borrador-{}.txt", clientes[1]);
    let hoja = |c: &str, n: u32| {
        format!(
            "PRESUPUESTO {n}\nCliente: {c}\nConcepto: mantenimiento anual\nImporte: {}00 EUR\n",
            12 + n % 30
        )
    };
    let mut archivos = vec![
        leeme(
            r,
            "Servidor de ficheros de una empresa. Faltan documentos desde una tarde.",
            "var/log/auth.log          quien ha entrado y desde donde\nhome/*/.bash_history      lo que ha escrito cada cual\nhome/*/.local/share/Trash la papelera de cada cual (files e info)\nvar/spool/cron/crontabs/  las tareas programadas\nsrv/empresa/              los documentos que quedan\n",
        ),
        auth.archivo(r, "var/log/auth.log", |t, l| {
            format!("{t} srv-ficheros {l}")
        }),
        archivo(
            r,
            format!("{papelera}/files/{presupuesto}"),
            a_las(0, 12, 0),
            hoja(&clientes[0], num),
        ),
        archivo(
            r,
            format!("{papelera}/info/{presupuesto}.trashinfo"),
            tira,
            basura(&presupuesto, "presupuestos", tira),
        ),
        archivo(
            r,
            format!("{vieja}/files/{borrador}"),
            a_las(0, 9, 0),
            "Borrador antiguo, ya no sirve.\n",
        ),
        archivo(
            r,
            format!("{vieja}/info/{borrador}.trashinfo"),
            a_las(0, 9, 20),
            basura(&borrador, "presupuestos", a_las(0, 9, 20)),
        ),
        archivo(
            r,
            format!("var/spool/cron/crontabs/{quien}"),
            programa,
            format!(
                "# m h dom mon dow command\n{cron_m} {cron_h} * * * find /srv/empresa/copias -type f -delete\n"
            ),
        ),
        archivo(
            r,
            format!("var/spool/cron/crontabs/{otra}"),
            a_las(0, 10, 0),
            "# m h dom mon dow command\n0 22 * * 1-5 tar -czf /srv/empresa/copias/diaria.tar.gz /srv/empresa/clientes\n",
        ),
        archivo(
            r,
            format!(
                "srv/empresa/presupuestos/presupuesto-{}-{}.txt",
                clientes[2],
                num + 1
            ),
            a_las(1, 11, 0),
            hoja(&clientes[2], num + 1),
        ),
        archivo(
            r,
            format!(
                "srv/empresa/presupuestos/presupuesto-{}-{}.txt",
                clientes[3],
                num + 2
            ),
            a_las(1, 16, 0),
            hoja(&clientes[3], num + 2),
        ),
        archivo(
            r,
            format!("srv/empresa/clientes/clientes-{}.csv", zona[1]),
            a_las(0, 13, 0),
            format!(
                "cliente,contacto\n{},recepcion\n{},compras\n",
                clientes[2], clientes[3]
            ),
        ),
        archivo(
            r,
            format!("srv/empresa/clientes/clientes-{}.csv", zona[2]),
            a_las(1, 13, 0),
            format!("cliente,contacto\n{},gerencia\n", clientes[4]),
        ),
        archivo(
            r,
            "srv/empresa/copias/LEEME.txt",
            a_las(0, 8, 0),
            "Aqui se guardan las copias de cada tarde.\n",
        ),
    ];
    for (i, q) in gente.iter().enumerate() {
        let (h, cuando) = if i == 0 {
            (historial.clone(), sale)
        } else {
            let h = format!(
                "cd /srv/empresa\nls\ncd presupuestos\nless presupuesto-{}-{}.txt\nexit\n",
                clientes[2],
                num + 1
            );
            (h, a_las(2, 15, 0) + z.num(0, 3000))
        };
        archivos.push(archivo(r, format!("home/{q}/.bash_history"), cuando, h));
    }
    let preguntas = vec![
        pregunta(
            "usuario",
            "¿Con qué cuenta se borraron los documentos?",
            Tipo::Texto,
            quien.clone(),
            format!(
                "El historial de {quien} tiene el «gio trash» y el «rm», y su sesión de la tarde coincide con las horas."
            ),
        ),
        pregunta(
            "ip",
            "¿Desde qué dirección IP se conectó esa tarde?",
            Tipo::Ip,
            fuera.clone(),
            format!(
                "En var/log/auth.log, la conexión de las {} viene de {fuera}, no de su puesto ({}).",
                hora(entra),
                casa[0]
            ),
        ),
        pregunta(
            "hora",
            "¿A qué hora mandó el presupuesto a la papelera?",
            Tipo::Hora,
            hora(tira),
            format!(
                "«DeletionDate» de {papelera}/info/{presupuesto}.trashinfo: las {}.",
                hora(tira)
            ),
        ),
        pregunta(
            "archivo",
            "¿Qué archivo borró sin pasar por la papelera?",
            Tipo::Archivo,
            lista.clone(),
            format!("En su historial: «rm {lista}». Lo de «rm» no va a la papelera."),
        ),
        pregunta(
            "tarea",
            "¿A qué hora del día saltará la tarea que dejó programada?",
            Tipo::Hora,
            format!("{cron_h:02}:{cron_m:02}"),
            format!(
                "En var/spool/cron/crontabs/{quien}, «{cron_m} {cron_h} * * *» son las {cron_h:02}:{cron_m:02}: borra las copias."
            ),
        ),
    ];
    Caso {
        archivos,
        preguntas,
    }
}

#[cfg(test)]
mod pruebas {
    use super::*;
    use std::collections::BTreeSet;

    /// Con semillas fijas sale siempre lo mismo: ningún dato es igual para todo el mundo.
    #[test]
    fn cada_dato_cambia_de_una_semilla_a_otra() {
        let dia = NaiveDate::from_ymd_opt(2026, 3, 16).unwrap();
        for (caso, ..) in CASOS {
            let de = |n: u32| -> Vec<(&str, String)> {
                let c = montar(caso, &format!("semilla-{n}"), dia).unwrap();
                c.preguntas
                    .iter()
                    .map(|p| (p.id, p.respuesta.clone()))
                    .collect()
            };
            let todas: Vec<_> = (0..30).map(de).collect();
            assert_eq!(
                todas[0],
                de(0),
                "{caso}: la misma semilla, los mismos datos"
            );
            for (i, (pregunta, _)) in todas[0].iter().enumerate() {
                let salen: BTreeSet<_> = todas.iter().map(|x| &x[i].1).collect();
                assert!(salen.len() > 3, "{caso} {pregunta}: {salen:?}");
            }
        }
    }
}
