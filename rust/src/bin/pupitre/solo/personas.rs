use super::*;

use rusqlite::OptionalExtension;
use sesion::consultas::{cuota_guardada, nombres};

/// Quien se haga con una clave de API no debe poder dejarse hecha una cuenta que mande: ni creándola ni ascendiendo otra.
pub(super) const SIN_MANDO: &str =
    "Con una clave de API solo se crean cuentas de alumnado y docentes.";

pub(super) fn identificador(id: &str) -> bool {
    (1..=12).contains(&id.len()) && id.bytes().all(|x| x.is_ascii_digit())
}

pub(super) fn ruta(m: &Method, camino: &[&str]) -> Option<Ruta> {
    if matches!(*m, Method::GET | Method::HEAD) && camino == ["uso"] {
        return Some(Ruta::nueva(Rol::Docente, uso::consultar));
    }
    if matches!(*m, Method::GET | Method::HEAD) && camino == ["personas", "csv"] {
        return Some(Ruta::nueva(Rol::Gestor, exportar));
    }
    if m == Method::DELETE && matches!(camino, ["personas", id] if identificador(id)) {
        return Some(Ruta::nueva(Rol::Gestor, |c| operar(c, true)));
    }
    if m != Method::POST {
        return None;
    }
    Some(match camino {
        ["personas"] => Ruta::nueva(Rol::Gestor, alta).temporal(),
        ["personas", "csv"] | ["personas", "csv", "cambios"] => {
            Ruta::nueva(Rol::Gestor, importar::procesar)
        }
        ["personas", "bloque"] => Ruta::nueva(Rol::Docente, bloque::aplicar),
        ["personas", "claves"] => Ruta::nueva(Rol::Docente, pedir).en_persona(),
        ["cuotas"] => Ruta::nueva(Rol::Gestor, cuotas::guardar),
        ["volver"] => Ruta::nueva(Rol::Alumno, suplencias::volver),
        ["personas", id, "ver-como"] if identificador(id) => {
            Ruta::nueva(Rol::Admin, gestionar).en_persona()
        }
        ["conservacion"] => Ruta::nueva(Rol::Admin, conservar),
        ["personas", id, "borrar"] if identificador(id) => Ruta::nueva(Rol::Gestor, gestionar),
        ["personas", id] if identificador(id) => Ruta::nueva(Rol::Gestor, gestionar),
        ["personas", id, "clave" | "sesiones"] if identificador(id) => {
            let ruta = Ruta::nueva(Rol::Docente, gestionar);
            if camino[2] == "clave" {
                ruta.en_persona().temporal()
            } else {
                ruta
            }
        }
        ["categorias", cat, "politica"] | ["categorias", cat, "politica", _]
            if (1..=40).contains(&cat.len())
                && cat
                    .bytes()
                    .all(|x| x.is_ascii_lowercase() || x.is_ascii_digit() || x == b'-') =>
        {
            Ruta::nueva(Rol::Gestor, normas)
        }
        _ => return None,
    })
}

pub(super) struct Temporal {
    pub(super) clave: String,
    pub(super) guardada: String,
}

impl Temporal {
    pub fn nueva() -> Result<Self, Error> {
        fn elegir(s: &[u8]) -> char {
            s[rand::random_range(0..s.len())] as char
        }
        let mut clave = String::new();
        for n in 0..3 {
            if n > 0 {
                clave.push('-')
            }
            for _ in 0..3 {
                clave.push(elegir(b"bdfglmnprstz"));
                clave.push(elegir(b"aeiou"));
            }
        }
        clave.push_str(&rand::random_range(10..100).to_string());
        Ok(Self {
            guardada: claves::cifrar(&clave)?,
            clave,
        })
    }
}

pub(super) fn mal(m: &str) -> Cambio {
    Cambio::fallo(StatusCode::BAD_REQUEST, m)
}
pub(super) fn conflicto(m: &str) -> Cambio {
    Cambio::fallo(StatusCode::CONFLICT, m)
}
pub(super) fn baja(bd: &Connection, cat: &str) -> rusqlite::Result<bool> {
    bd.prepare("SELECT 1 FROM bajas WHERE tipo='categoria' AND clave=?")?
        .exists([cat])
}

pub(super) fn cupo(
    bd: &Connection,
    cat: &str,
    grupo: &str,
    cantidad: i64,
    solo_grupo: bool,
) -> Result<Option<String>, Error> {
    for (ambito, clave, nombre, g) in [
        (
            "limite-grupo",
            format!("{cat}/{grupo}"),
            format!("el grupo {grupo}"),
            Some(grupo),
        ),
        (
            "limite-categoria",
            cat.to_owned(),
            "la categoría".to_owned(),
            None,
        ),
    ] {
        if g == Some("") || solo_grupo && g.is_none() {
            continue;
        }
        if let Some(max) = cuota_guardada(bd, ambito, &clave)?["personas"].as_i64() {
            let n: i64 = bd.query_row(
                "SELECT count(*) FROM personas WHERE categoria=?1 AND (?2 IS NULL OR grupo=?2)",
                params![cat, g],
                |r| r.get(0),
            )?;
            if n + cantidad > max {
                return Ok(Some(format!(
                    "No caben más cuentas: {nombre} tiene un máximo de {max}."
                )));
            }
        }
    }
    Ok(None)
}

fn alta(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let p = c.persona;
    let Some(rol) = serde_json::from_value::<Rol>(d["rol"].clone())
        .ok()
        .filter(|r| p.rol == Rol::Admin || *r < p.rol)
    else {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "No puedes crear ese tipo de cuenta.",
        ));
    };
    if rol >= Rol::Gestor && sesion::permiso(c.bd, c.huella)?.is_some() {
        return Ok(Cambio::fallo(StatusCode::FORBIDDEN, SIN_MANDO));
    }
    let cat = if p.rol != Rol::Admin || d["categoria"].is_null() || d["categoria"] == "" {
        &p.categoria
    } else {
        d["categoria"].as_str().unwrap_or("")
    };
    if !c
        .bd
        .prepare("SELECT 1 FROM categorias WHERE id=?")?
        .exists([cat])?
    {
        return Ok(mal("Revisa el tipo de cuenta y la categoría."));
    }
    let mut grupo =
        if d["grupo"].is_null() || d["grupo"].as_str().is_some_and(|s| s.trim().is_empty()) {
            String::new()
        } else {
            match claves::texto(d, "grupo", "el grupo", 30) {
                Ok(s) => s,
                Err(m) => return Ok(mal(&m)),
            }
        };
    if !grupo.is_empty() {
        grupo = grupos::existente(&nombres(c.bd, cat)?, grupo);
    }
    if baja(c.bd, cat)? {
        return Ok(conflicto("Esa categoría se está eliminando."));
    }
    if let Some(f) = cupo(c.bd, cat, &grupo, 1, false)? {
        return Ok(conflicto(&f));
    }
    if let Some(v) = d.get("parar_solo")
        && !v.as_str().is_some_and(|s| {
            s.len() < 6
                && s.bytes().all(|b| b.is_ascii_digit())
                && matches!(s.parse::<u32>(), Ok(0 | 10..=10080))
        })
    {
        return Ok(mal(
            "El tiempo de apagado va de 10 minutos a 7 días. Pon 0 para no usarlo.",
        ));
    }
    let usuario = match claves::usuario(d) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    let nombre = match claves::texto(d, "nombre", "el nombre", 60) {
        Ok(s) => s,
        Err(m) => return Ok(mal(&m)),
    };
    if c.bd
        .prepare("SELECT 1 FROM personas WHERE usuario=?")?
        .exists([&usuario])?
    {
        return Ok(conflicto(&format!("Ya existe el usuario «{usuario}».")));
    }
    let t = c
        .temporales
        .first()
        .ok_or("Falta la contraseña temporal.")?;
    let id = insertar(
        c.bd,
        &usuario,
        &nombre,
        Some((&grupo, rol, cat)),
        &t.guardada,
        c.ahora,
    )?;
    Ok(Cambio::json(
        StatusCode::CREATED,
        json!({"id":id,"usuario":usuario,"nombre":d["nombre"],"clave":t.clave}),
        Some(format!("Crea la cuenta {usuario} ({})", rol.nombre())),
    ))
}

pub(super) fn insertar(
    bd: &Connection,
    usuario: &str,
    nombre: &str,
    alta: Option<(&str, Rol, &str)>,
    guardada: &str,
    ahora: f64,
) -> Result<i64, Error> {
    let datos = alta.unwrap_or(("", Rol::Admin, "general"));
    insertar_con(bd, usuario, nombre, datos, guardada, ahora, alta.is_some())
}

/// «temporal»: tendrá que cambiar la contraseña al entrar.
pub(super) fn insertar_con(
    bd: &Connection,
    usuario: &str,
    nombre: &str,
    (grupo, rol, cat): (&str, Rol, &str),
    guardada: &str,
    ahora: f64,
    temporal: bool,
) -> Result<i64, Error> {
    bd.execute("INSERT INTO personas(id,usuario,nombre,grupo,rol,clave,cambiar,creado,categoria)
        VALUES(1+MAX((SELECT COALESCE(MAX(id),0) FROM personas),
        (SELECT COALESCE(MAX(CAST(valor AS INTEGER)),0) FROM ajustes WHERE clave='ultima_persona')),?,?,?,?,?,?,?,?)",
        params![usuario,nombre,grupo,rol.nombre(),guardada,temporal,ahora,cat])?;
    Ok(bd.last_insert_rowid())
}

fn gestionar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    operar(c, false)
}

fn operar(c: &mut Contexto<'_>, eliminar: bool) -> Result<Cambio, Error> {
    let id = c.camino[1].parse::<i64>()?;
    let oculta = || Cambio::fallo(StatusCode::NOT_FOUND, "Esa cuenta no existe.");
    if id == c.persona.id {
        return Ok(conflicto("No puedes hacer esto con tu propia cuenta."));
    }
    let Some((usuario, nombre, rol, categoria, externa)) =
        c.bd.query_row(
            "SELECT usuario,nombre,rol,categoria,clave='externa$$' FROM personas WHERE id=?",
            [id],
            |r| {
                Ok((
                    r.get::<_, String>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, bool>(4)?,
                ))
            },
        )
        .optional()?
    else {
        return Ok(oculta());
    };
    let otra = Persona {
        id,
        categoria,
        rol: serde_json::from_value(json!(rol))?,
    };
    if !c.persona.manda_sobre(c.bd, &otra)? {
        return Ok(oculta());
    }
    if eliminar {
        return despedir::sin_escritorios(c, id, &usuario, &nombre);
    }
    if c.camino.len() == 2 {
        return editar::cuenta(c, otra, usuario, nombre);
    }
    if c.camino[2] == "borrar" {
        return despedir::cuenta(c, otra, usuario);
    }
    if c.camino[2] == "ver-como" {
        return suplencias::ver(c, otra, usuario);
    }
    if c.camino[2] == "sesiones" {
        let n = c.bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
        return Ok(Cambio::json(
            StatusCode::OK,
            json!({"hechos":n}),
            Some(format!("Cierra las sesiones de {usuario}")),
        ));
    }
    if externa && c.bd.prepare("SELECT 1 FROM identidades i JOIN proveedores v ON v.id=i.proveedor WHERE i.persona=? AND v.activo=1")?.exists([id])?{
        return Ok(conflicto(&format!("{nombre} entra con una cuenta externa. Su contraseña se cambia donde se la dieron.")))
    }
    let t = c
        .temporales
        .first()
        .ok_or("Falta la contraseña temporal.")?;
    cambiar(c.bd, id, &t.guardada, c.ahora, true)?;
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"nombre":nombre,"usuario":usuario,"clave":t.clave}),
        Some(format!("Renueva la contraseña de {usuario}")),
    ))
}

pub(super) fn cambiar(
    bd: &Connection,
    id: i64,
    clave: &str,
    t: f64,
    temporal: bool,
) -> Result<(), Error> {
    bd.execute(
        "UPDATE personas SET clave=?,cambiar=?,clave_desde=? WHERE id=?",
        params![clave, temporal, t, id],
    )?;
    bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
    Ok(())
}

fn validar(d: &mut Value) -> bool {
    if d.get("ultimas").is_none() {
        d["ultimas"] = json!(0)
    }
    if d.as_object().is_none_or(|o| o.len() != 8)
        || !d["sin_usuario"].is_boolean()
        || !matches!(d["dias"].as_u64(), Some(0 | 30..=1000))
        || !matches!(d["ultimas"].as_u64(), Some(0..=10))
    {
        return false;
    }
    let Some(largo @ 10..=64) = d["largo"].as_u64() else {
        return false;
    };
    let mut total = 0;
    for k in ["minuscula", "mayuscula", "numero", "simbolo"] {
        if let Some(b) = d[k].as_bool() {
            d[k] = json!(u8::from(b))
        }
        let Some(n @ 0..=10) = d[k].as_u64() else {
            return false;
        };
        total += n;
    }
    total <= largo
}

fn normas(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let cat = c.camino[1];
    let rol = match c.camino.get(3) {
        None => None,
        Some(s) => match serde_json::from_value::<Rol>(json!(s)) {
            Ok(r) => Some(r),
            Err(_) => {
                return Ok(Cambio::fallo(
                    StatusCode::NOT_FOUND,
                    "Ese tipo de cuenta no existe.",
                ));
            }
        },
    };
    let nombre =
        c.bd.query_row("SELECT nombre FROM categorias WHERE id=?", [cat], |r| {
            r.get::<_, String>(0)
        })
        .optional()?;
    let Some(nombre) = nombre.filter(|_| c.persona.rol == Rol::Admin || cat == c.persona.categoria)
    else {
        return Ok(Cambio::fallo(
            StatusCode::NOT_FOUND,
            "Esa categoría no existe.",
        ));
    };
    if baja(c.bd, cat)? {
        return Ok(conflicto("Esa categoría se está eliminando."));
    }
    if rol.is_some_and(|r| r > c.persona.rol) {
        return Ok(Cambio::fallo(
            StatusCode::FORBIDDEN,
            "Esas normas las pone administración.",
        ));
    }
    let mut clave = format!("politica:{cat}");
    let mut mensaje = format!("Cambia las normas de contraseña de «{nombre}»");
    let mut d = c.datos.clone();
    if let Some(r) = rol {
        clave.push_str(&format!(":{}", r.nombre()));
        mensaje.push_str(&format!(" para {}", r.nombre()));
        if let Some(o) = d.as_object_mut() {
            o.remove("propia");
        }
    }
    if rol.is_some() && c.datos["propia"] == false {
        c.bd.execute("DELETE FROM ajustes WHERE clave=?", [clave])?;
    } else {
        if !validar(&mut d) {
            return Ok(mal(
                "Revisa los datos: entre 10 y 64 caracteres, hasta 10 de cada clase sin pasar de la longitud, y una caducidad de 30 a 1000 días o ninguna.",
            ));
        }
        c.bd.execute("INSERT INTO ajustes(clave,valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",params![clave,d.to_string()])?;
    }
    c.bd.execute("DELETE FROM claves_antes WHERE NOT EXISTS(SELECT 1 FROM ajustes WHERE clave LIKE 'politica:%' AND json_extract(valor,'$.ultimas')>0)",[])?;
    Ok(Cambio::bien(&mensaje))
}

fn pedir(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let (mut donde, mut args) = c.persona.alcance("p");
    let mut ids = None;
    let quien = match d["a"].as_str() {
        Some("personas") => {
            let Some(lista) = d["ids"].as_array().filter(|v| v.len() <= 500) else {
                return Ok(mal("Revisa la lista."));
            };
            ids = Some(
                lista
                    .iter()
                    .filter_map(Value::as_i64)
                    .collect::<std::collections::HashSet<_>>(),
            );
            "a ".to_owned()
        }
        Some("grupo" | "categoria") => {
            let grupo = d["a"] == "grupo";
            let cat = match d["categoria"].as_str() {
                None | Some("") if grupo && (d["categoria"].is_null() || d["categoria"] == "") => {
                    &c.persona.categoria
                }
                x => x.unwrap_or_default(),
            };
            if let Some(f) = grupos::comprobar(c, cat)? {
                return Ok(f);
            }
            donde.push_str(" AND p.categoria=?");
            args.push(cat.to_owned().into());
            if grupo {
                let g = d["nombre"].as_str().unwrap_or_default();
                if !nombres(c.bd, cat)?.iter().any(|s| s == g) {
                    return Ok(Cambio::fallo(StatusCode::NOT_FOUND, "Ese grupo no existe."));
                }
                donde.push_str(" AND p.grupo=?");
                args.push(g.to_owned().into());
                format!("al grupo «{g}», ")
            } else {
                let nombre: String =
                    c.bd.query_row("SELECT nombre FROM categorias WHERE id=?", [cat], |r| {
                        r.get(0)
                    })?;
                format!("a la categoría «{nombre}», ")
            }
        }
        Some("todos") => "a todo el mundo, ".to_owned(),
        _ => return Ok(mal("Elige a quién se lo pides.")),
    };
    let mut consulta = c.bd.prepare(&format!(
        "SELECT p.id,p.rol,p.clave='externa$$' FROM personas p WHERE {donde}"
    ))?;
    let mut filas = consulta.query(rusqlite::params_from_iter(args))?;
    let mut externas = 0;
    let mut suyas = Vec::new();
    while let Some(r) = filas.next()? {
        let id: i64 = r.get(0)?;
        let rol: Rol = serde_json::from_value(json!(r.get::<_, String>(1)?))?;
        if id == c.persona.id
            || ids.as_ref().is_some_and(|v| !v.contains(&id))
            || (c.persona.rol != Rol::Admin && c.persona.rol <= rol)
        {
            continue;
        }
        if r.get::<_, bool>(2)? {
            externas += 1
        } else {
            suyas.push(id)
        }
    }
    let no = d["no"] == true;
    for id in &suyas {
        c.bd.execute(
            "UPDATE personas SET motivo_clave=? WHERE id=? AND cambiar=0",
            params![if no { "" } else { "pedida" }, id],
        )?;
        if !no && d["ya"] == true {
            c.bd.execute("DELETE FROM sesiones WHERE persona=?", [id])?;
        }
    }
    let n = suyas.len();
    let verbo = if no { "Deja de pedir" } else { "Pide" };
    let cuentas = if n == 1 { "cuenta" } else { "cuentas" };
    Ok(Cambio::json(
        StatusCode::OK,
        json!({"hechos":n,"externas":externas}),
        (n > 0).then(|| format!("{verbo} una contraseña nueva {quien}{n} {cuentas}")),
    ))
}

fn conservar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    let d = c.datos;
    let dias = |k: &str| d[k].as_i64().filter(|v| (7..=3650).contains(v));
    let (Some(acciones), Some(entradas), Some(uso), Some(3)) = (
        dias("acciones"),
        dias("entradas"),
        dias("uso"),
        d.as_object().map(|o| o.len()),
    ) else {
        return Ok(mal("Pon entre 7 y 3650 días en cada apartado."));
    };
    c.bd.execute("INSERT INTO ajustes(clave,valor) VALUES('conservacion',?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",[d.to_string()])?;
    c.bd.execute("DELETE FROM sesiones WHERE caduca<?", [c.ahora])?;
    for (tabla, id, condicion, plazo) in [
        ("registro", "id", "cuando<?", acciones),
        ("accesos", "n", "desde<? AND huella IS NULL", entradas),
        ("usos", "n", "hasta<? AND abierto=0", uso),
    ] {
        c.bd.execute(
            &format!("DELETE FROM {tabla} WHERE {condicion}"),
            [c.ahora - (plazo * 86400) as f64],
        )?;
        c.bd.execute(
            &format!("DELETE FROM {tabla} WHERE {id}<=(SELECT MAX({id}) FROM {tabla})-300000"),
            [],
        )?;
    }
    Ok(Cambio::bien(&format!(
        "Conserva las acciones {acciones} días, las entradas {entradas} y el uso {uso}"
    )))
}

fn exportar(c: &mut Contexto<'_>) -> Result<Cambio, Error> {
    use sesion::consultas::{adjunto_csv, cuentas, fecha_csv, parametros};
    let Some(q) = parametros(c.uri) else {
        return Ok(mal("Petición no válida."));
    };
    let categorias =
        c.bd.prepare("SELECT id,nombre FROM categorias")?
            .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
            .collect::<rusqlite::Result<std::collections::BTreeMap<_, _>>>()?;
    let lista = cuentas(c.bd, c.persona)?;
    let mut filas = Vec::new();
    for p in lista.as_array().ok_or("Faltan las cuentas.")? {
        if ["categoria", "grupo", "rol"]
            .iter()
            .any(|k| q.get(*k).is_some_and(|s| p[*k] != s.as_str()))
        {
            continue;
        }
        let campo = |k: &str| p[k].as_str().map(str::to_owned);
        let secundarios = p["secundarios"]
            .as_array()
            .ok_or("Faltan los grupos.")?
            .iter()
            .filter_map(Value::as_str)
            .collect::<Vec<_>>()
            .join("|");
        filas.push(vec![
            campo("usuario"),
            campo("nombre"),
            campo("grupo"),
            Some(secundarios),
            categorias
                .get(p["categoria"].as_str().unwrap_or_default())
                .cloned(),
            campo("rol"),
            Some(if p["activa"] == 1 { "sí" } else { "no" }.to_owned()),
            fecha_csv(&p["entrada"])?,
            fecha_csv(&p["creado"])?,
        ]);
    }
    let n = filas.len();
    let cab = [
        "usuario",
        "nombre",
        "grupo",
        "secundarios",
        "categoria",
        "rol",
        "activa",
        "ultimo_acceso",
        "creada",
    ];
    Ok(Cambio {
        respuesta: adjunto_csv("personas", &cab, &filas)?,
        registro: Some(format!(
            "Exporta {n} {}",
            if n == 1 { "cuenta" } else { "cuentas" }
        )),
    })
}
