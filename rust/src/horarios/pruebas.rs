use super::*;
use serde_json::json;
use std::process::Command;

fn base() -> rusqlite::Result<Connection> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch(ESQUEMA)?;
    bd.execute_batch("CREATE TABLE ajustes(clave TEXT PRIMARY KEY,valor TEXT);
        CREATE TABLE registro(cuando,quien,que,persona,rol,categoria);
        CREATE TABLE personas(id INTEGER PRIMARY KEY,nombre,usuario,rol,categoria,grupo,activa);
        INSERT INTO personas VALUES (1,'Leo','leo','docente','general','',1),(2,'Mia','mia','docente','general','',1),
          (3,'Ana','ana','alumno','general','G',1),(4,'Eva','eva','alumno','general','G',1),(5,'Ges','ges','gestor','general','',1);
        CREATE TABLE docencia(persona,grupo);
        INSERT INTO docencia VALUES (1,'G'),(1,'H');
        CREATE TABLE secundarios(persona,grupo);
        CREATE TABLE escritorios(id TEXT PRIMARY KEY,dueno,estado,aviso,despliegue);
        INSERT INTO escritorios VALUES ('a',3,'apagado','','d'),('b',4,'apagado','','d');")?;
    Ok(bd)
}
fn docente(id: i64) -> Persona {
    Persona {
        id,
        rol: Rol::Docente,
        categoria: "general".into(),
    }
}
fn momento(t: &str) -> NaiveDateTime {
    NaiveDateTime::parse_from_str(&format!("2026-10-{t}"), "%F %H:%M").unwrap()
}
fn datos() -> Value {
    json!({"nombre":"Mañanas","ambito":"grupo","objeto":"general/G","dias":[2,0,0],"encender":"08:50","apagar":"11:00"})
}
#[derive(Default)]
struct Motor {
    ordenes: Vec<(String, Orden)>,
    prohibido: bool,
    fallo: bool,
}
impl Servicio for Motor {
    fn ocupado(&self, _: &str) -> bool {
        false
    }
    fn sin_paradas(&self, id: &str) -> Option<String> {
        (self.prohibido && id == "a").then(|| "En examen.".into())
    }
    fn ejecutar(&mut self, id: &str, o: Orden) -> Result<(), String> {
        if self.fallo {
            return Err("Sin memoria.".into());
        }
        self.ordenes.push((id.into(), o));
        Ok(())
    }
}

#[test]
fn horas_avisos_y_dias() -> Resultado<()> {
    let bd = base()?;
    let mut h = Horarios::nuevo(&bd);
    let mut s = Motor::default();
    let p = docente(1);
    let i = h.poner(&p, &datos(), None, momento("19 08:00"))?;
    assert_eq!(h.ver(&p, i)?.dias, "02");
    assert!(matches!(
        h.ver(&docente(2), i),
        Err(Error::Problema(_, 404))
    ));
    assert!(h.lista(&docente(2))?.is_empty());
    h.pasar(&mut s, momento("19 08:00"))?;
    assert!(s.ordenes.is_empty());
    h.pasar(&mut s, momento("19 08:58"))?;
    h.pasar(&mut s, momento("19 08:59"))?;
    assert_eq!(s.ordenes.len(), 2);
    assert_eq!(h.ver(&p, i)?.resultado, "19/10 08:58: 2 iniciados");
    bd.execute("UPDATE escritorios SET estado='listo'", [])?;
    assert!(h.por_parar(&s, momento("19 10:49"))?.is_empty());
    assert_eq!(h.por_parar(&s, momento("19 10:50"))?.len(), 2);
    s.prohibido = true;
    assert_eq!(h.por_parar(&s, momento("19 10:55"))?.len(), 1);
    bd.execute("UPDATE horarios SET saltar='2026-10-19'", [])?;
    assert!(h.por_parar(&s, momento("19 10:55"))?.is_empty());
    h.pasar(&mut s, momento("19 11:01"))?;
    assert_eq!(s.ordenes.len(), 2);
    h.pasar(&mut s, momento("21 11:01"))?;
    assert_eq!(
        h.ver(&p, i)?.resultado,
        "21/10 11:01: 1 parados, 1 no. En examen."
    );
    h.poner_festivos(&json!(["2026-10-26", "20261026", "2026-W44-1"]))?;
    assert_eq!(h.festivos()?, ["2026-10-26"]);
    for l in [
        json!(["ayer"]),
        json!(["2026-02-29"]),
        json!(vec!["2026-10-26"; 201]),
        json!(true),
    ] {
        assert!(h.poner_festivos(&l).is_err());
    }
    bd.execute("UPDATE escritorios SET estado='apagado'", [])?;
    h.pasar(&mut s, momento("26 08:50"))?;
    h.pasar(&mut s, momento("28 09:21"))?;
    assert_eq!(s.ordenes.len(), 3);
    h.pasar(&mut s, momento("28 09:20"))?;
    assert_eq!(s.ordenes.len(), 5);
    Ok(())
}

#[test]
fn medianoche_reinicio_y_ocupacion() -> Resultado<()> {
    let bd = base()?;
    bd.execute("UPDATE escritorios SET estado='copiando'", [])?;
    let mut h = Horarios::nuevo(&bd);
    let mut s = Motor::default();
    let mut d = datos();
    d["apagar"] = json!("23:50");
    let i = h.poner(&docente(1), &d, None, momento("19 20:00"))?;
    let t = momento("20 00:05");
    h.pasar(&mut s, t)?;
    assert_eq!(
        h.ver(&docente(1), i)?.resultado,
        "20/10 00:05: 0 parados, 2 en cuanto acaben lo que están haciendo"
    );
    bd.execute("UPDATE escritorios SET estado='listo'", [])?;
    s.prohibido = true;
    h.pasar(&mut s, t)?;
    s.prohibido = false;
    Horarios::nuevo(&bd).pasar(&mut s, t)?;
    assert_eq!(s.ordenes, [("b".into(), Orden::Apagar)]);
    Ok(())
}

#[test]
fn pausa_traspaso_y_despliegue() -> Resultado<()> {
    let bd = base()?;
    let mut h = Horarios::nuevo(&bd);
    let mut s = Motor::default();
    let mut d = datos();
    let p = docente(1);
    let gestor = Persona {
        rol: Rol::Gestor,
        ..docente(5)
    };
    let t = momento("19 08:00");
    let i = h.poner(&p, &d, None, t)?;
    d["ambito"] = json!("escritorio");
    d["objeto"] = json!("a");
    let suelto = h.poner(&p, &d, None, t)?;
    d["ambito"] = json!("despliegue");
    d["objeto"] = json!("d");
    assert!(matches!(
        h.poner(&p, &d, None, t),
        Err(Error::Problema(_, 404))
    ));
    bd.execute_batch(
        "CREATE TABLE despliegues(id,dueno,categoria);
        INSERT INTO despliegues VALUES('d',1,'general');
        CREATE TABLE codocentes(despliegue,persona);
        CREATE TABLE despliegue_para(despliegue,con,valor);
        INSERT INTO despliegue_para VALUES ('d','grupo','general/G'),('d','grupo','general/H');
        UPDATE personas SET grupo='H' WHERE id=4;",
    )?;
    let dep = h.poner(&p, &d, None, t)?;
    assert!(h.ver(&docente(2), dep).is_err());
    bd.execute_batch("DELETE FROM docencia WHERE grupo='G';INSERT INTO docencia VALUES (2,'G'); INSERT INTO codocentes VALUES('d',2);")?;
    assert!(h.ver(&docente(2), dep).is_ok());
    assert_eq!(h.pausa(&h.ver(&gestor, i)?)?, "Leo ya no lleva G.");
    assert_eq!(
        h.pausa(&h.ver(&gestor, suelto)?)?,
        "Leo ya no lleva ese escritorio."
    );
    h.pasar(&mut s, momento("19 08:51"))?;
    assert_eq!(s.ordenes, [("b".into(), Orden::Encender)]);
    assert!(matches!(
        h.pasar_a(&gestor, i, &json!(1)),
        Err(Error::Problema(_, 409))
    ));
    h.pasar_a(&gestor, i, &json!(2))?;
    h.pasar(&mut s, momento("19 08:52"))?;
    assert_eq!(s.ordenes.len(), 2);
    h.heredar("despliegue", "d", 1, 2)?;
    assert_eq!(h.ver(&gestor, dep)?.persona, 2);
    bd.execute("DELETE FROM despliegues", [])?;
    h.limpiar()?;
    assert!(h.ver(&gestor, dep).is_err());
    Ok(())
}

#[test]
fn guardar_no_repite_y_el_fallo_queda_anotado() -> Resultado<()> {
    let bd = base()?;
    let mut h = Horarios::nuevo(&bd);
    let mut s = Motor {
        fallo: true,
        ..Default::default()
    };
    let p = docente(1);
    let i = h.poner(&p, &datos(), None, momento("19 08:50"))?;
    h.pasar(&mut s, momento("19 08:51"))?;
    assert!(h.ver(&p, i)?.resultado.is_empty());
    h.pasar(&mut s, momento("21 08:50"))?;
    assert_eq!(
        h.ver(&p, i)?.resultado,
        "21/10 08:50: 0 iniciados, 2 no. Sin memoria."
    );
    assert_eq!(
        bd.query_row(
            "SELECT COUNT(*) FROM escritorios WHERE aviso='Sin memoria.'",
            [],
            |r| r.get::<_, i64>(0)
        )?,
        2
    );
    Ok(())
}

#[test]
fn entradas_frente_a_python() -> Resultado<()> {
    let bd = base()?;
    let h = Horarios::nuevo(&bd);
    let mut casos = vec![];
    for cambio in [
        json!({}),
        json!({"dias":[]}),
        json!({"dias":[7]}),
        json!({"dias":[false]}),
        json!({"nombre":null}),
        json!({"nombre":"a\u{200b}"}),
        json!({"encender":"25:00"}),
        json!({"apagar":"08:50"}),
        json!({"encender":"0۹:5١"}),
        json!({"encender":"","apagar":""}),
        json!({"ambito":"x"}),
        json!({"activo":false}),
        json!({"encender":null}),
        json!({"encender":"8:50"}),
    ] {
        let mut d = datos();
        for (k, v) in cambio.as_object().unwrap() {
            d[k] = v.clone()
        }
        casos.push(d);
    }
    let salida = Command::new("python3")
        .args([
            "-B",
            "-c",
            r#"
import sys,json,datetime
sys.path.insert(0,'..')
from vdi.horarios import Horarios,ESQUEMA,Problema
from vdi.almacen import Almacen
a=Almacen(':memory:')
a.db.executescript(ESQUEMA)
class Grupos:
    def lleva(self,p,g): return g=='general/G'
h=Horarios(a,None,Grupos())
h.ahora=lambda: datetime.datetime(2026,10,19,8,0)
res=[]
for d in json.loads(sys.argv[1]):
    try:
        i=h.poner({'id':1},d)
        x=a.uno('SELECT * FROM horarios WHERE id=?',i)
        res.append([x[k] for k in ('dias','hecho_encender','hecho_apagar','activo')])
    except Problema as e: res.append([str(e),e.codigo])
print(json.dumps(res))
"#,
            &json!(casos).to_string(),
        ])
        .output()
        .unwrap();
    assert!(
        salida.status.success(),
        "{}",
        String::from_utf8_lossy(&salida.stderr)
    );
    let esperado: Vec<Value> = serde_json::from_slice(&salida.stdout)?;
    assert_eq!(esperado.len(), casos.len());
    for (d, v) in casos.iter().zip(esperado) {
        let res = match h.poner(&docente(1), d, None, momento("19 08:00")) {
            Ok(id) => {
                let x = h.ver(&docente(1), id)?;
                json!([
                    x.dias,
                    x.hecho_encender,
                    x.hecho_apagar,
                    i32::from(x.activo)
                ])
            }
            Err(Error::Problema(t, c)) => json!([t, c]),
            Err(e) => return Err(e),
        };
        assert_eq!(res, v, "{d}");
    }
    Ok(())
}

#[test]
fn la_ventana_de_las_tandas_cruza_la_medianoche() {
    let t = |s: &str| chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%d %H:%M").unwrap();
    let ya = |s: &str| instante(t(s)).unwrap_or_default();
    let dia = |s: &str| ventana(ya(s), "00:05", 10).map(|x| x.0.to_string());
    assert_eq!(dia("2026-06-01 23:54"), None);
    assert_eq!(dia("2026-06-01 23:55").as_deref(), Some("2026-06-02"));
    assert_eq!(dia("2026-06-02 00:35").as_deref(), Some("2026-06-02"));
    assert_eq!(dia("2026-06-02 00:36"), None);
    assert!(ventana(ya("2026-06-02 08:00"), "", 10).is_none());
}

#[test]
fn un_despliegue_sin_dueno_no_rompe_la_lista() -> Resultado<()> {
    let bd = base()?;
    bd.execute_batch(
        "CREATE TABLE despliegues(id,dueno,categoria);
         CREATE TABLE codocentes(despliegue,persona);
         INSERT INTO despliegues VALUES('h',NULL,'general');
         INSERT INTO horarios(nombre,persona,ambito,objeto,dias,encender,creado)
           VALUES('Suelto',5,'despliegue','h','0','08:00',1);",
    )?;
    let h = Horarios::nuevo(&bd);
    assert!(h.lista(&docente(2))?.is_empty());
    bd.execute("INSERT INTO codocentes VALUES('h',2)", [])?;
    assert_eq!(h.lista(&docente(2))?.len(), 1);
    Ok(())
}
