//! Contraseña temporal nueva para una cuenta de administración desde el servidor.
use super::{Error, sesion::ESQUEMA};
use base16ct::lower::encode_string;
use rusqlite::{Connection, OptionalExtension, params};
use std::{
    env,
    ffi::OsStr,
    path::{Path, PathBuf},
    time::{SystemTime, UNIX_EPOCH},
};

const USO: &str = "Uso: VDI_DATOS=<carpeta de datos> pupitre rescate <usuario de administración>";
const MOTIVO: &str = "Contraseña temporal puesta desde el servidor";
const CONSONANTES: &[u8] = b"bdfglmnprstz";
const VOCALES: &[u8] = b"aeiou";

fn carpeta_datos(vdi_datos: Option<&OsStr>, home: Option<&OsStr>) -> Option<PathBuf> {
    if let Some(d) = vdi_datos {
        return Some(PathBuf::from(d));
    }
    home.map(|h| PathBuf::from(h).join("vdi").join("datos"))
}

fn clave_temporal() -> String {
    fn elegir(s: &[u8]) -> char {
        s[rand::random_range(0..s.len())] as char
    }
    let mut clave = String::new();
    for n in 0..3 {
        if n > 0 {
            clave.push('-');
        }
        for _ in 0..3 {
            clave.push(elegir(CONSONANTES));
            clave.push(elegir(VOCALES));
        }
    }
    clave.push_str(&rand::random_range(10..100).to_string());
    clave
}

fn cifrar(clave: &str) -> Result<String, Error> {
    let sal = rand::random::<[u8; 16]>();
    let mut valor = [0u8; 64];
    let parametros =
        scrypt::Params::new(15, 8, 1).map_err(|_| "Parámetros de contraseña no válidos.")?;
    scrypt::scrypt(clave.as_bytes(), &sal, &parametros, &mut valor)
        .map_err(|_| "No se pudo cifrar la contraseña.")?;
    Ok(format!(
        "scrypt${}${}",
        encode_string(&sal),
        encode_string(&valor)
    ))
}

fn ahora() -> Result<f64, Error> {
    Ok(SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs_f64())
}

fn rescatar_en(datos: &Path, usuario: &str) -> Result<String, Error> {
    let ruta = datos.join("portal.db");
    if !ruta.is_file() {
        return Err(USO.into());
    }
    let mut bd = Connection::open(&ruta)?;
    // Antes de escribir nada, como `Almacen` en Python.
    let numero: i64 = bd.query_row("PRAGMA user_version", [], |r| r.get(0))?;
    if numero > ESQUEMA {
        return Err(format!(
            "Los datos son de una versión más nueva de Pupitre (número {numero}) y este programa llega al {ESQUEMA}. No se ha tocado nada."
        )
        .into());
    }
    bd.execute_batch("PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL; PRAGMA foreign_keys=ON;")?;
    let admin: Option<(i64, String)> = bd
        .query_row(
            "SELECT id, usuario FROM personas WHERE usuario=? AND rol='admin'",
            [usuario],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()?;
    let Some((id, nombre_usuario)) = admin else {
        let mut consulta = bd.prepare("SELECT usuario FROM personas WHERE rol='admin'")?;
        let lista = consulta
            .query_map([], |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        return Err(format!(
            "No hay ninguna cuenta de administración con ese usuario. Las que hay: {}",
            lista.join(", ")
        )
        .into());
    };
    let clave = clave_temporal();
    let guardada = cifrar(&clave)?;
    let cuando = ahora()?;
    let tx = bd.transaction()?;
    tx.execute(
        "UPDATE personas SET clave=?, cambiar=1, clave_desde=?, activa=1 WHERE id=?",
        params![guardada, cuando, id],
    )?;
    tx.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
    tx.execute(
        "INSERT INTO registro(cuando,quien,que,persona,rol,categoria) \
         SELECT ?,?,?,p.id,p.rol,p.categoria \
         FROM (SELECT 1) LEFT JOIN personas p ON p.usuario=?",
        params![cuando, nombre_usuario, MOTIVO, nombre_usuario],
    )?;
    tx.commit()?;
    Ok(clave)
}

fn rescatar(
    args: &[String],
    vdi_datos: Option<&OsStr>,
    home: Option<&OsStr>,
) -> Result<String, Error> {
    let [usuario] = args else {
        return Err(USO.into());
    };
    let Some(datos) = carpeta_datos(vdi_datos, home) else {
        return Err(USO.into());
    };
    rescatar_en(&datos, usuario)
}

pub fn ejecutar(args: Vec<String>) -> Result<(), Error> {
    let vdi_datos = env::var_os("VDI_DATOS");
    let home = env::var_os("HOME");
    let clave = rescatar(&args, vdi_datos.as_deref(), home.as_deref())?;
    println!("Contraseña temporal: {clave}");
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use base16ct::lower::decode;
    use subtle::ConstantTimeEq;

    const ESQUEMA: &str = "
        CREATE TABLE personas(
            id INTEGER PRIMARY KEY, usuario TEXT UNIQUE NOT NULL COLLATE NOCASE,
            nombre TEXT NOT NULL, grupo TEXT NOT NULL DEFAULT '',
            rol TEXT NOT NULL CHECK(rol IN('admin','gestor','docente','alumno')),
            clave TEXT NOT NULL, cambiar INTEGER NOT NULL DEFAULT 0,
            creado REAL NOT NULL, categoria TEXT NOT NULL DEFAULT 'general',
            activa INTEGER NOT NULL DEFAULT 1, clave_desde REAL);
        CREATE TABLE sesiones(
            huella TEXT PRIMARY KEY,
            persona INTEGER NOT NULL REFERENCES personas(id) ON DELETE CASCADE,
            caduca REAL NOT NULL);
        CREATE TABLE registro(
            id INTEGER PRIMARY KEY, cuando REAL NOT NULL, quien TEXT NOT NULL,
            que TEXT NOT NULL, persona INTEGER, rol TEXT, categoria TEXT);
    ";

    fn coincide(clave: &str, guardada: &str) -> bool {
        let Some((s, h)) = guardada
            .strip_prefix("scrypt$")
            .and_then(|v| v.split_once('$'))
        else {
            return false;
        };
        let (mut sal, mut esperado, mut calculado) = ([0u8; 16], [0u8; 64], [0u8; 64]);
        if decode(s, &mut sal).is_err() || decode(h, &mut esperado).is_err() {
            return false;
        }
        let Ok(params) = scrypt::Params::new(15, 8, 1) else {
            return false;
        };
        scrypt::scrypt(clave.as_bytes(), &sal, &params, &mut calculado).is_ok()
            && bool::from(calculado.ct_eq(&esperado))
    }

    fn es_clave_temporal(clave: &str) -> bool {
        let partes: Vec<&str> = clave.split('-').collect();
        if partes.len() != 3 {
            return false;
        }
        let (silabas, sufijo) = partes[2].split_at(6);
        let grupos = [partes[0], partes[1], silabas];
        let grupos_ok = grupos.iter().all(|g| {
            g.len() == 6
                && g.as_bytes()
                    .as_chunks::<2>()
                    .0
                    .iter()
                    .all(|p| CONSONANTES.contains(&p[0]) && VOCALES.contains(&p[1]))
        });
        grupos_ok
            && sufijo.len() == 2
            && sufijo.parse::<u32>().is_ok_and(|n| (10..=99).contains(&n))
    }

    fn preparar_bd(dir: &Path) -> Connection {
        let bd = Connection::open(dir.join("portal.db")).expect("abrir portal.db");
        bd.execute_batch(ESQUEMA).expect("crear esquema");
        bd.execute(
            "INSERT INTO personas(id,usuario,nombre,rol,clave,cambiar,creado,categoria,activa)
             VALUES(1,'jefe','Jefe','admin','scrypt$00$00',0,1.0,'general',1),
                   (2,'suplente','Suplente','admin','scrypt$00$00',0,2.0,'otros',0),
                   (3,'profe','Profe','docente','scrypt$00$00',0,3.0,'general',1)",
            [],
        )
        .expect("insertar personas");
        bd.execute(
            "INSERT INTO sesiones(huella,persona,caduca) VALUES('s1',1,9999999999.0),('s2',3,9999999999.0)",
            [],
        )
        .expect("insertar sesiones");
        bd
    }

    #[test]
    fn rescata_admin_activo_y_borra_sus_sesiones() {
        let dir = tempfile::tempdir().expect("tempdir");
        let bd = preparar_bd(dir.path());
        let clave = rescatar_en(dir.path(), "jefe").expect("rescate ok");
        assert!(es_clave_temporal(&clave));

        let (guardada, cambiar, activa, desde): (String, i64, i64, Option<f64>) = bd
            .query_row(
                "SELECT clave, cambiar, activa, clave_desde FROM personas WHERE id=1",
                [],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)),
            )
            .expect("leer admin");
        assert!(coincide(&clave, &guardada));
        assert_eq!(cambiar, 1);
        assert_eq!(activa, 1);
        assert!(desde.is_some());

        let sesiones_admin: i64 = bd
            .query_row("SELECT COUNT(*) FROM sesiones WHERE persona=1", [], |r| {
                r.get(0)
            })
            .expect("contar sesiones admin");
        let sesiones_profe: i64 = bd
            .query_row("SELECT COUNT(*) FROM sesiones WHERE persona=3", [], |r| {
                r.get(0)
            })
            .expect("contar sesiones profe");
        assert_eq!(sesiones_admin, 0);
        assert_eq!(sesiones_profe, 1);

        let (quien, que, persona, rol, categoria): (String, String, i64, String, String) = bd
            .query_row(
                "SELECT quien, que, persona, rol, categoria FROM registro",
                [],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?, r.get(4)?)),
            )
            .expect("leer registro");
        assert_eq!(quien, "jefe");
        assert_eq!(que, MOTIVO);
        assert_eq!(persona, 1);
        assert_eq!(rol, "admin");
        assert_eq!(categoria, "general");
    }

    #[test]
    fn reactiva_admin_inactivo() {
        let dir = tempfile::tempdir().expect("tempdir");
        let bd = preparar_bd(dir.path());
        let clave = rescatar_en(dir.path(), "suplente").expect("rescate ok");
        assert!(es_clave_temporal(&clave));

        let (guardada, cambiar, activa): (String, i64, i64) = bd
            .query_row(
                "SELECT clave, cambiar, activa FROM personas WHERE id=2",
                [],
                |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)),
            )
            .expect("leer admin inactivo");
        assert!(coincide(&clave, &guardada));
        assert_eq!(cambiar, 1);
        assert_eq!(activa, 1);

        let cat: String = bd
            .query_row("SELECT categoria FROM registro", [], |r| r.get(0))
            .expect("leer categoria");
        assert_eq!(cat, "otros");
    }

    #[test]
    fn rechaza_usuario_invalido_y_argumentos_erroneos() {
        let dir = tempfile::tempdir().expect("tempdir");
        let _bd = preparar_bd(dir.path());

        let err_profe = rescatar_en(dir.path(), "profe")
            .expect_err("docente no debe rescatarse")
            .to_string();
        assert_eq!(
            err_profe,
            "No hay ninguna cuenta de administración con ese usuario. Las que hay: jefe, suplente"
        );

        let err_falta = rescatar_en(dir.path(), "nadie")
            .expect_err("inexistente no debe rescatarse")
            .to_string();
        assert_eq!(
            err_falta,
            "No hay ninguna cuenta de administración con ese usuario. Las que hay: jefe, suplente"
        );

        let err_sin_args = rescatar(&[], Some(dir.path().as_os_str()), None)
            .expect_err("sin args")
            .to_string();
        assert_eq!(err_sin_args, USO);

        let err_muchos = rescatar(
            &["jefe".into(), "extra".into()],
            Some(dir.path().as_os_str()),
            None,
        )
        .expect_err("demasiados args")
        .to_string();
        assert_eq!(err_muchos, USO);

        let vacia = tempfile::tempdir().expect("tempdir vacia");
        let err_sin_bd = rescatar_en(vacia.path(), "jefe")
            .expect_err("sin portal.db")
            .to_string();
        assert_eq!(err_sin_bd, USO);
    }

    #[test]
    fn no_toca_datos_de_una_version_mas_nueva() {
        let dir = tempfile::tempdir().expect("tempdir");
        let bd = preparar_bd(dir.path());
        bd.execute_batch("PRAGMA user_version=99")
            .expect("subir número");
        let err = rescatar_en(dir.path(), "jefe")
            .expect_err("no debe escribir")
            .to_string();
        assert!(err.contains("versión más nueva"), "{err}");
        let clave: String = bd
            .query_row("SELECT clave FROM personas WHERE id=1", [], |r| r.get(0))
            .expect("leer clave");
        assert_eq!(clave, "scrypt$00$00");
    }
}
