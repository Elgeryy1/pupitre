//! El agente de dentro de cada máquina, por libvirt. Lo que contesta lo decide quien manda en ella: no es de fiar.
use super::maquinas::{Maquinas, Res, codigo};
use crate::solo::invitado::{CONSOLA, Canal, Falla, MAX_RESPUESTA, Res as Dentro, por_powershell};
use base64ct::{Base64, Encoding};
use pupitre::guiones;
use serde_json::{Value, json};
use std::time::{Duration, Instant};

/// Con tarjeta de internet (52:54:00), listo es también tener ruta, salvo si está desenchufada (carrier 0). A los 60 s se deja entrar igualmente.
const LISTO: &str = r#"/usr/local/bin/vdi-listo | grep -qx listo || exit 1; for n in /sys/class/net/*; do grep -q ^52:54:00 $n/address && [ "$(cat $n/carrier 2>/dev/null)" != 0 ] && red=1; done; [ -n "$red" ] || exec echo listo; ip -4 route show default | grep -q . || [ $(cut -d. -f1 /proc/uptime) -gt 60 ] || exit 1; echo listo"#;
/// De una plantilla sale una clase entera: lo que se tecleó o se instaló al prepararla contaría la solución de la práctica.
/// Un terminal abierto escribe su historial al cerrarse, así que primero se cierran sin avisar.
const SIN_RASTRO: &str = r#"for x in bash zsh fish ksh; do pkill -KILL -x $x; done
for h in /root /home/*; do for x in .bash_history .zsh_history .histfile .python_history .lesshst .viminfo .mysql_history .local/share/fish/fish_history; do rm -f "$h/$x"; done; done
rm -f /var/log/apt/*.log* /var/log/apt/*.xz /var/log/dpkg.log* /var/log/auth.log* /var/log/syslog*
journalctl --rotate >/dev/null 2>&1; journalctl --vacuum-time=1s >/dev/null 2>&1
rm -f /var/lib/dbus/machine-id /etc/ssh/ssh_host_*; : > /etc/machine-id; sync"#;
const RARO: &str = "El agente del escritorio ha contestado algo que no vale.";
type Salida = Option<(i64, Vec<u8>)>;

impl Maquinas {
    /// Ejecuta en el invitado y devuelve el código y el principio de la salida. `None` si está parado o no acaba a tiempo.
    pub fn orden(&self, uuid: &str, ruta: &str, args: &[&str], espera: Duration) -> Res<Salida> {
        self.orden_con_entrada(uuid, ruta, args, None, espera)
    }
    /// Los guiones van siempre por la entrada: los argumentos quedan apuntados dentro de la máquina.
    pub fn orden_con_entrada(
        &self,
        uuid: &str,
        ruta: &str,
        args: &[&str],
        entrada: Option<&str>,
        espera: Duration,
    ) -> Res<Salida> {
        let Some(d) = self.propia(uuid)? else {
            return Ok(None);
        };
        let ga = |orden: &str, datos: Value| -> Res<Value> {
            let r = d.agente(&json!({"execute":orden,"arguments":datos}).to_string(), 2)?;
            let mut r: Value = serde_json::from_str(&r)?;
            let dentro = r.get_mut("return").filter(|v| v.is_object());
            Ok(dentro.ok_or(RARO)?.take())
        };
        let mut datos = json!({"path":ruta,"arg":args,"capture-output":true});
        if let Some(e) = entrada {
            datos["input-data"] = Base64::encode_string(e.as_bytes()).into();
        }
        let pid = ga("guest-exec", datos)?["pid"].as_i64().ok_or(RARO)?;
        let fin = self.reloj.ahora() + espera;
        while self.reloj.ahora() < fin {
            let r = ga("guest-exec-status", json!({"pid":pid}))?;
            if r["exited"] == true {
                let sale = r.get("out-data").map_or(Some(""), Value::as_str);
                let cod = r.get("exitcode").map_or(Some(-1), Value::as_i64);
                let mut sale = Base64::decode_vec(sale.ok_or(RARO)?).map_err(|_| RARO)?;
                sale.truncate(4096);
                return Ok(Some((cod.ok_or(RARO)?, sale)));
            }
            self.dormir(100);
        }
        Ok(None)
    }
    fn guion(&self, uuid: &str, texto: &str, espera: u64) -> Res<Salida> {
        let espera = Duration::from_secs(espera);
        let entrada = guiones::por_la_entrada::<&str>(texto, &[]);
        let args = ["-c", guiones::LEE, "sh"];
        self.orden_con_entrada(uuid, "/bin/sh", &args, Some(&entrada), espera)
    }
    /// Si algo falla, aún no está listo.
    pub fn listo(&self, uuid: &str) -> bool {
        let r = self.guion(uuid, LISTO, 5).ok().flatten();
        r.is_some_and(|(cod, sale)| cod == 0 && sale.trim_ascii() == b"listo")
    }
    /// El agente contesta y Windows no está a mitad de ponerse a punto, que es lo que hace un clon la primera vez.
    pub fn listo_windows(&self, uuid: &str) -> bool {
        if let Some(x) = super::windows::fingido(uuid) {
            return x["listo"] == true;
        }
        let args = ["query", r"HKLM\SYSTEM\Setup"];
        let r = self.orden(
            uuid,
            "C:/Windows/System32/reg.exe",
            &args,
            Duration::from_secs(5),
        );
        let Some((0, sale)) = r.ok().flatten() else {
            return false;
        };
        let sale = String::from_utf8_lossy(&sale);
        let mut en_curso = sale.lines().filter_map(|l| {
            let mut x = l.split_ascii_whitespace();
            let n = x.next()?;
            let suyo = n.ends_with("SystemSetupInProgress") || n.ends_with("OOBEInProgress");
            let valor = (suyo && x.next()? == "REG_DWORD").then(|| x.next())??;
            u32::from_str_radix(valor.strip_prefix("0x")?, 16).ok()
        });
        en_curso.next().is_some_and(|x| x == 0) && en_curso.all(|x| x == 0)
    }
    /// Lo que hace única a la máquina, y el rastro de quien la preparó. Cada copia se pone lo suyo al arrancar.
    pub fn limpiar_identidad(&self, uuid: &str) -> Res<()> {
        match self.guion(uuid, SIN_RASTRO, 40)? {
            Some((0, _)) => Ok(()),
            _ => Err("el escritorio no responde".into()),
        }
    }
    /// El invitado dice qué bloques ya no usa y el servidor recupera ese espacio.
    pub fn vaciar_huecos(&self, uuid: &str, windows: bool) -> Res<bool> {
        let r = if windows {
            let guion = "Optimize-Volume -DriveLetter C -ReTrim";
            let (args, entrada) = por_powershell(guion, &[]);
            let args = args.each_ref().map(String::as_str);
            let espera = Duration::from_secs(300);
            self.orden_con_entrada(uuid, CONSOLA, &args, Some(&entrada), espera)?
        } else {
            self.guion(uuid, "fstrim -a", 120)?
        };
        Ok(r.is_some_and(|(cod, _)| cod == 0))
    }
    /// Camino hasta el agente para el reparto y la recogida de archivos.
    pub fn canal(&self, uuid: &str) -> Box<dyn Canal> {
        Box::new(Agente {
            m: self.clone(),
            uuid: uuid.into(),
        })
    }
}

struct Agente {
    m: Maquinas,
    uuid: String,
}
impl Canal for Agente {
    /// Libvirt ya empareja cada orden con su respuesta. Una vez enviada no se puede dejar: se mira antes si sigue haciendo falta.
    fn pedir(&mut self, orden: &str, hasta: Instant, sigue: &dyn Fn() -> bool) -> Dentro<Vec<u8>> {
        let mudo = || Falla::Mudo("El escritorio no responde.");
        if !sigue() {
            return Err(Falla::Cancelado);
        }
        let queda = hasta.saturating_duration_since(Instant::now());
        if queda.is_zero() {
            return Err(mudo());
        }
        // Libvirt cuenta en segundos enteros.
        let segundos = i32::try_from(queda.as_millis().div_ceil(1000)).unwrap_or(i32::MAX);
        let d = match self.m.propia(&self.uuid) {
            Ok(Some(d)) => d,
            Ok(None) => return Err(Falla::Mudo("El escritorio está parado.")),
            Err(e) if codigo(&e).is_some() => return Err(mudo()),
            Err(e) => return Err(Falla::Interno(e)),
        };
        match d.agente(orden, segundos) {
            Ok(r) if r.len() <= MAX_RESPUESTA => Ok(r.into_bytes()),
            Ok(_) => Err(mudo()),
            // Libvirt convierte en fallo suyo el error del agente. Se devuelve como lo mandó: quien llama mira si es por falta de sitio.
            Err(e) => Ok(json!({"error":{"desc":e.to_string()}})
                .to_string()
                .into_bytes()),
        }
    }
}
