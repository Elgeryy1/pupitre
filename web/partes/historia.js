// Todo lo que le ha pasado a un escritorio, por fechas.
import { api, cuando, dialogo, ganchos, h } from "../nucleo.js";

const FILTROS = [["", "Todo"], ["uso", "Iniciados y parados"], ["discos", "Discos y puntos"], ["cambios", "Cambios"], ["entregas", "Entregas"], ["errores", "Errores y avisos"]];

function historia(e) {
  const lista = h("ol", { class: "historia" }), nota = h("p", { class: "tenue" }, "Cargando."), desde = h("p", { class: "tenue" });
  const mas = h("button", { class: "suave", hidden: true, onclick: () => cargar() }, "Ver anteriores");
  const filtro = h("select", { "aria-label": "Mostrar", onchange: () => { lista.replaceChildren(); cargar(); } }, FILTROS.map(([v, t]) => h("option", { value: v }, t)));
  let vuelta = 0;
  async function cargar() {
    const mia = ++vuelta, salto = lista.childElementCount;
    mas.disabled = true;
    try {
      const x = await api(`escritorios/${e.id}/historia?filtro=${filtro.value}&salto=${salto}`);
      if (mia !== vuelta) return;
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
  const d = dialogo(`Historia de «${e.nombre}»`, desde, h("div", { class: "fila" }, filtro), lista, nota, h("div", { class: "fila pie" }, mas, h("button", { onclick: () => d.close() }, "Cerrar")));
  cargar();
}

ganchos.opciones.push((e) => [["Historia", () => historia(e)]]);
