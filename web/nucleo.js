import { adorno, icono, marca, portada } from "./dibujos.js";
// Piezas comunes de la interfaz. Las usan app.js y todas las partes de web/partes/.
export const app = document.getElementById("app"), avisos = document.getElementById("avisos");
export let yo = null, datos = null;         // quien ha entrado y la última respuesta de /api/estado. Solo se leen; los cambia app.js
export const fijar = (x) => { if ("yo" in x) yo = x.yo; if ("datos" in x) datos = x.datos; };
export const ROLES = ["alumno", "docente", "gestor", "admin"], ROL = { alumno: "Alumnado", docente: "Docente", gestor: "Gestión", admin: "Administración" };
export const alMenos = (rol) => !!yo && ROLES.indexOf(yo.rol) >= ROLES.indexOf(rol);

// Puntos de enganche. Cada parte añade lo suyo con push; el núcleo los recorre al pintar.
export const ganchos = {
  vistas: [],     // { id, titulo, icono, rol, seccion: "" | "Docencia" | "Gestión" | "Cuenta", orden, ver: () => nodos, al_entrar?, si?: () => ¿se enseña? }
  opciones: [],   // (e) => [[texto, hacer, peligro?]]   menú «Más opciones» de un escritorio
  abrir: [],      // (e) => [[texto, hacer]]             otras formas de abrirlo, junto a «Abrir»
  principal: [],  // (e) => [hacer]                      qué hace «Abrir» si no es ir a la consola; vacío = la consola
  chapas: [],     // (e) => nodos                        etiquetas en la tarjeta y en la tabla
  informacion: [],// (e) => nodos                        más datos en el diálogo «Información»
  campos: [],     // (para) => [campo]                   más campos en «nuevo» o «clase»; llegan a Parte.al_crear(…, datos)
  altas: [],      // () => nodos                         botones a la derecha de la barra de «Escritorios»
  encima: [],     // () => nodos                         avisos sobre cualquier vista
  api: [],        // () => nodos                         apartados en la vista «API»
  plantilla: [],  // (p) => [[texto, hacer, peligro?]]   menú de una plantilla
  persona: [],    // (p) => [[texto, hacer, peligro?]]   menú de una cuenta
  cuenta: [],     // () => nodos                         apartados de «Mi cuenta»
  puerta: [],     // async (respuesta de /api/yo) => true si ha pintado otra página en lugar de la entrada o del portal
  entrada: [],    // async () => nodos                   debajo del formulario de entrada
  datos: [],      // () => void                          tras cada actualización del estado
};
export const junta = (g, ...a) => ganchos[g].flatMap((f) => f(...a) || []);
let alRefrescar = async () => {}, alPintar = () => {}, alCaducar = () => {};
export const conectar = (x) => { alRefrescar = x.refrescar; alPintar = x.pintar; alCaducar = x.caducar; };
export const refrescar = () => alRefrescar();
export const reiniciar = () => alCaducar();     // vuelve a preguntar quién eres y pinta lo que toque
export const pintar = (forzar = true) => alPintar(forzar);
// Todo el texto entra como nodo de texto: nada de lo que escriba un usuario se interpreta como HTML.
export function h(etiqueta, props = {}, ...hijos) {
  const e = document.createElement(etiqueta);
  for (const [k, v] of Object.entries(props)) {
    if (v === false || v == null) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k === "value") e.value = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...hijos.flat(3).filter((x) => x != null && x !== false));
  return e;
}
export function avisar(texto, mal = false) {
  const e = h("div", { class: mal ? "mal" : null }, texto);
  avisos.append(e); setTimeout(() => e.remove(), mal ? 8000 : 4500);
}
// Señal de la sesión que abrió esta página. Otra web servida desde la misma máquina puede plantar una galleta, pero no llega aquí: ver ficha_de en web.py.
export const sesion = { get ver() { try { return localStorage.getItem("marca") || ""; } catch { return ""; } }, poner(x) { try { localStorage.setItem("marca", x); } catch { /* sin almacenamiento, no se comprueba */ } } };
// Se pone aquí, y no en cada petición, para que también la lleven las subidas y descargas que cada parte hace por su cuenta.
const pedirWeb = window.fetch.bind(window), enviarWeb = XMLHttpRequest.prototype.send;
window.fetch = (ruta, o = {}) => pedirWeb(ruta, sesion.ver && typeof ruta === "string" && ruta.startsWith("/api/") ? { ...o, headers: { ...o.headers, "X-Pupitre-Sesion": sesion.ver } } : o);
XMLHttpRequest.prototype.send = function (cuerpo) { if (sesion.ver) this.setRequestHeader("X-Pupitre-Sesion", sesion.ver); return enviarWeb.call(this, cuerpo); };
export async function api(ruta, metodo = "GET", cuerpo) {
  let r;
  try {
    r = await fetch("/api/" + ruta, { method: metodo, headers: metodo === "GET" ? {} : { "Content-Type": "application/json" }, body: metodo === "POST" ? JSON.stringify(cuerpo || {}) : undefined });
  } catch { throw new Error("No hay conexión con el portal."); }
  const d = await r.json().catch(() => ({}));
  if (!r.ok) {
    if ((r.status === 401 || d.pendiente) && yo) { yo = null; alCaducar(); }
    throw new Error(d.error || "No se ha podido completar.");
  }
  if (d.marca) sesion.poner(d.marca);
  return d;
}
export async function intentar(f, bien) {
  try { const d = await f(); if (bien) avisar(bien); await refrescar(); return d; } catch (e) { avisar(e.message, true); }
}
export const gb = (mib) => (mib / 1024).toLocaleString("es-ES", { maximumFractionDigits: 1 }) + " GB";
export const logo = () => h("div", { class: "logo" }, marca(), "Pupitre");

// Páginas fuera del portal: entrada, primer acceso, contraseña nueva…
export const puerta = (titulo, texto, f, mas) => { document.title = titulo + " · Pupitre"; app.replaceChildren(h("div", { class: "puerta" }, h("div", { class: "arte" }, portada("pupitre-entrada", 0)), h("div", { class: "dentro" }, h("div", { class: "caja" }, logo(), h("h1", {}, titulo), texto && h("p", { class: "tenue" }, texto), f, mas || "")))); f.querySelector("input")?.focus(); };
let politica = "";
export const ponerPolitica = (x) => { politica = x || ""; };
export const nuevaClave = () => ({ type: "password", minlength: 10, autocomplete: "new-password", ayuda: politica || "Al menos 10 caracteres." });
export function repetida(d, a, b) { if (d[a] !== d[b]) throw new Error("Las dos contraseñas no coinciden."); }

// Formularios: campo = [nombre, etiqueta, props o lista de opciones]
export function campo([nombre, etiqueta, p = {}]) {
  if (p.type === "checkbox") return h("label", { class: "casilla" }, h("input", { name: nombre, type: "checkbox", checked: p.checked }), etiqueta);
  const id = "c-" + nombre;
  const control = p.opciones ? h("select", { id, name: nombre }, p.opciones.map(([v, t]) => h("option", { value: v, selected: v === p.value }, t)))
    : p.filas ? h("textarea", { id, name: nombre, rows: p.filas, placeholder: p.placeholder, required: true })
      : h("input", { id, name: nombre, required: true, ...p, ayuda: null, "aria-describedby": p.ayuda ? id + "-a" : null });
  return h("div", {}, h("label", { for: id }, etiqueta), control, p.ayuda && h("div", { class: "tenue", id: id + "-a" }, p.ayuda));
}
export function formulario(campos, boton, enviar, extra) {
  const error = h("p", { class: "nota mal", role: "alert", hidden: true }), b = h("button", { type: "submit" }, boton);
  const f = h("form", { onsubmit: async (ev) => {
    ev.preventDefault(); b.disabled = true; error.hidden = true;
    const d = Object.fromEntries(new FormData(f));
    f.querySelectorAll("input[type=checkbox][name]").forEach((x) => { d[x.name] = x.checked; });
    try { await enviar(d); } catch (e) { error.textContent = e.message; error.hidden = false; }
    b.disabled = false;
  } }, campos.map((c) => Array.isArray(c[0]) ? h("div", { class: "dos" }, c.map(campo)) : campo(c)), error, extra ? h("div", { class: "fila pie" }, extra, b) : b);
  return f;
}
export function dialogo(titulo, ...contenido) {
  const d = h("dialog", { "aria-label": titulo, onclose: () => d.remove() }, h("h2", {}, titulo), ...contenido);
  document.body.append(d); d.showModal(); return d;
}
export function pedir(titulo, texto, campos, boton, enviar) {
  const f = formulario(campos, boton, async (v) => { await enviar(v); d.close(); refrescar(); }, h("button", { type: "button", class: "suave", onclick: () => d.close() }, "Cancelar"));
  const d = dialogo(titulo, texto && h("p", { class: "tenue" }, texto), f);
}
export function confirmar(titulo, texto, boton, hacer) {
  const d = dialogo(titulo, h("p", {}, texto), h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"),
    h("button", { class: "fuerte", onclick: async () => { d.close(); await hacer(); } }, boton)));
}
export function credenciales(personas) {
  const nuevas = personas.filter((p) => p.clave);
  if (!nuevas.length) return avisar("Todas esas personas ya tenían cuenta. No se han cambiado sus contraseñas.");
  const d = dialogo(nuevas.length > 1 ? "Cuentas creadas" : "Contraseña temporal",
    h("p", {}, "Guárdalas ahora: no se vuelven a mostrar. Cada persona la cambiará al entrar por primera vez en ", h("strong", {}, location.host), "."),
    h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, ["Nombre", "Usuario", "Contraseña"].map((t) => h("th", {}, t)))),
      h("tbody", {}, nuevas.map((p) => h("tr", {}, h("td", {}, p.nombre), h("td", {}, h("code", {}, p.usuario)), h("td", {}, h("code", {}, p.clave))))))),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => window.print() }, "Imprimir"),
      h("button", { class: "suave", onclick: () => descargar("claves.csv", csv([["usuario", "nombre", "grupo", "clave temporal"], ...nuevas.map((p) => [p.usuario, p.nombre, p.grupo || "", p.clave])])) }, "Descargar CSV"), h("button", { onclick: () => d.close() }, "Ya las he guardado")));
  d.addEventListener("cancel", (ev) => ev.preventDefault());      // Escape no las hace desaparecer sin querer
}
// Con la marca que Excel necesita para las tildes. Lo que parece una fórmula sale como texto.
export const csv = (filas) => "\ufeff" + filas.map((f) => f.map((x) => `"${String(x ?? "").replace(/^[=+\-@\t\r\n]/, "'$&").replaceAll('"', '""')}"`).join(";")).join("\r\n") + "\r\n";

// Memoria, procesadores y red: lo mismo al crear uno, al preparar una clase y al editar.
export const equipo = (v = {}) => [[["ram", "Memoria", { opciones: datos.rams.map((r) => [String(r), gb(r)]), value: String(v.ram || 2048) }], ["cpu", "Procesadores", { opciones: datos.cpus.map((c) => [String(c), String(c)]), value: String(v.cpu || 2) }]],
  ["red", "Red", { opciones: [["internet", "Con internet, sin acceso a tu red local"], ["aislada", "Sin red"]], value: v.red || "internet" }]];
export const numeros = (d) => ({ ...d, ram: +d.ram, cpu: +d.cpu });

// Piezas visuales
export const cinta = (t, sub) => h("header", { class: "cinta" }, h("h1", {}, t), adorno(), h("p", {}, sub));
export const boton = (ico, texto, clase, onclick, mas = {}) => h("button", { class: clase, onclick, ...mas }, icono(ico), texto);
export const redondo = (i, texto, onclick) => h("button", { class: "redondo", "aria-label": texto, title: texto, onclick }, icono(i));
export const cuando = (x) => x ? new Date(x * 1000).toLocaleString("es-ES", { dateStyle: "short", timeStyle: "short" }) : "Nunca";
export const iniciales = (n) => n.split(" ").slice(0, 2).map((x) => [...x][0]).join("").toUpperCase();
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
    h("div", {}, l.map(([t, f, mal]) => h("button", { class: mal ? "mal" : null, onclick: (ev) => { ev.currentTarget.closest("details").open = false; f(); } }, t))));
}
export const vacio = (titulo, texto, ...mas) => h("div", { class: "caja vacio" }, h("h2", {}, titulo), h("p", { class: "tenue" }, texto), ...mas);
// Tabla sencilla: cabeceras y filas de celdas (texto o nodos).
export const cuadro = (cabeceras, filas) => h("div", { class: "tabla" }, h("table", {}, h("thead", {}, h("tr", {}, cabeceras.map((t) => h("th", {}, t)))), h("tbody", {}, filas.map((f) => h("tr", {}, f.map((c) => c instanceof HTMLTableCellElement ? c : h("td", {}, c)))))));
export function descargar(nombre, contenido, tipo = "text/csv;charset=utf-8") {
  const url = URL.createObjectURL(contenido instanceof Blob ? contenido : new Blob([contenido], { type: tipo })), a = h("a", { href: url, download: nombre });
  document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 10000);
}
// Elegir con quién se comparte. Devuelve por «guardar» la lista [{con, valor}] que espera permisos.compartir().
export function compartir(titulo, actual, guardar) {
  const tiene = (con, valor = "") => actual.some((x) => x.con === con && x.valor === String(valor)), marcas = [];
  const casilla = (con, valor, texto) => { const i = h("input", { type: "checkbox", checked: tiene(con, valor) }); marcas.push([i, con, String(valor)]); return h("label", { class: "casilla" }, i, texto); };
  const grupos = [...new Map(datos.personas.filter((p) => p.grupo).map((p) => [p.categoria + "/" + p.grupo, p])).entries()], varias = datos.categorias.length > 1;
  const apartado = (t, l) => l.length > 0 && h("fieldset", {}, h("legend", {}, t), l), error = h("p", { class: "nota mal", role: "alert", hidden: true });
  const d = dialogo(titulo, h("div", { class: "comparte" },
    yo.rol === "admin" && casilla("todos", "", "Todo el mundo"), yo.rol === "admin" && apartado("Por tipo de cuenta", ["gestor", "docente", "alumno"].map((r) => casilla("rol", r, ROL[r]))),
    apartado("Categorías", datos.categorias.map((c) => casilla("categoria", c.id, c.nombre))), apartado("Grupos", grupos.map(([k, p]) => casilla("grupo", k, varias ? `${p.grupo} (${datos.categorias.find((c) => c.id === p.categoria)?.nombre || p.categoria})` : p.grupo))),
    apartado("Personas", datos.personas.filter((p) => p.id !== yo.id).map((p) => casilla("persona", p.id, `${p.nombre} (${p.usuario})`)))), error,
  h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, "Cancelar"), h("button", { onclick: async (ev) => {
    ev.target.disabled = true;
    const ocultas = actual.filter((x) => !marcas.some(([, c, v]) => c === x.con && v === x.valor));   // lo que esta persona no ve, se conserva
    try { await guardar([...marcas.filter(([i]) => i.checked).map(([, con, valor]) => ({ con, valor })), ...ocultas]); d.close(); refrescar(); } catch (e) { error.textContent = e.message; error.hidden = false; ev.target.disabled = false; }
  } }, "Guardar")));
}
