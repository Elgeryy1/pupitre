// El enunciado y los criterios al lado del escritorio. Se pide aparte: la consola no sabe nada de prácticas.
import { h } from "../nucleo.js";
import { icono } from "../dibujos.js";
import { practicaAlumno } from "./practica.js";

const id = new URLSearchParams(location.search).get("id") || "", barra = document.getElementById("extras"), ancha = matchMedia("(min-width:900px)");
const recuerda = { leer: () => { try { return localStorage.getItem("consola-practica"); } catch { return null; } }, poner: (v) => { try { localStorage.setItem("consola-practica", v); } catch { /* sin almacenamiento, no se recuerda */ } } };
let lista = [], pintado = "", abierto = ancha.matches && recuerda.leer() !== "no", aviso = "", espera;
const panel = h("aside", { class: "practica-pp", "aria-label": "Práctica", hidden: true }), boton = h("button", { hidden: true, "aria-expanded": "false", onclick: () => abrir(!abierto) }, icono("practicas"), "Práctica");

function abrir(si) { abierto = si; recuerda.poner(si ? "si" : "no"); pintar(true); if (!si) document.querySelector("#pantalla canvas")?.focus(); }
function pintar(forzar) {
  const ver = abierto && lista.length > 0, ahora = JSON.stringify([lista, aviso, ver]);
  if (!forzar && ahora === pintado) return;
  pintado = ahora; boton.hidden = !lista.length; boton.setAttribute("aria-expanded", String(ver)); panel.hidden = !ver; document.body.classList.toggle("con-practica", ver);
  if (!ver) return;
  const foco = document.activeElement?.dataset.k, abiertos = [...panel.querySelectorAll("details[open]")].map((d) => d.dataset.k), y = panel.scrollTop;
  panel.replaceChildren(h("div", { class: "entre" }, h("h2", {}, lista.length > 1 ? "Prácticas" : "Práctica"), h("button", { class: "suave", "data-k": "cierra", onclick: () => abrir(false) }, "Ocultar")), aviso && h("p", { class: "nota mal", role: "alert" }, aviso), ...lista.map((x) => practicaAlumno(x, comprobar)));
  for (const d of panel.querySelectorAll("details")) d.open = abiertos.includes(d.dataset.k);
  panel.scrollTop = y; if (foco) panel.querySelector(`[data-k="${CSS.escape(foco)}"]`)?.focus();
}
async function comprobar(x) {
  aviso = ""; x.comprobando = true; pintar();
  const r = await fetch(`/api/repartos/${encodeURIComponent(x.id)}/comprobar`, { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }).catch(() => null);
  if (!r?.ok) aviso = (await r?.json().catch(() => null))?.error || "No hay conexión con el portal.";
  mirar();
}
async function mirar() {
  clearTimeout(espera);
  try { const r = await fetch("/api/repartos/mios"); if (r.ok) { lista = (await r.json()).filter((x) => x.escritorio === id); pintar(); } } catch { /* la siguiente vuelta lo reintenta */ }
  espera = setTimeout(mirar, lista.some((x) => x.comprobando) ? 1000 : 10000);
}
// La barra ocupa dos filas en el móvil: el panel empieza donde acaba.
if (id && barra) {
  const arriba = barra.closest("header"); new ResizeObserver(() => panel.style.setProperty("--alto-barra", arriba.offsetHeight + "px")).observe(arriba);
  barra.append(boton); document.body.append(panel); mirar();
}
