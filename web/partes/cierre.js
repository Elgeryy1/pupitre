// Cierre de curso: elegir, mirar qué va a pasar, copia de seguridad y hacerlo por tandas.
import { api, avisar, boton, cinta, confirmar, cuadro, cuando, ganchos, h, pintar, plazo } from "../nucleo.js";
import { icono } from "../dibujos.js";

let v = null, mal = "", elegido = null, cambiando = false, sinCopia = false, corriendo = false, parar = false, copiando = "";
const aqui = () => location.hash.startsWith("#cierre");
const n = (x, uno, varios) => `${x} ${x === 1 ? uno : varios}`;
const tam = (b) => b >= 1e9 ? (b / 2 ** 30).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB" : Math.round(b / 2 ** 20) + " MB";

function recibir(d) {
  v = d; mal = "";
  if (!elegido) elegido = { grupos: new Map(d.plan?.grupos.map((g) => [g.clave, { ...g }])), despliegues: d.plan?.despliegues ?? true };
}
async function cargar() {
  try { recibir(await api("cierre")); } catch (e) { mal = e.message; }
  if (aqui()) pintar(true);
}
async function mandar(ruta, cuerpo) {
  try { recibir(await api(ruta, "POST", cuerpo)); return true; } catch (e) { avisar(e.message, true); await cargar(); return false; }
  finally { if (aqui()) pintar(true); }
}

// Tanda tras tanda. Al salir de la página se queda donde va.
async function correr() {
  if (corriendo) return;
  corriendo = true; parar = false; pintar(true);
  while (!parar && aqui() && v.marcha && !v.marcha.fin) if (!await mandar("cierre/seguir", { sin_copia: sinCopia })) break;
  corriendo = false; pintar(true);
}
async function esperar() {
  for (;;) {
    await new Promise((r) => setTimeout(r, 1000));
    const c = await api("copias");
    if (!c.trabajo) return c;
    copiando = c.trabajo.texto; if (aqui()) pintar(true);
  }
}
async function hacerCopia(yaHecha) {
  if (copiando) return;
  copiando = "Preparando la copia…"; pintar(true);
  try {
    let nombre = yaHecha;
    if (!nombre) {
      await api("copias", "POST");
      const c = await esperar();
      if (!c.ultima?.ok) throw new Error(c.ultima?.texto || "La copia no se ha completado.");
      nombre = c.ultima.copia;
    }
    await api(`copias/${nombre}/comprobar`, "POST");
    await esperar();
  } catch (e) { avisar(e.message, true); }
  copiando = ""; await cargar();
}

const paso = (num, titulo, ...mas) => h("section", { class: "caja paso-cierre" }, h("h2", {}, h("span", { class: "numero", "aria-hidden": "true" }, num), titulo), ...mas);
const cifra = (titulo, valor, nota) => h("div", { class: "caja dato-s" }, h("span", { class: "tenue" }, titulo), h("strong", {}, valor), nota && h("span", { class: "tenue" }, nota));
const saltados = (l) => l.length > 0 && [h("h3", {}, "No se toca"), cuadro(["Qué", "Nombre", "Por qué"], l.map((s) => [s.que, s.nombre, s.motivo]))];

function elegir() {
  const fila = (g) => {
    const x = elegido.grupos.get(g.clave) || { clave: g.clave, que: "queda", nuevo: "", escritorios: false };
    const pon = (cambios) => { elegido.grupos.set(g.clave, { ...x, ...cambios }); pintar(true); };
    const id = "cierre-" + g.clave;
    return h("fieldset", { class: "grupo-cierre" }, h("legend", {}, g.grupo, h("span", { class: "tenue" }, ` · ${g.categoria} · ${n(g.cuentas, "persona", "personas")}, ${n(g.escritorios, "escritorio", "escritorios")}`)),
      h("div", { class: "fila" }, h("select", { "aria-label": `Qué pasa con las cuentas de ${g.grupo}`, "data-k": id, onchange: (ev) => pon({ que: ev.target.value, escritorios: ev.target.value !== "queda" }) },
        [["queda", "Las cuentas se quedan igual"], ["baja", "Dar de baja las cuentas"], ["pasa", "Pasar a otro grupo"]].map(([k, t]) => h("option", { value: k, selected: k === x.que }, t))),
      x.que === "pasa" && h("input", { "aria-label": `Nuevo grupo de ${g.grupo}`, placeholder: "Nuevo grupo", maxlength: 30, value: x.nuevo || "", "data-k": id + "-n", oninput: (ev) => elegido.grupos.set(g.clave, { ...x, nuevo: x.nuevo = ev.target.value }) })),
      h("label", { class: "casilla" }, h("input", { type: "checkbox", "data-k": id + "-e", checked: x.escritorios, onchange: (ev) => pon({ escritorios: ev.target.checked }) }), "Sus escritorios van a la papelera"));
  };
  return paso(1, "Qué se cierra", h("p", { class: "tenue" }, "Elige qué pasa con cada grupo. Las plantillas, las tareas y las entregas recogidas no se tocan."),
    !v.grupos.length ? h("p", { class: "nota" }, "No hay grupos con alumnado.") : [v.grupos.map(fila),
      h("label", { class: "casilla" }, h("input", { type: "checkbox", "data-k": "cierre-d", checked: elegido.despliegues, onchange: (ev) => { elegido.despliegues = ev.target.checked; } }), "Eliminar también los despliegues que solo son de lo elegido"),
      h("div", { class: "fila" }, h("button", { "data-k": "cierre-mirar", onclick: async () => {
        const grupos = v.grupos.map((g) => elegido.grupos.get(g.clave)).filter(Boolean);
        if (await mandar("cierre", { grupos, despliegues: elegido.despliegues })) cambiando = false;
        pintar(true);
      } }, "Ver qué va a pasar"), v.plan && h("button", { class: "suave", onclick: () => { cambiando = false; pintar(true); } }, "Cancelar"))]);
}

function previa() {
  const p = v.previa;
  const cuanto = p.horas_min == null ? "" : p.horas_min === p.horas_max ? plazo(p.horas_min) : `entre ${plazo(p.horas_min)} y ${plazo(p.horas_max)}`;
  return paso(2, "Qué va a pasar",
    h("div", { class: "datos-s" }, cifra("Cuentas de baja", p.bajas, p.ya_de_baja ? `Otras ${p.ya_de_baja} ya lo estaban` : "Se desactivan: se pueden volver a activar"), cifra("Cambian de grupo", p.pasan),
      cifra("Escritorios a la papelera", p.escritorios, p.encendidos ? `${n(p.encendidos, "está encendido: se para", "están encendidos: se paran")} de golpe` : ""), cifra("Despliegues eliminados", p.despliegues, p.despliegues ? "Sus escritorios van a la papelera" : ""),
      cifra("Espacio que se libera", tam(p.bytes), cuanto ? `Cuando venza la papelera, en ${cuanto}` : "")),
    saltados(p.saltados),
    h("div", { class: "fila" }, h("button", { class: "suave", "data-k": "cierre-cambiar", onclick: () => { cambiando = true; pintar(true); } }, "Cambiar lo elegido")));
}

function copia() {
  const c = v.copia;
  return [h("p", { class: "nota " + (c.buena ? "guia" : "mal") }, c.buena ? `Hay una copia comprobada del ${cuando(c.cuando)}.` : c.motivo),
    copiando ? h("p", { class: "tenue", role: "status" }, copiando) : !c.buena && h("div", { class: "fila" },
      c.existe && boton("hecho", "Comprobar la última copia", "suave", () => hacerCopia(c.nombre)), boton("copia", "Hacer una copia y comprobarla", null, () => hacerCopia()), h("a", { class: "boton suave", href: "#copias" }, "Ver las copias"))];
}
const aceptar = () => !v.copia.buena && h("label", { class: "casilla" }, h("input", { type: "checkbox", "data-k": "cierre-sin", checked: sinCopia, onchange: (ev) => { sinCopia = ev.target.checked; pintar(true); } }),
  "Seguir sin una copia buena: sé que lo que se pierda no se podrá recuperar de ella");
const puede = () => v.copia.buena || sinCopia;

function empezar() {
  const p = v.previa;
  return [paso(3, "Copia de seguridad", copia()),
    paso(4, "Hacerlo", h("p", {}, "Se hace por partes. Puedes pararlo y seguir otro día."), aceptar(),
      h("div", { class: "fila" }, h("button", { class: "fuerte", "data-k": "cierre-empezar", disabled: !p.pasos || !puede() || !!copiando, onclick: () => confirmar("Empezar el cierre de curso",
        `${n(p.bajas, "cuenta quedará de baja", "cuentas quedarán de baja")}, ${p.pasan} cambiarán de grupo y ${n(p.escritorios, "escritorio irá", "escritorios irán")} a la papelera.`, "Empezar", async () => { if (await mandar("cierre/empezar", { sin_copia: sinCopia })) correr(); }) }, "Empezar el cierre"),
      !p.pasos && h("span", { class: "tenue" }, "Con lo elegido no hay nada que hacer.")))];
}

function marcha() {
  const m = v.marcha, x = m.hecho;
  const resumen = h("div", { class: "datos-s" }, cifra("Cuentas de baja", x.bajas), cifra("Cambiadas de grupo", x.pasan), cifra("Escritorios a la papelera", x.escritorios, tam(x.bytes) + " cuando venza"), cifra("Despliegues eliminados", x.despliegues));
  const descartar = (texto, titulo, aviso) => h("button", { class: "suave", "data-k": "cierre-dejar", disabled: corriendo, onclick: () => confirmar(titulo, aviso, texto, async () => { elegido = null; sinCopia = false; await mandar("cierre/descartar"); }) }, texto);
  if (m.fin) return paso(4, "Cierre terminado", h("p", { class: "tenue" }, `Del ${cuando(m.empezado)} al ${cuando(m.fin)}.`), resumen, saltados(m.saltados),
    h("p", { class: "nota guia" }, "Si algo no tocaba: los escritorios se recuperan desde la Papelera mientras no venza, y las cuentas se activan o cambian de grupo desde Personas. Un despliegue eliminado no vuelve solo."),
    h("div", { class: "fila" }, descartar("Preparar otro cierre", "Preparar otro cierre", "Este resumen dejará de verse. Lo hecho no cambia."), h("button", { class: "suave", onclick: () => window.print() }, "Imprimir")));
  return paso(4, corriendo ? "Cerrando…" : "Cierre a medias", h("p", { role: "status" }, `${m.total - m.quedan} de ${m.total} pasos.`), h("progress", { class: "avance", max: m.total, value: m.total - m.quedan, "aria-label": "Avance del cierre" }),
    resumen, !corriendo && [copia(), !m.sin_copia && aceptar()], saltados(m.saltados),
    h("div", { class: "fila" }, corriendo ? h("button", { "data-k": "cierre-parar", class: "suave", onclick: () => { parar = true; } }, "Parar")
      : h("button", { "data-k": "cierre-seguir", class: "fuerte", disabled: !(puede() || m.sin_copia) || !!copiando, onclick: correr }, "Seguir"),
    descartar("Dejarlo así", "Dejar el cierre a medias", "Lo ya hecho se queda hecho y lo que falta no se hará. Para terminarlo habría que elegir otra vez.")));
}

function ver() {
  const cabeza = cinta("Cierre de curso", "Dar de baja o pasar de curso, y recoger lo que sobra");
  if (!v) return [cabeza, mal ? h("p", { class: "nota mal" }, mal) : h("p", { class: "cargando" }, "Cargando…")];
  return [cabeza, h("p", { class: "nota guia" }, icono("info"), " Aquí no se borra nada para siempre: los escritorios van a la papelera y las cuentas se desactivan. Nunca se tocan las cuentas de administración, la tuya ni lo que tenga un examen o una entrega sin terminar."),
    v.marcha ? marcha() : !v.plan || cambiando ? elegir() : [previa(), empezar()]];
}

ganchos.vistas.push({ id: "cierre", titulo: "Cierre de curso", icono: "entregas", rol: "admin", seccion: "Gestión", orden: 75, al_entrar: () => { elegido = null; cambiando = false; cargar(); }, ver: () => { if (!v && !mal) cargar(); return ver(); } });
