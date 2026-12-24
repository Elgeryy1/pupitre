//! La red cerrada. Se mira en el servidor y con lo que hay apuntado, al abrir el reto y cada vez que arranca una de sus máquinas.
use super::*;
use std::collections::HashSet;

/// Por qué alguna de esas máquinas tiene salida o llega a quien no debe. Nada si el conjunto está cerrado.
/// Las redes de prácticas no tienen salida: solo pasan tramas entre las tarjetas que se les conectan.
pub(super) fn salida(bd: &Connection, maquinas: &[String]) -> Result<Option<String>, Error> {
    let suyas = maquinas.iter().map(String::as_str).collect::<HashSet<_>>();
    let ficha = "SELECT e.nombre,p.nombre,e.red,e.dueno FROM escritorios e JOIN personas p ON p.id=e.dueno WHERE e.id=?";
    for id in maquinas {
        let Some((nombre, de, red, dueno)) = bd
            .query_row(ficha, [id], |f| {
                Ok((
                    f.get::<_, String>(0)?,
                    f.get::<_, String>(1)?,
                    f.get::<_, String>(2)?,
                    f.get::<_, i64>(3)?,
                ))
            })
            .optional()?
        else {
            continue;
        };
        if red != "aislada" {
            return Ok(Some(format!(
                "«{nombre}» de {de} tiene internet. Quítaselo antes de abrir el reto."
            )));
        }
        let mut vecinas = bd.prepare(
            "SELECT r.nombre,e.id,e.nombre,p.nombre,e.dueno FROM tarjetas t JOIN tarjetas o ON o.red=t.red AND o.escritorio<>t.escritorio
             JOIN redes r ON r.id=t.red JOIN escritorios e ON e.id=o.escritorio JOIN personas p ON p.id=e.dueno
             WHERE t.escritorio=? AND e.estado<>'borrando' ORDER BY r.id,e.id",
        )?;
        let mut filas = vecinas.query([id])?;
        while let Some(f) = filas.next()? {
            let red: String = f.get(0)?;
            if !suyas.contains(f.get::<_, String>(1)?.as_str()) {
                let (otra, de): (String, String) = (f.get(2)?, f.get(3)?);
                return Ok(Some(format!(
                    "La red «{red}» llega a «{otra}» de {de}, que no es de este reto. Desconéctala antes."
                )));
            }
            if f.get::<_, i64>(4)? != dueno {
                return Ok(Some(format!(
                    "La red «{red}» une máquinas de dos personas. En un reto cada cual va solo con las suyas."
                )));
            }
        }
    }
    Ok(None)
}
