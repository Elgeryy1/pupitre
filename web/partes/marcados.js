// Marcar varios escritorios de la lista y hacer lo mismo con todos de una vez.
import { api, app, avisar, boton, confirmar, datos, dialogo, ganchos, gb, guarda, h, intentar, pedir, pintar, plazo } from "../nucleo.js";

const TOPE = 100, marcados = new Set();
export let marcando = false;
const cuantos = (n) => `${n} ${n === 1 ? "escritorio" : "escritorios"}`;
const lista = () => datos.escritorios.filter((e) => marcados.has(e.id));
function salir(foco) { marcando = false; marcados.clear(); if (datos) pintar(); if (foco) app.querySelector("[data-k=marcar]")?.focus(); }
ganchos.salir.push(() => { marcando = false; marcados.clear(); });
document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && marcando && !ev.target.closest("dialog, input[type=search]") && !document.querySelector("dialog[open], details.menu[open]")) salir(true); });

function marcar(ids, si) {
  const caben = TOPE - marcados.size;
  for (const id of si ? ids.filter((i) => !marcados.has(i)).slice(0, caben) : ids) si ? marcados.add(id) : marcados.delete(id);
  if (si && ids.some((i) => !marcados.has(i))) avisar(`Se pueden marcar ${TOPE} escritorios como mucho.`, true);
  pintar();
}
export const marcado = (e) => marcando && marcados.has(e.id);
export const casilla = (e) => marcando && h("label", { class: "marca-de" }, h("input", { type: "checkbox", "data-k": "x" + e.id, checked: marcados.has(e.id), "aria-label": `Marcar ${e.nombre} de ${e.dueno_nombre}`, onchange: (ev) => marcar([e.id], ev.target.checked) }));
export const botonMarcar = () => h("button", { class: "suave", "aria-pressed": String(marcando), "data-k": "marcar", onclick: () => { if (marcando) return salir(true); marcando = true; pintar(); } }, marcando ? "Dejar de marcar" : "Marcar varios");

const HECHO = { encender: ["iniciando", "iniciando"], apagar: ["parando", "parando"], editar: ["cambiado", "cambiados"], borrar: ["eliminado", "eliminados"] };
async function ordenar(orden, mas) {
  const r = await api("grupo", "POST", { accion: "marcados", orden, ids: [...marcados], ...mas });
  avisar(r.hechos ? `${cuantos(r.hechos)} ${HECHO[orden][r.hechos > 1 ? 1 : 0]}.` : r.fallos.length ? "No se ha cambiado ninguno." : "No había nada que hacer.");
  // Lo que ha fallado se queda a la vista hasta que se cierra: puede ser una lista larga.
  if (r.fallos.length) setTimeout(() => { const d = dialogo(`No se ha podido con ${cuantos(r.fallos.length)}`, h("ul", { class: "fallos" }, r.fallos.map((x) => h("li", {}, x))), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Entendido"))); }, 50);
}
const hacer = (orden) => intentar(() => ordenar(orden));

function editar() {
  const igual = ["", "No cambiar"];
  pedir(`Editar ${cuantos(marcados.size)}`, "Solo se cambia lo que elijas. Para cambiar el equipo, el escritorio tiene que estar parado.",
    [["ram", "Memoria", { opciones: [igual, ...datos.rams.map((r) => [String(r), gb(r)])] }], ["cpu", "Procesadores", { opciones: [igual, ...datos.cpus.map((c) => [String(c), String(c)])] }],
      ["red", "Red", { opciones: [igual, ["internet", "Con internet, sin acceso a tu red local"], ["aislada", "Sin red"]] }]],
    "Cambiar", async (v) => {
      const x = Object.fromEntries(Object.entries(v).filter(([, y]) => y).map(([k, y]) => [k, k === "red" ? y : +y]));
      if (!Object.keys(x).length) throw new Error("Elige qué cambiar.");
      await ordenar("editar", x);
    });
}
function borrar() {
  const es = lista(), guardados = es.filter((e) => guarda(e.categoria)), n = es.length, k = guardados.length, horas = new Set(guardados.map((e) => guarda(e.categoria)));
  const durante = horas.size === 1 ? ` durante ${plazo([...horas][0])}` : "";
  const que = !k ? "Se borran para siempre con todos sus archivos." : k === n ? `Van a la papelera con todos sus archivos. Se pueden recuperar${durante}.` : `${k} ${k > 1 ? "van" : "va"} a la papelera y se ${k > 1 ? "pueden" : "puede"} recuperar${durante}. El resto se borra para siempre, con todos sus archivos.`;
  confirmar(`Eliminar ${cuantos(n)}`, `Vas a eliminar ${cuantos(n)}. ${que}`, `Eliminar ${n}`, () => hacer("borrar"));
}
const parar = () => confirmar(`Parar ${cuantos(marcados.size)}`, "Los archivos guardados se conservan.", "Parar", () => hacer("apagar"));

// «visibles»: los que deja el buscador y los filtros. Lo marcado que no se ve se dice, para que nadie se lleve un susto.
export function barraMarcados(visibles) {
  if (!marcando) return null;
  for (const id of marcados) if (!datos.escritorios.some((e) => e.id === id)) marcados.delete(id);
  const n = marcados.size, ids = visibles.map((e) => e.id), ocultos = [...marcados].filter((i) => !ids.includes(i)).length;
  const todos = ids.length > 0 && ids.every((i) => marcados.has(i));
  const b = (ico, texto, clase, f) => boton(ico, texto, clase, f, { disabled: !n, "data-k": "x-" + texto });
  return h("div", { class: "marcados", role: "group", "aria-label": "Escritorios marcados" },
    h("strong", { role: "status" }, `${n} ${n === 1 ? "marcado" : "marcados"}${ocultos ? ` (${ocultos} sin ver por el filtro)` : ""}`),
    h("button", { class: "suave", "data-k": "x-todos", disabled: !ids.length, onclick: () => marcar(todos ? [...marcados] : ids, !todos) }, todos ? "Quitar las marcas" : "Marcar todos"),
    h("span", { class: "hueco" }), b("iniciar", "Iniciar", "iniciar", () => hacer("encender")), b("parar", "Parar", "suave", parar), b("menu", "Editar", "suave", editar), b("papelera", "Eliminar", "peligro", borrar));
}
