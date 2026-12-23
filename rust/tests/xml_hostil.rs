//! Fichas rotas o malintencionadas: ni pánico ni una definición que libvirt lea de otra forma.
use serde_json::{Value, json};
use std::{
    io::Write,
    process::{Command, Output, Stdio},
};
use xmltree::Element;

fn ficha(cambios: Value) -> Value {
    let mut f = json!({
        "id":"a","generacion":1,"nombre":"Aula","uuid":"abcdef00-0000-4000-8000-000000000001","ram":2048,"cpu":2,
        "so":"linux","firmware":"bios","tpm":false,"codigo":null,"nvram":null,"disco_bus":"virtio","disco":"/d/disco",
        "base":null,"disco2":null,"arranque":"disco","medios":[],"preparar":null,"video":"virtio","grafica":null,
        "programa":false,"usb":false,"sonido":false,"pantallas":1,"rdp":false,"entradas":false,"tarjeta_red":"virtio",
        "red":"aislada","red_sitio":0,"tarjetas":[],"conmutador":24001,"examen":"todo","limites":{}
    });
    for (k, v) in cambios.as_object().unwrap() {
        f[k] = v.clone();
    }
    f
}
fn pedir(cambios: Value) -> Output {
    let mut p = Command::new(env!("CARGO_BIN_EXE_pupitre"))
        .arg("xml")
        .env_clear()
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    writeln!(p.stdin.take().unwrap(), "{}", ficha(cambios)).unwrap();
    p.wait_with_output().unwrap()
}
fn sale(cambios: Value) -> Element {
    let r = pedir(cambios.clone());
    assert!(
        r.status.success(),
        "{cambios}: {}",
        String::from_utf8_lossy(&r.stderr)
    );
    let xml: String = serde_json::from_slice(&r.stdout).unwrap();
    Element::parse(xml.as_bytes()).unwrap()
}
/// Las que han salido o han acabado en pánico.
fn coladas(casos: Vec<Value>) -> Vec<Value> {
    casos
        .into_iter()
        .filter(|c| {
            let r = pedir(c.clone());
            r.status.success()
                || !r.stdout.is_empty()
                || String::from_utf8_lossy(&r.stderr).contains("panicked")
        })
        .collect()
}

#[test]
fn caracteres_que_no_caben_en_xml() {
    // Python no llega a leer su propia plantilla con ellos: ParseError.
    let mut casos = vec![];
    for malo in ["\0", "\u{1}", "\u{b}", "\u{1b}", "\u{fffe}"] {
        casos.push(json!({"nombre": format!("a{malo}b")}));
        casos.push(json!({"id": format!("a{malo}b")}));
        casos.push(json!({"disco": format!("/d/a{malo}b")}));
    }
    assert_eq!(coladas(casos), Vec::<Value>::new());
}

#[test]
fn rutas_que_se_salen() {
    // Con la base de datos rota, `ficha` junta la carpeta con lo que diga la columna.
    let mut casos = vec![];
    for mala in [
        "",
        "disco",
        "/var/lib/libvirt/images/vdi/",
        "/var/lib/libvirt/images/vdi/../../../../../etc/shadow",
        "/var/lib/libvirt/images/vdi/./a",
        "/var/lib/libvirt/images/vdi//etc/shadow",
        "/d/a\nb",
    ] {
        casos.extend([
            json!({"disco": mala}),
            json!({"medios": [["iso", mala]]}),
            json!({"firmware": "uefi", "nvram": mala}),
            json!({"so": "win11", "preparar": mala}),
        ]);
        if !mala.is_empty() {
            casos.extend([
                json!({"base": mala}),
                json!({"disco2": mala}),
                json!({"firmware": "uefi", "nvram": "/d/vars", "codigo": mala}),
            ]);
        }
    }
    assert_eq!(coladas(casos), Vec::<Value>::new());
}

#[test]
fn valores_extremos_sin_panico() {
    let casos = vec![
        json!({"uuid": "ñ".repeat(18)}),
        json!({"uuid": "abcdef0000004000800000000000000000001"}),
        json!({"grafica": "/dev/dri/renderDñ"}),
        json!({"grafica": "/dev/dri/renderD"}),
        json!({"grafica": "/dev/dri/renderD128/../../sda"}),
        json!({"medios": vec![["iso", "/d/a"]; 5]}),
        json!({"tarjetas": [{"red":1,"orden":0,"mac":"52:54:01:02:03:é"}]}),
        json!({"tarjetas": [{"red":1,"orden":0,"mac":"52:54:01:02:03:04'/><x"}]}),
        json!({"limites": []}),
        json!({"limites": {"iops": 1e30}}),
        json!({"cpu": 0}),
        json!({"ram": -1}),
    ];
    assert_eq!(coladas(casos), Vec::<Value>::new());
    let x = sale(json!({"ram": u32::MAX, "cpu": u32::MAX, "generacion": u32::MAX,
        "limites": {"lectura": 20000, "escritura": 20000, "iops": 1000000}}));
    assert_eq!(
        x.get_child("memory").unwrap().get_text().unwrap(),
        u32::MAX.to_string()
    );
}

#[test]
fn marcas_como_texto() {
    let malo = "</title><devices><hostdev mode='subsystem'/></devices>\"&amp;]]>";
    let ruta = "/d/a'/><hostdev x=\"&amp;<b";
    let x = sale(json!({"nombre": malo, "disco": ruta, "base": ruta, "disco2": ruta, "medios": [["iso", ruta]],
        "firmware": "uefi", "nvram": ruta, "codigo": ruta, "so": "win11", "preparar": ruta}));
    assert_eq!(x.get_child("title").unwrap().get_text().unwrap(), malo);
    let os = x.get_child("os").unwrap();
    for k in ["loader", "nvram"] {
        assert_eq!(os.get_child(k).unwrap().get_text().unwrap(), ruta);
    }
    let d = x.get_child("devices").unwrap();
    assert!(d.get_child("hostdev").is_none() && x.children.iter().filter(|n| n.as_element().is_some_and(|e| e.name == "devices")).count() == 1);
    let rutas: Vec<_> = d.children.iter().filter_map(|n| n.as_element()?.get_child("source")?.attributes.get("file")).collect();
    assert_eq!(rutas, [ruta; 4]);
}
