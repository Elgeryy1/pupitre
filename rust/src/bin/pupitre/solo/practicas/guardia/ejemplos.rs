//! Los dos guiones de ejemplo, para Linux. Las empresas son inventadas. Sin internet y sin instalar nada: python3 y systemd.
//! Cada avería lleva ver si está puesta, romper, arreglar (la solución, para las pruebas) y limpiar.
use super::*;

macro_rules! guion {
    ($n:literal) => {
        include_str!(concat!("ejemplos/", $n, ".sh"))
    };
}

fn unir(base: &str, g: &str) -> String {
    format!("{base}{g}")
}
/// `limpiar`: deja sano lo que rompió esta avería, y no hace nada si la empresa no está montada.
fn averia(base: &str, puesta: &str, romper: &str, arreglar: &str, limpiar: &str) -> Value {
    json!({"puesta":unir(base, puesta),"romper":unir(base, romper),"arreglar":unir(base, arreglar),
        "limpiar":unir(base, &format!("marca || exit 0; {limpiar}\n"))})
}
fn servicio(s: &str) -> Value {
    json!({"tipo":"servicio","servicio":s,"arranque":true})
}
fn web(puerto: i64, contiene: &str) -> Value {
    json!({"tipo":"web","puerto":puerto,"camino":"/","sitio":"","contiene":contiene})
}
fn vigilado(id: &str, nombre: &str, comprobacion: Value) -> Value {
    json!({"id":id,"nombre":nombre,"tiempo":8,"comprobacion":comprobacion})
}
fn hecho(comprobaciones: &[Value]) -> Value {
    let l = comprobaciones
        .iter()
        .map(|c| json!({"tiempo":8,"comprobacion":c}));
    Value::Array(l.collect())
}
struct Aviso<'a> {
    id: &'a str,
    minuto: i64,
    de: &'a str,
    quien: &'a str,
    asunto: &'a str,
    texto: &'a str,
    prioridad: &'a str,
    plazo: i64,
}
fn suceso(a: Aviso<'_>, resuelta: Value, averia: Value) -> Value {
    json!({"id":a.id,"minuto":a.minuto,"de":a.de,"quien":a.quien,"asunto":a.asunto,"texto":a.texto,"prioridad":a.prioridad,
        "plazo":a.plazo,"resuelta":resuelta,"averia":averia})
}

fn miga() -> Value {
    let b = guion!("miga_base");
    let tienda = averia(
        b,
        guion!("miga_tienda_puesta"),
        guion!("miga_tienda_romper"),
        guion!("miga_tienda_arreglar"),
        "systemctl enable --now miga-tienda >/dev/null 2>&1",
    );
    let pedidos = averia(
        b,
        guion!("miga_pedidos_puesta"),
        guion!("miga_pedidos_romper"),
        guion!("miga_pedidos_arreglar"),
        "chmod 644 /srv/miga/pedidos/index.html",
    );
    let marta = "Marta (jefa)";
    json!({
        "titulo":"Una mañana en la panadería","empresa":"Hornos La Miga",
        "descripcion":"Panadería de barrio, inventada. Eres quien lleva la informática: la web de la tienda (puerto 8081) y la página de pedidos (puerto 8082) viven en este equipo.",
        "montaje":unir(b, guion!("miga_montaje")),"desmontaje":unir(b, guion!("miga_desmontaje")),
        "servicios":[vigilado("tienda", "Web de la tienda", servicio("miga-tienda.service")),
            vigilado("pedidos", "Página de pedidos", web(8082, "Pedidos de hoy"))],
        "sucesos":[
            suceso(Aviso{id:"hola",minuto:0,de:"jefe",quien:marta,asunto:"Buenos días",prioridad:"baja",plazo:10,
                texto:"Hoy llevas tú los ordenadores. Mira que la tienda y los pedidos salgan en verde y contéstame cuando lo hayas visto."},
                hecho(&[]), Value::Null),
            suceso(Aviso{id:"web",minuto:3,de:"cliente",quien:"Julián (cliente)",asunto:"No se abre vuestra web",prioridad:"alta",plazo:10,
                texto:"Buenas, quería mirar el horario y la página de la panadería no carga. ¿Os pasa algo?"},
                hecho(&[servicio("miga-tienda.service"), web(8081, "Hornos La Miga")]), tienda),
            suceso(Aviso{id:"noa",minuto:7,de:"jefe",quien:marta,asunto:"Usuario para Noa",prioridad:"media",plazo:15,
                texto:"Noa empieza hoy en el obrador. Créale un usuario que se llame noa, por favor. Cuando puedas, pero hoy."},
                hecho(&[json!({"tipo":"usuario","usuario":"noa","grupo":""})]), Value::Null),
            suceso(Aviso{id:"gluten",minuto:12,de:"cliente",quien:"Rosa (clienta)",asunto:"¿Hacéis pan sin gluten?",prioridad:"baja",plazo:20,
                texto:"Mi nieto es celíaco. ¿Tenéis algo? Con que me contestéis me vale. (No lo sabes: dile cómo lo vas a averiguar.)"},
                hecho(&[]), Value::Null),
            suceso(Aviso{id:"pedidos",minuto:16,de:"jefe",quien:marta,asunto:"¡Los pedidos no salen!",prioridad:"alta",plazo:10,
                texto:"La página de pedidos da error y abrimos a las cinco. Es lo primero, por favor."},
                hecho(&[web(8082, "Pedidos de hoy")]), pedidos),
            suceso(Aviso{id:"copia",minuto:22,de:"jefe",quien:marta,asunto:"Copia de la web",prioridad:"media",plazo:15,
                texto:"Antes de tocar más cosas, guarda una copia de la página de la tienda como /root/copia-tienda/index.html."},
                hecho(&[json!({"tipo":"archivo","ruta":"/root/copia-tienda/index.html","contiene":"Hornos La Miga"})]), Value::Null),
        ],
    })
}

fn pedaleo() -> Value {
    let b = guion!("pedaleo_base");
    let avisos = averia(
        b,
        guion!("pedaleo_avisos_puesta"),
        guion!("pedaleo_avisos_romper"),
        guion!("pedaleo_avisos_arreglar"),
        "chmod 755 /usr/local/bin/pedaleo-avisos; systemctl reset-failed pedaleo-avisos; systemctl restart pedaleo-avisos >/dev/null 2>&1",
    );
    let citas = averia(
        b,
        guion!("pedaleo_citas_puesta"),
        guion!("pedaleo_citas_romper"),
        guion!("pedaleo_citas_arreglar"),
        "sed -i 's/^PUERTO=.*/PUERTO=8083/' /etc/pedaleo.conf; systemctl restart pedaleo-citas >/dev/null 2>&1",
    );
    let ines = "Inés (jefa de taller)";
    json!({
        "titulo":"Sábado en el taller de bicis","empresa":"Ciclos Pedaleo",
        "descripcion":"Taller de bicicletas, inventado. En este equipo están la web de citas (puerto 8083) y el programa que avisa a los clientes cuando su bici está lista.",
        "montaje":unir(b, guion!("pedaleo_montaje")),"desmontaje":unir(b, guion!("pedaleo_desmontaje")),
        "servicios":[vigilado("citas", "Web de citas", web(8083, "Ciclos Pedaleo")),
            vigilado("avisos", "Avisos a clientes", servicio("pedaleo-avisos.service"))],
        "sucesos":[
            suceso(Aviso{id:"hola",minuto:0,de:"jefe",quien:ines,asunto:"Empezamos",prioridad:"baja",plazo:10,
                texto:"Hola. Comprueba que las dos cosas estén en verde y me dices. Si algo se cae, avísame antes de ponerte."},
                hecho(&[]), Value::Null),
            suceso(Aviso{id:"horario",minuto:2,de:"cliente",quien:"Óscar (cliente)",asunto:"Horario del sábado",prioridad:"baja",plazo:15,
                texto:"¿A qué hora abrís el sábado? La web no lo dice."},
                hecho(&[]), Value::Null),
            suceso(Aviso{id:"avisos",minuto:5,de:"jefe",quien:ines,asunto:"No salen los avisos",prioridad:"alta",plazo:12,
                texto:"Los clientes no reciben el aviso de que su bici está lista y tengo tres esperando. Míralo, por favor."},
                hecho(&[servicio("pedaleo-avisos.service")]), avisos),
            suceso(Aviso{id:"lunes",minuto:10,de:"jefe",quien:ines,asunto:"Cartel del lunes",prioridad:"media",plazo:15,
                texto:"Pon en la web de citas la frase «Cerrado el lunes». El lunes es fiesta."},
                hecho(&[web(8083, "Cerrado el lunes")]), Value::Null),
            suceso(Aviso{id:"citas",minuto:15,de:"cliente",quien:"Lucía (clienta)",asunto:"No puedo pedir cita",prioridad:"alta",plazo:10,
                texto:"Intento entrar en la web de citas y no carga. Necesito la bici el lunes."},
                hecho(&[web(8083, "Ciclos Pedaleo")]), citas),
            suceso(Aviso{id:"iker",minuto:20,de:"jefe",quien:ines,asunto:"Iker necesita su usuario",prioridad:"media",plazo:15,
                texto:"Crea un grupo taller y un usuario iker que esté en él. Es el nuevo mecánico."},
                hecho(&[json!({"tipo":"usuario","usuario":"iker","grupo":"taller"})]), Value::Null),
        ],
    })
}

/// Con la forma en que se guardan: se revisan como los que escribe el docente.
pub(super) fn todos() -> [Value; 2] {
    [miga(), pedaleo()]
}
