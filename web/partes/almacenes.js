// Varios almacenes de discos, dentro de Almacenamiento: cuánto queda en cada uno, para qué se usa y mover discos.
// Qué carpetas hay lo decide la configuración del servidor: aquí solo se eligen por nombre.
import { api, avisar, confirmar, h, pedir } from "../nucleo.js";

const USOS = [["escritorios", "Escritorios"], ["plantillas", "Plantillas"], ["copias", "Copias de seguridad"]];
let abierto = false;

export function verAlmacenes(r, { peso, barra, hacer }) {
  if (!r?.almacenes?.length) return null;
  const t = r.traslado, moviendo = t?.fase === "moviendo";
  const usos = (n) => USOS.filter(([k]) => r.elegidos[k] === n).map(([, x]) => h("span", { class: "chapa" }, x));
  const almacen = (a) => h("li", {},
    h("div", { class: "fila" }, h("strong", {}, a.nombre), ...usos(a.nombre)),
    a.total == null ? null : barra(a.total - a.libre, a.total, `${a.nombre}: en uso`),
    a.total == null ? null : h("div", { class: "tenue" }, `${peso(a.libre)} libres de ${peso(a.total)}`),
    a.aviso && h("p", { class: "nota mal" }, a.aviso));
  const nombres = r.almacenes.map((a) => a.nombre);
  const elegir = ([uso, texto]) => {
    const otra = !r.elegidos[uso];
    const id = "almacen-" + uso;
    const s = h("select", { id, "data-k": id, onchange: (ev) => {
      const s = ev.currentTarget, destino = s.value;     // el de la página puede no ser el que se creó
      s.value = r.elegidos[uso];
      const cambiar = () => hacer(() => api("almacenes", "POST", { uso, almacen: destino }), "Guardado.");
      if (uso !== "copias") cambiar();
      else confirmar("Cambiar dónde van las copias", `Las copias nuevas irán a «${destino}». Las que ya hay se quedan donde están y no saldrán en la lista.`, "Cambiar", cambiar);
    } }, otra && h("option", { value: "", selected: true, disabled: true }, "Otra carpeta (ver Copias)"), nombres.map((n) => h("option", { value: n, selected: n === r.elegidos[uso] }, n)));
    return h("div", {}, h("label", { for: id }, texto), s);
  };
  const mover = (c) => pedir(`Mover «${c.nombre}»`, "Se copia, se comprueba y después se quita el de antes. Mientras tanto no se puede iniciar.",
    [["almacen", "Mover a", { opciones: r.almacenes.filter((a) => a.nombre !== c.almacen && !a.aviso).map((a) => [a.nombre, `${a.nombre} (${peso(a.libre)} libres)`]) }]], "Mover",
    async (d) => { if (!d.almacen) return avisar("No hay otro almacén disponible.", true); await hacer(() => api("almacenes/mover", "POST", { tipo: c.tipo, id: c.id, almacen: d.almacen }), "Moviendo…"); });
  // En lista y no en tabla: así el botón no se sale en el móvil.
  const fila = (c) => h("li", {},
    h("div", {}, h("strong", {}, c.nombre), h("div", { class: "tenue" }, c.tipo === "plantilla" ? "Plantilla" : c.quien, c.motivo ? ` · ${c.motivo}` : "")),
    h("span", { class: "tenue" }, c.almacen, c.bytes ? ` · ${peso(c.bytes)}` : ""),
    h("button", { class: "suave", disabled: moviendo || !!c.motivo, "data-k": "mover-" + c.id, "aria-label": `Mover ${c.nombre}`, onclick: () => mover(c) }, "Mover"));
  return h("section", { class: "caja almacenes", "aria-labelledby": "almacenes-titulo" },
    h("h2", { id: "almacenes-titulo" }, "Almacenes"),
    h("ul", { class: "almacen-lista" }, r.almacenes.map(almacen)),
    r.otros_servidores && h("p", { class: "tenue" }, "Los escritorios de otros servidores guardan su disco allí: no salen aquí ni les afecta lo que elijas."),
    h("div", { class: "almacen-usos" }, USOS.map(elegir)),
    t && h("div", { class: "nota" + (t.fase === "mal" ? " mal" : ""), role: "status" },
      moviendo ? `Moviendo «${t.nombre}» a «${t.a}»… ${t.total ? Math.floor(100 * t.hecho / t.total) : 0} %` : t.fase === "hecho" ? `«${t.nombre}» ya está en «${t.a}».` : `«${t.nombre}»: ${t.texto}`,
      moviendo && barra(t.hecho, t.total, "Progreso")),
    h("details", { open: abierto, ontoggle: (e) => { abierto = e.target.open; } },
      h("summary", { "data-k": "mover-discos" }, "Mover escritorios y plantillas"),
      r.cosas.length ? h("ul", { class: "almacen-cosas" }, r.cosas.map(fila)) : h("p", { class: "tenue" }, "Todavía no hay nada que mover.")));
}
