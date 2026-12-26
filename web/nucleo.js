import { contestado, deQuien, descartar, enviado, fallido, olvidarTodo, recordar } from "./borrador.js";
import { adorno, icono, marca, portada } from "./dibujos.js";
export { enviado };
// Piezas comunes de la interfaz. Las usan app.js y todas las partes de web/partes/.
export const app = document.getElementById("app"), avisos = document.getElementById("avisos");
export let yo = null, datos = null;         // quien ha entrado y la última respuesta de /api/estado. Solo se leen; los cambia app.js
export const fijar = (x) => { if ("yo" in x) { yo = x.yo; deQuien(yo); } if ("datos" in x) datos = x.datos; };
export const ROLES = ["alumno", "docente", "gestor", "admin"], ROL = { alumno: "Alumnado", docente: "Docente", gestor: "Gestión", admin: "Administración" };
export const alMenos = (rol) => !!yo && ROLES.indexOf(yo.rol) >= ROLES.indexOf(rol);

// Puntos de enganche. Cada parte añade lo suyo con push; el núcleo los recorre al pintar.
// Antes de restaurar varios: los sueltos vuelven a depender de su plantilla.
export const sueltosDe = (l) => { const n = l.filter((e) => e.suelto).length; return n ? ` ${n === 1 ? "1 está suelto de la plantilla: volverá" : `${n} están sueltos de la plantilla: volverán`} a depender de ella.` : ""; };

export const ganchos = {
  vistas: [],     // { id, titulo, icono, rol, seccion: "" | "Docencia" | "Gestión" | "Cuenta", orden, ver: () => nodos, al_entrar?, si?: () => ¿se enseña? }
  opciones: [],   // (e) => [[texto, hacer, peligro?]]   menú «Más opciones» de un escritorio
  abrir: [],      // (e) => [[texto, hacer]]             otras formas de abrirlo, junto a «Abrir»
  principal: [],  // (e) => [hacer]                      qué hace «Abrir» si no es ir a la consola; vacío = la consola
  mando: [],      // (e) => [{ texto, espera, nota }]    cómo se ve «Abrir» según lo que ya responde
  chapas: [],     // (e) => nodos                        etiquetas en la tarjeta y en la tabla
  informacion: [],// (e) => nodos                        más datos en el diálogo «Información»
  campos: [],     // (para) => [campo]                   más campos en «nuevo» o «clase»; llegan a Parte.al_crear(…, datos)
  altas: [],      // () => nodos                         botones a la derecha de la barra de «Escritorios»
  encima: [],     // () => nodos                         avisos sobre cualquier vista
  servidor: [],   // () => nodos                         apartados de «Servidor», debajo de las cifras
  api: [],        // () => nodos                         apartados en la vista «API»
  plantilla: [],  // (p) => [[texto, hacer, peligro?]]   menú de una plantilla
  plantillas: [], // () => nodos                         encima de las tarjetas de «Plantillas»
  persona: [],    // (p) => [[texto, hacer, peligro?]]   menú de una cuenta
  cuenta: [],     // () => nodos                         apartados de «Mi cuenta»
  puerta: [],     // async (respuesta de /api/yo) => true si ha pintado otra página en lugar de la entrada o del portal
  entrada: [],    // async () => nodos                   debajo del formulario de entrada
  salir: [],      // () => void                          al pulsar «Salir», cuando la sesión ya está cerrada
  olvidar: [],    // () => void                          al salir y al caducar: fuera lo que quede en la pestaña con nombres o textos
  acceso: [],     // () => nodos                         apartados de «Acceso»
  titulo: [],     // () => nodos                         al final del título de cada vista
  datos: [],      // () => void                          tras cada actualización del estado
};
export const junta = (g, ...a) => ganchos[g].flatMap((f) => f(...a) || []);
let alRefrescar = async () => {}, alPintar = () => {}, alCaducar = () => {};
export const conectar = (x) => { alRefrescar = x.refrescar; alPintar = x.pintar; alCaducar = x.caducar; };
export const refrescar = () => alRefrescar();
export const reiniciar = () => alCaducar();     // vuelve a preguntar quién eres y pinta lo que toque
export async function salir() { const d = await api("salir", "POST").catch(() => ({})); sesion.poner("-"); olvidarTodo(); olvidarRastro(); yo = null; deQuien(yo); junta("salir"); if (d.ir) location.href = d.ir; else await alCaducar(); }
export const pintar = (forzar = true) => alPintar(forzar);
// Los manejadores se apuntan en el nodo: así injertar() puede darle a un nodo que se conserva los de los datos nuevos.
const oir = (ev) => ev.currentTarget._m?.[ev.type]?.call(ev.currentTarget, ev);
// Todo el texto entra como nodo de texto: nada de lo que escriba un usuario se interpreta como HTML.
// Para un nodo ya hecho: apuntado como los de h(), injertar() también le cambia el manejador al que se conserva.
export const al = (e, tipo, f) => { (e._m ||= {})[tipo] = f; e.addEventListener(tipo, oir); };
export function h(etiqueta, props = {}, ...hijos) {
  const e = document.createElement(etiqueta);
  for (const [k, v] of Object.entries(props)) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) { (e._m ||= {})[k.slice(2)] = v; e.addEventListener(k.slice(2), oir); }
    else if (k === "value") e.value = e._v = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...hijos.flat(3).filter((x) => x != null && x !== false));
  if (etiqueta === "form") queueMicrotask(() => e.isConnected && recordar(e));       // ya en la página y con sus valores puestos
  return e;
}
// Refresco fino: deja en «padre» lo que se ha vuelto a pintar tocando solo lo que ha cambiado. Lo demás son los mismos nodos, así que no
// se cierran menús ni se pierde el foco, lo escrito, la selección, el sitio ni las imágenes ya cargadas.
// Cada nodo se empareja con el que tenga su clave: «data-id», «data-k» o «id». Un botón es lo que dice: nunca pasa a hacer otra cosa.
// Una vista no puede contar con que el nodo que acaba de crear sea el que está en la página: en un manejador, ev.currentTarget.
// «data-entero» marca lo que no se puede mezclar (un dibujo con sus propios manejadores): se cambia entero, y solo si cambia su valor.
function clave(n) {
  if (n.nodeType !== 1) return n.nodeName;
  const t = n.tagName, k = n.dataset.id || n.dataset.k || n.id;
  if (k) return t + "#" + k;
  const mas = t === "BUTTON" || t === "A" ? n.getAttribute("aria-label") || n.textContent : t === "INPUT" ? n.type + " " + n.name : t === "TR" ? n.cells[0]?.textContent + " " + n.cells[1]?.textContent : "";
  return t + "." + (n.classList[0] || "") + ":" + mas;
}
export function injertar(padre, hijos) {
  const nuevos = [...hijos], libres = new Map(), pareja = new Map();
  for (const v of padre.childNodes) { const k = clave(v); if (!libres.has(k)) libres.set(k, []); libres.get(k).push(v); }
  // Primero los idénticos: si entra una fila o un aviso delante de otros parecidos, cada cual conserva el suyo.
  for (const n of nuevos) { const l = libres.get(clave(n)), i = l ? l.findIndex((v) => v.isEqualNode(n)) : -1; if (i >= 0) pareja.set(n, l.splice(i, 1)[0]); }
  for (const n of nuevos) if (!pareja.has(n)) { const v = libres.get(clave(n))?.shift(); if (v) pareja.set(n, v); }
  for (const l of libres.values()) for (const v of l) if (v.dataset?.propio === undefined) v.remove();      // «data-propio»: lo ha puesto la página, no la vista
  let sitio = padre.firstChild;
  for (const n of nuevos) {
    const v = pareja.get(n) || n;
    if (v === sitio) sitio = sitio.nextSibling; else padre.insertBefore(v, sitio);
    if (v !== n) igualar(v, n);
  }
}
function igualar(v, n) {
  if (v.nodeType !== 1) { if (v.nodeValue !== n.nodeValue) v.nodeValue = n.nodeValue; return; }
  if ("entero" in n.dataset) { if (v.dataset.entero !== n.dataset.entero) v.replaceWith(n); return; }
  const abre = v.tagName === "DETAILS";           // abierto o cerrado lo decide quien lo mira
  for (const { name } of [...v.attributes]) if (!n.hasAttribute(name) && !(abre && name === "open")) v.removeAttribute(name);
  for (const { name, value } of n.attributes) if (v.getAttribute(name) !== value && !(abre && name === "open")) {
    if (name === "style") v.style.cssText = n.style.cssText; else v.setAttribute(name, value);       // la CSP no deja escribir style=""
  }
  for (const t of Object.keys(n._m || {})) v.addEventListener(t, oir);
  v._m = n._m;
  if (v.tagName !== "TEXTAREA") injertar(v, n.childNodes);
  if (v.type === "checkbox" || v.type === "radio") { v.checked = n.checked; v.indeterminate = n.indeterminate; }
  else if (v.tagName === "SELECT") { if (v.value !== n.value) v.value = n.value; }
  else if ((v.tagName === "INPUT" && v.type !== "file") || v.tagName === "TEXTAREA") {
    // Lo que se está escribiendo se respeta mientras los datos no cambien.
    const antes = String(v._v ?? v.defaultValue), ahora = String(n._v ?? n.defaultValue);
    if (antes !== ahora && v.value !== ahora) v.value = ahora;
    v._v = n._v;
  }
}
// Avisos. Van en la capa de arriba, sobre la pantalla completa, y dentro del diálogo abierto si lo hay: fuera de él, o de lo que esté a pantalla completa, no se podrían pulsar.
function alFrente() {
  if (!avisos) return;
  const donde = [...document.querySelectorAll("dialog[open]")].at(-1) || document.body;
  if (avisos.parentNode !== donde) donde.append(avisos);
  if (!avisos.showPopover) return;
  if (avisos.matches(":popover-open")) avisos.hidePopover();
  if (avisos.childElementCount) avisos.showPopover();
}
document.addEventListener("fullscreenchange", alFrente);
// Los avisos de esta sesión, para releerlos: [hora, texto, error]. Aguantan una recarga de la pestaña y se borran al salir.
let guardados = null;
const quienAvisa = () => yo.usuario + (yo.suplente ? " (suplente)" : "");
export function avisados() {
  if (!yo) return [];
  if (!guardados) try { guardados = JSON.parse(sessionStorage.getItem("avisos")); } catch { /* sin almacenamiento, solo en memoria */ }
  if (guardados?.de !== quienAvisa() || !Array.isArray(guardados.l)) guardados = { de: quienAvisa(), l: [] };
  return guardados.l;
}
function apuntar(texto, mal) {
  if (!yo) return;
  const l = avisados(), ahora = Date.now(), i = l.findIndex((x) => x[1] === texto && x[2] === mal && (mal || ahora - x[0] < 5000));
  if (i >= 0) l.splice(i, 1);               // el mismo dos veces no ocupa dos sitios
  l.unshift([ahora, texto, mal]); l.length = Math.min(l.length, 50);
  try { sessionStorage.setItem("avisos", JSON.stringify(guardados)); } catch { /* se queda en memoria */ }
}
const olvidarAvisos = () => { guardados = null; try { sessionStorage.removeItem("avisos"); } catch { /* nada guardado */ } };
export function olvidarRastro() { olvidarAvisos(); junta("olvidar"); }
export function avisar(texto, mal = false) {
  const quitar = () => { e.remove(); alFrente(); }, e = h("div", { class: mal ? "mal" : null, role: mal ? "alert" : null }, h("span", {}, texto), mal && h("button", { type: "button", "aria-label": "Cerrar el aviso", title: "Cerrar", onclick: quitar }, icono("cierra")));
  apuntar(texto, mal);
  if (mal) {                                // un error se queda hasta que se cierra; el mismo dos veces no ocupa dos sitios
    const l = [...avisos.querySelectorAll(".mal")]; for (const x of l) if (x.textContent === texto) x.remove();
    [...avisos.querySelectorAll(".mal")].slice(0, -2).forEach((x) => x.remove());
  } else setTimeout(quitar, 4500);
  alFrente(); avisos.append(e); alFrente();
}
export const verAvisos = () => {
  avisos.querySelectorAll(".mal").forEach((x) => x.remove());
  const linea = ([cuando, texto, mal]) => h("p", { class: mal ? "nota mal" : "nota" }, h("strong", {}, new Date(cuando).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" })), " ", texto);
  const d = dialogo("Últimos avisos", h("div", { class: "previa" }, avisados().map(linea)), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
};
// Señal de la sesión que abrió esta página. Otra web servida desde la misma máquina puede plantar una galleta, pero no llega aquí: ver ficha_de en web.py.
export const sesion = { get ver() { try { return localStorage.getItem("marca") || ""; } catch { return ""; } }, poner(x) { try { localStorage.setItem("marca", x); } catch { /* sin almacenamiento, no se comprueba */ } },
  get quien() { try { return localStorage.getItem("quien"); } catch { return null; } }, recordar(x) { try { localStorage.setItem("quien", x); } catch { /* se preguntará */ } } };
// Se pone aquí, y no en cada petición, para que también la lleven las subidas y descargas que cada parte hace por su cuenta.
const pedirWeb = window.fetch.bind(window), enviarWeb = XMLHttpRequest.prototype.send;
window.fetch = (ruta, o = {}) => pedirWeb(ruta, sesion.ver && typeof ruta === "string" && ruta.startsWith("/api/") ? { ...o, headers: { ...o.headers, "X-Pupitre-Sesion": sesion.ver } } : o);
XMLHttpRequest.prototype.send = function (cuerpo) { if (sesion.ver) this.setRequestHeader("X-Pupitre-Sesion", sesion.ver); return enviarWeb.call(this, cuerpo); };
export async function api(ruta, metodo = "GET", cuerpo) {
  let r;
  try {
    r = await fetch("/api/" + ruta, { method: metodo, headers: metodo === "GET" ? {} : { "Content-Type": "application/json" }, body: metodo === "POST" ? JSON.stringify(cuerpo || {}) : undefined });
  } catch { throw Object.assign(new Error("No hay conexión con el portal."), { red: true }); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    contestado();
    if ((r.status === 401 || d.pendiente) && yo) { olvidarRastro(); yo = null; deQuien(yo); alCaducar(); }
    const texto = d.error || "No se ha podido completar.";
    if (r.status >= 500) apuntar(texto, true);      // un fallo del servidor trae su número: que no se pierda aunque salga dentro de un diálogo
    throw Object.assign(new Error(texto), { estado: r.status });
  }
  if (d.marca) sesion.poner(d.marca);
  return d;
}
export async function intentar(f, bien) {
  try { const d = await f(); if (bien) avisar(bien); await refrescar(); return d; } catch (e) { avisar(e.message, true); }
}
// Para lo que solo lee y después abre algo. No refresca el estado, que es otro viaje; si tarda, dice que va en camino, y si mientras
// tanto se ha cambiado de página o se ha abierto otro diálogo no devuelve nada: lo que llega tarde no se pone encima.
let leyendo = 0, momento = null;
export async function consultar(f) {
  const donde = location.hash, habia = new Set(document.querySelectorAll("dialog[open]"));
  leyendo++;
  const reloj = setTimeout(() => {          // no se apunta en «Últimos avisos» ni se lleva el foco
    if (momento?.isConnected) return;
    momento = h("div", {}, h("span", {}, "Un momento…")); alFrente(); avisos.append(momento); alFrente();
  }, 500);
  try {
    const d = await f();
    return location.hash === donde && [...document.querySelectorAll("dialog[open]")].every((x) => habia.has(x)) ? d : undefined;
  } catch (e) { avisar(e.message, true); } finally {
    clearTimeout(reloj);
    if (!--leyendo && momento) { momento.remove(); momento = null; alFrente(); }
  }
}
export const nombreGrupo = (g) => datos.categorias.length > 1 ? `${g.nombre} (${datos.categorias.find((c) => c.id === g.categoria)?.nombre || g.categoria})` : g.nombre;
export const gb = (mib) => mib && mib < 1024 && Number.isInteger(mib) ? mib + " MB" : (mib / 1024).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB";
// El nombre y el logotipo del centro, si administración los ha puesto. Se ven también sin haber entrado.
export let centro = {};
export async function cargarCentro() { centro = await api("centro").catch(() => ({})); }
export const pestana = (t) => `${t} · ${centro.nombre || "Pupitre"}`;
export const logo = () => !centro.nombre ? h("div", { class: "logo" }, marca(), "Pupitre")
  : h("div", { class: "logo centro" }, centro.logo ? h("img", { class: "logo-centro", src: `/api/centro/logo?v=${centro.logo}`, alt: centro.nombre }) : marca(), h("span", {}, h("strong", {}, centro.nombre), h("small", {}, "Pupitre")));

// Páginas fuera del portal: entrada, primer acceso, contraseña nueva…
export const puerta = (titulo, texto, f, mas) => { document.title = pestana(titulo); app.replaceChildren(h("div", { class: "puerta" }, h("div", { class: "arte" }, portada("pupitre-entrada", 0)), h("main", { class: "dentro" }, h("div", { class: "caja" }, logo(), h("h1", {}, titulo), texto && h("p", { class: "tenue" }, texto), f, mas || "")))); f.querySelector("input")?.focus(); };
let politica = "";
export const ponerPolitica = (x) => { politica = x || ""; };
export const nuevaClave = () => ({ type: "password", minlength: 10, autocomplete: "new-password", ayuda: politica || "Al menos 10 caracteres." });
export function repetida(d, a, b) { if (d[a] !== d[b]) throw new Error("Las dos contraseñas no coinciden."); }

// Formularios: campo = [nombre, etiqueta, props o lista de opciones]
export function campo([nombre, etiqueta, p = {}]) {
  if (p.type === "checkbox") {
    const c = h("input", { name: nombre, type: "checkbox", checked: p.checked, "data-sin-borrador": p.sinBorrador, "aria-describedby": p.ayuda ? `c-${nombre}-a` : null }), l = h("label", { class: "casilla" }, c, etiqueta);
    return p.ayuda ? h("div", {}, l, h("div", { class: "tenue", id: `c-${nombre}-a` }, p.ayuda)) : l;
  }
  const id = "c-" + nombre;
  const marcas = { "data-secreto": p.secreto, "data-sin-borrador": p.sinBorrador };     // lo que el borrador no guarda nunca
  const control = p.opciones ? h("select", { id, name: nombre, ...marcas, "aria-describedby": p.ayuda ? id + "-a" : null }, p.opciones.map(([v, t]) => h("option", { value: v, selected: v === p.value }, t)))
    : p.filas ? h("textarea", { id, name: nombre, rows: p.filas, placeholder: p.placeholder, required: true, ...marcas })
      : h("input", { id, name: nombre, required: true, ...p, ayuda: null, secreto: null, sinBorrador: null, ...marcas, "aria-describedby": p.ayuda ? id + "-a" : null });
  return h("div", {}, h("label", { for: id }, etiqueta), control, p.ayuda && h("div", { class: "tenue", id: id + "-a" }, p.ayuda));
}
export function formulario(campos, boton, enviar, extra) {
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), b = h("button", { type: "submit" }, boton);
  const f = h("form", { onsubmit: async (ev) => {
    ev.preventDefault(); b.disabled = true; error.hidden = true;
    const d = Object.fromEntries(new FormData(f));
    f.querySelectorAll("input[type=checkbox][name]").forEach((x) => { d[x.name] = x.checked; });
    try { await enviar(d); enviado(f); } catch (e) { fallido(f, e); error.textContent = e.message; error.hidden = false; }
    b.disabled = false;
  } }, campos.map((c) => Array.isArray(c[0]) ? h("div", { class: "dos" }, c.map(campo)) : campo(c)), error, extra ? h("div", { class: "fila pie" }, extra, b) : b);
  return f;
}
// Dónde está el foco, para volver ahí aunque lo que había se haya pintado de nuevo: su clave o, si no tiene, lo que dice, de quién es y cuál de los iguales.
const PULSABLES = "button, a[href], input, select, textarea, summary";
const dice = (e) => [e.tagName, e.closest("[data-k]")?.dataset.k || "", e.getAttribute("aria-label") || e.getAttribute("href") || e.name || e.id || e.textContent, e.closest("article, tr, li, section")?.querySelector("h2, h3, strong")?.textContent || ""].join("|");
export function senas(e) {
  if (!e || !app?.contains(e) || !e.matches(PULSABLES + ", [data-k]")) return null;
  const que = dice(e), iguales = [...app.querySelectorAll(PULSABLES + ", [data-k]")].filter((x) => dice(x) === que);
  return { e, que, n: iguales.indexOf(e) };
}
export function volver(s) {
  if (!s || document.activeElement && document.activeElement !== document.body && document.activeElement.checkVisibility()) return;
  const e = s.e.isConnected ? s.e : [...app.querySelectorAll(PULSABLES + ", [data-k]")].filter((x) => dice(x) === s.que)[s.n];
  // Si el diálogo ha llevado a otra pantalla, quien lo abrió ya no existe: se empieza por el contenido.
  (e || app.querySelector("#contenido"))?.focus({ preventScroll: true });
}
export function dialogo(titulo, ...contenido) {
  // Al cerrarse, el foco vuelve a quien lo abrió; lo elegido en un menú ya no se ve, así que vuelve al menú.
  // Si el servidor tarda y se pulsa dos veces, llegan dos iguales: el segundo sustituye al primero.
  const antes = [...document.querySelectorAll("dialog[open]:not([data-fijo])")].find((x) => x.getAttribute("aria-label") === titulo);
  const de = document.activeElement, abre = antes ? antes.abre : senas(de?.closest?.("details.menu")?.querySelector("summary") || de);
  const d = cuidar(h("dialog", { "aria-label": titulo }, h("h2", {}, titulo), ...contenido), () => setTimeout(() => volver(abre)));
  antes?.close();
  d.abre = abre; document.body.append(d); d.showModal(); alFrente(); return d;
}
// Escape no tira lo escrito sin preguntar. Se quita además el cierre propio del navegador, porque con un segundo Escape no deja impedirlo.
export function cuidar(d, alCerrar) {
  let escrito = false, preguntando = false;
  const pregunta = () => {
    if (preguntando || "fijo" in d.dataset) return;
    preguntando = true;
    const x = dialogo("¿Descartar lo que has escrito?", h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => x.close() }, "Seguir escribiendo"), h("button", { class: "peligro", onclick: () => { descartar(d); x.close(); d.close(); } }, "Descartar")));
    x.addEventListener("close", () => { preguntando = false; });
  };
  const tecla = (ev) => {
    if (ev.key !== "Escape" || ev.isComposing || !(escrito || "fijo" in d.dataset) || [...document.querySelectorAll("dialog[open]")].at(-1) !== d) return;
    ev.preventDefault(); pregunta();
  };
  d.addEventListener("input", (ev) => { if (ev.target.type !== "radio") { escrito = true; d.setAttribute("closedby", "none"); } });      // cambiar de pestaña no es escribir
  d.addEventListener("cancel", (ev) => { if (ev.target === d && (escrito || "fijo" in d.dataset)) { ev.preventDefault(); pregunta(); } });
  d.addEventListener("close", (ev) => {
    if (ev.target !== d) return;
    if ("fijo" in d.dataset && d.isConnected) return d.showModal();
    document.removeEventListener("keydown", tecla); alFrente(); d.remove(); alCerrar();
  });
  document.addEventListener("keydown", tecla); return d;
}
// Lo que enseña no se puede volver a ver: solo se cierra con su botón, y aguanta aunque caduque la sesión.
export function dialogoFijo(boton, titulo, ...contenido) {
  const cerrar = () => { delete d.dataset.fijo; d.close(); }, pie = contenido.at(-1);
  pie.append(h("button", { onclick: cerrar }, boton));
  const d = dialogo(titulo, ...contenido); d.dataset.fijo = ""; d.setAttribute("closedby", "none"); return d;
}
export function quitarDialogos() { for (const d of document.querySelectorAll("dialog:not([data-fijo])")) d.close(); }
export function pedir(titulo, texto, campos, boton, enviar) {
  const f = formulario(campos, boton, async (v) => { await enviar(v); d.close(); refrescar(); }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"));
  const d = dialogo(titulo, texto && h("p", { class: "tenue" }, texto), f);
}
export function confirmar(titulo, texto, boton, hacer) {
  const d = dialogo(titulo, h("p", {}, texto), h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"),
    h("button", { class: "fuerte", onclick: async () => { d.close(); await hacer(); } }, boton)));
}
// fallos: lo que no ha salido bien al crearlas, una frase por persona
export function credenciales(personas, fallos = []) {
  const nuevas = personas.filter((p) => p.clave), mal = fallos.length > 0 && h("div", { class: "nota mal" }, h("strong", {}, "No se ha podido completar todo:"), h("ul", {}, fallos.map((x) => h("li", {}, x))));
  if (!nuevas.length) return mal ? dialogo("Clase a medias", mal, h("div", { class: "fila pie" }, h("button", { onclick: (ev) => ev.target.closest("dialog").close() }, "Entendido"))) : avisar("Todas esas personas ya tenían cuenta. No se han cambiado sus contraseñas.");
  dialogoFijo("Ya las he guardado", nuevas.length > 1 ? "Cuentas creadas" : "Contraseña temporal",
    h("p", {}, "Guárdalas ahora: no se vuelven a mostrar. Cada persona la cambiará al entrar por primera vez en ", h("strong", {}, location.host), "."), mal,
    h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, ["Nombre", "Usuario", "Contraseña"].map((t) => h("th", {}, t)))),
      h("tbody", {}, nuevas.map((p) => h("tr", {}, h("td", {}, p.nombre), h("td", {}, h("code", {}, p.usuario)), h("td", {}, h("code", {}, p.clave))))))),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => window.print() }, "Imprimir"),
      h("button", { class: "suave", onclick: () => descargar("claves.csv", csv([["usuario", "nombre", "grupo", "clave temporal"], ...nuevas.map((p) => [p.usuario, p.nombre, p.grupo || "", p.clave])])) }, "Descargar CSV")));
}
// Con la marca que Excel necesita para las tildes. Lo que parece una fórmula sale como texto.
export const csv = (filas) => "\ufeff" + filas.map((f) => f.map((x) => `"${String(x ?? "").replace(/^[=+\-@\t\r\n]/, "'$&").replaceAll('"', '""')}"`).join(";")).join("\r\n") + "\r\n";

// Memoria, procesadores y red: lo mismo al crear uno, al preparar una clase y al editar.
export const esMinima = (plantilla) => !!datos.plantillas?.find((p) => p.id === plantilla)?.minima;
// Solo las plantillas mínimas admiten menos de 1 GB.
export const rams = (plantilla) => esMinima(plantilla) ? [256, 384, 512, 768, ...datos.rams] : datos.rams;
export const equipo = (v = {}) => [[["ram", "Memoria", { opciones: rams(v.plantilla).map((r) => [String(r), gb(r)]), value: String(v.ram || (esMinima(v.plantilla) ? 512 : 2048)) }], ["cpu", "Procesadores", { opciones: datos.cpus.map((c) => [String(c), String(c)]), value: String(v.cpu || 2) }]],
  ["red", "Red", { opciones: [["internet", "Con internet, sin acceso a tu red local"], ["aislada", "Sin red"]], value: v.red || "internet" }]];
export const numeros = (d) => ({ ...d, ram: +d.ram, cpu: +d.cpu });

// Piezas visuales
export const oculto = (t) => h("span", { class: "oculto" }, t);       // solo para quien usa un lector de pantalla
export const cinta = (t, sub) => h("header", { class: "cinta" }, h("h1", {}, t), adorno(), h("p", {}, sub), junta("titulo"));
export const boton = (ico, texto, clase, onclick, mas = {}) => h("button", { class: clase, onclick, ...mas }, icono(ico), texto);
export const redondo = (i, texto, onclick) => h("button", { class: "redondo", "aria-label": texto, title: texto, onclick }, icono(i));
export const cuando = (x) => x ? new Date(x * 1000).toLocaleString("es-ES", { dateStyle: "short", timeStyle: "short" }) : "Nunca";
export const iniciales = (n) => n.split(" ").slice(0, 2).map((x) => [...x][0]).join("").toUpperCase();
// Por qué se paró un escritorio y cuándo. Si el aviso ya lo dice con las mismas palabras, sobra.
export const porQue = (p) => p ? `${p.texto} (${cuando(p.cuando)})` : "";
export const avisoAparte = (e) => e.aviso === e.motivo_parada?.texto ? "" : e.aviso;
// Horas que se guarda lo eliminado en una categoría (0: nada) y cómo se dice.
export const guarda = (categoria) => datos?.papelera?.categorias?.[categoria] ?? datos?.papelera?.horas ?? 0;
export function plazo(horas) {
  const n = (x, uno, muchos) => `${x} ${x === 1 ? uno : muchos}`;
  return horas % 24 ? n(horas, "hora", "horas") : horas === 8760 ? "1 año" : horas % 730 === 0 || horas % 720 === 0 ? n(Math.round(horas / 730), "mes", "meses") : horas % 168 === 0 ? n(horas / 168, "semana", "semanas") : n(horas / 24, "día", "días");
}
export const llano = (t) => t.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
export function menuDe(clave, l) {
  l = l.filter(Boolean);
  return l.length > 0 && h("details", { class: "menu", "data-k": "m" + clave }, h("summary", { class: "redondo", "aria-label": "Más opciones", title: "Más opciones" }, icono("menu")),
    h("div", {}, l.map(([t, f, mal]) => h("button", { class: mal ? "mal" : null, onclick: (ev) => { const m = ev.currentTarget.closest("details"); m.open = false; m.querySelector("summary").focus(); f(); } }, t))));
}
export const vacio = (titulo, texto, ...mas) => h("div", { class: "caja vacio" }, h("h2", {}, titulo), h("p", { class: "tenue" }, texto), ...mas);
// Tabla sencilla: cabeceras y filas de celdas (texto o nodos).
export const cuadro = (cabeceras, filas) => h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, cabeceras.map((t) => h("th", {}, t || oculto("Acciones"))))), h("tbody", {}, filas.map((f) => h("tr", {}, f.map((c) => c instanceof HTMLTableCellElement ? c : h("td", {}, c)))))));
export function descargar(nombre, contenido, tipo = "text/csv;charset=utf-8") {
  const url = URL.createObjectURL(contenido instanceof Blob ? contenido : new Blob([contenido], { type: tipo })), a = h("a", { href: url, download: nombre });
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 10000);
}
// Elegir con quién se comparte. Devuelve por «guardar» la lista [{con, valor}] que espera permisos.compartir().
export function compartir(titulo, actual, guardar) {
  const tiene = (con, valor = "") => actual.some((x) => x.con === con && x.valor === String(valor)), marcas = [];
  const casilla = (con, valor, texto) => { const i = h("input", { type: "checkbox", checked: tiene(con, valor) }); marcas.push([i, con, String(valor)]); return h("label", { class: "casilla" }, i, texto); };
  const grupos = [...new Map([...datos.personas.filter((p) => p.grupo).map((p) => ({ clave: p.categoria + "/" + p.grupo, nombre: p.grupo, categoria: p.categoria })), ...datos.grupos].map((g) => [g.clave, g])).values()];
  const apartado = (t, l) => l.length > 0 && h("fieldset", {}, h("legend", {}, t), l), error = h("p", { class: "nota mal", role: "alert", hidden: true });
  const caja = h("div", { class: "comparte" },
    yo.rol === "admin" && casilla("todos", "", "Todo el mundo"), yo.rol === "admin" && apartado("Por tipo de cuenta", ["gestor", "docente", "alumno"].map((r) => casilla("rol", r, ROL[r]))),
    apartado("Categorías", datos.categorias.map((c) => casilla("categoria", c.id, c.nombre))), apartado("Grupos", grupos.map((g) => casilla("grupo", g.clave, nombreGrupo(g)))),
    apartado("Personas", datos.personas.filter((p) => p.id !== yo.id).map((p) => casilla("persona", p.id, `${p.nombre} (${p.usuario})`))));
  const d = dialogo(titulo, caja, error,
  h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { onclick: async (ev) => {
    ev.target.disabled = true;
    const ocultas = actual.filter((x) => !marcas.some(([, c, v]) => c === x.con && v === x.valor));   // lo que esta persona no ve, se conserva
    try { await guardar([...marcas.filter(([i]) => i.checked).map(([, con, valor]) => ({ con, valor })), ...ocultas]); enviado(caja); d.close(); refrescar(); } catch (e) { error.textContent = e.message; error.hidden = false; ev.target.disabled = false; }
  } }, "Guardar")));
  recordar(caja);
}
