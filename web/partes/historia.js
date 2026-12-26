// Todo lo que le ha pasado a un escritorio, por fechas.
import { api, cuando, dialogo, ganchos, h } from "../nucleo.js";

const FILTROS = [["", "Todo"], ["uso", "Iniciados y parados"], ["discos", "Discos y puntos"], ["cambios", "Cambios"], ["entregas", "Entregas"], ["errores", "Errores y avisos"]];

export function panelHistoria(id) {
  const lista = h("ol", { class: "historia" }), nota = h("p", { class: "tenue" }, "Cargando."), desde = h("p", { class: "tenue" });
  let vuelta = 0, ampliada = false;
  const mas = h("button", { class: "suave", hidden: true, onclick: () => { ampliada = true; cargar(); } }, "Ver anteriores");
  const filtro = h("select", { "aria-label": "Mostrar", onchange: () => { ampliada = false; lista.replaceChildren(); cargar(); } }, FILTROS.map(([v, t]) => h("option", { value: v }, t)));
  async function cargar(deCero) {
    const mia = ++vuelta, salto = deCero ? 0 : lista.childElementCount;
    mas.disabled = true;
    try {
      const x = await api(`escritorios/${id}/historia?filtro=${filtro.value}&salto=${salto}`);
      if (mia !== vuelta) return;
      if (deCero) lista.replaceChildren();
      lista.append(...x.apuntes.map((a) => h("li", {}, h("span", { class: "tenue" }, cuando(a.cuando)), h("span", {}, a.texto, a.quien && h("span", { class: "tenue" }, ` Por ${a.quien}.`)))));
      nota.hidden = lista.childElementCount > 0;
      nota.textContent = "No hay nada apuntado.";
      desde.textContent = `Se apunta todo desde el ${cuando(x.desde)}. De antes solo se ve cuándo se creó, los ratos encendido y sus puntos.`;
      mas.hidden = !x.mas;
    } catch (error) {
      nota.hidden = false;
      nota.textContent = error.message;
    }
    mas.disabled = false;
  }
  cargar();
  // «alDia» vuelve a leer desde el principio, salvo que se estén mirando las anteriores.
  return { nodos: [desde, h("div", { class: "fila" }, filtro), lista, nota], mas, alDia: () => { if (!ampliada) cargar(true); } };
}
function historia(e) {
  const p = panelHistoria(e.id);
  const d = dialogo(`Historia de «${e.nombre}»`, p.nodos, h("div", { class: "fila pie" }, p.mas, h("button", { onclick: () => d.close() }, "Cerrar")));
}

ganchos.opciones.push((e) => [["Historia", () => historia(e)]]);
