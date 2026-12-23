use super::*;
use chrono::{Datelike, Days, Local, NaiveDate, TimeZone};
use rusqlite::{functions::FunctionFlags, types::Value as Dato};
use unicode_normalization::{UnicodeNormalization, char::canonical_combining_class};

pub(crate) fn conservar(bd: &Connection) -> Result<Value, Error> {
    mezclar(
        json!({"acciones":365,"entradas":180,"uso":365}),
        ajuste(bd, "conservacion")?,
    )
}

pub(crate) fn fechas(desde: &str, hasta: &str, dias: u64, maximo: i64) -> Option<(i64, i64)> {
    // Las formas de `date.fromisoformat`, también la semana sin día. chrono admite además signos, espacios y cifras de menos.
    let fecha = |s: &str| {
        let forma: String = s
            .chars()
            .map(|c| if c.is_ascii_digit() { '9' } else { c })
            .collect();
        let (lunes, formato) = match forma.as_str() {
            "9999-99-99" => ("", "%Y-%m-%d"),
            "99999999" => ("", "%Y%m%d"),
            "9999-W99-9" => ("", "%G-W%V-%u"),
            "9999W999" => ("", "%GW%V%u"),
            "9999-W99" => ("-1", "%G-W%V-%u"),
            "9999W99" => ("1", "%GW%V%u"),
            _ => return None,
        };
        NaiveDate::parse_from_str(&format!("{s}{lunes}"), formato).ok()
    };
    let fin = if hasta.is_empty() {
        Local::now().date_naive()
    } else {
        fecha(hasta)?
    };
    let ini = if desde.is_empty() {
        fin.checked_sub_days(Days::new(dias - 1))?
    } else {
        fecha(desde)?
    };
    if ini.year() < 2000 || fin.year() > 2200 || !(0..maximo).contains(&(fin - ini).num_days()) {
        return None;
    }
    let medianoche = |d: NaiveDate| {
        Some(
            Local
                .from_local_datetime(&d.and_hms_opt(0, 0, 0)?)
                .earliest()?
                .timestamp(),
        )
    };
    Some((medianoche(ini)?, medianoche(fin.succ_opt()?)?))
}

pub(crate) fn fecha_csv(valor: &Value) -> Result<Option<String>, Error> {
    Ok(match valor.as_f64().filter(|n| *n != 0.0) {
        Some(t) => Some(
            Local
                .timestamp_opt(t.floor() as i64, 0)
                .single()
                .ok_or("Fecha no válida.")?
                .format("%Y-%m-%d %H:%M:%S")
                .to_string(),
        ),
        None => None,
    })
}

fn descargar(filas: &[Value], acciones: bool) -> Result<Respuesta, Error> {
    let (nombre, columnas, cabecera) = if acciones {
        (
            "actividad",
            vec!["cuando", "quien", "que", "llave"],
            vec!["cuando", "quien", "que", "clave_de_api"],
        )
    } else {
        (
            "entradas",
            vec![
                "usuario",
                "nombre",
                "grupo",
                "categoria",
                "desde",
                "hasta",
                "direccion",
                "suplente",
            ],
            vec![
                "usuario",
                "nombre",
                "grupo",
                "categoria",
                "entra",
                "sale",
                "direccion",
                "administracion_viendo_como",
            ],
        )
    };
    let mut datos = Vec::new();
    for x in filas {
        let mut fila = Vec::new();
        for k in &columnas {
            let valor = if matches!(*k, "cuando" | "desde" | "hasta") {
                fecha_csv(&x[k])?
            } else {
                x[k].as_str().map(str::to_owned)
            };
            fila.push(valor);
        }
        datos.push(fila);
    }
    adjunto_csv(nombre, &cabecera, &datos)
}

pub(crate) fn adjunto_csv(
    nombre: &str,
    cabecera: &[&str],
    datos: &[Vec<Option<String>>],
) -> Result<Respuesta, Error> {
    let cab: Vec<_> = cabecera.iter().copied().map(str::to_owned).collect();
    let mut r = texto(
        StatusCode::OK,
        "text/csv; charset=utf-8",
        pupitre::csvs::escribir(&cab, datos),
    );
    let adjunto = format!(
        "attachment; filename=\"{nombre}-{}.csv\"",
        Local::now().date_naive()
    );
    r.headers_mut()
        .insert("content-disposition", adjunto.parse()?);
    archivos::cabeceras(&mut r, "no-store");
    Ok(r)
}

pub(super) fn consultar(
    bd: &Connection,
    p: &Persona,
    q: &Parametros,
    acciones: bool,
) -> Result<Respuesta, Error> {
    let campo = |k: &str| q.get(k).map(String::as_str).unwrap_or_default();
    let csv = !campo("csv").is_empty();
    let (donde, mut args) = p.alcance("u");
    let (mut sql, cuando) = if acciones {
        (format!("SELECT u.n,u.cuando,u.quien,u.que,u.llave FROM
            (SELECT id n,cuando,quien,que,llave,COALESCE(persona,0) id,COALESCE(rol,'admin') rol,COALESCE(categoria,'') categoria,'' grupo FROM registro) u WHERE {donde}"),"u.cuando")
    } else {
        (format!("SELECT u.n,u.usuario,u.nombre,u.grupo,u.categoria,u.desde,COALESCE(u.hasta,CASE WHEN u.viva THEN NULL ELSE u.desde END) hasta,u.viva,u.direccion,u.suplente FROM
            (SELECT a.*,a.persona id,EXISTS(SELECT 1 FROM sesiones s WHERE s.huella=a.huella AND s.caduca>unixepoch()) viva FROM accesos a) u WHERE {}",donde.replace("u.id","u.persona")),"u.desde")
    };
    if !campo("quien").is_empty() || !campo("texto").is_empty() {
        bd.create_scalar_function(
            "llano",
            1,
            FunctionFlags::SQLITE_DETERMINISTIC | FunctionFlags::SQLITE_UTF8,
            |ctx| {
                let texto = ctx.get::<Option<String>>(0)?.unwrap_or_default();
                Ok(texto
                    .nfd()
                    .filter(|&c| canonical_combining_class(c) == 0)
                    .collect::<String>()
                    .to_lowercase())
            },
        )?;
    }
    if !campo("quien").is_empty() {
        let quien = Dato::Text(campo("quien").trim().to_owned());
        if acciones {
            sql.push_str(" AND instr(llano(u.quien),llano(?))>0");
        } else {
            sql.push_str(
                " AND (instr(llano(u.usuario),llano(?))>0 OR instr(llano(u.nombre),llano(?))>0)",
            );
            args.push(quien.clone());
        }
        args.push(quien);
    }
    if acciones && !campo("accion").is_empty() {
        sql.push_str(" AND substr(u.que||' ',1,instr(u.que||' ',' ')-1)=?");
        args.push(campo("accion").to_owned().into());
    }
    if acciones && !campo("texto").is_empty() {
        sql.push_str(" AND instr(llano(u.que||' '||COALESCE(u.llave,'')),llano(?))>0");
        args.push(campo("texto").trim().to_owned().into());
    }
    if !acciones && !campo("grupo").is_empty() {
        sql.push_str(" AND u.grupo=?");
        args.push(campo("grupo").to_owned().into());
    }
    if !campo("desde").is_empty() || !campo("hasta").is_empty() {
        let Some((a, b)) = fechas(campo("desde"), campo("hasta"), 3000, 3660) else {
            return Ok(error(StatusCode::BAD_REQUEST, "Revisa las fechas."));
        };
        sql.push_str(&format!(" AND {cuando}>=? AND {cuando}<?"));
        args.extend([Dato::Integer(a), Dato::Integer(b)]);
    }
    let antes = campo("antes");
    if !antes.is_empty() && antes.bytes().all(|n| n.is_ascii_digit()) {
        sql.push_str(" AND u.n<?");
        args.push(antes[..antes.len().min(15)].parse::<i64>()?.into());
    }
    sql.push_str(" ORDER BY u.n DESC LIMIT ?");
    args.push(Dato::Integer(if csv { 20000 } else { 200 }));
    let datos = filas(bd, &sql, params_from_iter(args))?;
    if csv {
        return descargar(&datos, acciones);
    }
    let mut res = json!({"filas":datos,"conservar":conservar(bd)?});
    if acciones {
        let (_, args) = p.alcance("u");
        res["verbos"]=json!(lista(bd,&format!("SELECT DISTINCT substr(que||' ',1,instr(que||' ',' ')-1) v
            FROM (SELECT que,COALESCE(persona,0) id,COALESCE(rol,'admin') rol,COALESCE(categoria,'') categoria,'' grupo FROM registro ORDER BY id DESC LIMIT 20000) u WHERE {donde} ORDER BY 1"),params_from_iter(args))?);
    }
    Ok(ok(res))
}

#[cfg(test)]
mod pruebas {
    use super::fechas;

    #[test]
    fn solo_fechas_iso_enteras() {
        let dia = fechas("2026-01-05", "2026-01-05", 1, 370);
        assert!(dia.is_some());
        for bien in ["20260105", "2026-W02-1", "2026W021", "2026-W02", "2026W02"] {
            assert_eq!(fechas(bien, bien, 1, 370), dia, "{bien}");
        }
        for mal in [
            "2026-1-5",
            "2026- 1- 5",
            " 2026-1-05",
            "+2026-01-05",
            "2026-W2-1",
            "2026-105",
            "2026-W021",
        ] {
            assert_eq!(fechas(mal, mal, 1, 370), None, "{mal}");
        }
    }
}
