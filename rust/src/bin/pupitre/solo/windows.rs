//! Controladores de Windows, CD «Preparar este Windows» y estado de preparación.
use super::*;
use equipo::vertido;
use http_body_util::BodyExt;
use hyper::body::Body;
use pupitre::{
    descarga::{Error as ErrorDescarga, Salida},
    iso::{Archivo, crear as crear_iso},
};
use recursos::{Fallo, Res, mal, resolver};
use rusqlite::OptionalExtension;
use sha2::{Digest, Sha256};
use std::{
    collections::HashMap,
    fs::File,
    io::Write,
    path::{Path, PathBuf},
};

const VERSION: &str = "0.1.302";
const ARCHIVO: &str = "virtio-win-guest-tools.exe";
const TAM: u64 = 31_642_483;
const HUELLA: &str = "d8ae9ea1e943384ac195e012cd36f82c3161620e5fc9529be4e42e6f420e222d";
const URL: &str = "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/virtio-win-0.1.302-1/virtio-win-guest-tools.exe";
const MAX_MEDIOS: usize = 4;
const ESPERA_TROZO: Duration = Duration::from_secs(60);

const PREPARAR_CMD: &str = include_str!("../../../../../vdi/windows/preparar.cmd");
const PREPARAR_PS1: &str = include_str!("../../../../../vdi/windows/preparar.ps1");
const LEEME_TXT: &str = include_str!("../../../../../vdi/windows/LEEME.txt");

#[derive(Default)]
pub(super) struct Windows {
    pub(super) bajando: bool,
    pub(super) fallo: String,
}

struct Config {
    version: String,
    archivo: String,
    tam: u64,
    huella: String,
    url: String,
    #[cfg(debug_assertions)]
    ca: Option<PathBuf>,
    #[cfg(debug_assertions)]
    puerto: Option<u16>,
}

impl Config {
    fn actual() -> Self {
        let mut c = Self {
            version: VERSION.into(),
            archivo: ARCHIVO.into(),
            tam: TAM,
            huella: HUELLA.into(),
            url: URL.into(),
            #[cfg(debug_assertions)]
            ca: None,
            #[cfg(debug_assertions)]
            puerto: None,
        };
        #[cfg(debug_assertions)]
        if let Ok(raw) = std::env::var("VDI_PRUEBA_WINDOWS")
            && let Ok(v) = serde_json::from_str::<Value>(&raw)
        {
            if let Some(n) = v["tam"].as_u64() {
                c.tam = n;
            }
            if let Some(s) = v["huella"].as_str() {
                c.huella = s.into();
            }
            if let Some(s) = v["url"].as_str() {
                c.url = s.into();
            }
            if let Some(s) = v["ca"].as_str() {
                c.ca = Some(PathBuf::from(s));
            }
            if let Some(p) = v["puerto"].as_u64().and_then(|n| u16::try_from(n).ok()) {
                c.puerto = Some(p);
            }
        }
        c
    }

    fn aviso_archivo(&self) -> String {
        format!(
            "No es el archivo esperado: tiene que ser «{}», versión {}, sin modificar.",
            self.archivo, self.version
        )
    }

    fn salida(&self) -> Result<Salida, ErrorDescarga> {
        #[cfg(debug_assertions)]
        if let Some(ca) = &self.ca {
            let pem = std::fs::read(ca)?;
            let mut raices = tokio_rustls::rustls::RootCertStore::empty();
            let mut cursor = std::io::Cursor::new(pem);
            for cert in rustls_pemfile_certs(&mut cursor) {
                let _ = raices.add(cert);
            }
            return Salida::con(raices, self.puerto.unwrap_or(443), |_| true);
        }
        Salida::internet()
    }
}

#[cfg(debug_assertions)]
fn rustls_pemfile_certs(
    cursor: &mut std::io::Cursor<Vec<u8>>,
) -> Vec<tokio_rustls::rustls::pki_types::CertificateDer<'static>> {
    use base64ct::{Base64, Encoding};
    use std::io::BufRead;
    let mut out = Vec::new();
    let mut b64 = String::new();
    let mut dentro = false;
    let mut linea = String::new();
    while cursor.read_line(&mut linea).unwrap_or(0) > 0 {
        let t = linea.trim();
        if t == "-----BEGIN CERTIFICATE-----" {
            dentro = true;
            b64.clear();
        } else if t == "-----END CERTIFICATE-----" {
            dentro = false;
            if let Ok(der) = Base64::decode_vec(&b64) {
                out.push(der.into());
            }
        } else if dentro {
            b64.push_str(t);
        }
        linea.clear();
    }
    out
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::POST, ["windows", "controladores"]) => {
            Ruta::nueva(Rol::Admin, |_| Err("Se atiende aparte.".into()))
        }
        (&Method::PUT, ["windows", "controladores"]) => {
            Ruta::nueva(Rol::Admin, |_| Err("Falta el archivo.".into()))
        }
        (&Method::GET | &Method::HEAD, ["windows", id]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(ver(c)))
        }
        (&Method::POST, ["windows", id, "cd"]) if !id.is_empty() => {
            Ruta::nueva(Rol::Alumno, |c| resolver(conectar(c)))
        }
        _ => return None,
    })
}

fn crlf(s: &str) -> String {
    s.replace("\r\n", "\n").replace('\n', "\r\n")
}

/// El CD «Preparar este Windows», idéntico al que genera Python.
pub(super) fn imagen(controladores: &[u8]) -> Result<Vec<u8>, Error> {
    let orden = crlf(PREPARAR_CMD);
    let preparar_cmd = orden.replace(" ARGUMENTO", "").into_bytes();
    let deshacer_cmd = orden.replace("ARGUMENTO", "-Deshacer").into_bytes();
    let mut preparar_ps1 = vec![0xef, 0xbb, 0xbf];
    preparar_ps1.extend_from_slice(crlf(PREPARAR_PS1).as_bytes());
    let mut leeme_txt = vec![0xef, 0xbb, 0xbf];
    leeme_txt.extend_from_slice(crlf(LEEME_TXT).as_bytes());
    let autorun =
        b"[autorun]\r\nlabel=Preparar este Windows\r\nshellexecute=\"Preparar este Windows.cmd\"\r\n";
    let archivos = [
        Archivo {
            nombre: "Preparar este Windows.cmd",
            datos: &preparar_cmd,
            oculto: false,
        },
        Archivo {
            nombre: "Deshacer la preparación.cmd",
            datos: &deshacer_cmd,
            oculto: false,
        },
        Archivo {
            nombre: "preparar.ps1",
            datos: &preparar_ps1,
            oculto: true,
        },
        Archivo {
            nombre: "LEEME.txt",
            datos: &leeme_txt,
            oculto: false,
        },
        Archivo {
            nombre: "autorun.inf",
            datos: autorun,
            oculto: true,
        },
        Archivo {
            nombre: ARCHIVO,
            datos: controladores,
            oculto: true,
        },
    ];
    crear_iso("Preparar Windows", &archivos, Some(1_700_000_000)).map_err(Into::into)
}

fn sha256_bytes(datos: &[u8]) -> String {
    let h = Sha256::digest(datos);
    base16ct::lower::encode_string(&h)
}

pub(super) fn cd_id(bd: &Connection) -> Result<Option<String>, Error> {
    let x = sesion::ajuste(bd, "windows_cd")?;
    let Some(id) = x["medio"].as_str().filter(|s| !s.is_empty()) else {
        return Ok(None);
    };
    Ok(bd
        .query_row(
            "SELECT id FROM medios WHERE id=? AND estado='listo'",
            [id],
            |r| r.get::<_, String>(0),
        )
        .optional()?)
}

fn con_cd(bd: &Connection, escritorio: &str) -> Result<bool, Error> {
    let Some(cd) = cd_id(bd)? else {
        return Ok(false);
    };
    Ok(bd
        .prepare("SELECT 1 FROM escritorio_medios WHERE escritorio=? AND medio=?")?
        .exists(params![escritorio, cd])?)
}

fn poner_cd(bd: &Connection, escritorio: &str) -> Result<bool, Error> {
    let Some(cd) = cd_id(bd)? else {
        return Ok(false);
    };
    let ya: Vec<String> = bd
        .prepare("SELECT medio FROM escritorio_medios WHERE escritorio=? ORDER BY orden")?
        .query_map([escritorio], |r| r.get(0))?
        .collect::<rusqlite::Result<_>>()?;
    if !ya.contains(&cd) && ya.len() >= MAX_MEDIOS {
        return Ok(false);
    }
    if !ya.contains(&cd) {
        bd.execute(
            "INSERT INTO escritorio_medios SELECT ?,?,COALESCE(MAX(orden),-1)+1 FROM escritorio_medios WHERE escritorio=?",
            params![escritorio, cd, escritorio],
        )?;
    }
    Ok(true)
}

fn editable(c: &Contexto<'_>) -> Res<(aula::Escritorio, String, String)> {
    let e = aula::usar(c, c.camino[1], aula::Uso::Ver)?;
    let (creador, so, paso): (Option<i64>, String, String) = c.bd.query_row(
        "SELECT creador,so,windows FROM escritorios WHERE id=?",
        [&e.id],
        |f| Ok((f.get(0)?, f.get(1)?, f.get(2)?)),
    )?;
    if c.persona.rol == Rol::Alumno && creador != Some(c.persona.id) {
        return Err(Fallo::Aviso(
            StatusCode::FORBIDDEN,
            "Este escritorio te lo ha dado tu docente: solo se puede cambiar desde su cuenta."
                .into(),
        ));
    }
    Ok((e, so, paso))
}

fn ver(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (e, so, paso) = editable(c)?;
    if !so.starts_with("win") {
        return Err(Fallo::Aviso(
            StatusCode::NOT_FOUND,
            "Esto es solo para escritorios con Windows.".into(),
        ));
    }
    let cd = con_cd(c.bd, &e.id)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"paso": paso, "cd": cd}),
        None,
    ))
}

fn conectar(c: &mut Contexto<'_>) -> Res<Cambio> {
    let (e, so, _) = editable(c)?;
    if !so.starts_with("win") {
        return mal("Esto es solo para escritorios con Windows.");
    }
    if let Some(f) = escritorios::ocupado(&e.estado) {
        return Err(Fallo::Hecho(f));
    }
    if !matches!(e.estado.as_str(), "apagado" | "error") {
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            "Para el escritorio antes de conectar el CD.".into(),
        ));
    }
    if !poner_cd(c.bd, &e.id)? {
        return Err(Fallo::Aviso(
            StatusCode::CONFLICT,
            "Falta el CD de preparación o ya hay cuatro medios conectados. Lo añade administración en «Medios»."
                .into(),
        ));
    }
    Ok(Cambio::json(StatusCode::OK, json!({"ok": true}), None))
}

pub(super) fn estado(
    bd: &Connection,
    persona: &Persona,
    w: &Windows,
    res: &mut Value,
) -> Result<(), Error> {
    let filas: HashMap<String, String> = bd
        .prepare("SELECT id, windows FROM escritorios WHERE so LIKE 'win%'")?
        .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))?
        .collect::<rusqlite::Result<_>>()?;
    let cd = cd_id(bd)?;
    if let Some(lista) = res["escritorios"].as_array_mut() {
        for e in lista {
            let Some(id) = e["id"].as_str() else {
                continue;
            };
            if let Some(paso) = filas.get(id) {
                let tiene_cd = cd.as_ref().is_some_and(|cid| {
                    e["medios"]
                        .as_array()
                        .is_some_and(|ms| ms.iter().any(|m| m.as_str() == Some(cid.as_str())))
                });
                e["windows"] = json!({
                    "preparado": paso == "preparado",
                    "paso": paso,
                    "cd": tiene_cd,
                });
            }
        }
    }
    let mut info = json!({"cd": cd.is_some()});
    if persona.rol == Rol::Admin {
        info["bajando"] = json!(w.bajando);
        info["fallo"] = json!(w.fallo);
        info["archivo"] = json!(ARCHIVO);
        info["version"] = json!(VERSION);
    }
    res["windows"] = info;
    Ok(())
}

/// Un CD que el motor real ya ha escrito. Mientras no lo nombre ningún medio está en «sobrantes».
struct Cd {
    id: String,
    _reserva: faenas::Reserva,
}
fn volumen_cd(m: &dyn Motor, id: &str) -> String {
    format!("{}-medio-{id}.iso", m.prefijo())
}
fn al_dia(bd: &Connection, huella: &str) -> Result<bool, Error> {
    let suya = sesion::ajuste(bd, "windows_cd")?["huella"].as_str() == Some(huella);
    Ok(suya && cd_id(bd)?.is_some())
}

fn montar_en_tx(
    bd: &Connection,
    motor: &mut dyn Motor,
    dato: &[u8],
    huella: &str,
    persona: Option<i64>,
    ahora: f64,
    escrito: Option<&Cd>,
) -> Result<(), Error> {
    if al_dia(bd, huella)? {
        return Ok(());
    }
    let antes = sesion::ajuste(bd, "windows_cd")?;
    let viejo_id = antes["medio"].as_str().unwrap_or("");
    let viejo: Option<(String, Option<i64>)> = bd
        .query_row("SELECT id,dueno FROM medios WHERE id=?", [viejo_id], |r| {
            Ok((r.get(0)?, r.get(1)?))
        })
        .optional()?;
    let id = escrito.map_or_else(crear::clave, |c| c.id.clone());
    let volumen = volumen_cd(motor, &id);
    let tam = i64::try_from(dato.len())?;
    let dueno = persona.or_else(|| viejo.as_ref().and_then(|v| v.1));
    if escrito.is_some() {
        bd.execute("DELETE FROM sobrantes WHERE volumen=?", [&volumen])?;
    } else {
        motor.crudo(&volumen, tam)?;
        motor.escribir(&volumen, 0, dato)?;
    }
    bd.execute(
        "INSERT INTO medios(id,nombre,detalle,tipo,volumen,tam,recibido,estado,origen,archivo,dueno,creado,tocado) VALUES(?1,?2,?3,'iso',?4,?5,?5,'listo','','preparar-windows.iso',?6,?7,?7)",
        params![
            id,
            "Preparar este Windows",
            "Controladores, agentes y ajustes. Se conecta solo al instalar un Windows.",
            volumen,
            tam,
            dueno,
            ahora,
        ],
    )?;
    bd.execute(
        "INSERT INTO compartido VALUES('medio',?,'rol','docente')",
        [&id],
    )?;
    let ajuste = json!({"medio": id, "huella": huella}).to_string();
    bd.execute(
        "INSERT INTO ajustes(clave,valor) VALUES('windows_cd',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
        [ajuste],
    )?;
    if let Some((viejo_id, _)) = viejo {
        bd.execute(
            "UPDATE escritorio_medios SET medio=? WHERE medio=?",
            params![id, viejo_id],
        )?;
        equipo::subida::tirar(bd, &viejo_id)?;
    }
    Ok(())
}

/// El CD que toca con los controladores que hay guardados, y su huella.
fn imagen_guardada(datos: &Path) -> Result<Option<(Vec<u8>, String)>, Error> {
    let ruta = datos.join("windows").join(Config::actual().archivo);
    if !ruta.is_file() {
        return Ok(None);
    }
    let iso = imagen(&std::fs::read(&ruta)?)?;
    let huella = sha256_bytes(&iso);
    Ok(Some((iso, huella)))
}

/// Si el archivo de controladores ya está en disco al arrancar, asegura que el CD esté actualizado.
pub(super) fn preparar(
    bd: &mut Escritor,
    motor: &mut Central,
    datos: &Path,
    ahora: f64,
) -> Result<(), Error> {
    if motor.tarda() {
        return Ok(()); // lo hace «renovar_cd», sin retrasar el arranque
    }
    let Some((iso, huella)) = imagen_guardada(datos)? else {
        return Ok(());
    };
    let mut copia = motor.clone();
    bd.a_la_vez(|tx| montar_en_tx(tx, &mut copia, &iso, &huella, None, ahora, None))?;
    *motor = copia;
    Ok(())
}

struct Paso(PathBuf, bool);
impl Paso {
    fn crear(casa: &Path) -> Result<(Self, File), Error> {
        binario::crear_carpeta(casa)?;
        let ruta = casa.join(format!(".{:08x}", rand::random::<u32>()));
        let f = File::create_new(&ruta)?;
        Ok((Self(ruta, false), f))
    }
    fn guardar(mut self, destino: &Path) -> Result<(), Error> {
        std::fs::rename(&self.0, destino)?;
        self.1 = true;
        Ok(())
    }
}
impl Drop for Paso {
    fn drop(&mut self) {
        if !self.1 {
            let _ = std::fs::remove_file(&self.0);
        }
    }
}

impl PortalSolo {
    /// Con el motor real, escribe el CD con la base suelta. Si algo falla, la limpieza borra lo que haya.
    fn escribir_cd(&self, iso: &[u8], huella: &str) -> Result<Option<Cd>, Error> {
        let (id, volumen, aparte) = {
            let e = self.estado()?;
            let id = crear::clave();
            let volumen = volumen_cd(&e.motor, &id);
            let Some(aparte) = vertido::apartar(&e, &volumen) else {
                return Ok(None);
            };
            if al_dia(&e.bd.0, huella)? {
                return Ok(None);
            }
            let sql = "INSERT OR IGNORE INTO sobrantes VALUES(?)";
            e.bd.0.execute(sql, [&volumen])?;
            (id, volumen, aparte)
        };
        let _reserva = faenas::Reserva::nueva(&self.real()?, &volumen);
        let tam = i64::try_from(iso.len())?;
        let mut v = vertido::Abierto::abrir(self, aparte, &volumen, (0, tam), Some(tam))?;
        for t in iso.chunks(vertido::JUNTO) {
            v.escribir(t.to_vec())?;
        }
        v.cerrar()?;
        Ok(Some(Cd { id, _reserva }))
    }
    pub(super) fn montar_cd(
        &self,
        iso: &[u8],
        huella: &str,
        persona: Option<i64>,
    ) -> Result<(), Error> {
        let cd = self.escribir_cd(iso, huella)?;
        let mut estado = self.estado()?;
        let mut motor = estado.motor.clone();
        let ahora = segundos()?;
        estado.bd.a_la_vez(|bd| {
            montar_en_tx(bd, &mut motor, iso, huella, persona, ahora, cd.as_ref())
        })?;
        estado.motor = motor;
        Ok(())
    }
    /// Al abrir con el motor real: el CD lleva guiones de esta versión y, si han cambiado, se rehace. Va aparte, como en Python.
    pub(super) fn renovar_cd(self: &Arc<Self>) {
        let p = self.clone();
        std::thread::spawn(move || {
            let hecho = imagen_guardada(&p.datos)
                .and_then(|x| x.map_or(Ok(()), |(iso, huella)| p.montar_cd(&iso, &huella, None)));
            if let Err(e) = hecho {
                eprintln!("No se ha podido poner al día el CD de Windows: {e}");
            }
        });
    }

    pub(super) async fn recibir_windows(
        self: Arc<Self>,
        r: Peticion,
        quien: Quien,
    ) -> Result<Respuesta, Error> {
        let p = self.clone();
        let huella = quien.huella.clone();
        let auth = tokio::task::spawn_blocking(move || -> Result<Result<i64, Respuesta>, Error> {
            let estado = p.estado()?;
            let ahora = segundos()?;
            match p.autorizar(&estado.bd.0, &huella, ahora, Rol::Admin, false, false)? {
                Ok((c, _)) => Ok(Ok(c.persona.id)),
                Err(r) => Ok(Err(r.unwrap_or_else(pendiente))),
            }
        })
        .await??;
        let _persona_id = match auth {
            Ok(id) => id,
            Err(r) => return Ok(r),
        };

        let cfg = Config::actual();
        let casa = self.datos.join("windows");
        let (paso, mut archivo) = tokio::task::spawn_blocking(move || Paso::crear(&casa)).await??;

        let mut cuerpo = r.into_body();
        let mut h = Sha256::new();
        let mut n: u64 = 0;
        let mut excedido = false;
        loop {
            let Ok(frame) = tokio::time::timeout(ESPERA_TROZO, cuerpo.frame()).await else {
                return Ok(error(
                    StatusCode::REQUEST_TIMEOUT,
                    "La petición ha tardado demasiado.",
                ));
            };
            let Some(frame) = frame else { break };
            let Ok(dato) = frame
                .map_err(|_| Error::from("Conexión cortada."))?
                .into_data()
            else {
                continue;
            };
            n = n.saturating_add(dato.len() as u64);
            if n > cfg.tam {
                excedido = true;
                break;
            }
            h.update(&dato);
            archivo.write_all(&dato)?;
        }
        archivo.flush()?;
        drop(archivo);

        if !cuerpo.is_end_stream() {
            tokio::spawn(tokio::time::timeout(Duration::from_secs(10), async move {
                while let Some(Ok(_)) = cuerpo.frame().await {}
            }));
        }

        let suma = base16ct::lower::encode_string(&h.finalize());
        if excedido || n != cfg.tam || suma != cfg.huella {
            return Ok(error(
                StatusCode::UNSUPPORTED_MEDIA_TYPE,
                &cfg.aviso_archivo(),
            ));
        }

        let p = self.clone();
        let huella = quien.huella;
        let destino = self.datos.join("windows").join(&cfg.archivo);
        tokio::task::spawn_blocking(move || -> Result<Respuesta, Error> {
            let bytes = std::fs::read(&paso.0)?;
            let iso = imagen(&bytes)?;
            let huella_iso = sha256_bytes(&iso);
            let cd = p.escribir_cd(&iso, &huella_iso)?;
            let mut paso = Some(paso);
            let mut estado = p.estado()?;
            let mut motor = estado.motor.clone();
            let res = estado.bd.a_la_vez(|bd| {
                let ahora = segundos()?;
                let cuenta = match p.autorizar(bd, &huella, ahora, Rol::Admin, false, false)? {
                    Ok((c, _)) => c,
                    Err(r) => return Ok(Err(r.unwrap_or_else(pendiente))),
                };
                if let Some(paso) = paso.take() {
                    paso.guardar(&destino)?;
                }
                if let Some(paso) = paso.take() {
                    paso.guardar(&destino)?;
                }
                montar_en_tx(
                    bd,
                    &mut motor,
                    &iso,
                    &huella_iso,
                    Some(cuenta.persona.id),
                    ahora,
                    cd.as_ref(),
                )?;
                apuntar(
                    bd,
                    ahora,
                    &huella,
                    cuenta.persona.id,
                    "Añade los controladores de Windows",
                )?;
                Ok(Ok(()))
            })?;
            match res {
                Ok(()) => {
                    estado.motor = motor;
                    estado.windows.fallo.clear();
                    Ok(sesion::json_respuesta(StatusCode::OK, json!({"ok": true})))
                }
                Err(r) => Ok(r),
            }
        })
        .await?
    }

    pub(super) fn descargar_windows(
        self: &Arc<Self>,
        huella: &str,
        datos: Option<Value>,
    ) -> Result<Respuesta, Error> {
        let persona_id = {
            let mut estado = self.estado()?;
            let bajando = estado.windows.bajando;
            let ahora = segundos()?;
            let res = estado.bd.a_la_vez(|bd| {
                let cuenta = match self.autorizar(bd, huella, ahora, Rol::Admin, false, false)? {
                    Ok((c, _)) => c,
                    Err(r) => return Ok(Err(r.unwrap_or_else(pendiente))),
                };
                if datos.is_none() {
                    return Ok(Err(error(StatusCode::BAD_REQUEST, "Petición no válida.")));
                }
                if bajando {
                    return Ok(Err(error(StatusCode::CONFLICT, "Ya se están descargando.")));
                }
                apuntar(
                    bd,
                    ahora,
                    huella,
                    cuenta.persona.id,
                    "Añade los controladores de Windows",
                )?;
                Ok(Ok(cuenta.persona.id))
            })?;
            match res {
                Ok(id) => {
                    estado.windows.fallo.clear();
                    estado.windows.bajando = true;
                    id
                }
                Err(r) => return Ok(r),
            }
        };

        let portal = self.clone();
        tokio::spawn(async move {
            let fallo = portal.tarea_windows(persona_id).await.err();
            if let Ok(mut e) = portal.estado() {
                e.windows.bajando = false;
                if let Some(m) = fallo {
                    e.windows.fallo = m;
                }
            }
        });
        Ok(sesion::json_respuesta(
            StatusCode::ACCEPTED,
            json!({"ok": true}),
        ))
    }

    async fn tarea_windows(self: &Arc<Self>, persona_id: i64) -> Result<(), String> {
        let cfg = Config::actual();
        let destino = self.datos.join("windows").join(&cfg.archivo);
        if !destino.is_file() {
            let salida = tokio::task::spawn_blocking({
                let cfg_url = cfg.url.clone();
                let _ = cfg_url;
                move || Config::actual().salida()
            })
            .await
            .map_err(|_| "No se han podido preparar.".to_owned())?
            .map_err(fallo_descarga)?;

            let mut bajada = salida.abrir(&cfg.url, 0).await.map_err(fallo_descarga)?;
            let casa = self.datos.join("windows");
            let (paso, mut archivo) = tokio::task::spawn_blocking(move || Paso::crear(&casa))
                .await
                .map_err(|_| "No se han podido preparar.".to_owned())?
                .map_err(|_| {
                    "No se han podido descargar. Comprueba que el servidor tiene internet o sube el archivo."
                        .to_owned()
                })?;

            let mut h = Sha256::new();
            let mut n: u64 = 0;
            let mut excedido = false;
            loop {
                match bajada.trozo().await {
                    Ok(Some(d)) => {
                        n = n.saturating_add(d.len() as u64);
                        if n > cfg.tam {
                            excedido = true;
                            break;
                        }
                        h.update(&d);
                        archivo.write_all(&d).map_err(|_| {
                            "No se han podido descargar. Comprueba que el servidor tiene internet o sube el archivo."
                                .to_owned()
                        })?;
                    }
                    Ok(None) => break,
                    Err(e) => return Err(fallo_descarga(e)),
                }
            }
            archivo.flush().map_err(|_| {
                "No se han podido descargar. Comprueba que el servidor tiene internet o sube el archivo."
                    .to_owned()
            })?;
            drop(archivo);

            let suma = base16ct::lower::encode_string(&h.finalize());
            if excedido || n != cfg.tam || suma != cfg.huella {
                return Err(cfg.aviso_archivo());
            }
            paso.guardar(&destino).map_err(|_| {
                "No se han podido descargar. Comprueba que el servidor tiene internet o sube el archivo."
                    .to_owned()
            })?;
        }

        let p = self.clone();
        let hecho = tokio::task::spawn_blocking(move || {
            let hay = imagen_guardada(&p.datos)?;
            let (iso, huella) = hay.ok_or("Faltan los controladores.")?;
            p.montar_cd(&iso, &huella, Some(persona_id))
        });
        match hecho.await {
            Ok(Ok(())) => Ok(()),
            _ => Err("No se han podido preparar.".into()),
        }
    }
}

fn fallo_descarga(e: ErrorDescarga) -> String {
    match e {
        ErrorDescarga::Aviso(m) => m,
        ErrorDescarga::Red(_) => {
            "No se han podido descargar. Comprueba que el servidor tiene internet o sube el archivo."
                .into()
        }
    }
}
