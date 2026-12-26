//! Guarda las máquinas que se entregan desde una tarea del aula virtual. Los discos se leen sin la base cogida.
use super::*;
use cuentas::Cuenta;

pub(super) const SIN_SITIO: &str =
    "No queda sitio en el servidor para copiar la máquina. Avisa a quien lo administra.";
const SITIO: i64 = 5 << 30;

struct Turno {
    pedida: String,
    persona: i64,
    escritorio: String,
    viva: Option<bool>,
}
/// Lo que se va a copiar, ya parado.
struct Parada {
    viva: bool,
    congelada: f64,
    discos: Vec<(&'static str, String)>,
}
/// Si no se puede copiar: si hay que volver a encenderlo y el motivo.
type Hecho<T> = Result<Result<T, (bool, String)>, Error>;

/// Huella de la entrega: la de la lista de huellas de sus discos, siempre en el mismo orden.
fn total(huellas: &[(&str, String)]) -> String {
    let l: String = huellas.iter().map(|(k, h)| format!("{k} {h}\n")).collect();
    sesion::sha256(&l)
}

fn fallo(bd: &Connection, t: &Turno, aviso: &str) -> Result<(), Error> {
    bd.execute(
        "UPDATE maquinas_turno SET aviso=? WHERE pedida=? AND persona=?",
        params![aviso, t.pedida, t.persona],
    )?;
    Ok(())
}

/// Para el escritorio y lo aparta. None si ahora está ocupado en otra cosa: se intenta en la vuelta siguiente.
fn parar(bd: &Connection, m: &mut dyn Motor, t: &Turno, ahora: f64) -> Hecho<Option<Parada>> {
    let e = bd
        .query_row(
            "SELECT dueno,estado,volumen,disco2,nvram FROM escritorios WHERE id=?",
            [&t.escritorio],
            |r| {
                Ok((
                    (r.get::<_, i64>(0)?, r.get::<_, String>(1)?),
                    [r.get::<_, String>(2)?, r.get(3)?, r.get(4)?],
                ))
            },
        )
        .optional()?;
    let e = e.filter(|((dueno, estado), _)| {
        *dueno == t.persona && !matches!(estado.as_str(), "papelera" | "desechando" | "borrando")
    });
    let Some(((_, estado), [disco, disco2, nvram])) = e else {
        let m = "El escritorio se eliminó antes de guardarlo. No se ha entregado nada.";
        return Ok(Err((false, m.into())));
    };
    if escritorios::ocupado(&estado).is_some() {
        return Ok(Ok(None));
    }
    // Tras una caída manda lo que había al empezar.
    let viva = t
        .viva
        .unwrap_or(!matches!(estado.as_str(), "apagado" | "error"));
    bd.execute(
        "UPDATE maquinas_turno SET viva=?,intentos=intentos+1 WHERE pedida=? AND persona=?",
        params![viva, t.pedida, t.persona],
    )?;
    paradas::pedir(bd, &t.escritorio, "entrega", None, "")?;
    discos::parar(bd, m, &t.escritorio, ahora, false)?;
    // Los segundos discos y las variables nacen con el primer encendido.
    let mut discos = vec![("disco", disco)];
    for (k, v) in [("disco2", disco2), ("nvram", nvram)] {
        if !v.is_empty() && m.existe_disco(&v)? {
            discos.push((k, v));
        }
    }
    let mut ocupan = 0;
    for (_, v) in &discos {
        ocupan += m.medida(v)?.ocupado;
    }
    if m.espacio_de(&discos[0].1)?.1 - ocupan < SITIO {
        // Ya está parado y eso se apunta: quien llama lo vuelve a encender.
        return Ok(Err((viva, SIN_SITIO.into())));
    }
    bd.execute(
        "UPDATE escritorios SET estado='copiando' WHERE id=?",
        [&t.escritorio],
    )?;
    Ok(Ok(Some(Parada {
        viva,
        congelada: ahora,
        discos,
    })))
}

impl PortalSolo {
    /// Lo que se ha interrumpido varias veces no se vuelve a intentar.
    pub(super) fn repasar_guardados(&self) -> Result<(), Error> {
        self.estado()?.bd.0.execute(
            "UPDATE maquinas_turno SET aviso='El portal se ha interrumpido varias veces al guardarla. No se ha entregado nada.' WHERE aviso='' AND intentos>=3
             AND pedida IN(SELECT id FROM maquinas_pedidas WHERE tipo='moodle')",
            [],
        )?;
        Ok(())
    }

    /// Solo hay una a la vez: la llama siempre la misma tarea.
    pub(super) fn guardar_de_moodle(&self) -> Result<(), Error> {
        let l = self
            .estado()?
            .bd
            .0
            .prepare("SELECT t.pedida,t.persona,t.escritorio,t.viva FROM maquinas_turno t JOIN maquinas_pedidas q ON q.id=t.pedida WHERE t.aviso='' AND q.tipo='moodle' ORDER BY t.solicitada")?
            .query_map([], |r| {
                Ok(Turno {
                    pedida: r.get(0)?,
                    persona: r.get(1)?,
                    escritorio: r.get(2)?,
                    viva: r.get(3)?,
                })
            })?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        for t in l {
            self.guardar_entrega(&t)?;
        }
        Ok(())
    }

    fn guardar_entrega(&self, t: &Turno) -> Result<(), Error> {
        let ahora = segundos()?;
        let (real, uuid, so) = {
            let e = self.estado()?;
            let sql = "SELECT uuid,coalesce(so,'') FROM escritorios WHERE id=?";
            let de = |r: &rusqlite::Row<'_>| Ok((r.get(0)?, r.get(1)?));
            let fila = e.bd.0.query_row(sql, [&t.escritorio], de).optional()?;
            let (uuid, so): (String, String) = fila.unwrap_or_default();
            (e.motor.real().cloned(), uuid, so)
        };
        // Con el motor real, la máquina queda apartada hasta el final: ni la vigilancia ni otra faena la tocan.
        let reserva = match &real {
            Some(r) if r.ocupado(&uuid) => return Ok(()),
            r => r.as_ref().map(|r| faenas::Reserva::nueva(r, &uuid)),
        };
        let parada = if real.is_some() {
            self.obrar(faenas::paciencia(&so), |bd, m| parar(bd, m, t, ahora))
        } else {
            let Estado { bd, motor, .. } = &mut *self.estado()?;
            let mut m = motor.clone();
            let r = bd.a_la_vez(|bd| parar(bd, &mut m, t, ahora));
            if r.is_ok() {
                *motor = m;
            }
            r
        };
        let (viva, aviso) = match parada {
            Ok(Ok(None)) => return Ok(()),
            Ok(Ok(Some(p))) => {
                let aviso = self.copiar_entrega(t, &p).err().map(|e| {
                    eprintln!("Entrega de {}: {e}", t.escritorio);
                    "No se ha podido guardar la máquina. El escritorio está como estaba.".to_owned()
                });
                (p.viva, aviso)
            }
            Ok(Err((viva, m))) => (viva, Some(m)),
            Err(_) => (
                false,
                Some("Tu escritorio no se ha parado a tiempo y no se ha entregado nada. Apágalo desde dentro y vuelve a entregar.".into()),
            ),
        };
        let mut e = self.estado()?;
        e.bd.a_la_vez(|bd| {
            if let Some(m) = &aviso {
                fallo(bd, t, m)?;
            }
            bd.execute(
                "UPDATE escritorios SET estado=CASE estado WHEN 'copiando' THEN 'apagado' ELSE estado END,aviso=? WHERE id=? AND dueno=?",
                params![aviso.as_deref().unwrap_or_default(), t.escritorio, t.persona],
            )?;
            Ok(())
        })?;
        // Antes que el portal: quien lo vea apagado ya puede encenderlo.
        drop(reserva);
        drop(e);
        let dueno = Cuenta::leer(&self.estado()?.bd.0, t.persona);
        if viva && let Ok(Some(q)) = dueno {
            let aqui = (std::net::Ipv4Addr::LOCALHOST.into(), false);
            let r = self.como(aqui, &q.p, |c| Ok(escritorios::intentar(c, &t.escritorio)?));
            if r.is_err() {
                eprintln!("No se ha podido volver a encender {}.", t.escritorio);
            }
        }
        Ok(())
    }

    /// Copia los discos y apunta la entrega. Hasta la última orden no hay entrega; después, está entera.
    fn copiar_entrega(&self, t: &Turno, p: &Parada) -> Result<(), Error> {
        let id = crear::clave();
        let prefijo = self.estado()?.motor.prefijo().to_owned();
        let mut obra = copias::Obra::nueva(self);
        let (mut huellas, mut son, mut bytes) = (Vec::new(), HashMap::new(), 0);
        for (k, origen) in &p.discos {
            let fin = match *k {
                "disco" => ".qcow2",
                "disco2" => "b.qcow2",
                _ => "-vars.fd",
            };
            let nuevo = format!("{prefijo}-{}-e{id}{fin}", t.escritorio);
            let (huella, ocupado) = obra.copiar(origen, &nuevo)?;
            huellas.push((*k, huella));
            son.insert(*k, nuevo);
            bytes += ocupado;
        }
        let de = |k: &str| son.get(k).map_or("", String::as_str);
        let sumas: Value = huellas.iter().map(|(k, h)| (*k, json!(h))).collect();
        obra.terminar(|bd, _| {
            let equipo = filas(
                bd,
                "SELECT so,firmware,tpm,disco_bus,tarjeta_red,video,ram,cpu,disco2_gb,(SELECT nombre FROM plantillas WHERE id=e.plantilla) plantilla FROM escritorios e WHERE id=?",
                [&t.escritorio],
            )?
            .pop()
            .ok_or("Falta el escritorio.")?;
            let n = bd.execute(
                "INSERT INTO maquinas_entregadas(id,pedida,persona,nombre,usuario,grupo,escritorio,escritorio_nombre,disco,disco2,nvram,equipo,por,solicitada,congelada,viva,corregida,huella,huellas,bytes)
                 SELECT ?1,t.pedida,p.id,p.nombre,p.usuario,p.grupo,e.id,e.nombre,?2,?3,?4,?5,t.por,t.solicitada,?6,t.viva,t.corregida,?7,?8,?9
                 FROM maquinas_turno t JOIN personas p ON p.id=t.persona JOIN escritorios e ON e.id=t.escritorio WHERE t.pedida=?10 AND t.persona=?11",
                params![id, de("disco"), de("disco2"), de("nvram"), equipo.to_string(), p.congelada, total(&huellas), sumas.to_string(), bytes, t.pedida, t.persona],
            )?;
            if n != 1 {
                return Err("Ya no hay entrega que guardar.".into());
            }
            for v in son.values() {
                bd.execute("DELETE FROM sobrantes WHERE volumen=?", [v])?;
            }
            bd.execute(
                "DELETE FROM maquinas_turno WHERE pedida=? AND persona=?",
                params![t.pedida, t.persona],
            )?;
            Ok(())
        })?;
        Ok(())
    }
}
