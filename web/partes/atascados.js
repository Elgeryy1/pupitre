import { boton, cinta, h, vacio } from "../nucleo.js";
// «Atascados en este paso»: a quién acercarse. Solo pinta lo que da el servidor, que a su vez sale de lo ya comprobado.
const rato = (m) => m < 1 ? "menos de 1 min" : m < 60 ? m + " min" : m < 1440 ? `${Math.floor(m / 60)} h ${m % 60} min` : `más de ${Math.floor(m / 1440)} d`;
const VIEJO = 15;

function persona(x, ...mas) {
  return h("li", { class: "caja" }, h("div", { class: "quien" }, h("strong", {}, x.nombre), x.grupo && h("span", { class: "tenue" }, x.grupo), x.ayuda && h("span", { class: "chapa apura" }, "Pide ayuda")),
    x.punto && h("p", { class: "punto" }, `Punto ${x.punto.n}: ${x.punto.texto}`), ...mas,
    x.visto != null && h("p", { class: "tenue" }, `Comprobado hace ${rato(x.visto)}.` + (x.visto >= VIEJO ? " Puede haber cambiado." : "")),
    x.escritorio && h("a", { class: "boton suave corta", href: "/consola?id=" + x.escritorio, target: "_blank", rel: "noopener" }, "Abrir su escritorio"));
}
const grupo = (titulo, l, ...mas) => l.length > 0 && [h("h2", {}, `${titulo} (${l.length})`), h("ul", {}, l.map((x) => persona(x, ...mas.map((f) => f(x)))))];

export function verAtascados(x, id) {
  const vuelve = h("a", { class: "boton suave", href: "#practicas/" + id }, "Volver a la práctica");
  if (!x) return [cinta("Atascados en este paso", ""), h("p", { class: "cargando" }, "Cargando…")];
  if (!x.atascados) return [cinta("Atascados en este paso", ""), vacio(x.error, "", vuelve)];
  return [cinta("Atascados en este paso", x.titulo), h("div", { class: "atascados-pp" },
    h("div", { class: "util" }, vuelve),
    x.error && h("p", { class: "nota mal", role: "alert" }, "No se está actualizando. " + x.error),
    h("p", { class: "tenue" }, "A quién conviene acercarse, por el tiempo que lleva en el mismo punto. Sale solo de lo ya comprobado: abrir esta pantalla no comprueba nada. No es una nota y el alumnado no lo ve."),
    grupo("En el mismo punto", x.atascados, (p) => h("p", { class: "lleva" }, h("b", {}, rato(p.lleva)), " sin avanzar")),
    !x.atascados.length && vacio("Nadie consta parado en un punto", "Aparece quien tenga el escritorio en marcha y algo comprobado sin hacer."),
    grupo("Sin escritorio en marcha", x.parados, (p) => h("p", { class: "tenue" }, p.escritorio ? "Su escritorio no está en marcha." : "Sin escritorio.")),
    grupo(x.sin_comprobar.some((p) => p.visto != null) ? "Sin comprobar o pidiendo ayuda" : "Sin comprobar", x.sin_comprobar, (p) => p.visto == null && h("p", { class: "tenue" }, "No se ha comprobado nada: no se sabe cómo va.")),
    x.terminados > 0 && h("p", { class: "tenue" }, x.terminados === 1 ? "1 persona no tiene nada pendiente de lo comprobado." : `${x.terminados} personas no tienen nada pendiente de lo comprobado.`))];
}
