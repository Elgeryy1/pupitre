//! Dos retos para empezar, de defensa y de análisis. No llevan nada que sirva para atacar fuera.
use super::*;

struct Ejemplo {
    titulo: &'static str,
    tipo: &'static str,
    enunciado: &'static str,
    pistas: &'static [(&'static str, i64)],
    preparar: &'static str,
    solucion: &'static str,
}

const EJEMPLOS: [Ejemplo; 2] = [
    Ejemplo {
        titulo: "¿Por dónde entraron?",
        tipo: "analisis",
        enunciado: "Alguien ha entrado en el servidor sin permiso. En /var/log/reto/acceso.log está el registro de entradas.\n\nAverigua qué entrada fue la del intruso: el identificador de esa sesión es el código.\n\nTienes pocos intentos, así que no pruebes a boleo: explica antes, para ti, por qué es esa.",
        pistas: &[
            (
                "Quien adivina contraseñas deja muchos fallos seguidos desde una misma dirección.",
                10,
            ),
            (
                "Con «grep Failed» y contando direcciones verás varias insistentes. Solo una acaba entrando.",
                20,
            ),
        ],
        preparar: include_str!("registro.sh"),
        solucion: "La dirección 203.0.113.x prueba muchas veces la misma cuenta y después entra. El código es la sesión de esa línea «Accepted». Medidas: claves en vez de contraseñas, límite de intentos y quitar las cuentas que sobran.",
    },
    Ejemplo {
        titulo: "Cierra lo que está abierto",
        tipo: "defensa",
        enunciado: "Han dejado un servicio de clase sin cuidado. Revisa /srv/reto y /etc/reto/servicio.conf.\n\nArregla los permisos peligrosos y la configuración: quién puede leer y escribir cada cosa, dónde escucha, qué contraseña tiene y qué enseña.\n\nCuando creas que está, ejecuta «sudo revisar-reto». Con todo en orden te da el código.",
        pistas: &[
            (
                "Con «ls -l» mira la última terna de permisos: es lo que puede hacer cualquiera.",
                10,
            ),
            (
                "Son siete cosas: la carpeta, el archivo de notas, el guion que ejecuta root, y en la configuración sus permisos, dónde escucha, la clave y la depuración.",
                20,
            ),
        ],
        preparar: include_str!("permisos.sh"),
        solucion: "Carpeta sin escritura para otros; notas.csv y servicio.conf sin permisos para otros; copia.sh sin escritura para grupo ni otros; escucha = 127.0.0.1, clave de 12 o más caracteres y depurar = no.",
    },
];

/// Crea los que todavía no tenga quien los pide.
pub(super) fn crear(c: &mut Contexto<'_>) -> Res<Cambio> {
    let mut hechos = 0;
    for e in &EJEMPLOS {
        if c.bd
            .prepare("SELECT 1 FROM retos WHERE autor=? AND titulo=?")?
            .exists(params![c.persona.id, e.titulo])?
        {
            continue;
        }
        let pistas = e
            .pistas
            .iter()
            .map(|(texto, coste)| json!({"texto":texto,"coste":coste}))
            .collect::<Vec<_>>();
        c.bd.execute(
            "INSERT INTO retos(id,titulo,enunciado,tipo,puntos,pistas,preparar,solucion,autor,creado) VALUES(?,?,?,?,100,?,?,?,?,?)",
            params![crear::clave(), e.titulo, e.enunciado, e.tipo, serde_json::to_string(&pistas).map_err(Error::from)?, e.preparar, e.solucion, c.persona.id, c.ahora],
        )?;
        hechos += 1;
    }
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":hechos}),
        (hechos > 0).then(|| "Añade los retos de ejemplo".into()),
    ))
}
