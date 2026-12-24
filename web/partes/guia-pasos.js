// Los pasos de una guía con sus capturas: lo que ve el alumnado y la vista previa de quien la graba. La consola no puede cargar app.js.
import { avisar, h } from "../nucleo.js";

document.head.append(h("link", { rel: "stylesheet", href: "/web/partes/guia.css" }));

// La consola no tiene la capa de avisos del portal: allí salen abajo, o dentro del diálogo abierto.
export function aviso(texto, mal = false) {
  if (document.getElementById("avisos")) return avisar(texto, mal);
  const n = h("div", { class: "nota guia-aviso" + (mal ? " mal" : ""), role: mal ? "alert" : "status" }, texto);
  ([...document.querySelectorAll("dialog[open]")].at(-1) || document.body).append(n);
  setTimeout(() => n.remove(), mal ? 8000 : 4000);
}

// Las capturas se pueden ampliar: en el panel de la consola salen pequeñas.
function ampliar(url, texto) {
  const d = h("dialog", { class: "guia-grande", "aria-label": texto }, h("img", { src: url, alt: texto }), h("div", { class: "fila pie" }, h("button", { onclick: () => d.close() }, "Cerrar")));
  d.addEventListener("close", () => d.remove()); document.body.append(d); d.showModal();
}
// El texto entra como nodo de texto: nunca como HTML.
export function listaPasos(pasos, url) {
  return h("ol", { class: "guia-pasos" }, pasos.map((p, i) => h("li", {}, p.texto ? h("p", { class: "escrito" }, p.texto) : h("p", { class: "tenue" }, "Sin texto todavía."),
    h("button", { type: "button", class: "guia-foto", "aria-label": `Ampliar la captura del paso ${i + 1}`, onclick: () => ampliar(url(p, i), `Captura del paso ${i + 1}`) },
      h("img", { src: url(p, i), alt: `Captura del paso ${i + 1}`, width: p.ancho, height: p.alto, loading: "lazy" })))));
}

const vistas = new Map();
/** La guía de un reparto, plegada. Se pide al abrirla. */
export function guiaRepartida(x) {
  const id = encodeURIComponent(x.id), caja = h("div", {}), dentro = (d) => listaPasos(d.pasos, (p) => `/api/repartos/${id}/guia/${p.orden}?v=${p.bytes}`);
  const pinta = (d) => caja.replaceChildren(dentro(d));
  async function traer() {
    if (vistas.has(x.id)) pinta(vistas.get(x.id));
    else caja.replaceChildren(h("p", { class: "cargando" }, "Cargando…"));
    const r = await fetch(`/api/repartos/${id}/guia`).catch(() => null), d = r?.ok && await r.json().catch(() => null);
    if (!d) { if (!vistas.has(x.id)) caja.replaceChildren(h("p", { class: "nota mal", role: "alert" }, "No se ha podido traer la guía.")); return; }
    if (JSON.stringify(d) !== JSON.stringify(vistas.get(x.id))) { vistas.set(x.id, d); pinta(d); }
  }
  const pliegue = h("details", { class: "guia-ver", "data-k": "gu" + x.id }, h("summary", {}, `Guía paso a paso (${x.guia === 1 ? "1 paso" : x.guia + " pasos"})`), caja);
  pliegue.addEventListener("toggle", () => { if (pliegue.open) traer(); });
  return pliegue;
}
