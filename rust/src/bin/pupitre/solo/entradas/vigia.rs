//! Corta lo que deja de estar permitido. Mira al cambiar algo en la base o en el aula y, para lo que vence solo, cada pocos segundos.
use super::*;

const CADA: Duration = Duration::from_secs(3);
const REPASO: Duration = Duration::from_secs(30);
/// Cerrar un túnel es hablar con una máquina hostil: si no lee, no se la espera.
const CERRAR: Duration = Duration::from_secs(2);
/// Un cambio suele traer otros detrás.
const JUNTOS: Duration = Duration::from_millis(30);
static AVISO: Notify = Notify::const_new();
static ULTIMO: AtomicU64 = AtomicU64::new(0);

/// Se llama cada vez que se suelta la base.
pub(in crate::solo) fn cambio(bd: &Connection) {
    let n = bd.total_changes();
    if ULTIMO.swap(n, SeqCst) != n {
        AVISO.notify_one();
    }
}

struct Repaso {
    /// Las que están en marcha, para saber qué túneles sobran.
    listas: HashMap<String, Maquina>,
}

impl Entradas {
    fn abiertas(&self) -> Vec<Arc<permisos::Viva>> {
        let mut l = coger(&self.vivas);
        l.retain(|v| v.strong_count() > 0);
        l.iter().filter_map(Weak::upgrade).collect()
    }
}

fn mirar(portal: &PortalSolo, todas: bool) -> Result<Repaso, Error> {
    let mut vivas = portal.entradas.abiertas();
    vivas.retain(|v| {
        !v.fin.is_cancelled()
            && (todas || v.activas.load(SeqCst) > 0 || !matches!(v.que, permisos::Que::Web { .. }))
    });
    let mut estado = portal.estado()?;
    for v in vivas {
        if let Some(por) = permisos::sobra(portal, &mut estado, &v)? {
            v.cortar(por);
        }
    }
    let bd = &estado.bd.0;
    let ids = bd
        .prepare("SELECT id FROM escritorios WHERE estado='listo'")?
        .query_map([], |f| f.get::<_, String>(0))?
        .collect::<Result<Vec<_>, _>>()?;
    let mut listas = HashMap::new();
    for id in ids {
        if let Some(m) = permisos::maquina(bd, &id)? {
            listas.insert(id, m);
        }
    }
    Ok(Repaso { listas })
}

impl PortalSolo {
    pub(crate) fn vigilar_entradas(self: &Arc<Self>) {
        let debil = Arc::downgrade(self);
        tokio::spawn(async move {
            let mut pulso = match debil.upgrade() {
                Some(p) => p.estado_pulso().await.ok(),
                None => return,
            };
            let mut repaso = Instant::now();
            loop {
                let aula = async {
                    match &mut pulso {
                        Some(p) => _ = p.changed().await,
                        None => std::future::pending().await,
                    }
                };
                tokio::select! {
                    _ = AVISO.notified() => tokio::time::sleep(JUNTOS).await,
                    () = aula => tokio::time::sleep(JUNTOS).await,
                    _ = tokio::time::sleep(CADA) => (),
                }
                let Some(portal) = debil.upgrade() else { break };
                let e = &portal.entradas;
                let todas = repaso.elapsed() > REPASO;
                if e.abiertas().is_empty() && e.tuneles.vacios().await && !todas {
                    continue;
                }
                let p = portal.clone();
                let hecho = tokio::task::spawn_blocking(move || mirar(&p, todas)).await;
                let Ok(Ok(r)) = hecho else {
                    // Sin poder preguntar, no se deja pasar a nadie.
                    eprintln!("No se han podido revisar las entradas.");
                    for v in e.abiertas() {
                        v.cortar("Algo ha fallado en el servidor.");
                    }
                    continue;
                };
                let mut usados = None;
                if todas {
                    repaso = Instant::now();
                    let l = e
                        .abiertas()
                        .iter()
                        .filter(|v| {
                            v.activas.load(SeqCst) > 0 || matches!(v.que, permisos::Que::Ssh(_))
                        })
                        .filter_map(|v| Some(v.maquina.as_ref()?.id.clone()))
                        .collect::<HashSet<_>>();
                    usados = Some(l);
                    let webs = coger(&e.webs).clone();
                    if let Some(w) = webs {
                        w.repasar();
                    }
                }
                // Aparte: el vigía no puede quedarse parado, o dejaría de retirar permisos a todo el mundo.
                let p = portal.clone();
                tokio::spawn(async move {
                    let t = &p.entradas.tuneles;
                    // De uno en uno, para que el que no se deja cerrar no se lleve el plazo de los demás.
                    let mut quedan = true;
                    while quedan {
                        let uno = AtomicBool::new(false);
                        let vale = |x: &pupitre::tunel::Escritorio| {
                            r.listas.get(&x.id).is_some_and(|m| m.tunel() == *x)
                                || uno.swap(true, SeqCst)
                        };
                        let _ = tokio::time::timeout(CERRAR, t.conservar(vale)).await;
                        quedan = uno.load(SeqCst);
                    }
                    if let Some(l) = usados {
                        let _ = tokio::time::timeout(CERRAR, t.repasar(&l)).await;
                    }
                });
            }
        });
    }
}
