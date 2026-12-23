//! Claves públicas de SSH. Se guardan tal como las vuelve a escribir el lector, nunca lo que se ha pegado.
use super::*;
use base64ct::{Base64, Encoding};
use ring::{agreement, rand::SystemRandom};
use russh::keys::{
    PublicKey,
    ssh_key::{HashAlg, public::EcdsaPublicKey, public::KeyData},
};

const MAXIMO: i64 = 10;

fn blanco(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}
fn blanco_ascii(c: char) -> bool {
    matches!(c, ' ' | '\t'..='\r')
}

/// «algoritmo base64 comentario», en una línea.
fn linea(t: &str) -> Option<(Option<&str>, String, String)> {
    let (algoritmo, resto) = t.split_once(blanco_ascii)?;
    let resto = resto.trim_start_matches(blanco_ascii);
    let (datos, nota) = resto.split_once(blanco_ascii).unwrap_or((resto, ""));
    Some((
        Some(algoritmo),
        datos.to_owned(),
        nota.trim_matches(blanco_ascii).to_owned(),
    ))
}

/// El formato de varias líneas de PuTTY y otros (RFC 4716).
fn bloque(t: &str) -> Option<(Option<&str>, String, String)> {
    let (mut cabecera, mut datos, mut nota) = (String::new(), String::new(), String::new());
    let mut lineas = t.lines().map(|l| l.trim_end_matches(blanco_ascii));
    if lineas.next()? != "---- BEGIN SSH2 PUBLIC KEY ----" {
        return None;
    }
    for l in lineas {
        if l == "---- END SSH2 PUBLIC KEY ----" {
            return Some((None, datos, nota));
        }
        if !datos.is_empty() {
            datos.push_str(l);
        } else if let Some(sigue) = l.strip_suffix('\\') {
            cabecera.push_str(sigue);
        } else {
            cabecera.push_str(l);
            let Some((campo, valor)) = cabecera.split_once(':') else {
                datos = std::mem::take(&mut cabecera);
                continue;
            };
            if campo.trim() == "Comment" {
                let v = valor.trim();
                nota = v
                    .strip_prefix('"')
                    .and_then(|v| v.strip_suffix('"'))
                    .unwrap_or(v)
                    .to_owned();
            }
            cabecera.clear();
        }
    }
    None
}

/// Una clave mal copiada puede no ser un punto de su curva. «ring» no trae la P-521.
fn en_la_curva(k: &EcdsaPublicKey) -> bool {
    let curva = match k {
        EcdsaPublicKey::NistP256(_) => &agreement::ECDH_P256,
        EcdsaPublicKey::NistP384(_) => &agreement::ECDH_P384,
        EcdsaPublicKey::NistP521(_) => return true,
    };
    let punto = agreement::UnparsedPublicKey::new(curva, k.as_sec1_bytes());
    agreement::EphemeralPrivateKey::generate(curva, &SystemRandom::new())
        .is_ok_and(|mia| agreement::agree_ephemeral(mia, &punto, |_| ()).is_ok())
}

struct Leida {
    clave: String,
    huella: String,
    nota: String,
}

fn leer(v: &Value) -> Result<Leida, &'static str> {
    const NADA: &str =
        "Eso no parece una clave pública. Copia la línea entera del archivo que acaba en .pub.";
    const ANTIGUA: &str = "Esa clave es de un tipo antiguo o demasiado corta. Crea una nueva con: ssh-keygen -t ed25519";
    let t = v
        .as_str()
        .filter(|s| s.chars().count() <= 20000)
        .unwrap_or("")
        .trim_matches(blanco);
    if t.contains("PRIVATE KEY") || t.starts_with("PuTTY-User-Key-File") {
        return Err(
            "Eso es la clave privada: no se la des a nadie, tampoco a Pupitre. Pega la otra, la del archivo que acaba en .pub.",
        );
    }
    let varias = t.starts_with("---- BEGIN SSH2");
    if t.is_empty() || t.contains('\n') && !varias || t.contains('\0') {
        return Err(
            "Pega la clave pública entera, en una sola línea. Empieza por «ssh-ed25519» o «ssh-rsa».",
        );
    }
    let partes = if varias { bloque(t) } else { linea(t) };
    let (algoritmo, datos, nota) = partes.filter(|_| t.is_ascii()).ok_or(NADA)?;
    let datos = Base64::decode_vec(&datos).map_err(|_| NADA)?;
    // Python las sabe leer y las rechaza por su tipo. Aquí basta con el nombre que llevan dentro.
    for tipo in ["ssh-ed448", "ecdsa-sha2-1.3.132.0.10"] {
        let dentro = datos
            .get(4..)
            .is_some_and(|b| b.starts_with(tipo.as_bytes()));
        if dentro && algoritmo.is_none_or(|a| a == tipo) {
            return Err(ANTIGUA);
        }
    }
    let k = PublicKey::from_bytes(&datos)
        .ok()
        .filter(|k| algoritmo.is_none_or(|a| a == k.algorithm().as_str()))
        .ok_or(NADA)?;
    match k.key_data() {
        KeyData::Ed25519(_) | KeyData::SkEd25519(_) | KeyData::SkEcdsaSha2NistP256(_) => {}
        KeyData::Ecdsa(e) if en_la_curva(e) => {}
        KeyData::Rsa(r) => {
            let (n, e) = (r.n().as_bytes(), r.e().as_bytes());
            if e.last().is_none_or(|b| b % 2 == 0) || e == [1] {
                return Err(NADA);
            }
            let vacios = n.first().map_or(0, |b| b.leading_zeros() as usize);
            if n.len() * 8 - vacios < 3072 {
                return Err(ANTIGUA);
            }
        }
        KeyData::Dsa(_) => return Err(ANTIGUA),
        _ => return Err(NADA),
    }
    Ok(Leida {
        clave: format!(
            "{} {}",
            k.algorithm().as_str(),
            Base64::encode_string(&k.to_bytes().map_err(|_| NADA)?)
        ),
        huella: k.fingerprint(HashAlg::Sha256).to_string(),
        nota: nota
            .chars()
            .filter(|c| c.is_ascii_alphanumeric() || "_@.+ -".contains(*c))
            .take(40)
            .collect(),
    })
}

pub(super) fn nueva(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let k = match leer(&c.datos["clave"]) {
        Ok(k) => k,
        Err(m) => return Ok(mal(m)),
    };
    let nombre = escrito(&c.datos["nombre"])
        .split(blanco)
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" ")
        .chars()
        .take(40)
        .collect::<String>();
    let nombre = [nombre, k.nota]
        .into_iter()
        .find(|s| !s.is_empty())
        .unwrap_or_else(|| "Mi equipo".to_owned());
    let (suyas, puesta): (i64, bool) = c.bd.query_row(
        "SELECT (SELECT count(*) FROM claves_ssh WHERE persona=?),EXISTS(SELECT 1 FROM claves_ssh WHERE huella=?)",
        params![c.persona.id, k.huella],
        |r| Ok((r.get(0)?, r.get(1)?)),
    )?;
    if suyas >= MAXIMO {
        return Ok(personas::conflicto(&format!(
            "Ya tienes {MAXIMO} claves. Quita antes una que no uses."
        )));
    }
    if puesta {
        return Ok(personas::conflicto(
            "Esa clave ya está puesta. Cada persona necesita la suya: crea una nueva.",
        ));
    }
    c.bd.execute(
        "INSERT INTO claves_ssh(persona,nombre,clave,huella,creado) VALUES(?,?,?,?,?)",
        params![c.persona.id, nombre, k.clave, k.huella, c.ahora],
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"huella":k.huella}),
        Some(format!("Añade la clave SSH «{nombre}»")),
    ))
}

// Lo que estuviera abierto con ella lo corta `entradas::vigia` en cuanto se guarda.
pub(super) fn borrar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let id: i64 = c.camino[1].parse()?;
    let nombre: Option<String> =
        c.bd.query_row(
            "DELETE FROM claves_ssh WHERE id=? AND persona=? RETURNING nombre",
            params![id, c.persona.id],
            |r| r.get(0),
        )
        .optional()?;
    Ok(match nombre {
        Some(n) => Cambio::bien(&format!("Quita la clave SSH «{n}»")),
        None => Cambio::fallo(StatusCode::NOT_FOUND, "Esa clave no existe."),
    })
}
