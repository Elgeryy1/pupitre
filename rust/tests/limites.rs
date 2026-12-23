use pupitre::limites::*;
use pupitre::permisos::Rol::*;
use rusqlite::Connection;
use serde_json::{Value, json};
use std::process::Command;
use xmltree::Element;

const XML:&str="<domain><devices><interface type='network'><mac address='52:54:01:00:00:01'/></interface>
<interface type='udp'/><disk device='disk'><target dev='vda'/></disk><disk device='cdrom'/></devices></domain>";

#[test]
fn limites_y_permisos() -> Result<(), Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch("CREATE TABLE ajustes(clave TEXT PRIMARY KEY,valor TEXT NOT NULL);
        CREATE TABLE categorias(id TEXT PRIMARY KEY);INSERT INTO categorias VALUES('general');
        CREATE TABLE personas(id INTEGER PRIMARY KEY,categoria TEXT);INSERT INTO personas VALUES(1,'general'),(2,'otra');
        CREATE TABLE escritorios(id TEXT PRIMARY KEY,dueno INTEGER,limites TEXT NOT NULL);INSERT INTO escritorios VALUES('e',1,'');")?;
    assert_eq!(de(&bd, 1, "")?, fabrica());
    poner(&bd, Admin, &json!({"limites":{"bajada":100}}))?;
    poner(
        &bd,
        Admin,
        &json!({"categoria":"general","limites":{"bajada":40,"lectura":0}}),
    )?;
    assert_eq!(de(&bd, 2, "")?["bajada"], 100);
    assert_eq!(de(&bd, 1, "")?["bajada"], 40);
    assert!(matches!(
        poner(&bd, Docente, &json!({"limites":{}})),
        Err(Error::Problema(_, 403))
    ));
    assert!(matches!(
        poner(&bd, Admin, &json!({"categoria":"falta","limites":{}})),
        Err(Error::Problema(_, 404))
    ));
    for (rol, n) in [(Docente, 500), (Docente, 0), (Alumno, 1)] {
        assert!(matches!(
            poner_escritorio(&bd, rol, "e", &json!({"limites":{"bajada":n}})),
            Err(Error::Problema(_, 403))
        ));
    }
    poner_escritorio(&bd, Docente, "e", &json!({"limites":{"bajada":8}}))?;
    let propios: String =
        bd.query_row("SELECT limites FROM escritorios WHERE id='e'", [], |r| {
            r.get(0)
        })?;
    let x = de(&bd, 1, &propios)?;
    assert_eq!(x["bajada"], 8);
    assert_eq!(x["lectura"], 0);
    poner_escritorio(&bd, Admin, "e", &json!({"limites":{"practicas":0}}))?;
    assert_eq!(practicas(&bd, "e")?, 10000);
    assert_eq!(practicas(&bd, "otra")?, 200);
    poner_escritorio(&bd, Docente, "e", &json!({"limites":{"bajada":null}}))?;
    assert_eq!(practicas(&bd, "e")?, 200);
    Ok(())
}

#[test]
fn categoria_nula_devuelve_por_defecto() -> Result<(), Error> {
    let bd = Connection::open_in_memory()?;
    bd.execute_batch(
        "CREATE TABLE ajustes(clave TEXT PRIMARY KEY,valor TEXT NOT NULL);
        CREATE TABLE personas(id INTEGER PRIMARY KEY,categoria TEXT);
        INSERT INTO personas VALUES(1,NULL);",
    )?;
    assert_eq!(de(&bd, 1, "")?, fabrica());
    Ok(())
}

#[derive(Default)]
struct Maquina {
    redes: Vec<(String, Valores)>,
    discos: Vec<(String, Valores)>,
}
impl Dominio for Maquina {
    fn xml(&self) -> Result<String, Error> {
        Ok(XML.to_owned())
    }
    fn cambiar_red_en_vivo(&mut self, mac: &str, datos: &Valores) -> Result<(), Error> {
        self.redes.push((mac.to_owned(), datos.clone()));
        Ok(())
    }
    fn cambiar_disco_en_vivo(&mut self, disco: &str, datos: &Valores) -> Result<(), Error> {
        self.discos.push((disco.to_owned(), datos.clone()));
        Ok(())
    }
}

#[test]
fn xml_y_cambios_en_vivo() -> Result<(), Error> {
    for (bajada, lectura) in [(200, 400), (40, 0), (8, 1), (0, 0)] {
        let mut x = fabrica();
        x.insert("bajada".into(), bajada);
        x.insert("lectura".into(), lectura);
        let mut raiz = Element::parse(XML.as_bytes()).unwrap();
        dominio(&x, &mut raiz);
        let d = raiz.get_child("devices").unwrap();
        let bandwidth = d
            .get_child("interface")
            .unwrap()
            .get_child("bandwidth")
            .unwrap();
        assert_eq!(
            bandwidth
                .get_child("inbound")
                .map(|c| c.attributes["average"].clone()),
            (bajada > 0).then(|| (bajada * 125).to_string())
        );
        let io = d.get_child("disk").unwrap().get_child("iotune").unwrap();
        assert_eq!(
            io.get_child("read_bytes_sec")
                .map(|c| c.get_text().unwrap().into_owned()),
            (lectura > 0).then(|| (lectura * 1000000).to_string())
        );
        let mut m = Maquina::default();
        aplicar(&x, None)?;
        aplicar(&x, Some(&mut m))?;
        assert_eq!(m.discos, [("vda".into(), disco(&x))]);
        assert_eq!(m.redes.len(), 1);
        assert_eq!(m.redes[0].0, "52:54:01:00:00:01");
        assert_eq!(m.redes[0].1["inbound.average"], bajada * 125);
    }
    Ok(())
}

#[test]
fn coincidir_con_python() -> Result<(), Box<dyn std::error::Error>> {
    let p = Command::new("python3")
        .current_dir("..")
        .args([
            "-B",
            "-c",
            r#"
import sys,json,types
try: import libvirt
except ModuleNotFoundError: sys.modules["libvirt"]=types.ModuleType("libvirt")
from vdi import limites as l
from vdi.almacen import Problema
casos=[]
for k,n in l.CAMPOS.items():
    for v in [None,"",0,-1,1,2,True,False,1.0,[],{},"mucho",n,n+1]:
        d={k:v}
        try:
            a=l.leer(d)
            r=[a,l.red(a.get(k,0)),l.disco(l.FABRICA|a)]
        except Problema as e: r=[e.codigo,str(e)]
        casos.append([d,r])
print(json.dumps([l.CAMPOS,l.FABRICA,casos]))
"#,
        ])
        .output()?;
    assert!(p.status.success());
    let (campos, base, casos): (Valores, Valores, Vec<(Value, Value)>) =
        serde_json::from_slice(&p.stdout)?;
    assert_eq!(campos, topes());
    assert_eq!(base, fabrica());
    assert_eq!(casos.len(), 84);
    for (d, esperado) in casos {
        let r = match leer(&d) {
            Ok(a) => {
                let mut x = fabrica();
                x.extend(a.clone());
                json!([a, red(a.values().next().copied().unwrap_or(0)), disco(&x)])
            }
            Err(Error::Problema(t, c)) => json!([c, t]),
            Err(e) => panic!("{e:?}"),
        };
        assert_eq!(r, esperado, "{d}");
    }
    Ok(())
}
