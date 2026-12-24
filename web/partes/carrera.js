import { boton, cinta, cuando, h, vacio } from "../nucleo.js";
// La carrera en directo se proyecta delante de la clase. Solo pinta las cifras que da el servidor: no hay nombres que esconder.
const completa = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();

function punto(c, n) {
  const cifra = c.hechos ?? (c.menos_de ? "Menos de " + c.menos_de : c.al_menos ? c.al_menos + " o más" : null);
  return h("li", { class: "caja" }, h("span", { class: "que" }, h("small", {}, "Punto " + (n + 1)), c.texto ?? "Criterio oculto"),
    cifra != null && h("span", { class: "cifra" }, cifra, h("small", {}, ` de ${c.de} personas de la práctica`)),
    cifra != null && h("progress", { max: c.de, value: c.hechos ?? c.al_menos ?? 0, "aria-hidden": "true" }));
}

export function verCarrera(x, id) {
  const vuelve = h("a", { class: "boton suave", href: "#practicas/" + id }, "Volver a la práctica");
  if (!x) return [cinta("Carrera en directo", ""), h("p", { class: "cargando" }, "Cargando…")];
  if (!x.criterios) return [cinta("Carrera en directo", ""), h("div", { class: "carrera-pp" }, vacio(x.error, "", vuelve))];
  const cuenta = x.personas != null;
  return [cinta("Carrera en directo", x.titulo), h("div", { class: "carrera-pp" },
    h("div", { class: "util" }, vuelve, h("span", { class: "hueco" }), boton("abrir", "Pantalla completa", "suave", completa, { "data-k": "completa" })),
    x.error && h("p", { class: "nota mal", role: "alert" }, "No se está actualizando. " + x.error),
    !cuenta && h("p", { class: "nota" }, `Con menos de ${x.minimo} personas no se cuenta: cualquier cifra diría algo de alguien.`),
    h("ol", {}, x.criterios.map((c, n) => punto(c, n))),
    cuenta && h("p", { class: "tenue" }, x.hasta ? `Última comprobación: ${cuando(x.hasta)}.` + (x.desde < x.hasta ? ` La más antigua: ${cuando(x.desde)}.` : "") : "Todavía no hay comprobaciones."),
    cuenta && h("p", { class: "tenue" }, "Sin nombres ni orden. Las cifras se actualizan cuando cambian varias personas, no una a una. Cerca de ninguna o de todas no se da la cifra exacta."))];
}
