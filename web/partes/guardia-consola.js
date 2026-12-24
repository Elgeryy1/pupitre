// La bandeja de la guardia al lado del escritorio. Se pide aparte: la consola no sabe nada de ella.
import { api, h } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { turno } from "./guardia-vista.js";

const id = new URLSearchParams(location.search).get("id") || "", barra = document.getElementById("extras"), ancha = matchMedia("(min-width:900px)");
const recuerda = { leer: () => { try { return localStorage.getItem("consola-guardia"); } catch { return null; } }, poner: (v) => { try { localStorage.setItem("consola-guardia", v); } catch { /* sin almacenamiento, no se recuerda */ } } };
let lista = [], abierto = ancha.matches && recuerda.leer() !== "no", aviso = "", vistos = null, espera;
const borradores = new Map(), letrero = h("span", {}, "Guardia"), anuncio = h("p", { class: "oculta-gd", role: "status" });
const panel = h("aside", { class: "practica-pp guardia-pp", "aria-label": "Guardia", hidden: true }), boton = h("button", { hidden: true, "aria-expanded": "false", onclick: () => abrir(!abierto) }, icono("campana"), letrero);

function abrir(si) { abierto = si; recuerda.poner(si ? "si" : "no"); pintar(); if (!si) document.querySelector("#pantalla canvas")?.focus(); }
function pintar() {
  const ver = abierto && lista.length > 0, pendientes = lista.flatMap((t) => t.estado === "curso" ? t.bandeja.filter((m) => m.resuelta == null) : []);
  boton.hidden = !lista.length; boton.setAttribute("aria-expanded", String(ver)); letrero.textContent = pendientes.length ? `Guardia (${pendientes.length})` : "Guardia";
  panel.hidden = !ver; document.body.classList.toggle("con-guardia", ver);
  if (!ver) return;
  const nuevo = h("div", {}, h("div", { class: "entre" }, h("h2", {}, "Guardia"), h("button", { class: "suave", "data-k": "cierra", onclick: () => abrir(false) }, "Ocultar")),
    aviso && h("p", { class: "nota mal", role: "alert" }, aviso), lista.map((t) => turno(t, borradores, atender)));
  // Solo si ha cambiado algo: así no se pierde el sitio donde se está escribiendo.
  if (panel.firstChild?.isEqualNode(nuevo)) return;
  const activo = document.activeElement, foco = panel.contains(activo) ? activo.dataset.k : null, cursor = foco && activo.selectionStart, y = panel.scrollTop;
  panel.replaceChildren(nuevo); panel.scrollTop = y;
  if (foco) { const e = panel.querySelector(`[data-k="${CSS.escape(foco)}"]`); e?.focus(); if (cursor != null) e?.setSelectionRange?.(cursor, cursor); }
}
async function atender(t, m, d, clave) {
  aviso = "";
  try { await api(`guardia/turnos/${t.id}/incidencias/${m.id}`, "POST", d); borradores.delete(clave); } catch (e) { aviso = e.message; }
  mirar();
}
async function mirar() {
  clearTimeout(espera);
  try {
    lista = (await api("guardia/mias")).filter((t) => t.escritorio === id && t.estado !== "terminado");
    const hay = lista.flatMap((t) => t.bandeja.map((m) => [t.id + m.id, m.asunto])), llega = vistos && hay.find(([k]) => !vistos.has(k));
    if (llega) anuncio.textContent = "Mensaje nuevo: " + llega[1];
    vistos = new Set(hay.map(([k]) => k)); pintar();
  } catch { /* la siguiente vuelta lo reintenta */ }
  espera = setTimeout(mirar, lista.length ? 4000 : 20000);
}
if (id && barra) {
  const arriba = barra.closest("header"); new ResizeObserver(() => panel.style.setProperty("--alto-barra", arriba.offsetHeight + "px")).observe(arriba);
  barra.append(boton); document.body.append(panel, anuncio); mirar();
}
