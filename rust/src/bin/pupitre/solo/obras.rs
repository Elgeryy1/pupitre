//! Peticiones que necesitan algo de libvirt antes de contestar. Se comprueban con la base cogida, se hace con ella suelta y se vuelven a
//! comprobar enteras antes de confirmar: entretanto pueden haber cambiado los permisos, las cuotas o el escritorio.
use super::{
    central::{Central, Obra},
    faenas::Reserva,
    *,
};
use personas::conflicto;

impl PortalSolo {
    /// Para `discos/ID/…`: reserva el escritorio y su disco, y nadie más los toca mientras dura.
    pub(super) fn operar_con_obra(
        &self,
        q: &Quien,
        ruta: &Ruta,
        datos: Option<&Value>,
    ) -> Result<Respuesta, Error> {
        let (mut hechas, mut reservas) = (vec![], vec![]);
        for _ in 0..5 {
            let mut e = self.estado()?;
            // Con el estado cogido ya no se cuela nadie, y lo propio no cuenta como ocupado.
            reservas.clear();
            let antes = e.motor.clone();
            let real = antes.real().ok_or("El motor es simulado.")?;
            e.motor = Central::Real(Box::new(real.para_faena(&hechas)));
            let permisos = (ruta.rol, ruta.personal);
            let r = e.operar(self, q, permisos, datos.cloned(), &[], ruta.ejecutar);
            let falta = e.motor.real_mut().and_then(|r| r.falta.take());
            let bien = r.as_ref().is_ok_and(|r| r.status().is_success());
            let nuevo = std::mem::replace(&mut e.motor, antes);
            let Some(falta) = falta else {
                if let (true, Central::Real(x)) = (bien, nuevo) {
                    e.motor = Central::Real(Box::new(x.confirmada()));
                }
                return r;
            };
            let id = *q.camino().get(1).ok_or("Falta el escritorio.")?;
            let uuid: String =
                e.bd.0
                    .query_row("SELECT uuid FROM escritorios WHERE id=?", [id], |f| {
                        f.get(0)
                    })?;
            let real = e.motor.real().ok_or("El motor es simulado.")?;
            let mut k = real.kvm.clone();
            if let Obra::Liberar { volumen, .. } = &falta {
                // Puede tardar minutos: mientras, se puede parar.
                let clave = format!("liberar {uuid}");
                if real.ocupado(&clave) {
                    let ya = "Ya se está liberando espacio. Espera a que termine.";
                    return Ok(conflicto(ya).respuesta);
                }
                let _reserva = Reserva::nueva(real, &clave);
                drop(e);
                let antes = k.medida(volumen)?.ocupado;
                if let Err(f) = self.aplicar(&mut k, &falta, Duration::ZERO) {
                    eprintln!("Escritorio {id} (liberar): {f}");
                    return Ok(conflicto(discos::CALLADO).respuesta);
                }
                let liberado = (antes - k.medida(volumen)?.ocupado).max(0);
                let dato = json!({"liberado":liberado});
                return Ok(sesion::json_respuesta(StatusCode::OK, dato));
            }
            if real.ocupado(falta.de()) {
                return Ok(conflicto(escritorios::OCUPADO).respuesta);
            }
            reservas.push(Reserva::nueva(real, &uuid));
            reservas.push(Reserva::nueva(real, falta.de()));
            drop(e);
            if let Err(f) = self.aplicar(&mut k, &falta, Duration::ZERO) {
                eprintln!("Escritorio {id}: {f}");
                return Err(f);
            }
            hechas.push(falta);
        }
        Err("La operación no termina de prepararse.".into())
    }
}

#[cfg(test)]
#[path = "obras/pruebas.rs"]
mod pruebas;
