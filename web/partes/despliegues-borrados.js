// Los despliegues borrados, que se recuperan enteros desde la Papelera.
import { icono } from "../dibujos.js";
import { api, cuando, dialogo, h } from "../nucleo.js";

const varios = (n, uno, muchos) => `${n} ${n === 1 ? uno : muchos}`;
const resumen = (b) => {
  const n = b.vuelven.length, m = b.no_vuelven.length;
  return (n ? `${n === 1 ? "Vuelve 1 escritorio" : `Vuelven ${n} escritorios`}` : "No vuelve ningún escritorio") + (m ? `, ${m} no` : "") + ".";
};
const lista = (titulo, filas) => filas.length > 0 && [h("h3", {}, titulo), h("ul", {}, filas.map((t) => h("li", {}, t)))];

// Antes de confirmar se dice qué vuelve y qué no. «visto» evita hacer algo distinto de lo enseñado.
function preguntar(b, hacer) {
  const nombre = (x) => `${x.persona}: ${x.escritorio}`;
  const d = dialogo(`Recuperar «${b.nombre}»`, h("p", {}, resumen(b)), b.bloqueo && h("p", { class: "nota mal" }, b.bloqueo),
    h("div", { class: "corredera", tabindex: "0", role: "group", "aria-label": "Lista" }, lista("Vuelven", b.vuelven.map((x) => nombre(x) + (x.aviso ? `. ${x.aviso}` : ""))), lista("No vuelven", b.no_vuelven.map((x) => `${nombre(x)}. ${x.motivo}`)), lista("Ten en cuenta", b.avisos)),
    h("div", { class: "fila pie" }, h("button", { class: "suave", onclick: () => d.close() }, b.bloqueo ? "Cerrar" : "Cancelar"),
      !b.bloqueo && h("button", { class: "fuerte", onclick: () => { d.close(); hacer(() => api(`despliegues-borrados/${b.id}/recuperar`, "POST", { visto: b.huella }), `«${b.nombre}» vuelve a estar disponible.`); } }, "Recuperar")));
}

export function borrados(l, { hacer, confirmar, falta, peso, filas }) {
  return l.map((b) => {
    const ocupa = filas.filter((p) => b.papelera.includes(p.id)).reduce((n, p) => n + p.ocupado, 0);
    return h("section", { class: "caja borrado" },
      h("div", { class: "cosa" }, icono("despliegues"), h("div", {}, h("strong", {}, b.nombre),
        h("div", { class: "tenue" }, `Despliegue eliminado el ${cuando(b.cuando)} por ${b.quien_nombre}. ${resumen(b)}${ocupa ? ` Ocupa ${peso(ocupa)}.` : ""} Se olvida ${falta(b.caduca).toLowerCase()}.`))),
      h("div", { class: "fila" }, h("button", { class: "suave", "data-k": "rd" + b.id, onclick: () => preguntar(b, hacer) }, "Recuperar"),
        h("button", { class: "peligro", onclick: () => confirmar(`Borrar «${b.nombre}» del todo`, `Ya no se podrá recuperar entero. ${b.papelera.length ? `Se ${b.papelera.length === 1 ? "borra para siempre 1 escritorio" : `borran para siempre ${varios(b.papelera.length, "escritorio", "escritorios")}`} con todos sus archivos.` : ""}`, "Borrar del todo", () => hacer(() => api("despliegues-borrados/" + b.id, "DELETE"))) }, "Borrar del todo")));
  });
}
