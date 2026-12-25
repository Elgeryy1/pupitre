// Buscar y mandar órdenes con el teclado: Ctrl+K o el botón de la lupa. Solo enseña lo que ya llega a esta persona
// y hace lo mismo que los botones. Aquí no hay nada que borre.
import { ESTADOS, QUIETO, VIVO, abrir, hacer, verEn } from "../app.js";
import { icono } from "../dibujos.js";
import { alMenos, app, datos, ganchos, h, llano, yo } from "../nucleo.js";
import { mias, traer } from "./manual.js";
import { buscar } from "./manual-busca.js";
import { verPersona } from "./personas.js";

const TOPE = 8;                    // por apartado: con más, se escribe algo más
let abierto = null;                // { d, repintar }

const vistas = () => ganchos.vistas.filter((v) => alMenos(v.rol) && (!v.si || v.si()));
const ir = (hash) => () => { location.hash = hash; };
// Todas las palabras, en cualquier orden, sin tildes ni mayúsculas. Delante, lo que empieza igual.
function casan(l, q) {
  const t = llano(q.trim()), palabras = t.split(/\s+/);
  if (!t) return l;
  return l.map((o) => [o, llano(`${o.titulo} ${o.detalle || ""}`)]).filter(([, x]) => palabras.every((p) => x.includes(p)))
    .sort((a, b) => b[1].startsWith(t) - a[1].startsWith(t)).map(([o]) => o);
}
function deEscritorio(e) {
  const de = e.dueno === yo.id ? "" : ` · ${e.dueno_nombre}`, detalle = `${ESTADOS[e.estado][0]}${de}${e.grupo && de ? " · " + e.grupo : ""}`;
  const una = (verbo, hazlo, no) => ({ titulo: `${verbo} ${e.nombre}`, detalle: no || detalle, hacer: no ? null : hazlo, clave: `${verbo}${e.id}` });
  const iniciar = () => hacer(e, "encender"), parar = () => hacer(e, "apagar");
  if (e.no_abre) return [una("Abrir", null, `${e.no_abre}${de}`)];
  if (QUIETO.includes(e.estado)) return [una("Iniciar", iniciar)];
  if (e.estado === "listo") return [una("Abrir", () => abrir(e)), una("Parar", parar)];
  if (e.estado === "arrancando") return [una("Parar", parar), una("Abrir", null, `Aún está arrancando${de}`)];
  return [una("Abrir", null, detalle)];
}
function apartados(q) {
  const secciones = vistas().map((v) => ({ titulo: v.titulo, detalle: v.seccion, hacer: ir(v.id), clave: "v" + v.id }));
  const escritorios = [...datos.escritorios].sort((a, b) => (b.dueno === yo.id) - (a.dueno === yo.id) || VIVO.includes(b.estado) - VIVO.includes(a.estado));
  const hay = (id) => vistas().some((v) => v.id === id);
  const l = [["Secciones", casan(secciones, q)]];
  l.unshift(["Escritorios", casan([...escritorios.flatMap(deEscritorio), ...escritorios.map((e) => ({ titulo: `Ver ${e.nombre} en la lista`, detalle: e.dueno === yo.id ? "" : e.dueno_nombre, hacer: () => verEn(e.nombre), clave: "l" + e.id }))].filter((o) => q.trim() || !o.clave.startsWith("l")), q)]);
  if (q.trim()) {
    if (hay("personas")) l.push(["Personas", casan((datos.personas || []).map((p) => ({ titulo: p.nombre, detalle: [p.usuario, p.grupo].filter(Boolean).join(" · "), hacer: () => verPersona(p), clave: "p" + p.id })), q)]);
    if (hay("despliegues")) l.push(["Despliegues", casan((datos.despliegues || []).map((d) => ({ titulo: d.nombre, detalle: d.detalle, hacer: ir("despliegues/" + d.id), clave: "d" + d.id })), q)]);
    l.push(["Ayuda", paginas() ? buscar(paginas(), q).map((p) => ({ titulo: p.titulo, detalle: "Página de ayuda", hacer: ir("ayuda/" + p.id), clave: "a" + p.id })) : []]);
  }
  return l.filter(([, x]) => x.length);
}
const paginas = () => { try { return mias(); } catch { return null; } };     // hasta que llega la ayuda no hay páginas

function mostrar() {
  if (abierto?.d.open || !yo || yo.cambiar || !datos || document.querySelector("dialog[open]")) return;
  const volver = document.activeElement?.closest?.("[data-k]")?.dataset.k;
  let opciones = [], activa = 0, firma = "";
  const caja = h("input", { type: "text", role: "combobox", "aria-expanded": "true", "aria-controls": "ordenes-lista", "aria-autocomplete": "list", "aria-label": "Buscar o mandar una orden", placeholder: "Iniciar, parar, abrir o ir a…", autocomplete: "off", autocapitalize: "none", spellcheck: "false", enterkeyhint: "go" });
  const lista = h("div", { id: "ordenes-lista", role: "listbox", "aria-label": "Resultados" }), cuenta = h("p", { class: "tenue ordenes-cuenta", role: "status" });
  const d = h("dialog", { class: "ordenes", "aria-label": "Buscar y mandar órdenes" },
    h("div", { class: "fila ordenes-cabeza" }, h("div", { class: "busca ancha" }, icono("buscar"), caja), h("button", { type: "button", class: "limpio", "aria-label": "Cerrar", onclick: () => d.close() }, icono("cierra"))), lista, cuenta);
  const marcar = (n, mover = true) => {
    activa = opciones.length ? (n + opciones.length) % opciones.length : 0;
    lista.querySelectorAll("[role=option]").forEach((x, i) => x.setAttribute("aria-selected", i === activa));
    const x = lista.querySelectorAll("[role=option]")[activa];
    if (x) { caja.setAttribute("aria-activedescendant", x.id); if (mover) x.scrollIntoView({ block: "nearest" }); } else caja.removeAttribute("aria-activedescendant");
  };
  const elegir = (o) => { if (!o?.hacer) return; d.close(); o.hacer(); };
  const repintar = (conservar) => {
    const r = apartados(caja.value), ahora = JSON.stringify(r.map(([n, l]) => [n, l.map((o) => [o.clave, o.titulo, o.detalle, !o.hacer])]));
    if (conservar && ahora === firma) return;             // sin cambios no se repinta: el lector no lo repite
    const antes = conservar && opciones[activa]?.clave;
    opciones = []; firma = ahora;
    let ocultas = 0;
    lista.replaceChildren(...r.map(([nombre, todas], g) => {
      const l = todas.slice(0, TOPE); ocultas += todas.length - l.length;
      return h("div", { role: "group", "aria-labelledby": "ordenes-g" + g }, h("div", { class: "seccion", id: "ordenes-g" + g }, nombre), l.map((o) => {
        const n = opciones.push(o) - 1;
        return h("div", { role: "option", id: "ordenes-" + n, tabindex: "-1", "aria-disabled": o.hacer ? null : "true", "aria-selected": "false", onclick: () => elegir(o), onmousemove: () => { if (activa !== n) marcar(n, false); }, onmousedown: (ev) => ev.preventDefault() },
          h("span", {}, o.titulo), o.detalle && h("small", {}, o.detalle));
      }));
    }));
    cuenta.textContent = !opciones.length ? "Nada coincide." : `${opciones.length} ${opciones.length === 1 ? "resultado" : "resultados"}` + (ocultas ? `. Hay ${ocultas} más: escribe algo más.` : ".");
    const i = opciones.findIndex((o) => o.clave === antes);
    marcar(i < 0 ? 0 : i, false);
  };
  caja.addEventListener("input", () => repintar(false));
  caja.addEventListener("keydown", (ev) => {
    if (ev.isComposing) return;
    if (ev.key === "ArrowDown") marcar(activa + 1); else if (ev.key === "ArrowUp") marcar(activa - 1);
    else if (ev.key === "Enter") elegir(opciones[activa]);
    else return;
    ev.preventDefault();
  });
  d.addEventListener("click", (ev) => { if (ev.target === d) d.close(); });
  d.addEventListener("close", () => {
    d.remove();
    if (abierto?.d !== d) return;       // ya hay otro abierto
    abierto = null;
    // La página se repinta sola: el foco vuelve a lo que haya ahora en el mismo sitio.
    if (volver && !document.activeElement?.closest?.("[data-k]")) app.querySelector(`[data-k="${volver}"]`)?.focus({ preventScroll: true });
  });
  document.body.append(d); d.showModal(); abierto = { d, repintar };
  repintar(false); caja.focus();
  traer().then(() => { if (abierto?.d === d) repintar(true); }).catch(() => {});
}

// No se abre mientras se escribe en un formulario ni dentro de una pantalla.
const escribiendo = (x) => x?.closest?.("input, textarea, select, canvas, iframe, [contenteditable=''], [contenteditable=true], .pantalla");
document.addEventListener("keydown", (ev) => {
  if (ev.key.toLowerCase() !== "k" || !(ev.ctrlKey || ev.metaKey) || ev.altKey || ev.shiftKey || ev.defaultPrevented) return;
  if (abierto?.d.open) { ev.preventDefault(); abierto.d.close(); return; }
  if (escribiendo(ev.target) || document.querySelector("dialog[open]") || !yo || !datos) return;
  ev.preventDefault(); mostrar();
});
ganchos.datos.push(() => { if (!yo) abierto?.d.close(); else abierto?.repintar(true); });
ganchos.titulo.push(() => [h("button", { type: "button", class: "suave ordenes-boton", "data-k": "ordenes", "aria-haspopup": "dialog", "aria-label": "Buscar y mandar órdenes", title: "Buscar y mandar órdenes (Ctrl+K)", onclick: mostrar }, icono("buscar"), h("kbd", { "aria-hidden": "true" }, /Mac|iP(hone|ad)/.test(navigator.platform) ? "⌘ K" : "Ctrl K"))]);
