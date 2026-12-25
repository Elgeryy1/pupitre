//! En qué servidor se crea un escritorio. Sin base ni máquinas: solo cuentas.

/// Un servidor candidato. El 0 es el principal.
#[derive(Clone, Debug)]
pub(crate) struct Sitio {
    pub id: i64,
    /// MiB para escritorios.
    pub ram: i64,
    /// MiB de los escritorios que ya tiene.
    pub asignada: i64,
    /// Bytes libres donde van los discos.
    pub disco: i64,
    /// Contesta, está confirmado y no está en mantenimiento.
    pub vale: bool,
}
/// Lo mínimo que debe quedar libre para poner un escritorio más.
pub(crate) const DISCO_MINIMO: i64 = 10 << 30;

/// El de más memoria sin asignar; a igualdad, el primero. `forzado`: el que ha elegido administración.
/// Si ninguno tiene memoria de sobra se sigue eligiendo el más desahogado: hay más escritorios creados que encendidos.
pub(crate) fn elegir(sitios: &[Sitio], forzado: Option<i64>) -> Result<i64, &'static str> {
    if let Some(n) = forzado {
        let s = sitios.iter().find(|s| s.id == n);
        return match s {
            None => Err("Ese servidor no existe."),
            Some(s) if !s.vale => Err("Ese servidor no admite escritorios nuevos ahora."),
            Some(s) if s.disco < DISCO_MINIMO => Err("Ese servidor no tiene sitio en disco."),
            Some(s) => Ok(s.id),
        };
    }
    sitios
        .iter()
        .filter(|s| s.vale && s.disco >= DISCO_MINIMO)
        .max_by_key(|s| (s.ram - s.asignada, -s.id))
        .map(|s| s.id)
        .ok_or("Ningún servidor tiene sitio para otro escritorio.")
}

#[cfg(test)]
mod pruebas {
    use super::*;

    fn s(id: i64, ram: i64, asignada: i64) -> Sitio {
        Sitio {
            id,
            ram,
            asignada,
            disco: 100 << 30,
            vale: true,
        }
    }
    #[test]
    fn al_de_mas_memoria_libre() {
        assert_eq!(elegir(&[s(0, 16000, 8000), s(1, 16000, 2000)], None), Ok(1));
        assert_eq!(elegir(&[s(0, 16000, 0), s(1, 16000, 0)], None), Ok(0));
        // Sin memoria de sobra en ninguno, el menos cargado.
        assert_eq!(elegir(&[s(0, 100, 900), s(1, 100, 400)], None), Ok(1));
    }
    #[test]
    fn treinta_se_reparten_segun_la_memoria_de_cada_uno() {
        let mut l = [s(0, 16000, 0), s(1, 32000, 0)];
        let mut cuantos = [0; 2];
        for _ in 0..30 {
            let n = elegir(&l, None).unwrap_or_default() as usize;
            cuantos[n] += 1;
            l[n].asignada += 2000;
        }
        assert_eq!(cuantos, [11, 19]);
    }
    #[test]
    fn mantenimiento_disco_y_forzado() {
        let mut l = [s(0, 1000, 0), s(1, 9000, 0)];
        l[1].vale = false;
        assert_eq!(elegir(&l, None), Ok(0));
        assert!(elegir(&l, Some(1)).is_err() && elegir(&l, Some(7)).is_err());
        assert_eq!(elegir(&l, Some(0)), Ok(0));
        l[0].disco = 1;
        assert!(elegir(&l, None).is_err() && elegir(&l, Some(0)).is_err());
    }
}
