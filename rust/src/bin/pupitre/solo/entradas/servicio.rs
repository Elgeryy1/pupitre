//! Abre y cierra los puertos de las entradas según los ajustes: escucha solo lo que está activado.
use super::*;

#[derive(Default)]
struct Abierto {
    ssh: Option<Arc<ssh::Puerta>>,
    webs: Option<Arc<webs::Webs>>,
}
impl Abierto {
    fn cerrar(self) {
        if let Some(p) = self.ssh {
            p.cerrar();
        }
        if let Some(w) = self.webs {
            w.cerrar();
        }
    }
}

impl Entradas {
    /// Abre lo que falta de lo que se pide. Aún no se usa: se apunta al guardar.
    async fn abrir(&self, portal: &Arc<PortalSolo>, g: &Value) -> Res<Abierto> {
        let mut res = Abierto::default();
        if g["web"] == true && permisos::disponible("web") && coger(&self.webs).is_none() {
            res.webs = Some(Arc::default());
        }
        if g["ssh"] == true && permisos::disponible("ssh") && coger(&self.puerta).is_none() {
            res.ssh = Some(ssh::Puerta::abrir(portal).await?);
        }
        Ok(res)
    }
    fn usar(&self, nuevo: Abierto, g: &Value) {
        let mut sobra = Abierto::default();
        if nuevo.ssh.is_some() {
            *coger(&self.puerta) = nuevo.ssh;
        }
        if nuevo.webs.is_some() {
            *coger(&self.webs) = nuevo.webs;
        }
        if g["ssh"] != true {
            sobra.ssh = coger(&self.puerta).take();
        }
        if g["web"] != true {
            sobra.webs = coger(&self.webs).take();
        }
        sobra.cerrar();
    }
}

/// Guarda los ajustes y los aplica. O todo o nada: si un puerto no se puede usar, los ajustes se quedan como estaban.
pub(in crate::solo) async fn ajustes(
    portal: &Arc<PortalSolo>,
    q: Quien,
    datos: Option<Value>,
) -> Respuesta {
    let e = &portal.entradas;
    let _turno = e.turno.lock().await;
    let intentar = |de_verdad: bool| {
        let (portal, q, datos) = (portal.clone(), q.clone(), datos.clone());
        tokio::task::spawn_blocking(move || -> Result<(Respuesta, Option<Value>), Error> {
            let mut g = None;
            let r = portal
                .estado()?
                .operar(&portal, &q, (Rol::Admin, false), datos, &[], |c| {
                    let r = ajustes_entradas::guardar(c)?;
                    if !r.respuesta.status().is_success() {
                        return Ok(r);
                    }
                    g = Some(permisos::general(c.bd)?);
                    // Lo que no acaba bien no se guarda: el ensayo solo dice cómo quedaría.
                    Ok(if de_verdad {
                        r
                    } else {
                        Cambio::fallo(StatusCode::CONFLICT, FALLO)
                    })
                })?;
            Ok((r, g))
        })
    };
    let toca = |k: &str| datos.as_ref().is_some_and(|d| d.get(k).is_some());
    let mut nuevo = Abierto::default();
    if toca("ssh") || toca("web") {
        match intentar(false).await {
            Ok(Ok((_, Some(g)))) => match e.abrir(portal, &g).await {
                Ok(x) => nuevo = x,
                Err(p) => return p.responder(),
            },
            Ok(Ok((r, None))) => return r,
            _ => return averia(),
        }
    }
    match intentar(true).await {
        Ok(Ok((r, Some(g)))) if r.status().is_success() => {
            if toca("ssh") || toca("web") {
                e.usar(nuevo, &g);
            }
            r
        }
        otro => {
            nuevo.cerrar();
            match otro {
                Ok(Ok((r, _))) => r,
                _ => averia(),
            }
        }
    }
}

impl PortalSolo {
    /// Al arrancar. Si algo no se puede abrir, se dice y el portal sigue.
    pub(crate) async fn abrir_entradas(self: &Arc<Self>, web: &Path) {
        rdp::donde(web);
        let e = &self.entradas;
        let p = self.clone();
        let leer = move || -> Result<Value, Error> { permisos::general(&p.estado()?.bd.0) };
        let Ok(Ok(g)) = tokio::task::spawn_blocking(leer).await else {
            eprintln!("entradas: no se han podido leer los ajustes.");
            return;
        };
        for que in ["ssh", "web"] {
            let solo = json!({que: g[que]});
            match e.abrir(self, &solo).await {
                Ok(x) => e.usar(x, &g),
                Err(p) => eprintln!("entradas: {}", p.texto),
            }
        }
    }
}
