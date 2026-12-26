//! Información pública de la página principal en el modo autónomo.
use super::*;
use entradas::permisos::{Modo, companeros, permite};
use rusqlite::OptionalExtension;
use rusqlite::params_from_iter;
use sesion::consultas::filas;
use std::collections::HashMap;

const CPUS: [i64; 4] = [1, 2, 3, 4];
const SISTEMAS: [(&str, &str, &str, i64); 4] = [
    ("linux", "Linux", "bios", 0),
    ("win10", "Windows 10", "uefi", 0),
    ("win11", "Windows 11", "segura", 1),
    ("winserver", "Windows Server", "uefi", 0),
];

pub(super) fn ver(
    bd: &Connection,
    p: &Persona,
    suplente: bool,
    con_llave: bool,
    partes: estado_partes::Partes<'_>,
) -> Result<Value, Error> {
    let docente = p.al_menos(Rol::Docente);
    let categorias = if docente {
        filas(
            bd,
            "SELECT id,nombre,detalle FROM categorias WHERE ? OR id=? ORDER BY nombre",
            params![p.rol == Rol::Admin, p.categoria],
        )?
    } else {
        Vec::new()
    };
    let mut res = json!({
        "escritorios": escritorios(bd, p)?,
        "plantillas": plantillas(bd, p)?,
        "rams": minimas::NORMALES, "cpus": CPUS,
        "medios": medios(bd, p)?,
        "sistemas": sistemas(),
        "papelera": papelera(bd, p, &categorias)?,
        "avisos": avisos::pendientes(bd, p, entrada::ahora()?)?,
        "entradas": {"ssh": permite(bd, p, Modo::Ssh)?, "web": permite(bd, p, Modo::Web)?},
        "bienvenida": !suplente
            && !bd
                .prepare("SELECT 1 FROM bienvenidas WHERE persona=?")?
                .exists([p.id])?,
    });
    if res["entradas"]["web"] == true {
        if p.rol == Rol::Alumno {
            res["entradas"]["companeros"] = json!(companeros(bd, p)?.len());
        }
        let vistas = bd
            .prepare("SELECT escritorio,puerto FROM web_compartida")?
            .query_map([], |f| Ok((f.get(0)?, f.get(1)?)))?
            .collect::<rusqlite::Result<HashMap<String, i64>>>()?;
        for e in res["escritorios"].as_array_mut().into_iter().flatten() {
            if let Some(puerto) = e["id"].as_str().and_then(|id| vistas.get(id)) {
                e["web_compartida"] = json!(puerto);
            }
        }
    }
    if docente {
        res["personas"] = json!(personas(bd, p)?);
        res["categorias"] = json!(categorias);
        let docencia = bd
            .prepare("SELECT grupo FROM docencia WHERE persona=? ORDER BY grupo")?
            .query_map([p.id], |r| r.get::<_, String>(0))?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        res["docencia"] = json!(docencia);
        res["grupos"] = json!(p.grupos_que_lleva(bd)?);
        res["recursos"] = recursos(bd)?;
        res["bajas"] =
            json!(bd.query_row("SELECT count(*) FROM bajas", [], |r| r.get::<_, i64>(0))?);
    }
    if p.al_menos(Rol::Gestor) {
        let mut apagados = serde_json::Map::new();
        for f in filas(
            bd,
            "SELECT categoria,tras,inactivo FROM apagados WHERE ? OR categoria=?",
            params![p.rol == Rol::Admin, p.categoria],
        )? {
            let categoria = f["categoria"].as_str().ok_or("Falta la categoría.")?;
            apagados.insert(
                categoria.to_owned(),
                json!({"tras": f["tras"], "inactivo": f["inactivo"]}),
            );
        }
        res["apagados"] = Value::Object(apagados);
    }
    if p.rol == Rol::Admin {
        let m = sesion::ajuste(bd, "mantenimiento")?;
        res["mantenimiento"] = json!({
            "global": m["global"] == true,
            "categorias": m["categorias"].as_array().cloned().unwrap_or_default(),
        });
    }
    let ahora = entrada::ahora()?;
    partes.aula.estado(bd, p, &mut res)?;
    examen::estado(bd, p, partes.aula, ahora, &mut res)?;
    visores::estado(bd, partes.aula, &mut res)?;
    res["taller"] = true.into(); // la web solo enseña el taller si el portal lo tiene
    windows::estado(bd, p, partes.windows, &mut res)?;
    cuidado::estado(bd, p, ahora, &mut res)?;
    avisos_solos::estado(bd, p, ahora, &mut res)?;
    asistente::estado(
        bd,
        p,
        suplente,
        con_llave,
        partes.asistente,
        ahora,
        &mut res,
    )?;
    cuidar_discos::marcar(bd, partes.motor, &mut res)?;
    marcar_sin_entrada(bd, partes.motor, &mut res)?;
    let aula = partes.aula.clone();
    partes.poner(bd, p, &mut res)?;
    tandas::estado(bd, p, &mut res)?;
    // Después de todo: añade a los escritorios y a los despliegues.
    copiloto::estado(bd, &aula, p, &mut res)?;
    Ok(res)
}

/// De un nodo sin conexión o con un programa anterior: la web no ofrece SSH ni su web.
fn marcar_sin_entrada(bd: &Connection, motor: &Central, res: &mut Value) -> Result<(), Error> {
    let Some(red) = motor.red() else {
        return Ok(());
    };
    let de_nodos = bd
        .prepare(
            "SELECT e.id,e.uuid FROM escritorios e JOIN nodo_escritorios n ON n.escritorio=e.id",
        )?
        .query_map([], |f| {
            Ok((
                f.get(0)?,
                f.get::<_, Option<String>>(1)?.unwrap_or_default(),
            ))
        })?
        .collect::<rusqlite::Result<HashMap<String, String>>>()?;
    for e in res["escritorios"].as_array_mut().into_iter().flatten() {
        let uuid = e["id"].as_str().and_then(|id| de_nodos.get(id));
        if uuid.is_some_and(|u| red.sin_entrada(u).is_some()) {
            e["sin_entrada"] = json!(true);
        }
    }
    Ok(())
}

fn escritorios(bd: &Connection, p: &Persona) -> Result<Vec<Value>, Error> {
    let docente = p.al_menos(Rol::Docente);
    let (donde, mut args) = fichas_entradas::alcance_persona(p);
    args.insert(0, i64::from(docente).into());
    // Las columnas de acceso al disco y al hipervisor nunca salen por esta ruta.
    let sql = format!(
        "SELECT e.id,e.nombre,e.dueno,p.nombre dueno_nombre,p.grupo,p.categoria,e.plantilla,
         t.nombre plantilla_nombre,e.ram,e.cpu,e.red,e.estado,e.aviso,e.creado,e.visto,e.creador,
         e.version,e.disco,e.edita,e.detalle,e.so,e.firmware,e.tpm,e.disco_bus,
         e.tarjeta_red,e.video,e.arranque,e.disco_gb,e.disco2_gb,e.temporal,e.servidor,
         e.apagar_tras,e.apagar_inactivo,e.portada,d.id despliegue,e.pieza,d.nombre despliegue_nombre,
         (d.visible=0 OR EXISTS(SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno)) oculto,
         d.restaurable,e.tocado IS NOT NULL sin_publicar,
         (SELECT json_group_array(medio ORDER BY orden) FROM escritorio_medios m WHERE m.escritorio=e.id) medios
         FROM escritorios e JOIN personas p ON p.id=e.dueno JOIN plantillas t ON t.id=e.plantilla
         LEFT JOIN despliegues d ON d.id=e.despliegue
         WHERE e.estado<>'papelera'
           AND (?1 OR d.id IS NULL OR (d.visible<>0 AND NOT EXISTS(
               SELECT 1 FROM despliegue_ocultos o WHERE o.pieza=e.pieza AND o.persona=e.dueno)))
           AND {donde}
         ORDER BY p.categoria,p.grupo,p.nombre,e.creado"
    );
    let mut escritorios = filas(bd, &sql, params_from_iter(args))?;
    for e in &mut escritorios {
        // Solo cuando lo está: así lo demás sale igual que en Python.
        let id = e["id"].as_str().unwrap_or_default().to_owned();
        let guardado = bd
            .query_row(
                "SELECT desde,bytes FROM suspendidos WHERE escritorio=?",
                [&id],
                |f| Ok((f.get::<_, f64>(0)?, f.get::<_, i64>(1)?)),
            )
            .optional()?;
        if let Some((desde, bytes)) = guardado {
            e["suspendido"] = json!({"desde": desde, "bytes": bytes});
        }
        if bd
            .prepare("SELECT 1 FROM suspender_inactivos WHERE escritorio=?")?
            .exists([&id])?
        {
            e["suspende_inactivo"] = json!(true);
        }
        // De otro servidor: la web no ofrece lo que allí no se hace. No dice dónde está.
        if bd
            .prepare("SELECT 1 FROM nodo_escritorios WHERE escritorio=?")?
            .exists([&id])?
        {
            e["limitado"] = json!(true);
        }
        let plantilla_propia = e["plantilla"] == "sin-plantilla";
        if plantilla_propia {
            let sistema = SISTEMAS.iter().find(|(id, ..)| e["so"] == *id);
            e["plantilla_nombre"] = json!(sistema.map_or("Copia", |(_, n, ..)| *n));
        }
        e["propio"] = json!(plantilla_propia);
        e["editable"] = json!(docente || e["creador"] == p.id);
        let id = e["id"].as_str().ok_or("Falta el escritorio.")?.to_owned();
        if let Some(parada) = paradas::leer(bd, Some(p), &id)? {
            e["motivo_parada"] = parada;
        }
        e["medios"] = serde_json::from_str(e["medios"].as_str().ok_or("Faltan los medios.")?)?;
        let e = e.as_object_mut().ok_or("Falta el escritorio.")?;
        let oculto = e.remove("oculto") == Some(json!(1));
        let restaurable = e.remove("restaurable") == Some(json!(1));
        let sin_publicar = e.remove("sin_publicar") == Some(json!(1));
        if e["despliegue"].is_null() {
            for campo in ["despliegue", "pieza", "despliegue_nombre"] {
                e.remove(campo);
            }
        } else if docente {
            e.insert("oculto".into(), json!(oculto));
        } else {
            e.insert("sin_restaurar".into(), json!(!restaurable));
        }
        if docente && e["edita"].as_str().is_some_and(|s| !s.is_empty()) {
            e.insert("sin_publicar".into(), json!(sin_publicar));
        }
    }
    permisos_alumnado::en_escritorios(bd, p, &mut escritorios)?;
    Ok(escritorios)
}

fn gobierna(bd: &Connection, p: &Persona, dueno: Option<i64>) -> Result<bool, Error> {
    Ok(p.rol == Rol::Admin
        || dueno == Some(p.id)
        || p.rol == Rol::Gestor
            && dueno
                .map(|d| p.alcanza(bd, d))
                .transpose()?
                .unwrap_or(false))
}

fn plantillas(bd: &Connection, p: &Persona) -> Result<Vec<Value>, Error> {
    let mut visibles = Vec::new();
    for mut t in filas(bd,
        "SELECT t.id,t.nombre,t.detalle,t.estado,t.creado,t.dueno,t.activa,t.version,t.portada,
         (SELECT count(*) FROM escritorios WHERE plantilla=t.id AND estado<>'papelera') usos,
         CASE WHEN json_type(t.equipo,'$.so') IS NULL THEN '' ELSE json_extract(t.equipo,'$.so') END so
         FROM plantillas t WHERE t.id<>'sin-plantilla' AND t.estado NOT IN('papelera','convertida')
         ORDER BY t.creado", [])? {
        let id = t["id"].as_str().ok_or("Falta la plantilla.")?;
        let dueno = t["dueno"].as_i64();
        if p.accesible(bd, "plantilla", id, dueno)? {
            let fabrica = id == "debian13xfce" || id == minimas::FABRICA;
            let minima = minimas::es(bd, id)?;
            t["fabrica"] = json!(fabrica);
            // Solo se dice cuando lo es: Python no tiene mínimas.
            if minima {
                t["minima"] = json!(true);
            }
            t["mia"] = json!(p.al_menos(Rol::Docente) && gobierna(bd, p, dueno)?);
            visibles.push(t);
        }
    }
    Ok(visibles)
}

fn medios(bd: &Connection, p: &Persona) -> Result<Vec<Value>, Error> {
    let mut visibles = Vec::new();
    for mut m in filas(bd,
        "SELECT m.id,m.nombre,m.detalle,m.tipo,m.tam,m.recibido,m.estado,m.aviso,m.dueno,m.creado,
         coalesce(nullif(p.nombre,''),'Cuenta eliminada') dueno_nombre,m.archivo,m.origen<>'' de_red,
         (SELECT count(*) FROM escritorio_medios WHERE medio=m.id) usos
         FROM medios m LEFT JOIN personas p ON p.id=m.dueno WHERE m.estado<>'borrando' ORDER BY m.creado", [])? {
        let id = m["id"].as_str().ok_or("Falta el medio.")?;
        let dueno = m["dueno"].as_i64();
        let mio = gobierna(bd, p, dueno)?;
        if mio || m["estado"] == "listo" && p.accesible(bd, "medio", id, dueno)? {
            m["mio"] = json!(mio);
            if mio {
                m["de_red"] = json!(m["de_red"] == 1);
            } else if let Some(campos) = m.as_object_mut() {
                campos.remove("archivo");
                campos.remove("de_red");
            }
            visibles.push(m);
        }
    }
    Ok(visibles)
}

fn sistemas() -> Vec<Value> {
    SISTEMAS
        .iter()
        .map(|(id, nombre, firmware, tpm)| {
            let linux = *id == "linux";
            json!({"id": id, "nombre": nombre, "firmware": firmware, "tpm": tpm, "cpu": 2,
            "disco_bus": if linux {"virtio"} else {"sata"},
            "tarjeta_red": if linux {"virtio"} else {"e1000e"},
            "video": if linux {"virtio"} else {"vga"},
            "ram": if linux {2048} else {4096}, "disco": if linux {20} else {64}})
        })
        .collect()
}

fn personas(bd: &Connection, p: &Persona) -> Result<Vec<Value>, Error> {
    let (donde, args) = p.alcance("p");
    let sql = format!(
        "SELECT p.id,p.usuario,p.nombre,p.grupo,p.rol,p.cambiar,p.categoria,p.activa,
         (SELECT json_group_array(grupo ORDER BY grupo) FROM secundarios WHERE persona=p.id) secundarios
         FROM personas p WHERE {donde} ORDER BY p.categoria,p.grupo,p.nombre"
    );
    let mut personas = filas(bd, &sql, params_from_iter(args))?;
    for p in &mut personas {
        p["secundarios"] =
            serde_json::from_str(p["secundarios"].as_str().ok_or("Faltan los grupos.")?)?;
    }
    Ok(personas)
}

fn recursos(bd: &Connection) -> Result<Value, Error> {
    let ram_max = env::var("VDI_RAM_MAX")
        .unwrap_or_else(|_| "16384".into())
        .parse::<i64>()?;
    // Los mismos estados que se cuentan antes de arrancar otro escritorio en el simulador.
    let ram_uso: i64 = bd.query_row(
        &format!(
            "SELECT coalesce(sum{},0) FROM escritorios
             WHERE estado IN ('arrancando','listo','apagando','guardando','suspendiendo') AND {}",
            minimas::COSTE,
            nodos::AQUI
        ),
        [],
        |r| r.get(0),
    )?;
    Ok(json!({"ram_uso": ram_uso, "ram_max": ram_max, "rams": minimas::NORMALES, "cpus": CPUS}))
}

fn papelera(bd: &Connection, p: &Persona, categorias: &[Value]) -> Result<Value, Error> {
    let (donde, mut args) = p.alcance("p");
    args.push(p.id.into());
    let filtro = if p.rol == Rol::Alumno {
        format!("({donde}) AND x.quien=?")
    } else {
        args.push(p.categoria.clone().into());
        format!("({donde} OR x.quien=? AND p.categoria=?)")
    };
    let n: i64 = bd.query_row(
        &format!(
            "SELECT count(*) FROM papelera x LEFT JOIN personas p ON p.id=x.dueno WHERE {filtro}"
        ),
        params_from_iter(args),
        |r| r.get(0),
    )?;
    let mut res = json!({"n": n, "horas": papelera::horas(bd, &p.categoria)?});
    if p.al_menos(Rol::Docente) {
        let mut horas = serde_json::Map::new();
        for cat in categorias {
            let id = cat["id"].as_str().ok_or("Falta la categoría.")?;
            horas.insert(id.to_owned(), json!(papelera::horas(bd, id)?));
        }
        res["categorias"] = Value::Object(horas);
    }
    Ok(res)
}
