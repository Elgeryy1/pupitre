// Nube de clase: las máquinas se describen en un archivo, se mira el plan y se aplica.
import { alMenos, api, avisar, cinta, confirmar, datos, dialogo, ganchos, h, intentar, pintar, plazo, refrescar, yo } from "../nucleo.js";

let info = null, mirado = 0, actual = null, texto = "", nombre = "", guardado = "", plan = null, fallos = [], hechos = null, ocupado = false, espera, vez = 0, editor = null, elegido = false;
const aqui = () => location.hash.slice(1).split("/")[0] === "nube";
const archivoActual = () => info?.archivos.find((a) => a.id === actual);
const marcaDe = () => JSON.stringify([nombre, texto]);
const sinGuardar = () => texto.trim() !== "" && marcaDe() !== guardado;
const olvidar = () => { info = null; mirado = 0; actual = null; texto = nombre = guardado = ""; plan = null; fallos = []; hechos = null; editor = null; elegido = false; ocupado = false; };
ganchos.salir.push(olvidar);

function poner(a) {
  actual = a?.id ?? null; nombre = a?.nombre || "Mi nube"; texto = a?.texto || ""; guardado = marcaDe(); plan = null; fallos = []; hechos = null;
  if (editor) { editor.area.value = texto; editor.nombre.value = nombre; numerar(); }
  mirar();
}

async function cargar() {
  if (!yo) return;
  mirado = Date.now();
  try { info = await api("nube"); } catch (e) { if (aqui()) avisar(e.message, true); return; }
  if (!elegido && info.archivos.length) { elegido = true; poner(info.archivos[0]); }
  else if (!elegido) { elegido = true; nombre = "Mi nube"; guardado = marcaDe(); }
  pintar(true);
}

// El alumnado solo ve la sección si su docente la ha activado, o si ya tiene archivos.
ganchos.datos.push(() => {
  if (aqui()) { if (!info && Date.now() - mirado > 3000) cargar(); estados(); }
  else if (!alMenos("docente") && Date.now() - mirado > 60000) cargar();
});
addEventListener("hashchange", () => { if (aqui() && yo) cargar(); });

// ---- Editor
const huecos = () => texto.split("\n").length;
function numerar() {
  const malas = new Set(fallos.map((f) => f.linea));
  editor.numeros.replaceChildren(...Array.from({ length: huecos() }, (_, i) => h("span", { class: malas.has(i + 1) ? "mala" : null }, i + 1)));
  editor.numeros.scrollTop = editor.area.scrollTop;
}
function irA(linea) {
  const l = texto.split("\n"), desde = l.slice(0, linea - 1).reduce((n, x) => n + x.length + 1, 0);
  editor.area.focus(); editor.area.setSelectionRange(desde, desde + (l[linea - 1] || "").length);
}
function crearEditor() {
  const numeros = h("div", { class: "numeros-n", "aria-hidden": "true" }), area = h("textarea", { "data-k": "nube-texto", "aria-label": "Archivo que describe tus máquinas", "aria-describedby": "nube-atajo", wrap: "off", rows: 16, spellcheck: "false", autocapitalize: "none", autocomplete: "off" });
  const campo = h("input", { "data-k": "nube-nombre", "aria-label": "Nombre del archivo", maxlength: 40, value: nombre });
  area.value = texto;
  area.addEventListener("input", () => { texto = area.value; hechos = null; numerar(); luego(); refrescarPlan(); });
  area.addEventListener("scroll", () => { numeros.scrollTop = area.scrollTop; });
  area.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); mirar(); } });
  campo.addEventListener("input", () => { nombre = campo.value; });
  editor = { area, numeros, nombre: campo, nodo: h("div", { class: "codigo-n" }, numeros, area) };
  numerar();
}
const luego = () => { clearTimeout(espera); espera = setTimeout(mirar, 700); };

async function mirar() {
  clearTimeout(espera);
  const n = ++vez, pedido = texto, archivo = actual;
  if (!pedido.trim() && !archivoActual()?.maquinas.length) { plan = null; fallos = []; if (editor) numerar(); return refrescarPlan(); }
  let r;
  try {
    const respuesta = await fetch("/api/nube/plan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ archivo, texto: pedido }) });
    r = await respuesta.json();
    if (!respuesta.ok && !r.errores) throw new Error(r.error || "No se ha podido mirar el plan.");
  } catch (e) { r = { errores: [{ linea: 0, texto: e.message || "No hay conexión con el portal." }] }; }
  if (n !== vez || archivo !== actual || pedido !== texto) return;
  fallos = r.errores || []; plan = r.errores ? null : { ...r, texto: pedido };
  if (editor) numerar();
  refrescarPlan();
}

// ---- Plan
const VERBOS = { crear: "Se crea", cambiar: "Cambia", rehacer: "Se rehace", eliminar: "Se elimina", igual: "Igual" };
const vale = () => plan && plan.texto === texto;
const hacen = () => (plan?.acciones || []).filter((a) => a.que !== "igual" && !a.motivo);
function trozoPlan() {
  const estado = (t, clase) => h("p", { class: clase || "tenue" }, t);
  if (fallos.length) return h("div", {}, h("p", { class: "nota mal" }, fallos.length === 1 ? "Hay una cosa que arreglar." : `Hay ${fallos.length} cosas que arreglar.`), h("ul", { class: "plan-n" }, fallos.map((f) => h("li", {}, f.linea ? h("button", { type: "button", class: "enlace", onclick: () => irA(f.linea) }, `Línea ${f.linea}`) : null, f.linea ? " · " : "", f.texto))));
  if (!texto.trim() && !plan?.acciones.length) return estado("Escribe tus máquinas, o usa un ejemplo de abajo.");
  if (!vale()) return estado("Mirando…");
  const cambian = plan.acciones.filter((a) => a.que !== "igual"), iguales = plan.acciones.length - cambian.length;
  return h("div", {}, hechos && h("div", { class: hechos.fallos.length ? "nota mal" : "nota guia" }, h("strong", {}, hechos.hechos.length ? `Hecho: ${hechos.hechos.join(", ")}.` : "No se ha cambiado nada."), hechos.fallos.length > 0 && h("ul", {}, hechos.fallos.map((f) => h("li", {}, f)))),
    !cambian.length && estado(iguales ? "No hay nada que cambiar: tus máquinas ya están como dice el archivo." : "No hay nada que hacer."),
    cambian.length > 0 && h("ul", { class: "plan-n" }, cambian.map((a) => h("li", { class: a.motivo ? "no" : a.que }, h("strong", {}, `${a.motivo ? "No se puede" : VERBOS[a.que]} «${a.nombre}»`), h("div", { class: "tenue" }, a.detalle), a.motivo && h("div", { class: "motivo-n" }, a.motivo)))),
    cambian.length > 0 && iguales > 0 && estado(`${iguales === 1 ? "Una máquina se queda" : `${iguales} máquinas se quedan`} como está${iguales === 1 ? "" : "n"}.`));
}
function refrescarPlan() {
  const donde = document.getElementById("nube-plan"), b = document.getElementById("nube-aplicar");
  if (donde) donde.replaceChildren(trozoPlan());
  if (b) b.disabled = ocupado || !vale() || !hacen().length;
}

async function aplicar() {
  if (!vale() || !hacen().length) return;
  const quitan = hacen().filter((a) => a.que === "eliminar" || a.que === "rehacer"), enviado = { ...plan };
  const enviar = async () => {
    ocupado = true; refrescarPlan();
    try {
      const r = await api("nube/aplicar", "POST", { archivo: actual, nombre: nombre.trim() || "Mi nube", texto: enviado.texto, huella: enviado.huella, confirmo: quitan.length > 0 });
      actual = r.archivo; guardado = JSON.stringify([nombre, enviado.texto]); hechos = { hechos: r.hechos, fallos: r.fallos };
      plan = { ...r.plan, texto: enviado.texto }; fallos = [];
      await cargar(); refrescar();
    } catch (e) { avisar(e.message, true); await mirar(); }
    ocupado = false; refrescarPlan();
  };
  if (!quitan.length) return enviar();
  const d = dialogo(quitan.length === 1 ? "Se elimina una máquina" : `Se eliminan ${quitan.length} máquinas`,
    h("p", {}, enviado.papelera ? `Van a la papelera, donde se guardan ${plazo(enviado.papelera)}.` : "Se borran para siempre, con todo lo que tienen dentro."),
    h("ul", { class: "afecta", tabindex: "0" }, quitan.map((a) => h("li", {}, a.que === "rehacer" ? `«${a.nombre}» (se crea de nuevo, vacía)` : `«${a.nombre}»`))),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { class: "peligro", onclick: () => { d.close(); enviar(); } }, "Eliminar y aplicar")));
}

const guardar = () => intentar(async () => {
  const marca = marcaDe(), r = await api("nube/guardar", "POST", { archivo: actual, nombre: nombre.trim() || "Mi nube", texto });
  actual = r.archivo; guardado = marca; await cargar();
}, "Guardado.");
function cambiarA(a) {
  if (sinGuardar()) confirmar("Hay cambios sin guardar", "Si sigues, se pierde lo que has escrito desde la última vez.", "Seguir sin guardar", () => { poner(a); pintar(true); });
  else { poner(a); pintar(true); }
}
function quitar() {
  const a = archivoActual();
  confirmar(`Quitar «${a.nombre}»`, a.maquinas.length ? `Se olvida el archivo. Sus ${a.maquinas.length} máquinas se quedan en «Escritorios» y ya no las gobierna ningún archivo. Si quieres eliminarlas, antes borra su descripción y aplica.` : "Se olvida el archivo.", "Quitar", async () => {
    if (await intentar(() => api("nube/" + a.id, "DELETE"), "Archivo quitado.")) { guardado = marcaDe(); poner(null); await cargar(); }
  });
}

// ---- Máquinas
const ESTADOS = { listo: "En marcha", apagado: "Parada", error: "Con un problema" };
function listaMaquinas() {
  const l = archivoActual()?.maquinas || [];
  if (!l.length) return h("p", { class: "tenue" }, "Este archivo todavía no ha creado ninguna.");
  return h("ul", { class: "maquinas-n" }, l.map((m) => {
    const e = datos?.escritorios.find((x) => x.id === m.id), estado = e?.estado || m.estado, aviso = e?.aviso ?? m.aviso;
    const orden = estado === "apagado" ? ["Iniciar", "encender"] : estado === "listo" ? ["Parar", "apagar"] : null;
    return h("li", {}, h("strong", {}, e?.nombre || m.nombre), h("span", { class: "chapa " + (estado === "listo" ? "listo" : estado === "error" ? "error" : estado === "apagado" ? "" : "paso") }, ESTADOS[estado] || "Trabajando"),
      orden && h("button", { type: "button", class: "suave", "data-k": "nm" + m.id, "aria-label": `${orden[0]} «${e?.nombre || m.nombre}»`, onclick: () => intentar(() => api(`escritorios/${m.id}/${orden[1]}`, "POST")) }, orden[0]),
      aviso && h("div", { class: "motivo-n" }, aviso));
  }));
}
// Se cambian sin repintar la página, para no mover el cursor de quien escribe.
function estados() {
  const donde = document.getElementById("nube-maquinas");
  if (donde && !donde.contains(document.activeElement)) donde.replaceChildren(listaMaquinas());
}

// ---- Guía
const ejemplos = () => {
  const a = info.plantillas[0]?.nombre || "nombre de la plantilla", b = info.plantillas[1]?.nombre || a;
  return [
    ["1. Una máquina", "Cada máquina empieza con «maquina» y un nombre. Solo es obligatoria la plantilla.", `maquina web\n  plantilla: ${a}\n`],
    ["2. Dos máquinas distintas", "Se puede elegir memoria (de 1 a 8 GB), procesadores (de 1 a 4) y red (internet o aislada). Sin decirlo: 2 GB, 2 procesadores y con internet.", `# Una web y su base de datos\nmaquina web\n  plantilla: ${a}\n  memoria: 2 GB\n  red: internet\n\nmaquina datos\n  plantilla: ${b}\n  memoria: 1 GB\n  procesadores: 1\n  red: aislada\n`],
    ["3. Varias iguales", "Con «cuántas» salen nodo-1, nodo-2… Cambia el número y vuelve a aplicar: solo se crea o se elimina la diferencia.", `# Un servidor y dos clientes\nmaquina servidor\n  plantilla: ${a}\n  memoria: 2 GB\n\nmaquina cliente\n  plantilla: ${a}\n  memoria: 1 GB\n  procesadores: 1\n  cuántas: 2\n`],
  ];
};
function usar(t) {
  const hacer = () => { texto = t; editor.area.value = t; hechos = null; numerar(); mirar(); editor.area.focus(); editor.area.scrollIntoView({ block: "center" }); };
  if (texto.trim() && texto !== t) confirmar("Cambiar lo escrito por el ejemplo", "Se sustituye el texto del editor. No cambia tus máquinas hasta que apliques.", "Usar el ejemplo", hacer); else hacer();
}
const guia = () => h("details", { class: "caja mas", "data-k": "nube-guia", open: !info.archivos.length }, h("summary", {}, "Cómo se escribe, con tres ejemplos"),
  h("p", { class: "tenue" }, "Escribes cómo quieres que sean tus máquinas y Pupitre hace lo que falte. Antes de aplicar verás el plan. Las líneas que empiezan por # son comentarios."),
  h("p", { class: "tenue" }, `Plantillas que puedes pedir: ${info.plantillas.map((p) => p.nombre).join(", ") || "ninguna"}. Un archivo describe ${info.topes.archivo} máquinas como mucho, y además cuentan tus cuotas.`),
  h("div", { class: "ejemplos-n" }, ejemplos().map(([t, d, codigo]) => h("div", {}, h("h3", {}, t), h("p", { class: "tenue" }, d), h("pre", { tabindex: "0" }, codigo), h("button", { type: "button", class: "suave", onclick: () => usar(codigo) }, "Usar este ejemplo")))));

// ---- Docencia: qué grupos pueden usarla
function alumnado() {
  if (!info.grupos) return null;
  return h("details", { class: "caja mas", "data-k": "nube-grupos" }, h("summary", {}, "Qué alumnado puede usarla"),
    h("p", { class: "tenue" }, "Está apagada para el alumnado. Marca con qué plantillas puede pedir máquinas cada grupo. El grupo necesita además tener la plantilla compartida."),
    !info.grupos.length && h("p", { class: "tenue" }, "No llevas ningún grupo con alumnado."),
    info.grupos.map((g) => {
      const caja = h("fieldset", {}, h("legend", {}, g.nombre), g.plantillas.length ? g.plantillas.map((p) => h("label", { class: "casilla" }, h("input", { type: "checkbox", value: p.id, checked: p.marcada, "data-k": `ng${g.clave}${p.id}` }), p.nombre, !p.compartida && h("span", { class: "tenue" }, " (el grupo no la tiene)"))) : h("p", { class: "tenue" }, "No tienes plantillas."));
      caja.append(h("button", { type: "button", class: "suave", "data-k": "ng" + g.clave, onclick: () => intentar(async () => { await api("nube/permiso", "POST", { grupo: g.clave, plantillas: [...caja.querySelectorAll("input:checked")].map((i) => i.value) }); await cargar(); }, "Guardado.") }, "Guardar " + g.nombre));
      return caja;
    }));
}

function ver() {
  const cabeza = cinta("Nube de clase", "Describe tus máquinas en un archivo y Pupitre las crea");
  if (!info) { if (Date.now() - mirado > 3000) cargar(); return [cabeza, h("p", { class: "cargando" }, "Cargando…")]; }
  if (!info.puede) return [cabeza, h("div", { class: "caja vacio" }, h("h2", {}, "Tu docente no la ha activado"), h("p", { class: "tenue" }, "Cuando lo haga, aquí podrás pedir máquinas escribiendo cómo quieres que sean."),
    info.archivos.length > 0 && h("p", { class: "tenue" }, "Las máquinas que creaste siguen en «Escritorios»."))];
  if (!editor) crearEditor();
  const b = h("button", { id: "nube-aplicar", "data-k": "nube-aplicar", disabled: ocupado || !vale() || !hacen().length, onclick: aplicar }, "Aplicar");
  const sel = h("select", { "aria-label": "Archivo", "data-k": "nube-archivo", onchange: (ev) => { const a = info.archivos.find((x) => String(x.id) === ev.target.value); ev.target.value = String(actual ?? ""); cambiarA(a); } },
    actual === null && h("option", { value: "", selected: true }, "Sin guardar"), info.archivos.map((a) => h("option", { value: a.id, selected: a.id === actual }, a.nombre)));
  return [cabeza,
    h("div", { class: "util archivos-n" }, sel, editor.nombre, h("button", { class: "suave", "data-k": "nube-guardar", onclick: guardar }, "Guardar"), h("span", { class: "hueco" }),
      h("button", { class: "suave", "data-k": "nube-nuevo", onclick: () => cambiarA(null) }, "Archivo nuevo"), actual !== null && h("button", { class: "peligro", "data-k": "nube-quitar", onclick: quitar }, "Quitar")),
    h("div", { class: "nube-n" },
      h("section", { class: "caja" }, h("h2", {}, "Archivo"), editor.nodo, h("p", { class: "tenue", id: "nube-atajo" }, "Ctrl+Intro mira el plan. Con Tabulador se sale del editor.")),
      h("section", { class: "caja" }, h("h2", {}, "Plan"), h("div", { id: "nube-plan", role: "status" }, trozoPlan()), h("div", { class: "fila" }, b, h("button", { class: "suave", "data-k": "nube-mirar", onclick: mirar }, "Volver a mirar")))),
    h("section", { class: "caja" }, h("h2", {}, "Máquinas de este archivo"), h("div", { id: "nube-maquinas" }, listaMaquinas())),
    guia(), alumnado()];
}

ganchos.vistas.push({ id: "nube", titulo: "Nube de clase", ver, icono: "nube", rol: "alumno", seccion: "", orden: 7, al_entrar: cargar,
  si: () => alMenos("docente") || !!(info?.puede || info?.archivos.length) });
