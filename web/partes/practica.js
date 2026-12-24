import { cuando, h } from "../nucleo.js";
import { guiaRepartida } from "./guia-pasos.js";
// La práctica vista por el alumnado: en su página y al lado del escritorio. La consola no puede cargar app.js.
export const num = (n) => n == null ? "–" : n.toLocaleString("es-ES", { maximumFractionDigits: 2 });
export const puntos = (n) => `${num(n)} ${n === 1 ? "punto" : "puntos"}`;
const SENAL = { true: ["✓", "si", "Cumplido"], false: ["✗", "no", "No cumplido"], null: ["?", "duda", "Sin comprobar"] };
export const senal = (pasa, dice) => { const [t, c, etiqueta] = SENAL[pasa ?? null]; return h("span", { class: "senal-pp " + c, role: "img", "aria-label": dice || etiqueta, title: dice || etiqueta }, t); };

export function practicaAlumno(x, comprobar) {
  const p = x.publicado, listo = x.escritorio_estado === "listo";
  return h("article", { class: "caja practica", "data-id": x.id }, h("div", { class: "entre" }, h("div", {}, h("h3", {}, x.titulo), x.de && h("span", { class: "tenue" }, x.de)), p && h("span", { class: "notaza" }, h("small", {}, "Nota"), num(p.nota))),
    p && h("div", { class: "nota guia" }, p.comentario ? h("p", { class: "escrito" }, p.comentario) : h("p", {}, "Tu docente ya la ha corregido."),
      p.criterios.length > 0 && h("details", { "data-k": "np" + x.id }, h("summary", {}, "Ver criterio a criterio"), h("ul", { class: "criterios" }, p.criterios.map((c) => h("li", {}, senal(c.pasa), h("span", { class: "hueco" }, c.texto), h("span", { class: "tenue" }, puntos(c.puntos)))),
        p.otros && h("li", {}, senal(p.otros.puntos === p.otros.maximo), h("span", { class: "hueco" }, "Otras comprobaciones"), h("span", { class: "tenue" }, `${num(p.otros.puntos)} de ${num(p.otros.maximo)}`))))),
    x.enunciado && h("p", { class: "escrito" }, x.enunciado),
    x.guia > 0 && guiaRepartida(x),
    x.criterios.length > 0 && h("div", {}, h("h4", {}, "Qué se comprueba"), h("ul", { class: "criterios" }, x.criterios.map((c) => h("li", {}, x.comprobada ? senal(c.pasa) : h("span", { class: "senal-pp", "aria-hidden": "true" }, "·"),
      h("span", { class: "hueco" }, c.texto, c.pista && h("span", { class: "pista" }, "Pista: " + c.pista)), h("span", { class: "tenue" }, puntos(c.puntos)))))),
    x.aviso && h("p", { class: "nota mal", role: "alert" }, x.aviso),
    x.comprobar && h("div", { class: "fila" }, h("button", { "data-k": "cp" + x.id, disabled: x.comprobando || !listo, onclick: () => comprobar(x) }, x.comprobando ? "Comprobando…" : "Comprobar"),
      h("span", { class: "tenue", role: "status" }, !listo ? "Inicia tu escritorio para comprobarlo." : x.comprobada ? "Última vez: " + cuando(x.comprobada) + ". No es la nota." : "Mira cómo vas. No es la nota.")));
}
