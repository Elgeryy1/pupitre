//! El agente apunta en el diario de la máquina cada orden y sus argumentos: ni guiones, ni órdenes de nadie, ni datos van ahí.
use super::*;
use crate::motor::pruebas::{de_mentira, tres};
use std::sync::{Arc, Mutex};

type Pedido = Arc<Mutex<Vec<Value>>>;
struct Apunta(Pedido);
impl Canal for Apunta {
    fn pedir(&mut self, orden: &str, _: Instant, _: &dyn Fn() -> bool) -> Res<Vec<u8>> {
        let o: Value = serde_json::from_str(orden).unwrap_or_default();
        let r = if o["execute"] == "guest-exec" {
            self.0
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .push(o["arguments"].clone());
            json!({"pid":1})
        } else {
            json!({"exited":true,"exitcode":0})
        };
        Ok(json!({"return":r}).to_string().into_bytes())
    }
}

/// En «arg», ni siquiera codificado, nada de `no`; por la entrada, todo.
fn revisar(o: &Value, no: &[&str]) {
    let mut arg = o["arg"].to_string();
    let l = o["arg"].as_array().cloned().unwrap_or_default();
    for x in l.iter().filter_map(Value::as_str) {
        if let Some(b) = de_base64(x) {
            let letras = b.as_chunks::<2>().0.iter().map(|p| u16::from_le_bytes(*p));
            arg += &String::from_utf16_lossy(&letras.collect::<Vec<_>>());
        }
    }
    let entra = o["input-data"].as_str().and_then(de_base64);
    let entra = String::from_utf8(entra.unwrap_or_default()).unwrap_or_default();
    for x in no {
        assert!(!arg.contains(x), "«{x}» va en los argumentos: {arg}");
        assert!(entra.contains(x), "«{x}» no llega por la entrada: {entra}");
    }
}

#[test]
fn nada_en_los_argumentos() {
    const GUION: &str = "echo MARCA_GUION";
    let pedido = Pedido::default();
    let sigue = AtomicBool::new(false);
    let canal = || Box::new(Apunta(pedido.clone()));
    let linux = || Invitado::nuevo(canal(), false, &sigue);
    let windows = || Invitado::nuevo(canal(), true, &sigue);
    let dato = ["MARCA_DATO".to_owned()];

    assert!(linux().mirar(GUION, &["MARCA_DATO"], 5.).is_ok());
    assert!(ejecutar(canal(), GUION, &["MARCA_DATO"], 5.).is_ok());
    assert!(linux().sh_con_tope(GUION, &dato, 5, 5).is_ok());
    assert!(linux().sh_entrada(GUION, 5.).is_ok());
    assert!(
        linux()
            .ejecutar_orden(GUION, "MARCA_ORDEN", 5, true)
            .is_ok()
    );
    assert!(windows().ejecutar_orden("", "MARCA_ORDEN", 5, true).is_ok());
    assert!(windows().powershell(GUION, &dato, 5.).is_ok());
    assert!(powershell(canal(), GUION, 5.).is_ok());

    let l = pedido.lock().unwrap_or_else(|e| e.into_inner());
    let dos: &[&str] = &["MARCA_GUION", "MARCA_DATO"];
    let uno: &[&str] = &["MARCA_GUION"];
    // La orden de Windows va dentro de la entrada, ya como la quiere el PowerShell de dentro.
    let en_windows: &[&str] = &["ProcessStartInfo"];
    let casos = [
        dos,
        dos,
        dos,
        uno,
        &["MARCA_GUION", "MARCA_ORDEN"],
        en_windows,
        dos,
        uno,
    ];
    assert_eq!(l.len(), casos.len());
    for (o, no) in l.iter().zip(casos) {
        revisar(o, no);
    }
}

#[test]
fn nada_en_los_argumentos_del_motor() -> Result<(), crate::solo::Error> {
    let bien = |v: Value| json!({"bien":json!({"return":v}).to_string()});
    let acaba = json!({"exited":true,"exitcode":0,"out-data":"bGlzdG8K"});
    let una = [bien(json!({"pid":1})), bien(acaba)];
    let todas = std::iter::repeat_n(una, 4).flatten().collect::<Vec<_>>();
    let (f, m) = de_mentira(tres(json!({})), json!({"agente":todas}))?;
    assert!(m.listo("a"));
    m.limpiar_identidad("a")?;
    assert!(m.vaciar_huecos("a", false)? && m.vaciar_huecos("a", true)?);
    let l = f.diario("agente").into_iter().filter_map(|x| {
        let o: Value = serde_json::from_str(x[0].as_str()?).ok()?;
        (o["execute"] == "guest-exec").then(|| o["arguments"].clone())
    });
    let l = l.collect::<Vec<_>>();
    assert_eq!(l.len(), 4);
    for (o, no) in l
        .iter()
        .zip(["vdi-listo", "pkill", "fstrim", "Optimize-Volume"])
    {
        revisar(o, &[no]);
    }
    Ok(())
}
