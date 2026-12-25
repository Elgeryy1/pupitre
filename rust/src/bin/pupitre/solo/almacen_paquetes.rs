//! El almacén de paquetes (`pupitre::paquetes`) dentro del portal: los ajustes de administración, el hueco en el
//! filtro de red de los escritorios y lo que se le pone a cada uno para que apt lo use sin que nadie toque nada.
//! Apagado de fábrica. Solo escucha en la red de internet de los escritorios y no da internet a quien no la tiene.
use super::{invitado::Invitado, *};
use crate::xml::redes::Configuracion;
use pupitre::paquetes::{Almacen, Reglas, SITIOS, sitio_valido};
use rusqlite::OptionalExtension;
use std::{
    collections::HashMap,
    net::{Ipv4Addr, SocketAddr},
    sync::{OnceLock, PoisonError, atomic::AtomicBool, atomic::Ordering::Relaxed},
    time::Duration,
};

/// El servidor visto desde un escritorio.
const SERVIDOR: Ipv4Addr = Ipv4Addr::new(10, 77, 0, 1);
const GIB: u64 = 1 << 30;
const TOPE: u64 = 10;

static ALMACEN: OnceLock<Arc<Almacen>> = OnceLock::new();
/// Si la puerta está abierta ahora mismo.
static ABIERTA: AtomicBool = AtomicBool::new(false);

/// Solo al compilar para desarrollo: las pruebas no tienen la red de los escritorios ni salen a internet.
fn ensayo(clave: &str) -> Option<SocketAddr> {
    let v = std::env::var(clave).ok();
    v.filter(|_| cfg!(debug_assertions))?.parse().ok()
}

fn puerto() -> u16 {
    let v = std::env::var("VDI_PUERTO_ALMACEN").ok();
    v.and_then(|v| v.parse().ok()).unwrap_or(3142)
}

struct Ajustes {
    activo: bool,
    tope_gb: u64,
    sitios: Vec<String>,
}

fn ajustes(bd: &Connection) -> Result<Ajustes, Error> {
    let fila = bd
        .query_row(
            "SELECT activo,tope,sitios FROM almacen_paquetes WHERE id=1",
            [],
            |f| {
                Ok((
                    f.get::<_, bool>(0)?,
                    f.get::<_, i64>(1)?,
                    f.get::<_, String>(2)?,
                ))
            },
        )
        .optional()?;
    Ok(match fila {
        Some((activo, tope, sitios)) => Ajustes {
            activo,
            tope_gb: tope.max(1) as u64,
            sitios: sitios.split_whitespace().map(String::from).collect(),
        },
        None => Ajustes {
            activo: false,
            tope_gb: TOPE,
            sitios: SITIOS.map(String::from).to_vec(),
        },
    })
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    Some(match (m, camino) {
        (&Method::GET | &Method::HEAD, ["almacen-paquetes"]) => Ruta::nueva(Rol::Admin, ver),
        (&Method::POST, ["almacen-paquetes"]) => Ruta::nueva(Rol::Admin, poner).en_persona(),
        (&Method::POST, ["almacen-paquetes", "vaciar"]) => Ruta::nueva(Rol::Admin, vaciar),
        _ => return None,
    })
}

fn ver(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let a = ajustes(c.bd)?;
    let (mut archivos, mut ocupado, mut de_fuera, mut servidos) = (0, 0, 0, 0);
    if let Some(x) = ALMACEN.get() {
        (archivos, ocupado) = x.ocupa();
        de_fuera = x.cifras.de_fuera.load(Relaxed);
        servidos = x.cifras.servidos.load(Relaxed);
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"activo":a.activo,"tope_gb":a.tope_gb,"sitios":a.sitios,"archivos":archivos,"ocupado":ocupado,
               "de_fuera":de_fuera,"servidos":servidos,"abierta":ABIERTA.load(Relaxed)}),
        None,
    ))
}

fn poner(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let mal = |m| Ok(Cambio::fallo(StatusCode::BAD_REQUEST, m));
    let (Some(activo), Some(tope), Some(sitios)) = (
        c.datos["activo"].as_bool(),
        c.datos["tope_gb"].as_u64(),
        c.datos["sitios"].as_array(),
    ) else {
        return mal("Faltan datos.");
    };
    if !(1..=500).contains(&tope) {
        return mal("El tope va de 1 a 500 GB.");
    }
    let mut lista = Vec::new();
    for s in sitios {
        let s = s.as_str().unwrap_or_default().trim().to_ascii_lowercase();
        if !sitio_valido(&s) {
            return mal(
                "Cada repositorio es solo un nombre, como deb.debian.org: sin direcciones ni rutas.",
            );
        }
        if !lista.contains(&s) {
            lista.push(s);
        }
    }
    if lista.is_empty() || lista.len() > 30 {
        return mal("La lista lleva entre 1 y 30 repositorios.");
    }
    c.bd.execute(
        "INSERT INTO almacen_paquetes VALUES(1,?1,?2,?3) ON CONFLICT(id) DO UPDATE SET activo=?1,tope=?2,sitios=?3",
        params![activo, tope as i64, lista.join(" ")],
    )?;
    Ok(Cambio::bien(if activo {
        "Activa el almacén de paquetes"
    } else {
        "Desactiva el almacén de paquetes"
    }))
}

fn vaciar(_: &mut Contexto<'_>) -> Result<Cambio, Error> {
    if let Some(x) = ALMACEN.get() {
        x.limpiar(0)?;
    }
    Ok(Cambio::bien("Vacía el almacén de paquetes"))
}

/// El hueco para llegar a la puerta, antes de las reglas que cortan la red de casa. Cambia en caliente.
fn filtro(uri: &str, activo: bool) -> Result<(), Error> {
    let c = Configuracion::leer()?;
    let libvirt = virt::connect::Connect::open(Some(uri))?;
    let Ok(hay) = libvirt.lookup_nwfilter_by_name(&c.filtro) else {
        return Ok(()); // aún no hay: lo hace quien prepara el primer escritorio
    };
    let xml = hay.xml_desc(0)?;
    let marca = format!("dstportstart='{}'", puerto());
    if xml.contains(&marca) == activo {
        return Ok(());
    }
    let regla = format!(
        "<rule action='accept' direction='out' priority='120'><ip dstipaddr='{SERVIDOR}' protocol='tcp' dstportstart='{0}' dstportend='{0}'/></rule>",
        puerto()
    );
    let xml = con_regla(
        &c.xml_filtro(),
        &hay.uuid_string()?,
        activo.then_some(&regla),
    )?;
    libvirt.define_nwfilter_xml(&xml)?;
    Ok(())
}

/// El filtro de siempre con su UUID, para redefinir el que está, y con la regla si toca.
fn con_regla(xml: &str, uuid: &str, regla: Option<&String>) -> Result<String, Error> {
    let (abre, resto) = xml.split_once('>').ok_or("Filtro raro.")?;
    let corte = "<rule action='drop' direction='out' priority='200'>";
    let mut res = format!("{abre}><uuid>{uuid}</uuid>{resto}");
    if let Some(r) = regla {
        let i = res.find(corte).ok_or("Filtro raro.")?;
        res.insert_str(i, r);
    }
    Ok(res)
}

/// Solo para Debian y Ubuntu. apt pregunta cada vez: si el almacén no contesta, va directo.
/// La imagen de Debian trae los repositorios por https, que no se puede guardar: mientras esté puesto van por http
/// (la firma se comprueba igual) y al quitarlo vuelven como estaban.
const GUION: &str = r#"command -v apt-get >/dev/null 2>&1 || exit 0
a=/etc/apt/apt.conf.d/95pupitre-almacen
d=/usr/local/lib/pupitre-almacen
c=/var/lib/pupitre-almacen-https
if [ "$1" = quitar ]; then
  [ -f "$c" ] && while read -r f s; do [ -f "$f" ] && sed -i "s#http://$s/#https://$s/#g" "$f"; done <"$c"
  rm -f "$a" "$d" "$c"
  exit
fi
for s in $2; do
  for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources /etc/apt/mirrors/*.list; do
    if [ -f "$f" ] && grep -qF "https://$s/" "$f"; then
      sed -i "s#https://$s/#http://$s/#g" "$f" && echo "$f $s" >>"$c"
    fi
  done
done
mkdir -p /usr/local/lib
cat >"$d" <<FIN
#!/bin/bash
# Lo pone Pupitre. Si el almacén del servidor contesta, apt baja por él; si no, directamente.
h=\${1#*://}; h=\${h%%/*}
case " $2 " in
  *" \$h "*) timeout 2 bash -c 'exec 3<>/dev/tcp/$3/$4' 2>/dev/null && { echo http://$3:$4; exit; } ;;
esac
echo DIRECT
FIN
chmod 755 "$d"
printf 'Acquire::http::Proxy-Auto-Detect "%s";\n' "$d" >"$a"
"#;

fn argumentos(a: &Ajustes) -> Vec<String> {
    if !a.activo {
        return vec!["quitar".into()];
    }
    vec![
        "poner".into(),
        a.sitios.join(" "),
        SERVIDOR.to_string(),
        puerto().to_string(),
    ]
}

impl PortalSolo {
    pub(crate) fn almacen_paquetes(self: &Arc<Self>) {
        let almacen =
            match Almacen::abrir(&self.datos.join("paquetes"), ensayo("VDI_PRUEBA_ORIGEN")) {
                Ok(a) => a,
                Err(e) => return eprintln!("No se puede preparar el almacén de paquetes: {e}"),
            };
        let _ = ALMACEN.set(almacen.clone());
        let (abrir, quiere) = tokio::sync::watch::channel(false);
        // En su propio hilo: treinta descargas no esperan al portal ni le hacen esperar.
        std::thread::spawn(move || puerta(almacen, quiere));
        let portal = Arc::downgrade(self);
        tokio::spawn(async move {
            let puestos = Arc::new(Mutex::new(HashMap::new()));
            let mut antes = None;
            loop {
                let Some(p) = portal.upgrade() else { break };
                let (abrir, puestos) = (abrir.clone(), puestos.clone());
                let hecho = tokio::task::spawn_blocking(move || {
                    p.repasar_almacen(&abrir, &puestos, &mut antes)
                        .map_err(|e| e.to_string())
                        .map(|()| antes)
                })
                .await;
                antes = None;
                match hecho {
                    Ok(Ok(x)) => antes = x,
                    Ok(Err(e)) => eprintln!("No se ha podido revisar el almacén de paquetes: {e}"),
                    Err(_) => eprintln!("No se ha podido revisar el almacén de paquetes."),
                }
                let pausa = if ensayo("VDI_PRUEBA_ALMACEN").is_some() {
                    200
                } else {
                    5000
                };
                tokio::time::sleep(Duration::from_millis(pausa)).await;
            }
        });
    }

    /// `antes`: los argumentos de la vuelta anterior. `puestos`: a quién se le ha puesto ya.
    fn repasar_almacen(
        self: &Arc<Self>,
        abrir: &tokio::sync::watch::Sender<bool>,
        puestos: &Arc<Mutex<HashMap<String, bool>>>,
        antes: &mut Option<u64>,
    ) -> Result<(), Error> {
        let (a, encendidos) = {
            let estado = self.estado()?;
            let a = ajustes(&estado.bd.0)?;
            let mut s = estado
                .bd
                .0
                .prepare("SELECT uuid FROM escritorios WHERE estado='listo' AND red='internet' AND id NOT IN (SELECT escritorio FROM nodo_escritorios)")?;
            let l: Vec<String> = s
                .query_map([], |f| f.get::<_, String>(0))?
                .collect::<Result<Vec<_>, _>>()?;
            (a, l)
        };
        let Some(almacen) = ALMACEN.get() else {
            return Ok(());
        };
        let reglas = Reglas {
            sitios: a.sitios.clone(),
            tope: a.tope_gb * GIB,
        };
        let cambian = *almacen
            .reglas
            .read()
            .unwrap_or_else(PoisonError::into_inner)
            != reglas;
        if cambian {
            *almacen
                .reglas
                .write()
                .unwrap_or_else(PoisonError::into_inner) = reglas.clone();
            almacen.limpiar(reglas.tope)?;
        }
        abrir.send_if_modified(|x| std::mem::replace(x, a.activo) != a.activo);
        if let Ok(uri) = std::env::var("PUPITRE_LIBVIRT")
            && !uri.is_empty()
        {
            filtro(&uri, a.activo)?;
        }
        let args = argumentos(&a);
        let firma = {
            use std::hash::{DefaultHasher, Hash, Hasher};
            let mut h = DefaultHasher::new();
            args.hash(&mut h);
            h.finish()
        };
        let mut hechos = puestos.lock().unwrap_or_else(PoisonError::into_inner);
        // Si cambia la lista, se vuelve a poner; al apagar, se quita donde se puso.
        if antes.is_some_and(|x| x != firma) {
            hechos.values_mut().for_each(|v| *v = false);
        }
        *antes = Some(firma);
        // Al parar un escritorio se olvida: puede volver con otro disco.
        hechos.retain(|k, _| encendidos.contains(k));
        let faltan = encendidos
            .into_iter()
            .filter(|u| match hechos.get(u) {
                Some(listo) => !listo,
                None => a.activo,
            })
            .take(16)
            .collect::<Vec<_>>();
        drop(hechos);
        std::thread::scope(|hilos| {
            for uuid in faltan {
                let (args, puestos) = (&args, puestos);
                hilos.spawn(move || {
                    let sigue = AtomicBool::new(false);
                    let hecho = self.puente.agente(&uuid).and_then(|canal| {
                        Invitado::nuevo(canal, false, &sigue).sh_con_tope(GUION, args, 10, 15)
                    });
                    // Mudo: aún arranca y se insiste. Cualquier otra cosa (un Windows) no va a cambiar.
                    let listo = !matches!(hecho, Err(invitado::Falla::Mudo(_)) | Ok(Err(_)));
                    let mut hechos = puestos.lock().unwrap_or_else(PoisonError::into_inner);
                    hechos.insert(uuid, listo);
                });
            }
        });
        Ok(())
    }
}

/// Abre y cierra la puerta según se le diga. Al arrancar el servidor, la red de los escritorios puede tardar.
fn puerta(almacen: Arc<Almacen>, mut quiere: tokio::sync::watch::Receiver<bool>) {
    let Ok(vida) = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
    else {
        return eprintln!("No se puede poner en marcha el almacén de paquetes.");
    };
    let prueba = ensayo("VDI_PRUEBA_ALMACEN");
    let (escucha, red) = match prueba {
        Some(d) => (d, (Ipv4Addr::LOCALHOST, 8)),
        None => (SocketAddr::from((SERVIDOR, puerto())), (SERVIDOR, 24)),
    };
    vida.block_on(async move {
        let mut tarea: Option<tokio::task::JoinHandle<()>> = None;
        loop {
            let si = *quiere.borrow_and_update();
            if !si && let Some(t) = tarea.take() {
                t.abort();
                let _ = t.await;
            }
            if si && tarea.is_none() {
                match tokio::net::TcpListener::bind(escucha).await {
                    Ok(p) => tarea = Some(tokio::spawn(almacen.clone().atender(p, red))),
                    Err(e) => eprintln!("El almacén de paquetes no puede abrir {escucha}: {e}"),
                }
            }
            ABIERTA.store(tarea.is_some(), Relaxed);
            let cambio = tokio::time::timeout(Duration::from_secs(10), quiere.changed()).await;
            if matches!(cambio, Ok(Err(_))) {
                break;
            }
        }
    });
}

#[cfg(test)]
mod pruebas {
    use super::*;

    #[test]
    fn el_hueco_va_antes_de_los_cortes() -> Result<(), Error> {
        let base = "<filter name='f' chain='root'><rule action='drop' direction='out' priority='200'></rule></filter>";
        let r = "<rule x/>".to_owned();
        let con = con_regla(base, "U", Some(&r))?;
        assert!(con.starts_with("<filter name='f' chain='root'><uuid>U</uuid>"));
        let base = Configuracion::leer()?.xml_filtro();
        let con = con_regla(&base, "U", Some(&r))?;
        assert!(con.find("<rule x/>") < con.find("priority='200'"));
        assert!(!con_regla(&base, "U", None)?.contains("<rule x/>"));
        Ok(())
    }
}
